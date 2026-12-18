"""Render preset: load a .rps file into the current renderer; the setup's own values then override it.

Max API (checked in Max 2026): renderPresets.LoadAll <index> <file>, renderPresets.Load <index> <file> <bitArray>,
renderPresets.LoadCategories <file> -> array of category names, renderPresets.SaveAll <index> <file>.
Index 0 = production renderer.

Two things a preset does that the rest of Scene Manager has to respect:
- With a scene baseline, every render module a setup does not store would be put back to the baseline
  AFTER the preset loaded, so the preset could never change those values. The `baseline_exempt` hook
  tells the manager to leave them as the preset set them. Values the setup stores itself still win.
- A .rps file cannot hold scene nodes, so loading one empties the light list of every light-select
  render element (VRayLightSelect, Corona LightSelect): #(undefined, undefined). That silently broke
  LightMix. `load` remembers the lists by element name and puts them back after the load.
"""
import os

from pymxs import runtime as rt

from ..core import tokens
from ..core.module_base import Module, Prop
from ..core.registry import register
from ..render import rprops

# Modules whose values live in the render preset's categories (everything except Common).
PRESET_MODULES = ("renderer", "render_vray", "render_corona", "render_arnold", "render_override",
                  "render_elements", "env_override", "post")
# Modules covered by the Common tab: only when the preset is loaded with "Keep Common tab" off.
COMMON_MODULES = ("output", "time")


def _light_select_lists():
    """{(element class, element name): (member prop, [valid nodes])} for every light-select element."""
    from . import lightmix, render_elements   # late import: lightmix imports render_elements
    out = {}
    try:
        els = render_elements.elements()
    except Exception:
        return out
    for _, el in els:
        if not lightmix.is_light_select(el):
            continue
        p = rprops.find_prop(el, lightmix.MEMBER_PROPS)
        if p:
            key = (str(rt.classOf(el)), render_elements.element_name(el))
            out[key] = (p, lightmix.valid_nodes(rt.getProperty(el, rt.Name(p))))
    return out


def _restore_light_selects(before):
    """Put the light lists back on light-select elements the preset load emptied. Returns the names of
    light-select elements that came from the preset and have no lights (nothing to put back)."""
    empty = []
    for key, (p, members) in _light_select_lists().items():
        old = before.get(key)
        if members:
            continue   # still holds lights: leave it as the preset (or the scene) has it
        if old is None:
            empty.append(key[1])   # new from the preset: there is no list to put back
        elif old[1]:
            rt.setProperty(_element(key), rt.Name(p), old[1])
    return empty


def _element(key):
    from . import render_elements
    for _, el in render_elements.elements():
        if (str(rt.classOf(el)), render_elements.element_name(el)) == key:
            return el
    return None


def load(path, keep_common=True):
    """Load a preset into the production renderer. Returns a list of warnings (light-select elements
    that came from the preset with no lights)."""
    if not os.path.isfile(path):
        raise RuntimeError("preset not found: %s" % path)
    before = _light_select_lists()
    if not keep_common:
        rt.renderPresets.LoadAll(0, path)
    else:
        bits = categories_without_common(path)
        if bits is None:
            return []
        rt.renderPresets.Load(0, path, bits, loadNodes=rt.Name("no"))
    return _restore_light_selects(before)


_MXS = r"""
global SM_presetCategories
fn SM_presetCategories f skip = (
    local out = #{}
    for i in (renderPresets.LoadCategories f) do (
        local n = renderPresets.MapIndexToCategory f i
        if n == undefined or (toLower (n as string)) != skip do append out i
    )
    if out.numberSet == 0 then undefined else out
)
global SM_presetCategoryNames
fn SM_presetCategoryNames f = (for i in (renderPresets.LoadCategories f) collect #(i, renderPresets.MapIndexToCategory f i))
"""
_defined = False


def _define():
    global _defined
    if not _defined:
        rt.execute(_MXS)
        _defined = True


def category_names(path):
    """[(index, name)] of the categories saved in a preset file (for checks in Max)."""
    _define()
    return [(int(p[0]), str(p[1])) for p in rt.SM_presetCategoryNames(path)]


def categories_without_common(path):
    """BitArray of every category in the file except Common, or None when there is nothing else.
    renderPresets.LoadCategories returns a BitArray of indices, not names (checked in Max 2026);
    MapIndexToCategory gives the name of an index."""
    _define()
    return rt.SM_presetCategories(path, "common")


def save(path):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    rt.renderPresets.SaveAll(0, path)
    return path


@register
class RenderPresetModule(Module):
    key = "render_preset"
    label = "Render preset"
    order = 9     # after Renderer (8): the preset loads into the renderer the setup picked; every card after overrides it
    category = "render"
    props = [
        Prop("file", "Preset (.rps)", "rps", tip="Loaded before the other render modules. Tokens like {project} work."),
        Prop("keep_common", "Keep Common tab", "bool",
             tip="On: load every category except Common, so resolution, output and frames stay as set"),
    ]

    def available(self):
        return False   # add with + Module

    def capture(self):
        return {"keep_common": True}   # the loaded preset cannot be read back from the scene

    def capture_baseline(self, mgr):
        return None   # a preset is never part of the scene baseline

    def baseline_exempt(self, values):
        """Module keys the manager must not restore from the scene baseline for this setup, because the
        preset sets them. The setup's own values for those modules still apply on top."""
        if not (values.get("file") or "").strip():
            return ()
        if values.get("keep_common", True) is False:
            return PRESET_MODULES + COMMON_MODULES
        return PRESET_MODULES

    def apply(self, values, context):
        f = (values.get("file") or "").strip()
        if f:
            empty = load(tokens.resolve(f, context), values.get("keep_common", True) is not False)
            if empty:
                raise RuntimeError("light select %s came from the preset without lights (a preset cannot store "
                                   "lights); add them in Render Setup > Render Elements"
                                   % ", ".join("'%s'" % n for n in empty))

    def differs(self, values, scene):
        return set()

    def summary(self, values):
        return os.path.splitext(os.path.basename(values.get("file") or ""))[0]
