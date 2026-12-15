"""About me (#27): a Me note the brain always reads, plus one get-to-know-you question a day for the first week.

Answers become *suggested* facts; nothing reaches the Me note until the user approves (and can edit) it.
"""

from __future__ import annotations

import datetime as dt
import re
import sqlite3
from pathlib import Path
from typing import Any

import atelier_secrets
import db

ME_REL = "Me.md"
FACTS_HEAD = "## Facts"
MAX_BRAIN_CHARS = 1400
TEMPLATE = f"""# Me

Atelier reads this note before every reply. Write what you'd like her to always know: how to talk to you, what you're
working toward, what to avoid. Keep passwords and ID numbers out of it.

## About me
-

{FACTS_HEAD}
"""

QUESTIONS: tuple[dict[str, str], ...] = (
    {"id": "call", "q": "What should I call you, and how do you like to be talked to (short and direct, or more chatty)?",
     "fact": "How to talk to the user: {a}"},
    {"id": "goal", "q": "What are you working toward right now, this term or this year?", "fact": "Working toward: {a}"},
    {"id": "study", "q": "When do you study best: mornings, afternoons or late at night?", "fact": "Studies best: {a}"},
    {"id": "project", "q": "What's one project you're excited about at the moment?", "fact": "Excited about: {a}"},
    {"id": "shaky", "q": "Which class or topic feels shakiest right now?", "fact": "Wants extra help with: {a}"},
    {"id": "unwind", "q": "What do you do to unwind?", "fact": "Unwinds by: {a}"},
    {"id": "avoid", "q": "Is there anything I should never bring up or do?", "fact": "Never: {a}"},
)
FIRST_WEEK = 7

SCHEMA = """
CREATE TABLE IF NOT EXISTS me_suggestions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question_id TEXT NOT NULL DEFAULT '',
    answer TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL
);
"""


def ensure(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def path() -> Path:
    return db.VAULT_DIR / ME_REL


# ---------------------------------------------------------------------------
# The note
# ---------------------------------------------------------------------------
def read() -> str:
    p = path()
    try:
        return p.read_text(encoding="utf-8")
    except OSError:
        return ""


def save(conn: sqlite3.Connection, text: str) -> dict[str, Any]:
    text = (text or "").replace("\r\n", "\n")
    if len(text) > 20000:
        raise ValueError("The Me note is too long (20,000 characters max).")
    import jarvis_engine as je

    try:
        je.save_vault_note(conn, ME_REL, text)
    except Exception:
        p = path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    _CACHE["mtime"] = None
    return {"ok": True, "text": read(), "brain": brain_lines()}


def ensure_note(conn: sqlite3.Connection) -> str:
    if not path().is_file():
        save(conn, TEMPLATE)
    return read()


_CACHE: dict[str, Any] = {"mtime": None, "lines": []}
_SKIP = re.compile(r"^(atelier reads this note|write what you'd like|working toward, what to avoid|keep passwords)", re.I)


def note_lines(text: str) -> list[str]:
    out: list[str] = []
    for raw in (text or "").splitlines():
        ln = raw.strip()
        if not ln or ln.startswith("#") or _SKIP.match(ln):
            continue
        ln = re.sub(r"^[-*+]\s*(\[[ xX]\]\s*)?", "", ln).strip()
        if len(ln) < 2:
            continue
        out.append(ln)
    return out


def brain_lines() -> list[str]:
    """Lines the brain always gets (scrubbed, capped). Cached on the file's mtime so every reply stays cheap."""
    p = path()
    try:
        m = p.stat().st_mtime
    except OSError:
        return []
    if m != _CACHE["mtime"]:
        lines = note_lines(read())
        out, used = [], 0
        for ln in lines:
            ln = atelier_secrets.scrub(ln)
            if used + len(ln) > MAX_BRAIN_CHARS:
                break
            out.append(ln)
            used += len(ln)
        _CACHE.update(mtime=m, lines=[f"(From the user's Me note) {ln}" for ln in out])
    return list(_CACHE["lines"])


def add_fact(conn: sqlite3.Connection, fact: str) -> str:
    text = ensure_note(conn)
    line = f"- {fact.strip()}"
    if FACTS_HEAD in text:
        head, _, tail = text.partition(FACTS_HEAD)
        tail = tail.rstrip("\n")
        text = f"{head}{FACTS_HEAD}{tail}\n{line}\n"
    else:
        text = text.rstrip("\n") + f"\n\n{FACTS_HEAD}\n{line}\n"
    save(conn, text)
    return text


# ---------------------------------------------------------------------------
# Get-to-know-you week
# ---------------------------------------------------------------------------
def _meta(conn: sqlite3.Connection, k: str, default: str = "") -> str:
    try:
        return db.get_meta(conn, k, default)
    except sqlite3.Error:
        return default


def first_seen(conn: sqlite3.Connection, today: dt.date | None = None) -> dt.date:
    today = today or dt.date.today()
    v = _meta(conn, "me.first_seen")
    try:
        return dt.date.fromisoformat(v)
    except ValueError:
        db.set_meta(conn, "me.first_seen", today.isoformat())
        conn.commit()
        return today


def _done_ids(conn: sqlite3.Connection) -> list[str]:
    return [x for x in _meta(conn, "me.done").split(",") if x]


def due_question(conn: sqlite3.Connection, today: dt.date | None = None) -> dict[str, Any] | None:
    """Today's question during the first week, if one hasn't been answered or skipped today."""
    today = today or dt.date.today()
    day = (today - first_seen(conn, today)).days
    if day < 0 or day >= FIRST_WEEK or _meta(conn, "me.asked_on") == today.isoformat():
        return None
    done = _done_ids(conn)
    q = next((q for q in QUESTIONS if q["id"] not in done), None)
    if not q:
        return None
    return {"id": q["id"], "question": q["q"], "day": day + 1, "of": FIRST_WEEK}


def suggestion_text(qid: str, answer: str) -> str:
    q = next((x for x in QUESTIONS if x["id"] == qid), None)
    a = re.sub(r"\s+", " ", (answer or "")).strip().rstrip(".")
    return (q["fact"] if q else "{a}").format(a=a)[:300]


def answer(conn: sqlite3.Connection, qid: str, text: str, today: dt.date | None = None) -> dict[str, Any]:
    ensure(conn)
    if not any(q["id"] == qid for q in QUESTIONS):
        raise ValueError("Unknown question.")
    today = today or dt.date.today()
    done = _done_ids(conn)
    if qid not in done:
        done.append(qid)
    db.set_meta(conn, "me.done", ",".join(done))
    db.set_meta(conn, "me.asked_on", today.isoformat())
    out: dict[str, Any] = {"ok": True, "suggestion": None}
    a = (text or "").strip()
    if a:
        import atelier_memory

        sug = suggestion_text(qid, a)
        if not atelier_memory._safe_fact(sug):
            conn.commit()
            out["note"] = "That looked like a password or number, so I didn't suggest keeping it."
            return out
        cur = conn.execute("INSERT INTO me_suggestions (question_id, answer, text, created_at) VALUES (?, ?, ?, ?)",
                           (qid, a[:1000], sug, db._now_iso()))
        out["suggestion"] = {"id": int(cur.lastrowid), "text": sug}
    conn.commit()
    return out


def skip(conn: sqlite3.Connection, qid: str, today: dt.date | None = None) -> dict[str, Any]:
    return answer(conn, qid, "", today)


def suggest(conn: sqlite3.Connection, text: str, source: str = "") -> int:
    """Any part of Atelier can suggest a Me fact; it waits for approval."""
    ensure(conn)
    cur = conn.execute("INSERT INTO me_suggestions (question_id, answer, text, created_at) VALUES (?, ?, ?, ?)",
                       (source, "", text.strip()[:300], db._now_iso()))
    conn.commit()
    return int(cur.lastrowid)


def pending(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    ensure(conn)
    return [dict(r) for r in conn.execute("SELECT id, question_id, text, created_at FROM me_suggestions WHERE status = 'pending' ORDER BY id").fetchall()]


def decide(conn: sqlite3.Connection, sid: int, approve: bool, text: str | None = None) -> dict[str, Any]:
    ensure(conn)
    r = conn.execute("SELECT * FROM me_suggestions WHERE id = ? AND status = 'pending'", (sid,)).fetchone()
    if not r:
        raise ValueError("That suggestion was already handled.")
    if approve:
        t = re.sub(r"\s+", " ", (text if text is not None else r["text"]) or "").strip()
        if not t:
            raise ValueError("The fact is empty.")
        add_fact(conn, t)
        conn.execute("UPDATE me_suggestions SET status = 'approved', text = ? WHERE id = ?", (t, sid))
    else:
        conn.execute("UPDATE me_suggestions SET status = 'dismissed' WHERE id = ?", (sid,))
    conn.commit()
    return {"ok": True, "id": sid, "approved": approve}


def page(conn: sqlite3.Connection) -> dict[str, Any]:
    ensure(conn)
    return {"text": read() or TEMPLATE, "exists": path().is_file(), "question": due_question(conn), "pending": pending(conn),
            "brain": brain_lines(), "path": ME_REL}
