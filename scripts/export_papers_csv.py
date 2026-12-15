"""Regenerate data/papers.csv from the library DB, keeping the existing header order (new columns go at the end)."""

from __future__ import annotations

import argparse
import csv
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import db  # noqa: E402

OUT = ROOT / "data" / "papers.csv"
BASE = ["id", "arxiv_id", "doi", "title", "authors_display", "year", "published_date", "domain", "subtopic", "cited_by_count",
        "reading_status", "rating", "tags", "abs_url", "pdf_url", "local_pdf_path", "pdf_downloaded", "key_takeaway", "abstract", "notes"]
EXTRA = ["resource_type", "license"]


def header(path: Path) -> list[str]:
    cols = BASE
    if path.is_file():
        with path.open(newline="", encoding="utf-8") as f:
            cols = next(csv.reader(f), None) or BASE
    return cols + [c for c in EXTRA if c not in cols]


def rows(conn: sqlite3.Connection) -> list[dict]:
    have = {r[1] for r in conn.execute("PRAGMA table_info(papers)")}
    tags: dict[int, list[str]] = {}
    for pid, name in conn.execute("SELECT pt.paper_id, t.name FROM paper_tags pt JOIN tags t ON t.id = pt.tag_id ORDER BY t.name"):
        tags.setdefault(pid, []).append(name)
    out = []
    for r in conn.execute("SELECT * FROM papers ORDER BY COALESCE(published_date, '') DESC, id DESC"):
        d = {k: r[k] for k in r.keys()}
        d["tags"] = ", ".join(tags.get(d["id"], []))
        d["pdf_downloaded"] = bool(d.get("pdf_downloaded"))
        if "license" not in have:
            d["license"] = ""
        out.append(d)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    path = Path(a.db) if a.db else db.DB_PATH
    out = Path(a.out)
    before = 0
    if out.is_file():
        with out.open(newline="", encoding="utf-8") as f:
            before = sum(1 for _ in csv.DictReader(f))
    cols = header(out)
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rs = rows(conn)
    finally:
        conn.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".csv.tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(cols)
        for d in rs:
            w.writerow(["" if d.get(c) is None else d.get(c) for c in cols])
    tmp.replace(out)
    print(f"{out}: {before} -> {len(rs)} rows, {len(cols)} columns")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
