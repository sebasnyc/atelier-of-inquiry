"""A.T.E.L.I.E.R. scheduler: push hub, time parsing, reminders/timers, daily jobs (brief, wrap nudge, arXiv watch)."""

from __future__ import annotations

import datetime as dt
import itertools
import json
import os
import queue
import re
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import deque
from typing import Any, Callable

import db


# ---------------------------------------------------------------------------
# Push hub
# ---------------------------------------------------------------------------
class Hub:
    def __init__(self) -> None:
        self.subs: set[queue.Queue] = set()
        self.fns: list[Callable[[dict], None]] = []
        self.ring: deque[dict] = deque(maxlen=50)
        self.lock = threading.Lock()
        self.seq = itertools.count(1)
        self.woke = 0.0

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=200)
        with self.lock:
            self.subs.add(q)
        self.woke = time.time()
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self.lock:
            self.subs.discard(q)

    def listen(self, fn: Callable[[dict], None]) -> None:
        with self.lock:
            if fn not in self.fns:
                self.fns.append(fn)

    def unlisten(self, fn: Callable[[dict], None]) -> None:
        with self.lock:
            if fn in self.fns:
                self.fns.remove(fn)

    def clients(self) -> int:
        return len(self.subs)

    def publish(self, ev: dict[str, Any]) -> dict[str, Any]:
        ev = dict(ev)
        ev.setdefault("type", "bubble")
        ev.setdefault("text", "")
        ev.setdefault("speak", False)
        ev.setdefault("ts", time.time())
        ev.setdefault("id", f"{ev['type']}-{next(self.seq)}-{int(ev['ts'])}")
        with self.lock:
            self.ring.append(ev)
            subs, fns = list(self.subs), list(self.fns)
        for q in subs:
            try:
                q.put_nowait(ev)
            except queue.Full:
                pass
        for fn in fns:
            try:
                fn(ev)
            except Exception:
                pass
        return ev

    def since(self, ts: float) -> list[dict]:
        with self.lock:
            return [e for e in self.ring if e["ts"] > ts]


hub = Hub()


def publish(type_: str, text: str = "", *, speak: bool = False, **extra: Any) -> dict:
    return hub.publish({"type": type_, "text": text, "speak": speak, **extra})


def wake() -> None:
    hub.woke = time.time()


# ---------------------------------------------------------------------------
# Time parsing
# ---------------------------------------------------------------------------
_NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
        "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty-five": 45,
        "fifty": 50, "sixty": 60, "ninety": 90, "couple": 2, "few": 3}
_UNIT = {"s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1, "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
         "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600, "day": 86400, "days": 86400, "week": 604800, "weeks": 604800}
_NUMW = r"half an?|\d+(?:\.\d+)?|a|an|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty-five|forty|fifty|sixty|ninety|(?:a\s+)?couple(?:\s+of)?|(?:a\s+)?few"
_DUR = rf"(?:{_NUMW})\s*-?\s*(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|[smh])\b(?:\s+and\s+a\s+half)?"
_DUR_RE = re.compile(rf"({_NUMW})\s*-?\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|[smh])\b(\s+and\s+a\s+half)?", re.I)
_WD = {"monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2, "thursday": 3, "thu": 3, "thur": 3,
       "thurs": 3, "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6}
_WDN = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_WDF = r"monday|tuesday|wednesday|thursday|friday|saturday|sunday"
_WDP = r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tues|tue|wed|thurs|thur|thu|fri|sat|sun"
_MON = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_PARTS = {"morning": (9, 0), "afternoon": (15, 0), "evening": (18, 0), "night": (20, 0), "tonight": (20, 0),
          "noon": (12, 0), "midday": (12, 0), "midnight": (0, 0)}
_CLOCK = re.compile(r"(?:\bat\s+|@\s*)(\d{1,2})(?::(\d{2}))?(?:\s*([ap])\.?\s*m\b\.?)?|\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\b\.?|\b(\d{1,2}):(\d{2})\b", re.I)


def parse_duration(text: str) -> int:
    total = 0.0
    for num, unit, half in _DUR_RE.findall(text or ""):
        n = re.sub(r"^a\s+|\s+of$", "", num.lower().strip())
        if n.startswith("half"):
            val = 0.5
        else:
            try:
                val = float(n)
            except ValueError:
                val = float(_NUM.get(n, 0))
        if half:
            val += 0.5
        total += val * _UNIT[unit.lower()]
    return int(round(total))


def _hm(h: int, m: int, ap: str | None) -> tuple[int, int, bool]:
    ap = (ap or "").lower()
    if ap == "p" and h < 12:
        h += 12
    elif ap == "a" and h == 12:
        h = 0
    return h % 24, m % 60, bool(ap) or h >= 13 or h == 0


def _days_match(repeat: str, d: dt.date) -> bool:
    wd = d.weekday()
    if repeat == "daily":
        return True
    if repeat == "weekdays":
        return wd < 5
    if repeat == "weekends":
        return wd >= 5
    if repeat.startswith("weekly:"):
        return str(wd) in repeat[7:].split(",")
    return False


def next_occurrence(repeat: str, after: dt.datetime, hh: int, mm: int, base: dt.datetime | None = None) -> dt.datetime | None:
    if repeat.startswith("interval:"):
        step = max(60, int(repeat.split(":", 1)[1] or 0))
        t = base or after
        while t <= after:
            t += dt.timedelta(seconds=step)
        return t
    for i in range(0, 15):
        d = after.date() + dt.timedelta(days=i)
        if _days_match(repeat, d):
            cand = dt.datetime.combine(d, dt.time(hh, mm))
            if cand > after:
                return cand
    return None


def parse_when(text: str, now: dt.datetime | None = None) -> dict[str, Any]:
    """'call mom at 5pm' → {'due': datetime|None, 'repeat': '', 'text': 'call mom'}."""
    now = (now or dt.datetime.now()).replace(microsecond=0)
    src = " " + (text or "") + " "
    low = src.lower()
    cut: list[tuple[int, int]] = []

    def take(m: re.Match) -> None:
        cut.append(m.span())

    repeat, day, hm, explicit = "", None, None, False
    rel = re.search(rf"\bin\s+({_DUR}(?:\s*(?:,|and)?\s*{_DUR})*)", low)
    ev = re.search(rf"\bevery\s+({_DUR})", low) or re.search(rf"\bevery\s+(minute|hour)\b", low)
    if ev:
        secs = parse_duration(ev.group(1)) or (60 if ev.group(1) == "minute" else 3600 if ev.group(1) == "hour" else 0)
        if secs:
            take(ev)
            repeat = f"interval:{max(60, secs)}"
            rel = None
            day = now + dt.timedelta(seconds=max(60, secs))
            hm = (day.hour, day.minute)
    if not repeat:
        m = re.search(rf"\b(?:every|each)\s+((?:{_WDP})s?(?:\s*(?:,|and|&)\s*(?:{_WDP})s?)*)\b", low)
        if m:
            take(m)
            repeat = "weekly:" + ",".join(sorted({str(_WD[w.rstrip('s') if w.rstrip('s') in _WD else w]) for w in re.findall(_WDP + r"s?", m.group(1))}))
        else:
            m = re.search(r"\b(?:every|each)\s+(day|morning|afternoon|evening|night|weekday|weekdays|weekend|weekends|week)\b|\b(daily|nightly|weekdays|weekends|weekly)\b", low)
            if m:
                take(m)
                w = m.group(1) or m.group(2)
                repeat = {"weekday": "weekdays", "weekdays": "weekdays", "weekend": "weekends", "weekends": "weekends",
                          "week": f"weekly:{now.weekday()}", "weekly": f"weekly:{now.weekday()}"}.get(w, "daily")
                if w in _PARTS:
                    hm = _PARTS[w]
                elif w == "nightly":
                    hm = _PARTS["night"]
    if rel and not repeat:
        secs = parse_duration(rel.group(1))
        if secs > 0:
            take(rel)
            m = re.search(r"\bfrom now\b", low)
            if m:
                take(m)
            return {"due": now + dt.timedelta(seconds=secs), "repeat": "", "text": _clean(src, cut)}
    m = re.search(r"\b(?:the\s+)?day after tomorrow\b", low)
    if m:
        take(m)
        day = now.date() + dt.timedelta(days=2)
    elif re.search(r"\btomorrow\b", low):
        m = re.search(r"\btomorrow\b", low)
        take(m)
        day = now.date() + dt.timedelta(days=1)
    elif re.search(r"\btoday\b", low):
        take(re.search(r"\btoday\b", low))
        day = now.date()
    from_wd = False
    if day is None and not repeat:
        m = re.search(rf"\b(?:(?:on|this|next|coming)\s+)?({_WDF})\b|\b(?:on|this|next|coming)\s+({_WDP})\b", low)
        if m:
            take(m)
            wd = _WD[m.group(1) or m.group(2)]
            ahead = (wd - now.weekday()) % 7
            if ahead == 0 or "next" in m.group(0):
                ahead = ahead or 7
            day = now.date() + dt.timedelta(days=ahead)
            from_wd = True
        else:
            day = _date_phrase(low, now, take)  # df-chat: "dec 31", "the 20th", "1/5", "3rd of march"
    m = _CLOCK.search(low)
    if m and not (repeat.startswith("interval:")):
        g = m.groups()
        h, mi, ap = (g[0], g[1], g[2]) if g[0] else (g[3], g[4], g[5]) if g[3] else (g[6], g[7], None)
        hh, mm, explicit = _hm(int(h), int(mi or 0), ap)
        if int(h) <= 24:
            take(m)
            hm = (hh, mm)
    if hm is None or not explicit:
        m = re.search(r"\b(?:(?:this|in the|at|tomorrow)\s+)?(morning|afternoon|evening|tonight|night|noon|midday|midnight)\b", low)
        if m:
            w = m.group(1)
            if hm is None:
                hm = _PARTS[w]
                explicit = True
            elif not explicit and w in ("afternoon", "evening", "tonight", "night") and hm[0] < 12:
                hm, explicit = (hm[0] + 12, hm[1]), True
            elif not explicit and w == "morning":
                explicit = True
            if w == "tonight" and day is None:
                day = now.date()
            take(m)
    if day is None and hm is None and not repeat:
        return {"due": None, "repeat": "", "text": (text or "").strip()}
    if repeat:
        hh, mm = hm or (9, 0)
        if hm is not None and not explicit and 1 <= hh <= 6:  # df-chat: "every monday at 3" means 3 PM
            hh += 12
        if repeat.startswith("interval:"):
            due = day if isinstance(day, dt.datetime) else now + dt.timedelta(seconds=int(repeat[9:]))
        else:
            due = next_occurrence(repeat, now, hh, mm)
        return {"due": due, "repeat": repeat, "text": _clean(src, cut)}
    # --- df-chat: bare hours read the way people mean them (1-6 → PM, 7-11 → AM unless already gone today) ---
    date_only = hm is None
    if hm is None:
        hm, explicit = (9, 0), True
    hh, mm = hm
    if not explicit and 1 <= hh <= 6:
        hh += 12
    due = dt.datetime.combine(day or now.date(), dt.time(hh, mm))
    if due <= now and due.date() == now.date():
        if not explicit and hh < 12 and due + dt.timedelta(hours=12) > now:
            due += dt.timedelta(hours=12)
        elif date_only and day is not None:
            due = now.replace(second=0) + dt.timedelta(hours=1) - dt.timedelta(minutes=now.minute)
        else:
            due += dt.timedelta(days=7 if from_wd else 1)
    # --- end df-chat ---
    return {"due": due, "repeat": "", "text": _clean(src, cut)}


# --- df-chat: calendar dates in reminders ---
_MONP = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"


def _date_phrase(low: str, now: dt.datetime, take: Callable[[re.Match], None]) -> dt.date | None:
    """A calendar date in `low`, rolled forward to the next one that hasn't passed: 'dec 31', 'march 3rd, 2027',
    '3rd of march', 'on the 20th', 'on 1/5' (month/day). Spans found are passed to `take`."""
    def mk(y: int, mo: int, d: int, year_given: bool) -> dt.date | None:
        try:
            day = dt.date(y, mo, d)
        except ValueError:
            return None
        if day < now.date() and not year_given:
            try:
                day = day.replace(year=y + 1)
            except ValueError:
                return None
        return day

    m = re.search(rf"\b(?:on\s+|by\s+)?{_MONP}\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s*(\d{{4}}))?", low)
    if m:
        take(m)
        return mk(int(m.group(3) or now.year), _MON[m.group(1)], int(m.group(2)), bool(m.group(3)))
    m = re.search(rf"\b(?:on\s+|by\s+)?(?:the\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONP}(?:,?\s*(\d{{4}}))?(?![a-z])", low)
    if m:
        take(m)
        return mk(int(m.group(3) or now.year), _MON[m.group(2)], int(m.group(1)), bool(m.group(3)))
    m = re.search(r"(?:\b(?:on|by|due)\s+|^\s*)(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", low)
    if m and 1 <= int(m.group(1)) <= 12:
        take(m)
        y = int(m.group(3)) if m.group(3) else now.year
        y = y + 2000 if y < 100 else y
        return mk(y, int(m.group(1)), int(m.group(2)), bool(m.group(3)))
    m = re.search(r"\b(?:on\s+|by\s+)?the\s+(\d{1,2})(?:st|nd|rd|th)\b", low)
    if m:
        take(m)
        d = int(m.group(1))
        y, mo = now.year, now.month
        for _ in range(3):
            try:
                cand = dt.date(y, mo, d)
                if cand >= now.date():
                    return cand
            except ValueError:
                pass
            y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    return None
# --- end df-chat ---


def _clean(src: str, cut: list[tuple[int, int]]) -> str:
    merged: list[list[int]] = []
    for a, b in sorted(cut):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    out = src
    for a, b in reversed(merged):
        out = out[:a] + " " + out[b:]
    out = re.sub(r"\s+", " ", out).strip(" ,.;:-")
    out = re.sub(r"^(?:(?:please\s+)?remind me|and|then)\s+", "", out, flags=re.I)
    out = re.sub(r"^(?:to|that|about|for|me to)\s+", "", out, flags=re.I)
    out = re.sub(r"\s+(?:at|on|by|for|to|and|this|next)$", "", out, flags=re.I)
    return out.strip(" ,.;:-")


def fmt_when(due: dt.datetime | None, repeat: str = "", now: dt.datetime | None = None) -> str:
    if due is None:
        return ""
    now = now or dt.datetime.now()
    clock = due.strftime("%I:%M %p").lstrip("0").replace(":00 ", " ")
    if repeat.startswith("interval:"):
        secs = int(repeat[9:])
        unit = f"{secs // 3600} hours" if secs % 3600 == 0 and secs >= 7200 else "hour" if secs == 3600 else f"{secs // 60} minutes" if secs != 60 else "minute"
        return f"every {unit}, next at {clock}"
    if repeat == "daily":
        return f"every day at {clock}"
    if repeat == "weekdays":
        return f"weekdays at {clock}"
    if repeat == "weekends":
        return f"weekends at {clock}"
    if repeat.startswith("weekly:"):
        days = [_WDN[int(d)] for d in repeat[7:].split(",") if d.isdigit()]
        return f"every {' and '.join(days) if len(days) < 3 else ', '.join(days)} at {clock}"
    delta = (due - now).total_seconds()
    if 0 < delta < 60:
        secs = max(1, round(delta))
        return f"in {secs} second{'s' * (secs != 1)}"
    if 0 < delta < 3600:
        mins = max(1, round(delta / 60))
        return f"in {mins} minute{'s' * (mins != 1)}"
    if due.date() == now.date():
        return f"at {clock} today"
    if due.date() == now.date() + dt.timedelta(days=1):
        return f"tomorrow at {clock}"
    if (due.date() - now.date()).days < 7:
        return f"{_WDN[due.weekday()]} at {clock}"
    return f"{due:%B} {due.day} at {clock}"


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------
_SCHEMA = """
CREATE TABLE IF NOT EXISTS companion_schedule (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    due_ts REAL NOT NULL,
    repeat TEXT NOT NULL DEFAULT '',
    seconds INTEGER NOT NULL DEFAULT 0,
    mem_id INTEGER,
    status TEXT NOT NULL DEFAULT 'active',
    created_ts REAL NOT NULL,
    fired_ts REAL
);
CREATE INDEX IF NOT EXISTS idx_csched_due ON companion_schedule(status, due_ts);
CREATE TABLE IF NOT EXISTS arxiv_watch (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    query TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    last_run TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS arxiv_hits (
    arxiv_id TEXT PRIMARY KEY,
    watch_id INTEGER,
    title TEXT NOT NULL,
    authors TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    published TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'new',
    found_at TEXT NOT NULL
);
"""
DEFAULT_WATCH = "cat:physics.plasm-ph AND (abs:tokamak OR abs:stellarator)"
_READY: set[str] = set()


def ensure(conn: sqlite3.Connection) -> None:
    key = str(db.DB_PATH)
    if key in _READY:
        return
    conn.executescript(_SCHEMA)
    if not conn.execute("SELECT 1 FROM arxiv_watch LIMIT 1").fetchone() and not db.get_meta(conn, "companion.watch_seeded"):
        conn.execute("INSERT OR IGNORE INTO arxiv_watch (query, created_at) VALUES (?, ?)", (DEFAULT_WATCH, db._now_iso()))
        db.set_meta(conn, "companion.watch_seeded", "1")
    conn.commit()
    _READY.add(key)


def _row(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    due = dt.datetime.fromtimestamp(d["due_ts"])
    d["due_at"] = due.isoformat(timespec="seconds")
    d["when"] = fmt_when(due, d.get("repeat") or "")
    d["remaining"] = max(0, round(d["due_ts"] - time.time()))
    return d


def add_reminder(conn: sqlite3.Connection, text: str, due: dt.datetime | None, repeat: str = "") -> dict[str, Any]:
    import jarvis_engine as je

    ensure(conn)
    item = je.add_memory(conn, text, category="reminder", due_at=due.isoformat(timespec="minutes") if due else "")
    out = {"mem_id": item["id"], "text": item["content"], "due_at": item.get("due_at") or "", "repeat": repeat, "when": fmt_when(due, repeat)}
    if due is not None:
        cur = conn.execute("INSERT INTO companion_schedule (kind, text, due_ts, repeat, mem_id, created_ts) VALUES ('reminder', ?, ?, ?, ?, ?)",
                           (item["content"], due.timestamp(), repeat, item["id"], time.time()))
        conn.commit()
        out["schedule_id"] = cur.lastrowid
    return out


def add_timer(conn: sqlite3.Connection, seconds: int, label: str = "timer") -> dict[str, Any]:
    ensure(conn)
    seconds = max(1, min(int(seconds), 7 * 86400))
    now = time.time()
    cur = conn.execute("INSERT INTO companion_schedule (kind, text, due_ts, seconds, created_ts) VALUES ('timer', ?, ?, ?, ?)",
                       ((label or "timer")[:60], now + seconds, seconds, now))
    conn.commit()
    t = _row(conn.execute("SELECT * FROM companion_schedule WHERE id = ?", (cur.lastrowid,)).fetchone())
    publish("state", "", state="timer_set", timer=t)
    return t


def list_timers(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    ensure(conn)
    return [_row(r) for r in conn.execute("SELECT * FROM companion_schedule WHERE kind = 'timer' AND status = 'active' ORDER BY due_ts")]


def cancel_timer(conn: sqlite3.Connection, tid: int | None = None) -> int:
    ensure(conn)
    if tid:
        cur = conn.execute("UPDATE companion_schedule SET status = 'cancelled' WHERE kind = 'timer' AND status = 'active' AND id = ?", (int(tid),))
    else:
        cur = conn.execute("UPDATE companion_schedule SET status = 'cancelled' WHERE kind = 'timer' AND status = 'active'")
    conn.commit()
    if cur.rowcount:
        publish("state", "", state="timer_cancel", timer_id=tid)
    return cur.rowcount


def cancel_for_memory(conn: sqlite3.Connection, mem_id: int, stop_repeat: bool = True) -> None:
    ensure(conn)
    sql = "UPDATE companion_schedule SET status = 'cancelled' WHERE mem_id = ? AND status = 'active'"
    if not stop_repeat:
        sql += " AND repeat = ''"
    conn.execute(sql, (mem_id,))
    conn.commit()


# --- r2-cmds: snooze / change / undo helpers -------------------------------
SNOOZE_CHOICES = (5, 10, 30, 60)


def get_row(conn: sqlite3.Connection, sid: int) -> dict[str, Any] | None:
    ensure(conn)
    r = conn.execute("SELECT * FROM companion_schedule WHERE id = ?", (int(sid),)).fetchone()
    return _row(r) if r else None


def snapshot_row(conn: sqlite3.Connection, sid: int | None, mem_id: int | None = None) -> dict[str, Any]:
    """Enough state to put a reminder back exactly as it was (for undo)."""
    out: dict[str, Any] = {"sid": sid, "mem_id": mem_id}
    r = conn.execute("SELECT * FROM companion_schedule WHERE id = ?", (int(sid),)).fetchone() if sid else None
    if r:
        out.update(due_ts=r["due_ts"], status=r["status"], fired_ts=r["fired_ts"], repeat=r["repeat"])
        out["mem_id"] = out["mem_id"] or r["mem_id"]
    if out["mem_id"]:
        m = conn.execute("SELECT status, due_at FROM jarvis_memory WHERE id = ?", (out["mem_id"],)).fetchone()
        if m:
            out.update(mem_status=m["status"], mem_due_at=m["due_at"])
    return out


def restore_row(conn: sqlite3.Connection, snap: dict[str, Any]) -> None:
    if snap.get("sid") and "due_ts" in snap:
        conn.execute("UPDATE companion_schedule SET due_ts = ?, status = ?, fired_ts = ? WHERE id = ?",
                     (snap["due_ts"], snap["status"], snap.get("fired_ts"), snap["sid"]))
    if snap.get("mem_id") and "mem_status" in snap:
        conn.execute("UPDATE jarvis_memory SET status = ?, due_at = ?, updated_at = ? WHERE id = ?",
                     (snap["mem_status"], snap.get("mem_due_at") or "", db._now_iso(), snap["mem_id"]))
    conn.commit()


def _touch_mem(conn: sqlite3.Connection, mem_id: int | None, due: dt.datetime, repeat: str = "") -> None:
    if mem_id and not repeat:
        conn.execute("UPDATE jarvis_memory SET status = 'active', due_at = ?, updated_at = ? WHERE id = ?",
                     (due.isoformat(timespec="minutes"), db._now_iso(), mem_id))


def set_due(conn: sqlite3.Connection, sid: int | None, due: dt.datetime, mem_id: int | None = None, text: str = "") -> dict[str, Any]:
    """Move a reminder to `due` (reactivating it if it already fired). With no schedule row, make one for mem_id."""
    ensure(conn)
    r = conn.execute("SELECT * FROM companion_schedule WHERE id = ?", (int(sid),)).fetchone() if sid else None
    if r is None:
        if not mem_id:
            raise ValueError("no reminder to move")
        if not text:
            m = conn.execute("SELECT content FROM jarvis_memory WHERE id = ?", (mem_id,)).fetchone()
            text = m["content"] if m else "reminder"
        cur = conn.execute("INSERT INTO companion_schedule (kind, text, due_ts, mem_id, created_ts) VALUES ('reminder', ?, ?, ?, ?)",
                           (text, due.timestamp(), mem_id, time.time()))
        sid = cur.lastrowid
        repeat = ""
    else:
        conn.execute("UPDATE companion_schedule SET due_ts = ?, status = 'active' WHERE id = ?", (due.timestamp(), sid))
        mem_id, repeat = mem_id or r["mem_id"], r["repeat"]
    _touch_mem(conn, mem_id, due, repeat)
    conn.commit()
    return get_row(conn, sid)  # type: ignore[return-value]


def snooze(conn: sqlite3.Connection, sid: int, seconds: int, now: float | None = None) -> dict[str, Any]:
    """Snooze a reminder. A fired one (or a repeating one) gets a one-off copy `seconds` from now; a pending one is pushed back."""
    ensure(conn)
    now = now or time.time()
    seconds = max(60, min(int(seconds), 7 * 86400))
    r = conn.execute("SELECT * FROM companion_schedule WHERE id = ? AND kind = 'reminder'", (int(sid),)).fetchone()
    if r is None:
        raise ValueError(f"no reminder #{sid}")
    if r["status"] == "active" and not r["fired_ts"] and not r["repeat"]:
        due = dt.datetime.fromtimestamp(max(now, r["due_ts"]) + seconds).replace(microsecond=0)
        conn.execute("UPDATE companion_schedule SET due_ts = ? WHERE id = ?", (due.timestamp(), sid))
        _touch_mem(conn, r["mem_id"], due)
        conn.commit()
        return {**get_row(conn, sid), "created": False}  # type: ignore[dict-item]
    if r["status"] == "cancelled":
        raise ValueError("that reminder was cancelled")
    due = dt.datetime.fromtimestamp(now + seconds).replace(microsecond=0)
    cur = conn.execute("INSERT INTO companion_schedule (kind, text, due_ts, mem_id, created_ts) VALUES ('reminder', ?, ?, ?, ?)",
                       (r["text"], due.timestamp(), r["mem_id"], now))
    if r["mem_id"] and not r["repeat"]:
        _touch_mem(conn, r["mem_id"], due)
    conn.commit()
    return {**get_row(conn, cur.lastrowid), "created": True, "snoozed_from": sid}  # type: ignore[dict-item]


def reminder_actions(sid: int) -> list[dict[str, Any]]:
    """Buttons a UI can show on a fired reminder; POST each to /api/companion/reminder-action."""
    acts = [{"op": "snooze", "minutes": m, "schedule_id": sid,
             "label": f"Snooze {m} min" if m < 60 else "Snooze 1 hour"} for m in SNOOZE_CHOICES]
    return acts + [{"op": "done", "schedule_id": sid, "label": "Done"}]
# --- end r2-cmds ------------------------------------------------------------


def schedule_for(conn: sqlite3.Connection) -> dict[int, dict[str, Any]]:
    ensure(conn)
    return {r["mem_id"]: _row(r) for r in conn.execute(
        "SELECT * FROM companion_schedule WHERE kind = 'reminder' AND status = 'active' AND mem_id IS NOT NULL ORDER BY due_ts DESC")}


def upcoming(conn: sqlite3.Connection, limit: int = 30) -> list[dict[str, Any]]:
    ensure(conn)
    return [_row(r) for r in conn.execute(
        "SELECT * FROM companion_schedule WHERE kind = 'reminder' AND status = 'active' ORDER BY due_ts LIMIT ?", (limit,))]


# ---------------------------------------------------------------------------
# arXiv watch
# ---------------------------------------------------------------------------
_ATOM = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}


def infer_domain(category: str, title: str = "", summary: str = "") -> tuple[str, str]:
    cat = (category or "").lower()
    t = f"{title} {summary}".lower()
    has = lambda *w: any(x in t for x in w)  # noqa: E731
    if cat.startswith("physics.plasm-ph") or (cat.startswith(("physics", "nucl", "astro")) and has("plasma", "tokamak", "stellarator", "fusion")):
        if has("surrogate", "neural", "machine learning", "deep learning"):
            sub = "AI & Surrogates for Plasma"
        elif has("tokamak", "stellarator", "magnetic confinement", "divertor", "iter", "sparc"):
            sub = "Magnetic Confinement & Tokamaks"
        elif has("laser", "inertial", "icf", "ignition"):
            sub = "Inertial Confinement & Laser-Plasma"
        elif has("solar", "magnetospher", "astrophys", "space plasma", "solar wind"):
            sub = "Space & Astrophysical Plasmas"
        elif has("thruster", "low-temperature", "low temperature", "discharge", "propulsion"):
            sub = "Low-Temperature & Propulsion Plasmas"
        else:
            sub = "Plasma Theory & Gyrokinetics"
        return "Plasma Physics", sub
    if has("retrieval-augmented", "retrieval augmented", " rag ", "rag:", "graphrag"):
        sub = "GraphRAG" if has("graph") else "Agentic & Active RAG" if has("agent") else "RAG Evaluation & Security" if has("evaluat", "attack", "poison") else "Foundational RAG"
        return "RAG", sub
    if cat.startswith("cs.ir"):
        return "RAG", "Hybrid Retrieval & Reranking"
    if has("quantiz", "on-device", "edge device", "llama.cpp", "kv cache", "small language model"):
        return "Local AI", "Quantization & Compression" if has("quantiz") else "Inference & KV Cache" if has("kv cache", "inference") else "Small Models & Edge Agents"
    if cat.startswith("cs.ro"):
        return "Robotics & Mechatronics", "Robotics"
    if cat.startswith("cs.cr"):
        return "Cybersecurity", "Fundamentals"
    if cat.startswith(("cs.ai", "cs.lg", "cs.cl", "cs.cv", "cs.ne", "stat.ml", "cs.ma")):
        return "AI & Machine Learning", "Generative AI" if has("language model", "llm", "diffusion", "generative") else "Machine Learning"
    if cat.startswith(("cs.ar", "cs.et")) or has("microcontroller", "fpga", "embedded"):
        return "Microcontrollers & Embedded Systems", ""
    if cat.startswith(("eess", "physics.app-ph", "cond-mat.mtrl", "physics.ins-det")):
        return "Materials, Electrical & Applied Engineering", "Materials" if "mtrl" in cat else "Electrical Engineering"
    if cat.startswith(("cs.pl", "cs.se")):
        return "Coding Languages", "Software Testing" if has("test") else ""
    if cat.startswith("math"):
        return "Engineering Fundamentals", "Linear Algebra" if "math.ra" in cat else "Differential Equations" if "math.ap" in cat or "math.ds" in cat else ""
    if cat.startswith("physics"):
        return "Engineering Fundamentals", "Modern Physics"
    return "AI & Machine Learning" if cat.startswith("cs") else "Engineering Fundamentals", ""


def _arxiv_get(url: str, timeout: float = 25) -> ET.Element:
    req = urllib.request.Request(url, headers={"User-Agent": "ATELIER/1.0 (+https://github.com/)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return ET.fromstring(r.read())


def _entries(root: ET.Element) -> list[dict[str, Any]]:
    out = []
    for e in root.findall("atom:entry", _ATOM):
        raw = (e.findtext("atom:id", "", _ATOM) or "").rsplit("/abs/", 1)[-1]
        aid = re.sub(r"v\d+$", "", raw.strip())
        if not aid:
            continue
        cat = e.find("arxiv:primary_category", _ATOM)
        out.append({
            "arxiv_id": aid,
            "title": " ".join((e.findtext("atom:title", "", _ATOM) or "").split()),
            "summary": " ".join((e.findtext("atom:summary", "", _ATOM) or "").split()),
            "published": (e.findtext("atom:published", "", _ATOM) or "")[:10],
            "authors": ", ".join(a.findtext("atom:name", "", _ATOM) for a in e.findall("atom:author", _ATOM))[:300],
            "category": cat.attrib.get("term", "") if cat is not None else "",
        })
    return out


def arxiv_meta(aid: str) -> dict[str, Any] | None:
    try:
        ents = _entries(_arxiv_get(f"https://export.arxiv.org/api/query?id_list={urllib.parse.quote(aid)}", timeout=8))
    except Exception:
        return None
    return ents[0] if ents else None


def _search_query(q: str) -> str:
    q = q.strip()
    if re.search(r"\b(?:cat|ti|abs|au|all):", q):
        return q
    terms = [t for t in re.findall(r"[\w.-]+", q) if t.lower() not in ("and", "or", "the", "of", "on", "in", "for", "papers", "about")]
    return " AND ".join(f"all:{t}" for t in terms[:6]) or "all:plasma"


def add_watch(conn: sqlite3.Connection, query: str) -> dict[str, Any]:
    ensure(conn)
    q = _search_query(query)[:300]
    conn.execute("INSERT OR IGNORE INTO arxiv_watch (query, created_at) VALUES (?, ?)", (q, db._now_iso()))
    conn.commit()
    return dict(conn.execute("SELECT * FROM arxiv_watch WHERE query = ?", (q,)).fetchone())


def remove_watch(conn: sqlite3.Connection, wid: int) -> bool:
    ensure(conn)
    cur = conn.execute("DELETE FROM arxiv_watch WHERE id = ?", (int(wid),))
    conn.commit()
    return cur.rowcount > 0


def watches(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    ensure(conn)
    return [dict(r) for r in conn.execute("SELECT * FROM arxiv_watch ORDER BY id")]


def hits(conn: sqlite3.Connection, status: str = "new", limit: int = 20) -> list[dict[str, Any]]:
    ensure(conn)
    sql = "SELECT * FROM arxiv_hits" + (" WHERE status = ?" if status else "") + " ORDER BY published DESC, found_at DESC LIMIT ?"
    return [dict(r) for r in conn.execute(sql, ((status, limit) if status else (limit,)))]


def mark_hits(conn: sqlite3.Connection, ids: list[str] | None, status: str = "seen") -> int:
    ensure(conn)
    if ids:
        cur = conn.executemany("UPDATE arxiv_hits SET status = ? WHERE arxiv_id = ?", [(status, i) for i in ids])
    else:
        cur = conn.execute("UPDATE arxiv_hits SET status = ? WHERE status = 'new'", (status,))
    conn.commit()
    return cur.rowcount


def run_watches(conn: sqlite3.Connection, *, per_query: int = 25, pause: float = 3.0) -> dict[str, Any]:
    ensure(conn)
    known = {r[0] for r in conn.execute("SELECT arxiv_id FROM papers WHERE arxiv_id IS NOT NULL AND arxiv_id != ''")}
    new = 0
    errs = []
    for i, w in enumerate(watches(conn)):
        if i:
            time.sleep(pause)
        url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode(
            {"search_query": w["query"], "sortBy": "submittedDate", "sortOrder": "descending", "max_results": per_query})
        try:
            ents = _entries(_arxiv_get(url))
        except Exception as exc:
            errs.append(f"{w['query']}: {exc}")
            continue
        for e in ents:
            if e["arxiv_id"] in known:
                continue
            cur = conn.execute(
                "INSERT OR IGNORE INTO arxiv_hits (arxiv_id, watch_id, title, authors, category, published, summary, found_at) VALUES (?,?,?,?,?,?,?,?)",
                (e["arxiv_id"], w["id"], e["title"], e["authors"], e["category"], e["published"], e["summary"][:1500], db._now_iso()))
            new += cur.rowcount
        conn.execute("UPDATE arxiv_watch SET last_run = ? WHERE id = ?", (db._now_iso(), w["id"]))
        conn.commit()
    return {"new": new, "errors": errs}


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
def _settings() -> dict[str, Any]:
    try:
        import atelier_brain

        return atelier_brain.load_settings()
    except Exception:
        return {}


def _hhmm(v: Any, fb: str) -> tuple[int, int]:
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", str(v or fb))
    m = m or re.fullmatch(r"(\d+):(\d+)", fb)
    return int(m.group(1)), int(m.group(2))


def _idle_seconds() -> float | None:
    if os.name != "nt":
        return None
    try:
        import ctypes

        class LII(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

        li = LII()
        li.cbSize = ctypes.sizeof(LII)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
            return None
        return (ctypes.windll.kernel32.GetTickCount() - li.dwTime) / 1000.0
    except Exception:
        return None


def _present() -> bool:
    if time.time() - hub.woke < 180:
        return True
    idle = _idle_seconds()
    return idle is not None and idle < 90


# ---------------------------------------------------------------------------
# Loop
# ---------------------------------------------------------------------------
class Scheduler:
    def __init__(self) -> None:
        self.thread: threading.Thread | None = None
        self.stop = threading.Event()
        self.busy: set[str] = set()
        self.last_daily = 0.0
        self.last_checkin = time.time()
        self.checkin_idx = 0

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.stop.clear()
        self.thread = threading.Thread(target=self._loop, daemon=True, name="atelier-scheduler")
        self.thread.start()

    def _loop(self) -> None:
        while not self.stop.is_set():
            try:
                with db.get_connection() as conn:
                    ensure(conn)
                    self.tick(conn)
            except Exception as exc:
                print(f"[scheduler] {exc}")
            self.stop.wait(1.0)

    def tick(self, conn: sqlite3.Connection, now: float | None = None) -> None:
        now = now or time.time()
        for r in conn.execute("SELECT * FROM companion_schedule WHERE status = 'active' AND due_ts <= ? ORDER BY due_ts", (now,)).fetchall():
            self._fire(conn, dict(r), now)
        if now - self.last_daily >= 20:
            self.last_daily = now
            self._daily(conn)
            self._maybe_checkin(now)

    def _maybe_checkin(self, now: float) -> None:
        s = _settings()
        if not s.get("checkin_enabled", True):
            return
        try:  # df-chat: waving off a check-in is kept in presence *state*; honour it (and quiet mode) here
            import atelier_presence

            if atelier_presence.checkins_paused(now):
                return
        except Exception:
            pass
        try:
            mins = max(15, min(240, int(s.get("checkin_interval_min", 55) or 55)))
        except (TypeError, ValueError):
            mins = 55
        if now - self.last_checkin < mins * 60:
            return
        if not (hub.clients() and _present()):
            return
        self.last_checkin = now
        trigger_checkin(idx=self.checkin_idx)
        self.checkin_idx += 1

    def _claim(self, conn: sqlite3.Connection, r: dict[str, Any], sql: str, args: tuple) -> bool:
        cur = conn.execute(sql + " AND status = 'active' AND due_ts = ?", (*args, r["due_ts"]))
        conn.commit()
        return cur.rowcount == 1

    def _fire(self, conn: sqlite3.Connection, r: dict[str, Any], now: float) -> None:
        late = now - r["due_ts"] > 600
        if r["kind"] == "timer":
            if not self._claim(conn, r, "UPDATE companion_schedule SET status = 'fired', fired_ts = ? WHERE id = ?", (now, r["id"])):
                return
            lab = r["text"] if r["text"] and r["text"] != "timer" else ""
            publish("timer", f"Your {lab} timer is done." if lab else "Time's up.", speak=True, timer_id=r["id"], label=r["text"],
                    seconds=r["seconds"], late=late)
            return
        mem = conn.execute("SELECT status FROM jarvis_memory WHERE id = ?", (r["mem_id"],)).fetchone() if r["mem_id"] else None
        if r["mem_id"] and (mem is None or (mem["status"] == "done" and not r["repeat"])):
            conn.execute("UPDATE companion_schedule SET status = 'cancelled' WHERE id = ?", (r["id"],))
            conn.commit()
            return
        nxt = None
        if r["repeat"]:
            due = dt.datetime.fromtimestamp(r["due_ts"])
            nxt = next_occurrence(r["repeat"], dt.datetime.fromtimestamp(now), due.hour, due.minute, base=due)
        if nxt is None:
            ok = self._claim(conn, r, "UPDATE companion_schedule SET status = 'fired', fired_ts = ? WHERE id = ?", (now, r["id"]))
        else:
            ok = self._claim(conn, r, "UPDATE companion_schedule SET due_ts = ?, fired_ts = ? WHERE id = ?", (nxt.timestamp(), now, r["id"]))
            if ok and r["mem_id"]:
                conn.execute("UPDATE jarvis_memory SET status = 'active', due_at = ?, updated_at = ? WHERE id = ?",
                             (nxt.isoformat(timespec="minutes"), db._now_iso(), r["mem_id"]))
                conn.commit()
        if not ok:
            return
        when = dt.datetime.fromtimestamp(r["due_ts"]).strftime("%I:%M %p").lstrip("0")
        text = f"Reminder: {r['text']}." + (f" (It was due at {when}.)" if late else "")
        try:  # r2-cmds: "snooze 10" right after this targets it
            db.set_meta(conn, "cmds.last_fired", json.dumps({"sid": r["id"], "mem_id": r["mem_id"], "text": r["text"], "ts": now}))
            conn.commit()
        except Exception:
            pass
        publish("reminder", text, speak=True, reminder_id=r["mem_id"], schedule_id=r["id"], repeat=r["repeat"], late=late,
                actions=reminder_actions(r["id"]))

    def _daily(self, conn: sqlite3.Connection) -> None:
        s = _settings()
        now = dt.datetime.now()
        today = now.date().isoformat()
        if s.get("daily_backup", True) and now.time() >= dt.time(*_hhmm(s.get("backup_time"), "03:00")) \
                and db.get_meta(conn, "backup.last_try") != today and "backup" not in self.busy:
            db.set_meta(conn, "backup.last_try", today)
            conn.commit()
            try:
                import atelier_backup
                self._bg("backup", atelier_backup.scheduled_backup)
            except ImportError:
                pass
        if s.get("arxiv_watch", True) and now.time() >= dt.time(*_hhmm(s.get("arxiv_time"), "06:00")) \
                and db.get_meta(conn, "companion.arxiv_date") != today:
            db.set_meta(conn, "companion.arxiv_date", today)
            conn.commit()
            self._bg("arxiv", self._arxiv_job)
        bh, bm = _hhmm(s.get("brief_time"), "07:30")
        if s.get("morning_brief", True) and dt.time(bh, bm) <= now.time() < dt.time(14, 0) \
                and db.get_meta(conn, "companion.brief_date") != today and hub.clients() and _present() and "arxiv" not in self.busy:
            db.set_meta(conn, "companion.brief_date", today)
            conn.commit()
            self._bg("brief", self._brief_job)
        wh, wm = _hhmm(s.get("wrap_time"), "21:30")
        if s.get("evening_nudge", True) and now.time() >= dt.time(wh, wm) and db.get_meta(conn, "companion.wrap_date") != today \
                and hub.clients() and _present():
            db.set_meta(conn, "companion.wrap_date", today)
            conn.commit()
            if not self._wrapped(conn):
                publish("bubble", "Evening. Shall I close out the day? Say “wrap up” and I'll file it in today's note.", speak=True, kind="wrap_nudge")
        if "memory" not in self.busy:
            try:
                import atelier_memory

                if atelier_memory.should_run():
                    self._bg("memory", atelier_memory.quiet_job)
            except ImportError:
                pass

    def _wrapped(self, conn: sqlite3.Connection) -> bool:
        try:
            import jarvis_engine as je

            return "## Wrap-up" in (je.ensure_daily_note(conn).get("content") or "")
        except Exception:
            return False

    def _bg(self, name: str, fn: Callable[[], None]) -> None:
        if name in self.busy:
            return
        self.busy.add(name)

        def run() -> None:
            try:
                fn()
            except Exception as exc:
                print(f"[scheduler:{name}] {exc}")
            finally:
                self.busy.discard(name)

        threading.Thread(target=run, daemon=True, name=f"atelier-{name}").start()

    def _arxiv_job(self) -> None:
        with db.get_connection() as conn:
            res = run_watches(conn)
        if res["new"]:
            publish("state", "", state="arxiv", new=res["new"])

    def _brief_job(self) -> None:
        brief(push=True)


def trigger_checkin(kind: str = "", idx: int = 0, emit: bool = True) -> dict[str, Any]:
    """Send a periodic, dryly caring wellness prompt (water break, eye rest, posture, stretch)."""
    late = is_late_night(dt.datetime.now())
    late_msg = (
        "Past midnight check-in: coffee isn't a substitute for sleep or water. "
        "Grab a glass of water — or say “wrap up” when you're ready to call it a night."
    )
    day_prompts = [
        ("water", "Hydration check: when did you last drink plain water instead of running purely on focus? Grab a glass."),
        ("eyes", "Quick favor to your eyes — look twenty feet away from the monitor for twenty seconds before the next section."),
        ("posture", "Notice where your shoulders have crept up to. Drop them, unclench your jaw, and take one slow breath."),
        ("stretch", "Studio intermission: stand up and stretch for thirty seconds. The library isn't going to wander off."),
    ]
    if kind:
        hit = next(((k, m) for k, m in day_prompts if k == kind), None)
        chosen_kind, msg = hit or ("water", day_prompts[0][1])
    elif late:
        chosen_kind, msg = "late", late_msg
    else:
        chosen_kind, msg = day_prompts[idx % len(day_prompts)]
    if not emit:
        return {"type": "bubble", "text": msg, "speak": True, "kind": "checkin", "focus": chosen_kind, "emote": "care"}
    return publish("bubble", msg, speak=True, kind="checkin", focus=chosen_kind, emote="care")


# --- df-chat: late night follows the user's own hours (Settings → late night start/end) ---
def is_late_night(now: dt.datetime, settings: dict[str, Any] | None = None) -> bool:
    s = _settings() if settings is None else settings
    a = _hhmm(s.get("late_night_start"), "23:00")
    b = _hhmm(s.get("late_night_end"), "07:00")
    cur, st, en = now.hour * 60 + now.minute, a[0] * 60 + a[1], b[0] * 60 + b[1]
    if st == en:
        return False
    return (cur >= st or cur < en) if st > en else (st <= cur < en)
# --- end df-chat ---


def brief(push: bool = False) -> dict[str, Any]:
    import atelier_companion as ac

    with db.get_connection() as conn:
        ensure(conn)
        out = ac.sk_briefing(conn, "", "", None)
        n = len(hits(conn, "new", 50))
        db.set_meta(conn, "companion.brief_date", dt.date.today().isoformat())
        conn.commit()
    text = out["reply"]
    if n:
        text += f" Also, {n} new arXiv paper{'s' * (n != 1)} on your watch list — ask “what's new on arXiv”."
    if push:
        return publish("brief", text, speak=True, card=out.get("card"))
    return {"type": "brief", "text": text, "speak": True, "card": out.get("card")}


def next_up(conn: sqlite3.Connection, now: dt.datetime | None = None) -> dict[str, Any]:
    """What's next: the next timed calendar event (if a calendar is connected) and the next due reminder."""
    now = (now or dt.datetime.now()).astimezone()
    out: dict[str, Any] = {"event": None, "reminder": None, "calendar": False, "error": ""}
    try:
        import atelier_connectors as cx

        out["calendar"] = cx.calendar_configured()
        if out["calendar"]:
            e = cx.next_event(now)
            if e:
                out["event"] = {**cx.event_json(e, now), "line": cx.fmt_event(e, now)}
    except Exception as exc:
        out["error"] = str(exc)[:160]
    rs = [r for r in upcoming(conn, 10) if r["due_ts"] >= now.timestamp()]
    if rs:
        out["reminder"] = {"text": rs[0]["text"], "when": rs[0]["when"], "due_at": rs[0]["due_at"]}
    return out


def _connectors_status() -> dict[str, Any]:
    try:
        import atelier_connectors as cx

        return cx.status()
    except Exception:
        return {}


scheduler = Scheduler()


def start() -> None:
    scheduler.start()


def snapshot(conn: sqlite3.Connection) -> dict[str, Any]:
    ensure(conn)
    s = _settings()
    return {
        "server_time": dt.datetime.now().isoformat(timespec="seconds"),
        "timers": list_timers(conn),
        "reminders": upcoming(conn),
        "jobs": {
            "morning_brief": {"on": bool(s.get("morning_brief", True)), "time": s.get("brief_time", "07:30"), "last": db.get_meta(conn, "companion.brief_date")},
            "evening_nudge": {"on": bool(s.get("evening_nudge", True)), "time": s.get("wrap_time", "21:30"), "last": db.get_meta(conn, "companion.wrap_date")},
            "arxiv_watch": {"on": bool(s.get("arxiv_watch", True)), "time": s.get("arxiv_time", "06:00"), "last": db.get_meta(conn, "companion.arxiv_date"),
                            "watches": watches(conn), "new_hits": len(hits(conn, "new", 200))},
        },
        "connectors": _connectors_status(),
        "clients": hub.clients(),
        "running": bool(scheduler.thread and scheduler.thread.is_alive()),
    }


def dumps(ev: dict) -> str:
    return json.dumps(ev, ensure_ascii=False, default=str)
