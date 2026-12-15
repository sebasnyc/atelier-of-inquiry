"""Batch-embed paper and vault chunks for semantic search (resumable)."""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import db  # noqa: E402
import rag_engine  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", default="", help="Ollama embed model (default: ATELIER_EMBED_MODEL or nomic-embed-text)")
    ap.add_argument("--path", default="", help="local sentence-transformers folder (overrides --model)")
    ap.add_argument("--url", default="", help="Ollama URL (default http://127.0.0.1:11434)")
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--limit", type=int, default=0, help="max chunks per kind (0 = all)")
    ap.add_argument("--kind", choices=("paper", "vault", "all"), default="all")
    ap.add_argument("--db", default="", help="database path (default: app database)")
    ap.add_argument("--force", action="store_true", help="delete existing vectors for this model first")
    ap.add_argument("--prune", action="store_true", help="delete vectors of all other models afterwards")
    ap.add_argument("--save", action="store_true", help="remember --model/--path/--url as the app default")
    a = ap.parse_args()

    if a.model:
        os.environ["ATELIER_EMBED_MODEL"] = a.model
    if a.path:
        os.environ["ATELIER_EMBED_PATH"] = a.path
    if a.url:
        os.environ["ATELIER_OLLAMA_URL"] = a.url
    path = Path(a.db) if a.db else db.DB_PATH
    db.init_db(path)
    with db.get_connection(path) as conn:
        emb = rag_engine.get_embedder(conn)
        if emb is None:
            c = rag_engine.embed_config(conn)
            print(f"No embedder available. Start Ollama and run: ollama pull {c['model']}", file=sys.stderr)
            print("(or pass --path to a sentence-transformers folder)", file=sys.stderr)
            return 1
        if a.save:
            for k, v in (("embed_model", a.model), ("embed_path", a.path), ("ollama_url", a.url)):
                if v:
                    db.set_meta(conn, k, v)
            conn.commit()
        print(f"embedder: {emb.kind} · {emb.name}")
        kinds = ("paper", "vault") if a.kind == "all" else (a.kind,)
        for kind in kinds:
            tbl = rag_engine._SRC[kind][0]
            if a.force:
                conn.execute("DELETE FROM chunk_embeddings WHERE kind = ? AND model = ?", (kind, emb.name))
                conn.commit()
            tot = conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
            have = conn.execute(
                "SELECT COUNT(*) FROM chunk_embeddings WHERE kind = ? AND model = ?", (kind, emb.name)
            ).fetchone()[0]
            todo = tot - have if not a.limit else min(a.limit, tot - have)
            print(f"{kind}: {have}/{tot} embedded, {todo} to go")
            if todo <= 0:
                continue
            t0 = time.time()
            last = [0.0]

            def prog(n: int) -> None:
                if time.time() - last[0] < 1 and n < todo:
                    return
                last[0] = time.time()
                el = time.time() - t0
                rate = n / el if el else 0.0
                eta = (todo - n) / rate if rate else 0.0
                print(f"\r  {n}/{todo}  {rate:.1f}/s  eta {eta / 60:.1f} min   ", end="", flush=True)

            try:
                n = rag_engine.embed_pending(conn, kind, emb=emb, batch=a.batch, limit=a.limit, progress=prog)
            except rag_engine.EmbedError as e:
                print(f"\n  stopped: {e} (progress is saved; rerun to resume)", file=sys.stderr)
                return 2
            except KeyboardInterrupt:
                print("\n  interrupted (progress is saved; rerun to resume)")
                return 130
            print(f"\n  done: {n} chunks in {time.time() - t0:.0f}s")
        if a.prune:
            n = conn.execute("DELETE FROM chunk_embeddings WHERE model != ?", (emb.name,)).rowcount
            conn.commit()
            print(f"pruned {n} vectors from other models")
        print(rag_engine.semantic_status(conn, emb))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
