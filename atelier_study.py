"""NOVA study mode: quizzes from library chunks, SM-2 review cards, XP / levels / streak / daily quests."""

from __future__ import annotations

import datetime as dt
import json
import random
import re
import sqlite3
from typing import Any, Callable

import db

Complete = Callable[..., str]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS study_cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL DEFAULT 'missed',
    front TEXT NOT NULL,
    back TEXT NOT NULL DEFAULT '',
    paper_id INTEGER,
    chunk_id INTEGER,
    page INTEGER,
    source_key TEXT UNIQUE,
    ease REAL NOT NULL DEFAULT 2.5,
    interval INTEGER NOT NULL DEFAULT 0,
    reps INTEGER NOT NULL DEFAULT 0,
    lapses INTEGER NOT NULL DEFAULT 0,
    due TEXT NOT NULL,
    last_review TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_study_cards_due ON study_cards(status, due);
CREATE TABLE IF NOT EXISTS study_quizzes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    domain TEXT NOT NULL DEFAULT '',
    questions_json TEXT NOT NULL DEFAULT '[]',
    result_json TEXT NOT NULL DEFAULT '',
    score REAL,
    created_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS study_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    day TEXT NOT NULL,
    kind TEXT NOT NULL,
    xp INTEGER NOT NULL DEFAULT 0,
    ref TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_study_log_day ON study_log(day, kind);
"""

XP_REVIEW = {1: 2, 3: 5, 4: 8, 5: 10}
XP_MC, XP_SHORT, XP_QUIZ_DONE, XP_QUEST, XP_CARD = 10, 15, 20, 25, 3
TITLES = ("Novice Scribe", "Apprentice Reader", "Lamplighter", "Adept of the Stacks", "Scholar", "Archivist",
          "Magister", "Loremaster", "Sage of the Atelier", "Archmage of Inquiry")
_STOP = set("""a an the and or of to in on for with by from as at is are was were be been being this that these those it its
which who whom whose what when where why how than then there here into onto over under about above below between also such
can could may might must shall should will would not no nor only very more most less least other each both all any some
we our you your they their he she his her them us i me my one two three using used use based show shows shown figure table
eq equation however therefore thus where while within without""".split())


class StudyError(Exception):
    pass


def ensure(conn: sqlite3.Connection) -> None:
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'study_cards'").fetchone():
        conn.executescript(_SCHEMA)
        conn.commit()
    import atelier_fsrs  # FSRS columns + one-time SM-2 migration

    atelier_fsrs.ensure(conn)


def _today(today: dt.date | None = None) -> dt.date:
    return today or dt.date.today()


# ---------------------------------------------------------------------------
# Scheduling math (SM-2) and progression
# ---------------------------------------------------------------------------
def sm2(ease: float, interval: int, reps: int, grade: int) -> tuple[float, int, int]:
    """One SM-2 step. grade 0-5 (<3 = lapse). Returns (ease, interval_days, reps)."""
    q = max(0, min(5, int(grade)))
    if q < 3:
        reps, interval = 0, 1
    else:
        interval = 1 if reps == 0 else 6 if reps == 1 else max(1, round(interval * ease))
        reps += 1
    ease = max(1.3, round(ease + 0.1 - (5 - q) * (0.08 + (5 - q) * 0.02), 3))
    return ease, interval, reps


def xp_for_level(level: int) -> int:
    """Total XP needed to reach `level` (level 1 = 0, 2 = 100, 3 = 300, 4 = 600 ...)."""
    return 50 * (level - 1) * level


def level_info(xp: int) -> dict[str, Any]:
    lvl = 1
    while xp >= xp_for_level(lvl + 1):
        lvl += 1
    lo, hi = xp_for_level(lvl), xp_for_level(lvl + 1)
    return {"level": lvl, "title": TITLES[min(lvl - 1, len(TITLES) - 1)], "xp": xp, "level_floor": lo, "next_level_xp": hi,
            "into_level": xp - lo, "level_span": hi - lo, "progress": round((xp - lo) / (hi - lo), 3)}


def streak_from_days(days: set[str], today: dt.date | None = None) -> int:
    """Consecutive study days ending today (or yesterday, if today has nothing yet)."""
    d = _today(today)
    if d.isoformat() not in days:
        d -= dt.timedelta(days=1)
    n = 0
    while d.isoformat() in days:
        n += 1
        d -= dt.timedelta(days=1)
    return n


def log(conn: sqlite3.Connection, kind: str, xp: int, ref: str = "", detail: Any = "", today: dt.date | None = None) -> None:
    ensure(conn)
    d = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)
    conn.execute("INSERT INTO study_log (ts, day, kind, xp, ref, detail) VALUES (?, ?, ?, ?, ?, ?)",
                 (db._now_iso(), _today(today).isoformat(), kind, int(xp), ref, d))


# ---------------------------------------------------------------------------
# Cards
# ---------------------------------------------------------------------------
def add_card(conn: sqlite3.Connection, front: str, back: str = "", *, kind: str = "missed", paper_id: int | None = None,
             chunk_id: int | None = None, page: int | None = None, source_key: str | None = None,
             today: dt.date | None = None) -> int | None:
    """Insert a card due today. Returns its id, or None if source_key already exists."""
    ensure(conn)
    front = (front or "").strip()
    if not front:
        return None
    cur = conn.execute(
        "INSERT OR IGNORE INTO study_cards (kind, front, back, paper_id, chunk_id, page, source_key, due, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (kind, front[:2000], (back or "").strip()[:4000], paper_id, chunk_id, page, source_key,
         _today(today).isoformat(), db._now_iso()))
    return cur.lastrowid if cur.rowcount else None


def _card(r: sqlite3.Row, conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    c = {k: r[k] for k in r.keys()}
    if conn is not None and c.get("paper_id"):
        p = conn.execute("SELECT title FROM papers WHERE id = ?", (c["paper_id"],)).fetchone()
        c["title"] = p["title"] if p else ""
    return c


def cards_due(conn: sqlite3.Connection, limit: int = 20, today: dt.date | None = None, course: str = "") -> list[dict[str, Any]]:
    ensure(conn)
    extra, args = "", []
    if course:  # r2-library: course-scoped review
        import atelier_courses

        ids = sorted(atelier_courses.pids(conn, course)) or [-1]
        extra, args = f" AND paper_id IN ({','.join('?' * len(ids))})", ids
    rows = conn.execute(f"SELECT * FROM study_cards WHERE status = 'active' AND due <= ?{extra} ORDER BY due, id LIMIT ?",
                        (_today(today).isoformat(), *args, max(1, int(limit)))).fetchall()
    return [_card(r, conn) for r in rows]


def due_count(conn: sqlite3.Connection, today: dt.date | None = None) -> int:
    ensure(conn)
    return conn.execute("SELECT COUNT(*) FROM study_cards WHERE status = 'active' AND due <= ?",
                        (_today(today).isoformat(),)).fetchone()[0]


def review(conn: sqlite3.Connection, card_id: int, grade: int, today: dt.date | None = None, *,
           rating: int | None = None) -> dict[str, Any]:
    """Grade a card with FSRS. `grade` is the old 0-5 scale (1 again, 3 hard, 4 good, 5 easy); `rating` (1-4) wins if given."""
    import atelier_fsrs as fs

    ensure(conn)
    r = conn.execute("SELECT id FROM study_cards WHERE id = ?", (card_id,)).fetchone()
    if not r:
        raise StudyError(f"no card #{card_id}")
    rt = int(rating) if rating in (1, 2, 3, 4) else fs.rating_from_grade(grade)
    g = {1: 1, 2: 3, 3: 4, 4: 5}[rt]
    d = _today(today)
    out = fs.review_card(conn, card_id, rt, d)
    xp = XP_REVIEW.get(g, 2 if g < 3 else 8)
    log(conn, "review", xp, f"card:{card_id}", {"grade": g, "rating": rt}, today=d)
    done = check_quests(conn, today=d)
    conn.commit()
    return {"card_id": card_id, "due": out["due"], "interval": out["interval"], "stability": out["stability"],
            "difficulty": out["difficulty"], "rating": rt, "label": out["label"], "xp": xp, "quests_completed": done}


def retire_card(conn: sqlite3.Connection, card_id: int) -> bool:
    ensure(conn)
    n = conn.execute("UPDATE study_cards SET status = 'retired' WHERE id = ?", (card_id,)).rowcount
    conn.commit()
    return bool(n)


def _cloze(text: str, rng: random.Random | None = None) -> tuple[str, str] | None:
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z\-]{4,}", text) if w.lower() not in _STOP]
    if not words:
        return None
    words.sort(key=len, reverse=True)
    pick = (rng or random).choice(words[:3])
    blanked = re.sub(rf"\b{re.escape(pick)}\b", "_____", text, count=1)
    return blanked, pick


def parse_notes(notes: str) -> list[dict[str, Any]]:
    """Split a paper's margin notes into highlights (> "quote" (p. N)) and free-text notes, each with any comment that follows."""
    out: list[dict[str, Any]] = []
    for blk in re.split(r"\n\s*\n", notes or ""):
        lines = [ln.rstrip() for ln in blk.strip().splitlines() if ln.strip()]
        if not lines:
            continue
        q = [ln.lstrip()[1:].strip() for ln in lines if ln.lstrip().startswith(">")]
        rest = " ".join(ln.strip() for ln in lines if not ln.lstrip().startswith(">")).strip()
        if q:
            quote = " ".join(q)
            m = re.search(r"\(p\.?\s*(\d+)\)\s*$", quote)
            page = int(m.group(1)) if m else None
            quote = re.sub(r"\(p\.?\s*\d+\)\s*$", "", quote).strip().strip('"“”').strip()
            if len(quote) >= 12:
                out.append({"kind": "highlight", "text": quote, "page": page, "comment": rest})
        elif len(rest) >= 30:
            out.append({"kind": "note", "text": rest, "page": None, "comment": ""})
    return out


def import_notes(conn: sqlite3.Connection, paper_id: int = 0, today: dt.date | None = None) -> dict[str, Any]:
    """Turn margin-note highlights and notes into review cards (idempotent per highlight text)."""
    ensure(conn)
    q = "SELECT id, title, notes FROM papers WHERE trim(notes) != ''" + (" AND id = ?" if paper_id else "")
    rows = conn.execute(q, (paper_id,) if paper_id else ()).fetchall()
    made = 0
    for r in rows:
        for it in parse_notes(r["notes"]):
            key = f"note:{r['id']}:{_hash(it['text'])}"
            title = r["title"]
            pg = f", p. {it['page']}" if it["page"] else ""
            if it["kind"] == "highlight":
                cz = _cloze(it["text"], random.Random(key))
                if cz:
                    front, back = f"Fill the blank — {title}{pg}:\n“{cz[0]}”", f"{cz[1]}\n\n“{it['text']}”"
                else:
                    front, back = f"What does this highlight from {title}{pg} say?", it["text"]
                if it["comment"]:
                    back += f"\n\nYour note: {it['comment']}"
            else:
                front, back = f"Recall your margin note on {title}.", it["text"]
            cid = add_card(conn, front, back, kind=it["kind"], paper_id=r["id"], page=it["page"], source_key=key, today=today)
            if cid:
                made += 1
    if made:
        log(conn, "cards", XP_CARD * made, "notes", {"made": made}, today=today)
        check_quests(conn, today=today)
    conn.commit()
    return {"made": made, "papers": len(rows)}


def _hash(s: str) -> str:
    import hashlib

    return hashlib.sha1(re.sub(r"\s+", " ", s.strip().lower()).encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Quizzes
# ---------------------------------------------------------------------------
def _good_chunk(t: str) -> bool:
    t = (t or "").strip()
    if len(t) < 220:
        return False
    letters = sum(ch.isalpha() for ch in t)
    if letters / max(len(t), 1) < 0.6:
        return False
    return len(re.findall(r"\bet al\.|\[\d+\]|doi:|arXiv:", t)) < 4


def pick_chunks(conn: sqlite3.Connection, *, paper_id: int = 0, topic: str = "", domain: str = "", n: int = 4,
                rng: random.Random | None = None, pids: set[int] | None = None) -> list[dict[str, Any]]:
    rng = rng or random.Random()
    sel = ("SELECT c.id AS chunk_id, c.paper_id, c.page_number, c.text, p.title, p.domain FROM paper_chunks c "
           "JOIN papers p ON p.id = c.paper_id ")
    if pids is not None and not paper_id:  # r2-library: course-scoped
        if topic.strip():
            import atelier_honest

            hits = atelier_honest.search(conn, topic, top_k=max(n * 3, 8), pids=pids)["hits"]
            rows = [{"chunk_id": h["chunk_id"], "paper_id": h["paper_id"], "page_number": h["page_number"], "text": h["text"],
                     "title": h["title"], "domain": h.get("domain", "")} for h in hits]
            good = [r for r in rows if _good_chunk(r["text"])]
            return (good or rows)[:n]
        have = sorted(p for p in pids if conn.execute("SELECT 1 FROM paper_chunks WHERE paper_id = ? LIMIT 1", (p,)).fetchone())
        if not have:
            return []
        paper_id = rng.choice(have)
    if paper_id:
        rows = [dict(r) for r in conn.execute(sel + "WHERE c.paper_id = ? ORDER BY c.page_number, c.chunk_index", (paper_id,))]
    elif topic.strip():
        import rag_engine

        rows = [{"chunk_id": h["chunk_id"], "paper_id": h["paper_id"], "page_number": h["page_number"], "text": h["text"],
                 "title": h["title"], "domain": h.get("domain", "")}
                for h in rag_engine.hybrid_search(conn, topic, top_k=max(n * 3, 8), domain=domain)]
        good = [r for r in rows if _good_chunk(r["text"])]
        return (good or rows)[:n]
    else:
        where, args = "", ()
        if domain:
            where, args = "WHERE lower(p.domain) LIKE ? ", (f"%{domain.lower()}%",)
        pids = [r[0] for r in conn.execute(f"SELECT DISTINCT c.paper_id FROM paper_chunks c JOIN papers p ON p.id = c.paper_id {where}", args)]
        if not pids:
            return []
        pid = rng.choice(pids)
        rows = [dict(r) for r in conn.execute(sel + "WHERE c.paper_id = ? ORDER BY c.page_number, c.chunk_index", (pid,))]
    good = [r for r in rows if _good_chunk(r["text"])] or rows
    if len(good) <= n:
        return good
    # spread across the work: one pick per equal slice
    step = len(good) / n
    return [good[min(len(good) - 1, int(i * step + rng.random() * step))] for i in range(n)]


def _brain() -> Any:
    import atelier_brain

    return atelier_brain


def _default_complete() -> Complete | None:
    try:
        b = _brain()
        return b.complete if b.brain_status().get("online") else None
    except Exception:
        return None


def _json_block(txt: str) -> Any:
    t = re.sub(r"```(?:json)?", "", txt or "").strip()
    for o, c in (("[", "]"), ("{", "}")):
        i, j = t.find(o), t.rfind(c)
        if i != -1 and j > i:
            try:
                return json.loads(t[i:j + 1])
            except json.JSONDecodeError:
                continue
    return None


_QUIZ_SYS = ("You write study quizzes from scientific passages. Use ONLY facts stated in the passages. "
             "Reply with a JSON array only, no prose.")


def _quiz_prompt(chunks: list[dict[str, Any]], n: int) -> str:
    ps = "\n\n".join(f"[{i + 1}] ({c['title']}, p. {c['page_number']})\n{c['text'][:1800]}" for i, c in enumerate(chunks))
    n_mc = max(1, (n + 1) // 2)
    return (f"Write {n} questions: {n_mc} multiple choice and {n - n_mc} short answer, spread across the passages.\n"
            'Multiple choice: {"type":"mc","question":"...","choices":["...","...","...","..."],"answer":<0-3 index of correct choice>,'
            '"explanation":"one sentence","source":<passage number>}\n'
            'Short answer: {"type":"short","question":"...","answer":"model answer in 1-2 sentences","source":<passage number>}\n'
            "Test understanding of ideas, not trivia like page numbers or author names.\n\nPassages:\n" + ps)


def _norm_q(q: Any, chunks: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not isinstance(q, dict):
        return None
    stem = str(q.get("question") or q.get("q") or "").strip()
    typ = str(q.get("type") or "").lower()
    try:
        si = int(q.get("source") or 1) - 1
    except (TypeError, ValueError):
        si = 0
    src = chunks[si] if 0 <= si < len(chunks) else chunks[0]
    cite = {"chunk_id": src["chunk_id"], "paper_id": src["paper_id"], "page": src["page_number"], "title": src["title"]}
    if not stem:
        return None
    choices = q.get("choices") or q.get("options")
    if typ in ("mc", "multiple_choice", "multiple choice") or (isinstance(choices, list) and len(choices) >= 2):
        if not isinstance(choices, list) or not 2 <= len(choices) <= 6:
            return None
        choices = [re.sub(r"^\s*[A-Fa-f][).:]\s+", "", str(c)).strip() for c in choices]
        a = q.get("answer")
        idx = None
        if isinstance(a, bool):
            idx = None
        elif isinstance(a, (int, float)) and 0 <= int(a) < len(choices):
            idx = int(a)
        elif isinstance(a, str):
            s = a.strip()
            if re.fullmatch(r"\d", s) and int(s) < len(choices):
                idx = int(s)
            elif re.fullmatch(r"[A-Fa-f][).]?", s) and ord(s[0].upper()) - 65 < len(choices):
                idx = ord(s[0].upper()) - 65
            else:
                low = [c.lower() for c in choices]
                idx = low.index(s.lower()) if s.lower() in low else None
        if idx is None:
            return None
        return {"type": "mc", "question": stem, "choices": choices, "answer": idx,
                "explanation": str(q.get("explanation") or "").strip(), "cite": cite}
    ans = str(q.get("answer") or "").strip()
    if not ans:
        return None
    return {"type": "short", "question": stem, "answer": ans, "cite": cite}


def _offline_questions(chunks: list[dict[str, Any]], n: int, rng: random.Random) -> list[dict[str, Any]]:
    """No model: cloze short-answer questions straight from the passages."""
    out = []
    for c in chunks:
        sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", c["text"]) if 60 <= len(s.strip()) <= 260]
        rng.shuffle(sents)
        for s in sents:
            cz = _cloze(s, rng)
            if cz:
                out.append({"type": "short", "question": f"Fill the blank: “{cz[0]}”", "answer": cz[1], "cloze": True,
                            "cite": {"chunk_id": c["chunk_id"], "paper_id": c["paper_id"], "page": c["page_number"], "title": c["title"]}})
                break
        if len(out) >= n:
            break
    return out


def public_question(q: dict[str, Any], i: int) -> dict[str, Any]:
    return {"i": i, "type": q["type"], "question": q["question"], **({"choices": q["choices"]} if q["type"] == "mc" else {}),
            "cite": q["cite"]}


def generate_quiz(conn: sqlite3.Connection, *, paper_id: int = 0, topic: str = "", domain: str = "", n: int = 4,
                  complete: Complete | None = None, rng: random.Random | None = None, course: str = "") -> dict[str, Any]:
    """Pick chunks for the scope and write `n` questions (MC + short answer), each citing its chunk and page."""
    ensure(conn)
    rng = rng or random.Random()
    n = max(2, min(int(n or 4), 10))
    cpids, cname = None, ""
    if course:
        import atelier_courses

        cc = atelier_courses.get(conn, course)
        if not cc:
            raise StudyError(f"No course shelf '{course}'.")
        cpids, cname = atelier_courses.pids(conn, cc["id"]), cc["name"]
    chunks = pick_chunks(conn, paper_id=paper_id, topic=topic, domain=domain, n=min(n, 5), rng=rng, pids=cpids)
    if not chunks:
        raise StudyError("No indexed passages for that scope. Index the paper's PDF first, or pick another topic.")
    fn = complete if complete is not None else _default_complete()
    qs: list[dict[str, Any]] = []
    mode = "offline"
    if fn is not None:
        try:
            raw = fn([{"role": "system", "content": _QUIZ_SYS}, {"role": "user", "content": _quiz_prompt(chunks, n)}], max_tokens=1400)
            data = _json_block(raw)
            if isinstance(data, dict):
                data = data.get("questions") or []
            qs = [x for x in (_norm_q(q, chunks) for q in (data or [])) if x][:n]
            mode = "brain"
        except Exception:
            qs = []
    if not qs:
        qs, mode = _offline_questions(chunks, n, rng), "offline"
    if not qs:
        raise StudyError("Couldn't write questions from those passages. Try another paper or topic.")
    titles = sorted({c["title"] for c in chunks})
    dom = domain or next((c.get("domain") or "" for c in chunks if c.get("domain")), "")
    scope = f"paper:{paper_id}" if paper_id else f"topic:{topic}" if topic else f"domain:{domain}" if domain else "random"
    title = titles[0] if len(titles) == 1 else (topic or domain or "Mixed reading")
    if cname:
        scope, dom = f"course:{course}|{scope}", cname
        title = f"{cname}: {title}"
    cur = conn.execute("INSERT INTO study_quizzes (scope, title, domain, questions_json, created_at) VALUES (?, ?, ?, ?, ?)",
                       (scope, title, dom, json.dumps(qs, ensure_ascii=False), db._now_iso()))
    conn.commit()
    return {"quiz_id": cur.lastrowid, "title": title, "domain": dom, "mode": mode,
            "questions": [public_question(q, i) for i, q in enumerate(qs)]}


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if w not in _STOP and len(w) > 1}


def local_short_score(answer: str, reference: str) -> float:
    a, r = _words(answer), _words(reference)
    if not a or not r:
        return 0.0
    if (answer or "").strip().lower() == (reference or "").strip().lower():
        return 1.0
    return round(min(1.0, len(a & r) / max(1, min(len(r), 8)) * 1.25), 2)


_GRADE_SYS = ("You grade a student's short answers against a model answer and source passage. Be fair: accept paraphrases and "
              "equivalent reasoning, reject wrong or empty answers. Reply with a JSON array only.")


def _model_grades(fn: Complete, items: list[dict[str, Any]], chunk_text: dict[int, str]) -> dict[int, dict[str, Any]]:
    body = "\n\n".join(
        f"[{it['i']}] Question: {it['q']['question']}\nModel answer: {it['q']['answer']}\n"
        f"Source: {chunk_text.get(it['q']['cite']['chunk_id'], '')[:700]}\nStudent answer: {it['given'] or '(blank)'}" for it in items)
    raw = fn([{"role": "system", "content": _GRADE_SYS},
              {"role": "user", "content": 'For each item return {"i":<number>,"score":<0 to 1>,"feedback":"one short sentence"}.\n\n' + body}],
             max_tokens=600)
    data = _json_block(raw)
    out: dict[int, dict[str, Any]] = {}
    for g in data if isinstance(data, list) else []:
        try:
            out[int(g["i"])] = {"score": max(0.0, min(1.0, float(g.get("score", 0)))), "feedback": str(g.get("feedback") or "")[:300]}
        except (KeyError, TypeError, ValueError):
            continue
    return out


def grade_quiz(conn: sqlite3.Connection, quiz_id: int, answers: dict[Any, Any] | list[Any], *, complete: Complete | None = None,
               today: dt.date | None = None) -> dict[str, Any]:
    """Grade MC locally and short answers with the model (word-overlap fallback); missed questions become cards; award XP."""
    ensure(conn)
    row = conn.execute("SELECT * FROM study_quizzes WHERE id = ?", (quiz_id,)).fetchone()
    if not row:
        raise StudyError(f"no quiz #{quiz_id}")
    if row["finished_at"]:
        return json.loads(row["result_json"] or "{}")
    qs = json.loads(row["questions_json"] or "[]")
    if isinstance(answers, list):
        answers = {i: a for i, a in enumerate(answers)}
    given = {int(k): v for k, v in (answers or {}).items() if str(k).lstrip("-").isdigit()}
    results: list[dict[str, Any]] = []
    shorts = []
    for i, q in enumerate(qs):
        a = given.get(i)
        if q["type"] == "mc":
            try:
                pick = int(a) if a not in (None, "") else None
            except (TypeError, ValueError):
                pick = None
            ok = pick == q["answer"]
            results.append({"i": i, "correct": ok, "score": 1.0 if ok else 0.0, "given": pick,
                            "answer": q["choices"][q["answer"]], "feedback": q.get("explanation", ""), "cite": q["cite"]})
        else:
            results.append({"i": i, "correct": False, "score": 0.0, "given": str(a or "").strip(), "answer": q["answer"],
                            "feedback": "", "cite": q["cite"]})
            shorts.append({"i": i, "q": q, "given": str(a or "").strip()})
    graded_by = "local"
    if shorts:
        fn = complete if complete is not None else _default_complete()
        mg: dict[int, dict[str, Any]] = {}
        model_items = [s for s in shorts if not s["q"].get("cloze")]
        if fn is not None and model_items:
            ids = [s["q"]["cite"]["chunk_id"] for s in model_items]
            ct = {r[0]: r[1] for r in conn.execute(f"SELECT id, text FROM paper_chunks WHERE id IN ({','.join('?' * len(ids))})", ids)}
            try:
                mg = _model_grades(fn, model_items, ct)
                graded_by = "brain" if mg else "local"
            except Exception:
                mg = {}
        for s in shorts:
            r = results[s["i"]]
            if not s["given"]:
                g = {"score": 0.0, "feedback": "No answer given."}
            elif s["i"] in mg:
                g = mg[s["i"]]
            else:
                sc = local_short_score(s["given"], s["q"]["answer"])
                g = {"score": sc, "feedback": "Matched against the model answer." if sc >= 0.6 else "Compare with the model answer."}
            r.update(score=round(g["score"], 2), correct=g["score"] >= 0.6, feedback=g["feedback"])
    d = _today(today)
    xp = XP_QUIZ_DONE
    made = 0
    for q, r in zip(qs, results):
        xp += round((XP_MC if q["type"] == "mc" else XP_SHORT) * r["score"])
        if not r["correct"]:
            back = r["answer"] + (f"\n\n{r['feedback']}" if r["feedback"] else "") + f"\n\n— {q['cite']['title']}, p. {q['cite']['page']}"
            front = q["question"] + ("\n" + "\n".join(f"{chr(65 + j)}. {c}" for j, c in enumerate(q["choices"])) if q["type"] == "mc" else "")
            if add_card(conn, front, back, kind="missed", paper_id=q["cite"]["paper_id"], chunk_id=q["cite"]["chunk_id"],
                        page=q["cite"]["page"], source_key=f"quiz:{quiz_id}:{r['i']}", today=d):
                made += 1
    score = round(sum(r["score"] for r in results) / max(len(results), 1), 3)
    log(conn, "quiz", xp, f"quiz:{quiz_id}", {"score": score, "domain": row["domain"], "title": row["title"]}, today=d)
    done = check_quests(conn, today=d)
    out = {"quiz_id": quiz_id, "title": row["title"], "score": score, "correct": sum(r["correct"] for r in results),
           "total": len(results), "xp": xp, "cards_made": made, "graded_by": graded_by, "results": results, "quests_completed": done}
    conn.execute("UPDATE study_quizzes SET result_json = ?, score = ?, finished_at = ? WHERE id = ?",
                 (json.dumps(out, ensure_ascii=False), score, db._now_iso(), quiz_id))
    if db.get_meta(conn, "study.pending_quiz") == str(quiz_id):
        db.set_meta(conn, "study.pending_quiz", "")
    conn.commit()
    return out


# ---------------------------------------------------------------------------
# Quests and stats
# ---------------------------------------------------------------------------
def _focus_domain(conn: sqlite3.Connection, d: dt.date) -> str:
    try:
        doms = [r[0] for r in conn.execute(
            "SELECT p.domain, COUNT(*) n FROM paper_chunks c JOIN papers p ON p.id = c.paper_id GROUP BY p.domain ORDER BY n DESC")]
    except sqlite3.Error:
        doms = []
    pl = [x for x in doms if re.search(r"plasma|fusion", x or "", re.I)]
    if pl and d.toordinal() % 3 != 2:
        return pl[0]
    return doms[d.toordinal() % len(doms)] if doms else ""


def quests_for(conn: sqlite3.Connection, today: dt.date | None = None) -> list[dict[str, Any]]:
    """Today's quest list (fixed once generated for the day)."""
    ensure(conn)
    d = _today(today)
    key = f"study.quests.{d.isoformat()}"
    raw = db.get_meta(conn, key)
    if raw:
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            pass
    due = due_count(conn, today=d)
    n_rev = 10 if due >= 10 else max(3, due) if due else 5
    dom = _focus_domain(conn, d)
    qs = [{"id": "review", "text": f"Review {n_rev} cards", "kind": "review", "target": n_rev},
          {"id": "quiz", "text": f"Quiz on one {dom.lower() or 'library'} {'paper' if dom else 'work'}".replace("  ", " "),
           "kind": "quiz", "target": 1, "domain": dom}]
    try:  # r2-library: on odd days the quiz quest is a course shelf (course name is stored as the quiz domain)
        import atelier_courses

        cc = atelier_courses.course_of_day(conn, d.toordinal() // 2) if d.toordinal() % 2 else None
        if cc:
            qs[1] = {"id": "quiz", "text": f"Quiz on {cc['name']}", "kind": "quiz", "target": 1, "domain": cc["name"], "course": cc["slug"]}
    except Exception:
        pass
    bonus = [{"id": "ace", "text": "Score 80% or better on a quiz", "kind": "ace", "target": 1},
             {"id": "cards", "text": "Turn 3 highlights or notes into cards", "kind": "cards", "target": 3},
             {"id": "clear", "text": "Clear every card due today", "kind": "clear", "target": 1}]
    qs.append(bonus[d.toordinal() % len(bonus)])
    db.set_meta(conn, key, json.dumps(qs))
    return qs


def _quest_progress(conn: sqlite3.Connection, q: dict[str, Any], d: dt.date) -> int:
    day = d.isoformat()
    rows = conn.execute("SELECT kind, detail FROM study_log WHERE day = ?", (day,)).fetchall()
    k = q["kind"]
    if k == "review":
        return sum(1 for r in rows if r["kind"] == "review")
    if k == "cards":
        return sum(int((json.loads(r["detail"] or "{}") or {}).get("made", 0)) for r in rows if r["kind"] == "cards")
    quiz = [json.loads(r["detail"] or "{}") for r in rows if r["kind"] == "quiz"]
    if k == "quiz":
        dom = (q.get("domain") or "").lower()
        return sum(1 for x in quiz if not dom or dom in str(x.get("domain") or "").lower())
    if k == "ace":
        return sum(1 for x in quiz if float(x.get("score") or 0) >= 0.8)
    if k == "clear":
        reviewed = any(r["kind"] == "review" for r in rows)
        return 1 if reviewed and due_count(conn, today=d) == 0 else 0
    return 0


def check_quests(conn: sqlite3.Connection, today: dt.date | None = None) -> list[str]:
    """Award XP once for each of today's quests that is now complete. Returns newly completed quest texts."""
    d = _today(today)
    done_ids = {r[0] for r in conn.execute("SELECT ref FROM study_log WHERE day = ? AND kind = 'quest'", (d.isoformat(),))}
    new = []
    for q in quests_for(conn, today=d):
        ref = f"quest:{q['id']}"
        if ref not in done_ids and _quest_progress(conn, q, d) >= q["target"]:
            log(conn, "quest", XP_QUEST, ref, {"text": q["text"]}, today=d)
            new.append(q["text"])
    return new


def stats(conn: sqlite3.Connection, today: dt.date | None = None) -> dict[str, Any]:
    ensure(conn)
    d = _today(today)
    xp = conn.execute("SELECT COALESCE(SUM(xp), 0) FROM study_log").fetchone()[0]
    days = {r[0] for r in conn.execute("SELECT DISTINCT day FROM study_log WHERE kind IN ('review', 'quiz', 'cards', 'explain', 'session')")}
    done = {r[0] for r in conn.execute("SELECT ref FROM study_log WHERE day = ? AND kind = 'quest'", (d.isoformat(),))}
    quests = [{**q, "progress": min(q["target"], _quest_progress(conn, q, d)), "done": f"quest:{q['id']}" in done, "xp": XP_QUEST}
              for q in quests_for(conn, today=d)]
    today_rows = conn.execute("SELECT kind, xp FROM study_log WHERE day = ?", (d.isoformat(),)).fetchall()
    total = conn.execute("SELECT COUNT(*) FROM study_cards WHERE status = 'active'").fetchone()[0]
    taken = conn.execute("SELECT COUNT(*) FROM study_log WHERE kind = 'quiz'").fetchone()[0]
    streak = streak_from_days(days, d)
    try:
        bs = max(int(db.get_meta(conn, "study.best_streak") or 0), streak)
        if str(bs) != db.get_meta(conn, "study.best_streak"):
            db.set_meta(conn, "study.best_streak", str(bs))
            conn.commit()
    except (ValueError, sqlite3.Error):
        bs = streak
    return {**level_info(int(xp)), "streak": streak, "best_streak": bs, "due": due_count(conn, today=d), "cards": total,
            "quizzes_taken": taken, "today": {"xp": sum(r["xp"] for r in today_rows),
                                             "reviews": sum(1 for r in today_rows if r["kind"] == "review"),
                                             "quizzes": sum(1 for r in today_rows if r["kind"] == "quiz")},
            "quests": quests}


def get_quiz(conn: sqlite3.Connection, quiz_id: int) -> dict[str, Any] | None:
    """An unfinished quiz's public questions (no answers), or None."""
    ensure(conn)
    r = conn.execute("SELECT * FROM study_quizzes WHERE id = ? AND finished_at IS NULL", (quiz_id,)).fetchone()
    if not r:
        return None
    qs = json.loads(r["questions_json"] or "[]")
    return {"quiz_id": r["id"], "title": r["title"], "domain": r["domain"], "questions": [public_question(q, i) for i, q in enumerate(qs)]}


def recent_quizzes(conn: sqlite3.Connection, limit: int = 8) -> list[dict[str, Any]]:
    ensure(conn)
    return [dict(r) for r in conn.execute(
        "SELECT id, title, domain, score, created_at, finished_at FROM study_quizzes WHERE finished_at IS NOT NULL "
        "ORDER BY id DESC LIMIT ?", (limit,))]


def brief_line(conn: sqlite3.Connection, today: dt.date | None = None) -> str:
    """One line for the morning brief: cards due, streak, open quests (+ where to resume reading, new arXiv picks)."""
    base = _study_brief(conn, today)
    extra = []
    try:  # r2-library: reading trail + new on arXiv (cached; refreshed in the background, never blocks the brief)
        import atelier_arxiv_new
        import atelier_reader

        if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'reading_trail'").fetchone():
            extra.append(atelier_reader.brief_line(conn))
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'arxiv_new'").fetchone():
            extra.append(atelier_arxiv_new.brief_line(conn))
        if today is None:
            atelier_arxiv_new.maybe_refresh_async(conn)
    except Exception:
        pass
    extra = [e[0].upper() + e[1:] + "." for e in extra if e]
    return " ".join([base] + extra if base else extra)


def _study_brief(conn: sqlite3.Connection, today: dt.date | None = None) -> str:
    try:
        s = stats(conn, today=today)
    except sqlite3.Error:
        return ""
    if not s["due"] and not s["cards"] and not s["xp"]:
        return ""
    parts = [f"{s['due']} review card{'s' * (s['due'] != 1)} due" if s["due"] else "no cards due"]
    if s["streak"]:
        parts.append(f"{s['streak']}-day streak")
    parts.append(f"level {s['level']} {s['title']}")
    open_q = [q["text"] for q in s["quests"] if not q["done"]]
    if open_q:
        parts.append("quests: " + "; ".join(open_q[:3]))
    return ", ".join(parts) + "."


def _set_section(content: str, heading: str, body: str) -> str:
    block = f"## {heading}\n{body.rstrip()}\n\n"
    pat = re.compile(rf"^##\s+{heading}\s*$.*?(?=^##\s|\Z)", re.M | re.S | re.I)
    if pat.search(content or ""):
        return pat.sub(lambda _m: block, content, count=1)
    return (content or "").rstrip() + "\n\n" + block


def daily_section(conn: sqlite3.Connection, today: dt.date | None = None) -> str:
    s = stats(conn, today=today)
    lines = [f"- Level {s['level']} · {s['title']} · {s['xp']} XP ({s['today']['xp']} today) · streak {s['streak']}",
             f"- Reviews {s['today']['reviews']} · quizzes {s['today']['quizzes']} · {s['due']} cards still due"]
    lines += [f"- [{'x' if q['done'] else ' '}] {q['text']} ({q['progress']}/{q['target']})" for q in s["quests"]]
    return "\n".join(lines)


def sync_daily_note(conn: sqlite3.Connection) -> bool:
    """Write a '## Study' section into today's daily note."""
    try:
        import jarvis_engine as je

        note = je.ensure_daily_note(conn)
        je.save_vault_note(conn, note["rel_path"], _set_section(note.get("content") or "", "Study", daily_section(conn)))
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# HTTP API (wired from server.py)
# ---------------------------------------------------------------------------
def _int(v: Any, d: int = 0) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return d


def api_get(conn: sqlite3.Connection, path: str, qs: dict[str, list[str]]) -> tuple[dict[str, Any], int]:
    q1 = lambda k, d="": (qs.get(k) or [d])[0]  # noqa: E731
    if path == "/api/study/stats":
        return {**stats(conn), "recent": recent_quizzes(conn)}, 200
    if path == "/api/study/quiz":
        qid = _int(q1("id")) or _int(db.get_meta(conn, "study.pending_quiz"))
        q = get_quiz(conn, qid) if qid else None
        return (q, 200) if q else ({"error": "no open quiz"}, 404)
    if path == "/api/study/due":
        cs = cards_due(conn, limit=_int(q1("limit", "20"), 20), course=q1("course"))
        try:
            import atelier_fsrs

            d0 = _today()
            for c in cs:
                c["preview"] = atelier_fsrs.card_preview(conn, c, d0)
        except Exception:
            pass
        return {"cards": cs, "due": due_count(conn)}, 200
    if path == "/api/study/scopes":
        rows = conn.execute("SELECT p.id, p.title, p.domain, p.resource_type, COUNT(c.id) n FROM papers p JOIN paper_chunks c ON c.paper_id = p.id "
                            "GROUP BY p.id ORDER BY p.domain, p.title").fetchall()
        return {"works": [dict(r) for r in rows], "domains": sorted({r["domain"] for r in rows if r["domain"]})}, 200
    return {"error": "Not found"}, 404


def api_post(conn: sqlite3.Connection, path: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
    try:
        if path == "/api/study/quiz":
            q = generate_quiz(conn, paper_id=_int(body.get("paper_id")), topic=str(body.get("topic") or ""),
                              domain=str(body.get("domain") or ""), n=_int(body.get("n"), 4), course=str(body.get("course") or ""))
            db.set_meta(conn, "study.pending_quiz", str(q["quiz_id"]))
            conn.commit()
            return q, 200
        if path == "/api/study/grade":
            out = grade_quiz(conn, _int(body.get("quiz_id")), body.get("answers") or {})
            sync_daily_note(conn)
            return out, 200
        if path == "/api/study/review":
            out = review(conn, _int(body.get("card_id")), _int(body.get("grade"), 4), rating=_int(body.get("rating")) or None)
            if out["quests_completed"] or due_count(conn) == 0:
                sync_daily_note(conn)
            return out, 200
        if path == "/api/study/import-notes":
            out = import_notes(conn, paper_id=_int(body.get("paper_id")))
            return out, 200
        if path == "/api/study/card":
            cid = add_card(conn, str(body.get("front") or ""), str(body.get("back") or ""), kind="manual",
                           paper_id=_int(body.get("paper_id")) or None, page=_int(body.get("page")) or None)
            if cid:
                log(conn, "cards", XP_CARD, f"card:{cid}", {"made": 1})
                check_quests(conn)
            conn.commit()
            return ({"card_id": cid}, 201) if cid else ({"error": "front is required"}, 400)
        if path == "/api/study/retire":
            return {"retired": retire_card(conn, _int(body.get("card_id")))}, 200
    except StudyError as e:
        return {"error": str(e)}, 400
    return {"error": "Not found"}, 404


# ---------------------------------------------------------------------------
# Agent tools
# ---------------------------------------------------------------------------
try:
    from atelier_tools import _i as _ti, _s as _ts, tool as _tool
except Exception:
    _tool = None

if _tool:
    @_tool("start_quiz", "Start a NOVA study quiz from the user's library (multiple choice + short answer, each citing its page). "
           "Give a paper_id, or a topic to search, or a domain. Opens the Study view so the user can answer.",
           {"paper_id": _ti("Paper or textbook id"), "topic": _ts("Topic to quiz on, e.g. 'tokamak confinement'"),
            "domain": _ts("Library domain, e.g. 'Plasma Physics'"), "n": _ti("Number of questions (default 4)"),
            "course": _ts("Course shelf, e.g. 'Calc III', 'Orgo' (quiz only that course's works)")})
    def t_start_quiz(conn, paper_id: int = 0, topic: str = "", domain: str = "", n: int = 4, course: str = "") -> dict:
        q = generate_quiz(conn, paper_id=paper_id, topic=topic, domain=domain, n=n, course=course)
        db.set_meta(conn, "study.pending_quiz", str(q["quiz_id"]))
        conn.commit()
        lines = [f"{x['i'] + 1}. {x['question']}" for x in q["questions"]]
        return {"result": {"quiz_id": q["quiz_id"], "title": q["title"], "questions": lines,
                           "note": "The quiz is open in the Study view; the user answers there. Don't reveal answers."},
                "summary": f"quiz #{q['quiz_id']} · {len(lines)} questions",
                "ui_actions": [{"type": "open_room", "room": "study"}]}

    @_tool("cards_due", "List NOVA review cards due today (spaced repetition) and how many are due.",
           {"limit": _ti("Max cards to list (default 5)")})
    def t_cards_due(conn, limit: int = 5) -> dict:
        cs = cards_due(conn, limit=max(1, min(limit, 20)))
        n = due_count(conn)
        return {"result": {"due": n, "cards": [{"id": c["id"], "front": c["front"][:200], "source": c.get("title") or ""} for c in cs]},
                "summary": f"{n} due"}

    @_tool("study_stats", "NOVA study progress: XP, level and title, streak, cards due and today's quests.")
    def t_study_stats(conn) -> dict:
        s = stats(conn)
        return {"result": {k: s[k] for k in ("level", "title", "xp", "next_level_xp", "streak", "best_streak", "due", "cards", "today")}
                | {"quests": [f"{'✓' if q['done'] else '○'} {q['text']} ({q['progress']}/{q['target']})" for q in s["quests"]]},
                "summary": f"level {s['level']} · {s['due']} due"}

    # --- r2-library: pinned answers, course shelves, decks, explain-back, math, sessions, trail, arXiv ---
    try:
        import atelier_lib2

        atelier_lib2.register(_tool, _ti, _ts)
    except Exception:
        pass
