"""Render elements on/off per setup, element file names from tokens, V-Ray channels and raw output.

Max API: maxOps.GetCurRenderElementMgr() -> NumRenderElements(), GetRenderElement i, .elementName, .enabled,
SetRenderElementFilename i path, GetElementsActive(), SetElementsActive bool.
V-Ray renderer properties: output_on, output_splitgbuffer, output_splitfilename, output_splitbitmap,
output_separateFolders, output_saveRawFile, output_rawFileName.

Checked live in 3ds Max 2026 + V-Ray 7.40 (tests/live/io8tuc probes, 2026-12-18):
- While the V-Ray frame buffer is on (output_on), V-Ray ignores the 3ds Max render element file names: element
  files are written only as V-Ray "separate render channels" (or inside the raw file). With output_on off,
  3ds Max writes each element to its own file name.
- Setting output_splitgbuffer + output_splitfilename by script is not enough: V-Ray writes no channel files
  until output_splitbitmap holds a bitmap (that assignment refuses strings and unsaved bitmaps). Any saved
  bitmap will do, once; the channel files are then named from output_splitfilename:
  <name>.<channel>.<frame 4 digits>.<ext>, in one sub folder per channel with output_separateFolders.
"""
import os

from pymxs import runtime as rt

from .. import config
from ..core import tokens
from ..core.module_base import Module, Prop
from ..core.registry import register
from ..render import rprops

VRAY_PROPS = {
    "vray_split": ["output_splitgbuffer"],
    "vray_split_path": ["output_splitfilename", "output_splitFileName"],
    "vray_raw": ["output_saveRawFile"],
    "vray_raw_path": ["output_rawFileName", "output_rawfilename"],
}


def manager():
    return rt.maxOps.GetCurRenderElementMgr()


def elements():
    """[(index, element)] for the production renderer."""
    re = manager()
    return [(i, re.GetRenderElement(i)) for i in range(int(re.NumRenderElements()))]


def element_name(el):
    return str(el.elementName)


def _is_vray():
    return rprops.current_kind() in ("vray", "vray_gpu")


def vfb_on(r=None):
    """True if V-Ray renders to its own frame buffer (then 3ds Max element file names are ignored)."""
    r = r if r is not None else rprops.current()
    return bool(rprops.read(r, ["output_on"]))


def arm_split(r=None):
    """Make V-Ray actually write its separate channels: give output_splitbitmap a saved bitmap if it has none
    (or one whose file is gone, which also makes reading the property throw). Returns True if it was set."""
    r = r if r is not None else rprops.current()
    if rprops.find_prop(r, ["output_splitbitmap"]) is None:
        return False
    try:
        bm = rt.getProperty(r, rt.Name("output_splitbitmap"))
        if bm is not None and os.path.isfile(str(bm.filename)):
            return False
    except Exception:
        pass  # "Error opening bitmap": its file was deleted
    path = str(config.HOME / "vray_split_bitmap.png")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    bm = rt.Bitmap(8, 8, fileName=path)
    rt.save(bm)
    rt.close(bm)
    rt.setProperty(r, rt.Name("output_splitbitmap"), bm)
    return True


def set_split_path(r, path):
    """Channel file name for V-Ray separate channels, armed so V-Ray writes it."""
    rprops.write(r, VRAY_PROPS["vray_split_path"], path)
    arm_split(r)


def _ensure_folder(path):
    folder = os.path.dirname(path)
    if folder and not os.path.isdir(folder):
        os.makedirs(folder, exist_ok=True)


@register
class RenderElementsModule(Module):
    key = "render_elements"
    label = "Render elements"
    order = 60
    category = "render"
    column = None
    props = [
        Prop("active", "Elements active", "bool", tip="Master switch: render elements at all"),
        Prop("elements", "Elements", "toggles", tip="On/off per element. Elements not listed are left alone."),
        Prop("element_path", "Element files", "path",
             tip="Optional file name for every element. Tokens as in Output plus {element}, e.g.\n"
                 "D:/renders/{scene}/{setup}/{setup}_{element}.exr"),
        Prop("vray_split", "V-Ray separate channels", "bool", tip="V-Ray only: save render channels as separate files"),
        Prop("vray_split_path", "V-Ray channels file", "path", tip="V-Ray only. Tokens work"),
        Prop("vray_raw", "V-Ray raw image", "bool", tip="V-Ray only: save the raw image file (e.g. multichannel .exr)"),
        Prop("vray_raw_path", "V-Ray raw file", "path", tip="V-Ray only. Tokens work"),
    ]

    def capture(self):
        re = manager()
        out = {"active": bool(re.GetElementsActive()),
               "elements": {element_name(el): bool(el.enabled) for _, el in elements()}}
        if _is_vray():
            r = rprops.current()
            for k, names in VRAY_PROPS.items():
                v = rprops.read(r, names)
                if v is not None:
                    out[k] = v
        return out

    def merge(self, base, over):
        return rprops.merge_module(base, over, dict_props=("elements",))

    def apply(self, values, context):
        re = manager()
        if values.get("active") is not None:
            re.SetElementsActive(bool(values["active"]))
        wanted = values.get("elements") or {}
        template = (values.get("element_path") or "").strip()
        missing = set(wanted)
        for i, el in elements():
            name = element_name(el)
            if name in wanted:
                el.enabled = bool(wanted[name])
                missing.discard(name)
            if template:
                path = tokens.resolve(template, dict(context, element=name))
                if el.enabled:
                    _ensure_folder(path)
                re.SetRenderElementFilename(i, path)
        if _is_vray():
            r = rprops.current()
            for k in ("vray_split", "vray_raw"):
                if values.get(k) is not None:
                    rprops.write(r, VRAY_PROPS[k], bool(values[k]))
            for k, flag in (("vray_split_path", "vray_split"), ("vray_raw_path", "vray_raw")):
                if values.get(k):
                    path = tokens.resolve(values[k], context)
                    if values.get(flag):
                        _ensure_folder(path)
                    rprops.write(r, VRAY_PROPS[k], path)
            if values.get("vray_split"):
                arm_split(r)
        if missing:
            raise RuntimeError("not in the scene: %s" % ", ".join(sorted(missing)))

    def differs(self, values, scene):
        """Paths: token templates compare as patterns; a V-Ray channels/raw path does not count while
        its switch is off; element_path is checked against each element's file name."""
        vals = {k: v for k, v in values.items() if k != "element_path"}
        for k, flag in (("vray_split_path", "vray_split"), ("vray_raw_path", "vray_raw")):
            if not values.get(flag, scene.get(flag)) or tokens.matches(values.get(k), scene.get(k)):
                vals.pop(k, None)
        out = super().differs(vals, scene)
        template = (values.get("element_path") or "").strip()
        if template:
            re_ = manager()
            for i, el in elements():
                if not tokens.matches(template, str(re_.GetRenderElementFilename(i) or "")):
                    out.add("element_path")
                    break
        return out

    def summary(self, values):
        els = values.get("elements") or {}
        if values.get("active") is False:
            return "off"
        return "%d/%d on" % (sum(1 for v in els.values() if v), len(els)) if els else ""

    def actions(self):
        def all_to(on):
            return lambda v: dict(v, elements={k: on for k in (v.get("elements") or {})})
        return [("All elements on", all_to(True)), ("All elements off", all_to(False))]
