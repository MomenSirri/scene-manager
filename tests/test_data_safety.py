"""Data safety stand-in test (no 3ds Max): python tests/test_data_safety.py from the repo root.

Covers stress test 2026-12-18 bug 3 (corrupt data, folder loops), bug 5 (input validation) and the
Merge/XRef gap. Uses tests/standin_m2/pymxs.py plus the few extra calls patched in below."""
import json
import os
import shutil
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "standin_m2"), os.path.dirname(HERE)]
HOME = tempfile.mkdtemp(prefix="smhome_")
os.environ["SCENE_MANAGER_HOME"] = HOME
sys.modules.setdefault("PySide6", types.ModuleType("PySide6"))

import pymxs  # noqa: E402
from pymxs import runtime as rt  # noqa: E402
from standin_m2_patch import patch  # noqa: E402

patch(rt)
from scene_manager.core import manager as M, storage, transfer, validate  # noqa: E402
from scene_manager.core import registry  # noqa: E402
from scene_manager.bridge import validation as BV  # noqa: E402

FAILS = []


def check(cond, what):
    print(("PASS " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


def raises(fn, exc, what, contains=""):
    try:
        fn()
    except exc as e:
        check(contains.lower() in str(e).lower(), "%s -> %s" % (what, e))
        return
    except Exception as e:  # wrong type
        check(False, "%s raised %s: %s" % (what, type(e).__name__, e))
        return
    check(False, "%s did not raise" % what)


def fresh(raw=None):
    """New scene whose root node holds `raw` (None = no data attribute)."""
    rt.reset()
    patch(rt)
    if raw is not None:
        rt.rootNode.sm_json = raw
    storage._last_raw = None
    M._instance = None
    return M.get_manager()


rt.cam = None
# ---- 1. corrupt data is kept, never wiped --------------------------------------------------------
good = fresh()
a = good.add_setup("A", capture=False)
f = good.add_folder("F")
good.add_setup("B", parent=f["id"], capture=False)
good_raw = rt.rootNode.sm_json
corrupt = good_raw[: len(good_raw) // 2]  # truncated JSON, as a crash mid-write would leave it

mgr = fresh(corrupt)
st = mgr.data_status()
check(st["state"] == "recovered", "truncated JSON -> state recovered")
check(len(st["backups"]) == 1 and st["backups"][0]["size"] == len(corrupt), "raw text kept in the scene backup")
disk = os.listdir(os.path.join(HOME, "backups"))
check(any(open(os.path.join(HOME, "backups", d), encoding="utf-8").read() == corrupt for d in disk),
      "raw text written to ~/.scene_manager/backups")
mgr.add_setup("New after crash", capture=False)  # commit overwrites sm_json ...
check(storage.backups()[-1]["raw"] == corrupt, "... and the backup survives the next save")
raises(lambda: mgr.restore_backup(-1), ValueError, "restoring an unreadable backup is refused")
check(len(mgr.setups()) == 1, "refused restore changed nothing")

# fallback to the copy saved on the data node at the last file save
mgr = fresh(good_raw)
transfer.on_pre_save()
nodes_ = transfer.data_nodes()
check(len(nodes_) == 1 and nodes_[0].isHidden and nodes_[0].isFrozen and not nodes_[0].renderable,
      "pre-save writes one hidden, frozen, non-renderable data helper")
rt.rootNode.sm_json = corrupt
mgr.reload()
check(mgr.data_status()["state"] == "recovered" and len(mgr.setups()) == 2,
      "corrupt root data -> restored the 2 setups from the saved copy")

# not an object / wrong shape
for bad, label in (("[1,2,3]", "a JSON list"), ('{"foo": 1}', "an object without setups"), ("null", "null")):
    mgr = fresh(bad)
    check(mgr.data_status()["state"] == "recovered" and storage.backups()[-1]["raw"] == bad,
          "stored value is %s -> recovered, kept as backup" % label)

# ---- 2. damaged but readable data is repaired, original kept ------------------------------------
dmg = {"schema": 2, "items": [
    {"id": "f1", "type": "folder", "name": "F1", "parent": "f2", "modules": {}},
    {"id": "f2", "type": "folder", "name": "F2", "parent": "f1", "modules": {}},      # loop f1 <-> f2
    {"id": "s1", "type": "setup", "name": "S1", "parent": "f1", "modules": {}},
    {"id": "s1", "type": "setup", "name": "S1 dup", "parent": None, "modules": {}},   # duplicate id
    {"id": "s3", "type": "setup", "name": "S3", "parent": "gone", "modules": "junk"},  # bad parent, modules
    {"id": "s4", "type": "setup", "name": "S4", "parent": "s3", "modules": {"camera": 5}},  # parent is a setup
    "garbage"],
    "active": "nope"}
raw = json.dumps(dmg)
mgr = fresh(raw)
st = mgr.data_status()
check(st["state"] == "repaired", "damaged tree -> state repaired (%d issues)" % len(st["issues"]))
for line in st["issues"]:
    print("   ", line)
check(len(mgr.items) == 6, "no setup or folder dropped (garbage entry removed)")
check(len({i["id"] for i in mgr.items}) == 6, "ids unique after repair")
check(all(len(mgr.chain(i)) <= 3 for i in mgr.items), "no loop left")
check(mgr.get("S3")["parent"] is None and mgr.get("S4")["parent"] is None, "broken parents moved to top level")
check(mgr.active_id is None, "missing active setup cleared")
check(storage.backups()[-1]["raw"] == raw, "original text kept as backup before repair")
check(len(mgr.descendants("f1")) >= 1, "descendants() terminates")

# ---- 3. data from a newer tool is read-only ------------------------------------------------------
newer = json.dumps({"schema": 99, "items": [{"id": "x", "type": "setup", "name": "Future", "parent": None,
                                               "modules": {}}], "active": None, "future_field": [1]})
mgr = fresh(newer)
check(mgr.data_status()["read_only"], "schema 99 -> read-only")
raises(lambda: mgr.add_setup("Mine", capture=False), storage.ReadOnlyError, "edit refused in read-only mode")
check(rt.rootNode.sm_json == newer and len(mgr.items) == 1, "stored text untouched, memory rolled back")
check(mgr.apply("Future") == [], "activation still works read-only")

# ---- 4. outside change of sm_json is backed up before we overwrite it --------------------------------
mgr = fresh(good_raw)
rt.rootNode.sm_json = good_raw.replace('"A"', '"A by script"')
outside = rt.rootNode.sm_json
mgr.add_setup("C", capture=False)
check(storage.backups()[-1]["raw"] == outside, "text written by someone else is kept before overwrite")

# non-JSON value never reaches the scene
mgr = fresh(good_raw)
before = rt.rootNode.sm_json
mgr.get("A")["notes"] = object()
raises(lambda: mgr.commit(), ValueError, "commit with a non-JSON value", "cannot be stored")
check(rt.rootNode.sm_json == before and mgr.get("A")["notes"] == "", "scene untouched, memory reloaded")

# ---- 5. set_order / move -------------------------------------------------------------------------
mgr = fresh(good_raw)
F, A, B = mgr.get("F"), mgr.get("A"), mgr.get("B")
G = mgr.add_folder("G", parent=F["id"])
snap = json.dumps(mgr.data)
raises(lambda: mgr.set_order([(F["id"], G["id"]), (G["id"], F["id"])]), ValueError, "F in G in F", "inside itself")
raises(lambda: mgr.set_order([(F["id"], F["id"])]), ValueError, "F in F", "inside itself")
raises(lambda: mgr.set_order([(F["id"], G["id"])]), ValueError, "F into its own child G", "inside itself")
raises(lambda: mgr.set_order([(B["id"], A["id"])]), ValueError, "parent is a setup", "not a folder")
raises(lambda: mgr.set_order([(A["id"], "missing")]), ValueError, "parent missing", "not a folder")
raises(lambda: mgr.set_order([(A["id"], None), (A["id"], None)]), ValueError, "id twice", "twice")
raises(lambda: mgr.set_order([("bad",)]), ValueError, "malformed entry", "(id, parent_id)")
check(json.dumps(mgr.data) == snap, "tree unchanged after every refused set_order")
mgr.set_order([(B["id"], None), (A["id"], F["id"]), (F["id"], None), (G["id"], F["id"])])
check(mgr.get("A")["parent"] == F["id"] and mgr.items[0]["id"] == B["id"], "valid set_order applied")
order = [i["id"] for i in mgr.items]
mgr.set_order([(B["id"], G["id"])], reparent_only=True)
check(mgr.get("B")["parent"] == G["id"] and [i["id"] for i in mgr.items] == order, "reparent_only keeps the order")
raises(lambda: mgr.set_order([(F["id"], G["id"])], reparent_only=True), ValueError, "reparent_only checks loops too",
       "inside itself")
mgr.move("B", "F")
check(mgr.get("B")["parent"] == F["id"], "move by folder name stores the folder id")
raises(lambda: mgr.move("F", "G"), ValueError, "move folder into its child", "not inside")

# ---- 6. value validation -------------------------------------------------------------------------
mgr = fresh()
s = mgr.add_setup("V", capture=False)
sid = s["id"]
raises(lambda: mgr.set_values(sid, "output", {"width": -5}), ValueError, "width -5", "between 1 and 32768")
raises(lambda: mgr.set_values(sid, "output", {"width": 0}), ValueError, "width 0", "between")
raises(lambda: mgr.set_values(sid, "output", {"width": 99999}), ValueError, "width 99999", "between")
raises(lambda: mgr.set_values(sid, "output", {"width": "abc"}), ValueError, "width abc", "needs a number")
raises(lambda: mgr.set_values(sid, "output", {"width": 12.5}), ValueError, "width 12.5", "whole number")
raises(lambda: mgr.set_values(sid, "output", {"width": True}), ValueError, "width true", "needs a number")
raises(lambda: mgr.set_values(sid, "output", {"wdth": 100}), ValueError, "unknown prop", "no property 'wdth'")
raises(lambda: mgr.set_values(sid, "output", {"width": -5, "height": "x"}), ValueError, "two problems in one message", ";")
check("output" not in mgr.get(sid)["modules"], "nothing stored after refused edits")
mgr.set_values(sid, "output", {"width": "1920", "height": 1080.0, "save_file": "true"})
v = mgr.get(sid)["modules"]["output"]["values"]
check(v == {"width": 1920, "height": 1080, "save_file": True}, "normalised: %s" % v)
mgr.set_values(sid, "time", {"mode": "range", "start": 50})
raises(lambda: mgr.set_values(sid, "time", {"end": 10}), ValueError, "end before start", "before start")
raises(lambda: mgr.set_values(sid, "time", {"mode": "sometimes"}), ValueError, "unknown time mode", "must be one of")
raises(lambda: mgr.set_values(sid, "time", {"frames": "1,3,x"}), ValueError, "bad frame list", "frame list")
raises(lambda: mgr.set_values(sid, "sun", {"elevation": 500}), ValueError, "elevation 500", "between -90 and 90")
raises(lambda: mgr.set_values(sid, "sun", {"date": "2026-02-30"}), ValueError, "date 2026-02-30", "not a real date")
raises(lambda: mgr.set_values(sid, "sun", {"time": "25:00"}), ValueError, "time 25:00", "clock time")
mgr.set_values(sid, "sun", {"azimuth": -120, "position": "Angles"})
v = mgr.get(sid)["modules"]["sun"]["values"]
check(v["azimuth"] == 240 and v["position"] == "angles", "azimuth -120 -> 240, enum case fixed: %s" % v)
mgr.set_values(sid, "camera", {"camera": "CamB"})
check(mgr.get(sid)["modules"]["camera"]["values"]["camera"] == {"name": "CamB", "handle": None}, "camera name -> ref")
raises(lambda: mgr.set_values(sid, "lights", {"lights": {"Key": {"intensity": -1}}}), ValueError,
       "table cell checked", "lights key intensity")
raises(lambda: mgr.set_values(sid, "lights", {"lights": {"Key": {"color": [300, 0, 0]}}}), ValueError,
       "colour 300", "0-255")
mgr.set_values(sid, "lights", {"lights": {"Key": {"on": "off", "ref": {"name": "Key", "handle": 5}}, "Old": None}})
check(mgr.get(sid)["modules"]["lights"]["values"]["lights"]["Key"]["on"] is False, "table cell normalised, ref kept")
raises(lambda: mgr.set_values(sid, "notes", {"text": object()}), ValueError, "non-text note", "needs text")
raises(lambda: mgr.set_values(sid, "todo", {"items": [{"done": True}]}), ValueError, "todo without text", "text")
raises(lambda: mgr.set_values(sid, "output", ["width", 5]), ValueError, "values not an object", "must be")
raises(lambda: mgr.set_values(sid, "nosuch", {}), KeyError, "unknown module", "unknown module")

# ---- 7. bridge argument checks -------------------------------------------------------------------
def f_cmd(name, values=None, enabled=None):
    return name


raises(lambda: BV.check_call("set_module_values", f_cmd, {"name": "A", "valus": {}}), ValueError,
       "unknown argument", "It takes: name, values, enabled")
raises(lambda: BV.check_call("set_module_values", f_cmd, {}), ValueError, "missing argument", "missing argument name")
raises(lambda: BV.check_call("set_module_values", f_cmd, ["A"]), ValueError, "args a list", "must be an object")
raises(lambda: BV.check_call("set_module_values", f_cmd, {"name": "A", "values": [1]}), ValueError,
       "values a list", "must be an object")
raises(lambda: BV.check_call("x", f_cmd, {"name": {"a": 1}}), ValueError, "name an object", "must be text")
check(BV.check_call("x", f_cmd, {"name": "A", "enabled": "false"})["enabled"] is False, "bool from text")
check(BV.check_call("r", lambda names: 0, {"names": "Day"})["names"] == ["Day"], "single name wrapped in a list")
raises(lambda: BV.check_call("r", lambda names: 0, {"names": [1, 2]}), ValueError, "names of numbers", "list of names")
raises(lambda: BV.check_call("s", lambda azimuth: 0, {"azimuth": "north"}), ValueError, "azimuth text", "number")
raises(lambda: BV.check_call("s", lambda azimuth: 0, {"azimuth": float("nan")}), ValueError, "azimuth NaN", "finite")
raises(lambda: BV.check_call("m", lambda index=None: 0, {"index": 1.5}), ValueError, "index 1.5", "whole")

# ---- 8. Merge / XRef / import from .max -------------------------------------------------------------
# Scene "other.max" with 2 setups, saved: the helper carries its data.
other = fresh()
o_f = other.add_folder("Street")
other.add_setup("Dusk", parent=o_f["id"], capture=False)
other.add_setup("Noon", capture=False)
rt.maxFileName = "other.max"
transfer.on_pre_save()
other_raw = transfer.data_nodes()[0].sm_json
rt.maxFileName = ""

# This scene, with its own setups and its own helper.
mgr = fresh(good_raw)
transfer.on_pre_save()
own = transfer.data_nodes()[0]
transfer.on_pre_merge()
rt.fake_node(transfer.PREFIX + "deadbeef", other_raw)  # what File > Merge brings in
transfer.on_post_merge()
fold = mgr.get("Merged - other")
check(fold is not None and fold["type"] == "folder", "merge -> folder 'Merged - other'")
names = sorted(mgr.path(i) for i in mgr.descendants(fold["id"]))
check(names == ["Merged - other / Noon", "Merged - other / Street", "Merged - other / Street / Dusk"],
      "merged tree kept: %s" % names)
check(transfer.data_nodes() == [own], "merged helper deleted, own helper kept")
check(len(mgr.setups()) == 4 and mgr.get("A") is not None, "own setups untouched")
check(len({i["id"] for i in mgr.items}) == len(mgr.items), "merged ids renewed (no collisions)")

# corrupt helper from a merge: kept as backup, nothing imported
transfer.on_pre_merge()
rt.fake_node(transfer.PREFIX + "bad", "{not json")
n_before = len(mgr.items)
transfer.on_post_merge()
check(len(mgr.items) == n_before and storage.backups()[-1]["raw"] == "{not json", "unreadable merged data kept as backup")

# import from a .max file without merging objects
path = os.path.join(HOME, "other.max")
open(path, "w").write("x")
rt.fake_files[path] = {transfer.PREFIX + "deadbeef": other_raw, "Box001": None}
out = transfer.import_max_file(mgr, path)
check(out and out[0]["setups"] == 2 and mgr.get("Imported - other") is not None, "import_setups_from_max: %s" % out)
check(transfer.data_nodes() == [own] and rt.getNodeByName("Box001") is None, "only the data helper merged, then deleted")
rt.fake_files[path] = {"Box001": None}
raises(lambda: transfer.import_max_file(mgr, path), ValueError, "file without data", "no scene manager data")
raises(lambda: transfer.import_max_file(mgr, path + "x"), FileNotFoundError, "missing file", "no file")

# XRef Scene
x = rt.fake_xref("C:/x/other.max", other_raw)
check(transfer.xref_sources() == [{"index": 1, "file": "C:/x/other.max", "setups": ["Dusk", "Noon"]}],
      "list_xref_setups sees the xref'd setups")
transfer.import_xref(mgr, 1)
check(mgr.get("XRef - other") is not None, "import_xref_setups -> folder 'XRef - other'")

# first Save of an untitled scene: the name comes from the save in progress, not maxFileName (live test 2026-12-18)
src = fresh()
src.add_setup("Only", capture=False)
rt.maxFileName = ""
rt.callbacks = types.SimpleNamespace(notificationParam=lambda: [1, "F:/x/ds_source.max"])
transfer.on_pre_save()
untitled_raw = transfer.data_nodes()[0].sm_json
del rt.callbacks
mgr = fresh()
transfer.on_pre_merge()
rt.fake_node(transfer.PREFIX + "cafe", untitled_raw)
transfer.on_post_merge()
check(mgr.get("Merged - ds_source") is not None, "untitled first save -> folder named after the saved file")
p2 = os.path.join(HOME, "renamed_copy.max")
open(p2, "w").write("x")
rt.fake_files[p2] = {transfer.PREFIX + "cafe": untitled_raw}
transfer.import_max_file(mgr, p2)
check(mgr.get("Imported - renamed_copy") is not None, "import folder named after the file imported")

# deleting every setup removes the helper so it cannot come back with a later merge
mgr = fresh(good_raw)
transfer.on_pre_save()
for i in list(mgr.items):
    if mgr.get(i["id"]):
        mgr.delete(i["id"])
transfer.on_pre_save()
check(transfer.data_nodes() == [], "no setups -> no helper")

shutil.rmtree(HOME, ignore_errors=True)
print("\nFAILS: %d" % len(FAILS))
for f_ in FAILS:
    print("  " + f_)
sys.exit(1 if FAILS else 0)
