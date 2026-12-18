"""Base class for setup modules.

A module declares its properties (Prop). Setups and folders store only the properties they
override; the effective value is merged from the top folder down to the setup.
"""


class Prop:
    """One editable value of a module.

    kind: camera | sunlight | int | float | bool | enum | text | path
          table  {row_key: {column: value}}; merged per row and per column (M2)
          note   multi-line text (M2)
          todo   [{"text": str, "done": bool}] (M2)
    columns: for kind "table", list of Prop describing each column of a row.
    """

    def __init__(self, key, label, kind, options=None, minimum=-1e9, maximum=1e9,
                 decimals=2, suffix="", tip="", step=1.0, columns=None):
        self.key, self.label, self.kind = key, label, kind
        self.columns = columns or []
        self.options = options or []
        self.minimum, self.maximum, self.decimals = minimum, maximum, decimals
        self.suffix, self.tip, self.step = suffix, tip, step

    labels = None     # optional {option: text shown} for kind "enum"
    kinds = ()        # renderer kinds this value belongs to; () = any. Hidden when none of them is installed.

    def option_list(self):
        """`options` as a list; it may be a callable so the list can come from the scene (installed renderers)."""
        opts = self.options
        if callable(opts):
            try:
                opts = opts()
            except Exception:
                opts = []
        return list(opts or [])

    def installed(self):
        from ..render import rprops
        return rprops.is_installed(*self.kinds)


class Module:
    key = ""          # stored in the scene, never change once released
    label = ""
    order = 100       # apply order, lower first
    category = "scene"  # camera | light | env | scene | render | script (card colour and rail group)
    props = []        # list of Prop
    column = None     # header text if the setup tree shows a column for this module
    touches_scene = True  # False for bookkeeping modules (Notes, Todo): never applied, never "differs"

    def capture(self):
        """Read every property from the scene. Returns {prop_key: value}."""
        raise NotImplementedError

    def apply(self, values, context):
        """Push values into the scene. `values` always holds every prop (missing ones filled from capture)."""
        raise NotImplementedError

    def summary(self, values):
        """Short text for the tree column and for Claude."""
        return ""

    def actions(self):
        """Extra card menu actions: list of (label, fn(values) -> values)."""
        return []

    # ---- optional hooks (M2). Defaults keep the M1 behaviour for plain props. ----
    def prop(self, key):
        for p in self.props:
            if p.key == key:
                return p
        return None

    def merge(self, base, over):
        """Values of `over` on top of `base`. Table props merge per row and per column;
        a row set to None in `over` is removed. Used for folder inheritance and on apply."""
        out = dict(base or {})
        for k, v in (over or {}).items():
            p = self.prop(k)
            if p is not None and p.kind == "table" and isinstance(v, dict) and isinstance(out.get(k), dict):
                out[k] = merge_table(out[k], v)
            else:
                out[k] = v
        return out

    def differs(self, values, scene):
        """Prop keys whose stored value differs from `scene` (a capture()). Tables compare stored cells only.

        Values are compared the way 3ds Max hands them back, so a setup is not marked "changed" right
        after it was applied: see same_value()."""
        out = set()
        for k, v in values.items():
            p = self.prop(k)
            cur = scene.get(k)
            if p is not None and p.kind == "table" and isinstance(v, dict):
                cur = cur if isinstance(cur, dict) else {}
                for row, cols in v.items():
                    if cols is None:
                        continue
                    have = cur.get(row)
                    if have is None or any(not same_value(_column(p, c), have.get(c), x) for c, x in cols.items()
                                           if c != "ref" and x is not None):
                        out.add(k)
                        break
            elif not same_value(p, cur, v):
                out.add(k)
        return out

    # def reset(self): optional. Called on activation when the setup does not use this module and
    # there is no baseline for it, so the module can undo what an earlier setup changed.

    def available(self):
        """False = left out of the default module list of a new setup (e.g. another renderer's settings).
        Explicit requests (+ Module, capture with keys) still capture it."""
        return True

    def installed(self):
        """False = this module is for a renderer that is not installed here: it is not offered in Add Module.
        A setup that already carries it (a shared preset) still shows its card."""
        return True

    def capture_baseline(self, mgr):
        """Values recorded in the scene baseline. Default: a full capture(). Return None to keep this
        module out of the baseline (then a setup that does not use it leaves that part of the scene alone)."""
        return self.capture()


def merge_table(base, over):
    out = {r: dict(c) if isinstance(c, dict) else c for r, c in (base or {}).items()}
    for row, cols in (over or {}).items():
        if cols is None:
            out.pop(row, None)
        elif isinstance(out.get(row), dict) and isinstance(cols, dict):
            out[row] = dict(out[row], **cols)
        else:
            out[row] = dict(cols) if isinstance(cols, dict) else cols
    return out


# ---- value comparison for differs() ---------------------------------------------------------
# Kinds whose value is {name: bool} and whose apply() only touches the names stored.
PARTIAL_DICT_KINDS = ("checklist", "toggles")
# Kinds that hold a file path.
PATH_KINDS = ("path", "hdri", "image")


def _column(table_prop, col):
    for c in table_prop.columns:
        if c.key == col:
            return c
    return None


def norm_path(s):
    """A file path as Windows compares it: one slash style, no case, no trailing separator.
    Qt file dialogs return "D:/x/y.exr", 3ds Max hands back "D:\\x\\y.exr"."""
    s = str(s or "").strip().replace("/", "\\")
    while "\\\\" in s[1:]:  # keep a leading UNC "\\\\server"
        s = s[:1] + s[1:].replace("\\\\", "\\")
    return s.rstrip("\\").lower()


def is_full_turn(p):
    """An angle prop whose range covers a whole turn (rotation, azimuth, north): -120, 240 and 600
    are the same direction, and 3ds Max / the renderer hand it back as 0..360."""
    return (p is not None and p.kind in ("float", "int") and p.suffix == "\u00b0"
            and (p.maximum - p.minimum) >= 360)


def _tolerance(p):
    # Half a step of the last decimal shown on the card; floats come back from Max as 32-bit.
    return max(0.5 * 10 ** -int(p.decimals if p.decimals is not None else 2), 1e-6)


def same_value(p, cur, want):
    """True if the scene value `cur` already is the stored value `want` for prop `p` (may be None)."""
    kind = p.kind if p is not None else None
    if want is None:
        return cur is None or (kind in PATH_KINDS and not cur)
    if isinstance(want, dict) and "handle" in want and "name" in want:
        # node refs: same node name = same node
        return isinstance(cur, dict) and want.get("name") == cur.get("name")
    if kind in PATH_KINDS:
        return norm_path(cur) == norm_path(want)
    if kind in PARTIAL_DICT_KINDS and isinstance(want, dict):
        cur = cur if isinstance(cur, dict) else {}
        # a name the scene does not have counts as a difference (apply reports it missing)
        return all(n in cur and bool(cur[n]) == bool(v) for n, v in want.items() if v is not None)
    if kind in ("float", "int") and _is_number(want) and _is_number(cur):
        a, b = float(cur), float(want)
        if is_full_turn(p):
            d = (a - b) % 360.0
            d = min(d, 360.0 - d)
        else:
            d = abs(a - b)
        return d <= _tolerance(p)
    return cur == want


def _is_number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)
