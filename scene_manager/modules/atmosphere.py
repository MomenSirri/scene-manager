"""Atmosphere: which 3ds Max atmospheric effects are active (VRayEnvironmentFog,
VRayAerialPerspective, Corona volume effects, Max fog, ...). Effects are matched by name."""
from pymxs import runtime as rt

from ..core.module_base import Module, Prop
from ..core.registry import register
from ..env import renderers

# Effects the card can add, per renderer: (menu label, class names to try, name given to the new effect).
# VRayAerialPerspective / VRayEnvironmentFog are V-Ray atmospherics (Rendering > Environment > Atmosphere).
ADDABLE = {"vray": [("Add Aerial Perspective", ["VRayAerialPerspective"], "Aerial Perspective"),
                    ("Add Environment Fog", ["VRayEnvironmentFog"], "Environment Fog")]}


def effects():
    out = []
    for i in range(1, int(rt.numAtmospherics) + 1):
        a = rt.getAtmospheric(i)
        if a is not None:
            out.append(a)
    return out


@register
class AtmosphereModule(Module):
    key = "atmosphere"
    label = "Atmosphere"
    order = 58
    category = "env"
    props = [Prop("effects", "Effects", "checklist", tip="Ticked = active in this setup")]

    def capture(self):
        return {"effects": {str(a.name): bool(rt.isActive(a)) for a in effects()}}

    def apply(self, values, context):
        wanted = values.get("effects") or {}
        missing = [n for n in wanted if n not in {str(a.name) for a in effects()}]
        for a in effects():
            n = str(a.name)
            if n in wanted and bool(rt.isActive(a)) != bool(wanted[n]):
                rt.setActive(a, bool(wanted[n]))
        if missing:
            raise RuntimeError("atmospheric(s) not in scene: %s" % ", ".join(missing))

    def actions(self):
        out = []
        for label, classes, name in ADDABLE.get(renderers.renderer(), []):
            if any(getattr(rt, c, None) is not None for c in classes):
                out.append((label, lambda v, c=classes, n=name: add(v, c, n)))
        return out

    def summary(self, values):
        on = [n for n, v in (values.get("effects") or {}).items() if v]
        return ", ".join(on) if on else "none"


def add(values, classes, name):
    """Add a new atmospheric effect to the scene, active, and tick it in this setup."""
    a = renderers.make(classes)
    if a is None:
        raise RuntimeError("%s is not available with the current renderer." % classes[0])
    taken = {str(e.name) for e in effects()}
    unique, i = name, 2
    while unique in taken:
        unique, i = "%s %d" % (name, i), i + 1
    a.name = unique
    rt.addAtmospheric(a)
    rt.setActive(a, True)
    return dict(values, effects=dict(values.get("effects") or {}, **{unique: True}))
