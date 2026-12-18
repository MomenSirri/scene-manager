"""Persist the setup tree as one JSON string in a custom attribute on the scene root node.

Saved with the .max file; the scene still opens without the tool.

Data safety (stress test 2026-12-18, bug 3):
- Stored data that cannot be read is never thrown away. load() keeps the raw text in a backup
  attribute on the root node (saved with the file) and in ~/.scene_manager/backups, then tries the
  copy saved on the data node at the last file save (core.transfer) before starting empty.
- Data that reads but is damaged (duplicate ids, parents that loop or point nowhere, an active setup
  that does not exist) is repaired by sanitize(); the original text is backed up first.
- Data written by a newer version of the tool is loaded read-only: save() refuses, so an older tool
  can never overwrite fields it does not know.
- save() checks the value is JSON before it touches the scene, and reads it back after writing.
STATUS describes what load() found; the panel, the app and Claude read it through data_status.

File > Merge and XRef Scene do not carry root node data; core.transfer mirrors the data onto a hidden
helper node at save time so they do.
"""
import datetime
import json
import os
import uuid

from pymxs import runtime as rt

SCHEMA = 2
MAX_BACKUPS = 5

_CA_DEF = r"""
global SM_SceneManagerDataCA
SM_SceneManagerDataCA = attributes SceneManagerData attribID:#(0x5a3c1e01, 0x1b7d4f02)
(
    parameters main
    (
        sm_json type:#string default:""
    )
)
"""
# A separate attribute (own attribID) so the data attribute above never has to be redefined.
_BACKUP_CA_DEF = r"""
global SM_SceneManagerBackupCA
SM_SceneManagerBackupCA = attributes SceneManagerBackup attribID:#(0x5a3c1e01, 0x1b7d4f03)
(
    parameters main
    (
        sm_backups type:#string default:""
    )
)
"""
_defined = set()

# What load() found. state: ok | empty | repaired | recovered | newer
STATUS = {"state": "empty", "message": "", "issues": [], "read_only": False}
_last_raw = None   # the text we last read or wrote: anything else in sm_json was written by someone else


class ReadOnlyError(RuntimeError):
    pass


def empty():
    return {"schema": SCHEMA, "uid": uuid.uuid4().hex, "items": [], "active": None}


def _define(code, name):
    if name not in _defined:
        rt.execute(code)
        _defined.add(name)


def _has_ca(node=None):
    return bool(rt.isProperty(node if node is not None else rt.rootNode, rt.Name("sm_json")))


def ensure_ca(node):
    """Add the data attribute to `node` (root node, or the transfer helper)."""
    _define(_CA_DEF, "data")
    if not _has_ca(node):
        rt.custAttributes.add(node, rt.SM_SceneManagerDataCA)


def _ensure_ca():
    ensure_ca(rt.rootNode)


def new_item(kind, name, parent=None):
    return {"id": uuid.uuid4().hex, "type": kind, "name": name, "parent": parent,
            "description": "", "tags": [], "color": None, "thumbnail": None,
            "notes": "", "modules": {}}


def migrate(data):
    if data.get("schema", 1) < 2:
        items = []
        for s in data.get("setups", []):
            if not isinstance(s, dict):
                continue
            it = new_item("setup", s.get("name", "Setup"))
            it.update(id=s.get("id") or it["id"], thumbnail=s.get("thumbnail"), notes=s.get("notes", ""))
            it["modules"] = {k: {"enabled": True, "values": v} for k, v in (s.get("modules") or {}).items()}
            items.append(it)
        data = {"schema": SCHEMA, "items": items, "active": data.get("active")}
    data.setdefault("items", [])
    data.setdefault("active", None)
    data["schema"] = SCHEMA
    return data


# ---- integrity ---------------------------------------------------------------------------------
def sanitize(data):
    """Repair the tree in place. Returns a list of what was fixed (empty = the data was sound).

    Never drops a setup: a broken parent moves it to the top level, a duplicate id gets a new id."""
    issues = []
    if not isinstance(data.get("items"), list):
        issues.append("items was not a list; started an empty tree")
        data["items"] = []
    if not isinstance(data.get("uid"), str) or not data["uid"]:
        data["uid"] = uuid.uuid4().hex
    items, seen = [], set()
    for n, it in enumerate(data["items"]):
        if not isinstance(it, dict):
            issues.append("entry %d was not a setup or folder; removed" % (n + 1))
            continue
        name = it.get("name")
        if not isinstance(name, str) or not name.strip():
            # a blank name ("   ") made a setup nobody could address (re-test 2026-12-18, #3)
            it["name"] = str(name).strip() if name is not None and str(name).strip() else "%s %d" % (
                "Folder" if it.get("type") == "folder" else "Setup", n + 1)
            issues.append("entry %d had no name; named it %r" % (n + 1, it["name"]))
        if it.get("type") not in ("setup", "folder"):
            issues.append("%r had type %r; treated as a setup" % (it["name"], it.get("type")))
            it["type"] = "setup"
        if not isinstance(it.get("id"), str) or not it["id"] or it["id"] in seen:
            old = it.get("id")
            it["id"] = uuid.uuid4().hex
            if old is not None:
                issues.append("%r had a duplicate id; gave it a new one" % it["name"])
        seen.add(it["id"])
        mods = it.get("modules")
        if not isinstance(mods, dict):
            if mods is not None:
                issues.append("%r had unreadable modules; cleared them" % it["name"])
            it["modules"] = mods = {}
        for k in list(mods):
            e = mods[k]
            if not isinstance(e, dict) or not isinstance(e.get("values", {}), dict):
                issues.append("%r module %s was unreadable; removed it" % (it["name"], k))
                del mods[k]
                continue
            e.setdefault("values", {})
            e.setdefault("enabled", None)
        for f, default in (("tags", []), ("description", ""), ("notes", "")):
            if f in it and not isinstance(it[f], type(default)):
                it[f] = default
        items.append(it)
    data["items"] = items

    by_id = {i["id"]: i for i in items}
    for it in items:
        p = it.get("parent")
        if p is None:
            continue
        target = by_id.get(p)
        if target is None or target["type"] != "folder" or target is it:
            issues.append("%r pointed at a folder that does not exist (or is not a folder); moved to the top level" % it["name"])
            it["parent"] = None
    for it in items:  # break loops: a -> b -> a would hang every tree walk
        path, cur = set(), it
        while cur is not None and cur.get("parent"):
            if cur["id"] in path:
                issues.append("%r was inside itself (folder loop); moved to the top level" % cur["name"])
                cur["parent"] = None
                break
            path.add(cur["id"])
            cur = by_id.get(cur["parent"])

    act = data.get("active")
    if act is not None and (act not in by_id or by_id[act]["type"] != "setup"):
        data["active"] = None
        issues.append("the active setup no longer existed; none is active now")
    if data.get("baseline") is not None and not isinstance(data["baseline"], dict):
        data["baseline"] = {}
        issues.append("the baseline was unreadable; cleared it")
    return issues


def parse(raw):
    """Text -> (data, issues). Raises ValueError when the text is not Scene Manager data."""
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("stored value is %s, not an object" % type(data).__name__)
    if "items" not in data and "setups" not in data:
        raise ValueError("no setups in the stored value")
    newer = isinstance(data.get("schema"), int) and data["schema"] > SCHEMA
    if not newer:
        data = migrate(data)
    issues = sanitize(data)
    return data, issues, newer


# ---- backups -----------------------------------------------------------------------------------
def _scene_name():
    try:
        return str(rt.maxFileName) or "untitled"
    except Exception:
        return "untitled"


def _backup_dir():
    from .. import config
    return os.path.join(str(config.HOME), "backups")


def backups():
    """Backups kept in the scene, newest last: [{time, reason, file, size, raw}]."""
    if not rt.isProperty(rt.rootNode, rt.Name("sm_backups")):
        return []
    try:
        out = json.loads(rt.rootNode.sm_backups or "[]")
        return out if isinstance(out, list) else []
    except ValueError:
        return []


def keep_backup(raw, reason):
    """Keep `raw` in the scene (saved with the file) and on disk. Returns the disk path or None."""
    if not raw:
        return None
    stamp = datetime.datetime.now()
    entry = {"time": stamp.isoformat(timespec="seconds"), "reason": reason, "file": _scene_name(),
             "size": len(raw), "raw": raw}
    try:
        _define(_BACKUP_CA_DEF, "backup")
        if not rt.isProperty(rt.rootNode, rt.Name("sm_backups")):
            rt.custAttributes.add(rt.rootNode, rt.SM_SceneManagerBackupCA)
        lst = [b for b in backups() if b.get("raw") != raw]
        lst.append(entry)
        rt.rootNode.sm_backups = json.dumps(lst[-MAX_BACKUPS:])
    except Exception as e:  # the disk copy below still exists
        print("Scene Manager: could not keep a backup in the scene: %s" % e)
    path = None
    try:
        os.makedirs(_backup_dir(), exist_ok=True)
        base = os.path.splitext(entry["file"])[0] or "untitled"
        path = os.path.join(_backup_dir(), "%s_%s.json" % (base, stamp.strftime("%Y%m%d_%H%M%S_%f")))
        with open(path, "w", encoding="utf-8") as f:
            f.write(raw)
    except OSError as e:
        print("Scene Manager: could not write a backup file: %s" % e)
        path = None
    return path


# ---- load / save -------------------------------------------------------------------------------
def _set_status(state, message="", issues=(), read_only=False):
    STATUS.update(state=state, message=message, issues=list(issues), read_only=read_only)
    if message:
        print("Scene Manager: " + message)


def load():
    global _last_raw
    raw = (rt.rootNode.sm_json or "") if _has_ca() else ""
    _last_raw = raw
    if not raw:
        _set_status("empty")
        return empty()
    try:
        data, issues, newer = parse(raw)
    except ValueError as e:
        path = keep_backup(raw, "unreadable: %s" % e)
        data = _from_mirror()
        where = " (copy at %s)" % path if path else ""
        if data is not None:
            _set_status("recovered", "Stored setups could not be read (%s). Restored the copy saved with the file; "
                        "the unreadable text is kept as a backup%s." % (e, where))
            return data
        _set_status("recovered", "Stored setups could not be read (%s). Started empty; the unreadable text is "
                    "kept as a backup%s. Nothing was deleted." % (e, where))
        return empty()
    if newer:
        _set_status("newer", "These setups were saved by a newer Scene Manager (schema %s). They are shown "
                    "read-only so nothing is lost; update the tool to edit them." % data.get("schema"),
                    read_only=True)
        return data
    if issues:
        keep_backup(raw, "repaired: " + "; ".join(issues[:5]))
        _set_status("repaired", "Repaired the stored setups: %s." % "; ".join(issues[:3]) +
                    (" (+%d more)" % (len(issues) - 3) if len(issues) > 3 else ""), issues)
        return data
    _set_status("ok")
    return data


def _from_mirror():
    """The copy core.transfer saved on the data node at the last file save, or None."""
    try:
        from . import transfer
        raw = transfer.own_mirror_raw()
        if raw:
            data, _issues, newer = parse(raw)
            if not newer:
                return data
    except Exception as e:
        print("Scene Manager: saved copy not usable: %s" % e)
    return None


def dumps(data):
    try:
        return json.dumps(data, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as e:
        raise ValueError("Setup data cannot be stored (%s); nothing was written" % e)


def save(data):
    global _last_raw
    if STATUS.get("read_only"):
        raise ReadOnlyError(STATUS.get("message") or "Setups are read-only in this scene")
    text = dumps(data)  # fails before the scene is touched
    _ensure_ca()
    current = rt.rootNode.sm_json or ""
    if current and current != _last_raw and current != text:
        # someone else (a script, a merge tool) wrote sm_json since we read it: keep their text
        keep_backup(current, "overwritten after an outside change")
    rt.rootNode.sm_json = text
    if (rt.rootNode.sm_json or "") != text:
        raise IOError("Setup data did not save correctly (read back differs)")
    _last_raw = text
    if STATUS.get("state") in ("empty",):
        STATUS.update(state="ok", message="", issues=[])
    rt.setSaveRequired(True)


def unlock():
    """Leave read-only mode (the user chose to overwrite data from a newer version)."""
    raw = (rt.rootNode.sm_json or "") if _has_ca() else ""
    keep_backup(raw, "newer schema, unlocked by the user")
    STATUS.update(read_only=False, state="ok", message="")
