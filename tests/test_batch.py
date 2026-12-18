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
# V-Ray frame buffer on (the default): the element files come as V-Ray channels, switched on per render
progress = []
res = batch.render_setups(mgr, ids, on_progress=lambda i, n, p: progress.append(i))
ok([st.split(" ")[0] for _, st in res] == ["ok"] * 4, "all four rendered: %s" % res)
written = [f for files in rt.rendered for f in files]
ok(len(written) == len(set(os.path.normcase(f) for f in written)) == 4 * 5,
   "20 distinct files (main, raw, 3 channels each), none overwritten: %d" % len(written))
ok(os.path.isfile(os.path.join(tmp, "sm_el", "T_raw_B.0000.exr")), "raw file of B got the setup name (V-Ray adds .0000)")
ok(os.path.isfile(os.path.join(tmp, "sm_el", "B.Reflection.0000.exr")),
   "element of B written as a V-Ray channel next to the element file, named after B's output")
ok(os.path.isfile(os.path.join(tmp, "A_D.png")), "D's main output renamed (it was A's)")
ok(r.output_rawFileName == raw and rt._elmgr.files[0].endswith("T_refl.exr"), "stored paths put back after each render")
ok(r.output_splitgbuffer is False and r.output_splitfilename == "", "channels switched off again after each render")
ok(r.output_splitbitmap is not None, "split bitmap armed (V-Ray writes no channels without it)")
ok("renamed" in res[1][1], "status says what was renamed: %s" % res[1][1])
ok(progress == [0, 1, 2, 3, 4], "progress callback per setup")
ok(rt.quiet is False, "quiet mode restored after the batch")

# --- a second batch keeps every file of the first one (the re-test bug) and needs no dialog
before = {f: os.path.getmtime(f) for f in written}
rt.rendered.clear()
res = batch.render_setups(mgr, ids[:2])
ok(all(st.startswith("ok") for _, st in res) and not any("dialog" in st for _, st in res),
   "second batch runs, no dialog: %s" % res)
new = [f for files in rt.rendered for f in files]
ok(not set(map(os.path.normcase, new)) & set(map(os.path.normcase, written)), "second batch wrote only new names")
ok(all(os.path.getmtime(f) == t for f, t in before.items()), "first batch's files untouched")
ok(os.path.isfile(os.path.join(tmp, "A_2.png")) and os.path.isfile(os.path.join(tmp, "sm_el", "T_raw_2.0000.exr")),
   "next free names: A_2.png, T_raw_2.0000.exr")
ok("existing files kept" in res[0][1], "status says the old files were kept: %s" % res[0][1])

# --- overwrite on request: same names again, V-Ray's dialog answered by the watcher
rt.rendered.clear()
res = batch.render_setups(mgr, ids[:1], existing="overwrite")
ok(res[0][1].startswith("ok") and os.path.normcase(rt.rendered[0][0]) == os.path.normcase(os.path.join(tmp, "A.png")),
   "existing='overwrite' renders onto A.png: %s" % res)
try:
    batch.render_setups(mgr, ids[:1], existing="replace-all")
    ok(False, "unknown existing policy refused")
except ValueError:
    ok(True, "unknown existing policy refused")

# --- skip existing (frame-numbered and channel files count as existing)
res = batch.render_setups(mgr, ids[:1], skip_existing=True)
ok(res[0][1].startswith("skipped"), "skip_existing skips a setup whose files all exist: %s" % res)
res = batch.render_setups(mgr, ids[:1], existing="skip")
ok(res[0][1].startswith("skipped"), "existing='skip' too")

# --- frame buffer off: 3ds Max writes each element under its own name, no channels expected
r.output_on = False
rt.rendered.clear()
res = batch.render_setups(mgr, ids[2:3])
files = rt.rendered[0]
ok(res[0][1].startswith("ok") and any(f.endswith(("T_refl.exr", "T_refl_2.exr")) for f in files)
   and not any(".Reflection." in f for f in files), "VFB off: element file by its own name: %s %s" % (res, files))
ok("not written" not in res[0][1], "VFB off: no raw/channel file expected (V-Ray writes none): %s" % res)
r.output_on = True

# --- channels the user switched on, in per-channel folders
r.output_separateFolders = True
r.output_splitbitmap = None
for i in ids[:2]:
    mgr.set_values(i, "render_elements", {"vray_split": True, "vray_split_path": os.path.join(tmp, "ch", "beauty.exr")})
rt.rendered.clear()
res = batch.render_setups(mgr, ids[:2])
ok(all(st.startswith("ok") for _, st in res), "separate folders: written and found: %s" % res)
ok(os.path.isfile(os.path.join(tmp, "ch", "Reflection", "beauty.Reflection.0000.exr"))
   and os.path.isfile(os.path.join(tmp, "ch", "Reflection", "beauty_B.Reflection.0000.exr")),
   "second setup's channels renamed inside the channel folders")
rt.rendered.clear()
res = batch.render_setups(mgr, ids[:1])
ok(any("beauty_2.Reflection" in f for f in rt.rendered[0]), "existing channel files (in sub folders) kept: %s" % rt.rendered[0])
for i in ids[:2]:
    mgr.set_values(i, "render_elements", {"vray_split": False})
r.output_splitgbuffer, r.output_separateFolders, r.output_splitfilename = False, False, ""

# --- the module arms V-Ray channels when a setup switches them on
from scene_manager.modules import render_elements as rel
r.output_splitbitmap = None
registry.get("render_elements").apply({"vray_split": True, "vray_split_path": os.path.join(tmp, "m", "s.exr")}, mgr.context(mgr.get(ids[0])))
ok(r.output_splitgbuffer is True and r.output_splitbitmap is not None, "render_elements module arms the split bitmap")
r.output_splitgbuffer = False

# --- which existing files belong to a path
fam = os.path.join(tmp, "fam"); os.makedirs(fam)
for n in ("v.png", "v0001.png", "v.0001.png", "v.RGB_color.0000.png", "v_2.png", "view.png", "v.exr"):
    open(os.path.join(fam, n), "w").write("x")
got = sorted(os.path.basename(f) for f in batch.family(os.path.join(fam, "v.png")))
ok(got == ["v.0001.png", "v.RGB_color.0000.png", "v.png", "v0001.png"], "family of v.png: %s" % got)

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
