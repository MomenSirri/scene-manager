"""Live check of the render-override fix (stress test bug 1) through the Scene Manager bridge.
Run on the PC with Max open:  python tests\\live\\render_override_live.py
It swaps in fresh V-Ray / Arnold renderer instances, tests, then puts the scene's own renderer back.
Nothing in the scene, the setups or the .max file is changed."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bridge_client import Bridge

CODE = r'''
import importlib, traceback
from pymxs import runtime as rt
import scene_manager.render.rprops as rprops
import scene_manager.env.renderers as renderers
import scene_manager.modules.render_override as ro_mod
import scene_manager.modules.env_override as eo_mod
for m in (rprops, renderers, ro_mod, eo_mod):
    importlib.reload(m)
try:
    import scene_manager.bridge.commands_env as ce
    importlib.reload(ce)
except Exception:
    pass
from scene_manager.core import registry
out = {"steps": []}
def step(name, ok, info=None):
    out["steps"].append({"name": name, "ok": bool(ok), "info": info})
orig = rt.renderers.current
out["orig_renderer"] = str(rt.classOf(orig))
try:
    try:
        rt.renderSceneDialog.close()
    except Exception:
        pass
    classes = rprops.renderer_classes()
    out["installed"] = {k: str(v) for k, v in classes.items()}
    ro = registry.get("render_override")
    step("registry has the new module", hasattr(ro_mod, "clean") and type(ro).__module__ == ro_mod.__name__)
    if "vray" in classes:
        rt.renderers.current = classes["vray"]()
        r = rt.renderers.current
        names = [str(p) for p in rt.getPropNames(r)]
        paths = [n for n in names if rprops.is_path_prop(n)]
        raw = {}
        for n in paths:
            try:
                raw[n] = repr(rt.getProperty(r, rt.Name(n)))[:60]
            except Exception as e:
                raw[n] = "ERR %s" % e
        out["vray_path_props"] = raw
        # names the heuristic treats as paths but are not: review by eye
        rt.setProperty(r, rt.Name("system_region_x"), 17)
        rt.setProperty(r, rt.Name("filter_on"), False)
        cap = ro.capture()
        ov = cap["overrides"]
        step("capture: no nulls, no paths", not [p for p, v in ov.items() if v is None or rprops.is_path_prop(p)], ov)
        step("capture has the two overrides", ov.get("system_region_x") == 17 and ov.get("filter_on") is False, ov)
        try:
            n = rt.execute("SM_rendererDefaults.count")
        except Exception as e:
            n = "ERR %s" % e
        step("defaults instance rooted in SM_rendererDefaults", isinstance(n, int) and n >= 1, n)
        # stored data from the old code (what the stress-test baseline held)
        old = {"renderer": "vray", "overrides": {"system_region_x": 23, "filter_on": False,
               "adv_irradmap_loadFileName": None, "caustics_loadFileName": None,
               "lightcache_loadFileName": None, "photonMap_loadFileName": None}}
        rt.renderers.current = classes["vray"]()
        try:
            ro.apply(old, {})
            step("old data with null FileName props applies", True)
        except Exception as e:
            step("old data with null FileName props applies", False, str(e))
        r = rt.renderers.current
        step("override values set", rt.getProperty(r, rt.Name("system_region_x")) == 23, rt.getProperty(r, rt.Name("system_region_x")))
        # the old failure, directly: undefined into a FileName prop
        try:
            rt.setProperty(r, rt.Name("lightcache_loadFileName"), None)
            step("raw undefined into FileName (old code path)", True, "Max accepted it")
        except Exception as e:
            step("raw undefined into FileName throws in Max (the original bug)", True, str(e)[:120])
        step("rprops.write(None) is a no-op", rprops.write(r, ["lightcache_loadFileName"], None) == "lightcache_loadFileName")
        # leak: a setup without overrides puts them back
        ro.reset()
        d = rprops.defaults(r)
        step("reset puts system_region_x back to default", rt.getProperty(r, rt.Name("system_region_x")) == d.get("system_region_x"),
             [rt.getProperty(r, rt.Name("system_region_x")), d.get("system_region_x")])
        # make more fresh instances + garbage collect: the crash trigger in the stress test
        for i in range(3):
            rt.renderers.current = classes["vray"]()
            ro.capture()
        rt.renderers.current = orig
        rt.execute("gc light:true")
        rt.execute("gc()")
        step("gc() after captures: Max still alive", True)
    if "arnold" in classes:
        rt.renderers.current = classes["arnold"]()
        eo = registry.get("env_override")
        try:
            eo.apply({"gi_on": True, "gi_hdri": "C:/nope/x.hdr", "refl_on": True, "refl_hdri": "C:/nope/y.hdr"}, {})
            step("Arnold: GI/refl override is a no-op, no error", True)
        except Exception as e:
            step("Arnold: GI/refl override is a no-op, no error", False, str(e))
        step("Arnold: no false 'changed'", eo.differs({"gi_on": True, "gi_hdri": "x"}, eo.capture()) == set())
except Exception:
    out["error"] = traceback.format_exc()
finally:
    rt.renderers.current = orig
    out["restored"] = str(rt.classOf(rt.renderers.current)) == out["orig_renderer"]
result = out
'''

b = Bridge().connect()
res = b.py(CODE)
print(json.dumps(res, indent=1))
bad = [s for s in res.get("steps", []) if not s["ok"]]
print("\nFAILED:" if bad or res.get("error") else "\nALL OK", [s["name"] for s in bad], res.get("error", ""))
