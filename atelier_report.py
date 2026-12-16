"""Sunday report card (#31): what she did this week, what failed, how fast the brain was, what she remembered.

Built from what's already stored (chats, tool events, memories, reminders, study log, crash/error logs, the privacy
counters). Saved as a vault note under Reports/ so the history stays readable in Obsidian.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import statistics
from collections import Counter
from typing import Any

import db

REPORT_DIR = "Reports"


def _parse(ts: str) -> dt.datetime | None:
    try:
        d = dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def _q(conn: sqlite3.Connection, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
    try:
        return conn.execute(sql, args).fetchall()
    except sqlite3.Error:
        return []


def week_bounds(now: dt.datetime | None = None) -> tuple[dt.datetime, dt.datetime]:
    now = now or dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=dt.timezone.utc)
    return now - dt.timedelta(days=7), now


def latencies(rows: list[sqlite3.Row]) -> list[float]:
    """Seconds from each user message to the next assistant message in the same session."""
    last_user: dict[int, dt.datetime] = {}
    out: list[float] = []
    for r in rows:
        t = _parse(r["created_at"])
        if t is None:
            continue
        sid = int(r["session_id"])
        if r["role"] == "user":
            last_user[sid] = t
        elif r["role"] == "assistant" and sid in last_user:
            s = (t - last_user.pop(sid)).total_seconds()
            if 0 <= s < 600:
                out.append(s)
    return out


def build(conn: sqlite3.Connection, now: dt.datetime | None = None, log_dir: Any = None) -> dict[str, Any]:
    start, end = week_bounds(now)
    s_iso, e_iso = start.replace(microsecond=0).isoformat(), end.replace(microsecond=0).isoformat()
    msgs = _q(conn, "SELECT session_id, role, content, meta_json, created_at FROM jarvis_messages WHERE created_at >= ? AND created_at <= ? ORDER BY id",
              (s_iso, e_iso))
    user_n = sum(1 for m in msgs if m["role"] == "user")
    sessions = len({m["session_id"] for m in msgs})
    tools: Counter[str] = Counter()
    failed_tools: Counter[str] = Counter()
    skills: Counter[str] = Counter()
    for m in msgs:
        if m["role"] != "assistant":
            continue
        try:
            meta = json.loads(m["meta_json"] or "{}")
        except ValueError:
            meta = {}
        mode = str(meta.get("mode") or "")
        if mode.startswith("skill:"):
            skills[mode[6:]] += 1
        for te in meta.get("tool_events") or []:
            if not isinstance(te, dict):
                continue
            name = str(te.get("tool") or "?")
            tools[name] += 1
            if te.get("status") not in ("ok", "done", None) or te.get("ok") is False:
                failed_tools[name] += 1
    lat = latencies(msgs)
    speed: dict[str, Any] = {"replies": len(lat)}
    if lat:
        lat.sort()
        speed.update(median_s=round(statistics.median(lat), 1), p90_s=round(lat[min(len(lat) - 1, int(len(lat) * 0.9))], 1),
                     slowest_s=round(lat[-1], 1))

    facts = _q(conn, "SELECT id, content, category, due_at FROM jarvis_memory WHERE created_at >= ? AND category != 'reminder' AND status = 'active' ORDER BY id",
               (s_iso,))
    eps = _q(conn, "SELECT id, summary FROM memory_episodes WHERE status = 'active' AND updated_at >= ? AND summary != '' ORDER BY id", (s_iso,))
    reminders = _q(conn, "SELECT COUNT(*) AS n FROM companion_schedule WHERE fired_ts >= ?", (start.timestamp(),))
    notes = _q(conn, "SELECT COUNT(*) AS n FROM vault_docs WHERE updated_at >= ?", (s_iso,))
    papers = _q(conn, "SELECT COUNT(*) AS n FROM papers WHERE created_at >= ?", (s_iso,))
    study = _q(conn, "SELECT kind, COUNT(*) AS n, SUM(xp) AS xp FROM study_log WHERE ts >= ? GROUP BY kind", (s_iso,))

    import atelier_doctor

    errs = atelier_doctor.recent_errors(n=20, days=7, log_dir=log_dir)
    try:
        import atelier_privacy

        blocked = dict(atelier_privacy.BLOCKED)
    except Exception:
        blocked = {}
    upcoming: list[dict[str, Any]] = []
    try:
        import atelier_memory

        upcoming = atelier_memory.upcoming(conn, days=14, today=end.date())
        queued = atelier_memory.queue_count(conn)
    except Exception:
        queued = 0

    did = {
        "chats": sessions, "messages": user_n, "tools": dict(tools.most_common(8)), "skills": dict(skills.most_common(6)),
        "reminders_fired": int(reminders[0]["n"]) if reminders else 0, "notes_touched": int(notes[0]["n"]) if notes else 0,
        "papers_added": int(papers[0]["n"]) if papers else 0,
        "study": {r["kind"]: {"n": int(r["n"]), "xp": int(r["xp"] or 0)} for r in study},
    }
    failed = {"tools": dict(failed_tools), "crashes": errs["crashes"], "errors": errs["errors"][:8], "blocked_by_local_only": blocked}
    remembered = {"facts": [dict(f) for f in facts], "summaries": [dict(e) for e in eps], "upcoming": upcoming, "waiting_to_summarise": queued}
    rep = {"week_start": start.date().isoformat(), "week_end": end.date().isoformat(), "did": did, "failed": failed, "speed": speed,
           "remembered": remembered}
    rep["text"] = render(rep)
    return rep


def _grade(rep: dict[str, Any]) -> str:
    bad = len(rep["failed"]["crashes"]) * 3 + sum(rep["failed"]["tools"].values()) + len(rep["failed"]["errors"])
    med = rep["speed"].get("median_s")
    if med and med > 20:
        bad += 3
    return "A" if bad == 0 else "B" if bad <= 3 else "C" if bad <= 8 else "D"


def render(rep: dict[str, Any]) -> str:
    d, f, sp, r = rep["did"], rep["failed"], rep["speed"], rep["remembered"]
    lines = [f"# Week of {rep['week_start']}", "", f"Grade: **{_grade(rep)}**", "", "## What I did"]
    lines.append(f"- {d['messages']} messages across {d['chats']} chats.")
    if d["tools"]:
        lines.append("- Tools: " + ", ".join(f"{k} ×{v}" for k, v in d["tools"].items()) + ".")
    if d["reminders_fired"]:
        lines.append(f"- {d['reminders_fired']} reminders went off.")
    if d["notes_touched"]:
        lines.append(f"- {d['notes_touched']} notes written or changed.")
    if d["papers_added"]:
        lines.append(f"- {d['papers_added']} works added to the library.")
    for k, v in d["study"].items():
        lines.append(f"- Study, {k}: {v['n']} ({v['xp']} XP).")
    lines += ["", "## What went wrong"]
    wrong = 0
    for k, v in f["tools"].items():
        lines.append(f"- {k} failed {v} time{'s' if v != 1 else ''}.")
        wrong += 1
    for c in f["crashes"][:3]:
        lines.append(f"- Crash on {c['at'][:10]}: {c['error'][:160]}")
        wrong += 1
    if f["errors"]:
        lines.append(f"- {len(f['errors'])} errors in the log (Doctor shows them).")
        wrong += 1
    if f["blocked_by_local_only"]:
        lines.append("- Local-only mode blocked: " + ", ".join(f"{k} ×{v}" for k, v in f["blocked_by_local_only"].items()) + ".")
    if not wrong:
        lines.append("- Nothing broke.")
    lines += ["", "## Brain speed"]
    if sp.get("replies"):
        lines.append(f"- Typical reply: {sp['median_s']} s; slow ones: {sp['p90_s']} s; slowest: {sp['slowest_s']} s ({sp['replies']} replies).")
        if sp["median_s"] > 20:
            lines.append("- That's slow. Open Doctor → Why is she slow? for the cause.")
    else:
        lines.append("- No replies to time this week.")
    lines += ["", "## What I remembered"]
    for x in r["facts"][:12]:
        lines.append(f"- {x['content']}")
    for x in r["summaries"][:5]:
        lines.append(f"- (chat) {x['summary']}")
    if not r["facts"] and not r["summaries"]:
        lines.append("- Nothing new.")
    if r["waiting_to_summarise"]:
        lines.append(f"- {r['waiting_to_summarise']} chats wait to be summarised until the brain is back.")
    if r["upcoming"]:
        lines += ["", "## Coming up"]
        for u in r["upcoming"][:8]:
            lines.append(f"- {u['date']} (in {u['days']} days): {u['text']}")
    return "\n".join(lines) + "\n"


def save_note(conn: sqlite3.Connection, rep: dict[str, Any]) -> str:
    import jarvis_engine as je

    rel = f"{REPORT_DIR}/Week of {rep['week_start']}.md"
    je.save_vault_note(conn, rel, rep["text"])
    return rel


def due(conn: sqlite3.Connection, now: dt.datetime | None = None) -> bool:
    """Sunday from 18:00 (local time), once per ISO week."""
    now = now or dt.datetime.now()
    if now.weekday() != 6 or now.hour < 18:
        return False
    wk = f"{now.isocalendar()[0]}-W{now.isocalendar()[1]:02d}"
    try:
        return db.get_meta(conn, "report.last", "") != wk
    except sqlite3.Error:
        return False


def mark_sent(conn: sqlite3.Connection, now: dt.datetime | None = None) -> None:
    now = now or dt.datetime.now()
    db.set_meta(conn, "report.last", f"{now.isocalendar()[0]}-W{now.isocalendar()[1]:02d}")
    conn.commit()
