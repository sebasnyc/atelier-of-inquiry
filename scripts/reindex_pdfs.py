"""Re-extract library PDFs into section-aware passages (see atelier_extract.py).

  --ids 12,40          only these resources
  --domain "Plasma"    only this domain (exact, case-insensitive)
  --type textbook      only textbooks (or: paper)
  --all                every resource with a local PDF
  --dry-run            show what would run and which extractors are available
  --force              redo resources already extracted by the current extractor version
  --backends grobid,pypdf   extractor order for this run
  --embed              fill semantic vectors for the new passages now (needs the embedding model running)
  --semantic           refresh the concept layer afterwards

Takes a backup first. Resumable: stop any time and run the same command again; finished resources are skipped.
Passages are only replaced when the new extraction found text, so a scanned PDF keeps what it had.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import atelier_extract as ax  # noqa: E402
import db  # noqa: E402


def select(conn: sqlite3.Connection, *, ids: list[int] | None = None, domain: str = "", rtype: str = "",
           everything: bool = False) -> list[dict[str, Any]]:
    where, args = ["p.pdf_downloaded = 1", "COALESCE(p.local_pdf_path, '') != ''"], []
    if ids:
        where.append(f"p.id IN ({','.join('?' * len(ids))})")
        args += ids
    if domain:
        where.append("LOWER(p.domain) = LOWER(?)")
        args.append(domain)
    if rtype:
        where.append("p.resource_type = ?")
        args.append(rtype)
    if not (ids or domain or rtype or everything):
        return []
    ax.ensure_schema(conn)
    rows = conn.execute(
        f"""SELECT p.id, p.title, p.local_pdf_path, s.ver, s.backend,
                   (SELECT COUNT(*) FROM paper_chunks c WHERE c.paper_id = p.id) AS n
            FROM papers p LEFT JOIN extract_state s ON s.paper_id = p.id
            WHERE {' AND '.join(where)} ORDER BY p.id""", args).fetchall()
    return [dict(r) for r in rows]


def pending(rows: list[dict[str, Any]], force: bool) -> list[dict[str, Any]]:
    return [r for r in rows if force or (r["ver"] or 0) < ax.EXTRACT_VER]


def run(conn: sqlite3.Connection, rows: list[dict[str, Any]], *, backends: str | None = None, embed: bool = False,
        log=print, fns=None) -> dict[str, Any]:
    stats: dict[str, Any] = {"done": 0, "kept": 0, "failed": 0, "missing": 0, "before": 0, "after": 0,
                             "backends": Counter(), "stopped": False}
    t0 = time.time()
    try:
        for i, r in enumerate(rows, 1):
            if not (db.ROOT_DIR / r["local_pdf_path"]).is_file():
                stats["missing"] += 1
                log(f"  [{i}/{len(rows)}] #{r['id']:<5} file missing: {r['local_pdf_path']}")
                continue
            try:
                res = ax.index_paper(conn, r["id"], backends=backends, keep_on_empty=True, embed=embed, fns=fns)
                conn.commit()
            except Exception as e:  # noqa: BLE001 - one bad PDF shouldn't stop the run
                conn.rollback()
                stats["failed"] += 1
                log(f"  [{i}/{len(rows)}] #{r['id']:<5} failed: {str(e)[:120]}")
                continue
            stats["before"] += res["before"]
            stats["after"] += res["chunks"]
            if res["body"]:
                stats["done"] += 1
                stats["backends"][res["backend"]] += 1
                log(f"  [{i}/{len(rows)}] #{r['id']:<5} {res['before']:>5} -> {res['chunks']:<5} passages  "
                    f"{res['sections']:>4} sections  {res['pages']:>4} pages  {res['backend']:<11} {r['title'][:48]}")
            else:
                stats["kept"] += 1
                log(f"  [{i}/{len(rows)}] #{r['id']:<5} {res['why']}  {r['title'][:48]}")
            for n in res["notes"]:
                log(f"           note: {n}")
    except KeyboardInterrupt:
        conn.commit()
        stats["stopped"] = True
    stats["secs"] = round(time.time() - t0, 1)
    return stats


def main() -> int:
    for f in (sys.stdout, sys.stderr):
        try:
            f.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ids", default="")
    ap.add_argument("--domain", default="")
    ap.add_argument("--type", dest="rtype", choices=("", "paper", "textbook"), default="")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--backends", default=None)
    ap.add_argument("--embed", action="store_true")
    ap.add_argument("--semantic", action="store_true")
    ap.add_argument("--no-backup", action="store_true")
    ap.add_argument("--db", default="")
    ap.add_argument("--data", default="", help="app data folder (holds papers/ and papers_db.sqlite); default: the app's")
    a = ap.parse_args()
    if a.data:
        db.ROOT_DIR = Path(a.data)
        db.PAPERS_DIR = db.ROOT_DIR / "papers"
        db.DB_PATH = db.ROOT_DIR / "papers_db.sqlite"
    path = Path(a.db) if a.db else db.DB_PATH
    if not path.is_file():
        print(f"no database at {path}", file=sys.stderr)
        return 2
    ids = [int(x) for x in a.ids.split(",") if x.strip().isdigit()]
    if not (ids or a.domain or a.rtype or a.all):
        ap.print_help()
        return 1

    print("extractors (in order):")
    av = ax.available()
    for n in ax.backend_order(a.backends):
        print(f"  {n:<12} {av.get(n, '')}")

    with db.get_connection(path) as conn:
        rows = select(conn, ids=ids, domain=a.domain, rtype=a.rtype, everything=a.all)
        todo = pending(rows, a.force)
        cur = sum(r["n"] for r in todo)
        print(f"\n{len(rows)} resources with a local PDF selected; {len(rows) - len(todo)} already done; "
              f"{len(todo)} to extract ({cur} passages now)")
        if a.dry_run or not todo:
            if todo and a.dry_run:
                for r in todo[:30]:
                    print(f"  #{r['id']:<5} {r['n']:>5} passages  {r['title'][:64]}")
                if len(todo) > 30:
                    print(f"  ... and {len(todo) - 30} more")
            return 0
        if not a.no_backup:
            import atelier_backup

            b = atelier_backup.backup(src=path, tag="reindex")
            print(f"backup: {b['path']}\n")
        st = run(conn, todo, backends=a.backends, embed=a.embed)
        ok = ax.fts_check(conn)
        print(f"\n{'stopped early: run the same command again to finish' if st['stopped'] else 'finished'} "
              f"in {st['secs']}s")
        print(f"  re-extracted {st['done']}, kept old passages {st['kept']}, failed {st['failed']}, "
              f"missing file {st['missing']}")
        print(f"  passages before {st['before']} -> after {st['after']}")
        if st["backends"]:
            print("  extractors used: " + ", ".join(f"{k} {v}" for k, v in st["backends"].most_common()))
        print(f"  keyword index: {'consistent' if ok else 'was out of step, rebuilt'}")

        import rag_engine

        emb = None
        try:
            emb = rag_engine.get_embedder(conn)
        except Exception:
            pass
        model = emb.name if emb else (conn.execute(
            "SELECT model FROM chunk_embeddings WHERE kind = 'paper' GROUP BY model ORDER BY COUNT(*) DESC LIMIT 1"
        ).fetchone() or [""])[0]
        if model:
            n = ax.stale_vectors(conn, model)
            print(f"  semantic vectors ({model}): {n} passages need one"
                  + ("" if not n else " -> run: python scripts/embed_library.py --kind paper"))
        if a.semantic:
            import atelier_semantic

            atelier_semantic.build(conn, log=lambda m: print(f"  {m}"))
        else:
            print("  concept layer: run python scripts/build_semantic_layer.py to refresh it for these resources")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
