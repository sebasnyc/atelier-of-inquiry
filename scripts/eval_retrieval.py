"""Retrieval eval: recall@5/10 and MRR (paper- and chunk-level) for hash vs semantic search."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import db  # noqa: E402
import rag_engine  # noqa: E402


def load(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def run(conn, qs: list[dict], mode: str, k: int) -> dict:
    r5 = r10 = mrr = c10 = 0.0
    misses = []
    t0 = time.time()
    for q in qs:
        hits = rag_engine.hybrid_search(conn, q["question"], top_k=k, mode=mode)
        gold_p = set(q["paper_ids"])
        gold_c = set(q.get("chunk_ids") or [])
        rank = next((i for i, h in enumerate(hits, 1) if h["paper_id"] in gold_p), 0)
        r5 += 1 <= rank <= 5
        r10 += 1 <= rank <= 10
        mrr += 1.0 / rank if rank else 0.0
        c10 += any(h["chunk_id"] in gold_c for h in hits[:10])
        if not rank:
            misses.append(q["id"])
    n = len(qs) or 1
    return {
        "mode": mode,
        "recall@5": round(r5 / n, 3),
        "recall@10": round(r10 / n, 3),
        "mrr": round(mrr / n, 3),
        "chunk_recall@10": round(c10 / n, 3),
        "ms_per_query": round((time.time() - t0) * 1000 / n, 1),
        "misses": misses,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--questions", default=str(ROOT / "data" / "eval" / "questions.jsonl"))
    ap.add_argument("--db", default="")
    ap.add_argument("--k", type=int, default=10)
    ap.add_argument("--modes", default="hash,semantic", help="comma list of hash, semantic, auto")
    ap.add_argument("--rerank", default="", help="cross-encoder model to also test with reranking")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    qs = load(Path(a.questions))
    path = Path(a.db) if a.db else db.DB_PATH
    out = []
    with db.get_connection(path) as conn:
        st = rag_engine.semantic_status(conn)
        have = {r[0] for r in conn.execute("SELECT DISTINCT paper_id FROM paper_chunks").fetchall()}
        qs = [q for q in qs if set(q["paper_ids"]) & have]
        for mode in [m.strip() for m in a.modes.split(",") if m.strip()]:
            if mode == "semantic" and not st["online"]:
                out.append({"mode": mode, "skipped": f"embedder {st['model']} offline (start Ollama or set ATELIER_EMBED_PATH)"})
                continue
            if mode == "semantic" and not st.get("paper", {}).get("embedded"):
                out.append({"mode": mode, "skipped": f"no embeddings for {st['model']} (run scripts/embed_library.py)"})
                continue
            out.append(run(conn, qs, mode, a.k))
        if a.rerank:
            os.environ["ATELIER_RERANK_MODEL"] = a.rerank
            r = run(conn, qs, "auto", a.k)
            r["mode"] = f"auto+rerank({a.rerank})"
            out.append(r)
    if a.json:
        print(json.dumps({"questions": len(qs), "embedder": st, "results": out}, indent=2))
        return 0
    print(f"{len(qs)} questions · embedder {st['backend']} {st['model']} · coverage {st.get('paper', {}).get('coverage')}")
    print(f"{'mode':28} {'R@5':>6} {'R@10':>6} {'MRR':>6} {'cR@10':>6} {'ms/q':>7}")
    for r in out:
        if "skipped" in r:
            print(f"{r['mode']:28} skipped: {r['skipped']}")
            continue
        print(f"{r['mode']:28} {r['recall@5']:>6} {r['recall@10']:>6} {r['mrr']:>6} {r['chunk_recall@10']:>6} {r['ms_per_query']:>7}")
        if r["misses"]:
            print(f"{'':28} misses: {' '.join(r['misses'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
