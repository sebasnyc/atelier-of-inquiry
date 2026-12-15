"""Build the semantic layer (concepts, chunk/paper concept links, co-occurrence graph, paper doc index).

python scripts/build_semantic_layer.py [--db PATH] [--full] [--summaries [--limit N]] [--status]
Incremental by default: only papers whose chunks changed are re-tagged.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import atelier_semantic as sem  # noqa: E402
import db  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="")
    ap.add_argument("--full", action="store_true", help="rebuild vocabulary and all links")
    ap.add_argument("--summaries", action="store_true", help="also write LLM paper summaries (needs a brain)")
    ap.add_argument("--limit", type=int, default=0, help="max papers to summarize this run")
    ap.add_argument("--glossary", default="")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("-q", "--quiet", action="store_true")
    a = ap.parse_args()
    path = Path(a.db) if a.db else db.DB_PATH
    if not path.is_file():
        print(f"no database at {path}")
        return 1
    db.init_db(path)
    log = (lambda s: None) if a.quiet else (lambda s: print(s, flush=True))
    with db.get_connection(path) as conn:
        if a.status:
            print(json.dumps(sem.status(conn), indent=2))
            return 0
        t0 = time.time()
        st = sem.build(conn, full=a.full, glossary=Path(a.glossary) if a.glossary else None, log=log)
        if a.summaries:
            st["summaries"] = sem.summarize(conn, limit=a.limit, log=log)
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        st.update(sem.status(conn))
        st["total_seconds"] = round(time.time() - t0, 1)
    print(json.dumps(st, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
