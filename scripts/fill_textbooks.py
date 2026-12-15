"""Find textbooks with no body text and fill them from your own local PDFs.

  --list                 write data/missing_textbooks.csv and print it
  --from FOLDER          match PDFs in FOLDER to the missing titles (filename, PDF metadata, first pages)
  --from FOLDER --apply  copy matched PDFs into the library and index them (takes a backup first)

Nothing is downloaded.
"""

from __future__ import annotations

import argparse
import csv
import difflib
import re
import shutil
import sqlite3
import sys
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import db  # noqa: E402

CSV_OUT = ROOT / "data" / "missing_textbooks.csv"
_STOP = frozenset("a an and the of for to in on with by from into its edition ed vol volume version draft".split())
_ROMAN = {"i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8", "ix": "9", "x": "10"}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = s.replace("&", " and ").replace("c++", "cpp").replace("c#", "csharp")
    return " ".join(re.findall(r"[a-z0-9]+", s))


def core(title: str) -> str:
    t = re.sub(r"\([^)]*\)", " ", title or "")
    return norm(t.split(":")[0]) if len(norm(t.split(":")[0]).split()) >= 2 else norm(t)


def toks(s: str) -> list[str]:
    return [w for w in s.split() if w not in _STOP and (len(w) > 1 or w.isdigit())]


def nums(s: str) -> set[str]:
    w = s.split()
    out = {x for x in w if x.isdigit() and len(x) < 3}
    out |= {_ROMAN[w[i + 1]] for i in range(len(w) - 1) if w[i] in ("volume", "vol") and w[i + 1] in _ROMAN}
    return out


def has_col(conn: sqlite3.Connection, col: str) -> bool:
    return any(r[1] == col for r in conn.execute("PRAGMA table_info(papers)"))


def missing(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    lic = "p.license" if has_col(conn, "license") else "''"
    rows = conn.execute(f"""
        SELECT p.id, p.title, p.authors_display, p.year, {lic} AS license, p.domain, p.pdf_url, p.abs_url,
               p.local_pdf_path, p.pdf_downloaded, COUNT(c.id) AS n
        FROM papers p LEFT JOIN paper_chunks c ON c.paper_id = p.id
        WHERE p.resource_type = 'textbook'
        GROUP BY p.id ORDER BY p.domain, p.title""").fetchall()
    return [dict(r) for r in rows if r["n"] == 0 or not r["local_pdf_path"] or not r["pdf_downloaded"]]


def write_list(conn: sqlite3.Connection, out: Path) -> list[dict[str, Any]]:
    ms = missing(conn)
    lic = has_col(conn, "license")
    cols = ["id", "title", "authors", "year"] + (["license"] if lic else []) + ["domain", "url"]
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for m in ms:
            w.writerow([m["id"], m["title"], m["authors_display"] or "", m["year"] or ""] + ([m["license"]] if lic else [])
                       + [m["domain"], m["pdf_url"] or m["abs_url"] or ""])
    return ms


def pdf_info(path: Path, pages: int = 2) -> dict[str, str]:
    info = {"file": norm(path.stem.replace("_", " ").replace("-", " ")), "meta": "", "text": ""}
    try:
        from pypdf import PdfReader

        r = PdfReader(str(path))
        md = r.metadata
        info["meta"] = norm(str(getattr(md, "title", "") or "")) if md else ""
        txt = []
        for pg in r.pages[:pages]:
            try:
                txt.append(pg.extract_text() or "")
            except Exception:
                pass
        info["text"] = norm(" ".join(txt))[:4000]
    except Exception:
        pass
    return info


def _ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    ta, tb = set(toks(a)), set(toks(b))
    jac = len(ta & tb) / len(ta | tb) if ta and tb else 0.0
    return max(difflib.SequenceMatcher(None, a, b).ratio(), jac)


def score(title: str, info: dict[str, str]) -> tuple[float, str]:
    full, c = norm(title), core(title)
    best, why = 0.0, ""
    for k in ("file", "meta"):
        s = max(_ratio(full, info[k]), _ratio(c, info[k]))
        if s > best:
            best, why = s, k
    txt = info["text"]
    if txt:
        f = norm(re.sub(r"\([^)]*\)", " ", title or ""))
        ft = toks(f)
        tt = set(toks(txt))
        cov = sum(t in tt for t in ft) / len(ft) if ft else 0.0
        long_ = len(ft) >= 3
        s = (0.97 if long_ else 0.6) if f and f" {f} " in f" {txt} " else \
            (0.85 if len(toks(c)) >= 3 else 0.55) if c and f" {c} " in f" {txt} " else 0.75 * cov if long_ else 0.0
        if s > best:
            best, why = s, "text"
    tn = nums(full)
    cn = nums(info["file"]) | nums(info["meta"]) | (nums(txt[:400]) if why == "text" else set())
    if tn and cn and not (tn & cn):
        best *= 0.6
    return round(best, 3), why


def match(books: list[dict[str, Any]], folder: Path, min_score: float) -> tuple[list[dict], list[dict]]:
    pdfs = sorted(p for p in folder.rglob("*") if p.suffix.lower() == ".pdf" and p.is_file())
    infos = {p: pdf_info(p) for p in pdfs}
    cand = []
    for b in books:
        for p in pdfs:
            s, why = score(b["title"], infos[p])
            cand.append((s, why, b["id"], p))
    cand.sort(key=lambda x: (-x[0], x[2], str(x[3])))
    used_b, used_p, pairs = set(), set(), []
    for s, why, bid, p in cand:
        if s < min_score:
            break
        if bid in used_b or p in used_p:
            continue
        used_b.add(bid)
        used_p.add(p)
        pairs.append({"id": bid, "pdf": p, "score": s, "via": why})
    byid = {b["id"]: b for b in books}
    for x in pairs:
        x["title"] = byid[x["id"]]["title"]
    near = []
    for p in pdfs:
        if p in used_p:
            continue
        top = next(((s, why, bid) for s, why, bid, q in cand if q == p and bid not in used_b), None)
        if top:
            near.append({"pdf": p, "score": top[0], "via": top[1], "id": top[2], "title": byid[top[2]]["title"]})
    return pairs, near


def ingest(conn: sqlite3.Connection, pid: int, src: Path, *, backends: str | None = None) -> dict[str, Any]:
    import atelier_extract as ax
    import ingest_alexandria as ia

    if not ia.is_valid_pdf(src):
        return {"id": pid, "ok": False, "why": "not a valid PDF"}
    ax.ensure_schema(conn)
    paper = db.get_paper(conn, pid)
    dst, rel = ia._pdf_target_for_record(paper)
    dst.parent.mkdir(parents=True, exist_ok=True)
    copied = dst.resolve() != src.resolve() and not dst.exists()
    if dst.resolve() != src.resolve():
        shutil.copy2(src, dst)
    old = (paper.get("local_pdf_path") or "", int(bool(paper.get("pdf_downloaded"))), paper.get("pdf_size_bytes"))
    conn.execute("UPDATE papers SET local_pdf_path = ?, pdf_downloaded = 1, pdf_size_bytes = ?, updated_at = ? WHERE id = ?",
                 (rel, dst.stat().st_size, db._now_iso(), pid))
    r = ax.index_paper(conn, pid, backends=backends)
    if not r["body"]:
        conn.execute("DELETE FROM paper_chunks WHERE paper_id = ?", (pid,))
        conn.execute("DELETE FROM extract_state WHERE paper_id = ?", (pid,))
        conn.execute("UPDATE papers SET local_pdf_path = ?, pdf_downloaded = ?, pdf_size_bytes = ? WHERE id = ?", (*old, pid))
        ia.index_metadata_fallback(conn, db.get_paper(conn, pid))
        conn.commit()
        if copied:
            dst.unlink(missing_ok=True)
        return {"id": pid, "ok": False, "why": r["why"] or "no extractable text (scanned? OCR it first)", "chunks": 0,
                "notes": r["notes"]}
    conn.commit()
    return {"id": pid, "ok": True, "chunks": r["chunks"], "pages": r["pages"], "sections": r["sections"],
            "backend": r["backend"], "path": rel, "notes": r["notes"], "openstax": is_openstax(paper)}


def is_openstax(p: dict[str, Any]) -> bool:
    """Same test scripts/export_training.py uses to keep OpenStax books out of training data."""
    import export_training

    return export_training.is_openstax(p)


def summary(results: list[dict[str, Any]], still: int) -> list[str]:
    ok = [r for r in results if r["ok"]]
    bad = [r for r in results if not r["ok"]]
    out = [f"\nSummary: filled {len(ok)} of {len(results)} matched textbooks; {still} still without body text"]
    if ok:
        out.append(f"  passages added: {sum(r['chunks'] for r in ok)} over {sum(r['pages'] for r in ok)} pages, "
                   f"{sum(r['sections'] for r in ok)} sections")
        by = Counter(r["backend"] for r in ok)
        out.append("  extractors used: " + ", ".join(f"{k} {v}" for k, v in by.most_common()))
    if bad:
        why = Counter(r["why"] for r in bad)
        out.append("  skipped: " + "; ".join(f"{v} {k}" for k, v in why.most_common()))
    ox = [r for r in ok if r.get("openstax")]
    if ox:
        out.append(f"  {len(ox)} OpenStax book(s): searchable in Atelier, left out of training exports "
                   "(scripts/export_training.py)")
    return out


def main() -> int:
    for f in (sys.stdout, sys.stderr):
        try:
            f.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--from", dest="folder", default="")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--min", type=float, default=0.62, help="minimum match score (0-1, default 0.62)")
    ap.add_argument("--only", default="", help="comma list of paper ids to restrict to")
    ap.add_argument("--db", default="")
    ap.add_argument("--data", default="", help="app data folder (holds papers/ and papers_db.sqlite); default: the app's")
    ap.add_argument("--csv", default=str(CSV_OUT))
    ap.add_argument("--no-backup", action="store_true")
    ap.add_argument("--backends", default=None, help="extractor order, e.g. grobid,marker,pypdf (default: atelier_extract's)")
    a = ap.parse_args()
    if a.data:
        db.ROOT_DIR = Path(a.data)
        db.PAPERS_DIR = db.ROOT_DIR / "papers"
        db.DB_PATH = db.ROOT_DIR / "papers_db.sqlite"
    path = Path(a.db) if a.db else db.DB_PATH
    if not path.is_file():
        print(f"no database at {path}", file=sys.stderr)
        return 2
    if not (a.list or a.folder):
        ap.print_help()
        return 1
    ro = not a.apply
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, factory=db.Conn) if ro else db.get_connection(path)
    conn.row_factory = sqlite3.Row
    with conn:
        ms = missing(conn)
        if a.only:
            keep = {int(x) for x in a.only.split(",") if x.strip().isdigit()}
            ms = [m for m in ms if m["id"] in keep]
        tb = conn.execute("SELECT COUNT(*) FROM papers WHERE resource_type = 'textbook'").fetchone()[0]
        if a.list:
            write_list(conn, Path(a.csv))
            print(f"{len(ms)} of {tb} textbooks have no body text -> {a.csv}")
            for m in ms:
                print(f"  #{m['id']:<4} {m['year'] or '':<5} {(m['license'] or '')[:18]:18} {m['title'][:70]}")
        if not a.folder:
            return 0
        folder = Path(a.folder)
        if not folder.is_dir():
            print(f"not a folder: {folder}", file=sys.stderr)
            return 2
        pairs, near = match(ms, folder, a.min)
        print(f"\n{len(pairs)} matches (score >= {a.min})")
        for x in pairs:
            print(f"  {x['score']:.2f} {x['via']:4} #{x['id']:<4} {x['title'][:52]:52} <- {x['pdf'].name}")
        if near:
            print(f"\n{len(near)} PDFs below threshold (best guess)")
            for x in near:
                print(f"  {x['score']:.2f} {x['via']:4} #{x['id']:<4} {x['title'][:52]:52} ?  {x['pdf'].name}")
        if not a.apply:
            if pairs:
                print("\nre-run with --apply to ingest these (use --only ID,ID to pick)")
            return 0
        if not pairs:
            return 0
        if not a.no_backup:
            import atelier_backup

            b = atelier_backup.backup(src=path, tag="prefill")
            print(f"\nbackup: {b['path']}")
        results = []
        for x in pairs:
            r = ingest(conn, x["id"], x["pdf"], backends=a.backends)
            results.append(r)
            print(f"  #{x['id']:<4} " + (f"{r['chunks']} passages, {r['sections']} sections over {r['pages']} pages ({r['backend']})"
                                         if r["ok"] else f"skipped: {r['why']}"))
            for n in r.get("notes") or []:
                print(f"         note: {n}")
        for line in summary(results, len(missing(conn))):
            print(line)
        if any(r["ok"] for r in results):
            print("  new passages get semantic vectors automatically when the embedding model is running; "
                  "otherwise run scripts/embed_library.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
