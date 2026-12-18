"""Stress-test fixes (2026-12-18): bridge activation is one undo step (bug 6), no false "changed" marks
from slashes / angle wrap / partial checklists (bug 8), {camera} and {project} tokens, and every IPC
channel the app page calls has a handler in the Electron main process.

Run outside Max:  python -m tests.test_fixes_undo_tokens
"""
import contextlib
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [os.path.join(HERE, "standin_m2"), ROOT]
os.environ["SCENE_MANAGER_HOME"] = tempfile.mkdtemp(prefix="smhome_")

import pymxs  # noqa: E402  (the stand-in)
from pymxs import runtime as rt  # noqa: E402

FAILS = []


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


# Record undo steps the way 3ds Max would see them.
UNDO = []


@contextlib.contextmanager
def _undo(on, label=""):
    UNDO.append((bool(on), label))
    yield


pymxs.undo = _undo

from scene_manager.core import registry, manager as M, tokens  # noqa: E402
from scene_manager.core.module_base import Prop, same_value, norm_path  # noqa: E402

registry.load_builtin()
cam_a = rt.add("CamA", "Targetcamera", "camera")
cam_b = rt.add("CamB", "Physical", "camera")
rt.viewport.setCamera(cam_a)
mgr = M.get_manager()

# ---- bug 6: the bridge's apply_setup (what Claude calls) is one undo step -----------------------
from scene_manager.bridge import commands  # noqa: E402

a = mgr.add_setup("A", keys=["camera"])
rt.viewport.setCamera(cam_b)
b = mgr.add_setup("B", keys=["camera"])
UNDO.clear()
r = commands.apply_setup("A")
check(r["applied"] == "A" and r["errors"] == [], "apply_setup returns its result inside the undo step: %s" % r)
check((True, "Claude: activate A") in UNDO, "apply_setup records one undo step: %s" % UNDO)
check(rt.viewport.getCamera() is cam_a, "apply_setup applied the camera")

# ---- {camera} ---------------------------------------------------------------------------------
nocam = mgr.add_setup("NoCam", capture=False)
mgr.apply("B")
check(mgr.context(nocam)["camera"] == "CamB", "{camera} without a Camera module = the viewport's camera")
check(mgr.context(a)["camera"] == "CamA", "{camera} = the setup's own camera")
cam_a.name = "CamA_renamed"
check(mgr.context(a)["camera"] == "CamA_renamed", "{camera} follows a renamed camera: %s" % mgr.context(a)["camera"])
cam_a.name = "CamA"
rt.viewport.setCamera(None)
check(mgr.context(nocam)["camera"] == "nocam", "{camera} = nocam only when there is no camera at all")

# ---- {project} --------------------------------------------------------------------------------
ctx = {"scene": "villa", "setup": "Dusk", "camera": "CamA", "project": "D:\\Jobs\\Villa"}
p1 = tokens.resolve("{project}/renders/{setup}.exr", ctx)
check(norm_path(p1) == norm_path("D:/Jobs/Villa/renders/Dusk.exr"), "{project} at the start = project folder: %s" % p1)
p2 = tokens.resolve("D:/out/{project}_{setup}.exr", ctx)
check(norm_path(p2) == norm_path("D:/out/Villa_Dusk.exr"), "{project} inside a file name = folder name: %s" % p2)
p3 = tokens.resolve("D:/out/{project}/{setup}.exr", ctx)
check(norm_path(p3) == norm_path("D:/out/Villa/Dusk.exr"), "{project} as a sub folder = folder name: %s" % p3)
p4 = tokens.resolve("{project}renders/x.exr", ctx)
check(norm_path(p4) == norm_path("D:/Jobs/Villa/renders/x.exr"), "{project} without a slash after it: %s" % p4)
check(":" not in p2[2:], "no drive letter in the middle of a path")

# ---- bug 8: false "changed" -------------------------------------------------------------------
path = Prop("path", "Output", "path")
check(same_value(path, "D:\\renders\\a.exr", "D:/renders/a.exr"), "path: / and \\ are the same")
check(same_value(path, "d:\\Renders\\A.EXR", "D:/renders/a.exr"), "path: case does not matter")
check(same_value(path, "", None) and same_value(path, None, ""), "path: empty and None are the same")
check(not same_value(path, "D:\\renders\\b.exr", "D:/renders/a.exr"), "path: another file differs")
check(tokens.matches("D:/renders/{setup}.exr", "D:\\renders\\Dusk.exr"), "token path matches with \\")

rot = Prop("rotation", "Rotation", "float", minimum=-360, maximum=360, decimals=1, suffix="\u00b0")
check(same_value(rot, 240.0, -120.0), "angle: -120 = 240")
check(same_value(rot, 0.0, 360.0) and same_value(rot, 359.97, 0.0), "angle: 360 = 0, 359.97 ~ 0")
check(not same_value(rot, 10.0, 20.0), "angle: 10 != 20")
elev = Prop("elevation", "Elevation", "float", minimum=-90, maximum=90, decimals=1, suffix="\u00b0")
check(not same_value(elev, 30.0, -330.0), "elevation (not a full turn) does not wrap")
inten = Prop("intensity", "Intensity", "float", decimals=2)
check(same_value(inten, 1.2000000476837, 1.2), "float: 32-bit read-back equals the stored value")
check(not same_value(inten, 1.25, 1.2), "float: a real change still differs")

checklist = Prop("effects", "Effects", "checklist")
check(same_value(checklist, {"Fog": True, "Aerial": False}, {"Fog": True}), "checklist: names not stored are ignored")
check(not same_value(checklist, {"Fog": False}, {"Fog": True}), "checklist: a stored name that differs")
check(not same_value(checklist, {}, {"Fog": True}), "checklist: a stored name missing in the scene")

env = registry.get("environment")
if env is not None:
    d = env.differs({"rotation": -120.0}, {"rotation": 240.0})
    check("rotation" not in d, "environment module: rotation -120 vs 240 not changed: %s" % d)
out = registry.get("output")
d = out.differs({"path": "D:/r/{setup}.exr", "width": 1920}, {"path": "D:\\r\\Dusk.exr", "width": 1920})
check(not d, "output module: token path with / not changed: %s" % d)
lights = registry.get("lights")
d = lights.differs({"lights": {"Key": {"on": True, "intensity": 1.5}}},
                   {"lights": {"Key": {"on": True, "intensity": 1.5000000596}}})
check(not d, "lights table: 32-bit intensity not changed: %s" % d)

# ---- Electron: every channel the page uses has a handler in main.cjs --------------------------
pre = open(os.path.join(ROOT, "app", "electron", "preload.cjs"), encoding="utf-8").read()
main = open(os.path.join(ROOT, "app", "electron", "main.cjs"), encoding="utf-8").read()
invoked = set(re.findall(r"ipcRenderer\.invoke\(\"(sm:[\w-]+)\"", pre))
sent = set(re.findall(r"ipcRenderer\.send\(\"(sm:[\w-]+)\"", pre))
handled = set(re.findall(r"ipcMain\.handle\(\"(sm:[\w-]+)\"", main))
listened = set(re.findall(r"ipcMain\.on\(\"(sm:[\w-]+)\"", main))
check("sm:pick-folder" in handled, "main.cjs handles sm:pick-folder (library Add folder)")
check(invoked <= handled, "every invoke has a handler, missing: %s" % sorted(invoked - handled))
check(sent <= listened | handled, "every send has a listener, missing: %s" % sorted(sent - listened - handled))

print("\nall passed" if not FAILS else "\n%d FAILED" % len(FAILS))
sys.exit(1 if FAILS else 0)
