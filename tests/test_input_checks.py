"""Input checks and import folders, stand-in test (no 3ds Max): python -m tests.test_input_checks

Covers the re-test of 2026-12-18: output path templates (#2), blank and long names (#3), one name in two
folders (#4), empty frame list (#7), missing HDRI / image files (#10), unknown layers (#11), preset import
keeping folders, and which app build the toolbar button starts (N2)."""
import json
import os
import sys
import tempfile
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "standin_m2"), os.path.dirname(HERE)]
HOME = tempfile.mkdtemp(prefix="smhome_")
os.environ["SCENE_MANAGER_HOME"] = HOME
sys.modules.setdefault("PySide6", types.ModuleType("PySide6"))

from pymxs import runtime as rt  # noqa: E402
from standin_m2_patch import patch  # noqa: E402

patch(rt)
from scene_manager.core import manager as M, storage, tokens, validate  # noqa: E402
from scene_manager.bridge import commands as C  # noqa: E402
from scene_manager.render import batch  # noqa: E402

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
        return None
    except Exception as e:
        check(False, "%s raised %s: %s" % (what, type(e).__name__, e))
        return None
    check(False, "%s did not raise" % what)


def fresh():
    rt.reset()
    patch(rt)
    storage._last_raw = None
    M._instance = None
    C.get_manager = M.get_manager
    return M.get_manager()


rt.cam = None
# a missing absolute path on this OS (Z:/ is absolute only on Windows)
Z = "Z:/" if os.name == "nt" else "/nonexistent_drive_z/"
mgr = fresh()
s = mgr.add_setup("Out", capture=False)
sid = s["id"]

# ---- 1. output path templates (#2) ---------------------------------------------------------------
for bad, why in (("C:/o/{.exr", "not closed"), ("C:/o/{unknown_token}.exr", "unknown token"),
                 ("C:/o/a<b>.exr", "characters"), ("C:/o/name?.png", "characters"), ("C:/o/a:b.png", "characters"),
                 ("C:/o/", "ends with a folder"), ("C:/o/render", "extension"), ("C:/o/x}.png", "not closed")):
    raises(lambda: mgr.set_values(sid, "output", {"path": bad}), validate.ValidationError, "output path %r refused" % bad, why)
check("path" not in ((mgr.get(sid)["modules"].get("output") or {}).get("values") or {}), "nothing stored after refusals")
for good in ("D:/r/{scene}/{setup}_v{version}.exr", "{project}/renders/{setup}.exr", "\\\\srv\\share\\{camera}.png",
             "renders/{setup}.exr", ""):
    try:
        mgr.set_values(sid, "output", {"path": good})
        check(True, "output path %r accepted" % good)
    except Exception as e:
        check(False, "output path %r refused: %s" % (good, e))
raises(lambda: mgr.set_values(sid, "output", {"path": "D:/r/{client}.exr"}), validate.ValidationError,
       "custom token unknown before it is defined", "unknown token {client}")
f = mgr.add_folder("Job")
mgr.set_values(f["id"], "output_builder", {"custom": {"client": "ACME"}})
mgr.set_values(sid, "output", {"path": "D:/r/{client}.exr"})
check(mgr.get(sid)["modules"]["output"]["values"]["path"] == "D:/r/{client}.exr", "custom token known once defined")
raises(lambda: mgr.set_values(sid, "render_elements", {"element_path": "D:/r/{setup}_{elem}.exr"}),
       validate.ValidationError, "element path with a typo token refused", "{elem}")
mgr.set_values(sid, "render_elements", {"element_path": "D:/r/{setup}_{element}.exr"})
check(True, "element path with {element} accepted")

# old data: a bad path stored before the check existed is reported by preflight and activation
s["modules"]["output"]["values"].update({"path": "C:/o/{.exr", "save_file": True})
pf = batch.preflight(mgr, [sid])[0]
check(any("not closed" in i for i in pf.issues), "preflight names the template problem: %s" % pf.issues)
s["modules"]["output"]["values"]["path"] = "C:/o/a<b>.exr"
pf = batch.preflight(mgr, [sid])[0]
check(any("characters" in i for i in pf.issues), "preflight flags < > (it did not before): %s" % pf.issues)
check(batch.render_one(mgr, s, set()).startswith("failed: "), "batch refuses to render into a bad path")
s["modules"]["output"]["values"]["path"] = ""

# ---- 2. names (#3) -------------------------------------------------------------------------------
for bad, why in (("", "empty"), ("   ", "empty"), ("x" * 101, "at most 100"), ("A / B", "/"), ("bad\x01", "control")):
    raises(lambda: mgr.update_item(sid, name=bad), ValueError, "rename to %r refused" % bad[:20], why)
check(mgr.get(sid)["name"] == "Out", "name unchanged after refusals")
raises(lambda: C.update_setup_info("Out", new_name="  "), ValueError, "bridge rename to blank refused", "empty")
raises(lambda: mgr.add_setup("   ", capture=False), ValueError, "new setup with a blank name refused", "empty")
raises(lambda: mgr.add_folder(""), ValueError, "new folder with an empty name refused", "empty")
mgr.update_item(sid, name="  Padded\tname  ")
check(mgr.get(sid)["name"] == "Padded name", "name trimmed, tab made a space: %r" % mgr.get(sid)["name"])
mgr.update_item(sid, name="x" * 100)
check(len(mgr.get(sid)["name"]) == 100, "100 characters allowed")
mgr.update_item(sid, name="Out")
# a blank name already in a scene is repaired on load
data = storage.empty()
data["items"] = [{"id": "a", "type": "setup", "name": "   ", "parent": None, "modules": {}}]
storage.sanitize(data)
check(data["items"][0]["name"] == "Setup 1", "blank stored name repaired on load: %r" % data["items"][0]["name"])

# ---- 3. one name in two folders (#4) ---------------------------------------------------------------
f1, f2 = mgr.add_folder("DupF1"), mgr.add_folder("DupF2")
d1 = mgr.add_setup("Dup", parent=f1["id"], capture=False)
mgr.set_values(d1["id"], "output", {"width": 111})
r = C.capture_setup("Dup", modules=["output"], folder="DupF2", thumbnail=False)
check(r.get("created") == "DupF2 / Dup", "capture_setup in another folder creates a new setup: %s" % r)
check(mgr.get(d1["id"])["modules"]["output"]["values"].get("width") == 111, "the setup in DupF1 is untouched")
raises(lambda: C.apply_setup("Dup"), KeyError, "bare name in two folders refused", "DupF1 / Dup")
raises(lambda: mgr.require("dup"), M.AmbiguousName, "lookup is case-insensitive and still ambiguous", "2 places")
check(mgr.get("DupF2 / Dup")["parent"] == f2["id"], "full path still works")
check(mgr.get("DupF2/Dup")["parent"] == f2["id"], "path without spaces works")
check(mgr.get(d1["id"]) is d1, "id lookup unaffected")
topdup = mgr.add_setup("Dup", capture=False)
check(mgr.get("Dup") is topdup, "a top-level name is a full path, so it wins over deeper twins")
mgr.delete(topdup["id"])
r = C.capture_setup("Dup", modules=["output"], folder="DupF2", thumbnail=False)
check(r.get("updated") == "DupF2 / Dup", "second capture in DupF2 updates that one: %s" % r)
r = C.capture_setup("Shot", modules=["output"], folder="Street / Dusk", thumbnail=False)
check(r.get("created") == "Street / Dusk / Shot", "capture into a new nested folder path: %s" % r)
from scene_manager.bridge import commands_ui as U  # noqa: E402
st = U.ui_state()
twins = [i for i in st["items"] if i["name"] == "Dup"]
check(len(twins) == 2 and all(i.get("same_name") for i in twins), "ui_state marks both twins: %s" % [i.get("same_name") for i in twins])
check(not any(i.get("same_name") for i in st["items"] if i["name"] == "Out"), "unique names not marked")

# ---- 4. frames, files, layers (#7, #10, #11) ---------------------------------------------------------
raises(lambda: mgr.set_values(sid, "time", {"mode": "frames", "frames": ""}), validate.ValidationError,
       "empty frame list refused", "frame list is empty")
mgr.set_values(sid, "time", {"mode": "frames", "frames": "1,3,5-12"})
raises(lambda: mgr.set_values(sid, "time", {"frames": "  "}), validate.ValidationError, "clearing the list in frames mode refused", "empty")
mgr.set_values(sid, "time", {"mode": "single"})
mgr.set_values(sid, "time", {"frames": ""})
check(True, "empty list allowed when the type is not frames")
raises(lambda: mgr.set_values(sid, "environment", {"mode": "hdri", "hdri": Z + "does/not/exist.hdr"}),
       validate.ValidationError, "missing HDRI refused", "file not found")
raises(lambda: mgr.set_values(sid, "viewport_bg", {"image": Z + "missing.png"}), validate.ValidationError,
       "missing viewport image refused", "file not found")
raises(lambda: mgr.set_values(sid, "dome", {"hdri": Z + "x.hdr"}), validate.ValidationError, "missing dome HDRI refused", "x.hdr")
real = os.path.join(HOME, "sky.hdr")
open(real, "wb").close()
mgr.set_values(sid, "environment", {"hdri": real})
check(True, "existing HDRI accepted")
mgr.set_values(sid, "environment", {"hdri": ""})
check(True, "clearing the HDRI accepted")
rt.LayerManager.newLayerFromName("L_A")
raises(lambda: mgr.set_values(sid, "layers", {"layers": {"NoSuchLayer": {"on": False}}}), validate.ValidationError,
       "unknown layer refused", "NoSuchLayer")
mgr.set_values(sid, "layers", {"layers": {"L_A": {"on": False}}})
check(True, "known layer accepted")
mgr.set_values(sid, "layers", {"layers": {"Gone": None}})
check(True, "removing a row of a layer that no longer exists is allowed")

# ---- 5. preset export / import keeps folders --------------------------------------------------------
mgr = fresh()
top = mgr.add_folder("Exterior")
sub = mgr.add_folder("Dusk", parent=top["id"])
mgr.set_values(sub["id"], "output", {"width": 640})
mgr.add_setup("Cam A", parent=sub["id"], capture=False)
mgr.add_setup("Cam B", parent=top["id"], capture=False)
mgr.add_setup("Loose", capture=False)
preset = os.path.join(HOME, "p.smsetups.json")
n = mgr.export_items([top["id"], "Loose"], preset)
check(n == 3, "exported 3 setups")
mgr = fresh()
added = mgr.import_items(preset)
paths = sorted(mgr.path(i) for i in added)
check(paths == ["Exterior / Cam B", "Exterior / Dusk / Cam A", "Loose"], "import recreates folders: %s" % paths)
check(mgr.effective(mgr.get("Exterior / Dusk / Cam A"))["output"]["width"] == 640, "inherited value baked in")
again = mgr.import_items(preset)
check(sorted(mgr.path(i) for i in again) == ["Exterior / Cam B 2", "Exterior / Dusk / Cam A 2", "Loose 2"],
      "a second import reuses the folders and numbers the names")
lib = mgr.add_folder("Library")
put = mgr.import_items(preset, parent=lib["id"])
check(sorted(mgr.path(i) for i in put)[0] == "Library / Exterior / Cam B", "import below a chosen folder")
from scene_manager.bridge import commands_data as CD  # noqa: E402
CD.get_manager = M.get_manager
r = CD.import_setups(preset, folder="New / Place")
check(sorted(r["imported"])[0] == "New / Place / Exterior / Cam B", "bridge import into a folder path that does not exist yet: %s" % r)
with open(preset, "w") as fh:
    json.dump({"setups": [{"name": "  ", "folder": "", "modules": {}}]}, fh)
check(mgr.path(mgr.import_items(preset)[0]) == "Imported", "blank name in a preset becomes 'Imported'")
with open(preset, "w") as fh:
    json.dump([1, 2], fh)
raises(lambda: mgr.import_items(preset), ValueError, "a JSON file that is not a preset is refused", "not a Scene Manager preset")

# ---- 6. which app build the toolbar starts (N2) ---------------------------------------------------
import pathlib  # noqa: E402
from scene_manager import app_launcher as A  # noqa: E402
rel = pathlib.Path(tempfile.mkdtemp(prefix="smrel_"))
A.ZIP, A.UNPACKED = rel / "SceneManager-win.zip", rel / "win-unpacked"
check(A.which_build()["source"] is None, "no build -> none")
(rel / "SceneManager-win.zip.001").write_bytes(b"x")
check(A.which_build()["source"] == "zip", "only the zip -> zip")
(rel / "win-unpacked" / "resources").mkdir(parents=True)
(rel / "win-unpacked" / A.EXE_NAME).write_bytes(b"exe")
old = time.time() - 3600
os.utime(rel / "win-unpacked" / A.EXE_NAME, (old, old))
asar = rel / "win-unpacked" / "resources" / "app.asar"
asar.write_bytes(b"a")
os.utime(asar, (old, old))
check(A.which_build()["source"] == "zip", "older win-unpacked -> still the zip")
os.utime(asar, None)
pick = A.which_build()
check(pick["source"] == "unpacked" and pick["exe"].endswith(A.EXE_NAME), "rebuilt win-unpacked is newer -> it starts: %s" % pick)
check(A._app_exe() == pick["exe"], "_app_exe runs win-unpacked in place (no unpack)")

print("\nFAILS: %d" % len(FAILS))
for f_ in FAILS:
    print("  " + f_)
sys.exit(1 if FAILS else 0)
