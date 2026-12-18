"""Open the Scene Manager app (the separate window) from 3ds Max.

The app ships as one zip (app/release/SceneManager-win.zip, or the same file in pieces .001, .002, ...). It is unpacked once per version into
~/.scene_manager/app/<stamp>/ and started from there, so later launches are instant. 3ds Max only starts
the bridge and the app; the app then connects by itself and reconnects when Max restarts.

Which build starts (newest wins):
1. config "app_path" (an exe chosen by hand), always;
2. app/release/win-unpacked/Scene Manager.exe, the folder `npm run build:win` writes, when it is newer
   than the zip. Before, the toolbar button kept opening the old zipped app after a rebuild until
   someone re-zipped it (re-test 2026-12-18, N2);
3. the zip (or its pieces), unpacked once per version.
"""
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

from . import config

ROOT = Path(__file__).resolve().parent.parent
ZIP = ROOT / "app" / "release" / "SceneManager-win.zip"
EXE_NAME = "Scene Manager.exe"
UNPACKED = ZIP.parent / "win-unpacked"


def _unpacked_build():
    """(exe, build time) of app/release/win-unpacked, or None. The build time is that of resources/app.asar,
    which electron-builder writes on every build (the exe itself is Electron's and keeps an old date)."""
    exe = UNPACKED / EXE_NAME
    if not exe.is_file():
        return None
    asar = UNPACKED / "resources" / "app.asar"
    try:
        built = max(asar.stat().st_mtime if asar.is_file() else 0, exe.stat().st_mtime)
    except OSError:
        return None
    return str(exe), built


def _zip_time():
    """Time of the zip build (newest piece), or None when there is none."""
    parts = sorted(ZIP.parent.glob(ZIP.name + ".[0-9][0-9][0-9]")) if ZIP.parent.is_dir() else []
    times = [p.stat().st_mtime for p in parts] + ([ZIP.stat().st_mtime] if ZIP.is_file() else [])
    return max(times) if times else None


def which_build():
    """Where the toolbar button's app comes from: {"source": "config" | "unpacked" | "zip" | None, "exe", "why"}.
    Does not unpack anything."""
    custom = config.load().get("app_path")
    if custom and os.path.isfile(custom):
        return {"source": "config", "exe": custom, "why": "app_path in config.json"}
    unpacked, zipped = _unpacked_build(), _zip_time()
    if unpacked and (zipped is None or unpacked[1] > zipped):
        return {"source": "unpacked", "exe": unpacked[0],
                "why": "win-unpacked build is newer than the zip" if zipped else "no zip, using win-unpacked"}
    if zipped is not None:
        return {"source": "zip", "exe": None, "why": "zip is the newest build"}
    return {"source": None, "exe": None, "why": "no app build in %s" % ZIP.parent}


def _app_exe():
    """Path of the app to start, unpacking the zip first when it is new. None when there is no app build."""
    pick = which_build()
    if pick["source"] in ("config", "unpacked"):
        return pick["exe"]
    if pick["source"] is None:
        return None
    parts = sorted(ZIP.parent.glob(ZIP.name + ".[0-9][0-9][0-9]")) if ZIP.parent.is_dir() else []
    base = config.HOME / "app"
    if ZIP.is_file():
        source, st = ZIP, ZIP.stat()
        stamp = "%d_%d" % (st.st_mtime_ns // 10**9, st.st_size)
    else:  # delivered in pieces (SceneManager-win.zip.001, .002, ...): joined on first start
        source = None
        stamp = "p%d_%d" % (max(p.stat().st_mtime_ns for p in parts) // 10**9, sum(p.stat().st_size for p in parts))
    target = base / stamp
    exe = target / EXE_NAME
    if not exe.is_file():
        print("Scene Manager: unpacking the app (first start of this version)...")
        tmp = base / (target.name + ".tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        base.mkdir(parents=True, exist_ok=True)
        joined = None
        if source is None:
            joined = source = base / "package.zip"
            with open(joined, "wb") as out:
                for part in parts:
                    with open(part, "rb") as f:
                        shutil.copyfileobj(f, out)
        with zipfile.ZipFile(source) as z:
            z.extractall(tmp)
        if joined is not None:
            joined.unlink()
        shutil.rmtree(target, ignore_errors=True)
        tmp.rename(target)
        for old in base.iterdir():  # keep only the current version
            if old != target and old.is_dir() and not old.name.endswith(".tmp"):
                shutil.rmtree(old, ignore_errors=True)
    return str(exe)


def _stop_other_builds(exe):
    """Close a running Scene Manager app that is not this build. Without this the old app keeps answering (one app
    at a time) and a new build never starts until the user closes the window by hand."""
    if os.name != "nt":
        return
    # only our own builds (unpacked zips under ~/.scene_manager/app, and app/release/win-unpacked):
    # other products can use the same program name
    bases = [str(config.HOME / "app").rstrip("\\/") + os.sep, str(UNPACKED).rstrip("\\/") + os.sep]
    ours = " -or ".join("$_.Path.StartsWith('%s', [StringComparison]::OrdinalIgnoreCase)" % b.replace("'", "''") for b in bases)
    script = ("Get-Process -Name 'Scene Manager' -ErrorAction SilentlyContinue | "
              "Where-Object { $_.Path -and (%s) -and $_.Path -ne '%s' } | "
              "Stop-Process -Force" % (ours, exe.replace("'", "''")))
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=15,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        print("Scene Manager: could not close an older app window (%s). Close it by hand if the new one does not open." % e)


def launch():
    """Start the bridge and the app. Falls back to the panel inside 3ds Max when no app build is present."""
    from .bridge import max_server
    if not max_server.is_running():
        max_server.start()
    from .bridge import commands_app
    try:  # diagnostics, only with ~/.scene_manager/trace_windows = "on"
        from . import dev_trace
        dev_trace.start(commands_app.max_hwnd()) if dev_trace.wanted() else dev_trace.stop()
    except Exception as e:
        print("Scene Manager: window trace not started (%s)" % e)
    exe = _app_exe()
    if exe is not None and commands_app.bring_to_front(exe):  # this build is already open: the button brings it back
        return "already open"
    if exe is None:
        print("Scene Manager: no app build at %s; opening the panel inside 3ds Max instead." % ZIP)
        from .ui import main_window
        return main_window.show()
    _stop_other_builds(exe)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("QT_", "PYTHON"))}  # Max's own Qt/Python settings must not leak in
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    # the app attaches its window to this 3ds Max window (stays above Max, hides and returns with it)
    subprocess.Popen([exe, "--max-hwnd=%d" % commands_app.max_hwnd()], cwd=os.path.dirname(exe), env=env, close_fds=True, creationflags=flags)
    return exe
