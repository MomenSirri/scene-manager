"""Pack app/release/win-unpacked into the zip the Max toolbar button unpacks.

    python tools/pack_app.py            -> app/release/SceneManager-win.zip.001, .002, ... (20 MB pieces)
    python tools/pack_app.py --single   -> app/release/SceneManager-win.zip

Run it after `npm run build:win`. The launcher already prefers a win-unpacked build that is newer than the
zip, so on the build machine this is only needed to ship the app to other PCs. Old pieces are removed first,
otherwise a stale .006 from a bigger build would be joined onto the new zip.
"""
import os
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REL = ROOT / "app" / "release"
SRC = REL / "win-unpacked"
ZIP = REL / "SceneManager-win.zip"
PIECE = 20 * 1024 * 1024  # under the 25 MB limit of the file copy to the PC


def main(single=False):
    if not (SRC / "Scene Manager.exe").is_file():
        sys.exit("No build in %s; run `npm run build:win` in app/ first" % SRC)
    for old in list(REL.glob(ZIP.name + ".[0-9][0-9][0-9]")) + [ZIP]:
        if old.exists():
            old.unlink()
    tmp = REL / (ZIP.name + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(SRC.rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(SRC).as_posix())
    if single:
        tmp.rename(ZIP)
        print(ZIP, ZIP.stat().st_size)
        return
    with open(tmp, "rb") as f:
        n = 0
        while True:
            chunk = f.read(PIECE)
            if not chunk:
                break
            n += 1
            (REL / ("%s.%03d" % (ZIP.name, n))).write_bytes(chunk)
    tmp.unlink()
    print("%d pieces in %s" % (n, REL))


if __name__ == "__main__":
    main(single="--single" in sys.argv)
