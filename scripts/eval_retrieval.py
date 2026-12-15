"""Retrieval eval: recall@5/10 and MRR (paper- and chunk-level), overall and per tag, for hash vs semantic search.

  python scripts/eval_retrieval.py --db papers_db.sqlite --out runs/before.json
  python scripts/eval_retrieval.py --compare runs/before.json runs/after.json
"""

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

KEYS = ("recall@5", "recall@10", "mrr", "chunk_recall@10")


def load(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def tags(q: dict) -> list[str]:
    t = q.get("tag") or q.get("tags") or []
    t = [x.strip() for x in t.split(",")] if isinstance(t, str) else list(t)
    return [x for x in t if x] or ["untagged"]


def agg(rows: list[dict]) -> dict:
    n = len(rows) or 1
    return {
        "n": len(rows),
        "recall@5": round(sum(1 <= r["rank"] <= 5 for r in rows) / n, 3),
        "recall@10": round(sum(1 <= r["rank"] <= 10 for r in rows) / n, 3),
        "mrr": round(sum(1.0 / r["rank"] for r in rows if r["rank"]) / n, 3),
        "chunk_recall@10": round(sum(r["chunk"] for r in rows) / n, 3),
    }


def run(conn, qs: list[dict], mode: str, k: int) -> dict:
    rows = []
    t0 = time.time()
    for q in qs:
        hits = rag_engine.hybrid_search(conn, q["question"], top_k=k, mode=mode)
        gold_p = set(q["paper_ids"])
        gold_c = set(q.get("chunk_ids") or [])
        rank = next((i for i, h in enumerate(hits, 1) if h["paper_id"] in gold_p), 0)
        rows.append({"id": q["id"], "rank": rank, "chunk": any(h["chunk_id"] in gold_c for h in hits[:10]), "tags": tags(q)})
    by: dict[str, list[dict]] = {}
    for r in rows:
        for t in r["tags"]:
            by.setdefault(t, []).append(r)
    return {
        "mode": mode,
        **{k_: v for k_, v in agg(rows).items() if k_ != "n"},
        "ms_per_query": round((time.time() - t0) * 1000 / (len(qs) or 1), 1),
        "misses": [r["id"] for r in rows if not r["rank"]],
        "tags": {t: agg(v) for t, v in sorted(by.items(), key=lambda kv: (-len(kv[1]), kv[0]))},
        "ranks": {r["id"]: r["rank"] for r in rows},
    }


def show(res: dict) -> None:
    st = res.get("embedder") or {}
    print(f"{res['questions']} questions · embedder {st.get('backend')} {st.get('model')} · coverage {st.get('paper', {}).get('coverage')}")
    print(f"{'mode':28} {'R@5':>6} {'R@10':>6} {'MRR':>6} {'cR@10':>6} {'ms/q':>7}")
    for r in res["results"]:
        if "skipped" in r:
            print(f"{r['mode']:28} skipped: {r['skipped']}")
            continue
        print(f"{r['mode']:28} {r['recall@5']:>6} {r['recall@10']:>6} {r['mrr']:>6} {r['chunk_recall@10']:>6} {r['ms_per_query']:>7}")
        if r["misses"]:
            print(f"{'':28} misses: {' '.join(r['misses'])}")
    for r in res["results"]:
        if "skipped" in r:
            continue
        print(f"\n{r['mode']} by tag\n{'tag':16} {'n':>4} {'R@5':>6} {'R@10':>6} {'MRR':>6}")
        for t, m in r["tags"].items():
            print(f"{t:16} {m['n']:>4} {m['recall@5']:>6} {m['recall@10']:>6} {m['mrr']:>6}")


def compare(a_path: str, b_path: str) -> int:
    a, b = (json.loads(Path(p).read_text(encoding="utf-8")) for p in (a_path, b_path))
    ra = {r["mode"]: r for r in a["results"] if "skipped" not in r}
    rb = {r["mode"]: r for r in b["results"] if "skipped" not in r}
    common = [m for m in ra if m in rb]
    if not common:
        print("no modes in common")
        return 1
    print(f"A = {a_path} ({a['questions']} q)\nB = {b_path} ({b['questions']} q)")
    for m in common:
        x, y = ra[m], rb[m]
        print(f"\n[{m}]  {'':10} {'A':>7} {'B':>7} {'delta':>7}")
        for k in KEYS + ("ms_per_query",):
            print(f"  {k:18} {x[k]:>7} {y[k]:>7} {y[k] - x[k]:>+7.3f}")
        print(f"  {'tag':14} {'n':>4} {'R@10 A':>7} {'R@10 B':>7} {'MRR A':>7} {'MRR B':>7} {'dMRR':>7}")
        for t in sorted(set(x["tags"]) | set(y["tags"]), key=lambda t: -(y["tags"].get(t) or x["tags"][t])["n"]):
            p, q = x["tags"].get(t), y["tags"].get(t)
            if p and q:
                print(f"  {t:14} {q['n']:>4} {p['recall@10']:>7} {q['recall@10']:>7} {p['mrr']:>7} {q['mrr']:>7} {q['mrr'] - p['mrr']:>+7.3f}")
        ka, kb = x.get("ranks") or {}, y.get("ranks") or {}
        won = [i for i in kb if kb[i] and not ka.get(i)]
        lost = [i for i in kb if not kb[i] and ka.get(i)]
        if won:
            print(f"  now found:  {' '.join(won)}")
        if lost:
            print(f"  now missed: {' '.join(lost)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--questions", default=str(ROOT / "data" / "eval" / "questions.jsonl"))
    ap.add_argument("--db", default="")
    ap.add_argument("--k", type=int, default=10)
    ap.add_argument("--modes", default="hash,semantic", help="comma list of hash, semantic, auto")
    ap.add_argument("--rerank", default="", help="cross-encoder model to also test with reranking")
    ap.add_argument("--tag", default="", help="only questions with this tag")
    ap.add_argument("--out", default="", help="write results json here")
    ap.add_argument("--compare", nargs=2, metavar=("A.json", "B.json"))
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    if a.compare:
        return compare(*a.compare)

    qs = load(Path(a.questions))
    if a.tag:
        qs = [q for q in qs if a.tag in tags(q)]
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
    res = {"questions": len(qs), "db": str(path), "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "embedder": st, "results": out}
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    if a.json:
        print(json.dumps(res, indent=2, default=str))
        return 0
    show(res)
    if a.out:
        print(f"\nwrote {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
