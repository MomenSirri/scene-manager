"""Live check of the batch fix (render elements not written; a second batch overwrote the first) with V-Ray.
Run on the PC with 3ds Max open and the Scene Manager bridge running:
    python F:\\scene-manager\\tests\\live\\io8tuc\\live_batch_v3.py
1. saves a COPY of the open scene to results_v3 (the open file keeps its name),
2. loads the new batch.py / render_elements.py / commands_batch.py from io8tuc\\code into the running Max
   (memory only), builds a tiny V-Ray scene, renders 64x36 setups as batch jobs into %TEMP%\\sm_batch_v3,
3. loads the installed modules back and reopens the user's file (the backup copy if it was unsaved).
Writes F:\\scene-manager\\tests\\live\\results_v3\\live_batch_v3.json and prints PASS/FAIL lines."""
import json, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
from bridge_client import Bridge
import probe_elements as P

CODE = os.path.join(HERE, "code")  # copies of render/batch.py, modules/render_elements.py, bridge/commands_batch.py
OUT = os.path.join(os.environ["TEMP"], "sm_batch_v3")

LOAD = r'''
import importlib.util, sys, os
def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec); sys.modules[name] = m; spec.loader.exec_module(m); return m
D = %r
import scene_manager.render as R, scene_manager.modules as M
M.render_elements = _load("scene_manager.modules.render_elements", os.path.join(D, "render_elements.py"))
R.batch = _load("scene_manager.render.batch", os.path.join(D, "batch.py"))
cb = _load("scene_manager.bridge.commands_batch", os.path.join(D, "commands_batch.py"))
from scene_manager.bridge import commands
commands.COMMANDS.update(cb.COMMANDS)
from scene_manager.core import registry
result = {"batch": R.batch.__file__, "module": type(registry.get("render_elements")).__module__,
          "has_arm": hasattr(M.render_elements, "arm_split")}
''' % CODE

SETUPS = r'''
import os, shutil, builtins
OUT = %r
shutil.rmtree(OUT, ignore_errors=True); os.makedirs(OUT)
o = OUT.replace("\\", "/")
r = rt.renderers.current
rt.setProperty(r, rt.Name("progressive_max_render_time"), 0.02)
rt.setProperty(r, rt.Name("gi_on"), False)
rt.setProperty(r, rt.Name("output_splitgbuffer"), False)
rt.setProperty(r, rt.Name("output_on"), True)
f = sm.add_folder("zz_v3")
ids = []
for n in ("A", "B", "C"):
    s = sm.add_setup(n, parent=f["id"])
    sm.set_values(s["id"], "output", {"width": 64, "height": 36, "pixel_aspect": 1.0, "save_file": True,
                                      "path": o + "/{setup}.png"})
    sm.set_values(s["id"], "time", {"mode": "single", "frame": 0})
    # same raw file for every setup (PR 6 rename) + element files from a template
    sm.set_values(s["id"], "render_elements", {"active": True, "element_path": o + "/el/{setup}_{element}.exr",
                                               "vray_raw": True, "vray_raw_path": o + "/raw/shared_raw.exr",
                                               "vray_split": False})
    ids.append(s["id"])
builtins._v3 = {"folder": f["id"], "ids": ids}
result = builtins._v3
''' % OUT

LIST = r'''
import os
OUT = %r
out = {}
for root, _, files in os.walk(OUT):
    for x in files:
        p = os.path.join(root, x)
        out[os.path.relpath(p, OUT).replace("\\", "/")] = round(os.path.getmtime(p), 3)
r = rt.renderers.current
def g(n):
    try: return str(rt.getProperty(r, rt.Name(n)))
    except Exception as e: return "ERR %%s" %% e
result = {"files": out, "split_on": g("output_splitgbuffer"), "split_name": g("output_splitfilename"),
          "raw_name": g("output_rawFileName"), "bitmap": g("output_splitbitmap"),
          "quiet": bool(rt.GetQuietMode())}
''' % OUT

SET = r'''
import builtins
ids = builtins._v3["ids"]
%s
result = True
'''

RESTORE = r'''
import importlib.util, sys, os
def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec); sys.modules[name] = m; spec.loader.exec_module(m); return m
import scene_manager, scene_manager.render as R, scene_manager.modules as M
P = os.path.dirname(scene_manager.__file__)
M.render_elements = _load("scene_manager.modules.render_elements", os.path.join(P, "modules", "render_elements.py"))
R.batch = _load("scene_manager.render.batch", os.path.join(P, "render", "batch.py"))
cb = _load("scene_manager.bridge.commands_batch", os.path.join(P, "bridge", "commands_batch.py"))
from scene_manager.bridge import commands
commands.COMMANDS.update(cb.COMMANDS)
result = R.batch.__file__
'''

checks = []


def check(name, cond, detail=""):
    checks.append({"name": name, "pass": bool(cond), "detail": detail})
    print(("PASS " if cond else "FAIL ") + name + ("  -- " + str(detail)[:400] if detail else ""))


def job(b, ids, **kw):
    st = b.call("ui_batch_start", ids=ids, **kw)
    t0 = time.time()
    while st.get("state") == "running" and time.time() - t0 < 300:
        time.sleep(0.4)
        st = b.call("ui_batch_status")
    return st


def main():
    b = Bridge(timeout=900).connect()
    res = {"time": time.strftime("%Y-%m-%d %H:%M:%S")}
    res["backup"] = b.py(P.BACKUP)
    print("backup:", res["backup"])
    if not res["backup"]["backup_ok"]:
        print("Backup failed, stopping before touching the scene.")
        return
    try:
        res["build"] = b.py(P.BUILD)
        res["load"] = b.py(LOAD)
        print("load:", res["load"])
        ids = b.py(SETUPS)["ids"]

        # 1. first batch: elements must be written (as V-Ray channels, frame buffer on), raw renamed per setup
        st1 = job(b, ids); l1 = b.py(LIST); res["batch1"] = [st1, l1]
        f1 = l1["files"]
        check("batch 1: 3 setups ok, nothing missing, no dialog",
              st1["state"] == "done" and all(x["status"].startswith("ok") and "not written" not in x["status"]
                                             and "dialog" not in x["status"] for x in st1["results"]), st1["results"])
        for n in ("A", "B", "C"):
            check("batch 1: %s main image" % n, "%s.png" % n in f1)
            for el in ("VRayReflection", "VRayLightSelect", "VRayDenoiser"):
                check("batch 1: %s element %s written" % (n, el), "el/%s.%s.0000.exr" % (n, el) in f1)
        check("batch 1: raw renamed per setup (PR 6)", {"raw/shared_raw.0000.exr", "raw/shared_raw_B.0000.exr",
                                                     "raw/shared_raw_C.0000.exr"} <= set(f1), sorted(f1))
        check("batch 1: channels switched off again, stored raw name back",
              l1["split_on"].lower() == "false" and l1["raw_name"].replace("\\", "/").endswith("raw/shared_raw.exr"), l1)
        check("batch 1: quiet mode back off", l1["quiet"] is False)

        # 2. second batch over the same names: nothing of batch 1 overwritten, no dialog
        time.sleep(1.5)
        st2 = job(b, ids); l2 = b.py(LIST); res["batch2"] = [st2, l2]
        f2 = l2["files"]
        check("batch 2: ok, no dialog", st2["state"] == "done" and all(x["status"].startswith("ok") and "dialog" not in x["status"]
                                                                      for x in st2["results"]), st2["results"])
        check("batch 2: every file of batch 1 untouched", all(f2.get(k) == v for k, v in f1.items()),
              [k for k, v in f1.items() if f2.get(k) != v])
        new2 = sorted(set(f2) - set(f1))
        check("batch 2: new names (A_2.png, el/A_2.VRayReflection.0000.exr, raw/shared_raw_2.0000.exr)",
              {"A_2.png", "el/A_2.VRayReflection.0000.exr", "raw/shared_raw_2.0000.exr"} <= set(new2), new2)

        # 3. overwrite on request: same names as batch 1, V-Ray's dialog answered by the watcher
        time.sleep(1.5)
        st3 = job(b, ids[:1], existing="overwrite"); l3 = b.py(LIST); res["batch3"] = [st3, l3]
        f3 = l3["files"]
        check("batch 3 (overwrite): A ok", st3["results"][0]["status"].startswith("ok"), st3["results"])
        check("batch 3 (overwrite): A.png and A's channels replaced",
              f3["A.png"] > f1["A.png"] and f3["el/A.VRayReflection.0000.exr"] > f1["el/A.VRayReflection.0000.exr"])
        check("batch 3 (overwrite): no new names", not (set(f3) - set(f2)), sorted(set(f3) - set(f2)))

        # 4. skip: all files exist -> skipped
        st4 = job(b, ids[:1], existing="skip"); res["batch4"] = st4
        check("batch 4 (skip): A skipped", st4["results"][0]["status"].startswith("skipped"), st4["results"])

        # 5. channels switched on by the setup, per-channel folders (module arms output_splitbitmap)
        b.py(SET % ('sm.set_values(ids[2], "render_elements", {"vray_split": True, "vray_split_path": %r})\n'
                    'rt.setProperty(rt.renderers.current, rt.Name("output_separateFolders"), True)'
                    % (OUT.replace("\\", "/") + "/ch/beauty.exr")))
        st5 = job(b, ids[2:3]); l5 = b.py(LIST); res["batch5"] = [st5, l5]
        check("batch 5 (user channels, separate folders): C ok", st5["results"][0]["status"] == "ok"
              or st5["results"][0]["status"].startswith("ok ("), st5["results"])
        check("batch 5: ch/VRayReflection/beauty.VRayReflection.0000.exr", "ch/VRayReflection/beauty.VRayReflection.0000.exr" in l5["files"],
              sorted(k for k in l5["files"] if k.startswith("ch/")))
        b.py(SET % 'rt.setProperty(rt.renderers.current, rt.Name("output_separateFolders"), False)\n'
                   'sm.set_values(ids[2], "render_elements", {"vray_split": False})')

        # 6. V-Ray frame buffer off: 3ds Max writes each element under its own name
        b.py(SET % 'rt.setProperty(rt.renderers.current, rt.Name("output_on"), False)')
        st6 = job(b, ids[1:2]); l6 = b.py(LIST); res["batch6"] = [st6, l6]
        b.py(SET % 'rt.setProperty(rt.renderers.current, rt.Name("output_on"), True)')
        new6 = sorted(set(l6["files"]) - set(l5["files"]))
        check("batch 6 (VFB off): B ok, Max element files by their own names",
              st6["results"][0]["status"].startswith("ok") and any(k.startswith("el/B") and "_VRayReflection" in k for k in new6),
              [st6["results"], new6])
    except Exception as e:
        res["error"] = "%s: %s" % (type(e).__name__, e)
        res["traceback"] = getattr(e, "tb", "")
        print("ERROR", res["error"], res["traceback"])
    finally:
        try:
            res["restore_modules"] = b.py(RESTORE)
        except Exception as e:
            res["restore_error"] = str(e)
        orig, back = res["backup"]["file"], res["backup"]["backup"]
        target = orig if (orig and not res["backup"]["dirty"]) else back
        b.py("rt.loadMaxFile(%r, quiet=True)\nsm.reload()\nresult = 1" % target)
        res["reopened"] = target
        res["checks"] = checks
        with open(os.path.join(P.RESULTS, "live_batch_v3.json"), "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1, default=str)
    print("%d/%d checks passed; reopened %s" % (sum(c["pass"] for c in checks), len(checks), res["reopened"]))


if __name__ == "__main__":
    main()
