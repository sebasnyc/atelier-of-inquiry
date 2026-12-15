"""Export Atelier's library as training data: embed-pairs (retriever) or sft (grounded chat)."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import random
import re
import sqlite3
import sys
import time
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "training" / "data"

SYSTEM = (
    "You are Atelier, Sebastian's research archivist. Answer only from the retrieved passages, "
    "cite every claim as {cite}, and if the passages don't contain the answer, say so plainly instead of guessing."
)
CITE = {"title": "(Title, p. N)", "id": "[Paper #ID, p. N]"}

PERMISSIVE = {"cc0", "cc-by", "cc-by-sa", "public-domain", "mit", "apache-2.0", "bsd"}
PERSONAL_WARN = (
    "PERSONAL USE ONLY: this dataset includes arXiv-default, NC/ND and unknown-license text. "
    "Keep it and any model trained on it private. Do not publish, share or upload the data or the weights."
)

NEG_REPLIES = [
    "The passages I pulled don't answer that. They cover {topics}, but nothing on this question, so I won't guess. Want me to look wider or index more on it?",
    "I don't have that in the retrieved passages. What came back was about {topics}. I'd rather say so than make something up.",
    "Nothing in these passages answers it. The closest material is on {topics}, which is a different question.",
]

# ---------- text ----------

LIG = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "­": "", "‐": "-"})
SPACED = re.compile(r"\b(?:[A-Za-z0-9] ){3,}[A-Za-z0-9]\b")
REFISH = re.compile(r"\(\d{4}[a-z]?\)|\[\d{1,3}\]|et al\.|doi[:.]|arXiv:\d|https?://|@\w+\.\w+|©|all rights reserved", re.I)
STAMP = re.compile(r"arXiv:\d{4}\.\d{4,5}v?\d*\s*\[[^\]]+\]\s*\d{1,2}\s\w{3}\s\d{4}")


def clean(t: str) -> str:
    t = (t or "").translate(LIG)
    t = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", t)
    t = STAMP.sub(" ", t)
    t = re.sub(r"(\w)- (\w)", r"\1\2", t)
    t = SPACED.sub(lambda m: m.group(0).replace(" ", ""), t)
    return " ".join(t.split())


def junk(t: str, min_chars: int) -> str:
    if len(t) < min_chars:
        return "tiny"
    w = t.split()
    if len(w) < 40:
        return "tiny"
    if sum(len(x) == 1 for x in w) / len(w) > 0.25:
        return "spaced"
    if sum(c.isalpha() for c in t) / len(t) < 0.55:
        return "symbols"
    if len(REFISH.findall(t)) / len(w) * 100 > 5:
        return "refs"
    if re.match(r"\s*(references|bibliography|acknowledg)", t, re.I):
        return "refs"
    return ""


def norm_key(t: str) -> str:
    return hashlib.sha1(re.sub(r"[^a-z0-9]", "", t.lower())[:500].encode()).hexdigest()


# ---------- license ----------

def lic_class(label: str) -> str:
    s = re.sub(r"[^a-z0-9]", "", (label or "").lower())
    if not s or s == "unknown":
        return "unknown"
    if "noai" in s or "notraining" in s:
        return "no-ai"
    if s.startswith("cc0"):
        return "cc0"
    if "publicdomain" in s or s == "pd":
        return "public-domain"
    if s.startswith("ccby") or s.startswith("creativecommons"):
        nc, nd, sa = "nc" in s[4:], "nd" in s[4:], "sa" in s[4:]
        return "cc-by" + ("-nc" if nc else "") + ("-nd" if nd else "") + ("-sa" if sa else "")
    if "arxiv" in s:
        return "arxiv-nonexclusive"
    if s.startswith("mit"):
        return "mit"
    if s.startswith("apache"):
        return "apache-2.0"
    if s.startswith("bsd"):
        return "bsd"
    return "other:" + s[:24]


def is_openstax(p: dict) -> bool:
    keys = ("title", "venue_or_comment", "abs_url", "pdf_url", "abstract", "authors_display", "license_url", "notes")
    hay = " ".join(str(p.get(k) or "") for k in keys)
    return "openstax" in hay.lower()


def no_ai_flag(p: dict) -> bool:
    hay = " ".join(str(p.get(k) or "") for k in ("license", "license_url", "venue_or_comment", "notes")).lower()
    lic = re.sub(r"[^a-z]", "", str(p.get("license") or "").lower())
    if "no-ai-training" in hay or "noai" in lic:
        return True
    for k in ("no_ai_training", "noai", "ai_training_forbidden"):
        if p.get(k) in (1, "1", True, "true", "yes"):
            return True
    if "allow_ai_training" in p and p["allow_ai_training"] in (0, "0", False, "false", "no"):
        return True
    return False


def license_gate(p: dict, mode: str) -> tuple[bool, str, str]:
    c = lic_class(p.get("license") or "")
    if is_openstax(p):
        return False, c, "openstax"
    if c == "no-ai" or no_ai_flag(p):
        return False, c, "no-ai-training"
    if mode == "permissive" and c not in PERMISSIVE:
        return False, c, "not-permissive"
    return True, c, ""


# ---------- llm ----------

class LLM:
    def __init__(self, a):
        self.fake = a.fake_llm
        self.model = a.model
        self.key = a.api_key
        self.url = a.llm_url.rstrip("/")
        self.oai = bool(self.key) or self.url.endswith("/v1") or a.openai
        self.calls = 0

    def chat(self, msgs: list[dict], temp: float = 0.4) -> str:
        self.calls += 1
        if self.fake:
            return fake_reply(msgs)
        if self.oai:
            url, body = self.url + "/chat/completions", {"model": self.model, "messages": msgs, "temperature": temp}
        else:
            url = self.url + "/api/chat"
            body = {"model": self.model, "messages": msgs, "stream": False, "format": "json", "options": {"temperature": temp}}
        h = {"Content-Type": "application/json"}
        if self.key:
            h["Authorization"] = "Bearer " + self.key
        err = None
        for i in range(3):
            try:
                req = urllib.request.Request(url, json.dumps(body).encode(), h)
                with urllib.request.urlopen(req, timeout=180) as r:
                    d = json.loads(r.read())
                return d["choices"][0]["message"]["content"] if self.oai else d["message"]["content"]
            except Exception as e:
                err = e
                time.sleep(2 * (i + 1))
        raise RuntimeError(f"LLM call failed ({url}): {err}")


def fake_reply(msgs: list[dict]) -> str:
    u = msgs[-1]["content"]
    h = int(hashlib.md5(u.encode()).hexdigest(), 16)
    words = [w for w in re.findall(r"[A-Za-z]{5,}", u.split("PASSAGE:")[-1])][:40] or ["plasma"]
    w1, w2 = words[h % len(words)], words[(h // 7) % len(words)]
    if '"queries"' in u:
        return json.dumps({"queries": [f"what does the {w1} result say about {w2}", f"how is {w2} related to {w1}"]})
    m = re.search(r"cite it exactly as (.+?)\.\n", u)
    cite = m.group(1) if m else "(source)"
    return json.dumps({"question": f"How does {w1} affect {w2}?", "answer": f"The passage says {w1} shapes {w2} {cite}."})


def parse_json(s: str) -> dict:
    s = s.strip()
    s = re.sub(r"^```(?:json)?|```$", "", s, flags=re.M).strip()
    try:
        return json.loads(s)
    except Exception:
        m = re.search(r"\{.*\}", s, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                pass
    return {}


# ---------- db ----------

def cols(conn, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def has_table(conn, t: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone())


def load_papers(conn, domains: list[str]) -> dict[int, dict]:
    pc = cols(conn, "papers")
    want = [c for c in ("id", "title", "domain", "subtopic", "abstract", "venue_or_comment", "abs_url", "pdf_url", "authors_display",
                        "notes", "license", "license_url", "no_ai_training", "noai", "ai_training_forbidden", "allow_ai_training") if c in pc]
    rows = conn.execute(f"SELECT {', '.join(want)} FROM papers").fetchall()
    out = {}
    for r in rows:
        p = dict(zip(want, r))
        if domains and not any(d.lower() in f"{p.get('domain','')} {p.get('subtopic','')}".lower() for d in domains):
            continue
        out[p["id"]] = p
    return out


def cite(p_title: str, pid, page, style: str) -> str:
    if pid is None:
        return f"(Note: {p_title})"
    return f"[Paper #{pid}, p. {page}]" if style == "id" else f"({p_title}, p. {page})"


# ---------- io ----------

def read_jsonl(p: Path) -> list[dict]:
    if not p.is_file():
        return []
    out = []
    for ln in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(ln))
        except Exception:
            pass
    return out


def is_eval(key: str, frac: float) -> bool:
    return int(hashlib.md5(key.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF < frac


# ---------- main ----------

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mode", required=True, choices=["embed-pairs", "sft"])
    ap.add_argument("--db", default=str(ROOT / "papers_db.sqlite"))
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--licenses", default="permissive", choices=["permissive", "personal"])
    ap.add_argument("--limit", type=int, default=0, help="max source chunks to process this run (0 = all)")
    ap.add_argument("--per-paper", type=int, default=40, help="max chunks per paper")
    ap.add_argument("--domains", default="", help="comma list matched against domain/subtopic, e.g. Plasma")
    ap.add_argument("--min-chars", type=int, default=350)
    ap.add_argument("--eval-frac", type=float, default=0.05)
    ap.add_argument("--neg-frac", type=float, default=0.12, help="sft: share of 'not in context' examples")
    ap.add_argument("--ctx", type=int, default=3, help="sft: passages per prompt")
    ap.add_argument("--cite-style", default="id", choices=["title", "id"])
    ap.add_argument("--include-vault", action="store_true", help="also use your vault notes (private)")
    ap.add_argument("--include-chats", action="store_true", help="sft: also use good past Atelier chat exchanges (private)")
    ap.add_argument("--model", default=os.environ.get("ATELIER_TRAIN_LLM_MODEL", "qwen2.5:7b"))
    ap.add_argument("--llm-url", default=os.environ.get("ATELIER_TRAIN_LLM_URL", "http://127.0.0.1:11434"))
    ap.add_argument("--api-key", default=os.environ.get("ATELIER_TRAIN_LLM_KEY", ""))
    ap.add_argument("--openai", action="store_true", help="treat --llm-url as OpenAI-compatible")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--fresh", action="store_true", help="discard previous output instead of resuming")
    ap.add_argument("--fake-llm", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()

    dbp = Path(a.db)
    if not dbp.is_file():
        print(f"No database at {dbp}", file=sys.stderr)
        return 2
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = a.mode.replace("-", "_")
    ftr, fev, fman = out / f"{stem}.train.jsonl", out / f"{stem}.eval.jsonl", out / f"{stem}.manifest.json"
    if a.fresh:
        for f in (ftr, fev, fman):
            f.unlink(missing_ok=True)
    prev = read_jsonl(ftr) + read_jsonl(fev)
    done = {(r.get("meta") or r).get("chunk_id") for r in prev}
    old_lic = {(r.get("meta") or r).get("license") for r in prev} - {None, "vault", "chat"}
    if prev and a.licenses == "permissive" and any(lic_class(x) not in PERMISSIVE for x in old_lic):
        print("Existing output contains non-permissive data; rerun with --fresh.", file=sys.stderr)
        return 2
    if a.licenses == "personal":
        print("\n!! " + PERSONAL_WARN + "\n")

    rnd = random.Random(a.seed)
    conn = sqlite3.connect(str(dbp))
    conn.row_factory = sqlite3.Row
    domains = [d.strip() for d in a.domains.split(",") if d.strip()]
    papers = load_papers(conn, domains)
    lic_note = "" if "license" in cols(conn, "papers") else " (no license column in DB: every paper counts as unknown)"

    kept, skipped, lic_ok, lic_bad = {}, Counter(), Counter(), Counter()
    for pid, p in papers.items():
        ok, c, why = license_gate(p, a.licenses)
        p["_lic"] = c
        if ok:
            kept[pid] = p
            lic_ok[c] += 1
        else:
            lic_bad[f"{c} ({why})"] += 1

    src = []
    n_ch = Counter()
    if kept:
        q = "SELECT id, paper_id, page_number, chunk_index, text FROM paper_chunks ORDER BY paper_id, chunk_index"
        for r in conn.execute(q):
            if r["paper_id"] not in kept:
                continue
            n_ch[r["paper_id"]] += 1
            src.append(dict(r))
    seen, items = set(), []
    for r in src:
        p = kept[r["paper_id"]]
        t = clean(r["text"])
        if n_ch[r["paper_id"]] == 1 and p.get("abstract") and clean(p["abstract"])[:200] in t:
            skipped["metadata-only"] += 1
            continue
        why = junk(t, a.min_chars)
        if why:
            skipped[why] += 1
            continue
        k = norm_key(t)
        if k in seen:
            skipped["duplicate"] += 1
            continue
        seen.add(k)
        items.append({"chunk_id": str(r["id"]), "paper_id": r["paper_id"], "page": r["page_number"], "title": p["title"],
                      "text": t, "license": p.get("license") or "unknown", "domain": p.get("domain", "")})

    if a.include_vault and has_table(conn, "vault_chunks"):
        for r in conn.execute("SELECT c.id, c.heading, c.text, d.title FROM vault_chunks c JOIN vault_docs d ON d.id=c.doc_id"):
            t = clean(r["text"])
            if junk(t, min(a.min_chars, 200)) or norm_key(t) in seen:
                continue
            seen.add(norm_key(t))
            items.append({"chunk_id": f"v{r['id']}", "paper_id": None, "page": None, "title": r["title"],
                          "text": t, "license": "vault", "domain": "vault"})

    per = Counter()
    rnd.shuffle(items)
    pool = []
    for it in items:
        if per[it["paper_id"]] >= a.per_paper and it["paper_id"] is not None:
            skipped["per-paper-cap"] += 1
            continue
        per[it["paper_id"]] += 1
        pool.append(it)
    todo = [it for it in pool if it["chunk_id"] not in done]
    if a.limit:
        todo = todo[: a.limit]

    print(f"papers {len(papers)} | license ok {sum(lic_ok.values())} | excluded {sum(lic_bad.values())}{lic_note}")
    print(f"usable chunks {len(pool)} | already done {len(pool) - len([i for i in pool if i['chunk_id'] not in done])} | this run {len(todo)}")
    if not pool and a.licenses == "permissive" and lic_bad:
        print("No permissive-licensed chunks. Tag licenses in the app, or use --licenses personal (private use only).")
    elif not todo and not (a.mode == "sft" and a.include_chats):
        print("Nothing to do.")

    llm = LLM(a)
    sysmsg = SYSTEM.format(cite=CITE[a.cite_style])
    by_paper: dict = {}
    for it in pool:
        by_paper.setdefault(it["paper_id"], []).append(it)
    qseen = {r.get("query", "").lower() for r in prev if r.get("query")}
    fails = 0
    t0 = time.time()

    with ftr.open("a", encoding="utf-8") as wt, fev.open("a", encoding="utf-8") as we:
        for n, it in enumerate(todo, 1):
            w = we if is_eval(it["chunk_id"], a.eval_frac) else wt
            c = cite(it["title"], it["paper_id"], it["page"], a.cite_style)
            try:
                if a.mode == "embed-pairs":
                    recs = make_pairs(llm, it, qseen)
                else:
                    recs = make_sft(llm, it, c, sysmsg, pool, by_paper, rnd, a)
            except RuntimeError as e:
                fails += 1
                print(f"  ! {e}", file=sys.stderr)
                if fails >= 5 and fails > n // 3:
                    print("Too many LLM failures; is Ollama running and the model pulled?", file=sys.stderr)
                    break
                continue
            for r in recs:
                w.write(json.dumps(r, ensure_ascii=False) + "\n")
            if n % 10 == 0:
                wt.flush(); we.flush()
                rate = n / max(time.time() - t0, 1e-6)
                print(f"  {n}/{len(todo)}  ({rate:.2f} chunks/s, ~{(len(todo) - n) / max(rate, 1e-6) / 60:.0f} min left)")

        if a.mode == "sft" and a.include_chats and has_table(conn, "jarvis_messages"):
            for r in chat_examples(conn, done):
                (we if is_eval(r["meta"]["chunk_id"], a.eval_frac) else wt).write(json.dumps(r, ensure_ascii=False) + "\n")

    allr = read_jsonl(ftr) + read_jsonl(fev)
    lic_rec = Counter((r.get("meta") or r).get("license", "unknown") for r in allr)
    kinds = Counter((r.get("meta") or {}).get("kind", "pair") for r in allr)
    private = a.licenses == "personal" or a.include_vault or a.include_chats
    man = {
        "mode": a.mode, "created": dt.datetime.now().isoformat(timespec="seconds"), "db": str(dbp.resolve()),
        "filter": {"licenses": a.licenses, "allowed": sorted(PERMISSIVE) if a.licenses == "permissive" else "all except no-AI-training / OpenStax",
                   "domains": domains, "openstax_excluded": True, "include_vault": a.include_vault, "include_chats": a.include_chats},
        "license_column_present": not lic_note,
        "papers": {"included_by_license": dict(lic_ok), "excluded": dict(lic_bad)},
        "chunks_skipped": dict(skipped),
        "records": {"train": len(read_jsonl(ftr)), "eval": len(read_jsonl(fev)), "by_license": dict(lic_rec), "by_kind": dict(kinds)},
        "llm": {"model": "fake" if a.fake_llm else a.model, "url": "" if a.fake_llm else a.llm_url, "calls_this_run": llm.calls, "failures": fails},
        "cite_style": a.cite_style, "system_prompt": sysmsg if a.mode == "sft" else "",
        "private_only": private,
        "warning": PERSONAL_WARN if a.licenses == "personal" else ("Contains your private notes/chats: keep it private." if private else ""),
    }
    fman.write_text(json.dumps(man, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nwrote {man['records']['train']} train / {man['records']['eval']} eval -> {out}")
    print(f"manifest: {fman}")
    if private:
        print("!! Private dataset: do not publish it or models trained on it.")
    return 0


def make_pairs(llm: LLM, it: dict, qseen: set) -> list[dict]:
    prompt = (
        "Write 1 or 2 distinct search queries a researcher would type into a library search box that THIS passage answers. "
        "Each 5-18 words, specific, self-contained, no 'this passage/paper'. "
        'Return JSON only: {"queries": ["...", "..."]}\n\n'
        f"TITLE: {it['title']}\nPASSAGE: {it['text']}"
    )
    d = parse_json(llm.chat([{"role": "user", "content": prompt}], 0.5))
    out = []
    for q in (d.get("queries") or [])[:2]:
        q = " ".join(str(q).split()).strip()
        if not (12 <= len(q) <= 220) or q.lower() in qseen:
            continue
        qseen.add(q.lower())
        out.append({"query": q, "positive": it["text"], "paper_id": it["paper_id"], "chunk_id": it["chunk_id"],
                    "title": it["title"], "license": it["license"]})
    return out


def overlap(a: str, b: str) -> float:
    wa = {w for w in re.findall(r"[a-z]{5,}", a.lower())}
    wb = {w for w in re.findall(r"[a-z]{5,}", b.lower())}
    return len(wa & wb) / max(len(wa), 1)


def block(it: dict) -> str:
    if it["paper_id"] is None:
        return f"[Note: {it['title']}]\n{it['text']}"
    head = f"[Paper #{it['paper_id']} | {it['title']} | p. {it['page']}]"
    return f"{head}\n{it['text']}"


def make_sft(llm: LLM, it: dict, c: str, sysmsg: str, pool: list, by_paper: dict, rnd: random.Random, a) -> list[dict]:
    prompt = (
        "From the passage below, write one question a student researcher might ask that the passage clearly answers, "
        "and a concise, accurate answer (2-5 sentences) using ONLY the passage. "
        f"Put the citation after the claims it supports and cite it exactly as {c}.\n"
        'Return JSON only: {"question": "...", "answer": "..."}\n\n'
        f"TITLE: {it['title']}\nPASSAGE: {it['text']}"
    )
    d = parse_json(llm.chat([{"role": "user", "content": prompt}], 0.3))
    qn, ans = " ".join(str(d.get("question", "")).split()), str(d.get("answer", "")).strip()
    if len(qn) < 10 or len(ans) < 20:
        return []
    if c not in ans:
        ans = ans.rstrip() + f" {c}"
    neg = rnd.random() < a.neg_frac
    others = [x for x in pool if x is not it and (x["paper_id"] is None or x["paper_id"] != it["paper_id"])]
    rnd.shuffle(others)
    dis = [x for x in others[:60] if overlap(ans, x["text"]) < 0.35][: a.ctx if neg else a.ctx - 1]
    if neg:
        if not dis:
            return []
        ctx = dis
        topics = ", ".join(dict.fromkeys(x["title"] for x in dis[:2]))
        ans = rnd.choice(NEG_REPLIES).format(topics=topics)
    else:
        ctx = dis + [it]
        rnd.shuffle(ctx)
    user = f"Question: {qn}\n\nRetrieved passages:\n\n" + "\n\n".join(block(x) for x in ctx)
    return [{"messages": [{"role": "system", "content": sysmsg}, {"role": "user", "content": user},
                          {"role": "assistant", "content": ans}],
             "meta": {"chunk_id": it["chunk_id"], "paper_id": it["paper_id"], "license": it["license"],
                      "kind": "negative" if neg else "grounded"}}]


BAD = re.compile(r"\b(error|traceback|couldn'?t reach|offline|not running|failed|exception|j\.?a\.?r\.?v\.?i\.?s)\b", re.I)
STYLISED = re.compile(r"\bA\s*\.\s*T\s*\.\s*E\s*\.\s*L\s*\.\s*I\s*\.\s*E\s*\.\s*R\b\.?(?!\s+[A-Z])")
CORRECTION = re.compile(r"^\s*(no[,. ]|wrong|that'?s not|incorrect|not what i)", re.I)


def chat_examples(conn, done: set) -> list[dict]:
    rows = conn.execute("SELECT id, session_id, role, content FROM jarvis_messages ORDER BY session_id, id").fetchall()
    out = []
    for i in range(len(rows) - 1):
        u, r = rows[i], rows[i + 1]
        if u["role"] != "user" or r["role"] != "assistant" or u["session_id"] != r["session_id"]:
            continue
        nxt = rows[i + 2] if i + 2 < len(rows) else None
        if nxt is not None and nxt["session_id"] == r["session_id"] and nxt["role"] == "user" and CORRECTION.match(nxt["content"]):
            continue
        uc, rc = u["content"].strip(), STYLISED.sub("Atelier", r["content"].strip())
        if len(uc) < 8 or not (40 <= len(rc) <= 4000) or BAD.search(rc):
            continue
        cid = f"j{r['id']}"
        if cid in done:
            continue
        out.append({"messages": [{"role": "system", "content": "You are Atelier, Sebastian's research archivist and chief of staff. Calm, precise, brief."},
                                 {"role": "user", "content": uc}, {"role": "assistant", "content": rc}],
                    "meta": {"chunk_id": cid, "paper_id": None, "license": "chat", "kind": "chat"}})
    return out


if __name__ == "__main__":
    sys.exit(main())
