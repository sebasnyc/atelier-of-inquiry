"""Fill papers.license / papers.license_url (arXiv OAI-PMH arXivRaw + textbook notes)."""

from __future__ import annotations

import argparse
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import db  # noqa: E402

OAI = "https://export.arxiv.org/oai2?verb=GetRecord&metadataPrefix=arXivRaw&identifier=oai:arXiv.org:"
ARXIV_DEFAULT = "http://arxiv.org/licenses/nonexclusive-distrib/1.0/"
UA = "AtelierLicenseFetcher/1.0 (personal research library)"
_ID_RE = re.compile(r"^(\d{4}\.\d{4,5}|[a-z\-]+(\.[A-Z]{2})?/\d{7})(v\d+)?$", re.I)
_CC_RE = re.compile(r"creativecommons\.org/(licenses|publicdomain)/([a-z\-]+)/(\d\.\d)", re.I)


def label_from_url(url: str) -> str:
    u = (url or "").strip()
    if not u or "arxiv.org/licenses" in u:
        return "arXiv-nonexclusive"
    m = _CC_RE.search(u)
    if m:
        kind, parts, ver = m.group(1).lower(), m.group(2).lower(), m.group(3)
        if kind == "publicdomain":
            return f"CC0-{ver}" if parts == "zero" else "public-domain"
        return f"CC-{parts.upper()}-{ver}"
    return "unknown"


def _cc_url(label: str) -> str:
    m = re.fullmatch(r"CC-([A-Z\-]+?)(?:-(\d\.\d))?", label)
    if not m:
        return "https://creativecommons.org/publicdomain/zero/1.0/" if label == "CC0-1.0" else ""
    return f"https://creativecommons.org/licenses/{m.group(1).lower()}/{m.group(2)}/" if m.group(2) else ""


def label_from_text(text: str) -> str:
    t = (text or "").split("·")[-1].upper().replace("–", "-")
    m = re.search(r"\bCC[\s\-]?(BY(?:[\s\-]+(?:NC|SA|ND))*)(?:[\s\-]+(\d\.\d))?", t)
    if m:
        parts = re.sub(r"[\s\-]+", "-", m.group(1))
        return f"CC-{parts}-{m.group(2)}" if m.group(2) else f"CC-{parts}"
    if re.search(r"\bCC0\b|PUBLIC DOMAIN", t):
        return "CC0-1.0" if "CC0" in t else "public-domain"
    if "MIT" in t and "APACHE" in t:
        return "MIT OR Apache-2.0"
    if re.search(r"APACHE[\s\-]?2", t):
        return "Apache-2.0"
    if re.search(r"\bMIT\b", t):
        return "MIT"
    if "BSD-3" in t:
        return "BSD-3-Clause"
    if "GNU FREE DOCUMENTATION" in t or "GNU FDL" in t or "GFDL" in t:
        return "GFDL"
    if "DESIGN SCIENCE LICENSE" in t:
        return "DSL"
    return "unknown"


def fetch_arxiv(aid: str, timeout: float = 30.0) -> str | None:
    """Returns the license URL ('' when arXiv default applies) or None on failure."""
    aid = re.sub(r"v\d+$", "", aid.strip())
    aid = re.sub(r"^([a-z\-]+)\.[A-Z]{2}/", r"\1/", aid)
    req = urllib.request.Request(OAI + aid, headers={"User-Agent": UA})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                xml = r.read()
            break
        except urllib.error.HTTPError as e:
            if e.code == 503:
                wait = int(e.headers.get("Retry-After") or 10)
                time.sleep(min(max(wait, 5), 60))
                continue
            return None
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(5 * (attempt + 1))
    else:
        return None
    return parse_oai(xml)


def parse_oai(xml: bytes) -> str | None:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return None
    if any(el.tag.endswith("error") for el in root.iter()):
        return None
    for el in root.iter():
        if el.tag.endswith("}license") or el.tag == "license":
            return (el.text or "").strip()
    return "" if any(el.tag.endswith("arXivRaw") for el in root.iter()) else None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="")
    ap.add_argument("--force", action="store_true", help="refetch rows that already have a license")
    ap.add_argument("--delay", type=float, default=3.0, help="seconds between arXiv requests (arXiv asks for >= 3)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--offline", action="store_true", help="skip arXiv; only parse textbook notes")
    a = ap.parse_args()

    path = Path(a.db) if a.db else db.DB_PATH
    db.init_db(path)
    with db.get_connection(path) as conn:
        where = "" if a.force else " WHERE license IS NULL OR license IN ('', 'unknown')"
        rows = conn.execute(
            f"SELECT id, arxiv_id, title, resource_type, venue_or_comment FROM papers{where} ORDER BY id"
        ).fetchall()
        if a.limit:
            rows = rows[: a.limit]
        counts: dict[str, int] = {}
        last = 0.0
        fails = 0
        for i, r in enumerate(rows, 1):
            label, url = "unknown", ""
            note = r["venue_or_comment"] or ""
            aid = (r["arxiv_id"] or "").strip()
            if aid and _ID_RE.match(aid) and not a.offline:
                time.sleep(max(0.0, a.delay - (time.monotonic() - last)))
                last = time.monotonic()
                got = fetch_arxiv(aid)
                if got is not None:
                    fails = 0
                    url = got or ARXIV_DEFAULT
                    label = label_from_url(url)
                else:
                    fails += 1
                    if fails >= 5:
                        print("arXiv unreachable 5x in a row; continuing offline (rerun later to fill arXiv rows)")
                        a.offline = True
            if label == "unknown" and (r["resource_type"] == "textbook" or "·" in note):
                label = label_from_text(note)
                url = _cc_url(label) if label.startswith("CC") else ""
            if "openstax" in f"{note} {r['title']}".lower():
                label += ";" + db.NO_TRAIN_MARK
            db.set_license(conn, r["id"], label, url)
            if i % 10 == 0:
                conn.commit()
            counts[label] = counts.get(label, 0) + 1
            print(f"[{i}/{len(rows)}] #{r['id']} {label:24} {r['title'][:60]}", flush=True)
        conn.commit()
    print("\n".join(f"{v:5}  {k}" for k, v in sorted(counts.items(), key=lambda x: -x[1])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
