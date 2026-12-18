"""Reload the Scene Manager code inside 3ds Max without opening a window (live tests).
Run from a QTimer, never from inside a bridge call: it stops and restarts the bridge."""
import sys

old = sys.modules.get("scene_manager.startup")
if old is not None and hasattr(old, "shutdown"):
    old.shutdown()
tr = sys.modules.get("scene_manager.dev_trace")
if tr is not None:
    tr.stop()
for name in [m for m in sys.modules if m == "scene_manager" or m.startswith("scene_manager.")]:
    if name.endswith("bridge.max_server"):
        try:
            sys.modules[name].stop()
        except Exception:
            pass
    del sys.modules[name]

import scene_manager.startup  # noqa: E402
scene_manager.startup.init()
