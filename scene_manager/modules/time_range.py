"""Frames: single frame, active segment, range, frame list, or the active camera's keys (M2).

Mode "camera": the range runs from the first to the last key of the setup's camera (and its
target, and animated camera parameters). It is evaluated on every activation, so re-animating the
camera needs no update. Keys are collected by a small MAXScript walker over sub-anims (CHECK IN MAX).
"""
import re

from pymxs import runtime as rt

from ..core.module_base import Module, Prop
from ..core.registry import register

MODES = {"single": 1, "active": 2, "range": 3, "frames": 4}  # rendTimeType values
MODE_BY_VALUE = {v: k for k, v in MODES.items()}
CAMERA_MODE = "camera"
MODE_PROPS = {"single": ("frame",), "active": (), "range": ("start", "end", "nth"), "frames": ("frames",)}

_KEY_RANGE_MXS = r"""
global SM_collectKeys
fn SM_collectKeys a t d = (
    if a != undefined and d < 12 do (
        local c = try (a.controller) catch (undefined)
        if c != undefined do try (for k in c.keys do appendIfUnique t k.time) catch ()
        local n = try (a.numSubs) catch (0)
        for i = 1 to n do SM_collectKeys a[i] t (d + 1)
    )
    t
)
global SM_keyRange
fn SM_keyRange obj = (
    local t = #()
    SM_collectKeys obj t 0
    if isProperty obj #target and obj.target != undefined do SM_collectKeys obj.target t 0
    if t.count == 0 then undefined else #((amin t) as integer / TicksPerFrame, (amax t) as integer / TicksPerFrame)
)
"""
_mxs_ready = False


def camera_key_range(cam=None):
    """(first, last) key frame of a camera (default: the active viewport camera), or None.

    The walker runs entirely in MAXScript and is handed the camera through a global: calling the
    MAXScript function through pymxs (rt.SM_keyRange(cam)) raised "SystemError: error return without
    exception set" in Max 2025 when a try/catch inside it swallowed an error (stress test 2026-12-18)."""
    global _mxs_ready
    cam = cam if cam is not None else rt.viewport.getCamera()
    if cam is None:
        return None
    if not _mxs_ready or rt.execute("SM_keyRange == undefined"):
        rt.execute(_KEY_RANGE_MXS)
        _mxs_ready = True
    rt.SM_keyCam = cam
    try:
        r = rt.execute("(local r = SM_keyRange SM_keyCam; SM_keyCam = undefined; r)")
    except SystemError:
        r = None
    if r is None:
        return None
    r = list(r)
    return int(r[0]), int(r[1])


# ---- timeline: grow it only as far as the active setup needs, and give it back afterwards
# Setting sliderTime (or rendering a range) outside animationRange makes Max clamp the frame, so a
# setup whose frames lie outside the user's timeline widens it. The user's own range is remembered in
# a persistent MAXScript global (saved with the .max file) and restored when the next setup needs no
# more than that. If the user edits the timeline by hand, that becomes their range.

def _ranges():
    """(user_range, last_applied) as (start, end) tuples or None."""
    rt.execute("persistent global SM_timelineUser; persistent global SM_timelineSet")
    def get(name):
        v = rt.execute("if classOf %s == Point2 then #(%s.x as integer, %s.y as integer) else undefined"
                       % (name, name, name))
        return None if v is None else (int(list(v)[0]), int(list(v)[1]))
    return get("SM_timelineUser"), get("SM_timelineSet")


def _current_range():
    v = list(rt.execute("#((animationRange.start as integer) / TicksPerFrame, "
                        "(animationRange.end as integer) / TicksPerFrame)"))
    return int(v[0]), int(v[1])


def fit_timeline(lo=None, hi=None):
    """Make animationRange = the user's range, widened to include frames lo..hi. Returns the range set."""
    user, applied = _ranges()
    cur = _current_range()
    if user is None or applied is None or cur != applied:
        user = cur  # first use, or the user changed the timeline by hand since we last set it
    start, end = user
    if lo is not None:
        start, end = min(start, lo), max(end, hi if hi is not None else lo)
    if end <= start:  # Max needs at least two frames in animationRange
        end = start + 1
    if (start, end) != cur:
        rt.execute("animationRange = interval %df %df" % (start, end))
    rt.execute("SM_timelineUser = [%d,%d]; SM_timelineSet = [%d,%d]" % (user[0], user[1], start, end))
    return start, end


def parse_frames(text):
    """'1,3,5-12' -> sorted frame numbers; raises ValueError on bad input."""
    out = set()
    for part in str(text or "").replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(-?\d+)\s*-\s*(-?\d+)", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if b < a:
                raise ValueError("frame list: %s runs backwards" % part)
            out.update(range(a, b + 1))
        elif re.fullmatch(r"-?\d+", part):
            out.add(int(part))
        else:
            raise ValueError("frame list: cannot read %r (use e.g. 1,3,5-12)" % part)
    return sorted(out)


def _frame(expr):
    return int(rt.execute("((%s) as integer) / TicksPerFrame" % expr))


@register
class TimeModule(Module):
    key = "time"
    label = "Frames"
    order = 30
    category = "camera"
    column = "Frames"
    props = [
        Prop("mode", "Type", "enum", options=list(MODES.keys()) + [CAMERA_MODE],
             tip="camera = from the first to the last key of the setup's camera"),
        Prop("frame", "Frame", "int", minimum=-100000, maximum=100000),
        Prop("start", "Start", "int", minimum=-100000, maximum=100000),
        Prop("end", "End", "int", minimum=-100000, maximum=100000),
        Prop("nth", "Every Nth", "int", minimum=1, maximum=1000),
        Prop("frames", "Frame list", "text", tip="e.g. 1,3,5-12"),
    ]

    def capture(self):
        return {
            "mode": MODE_BY_VALUE.get(int(rt.rendTimeType), "single"),
            "frame": _frame("sliderTime"),
            "start": _frame("rendStart"),
            "end": _frame("rendEnd"),
            "nth": int(rt.rendNThFrame),
            "frames": str(rt.rendPickupFrames or ""),
        }

    def apply(self, values, context):
        mode = values.get("mode", "single")
        if mode == CAMERA_MODE:  # camera module (order 10) has already set the viewport camera
            r = camera_key_range()
            if r is None:
                mode = "single"  # camera not animated: render the current/stored frame
            else:
                values = dict(values, start=r[0], end=r[1])
                mode = "range"
        # validate first, so a bad setup changes nothing
        if mode == "range":
            start, end = int(values["start"]), int(values["end"])
            if end < start:
                raise ValueError("end frame %d is before start frame %d" % (end, start))
        elif mode == "frames":
            frames = parse_frames(values.get("frames", ""))
            if not frames:
                raise ValueError("frame list is empty")
        rt.rendTimeType = MODES[mode]
        if mode == "single":
            frame = int(values["frame"])
            fit_timeline(frame, frame)  # before sliderTime, which Max clamps to animationRange
            rt.execute("sliderTime = %df" % frame)
        elif mode == "range":
            fit_timeline(start, end)
            rt.execute("rendStart = %df; rendEnd = %df" % (start, end))
            rt.rendNThFrame = max(1, int(values.get("nth", 1)))
        elif mode == "frames":
            fit_timeline(frames[0], frames[-1])
            rt.rendPickupFrames = values.get("frames", "")
        else:  # active time segment: the user's own timeline
            fit_timeline()

    def differs(self, values, scene):
        if values.get("mode") == CAMERA_MODE:
            r = camera_key_range()
            want = {"mode": "range", "start": r[0], "end": r[1]} if r else {"mode": "single"}
            return {"mode"} if any(scene.get(k) != v for k, v in want.items()) else set()
        # only the values the stored mode uses: a single-frame setup is not "changed" because the
        # scene's range start/end differ (they were left by another setup and are not rendered)
        used = {"mode"} | set(MODE_PROPS.get(values.get("mode") or scene.get("mode"), ()))
        return super().differs({k: v for k, v in values.items() if k in used}, scene)

    def actions(self):
        def from_camera(v):
            r = camera_key_range()
            if r is None:
                raise RuntimeError("The active camera has no keys")
            return dict(v, mode="range", start=r[0], end=r[1])
        return [("Range from camera keys (fixed)", from_camera),
                ("Follow camera keys", lambda v: dict(v, mode=CAMERA_MODE))]

    def summary(self, values):
        m = values.get("mode")
        if m == CAMERA_MODE:
            return "camera keys"
        if m == "single":
            return str(values.get("frame", ""))
        if m == "range":
            return "%s-%s" % (values.get("start"), values.get("end"))
        if m == "frames":
            return values.get("frames", "")
        return "active" if m else ""
