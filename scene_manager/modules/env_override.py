"""GI and reflection environment overrides: light the scene or feed reflections with a different
HDRI than the one the camera sees. V-Ray and Corona; Arnold, Scanline and ART have no such override.

On a renderer without overrides the values stay stored and nothing is applied (like a V-Ray settings
card while Arnold renders). Before, the baseline's V-Ray state made every Arnold activation fail with
"GI environment override is not available for arnold"."""
from ..core.module_base import Module, Prop
from ..core.registry import register
from ..env import renderers

SUPPORTED = ("vray", "corona")


def supported():
    return renderers.renderer() in SUPPORTED


def _read(texmap):
    info = renderers.read_hdri(texmap) if texmap is not None else None
    return (True, info[0], info[1], info[2]) if info else (texmap is not None, "", 0.0, 1.0)


@register
class EnvOverrideModule(Module):
    key = "env_override"
    label = "GI & reflection environment"
    order = 55   # after Environment, which sets the background these sit on
    category = "env"
    props = [
        Prop("gi_on", "GI override", "bool", tip="Light the scene with a different HDRI"),
        Prop("gi_hdri", "GI HDRI", "hdri"),
        Prop("gi_rotation", "GI rotation", "float", minimum=-360, maximum=360, decimals=1, suffix="°"),
        Prop("gi_intensity", "GI intensity", "float", minimum=0, maximum=1000, decimals=3, step=0.1),
        Prop("refl_on", "Reflection override", "bool", tip="Reflections and refractions see a different HDRI"),
        Prop("refl_hdri", "Reflection HDRI", "hdri"),
        Prop("refl_rotation", "Refl. rotation", "float", minimum=-360, maximum=360, decimals=1, suffix="°"),
        Prop("refl_intensity", "Refl. intensity", "float", minimum=0, maximum=1000, decimals=3, step=0.1),
    ]

    def capture(self):
        out = {}
        for pre, getter in (("gi", renderers.get_gi), ("refl", renderers.get_reflection)):
            on, path, rot, mult = _read(getter())
            out.update({pre + "_on": on, pre + "_hdri": path, pre + "_rotation": rot, pre + "_intensity": mult})
        return out

    def apply(self, values, context):
        if not supported():
            return   # stored values apply when the setup renders with V-Ray or Corona
        missing = []
        for pre, setter in (("gi", renderers.set_gi), ("refl", renderers.set_reflection)):
            if values.get(pre + "_on") and values.get(pre + "_hdri"):
                m = renderers.make_hdri("hdri:" + pre, values[pre + "_hdri"], values.get(pre + "_rotation") or 0.0,
                                        1.0 if values.get(pre + "_intensity") is None else values[pre + "_intensity"])
                setter(m)
                if renderers.missing_file(values[pre + "_hdri"]):
                    missing.append(values[pre + "_hdri"])
            elif values.get(pre + "_on") is False:
                setter(None)
        if missing:
            raise RuntimeError("HDRI file not found: %s" % ", ".join(missing))

    def differs(self, values, scene):
        if not supported():
            return set()
        return super().differs(values, scene)

    def summary(self, values):
        parts = [n for n, k in (("GI", "gi_on"), ("refl", "refl_on")) if values.get(k)]
        return " + ".join(parts) if parts else "off"
