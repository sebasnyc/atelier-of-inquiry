"""Download full PDFs for papers in papers_db.sqlite using arXiv skill download_paper.py."""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

import db  # noqa: E402

PYTHON_EXE = sys.executable
DOWNLOAD_SCRIPT = str(
    Path.home()
    / ".gemini"
    / "config"
    / "plugins"
    / "scientific-literature"
    / "skills"
    / "literature_search_arxiv"
    / "scripts"
    / "download_paper.py"
)


def is_valid_pdf(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size < 1024:
        return False
    with path.open("rb") as f:
        return f.read(5) == b"%PDF-"


def main() -> int:
    parser = argparse.ArgumentParser(description="Download local PDFs for papers in SQLite DB")
    parser.add_argument("--limit", type=int, default=0, help="Optional limit on downloads")
    args = parser.parse_args()

    db.init_db()
    db.PAPERS_DIR.mkdir(parents=True, exist_ok=True)

    with db.get_connection() as conn:
        rows = conn.execute(
            "SELECT id, arxiv_id, title FROM papers WHERE arxiv_id IS NOT NULL ORDER BY id"
        ).fetchall()

    attempted = 0
    succeeded = 0
    failed: list[str] = []

    for row in rows:
        paper_id = row["id"]
        arxiv_id = row["arxiv_id"]
        safe_filename = arxiv_id.replace("/", "_") + ".pdf"
        out_path = db.PAPERS_DIR / safe_filename
        rel_path = f"papers/{safe_filename}"

        if is_valid_pdf(out_path):
            with db.get_connection() as conn:
                conn.execute(
                    "UPDATE papers SET local_pdf_path = ?, pdf_downloaded = 1, pdf_size_bytes = ? WHERE id = ?",
                    (rel_path, out_path.stat().st_size, paper_id),
                )
                conn.commit()
            succeeded += 1
            continue

        if args.limit and attempted >= args.limit:
            break
        attempted += 1

        print(f"[{attempted}] Downloading {arxiv_id} - {row['title'][:60]}...", flush=True)
        cmd = [
            PYTHON_EXE,
            DOWNLOAD_SCRIPT,
            "--id",
            arxiv_id,
            "--format",
            "pdf",
            "--output",
            str(out_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode == 0 and is_valid_pdf(out_path):
            size = out_path.stat().st_size
            with db.get_connection() as conn:
                conn.execute(
                    "UPDATE papers SET local_pdf_path = ?, pdf_downloaded = 1, pdf_size_bytes = ? WHERE id = ?",
                    (rel_path, size, paper_id),
                )
                conn.commit()
            succeeded += 1
            print(f"    OK ({size // 1024} KB)", flush=True)
        else:
            if out_path.exists() and not is_valid_pdf(out_path):
                out_path.unlink(missing_ok=True)
            err = (proc.stderr or proc.stdout or "").strip().splitlines()[-1:] or ["failed"]
            print(f"    FAILED: {err[0]}", flush=True)
            if "403" in (proc.stderr or "") or "not allowed by policy" in (proc.stderr or ""):
                return 1
            failed.append(arxiv_id)

        time.sleep(3.2)

    print(f"\nDone. Valid local PDFs: {succeeded}/{len(rows)}. Failed: {len(failed)}")
    if failed:
        print("Failed IDs:", ", ".join(failed))
    return 1 if (attempted > 0 and succeeded == 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())
