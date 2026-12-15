"""Learn from me: thumbs up / down and "no, I meant…" corrections saved as training examples in the same
messages+meta JSONL format scripts/export_training.py writes, plus a weekly before/after answer eval."""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable

import db

SYSTEM = "You are Atelier, Sebastian's research archivist and chief of staff. Calm, precise, brief."
CORRECTION = re.compile(r"^\s*(?:no|nope|not quite|wrong)[,.!]?\s+(?:i meant|i mean|what i meant(?: was)?|i was asking(?: about)?)\s+(.+)", re.I | re.S)
_SCHEMA = """CREATE TABLE IF NOT EXISTS answer_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, verdict TEXT NOT NULL CHECK (verdict IN ('up', 'down')),
    question TEXT NOT NULL, answer TEXT NOT NULL, correction TEXT NOT NULL DEFAULT '', better_answer TEXT NOT NULL DEFAULT '',
    session_id INTEGER, message_id INTEGER, source TEXT NOT NULL DEFAULT 'ui', exported INTEGER NOT NULL DEFAULT 0,
    UNIQUE (message_id, source))"""


def ensure(conn: sqlite3.Connection) -> None:
    conn.execute(_SCHEMA)


def _clip(s: Any, n: int = 6000) -> str:
    return str(s or "").strip()[:n]


def record(conn: sqlite3.Connection, verdict: str, question: str, answer: str, *, correction: str = "", better_answer: str = "",
           session_id: int | None = None, message_id: int | None = None, source: str = "ui") -> dict[str, Any]:
    ensure(conn)
    v = "up" if str(verdict).lower() in ("up", "good", "1", "true", "yes", "+") else "down"
    if not _clip(question) or not _clip(answer):
        raise ValueError("question and answer are required")
    m = CORRECTION.match(correction or "")
    corr = _clip(m.group(1) if m else correction, 1000)
    conn.execute("INSERT INTO answer_feedback (ts, verdict, question, answer, correction, better_answer, session_id, message_id, source) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(message_id, source) DO UPDATE SET verdict = excluded.verdict, "
                 "correction = excluded.correction, better_answer = excluded.better_answer, exported = 0",
                 (db._now_iso(), v, _clip(question), _clip(answer), corr, _clip(better_answer), session_id, message_id, source))
    conn.commit()
    return {"verdict": v, "correction": corr}


def from_chat(conn: sqlite3.Connection) -> int:
    """Find "no, I meant …" turns in past chats: the answer before it is a thumbs-down with that correction, and the
    reply after it (to the clarified request) is the better answer. Idempotent."""
    ensure(conn)
    try:
        rows = conn.execute("SELECT id, session_id, role, content FROM jarvis_messages ORDER BY session_id, id").fetchall()
    except sqlite3.Error:
        return 0
    n = 0
    for i in range(2, len(rows)):
        u = rows[i]
        if u["role"] != "user":
            continue
        m = CORRECTION.match(u["content"] or "")
        q, a = rows[i - 2], rows[i - 1]
        if not m or q["role"] != "user" or a["role"] != "assistant" or not (q["session_id"] == a["session_id"] == u["session_id"]):
            continue
        nxt = rows[i + 1] if i + 1 < len(rows) else None
        better = nxt["content"] if nxt is not None and nxt["role"] == "assistant" and nxt["session_id"] == u["session_id"] else ""
        cur = conn.execute("INSERT OR IGNORE INTO answer_feedback (ts, verdict, question, answer, correction, better_answer, session_id, "
                           "message_id, source) VALUES (?, 'down', ?, ?, ?, ?, ?, ?, 'chat')",
                           (db._now_iso(), _clip(q["content"]), _clip(a["content"]), _clip(m.group(1), 1000), _clip(better),
                            u["session_id"], a["id"]))
        n += cur.rowcount
    conn.commit()
    return n


def examples(conn: sqlite3.Connection) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(sft records, preference pairs). Ups train as-is; a down with a better answer trains on the better answer
    (with the clarified request appended) and also yields a chosen/rejected pair."""
    ensure(conn)
    sft, pairs = [], []
    for r in conn.execute("SELECT * FROM answer_feedback ORDER BY id"):
        meta = {"chunk_id": f"fb{r['id']}", "paper_id": None, "license": "feedback", "verdict": r["verdict"]}
        if r["verdict"] == "up":
            sft.append({"messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": r["question"]},
                                     {"role": "assistant", "content": r["answer"]}], "meta": meta | {"kind": "feedback-good"}})
            continue
        user = r["question"] + (f"\n\n(I mean: {r['correction']})" if r["correction"] else "")
        if r["better_answer"]:
            sft.append({"messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user},
                                     {"role": "assistant", "content": r["better_answer"]}], "meta": meta | {"kind": "feedback-correction"}})
            pairs.append({"prompt": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": r["question"]}],
                          "chosen": r["better_answer"], "rejected": r["answer"], "meta": meta | {"kind": "preference"}})
    return sft, pairs


def export(conn: sqlite3.Connection, out_dir: Path | None = None) -> dict[str, Any]:
    """Write training/data/feedback.train.jsonl (+ feedback.pairs.jsonl). Rewritten whole each time (small)."""
    out = Path(out_dir or (db.ROOT_DIR / "training" / "data"))
    out.mkdir(parents=True, exist_ok=True)
    from_chat(conn)
    sft, pairs = examples(conn)
    (out / "feedback.train.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in sft), encoding="utf-8")
    (out / "feedback.pairs.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in pairs), encoding="utf-8")
    conn.execute("UPDATE answer_feedback SET exported = 1")
    conn.commit()
    return {"sft": len(sft), "pairs": len(pairs), "dir": str(out)}


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    ensure(conn)
    r = conn.execute("SELECT SUM(verdict = 'up'), SUM(verdict = 'down'), SUM(correction != '' OR better_answer != ''), SUM(exported = 0) FROM answer_feedback").fetchone()
    return {"up": r[0] or 0, "down": r[1] or 0, "corrected": r[2] or 0, "new": r[3] or 0}


# ---------------------------------------------------------------------------
# Weekly before/after eval (scripts/eval_answers.py, same 40 questions every week)
# ---------------------------------------------------------------------------
Runner = Callable[[list[str]], int]


def _run(args: list[str]) -> int:
    return subprocess.run([sys.executable, *args], cwd=str(db.ROOT_DIR), capture_output=True, timeout=3 * 3600).returncode


def weekly_eval_due(conn: sqlite3.Connection, today: dt.date | None = None) -> bool:
    last = db.get_meta(conn, "feedback.eval_last") or ""
    d = today or dt.date.today()
    try:
        return (d - dt.date.fromisoformat(last)).days >= 7
    except ValueError:
        return True


def run_weekly_eval(conn: sqlite3.Connection, *, today: dt.date | None = None, runner: Runner | None = None, force: bool = False) -> dict[str, Any]:
    """Run the fixed answer eval, then compare with last week's run. Needs the brain online; frozen builds skip it."""
    if getattr(sys, "frozen", False) and runner is None:
        return {"ran": False, "why": "the installed app can't run scripts; run scripts/eval_answers.py from a source checkout"}
    d = today or dt.date.today()
    if not force and not weekly_eval_due(conn, d):
        return {"ran": False, "why": "already ran this week"}
    runs = db.ROOT_DIR / "runs" / "weekly"
    out = runs / f"answers-{d.isoformat()}.json"
    script = str(db.ROOT_DIR / "scripts" / "eval_answers.py")
    code = (runner or _run)([script, "--n", "40", "--seed", "13", "--label", f"week {d.isoformat()}", "--out", str(out)])
    db.set_meta(conn, "feedback.eval_last", d.isoformat())
    conn.commit()
    if code != 0 or not out.is_file():
        return {"ran": True, "ok": False, "why": "eval script failed (is the brain online?)", "code": code}
    cur = json.loads(out.read_text(encoding="utf-8")).get("summary", {})
    prev = sorted(p for p in runs.glob("answers-*.json") if p != out)
    before = json.loads(prev[-1].read_text(encoding="utf-8")).get("summary", {}) if prev else {}
    keys = ("cited_gold", "gold_in_context", "cite_valid_lib", "latency_p50")
    delta = {k: round((cur.get(k) or 0) - (before.get(k) or 0), 3) for k in keys if k in cur and k in before}
    res = {"ran": True, "ok": True, "file": str(out), "after": {k: cur.get(k) for k in keys}, "before": {k: before.get(k) for k in keys},
           "delta": delta, "feedback": counts(conn)}
    db.set_meta(conn, "feedback.eval_result", json.dumps(res))
    conn.commit()
    return res


def maybe_weekly_eval_async() -> bool:
    """Start the weekly eval in the background if it's due (call from a timer). Returns True if started."""
    try:
        with db.get_connection() as c:
            if not weekly_eval_due(c):
                return False
    except Exception:
        return False

    def go() -> None:
        try:
            with db.get_connection() as c:
                run_weekly_eval(c)
        except Exception:
            pass

    threading.Thread(target=go, daemon=True, name="atelier-weekly-eval").start()
    return True
