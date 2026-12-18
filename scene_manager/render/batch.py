"""Local batch render: activate each setup and run a production render (same as Render / F9).

A batch must run unattended (overnight, nobody at the PC). These things used to stop it or lose files:
1. Every setup wrote the same file (typically the V-Ray raw/split path from the baseline), so the
   second render stopped on the modal "File Exists" dialog. Now each render's output files are
   collected after activation; a file already written earlier in this batch gets the setup name
   appended (Dusk -> view_Dusk.exr), only for that render, then the stored path is put back.
2. Any modal dialog (File Exists from a previous run, Missing External Files, a plug-in's message)
   waits for a click. The batch runs in 3ds Max quiet mode and a DialogMonitorOPS watcher answers
   the known dialogs (Overwrite / Continue / a single OK) and logs every dialog it saw.
3. Files from an earlier batch were overwritten (only names used within the same batch were avoided).
   Now a render never lands on a file that exists on disk (existing="keep", the default): it saves
   under the next free name (view_2.exr). existing="overwrite" replaces, "skip" leaves the setup out.
   "Exists" counts the names renderers really write: frame numbers (main0000.png, raw.0000.exr) and
   V-Ray channel files (split.VRayReflection.0000.exr, also in per-channel sub folders).
4. Render elements were not written: V-Ray with its frame buffer on ignores the 3ds Max element file
   names and writes elements only as separate channels, which never worked from script (see
   modules/render_elements.py). The batch now expects element files where they really go and, if
   elements have file names but channels are off, switches channels on for that render only.
5. The whole batch was one blocking call: no progress, no cancel. `start()` now runs it as a job,
   one setup per Qt timer tick, so the bridge answers `status()` and `cancel()` between renders.

Max API used: SetQuietMode / GetQuietMode, DialogMonitorOPS (RegisterNotification, UnRegisterNotification,
Enabled, GetWindowHandle), UIAccessor (GetWindowText, GetChildWindows, PressButton, GetPopupDialogs),
"max quick render", renderSceneDialog.close(), RenderElementMgr Get/SetRenderElementFilename.
Seen live (Max 2026, V-Ray 7.40): Max's "File Exists" (Yes/No) is skipped in quiet mode; V-Ray's own
"File Exists"/"Files Exist" (Overwrite/Cancel, raw and channel files) appears even in quiet mode. With the
default existing="keep" the batch never renders onto an existing file, so neither dialog comes up; the
watcher stays for existing="overwrite" and for dialogs we do not know.
CHECK IN MAX: that pressing Cancel on the "Rendering" progress dialog aborts the current frame.
"""
import os
import re
import time
from dataclasses import dataclass, field

from pymxs import runtime as rt

from ..core import nodes, tokens
from . import rprops


@dataclass
class QueueEntry:
    setup: dict
    output: str = ""
    issues: list[str] = field(default_factory=list)


def _stored_values(mgr, setup, module):
    state = mgr.module_state(setup, module)
    baseline = mgr.baseline.get(module) or {}
    return {**baseline, **state["values"]} if state["enabled"] else baseline


def planned_output(mgr, setup):
    out = _stored_values(mgr, setup, "output")
    if out.get("save_file") and out.get("path"):
        return tokens.resolve(out["path"], mgr.context(setup))
    return ""


def template_issues(mgr, setup):
    """Bad output path templates of a setup: syntax, unknown tokens, characters Windows refuses.

    New values are checked when they are set (core.validate); this catches paths stored before that
    check existed, or inherited from a folder or the baseline (re-test 2026-12-18, #2)."""
    custom = list(((mgr.effective(setup).get("output_builder") or {}).get("custom") or {}).keys())
    out = []
    checks = [("output", "save_file", "path", "Output")]
    checks += [("render_elements", flag, key, label) for flag, key, label in (
        ("vray_raw", "vray_raw_path", "V-Ray raw file"), ("vray_split", "vray_split_path", "V-Ray channels file"),
        ("active", "element_path", "Element files"))]
    for module, flag, key, label in checks:
        vals = _stored_values(mgr, setup, module)
        if vals.get(flag) and isinstance(vals.get(key), str) and vals[key].strip():
            out.extend(tokens.template_problems(vals[key], custom, what=label))
    return out


def _planned_extra(mgr, setup):
    """V-Ray raw / split paths the setup would write (from its stored values or the baseline)."""
    vals = _stored_values(mgr, setup, "render_elements")
    out = []
    for flag, key in (("vray_raw", "vray_raw_path"), ("vray_split", "vray_split_path")):
        if vals.get(flag) and vals.get(key):
            try:
                out.append((key, tokens.resolve(vals[key], mgr.context(setup))))
            except (ValueError, KeyError, IndexError, AttributeError, TypeError):
                pass
    return out


def expand(mgr, keys):
    """Setups for the given keys; a folder expands to every setup inside it."""
    seen, out = set(), []
    for k in keys:
        item = mgr.get(k)
        if item is None:
            continue
        targets = [item] if item["type"] == "setup" else [i for i in mgr.descendants(item["id"]) if i["type"] == "setup"]
        for t in targets:
            if t["id"] not in seen:
                seen.add(t["id"])
                out.append(t)
    return out


def preflight(mgr, keys):
    """Preview stored camera references and output paths without activating setups."""
    entries = []
    by_output, by_extra = {}, {}
    for setup in expand(mgr, keys):
        entry = QueueEntry(setup)
        entries.append(entry)
        camera = _stored_values(mgr, setup, "camera").get("camera")
        if camera:
            node = nodes.resolve(camera)
            if node is None or not nodes.is_camera(node):
                entry.issues.append("Stored camera unavailable")
        entry.issues.extend(template_issues(mgr, setup))
        try:
            entry.output = planned_output(mgr, setup)
        except (ValueError, KeyError, IndexError, AttributeError, TypeError):
            if not entry.issues:
                entry.issues.append("Invalid output template")
        if entry.output:
            by_output.setdefault(os.path.normcase(entry.output), []).append(entry)
        for key, path in _planned_extra(mgr, setup):
            by_extra.setdefault(os.path.normcase(path), []).append(entry)

    for matching_entries in by_output.values():
        if len(matching_entries) > 1:
            for entry in matching_entries:
                entry.issues.append("Shared output path (renamed per setup while rendering)")
        if _exists(matching_entries[0].output):
            for entry in matching_entries:
                entry.issues.append("Output file already exists (kept: this render saves under the next free name)")
    for matching_entries in by_extra.values():
        if len(matching_entries) > 1:
            for entry in matching_entries:
                if "Shared V-Ray raw/channels path (renamed per setup while rendering)" not in entry.issues:
                    entry.issues.append("Shared V-Ray raw/channels path (renamed per setup while rendering)")
    return entries


# --------------------------------------------------------------------------- output files of one render

_SAFE = re.compile(r"[^\w\-]+")


def _vray_paths():
    """[(key, flag_prop_names, path_prop_names)] for V-Ray raw and split output."""
    from ..modules import render_elements as rel
    return [("vray_raw", rel.VRAY_PROPS["vray_raw"], rel.VRAY_PROPS["vray_raw_path"]),
            ("vray_split", rel.VRAY_PROPS["vray_split"], rel.VRAY_PROPS["vray_split_path"])]


class _Slot:
    """One file the coming render writes, with a way to change it and put it back.
    deep: the renderer may put it in sub folders (V-Ray channels with output_separateFolders).
    undo: extra clean-up after the render (a switch the batch turned on only for this render)."""

    def __init__(self, kind, path, setter, deep=False, undo=None):
        self.kind, self.path, self.original, self._set = kind, path, path, setter
        self.deep, self._undo = deep, undo

    def set(self, path):
        self._set(path)
        self.path = path

    def restore(self):
        if self.path != self.original:
            self._set(self.original)
            self.path = self.original
        if self._undo is not None:
            undo, self._undo = self._undo, None
            undo()


def _element_slots(rel, mgr_):
    """[(name, path)] of enabled elements that have a file name, if elements are active."""
    if not mgr_.GetElementsActive():
        return []
    out = []
    for i, el in rel.elements():
        if el.enabled:
            p = str(mgr_.GetRenderElementFilename(i) or "")
            if p:
                out.append((i, rel.element_name(el), p))
    return out


def _channels_path(main, element_file):
    """Where V-Ray channels go when the batch has to switch them on: the folder of the first element file,
    named after the main output (D:/r/Dusk.png + D:/r/el/x_Refl.exr -> D:/r/el/Dusk.exr ->
    V-Ray writes D:/r/el/Dusk.VRayReflection.0000.exr ...)."""
    folder = os.path.dirname(element_file)
    stem = os.path.splitext(os.path.basename(main))[0].rstrip("#._") if main else ""
    ext = os.path.splitext(element_file)[1] or ".exr"
    return os.path.join(folder, (stem or "elements") + ext)


def _output_slots():
    """Every file the next production render writes, read from the scene after activation.

    V-Ray with its frame buffer on ignores the 3ds Max element file names (checked live, V-Ray 7): the
    elements are written only as V-Ray separate channels. So for that case the element files are not
    expected; instead, if elements have file names and separate channels are off, the batch switches the
    channels on for this render (next to the element files) and off again afterwards."""
    slots = []
    main = str(rt.rendOutputFilename or "")
    if main and rt.rendSaveFile:
        slots.append(_Slot("output", main, lambda p: setattr(rt, "rendOutputFilename", p)))
    try:
        from ..modules import render_elements as rel
        mgr_ = rel.manager()
        els = _element_slots(rel, mgr_)
        vray = rel._is_vray()
        r = rprops.current() if vray else None
        vfb = vray and rel.vfb_on(r)
        if not vfb:
            for i, name, p in els:
                slots.append(_Slot("element " + name, p, lambda v, i=i: mgr_.SetRenderElementFilename(i, v)))
        if vray:
            deep = bool(rprops.read(r, ["output_separateFolders"]))
            split_names = rel.VRAY_PROPS["vray_split_path"]
            for key, flag_names, path_names in _vray_paths():
                if not vfb:
                    continue  # raw and channel files are V-Ray frame buffer output: none without it (checked live)
                if rprops.read(r, flag_names):
                    p = rprops.read(r, path_names)
                    if isinstance(p, str) and p:
                        if key == "vray_split":
                            rel.arm_split(r)
                            slots.append(_Slot("elements (V-Ray channels)" if els else key, p,
                                               lambda v, r=r: rel.set_split_path(r, v), deep=deep))
                        else:
                            slots.append(_Slot(key, p, lambda v, n=path_names, r=r: rprops.write(r, n, v)))
            if vfb and els and not rprops.read(r, rel.VRAY_PROPS["vray_split"]):
                old = rprops.read(r, split_names)
                flag = rprops.find_prop(r, rel.VRAY_PROPS["vray_split"])
                p = _channels_path(main if main and rt.rendSaveFile else "", els[0][2])

                def undo(r=r, old=old, flag=flag):
                    rt.setProperty(r, rt.Name(flag), False)
                    if isinstance(old, str):
                        rprops.write(r, split_names, old)
                rel.set_split_path(r, p)
                rt.setProperty(r, rt.Name(flag), True)
                slots.append(_Slot("elements (V-Ray channels)", p, lambda v, r=r: rel.set_split_path(r, v),
                                   deep=deep, undo=undo))
    except Exception:  # elements are optional; the main output still renders
        pass
    return slots


def _with_suffix(path, suffix, taken, on_disk=True, deep=False):
    """`path` with `_suffix` before the extension (and before a #### frame tail); the first name that is
    neither used in this batch nor on disk. suffix "" numbers the name: view_2.exr, view_3.exr ..."""
    root, ext = os.path.splitext(path)
    trail = ""
    m = re.search(r"([._]?#+|[._]\d{4})$", root)  # keep a frame-number tail last: name.####.exr
    if m:
        root, trail = root[:m.start()], m.group(0)
    n = 1 if suffix else 2
    while True:
        tail = suffix if n == 1 else ("%s_%d" % (suffix, n) if suffix else str(n))
        cand = "%s_%s%s%s" % (root, tail, trail, ext)
        if os.path.normcase(cand) not in taken and not (on_disk and _exists(cand, deep)):
            return cand
        n += 1


KEEP, OVERWRITE, SKIP = "keep", "overwrite", "skip"
EXISTING = (KEEP, OVERWRITE, SKIP)


def _make_unique(slots, setup_name, taken, existing=KEEP):
    """Give every file of this render a name no earlier render of this batch used; with existing="keep"
    also one that is not on disk yet (files of an earlier batch are never overwritten). Returns notes."""
    shared, kept = [], []
    suffix = _SAFE.sub("_", setup_name).strip("_") or "setup"
    for s in slots:
        key = os.path.normcase(s.path)
        if key in taken:
            # with existing="overwrite" an old file of the new name is overwritten, as asked
            new = _with_suffix(s.path, suffix, taken, on_disk=existing == KEEP, deep=s.deep)
            s.set(new)
            shared.append("%s -> %s" % (s.kind, os.path.basename(new)))
        elif existing == KEEP and _exists(s.path, s.deep):
            new = _with_suffix(s.path, "", taken, deep=s.deep)
            s.set(new)
            kept.append("%s -> %s" % (s.kind, os.path.basename(new)))
        taken.add(os.path.normcase(s.path))
    notes = []
    if shared:
        notes.append("renamed (same file as an earlier setup): " + ", ".join(shared))
    if kept:
        notes.append("existing files kept, saved as: " + ", ".join(kept))
    return notes


def _family_rx(path):
    """Regex for the files a renderer really writes for `path`: the name itself, a frame number added by
    Max (name0000.png) or V-Ray (raw.0000.exr), a V-Ray channel name (split.VRayReflection.exr) or both."""
    stem, ext = os.path.splitext(os.path.basename(path))
    stem = stem.rstrip("#._") if stem.rstrip("#._") else stem
    return re.compile(re.escape(stem) + r"(\.[^.\\/]+?)?([._]?\d{4,})?" + re.escape(ext) + "$", re.I)


def family(path, deep=False):
    """Existing files that belong to `path` (see _family_rx), as full paths. deep: also one level of sub
    folders (V-Ray separate folders: <folder>/<channel>/<name>.<channel>.0000.exr)."""
    folder = os.path.dirname(path) or "."
    rx = _family_rx(path)
    out = []
    try:
        for e in os.scandir(folder):
            if e.is_file() and rx.match(e.name):
                out.append(e.path)
            elif deep and e.is_dir():
                try:
                    out += [x.path for x in os.scandir(e.path) if x.is_file() and rx.match(x.name)]
                except OSError:
                    pass
    except OSError:
        return []
    return out


def _exists(path, deep=False):
    return bool(family(path, deep))


def _written(path, since, deep=False):
    """True if the render wrote `path`, or a frame-numbered / channel file of it."""
    for f in family(path, deep):
        try:
            if os.path.getmtime(f) >= since:
                return True
        except OSError:
            pass
    return False


# --------------------------------------------------------------------------- no modal dialogs

_DIALOG_MXS = r"""
global SM_batchDialogs = #()
global SM_batchPress
fn SM_batchPress hwnd captions = (
    local done = false
    for c in (UIAccessor.GetChildWindows hwnd) while not done do (
        local t = UIAccessor.GetWindowText c
        if t != undefined do (
            t = toLower (substituteString t "&" "")
            if findItem captions t > 0 do ( UIAccessor.PressButton c; done = true )
        )
    )
    done
)
global SM_batchDialogCB
fn SM_batchDialogCB = (
    local hwnd = DialogMonitorOPS.GetWindowHandle()
    local title = UIAccessor.GetWindowText hwnd
    if title == undefined do title = ""
    local lt = toLower title
    local answered = ""
    if matchPattern lt pattern:"*file exists*" or matchPattern lt pattern:"*files exist*" or matchPattern lt pattern:"*overwrite*" then (
        if SM_batchPress hwnd #("overwrite", "yes", "replace", "ok") do answered = "overwrite"
    ) else if matchPattern lt pattern:"*missing*" then (
        if SM_batchPress hwnd #("continue", "ok", "close") do answered = "continue"
    ) else if not (matchPattern lt pattern:"*render*") do (
        local btns = #()
        for c in (UIAccessor.GetChildWindows hwnd) do (
            local t = UIAccessor.GetWindowText c
            if (UIAccessor.GetWindowClassName c) == "Button" and t != undefined and t != "" do append btns c
        )
        if btns.count == 1 do (
            local t = toLower (substituteString (UIAccessor.GetWindowText btns[1]) "&" "")
            if t == "ok" or t == "close" do ( UIAccessor.PressButton btns[1]; answered = t )
        )
    )
    -- render progress windows and frame buffers (Rendering - x.png, Arnold RenderView, V-Ray frame buffer,
    -- 3ds Max frame windows titled "CamA, ACEScg, RGBA Color 16 Bits/Channel (1:1)")
    -- open with every render and close on their own: answer nothing and keep them out of the log
    if answered != "" or not (title == "" or matchPattern lt pattern:"*render*" or matchPattern lt pattern:"*frame buffer*" or matchPattern lt pattern:"*bits/channel*") do
        append SM_batchDialogs (title + " -> " + (if answered == "" then "left open" else answered))
    true
)
"""
_dialog_ready = False


class Unattended:
    """Context: quiet mode on, dialog watcher installed; both put back on exit, even after an error."""

    def __enter__(self):
        global _dialog_ready
        self.quiet = None
        self.watch = False
        try:
            self.quiet = bool(rt.GetQuietMode())
            rt.SetQuietMode(True)
        except Exception:
            self.quiet = None
        try:
            if not _dialog_ready:
                rt.execute(_DIALOG_MXS)
                _dialog_ready = True
            rt.execute("SM_batchDialogs = #(); DialogMonitorOPS.UnRegisterNotification id:#sm_batch; "
                       "DialogMonitorOPS.RegisterNotification SM_batchDialogCB id:#sm_batch; "
                       "DialogMonitorOPS.Enabled = true")
            self.watch = True
        except Exception:
            self.watch = False
        return self

    def dialogs(self):
        """Dialogs seen since the last call (title -> what was pressed)."""
        if not self.watch:
            return []
        try:
            seen = [str(x) for x in (rt.execute("SM_batchDialogs") or [])]
            rt.execute("SM_batchDialogs = #()")
            return seen
        except Exception:
            return []

    def __exit__(self, *exc):
        if self.watch:
            try:
                rt.execute("DialogMonitorOPS.UnRegisterNotification id:#sm_batch")
            except Exception:
                pass
        if self.quiet is not None:
            try:
                rt.SetQuietMode(self.quiet)
            except Exception:
                pass
        return False


def abort_current_render():
    """Best effort: press Cancel on Max's 'Rendering' progress dialog (CHECK IN MAX)."""
    try:
        rt.execute("for h in UIAccessor.GetPopupDialogs() where matchPattern (UIAccessor.GetWindowText h) "
                   "pattern:\"Rendering*\" do UIAccessor.PressButtonByName h \"Cancel\"")
    except Exception:
        pass


# --------------------------------------------------------------------------- one render

def _policy(existing, skip_existing):
    existing = SKIP if skip_existing else (existing or KEEP)
    if existing not in EXISTING:
        raise ValueError("existing must be one of %s, not %r" % (", ".join(EXISTING), existing))
    return existing


def render_one(mgr, setup, taken, guard=None, skip_existing=False, existing=KEEP):
    """Activate `setup`, give its files names no earlier render used, render, check the files.
    existing: what to do with files already on disk from before this batch:
      keep (default) - leave them, this render saves under the next free name (view_2.exr)
      overwrite      - replace them
      skip           - do not render a setup whose files all exist (otherwise like keep)
    Returns a status string."""
    existing = _policy(existing, skip_existing)
    bad = template_issues(mgr, setup)
    if bad:  # do not spend an hour rendering into a path Windows refuses
        return "failed: " + "; ".join(bad)
    errors = mgr.apply(setup["id"])
    try:
        rt.renderSceneDialog.close()  # Max ignores render settings changed while the dialog is open
    except Exception:
        pass
    slots = _output_slots()
    if existing == SKIP and slots and all(_exists(s.path, s.deep) for s in slots):
        return "skipped: output exists"
    notes = _make_unique(slots, setup["name"], taken, existing)
    try:
        for s in slots:
            folder = os.path.dirname(s.path)
            if folder:
                os.makedirs(folder, exist_ok=True)
        t0 = time.time() - 1
        rt.execute("max quick render")
        missing = [s.kind for s in slots if not _written(s.path, t0, s.deep)]
    finally:
        for s in slots:  # the setup keeps its stored paths; the renames were for this render only
            try:
                s.restore()
            except Exception:
                pass
    dialogs = guard.dialogs() if guard else []
    if not slots:
        status = "rendered, nothing saved (Save file is off)"
    elif missing and len(missing) == len(slots):
        status = "failed: no file written (cancelled or render error)"
    elif missing:
        status = "ok, but not written: " + ", ".join(missing)
    else:
        status = "ok"
    extra = list(errors or []) + notes + ["dialog " + d for d in dialogs]
    return status + ("" if not extra else " (" + "; ".join(extra) + ")")


# --------------------------------------------------------------------------- batch (blocking, and as a job)

_job = None


def busy():
    """True while a batch is rendering (bridge refuses scene changes meanwhile)."""
    return _job is not None and _job["state"] == "running"


def render_setups(mgr, keys, on_progress=None, should_cancel=None, skip_existing=False, existing=KEEP):
    """Render setups in order, blocking. Returns a list of (path, status). existing: see render_one."""
    global _job
    existing = _policy(existing, skip_existing)
    setups = expand(mgr, keys)
    if busy():
        raise RuntimeError("A batch render is already running")
    results, taken = [], set()
    _job = _new_job(setups)
    try:
        with Unattended() as guard:
            for i, s in enumerate(setups):
                if (should_cancel and should_cancel()) or _job["cancel"]:
                    results.extend((mgr.path(x), "cancelled") for x in setups[i:])
                    break
                if on_progress:
                    on_progress(i, len(setups), mgr.path(s))
                _job.update(index=i, current=mgr.path(s))
                try:
                    st = render_one(mgr, s, taken, guard, existing=existing)
                except Exception as e:
                    st = "failed: %s" % e
                results.append((mgr.path(s), st))
                _job["results"].append({"setup": mgr.path(s), "status": st})
    finally:
        _job.update(state="cancelled" if _job["cancel"] else "done", current="", finished=time.time())
    if on_progress:
        on_progress(len(setups), len(setups), "")
    return results


def _new_job(setups):
    return {"state": "running", "total": len(setups), "index": 0, "current": "", "results": [],
            "cancel": False, "started": time.time(), "finished": None, "ids": [s["id"] for s in setups]}


def start(mgr, keys, skip_existing=False, existing=KEEP):
    """Start a batch that renders one setup per Qt event-loop turn; returns at once. existing: see render_one."""
    global _job
    existing = _policy(existing, skip_existing)
    if busy():
        raise RuntimeError("A batch render is already running")
    setups = expand(mgr, keys)
    if not setups:
        raise ValueError("Nothing to render")
    _job = job = _new_job(setups)
    guard = Unattended().__enter__()
    taken = set()

    def finish():
        guard.__exit__(None, None, None)
        job.update(state="cancelled" if job["cancel"] else "done", current="", finished=time.time())

    def step():
        i = len(job["results"])
        if job["cancel"]:
            job["results"].extend({"setup": mgr.path(s), "status": "cancelled"} for s in setups[i:])
            return finish()
        if i >= len(setups):
            return finish()
        s = setups[i]
        job.update(index=i, current=mgr.path(s))
        try:
            st = render_one(mgr, s, taken, guard, existing=existing)
        except Exception as e:
            st = "failed: %s" % e
        job["results"].append({"setup": mgr.path(s), "status": st})
        _schedule(step)

    _schedule(step)
    return status()


def _schedule(fn):
    try:
        from PySide6 import QtCore
        if QtCore.QCoreApplication.instance() is not None:
            QtCore.QTimer.singleShot(50, fn)  # lets the bridge answer status/cancel between renders
            return
    except ImportError:
        pass
    fn()


def status():
    if _job is None:
        return {"state": "idle"}
    j = {k: v for k, v in _job.items() if k != "ids"}
    j["done"] = sum(1 for r in _job["results"] if r["status"] != "cancelled")
    j["cancelled"] = len(_job["results"]) - j["done"]
    j["elapsed"] = round((_job["finished"] or time.time()) - _job["started"], 1)
    return j


def cancel(now=False):
    """Stop after the current setup; now=True also tries to abort the frame being rendered."""
    if busy():
        _job["cancel"] = True
        if now:
            abort_current_render()
    return status()
