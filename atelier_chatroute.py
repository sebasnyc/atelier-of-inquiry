"""Everyday chat routing that works with the brain off: reminders listed and crossed off properly, exam dates per
course, quick notes into the vault, study progress / cards / sessions, timers left, maths to SymPy, offline small talk.

`install(skills)` puts these skills in front of the companion's regex table and drops the older reminder_done and
checkin entries they replace. Every skill returns None when the words aren't really for it, so routing falls through.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
from typing import Any, Callable

import atelier_scheduler as sched
import db


def _ac():
    import atelier_companion

    return atelier_companion


def _out(skill: str, reply: str, **kw: Any) -> dict[str, Any]:
    return _ac().Out(skill, reply, **kw)


def _je():
    import jarvis_engine

    return jarvis_engine


def _day(d: dt.date) -> str:
    return f"{d:%a}, {d:%b} {d.day}"


def _clock(t: dt.time) -> str:
    return dt.datetime.combine(dt.date.today(), t).strftime("%I:%M %p").lstrip("0").replace(":00 ", " ")


def _courses():
    import atelier_courses

    return atelier_courses


# ---------------------------------------------------------------------------
# Reminders: crossing off the right one
# ---------------------------------------------------------------------------
_DONE_STOP = {"reminder", "reminders", "task", "list", "off", "item", "thing", "todo", "to-do"}


def _terms(s: str) -> set[str]:
    return {t[:5] for t in _je()._content_terms(s) if t not in _DONE_STOP}


def _primary(q: str, content: str) -> float:
    qt = _terms(q)
    return len(qt & _terms(content)) / len(qt) if qt else 0.0


def done_score(q: str, content: str) -> float:
    """How well `q` names the reminder `content`: share of the query's words found, plus a little for coverage."""
    qt, rt = _terms(q), _terms(content)
    if not qt or not rt:
        return 0.0
    hit = len(qt & rt)
    if hit == 0 or hit / len(qt) < 0.5:
        return 0.0
    return round(hit / len(qt) + 0.3 * hit / len(rt), 4)


def _open_reminders(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [r for r in _je().list_memory(conn, status="active") if r.get("category") == "reminder"]


def pick_reminder(conn: sqlite3.Connection, q: str, strict: bool = False) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """(best, tied): best is the clear winner or None; tied lists equally good candidates when it's a toss-up."""
    rs = _open_reminders(conn)
    num = re.fullmatch(r"(?:#|number\s+|reminder\s+)?(\d+)", q.strip())
    if num:
        hit = next((r for r in rs if r["id"] == int(num.group(1))), None)
        return hit, []
    scored = sorted(((done_score(q, r["content"]), r) for r in rs), key=lambda x: (-_primary(q, x[1]["content"]), -x[0]))
    scored = [(s, r) for s, r in scored if s > (0.6 if strict else 0)]
    if not scored:
        return None, []
    top = _primary(q, scored[0][1]["content"])
    tied = [r for s, r in scored if abs(_primary(q, r["content"]) - top) < 1e-6]  # same share of your words: a toss-up
    if len({r["content"].strip().lower() for r in tied}) > 1:
        return None, tied
    if len(tied) > 1:  # the same words saved twice: cross off the one due first
        return min(tied, key=lambda r: (r.get("due_at") or "9999", r["id"])), []
    return scored[0][1], []


_DONE_RX = (
    r"^(?:mark|tick|check)\s+(?:off\s+)?(?:the\s+|my\s+)?(?:reminder\s+)?(?:to\s+|about\s+)?(?P<x>.+?)(?:\s+reminder)?(?:\s+as)?\s+(?:done|complete|completed|finished|off)"
    r"|^(?:tick|check|cross|mark|strike)\s+(?:off|out)\s+(?:the\s+|my\s+)?(?:reminder\s+)?(?:to\s+|about\s+)?(?P<x2>.+?)(?:\s+reminder)?(?:\s+(?:from|on)\s+my\s+list)?"
    r"|^(?:clear|remove|delete|complete|finish|cancel|drop)\s+(?:the\s+|my\s+)?reminders?\s+(?:to\s+|about\s+|for\s+)?(?P<x3>.+)"
    r"|^(?:clear|remove|delete|cancel|drop)\s+(?:the\s+|my\s+)?(?P<x4>(?!that\b|this\b|it\b|last\b).+?)\s+reminder"
    r"|^(?:i(?:'ve|\s+have)?\s+|just\s+)?(?:done|did|finished|completed)\s+(?:with\s+)?(?:the\s+|my\s+)?(?P<y>.+)"
    r"|^(?P<y2>.+?)\s+(?:is|are)\s+(?:done|finished|complete)"
)


def sk_done(conn, text, low, m):
    gd = m.groupdict()
    implicit = bool(gd.get("y") or gd.get("y2"))
    q = next((gd[k] for k in ("x", "x2", "x3", "x4", "y", "y2") if gd.get(k)), "") or ""
    q = re.sub(r"^(?:the|my)\s+|\s+(?:reminder|for today|today)$", "", q.strip(" .")).strip()
    target, tied = pick_reminder(conn, q, strict=implicit)
    if target is None and tied:
        names = " or ".join(f"“{r['content']}”" for r in tied[:3])
        return _out("reminder_done", f"Which one: {names}?")
    if target is None:
        if implicit:
            return None
        return _out("reminder_done", f"I couldn't find a reminder matching “{q}”.")
    _je().update_memory_status(conn, target["id"], "done")
    sched.cancel_for_memory(conn, target["id"], stop_repeat=bool(re.match(r"(?:clear|remove|delete|cancel|drop)", low)))
    return _out("reminder_done", f"Crossed off: “{target['content']}”.", ui_actions=[{"type": "refresh_ambient"}],
                tool_events=[{"tool": "complete_reminder", "status": "ok", "summary": f"#{target['id']}"}])


# ---------------------------------------------------------------------------
# What's due: reminders + exam dates (+ calendar when connected)
# ---------------------------------------------------------------------------
_WIN = r"(?P<w>\s+(?:for\s+|due\s+|on\s+)?(?:today|tonight|tomorrow|this\s+week|next\s+week|this\s+weekend|soon|later))?"
_LIST_RX = (
    r"^(?:(?:what|which)\s+reminders\s+(?:do\s+i\s+have|have\s+i\s+(?:got|set)|are\s+(?:there|set|left|on))"
    r"|(?:what\s+are|show(?:\s+me)?|list|read(?:\s+me)?|tell\s+me|give\s+me|check|see)\s+(?:all\s+)?(?:my|the)\s+(?:reminders|deadlines|to-?dos?|tasks)"
    r"|(?:my\s+|all\s+my\s+)?(?:reminders|deadlines|to-?do(?:\s+list)?)"
    r"|do\s+i\s+have\s+(?:any\s+)?(?:reminders|deadlines|anything|stuff|homework)(?:\s+(?:due|on|coming\s+up|set))?"
    r"|what(?:'s|\s+is|\s+are)?\s+(?:due|coming\s+up(?=\s+(?:for\s+)?(?:today|tonight|tomorrow|this|next|soon))|on\s+my\s+(?:list|plate|to-?do(?:\s+list)?))"
    r"|what(?:'s|\s+is)\s+on(?=\s+(?:for\s+)?(?:today|tonight|tomorrow|this|next))"
    r"|what\s+do\s+i\s+(?:have|need\s+to\s+do|have\s+to\s+do)(?:\s+(?:due|going\s+on|on|coming\s+up|left))?"
    r"|(?:is\s+there\s+)?anything\s+(?:due|on|coming\s+up)|any\s+(?:reminders|deadlines)(?:\s+(?:set|left|due))?"
    r")" + _WIN
)


def _window(w: str, now: dt.datetime) -> tuple[dt.datetime | None, dt.datetime | None, str]:
    w = re.sub(r"^(?:for|due|on)\s+", "", (w or "").strip().lower())
    start = dt.datetime.combine(now.date(), dt.time())
    if w in ("today", "tonight"):
        return None, start + dt.timedelta(days=1), "today"
    if w == "tomorrow":
        return start + dt.timedelta(days=1), start + dt.timedelta(days=2), "tomorrow"
    if w in ("this week", "soon", "later"):
        return None, start + dt.timedelta(days=7 if w == "this week" else 3), "this week" if w == "this week" else "soon"
    if w == "next week":
        mon = start + dt.timedelta(days=7 - now.weekday())
        return mon, mon + dt.timedelta(days=7), "next week"
    if w == "this weekend":
        sat = start + dt.timedelta(days=(5 - now.weekday()) % 7)
        return sat, sat + dt.timedelta(days=2), "this weekend"
    return None, None, ""


def exams(conn: sqlite3.Connection, upcoming_only: bool = True) -> list[dict[str, Any]]:
    try:
        cs = _courses()
        cs.ensure(conn)
        rows = conn.execute("SELECT slug, name, exam_date FROM course_shelves WHERE archived = 0 AND exam_date != '' ORDER BY exam_date").fetchall()
    except sqlite3.Error:
        return []
    out = []
    today = dt.date.today()
    for r in rows:
        try:
            d = dt.date.fromisoformat(r["exam_date"])
        except ValueError:
            continue
        if upcoming_only and d < today:
            continue
        info = _exam_info(conn, r["slug"])
        kind = info.get("kind") or "exam"
        t = dt.time.fromisoformat(info["time"]) if info.get("time") and info.get("date") == r["exam_date"] else None
        out.append({"slug": r["slug"], "course": r["name"], "date": d, "time": t, "kind": kind if info.get("date") == r["exam_date"] else "exam"})
    return out


def _calendar(lo: dt.datetime | None, hi: dt.datetime | None) -> list[str]:
    if hi is None:
        return []
    try:
        import atelier_connectors as cx

        if not cx.calendar_configured():
            return []
        now = dt.datetime.now().astimezone()
        a = (lo or dt.datetime.now()).astimezone()
        evs = cx.events_between(a, hi.astimezone())
        return [cx.fmt_event(e, now) for e in evs[:8]]
    except Exception:
        return []


def sk_agenda(conn, text, low, m):
    now = dt.datetime.now()
    lo, hi, what = _window((m.groupdict().get("w") or ""), now)
    items: list[tuple[dt.datetime, str]] = []
    undated: list[str] = []
    for r in _ac()._reminders(conn):
        due = None
        if r.get("due_at"):
            try:
                due = dt.datetime.fromisoformat(r["due_at"])
            except ValueError:
                due = None
        if due is None:
            undated.append(r["text"])
            continue
        if (lo and due < lo) or (hi and due >= hi):
            continue
        when = r.get("when") or sched.fmt_when(due, r.get("repeat") or "", now) or _day(due.date())
        items.append((due, f"{r['text']} — {when}" + (" (overdue)" if due < now and not r.get("repeat") else "")))
    for e in exams(conn):
        at = dt.datetime.combine(e["date"], e["time"] or dt.time(9, 0))
        if (lo and at < lo) or (hi and at >= hi):
            continue
        items.append((at, f"**{e['course']} {e['kind']}** — {_day(e['date'])}" + (f" at {_clock(e['time'])}" if e["time"] else "")))
    items.sort(key=lambda x: x[0])
    lines = [s for _d, s in items]
    cal = _calendar(lo, hi)
    lines += [f"{c} (calendar)" for c in cal]
    if not what:
        lines += undated
    if not lines:
        if what:
            extra = f" {len(undated)} undated on your list." if undated else ""
            return _out("reminder_list", f"Nothing due {what}.{extra}")
        return _out("reminder_list", "Your list is clear.")
    n = len(lines)
    head = f"{n} {'thing' if n == 1 else 'things'} {what}" if what else f"{n} on your list"
    body = "\n".join(f"- {x}" for x in lines)
    spoken = _ac()._fmt_list([re.sub(r"\*\*", "", x) for x in lines[:3]]) + (f", and {n - 3} more" if n > 3 else "")
    return _out("reminder_list", f"{head}.\n\n---\n\n{body}", speak=f"{head}: {spoken}.", card=body)


# ---------------------------------------------------------------------------
# Exams per course
# ---------------------------------------------------------------------------
_KIND = r"exam|midterm|final(?:\s+exam)?|test|quiz|prelim"
_EXAM_SET_RX = (
    rf"^i\s+have\s+(?:a|an)\s+(?P<k3>{_KIND})\s+(?P<d3>(?:on\s+|tomorrow|today|tonight|next\s|this\s|in\s+\d|in\s+(?:a|two|three)\s).*)|"
    r"^(?:i\s+have\s+(?:a|an|my|the)\s+|i'?ve\s+got\s+(?:a|an|my)\s+|my\s+|the\s+|our\s+|add\s+(?:an?\s+|my\s+)?|set\s+(?:my\s+|the\s+)?|save\s+(?:my\s+)?)?"
    rf"(?P<c>[a-z0-9][\w&.' -]{{1,40}}?)\s+(?P<k>{_KIND})(?:\s+date)?(?:\s+(?:is|will\s+be|was\s+moved|got\s+moved|moved))?(?:\s+(?:on|to|for|set\s+for))?\s+(?P<d>.+)"
    rf"|^(?:i\s+have\s+)?(?:an?\s+|my\s+|the\s+)?(?P<k2>{_KIND})\s+(?:in|for)\s+(?P<c2>[a-z0-9][\w&.' -]{{1,40}}?)\s+(?:is\s+)?(?:on\s+)?(?P<d2>.+)"
)
_HAS_CLOCK = re.compile(r"\b\d{1,2}(?::\d{2})?\s*[ap]\.?m\b|\bat\s+\d|\bnoon\b|\b\d{1,2}:\d{2}\b", re.I)


def _exam_info(conn: sqlite3.Connection, slug: str) -> dict[str, Any]:
    try:
        v = json.loads(db.get_meta(conn, f"courses.exam_info.{slug}") or "{}")
        return v if isinstance(v, dict) else {}
    except (ValueError, sqlite3.Error):
        return {}


def save_exam(conn: sqlite3.Connection, slug: str, kind: str, day: dt.date, at: dt.time | None = None,
              now: dt.datetime | None = None) -> dict[str, Any]:
    """Store the exam date on the course and set reminders 3 days before (9 AM) and the morning of."""
    now = now or dt.datetime.now()
    cs = _courses()
    c = cs.get(conn, slug)
    cs.set_exam(conn, c["slug"], day.isoformat())
    old = _exam_info(conn, c["slug"])
    je = _je()
    for mid in old.get("rem_ids") or []:
        try:
            je.update_memory_status(conn, int(mid), "done")
            sched.cancel_for_memory(conn, int(mid))
        except Exception:
            pass
    label = f"{c['name']} {kind}"
    morning = dt.time(8, 0)
    if at is not None and at <= dt.time(9, 0):
        morning = (dt.datetime.combine(day, at) - dt.timedelta(hours=1)).time()
    plan = [(dt.datetime.combine(day - dt.timedelta(days=3), dt.time(9, 0)), f"{label} in 3 days ({_day(day)}) — start reviewing"),
            (dt.datetime.combine(day, morning), f"{label} today" + (f" at {_clock(at)}" if at else ""))]
    rem_ids, when = [], []
    for due, txt in plan:
        if due <= now:
            continue
        r = sched.add_reminder(conn, txt, due)
        rem_ids.append(r["mem_id"])
        when.append(due)
    db.set_meta(conn, f"courses.exam_info.{c['slug']}", json.dumps({"kind": kind, "date": day.isoformat(),
                                                                   "time": at.isoformat(timespec="minutes") if at else "", "rem_ids": rem_ids}))
    conn.commit()
    prev = ""
    if old.get("date") and old["date"] != day.isoformat():
        try:
            od = dt.date.fromisoformat(old["date"])
            if od >= now.date():
                prev = f"{old.get('kind') or 'exam'} on {_day(od)}"
        except ValueError:
            pass
    return {"course": c, "label": label, "reminders": when, "replaced": prev}


def sk_exam_set(conn, text, low, m):
    gd = m.groupdict()
    c = gd.get("c") or gd.get("c2") or ""
    kind = re.sub(r"\s+exam$", "", (gd.get("k") or gd.get("k2") or gd.get("k3") or "exam").lower())
    d = gd.get("d") or gd.get("d2") or gd.get("d3") or ""
    if gd.get("k3"):
        return _out("exam", f"Which class is the {kind} for? Say it like “my Calc III {kind} is on Feb 20” and I'll set reminders.")
    course = _courses().resolve(conn, c)
    if course is None:
        return None
    now = dt.datetime.now()
    p = sched.parse_when(re.sub(r"^(?:on|is)\s+", "", d.strip()), now)
    if p["due"] is None or p["repeat"]:
        return None  # "my calc 3 exam went well" isn't a date
    at = p["due"].time() if _HAS_CLOCK.search(d) else None
    r = save_exam(conn, course["slug"], kind, p["due"].date(), at, now)
    rs = r["reminders"]
    if len(rs) == 2:
        tail = f" I'll remind you {_day(rs[0].date())} and that morning."
    elif rs:
        tail = f" I'll remind you {'that morning' if rs[0].date() == p['due'].date() else _day(rs[0].date())}."
    else:
        tail = ""
    when = _day(p["due"].date()) + (f" at {_clock(at)}" if at else "")
    if r["replaced"]:
        tail += f" (Replaces the {r['replaced']}.)"
    return _out("exam", f"Saved: {r['label']} on {when}.{tail}", ui_actions=[{"type": "refresh_ambient"}],
                tool_events=[{"tool": "set_exam", "status": "ok", "summary": f"{course['slug']} · {p['due'].date().isoformat()}"}])


_EXAM_ASK_RX = (
    rf"^(?:when(?:'s|\s+is|\s+are)\s+(?:my\s+|the\s+)?(?P<c>[\w&.' -]{{2,30}}?)\s+(?:{_KIND})s?"
    rf"|(?:what(?:'s|\s+is)|when(?:'s|\s+is))\s+my\s+next\s+(?:{_KIND})"
    rf"|(?:when\s+are|list|show(?:\s+me)?|what\s+are|read(?:\s+me)?)\s+(?:all\s+)?my\s+(?:exams|midterms|finals|tests)(?:\s+dates)?"
    rf"|(?:my\s+)?(?:exam|test)\s+(?:dates|schedule)|do\s+i\s+have\s+(?:any\s+)?(?:exams|tests|midterms)(?:\s+(?:coming\s+up|soon))?)"
)


def sk_exam_ask(conn, text, low, m):
    c = (m.groupdict().get("c") or "").strip()
    es = exams(conn)
    if c and not re.fullmatch(r"next|first|upcoming|my|the|our|all(?: my)?|any", c, re.I):
        course = _courses().resolve(conn, c)
        if course is None:
            return None
        es = [e for e in es if e["slug"] == course["slug"]]
        if not es:
            return _out("exam", f"No {course['name']} exam date saved. Say “my {course['name']} exam is on …” to add one.")
    if not es:
        return _out("exam", "No exam dates saved yet. Say “my Calc III exam is on Feb 20”.")
    today = dt.date.today()

    def line(e: dict[str, Any]) -> str:
        n = (e["date"] - today).days
        rel = "today" if n == 0 else "tomorrow" if n == 1 else f"in {n} days"
        return f"{e['course']} {e['kind']} — {_day(e['date'])}" + (f" at {_clock(e['time'])}" if e["time"] else "") + f" ({rel})"

    if len(es) == 1 or re.search(r"\bnext\b", low):
        return _out("exam", line(es[0]) + ".")
    body = "\n".join(f"- {line(e)}" for e in es)
    return _out("exam", f"{len(es)} exams coming up.\n\n---\n\n{body}", speak=f"{len(es)} exams. Next is {line(es[0])}.", card=body)


_DUE_RX = r"^(?:my\s+|the\s+|our\s+)?(?P<x>[\w&.,' -]{3,60}?)\s+(?:is|are)\s+due\s+(?P<d>.+)"


def sk_deadline(conn, text, low, m):
    """'my lab report is due friday' → a reminder on that day (9 AM unless a time is given)."""
    what, d = m.group("x").strip(), m.group("d").strip()
    p = sched.parse_when(d)
    if p["due"] is None or p["repeat"] or p["text"]:
        return None
    r = sched.add_reminder(conn, f"{what} due", p["due"])
    return _out("reminder_add", f"Got it: {what} due {r['when']}. I'll remind you then.", ui_actions=[{"type": "refresh_ambient"}],
                tool_events=[{"tool": "add_reminder", "status": "ok", "summary": f"#{r['mem_id']} · {r['when']}"}])


# ---------------------------------------------------------------------------
# Quick notes into the vault
# ---------------------------------------------------------------------------
_NOTE_RX = (
    r"^(?P<cmd>(?:add|make|create|write|take|start|open|jot)\s+(?:me\s+)?(?:down\s+)?(?:a\s+|an\s+)?(?:new\s+|quick\s+)?note(?!s|\s+of\b)"
    r"|new\s+note|jot\s+(?:this|that|it)?\s*down|note(?!\s+to\s+self)(?=\s*[:,]|\s+that\b))"
    r"(?:\s+(?P<named>called|titled|named))?(?:\s+(?:on|about)(?=\s))?\s*[:,-]?\s*(?:that\s+)?(?P<x>.+)"
)
_BAD_FN = re.compile(r'[\\/:*?"<>|#\[\]]+')


def _note_title(s: str, words: int = 7) -> str:
    t = _BAD_FN.sub(" ", s)
    t = re.sub(r"\s+", " ", t).strip(" .,-")
    w = t.split(" ")
    t = " ".join(w[:words]).rstrip(" ,.;-")
    return (t[:1].upper() + t[1:])[:70] or "Quick note"


def save_note(conn: sqlite3.Connection, title: str, body: str = "") -> dict[str, Any]:
    je = _je()
    rel = f"Notes/{title}.md"
    cur = je.read_vault_note(conn, rel_path=rel)
    if cur:
        content = (cur.get("content") or "").rstrip() + (f"\n- {body.strip()}\n" if body.strip() else "\n")
        note = je.save_vault_note(conn, rel, content)
        return {"note": note, "new": False, "rel": rel}
    stamp = dt.date.today().isoformat()
    content = f"---\ncreated: {stamp}\n---\n\n# {title}\n\n" + (body.strip() + "\n" if body.strip() else "")
    return {"note": je.save_vault_note(conn, rel, content), "new": True, "rel": rel}


def sk_note(conn, text, low, m):
    gd = m.groupdict()
    raw = (gd.get("x") or "").strip().strip("“”\"'")
    if len(raw) < 2 or re.fullmatch(r"(?:it|this|that)?\s*down|this|that|it", raw, re.I):
        return _out("note", "What should the note say?")
    cmd = (gd.get("cmd") or "").lower()
    title_only = bool(gd.get("named")) or (
        re.match(r"new\s+note|(?:start|create|make|open)\b", cmd) is not None and ":" not in text and len(raw.split()) <= 8
        and not re.search(r"[.!?]\s", raw))
    if title_only:
        title, body = _note_title(raw, 12), ""
    else:
        title, body = _note_title(raw), raw[:1].upper() + raw[1:]
    r = save_note(conn, title, body)
    msg = f"New note: “{title}”. It's in your notes." if r["new"] else f"Added to your note “{title}”."
    return _out("note", msg, tool_events=[{"tool": "save_note", "status": "ok", "summary": r["rel"]}],
                vault_sources=[{"rel_path": r["rel"], "title": title, "text": body[:200], "source_type": "vault"}])


# ---------------------------------------------------------------------------
# Study: progress, cards, sessions, course shelves
# ---------------------------------------------------------------------------
_PROG_RX = (
    r"^(?:how\s+am\s+i\s+doing(?:\s+(?:with|on|in)\s+(?:my\s+)?(?:study(?:ing)?|studies|cards|flash\s?cards|reviews?|quizzes|streak|xp|classes|courses|progress|school))?"
    r"(?:\s+(?:so\s+far|today|this\s+week|lately))?"
    r"|(?:what(?:'s|\s+is)|show(?:\s+me)?|check|tell\s+me)\s+my\s+(?:study\s+)?(?:progress|stats|streak|level|xp|score)"
    r"|how(?:'s|\s+is)\s+my\s+(?:study\s+)?(?:streak|studying|progress)|(?:my\s+)?study\s+(?:stats|progress))"
)


def sk_progress(conn, text, low, m):
    try:
        import atelier_study

        s = atelier_study.stats(conn)
    except Exception:
        return None
    parts = [f"Level {s['level']} {s['title']}".strip()]
    parts.append(f"{s['streak']}-day streak" if s["streak"] else "no streak going yet")
    td = s["today"]
    today = []
    if td["reviews"]:
        today.append(f"{td['reviews']} review{'s' * (td['reviews'] != 1)}")
    if td["quizzes"]:
        today.append(f"{td['quizzes']} quiz{'zes' * (td['quizzes'] != 1)}")
    line = ", ".join(parts) + ". "
    line += (f"Today: {' and '.join(today)}. " if today else "Nothing logged today yet. ")
    line += f"{s['due']} card{'s' * (s['due'] != 1)} due." if s["due"] else "No cards due."
    open_q = [q["text"] for q in s.get("quests") or [] if not q["done"]]
    if open_q:
        line += f" Open quest: {open_q[0]}."
    es = exams(conn)
    if es:
        n = (es[0]["date"] - dt.date.today()).days
        line += f" Next exam: {es[0]['course']} {es[0]['kind']} {'today' if n == 0 else 'tomorrow' if n == 1 else f'in {n} days'}."
    return _out("progress", line)


_C = r"(?:\s+(?:for|in|on|from)\s+(?P<c>[\w&.' -]{2,30}?))?"
_CARDS_RX = (
    r"^(?:(?:let'?s\s+|i\s+(?:want|need)\s+to\s+)?(?:review|do|study|practi[cs]e|go\s+through|run\s+through|start)\s+(?:my\s+|the\s+|some\s+)?(?:flash\s?cards|cards|reviews?|review\s+cards)"
    + _C + r"|(?:flash\s?cards|cards\s+due|review\s+cards|my\s+flash\s?cards|my\s+cards)" + _C.replace("<c>", "<c2>")
    + r"|(?:how\s+many|any|do\s+i\s+have\s+(?:any\s+)?)\s*(?:flash\s?)?cards\s+(?:are\s+)?(?:due|left)(?:\s+today)?)"
)


def sk_cards(conn, text, low, m):
    gd = m.groupdict()
    c = (gd.get("c") or gd.get("c2") or "").strip()
    course = _courses().resolve(conn, c) if c else None
    try:
        import atelier_study

        if course:
            n = len(atelier_study.cards_due(conn, limit=500, course=course["slug"]))
        else:
            n = atelier_study.due_count(conn)
    except Exception:
        return None
    where = f" for {course['name']}" if course else ""
    reply = f"{n} card{'s' * (n != 1)} due{where}. Opening Study." if n else f"No cards due{where} right now. Opening Study."
    act = {"type": "open_room", "room": "study"}
    if course:
        act["course"] = course["slug"]
    return _out("cards", reply, ui_actions=[act])


_SESSION_RX = (
    r"^(?P<end>(?:end|stop|finish|wrap\s+up)\s+(?:the\s+|my\s+|this\s+)?(?:study|focus)\s+(?:session|block)|i'?m\s+done\s+studying|stop\s+studying)"
    r"|^(?:let'?s\s+(?:study|get\s+studying|hit\s+the\s+books)|(?:start|begin|kick\s+off)\s+(?:a\s+|my\s+|the\s+)?(?:study|focus)\s+(?:session|block)"
    r"|study\s+(?:session|time|mode)|(?:let'?s\s+|i\s+(?:want|need)\s+to\s+|time\s+to\s+|i'?m\s+going\s+to\s+)study)(?P<rest>\s+.+)?"
    r"|^(?P<bare>study)\s+(?P<rest2>.+)"
)


def sk_session(conn, text, low, m):
    import atelier_commands as C

    gd = m.groupdict()
    if gd.get("end"):
        r = C._run_tool(conn, "study_session", {"action": "end"})
        if not r.get("ok"):
            return _out("study_session", C._err(r))
        try:
            res = json.loads(r["result"]) if isinstance(r.get("result"), str) else r.get("result") or {}
        except ValueError:
            res = {}
        return _out("study_session", (res.get("recap") or res.get("why") or "Session ended.").strip())
    rest = (gd.get("rest") or gd.get("rest2") or "").strip()
    secs = sched.parse_duration(rest)
    minutes = max(5, min(180, round(secs / 60))) if secs else 25
    fa = _courses().find_alias(rest)
    course = _courses().get(conn, fa[0]) if fa else None
    if course is None:
        cm = re.search(r"\b(?:for|on)\s+(?!\d|an?\s+hour|half)([\w&.' -]{2,30})", rest)
        course = _courses().resolve(conn, re.sub(rf"\s+for\s+.*$", "", cm.group(1))) if cm else None
    if gd.get("bare") and not (course or secs):
        return None  # "study the bootstrap current" is a question for the brain, not a session
    args = {"action": "start", "minutes": minutes}
    if course:
        args["course"] = course["name"]
    r = C._run_tool(conn, "study_session", args)
    if not r.get("ok"):
        return _out("study_session", C._err(r))
    try:
        res = json.loads(r["result"]) if isinstance(r.get("result"), str) else r.get("result") or {}
    except ValueError:
        res = {}
    if res.get("already"):
        left = max(1, round((res.get("remaining") or 0) / 60))
        return _out("study_session", f"A session's already running — {left} min left.", ui_actions=[{"type": "open_room", "room": "study"}])
    what = f" on {course['name']}" if course else ""
    return _out("study_session", f"{minutes}-minute study session{what} started. I'll nudge you if a game takes focus.",
                ui_actions=r.get("ui_actions") or [{"type": "open_room", "room": "study"}],
                tool_events=[{"tool": "study_session", "status": "ok", "summary": r.get("summary", "")}])


_SHELF_RX = (r"^(?:open|show(?:\s+me)?|pull\s+up|bring\s+up|go\s+to|take\s+me\s+to)\s+(?:my\s+|the\s+)?(?P<c>[\w&.' -]{2,30}?)"
             r"(?P<sfx>\s+(?:shelf|course|class|textbooks?|books|readings?|materials?|stuff))?")


def sk_shelf(conn, text, low, m):
    if not m.group("sfx") and not _courses().alias_slug(m.group("c")):
        return None  # bare "open X" only for a course said the usual way ("open calc 3"); apps and rooms go on
    course = _courses().resolve(conn, m.group("c"))
    if course is None:
        return None
    sh = _courses().shelf(conn, course["slug"]) or {}
    works = sh.get("works") or []
    body = "\n".join(f"- #{w['id']} {w['title']}" + (f" · {w['chapters']}" if w.get("chapters") else "") for w in works[:10])
    reply = f"{course['name']}: {len(works)} work{'s' * (len(works) != 1)} on the shelf." + (f"\n\n---\n\n{body}" if body else "")
    return _out("course", reply, speak=f"{course['name']} has {len(works)} works on its shelf.", card=body or None,
                ui_actions=[{"type": "open_room", "room": "library", "course": course["slug"]}])


# ---------------------------------------------------------------------------
# Timers left
# ---------------------------------------------------------------------------
_TIMER_LEFT_RX = (
    r"^(?:how\s+(?:much\s+time|long)\s+(?:is\s+|do\s+i\s+have\s+)?(?:left|remaining)(?:\s+on\s+(?:my|the)\s+(?:\w+\s+)?(?:timer|pomodoro|session))?"
    r"|(?:what(?:'s|\s+is)\s+)?(?:the\s+)?time\s+(?:left|remaining)(?:\s+on\s+(?:my|the)\s+(?:\w+\s+)?timer)?"
    r"|(?:check|show)\s+(?:my\s+|the\s+)?timers?|(?:any|what)\s+timers(?:\s+(?:are\s+)?running)?|is\s+(?:my|the|a)\s+timer\s+(?:still\s+)?running)"
)


def _span(secs: int) -> str:
    h, r = divmod(max(0, secs), 3600)
    mi, se = divmod(r, 60)
    if h:
        return f"{h} h {mi} min"
    if mi:
        return f"{mi} min" + (f" {se} s" if mi < 5 and se else "")
    return f"{se} seconds"


def sk_timer_left(conn, text, low, m):
    ts = sched.list_timers(conn)
    if not ts:
        return _out("timer", "No timers running.")
    lines = [f"{_span(t['remaining'])} left" + (f" on {t['text']}" if t["text"] and t["text"] != "timer" else "") for t in ts]
    return _out("timer", (lines[0] if len(lines) == 1 else "; ".join(lines)) + ".")


# ---------------------------------------------------------------------------
# Wellness check-ins (clear wellness phrasing only)
# ---------------------------------------------------------------------------
_CHECKIN_RX = (
    r"^(?:check\s+on\s+me|(?:wellness|hydration|posture|eye|stretch)\s+(?:check(?:-?in)?|break)|water\s+break(?:\s+check)?"
    r"|give\s+me\s+a\s+(?:wellness\s+)?check-?in|(?:time\s+for\s+an?|i\s+need\s+an?)\s+(?:stretch|water|eye|posture)\s+break"
    r"|how(?:'s|\s+is)\s+my\s+posture|should\s+i\s+(?:drink\s+(?:some\s+)?water|stretch|take\s+a\s+break))"
)


def sk_checkin(conn, text, low, m):
    return _ac().sk_checkin(conn, text, low, m)


# ---------------------------------------------------------------------------
# Maths (exact, via SymPy)
# ---------------------------------------------------------------------------
_MATH_RX = (
    r"^(?:(?:can\s+you\s+|please\s+|help\s+me\s+)?(?:check|verify)\s+(?:my\s+|this\s+)?(?:answer|work|math|maths|step|steps|result|solution)s?\b.+"
    r"|is\s+(?:the\s+)?(?:derivative|integral|antiderivative)\s+of\s+.+\s+(?:is|=|equal\s+to)?.+"
    r"|(?:solve|dsolve)\b(?=.*[\d=^'+*/-]).+"
    r"|(?:what(?:'s|\s+is|\s+are)\s+|find\s+|compute\s+|calculate\s+|get\s+|give\s+me\s+)?(?:the\s+)?(?:eigen\s?values|eigen\s?vectors|determinant|det|inverse|rref|reduced\s+row\s+echelon\s+form)\s+(?:of\s+)?(?:the\s+matrix\s+|matrix\s+)?\[.+"
    r"|(?:what(?:'s|\s+is)\s+|find\s+|compute\s+|calculate\s+|take\s+)?(?:the\s+)?(?:integral|antiderivative|derivative|limit|taylor\s+series|series\s+expansion)\s+of\s+.+"
    r"|(?:integrate|differentiate)\s+.+|d/d[a-z]\s*.+"
    r"|(?:simplify|factor|expand)\s+(?=.*[\d^*/()+=])(?=.*[a-z0-9]).+)"
)


def _pretty(s: Any) -> str:
    t = str(s)
    m = re.fullmatch(r"Eq\((.*)\)", t)
    if m:
        inner, depth, cut = m.group(1), 0, -1
        for i, ch in enumerate(inner):
            depth += ch in "([" and 1 or ch in ")]" and -1 or 0
            if ch == "," and depth == 0:
                cut = i
                break
        if cut > 0:
            t = f"{inner[:cut].strip()} = {inner[cut + 1:].strip()}"
    t = t.replace("**", "^")
    t = re.sub(r"(?<![A-Za-z_\d])(\d+)\*(?=[a-zA-Z(])", r"\1", t)
    return t.replace("*", " ")


def _imul(s: str) -> str:
    return re.sub(r"(?<=\d)\s*(?=[a-zA-Z(])", "*", s)


def _strip_end(s: str) -> str:
    return s.strip().rstrip(" ?.!")


def math_answer(text: str) -> str | None:
    """Exact answer for an everyday maths ask, or None if it isn't one we can read."""
    import atelier_mathcheck as M

    t = re.sub(r"^(?:can\s+you\s+|please\s+|help\s+me\s+)", "", _strip_end(text), flags=re.I)
    if not M.available():
        return "Exact maths needs the optional SymPy add-on, and it isn't installed here."
    low = t.lower()
    # check my answer: "derivative of x^3 is 3x^2", "integral of 2x is x^2", "x^2-1 = (x-1)(x+1)"
    cm = re.match(r"^(?:check|verify)\s+(?:my\s+|this\s+)?(?:answer|work|math|maths|step|steps|result|solution)s?\s*[:,-]?\s*(.+)$", t, re.I) \
        or re.match(r"^is\s+((?:the\s+)?(?:derivative|integral|antiderivative)\s+of\s+.+)$", t, re.I)
    if cm:
        body = re.sub(r"\s+(?:right|correct)$", "", cm.group(1).strip(), flags=re.I)
        dm = re.match(r"^(?:the\s+)?(derivative|integral|antiderivative)\s+of\s+(.+?)(?:\s+(?:with\s+respect\s+to|wrt|d)\s*([a-z]))?\s+(?:is|=|equals|equal\s+to|is\s+equal\s+to)\s+(.+)$", body, re.I)
        if dm:
            what, f, var, g = dm.group(1).lower(), dm.group(2), dm.group(3) or "x", dm.group(4)
            if what == "derivative":
                r = M.solve("diff", f, var)
                if not r.get("ok"):
                    return None
                chk = M.check_step(r["result"], g)
                good = chk.get("ok")
                right = _pretty(r["result"])
                if good:
                    return f"Yes — the derivative of {f.strip()} is {right}."
                if good is False:
                    return f"Not quite. The derivative of {f.strip()} is {right}, not {g.strip()}."
                return f"I couldn't settle it. SymPy gets {right}."
            r = M.solve("diff", g, var)  # integral check: d/dx of the claimed answer should give back f
            if not r.get("ok"):
                return None
            chk = M.check_step(r["result"], f)
            ok_int = M.solve("integrate", f, var)
            want = _pretty(ok_int["result"]) + " + C" if ok_int.get("ok") else "something else"
            if chk.get("ok"):
                return f"Yes — {g.strip()} (+ C) differentiates back to {f.strip()}."
            return f"Not quite. The integral of {f.strip()} is {want}."
        em = re.match(r"^(.+?)\s*(?:=|==|equals|is\s+the\s+same\s+as)\s*(.+)$", body, re.I)
        if em:
            chk = M.check_step(em.group(1), em.group(2))
            if chk.get("ok"):
                return "Yes, those are equal."
            if chk.get("ok") is False:
                return "Those aren't equal." + (f" {chk['why']}" if chk.get("why") else "")
            return None
        return None
    # matrices
    mm = re.search(r"(eigen\s?values|eigen\s?vectors|determinant|\bdet\b|inverse|rref|reduced\s+row\s+echelon\s+form)", low)
    if mm and "[" in t:
        task = {"eigenvalues": "eigen", "eigen values": "eigen", "eigenvectors": "eigen", "eigen vectors": "eigen",
                "determinant": "det", "det": "det", "inverse": "inverse"}.get(mm.group(1), "rref")
        mat = t[t.index("["): t.rindex("]") + 1]
        r = M.solve(task, mat)
        if not r.get("ok"):
            return f"I couldn't work that matrix out: {r.get('why', '')}".strip()
        if task == "eigen":
            vals = [str(e["value"]) + (f" (×{e['multiplicity']})" if e["multiplicity"] > 1 else "") for e in r["result"]]
            vecs = "; ".join(f"λ = {e['value']} → {', '.join(e['vectors'])}" for e in r["result"])
            return f"Eigenvalues: {', '.join(vals)}. Eigenvectors: {vecs}."
        name = {"det": "Determinant", "inverse": "Inverse", "rref": "RREF"}[task]
        return f"{name}: {_pretty(r['result'])}."
    # differential equations and equations
    sm = re.match(r"^(?:d?solve)(?:\s+for\s+([a-z]))?\s*[:,]?\s+(.+?)(?:\s+for\s+([a-z]))?$", t, re.I)
    if sm:
        expr = sm.group(2)
        if re.search(r"[a-z]'+|\bd[a-z]/d[a-z]\b|\bdy\b", expr):
            expr = re.sub(r"\bd2y/dx2\b", "y''", re.sub(r"\bdy/dx\b", "y'", expr))
            var = "t" if re.search(r"\bt\b", expr) and not re.search(r"\bx\b", expr) else "x"
            r = M.solve("dsolve", _imul(expr), var)
            if not r.get("ok"):
                return f"I couldn't solve that equation: {r.get('why', '')}".strip()
            return _pretty(r["result"]) + "."
        var = sm.group(1) or sm.group(3) or ("x" if re.search(r"\bx\b|\dx", expr) else (re.findall(r"\b([a-z])\b", expr) or ["x"])[0])
        r = M.solve("solve", expr, var)
        if not r.get("ok"):
            return f"I couldn't solve that: {r.get('why', '')}".strip()
        sols = r["result"]
        if not sols:
            return "No solutions."
        return " or ".join(f"{var} = {_pretty(s)}" for s in sols) + "."
    im = re.match(r"^(?:what(?:'s|\s+is)\s+|find\s+|compute\s+|calculate\s+|take\s+)?(?:the\s+)?(?:integrate|integral\s+of|antiderivative\s+of)\s+(.+?)"
                  r"(?:\s+d([a-z]))?(?:\s+(?:with\s+respect\s+to|wrt)\s+([a-z]))?(?:\s+from\s+(\S+)\s+to\s+(\S+))?$", t, re.I)
    if im:
        f, var = im.group(1), im.group(2) or im.group(3) or "x"
        lo, hi = im.group(4) or "", im.group(5) or ""
        r = M.solve("integrate", f, var, lo=lo, hi=hi)
        if not r.get("ok"):
            return f"I couldn't integrate that: {r.get('why', '')}".strip()
        if lo and hi:
            return f"∫ from {lo} to {hi} of {f} d{var} = {_pretty(r['result'])}."
        return f"∫ {f} d{var} = {_pretty(r['result'])} + C."
    dm = re.match(r"^(?:what(?:'s|\s+is)\s+|find\s+|compute\s+|calculate\s+|take\s+)?(?:the\s+)?(?:derivative\s+of|differentiate|d/d([a-z]))\s*(.+?)"
                  r"(?:\s+(?:with\s+respect\s+to|wrt)\s+([a-z]))?$", t, re.I)
    if dm:
        var = dm.group(1) or dm.group(3) or "x"
        f = dm.group(2)
        r = M.solve("diff", f, var)
        if not r.get("ok"):
            return f"I couldn't differentiate that: {r.get('why', '')}".strip()
        return f"d/d{var} [{f}] = {_pretty(r['result'])}."
    lm = re.match(r"^(?:what(?:'s|\s+is)\s+|find\s+|compute\s+)?(?:the\s+)?limit\s+of\s+(.+?)\s+as\s+([a-z])\s*(?:->|→|goes\s+to|approaches|tends\s+to)\s*(.+)$", t, re.I)
    if lm:
        at = lm.group(3).replace("infinity", "oo").replace("∞", "oo")
        r = M.solve("limit", lm.group(1), lm.group(2), at=at)
        if not r.get("ok"):
            return f"I couldn't take that limit: {r.get('why', '')}".strip()
        return f"The limit is {_pretty(r['result'])}."
    pm = re.match(r"^(simplify|factor|expand)\s+(.+)$", t, re.I)
    if pm:
        r = M.solve(pm.group(1).lower(), pm.group(2))
        if not r.get("ok"):
            return None
        return f"{_pretty(r['result'])}."
    return None


_MATHY = re.compile(r"[\d^*/+=()\[\]']|\b(?:sin|cos|tan|sec|csc|cot|exp|ln|log|sqrt|sinh|cosh|tanh|arctan|arcsin|arccos|pi)\b|\b[a-z]\b(?!')", re.I)
_MATH_WORDS = re.compile(r"\b(?:what(?:'s| is| are)|find|compute|calculate|take|get|give|me|the|of|check|verify|my|this|answer|work|math|maths|step|steps|"
                         r"result|solution|is|derivative|integral|antiderivative|limit|integrate|differentiate|solve|simplify|factor|expand|"
                         r"eigen\s?values|eigen\s?vectors|determinant|inverse|matrix|with|respect|to|from|as|goes|approaches|a|an|equal|right|correct)\b", re.I)


def sk_math(conn, text, low, m):
    import atelier_mathcheck as M

    if not _MATHY.search(_MATH_WORDS.sub(" ", text)):
        return None  # "integrate the new papers", "solve this problem" — words, not maths
    reply = None
    fn = getattr(M, "answer", None)  # the study builder's single entry point, when present
    if callable(fn):
        try:
            r = fn(text)
            if isinstance(r, str):
                reply = r
            elif isinstance(r, dict) and (r.get("ok") is not False or r.get("reply") or r.get("text")):
                reply = r.get("reply") or r.get("text") or r.get("say") or r.get("answer")
        except Exception:
            reply = None
    if not reply:
        try:
            reply = math_answer(text)
        except Exception:
            reply = None
    if (not reply or reply.startswith("I couldn't")) and _ac()._brain_online():
        return None
    if not reply:
        reply = "I couldn't read that maths. Try plain forms like x^2*sin(x), or y'' + 4y = 0."
    return _out("math", reply, speak="Here's the working." if len(reply) > 90 else re.sub(r"\^", " to the ", reply))


# ---------------------------------------------------------------------------
# Small talk when the brain is off (with a brain on, it answers in its own voice)
# ---------------------------------------------------------------------------
_TALK_RX = (
    r"^(?P<hi>(?:hey|hi|hello|yo|sup|hiya|howdy|heya)(?:\s+(?:there|atelier|again))?|good\s+(?:afternoon|evening))"
    r"|^(?P<ty>(?:thanks?|thank\s+u|ty|cheers|appreciate\s+it|thx)(?:\s+(?:you|so\s+much|a\s+lot|very\s+much|again|atelier))*|(?:that\s+)?(?:worked|perfect|great|nice|awesome|cool)(?:,?\s+thanks?)(?:\s+you)?)"
    r"|^(?P<ack>(?:that\s+)?(?:worked|perfect|great|nice|awesome|cool|sounds\s+good|got\s+it|ok(?:ay)?\s+cool))"
    r"|^(?P<how>how\s+are\s+you(?:\s+doing)?(?:\s+today)?|how'?s\s+it\s+going|what'?s\s+up)"
    r"|^(?P<tired>(?:i'?m|i\s+am|feeling)\s+(?:so\s+|really\s+|kinda\s+|pretty\s+)?(?:tired|exhausted|sleepy|burnt\s+out|burned\s+out|stressed|fried|overwhelmed))"
)


def sk_talk(conn, text, low, m):
    if _ac()._brain_online():
        return None
    gd = m.groupdict()
    n = _ac()._name()
    if gd.get("hi"):
        return _out("smalltalk", f"Hey{', ' + n if n else ''}. What are we working on?")
    if gd.get("ty"):
        return _out("smalltalk", "Anytime.")
    if gd.get("ack"):
        return _out("smalltalk", "Good.")
    if gd.get("how"):
        return _out("smalltalk", "Running fine on my end. What's next?")
    return _out("smalltalk", "Then take ten minutes. Say “10 minute timer” and I'll call you back, or “wrap up” to close the day.")


# ---------------------------------------------------------------------------
# Table
# ---------------------------------------------------------------------------
_E = r"\W*$"
DEFS: list[tuple[str, str, Callable[..., Any]]] = [
    ("math", _MATH_RX, sk_math),
    ("reminder_done", _DONE_RX, sk_done),
    ("timer_left", _TIMER_LEFT_RX, sk_timer_left),
    ("exam_ask", _EXAM_ASK_RX, sk_exam_ask),
    ("reminder_list", _LIST_RX, sk_agenda),
    ("exam", _EXAM_SET_RX, sk_exam_set),
    ("deadline", _DUE_RX, sk_deadline),
    ("note", _NOTE_RX, sk_note),
    ("progress", _PROG_RX, sk_progress),
    ("cards", _CARDS_RX, sk_cards),
    ("study_session", _SESSION_RX, sk_session),
    ("course", _SHELF_RX, sk_shelf),
    ("checkin", _CHECKIN_RX, sk_checkin),
    ("smalltalk", _TALK_RX, sk_talk),
]
REPLACES = {"reminder_done", "checkin"}

# --- df-math: show the steps, hint ladder, mistake journal (atelier_tutor); wraps the maths route above ---
try:
    import atelier_tutor as _tutor

    DEFS = _tutor.install(DEFS)
except Exception as _exc:  # pragma: no cover - keep everyday routing alive if the tutor module breaks
    print(f"[chatroute] math tutor off: {_exc}")
# --- end df-math ---


# --- df-view: graph asks ("plot sin(x)/x", "slope field for y' = x - y") -> plot skill; data rides in meta.ui_actions ---
def sk_plot(conn, text, low, m):
    import atelier_plot

    res = atelier_plot.plot(text)
    if not res.get("ok"):
        sure = re.search(r"\b(?:slope|direction|vector)\s+field|phase\s+(?:portrait|plane)|\bsurface\b|=", low)
        if not sure and _ac()._brain_online():
            return None  # "plot my week" and friends: let the brain take it
        return _out("plot", f"{res.get('error') or 'I could not plot that.'} Try: plot sin(x)/x, or slope field for y' = x - y.")
    line = res["text"]
    if res["kind"] in ("slope", "phase"):
        line += " Click the graph to add a solution through that point."
    elif res["kind"] == "surface" and res.get("view") != "contour":
        line += " Drag to turn it."
    return _out("plot", line, speak=res["text"].split(":")[0] + " is on screen.",
                ui_actions=[{"type": "plot", "plot": res}],
                tool_events=[{"tool": "plot", "status": "ok", "summary": res["kind"]}])


def _df_view_install() -> None:
    import atelier_plot

    if not any(n == "plot" for n, _p, _f in DEFS):
        DEFS.insert(0, ("plot", atelier_plot.ASK_RX, sk_plot))


_df_view_install()
# --- end df-view ---


def _wrap(rx: str) -> str:
    # every alternative in a DEFS pattern starts with ^; anchor the end once for all of them
    return r"(?:" + rx + r")" + _E


SKILLS: list[tuple[str, re.Pattern[str], Callable[..., Any]]] = [(n, re.compile(_wrap(p), re.I), f) for n, p, f in DEFS]


def whole_only(text: str) -> bool:
    """Utterances that must not be split into a chain ("nice, thanks")."""
    return any(n == "smalltalk" and p.match(re.sub(r"\s+", " ", text).strip().rstrip(" ?!.")) for n, p, _f in SKILLS)


def install(skills: list[tuple[str, re.Pattern[str], Callable[..., Any]]]) -> list[tuple[str, re.Pattern[str], Callable[..., Any]]]:
    """Our skills first, then the companion's own minus the ones we replace."""
    return SKILLS + [s for s in skills if s[0] not in REPLACES]
