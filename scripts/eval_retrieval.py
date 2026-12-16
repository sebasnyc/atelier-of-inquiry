"""Retrieval eval: recall@5/10 and MRR (paper- and chunk-level), overall and per tag, for hash vs semantic search.

  python scripts/eval_retrieval.py --db papers_db.sqlite --out runs/before.json
  python scripts/eval_retrieval.py --compare runs/before.json runs/after.json

Page-level test set (data/eval/pages.jsonl: ~40 questions with known work + page, plus out-of-library negatives):
  python scripts/eval_retrieval.py --pages                         # work R@5, page hit@5/@10 (+-1 page), MRR, honesty
  python scripts/eval_retrieval.py --pages --out runs/pages-before.json
  python scripts/eval_retrieval.py --pages --pin-pages data/eval/pages.jsonl   # fill missing gold pages from top gold-work hit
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


# --- page-level set (r2-library) ---
PAGE_KEYS = ("work@5", "page@5", "page@10", "mrr", "honest_refusal", "false_refusal")


def gold_pages(conn, q: dict) -> set[int]:
    if q.get("pages"):
        return {int(p) for p in q["pages"]}
    ids = q.get("chunk_ids") or []
    if not ids:
        return set()
    ph = ",".join("?" * len(ids))
    return {r[0] for r in conn.execute(f"SELECT page_number FROM paper_chunks WHERE id IN ({ph})", ids)}


def score_page_rows(rows: list[dict]) -> dict:
    pos = [r for r in rows if not r["negative"]]
    neg = [r for r in rows if r["negative"]]
    paged = [r for r in pos if r["has_pages"]]
    n, npg = len(pos) or 1, len(paged) or 1
    return {
        "n": len(rows), "positives": len(pos), "negatives": len(neg), "with_pages": len(paged),
        "work@5": round(sum(1 <= r["rank"] <= 5 for r in pos) / n, 3),
        "page@5": round(sum(1 <= r["page_rank"] <= 5 for r in paged) / npg, 3),
        "page@10": round(sum(1 <= r["page_rank"] <= 10 for r in paged) / npg, 3),
        "mrr": round(sum(1.0 / r["rank"] for r in pos if r["rank"]) / n, 3),
        "honest_refusal": round(sum(not r["in_library"] for r in neg) / (len(neg) or 1), 3),
        "false_refusal": round(sum(not r["in_library"] for r in pos) / n, 3),
    }


def run_pages(conn, qs: list[dict], k: int, mode: str = "auto") -> dict:
    import atelier_honest

    rows = []
    t0 = time.time()
    for q in qs:
        res = atelier_honest.search(conn, q["question"], top_k=k,
                                    search_fn=lambda c, qq, top_k, domain="": rag_engine.hybrid_search(c, qq, top_k=top_k, mode=mode))
        hits = res["hits"]
        gold = set(q.get("paper_ids") or [])
        pages = gold_pages(conn, q)
        rank = next((i for i, h in enumerate(hits, 1) if h["paper_id"] in gold), 0)
        prank = next((i for i, h in enumerate(hits, 1) if h["paper_id"] in gold and any(abs(h["page_number"] - p) <= 1 for p in pages)), 0)
        rows.append({"id": q["id"], "negative": bool(q.get("negative")), "rank": rank, "page_rank": prank, "has_pages": bool(pages),
                     "in_library": res["in_library"], "best": res["best"], "tags": tags(q),
                     "top": [(h["paper_id"], h["page_number"]) for h in hits[:3]]})
    return {"mode": f"pages/{mode}", **score_page_rows(rows), "ms_per_query": round((time.time() - t0) * 1000 / (len(qs) or 1), 1),
            "misses": [r["id"] for r in rows if not r["negative"] and not r["rank"]],
            "wrong_refusals": [r["id"] for r in rows if not r["negative"] and not r["in_library"]],
            "missed_refusals": [r["id"] for r in rows if r["negative"] and r["in_library"]], "rows": rows}


def pin_pages(conn, qs: list[dict], out: Path, k: int) -> int:
    """Fill gold pages from the best-ranked chunk in the gold work (review the file afterwards)."""
    n = 0
    for q in qs:
        if q.get("negative") or q.get("pages"):
            continue
        pages = gold_pages(conn, q)
        if not pages:
            hits = rag_engine.hybrid_search(conn, q["question"], top_k=max(k, 30))
            h = next((h for h in hits if h["paper_id"] in set(q.get("paper_ids") or [])), None)
            if h:
                pages = {h["page_number"]}
        if pages:
            q["pages"] = sorted(pages)
            q["pages_pinned"] = True
            n += 1
    out.write_text("".join(json.dumps(q, ensure_ascii=False) + "\n" for q in qs), encoding="utf-8")
    return n


def show_pages(res: dict) -> None:
    print(f"{res['questions']} questions (page set)")
    for r in res["results"]:
        print(f"{r['mode']:16} " + " ".join(f"{k}={r[k]}" for k in PAGE_KEYS) + f"  {r['ms_per_query']} ms/q")
        for k in ("misses", "wrong_refusals", "missed_refusals"):
            if r[k]:
                print(f"{'':16} {k}: {' '.join(r[k])}")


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
    ap.add_argument("--pages", action="store_true", help="use the page-level set (data/eval/pages.jsonl) with honesty scoring")
    ap.add_argument("--pin-pages", default="", metavar="OUT.jsonl", help="with --pages: write the set with missing gold pages filled")
    a = ap.parse_args()
    if a.compare:
        return compare(*a.compare)
    if a.pages:
        qfile = Path(a.questions) if a.questions != str(ROOT / "data" / "eval" / "questions.jsonl") else ROOT / "data" / "eval" / "pages.jsonl"
        qs = load(qfile)
        path = Path(a.db) if a.db else db.DB_PATH
        with db.get_connection(path) as conn:
            if a.pin_pages:
                print(f"pinned pages for {pin_pages(conn, qs, Path(a.pin_pages), a.k)} questions -> {a.pin_pages}")
                return 0
            have = {r[0] for r in conn.execute("SELECT DISTINCT paper_id FROM paper_chunks").fetchall()}
            qs = [q for q in qs if q.get("negative") or set(q.get("paper_ids") or []) & have]
            res = {"questions": len(qs), "db": str(path), "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                   "results": [run_pages(conn, qs, a.k, m.strip()) for m in (a.modes if a.modes != "hash,semantic" else "auto").split(",") if m.strip()]}
        if a.out:
            Path(a.out).parent.mkdir(parents=True, exist_ok=True)
            Path(a.out).write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
        print(json.dumps(res, indent=2, default=str)) if a.json else show_pages(res)
        return 0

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
