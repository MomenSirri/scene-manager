"""Probe: which files does a V-Ray production render write (render elements, raw, split), under which
names, and which dialogs appear when the files already exist. Read-only on the user's work:
1. saves a COPY of the open scene to results_v3 (the open file keeps its name),
2. resets Max and builds a tiny V-Ray test scene, renders 64x36 images into %TEMP%\\sm_probe,
3. reopens the user's file (or the backup copy if the scene was unsaved / had unsaved changes).
Run on the PC with 3ds Max open and the Scene Manager bridge running:
    python F:\\scene-manager\\tests\\live\\io8tuc\\probe_elements.py
Writes F:\\scene-manager\\tests\\live\\results_v3\\probe_elements.json"""
import json, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from bridge_client import Bridge

RESULTS = os.path.join(os.path.dirname(HERE), "results_v3")
os.makedirs(RESULTS, exist_ok=True)
OUT = os.path.join(os.environ["TEMP"], "sm_probe")

BACKUP = r'''
import time, os
d = %r
fp = str(rt.maxFilePath) + str(rt.maxFileName)
dirty = bool(rt.getSaveRequired())
name = os.path.splitext(str(rt.maxFileName))[0] or "untitled"
backup = os.path.join(d, "backup_%%s_%%s.max" %% (name, time.strftime("%%Y%%m%%d_%%H%%M%%S")))
rt.saveMaxFile(backup, clearNeedSaveFlag=False, useNewFile=False, quiet=True)
result = {"file": fp, "dirty": dirty, "backup": backup, "backup_ok": os.path.isfile(backup),
          "name_after": str(rt.maxFilePath) + str(rt.maxFileName), "renderer": str(rt.renderers.current)}
''' % RESULTS

BUILD = r'''
rt.resetMaxFile(rt.Name("noPrompt"))
sm.reload()
vr = [c for c in rt.RendererClass.classes if str(c).startswith("V_Ray_") and "GPU" not in str(c)]
rt.renderers.current = vr[0]()
camA = rt.Targetcamera(name="CamA", pos=rt.Point3(-800, -800, 300), target=rt.Targetobject(pos=rt.Point3(0, 0, 50)))
for i in range(3):
    rt.Teapot(name="Teapot_%02d" % i, radius=40, pos=rt.Point3(i * 100 - 100, 0, 0))
key = rt.VRayLight(name="Key_0", pos=rt.Point3(-200, -300, 400))
rt.viewport.setCamera(camA)
rt.renderWidth = 64; rt.renderHeight = 36
rem = rt.maxOps.GetCurRenderElementMgr()
rem.RemoveAllRenderElements()
for cls in ("VRayReflection", "VRayLightSelect", "VRayDenoiser"):
    try:
        el = getattr(rt, cls)()
        if cls == "VRayLightSelect":
            rt.setProperty(el, rt.Name("lights"), rt.Array(key))
        rem.AddRenderElement(el)
    except Exception as e:
        pass
r = rt.renderers.current
def props(o):
    return sorted(str(n) for n in rt.getPropNames(o))
result = {"renderer": str(r), "vray_version": str(rt.execute("try(vrayVersion())catch(undefined)")),
          "max_version": [str(x) for x in rt.maxVersion()],
          "elements": [str(rem.GetRenderElement(i)) for i in range(int(rem.NumRenderElements()))],
          "output_props": [p for p in props(r) if p.lower().startswith(("output_", "system_", "progressive_max"))]}
rt.setSaveRequired(False)
'''

# logs every dialog with its buttons and presses a sensible one, so nothing can hang
WATCH = r'''
global SM_probeLog = #()
global SM_probeCB
fn SM_probeCB = (
    local h = DialogMonitorOPS.GetWindowHandle()
    local title = UIAccessor.GetWindowText h
    if title == undefined do title = ""
    local kids = #(); local pressed = ""
    for c in (UIAccessor.GetChildWindows h) do (
        local t = UIAccessor.GetWindowText c
        if t != undefined and t != "" do append kids ((UIAccessor.GetWindowClassName c) + ":" + t)
    )
    local lt = toLower title
    if not (matchPattern lt pattern:"*render*" or matchPattern lt pattern:"*frame buffer*") do (
        for want in #("overwrite", "yes", "replace", "ok", "continue", "close") while pressed == "" do
            for c in (UIAccessor.GetChildWindows h) while pressed == "" do (
                local t = UIAccessor.GetWindowText c
                if t != undefined and (toLower (substituteString t "&" "")) == want do ( UIAccessor.PressButton c; pressed = t )
            )
    )
    local s = title + " | pressed=" + pressed + " | "
    for k in kids do s += k + " ; "
    append SM_probeLog s
    true
)
DialogMonitorOPS.UnRegisterNotification id:#sm_probe
DialogMonitorOPS.RegisterNotification SM_probeCB id:#sm_probe
DialogMonitorOPS.Enabled = true
'''

PROBE = r'''
import os, time, shutil, json
OUT = %r
WATCH = %r
rt.execute(WATCH)
r = rt.renderers.current
rem = rt.maxOps.GetCurRenderElementMgr()
def sp(n, v):
    try:
        rt.setProperty(r, rt.Name(n), v); return True
    except Exception as e:
        return "ERR %%s" %% e
def gp(n):
    try: return str(rt.getProperty(r, rt.Name(n)))
    except Exception as e: return "ERR %%s" %% e
sp("progressive_max_render_time", 0.02)
sp("gi_on", False)

def listing(folder):
    out = {}
    for root, _, files in os.walk(folder):
        for f in files:
            p = os.path.join(root, f)
            out[os.path.relpath(p, folder)] = [os.path.getsize(p), round(os.path.getmtime(p), 2)]
    return out

def configure(folder, vfb, raw, split, save=True, els=True, rng=False):
    os.makedirs(folder, exist_ok=True)
    f = folder.replace("\\", "/")
    rt.rendSaveFile = save
    rt.rendOutputFilename = f + "/main.png"
    rt.rendTimeType = 3 if rng else 1
    if rng:
        rt.rendStart = rt.execute("0f"); rt.rendEnd = rt.execute("1f")
    rem.SetElementsActive(els)
    for i in range(int(rem.NumRenderElements())):
        el = rem.GetRenderElement(i)
        el.enabled = True
        rem.SetRenderElementFilename(i, f + "/el_" + str(el.elementName) + ".exr")
    return {"output_on": sp("output_on", vfb), "raw": sp("output_saveRawFile", raw),
            "raw_name": sp("output_rawFileName", f + "/raw.exr"),
            "split": sp("output_splitgbuffer", split), "split_name": sp("output_splitfilename", f + "/split.png")}

def state():
    return {n: gp(n) for n in ("output_on", "output_saveRawFile", "output_rawFileName", "output_splitgbuffer",
                                "output_splitfilename", "output_splitRGB", "output_splitAlpha", "output_genpreview",
                                "output_getsetsfrommax")} | {
            "rendSaveFile": bool(rt.rendSaveFile), "elements_active": bool(rem.GetElementsActive()),
            "element_files": [str(rem.GetRenderElementFilename(i)) for i in range(int(rem.NumRenderElements()))]}

def render(label, folder):
    rt.execute("SM_probeLog = #()")
    try: rt.renderSceneDialog.close()
    except Exception: pass
    t0 = time.time()
    err = ""
    try:
        rt.execute("max quick render")
    except Exception as e:
        err = str(e)
    return {"label": label, "seconds": round(time.time() - t0, 1), "error": err,
            "dialogs": [str(x) for x in rt.execute("SM_probeLog")], "files": listing(folder), "t0": round(t0, 2)}

shutil.rmtree(OUT, ignore_errors=True)
cases = []
quiet0 = bool(rt.GetQuietMode())
for label, kw in (("c1_vfb_elements", dict(vfb=True, raw=False, split=False)),
                  ("c2_vfb_raw", dict(vfb=True, raw=True, split=False)),
                  ("c3_vfb_split", dict(vfb=True, raw=False, split=True)),
                  ("c4_vfb_raw_split", dict(vfb=True, raw=True, split=True)),
                  ("c5_novfb_elements", dict(vfb=False, raw=False, split=False)),
                  ("c6_vfb_elements_nosave", dict(vfb=True, raw=False, split=False, save=False)),
                  ("c7_range_raw_split", dict(vfb=True, raw=True, split=True, rng=True))):
    folder = os.path.join(OUT, label)
    setr = configure(folder, **kw)
    c = render(label, folder); c["set"] = setr; c["state"] = state(); cases.append(c)

# same files again, not quiet: which "already exists" dialogs appear, and are the files replaced?
folder = os.path.join(OUT, "c4_vfb_raw_split")
configure(folder, vfb=True, raw=True, split=True)
c = render("c4_again_not_quiet", folder); cases.append(c)
rt.SetQuietMode(True)
c = render("c4_again_quiet", folder); cases.append(c)
rt.SetQuietMode(quiet0)
# the module's own path: element files set through the Scene Manager render_elements module
rt.execute("DialogMonitorOPS.UnRegisterNotification id:#sm_probe")
result = {"cases": cases}
''' % (OUT, WATCH)


def main():
    b = Bridge().connect()
    res = {"time": time.strftime("%Y-%m-%d %H:%M:%S")}
    res["backup"] = b.py(BACKUP)
    print("backup:", res["backup"])
    if not res["backup"]["backup_ok"]:
        print("Backup failed, stopping before touching the scene.")
        return
    try:
        res["build"] = b.py(BUILD)
        print("build:", json.dumps(res["build"])[:600])
        res["probe"] = b.py(PROBE)
    finally:
        orig, back = res["backup"]["file"], res["backup"]["backup"]
        target = orig if (orig and not res["backup"]["dirty"]) else back
        b.py("rt.loadMaxFile(%r, quiet=True)\nsm.reload()\nresult = str(rt.maxFilePath) + str(rt.maxFileName)" % target)
        res["reopened"] = target
        with open(os.path.join(RESULTS, "probe_elements.json"), "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1, default=str)
    for c in res.get("probe", {}).get("cases", []):
        print(c["label"], c["seconds"], "s", c["error"], "\n  dialogs:", c["dialogs"], "\n  files:", sorted(c["files"]))
    print("reopened:", res["reopened"])


if __name__ == "__main__":
    main()
