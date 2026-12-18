"""Live check of the input checks + toolbar launcher fixes (branch claude/project-thread-fy7lf8).

On the PC, with 3ds Max open and Scene Manager running:
    python tests\\live\\fy7lf8_live.py          backup, reload, input checks, toolbar button (win-unpacked)
    python tests\\live\\fy7lf8_live.py zip      toolbar button again after new zip pieces were copied in
Everything it creates lives in folders zz_IC* and is deleted at the end; the active setup is put back.
Results: tests\\live\\results_fy7lf8\\<phase>.json
"""
import datetime
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from bridge_client import Bridge, BridgeError  # noqa: E402

OUT = os.path.join(HERE, "results_fy7lf8")
os.makedirs(OUT, exist_ok=True)
PHASE = sys.argv[1] if len(sys.argv) > 1 else "main"
RESULTS = []


def rec(name, ok, detail=""):
    RESULTS.append({"name": name, "ok": bool(ok), "detail": str(detail)[:600]})
    print(("PASS " if ok else "FAIL ") + name + (" :: " + str(detail)[:300] if detail else ""))


def save():
    with open(os.path.join(OUT, PHASE + ".json"), "w", encoding="utf-8") as f:
        json.dump({"time": datetime.datetime.now().isoformat(), "results": RESULTS}, f, indent=1)
    print("\n%d/%d passed" % (sum(r["ok"] for r in RESULTS), len(RESULTS)))


def refused(b, cmd, contains="", **args):
    r = b.raw(cmd, args)
    if r.get("ok"):
        return False, "ACCEPTED: %s" % r.get("result")
    return contains.lower() in str(r.get("error")).lower(), r.get("error")


def app_processes():
    ps = ("Get-Process -Name 'Scene Manager' -ErrorAction SilentlyContinue | "
          "Select-Object Id, Path, StartTime | ConvertTo-Json -Compress")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True).stdout.strip()
    if not out:
        return []
    d = json.loads(out)
    return d if isinstance(d, list) else [d]


def press_toolbar_button(b):
    try:
        b.mxs('macros.run "SceneManager" "SceneManagerOpen"')
        return "macro SceneManagerOpen"
    except BridgeError as e:
        b.py("import scene_manager.app_launcher as a\nresult = a.launch()")
        return "macro failed (%s); ran its body app_launcher.launch()" % e.error


def launcher_check(b, want):
    info = b.call("app_build_info")
    rec("app_build_info says %s" % want, info.get("source") == want, info)
    before = {p["Id"] for p in app_processes()}
    how = press_toolbar_button(b)
    procs = []
    for _ in range(90):  # the first start of a new zip unpacks ~280 MB
        time.sleep(1)
        procs = [p for p in app_processes() if p["Id"] not in before]
        if procs:
            break
    time.sleep(3)
    procs_all = app_processes()
    paths = sorted({p.get("Path") or "" for p in procs_all})
    if want == "unpacked":
        ok = bool(paths) and all("win-unpacked" in p for p in paths)
    else:
        ok = bool(paths) and all(".scene_manager\\app\\p" in p for p in paths)
    rec("toolbar button (%s): every running app is the %s build (%s)" % (
        how, want, "new window started" if procs else "this build was already open, brought to front"), ok,
        {"new": [p.get("Path") for p in procs], "running": paths})


def wait_bridge(timeout=40):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            b = Bridge(timeout=60).connect()
            b.call("ui_state")
            return b
        except Exception:
            time.sleep(1)
    raise RuntimeError("bridge did not come back")


def reload_code(b):
    """Reload scene_manager in Max from a timer (never inside the bridge call that asks for it)."""
    b.py("import builtins\nfrom PySide6 import QtCore\n"
         "def _sm_reload():\n    exec(open(%r, encoding='utf-8').read(), {'__name__': '__sm_reload__'})\n"
         "builtins._sm_reload = _sm_reload\nQtCore.QTimer.singleShot(300, builtins._sm_reload)\nresult = 'scheduled'"
         % os.path.join(HERE, "fy7lf8_reload.py"))
    b.close()
    time.sleep(3)


def main():
    b = Bridge().connect()
    if PHASE == "cleanup":  # remove test folders left by an earlier run (after reloading the code)
        reload_code(b)
        b = wait_bridge()
        for n in ("zz_IC_import", "zz_IC"):
            r = b.raw("delete_setup", {"name": n})
            rec("deleted %s" % n, r.get("ok"), r.get("error"))
        names = [i["name"] for i in b.call("ui_state")["items"]]
        rec("no zz_IC items left", not [n for n in names if n.startswith("zz")], names)
        return
    if PHASE == "zip":
        launcher_check(b, "zip")
        return

    # ---- 0. back up the open scene (a copy; the open file stays the same) -----------------------
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    code = ("from pymxs import runtime as rt\nimport os\n"
            "name = os.path.splitext(str(rt.maxFileName))[0] or 'untitled'\n"
            "p = os.path.join(%r, 'backup_%%s_%s.max' %% name)\n"
            "ok = rt.saveMaxFile(p, useNewFile=False, quiet=True)\n"
            "result = {'open_file': str(rt.maxFilePath) + str(rt.maxFileName), 'backup': p, 'ok': bool(ok),"
            " 'size': os.path.getsize(p) if os.path.isfile(p) else 0}\n") % (OUT, stamp)
    info = b.py(code)
    rec("scene backed up before testing", info.get("size", 0) > 0, info)
    if not info.get("size"):
        save()
        sys.exit("no backup, stopping")

    # ---- 1. reload the code in Max ------------------------------------------------------------------
    reload_code(b)
    b = wait_bridge()
    has = b.py("import scene_manager.core.manager as M, scene_manager.core.validate as V\n"
               "result = [hasattr(M, 'AmbiguousName'), hasattr(V, 'check_name')]")
    rec("new code live after reload", has == [True, True], has)

    st0 = b.call("ui_state")
    active0, n0 = st0["active"], len(st0["items"])
    T = "zz_IC"
    for n in (T, T + "_import"):
        try:
            b.call("delete_setup", name=n)
        except BridgeError:
            pass
    try:
        # ---- 2. output path templates -------------------------------------------------------------
        b.call("capture_setup", name="zzIC_Out", modules=["output"], folder=T, thumbnail=False)
        S = T + " / zzIC_Out"
        for bad, why in (("C:/o/{.exr", "not closed"), ("C:/o/{unknown_token}.exr", "unknown token"),
                         ("C:/o/a<b>.exr", "characters"), ("C:/o/name?.png", "characters"),
                         ("C:/o/render", "extension")):
            ok, err = refused(b, "set_module_values", why, name=S, module="output", values={"path": bad, "save_file": True})
            rec("output path %r refused when set" % bad, ok, err)
        r = b.raw("set_module_values", {"name": S, "module": "output",
                                        "values": {"path": os.environ["TEMP"] + "\\sm_ic\\{scene}_{setup}_v{version}.png"}})
        rec("good token path accepted", r.get("ok"), r.get("error"))
        sid = b.py("from scene_manager.core.manager import get_manager as g\nresult = g().get(%r)['id']" % S)
        b.py("from scene_manager.core.manager import get_manager as g\ns = g().get(%r)\n"
             "s['modules']['output']['values'].update({'path': 'C:/o/a<b>.exr', 'save_file': True})\nresult = 1" % sid)
        pf = b.call("ui_batch_preflight", ids=[sid])
        rec("preflight flags an old bad path (< >)", any("characters" in i for i in pf[0]["issues"]), pf[0]["issues"])
        b.py("from scene_manager.core.manager import get_manager as g\ns = g().get(%r)\n"
             "s['modules']['output']['values'].update({'path': 'C:/o/{.exr'})\nresult = 1" % sid)
        pf = b.call("ui_batch_preflight", ids=[sid])
        rec("preflight explains an unclosed brace", any("not closed" in i for i in pf[0]["issues"]), pf[0]["issues"])
        b.py("from scene_manager.core.manager import get_manager as g\ns = g().get(%r)\n"
             "s['modules']['output']['values'].update({'path': '', 'save_file': False})\ng().commit()\nresult = 1" % sid)

        # ---- 3. names -----------------------------------------------------------------------------------
        for bad, why in (("   ", "empty"), ("", "empty"), ("x" * 300, "at most 100"), ("a / b", "/")):
            ok, err = refused(b, "update_setup_info", why, name=S, new_name=bad)
            rec("rename to %r refused" % bad[:12], ok, err)
        b.call("update_setup_info", name=S, new_name="  zzIC_Padded  ")
        names = [i["name"] for i in b.call("ui_state")["items"]]
        rec("padded name trimmed", "zzIC_Padded" in names)
        ok, err = refused(b, "ui_new_folder", "empty", name="  ")
        rec("new folder with a blank name refused", ok, err)

        # ---- 4. one name in two folders --------------------------------------------------------------
        b.call("capture_setup", name="zzIC_Dup", modules=["output"], folder=T + " / A", thumbnail=False)
        b.call("set_module_values", name=T + " / A / zzIC_Dup", module="output", values={"width": 111})
        r = b.call("capture_setup", name="zzIC_Dup", modules=["output"], folder=T + " / B", thumbnail=False)
        rec("capture_setup into folder B creates a second setup", r.get("created") == T + " / B / zzIC_Dup", r)
        w = b.py("from scene_manager.core.manager import get_manager as g\n"
                 "result = g().get(%r)['modules']['output']['values'].get('width')" % (T + " / A / zzIC_Dup"))
        rec("folder A's setup untouched", w == 111, w)
        ok, err = refused(b, "apply_setup", "2 places", name="zzIC_Dup")
        rec("apply_setup with a bare name in two folders refused, lists both paths", ok, err)
        r = b.raw("apply_setup", {"name": T + " / B / zzIC_Dup"})
        rec("apply_setup by full path works", r.get("ok"), r.get("error") or r.get("result"))
        twins = [i for i in b.call("ui_state")["items"] if i["name"] == "zzIC_Dup"]
        rec("ui_state marks both twins", len(twins) == 2 and all(i.get("same_name") for i in twins),
            [i.get("same_name") for i in twins])

        # ---- 5. frames, files, layers -----------------------------------------------------------------
        S2 = T + " / zzIC_Padded"
        ok, err = refused(b, "set_module_values", "frame list is empty", name=S2, module="time", values={"mode": "frames", "frames": ""})
        rec("empty frame list refused", ok, err)
        ok, err = refused(b, "set_module_values", "file not found", name=S2, module="environment", values={"mode": "hdri", "hdri": "Z:/does/not/exist.hdr"})
        rec("missing HDRI refused", ok, err)
        ok, err = refused(b, "set_module_values", "file not found", name=S2, module="viewport_bg", values={"image": "Z:/missing.png"})
        rec("missing viewport image refused", ok, err)
        ok, err = refused(b, "set_module_values", "NoSuchLayer", name=S2, module="layers", values={"layers": {"NoSuchLayer": {"on": False}}})
        rec("unknown layer refused", ok, err)
        r = b.raw("set_module_values", {"name": S2, "module": "layers", "values": {"layers": {"0": {"on": True}}}})
        rec("layer 0 accepted", r.get("ok"), r.get("error"))

        # ---- 6. export / import keeps folders --------------------------------------------------------------
        pth = os.path.join(OUT, "zz_ic_preset.smsetups.json")
        e = b.call("export_setups", names=[T], path=pth)
        imp = b.call("import_setups", path=pth, folder=T + "_import")
        want = sorted(["%s_import / %s / zzIC_Padded" % (T, T), "%s_import / %s / A / zzIC_Dup" % (T, T),
                       "%s_import / %s / B / zzIC_Dup" % (T, T)])
        rec("import recreates the folders", sorted(imp["imported"]) == want, {"exported": e, "imported": imp})
    finally:
        for n in (T + "_import", T):
            try:
                b.call("delete_setup", name=n)
            except BridgeError as ex:
                print("cleanup %s: %s" % (n, ex.error))
        b.py("from scene_manager.core.manager import get_manager as g\nm = g()\nm.data['active'] = %r\nm.commit()\nresult = 1" % active0)
        st1 = b.call("ui_state")
        rec("cleanup: same number of items and same active setup as before", len(st1["items"]) == n0 and st1["active"] == active0,
            {"before": n0, "after": len(st1["items"])})

    # ---- 7. toolbar button --------------------------------------------------------------------------
    launcher_check(b, "unpacked")


if __name__ == "__main__":
    try:
        main()
    finally:
        save()
