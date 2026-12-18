"""Carry setups through File > Merge, XRef Scene and "import setups from a .max file".

Setups live on the scene root node (core.storage), and neither Merge nor XRef brings root node data
along (stress test 2026-12-18: 0 of 55 setups arrived). So at every file save a copy of the data is
also written to one hidden, frozen, non-renderable Point helper, `SceneManager_Data_<id>`, which is
an ordinary node and therefore travels with Merge and is visible inside an XRef Scene.

- Merge: on #filePostMerge every data node that came in is read, its setups are added under a folder
  "Merged - <source file>", and the helper is deleted again. Nothing is overwritten.
- XRef Scene: xref_sources() lists the setups found in each XRef Scene; import_xref() copies them.
- import_max_file(path): merges only the data node of another file and imports its setups.
- The helper also serves as a second copy: storage.load() falls back to it when the root node data
  cannot be read.

The root node stays the master copy; the helper is rewritten from it at every save, and a scene with
no setups gets no helper.

3ds Max API used (all MAXScript, through pymxs):
  callbacks.addScript #filePreSave / #filePreMerge / #filePostMerge, Point(), custAttributes.add,
  getMAXFileObjectNames, mergeMAXFile ... #select #autoRenameDups quiet:true, xrefs.getXRefFileCount,
  xrefs.getXRefFile, <XRefScene>.tree, with undo off.
  CHECK in Max: <XRefScene>.tree.children exposing custom attributes of xref'd nodes (believed to work,
  not yet verified), and getMAXFileObjectNames listing hidden nodes (documented: lists all objects).
"""
import datetime
import json
import os

import pymxs
from pymxs import runtime as rt

from . import storage

PREFIX = "SceneManager_Data_"
_PY = "python.execute \\\"import %s as t; t.%%s\\\"" % __name__  # this module, wherever it is loaded from
_EVENTS = (("filePreSave", "on_pre_save()"), ("filePreMerge", "on_pre_merge()"),
           ("filePostMerge", "on_post_merge()"))

_before_merge = None   # handles of data nodes that existed before a merge started
_quiet = False         # True while import_max_file merges, so the merge callbacks stay out of the way
LAST_IMPORT = []       # [{"source", "folder", "setups"}] for the panel / app status line


def install():
    rt.execute("callbacks.removeScripts id:#SceneManagerData\n" + "\n".join(
        "callbacks.addScript #%s \"%s\" id:#SceneManagerData" % (ev, _PY % call) for ev, call in _EVENTS))


def uninstall():
    try:
        rt.execute("callbacks.removeScripts id:#SceneManagerData")
    except Exception:
        pass


# ---- data nodes ------------------------------------------------------------------------------------
def data_nodes():
    """Data helper nodes in the scene (any name starting with PREFIX that carries the data attribute)."""
    try:
        found = rt.execute("for o in helpers where matchPattern o.name pattern:\"%s*\" collect o" % PREFIX)
    except Exception:
        return []
    return [n for n in (found or []) if rt.isProperty(n, rt.Name("sm_json"))]


def _raw(node):
    try:
        return str(node.sm_json or "")
    except Exception:
        return ""


def _payload(raw):
    """Text on a data node -> (data, saved_info). Raises ValueError if unreadable."""
    data, _issues, newer = storage.parse(raw)
    if newer:
        raise ValueError("saved by a newer Scene Manager")
    return data, data.get("saved") or {}


def own_mirror_raw():
    """The newest copy on a data node in this scene, or '' (used by storage.load as a fallback)."""
    best, best_t = "", ""
    for n in data_nodes():
        raw = _raw(n)
        try:
            _data, info = _payload(raw)
        except ValueError:
            continue
        t = str(info.get("time") or "")
        if not best or t > best_t:
            best, best_t = raw, t
    return best


def write_mirror(data, path=None):
    """Write `data` to this scene's data node (created on first use). No node for a scene with no setups.
    path: the file being saved (a first Save of an untitled scene has no maxFileName yet)."""
    nodes_ = data_nodes()
    if storage.STATUS.get("read_only"):
        return None  # data from a newer tool: leave its copy as it is
    if not data.get("items"):
        if nodes_:  # all setups deleted: a stale copy must not come back with the next merge
            with pymxs.undo(False):
                for n in nodes_:
                    rt.delete(n)
        return None
    fname = os.path.basename(str(path)) if path else str(rt.maxFileName)
    payload = dict(data, saved={"file": fname or "untitled",
                                "time": datetime.datetime.now().isoformat(timespec="seconds")})
    text = storage.dumps(payload)
    name = PREFIX + str(data.get("uid") or "scene")[:8]
    with pymxs.undo(False):
        node = nodes_[0] if nodes_ else None
        for extra in nodes_[1:]:  # leftovers from an older merge: one helper per scene is enough
            rt.delete(extra)
        if node is None:
            node = rt.Point(name=name, size=1.0, box=False, cross=False, axistripod=False, centermarker=False)
            storage.ensure_ca(node)
        elif str(node.name) != name:
            node.name = name
        node.isHidden = True
        node.isFrozen = True
        node.renderable = False
        node.sm_json = text
    return node


def _saving_path():
    """File name of the save in progress, from #filePreSave's notification parameter (a string, or an
    array whose last string is the path, depending on the 3ds Max version). None if not available."""
    try:
        p = rt.callbacks.notificationParam()
    except Exception:
        return None
    if p is None:
        return None
    if isinstance(p, str):
        return p or None
    try:
        strs = [str(x) for x in p if isinstance(x, str) and x]
        return strs[-1] if strs else None
    except TypeError:
        return None


def on_pre_save():
    try:
        from .manager import get_manager
        write_mirror(get_manager().data, _saving_path())
    except Exception as e:
        print("Scene Manager: the copy for Merge/XRef was not written: %s" % e)


# ---- merge ---------------------------------------------------------------------------------------------
def _handle(n):
    return int(rt.getHandleByAnim(n))


def on_pre_merge():
    global _before_merge
    if _quiet:
        return
    try:
        _before_merge = {_handle(n) for n in data_nodes()}
    except Exception:
        _before_merge = set()


def on_post_merge():
    """Import the setups of every data node the merge brought in, then delete those nodes."""
    global _before_merge
    if _quiet:
        return
    before, _before_merge = (_before_merge or set()), None
    try:
        incoming = [n for n in data_nodes() if _handle(n) not in before]
        if incoming:
            from .manager import get_manager
            import_nodes(get_manager(), incoming, "Merged")
    except Exception as e:
        print("Scene Manager: setups of the merged file were not imported: %s" % e)


def import_nodes(mgr, nodes_, label, delete=True, source=None):
    """Add the setups stored on data nodes under 'label - <source file>' folders. Returns a summary list."""
    done = []
    for n in nodes_:
        raw = _raw(n)
        try:
            data, info = _payload(raw)
        except ValueError as e:
            path = storage.keep_backup(raw, "%s data was unreadable: %s" % (label.lower(), e))
            print("Scene Manager: setups on %s could not be read; kept a copy at %s" % (n.name, path))
            data = None
        if data is not None:
            name = source or info.get("file")
            if not source and name in (None, "", "untitled"):
                name = "file"
            src = os.path.splitext(os.path.basename(str(name)))[0]
            folder = mgr.import_data(data, "%s - %s" % (label, src))
            count = sum(1 for i in data["items"] if i.get("type") == "setup")
            if folder is not None:
                done.append({"source": name, "folder": mgr.path(folder), "setups": count})
                print("Scene Manager: %d setups from %s added under '%s'" % (count, name, folder["name"]))
        if delete:
            with pymxs.undo(False):
                rt.delete(n)
    LAST_IMPORT[:] = done
    return done


def import_max_file(mgr, path):
    """Import the setups saved in another .max file without merging any of its geometry."""
    global _quiet
    path = str(path)
    if not os.path.isfile(path):
        raise FileNotFoundError("No file %s" % path)
    names = [str(x) for x in (rt.getMAXFileObjectNames(path, quiet=True) or []) if str(x).startswith(PREFIX)]
    if not names:
        raise ValueError("%s has no Scene Manager data for import. Open it once with this version of the tool "
                         "and save it, or use Export/Import setups." % os.path.basename(path))
    before = {_handle(n) for n in data_nodes()}
    _quiet = True
    try:
        with pymxs.undo(False):
            rt.mergeMAXFile(path, list(names), rt.Name("select"), rt.Name("autoRenameDups"), quiet=True)
    finally:
        _quiet = False
    incoming = [n for n in data_nodes() if _handle(n) not in before]
    return import_nodes(mgr, incoming, "Imported", source=os.path.basename(path))


# ---- xref scenes -----------------------------------------------------------------------------------------
def _xref_data_nodes(xref):
    out = []
    try:
        stack = list(xref.tree.children)
    except Exception:
        return out
    while stack:
        n = stack.pop()
        try:
            if str(n.name).startswith(PREFIX) and rt.isProperty(n, rt.Name("sm_json")):
                out.append(n)
            stack.extend(list(n.children))
        except Exception:
            continue
    return out


def xref_sources():
    """[{index, file, setups: [names]}] for every XRef Scene that carries setups."""
    out = []
    for i in range(1, int(rt.xrefs.getXRefFileCount()) + 1):
        x = rt.xrefs.getXRefFile(i)
        for n in _xref_data_nodes(x):
            try:
                data, _info = _payload(_raw(n))
            except ValueError:
                continue
            out.append({"index": i, "file": str(x.filename),
                        "setups": [s["name"] for s in data["items"] if s.get("type") == "setup"]})
    return out


def import_xref(mgr, index=None):
    """Copy the setups of XRef Scene `index` (1-based; None = every XRef Scene) into this scene."""
    done = []
    for i in range(1, int(rt.xrefs.getXRefFileCount()) + 1):
        if index is not None and i != int(index):
            continue
        x = rt.xrefs.getXRefFile(i)
        nodes_ = _xref_data_nodes(x)
        done.extend(import_nodes(mgr, nodes_, "XRef", delete=False, source=str(x.filename)))
    if not done:
        raise ValueError("No setups found in the XRef Scene%s. The xref'd file must be saved once with this "
                         "version of the tool." % ("" if index is None else " %s" % index))
    return done
