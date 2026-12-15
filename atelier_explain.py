"""Explain it back (Feynman check): compare a spoken or typed explanation with the textbook passage it should match,
name what's missing or wrong, and turn each gap into a review card that cites the page."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from typing import Any, Callable

import atelier_honest as hon

_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(])")
_W = re.compile(r"[A-Za-z][A-Za-z\-]{2,}")
_GENERIC = frozenset("""figure section chapter example equation table page following above below given called shown
which where there their these those because since often usually generally also however therefore thus hence""".split())


def key_terms(passage: str, n: int = 10) -> list[str]:
    """Words and two-word phrases a good explanation of this passage should touch."""
    words = [w.lower() for w in _W.findall(passage)]
    content = [w for w in words if w not in hon._STOP and w not in _GENERIC and len(w) > 3]
    uni = Counter(hon._stem(w) for w in content)
    bi = Counter()
    toks = [w.lower() for w in _W.findall(passage)]
    for a, b in zip(toks, toks[1:]):
        if a not in hon._STOP and b not in hon._STOP and len(a) > 3 and len(b) > 3 and a not in _GENERIC and b not in _GENERIC:
            bi[f"{a} {b}"] += 1
    out = [p for p, c in bi.most_common(n) if c >= 2][: n // 2]
    covered = {hon._stem(x) for p in out for x in p.split()}
    for w, c in uni.most_common(n * 3):
        if len(out) >= n:
            break
        if w not in covered and (c >= 2 or len(w) >= 7):
            out.append(w)
    return out


def _has(expl_stems: set[str], term: str) -> bool:
    parts = [hon._stem(x) for x in term.split()]
    return all(any(s == p or (len(p) >= 5 and s.startswith(p[:5])) for s in expl_stems) for p in parts)


def local_check(explanation: str, passage: str) -> dict[str, Any]:
    terms = key_terms(passage)
    stems = {hon._stem(w.lower()) for w in _W.findall(explanation or "")}
    hit = [t for t in terms if _has(stems, t)]
    miss = [t for t in terms if t not in hit]
    score = round(len(hit) / max(1, len(terms)), 2)
    return {"score": score, "covered": hit, "missing": [{"point": t, "quote": _quote(passage, t)} for t in miss[:6]], "wrong": []}


def _quote(passage: str, term: str) -> str:
    first = hon._stem(term.split()[0])
    for s in _SENT.split(passage):
        if first[:5] in s.lower():
            return " ".join(s.split())[:300]
    return ""


_SYS = ("You check a student's explanation against a textbook passage. Be fair: paraphrase is fine. Reply with JSON only: "
        '{"score": 0-1, "covered": ["idea"], "missing": [{"point": "idea they left out", "quote": "sentence from the passage"}], '
        '"wrong": [{"point": "what they got wrong", "quote": "sentence from the passage that corrects it"}]}. '
        "Quotes must be copied from the passage. At most 4 missing and 3 wrong.")


def model_check(fn: Callable[..., str], explanation: str, passage: str) -> dict[str, Any] | None:
    raw = fn([{"role": "system", "content": _SYS},
              {"role": "user", "content": f"Passage:\n{passage[:3000]}\n\nStudent explanation:\n{explanation[:2000]}"}], max_tokens=600)
    t = re.sub(r"```(?:json)?", "", raw or "")
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        d = json.loads(t[i: j + 1])
    except json.JSONDecodeError:
        return None
    flat = " ".join(passage.split()).lower()

    def items(k: str) -> list[dict[str, str]]:
        out = []
        for x in d.get(k) or []:
            if isinstance(x, str):
                x = {"point": x, "quote": ""}
            if not isinstance(x, dict) or not str(x.get("point") or "").strip():
                continue
            q = " ".join(str(x.get("quote") or "").split())
            out.append({"point": str(x["point"])[:200], "quote": q[:300] if q and q.lower()[:60] in flat else ""})
        return out

    try:
        score = max(0.0, min(1.0, float(d.get("score", 0))))
    except (TypeError, ValueError):
        score = 0.0
    return {"score": round(score, 2), "covered": [str(x)[:120] for x in (d.get("covered") or [])][:8],
            "missing": items("missing")[:4], "wrong": items("wrong")[:3]}


def _passage(conn: sqlite3.Connection, *, chunk_id: int = 0, topic: str = "", paper_id: int = 0, course: str = "") -> list[dict[str, Any]]:
    if chunk_id:
        r = conn.execute("SELECT c.id, c.paper_id, c.page_number, c.text, p.title FROM paper_chunks c JOIN papers p ON p.id = c.paper_id "
                         "WHERE c.id = ?", (chunk_id,)).fetchone()
        return [{"chunk_id": r[0], "paper_id": r[1], "page_number": r[2], "text": r[3], "title": r[4]}] if r else []
    pids = {paper_id} if paper_id else None
    if course and not paper_id:
        import atelier_courses

        pids = atelier_courses.pids(conn, course)
    res = hon.search(conn, topic, top_k=2, pids=pids)
    return res["hits"] if res["in_library"] else []


def check(conn: sqlite3.Connection, explanation: str, *, topic: str = "", chunk_id: int = 0, paper_id: int = 0, course: str = "",
          complete: Callable[..., str] | None = None, make_cards: bool = True, use_model: bool = True) -> dict[str, Any]:
    """Grade an explanation against its passage; gaps become cloze/recall cards that cite the page."""
    import atelier_study as st

    expl = (explanation or "").strip()
    if len(expl) < 15:
        return {"ok": False, "why": "Say or type a few sentences first."}
    srcs = _passage(conn, chunk_id=chunk_id, topic=topic or expl[:200], paper_id=paper_id, course=course)
    if not srcs:
        return {"ok": False, "why": "Couldn't find the matching passage in your library."}
    passage = "\n".join(s["text"] for s in srcs)
    src = srcs[0]
    res, mode = None, "local"
    if use_model:
        fn = complete if complete is not None else st._default_complete()
        if fn is not None:
            try:
                res, mode = model_check(fn, expl, passage), "brain"
            except Exception:
                res = None
    if res is None:
        res, mode = local_check(expl, passage), "local"
    made = 0
    if make_cards:
        st.ensure(conn)
        seen: set[str] = set()
        for kind, items in (("gap", res["missing"][:3]), ("misconception", res["wrong"][:3])):
            for it in items:
                quote = it.get("quote") or _quote(passage, it["point"])
                if not quote or quote in seen:
                    continue
                seen.add(quote)
                cz = st._cloze(quote) if kind == "gap" and len(it["point"].split()) <= 2 else None
                if cz and it["point"].lower().split()[0][:5] in cz[1].lower():
                    front, back = f"Fill the blank: “{cz[0]}”", f"{cz[1]}\n\n“{quote}”"
                else:
                    front = (f"Your explanation of {topic or src['title']} missed: {it['point']}. Explain it."
                             if kind == "gap" else f"Correct this: {it['point']}")
                    back = f"“{quote}”"
                back += f"\n\n— {src['title']}, p. {src['page_number']}"
                key = f"explain:{src['paper_id']}:{st._hash(kind + it['point'])}"
                if st.add_card(conn, front, back, kind=kind, paper_id=src["paper_id"], chunk_id=src["chunk_id"],
                               page=src["page_number"], source_key=key):
                    made += 1
        xp = 10 + round(15 * res["score"]) + st.XP_CARD * made
        st.log(conn, "explain", xp, f"chunk:{src['chunk_id']}", {"score": res["score"], "made": made})
        if made:
            st.log(conn, "cards", 0, "explain", {"made": made})
        st.check_quests(conn)
        conn.commit()
    return {"ok": True, "mode": mode, **res, "cards_made": made,
            "source": {"paper_id": src["paper_id"], "title": src["title"], "page": src["page_number"], "chunk_id": src["chunk_id"],
                       "text": src["text"][:1200]}}
