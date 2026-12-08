"""Index a personal Markdown / notes folder into Atelier's local Jarvis vault."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

import db  # noqa: E402
import jarvis_engine  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Index Markdown/notes directory into local Jarvis vault.")
    parser.add_argument("folder", help="Path to your Markdown, Obsidian vault, or notes folder")
    parser.add_argument("--label", default=None, help="Optional label for this vault folder")
    args = parser.parse_args()

    db.init_db()
    with db.get_connection() as conn:
        res = jarvis_engine.index_vault_folder(conn, args.folder, folder_label=args.label)
    print(
        f"Indexed {res['indexed_files']} file(s) ({res['new_chunks']} new chunks, {res['skipped_files']} skipped) "
        f"from {res['folder']}. Vault total: {res['total_docs']} docs / {res['total_chunks']} chunks."
    )


if __name__ == "__main__":
    main()
