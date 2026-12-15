"""Copy version.py's __version__ into the installer files. --check only reports drift; --tag fails on a mismatched git tag."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import version  # noqa: E402

ISS = ROOT / "installer" / "Atelier.iss"
VI = ROOT / "installer" / "version_info.txt"


def stamped(v: str) -> dict[Path, str]:
    n = [int(x) for x in v.split(".")][:4]
    n += [0] * (4 - len(n))
    tup = ", ".join(map(str, n))
    dot = ".".join(map(str, n))
    iss = re.sub(r'(#define AppVersion ")[^"]*(")', rf"\g<1>{v}\g<2>", ISS.read_text(encoding="utf-8"), count=1)
    vi = VI.read_text(encoding="utf-8")
    vi = re.sub(r"(filevers|prodvers)=\([\d, ]+\)", rf"\1=({tup})", vi)
    vi = re.sub(r"(u'(?:FileVersion|ProductVersion)', u')[^']*'", rf"\g<1>{dot}'", vi)
    return {ISS: iss, VI: vi}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--tag", default="")
    a = ap.parse_args()
    v = version.__version__
    if not re.fullmatch(r"\d+\.\d+\.\d+", v):
        print(f"bad __version__: {v!r}")
        return 1
    if a.tag and a.tag.lstrip("vV") != v:
        print(f"tag {a.tag} does not match version.py {v}")
        return 1
    drift = [p for p, txt in stamped(v).items() if p.read_text(encoding="utf-8") != txt]
    if a.check:
        for p in drift:
            print(f"{p.relative_to(ROOT)} is not stamped with {v}; run python scripts/stamp_version.py")
        return 1 if drift else 0
    for p, txt in stamped(v).items():
        if p in drift:
            p.write_text(txt, encoding="utf-8")
            print(f"stamped {p.relative_to(ROOT)} -> {v}")
    print(v)
    return 0


if __name__ == "__main__":
    sys.exit(main())
