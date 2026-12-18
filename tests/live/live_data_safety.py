"""Live check of PR 7 (data safety, Merge/XRef, validation) inside 3ds Max.

Run through the bridge's run_python with: exec(open(r"F:\\scene-manager\\tests\\live\\data_safety\\live_data_safety.py").read())
Loads the PR branch from tests\\live\\data_safety\\repo as package 'sm_ds' so the installed tool is not touched.
Works only in throw-away scenes it creates (resetMaxFile); the caller must protect the user's scene first.
Sets `result` = {"pass": [...], "fail": [...], "notes": [...]}.
"""
import importlib.util
import json
import os
import sys
import traceback

from pymxs import runtime as rt

HERE = r"F:\scene-manager\tests\live\data_safety"
ROOT = os.path.join(HERE, "repo", "scene_manager")  # clone of the PR branch
TMP = os.path.join(HERE, "scenes")
os.makedirs(TMP, exist_ok=True)
for k in [k for k in sys.modules if k == "sm_ds" or k.startswith("sm_ds.")]:
    del sys.modules[k]
spec = importlib.util.spec_from_file_location("sm_ds", os.path.join(ROOT, "__init__.py"),
                                              submodule_search_locations=[ROOT])
pkg = importlib.util.module_from_spec(spec)
sys.modules["sm_ds"] = pkg
spec.loader.exec_module(pkg)
from sm_ds.core import storage, transfer, validate, manager as M  # noqa: E402
from sm_ds.bridge import validation as BV  # noqa: E402

R = {"pass": [], "fail": [], "notes": []}


def ok(cond, what):
    (R["pass"] if cond else R["fail"]).append(what)


def raises(fn, exc, what, contains=""):
    try:
        fn()
    except exc as e:
        ok(contains.lower() in str(e).lower(), "%s -> %s" % (what, e))
        return
    except Exception as e:
        ok(False, "%s raised %s: %s" % (what, type(e).__name__, e))
        return
    ok(False, "%s did not raise" % what)


def fresh_scene():
    rt.resetMaxFile(rt.Name("noPrompt"))
    storage._last_raw = None
    M._instance = None
    return M.get_manager()


def save(path):
    rt.saveMaxFile(path, quiet=True)  # the #filePreSave callback of the PR code writes the helper


def step(name, fn):
    try:
        fn()
    except Exception:
        R["fail"].append("%s crashed: %s" % (name, traceback.format_exc()[-800:]))


A = os.path.join(TMP, "ds_source.max")
B = os.path.join(TMP, "ds_target.max")
state = {}


def s1_source():
    mgr = fresh_scene()
    rt.Teapot(name="SrcTeapot")
    f = mgr.add_folder("Street")
    s = mgr.add_setup("Dusk", parent=f["id"], capture=False)
    mgr.set_values(s["id"], "output", {"width": 1280, "height": 720})
    mgr.add_setup("Noon", capture=False)
    save(A)
    n = transfer.data_nodes()
    ok(len(n) == 1 and n[0].isHidden and n[0].isFrozen and not n[0].renderable,
       "helper created hidden/frozen/non-renderable: %s" % [str(x.name) for x in n])
    state["raw"] = rt.rootNode.sm_json
    R["notes"].append("helper 'saved' field: %s" % json.loads(n[0].sm_json).get("saved"))
    names = [str(x) for x in rt.getMAXFileObjectNames(A, quiet=True)]
    ok(any(x.startswith(transfer.PREFIX) for x in names), "getMAXFileObjectNames lists the hidden helper: %s" % names)


def s2_corrupt():
    mgr = fresh_scene()
    rt.loadMaxFile(A, quiet=True)
    storage._last_raw = None
    raw = rt.rootNode.sm_json
    rt.rootNode.sm_json = raw[: len(raw) // 2]
    mgr.reload()
    st = mgr.data_status()
    ok(st["state"] == "recovered" and len(mgr.setups()) == 2, "corrupt root -> restored 2 setups from helper: %s" % st["message"])
    ok(len(st["backups"]) == 1, "backup kept in scene")
    mgr.add_setup("After", capture=False)
    p = os.path.join(TMP, "ds_corrupt_saved.max")
    save(p)
    rt.resetMaxFile(rt.Name("noPrompt"))
    rt.loadMaxFile(p, quiet=True)
    ok(len(storage.backups()) == 1 and storage.backups()[0]["size"] == len(raw) // 2,
       "backup attribute survives save + reopen")
    # no helper either: start empty, nothing lost
    for n in transfer.data_nodes():
        rt.delete(n)
    storage._last_raw = None
    rt.rootNode.sm_json = "{broken"
    M._instance = None
    mgr = M.get_manager()
    ok(mgr.data_status()["state"] == "recovered" and storage.backups()[-1]["raw"] == "{broken",
       "unreadable + no helper -> empty, raw kept")
    R["notes"].append("disk backups: %s" % os.listdir(storage._backup_dir())[-3:])


def s3_merge():
    mgr = fresh_scene()
    mgr.add_setup("Own", capture=False)
    save(B)
    rt.mergeMAXFile(A, rt.Name("select"), rt.Name("autoRenameDups"), quiet=True)  # callbacks import
    fold = mgr.get("Merged - ds_source")
    ok(fold is not None, "File > Merge (all) -> folder 'Merged - ds_source'")
    if fold:
        ok(sorted(mgr.path(i) for i in mgr.descendants(fold["id"])) ==
           ["Merged - ds_source / Noon", "Merged - ds_source / Street", "Merged - ds_source / Street / Dusk"],
           "merged tree intact")
        dusk = mgr.get("Merged - ds_source / Street / Dusk")
        ok(mgr.effective(dusk).get("output", {}).get("width") == 1280, "merged values intact")
    ok(len(transfer.data_nodes()) == 1, "merged helper deleted, own kept")
    ok(rt.getNodeByName("SrcTeapot") is not None, "objects merged as usual")
    errs = mgr.apply("Merged - ds_source / Street / Dusk")
    ok(not errs and int(rt.renderWidth) == 1280, "merged setup activates: %s" % errs)


def s4_import_file():
    mgr = fresh_scene()
    out = transfer.import_max_file(mgr, A)
    ok(out and out[0]["setups"] == 2, "import_setups_from_max: %s" % out)
    ok(rt.getNodeByName("SrcTeapot") is None and not transfer.data_nodes(), "no objects merged, helper removed")


def s5_xref():
    mgr = fresh_scene()
    rt.xrefs.addNewXRefFile(A)
    src = transfer.xref_sources()
    ok(src and src[0]["setups"] == ["Dusk", "Noon"], "XRef Scene tree shows the helper data: %s" % src)
    if src:
        transfer.import_xref(mgr, 1)
        ok(mgr.get("XRef - ds_source") is not None, "import_xref_setups")


def s6_validation():
    mgr = fresh_scene()
    s = mgr.add_setup("V", capture=False)
    raises(lambda: mgr.set_values(s["id"], "output", {"width": -5}), ValueError, "width -5", "between")
    raises(lambda: mgr.set_values(s["id"], "output", {"width": "abc"}), ValueError, "width abc", "number")
    raises(lambda: mgr.set_values(s["id"], "time", {"mode": "range", "start": 50, "end": 10}), ValueError, "end<start", "before")
    raises(lambda: mgr.set_values(s["id"], "sun", {"elevation": 500}), ValueError, "elevation 500", "between")
    raises(lambda: mgr.set_values(s["id"], "sun", {"date": "2026-02-30"}), ValueError, "bad date", "date")
    mgr.set_values(s["id"], "output", {"width": "800", "height": 600})
    ok(not mgr.apply("V") and int(rt.renderWidth) == 800, "valid values apply (800x600)")
    f = mgr.add_folder("F")
    g = mgr.add_folder("G", parent=f["id"])
    raises(lambda: mgr.set_order([(f["id"], g["id"])]), ValueError, "folder loop", "inside itself")
    from sm_ds.bridge import commands
    raises(lambda: BV.check_call("set_module_values", commands.COMMANDS["set_module_values"], {"name": "V", "valus": {}}),
           ValueError, "bridge unknown arg", "unknown argument")


transfer.install()  # real #filePreSave / #filePreMerge / #filePostMerge callbacks, pointing at sm_ds
for name, fn in (("source", s1_source), ("corrupt", s2_corrupt), ("merge", s3_merge), ("import", s4_import_file),
                 ("xref", s5_xref), ("validation", s6_validation)):
    step(name, fn)
transfer.uninstall()
rt.resetMaxFile(rt.Name("noPrompt"))
result = R
print(json.dumps(R, indent=1))
