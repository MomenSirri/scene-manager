"""Batch render and Frames against a pymxs stand-in. Run outside Max:  python tests/test_batch.py

Covers stress-test bugs 2 (same V-Ray raw name for every setup -> "File Exists" dialog hangs the batch;
no progress/cancel) and 7 (frames clamped, timeline stretched for good)."""
import os, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "standin_m4"), os.path.dirname(HERE)]
os.environ.setdefault("SCENE_MANAGER_HOME", tempfile.mkdtemp())
from pymxs import runtime as rt
from scene_manager.core import registry
registry.load_builtin()
from scene_manager.core.manager import SetupManager
from scene_manager.modules import time_range
from scene_manager.render import batch


def ok(c, msg):
    print(("PASS " if c else "FAIL ") + msg)
    if not c:
        ok.fails += 1
ok.fails = 0

tmp = tempfile.mkdtemp()
rt.add_element("VRayReflection", "Reflection")
r = rt.renderers.current
r.output_saveRawFile = True
raw = os.path.join(tmp, "sm_el", "T_raw.exr")
r.output_rawFileName = raw
rt._elmgr.files[0] = os.path.join(tmp, "sm_el", "T_refl.exr")

mgr = SetupManager()
mgr.capture_baseline()   # the raw/element paths now come from the baseline, as in the stress test
ids = []
for name in ("A", "B", "C"):
    s = mgr.add_setup(name)
    mgr.set_values(s["id"], "output", {"path": os.path.join(tmp, "{setup}.png"), "save_file": True})
    ids.append(s["id"])
same = mgr.add_setup("D")
mgr.set_values(same["id"], "output", {"path": os.path.join(tmp, "A.png"), "save_file": True})  # same as A
ids.append(same["id"])

# --- preflight sees the shared files
pre = batch.preflight(mgr, ids)
ok(all(any("V-Ray raw" in i for i in e.issues) for e in pre), "preflight flags the shared V-Ray raw path")
ok(any("Shared output path" in i for i in pre[0].issues), "preflight flags A and D sharing an output")

# --- blocking batch: every setup writes its own files, no dialog, paths restored
progress = []
res = batch.render_setups(mgr, ids, on_progress=lambda i, n, p: progress.append(i))
ok([st.split(" ")[0] for _, st in res] == ["ok"] * 4, "all four rendered: %s" % res)
written = [f for files in rt.rendered for f in files]
ok(len(written) == len(set(os.path.normcase(f) for f in written)) == 12,
   "12 distinct files, none overwritten: %d" % len(written))
ok(os.path.isfile(os.path.join(tmp, "sm_el", "T_raw_B.exr")), "raw file of B got the setup name")
ok(os.path.isfile(os.path.join(tmp, "A_D.png")), "D's main output renamed (it was A's)")
ok(r.output_rawFileName == raw and rt._elmgr.files[0].endswith("T_refl.exr"), "stored paths put back after each render")
ok("renamed" in res[1][1], "status says what was renamed: %s" % res[1][1])
ok(progress == [0, 1, 2, 3, 4], "progress callback per setup")
ok(rt.quiet is False, "quiet mode restored after the batch")

# --- a second run over existing files (from the run above) does not stop
rt.rendered.clear()
res = batch.render_setups(mgr, ids[:2])
ok(all(st.startswith("ok") for _, st in res), "re-render over existing files runs through (quiet mode)")

# --- skip existing
res = batch.render_setups(mgr, ids[:1], skip_existing=True)
ok(res[0][1].startswith("skipped"), "skip_existing skips a setup whose files all exist")

# --- cancel
rt.rendered.clear()
res = batch.render_setups(mgr, ids, should_cancel=lambda: len(rt.rendered) >= 3)
ok([st for _, st in res][-1] == "cancelled" and sum(st == "cancelled" for _, st in res) == 1,
   "cancel stops before the next setup: %s" % res)

# --- job API (no Qt app here: runs straight through)
rt.rendered.clear()
st = batch.start(mgr, ids[:3])
st = batch.status()
ok(st["state"] == "done" and st["done"] == 3 and st["total"] == 3, "job runs to the end: %s" % st)
ok(not batch.busy(), "not busy afterwards")
try:
    batch.start(mgr, [])
    ok(False, "empty job refused")
except ValueError:
    ok(True, "empty job refused")

# --- a failing setup does not stop the batch
orig = rt._quick_render
def boom():
    if len(rt.rendered) == 0 and not getattr(boom, "done", False):
        boom.done = True
        raise RuntimeError("renderer crashed")
    return orig()
rt._quick_render = boom
rt.rendered.clear()
res = batch.render_setups(mgr, ids[:3])
rt._quick_render = orig
ok(res[0][1].startswith("failed") and all(s.startswith("ok") for _, s in res[1:]), "one failure, the rest render: %s" % res)

# --- Frames: no clamping, timeline given back
tm = registry.get("time")
rt.anim_range = (0, 100)
tm.apply({"mode": "single", "frame": 150}, {})
ok(rt.anim_range == (0, 150), "single frame 150 widens the timeline to 0-150: %s" % (rt.anim_range,))
tm.apply({"mode": "range", "start": -20, "end": 40, "nth": 1}, {})
ok(rt.anim_range == (-20, 100), "range -20..40 -> timeline -20..100 (user's 0-100 + needed): %s" % (rt.anim_range,))
tm.apply({"mode": "single", "frame": 10}, {})
ok(rt.anim_range == (0, 100), "back to the user's timeline for a frame inside it: %s" % (rt.anim_range,))
rt.anim_range = (0, 300)  # user edits the timeline by hand
tm.apply({"mode": "single", "frame": 5}, {})
ok(rt.anim_range == (0, 300), "a hand-edited timeline becomes the user's range")
tm.apply({"mode": "active"}, {})
ok(rt.anim_range == (0, 300), "active segment keeps it")
for bad, why in (({"mode": "range", "start": 50, "end": 10, "nth": 1}, "end before start"),
                 ({"mode": "frames", "frames": "1,x"}, "bad frame list"),
                 ({"mode": "frames", "frames": "9-3"}, "backwards list range")):
    before = (rt.rendTimeType, rt.anim_range)
    try:
        tm.apply(bad, {})
        ok(False, why + " rejected")
    except ValueError as e:
        ok((rt.rendTimeType, rt.anim_range) == before, why + " rejected and nothing changed: %s" % e)
ok(time_range.parse_frames("1, 3;5-7") == [1, 3, 5, 6, 7], "frame list parse")

print("FAILS: %d" % ok.fails)
sys.exit(1 if ok.fails else 0)
