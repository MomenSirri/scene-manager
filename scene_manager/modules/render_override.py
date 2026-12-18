"""Render settings override: every renderer property that differs from the renderer's defaults.

Fetch = compare the current renderer with a fresh instance of the same renderer class and keep the
differences. Apply = set those properties back. Covers everything the curated cards do not.
Properties owned by other modules are skipped: curated settings, output/channels (Render elements),
tone mapping (Post-production), environment overrides (Environment, M3).
"""
from ..core.module_base import Module, Prop
from ..core.registry import register
from ..render import rprops

SKIP_PREFIXES = ("output_", "environment_", "colorMap_", "colormap_", "bloomGlare_", "bg_", "vfb_")


def _owned_names():
    from . import render_settings
    names = set()
    for cls in (render_settings.VRaySettings, render_settings.CoronaSettings, render_settings.ArnoldSettings):
        for p in cls.props:
            names.update(p.names)
    return names


def _storable(name, value, owned):
    """A property this module may store and write back.
    - None: the property was `undefined`; writing undefined back throws ("undefined to type: FileName").
    - file/folder paths: machine-specific cache and log files (V-Ray *_loadFileName, *_autoSaveFileName, ...).
    - prefixes owned by other modules, and the curated card properties."""
    return (value is not None and name not in owned and not name.startswith(SKIP_PREFIXES)
            and not rprops.is_path_prop(name))


def clean(overrides, owned=None):
    """Drop what may not be stored. Also cleans setups and baselines saved before this filter existed."""
    owned = _owned_names() if owned is None else owned
    return {p: v for p, v in (overrides or {}).items() if _storable(p, v, owned)}


def scene_diff():
    r = rprops.current()
    owned = _owned_names()
    cur = rprops.snapshot(r, include=lambda n: n not in owned and not n.startswith(SKIP_PREFIXES)
                          and not rprops.is_path_prop(n))
    return clean(rprops.diff(cur, rprops.defaults(r)), owned)


# Properties this module wrote on the last activation, per renderer kind. When the next setup does not
# store one of them, it goes back to the renderer default, so overrides do not leak from setup to setup.
_applied = {}


@register
class RenderOverrideModule(Module):
    key = "render_override"
    label = "Render overrides"
    order = 45   # before the curated cards, so a curated value set on a setup always wins
    category = "render"
    props = [
        Prop("renderer", "Fetched from", "text", tip="Renderer the overrides were fetched from; they only apply to it"),
        Prop("overrides", "Changed properties", "rdiff",
             tip="Renderer properties that differ from the defaults. Fetch from scene to refresh."),
    ]

    def available(self):
        return False   # not part of every new setup; add it with + Module, then Fetch

    def capture(self):
        return {"renderer": rprops.current_kind(), "overrides": scene_diff()}

    def merge(self, base, over):
        out = rprops.merge_module(base, over, dict_props=("overrides",))
        if isinstance(out.get("overrides"), dict):
            out["overrides"] = clean(out["overrides"])
        return out

    def apply(self, values, context):
        cur_kind = rprops.current_kind()
        kind = values.get("renderer")
        ov = clean(values.get("overrides"))
        if kind and kind != cur_kind:
            ov = {}   # fetched from another renderer: applies only when that renderer is current
        r = rprops.current()
        # Undo what the previous activation overrode and this one does not.
        stale = _applied.get(cur_kind, set()) - set(ov)
        if stale:
            self._restore_defaults(r, stale)
        missing, failed = [], []
        for p, v in sorted(ov.items()):
            try:   # one bad property must not stop the others (or the modules after this one)
                if rprops.write(r, [p], v) is None:
                    missing.append(p)
            except Exception as e:
                failed.append("%s (%s)" % (p, str(e).strip().splitlines()[0][:80] if str(e).strip() else e))
        _applied[cur_kind] = set(ov) - set(missing)
        msg = []
        if missing:
            msg.append("not on this renderer: %s" % ", ".join(sorted(missing)[:8]))
        if failed:
            msg.append("could not set: %s" % "; ".join(failed[:5]))
        if msg:
            raise RuntimeError(" / ".join(msg))

    def reset(self):
        """Activation of a setup without Render overrides and no baseline: put back what we changed."""
        kind = rprops.current_kind()
        stale = _applied.pop(kind, set())
        if stale:
            self._restore_defaults(rprops.current(), stale)

    @staticmethod
    def _restore_defaults(r, names):
        try:
            base = rprops.defaults(r)
        except Exception:
            return
        for p in names:
            if p in base and base[p] is not None:
                try:
                    rprops.write(r, [p], base[p])
                except Exception:
                    pass

    def differs(self, values, scene):
        """Orange dot only when a stored override is not what the renderer has now."""
        out = set()
        if values.get("renderer") and values.get("renderer") != rprops.current_kind():
            return {"renderer"}   # another renderer's overrides are not compared with this one's properties
        cur = scene.get("overrides") or {}
        r = rprops.current()
        for p, v in clean(values.get("overrides")).items():
            now = cur.get(p) if p in cur else rprops.read(r, [p])
            if not rprops._same(now, v):
                out.add("overrides")
                break
        if values.get("renderer") and values.get("renderer") != scene.get("renderer"):
            out.add("renderer")
        return out

    def summary(self, values):
        n = len(values.get("overrides") or {})
        return "%d changed" % n if n else ""
