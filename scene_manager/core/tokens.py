"""Output path tokens, e.g.  D:/renders/{scene}/{setup}_{camera}_{date}.exr"""
import datetime
import getpass
import glob
import os
import re
import string

from pymxs import runtime as rt

TOKENS = {
    "scene": "Max file name without extension",
    "setup": "Setup name",
    "folder": "Name of the folder the setup is in",
    "camera": "Camera name of the setup",
    "renderer": "vray / corona / arnold / other",
    "width": "Render width",
    "height": "Render height",
    "date": "YYYYMMDD",
    "time": "HHMM",
    "user": "Windows user name",
    "project": "3ds Max project folder (its full path at the start of the output path, its name anywhere else)",
    "version": "Version number, next free one on disk unless the Output builder fixes it (e.g. _v{version})",
    "element": "Render element name (element file names only)",
}
# Custom tokens come from the Output builder module.


class _Safe(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def renderer_name():
    cls = str(rt.classOf(rt.renderers.current)).lower()
    for key in ("v_ray", "vray", "corona", "arnold"):
        if key in cls:
            return {"v_ray": "vray"}.get(key, key)
    return cls


def _clean(s):
    return "".join(c if c not in '<>:"/\\|?*' else "_" for c in str(s)).strip()


def base_context():
    now = datetime.datetime.now()
    scene = os.path.splitext(str(rt.maxFileName))[0] or "untitled"
    return {
        "scene": scene,
        "renderer": renderer_name(),
        "width": int(rt.renderWidth),
        "height": int(rt.renderHeight),
        "date": now.strftime("%Y%m%d"),
        "time": now.strftime("%H%M"),
        "user": getpass.getuser(),
        "project": str(rt.pathConfig.getCurrentProjectFolder()),
    }


def resolve(template, context):
    if not template:
        return ""
    context = dict(context)
    if "{version}" in template:
        context["version"] = version_text(template, context)
    project = str(context.get("project") or "")
    template, rooted = _root_project(template, project)
    ctx = _Safe({k: _clean(v) for k, v in context.items()})
    # {project} at the start of the path is the project folder itself (D:/Jobs/Villa/renders/...);
    # anywhere else it is the folder's name, so a file name never gets "D:\..." in the middle of it.
    ctx["project"] = _clean(re.split(r"[\\/]", project.rstrip("\\/"))[-1]) if project else ""
    return os.path.normpath(rooted + template.format_map(ctx))


def _root_project(template, project):
    """Split a leading {project} off the template: (rest, project folder path)."""
    stripped = template.lstrip()
    if not stripped.startswith("{project}"):
        return template, ""
    rest = stripped[len("{project}"):]
    if not project:
        return rest.lstrip("/\\"), ""
    return rest, project.rstrip("/\\") if rest[:1] in ("/", "\\") else project.rstrip("/\\") + os.sep


_MARK = "SMVERSIONMARK"


def version_text(template, context):
    """Fixed version from context["version"] (int > 0), else the next free number on disk."""
    pad = int(context.get("version_pad") or 3)
    v = context.get("version")
    if isinstance(v, int) and not isinstance(v, bool) and v > 0:
        return str(v).zfill(pad)
    probe = resolve(template.replace("{version}", _MARK), dict(context, version=None))
    head, _, tail = probe.partition(_MARK)
    tail_root, ext = os.path.splitext("x" + tail.replace(_MARK, "*"))
    tail_root = tail_root[1:]
    # Max appends frame numbers before the extension, so allow digits there.
    rx = re.compile(re.escape(head) + r"(\d{%d,}?)" % pad + re.escape(tail_root).replace(r"\*", ".*") + r"\d*" + re.escape(ext) + "$",
                    re.IGNORECASE)
    found = 0
    for p in glob.glob(glob.escape(head) + "*"):
        p = os.path.normpath(p)
        m = rx.match(p) or rx.match(p + ext)   # a folder named by version also counts
        if m is None and os.path.isdir(p):
            m = re.match(re.escape(head) + r"(\d+)", p)
        if m:
            found = max(found, int(m.group(1)))
    return str(found + 1).zfill(pad)


# Characters Windows refuses in a file or folder name. ':' is allowed only after a drive letter.
_BAD_CHARS = '<>"|?*'
_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")


def template_problems(template, extra_tokens=(), what="output path"):
    """Problems of an output path template, as readable sentences ([] when it is fine).

    Catches what used to pass silently and fail only when rendering (re-test 2026-12-18, #2):
    an unclosed or stray brace ("C:/o/{.exr"), a token nobody defines ("{unknown_token}"), characters
    Windows refuses in a file name (< > " | ? * and ':' outside the drive), control characters, and a
    path that ends in a folder (3ds Max needs a file name with an extension to pick the image format).
    extra_tokens: custom token names from the Output builder (they are known too)."""
    t = str(template or "")
    if not t.strip():
        return []
    out = []
    names = []
    try:
        for _lit, field, spec, conv in string.Formatter().parse(t):
            if field is None:
                continue
            if field == "" or not re.match(r"^\w+$", field) or spec or conv:
                out.append("%s: %r is not a token; tokens look like {setup}" % (what, "{" + field + (":" + spec if spec else "") + "}"))
                continue
            names.append(field)
    except ValueError:
        out.append("%s: a { or } is not closed (write tokens as {setup}; a literal brace is not allowed)" % what)
        return out
    known = set(TOKENS) | {str(x).strip().strip("{}") for x in extra_tokens}
    unknown = sorted({n for n in names if n not in known})
    if unknown:
        out.append("%s: unknown token%s %s. Known: %s%s" % (
            what, "s" if len(unknown) > 1 else "", ", ".join("{%s}" % n for n in unknown),
            ", ".join("{%s}" % k for k in TOKENS),
            "; add a custom token in Output builder for anything else" if not extra_tokens else
            ", custom: " + ", ".join("{%s}" % k for k in sorted(known - set(TOKENS)))))
    plain = re.sub(r"\{[^{}]*\}", "x", t)  # tokens resolve to clean text, so check only the literal parts
    if any(ord(c) < 32 for c in plain):
        out.append("%s contains a control character (a pasted line break or tab?)" % what)
    bad = sorted({c for c in plain if c in _BAD_CHARS})
    body = plain.strip()
    if body.startswith("\\\\") or body.startswith("//"):
        rest = body[2:]
    elif _DRIVE.match(body):
        rest = body[2:]
    else:
        rest = body
    if ":" in rest:
        bad.append(":")
    if bad:
        out.append("%s has characters Windows does not allow in file names: %s" % (what, " ".join(bad)))
    tail = re.split(r"[\\/]", body)[-1]
    if not tail:
        out.append("%s ends with a folder; add a file name such as {setup}.exr" % what)
    elif "." not in tail.strip(".") or tail.endswith("."):
        out.append("%s needs a file extension (.exr, .png, .jpg, ...) so 3ds Max knows the format" % what)
    elif any(part != part.rstrip(" .") for part in re.split(r"[\\/]", body)[:-1] if part not in ("", ".", "..")):
        out.append("%s has a folder name ending in a space or dot; Windows drops those, so the folder would not match" % what)
    return out


def matches(template, value):
    """True if `value` could be `template` with its {tokens} resolved (each token matches any text).
    Used by differs(): token paths are stored unresolved but read back from the scene resolved."""
    from .module_base import norm_path  # one slash style and no case, as Windows compares paths
    template, value = norm_path(template), norm_path(value)
    if "{" not in template:
        return template == value
    rx = "(?s)" + ".*".join(re.escape(p) for p in re.split(r"\{[^{}]*\}", template))
    return re.fullmatch(rx, value) is not None
