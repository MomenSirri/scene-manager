"""Setup tree (folders + setups), inheritance, capture and apply.

UI, batch render and the Claude bridge all go through this class.

Inheritance: every folder and setup stores, per module, an optional `enabled` flag and only the
property values it overrides. The effective values of a setup are merged from the top folder
down to the setup; the nearest explicit `enabled` wins.
"""
import copy
import json
import time
import traceback
import uuid

from pymxs import runtime as rt

from . import nodes, registry, storage, tokens, validate
from .undo import undo_step

_instance = None


class AmbiguousName(KeyError):
    """A bare name matches setups or folders in more than one place (re-test 2026-12-18, #4)."""

    def __init__(self, key, paths):
        self.paths = list(paths)
        super().__init__(key)
        self.msg = "%r is in %d places: %s. Use the full path, e.g. %r" % (
            key, len(self.paths), ", ".join(self.paths), self.paths[0])

    def __str__(self):
        return self.msg


class _SceneChecks:
    """What validate.check needs from the scene and the setup data (custom tokens, files, layers)."""

    def __init__(self, mgr):
        self.mgr = mgr

    def custom_tokens(self):
        names = set()
        for it in list(self.mgr.items) + [{"modules": {"output_builder": {"values": self.mgr.baseline.get("output_builder") or {}}}}]:
            vals = ((it.get("modules") or {}).get("output_builder") or {}).get("values") or {}
            custom = vals.get("custom")
            if isinstance(custom, dict):
                names.update(str(k).strip().strip("{}") for k in custom)
        return sorted(n for n in names if n)

    def missing_file(self, path):
        from ..env.renderers import missing_file
        return missing_file(path)

    def layer_exists(self, name):
        try:
            return rt.LayerManager.getLayerFromName(name) is not None
        except Exception:
            return True  # cannot tell: leave it to activation, which reports missing layers


def _scene_redraw(on):
    """disableSceneRedraw()/enableSceneRedraw() (MAXScript). Returns True when the call went through."""
    try:
        (rt.enableSceneRedraw if on else rt.disableSceneRedraw)()
        return True
    except Exception:
        return False


class _RenderDialog:
    """Keeps an open Render Setup dialog in step with an apply, without closing it.

    While the dialog is open, a later commit (closing it, rendering) writes the dialog's values back,
    so settings changed by script would be lost. Closing and reopening it around every apply fixed
    that but made the window flash on every click. Instead: commit the user's pending edits first,
    apply, then renderSceneDialog.update() so the dialog shows the new values (checked in Max 2026:
    values survive a later commit). Only a renderer switch, which changes the dialog's tabs, still
    closes and reopens it, once."""

    def __init__(self, switching):
        self.open = bool(rt.renderSceneDialog.isOpen())
        self.closed = self.open and switching
        if self.closed:
            rt.renderSceneDialog.close()
        elif self.open:
            rt.renderSceneDialog.commit()

    def done(self):
        if self.closed:
            rt.renderSceneDialog.open()
        elif self.open:
            rt.renderSceneDialog.update()


def get_manager():
    global _instance
    if _instance is None:
        _instance = SetupManager()
    return _instance


class SetupManager:
    def __init__(self):
        self._listeners = []
        self.data = storage.empty()
        self.last_apply_ms = None
        self._index = None  # {id: item}, dropped on every commit/reload
        self.reload()

    # ---- listeners -------------------------------------------------------
    def add_listener(self, fn):
        if fn not in self._listeners:
            self._listeners.append(fn)

    def remove_listener(self, fn):
        if fn in self._listeners:
            self._listeners.remove(fn)

    def _notify(self):
        for fn in list(self._listeners):
            try:
                fn()
            except Exception:
                traceback.print_exc()

    def commit(self, notify=True):
        self._index = None
        try:
            storage.save(self.data)
        except Exception:
            # Memory must not drift from what the scene holds: go back to the stored state, then report.
            self.reload()
            raise
        if notify:
            self._notify()

    def _save_quiet(self):
        """Store bookkeeping (the active setup) without failing an activation, e.g. in read-only mode."""
        try:
            storage.save(self.data)
        except storage.ReadOnlyError:
            pass
        except Exception as e:
            print("Scene Manager: could not store the active setup: %s" % e)

    def reload(self):
        self._index = None
        self.data = storage.load()
        self._notify()

    # ---- data safety -------------------------------------------------------
    def data_status(self):
        """What load found (ok / empty / repaired / recovered / newer) and the backups kept in the scene."""
        st = dict(storage.STATUS)
        st["backups"] = [{k: b.get(k) for k in ("time", "reason", "file", "size")} for b in storage.backups()]
        st["setups"] = len(self.setups())
        return st

    def restore_backup(self, index=-1):
        """Replace the setups with backup `index` (default: the newest). The current setups are backed up first."""
        lst = storage.backups()
        if not lst:
            raise KeyError("This scene has no Scene Manager backups")
        try:
            b = lst[int(index)]
        except (IndexError, ValueError, TypeError):
            raise KeyError("No backup %r; there are %d" % (index, len(lst)))
        data, issues, newer = storage.parse(b["raw"])  # ValueError: still unreadable (copy is on disk)
        if newer:
            raise ValueError("That backup is from a newer Scene Manager; update the tool to restore it")
        storage.keep_backup(storage.dumps(self.data), "before restoring the backup of %s" % b.get("time"))
        self.data = data
        self.commit()
        return {"restored": b.get("time"), "setups": len(self.setups()), "repaired": issues}

    def import_data(self, data, folder_name=None, parent=None):
        """Add the tree of another scene's data (Merge, XRef, .max import) under a new folder.

        Ids are renewed so nothing collides with this scene. Returns the new folder (or None if no setups)."""
        data = copy.deepcopy(data)
        storage.sanitize(data)
        src = [i for i in data["items"]]
        if not any(i["type"] == "setup" for i in src):
            return None
        root = None
        if folder_name:
            root = self._insert(storage.new_item("folder", folder_name), parent)
        new_ids = {i["id"]: uuid.uuid4().hex for i in src}
        for i in src:
            i["id"] = new_ids[i["id"]]
            i["parent"] = new_ids.get(i.get("parent")) or (root["id"] if root else parent)
            self.items.append(i)
        self._index = None
        self.commit()
        return root

    # ---- tree queries ------------------------------------------------------
    @property
    def items(self):
        return self.data["items"]

    @property
    def active_id(self):
        return self.data.get("active")

    def setups(self):
        return [i for i in self.items if i["type"] == "setup"]

    def children(self, parent_id):
        return [i for i in self.items if i.get("parent") == parent_id]

    def descendants(self, item_id):
        """Everything below an item, depth first. Safe on a damaged tree (a loop is walked once)."""
        kids = {}
        for i in self.items:
            kids.setdefault(i.get("parent"), []).append(i)
        out, seen, stack = [], {item_id}, list(reversed(kids.get(item_id, [])))
        while stack:
            c = stack.pop()
            if c["id"] in seen:
                continue
            seen.add(c["id"])
            out.append(c)
            stack.extend(reversed(kids.get(c["id"], [])))
        return out

    def chain(self, item):
        """Ancestors from the top folder down to the item itself."""
        out, seen = [], set()
        while item is not None and item["id"] not in seen:
            seen.add(item["id"])
            out.insert(0, item)
            item = self.get(item.get("parent")) if item.get("parent") else None
        return out

    def path(self, item):
        return " / ".join(i["name"] for i in self.chain(item))

    def get(self, key):
        """Find by id, by name, or by path 'Folder / Setup' (case-insensitive)."""
        if key is None:
            return None
        if isinstance(key, dict):
            key = key.get("id")
        if not isinstance(key, str):
            return None
        if self._index is None:
            self._index = {i["id"]: i for i in self.items}
        hit = self._index.get(key)
        if hit is not None:
            return hit
        for i in self.items:  # added since the last commit
            if i["id"] == key:
                return i
        k = str(key).strip().lower()
        # A full path first: "Street / Dusk" ("Street/Dusk" works too). A top-level item's path is its
        # name, so "Street" means the top-level one even when a folder deeper down is also called Street.
        kp = validate.PATH_SEPARATOR.join(p.strip() for p in k.split("/")) if "/" in k else k
        for i in self.items:
            if self.path(i).lower() in (k, kp):
                return i
        hits = [i for i in self.items if i["name"].lower() == k]
        if len(hits) > 1:
            # Two setups (or a setup and a folder) share this name in different folders. Picking the
            # first one silently activated, rendered or overwrote the wrong setup.
            raise AmbiguousName(str(key).strip(), [self.path(i) for i in hits])
        return hits[0] if hits else None

    def require(self, key):
        i = self.get(key)
        if i is None:
            raise KeyError("No setup or folder %r" % key)
        return i

    def find_child(self, parent_id, name):
        """The item called `name` directly inside folder parent_id (None = top level), or None."""
        k = str(name).strip().lower()
        for i in self.children(parent_id):
            if i["name"].lower() == k:
                return i
        return None

    def same_name_elsewhere(self, item):
        """Paths of other items with this item's name (in other folders): shown as a warning."""
        k = item["name"].lower()
        return [self.path(i) for i in self.items if i is not item and i["name"].lower() == k]

    def unique_name(self, base, parent=None, exclude=None):
        names = {i["name"].lower() for i in self.children(parent) if i is not exclude}
        if base.lower() not in names:
            return base
        n = 2
        while ("%s %d" % (base, n)).lower() in names:
            n += 1
        return "%s %d" % (base, n)

    # ---- inheritance -------------------------------------------------------
    def module_state(self, item, key):
        """Effective state of one module: enabled, values, and where each value comes from."""
        enabled, values, source = False, {}, {}
        m = registry.get(key)
        for node in self.chain(item):
            entry = node["modules"].get(key)
            if not entry:
                continue
            if entry.get("enabled") is not None:
                enabled = bool(entry["enabled"])
            own = entry.get("values") or {}
            values = m.merge(values, own) if m is not None else dict(values, **own)  # M2: tables merge per row
            for p in own:
                source[p] = node["id"]
        return {"enabled": enabled, "values": values, "source": source}

    def effective(self, item):
        """{module_key: values} for every enabled module of the item."""
        out = {}
        for m in registry.modules():
            st = self.module_state(item, m.key)
            if st["enabled"]:
                out[m.key] = st["values"]
        return out

    def context(self, item):
        eff = self.effective(item)
        ctx = tokens.base_context()
        ctx["setup"] = item["name"]
        ctx["folder"] = self.get(item["parent"])["name"] if item.get("parent") and self.get(item["parent"]) else ""
        ctx["camera"] = self._camera_name(eff)
        out = eff.get("output") or {}
        ctx["width"] = out.get("width", ctx["width"])
        ctx["height"] = out.get("height", ctx["height"])
        for m in registry.modules():  # optional hook: modules may add tokens (e.g. Output builder)
            hook = getattr(m, "extend_context", None)
            if hook and m.key in eff:
                hook(ctx, eff[m.key])
        return ctx

    def _camera_name(self, eff):
        """{camera}: the camera this setup renders through. The setup's own (or its folder's) camera,
        else the baseline's, else the one the active viewport shows now (a setup without a Camera
        module leaves the viewport alone, so that is the camera it renders). Current node name, so a
        renamed camera gives its new name."""
        refs = [(eff.get("camera") or {}).get("camera"), (self.baseline.get("camera") or {}).get("camera")]
        for r in refs:
            if r:
                try:
                    n = nodes.resolve(r)
                except Exception:
                    n = None
                return str(n.name) if n is not None else str(r.get("name") or "nocam")
        try:
            cam = rt.viewport.getCamera()
            if cam is not None:
                return str(cam.name)
        except Exception:
            pass
        return "nocam"

    def summary(self, item, key):
        st = self.module_state(item, key)
        m = registry.get(key)
        if not st["enabled"] or m is None:
            return ""
        try:
            return m.summary(st["values"])
        except Exception:
            return "?"

    def describe(self, item):
        item = self.require(item)
        return ["%s: %s" % (m.label, self.summary(item, m.key))
                for m in registry.modules() if self.module_state(item, m.key)["enabled"]]

    # ---- create / edit ---------------------------------------------------
    def _insert(self, item, parent, after=None):
        if parent:
            p = self.require(parent)  # id, name or path
            parent = p["id"] if p["type"] == "folder" else p.get("parent")
        item["parent"] = parent or None
        item["name"] = self.unique_name(validate.check_name(item["name"], item["type"]), parent, exclude=item)
        if after is not None and after in self.items:
            self.items.insert(self.items.index(after) + 1, item)
        else:
            self.items.append(item)
        return item

    def add_folder(self, name="Folder", parent=None):
        f = self._insert(storage.new_item("folder", name), parent)
        self.commit()
        return f

    def add_setup(self, name=None, parent=None, keys=None, thumbnail=None, capture=True):
        s = storage.new_item("setup", name or "Setup %d" % (len(self.setups()) + 1))
        s["thumbnail"] = thumbnail
        self._insert(s, parent)
        if capture:
            self._capture_into(s, keys or [m.key for m in registry.modules() if m.available()])
        self.data["active"] = s["id"]
        self.commit()
        return s

    def _capture_into(self, item, keys=None, only_differences=True):
        """Store scene values on the item. Values equal to what it already inherits are skipped."""
        if keys is None:
            keys = [m.key for m in registry.modules() if self.module_state(item, m.key)["enabled"]] \
                or [m.key for m in registry.modules() if m.available()]
        parent = self.get(item.get("parent"))
        for k in keys:
            m = registry.get(k)
            if m is None:
                continue
            try:
                values = m.capture()
            except Exception:
                if len(keys) == 1:
                    raise
                traceback.print_exc()  # one broken module must not stop a new setup (M2)
                print("Scene Manager: %s was not captured" % m.label)
                continue
            inherited = self.module_state(parent, k) if parent else {"enabled": False, "values": {}}
            entry = item["modules"].setdefault(k, {"enabled": None, "values": {}})
            if not inherited["enabled"]:
                entry["enabled"] = True
            for p, v in values.items():
                if only_differences and inherited["values"].get(p) == v and p not in entry["values"]:
                    continue
                prop = m.prop(p)
                if only_differences and prop is not None and prop.kind == "table" and isinstance(v, dict) \
                        and isinstance(inherited["values"].get(p), dict):
                    # M2: store only the rows that differ from what the folder already gives
                    inh = inherited["values"][p]
                    v = {r: c for r, c in v.items() if inh.get(r) != c}
                    if not v and p not in entry["values"]:
                        continue
                entry["values"][p] = v

    def capture(self, key, keys=None):
        item = self.require(key)
        self._capture_into(item, keys)
        self.commit()
        return item

    def set_values(self, key, module_key, values):
        """Override properties on an item (merge)."""
        if registry.get(module_key) is None:
            raise KeyError("Unknown module %r" % module_key)
        item = self.require(key)
        own = (item["modules"].get(module_key) or {}).get("values") or {}
        values = validate.check(registry.get(module_key), values, own, scene=_SceneChecks(self))  # raises before anything changes
        entry = item["modules"].setdefault(module_key, {"enabled": None, "values": {}})
        if not self.module_state(item, module_key)["enabled"]:
            entry["enabled"] = True
        entry["values"].update(values)
        self.commit()

    def clear_value(self, key, module_key, prop):
        item = self.require(key)
        entry = item["modules"].get(module_key)
        if entry:
            entry["values"].pop(prop, None)
            self.commit()

    def set_enabled(self, key, module_key, enabled):
        """True/False overrides the folder; None means inherit."""
        item = self.require(key)
        entry = item["modules"].setdefault(module_key, {"enabled": None, "values": {}})
        entry["enabled"] = enabled
        if enabled is None and not entry["values"]:
            item["modules"].pop(module_key, None)
        self.commit()

    def remove_module(self, key, module_key):
        self.require(key)["modules"].pop(module_key, None)
        self.commit()

    def update_item(self, key, **fields):
        """name, description, tags, color, thumbnail, notes"""
        item = self.require(key)
        if "name" in fields:
            if fields["name"] is None:
                fields.pop("name")
            else:  # "" and "   " are refused, not stored (re-test 2026-12-18, #3)
                fields["name"] = self.unique_name(validate.check_name(fields["name"], item["type"]),
                                                  item.get("parent"), exclude=item)
        item.update({k: v for k, v in fields.items() if k in
                     ("name", "description", "tags", "color", "thumbnail", "notes")})
        self.commit()
        return item

    def duplicate(self, key):
        item = self.require(key)
        clones = {}
        for src in [item] + self.descendants(item["id"]):
            c = copy.deepcopy(src)
            c["id"] = uuid.uuid4().hex
            c["parent"] = clones.get(src.get("parent"), src.get("parent"))
            clones[src["id"]] = c["id"]
            if src is item:
                c["name"] = self.unique_name(item["name"] + " copy", item.get("parent"))
                self.items.insert(self.items.index(item) + 1, c)
                first = c
            else:
                self.items.append(c)
        self.commit()
        return first

    def delete(self, key):
        item = self.require(key)
        doomed = [item] + self.descendants(item["id"])
        for d in doomed:
            self.items.remove(d)
            if self.data.get("active") == d["id"]:
                self.data["active"] = None
        self.commit()

    def move(self, key, parent, index=None):
        """Re-parent an item. index = position among the new siblings."""
        item = self.require(key)
        if parent:
            p = self.require(parent)
            if p["type"] != "folder" or p is item or p in self.descendants(item["id"]):
                raise ValueError("Can only move into a folder that is not inside the item")
            parent = p["id"]  # a name or path was given: store the id
        else:
            parent = None
        if index is not None and (isinstance(index, bool) or not isinstance(index, int)):
            raise ValueError("index must be a whole number")
        self.items.remove(item)
        item["parent"] = parent
        item["name"] = self.unique_name(item["name"], parent, exclude=item)
        sibs = self.children(parent)
        if index is None or index >= len(sibs):
            self.items.append(item)
        else:
            self.items.insert(self.items.index(sibs[max(0, index)]), item)
        self.commit()

    def set_order(self, structure, reparent_only=False):
        """Rebuild order and parents from [(id, parent_id), ...] in display order (from the UI).

        reparent_only: change parents only and keep the stored order (the tree is filtered, so the
        hidden items have no display position).

        Checked as a whole before anything changes: every parent must be a folder, no item may end up
        inside itself, and no id may appear twice. A bad structure raises ValueError and the tree stays."""
        by_id = {i["id"]: i for i in self.items}
        parents, order = {}, []
        for entry in structure:
            try:
                iid, parent = entry
            except (TypeError, ValueError):
                raise ValueError("set_order: each entry must be (id, parent_id), got %r" % (entry,))
            if iid not in by_id:
                continue  # deleted meanwhile
            if iid in parents:
                raise ValueError("set_order: %r is listed twice" % by_id[iid]["name"])
            if parent is not None:
                p = by_id.get(parent)
                if p is None or p["type"] != "folder":
                    raise ValueError("set_order: parent of %r is not a folder" % by_id[iid]["name"])
            parents[iid] = parent
            order.append(iid)
        final = {i: parents.get(i, by_id[i].get("parent")) for i in by_id}
        for iid in final:  # the new tree must have no loops
            seen, cur = set(), iid
            while cur is not None:
                if cur in seen:
                    raise ValueError("set_order: %r would end up inside itself" % by_id[iid]["name"])
                seen.add(cur)
                cur = final.get(cur)
        if reparent_only:
            for iid in order:
                by_id[iid]["parent"] = parents[iid]
            self._index = None
            self.commit()
            return
        new = []
        for iid in order:
            by_id[iid]["parent"] = parents[iid]
            new.append(by_id.pop(iid))
        new.extend(by_id.values())
        self.data["items"] = new
        self._index = None
        self.commit()

    # ---- apply -----------------------------------------------------------
    def apply(self, key, only=None, undo=None):
        """Activate a setup (or just some modules). Returns a list of error strings.

        undo: label of one undo step for the scene changes (the panel passes it; batch render does not).
        Render settings and the environment are not undoable in 3ds Max; nodes, lights and layers are."""
        if undo:
            with undo_step(undo):
                return self._apply(key, only)
        return self._apply(key, only)

    def _apply(self, key, only=None):
        item = self.require(key)
        if item["type"] != "setup":
            raise ValueError("'%s' is a folder; activate a setup inside it" % item["name"])
        t0 = time.perf_counter()
        errors = []
        ctx = self.context(item)
        eff = self.effective(item)
        dialog = _RenderDialog(self._switches_renderer(eff, only))
        base_all = self.baseline
        exempt = self._baseline_exempt(eff, only)
        redraw_off = _scene_redraw(False)  # one viewport redraw at the end instead of one per module
        try:
            for m in registry.modules():
                if only and m.key not in only:
                    continue
                if not getattr(m, "touches_scene", True):
                    continue
                # M2 deterministic activation: props (and modules) the setup does not store come from
                # the scene baseline when one is captured, so the result does not depend on which
                # setup was active before. Without a baseline the current scene fills the gaps (M1).
                # Modules another module of this setup sets (a render preset) start from the scene instead.
                base = None if m.key in exempt else base_all.get(m.key)
                if m.key in exempt and m.key not in eff:
                    continue
                if m.key not in eff and base is None:
                    reset = getattr(m, "reset", None)  # optional hook: undo what earlier setups changed
                    if reset is not None and not only:
                        try:
                            reset()
                        except Exception as e:
                            traceback.print_exc()
                            errors.append("%s: %s" % (m.label, e))
                    continue
                try:
                    if base is None or any(p.key not in base for p in m.props):
                        base = m.merge(m.capture(), base)
                    values = m.merge(base, eff[m.key]) if m.key in eff else base
                    m.apply(values, ctx)
                except Exception as e:
                    traceback.print_exc()
                    errors.append("%s: %s" % (m.label, e))
        finally:
            if redraw_off:
                _scene_redraw(True)
            dialog.done()
        if not only:
            self.data["active"] = item["id"]
            self._save_quiet()
        rt.redrawViews()
        self.last_apply_ms = int((time.perf_counter() - t0) * 1000)
        self._notify()
        return errors

    def _baseline_exempt(self, eff, only):
        """Module keys that must not be restored from the baseline on this activation, collected from the
        optional module hook baseline_exempt(values) (e.g. a render preset sets the renderer modules)."""
        out = set()
        for m in registry.modules():
            hook = getattr(m, "baseline_exempt", None)
            if hook is None or m.key not in eff or (only and m.key not in only):
                continue
            try:
                out.update(hook(eff[m.key]) or ())
            except Exception:
                traceback.print_exc()
        return out

    def _switches_renderer(self, eff, only):
        """True if this apply will change the production renderer (the dialog must then be rebuilt)."""
        if only and "renderer" not in only:
            return False
        want = (eff.get("renderer") or self.baseline.get("renderer") or {}).get("renderer")
        if not want:
            return False
        try:
            from ..render import rprops
            return want != rprops.current_kind()
        except Exception:
            return True

    def differs_from_scene(self, item, key):
        """Props whose effective value differs from the scene right now."""
        m = registry.get(key)
        st = self.module_state(item, key)
        if not st["enabled"] or m is None or not getattr(m, "touches_scene", True):
            return set()
        try:
            cur = m.capture()
        except Exception:
            return set()
        return m.differs(st["values"], cur)

    # ---- scene baseline (M2: deterministic activation) --------------------
    @property
    def baseline(self):
        """{module_key: values}: the scene state every setup starts from. Empty = off (M1 behaviour)."""
        return self.data.get("baseline") or {}

    def capture_baseline(self, keys=None):
        """Record the current scene as the baseline for the given modules (default: every scene module)."""
        base = dict(self.baseline)
        for m in registry.modules():
            if (keys and m.key not in keys) or not getattr(m, "touches_scene", True):
                continue
            try:
                v = m.capture_baseline(self)
                if v is None:  # module opts out (e.g. it would undo another module's work)
                    base.pop(m.key, None)
                else:
                    base[m.key] = v
            except Exception as e:
                traceback.print_exc()
                print("Scene Manager: baseline for %s skipped: %s" % (m.label, e))
        self.data["baseline"] = base
        self.commit()
        return sorted(base)

    def clear_baseline(self, keys=None):
        if keys:
            base = {k: v for k, v in self.baseline.items() if k not in keys}
        else:
            base = {}
        self.data["baseline"] = base
        self.commit()

    def restore_baseline(self):
        """Put the scene back to the baseline (no setup active)."""
        errors = []
        ctx = tokens.base_context()
        for m in registry.modules():
            vals = self.baseline.get(m.key)
            if vals is None or not getattr(m, "touches_scene", True):
                continue
            try:
                m.apply(m.merge(m.capture(), vals), ctx)
            except Exception as e:
                traceback.print_exc()
                errors.append("%s: %s" % (m.label, e))
        self.data["active"] = None
        self._save_quiet()
        rt.redrawViews()
        self._notify()
        return errors

    # ---- presets (team sharing, merge/xref workaround) ---------------------
    def export_items(self, keys, path):
        """Export setups flattened (inherited values baked in) so a preset is self-contained."""
        out = []
        for k in keys:
            item = self.require(k)
            targets = [item] if item["type"] == "setup" else [i for i in self.descendants(item["id"]) if i["type"] == "setup"]
            for s in targets:
                c = {f: copy.deepcopy(s.get(f)) for f in ("name", "description", "tags", "color", "thumbnail", "notes")}
                c["folder"] = self.path(self.get(s["parent"])) if s.get("parent") else ""
                c["modules"] = {mk: {"enabled": True, "values": v} for mk, v in self.effective(s).items()}
                out.append(c)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"tool": "scene_manager", "schema": storage.SCHEMA, "setups": out}, f, indent=2)
        return len(out)

    def ensure_folder_path(self, path_text, parent=None):
        """Id of folder "A / B / C" below `parent`, creating the folders that are missing."""
        for part in [p.strip() for p in str(path_text or "").split(validate.PATH_SEPARATOR.strip())]:
            if not part:
                continue
            try:
                part = validate.check_name(part, "folder")
            except ValueError:
                part = "Imported"
            hit = self.find_child(parent, part)
            if hit is None or hit["type"] != "folder":
                hit = self._insert(storage.new_item("folder", part), parent)
                self._index = None
            parent = hit["id"]
        return parent

    def import_items(self, path, parent=None):
        """Add the setups of a preset file. The folders they were in come along (re-test 2026-12-18:
        import used to drop every setup at the top level); they go below `parent` when given."""
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        if not isinstance(payload, dict) or not isinstance(payload.get("setups"), list):
            raise ValueError("%s is not a Scene Manager preset file (no setups list)" % path)
        if parent:
            p = self.require(parent)
            parent = p["id"] if p["type"] == "folder" else p.get("parent")
        added = []
        for s in payload.get("setups", []):
            if not isinstance(s, dict):
                continue
            name = s.get("name")
            try:
                name = validate.check_name(name if isinstance(name, str) else "", "setup")
            except ValueError:
                name = "Imported"
            it = storage.new_item("setup", name)
            for f_ in ("description", "tags", "color", "thumbnail", "notes"):
                if s.get(f_) is not None:
                    it[f_] = s[f_]
            mods = s.get("modules", {})
            if any(not isinstance(v, dict) or "values" not in v for v in mods.values()):
                mods = {k: {"enabled": True, "values": v} for k, v in mods.items()}  # v1 presets
            it["modules"] = mods
            self._insert(it, self.ensure_folder_path(s.get("folder"), parent) if isinstance(s.get("folder"), str) else parent)
            added.append(it)
        self._index = None
        self.commit()
        return added

    # ---- callbacks -------------------------------------------------------
    def on_node_renamed(self, old, new):
        n = nodes.rename_refs(self.items, old, new) + nodes.rename_refs(self.baseline, old, new)
        from . import repair  # M2: table rows are keyed by node name too
        n += repair.rekey_rows(self.data, old, new)
        if n:
            self.commit()
