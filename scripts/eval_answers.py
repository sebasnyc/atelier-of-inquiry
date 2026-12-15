"""Answer-level eval: run eval questions through Atelier's RAG chat path and score speed and citations.

  python scripts/eval_answers.py --n 40 --model qwen2.5:7b --out runs/q25.json
  python scripts/eval_answers.py --n 40 --model qwen3.5:9b --out runs/q35.json
  python scripts/eval_answers.py --compare runs/q25.json runs/q35.json

Uses the same retrieval, context building and persona as the companion chat (atelier_companion._chat), with the
brain from your settings. --model/--url point a temporary copy of the settings at another Ollama model; your
settings file is never written. Agent tools are off unless --agent. The database is opened read-only.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sqlite3
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import db  # noqa: E402

CITE_RE = re.compile(r"Paper\s*#\s*(\d+)(?:\s*,\s*p(?:age|p)?\.?\s*(\d+))?", re.I)
BRACKET_RE = re.compile(r"\[([^\[\]]*Paper\s*#[^\[\]]*)\]", re.I)


def load(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def tags(q: dict) -> list[str]:
    t = q.get("tag") or q.get("tags") or []
    t = [x.strip() for x in t.split(",")] if isinstance(t, str) else list(t)
    return [x for x in t if x] or ["untagged"]


def cites(text: str) -> list[tuple[int, int | None]]:
    out = []
    for b in BRACKET_RE.findall(text or ""):
        for pid, pg in CITE_RE.findall(b):
            out.append((int(pid), int(pg) if pg else None))
    return out


def setup_brain(model: str, url: str, agent: bool):
    import atelier_brain as brain

    s = brain._read_json(brain.SETTINGS_PATH)
    if model or url:
        s["brain_provider"] = "local"
        if model:
            s["local_model"] = model
        if url:
            u = url.rstrip("/")
            s["local_base_url"] = u if u.endswith("/v1") else u + "/v1"
    s["agent_tools"] = bool(agent)
    tmp = Path(tempfile.mkdtemp(prefix="atelier-eval-")) / "companion_settings.json"
    tmp.write_text(json.dumps(s), encoding="utf-8")
    brain.SETTINGS_PATH = tmp
    brain._STATUS_CACHE.update(at=0.0, key=None, val=None)
    return brain


def ask(ac, conn, q: dict, have: set[tuple[int, int]]) -> dict:
    t0 = time.perf_counter()
    first = None
    toks: list[str] = []
    ctx: list[dict] = []
    mode = ""
    err = ""
    src = None
    try:
        for kind, val in ac._chat(conn, q["question"], []):
            if kind == "sources":
                src = time.perf_counter()
                ctx = val.get("papers") or []
            elif kind == "token":
                if first is None and str(val).strip():
                    first = time.perf_counter()
                toks.append(str(val))
            elif kind == "mode":
                mode = str(val)
    except Exception as exc:
        err = f"{type(exc).__name__}: {exc}"[:300]
    end = time.perf_counter()
    ans = "".join(toks).strip()
    gold = set(q["paper_ids"])
    cs = cites(ans)
    shown = {(int(p["paper_id"]), int(p["page_number"])) for p in ctx}
    shown_p = {p for p, _ in shown}
    ok_ctx = [c for c in cs if (c[0], c[1]) in shown or (c[1] is None and c[0] in shown_p)]
    ok_lib = [c for c in cs if (c[0], c[1]) in have or (c[1] is None and any(p == c[0] for p, _ in have))]
    gen = (end - first) if first else 0.0
    return {
        "id": q["id"], "tags": tags(q), "mode": mode, "error": err or ("" if not mode.startswith("offline") else "brain offline"),
        "latency_s": round(end - t0, 3), "retrieval_s": round(src - t0, 3) if src else None,
        "ttft_s": round(first - (src or t0), 3) if first else None,
        "chunks": len(toks), "tok_per_s": round(len(toks) / gen, 1) if gen > 0 and len(toks) > 1 else None,
        "gold_in_context": bool(shown_p & gold), "cites": len(cs), "cited_gold": any(c[0] in gold for c in cs),
        "valid_ctx": len(ok_ctx), "valid_lib": len(ok_lib), "words": len(ans.split()), "chars": len(ans),
        "answer": ans,
    }


def summary(rows: list[dict]) -> dict:
    ok = [r for r in rows if not r["error"]]
    n = len(ok) or 1
    lat = [r["latency_s"] for r in ok]
    tt = [r["ttft_s"] for r in ok if r["ttft_s"] is not None]
    rt = [r["retrieval_s"] for r in ok if r.get("retrieval_s") is not None]
    tps = [r["tok_per_s"] for r in ok if r["tok_per_s"]]
    nc = sum(r["cites"] for r in ok)

    def q90(xs):
        return round(sorted(xs)[max(0, int(round(0.9 * len(xs))) - 1)], 2) if xs else None

    return {
        "n": len(rows), "errors": len(rows) - len(ok),
        "latency_mean": round(statistics.mean(lat), 2) if lat else None, "latency_p50": round(statistics.median(lat), 2) if lat else None,
        "latency_p90": q90(lat), "retrieval_mean": round(statistics.mean(rt), 2) if rt else None, "ttft_mean": round(statistics.mean(tt), 2) if tt else None,
        "tok_per_s": round(statistics.mean(tps), 1) if tps else None,
        "gold_in_context": round(sum(r["gold_in_context"] for r in ok) / n, 3),
        "cited_any": round(sum(r["cites"] > 0 for r in ok) / n, 3),
        "cited_gold": round(sum(r["cited_gold"] for r in ok) / n, 3),
        "cited_gold_when_in_ctx": round(sum(r["cited_gold"] for r in ok if r["gold_in_context"]) / (sum(r["gold_in_context"] for r in ok) or 1), 3),
        "cite_valid_ctx": round(sum(r["valid_ctx"] for r in ok) / nc, 3) if nc else None,
        "cite_valid_lib": round(sum(r["valid_lib"] for r in ok) / nc, 3) if nc else None,
        "cites_per_answer": round(nc / n, 2), "words_mean": round(statistics.mean([r["words"] for r in ok]), 1) if ok else None,
    }


COLS = [("n", "n"), ("errors", "err"), ("latency_p50", "lat50"), ("latency_p90", "lat90"), ("retrieval_mean", "retr"), ("ttft_mean", "ttft"), ("tok_per_s", "tok/s"),
        ("gold_in_context", "ctxGold"), ("cited_gold", "citeGold"), ("cited_any", "citeAny"), ("cite_valid_ctx", "validCtx"),
        ("cite_valid_lib", "validLib"), ("words_mean", "words")]


def table(named: list[tuple[str, dict]]) -> None:
    w = max(12, *(len(n) for n, _ in named))
    print(f"{'model':{w}} " + " ".join(f"{h:>8}" for _, h in COLS))
    for name, s in named:
        print(f"{name:{w}} " + " ".join(f"{'-' if s.get(k) is None else s[k]:>8}" for k, _ in COLS))


def compare(paths: list[str]) -> int:
    runs = [json.loads(Path(p).read_text(encoding="utf-8")) for p in paths]
    ids = set.intersection(*(set(x["id"] for x in r["rows"]) for r in runs))
    print(f"{len(ids)} questions in common")
    table([(r.get("label") or Path(p).stem, summary([x for x in r["rows"] if x["id"] in ids])) for p, r in zip(paths, runs)])
    by = [{x["id"]: x for x in r["rows"]} for r in runs]
    alltags = sorted({t for r in runs for x in r["rows"] for t in x["tags"]})
    print(f"\ncited_gold by tag\n{'tag':14} " + " ".join(f"{(r.get('label') or '')[:10]:>10}" for r in runs))
    for t in alltags:
        vals = []
        for b in by:
            xs = [b[i] for i in ids if t in b[i]["tags"] and not b[i]["error"]]
            vals.append(f"{sum(x['cited_gold'] for x in xs) / len(xs):.2f}" if xs else "-")
        print(f"{t:14} " + " ".join(f"{v:>10}" for v in vals))
    return 0


def main() -> int:
    for f in (sys.stdout, sys.stderr):
        try:
            f.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--questions", default=str(ROOT / "data" / "eval" / "questions.jsonl"))
    ap.add_argument("--db", default="")
    ap.add_argument("--n", type=int, default=0, help="random sample of N questions (0 = all)")
    ap.add_argument("--seed", type=int, default=13)
    ap.add_argument("--tag", default="", help="only questions with this tag")
    ap.add_argument("--model", default="", help="Ollama model to use instead of the configured brain, e.g. qwen3.5:9b")
    ap.add_argument("--url", default="", help="Ollama base URL for --model (default: settings local_base_url)")
    ap.add_argument("--agent", action="store_true", help="allow agent tool rounds (default off)")
    ap.add_argument("--no-warmup", action="store_true")
    ap.add_argument("--label", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--compare", nargs="+", metavar="RUN.json")
    ap.add_argument("--show", type=int, default=0, help="print the first N answers")
    a = ap.parse_args()
    if a.compare:
        if len(a.compare) < 2:
            ap.error("--compare needs two or more result files")
        return compare(a.compare)

    qs = load(Path(a.questions))
    if a.tag:
        qs = [q for q in qs if a.tag in tags(q)]
    if a.n and a.n < len(qs):
        qs = sorted(random.Random(a.seed).sample(qs, a.n), key=lambda q: q["id"])

    brain = setup_brain(a.model, a.url, a.agent)
    import atelier_companion as ac

    ac.weather = lambda *_a, **_k: {"ok": False}
    ac.today_plan = lambda *_a, **_k: []
    st = brain.brain_status()
    if not st.get("online"):
        print(f"brain offline: {st.get('detail')}", file=sys.stderr)
        return 2
    label = a.label or st.get("model") or st.get("label")
    path = Path(a.db) if a.db else db.DB_PATH
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, factory=db.Conn, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    rows = []
    with conn:
        have = {(r[0], r[1]) for r in conn.execute("SELECT DISTINCT paper_id, page_number FROM paper_chunks")}
        have_p = {p for p, _ in have}
        qs = [q for q in qs if set(q["paper_ids"]) & have_p]
        print(f"{len(qs)} questions · {st.get('label')} · tools {'on' if a.agent else 'off'}", file=sys.stderr)
        if qs and not a.no_warmup:
            ask(ac, conn, qs[0], have)
        for i, q in enumerate(qs, 1):
            r = ask(ac, conn, q, have)
            rows.append(r)
            print(f"  {i:>3}/{len(qs)} {q['id']:>5} {r['latency_s']:>6.2f}s cites {r['cites']} gold {'Y' if r['cited_gold'] else '-'}"
                  + (f"  ERROR {r['error']}" if r["error"] else ""), file=sys.stderr)
    s = summary(rows)
    res = {"label": label, "model": st.get("model"), "provider": st.get("provider"), "db": str(path), "questions": a.questions,
           "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "seed": a.seed, "summary": s, "rows": rows}
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    table([(label, s)])
    for r in rows[: a.show]:
        print(f"\n[{r['id']}] {r['answer'][:600]}")
    if a.out:
        print(f"\nwrote {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
