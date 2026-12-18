"""Render overrides regression tests (stress test 2026-12-18, bug 1). Run outside Max:
    python -m tests.test_render_override

Reproduces: V-Ray FileName props that are `undefined` were stored as null, and writing undefined back
threw "Unable to convert: undefined to type: FileName" on every activation; the fresh renderer instance
used for defaults was left to MAXScript's garbage collector."""
import os, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "standin_m4"), os.path.dirname(HERE)]
os.environ.setdefault("SCENE_MANAGER_HOME", tempfile.mkdtemp())
from pymxs import runtime as rt
from scene_manager.core import registry
registry.load_builtin()
from scene_manager.modules import render_override
from scene_manager.core.manager import SetupManager
from scene_manager.render import rprops


def ok(c, msg):
    print(("PASS " if c else "FAIL ") + msg)
    if not c:
        ok.fails += 1
ok.fails = 0

# The stand-in V-Ray gets the FileName props V-Ray really has, defaulting to "" like a fresh instance.
FILE_PROPS = ("adv_irradmap_loadFileName", "caustics_loadFileName", "lightcache_loadFileName",
              "photonMap_loadFileName", "adv_irradmap_autoSaveFileName", "lightcache_autoSaveFileName",
              "system_vrayLog_file")
rt.V_Ray_7.defaults.update({p: "" for p in FILE_PROPS})
rt.V_Ray_7.defaults["filter_on"] = True
rt.renderers.current = rt.V_Ray_7()

# Make the stand-in strict like MAXScript: undefined into a string (FileName) param throws.
_set = rt.setProperty
def strict_set(obj, name, v):
    if v is None and isinstance(rt.getProperty(obj, name), str):
        raise RuntimeError("Unable to convert: undefined to type: FileName")
    _set(obj, name, v)
rt.setProperty = strict_set

# Keep-alive: record what MAXScript was asked to root.
rooted = []
rt.execute = (lambda orig: lambda s: rooted if "SM_rendererDefaults" in s else orig(s))(rt.execute)
rt.append = lambda arr, v: arr.append(v)

r = rt.renderers.current
# A scene loaded from disk: the cache file props read back as undefined (what the stress test baseline held).
for p in FILE_PROPS[:4]:
    r.__dict__["_props"][p] = None
r.system_region_x = 17
r.filter_on = False
r.lightcache_autoSaveFileName = "D:/cache/lc.vrlmap"

ro = registry.get("render_override")
cap = ro.capture()
ov = cap["overrides"]
ok(ov == {"system_region_x": 17, "filter_on": False}, "capture keeps real overrides only: %s" % ov)
ok(not any(v is None for v in ov.values()), "no null values captured")
ok(not any(rprops.is_path_prop(p) for p in ov), "no file path props captured")
ok(len(rooted) == 1, "fresh defaults instance rooted in a MAXScript global (%d)" % len(rooted))
rprops.defaults(r)
ok(len(rooted) == 1, "defaults instance made once per class")

# Path heuristic
for p in FILE_PROPS + ("output_rawFileName", "gi_uhdcache_file", "lightcache_autoSaveFileName",
                       "photonMap_saveFileName", "system_memstats_path", "system_profiler_path"):
    ok(rprops.is_path_prop(p), "path prop: %s" % p)
for p in ("system_region_x", "filter_on", "gi_on", "lightcache_subdivs", "imageSampler_type_new",
          "options_displacement", "dmc_earlyTermination_amount",
          # real V-Ray 7 settings with "path"/"file" inside the name (seen live 2026-12-18)
          "dmc_pathSampler_type", "lightcache_pathguiding_on", "fileName_addDot", "output_fileOnly"):
    ok(not rprops.is_path_prop(p), "not a path prop: %s" % p)

# A setup / baseline saved by the old code (nulls and file paths in it) applies cleanly.
old = {"renderer": "vray", "overrides": {"system_region_x": 17, "filter_on": False,
                                         "adv_irradmap_loadFileName": None, "caustics_loadFileName": None,
                                         "lightcache_loadFileName": None, "photonMap_loadFileName": None,
                                         "lightcache_autoSaveFileName": "D:/old/lc.vrlmap"}}
rt.renderers.current = rt.V_Ray_7()
try:
    ro.apply(old, {})
    ok(True, "old data with null FileName props applies without error")
except Exception as e:
    ok(False, "old data apply raised: %s" % e)
r = rt.renderers.current
ok(r.system_region_x == 17 and r.filter_on is False, "real overrides applied")
ok(r.lightcache_autoSaveFileName == "", "stored file path not written back")
ok(ro.merge(old, {})["overrides"] == {"system_region_x": 17, "filter_on": False}, "merge drops nulls and paths")
ok(ro.differs(old, ro.capture()) == set(), "no false 'changed' from the dropped props")

# rprops.write never writes undefined
ok(rprops.write(r, ["lightcache_loadFileName"], None) == "lightcache_loadFileName", "write(None) is a no-op")

# One failing property does not stop the rest
def picky_set(obj, name, v):
    if str(name) == "filter_on":
        raise RuntimeError("-- read-only")
    strict_set(obj, name, v)
rt.setProperty = picky_set
rt.renderers.current = rt.V_Ray_7()
try:
    ro.apply({"renderer": "vray", "overrides": {"filter_on": False, "system_region_x": 40, "zz_missing": 1}}, {})
    ok(False, "partial failure should be reported")
except RuntimeError as e:
    ok("filter_on" in str(e) and "zz_missing" in str(e), "errors name the bad props: %s" % e)
ok(rt.renderers.current.system_region_x == 40, "other props still applied after a failure")
rt.setProperty = strict_set

# Overrides do not leak: setup A overrides, setup B without the module goes back to defaults.
rt.renderers.current = rt.V_Ray_7()
render_override._applied.clear()
mgr = SetupManager()
a = mgr.add_setup("A")
b = mgr.add_setup("B")
mgr.set_enabled(a["id"], "render_override", True)
mgr.set_values(a["id"], "render_override", {"renderer": "vray", "overrides": {"system_region_x": 5}})
mgr.set_enabled(b["id"], "render_override", False)
errs = mgr.apply(a["id"])
ok(not [e for e in errs if "Render overrides" in e], "setup A applies: %s" % errs)
ok(rt.renderers.current.system_region_x == 5, "setup A override set")
errs = mgr.apply(b["id"])
ok(not [e for e in errs if "Render overrides" in e], "setup B applies: %s" % errs)
ok(rt.renderers.current.system_region_x == 64, "setup B: A's override back to the default (%s)"
   % rt.renderers.current.system_region_x)

# Overrides fetched on another renderer are not applied and not compared.
rt.renderers.current = rt.CoronaRenderer()
render_override._applied.clear()
ro.apply({"renderer": "vray", "overrides": {"system_region_x": 5}}, {})
ok(not rt.isProperty(rt.renderers.current, "system_region_x"), "V-Ray overrides skipped on Corona")
ok(ro.differs({"renderer": "vray", "overrides": {"system_region_x": 5}}, ro.capture()) == {"renderer"},
   "only the renderer is flagged on Corona")

print("FAILS:", ok.fails)
sys.exit(1 if ok.fails else 0)
