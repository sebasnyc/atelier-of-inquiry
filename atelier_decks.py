"""Definition / theorem / worked-example decks pulled from textbook passages (no model needed).

Finds labelled blocks like "Definition 2.3", "Theorem 4.1 (Green's Theorem)", "Example 5" in indexed chunks and turns
each into a review card that cites its work and page. Idempotent: a block already carded is skipped.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from typing import Any

KINDS = {"definition": "definition", "theorem": "theorem", "lemma": "theorem", "corollary": "theorem",
         "proposition": "theorem", "law": "theorem", "principle": "theorem", "example": "example"}
_LABEL = re.compile(
    r"(?:(?<=\n)|(?<=^)|(?<=[.:]\s))(Definition|Theorem|Lemma|Corollary|Proposition|Example|Law|Principle)\s*"
    r"(\d+(?:\.\d+){0,3})?\s*(?:\(([^)\n]{2,70})\))?\s*[.:—-]?\s+", re.M)
_SOLUTION = re.compile(r"\b(Solution|Answer)\s*[.:]?\s+", re.I)
_TERM = [re.compile(p, re.I) for p in (
    r"\bis (?:called|said to be|known as|termed) (?:an? |the )?([a-z][\w\- ]{2,40}?)(?:\s+if\b|\s+when\b|[.,;:]|$)",
    r"^(?:an? |the )?([a-z][\w\- ]{2,30}?)(?: [A-Z]\w?)? (?:is|are) ([a-z][\w\-]{3,20}) (?:if|when)\b",
    r"\bwe (?:call|say) (?:that )?.{0,40}? (?:is )?(?:an? |the )?([a-z][\w\- ]{2,40}?)(?:\s+if\b|[.,;:])",
    r"^(?:an? |the )?([a-z][\w\- ]{2,40}?) (?:is|are) (?:an?|the|defined as)\b",
    r"\bthe ([a-z][\w\- ]{2,40}?) (?:of .{1,30} )?is defined (?:as|by|to be)\b",
)]


def _key(paper_id: int, page: int, body: str) -> str:
    h = hashlib.sha1(re.sub(r"\s+", " ", body[:160].lower()).encode()).hexdigest()[:12]
    return f"deck:{paper_id}:{page}:{h}"


def _clip(s: str, n: int) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) <= n:
        return s
    cut = s.rfind(". ", 0, n)
    return s[: cut + 1] if cut > n // 2 else s[:n].rsplit(" ", 1)[0] + "…"


def term_of(body: str) -> str:
    first = _clip(body, 260)
    for p in _TERM:
        m = p.search(first)
        if m:
            t = (f"{m.group(2)} {m.group(1)}" if m.lastindex == 2 else m.group(1)).strip(" -")
            if 2 < len(t) <= 40 and not re.search(r"\b(this|that|it|which|following)\b", t, re.I):
                return t
    return ""


def find_blocks(text: str) -> list[dict[str, Any]]:
    """Labelled blocks in one passage: kind, label, name, body (until the next label or ~900 chars)."""
    t = text or ""
    ms = list(_LABEL.finditer(t))
    out = []
    for i, m in enumerate(ms):
        end = ms[i + 1].start() if i + 1 < len(ms) else len(t)
        body = t[m.end(): min(end, m.end() + 900)].strip()
        if len(body) < 30:
            continue
        word = m.group(1).lower()
        label = f"{m.group(1)} {m.group(2)}".strip() if m.group(2) else m.group(1)
        out.append({"kind": KINDS[word], "word": m.group(1), "label": label, "name": (m.group(3) or "").strip(), "body": body})
    return out


def card_for(block: dict[str, Any], title: str, page: int) -> tuple[str, str] | None:
    src = f"{title}, p. {page}"
    k, body, name, label = block["kind"], block["body"], block["name"], block["label"]
    if k == "definition":
        term = name or term_of(body)
        front = f"Define: {term}" if term else f"State {label} ({src})"
        return front, f"{_clip(body, 600)}\n\n— {label}, {src}"
    if k == "theorem":
        front = f"State {label}" + (f" ({name})" if name else "") + f" — {title}"
        return front, f"{_clip(body, 700)}\n\n— {src}"
    sm = _SOLUTION.search(body)
    if not sm or sm.start() < 20:
        return None  # an example without a worked solution isn't a good card
    prob, sol = body[: sm.start()], body[sm.end():]
    return f"Work it: {_clip(prob, 360)}\n({label}, {src})", f"{_clip(sol, 700)}\n\n— {src}"


def iter_blocks(conn: sqlite3.Connection, *, paper_ids: list[int] | None = None,
                kinds: tuple[str, ...] = ("definition", "theorem", "example"), skip: set[str] | None = None):
    """Labelled blocks in scope, in reading order; keys in skip (already carded) are passed over."""
    where, args = "", []
    if paper_ids:
        where = f"WHERE c.paper_id IN ({','.join('?' * len(paper_ids))})"
        args = list(paper_ids)
    rows = conn.execute(f"SELECT c.id, c.paper_id, c.page_number, c.text, p.title FROM paper_chunks c JOIN papers p ON p.id = c.paper_id "
                        f"{where} ORDER BY c.paper_id, c.page_number, c.chunk_index", args).fetchall()
    seen = set(skip or ())
    for r in rows:
        for b in find_blocks(r["text"]):
            if b["kind"] not in kinds:
                continue
            key = _key(r["paper_id"], r["page_number"], b["body"])
            if key in seen:
                continue
            seen.add(key)
            yield b | {"paper_id": r["paper_id"], "chunk_id": r["id"], "page": r["page_number"], "title": r["title"], "key": key}


def scan(conn: sqlite3.Connection, *, paper_ids: list[int] | None = None, kinds: tuple[str, ...] = ("definition", "theorem", "example"),
         limit: int = 400) -> list[dict[str, Any]]:
    out = []
    for b in iter_blocks(conn, paper_ids=paper_ids, kinds=kinds):
        out.append(b)
        if len(out) >= limit:
            break
    return out


def build_deck(conn: sqlite3.Connection, *, paper_id: int = 0, course: str = "", kinds: tuple[str, ...] = ("definition", "theorem", "example"),
               limit: int = 60) -> dict[str, Any]:
    """Make cards from the scope's definitions, theorems and worked examples. Returns counts by kind."""
    import atelier_study as st

    st.ensure(conn)
    ids: list[int] | None = [paper_id] if paper_id else None
    if course and not paper_id:
        import atelier_courses

        ids = sorted(atelier_courses.pids(conn, course))
        if not ids:
            return {"made": 0, "found": 0, "by_kind": {}, "why": "That course shelf has no works yet."}
    # The cap is on NEW cards per batch: blocks already carded are skipped, so the next batch picks up where this one stopped.
    have = {r[0] for r in conn.execute("SELECT source_key FROM study_cards WHERE source_key LIKE 'deck:%'")}
    made, by, found = 0, {}, 0
    for b in iter_blocks(conn, paper_ids=ids, kinds=kinds, skip=have):
        found += 1
        if made >= limit:
            break
        fb = card_for(b, b["title"], b["page"])
        if not fb:
            continue
        if st.add_card(conn, fb[0], fb[1], kind=b["kind"], paper_id=b["paper_id"], chunk_id=b["chunk_id"], page=b["page"], source_key=b["key"]):
            made += 1
            by[b["kind"]] = by.get(b["kind"], 0) + 1
    if made:
        st.log(conn, "cards", st.XP_CARD * made, "deck", {"made": made})
        st.check_quests(conn)
    conn.commit()
    return {"made": made, "found": found, "already": len(have), "by_kind": by}
