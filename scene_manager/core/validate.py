"""Check module values before they are stored on a setup or folder.

Every edit path (panel, app, Claude bridge, library) ends in SetupManager.set_values, which calls
check() here. Bad input is rejected with one message that names every problem, and nothing is stored,
so a typo can no longer sit in the scene until the next activation fails (stress test 2026-12-18, bug 5).

Rules come from each module's Prop list (kind, minimum, maximum, options). Checks that need more than
one value (frame range, sun date) are in CROSS_CHECKS, keyed by module, so module files stay as they are.
Values are returned normalised: "1920" -> 1920 for an int, "true" -> True for a bool, an angle such as
-120 wrapped into its range, a node name -> a node reference.
"""
import datetime
import json
import math
import re

# Kinds whose value is a node reference {"name", "handle"}.
NODE_KINDS = ("camera", "sunlight", "light")
# Kinds stored as one string (a path or free text).
TEXT_KINDS = ("text", "path", "hdri", "image", "rps", "note")
# Kinds the module itself interprets: only checked for type and JSON safety.
OPAQUE_KINDS = ("rdiff", "blob", "lmgroups", "cprops")
_BOOL_WORDS = {"true": True, "on": True, "yes": True, "1": True,
               "false": False, "off": False, "no": False, "0": False}


class ValidationError(ValueError):
    """Raised with every problem of one set_values call, one per line."""

    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))


def _num(label, v, integer):
    if isinstance(v, bool):
        raise ValueError("%s needs a number, got %s" % (label, json.dumps(v)))
    if isinstance(v, str):
        s = v.strip()
        try:
            v = float(s)
        except ValueError:
            raise ValueError("%s needs a number, got %s" % (label, json.dumps(s)))
    if not isinstance(v, (int, float)):
        raise ValueError("%s needs a number, got %s" % (label, type(v).__name__))
    if isinstance(v, float) and not math.isfinite(v):
        raise ValueError("%s needs a finite number, got %s" % (label, v))
    if integer:
        if isinstance(v, float):
            if v != int(v):
                raise ValueError("%s needs a whole number, got %s" % (label, v))
            v = int(v)
    else:
        v = float(v)
    return v


def _is_angle(p):
    return getattr(p, "suffix", "") == "°" and (p.maximum - p.minimum) >= 360


def _range(p, label, v):
    lo, hi = p.minimum, p.maximum
    if _is_angle(p) and not lo <= v <= hi:
        # A compass angle: -120 means 240. Wrap into the prop's range instead of refusing it.
        span = 360.0
        v = (v - lo) % span + lo
        return round(v, 6)
    if v < lo or v > hi:
        fmt = (lambda x: "%d" % x) if p.kind == "int" else (lambda x: "%g" % x)
        raise ValueError("%s must be between %s and %s, got %s" % (label, fmt(lo), fmt(hi), fmt(v)))
    return v


def _bool(label, v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and v in (0, 1):
        return bool(v)
    if isinstance(v, str) and v.strip().lower() in _BOOL_WORDS:
        return _BOOL_WORDS[v.strip().lower()]
    raise ValueError("%s needs true or false, got %s" % (label, json.dumps(v, default=str)))


def _node_ref(label, v):
    if v is None:
        return None
    if isinstance(v, str):
        name = v.strip()
        return None if name in ("", "(none)") else {"name": name, "handle": None}
    if isinstance(v, dict) and isinstance(v.get("name"), str):
        h = v.get("handle")
        if h is not None and (isinstance(h, bool) or not isinstance(h, int)):
            raise ValueError("%s: node handle must be a whole number" % label)
        return v
    raise ValueError("%s needs a node name or {name, handle}, got %s" % (label, type(v).__name__))


def check_value(p, v, label=None):
    """Return the normalised value for Prop p, or raise ValueError with a readable message."""
    label = label or p.key
    kind = p.kind
    if kind in ("int", "float"):
        if v is None:
            raise ValueError("%s needs a number; clear the override to stop storing it" % label)
        return _range(p, label, _num(label, v, kind == "int"))
    if kind == "bool":
        if v is None:
            raise ValueError("%s needs true or false" % label)
        return _bool(label, v)
    if kind == "tristate":
        return None if v is None else _bool(label, v)
    if kind == "enum":
        opts = p.option_list()
        if v is None:
            raise ValueError("%s needs one of: %s" % (label, ", ".join(map(str, opts)) or "(none listed)"))
        if opts and v not in opts:
            # tolerate "Bucket" for "bucket" and 2 for "2"
            low = {str(o).lower(): o for o in opts}
            hit = low.get(str(v).strip().lower())
            if hit is None:
                raise ValueError("%s must be one of %s, got %s" % (
                    label, ", ".join(map(str, opts)), json.dumps(v, default=str)))
            v = hit
        return v
    if kind in NODE_KINDS:
        return _node_ref(label, v)
    if kind in TEXT_KINDS:
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("%s needs text, got %s" % (label, type(v).__name__))
        if "\x00" in v:
            raise ValueError("%s contains a NUL character" % label)
        return v
    if kind == "color":
        if v is None:
            return None
        if not isinstance(v, (list, tuple)) or len(v) not in (3, 4):
            raise ValueError("%s needs [r, g, b] (0-255)" % label)
        out = []
        for c in v:
            c = _num(label, c, False)
            if not 0 <= c <= 255:
                raise ValueError("%s: colour values must be 0-255, got %g" % (label, c))
            out.append(c)
        return out
    if kind == "table":
        return _table(p, label, v)
    if kind == "todo":
        if v is None:
            return []
        if not isinstance(v, list):
            raise ValueError("%s needs a list of {text, done}" % label)
        out = []
        for i, t in enumerate(v):
            if isinstance(t, str):
                t = {"text": t, "done": False}
            if not isinstance(t, dict) or not isinstance(t.get("text"), str):
                raise ValueError("%s item %d needs {text, done}" % (label, i + 1))
            out.append(dict(t, done=_bool("%s item %d done" % (label, i + 1), t.get("done", False))))
        return out
    if kind in ("checklist", "toggles"):
        if v is None:
            return None
        if isinstance(v, dict):
            return {str(k): (None if x is None else _bool("%s %s" % (label, k), x)) for k, x in v.items()}
        if isinstance(v, list) and all(isinstance(x, str) for x in v):
            return v
        raise ValueError("%s needs {name: true/false}" % label)
    # opaque kinds and kinds added later: the module interprets them; only JSON safety is checked
    return v


def _table(p, label, v):
    if v is None:
        return None
    if not isinstance(v, dict):
        raise ValueError("%s needs {row: {column: value}}, got %s" % (label, type(v).__name__))
    cols = {c.key: c for c in p.columns}
    out, problems = {}, []
    for row, cells in v.items():
        if not isinstance(row, str) or not row:
            problems.append("%s: row names must be text" % label)
            continue
        if cells is None:  # None removes the row (merge_table)
            out[row] = None
            continue
        if not isinstance(cells, dict):
            problems.append("%s row %r needs {column: value}" % (label, row))
            continue
        new = {}
        for c, x in cells.items():
            cp = cols.get(c)
            if cp is None or (x is None and cp.kind != "tristate"):
                new[c] = x  # 'ref' and other bookkeeping columns, or a cleared cell
                continue
            try:
                new[c] = check_value(cp, x, "%s %s %s" % (label, row, c))
            except ValueError as e:
                problems.append(str(e))
        out[row] = new
    if problems:
        raise ValueError("; ".join(problems))
    return out


# ---- checks that need more than one value ------------------------------------------------------
_DATE = re.compile(r"^\d{4}-\d{1,2}-\d{1,2}$")
_TIME = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$")


def _check_time(merged, given):
    out = []
    if merged.get("mode") == "range" and {"start", "end"} & set(given):
        s, e = merged.get("start"), merged.get("end")
        if isinstance(s, int) and isinstance(e, int) and e < s:
            out.append("time: end frame %d is before start frame %d" % (e, s))
    if "frames" in given and isinstance(given.get("frames"), str) and given["frames"].strip():
        for part in given["frames"].replace(" ", "").split(","):
            if not re.match(r"^-?\d+(--?\d+)?$", part):
                out.append("time: frame list part %r is not a frame or a range like 5-12" % part)
                break
    return out


def _check_sun(merged, given):
    out = []
    d = given.get("date")
    if isinstance(d, str) and d.strip():
        try:
            if not _DATE.match(d.strip()):
                raise ValueError
            datetime.date(*map(int, d.strip().split("-")))
        except ValueError:
            out.append("sun: date %r is not a real date (YYYY-MM-DD)" % d)
    t = given.get("time")
    if isinstance(t, str) and t.strip():
        m = _TIME.match(t.strip())
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59 or int(m.group(3) or 0) > 59:
            out.append("sun: time %r is not a clock time (HH:MM, 00:00-23:59)" % t)
    return out


CROSS_CHECKS = {"time": _check_time, "sun": _check_sun}


def check(module, values, own=None):
    """Validate and normalise `values` (a dict of prop -> value) for `module`.

    own: the values the item already stores for this module (for checks across props).
    Raises ValidationError listing every problem; returns the normalised dict otherwise."""
    if not isinstance(values, dict):
        raise ValidationError(["%s: values must be {property: value}, got %s" % (module.key, type(values).__name__)])
    known = {p.key: p for p in module.props}
    out, problems = {}, []
    for k, v in values.items():
        p = known.get(k)
        if p is None:
            problems.append("%s has no property %r (has: %s)" % (module.label or module.key, k, ", ".join(known)))
            continue
        try:
            out[k] = check_value(p, v, "%s %s" % (module.key, k))
        except ValueError as e:
            problems.append(str(e))
            continue
        try:
            json.dumps(out[k])
        except (TypeError, ValueError):
            problems.append("%s %s: value cannot be stored (%s)" % (module.key, k, type(v).__name__))
    if not problems and module.key in CROSS_CHECKS:
        merged = dict(own or {}, **out)
        problems.extend(CROSS_CHECKS[module.key](merged, out))
    if problems:
        raise ValidationError(problems)
    return out
