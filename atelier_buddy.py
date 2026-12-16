"""Study session buddy + study XP extras.

Session: a timer bound to a course or goal. The studio ticks it every ~20 s; each tick checks the foreground window
(Windows only, via atelier_pc.active_info) and nudges once if a game holds focus. Ending it writes a recap and XP.
XP extras: daily missions on top of the quests, and titles / avatar colours unlocked by streaks, level and totals.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
from typing import Any, Callable

import db

# Whole process names (lowercase, no .exe) of games and game launchers. A substring never counts: "cod" is not "vscode".
GAME_EXES = {
    "overwatch": "Overwatch", "valorant": "Valorant", "valorant-win64-shipping": "Valorant", "marvel-win64-shipping": "Marvel Rivals",
    "marvelrivals": "Marvel Rivals", "league of legends": "League of Legends", "leagueclient": "League of Legends",
    "leagueclientux": "League of Legends", "cs2": "Counter-Strike 2", "csgo": "Counter-Strike", "fortniteclient-win64-shipping": "Fortnite",
    "fortnitelauncher": "Fortnite", "r5apex": "Apex Legends", "r5apex_dx12": "Apex Legends", "rocketleague": "Rocket League",
    "dota2": "Dota 2", "eldenring": "Elden Ring", "genshinimpact": "Genshin Impact", "robloxplayerbeta": "Roblox",
    "minecraft": "Minecraft", "minecraftlauncher": "Minecraft", "minecraft.windows": "Minecraft", "helldivers2": "Helldivers 2",
    "destiny2": "Destiny 2", "cod": "Call of Duty", "codhq": "Call of Duty", "modernwarfare": "Call of Duty", "blackops6": "Call of Duty",
    "steam": "Steam", "steamwebhelper": "Steam", "epicgameslauncher": "Epic Games", "battle.net": "Battle.net",
    "riotclientservices": "Riot Client", "riotclientux": "Riot Client",
}
# Game windows whose title *starts* with the game's name; used only when the process says nothing (e.g. javaw for Minecraft).
GAME_TITLE = re.compile(r"^(overwatch|valorant|marvel rivals|league of legends|counter-strike|fortnite|apex legends|minecraft|"
                        r"rocket league|elden ring|roblox|helldivers|destiny 2|call of duty)\b", re.I)
_DOC_TITLE = re.compile(r"\.(?:pdf|docx?|pptx?|xlsx?|txt|md|tex|py|ipynb|png|jpe?g|epub|djvu|m|c|cpp|h|js|html?)\b"
                        r"| - (?:adobe|acrobat|word|excel|powerpoint|notepad|obsidian|visual studio|google chrome|microsoft edge|"
                        r"mozilla firefox|brave|sumatra|foxit|okular|zotero)", re.I)
_NOT_GAME_APPS = {"atelier", "code", "chrome", "msedge", "firefox", "brave", "opera", "obsidian", "acrobat", "acrord32", "notion",
                  "winword", "excel", "powerpnt", "sumatrapdf", "foxitpdfreader", "explorer", "matlab", "onenote", "zotero"}
NUDGE_AFTER = 45     # seconds a game must hold focus before a nudge
NUDGE_EVERY = 300    # min seconds between nudges
XP_SESSION_PER_10 = 10
_SCHEMA = """CREATE TABLE IF NOT EXISTS study_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, started TEXT NOT NULL, ended TEXT, planned_min INTEGER NOT NULL,
    course TEXT NOT NULL DEFAULT '', goal TEXT NOT NULL DEFAULT '', focus_secs INTEGER NOT NULL DEFAULT 0,
    game_secs INTEGER NOT NULL DEFAULT 0, game_streak INTEGER NOT NULL DEFAULT 0, nudges INTEGER NOT NULL DEFAULT 0,
    last_nudge TEXT, last_tick TEXT, distractions TEXT NOT NULL DEFAULT '{}', recap TEXT NOT NULL DEFAULT '', xp INTEGER NOT NULL DEFAULT 0)"""

Foreground = Callable[[], dict[str, Any]]


def ensure(conn: sqlite3.Connection) -> None:
    conn.execute(_SCHEMA)


def _fg_default() -> dict[str, Any]:
    try:
        import atelier_pc

        return atelier_pc.active_info() or {}
    except Exception:
        return {}


_FG: list[Foreground] = [_fg_default]


def set_foreground_provider(fn: Foreground) -> None:
    """Let another module (e.g. a focus ledger) supply {title, process} for the foreground window."""
    _FG[0] = fn


def is_game(info: dict[str, Any]) -> str:
    """The game holding focus ('' if none): a known game exe by its whole name, or a game window title for javaw and the like.
    Document, browser and editor windows never count, whatever their title says ("Steam tables.pdf")."""
    proc = re.sub(r"\.exe$", "", str(info.get("process") or "").strip().lower().replace("\\", "/").rsplit("/", 1)[-1])
    title = str(info.get("title") or "").strip()
    if proc in GAME_EXES:
        return GAME_EXES[proc]
    if proc in _NOT_GAME_APPS or _DOC_TITLE.search(title) or len(title) > 80:
        return ""
    if proc and proc not in ("javaw", "java", "applicationframehost", "gamebar"):
        return ""  # some other known program: its title is a document, not a game
    m = GAME_TITLE.match(title)
    return m.group(1).title() if m else ""


def _now() -> dt.datetime:
    return dt.datetime.now()


def active(conn: sqlite3.Connection) -> dict[str, Any] | None:
    ensure(conn)
    r = conn.execute("SELECT * FROM study_sessions WHERE ended IS NULL ORDER BY id DESC LIMIT 1").fetchone()
    return dict(r) if r else None


def _remaining(s: dict[str, Any], now: dt.datetime) -> int:
    end = dt.datetime.fromisoformat(s["started"]) + dt.timedelta(minutes=s["planned_min"])
    return max(0, int((end - now).total_seconds()))


def start(conn: sqlite3.Connection, minutes: int = 25, course: str = "", goal: str = "", now: dt.datetime | None = None) -> dict[str, Any]:
    ensure(conn)
    t = now or _now()
    cur = active(conn)
    if cur:
        return cur | {"already": True, "remaining": _remaining(cur, t)}
    m = max(5, min(int(minutes or 25), 180))
    conn.execute("INSERT INTO study_sessions (started, planned_min, course, goal, last_tick) VALUES (?, ?, ?, ?, ?)",
                 (t.isoformat(timespec="seconds"), m, (course or "")[:60], (goal or "")[:200], t.isoformat(timespec="seconds")))
    conn.commit()
    s = active(conn)
    return s | {"remaining": m * 60}


def _span(s: dict[str, Any], last_t: dt.datetime, t: dt.datetime) -> int:
    """Seconds to count since the last tick. Live ticks (<= 2 min apart) count in full; a longer silent gap counts only up to
    the session's planned end, so a session left open overnight doesn't claim the night."""
    gap = max(0, int((t - last_t).total_seconds()))
    if gap <= 120:
        return gap
    plan_end = dt.datetime.fromisoformat(s["started"]) + dt.timedelta(minutes=s["planned_min"])
    return max(0, min(gap, int((plan_end - last_t).total_seconds())))


def _ledger(conn: sqlite3.Connection, a: dt.datetime, b: dt.datetime) -> tuple[int, dict[str, int]]:
    """(away seconds, {game: seconds}) the focus ledger saw between a and b; zeros when there's no ledger."""
    if b <= a or not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'desk_focus'").fetchone():
        return 0, {}
    ta, tb = a.timestamp(), b.timestamp()
    away, games = 0.0, {}
    for st_, en, app, title, cat in conn.execute("SELECT start, end, app, title, cat FROM desk_focus WHERE end > ? AND start < ? "
                                                  "AND cat IN ('away', 'game')", (ta, tb)).fetchall():
        sec = max(0.0, min(en, tb) - max(st_, ta))
        if cat == "away":
            away += sec
        else:
            g = is_game({"process": app, "title": title})
            if g:
                games[g] = games.get(g, 0) + int(sec)
    return int(away), games


def tick(conn: sqlite3.Connection, *, now: dt.datetime | None = None, info: dict[str, Any] | None = None) -> dict[str, Any]:
    """Advance the active session. Returns {active, remaining, nudge?, done?}."""
    s = active(conn)
    if not s:
        return {"active": False}
    t = now or _now()
    try:
        last_t = dt.datetime.fromisoformat(s["last_tick"] or s["started"])
    except ValueError:
        last_t = t
    span = _span(s, last_t, t)
    fg = info if info is not None else _FG[0]()
    game = is_game(fg) if fg else ""
    dis = json.loads(s["distractions"] or "{}")
    # Wall clock since the last tick, minus time the PC knows you were away. A long gap (studio closed, laptop asleep)
    # is split by the focus ledger when it has spans for it; ticks never cap a session at a couple of minutes.
    away, ledger_game = _ledger(conn, last_t, last_t + dt.timedelta(seconds=span)) if span > 120 else (0, {})
    dt_s = max(0, span - away - sum(ledger_game.values()))
    if ledger_game:
        for g, sec in ledger_game.items():
            dis[g] = dis.get(g, 0) + sec
        conn.execute("UPDATE study_sessions SET game_secs = game_secs + ?, distractions = ? WHERE id = ?",
                     (sum(ledger_game.values()), json.dumps(dis), s["id"]))
    nudge = ""
    if game:
        streak = s["game_streak"] + dt_s
        dis[game] = dis.get(game, 0) + dt_s
        last = dt.datetime.fromisoformat(s["last_nudge"]) if s["last_nudge"] else None
        if streak >= NUDGE_AFTER and (last is None or (t - last).total_seconds() >= NUDGE_EVERY):
            left = _remaining(s, t) // 60
            what = s["course"] or s["goal"] or "the session"
            nudge = f"{game.title()} has focus. Back to {what}? {left} min left." if left else f"{game.title()} has focus. Session's almost done."
            conn.execute("UPDATE study_sessions SET nudges = nudges + 1, last_nudge = ? WHERE id = ?", (t.isoformat(timespec="seconds"), s["id"]))
        conn.execute("UPDATE study_sessions SET game_secs = game_secs + ?, game_streak = ?, distractions = ?, last_tick = ? WHERE id = ?",
                     (dt_s, streak, json.dumps(dis), t.isoformat(timespec="seconds"), s["id"]))
    else:
        conn.execute("UPDATE study_sessions SET focus_secs = focus_secs + ?, game_streak = 0, last_tick = ? WHERE id = ?",
                     (dt_s, t.isoformat(timespec="seconds"), s["id"]))
    conn.commit()
    rem = _remaining(s, t)
    out = {"active": True, "id": s["id"], "remaining": rem, "course": s["course"], "goal": s["goal"], "game": game}
    if nudge:
        out["nudge"] = nudge
    if rem == 0:
        out["done"] = True
    return out


def end(conn: sqlite3.Connection, *, now: dt.datetime | None = None, note: str = "") -> dict[str, Any]:
    """Close the session and write a recap: minutes focused, distractions, what was studied (from the study log)."""
    import atelier_study as st

    s = active(conn)
    if not s:
        return {"ended": False, "why": "No session running."}
    t = now or _now()
    tick(conn, now=t, info={})
    s = dict(conn.execute("SELECT * FROM study_sessions WHERE id = ?", (s["id"],)).fetchone())
    started = s["started"]
    rows = conn.execute("SELECT kind, detail FROM study_log WHERE ts >= ? AND kind IN ('review', 'quiz', 'cards', 'explain')",
                        (dt.datetime.fromisoformat(started).astimezone(dt.timezone.utc).isoformat()[:19],)).fetchall() \
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'study_log'").fetchone() else []
    reviews = sum(1 for r in rows if r[0] == "review")
    quizzes = sum(1 for r in rows if r[0] == "quiz")
    explains = sum(1 for r in rows if r[0] == "explain")
    pages = 0
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'reading_trail'").fetchone():
        pages = conn.execute("SELECT COUNT(DISTINCT paper_id || ':' || COALESCE(page, 0)) FROM reading_trail WHERE ts >= ?", (started,)).fetchone()[0]
    focus_min = round(s["focus_secs"] / 60)
    game_min = round(s["game_secs"] / 60)
    dis = json.loads(s["distractions"] or "{}")
    parts = [f"{focus_min} min focused" + (f" on {s['course']}" if s["course"] else "")]
    if reviews:
        parts.append(f"{reviews} card{'s' * (reviews != 1)} reviewed")
    if quizzes:
        parts.append(f"{quizzes} quiz{'zes' * (quizzes != 1)}")
    if explains:
        parts.append(f"{explains} explain-back{'s' * (explains != 1)}")
    if pages:
        parts.append(f"reading trail touched {pages} page{'s' * (pages != 1)}")
    if game_min:
        parts.append(f"{game_min} min lost to {', '.join(sorted(dis, key=dis.get, reverse=True)[:2])}")
    recap = "; ".join(parts) + "." + (f" Note: {note.strip()}" if note.strip() else "")
    xp = XP_SESSION_PER_10 * (s["focus_secs"] // 600)
    conn.execute("UPDATE study_sessions SET ended = ?, recap = ?, xp = ? WHERE id = ?", (t.isoformat(timespec="seconds"), recap, xp, s["id"]))
    if xp or focus_min:
        st.log(conn, "session", xp, f"session:{s['id']}", {"minutes": focus_min, "course": s["course"]}, today=t.date())
        st.check_quests(conn, today=t.date())
    conn.commit()
    done = check_missions(conn, today=t.date())
    return {"ended": True, "id": s["id"], "recap": recap, "xp": xp, "focus_min": focus_min, "game_min": game_min,
            "missions_completed": done}


# ---------------------------------------------------------------------------
# Daily missions + unlockables
# ---------------------------------------------------------------------------
XP_MISSION = 20
MISSION_POOL = [
    {"id": "focus25", "text": "Finish a 25-minute focus session", "kind": "session_min", "target": 25},
    {"id": "explain1", "text": "Explain one idea back and check it", "kind": "explain", "target": 1},
    {"id": "read10", "text": "Read 10 pages of a course text", "kind": "pages", "target": 10},
    {"id": "nogame", "text": "Finish a session with no game nudges", "kind": "clean_session", "target": 1},
    {"id": "deck5", "text": "Add 5 definition or theorem cards", "kind": "deck", "target": 5},
]

UNLOCKS = [
    {"id": "t_bookworm", "kind": "title", "name": "Bookworm of the Stacks", "need": {"streak": 3}},
    {"id": "t_feynman", "kind": "title", "name": "Feynman's Apprentice", "need": {"explains": 5}},
    {"id": "t_ironwill", "kind": "title", "name": "Iron Will", "need": {"clean_sessions": 5}},
    {"id": "t_cartographer", "kind": "title", "name": "Cartographer of Proofs", "need": {"reviews": 200}},
    {"id": "t_plasma", "kind": "title", "name": "Keeper of the Fourth State", "need": {"streak": 14}},
    {"id": "t_archmage", "kind": "title", "name": "Archmage of Inquiry", "need": {"level": 10}},
    {"id": "c_ember", "kind": "colour", "name": "Ember", "value": "#e3874f", "need": {"streak": 2}},
    {"id": "c_verdigris", "kind": "colour", "name": "Verdigris", "value": "#4fb3a0", "need": {"sessions": 3}},
    {"id": "c_aurora", "kind": "colour", "name": "Aurora", "value": "#8fd0ff", "need": {"streak": 7}},
    {"id": "c_violet", "kind": "colour", "name": "Plasma Violet", "value": "#a06bff", "need": {"level": 5}},
    {"id": "c_gold", "kind": "colour", "name": "Gilded", "value": "#e0b84f", "need": {"best_streak": 30}},
]


def missions_for(conn: sqlite3.Connection, today: dt.date | None = None) -> list[dict[str, Any]]:
    d = today or dt.date.today()
    key = f"study.missions.{d.isoformat()}"
    raw = db.get_meta(conn, key)
    if raw:
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            pass
    o = d.toordinal()
    picks = [MISSION_POOL[o % len(MISSION_POOL)], MISSION_POOL[(o + 2) % len(MISSION_POOL)]]
    db.set_meta(conn, key, json.dumps(picks))
    return picks


def _mission_progress(conn: sqlite3.Connection, m: dict[str, Any], d: dt.date) -> int:
    ensure(conn)
    day = d.isoformat()
    k = m["kind"]
    if k == "session_min":
        r = conn.execute("SELECT MAX(focus_secs) FROM study_sessions WHERE ended IS NOT NULL AND substr(started, 1, 10) = ?", (day,)).fetchone()
        return int((r[0] or 0) // 60)
    if k == "clean_session":
        return conn.execute("SELECT COUNT(*) FROM study_sessions WHERE ended IS NOT NULL AND substr(started, 1, 10) = ? AND nudges = 0 "
                            "AND focus_secs >= 600", (day,)).fetchone()[0]
    if k == "explain":
        return conn.execute("SELECT COUNT(*) FROM study_log WHERE day = ? AND kind = 'explain'", (day,)).fetchone()[0]
    if k == "deck":
        rows = conn.execute("SELECT detail FROM study_log WHERE day = ? AND kind = 'cards' AND ref = 'deck'", (day,)).fetchall()
        return sum(int((json.loads(r[0] or "{}") or {}).get("made", 0)) for r in rows)
    if k == "pages":
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'reading_trail'").fetchone():
            return 0
        rows = conn.execute("SELECT first_page, page FROM reading_trail WHERE day = ?", (day,)).fetchall()
        return sum(max(1, (r[1] or 0) - (r[0] or r[1] or 0) + 1) for r in rows if r[1])
    return 0


def check_missions(conn: sqlite3.Connection, today: dt.date | None = None) -> list[str]:
    import atelier_study as st

    d = today or dt.date.today()
    st.ensure(conn)
    done = {r[0] for r in conn.execute("SELECT ref FROM study_log WHERE day = ? AND kind = 'mission'", (d.isoformat(),))}
    new = []
    for m in missions_for(conn, d):
        ref = f"mission:{m['id']}"
        if ref not in done and _mission_progress(conn, m, d) >= m["target"]:
            st.log(conn, "mission", XP_MISSION, ref, {"text": m["text"]}, today=d)
            new.append(m["text"])
    if new:
        conn.commit()
    return new


def _totals(conn: sqlite3.Connection, today: dt.date | None = None) -> dict[str, int]:
    import atelier_study as st

    s = st.stats(conn, today=today)
    ensure(conn)
    q = lambda sql: conn.execute(sql).fetchone()[0] or 0  # noqa: E731
    return {"streak": s["streak"], "best_streak": s["best_streak"], "level": s["level"],
            "reviews": q("SELECT COUNT(*) FROM study_log WHERE kind = 'review'"),
            "explains": q("SELECT COUNT(*) FROM study_log WHERE kind = 'explain'"),
            "sessions": q("SELECT COUNT(*) FROM study_sessions WHERE ended IS NOT NULL AND focus_secs >= 600"),
            "clean_sessions": q("SELECT COUNT(*) FROM study_sessions WHERE ended IS NOT NULL AND focus_secs >= 600 AND nudges = 0")}


def unlocks(conn: sqlite3.Connection, today: dt.date | None = None) -> dict[str, Any]:
    t = _totals(conn, today)
    eq = {"title": db.get_meta(conn, "study.equipped.title") or "", "colour": db.get_meta(conn, "study.equipped.colour") or ""}
    items = []
    for u in UNLOCKS:
        (k, need), = u["need"].items()
        items.append(u | {"unlocked": t.get(k, 0) >= need, "progress": min(t.get(k, 0), need), "target": need, "stat": k,
                          "equipped": eq[u["kind"]] == u["id"]})
    return {"totals": t, "items": items, "equipped": eq,
            "colour": next((u["value"] for u in UNLOCKS if u["id"] == eq["colour"]), ""),
            "title": next((u["name"] for u in UNLOCKS if u["id"] == eq["title"]), "")}


def equip(conn: sqlite3.Connection, unlock_id: str) -> dict[str, Any]:
    u = next((x for x in unlocks(conn)["items"] if x["id"] == unlock_id), None)
    if not u:
        raise ValueError("unknown unlock")
    if not u["unlocked"]:
        raise ValueError(f"Not unlocked yet: {u['progress']}/{u['target']} {u['stat'].replace('_', ' ')}")
    db.set_meta(conn, f"study.equipped.{u['kind']}", u["id"])
    conn.commit()
    return unlocks(conn)


def xp_view(conn: sqlite3.Connection, today: dt.date | None = None) -> dict[str, Any]:
    d = today or dt.date.today()
    check_missions(conn, d)
    done = {r[0] for r in conn.execute("SELECT ref FROM study_log WHERE day = ? AND kind = 'mission'", (d.isoformat(),))}
    ms = [m | {"progress": min(m["target"], _mission_progress(conn, m, d)), "done": f"mission:{m['id']}" in done, "xp": XP_MISSION}
          for m in missions_for(conn, d)]
    return {"missions": ms, **unlocks(conn, d), "session": active(conn)}
