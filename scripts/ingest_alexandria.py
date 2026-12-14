"""Ingest Library of Alexandria JSON catalogs into SQLite + PDF store + local RAG index."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

import db  # noqa: E402
import rag_engine  # noqa: E402

DEFAULT_DATA_DIR = ROOT_DIR / "data" / "alexandria"
USER_AGENT = "AtelierOfInquiry/1.0 (+https://github.com/sebasnyc/atelier-of-inquiry)"

_ARXIV_LOCK = threading.Lock()
_LAST_ARXIV_TS = 0.0


def is_valid_pdf(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size < 1024:
        return False
    try:
        with path.open("rb") as f:
            return f.read(5) == b"%PDF-"
    except OSError:
        return False


def _clean_arxiv_id(raw: Any) -> str | None:
    val = str(raw or "").strip()
    if not val:
        return None
    return re.sub(r"v\d+$", "", val)


def _clean_tags(raw_tags: Any) -> list[str]:
    if isinstance(raw_tags, str):
        items = [t.strip() for t in raw_tags.split(",")]
    elif isinstance(raw_tags, list):
        items = [str(t).strip() for t in raw_tags]
    else:
        items = []
    cleaned: list[str] = []
    seen: set[str] = set()
    for t in items:
        t_norm = t.lstrip("#").strip().lower()
        if t_norm and t_norm not in seen:
            seen.add(t_norm)
            cleaned.append(t_norm)
    return cleaned


def _pdf_target_for_record(record: dict[str, Any]) -> tuple[Path, str]:
    arxiv_id = _clean_arxiv_id(record.get("arxiv_id"))
    if arxiv_id:
        fname = arxiv_id.replace("/", "_") + ".pdf"
    else:
        title = (record.get("title") or "resource").strip()
        slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")[:44] or "textbook"
        digest = hashlib.sha1((record.get("pdf_url") or title).encode("utf-8")).hexdigest()[:10]
        fname = f"tb_{digest}_{slug}.pdf"
    return db.PAPERS_DIR / fname, f"papers/{fname}"


def _download_pdf_stream(
    url: str,
    out_path: Path,
    *,
    timeout: int,
    max_bytes: int | None,
    arxiv_delay: float,
) -> tuple[bool, int | None, str]:
    """Stream-download a PDF safely with %PDF- magic check and optional size cap."""
    global _LAST_ARXIV_TS
    host = urllib.parse.urlparse(url).netloc.lower()
    if "arxiv.org" in host and arxiv_delay > 0:
        with _ARXIV_LOCK:
            wait = arxiv_delay - (time.monotonic() - _LAST_ARXIV_TS)
            if wait > 0:
                time.sleep(wait)
            _LAST_ARXIV_TS = time.monotonic()

    tmp_path = out_path.with_suffix(".pdf.part")
    try:
        parts = urllib.parse.urlsplit(url)
        safe_url = urllib.parse.urlunsplit(
            (parts.scheme, parts.netloc, urllib.parse.quote(parts.path, safe="/%:@"), parts.query, parts.fragment)
        )
        req = urllib.request.Request(
            safe_url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/pdf,*/*;q=0.8",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content_len = resp.headers.get("Content-Length")
            if max_bytes and content_len and content_len.isdigit():
                if int(content_len) > max_bytes:
                    return False, None, f"skipped (> {max_bytes // (1024 * 1024)} MB)"

            first_chunk = resp.read(65536)
            if not first_chunk or first_chunk[:5] != b"%PDF-":
                return False, None, "not a PDF (%PDF- header missing)"

            total = len(first_chunk)
            if max_bytes and total > max_bytes:
                return False, None, f"skipped (> {max_bytes // (1024 * 1024)} MB)"

            out_path.parent.mkdir(parents=True, exist_ok=True)
            with tmp_path.open("wb") as f:
                f.write(first_chunk)
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if max_bytes and total > max_bytes:
                        f.close()
                        tmp_path.unlink(missing_ok=True)
                        return False, None, f"skipped (> {max_bytes // (1024 * 1024)} MB)"
                    f.write(chunk)

        if total < 1024:
            tmp_path.unlink(missing_ok=True)
            return False, None, "file too small"

        tmp_path.replace(out_path)
        return True, total, "downloaded"
    except Exception as exc:
        tmp_path.unlink(missing_ok=True)
        return False, None, str(exc)


def index_metadata_fallback(conn: Any, paper: dict[str, Any]) -> int:
    """Index title, metadata, key takeaway, and abstract into paper_chunks for un-downloaded items."""
    parts = [
        f"{paper.get('title', '')} ({paper.get('resource_type', 'paper')}, {paper.get('domain', '')} - {paper.get('subtopic', '')}).",
        f"Authors: {paper.get('authors_display', '')}." if paper.get("authors_display") else "",
        f"Source: {paper.get('venue_or_comment', '')}." if paper.get("venue_or_comment") else "",
        f"Topics: {', '.join(paper.get('tags') or [])}." if paper.get("tags") else "",
        f"Key Takeaway: {paper.get('key_takeaway', '')}" if paper.get("key_takeaway") else "",
        f"Abstract: {paper.get('abstract', '')}" if paper.get("abstract") else "",
    ]
    full_text = " ".join(p for p in parts if p).strip()
    if not full_text:
        return 0

    chunks = rag_engine._chunk_text(full_text)
    if not chunks:
        chunks = [full_text]

    conn.execute("DELETE FROM paper_chunks WHERE paper_id = ?", (paper["id"],))
    inserted = 0
    for idx, chunk in enumerate(chunks):
        vec = rag_engine.embed_text(chunk)
        conn.execute(
            "INSERT INTO paper_chunks (paper_id, page_number, chunk_index, text, vec) VALUES (?, ?, ?, ?, ?)",
            (paper["id"], 1, idx, chunk, vec.tobytes()),
        )
        inserted += 1
    return inserted


def load_catalog_files(data_dir: Path) -> list[dict[str, Any]]:
    if not data_dir.is_dir():
        return []
    records: list[dict[str, Any]] = []
    for json_path in sorted(data_dir.glob("*.json")):
        try:
            payload = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"[warn] Skipping unreadable {json_path.name}: {exc}", file=sys.stderr)
            continue
        items = payload if isinstance(payload, list) else payload.get("items", [])
        for raw in items:
            if not isinstance(raw, dict) or not (raw.get("title") or "").strip():
                continue
            item = dict(raw)
            item["_source_file"] = json_path.name
            records.append(item)
    return records


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingest Alexandria JSON catalogs into SQLite and RAG index")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="Directory of *.json catalogs")
    parser.add_argument("--max-downloads", type=int, default=0, help="Max new PDF downloads (0 = unlimited)")
    parser.add_argument("--max-pdf-mb", type=float, default=40.0, help="Skip PDFs larger than N MB (0 = unlimited)")
    parser.add_argument("--timeout", type=int, default=30, help="HTTP timeout per PDF in seconds")
    parser.add_argument("--workers", type=int, default=6, help="Parallel download worker count")
    parser.add_argument("--arxiv-delay", type=float, default=0.6, help="Min seconds between arXiv PDF requests")
    parser.add_argument("--skip-downloads", action="store_true", help="Skip PDF downloads and index metadata chunks")
    parser.add_argument("--force-reindex", action="store_true", help="Recompute RAG chunks for ingested items")
    parser.add_argument("--no-index", action="store_true", help="Skip RAG chunk indexing")
    args = parser.parse_args()

    db.init_db()
    db.PAPERS_DIR.mkdir(parents=True, exist_ok=True)

    records = load_catalog_files(args.data_dir)
    if not records:
        print(f"No JSON records found in {args.data_dir}")
        return 0

    max_bytes = int(args.max_pdf_mb * 1024 * 1024) if args.max_pdf_mb and args.max_pdf_mb > 0 else None

    # Deduplicate records across JSON files by arxiv_id or normalized title
    deduped: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for rec in records:
        ax = _clean_arxiv_id(rec.get("arxiv_id"))
        key = f"arxiv:{ax}" if ax else f"title:{rec['title'].strip().lower()}"
        if key in seen_keys:
            continue
        seen_keys.add(key)
        rec["arxiv_id"] = ax
        rec["tags"] = _clean_tags(rec.get("tags"))
        rtype = str(rec.get("resource_type") or "paper").strip().lower()
        rec["resource_type"] = "textbook" if rtype == "textbook" else "paper"
        deduped.append(rec)

    print(f"Loaded {len(deduped)} unique items from {args.data_dir}", flush=True)

    # Check existing local PDFs and queue missing ones for download
    pdf_results: dict[int, tuple[bool, str, int | None]] = {}
    download_queue: list[tuple[int, str, Path, str]] = []

    for idx, rec in enumerate(deduped):
        out_path, rel_path = _pdf_target_for_record(rec)
        if is_valid_pdf(out_path):
            pdf_results[idx] = (True, rel_path, out_path.stat().st_size)
            continue
        pdf_url = (rec.get("pdf_url") or "").strip()
        if not args.skip_downloads and pdf_url:
            if not args.max_downloads or len(download_queue) < args.max_downloads:
                download_queue.append((idx, pdf_url, out_path, rel_path))

    if download_queue:
        print(f"Downloading {len(download_queue)} open PDFs (workers={args.workers}, timeout={args.timeout}s)...", flush=True)
        dl_ok = 0
        dl_skip = 0
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futs = {
                pool.submit(
                    _download_pdf_stream,
                    url,
                    out_path,
                    timeout=args.timeout,
                    max_bytes=max_bytes,
                    arxiv_delay=args.arxiv_delay,
                ): (idx, rel_path, deduped[idx]["title"])
                for idx, url, out_path, rel_path in download_queue
            }
            for done_i, fut in enumerate(as_completed(futs), start=1):
                idx, rel_path, title = futs[fut]
                ok, size, reason = fut.result()
                if ok:
                    dl_ok += 1
                    pdf_results[idx] = (True, rel_path, size)
                else:
                    dl_skip += 1
                if done_i % 25 == 0 or done_i == len(download_queue):
                    print(f"  [downloads {done_i}/{len(download_queue)}] ok={dl_ok}, fallback={dl_skip}", flush=True)

    # Upsert all items and build RAG chunks cleanly on single SQLite connection
    newly_indexed_pdfs = 0
    newly_indexed_meta = 0
    domain_counts: dict[str, dict[str, int]] = defaultdict(lambda: {"textbooks": 0, "papers": 0, "pdfs": 0})

    with db.get_connection() as conn:
        for idx, rec in enumerate(deduped):
            has_pdf, rel_path, size = pdf_results.get(idx, (False, "", None))
            payload = dict(rec)
            if has_pdf:
                payload["local_pdf_path"] = rel_path
                payload["pdf_downloaded"] = True
                payload["pdf_size_bytes"] = size

            paper_id = db.upsert_paper(conn, payload)
            paper = db.get_paper(conn, paper_id)
            assert paper is not None

            dom = paper["domain"]
            if paper.get("resource_type") == "textbook":
                domain_counts[dom]["textbooks"] += 1
            else:
                domain_counts[dom]["papers"] += 1
            if paper.get("pdf_downloaded"):
                domain_counts[dom]["pdfs"] += 1

            if not args.no_index:
                existing_chunks = conn.execute(
                    "SELECT COUNT(*) FROM paper_chunks WHERE paper_id = ?", (paper_id,)
                ).fetchone()[0]
                if paper.get("pdf_downloaded"):
                    # Replace metadata-only stub or index if empty/forced
                    if existing_chunks == 0 or args.force_reindex or (has_pdf and existing_chunks <= 2):
                        try:
                            n_ch = rag_engine.index_paper(conn, paper_id)
                            if n_ch > 0:
                                newly_indexed_pdfs += 1
                        except Exception:
                            if existing_chunks == 0:
                                n_ch = index_metadata_fallback(conn, paper)
                                if n_ch > 0:
                                    newly_indexed_meta += 1
                elif existing_chunks == 0 or args.force_reindex:
                    n_ch = index_metadata_fallback(conn, paper)
                    if n_ch > 0:
                        newly_indexed_meta += 1

        conn.commit()
        stats = db.get_stats(conn)
        rag_stats = rag_engine.get_index_stats(conn)

    print("\nIngested Alexandria Batch Summary by Domain:")
    for dom in sorted(domain_counts):
        c = domain_counts[dom]
        print(f"  {dom}: textbooks={c['textbooks']}, papers={c['papers']} (pdfs={c['pdfs']})")

    print(
        f"\nDatabase Totals: {stats['total_papers']} resources "
        f"(textbooks={stats['by_type'].get('textbook', 0)}, papers={stats['by_type'].get('paper', 0)}), "
        f"pdfs_downloaded={stats['pdfs_downloaded']}, "
        f"rag_indexed={rag_stats['indexed_papers']} ({rag_stats['total_chunks']} chunks; "
        f"newly_indexed_pdfs={newly_indexed_pdfs}, metadata_fallbacks={newly_indexed_meta})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
