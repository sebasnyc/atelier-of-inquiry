"""Focus ledger (#56): which app is in front and when you're away, kept only on this PC.

Every couple of seconds: foreground process + window title, merged into spans. Away (idle or locked) becomes its own span.
Titles of private windows (password managers, banking, incognito, your own words) are never stored.
Categories: course, game, browser, other (+ away). Feeds welcome-back (#12) and the Sunday report (#31) via totals()/days().
"""

from __future__ import annotations

import datetime as dt
import re
import sqlite3
import threading
import time
from typing import Any

import atelier_desk as desk
from atelier_tools import _s, tool

CATS = ("course", "game", "browser", "other")
COURSE = ("calc", "calculus", "differential equation", "ode", "linear algebra", "physics", "chemistry", "chem", "orgo",
          "organic", "matlab", "autocad", "blackboard", "brightspace", "gradescope", "webassign", "mastering", "pearson",
          "cuny", "bmcc", "homework", "lecture", "syllabus", "overleaf", "wolfram", "desmos", "symbolab", "arxiv", "khan academy",
          "paul's online", "coursera", "atelier")
COURSE_APPS = ("matlab", "acad", "mathematica", "wolframnb", "texworks", "texstudio", "lyx", "zotero", "kicad", "ltspice",
               "multisim", "fusion360", "solidworks", "sldworks", "onenote", "obsidian", "anki")
GAMES = ("overwatch", "valorant", "marvel rivals", "minecraft", "fortnite", "league of legends", "counter-strike", "apex legends",
         "rocket league", "genshin", "elden ring", "roblox")
GAME_APPS = ("overwatch", "valorant-win64-shipping", "valorant", "marvel-win64-shipping", "marvelrivals", "javaw", "minecraft",
             "fortniteclient-win64-shipping", "league of legends", "leagueclient", "cs2", "r5apex", "rocketleague", "robloxplayerbeta",
             "genshinimpact", "eldenring", "steam", "epicgameslauncher", "battle.net", "riotclientservices")
BROWSERS = ("chrome", "msedge", "firefox", "brave", "opera", "opera_gx", "vivaldi", "arc", "librewolf", "waterfox", "safari")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS desk_focus (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    start REAL NOT NULL,
    end REAL NOT NULL,
    app TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    cat TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS desk_focus_end ON desk_focus(end);
"""


def ensure(c: sqlite3.Connection) -> None:
    c.executescript(_SCHEMA)


def _has(words: tuple[str, ...] | list[str], text: str) -> bool:
    return any(re.search(r"(?<![a-z0-9])" + re.escape(w.lower()) + r"(?![a-z0-9])", text) for w in words if w)


def categorize(app: str, title: str, c: dict[str, Any] | None = None) -> str:
    c = c or desk.DEFAULTS
    a = re.sub(r"\.exe$", "", (app or "").lower())
    t = (title or "").lower()
    if a in COURSE_APPS or _has(tuple(COURSE) + tuple(c.get("focus_course_words") or ()), t):
        return "course"
    if a in GAME_APPS or _has(tuple(GAMES) + tuple(c.get("focus_game_words") or ()), t):
        return "game"
    if a in BROWSERS:
        return "browser"
    return "other"


def pulsetime(poll: float) -> float:
    return max(poll * 1.5, poll + 1.0)


class Ledger:
    """Turns heartbeats into merged spans. beat() is pure apart from the connection it writes to."""

    def __init__(self, poll: float = 2.0) -> None:
        self.poll = poll
        self.last: dict[str, Any] | None = None

    def beat(self, c: sqlite3.Connection, now: float, app: str, title: str, idle: float | None = None,
             is_locked: bool | None = None, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
        cfg = cfg or desk.cfg()
        if is_locked or (idle is not None and idle >= int(cfg.get("focus_idle_after", 120))):
            app, title, cat = "", "", "away"
        else:
            cat = categorize(app, title, cfg)
            if desk.private(app, title, cfg.get("focus_private_words") or []):
                title = ""
            title = title[:160]
            app = re.sub(r"\.exe$", "", app or "", flags=re.I)[:60]
        ensure(c)
        last = self.last
        if last and last["app"] == app and last["title"] == title and last["cat"] == cat and now - last["end"] <= pulsetime(self.poll):
            last["end"] = now
            c.execute("UPDATE desk_focus SET end = ? WHERE id = ?", (now, last["id"]))
        else:
            start = last["end"] if last and now - last["end"] <= pulsetime(self.poll) else now
            cur = c.execute("INSERT INTO desk_focus (start, end, app, title, cat) VALUES (?, ?, ?, ?, ?)", (start, now, app, title, cat))
            self.last = last = {"id": cur.lastrowid, "start": start, "end": now, "app": app, "title": title, "cat": cat}
        return last


def _day_bounds(day: str | dt.date | None) -> tuple[dt.date, float, float]:
    if isinstance(day, str) and day:
        d = dt.date.fromisoformat(day)
    elif isinstance(day, dt.date):
        d = day
    else:
        d = dt.date.today()
    a = dt.datetime.combine(d, dt.time()).timestamp()
    return d, a, dt.datetime.combine(d + dt.timedelta(days=1), dt.time()).timestamp()


def totals(c: sqlite3.Connection, day: str | dt.date | None = None) -> dict[str, Any]:
    """Seconds per category for one local day (spans clipped at midnight), plus the top apps."""
    ensure(c)
    d, a, b = _day_bounds(day)
    tot = {k: 0 for k in (*CATS, "away")}
    apps: dict[tuple[str, str], float] = {}
    for r in c.execute("SELECT start, end, app, cat FROM desk_focus WHERE end > ? AND start < ?", (a, b)).fetchall():
        s = max(0.0, min(r["end"], b) - max(r["start"], a))
        tot[r["cat"] if r["cat"] in tot else "other"] += s
        if r["cat"] != "away" and r["app"]:
            apps[(r["app"], r["cat"])] = apps.get((r["app"], r["cat"]), 0) + s
    top = sorted(apps.items(), key=lambda kv: -kv[1])[:8]
    active = sum(v for k, v in tot.items() if k != "away")
    return {"date": d.isoformat(), "seconds": {k: int(v) for k, v in tot.items()}, "active": int(active),
            "top_apps": [{"app": k[0], "cat": k[1], "seconds": int(v)} for k, v in top]}


def days(c: sqlite3.Connection, n: int = 7) -> dict[str, Any]:
    n = max(1, min(int(n), 60))
    today = dt.date.today()
    return {"days": [totals(c, today - dt.timedelta(days=i)) for i in range(n - 1, -1, -1)]}


def last_away(c: sqlite3.Connection, min_seconds: float = 600) -> dict[str, Any] | None:
    """The most recent away span of at least min_seconds (for 'welcome back')."""
    ensure(c)
    r = c.execute("SELECT start, end FROM desk_focus WHERE cat = 'away' AND end - start >= ? ORDER BY end DESC LIMIT 1",
                  (min_seconds,)).fetchone()
    return {"start": r["start"], "end": r["end"], "seconds": int(r["end"] - r["start"])} if r else None


def clear(c: sqlite3.Connection) -> int:
    ensure(c)
    return c.execute("DELETE FROM desk_focus").rowcount


def prune(c: sqlite3.Connection, keep_days: int, now: float | None = None) -> None:
    ensure(c)
    c.execute("DELETE FROM desk_focus WHERE end < ?", ((now or time.time()) - 86400 * max(1, keep_days),))


def hm(s: float) -> str:
    m = int(s) // 60
    return f"{m // 60} h {m % 60} min" if m >= 60 else f"{m} min"


@tool("focus_today", "How the user's time on this PC went on a day: minutes on course work, games, the browser, other apps "
      "and away, plus the top apps. Local only. Runs immediately.", {"date": _s("YYYY-MM-DD (default today)")})
def t_focus_today(conn, date: str = "") -> dict:
    try:
        with desk.opened() as c:
            t = totals(c, date or None)
    except ValueError:
        return {"result": "error: date must be YYYY-MM-DD", "summary": "bad date"}
    s = t["seconds"]
    if not t["active"] and not s["away"]:
        return {"result": "No focus data for that day (the focus ledger runs in the desktop app).", "summary": "no data"}
    parts = ", ".join(f"{k} {hm(s[k])}" for k in (*CATS, "away") if s[k] >= 60)
    tops = "; ".join(f"{a['app']} {hm(a['seconds'])}" for a in t["top_apps"][:5])
    return {"result": f"{t['date']}: {parts}. Top apps: {tops or 'none'}.", "summary": f"{hm(t['active'])} active"}


class Watcher(threading.Thread):
    def __init__(self, poll: float = 2.0) -> None:
        super().__init__(daemon=True, name="atelier-focus")
        self.ledger, self.stop_ev = Ledger(poll), threading.Event()

    def run(self) -> None:
        import atelier_pc as pc

        if not pc.win():
            return
        n = 0
        while not self.stop_ev.wait(self.ledger.poll):
            try:
                cfg = desk.cfg()
                if not cfg.get("focus_ledger", True):
                    self.ledger.last = None
                    continue
                fg = pc.active_info()
                with desk.opened() as c:
                    self.ledger.beat(c, time.time(), fg.get("process", ""), fg.get("title", ""), desk.idle_seconds(), desk.locked(), cfg)
                    n += 1
                    if n % 1800 == 1:
                        prune(c, int(cfg.get("focus_keep_days", 90)))
            except Exception as exc:
                print(f"[focus] {exc}")

    def stop(self) -> None:
        self.stop_ev.set()
