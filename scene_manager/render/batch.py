"""Local batch render: activate each setup and run a production render (same as Render / F9).

A batch must run unattended (overnight, nobody at the PC). Three things used to stop it:
1. Every setup wrote the same file (typically the V-Ray raw/split path from the baseline), so the
   second render stopped on the modal "File Exists" dialog. Now each render's output files are
   collected after activation; a file already written earlier in this batch gets the setup name
   appended (Dusk -> view_Dusk.exr), only for that render, then the stored path is put back.
2. Any modal dialog (File Exists from a previous run, Missing External Files, a plug-in's message)
   waits for a click. The batch runs in 3ds Max quiet mode and a DialogMonitorOPS watcher answers
   the known dialogs (Overwrite / Continue / a single OK) and logs every dialog it saw.
3. The whole batch was one blocking call: no progress, no cancel. `start()` now runs it as a job,
   one setup per Qt timer tick, so the bridge answers `status()` and `cancel()` between renders.

Max API used: SetQuietMode / GetQuietMode, DialogMonitorOPS (RegisterNotification, UnRegisterNotification,
Enabled, GetWindowHandle), UIAccessor (GetWindowText, GetChildWindows, PressButton, GetPopupDialogs),
"max quick render", renderSceneDialog.close(), RenderElementMgr Get/SetRenderElementFilename.
CHECK IN MAX: the exact button captions of the "File Exists" dialog (we accept Overwrite/Yes/Replace/OK)
and that pressing Cancel on the "Rendering" progress dialog aborts the current frame.
"""
import os
import re
import time
from dataclasses import dataclass, field

from pymxs import runtime as rt

from ..core import nodes, tokens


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
        if os.path.isfile(matching_entries[0].output):
            for entry in matching_entries:
                entry.issues.append("Output file already exists")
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
    """One file the coming render writes, with a way to change it and put it back."""

    def __init__(self, kind, path, setter):
        self.kind, self.path, self.original, self._set = kind, path, path, setter

    def set(self, path):
        self._set(path)
        self.path = path

    def restore(self):
        if self.path != self.original:
            self._set(self.original)
            self.path = self.original


def _output_slots():
    """Every file the next production render writes, read from the scene after activation."""
    slots = []
    main = str(rt.rendOutputFilename or "")
    if main and rt.rendSaveFile:
        slots.append(_Slot("output", main, lambda p: setattr(rt, "rendOutputFilename", p)))
    try:
        from ..modules import render_elements as rel
        mgr_ = rel.manager()
        if mgr_.GetElementsActive():
            for i, el in rel.elements():
                if not el.enabled:
                    continue
                p = str(mgr_.GetRenderElementFilename(i) or "")
                if p:
                    slots.append(_Slot("element " + rel.element_name(el), p,
                                       lambda v, i=i: mgr_.SetRenderElementFilename(i, v)))
        if rel._is_vray():
            from . import rprops
            r = rprops.current()
            for key, flag_names, path_names in _vray_paths():
                if rprops.read(r, flag_names):
                    p = rprops.read(r, path_names)
                    if isinstance(p, str) and p:
                        slots.append(_Slot(key, p, lambda v, n=path_names, r=r: rprops.write(r, n, v)))
    except Exception:  # elements are optional; the main output still renders
        pass
    return slots


def _with_suffix(path, suffix, taken):
    root, ext = os.path.splitext(path)
    trail = ""
    m = re.search(r"([._]?#+|[._]\d{4})$", root)  # keep a frame-number tail last: name.####.exr
    if m:
        root, trail = root[:m.start()], m.group(0)
    n, cand = 1, "%s_%s%s%s" % (root, suffix, trail, ext)
    while os.path.normcase(cand) in taken:
        n += 1
        cand = "%s_%s_%d%s%s" % (root, suffix, n, trail, ext)
    return cand


def _make_unique(slots, setup_name, taken):
    """Rename files this batch already wrote (or another slot of this render uses). Returns notes."""
    notes = []
    suffix = _SAFE.sub("_", setup_name).strip("_") or "setup"
    for s in slots:
        key = os.path.normcase(s.path)
        if key in taken:
            new = _with_suffix(s.path, suffix, taken)
            s.set(new)
            notes.append("%s -> %s" % (s.kind, os.path.basename(new)))
            key = os.path.normcase(new)
        taken.add(key)
    return ["renamed (same file as an earlier setup): " + ", ".join(notes)] if notes else []


def _written(path, since):
    """True if the render wrote `path`, or a frame-numbered file of it (name0000.ext, name.0000.exr)."""
    try:
        if os.path.isfile(path) and os.path.getmtime(path) >= since:
            return True
        folder = os.path.dirname(path) or "."
        stem, ext = os.path.splitext(os.path.basename(path))
        stem = stem.rstrip("#._")
        for f in os.listdir(folder):
            if f.lower().startswith(stem.lower()) and f.lower().endswith(ext.lower()):
                if os.path.getmtime(os.path.join(folder, f)) >= since:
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
    if matchPattern lt pattern:"*file exists*" or matchPattern lt pattern:"*overwrite*" then (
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
    -- render progress windows and frame buffers (Rendering - x.png, Arnold RenderView, V-Ray frame buffer)
    -- open with every render and close on their own: answer nothing and keep them out of the log
    if answered != "" or not (title == "" or matchPattern lt pattern:"*render*" or matchPattern lt pattern:"*frame buffer*") do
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

def render_one(mgr, setup, taken, guard=None, skip_existing=False):
    """Activate `setup`, give its files unique names within the batch, render, check the files.
    Returns a status string."""
    bad = template_issues(mgr, setup)
    if bad:  # do not spend an hour rendering into a path Windows refuses
        return "failed: " + "; ".join(bad)
    errors = mgr.apply(setup["id"])
    try:
        rt.renderSceneDialog.close()  # Max ignores render settings changed while the dialog is open
    except Exception:
        pass
    slots = _output_slots()
    notes = _make_unique(slots, setup["name"], taken)
    try:
        if skip_existing and slots and all(os.path.isfile(s.path) for s in slots):
            return "skipped: output exists"
        for s in slots:
            folder = os.path.dirname(s.path)
            if folder:
                os.makedirs(folder, exist_ok=True)
        t0 = time.time() - 1
        rt.execute("max quick render")
        missing = [s.kind for s in slots if not _written(s.path, t0)]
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


def render_setups(mgr, keys, on_progress=None, should_cancel=None, skip_existing=False):
    """Render setups in order, blocking. Returns a list of (path, status)."""
    global _job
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
                    st = render_one(mgr, s, taken, guard, skip_existing)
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


def start(mgr, keys, skip_existing=False):
    """Start a batch that renders one setup per Qt event-loop turn; returns at once."""
    global _job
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
            st = render_one(mgr, s, taken, guard, skip_existing)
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
