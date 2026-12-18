"""Check the arguments of every bridge command before it runs (stress test 2026-12-18, bug 5).

max_server calls check_call() for each request. It refuses unknown and missing arguments with a
message that lists what the command takes, and checks argument types by name, so a client
(the app, Claude, a script) gets a clear error instead of a Python traceback or, worse, a wrong
value stored in the scene. Values of module properties are checked later by core.validate, which
SetupManager.set_values always calls.
"""
import inspect
import math

# Arguments that name a setup, folder, module or property: text, or null where the command allows it.
TEXT_ARGS = {"name", "id", "parent", "folder", "setup", "module", "prop", "new_name", "old_name", "label",
             "sun_name", "dome_name", "action", "search", "filter", "exe", "code", "path", "target",
             "description", "text", "mode", "date", "city"}
# Lists of names: a single string is accepted and wrapped.
LIST_ARGS = {"names", "ids", "modules", "paths"}
# Objects.
DICT_ARGS = {"values", "lights", "layers"}
NUMBER_ARGS = {"azimuth", "elevation", "latitude", "longitude", "utc_offset", "north", "distance", "rotation",
               "intensity", "budget_ms", "step", "gi_rotation", "gi_intensity", "refl_rotation", "refl_intensity"}
INT_ARGS = {"index", "limit", "hwnd", "pid"}
BOOL_ARGS = {"enabled", "append", "make", "create_dome", "with_sky", "changed_only", "images", "thumbnail",
             "remove", "clear_color", "from_max", "on", "visible", "gi_on", "refl_on"}
_TRUE = {"true", "1", "yes", "on"}
_FALSE = {"false", "0", "no", "off"}


def _text(cmd, k, v):
    if v is None or isinstance(v, str):
        return v
    if isinstance(v, (int, float)) and not isinstance(v, bool) and k not in ("code",):
        return str(v)  # e.g. a setup called 2026
    raise ValueError("%s: %s must be text, got %s" % (cmd, k, type(v).__name__))


def _list(cmd, k, v):
    if v is None:
        return v
    if isinstance(v, str):
        return [v]
    if isinstance(v, (list, tuple)) and all(isinstance(x, str) for x in v):
        return list(v)
    raise ValueError("%s: %s must be a list of names" % (cmd, k))


def _number(cmd, k, v):
    if v is None:
        return v
    if isinstance(v, str):
        try:
            v = float(v.strip())
        except ValueError:
            raise ValueError("%s: %s must be a number, got %r" % (cmd, k, v))
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError("%s: %s must be a finite number" % (cmd, k))
    return v


def _int(cmd, k, v):
    v = _number(cmd, k, v)
    if v is None:
        return v
    if v != int(v):
        raise ValueError("%s: %s must be a whole number" % (cmd, k))
    return int(v)


def _bool(cmd, k, v):
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and v in (0, 1):
        return bool(v)
    if isinstance(v, str) and v.strip().lower() in _TRUE | _FALSE:
        return v.strip().lower() in _TRUE
    raise ValueError("%s: %s must be true or false" % (cmd, k))


def _dict(cmd, k, v):
    if v is None or isinstance(v, dict):
        return v
    raise ValueError("%s: %s must be an object {key: value}" % (cmd, k))


_RULES = [(TEXT_ARGS, _text), (LIST_ARGS, _list), (DICT_ARGS, _dict), (NUMBER_ARGS, _number),
          (INT_ARGS, _int), (BOOL_ARGS, _bool)]
# Commands whose argument of a listed name means something else (checked by the command itself).
EXEMPT = {("ui_sun_preview", "time"), ("lib_apply", "target"), ("ui_set_value", "value")}


def check_call(cmd, fn, args):
    """Return the checked (and lightly normalised) kwargs for fn, or raise ValueError."""
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ValueError("%s: args must be an object, got %s" % (cmd, type(args).__name__))
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return args
    params = sig.parameters
    if not any(p.kind == p.VAR_KEYWORD for p in params.values()):
        unknown = sorted(k for k in args if k not in params)
        if unknown:
            raise ValueError("%s: unknown argument%s %s. It takes: %s" % (
                cmd, "s" if len(unknown) > 1 else "", ", ".join(unknown), ", ".join(params) or "nothing"))
    missing = [n for n, p in params.items() if p.default is p.empty
               and p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY) and n not in args]
    if missing:
        raise ValueError("%s: missing argument%s %s" % (cmd, "s" if len(missing) > 1 else "", ", ".join(missing)))
    out = {}
    for k, v in args.items():
        if (cmd, k) not in EXEMPT:
            for names, rule in _RULES:
                if k in names:
                    v = rule(cmd, k, v)
                    break
        out[k] = v
    return out
