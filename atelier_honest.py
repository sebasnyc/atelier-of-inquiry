"""Honest search: a relevance score people can read, "not in your library" below a floor, skipping junk pages
(contents, front matter, author lists, references, index), and answers pinned to work + page per claim."""

from __future__ import annotations

import math
import re
import sqlite3
from typing import Any, Callable

FLOOR = 0.34  # best hit under this -> "not in your library"
CANT = "The library can't answer this."

_STOP = frozenset("""a an and are as at be by can could did do does for from get got had has have how i if in into is it its
like me my of on or our over should so than that the their them then there these they this those to up use used using was we
what when where which while who whom why will with would you your about explain tell show give find help make makes made let
lets does mean means meaning define definition describe difference between vs versus some any all more most other just really
please want need know""".split())
_TOK = re.compile(r"[a-z0-9]+")
_SUFFIX = ("ations", "ation", "ings", "ing", "ies", "ied", "es", "ed", "ly", "s")


def _stem(t: str) -> str:
    for s in _SUFFIX:
        if len(t) > len(s) + 3 and t.endswith(s):
            return t[: -len(s)] + ("y" if s in ("ies", "ied") else "")
    return t


def terms(q: str) -> list[str]:
    return list(dict.fromkeys(_stem(t) for t in _TOK.findall((q or "").lower()) if len(t) > 2 and t not in _STOP))


def coverage(q: str, text: str, title: str = "") -> float:
    """Share of the question's content words found in the passage (stem match)."""
    qt = terms(q)
    if not qt:
        return 0.0
    have = {_stem(t) for t in _TOK.findall(f"{title} {text}".lower())}
    return sum(1 for t in qt if t in have or any(h.startswith(t) for h in have if len(t) >= 5)) / len(qt)


def _cosmap(c: float) -> float:
    return max(0.0, min(1.0, (float(c or 0) - 0.25) / 0.5))


def relevance(hit: dict[str, Any], q: str) -> float:
    """0-1 relevance for display and the not-in-library floor. Cross-encoder score if present, else words + vector."""
    cov = coverage(q, hit.get("text") or "", hit.get("title") or "")
    cos = _cosmap(hit.get("cosine_sim") or 0)
    rel = 0.65 * cov + 0.35 * cos
    if hit.get("rerank_score") is not None:
        ce = 1 / (1 + math.exp(-float(hit["rerank_score"])))
        rel = 0.6 * ce + 0.4 * rel
    if junk_reason(hit.get("text") or ""):
        rel *= 0.5
    return round(max(0.0, min(1.0, rel)), 3)


def annotate(hits: list[dict[str, Any]], q: str) -> list[dict[str, Any]]:
    for h in hits:
        h["relevance"] = relevance(h, q)
        h["match_pct"] = int(round(h["relevance"] * 100))
    return hits


# ---------------------------------------------------------------------------
# Junk pages: contents, front matter, author lists, references, index
# Only clear cases are junk. A page with real prose or worked equations is never junk, whatever its heading.
# ---------------------------------------------------------------------------
_JUNK_WORDS = (r"references|bibliography|works cited|literature cited|contents|table of contents|index|subject index|author index|"
               r"acknowledg(?:e)?ments?|about the authors?|copyright|list of (?:figures|tables|symbols)")
_JUNK_SECTION = re.compile(rf"^(?:(?:chapter|appendix)\s+)?(?:[\dA-Z]{{1,3}}(?:\.\d+)*\.?\s+)?({_JUNK_WORDS})\s*:?\s*$", re.I)
_DOTS = re.compile(r"(?:\.\s?){4,}\s*(?:\d{1,4}|[xivl]{1,6})\b", re.I)
# "1.2 Definition of Plasma 3 1.3 Concept of ..." : a numbered title, its page number, then the next entry (lines may be joined)
_TOC_ENTRY = re.compile(r"(?<![\w.])(?:(?:chapter|part|appendix)\s+)?(?:\d{1,2}(?:\.\d{1,2}){0,3}|[IVX]{1,5})\.?\s+[A-Z][A-Za-z,'’:()/\- ]{2,80}?"
                        r"\s(?:\d{1,4}|[xivl]{1,5})(?=\s+(?:(?:chapter|part|appendix)\s+)?(?:\d{1,2}(?:\.\d{1,2}){0,3}|[IVX]{1,5})\.?\s+[A-Z]|\s*$)",
                        re.M | re.I)
# "Bohm diffusion, 190, 199" : a term, comma, page numbers, then the next term (lines may be joined)
_INDEX_ENTRY = re.compile(r",\s*\d{1,4}(?:\s*[-–]\s*\d{1,4})?(?:\s*,\s*\d{1,4}(?:\s*[-–]\s*\d{1,4})?)*(?=\s+[A-Za-z]|\s*$)")
_REF = re.compile(r"\[\d{1,3}\]|\bet al\.|\b(?:19|20)\d{2}[a-z]?\)|doi[:.]\s?10\.|arXiv:\s?\d{4}\.\d{4,5}|\bvol\.\s?\d+|\bpp\.\s?\d+", re.I)
_REF_LINE = re.compile(r"^\s*(?:\[\d{1,3}\]|\d{1,3}\.\s+[A-Z]|[A-Z][A-Za-z'’-]+,\s+(?:[A-Z]\.\s?){1,3}[,&]|(?:[A-Z]\.\s?){1,3}[A-Z][a-z]+,)", re.M)
_FRONT = re.compile(r"\bISBN\b|all rights reserved|library of congress|printed in (?:the )?[A-Z]|cataloging-in-publication|"
                    r"(?:written )?permission (?:in writing )?(?:of|from) the publisher|©\s*(?:19|20)\d{2}|copyright\s*©?\s*(?:19|20)\d{2}", re.I)
_AFFIL = re.compile(r"\buniversity\b|\binstitute\b|\blaborator(?:y|ies)\b|\bdepartment\b|@[\w.-]+\.\w+|[†‡∗⋆*]", re.I)
_FUNC = frozenset("the of and is are a an in to that for by with we this which be as it its on can from at was were has have "
                  "then so if when where these thus since into than our one".split())


def _func_ratio(t: str) -> float:
    w = re.findall(r"[a-z]+", t.lower())
    return sum(x in _FUNC for x in w) / max(1, len(w))


def _prose(t: str) -> int:
    """Count real sentences: 8+ words, mostly lowercase, with a fair share of ordinary function words (not Title Case)."""
    n = 0
    for s in re.split(r"(?<=[.!?:;])\s+", t):
        w = re.findall(r"[A-Za-z]+", s)
        if len(w) >= 8 and sum(x.lower() in _FUNC for x in w) >= max(2, len(w) // 8) and sum(x.islower() for x in w) * 2 >= len(w):
            n += 1
    return n


def junk_reason(text: str, section: str = "") -> str:
    """Why a passage is not worth retrieving ('' if it's fine). Conservative: prose and worked equations always stay."""
    t = (text or "").strip()
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    prose = _prose(t)
    sec = (section or "").split("›")[-1].strip()
    head = lines[0] if lines else ""
    head = head.split("›")[-1].strip()
    for h in (sec, head):
        m = _JUNK_SECTION.match(h) if h else None
        if m and prose < 3:
            return "section:" + m.group(1).lower()[:30]
    if len(t) < 40 or prose >= 3 and _func_ratio(t) >= 0.12:
        return ""
    words = max(1, len(t.split()))
    func = _func_ratio(t)
    dots = len(_DOTS.findall(t))
    if (dots >= 4 and prose <= 2) or (len(_TOC_ENTRY.findall(t)) >= 5 and prose <= 1):
        return "contents"
    idx = len(_INDEX_ENTRY.findall(t))
    if idx >= 6 and idx * 8 >= words and func < 0.1 and prose == 0:
        return "index"
    n = max(1, len(lines))
    refl = len(_REF_LINE.findall(t))
    refs = len(_REF.findall(t))
    if (refl >= 4 and refl / n >= 0.5 and func < 0.15) or (refs >= 6 and refs / words > 0.06 and func < 0.08):
        return "references"
    if len(_FRONT.findall(t)) >= 2 and prose <= 2:
        return "front matter"
    aff = len(_AFFIL.findall(t))
    caps = len(re.findall(r"\b[A-Z][a-z]+\s(?:[A-Z]\.\s)?[A-Z][a-z]+\b", t))
    if aff >= 4 and caps >= 4 and prose <= 1 and words < 160:
        return "author list"
    return ""


def keep_chunks(chunks: list[Any]) -> list[Any]:
    """Index-time filter for atelier_extract Chunk objects. Keeps everything if nothing would be left."""
    kept = [c for c in chunks if not junk_reason(getattr(c, "text", ""), getattr(c, "section", ""))]
    return kept or chunks


# ---------------------------------------------------------------------------
# Search with a floor
# ---------------------------------------------------------------------------
def search(conn: sqlite3.Connection, q: str, *, top_k: int = 8, domain: str = "", pids: set[int] | None = None,
           search_fn: Callable[..., list[dict[str, Any]]] | None = None) -> dict[str, Any]:
    """Hybrid search, junk dropped, relevance attached; in_library False when the best hit is under the floor."""
    if search_fn is None:
        import rag_engine

        search_fn = rag_engine.hybrid_search
    pool = max(top_k * (6 if pids else 2), 24)
    try:
        hits = search_fn(conn, q, top_k=pool, domain=domain) if q.strip() else []
    except Exception:  # noqa: BLE001 - embeddings missing or brain down: keyword search still answers
        hits = _scoped_fts(conn, q, pids, pool)
    if pids is not None:
        hits = [h for h in hits if h["paper_id"] in pids]
        if len(hits) < top_k:
            hits += [h for h in _scoped_fts(conn, q, pids, top_k * 2) if h["chunk_id"] not in {x["chunk_id"] for x in hits}]
    hits = [h for h in hits if not junk_reason(h.get("text") or "")]
    annotate(hits, q)
    hits.sort(key=lambda h: -h["relevance"])
    hits = hits[:top_k]
    best = hits[0]["relevance"] if hits else 0.0
    ok = best >= FLOOR
    return {"query": q, "hits": hits, "in_library": ok, "best": best, "floor": FLOOR,
            "message": "" if ok else ("Not in your library. Closest passages are weak matches." if hits else "Not in your library.")}


def _scoped_fts(conn: sqlite3.Connection, q: str, pids: set[int] | None, n: int) -> list[dict[str, Any]]:
    toks = terms(q)[:8]
    if not toks or (pids is not None and not pids):
        return []
    expr = " OR ".join(f'"{t}"*' for t in toks)
    scope = f"AND c.paper_id IN ({','.join('?' * len(pids))})" if pids else ""
    try:
        rows = conn.execute(f"SELECT c.id, c.paper_id, c.page_number, c.text, p.title, p.domain, p.year FROM chunks_fts f "
                            f"JOIN paper_chunks c ON c.id = f.rowid JOIN papers p ON p.id = c.paper_id "
                            f"WHERE chunks_fts MATCH ? {scope} ORDER BY bm25(chunks_fts) LIMIT ?",
                            (expr, *sorted(pids or ()), n)).fetchall()
    except sqlite3.OperationalError:
        return []
    return [{"chunk_id": r[0], "paper_id": r[1], "page_number": r[2], "text": r[3], "title": r[4], "domain": r[5], "year": r[6],
             "score": 0.0, "cosine_sim": 0.0} for r in rows]


# ---------------------------------------------------------------------------
# Answers pinned to the page
# ---------------------------------------------------------------------------
_KEY = re.compile(r"\[(S\d{1,2}(?:\s*[,;]\s*S\d{1,2})*)\]")
_SENT = re.compile(r"(?<=[.!?\]])\s+(?=[A-Z0-9(\"'“])")
_CANT_RE = re.compile(r"can(?:no|')t (?:be )?answer|not (?:in|covered by) the (?:passages|library|sources)|don'?t (?:contain|cover|answer)", re.I)

_SYS = ("You answer questions using ONLY the numbered sources. End every sentence with the source key(s) it comes from, like [S2] "
        "or [S1, S3]. Never cite a key you weren't given. If the sources don't answer the question, reply exactly: "
        f"{CANT}")


def _cite(src: dict[str, Any], key: str) -> dict[str, Any]:
    return {"key": key, "paper_id": src["paper_id"], "title": src.get("title") or "", "page": src.get("page_number"),
            "chunk_id": src.get("chunk_id"), "link": f"/read/{src['paper_id']}?page={src.get('page_number') or 1}"}


def _overlap(a: str, b: str) -> float:
    x, y = set(terms(a)), set(terms(b))
    return len(x & y) / max(1, len(x)) if x else 0.0


def pin_claims(answer: str, sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Split an answer into sentences; keep valid [S#] keys; attach the best-overlap source to uncited sentences
    when it clearly supports them, else mark the sentence unsupported."""
    keys = {f"S{i + 1}": s for i, s in enumerate(sources)}
    claims = []
    for sent in [s.strip() for s in _SENT.split((answer or "").strip()) if s.strip()]:
        found = []
        for m in _KEY.finditer(sent):
            for k in re.split(r"\s*[,;]\s*", m.group(1)):
                if k in keys and k not in found:
                    found.append(k)
        text = _KEY.sub("", sent).strip()
        text = re.sub(r"\s+([.,;:!?])", r"\1", text)
        if not text:
            continue
        if not found and sources:
            best = max(keys, key=lambda k: _overlap(text, keys[k].get("text") or ""))
            if _overlap(text, keys[best].get("text") or "") >= 0.5:
                found = [best]
        claims.append({"text": text, "cites": [_cite(keys[k], k) for k in found], "supported": bool(found)})
    return claims


def _extractive(q: str, sources: list[dict[str, Any]]) -> str:
    qt = set(terms(q))
    out = []
    for i, s in enumerate(sources[:4]):
        sents = [x for x in _SENT.split(s.get("text") or "") if 40 <= len(x) <= 400]
        if not sents:
            continue
        best = max(sents, key=lambda x: len(set(terms(x)) & qt)).strip().rstrip(".")
        if not set(terms(best)) & qt:
            continue
        prev = next((o for o in out if o[0] == best), None)
        if prev:
            prev[1].append(f"S{i + 1}")
        else:
            out.append((best, [f"S{i + 1}"]))
    return " ".join(f"{t}. [{', '.join(k)}]" for t, k in out)


def pinned_answer(conn: sqlite3.Connection, question: str, *, top_k: int = 6, domain: str = "", pids: set[int] | None = None,
                  complete: Callable[..., str] | None = None, search_fn: Callable[..., list[dict[str, Any]]] | None = None) -> dict[str, Any]:
    """Answer from the library with work + page on every claim, or say plainly that the library can't answer."""
    res = search(conn, question, top_k=top_k, domain=domain, pids=pids, search_fn=search_fn)
    srcs = [h for h in res["hits"] if h["relevance"] >= FLOOR * 0.8][:top_k]
    base = {"question": question, "best": res["best"], "floor": FLOOR,
            "closest": [_cite(h, "") | {"relevance": h["relevance"], "snippet": (h.get("text") or "")[:200]} for h in res["hits"][:3]]}
    if not res["in_library"] or not srcs:
        return base | {"can_answer": False, "answer": CANT + " Nothing in it matches closely enough.", "claims": [], "sources": [], "mode": "none"}
    if complete is None:
        try:
            import atelier_brain

            complete = atelier_brain.complete if atelier_brain.brain_status().get("online") else None
        except Exception:
            complete = None
    ctx = "\n\n".join(f"[S{i + 1}] {s.get('title')}, p. {s.get('page_number')}\n{(s.get('text') or '')[:1400]}" for i, s in enumerate(srcs))
    mode, ans = "extractive", ""
    if complete is not None:
        try:
            ans = complete([{"role": "system", "content": _SYS}, {"role": "user", "content": f"Question: {question}\n\nSources:\n{ctx}"}],
                           max_tokens=500) or ""
            mode = "brain"
        except Exception:
            ans = ""
    if not ans.strip():
        ans, mode = _extractive(question, srcs), "extractive"
    if _CANT_RE.search(ans) and len(ans) < 200:
        return base | {"can_answer": False, "answer": CANT, "claims": [], "sources": [_cite(s, f"S{i + 1}") for i, s in enumerate(srcs)], "mode": mode}
    claims = pin_claims(ans, srcs)
    sup = sum(c["supported"] for c in claims)
    if not claims or sup == 0:
        return base | {"can_answer": False, "answer": CANT + " The draft answer had no claim backed by a page.", "claims": claims,
                       "sources": [_cite(s, f"S{i + 1}") for i, s in enumerate(srcs)], "mode": mode}
    return base | {"can_answer": True, "answer": " ".join(c["text"] for c in claims), "claims": claims, "mode": mode,
                   "unsupported": len(claims) - sup, "sources": [_cite(s, f"S{i + 1}") for i, s in enumerate(srcs)]}
