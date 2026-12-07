"""Index all downloaded PDFs into SQLite paper_chunks + chunks_fts for local hybrid RAG."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

import db  # noqa: E402
import rag_engine  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Index local PDFs for hybrid RAG search")
    parser.add_argument("--force", action="store_true", help="Re-index all papers")
    args = parser.parse_args()

    db.init_db()
    with db.get_connection() as conn:
        res = rag_engine.index_all_papers(conn, force=args.force)
        stats = rag_engine.get_index_stats(conn)
    print(
        f"Indexed {stats['indexed_papers']} papers -> {stats['total_chunks']} chunks "
        f"(newly indexed: {res['papers_newly_indexed']})"
    )


if __name__ == "__main__":
    main()
