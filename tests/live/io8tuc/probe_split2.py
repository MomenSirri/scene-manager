"""Probe 3: V-Ray "Separate render channels" with output_splitbitmap set to a SAVED bitmap (probe 2: it
refuses strings and unsaved bitmaps). Names written, frame numbers, separate folders, existing files. Same safety as probe_elements.py (backup copy first, tiny test scene, user's file reopened).
    python F:\\scene-manager\\tests\\live\\io8tuc\\probe_split2.py   -> results_v3\\probe_split2.json"""
import json, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
from bridge_client import Bridge
import probe_elements as P

OUT = os.path.join(os.environ["TEMP"], "sm_probe3")

PROBE = r'''
import os, time, shutil
OUT = %r
rt.execute(%r)
r = rt.renderers.current
rem = rt.maxOps.GetCurRenderElementMgr()
def sp(n, v):
    try:
        rt.setProperty(r, rt.Name(n), v); return "ok"
    except Exception as e:
        return "ERR %%s" %% e
def gp(n):
    try:
        v = rt.getProperty(r, rt.Name(n)); return "%%s (%%s)" %% (v, rt.classOf(v))
    except Exception as e: return "ERR %%s" %% e
sp("progressive_max_render_time", 0.02); sp("gi_on", False)
def listing(folder):
    out = []
    for root, _, files in os.walk(folder):
        out += [os.path.relpath(os.path.join(root, f), folder) for f in files]
    return sorted(out)
def render(label, folder):
    rt.execute("SM_probeLog = #()")
    try: rt.renderSceneDialog.close()
    except Exception: pass
    t0 = time.time(); err = ""
    try: rt.execute("max quick render")
    except Exception as e: err = str(e)
    return {"label": label, "seconds": round(time.time() - t0, 1), "error": err,
            "dialogs": [str(x)[:300] for x in rt.execute("SM_probeLog")], "files": listing(folder)}
shutil.rmtree(OUT, ignore_errors=True)
cases = [{"initial_splitbitmap": gp("output_splitbitmap"), "initial_splitfilename": gp("output_splitfilename")}]
rem.SetElementsActive(True)
def setup(label, bitmap, rng=False, folders=False, vfb=True, els_path=True):
    folder = os.path.join(OUT, label); os.makedirs(folder)
    f = folder.replace("\\", "/")
    rt.rendSaveFile = True; rt.rendOutputFilename = f + "/main.png"
    rt.rendTimeType = 3 if rng else 1
    if rng:
        rt.rendStart = rt.execute("0f"); rt.rendEnd = rt.execute("1f")
    for i in range(int(rem.NumRenderElements())):
        rem.SetRenderElementFilename(i, (f + "/el_" + str(rem.GetRenderElement(i).elementName) + ".exr") if els_path else "")
    s = {"output_on": sp("output_on", vfb), "raw": sp("output_saveRawFile", False),
         "split": sp("output_splitgbuffer", True), "name": sp("output_splitfilename", f + "/split.exr"),
         "folders": sp("output_separateFolders", folders)}
    if bitmap:
        try:
            p = f + "/split.exr"
            bm = rt.Bitmap(8, 8, fileName=p)
            rt.save(bm); rt.close(bm)
            s["bitmap"] = sp("output_splitbitmap", bm)
            if bitmap == "saved_deleted":
                os.remove(folder + "/split.exr")
        except Exception as e:
            s["bitmap"] = "ERR %%s" %% e
    try:
        bfn = str(rt.getProperty(r, rt.Name("output_splitbitmap")).filename)
    except Exception as e:
        bfn = "ERR %%s" %% e
    s["after"] = {"bitmap": gp("output_splitbitmap"), "bitmap_file": bfn, "name": gp("output_splitfilename"),
                  "rgb": gp("output_splitRGB"), "alpha": gp("output_splitAlpha")}
    return folder, s
for label, kw in (("t1_saved_deleted", dict(bitmap="saved_deleted")),
                  ("t2_saved_kept", dict(bitmap="saved_kept")),
                  ("t3_range", dict(bitmap="saved_deleted", rng=True)),
                  ("t4_folders", dict(bitmap="saved_deleted", folders=True)),
                  ("t5_novfb", dict(bitmap="saved_deleted", vfb=False))):
    folder, s = setup(label, **kw)
    c = render(label, folder); c["set"] = s; cases.append(c)
# render t1 again over its own files, not quiet and quiet: which dialogs?
folder, s = setup("t6_again", bitmap="saved_deleted")
shutil.rmtree(folder); shutil.copytree(os.path.join(OUT, "t1_saved_deleted"), folder)
c = render("t6_again_not_quiet", folder); c["set"] = s; cases.append(c)
rt.SetQuietMode(True)
c = render("t6_again_quiet", folder); cases.append(c)
rt.SetQuietMode(False)
# does the bitmap follow a later change of output_splitfilename alone?
folder = os.path.join(OUT, "t7_name_change"); os.makedirs(folder)
sp("output_splitfilename", folder.replace("\\", "/") + "/other.exr")
rt.rendOutputFilename = folder.replace("\\", "/") + "/main.png"
c = render("t7_name_change_only", folder); c["after"] = {"bitmap": gp("output_splitbitmap"), "name": gp("output_splitfilename")}
cases.append(c)
rt.execute("DialogMonitorOPS.UnRegisterNotification id:#sm_probe")
result = {"cases": cases}
''' % (OUT, P.WATCH)


def main():
    b = Bridge().connect()
    res = {"time": time.strftime("%Y-%m-%d %H:%M:%S")}
    res["backup"] = b.py(P.BACKUP)
    print("backup:", res["backup"])
    if not res["backup"]["backup_ok"]:
        print("Backup failed, stopping before touching the scene.")
        return
    try:
        res["build"] = b.py(P.BUILD)
        res["probe"] = b.py(PROBE)
    finally:
        orig, back = res["backup"]["file"], res["backup"]["backup"]
        target = orig if (orig and not res["backup"]["dirty"]) else back
        b.py("rt.loadMaxFile(%r, quiet=True)\nsm.reload()\nresult = 1" % target)
        res["reopened"] = target
        with open(os.path.join(P.RESULTS, "probe_split2.json"), "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1, default=str)
    for c in res.get("probe", {}).get("cases", []):
        print(json.dumps(c))
    print("reopened:", res["reopened"])


if __name__ == "__main__":
    main()
