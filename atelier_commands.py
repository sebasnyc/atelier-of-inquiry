"""Atelier instant commands: an offline command layer that runs before the brain (no LLM needed).

Pieces
- Template intents: padacioso/hassil-style templates ("(pause|stop) [the] (music|song)", "volume {n:int}", "open {app}")
  compiled to regexes. Confidence tiers: exact match 1.0, match after dropping polite filler 0.96, fuzzy snap of a short
  utterance onto a slot-free sample sentence (difflib) <= 0.95. High (>= 0.95) runs; medium (0.85-0.95) runs only for
  harmless intents (media, volume, screen, status); anything lower falls through to the regex skills and then the brain.
- Chains: "25 minute timer and play music" runs each part, but only when every part is a known command.
- Reminder follow-ups (#19): "snooze 10", "make it 15", "push it to tomorrow", "undo that"; fired reminders carry
  snooze buttons served by POST /api/companion/reminder-action.
- Calendar-anchored reminders (#20): "remind me to X after ODE class", "10 minutes before my next meeting".
- Find my file (#21): searches the approved folders (pc_folders) by name, type and date; opening is staged, never
  deletes or moves anything.
- Command palette backend (#51): fuzzy + acronym scoring re-ranked by past picks; see `palette()` for the JSON shape.
- Prompt templates (#54): {{field}} templates in prompt_templates.json, run as "/name ...".

PC actions reuse atelier_pc's tools (free tier runs, confirm tier is staged). Locking and closing always ask.
"""

from __future__ import annotations

import datetime as dt
import difflib
import itertools
import json
import math
import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterable

import atelier_scheduler as sched
import db

PICKS_PATH = db.ROOT_DIR / "palette_picks.json"
TEMPLATES_PATH = db.ROOT_DIR / "prompt_templates.json"
UNDO_WINDOW = 15 * 60
FIRED_WINDOW = 2 * 3600
NEVER_TRUSTED = {"pc_lock_screen", "pc_close_window"}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _ac():
    import atelier_companion

    return atelier_companion


def _out(skill: str, reply: str, **kw: Any) -> dict[str, Any]:
    return _ac().Out(skill, reply, **kw)


def _settings() -> dict[str, Any]:
    try:
        import atelier_pc

        return atelier_pc.settings()
    except Exception:
        return {}


def _trusted(action: str) -> bool:
    """Confirm-tier actions the user marked "always allow" (settings: trusted_actions). Lock/close never qualify."""
    if action in NEVER_TRUSTED:
        return False
    try:  # one source of truth: the per-tool Always/Ask/Never levels in atelier_trust (#17)
        import atelier_trust

        if atelier_trust.decide(action, {}) == "allow" and atelier_trust.level(action) == "always":
            return True
    except Exception:
        pass
    t = _settings().get("trusted_actions")
    return isinstance(t, list) and (action in t or action.removeprefix("pc_") in t)


def _run_tool(conn: sqlite3.Connection, name: str, args: dict[str, Any]) -> dict[str, Any]:
    import atelier_tools

    return atelier_tools.run(conn, name, args)


def _err(r: dict[str, Any]) -> str:
    msg = str(r.get("result") or "")
    if "unsupported on this OS" in msg:
        return "That needs Windows; PC control isn't available here."
    return (msg[7:] if msg.startswith("error: ") else msg or "that didn't work").rstrip(".") + "."


def _tool_out(conn: sqlite3.Connection, skill: str, name: str, args: dict[str, Any], ok_reply: Callable[[dict], str],
              staged_reply: str = "") -> dict[str, Any]:
    r = _run_tool(conn, name, args)
    ev = [{"tool": name, "status": "ok" if r["ok"] else "error", "summary": r.get("summary", "")}]
    if not r["ok"]:
        return _out(skill, _err(r), tool_events=ev)
    pend = r.get("pending_actions") or []
    if pend:
        pa = pend[0]
        if _trusted(pa["action"]):
            import atelier_tools

            try:
                atelier_tools.execute_confirmed(conn, pa["action"], pa["params"])
                return _out(skill, ok_reply(r), tool_events=ev)
            except Exception as exc:
                return _out(skill, f"Couldn't: {str(exc)[:120]}", tool_events=ev)
        return _out(skill, staged_reply or f"{pa['label']} — confirm below.", tool_events=ev, pending_actions=pend)
    return _out(skill, ok_reply(r), tool_events=ev, ui_actions=r.get("ui_actions") or [])


def _meta_json(conn: sqlite3.Connection, key: str) -> dict[str, Any]:
    try:
        v = json.loads(db.get_meta(conn, key) or "{}")
        return v if isinstance(v, dict) else {}
    except ValueError:
        return {}


def _set_meta_json(conn: sqlite3.Connection, key: str, val: dict[str, Any] | None) -> None:
    db.set_meta(conn, key, json.dumps(val) if val else "")
    conn.commit()


def _clock(t: dt.datetime) -> str:
    return t.strftime("%I:%M %p").lstrip("0").replace(":00 ", " ")


# ---------------------------------------------------------------------------
# Template compiler: (a|b) alternatives, [optional] words, {slot} / {slot:int} / {slot:dur} captures
# ---------------------------------------------------------------------------
_NUMWORDS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
             "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
             "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
             "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100, "a hundred": 100, "half": 50}
_NUM_RX = r"\d{1,3}|(?:" + "|".join(sorted((k for k in _NUMWORDS if k != "half"), key=len, reverse=True)) + r")(?:[ -](?:one|two|three|four|five|six|seven|eight|nine))?|half"
_SLOT_RX = {"int": _NUM_RX, "dur": sched._DUR + r"(?:\s*(?:,|and)?\s*" + sched._DUR + r")*", "text": r".+?"}


def to_int(s: str | None) -> int | None:
    if s is None:
        return None
    s = s.strip().lower()
    if s.isdigit():
        return int(s)
    parts = re.split(r"[ -]", s)
    if s in _NUMWORDS:
        return _NUMWORDS[s]
    if len(parts) == 2 and parts[0] in _NUMWORDS and parts[1] in _NUMWORDS:
        return _NUMWORDS[parts[0]] + _NUMWORDS[parts[1]]
    return None


def _close(s: str, i: int) -> int:
    depth = 0
    for j in range(i, len(s)):
        if s[j] in "([{":
            depth += 1
        elif s[j] in ")]}":
            depth -= 1
            if depth == 0:
                return j
    raise ValueError(f"unbalanced template: {s}")


def _top_split(s: str) -> list[str]:
    out, depth, buf = [], 0, ""
    for ch in s:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == "|" and depth == 0:
            out.append(buf)
            buf = ""
        else:
            buf += ch
    return out + [buf]


def _tpl_regex(t: str) -> str:
    alts = _top_split(t)
    if len(alts) > 1:
        def one(a: str) -> str:
            return (r"\s+" if a.startswith(" ") else "") + _tpl_regex(a.strip()) + (r"\s+" if a.endswith(" ") and a.strip() else "")
        return "(?:" + "|".join(one(a) for a in alts) + ")"
    out: list[str] = []
    pend, start, i = False, True, 0
    while i < len(t):
        c = t[i]
        if c == " ":
            pend = not start or pend
            i += 1
            continue
        if c == "[":
            j = _close(t, i)
            inner = _tpl_regex(t[i + 1:j].strip())
            if pend:
                out.append(rf"(?:\s+{inner})?")
            elif start and j + 1 < len(t) and t[j + 1] == " ":
                out.append(rf"(?:{inner}\s+)?")
                j += 1
            else:
                out.append(f"(?:{inner})?")
            pend, i = False, j + 1
            continue
        sep = r"\s+" if pend else ""
        pend, start = False, False
        if c == "(":
            j = _close(t, i)
            out.append(sep + "(?:" + _tpl_regex(t[i + 1:j]) + ")")
            i = j + 1
        elif c == "{":
            j = t.index("}", i)
            name, _, kind = t[i + 1:j].partition(":")
            out.append(sep + f"(?P<{name}>{_SLOT_RX[kind or 'text']})")
            i = j + 1
        else:
            out.append(sep + re.escape(c))
            i += 1
    return "".join(out)


def compile_template(t: str) -> re.Pattern[str]:
    """Compile one template: (a|b) alternatives, [optional] parts (spaces handled), {slot}, {slot:int}, {slot:dur}."""
    return re.compile(r"^" + _tpl_regex(re.sub(r"\s+", " ", t.strip())) + r"$", re.I)


def expand(t: str, limit: int = 64) -> list[str]:
    """Every sentence a slot-free template accepts (capped), for fuzzy snapping and the palette."""
    t = re.sub(r"\s+", " ", t.strip())

    def alts(s: str) -> list[str]:
        res: list[list[str]] = [[""]]
        i = 0
        while i < len(s):
            c = s[i]
            if c in "([":
                depth, j = 0, i
                while True:
                    if s[j] in "([":
                        depth += 1
                    elif s[j] in ")]":
                        depth -= 1
                        if depth == 0:
                            break
                    j += 1
                inner, opt = s[i + 1:j], c == "["
                opts, depth, buf = [], 0, ""
                for ch in inner:
                    if ch in "([":
                        depth += 1
                    elif ch in ")]":
                        depth -= 1
                    if ch == "|" and depth == 0:
                        opts.append(buf)
                        buf = ""
                    else:
                        buf += ch
                opts.append(buf)
                sub = [x for o in opts for x in alts(o)] + ([""] if opt else [])
                res.append(sub)
                i = j + 1
            else:
                res.append([c])
                i += 1
        out = []
        for combo in itertools.islice(itertools.product(*res), limit * 4):
            out.append("".join(combo))
        return out

    if "{" in t:
        return []
    return list(dict.fromkeys(re.sub(r"\s+", " ", x).strip() for x in alts(t)))[:limit]


# ---------------------------------------------------------------------------
# Normalising what was heard
# ---------------------------------------------------------------------------
_FILLER = re.compile(r"^(?:(?:hey|ok(?:ay)?|so|um+|uh+|alright|right)[, ]+)*(?:(?:please|pls|can you|could you|would you|will you|"
                     r"would you mind|i want you to|i'?d like you to|go ahead and|just|quickly)\s+)*", re.I)
_TAIL = re.compile(r"(?:,?\s+(?:please|pls|for me|thanks|thank you|right now|now|real quick|quickly))+$", re.I)


def normalize(text: str) -> str:
    t = re.sub(r"[“”\"]", "", text or "")
    t = re.sub(r"\s+", " ", t).strip().rstrip(" ?!.,").lower()
    t = re.sub(r"(\d)\s*%", r"\1 percent", t)
    return t.replace("’", "'")


def strip_filler(t: str) -> str:
    return _TAIL.sub("", _FILLER.sub("", t)).strip(" ,")


# ---------------------------------------------------------------------------
# Intent registry
# ---------------------------------------------------------------------------
class Intent:
    def __init__(self, name: str, templates: list[str], fn: Callable, title: str, example: str, safe: bool = False,
                 palette: bool = True, late: bool = False) -> None:
        self.name, self.fn, self.title, self.example, self.safe, self.palette = name, fn, title, example, safe, palette
        self.templates, self.late = templates, late
        self.pats = [compile_template(t) for t in templates]
        self.samples = [s for t in templates for s in expand(t)] if safe else []


INTENTS: list[Intent] = []


def intent(name: str, templates: list[str], title: str, example: str, *, safe: bool = False, palette: bool = True,
           late: bool = False) -> Callable:
    """Register an instant command. safe: harmless enough to run on a fuzzy (medium) match. late: greedy slot
    templates ("open {app}") that only get a turn after the regex skills, so they never steal "open the library"."""
    def deco(fn: Callable) -> Callable:
        INTENTS.append(Intent(name, templates, fn, title, example, safe, palette, late))
        return fn
    return deco


HIGH, MEDIUM = 0.95, 0.85


def match(text: str, *, fuzzy: bool = True, late: bool | None = None) -> tuple[Intent, dict[str, Any], float] | None:
    """Best intent for `text` with its slots and a confidence in [0, 1]; None if nothing is close.
    late=None checks every intent, True/False only late/early ones."""
    hits = matches(text, late=late)
    if hits:
        return hits[0]
    if not fuzzy:
        return None
    cand = strip_filler(normalize(text))
    if not cand or len(cand.split()) > 6:
        return None
    best: tuple[float, Intent | None] = (0.0, None)
    for it in INTENTS:
        for smp in it.samples:
            r = difflib.SequenceMatcher(None, cand, smp).ratio()
            if r > best[0]:
                best = (r, it)
    if best[1] is not None and best[0] >= 0.88:
        return best[1], {}, round(best[0] * 0.95, 3)
    return None


def matches(text: str, *, late: bool | None = None) -> list[tuple[Intent, dict[str, Any], float]]:
    """Every exact template hit, in registry order (1.0 as heard, 0.96 after dropping polite filler)."""
    t = normalize(text)
    out: list[tuple[Intent, dict[str, Any], float]] = []
    seen: set[str] = set()
    for conf, cand in ((1.0, t), (0.96, strip_filler(t))):
        if not cand or (conf < 1 and cand == t):
            continue
        for it in INTENTS:
            if it.name in seen or (late is not None and it.late != late):
                continue
            for p in it.pats:
                m = p.match(cand)
                if m:
                    out.append((it, {k: v for k, v in m.groupdict().items() if v is not None}, conf))
                    seen.add(it.name)
                    break
    return out


def instant(conn: sqlite3.Connection, text: str, phase: str = "early") -> dict[str, Any] | None:
    """Run the matching instant command if confident enough; None means "not mine, keep routing".
    phase: "early" (before the regex skills), "late" (greedy app/file templates, after them) or "fuzzy" (last)."""
    if phase == "fuzzy":
        hit = match(text)
        cands = [hit] if hit and hit[2] < HIGH else []
    else:
        cands = matches(text, late=phase == "late")
    for it, slots, conf in cands:
        if conf < HIGH and not (conf >= MEDIUM and it.safe):
            continue
        res = it.fn(conn, slots, text)
        if res is not None:
            res.setdefault("confidence", conf)
            return res
    return None


# ---------------------------------------------------------------------------
# Rooms / themes the regex skills own: never steal them for app control
# ---------------------------------------------------------------------------
def _is_room(target: str) -> bool:
    t = target.strip().lower()
    try:
        rooms = _ac()._ROOMS
    except Exception:
        return False
    if re.fullmatch(r"(?:the |my )?(?:(?:paper|book|textbook|item|work|number)\s*)?#?\s*\d+(?:.*page.*)?", t):
        return True
    if re.fullmatch(r"(?:the )?(?:light|dark|ivory|plum|solarcore|solar|daylight ivory|deep plum)(?: mode| theme)?", t):
        return True
    if re.fullmatch(r"(?:the |this |that )?(?:room|browser|panel|window|it|that|this|studio|orb|companion)", t):
        return True
    return any(re.fullmatch(rf"(?:the |my |our )?(?:{pat})(?: room| tab| page| view)?", t) for _r, pat in rooms)


_APP_STOP = re.compile(r"^(?:the|my|up)\s+|\s+(?:app|application|program|window)$", re.I)


def _app_name(raw: str) -> str:
    return _APP_STOP.sub("", _APP_STOP.sub("", raw.strip())).strip()


# ---------------------------------------------------------------------------
# Media / volume (free tier: runs immediately)
# ---------------------------------------------------------------------------
_MEDIA_WORDS = "(music|song|track|spotify|playback|audio|video|tunes|the music|my music|some music|the song|the track|this song|this track)"


@intent("media_play", [f"(play|resume|unpause|start) [{_MEDIA_WORDS}]", f"(continue|keep) [playing] [{_MEDIA_WORDS}]"],
        "Play / resume music", "play music", safe=True)
def _media_play(conn, s, text):
    return _tool_out(conn, "media", "media_control", {"action": "play_pause"}, lambda r: "Play/pause sent.")


@intent("media_pause", [f"pause [{_MEDIA_WORDS}]", f"(stop|halt) {_MEDIA_WORDS}", "(pause|stop) (it|that|playback)"],
        "Pause music", "pause the music", safe=True)
def _media_pause(conn, s, text):
    return _tool_out(conn, "media", "media_control", {"action": "play_pause"}, lambda r: "Paused.")


@intent("media_next", [f"(next|skip) [{_MEDIA_WORDS}]", f"skip [(this|the)] (song|track)", "(play )?(the )?next (song|track|one)",
                       "next one"], "Next track", "next song", safe=True)
def _media_next(conn, s, text):
    return _tool_out(conn, "media", "media_control", {"action": "next"}, lambda r: "Skipped.")


@intent("media_prev", ["(previous|last|prev) [(song|track|one)]", "go back [a] (song|track)", "play (the )?(previous|last) (song|track)"],
        "Previous track", "previous song", safe=True)
def _media_prev(conn, s, text):
    return _tool_out(conn, "media", "media_control", {"action": "previous"}, lambda r: "Back one.")


@intent("volume_set", ["[(set|turn|put|change)] [the] volume [(to|at)] {n:int} [(percent|%)]", "volume {n:int}",
                       "(set|turn) [it|the sound] to {n:int} [(percent|%)] [volume]"],
        "Set volume to N%", "volume 30", safe=True)
def _volume_set(conn, s, text):
    n = to_int(s.get("n"))
    if n is None or not 0 <= n <= 100:
        return _out("volume", "Volume goes from 0 to 100.")
    return _tool_out(conn, "volume", "set_volume", {"percent": n}, lambda r: f"Volume {r['summary']}.")


@intent("volume_up", ["[turn] [the] (volume|sound|it) up [(by|a)] [{n:int}] [(percent|%|points|bit|little)]",
                      "turn up [the] (volume|sound|music)", "louder", "(volume|sound) up", "(raise|increase) [the] volume [by {n:int}]",
                      "(make it|a bit|little) louder"], "Volume up", "volume up", safe=True)
def _volume_up(conn, s, text):
    return _tool_out(conn, "volume", "volume_step", {"direction": "up", "amount": to_int(s.get("n")) or 10}, lambda r: f"Volume {r['summary']}.")


@intent("volume_down", ["[turn] [the] (volume|sound|it) down [(by|a)] [{n:int}] [(percent|%|points|bit|little)]",
                        "turn down [the] (volume|sound|music)", "(quieter|softer)", "(volume|sound) down",
                        "(lower|decrease|reduce) [the] volume [by {n:int}]", "(make it|a bit|little) (quieter|softer)"],
        "Volume down", "volume down", safe=True)
def _volume_down(conn, s, text):
    return _tool_out(conn, "volume", "volume_step", {"direction": "down", "amount": to_int(s.get("n")) or 10}, lambda r: f"Volume {r['summary']}.")


@intent("volume_mute", ["(mute|unmute) [the] (sound|volume|audio|pc|computer|speakers|music|laptop|system)",
                        "(mute|unmute) (the )?(system|pc|computer) (sound|volume|audio)", "toggle mute"],
        "Mute / unmute the PC", "mute the sound", safe=True)
def _volume_mute(conn, s, text):
    return _tool_out(conn, "volume", "volume_step", {"direction": "mute"}, lambda r: "Mute toggled.")


# ---------------------------------------------------------------------------
# Apps and windows
# ---------------------------------------------------------------------------
@intent("lock", ["lock [(the|my)] (pc|computer|screen|laptop|machine|workstation|desktop)", "lock (it|this) (up|down)"],
        "Lock the PC (asks first)", "lock the pc")
def _lock(conn, s, text):
    return _tool_out(conn, "lock", "lock_screen", {}, lambda r: "Locked.", "Lock the PC? Confirm below.")


@intent("settings_page", ["[(open|show|go to|take me to)] [the] [windows] {page} settings", "[(open|show)] settings for {page}",
                          "(open|show) [the] [windows] settings [(page|app)] [for] {page}"],
        "Open a Windows Settings page", "open bluetooth settings")
def _settings_page(conn, s, text):
    key = settings_lookup(s.get("page", ""))
    if not key:
        return None
    e = SETTINGS[key]
    pa = {"action": "pc_open_settings", "label": f"Open Settings: {e[0]}", "params": {"page": key}}
    if _trusted("pc_open_settings"):
        try:
            h_open_settings(conn, {"page": key})
            return _out("settings", f"Opened {e[0]} settings.")
        except Exception as exc:
            return _out("settings", f"Couldn't: {str(exc)[:120]}")
    return _out("settings", f"Open {e[0]} settings? Confirm below.", pending_actions=[pa])


@intent("app_close", ["(close|quit|exit|shut) [down] {app}"], "Close an app (asks first)", "close discord", late=True)
def _app_close(conn, s, text):
    app = _app_name(s.get("app", ""))
    if not app or _is_room(app) or re.search(r"\b(?:timer|reminder|day|record)\b", app):
        return None
    return _tool_out(conn, "app_close", "close_window", {"title": app}, lambda r: "Closed.", "")


@intent("app_switch", ["(switch|swap|flip|alt tab) to {app}", "focus [on] {app}", "(go|jump) [over] to {app}",
                       "bring {app} [to the] (front|forward)"], "Switch to an open app", "switch to spotify", late=True)
def _app_switch(conn, s, text):
    app = _app_name(s.get("app", ""))
    if not app or _is_room(app) or re.search(r"\b(?:mode|theme|record|sleep|bed)\b", app):
        return None
    r = _run_tool(conn, "focus_window", {"title": app})
    if not r["ok"]:
        # "go to X" with no such window is probably not about windows at all: let the brain have it
        return None if re.match(r"(?:go|jump)\b", normalize(text)) else _out("app_switch", _err(r))
    return _out("app_switch", f"Switched to {r['summary']}.", tool_events=[{"tool": "focus_window", "status": "ok", "summary": r["summary"]}])


# ---------------------------------------------------------------------------
# Timers (delegates to the companion's timer skill so the UI and scheduler stay in step)
# ---------------------------------------------------------------------------
@intent("timer_short", ["[(a|an)] {d:dur} timer [(for|called|named) {label}]", "timer [for] {d:dur} [(for|called|named) {label}]",
                        "{d:dur} [study] (pomodoro|focus timer|countdown)", "[(start|set)] [(a|the|my)] pomodoro [timer]"],
        "Start a timer", "25 minute timer")
def _timer_short(conn, s, text):
    ac = _ac()
    low = normalize(text)
    if not s.get("d"):
        low, s = "set a timer for 25 minutes", {"label": "pomodoro"}
    if s.get("label"):
        low = re.sub(r"\b(?:for|called|named)\s+" + re.escape(s["label"]) + r"$", "", low).strip()
        low += " for " + s["label"]
    return ac.sk_timer(conn, text, low, None)


# ---------------------------------------------------------------------------
# Screen, study
# ---------------------------------------------------------------------------
@intent("screen", ["(what's|what is|whats) on my screen", "what am i looking at", "(read|look at|check) my screen",
                   "what('s| is) (this|that) (window|on screen|page)", "what('s| is) on (the|this) screen"],
        "What's on my screen", "what's on my screen", safe=True)
def _screen(conn, s, text):
    r = _run_tool(conn, "screen_context", {"question": text})
    ev = [{"tool": "screen_context", "status": "ok" if r["ok"] else "error", "summary": r.get("summary", "")}]
    if not r["ok"]:
        return _out("screen", _err(r), tool_events=ev)
    body = str(r["result"]).strip()
    first = body.split("\n", 1)[0][:240]
    return _out("screen", body if len(body) < 600 else body[:600] + "…", speak=first, tool_events=ev, card=body)


@intent("quiz", ["(quiz|test) me [(on|about|in)] {topic}", "(give|make) me a quiz (on|about) {topic}",
                 "(quiz|test) me", "(start|give me) a [study] quiz"], "Quiz me on a topic", "quiz me on tokamaks")
def _quiz(conn, s, text):
    topic = (s.get("topic") or "").strip()
    topic = re.sub(r"^(?:the|my|some)\s+", "", topic)
    args: dict[str, Any] = {"topic": topic} if topic else {}
    try:  # df-chat: "quiz me on calc III" / "test me on orgo" quizzes that course's shelf
        import atelier_courses

        slug = atelier_courses.alias_slug(topic) if topic else None
        c = atelier_courses.get(conn, slug) if slug else None
        if c:
            args = {"course": c["name"]}
            topic = c["name"]
    except Exception:
        pass
    r = _run_tool(conn, "start_quiz", args)
    ev = [{"tool": "start_quiz", "status": "ok" if r["ok"] else "error", "summary": r.get("summary", "")}]
    if not r["ok"]:
        return _out("quiz", _err(r), tool_events=ev)
    try:
        d = json.loads(r["result"])
        n, title = len(d.get("questions") or []), d.get("title") or topic
    except ValueError:
        n, title = 0, topic
    return _out("quiz", f"Quiz ready: {n} questions on {title}. It's open in Study.", tool_events=ev,
                ui_actions=r.get("ui_actions") or [{"type": "open_room", "room": "study"}])


# ---------------------------------------------------------------------------
# Find my file (#21)
# ---------------------------------------------------------------------------
FILE_KINDS: list[tuple[str, tuple[str, ...]]] = [
    (r"open ?rocket|\bork\b|rocket (?:sim|file|design)", (".ork",)),
    (r"\bstls?\b|3d (?:model|print)|print file", (".stl", ".3mf", ".obj")),
    (r"\b3mf\b", (".3mf",)),
    (r"g-?code", (".gcode", ".bgcode")),
    (r"\bstep\b|\bstp\b|cad (?:file|model)|fusion", (".step", ".stp", ".f3d", ".iges", ".igs")),
    (r"auto ?cad|\bdwg\b|\bdxf\b|drawing", (".dwg", ".dxf")),
    (r"blender|\bblend\b", (".blend",)),
    (r"matlab|\.m\b|live script", (".m", ".mlx", ".mat", ".fig")),
    (r"kicad|schematic|\bpcb\b", (".kicad_pcb", ".kicad_sch", ".kicad_pro")),
    (r"arduino|sketch|\bino\b", (".ino",)),
    (r"jupyter|notebook|ipynb", (".ipynb",)),
    (r"python|\.py\b|script", (".py",)),
    (r"\bpdfs?\b|paper|handout|syllabus", (".pdf",)),
    (r"word (?:doc|file)|\bdocx?\b|essay|report", (".docx", ".doc")),
    (r"powerpoint|slides?|deck|presentation|pptx?", (".pptx", ".ppt")),
    (r"excel|spreadsheet|\bxlsx?\b|\bcsv\b|sheet", (".xlsx", ".xls", ".csv")),
    (r"latex|\btex\b", (".tex",)),
    (r"photo|picture|image|screenshot|\bpng\b|\bjpe?g\b", (".png", ".jpg", ".jpeg", ".heic", ".webp")),
    (r"video|recording|clip|\bmp4\b", (".mp4", ".mov", ".mkv")),
    (r"audio|\bmp3\b|\bwav\b|song file", (".mp3", ".wav", ".flac", ".m4a")),
    (r"\bzip\b|archive", (".zip", ".7z", ".rar")),
    (r"text file|\btxt\b|markdown|\bmd\b", (".txt", ".md")),
]
_FILE_STOP = set("""a an the my me our of from for in on at to with that this those these file files folder document doc
docs one thing find where is wheres where's locate search look open show pull up get bring last latest recent newest
yesterday today week month ago days earlier i made saved downloaded edited worked""".split())
_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "appdata", "$recycle.bin", ".cache", "site-packages"}
_DATE_RX = re.compile(r"\b(?:from |since |on )?(yesterday|today|this morning|last night|this week|last week|this month|last month|"
                      r"(\d+|a|two|three|four|five) (days?|weeks?) ago|(?:on |last )?(monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b", re.I)


def _date_range(phrase: str, now: dt.datetime) -> tuple[float, float] | None:
    m = _DATE_RX.search(phrase or "")
    if not m:
        return None
    w = m.group(1).lower()
    d0 = dt.datetime.combine(now.date(), dt.time())
    day = dt.timedelta(days=1)
    if w == "today" or w == "this morning":
        a, b = d0, d0 + day
    elif w in ("yesterday", "last night"):
        a, b = d0 - day, d0 + (dt.timedelta(hours=6) if w == "last night" else dt.timedelta())
        if w == "last night":
            a = d0 - day + dt.timedelta(hours=17)
    elif w == "this week":
        a, b = d0 - dt.timedelta(days=now.weekday()), d0 + day
    elif w == "last week":
        a = d0 - dt.timedelta(days=now.weekday() + 7)
        b = a + dt.timedelta(days=7)
    elif w == "this month":
        a, b = d0.replace(day=1), d0 + day
    elif w == "last month":
        b = d0.replace(day=1)
        a = (b - day).replace(day=1)
    elif m.group(2):
        n = to_int(m.group(2)) or (1 if m.group(2) == "a" else 1)
        span = dt.timedelta(days=n * (7 if m.group(3).startswith("week") else 1))
        a, b = d0 - span - day, d0 - span + day * 2
    elif m.group(4):
        wd = sched._WD[m.group(4).lower()]
        back = (now.weekday() - wd) % 7 or 7
        a = d0 - dt.timedelta(days=back)
        b = a + day
    else:
        return None
    return a.timestamp(), b.timestamp()


def _file_roots() -> list[Path]:
    try:
        import atelier_pc

        return atelier_pc.folders()
    except Exception:
        return []


def find_files(query: str, *, roots: list[Path] | None = None, now: dt.datetime | None = None, limit: int = 6,
               budget_s: float = 2.5, max_files: int = 60000) -> dict[str, Any]:
    """Search approved folders. -> {"hits": [{path, name, mtime, score}], "exts", "words", "range", "roots", "scanned"}."""
    now = now or dt.datetime.now()
    q = normalize(query)
    exts: list[str] = []
    rest = q
    for rx, ex in FILE_KINDS:
        mm = re.search(rx, rest)
        if mm:
            exts.extend(e for e in ex if e not in exts)
            rest = rest[:mm.start()] + " " + rest[mm.end():]
    explicit = re.findall(r"\.([a-z0-9_]{1,10})\b", q)
    exts.extend("." + e for e in explicit if "." + e not in exts)
    rng = _date_range(q, now)
    rest = _DATE_RX.sub(" ", rest)
    words = [w for w in re.findall(r"[a-z0-9][a-z0-9_+-]*", rest) if w not in _FILE_STOP and len(w) > 1]
    roots = _file_roots() if roots is None else roots
    t0 = time.monotonic()
    scanned = 0
    hits: list[tuple[float, float, Path]] = []
    for root in roots:
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d.lower() not in _SKIP_DIRS and not d.startswith(".")
                           and len(Path(dirpath).relative_to(root).parts) < 7]
            for fn in filenames:
                scanned += 1
                low = fn.lower()
                ext = os.path.splitext(low)[1]
                if exts and ext not in exts:
                    continue
                stem = os.path.splitext(low)[0]
                if words:
                    got = sum(1 for w in words if w in stem or (len(w) > 3 and difflib.SequenceMatcher(None, w, stem).find_longest_match(0, len(w), 0, len(stem)).size >= len(w) - 1))
                    if got == 0:
                        continue
                    sc = got / len(words)
                else:
                    sc = 0.5
                p = Path(dirpath) / fn
                try:
                    mt = p.stat().st_mtime
                except OSError:
                    continue
                if rng and not rng[0] <= mt < rng[1]:
                    continue
                if exts:
                    sc += 0.3
                hits.append((sc, mt, p))
                if scanned >= max_files:
                    break
            if time.monotonic() - t0 > budget_s or scanned >= max_files:
                break
    hits.sort(key=lambda x: (-x[0], -x[1]))
    return {"hits": [{"path": str(p), "name": p.name, "mtime": mt, "score": round(sc, 2),
                      "modified": dt.datetime.fromtimestamp(mt).strftime("%b %d %I:%M %p").replace(" 0", " ")} for sc, mt, p in hits[:limit]],
            "exts": exts, "words": words, "range": rng, "roots": [str(r) for r in roots], "scanned": scanned}


_FILEISH = re.compile(r"\b(?:file|files|folder|document|doc|docx|pdf|stl|stls|3mf|gcode|ork|openrocket|dwg|dxf|blend|"
                      r"blender file|matlab|kicad|schematic|ipynb|spreadsheet|csv|xlsx|slides|powerpoint|"
                      r"pptx|photo|picture|screenshot|image|video|recording|zip)\b", re.I)
_NOT_FILE = re.compile(r"\b(?:papers?|books?|textbooks?|sources|readings|references|notes?|library|arxiv|in the library)\b", re.I)


@intent("find_file", ["(find|locate|search for|look for|where('s| is| did i (put|save))) [me] {q}",
                      "(open|pull up|bring up|show me) {q}"], "Find a file in your folders", "find the gauntlet stl", late=True)
def _find_file(conn, s, text):
    q = s.get("q", "")
    opener = bool(re.match(r"(?:open|pull up|bring up|show me)\b", normalize(text)))
    if not _FILEISH.search(q) or _NOT_FILE.search(q):
        return None
    res = find_files(q)
    if not res["roots"]:
        return _out("find_file", "No approved folders to search. Add some under pc_folders in settings.")
    if not res["hits"]:
        what = " ".join(res["words"]) or "that"
        kind = "/".join(res["exts"][:3])
        return _out("find_file", f"Nothing matching {what}{' (' + kind + ')' if kind else ''} in your approved folders.")
    top = res["hits"][0]
    body = "\n".join(f"- {h['name']} · {h['modified']} · {h['path']}" for h in res["hits"])
    pend = []
    try:
        import atelier_pc

        p = atelier_pc.check_path(top["path"])
        pend = [{"action": "pc_open_path", "label": f"Open {p.name}", "params": {"path": str(p)}}]
    except Exception:
        pass
    lead = f"Found {top['name']} ({top['modified']})" + (f", plus {len(res['hits']) - 1} more" if len(res["hits"]) > 1 else "") + "."
    if pend and opener:
        lead += " Confirm below to open it."
    return _out("find_file", f"{lead}\n\n---\n\n{body}", speak=lead, card=body, pending_actions=pend,
                tool_events=[{"tool": "find_file", "status": "ok", "summary": f"{len(res['hits'])} found"}])


# open {app} goes last among app intents so files, settings and rooms win first
@intent("app_open", ["(open|launch|start|run|fire up|boot up|load) {app}"], "Open an app", "open spotify", late=True)
def _app_open(conn, s, text):
    app = _app_name(s.get("app", ""))
    if not app or _is_room(app) or _FILEISH.search(app) or re.search(r"\b(?:timer|reminder|quiz|focus|session|the day)\b", app):
        return None
    site = re.fullmatch(r"(?:https?://)?((?:[a-z0-9-]+\.)+(?:com|org|net|edu|io|gov|ai|dev|app|co|us|uk|tv|gg|me)(?:/\S*)?)", app)
    if site:
        return _tool_out(conn, "app_open", "open_url", {"url": "https://" + site.group(1)}, lambda r: f"Opened {site.group(1)}.")
    return _tool_out(conn, "app_open", "open_app", {"name": app}, lambda r: f"Opened {app}.")


# ---------------------------------------------------------------------------
# Reminder follow-ups (#19): snooze, change, undo
# ---------------------------------------------------------------------------
def note_reminder(conn: sqlite3.Connection, r: dict[str, Any], relative: bool = False) -> None:
    """Called by the reminder skill after it adds one, so "make it 15" / "undo that" know what "it" is."""
    _set_meta_json(conn, "cmds.last_op", {"kind": "reminder", "op": "add", "sid": r.get("schedule_id"), "mem_id": r.get("mem_id"),
                                          "text": r.get("text", ""), "rel": relative, "ts": time.time()})


def note_timer(conn: sqlite3.Connection, t: dict[str, Any]) -> None:
    _set_meta_json(conn, "cmds.last_op", {"kind": "timer", "op": "add", "tid": t["id"], "label": t.get("text") or "timer", "ts": time.time()})


def _target(conn: sqlite3.Connection, prefer_fired: bool) -> dict[str, Any] | None:
    now = time.time()
    last = _meta_json(conn, "cmds.last_op")
    fired = _meta_json(conn, "cmds.last_fired")
    last = last if last and now - float(last.get("ts") or 0) < UNDO_WINDOW * 4 else {}
    fired = fired if fired and now - float(fired.get("ts") or 0) < FIRED_WINDOW else {}
    if prefer_fired and fired and float(fired["ts"]) >= float(last.get("ts") or 0):
        return {"kind": "reminder", "sid": fired["sid"], "mem_id": fired.get("mem_id"), "text": fired.get("text", ""), "fired": True, "rel": True}
    if last.get("kind") == "reminder":
        return {**last, "sid": last.get("new_sid") or last.get("sid")}
    if last.get("kind") == "timer":
        return last
    if fired:
        return {"kind": "reminder", "sid": fired["sid"], "mem_id": fired.get("mem_id"), "text": fired.get("text", ""), "fired": True, "rel": True}
    return None


def _minutes(s: str | None, default: int) -> int:
    if not s:
        return default
    secs = sched.parse_duration(s)
    if secs:
        return max(1, round(secs / 60))
    n = to_int(re.sub(r"\s*(?:more\s+)?(?:min(?:ute)?s?)?$", "", s.strip()))
    return n if n else default


def snooze_reminder(conn: sqlite3.Connection, sid: int, minutes: int) -> dict[str, Any]:
    """Snooze reminder `sid` by `minutes` and remember how to undo it. Used by voice and by the UI endpoint."""
    before = sched.snapshot_row(conn, sid)
    row = sched.snooze(conn, sid, minutes * 60)
    _set_meta_json(conn, "cmds.last_op", {"kind": "reminder", "op": "snooze", "sid": sid, "mem_id": row.get("mem_id"),
                                          "new_sid": row["id"] if row.get("created") else None, "prev": before,
                                          "text": row["text"], "rel": True, "ts": time.time()})
    return row


@intent("snooze", ["snooze [(it|that|this|the reminder)] [for] [another] [{m}]", "remind me again in {m}", "(give me|wait) {m:dur} more",
                   "(not now|later)[,] remind me in {m}"], "Snooze the last reminder", "snooze 10", palette=False)
def _snooze(conn, s, text):
    tg = _target(conn, prefer_fired=True)
    if not tg or tg.get("kind") != "reminder" or not tg.get("sid"):
        return _out("snooze", "There's no reminder to snooze right now.") if re.match(r"snooze", normalize(text)) else None
    mins = _minutes(s.get("m"), int(_settings().get("snooze_minutes") or 10))
    try:
        row = snooze_reminder(conn, int(tg["sid"]), mins)
    except ValueError as exc:
        return _out("snooze", f"Couldn't snooze: {exc}.")
    return _out("snooze", f"Snoozed “{row['text']}” {mins} minute{'s' * (mins != 1)} — back at {_clock(dt.datetime.fromtimestamp(row['due_ts']))}.",
                ui_actions=[{"type": "refresh_ambient"}], tool_events=[{"tool": "snooze_reminder", "status": "ok", "summary": f"{mins} min"}])


_CHANGE_TPL = ["(make|change|move|switch) (it|that|the reminder|the timer) [to] {x}", "actually[,] (make it|make that|change it to) {x}",
               "(push|move|bump|shift) (it|that|the reminder) [(to|until|till)] {x}",
               "(push|move|bump) (to|until|till) {x}", "reschedule (it|that) [(to|for)] {x}"]


def _new_due(x: str, cur: dt.datetime | None, relative: bool, now: dt.datetime) -> dt.datetime | None:
    x = normalize(x)
    if re.match(r"(?:back|forward|out|later)\b", x):
        x = re.sub(r"^(?:back|forward|out|later)\s+(?:by\s+)?", "", x)
        sec = sched.parse_duration(x)
        return (cur or now) + dt.timedelta(seconds=sec) if sec else None
    m = re.fullmatch(r"(?:by\s+)?(?:an?\s+)?(?:another\s+)?(" + sched._DUR + r"(?:\s*(?:,|and)?\s*" + sched._DUR + r")*)(?:\s+later)?", x)
    if m and cur is not None and not relative and re.match(r"(?:by|another)\b", x):
        return cur + dt.timedelta(seconds=sched.parse_duration(m.group(1)))
    if m:
        return now + dt.timedelta(seconds=sched.parse_duration(m.group(1)))
    n = to_int(re.sub(r"\s*(?:min(?:ute)?s?)$", "", x)) if re.fullmatch(r"[\w -]+", x) else None
    if n is not None and (relative or re.search(r"min", x)):
        return now + dt.timedelta(minutes=n)
    p = sched.parse_when(("at " + x) if n is not None or re.fullmatch(r"\d{1,2}(?::\d{2})?\s*(?:[ap]\.?m\.?)?", x) else x, now)
    if p["due"] is None:
        return None
    has_clock = bool(sched._CLOCK.search(" at " + x if n is not None else x) or re.search(r"\b(?:morning|afternoon|evening|tonight|night|noon|midnight)\b", x))
    if not has_clock and cur is not None:
        due = dt.datetime.combine(p["due"].date(), cur.time())
        return due if due > now else due + dt.timedelta(days=1)
    return p["due"]


@intent("change", _CHANGE_TPL, "Change the last reminder", "push it to tomorrow", palette=False)
def _change(conn, s, text):
    tg = _target(conn, prefer_fired=False)
    if not tg:
        return None
    now = dt.datetime.now().replace(microsecond=0)
    x = s.get("x", "")
    if tg.get("kind") == "timer":
        secs = sched.parse_duration(x) or ((to_int(x) or 0) * 60)
        if not secs:
            return None
        sched.cancel_timer(conn, tg["tid"])
        ac = _ac()
        lab = tg.get("label") or "timer"
        res = ac.sk_timer(conn, text, f"set a timer for {secs} seconds" + ("" if lab == "timer" else f" for {lab}"), None)
        res["ui_actions"] = [{"type": "cancel_timer", "id": tg["tid"]}] + res["ui_actions"]
        return res
    sid = tg.get("sid")
    row = sched.get_row(conn, sid) if sid else None
    cur = dt.datetime.fromtimestamp(row["due_ts"]) if row else None
    due = _new_due(x, cur, bool(tg.get("rel")), now)
    if due is None:
        return None
    if due <= now:
        return _out("change", "That time has already passed.")
    before = sched.snapshot_row(conn, sid, tg.get("mem_id"))
    new = sched.set_due(conn, sid, due, tg.get("mem_id"), tg.get("text", ""))
    _set_meta_json(conn, "cmds.last_op", {"kind": "reminder", "op": "change", "sid": new["id"], "mem_id": new.get("mem_id"),
                                          "created": not row, "prev": before, "text": new["text"],
                                          "rel": bool(sched.parse_duration(x)) or bool(tg.get("rel") and to_int(x)), "ts": time.time()})
    return _out("change", f"Moved “{new['text']}” to {sched.fmt_when(due)}.", ui_actions=[{"type": "refresh_ambient"}],
                tool_events=[{"tool": "reschedule_reminder", "status": "ok", "summary": sched.fmt_when(due)}])


@intent("undo", ["undo [(that|it|this|the last one|last|the reminder|the snooze|the timer)]", "scratch that",
                 "cancel (that|the last) (reminder|timer|snooze)", "(delete|remove) (that|the last) reminder",
                 "never ?mind (that|the) (reminder|timer)", "take (that|it) back"], "Undo the last reminder or timer", "undo that", palette=False)
def _undo(conn, s, text):
    last = _meta_json(conn, "cmds.last_op")
    if not last or time.time() - float(last.get("ts") or 0) > UNDO_WINDOW:
        return None  # nothing of ours to undo; another undo (e.g. the action timeline) may want it
    _set_meta_json(conn, "cmds.last_op", None)
    if last["kind"] == "timer":
        n = sched.cancel_timer(conn, last["tid"])
        return _out("undo", "Timer cancelled." if n else "That timer already finished.", ui_actions=[{"type": "cancel_timer", "id": last["tid"]}])
    op, txt = last.get("op"), last.get("text", "")
    if op == "add":
        if last.get("sid"):
            conn.execute("UPDATE companion_schedule SET status = 'cancelled' WHERE id = ?", (last["sid"],))
        if last.get("mem_id"):
            conn.execute("DELETE FROM jarvis_memory WHERE id = ? AND category = 'reminder'", (last["mem_id"],))
        conn.commit()
        msg = f"Removed the reminder “{txt}”."
    elif op == "snooze" and last.get("new_sid"):
        conn.execute("UPDATE companion_schedule SET status = 'cancelled' WHERE id = ?", (last["new_sid"],))
        sched.restore_row(conn, {k: v for k, v in (last.get("prev") or {}).items() if k != "sid"} | {"sid": None})
        conn.commit()
        msg = f"Snooze undone for “{txt}”."
    else:
        prev = last.get("prev") or {}
        if last.get("created"):
            conn.execute("UPDATE companion_schedule SET status = 'cancelled' WHERE id = ?", (last["sid"],))
            conn.commit()
            prev = {**prev, "sid": None}
        sched.restore_row(conn, prev)
        when = sched.fmt_when(dt.datetime.fromtimestamp(prev["due_ts"])) if prev.get("due_ts") else "no set time"
        msg = f"Put “{txt}” back to {when}."
    return _out("undo", msg, ui_actions=[{"type": "refresh_ambient"}], tool_events=[{"tool": "undo_reminder", "status": "ok", "summary": op or ""}])


def reminder_action(conn: sqlite3.Connection, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """POST /api/companion/reminder-action {op: snooze|done|undo, schedule_id, minutes} -> (json, status)."""
    op = str(body.get("op") or "").lower()
    try:
        sid = int(body.get("schedule_id") or 0)
    except (TypeError, ValueError):
        sid = 0
    if op == "undo":
        r = _undo(conn, {}, "undo")
        return ({"ok": True, "text": r["reply"]}, 200) if r else ({"ok": False, "error": "nothing to undo"}, 404)
    row = sched.get_row(conn, sid) if sid else None
    if row is None or row["kind"] != "reminder":
        return {"ok": False, "error": "no such reminder"}, 404
    if op == "snooze":
        try:
            mins = max(1, min(int(body.get("minutes") or _settings().get("snooze_minutes") or 10), 7 * 1440))
            new = snooze_reminder(conn, sid, mins)
        except (TypeError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}, 400
        return {"ok": True, "reminder": new, "text": f"Snoozed {mins} min — back at {_clock(dt.datetime.fromtimestamp(new['due_ts']))}."}, 200
    if op == "done":
        import jarvis_engine as je

        if row.get("mem_id"):
            je.update_memory_status(conn, row["mem_id"], "done")
            sched.cancel_for_memory(conn, row["mem_id"], stop_repeat=False)
        return {"ok": True, "text": f"Crossed off “{row['text']}”."}, 200
    return {"ok": False, "error": "op must be snooze, done or undo"}, 400


# ---------------------------------------------------------------------------
# Calendar-anchored reminders (#20)
# ---------------------------------------------------------------------------
_KIND = r"class|lecture|lab|meeting|seminar|recitation|exam|midterm|final|quiz|appointment|session|office hours|practice|event|call|shift|tutoring"
_ANCHOR = re.compile(
    rf"(?:^|\s)(?:(?P<off>{sched._DUR})\s+)?(?P<rel>before|after|at the (?:start|end|beginning) of|when)\s+(?:my |the |our )?"
    rf"(?P<what>next(?:\s+(?:{_KIND}))?|(?:[\w&.'+#-]+\s+){{0,4}}?(?:{_KIND})|[\w&.'+#-]+(?:\s+[\w&.'+#-]+){{0,3}}?)"
    rf"(?:\s+(?P<edge>ends|starts|begins|finishes|is over|gets out|lets out))?(?=\s|$|[,.;!?])", re.I)
_GENERIC = set(f"next my the our {_KIND.replace('|', ' ')} office hours".split())
_VAGUE = set("i me we you it that this get got home done back work finish finished bed".split())


def _events(now: dt.datetime) -> list[dict[str, Any]] | None:
    try:
        import atelier_connectors as cx

        if not cx.calendar_configured():
            return None
        return cx.upcoming(days=8, limit=50, now=now)
    except Exception:
        return None


def _pick_event(what: str, evs: list[dict[str, Any]], now: dt.datetime, need_start: bool) -> dict[str, Any] | None:
    words = [w for w in re.findall(r"[\w&+#]+", what.lower()) if w not in _GENERIC and w not in _VAGUE and (len(w) > 2 or w.isdigit())]
    kind = next((k for k in _KIND.split("|") if re.search(rf"\b{k}\b", what.lower())), "")
    live = [e for e in evs if not e.get("all_day") and (e["start"] > now if need_start else e["end"] > now)]
    if not words:
        if not kind and not what.lower().startswith("next"):
            return None
        if kind in ("class", "lecture", "lab", "recitation"):
            cls = [e for e in live if re.search(r"\b(?:class|lecture|lab|recitation)\b|\b[A-Z]{2,4}\s?\d{3}\b", e["title"], re.I)]
            return (cls or live or [None])[0]
        if kind:
            k = [e for e in live if re.search(rf"\b{kind}", e["title"], re.I)]
            return (k or live or [None])[0]
        return live[0] if live else None
    best, best_sc = None, 0.0
    for e in live:
        t = e["title"].lower()
        sc = sum(1 for w in words if re.search(rf"\b{re.escape(w)}", t)) / len(words)
        if sc > best_sc:
            best, best_sc = e, sc
    return best if best_sc >= 0.5 else None


def anchored_reminder(conn: sqlite3.Connection, raw: str, *, now: dt.datetime | None = None,
                      events: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """'call mom after ODE class' -> reminder at the end of the next ODE event. None if `raw` has no event anchor."""
    m = _ANCHOR.search(raw)
    if not m:
        return None
    what = m.group("what").strip()
    typed = bool(re.search(rf"\b(?:{_KIND})\b|^next\b", what, re.I))
    now = (now or dt.datetime.now()).astimezone()
    evs = events if events is not None else _events(now)
    if evs is None:
        if not typed:
            return None
        return _out("reminder_add", f"I can't see your calendar, so I can't anchor to “{what}”. Add your calendar's iCal link in Settings, "
                                    "or give me a time instead.")
    rel = m.group("rel").lower()
    if rel == "when" and not typed:
        return None
    edge = (m.group("edge") or "").lower()
    at_end = rel == "after" or "end" in rel or (rel == "when" and edge in ("ends", "finishes", "is over", "gets out", "lets out"))
    ev = _pick_event(what, evs, now, need_start=not at_end)
    if ev is None:
        if not typed:
            return None
        return _out("reminder_add", f"I don't see “{what}” on your calendar this week. Give me a time instead?")
    off = sched.parse_duration(m.group("off") or "")
    if at_end:
        due = ev["end"].astimezone() + dt.timedelta(seconds=off)
        rel_txt = f"{_fmt_off(off)} after" if off else "when"
        tail = f"{rel_txt} {ev['title']} {'ends' if not off else ''}".strip()
    else:
        if rel == "before" and not off:
            off = 10 * 60
        due = ev["start"].astimezone() - dt.timedelta(seconds=off)
        tail = f"{_fmt_off(off)} before {ev['title']}" if off else f"when {ev['title']} starts"
    if due <= now:
        due = now + dt.timedelta(minutes=1)
    txt = sched._clean(" " + raw[:m.start()] + " " + raw[m.end():] + " ", [])
    if len(txt) < 2:
        return _out("reminder_add", "Remind you of what?")
    local = due.astimezone().replace(tzinfo=None, second=0, microsecond=0)
    r = sched.add_reminder(conn, txt, local)
    note_reminder(conn, r)
    return _out("reminder_add", f"I'll remind you to {r['text']} at {_clock(local)} ({tail}).",
                tool_events=[{"tool": "add_reminder", "status": "ok", "summary": f"#{r['mem_id']} · {r['when']} · calendar"}],
                ui_actions=[{"type": "refresh_ambient"}])


def _fmt_off(secs: int) -> str:
    if secs % 3600 == 0 and secs >= 3600:
        h = secs // 3600
        return f"{h} hour{'s' * (h != 1)}"
    mi = max(1, round(secs / 60))
    return f"{mi} minute{'s' * (mi != 1)}"


# ---------------------------------------------------------------------------
# Windows Settings pages (our own list of ms-settings: URIs)
# ---------------------------------------------------------------------------
SETTINGS: dict[str, tuple[str, str, str]] = {
    # key: (title, uri, extra keywords)
    "display": ("Display", "ms-settings:display", "screen brightness resolution scale monitor"),
    "nightlight": ("Night light", "ms-settings:nightlight", "blue light warm night"),
    "sound": ("Sound", "ms-settings:sound", "audio speakers output input microphone volume"),
    "sound-devices": ("Sound devices", "ms-settings:sound-devices", "audio devices headphones"),
    "notifications": ("Notifications", "ms-settings:notifications", "alerts do not disturb focus assist"),
    "power": ("Power & battery", "ms-settings:powersleep", "sleep battery power mode energy"),
    "battery": ("Battery saver", "ms-settings:batterysaver", "battery saver energy"),
    "storage": ("Storage", "ms-settings:storagesense", "disk space storage sense cleanup"),
    "multitasking": ("Multitasking", "ms-settings:multitasking", "snap windows virtual desktops alt tab"),
    "clipboard": ("Clipboard", "ms-settings:clipboard", "clipboard history copy paste"),
    "about": ("About this PC", "ms-settings:about", "system info specs pc name"),
    "bluetooth": ("Bluetooth & devices", "ms-settings:bluetooth", "bluetooth headphones pair devices"),
    "printers": ("Printers & scanners", "ms-settings:printers", "printer scanner print"),
    "mouse": ("Mouse", "ms-settings:mousetouchpad", "mouse pointer cursor speed"),
    "touchpad": ("Touchpad", "ms-settings:devices-touchpad", "touchpad trackpad gestures"),
    "pen": ("Pen & Windows Ink", "ms-settings:pen", "pen stylus ink"),
    "autoplay": ("AutoPlay", "ms-settings:autoplay", "autoplay usb"),
    "wifi": ("Wi-Fi", "ms-settings:network-wifi", "wifi wireless network internet"),
    "network": ("Network & internet", "ms-settings:network-status", "network internet ethernet status"),
    "vpn": ("VPN", "ms-settings:network-vpn", "vpn"),
    "hotspot": ("Mobile hotspot", "ms-settings:network-mobilehotspot", "hotspot tethering share internet"),
    "airplane": ("Airplane mode", "ms-settings:network-airplanemode", "airplane flight mode"),
    "proxy": ("Proxy", "ms-settings:network-proxy", "proxy"),
    "personalization": ("Personalization", "ms-settings:personalization", "personalize look"),
    "background": ("Background", "ms-settings:personalization-background", "wallpaper desktop background"),
    "colors": ("Colors", "ms-settings:colors", "accent color dark mode light mode theme"),
    "themes": ("Themes", "ms-settings:themes", "theme"),
    "lockscreen": ("Lock screen", "ms-settings:lockscreen", "lock screen picture"),
    "taskbar": ("Taskbar", "ms-settings:taskbar", "taskbar"),
    "start": ("Start", "ms-settings:personalization-start", "start menu"),
    "fonts": ("Fonts", "ms-settings:fonts", "fonts typeface"),
    "apps": ("Installed apps", "ms-settings:appsfeatures", "apps programs uninstall installed"),
    "default-apps": ("Default apps", "ms-settings:defaultapps", "default browser default apps open with"),
    "startup": ("Startup apps", "ms-settings:startupapps", "startup boot launch at login"),
    "optional-features": ("Optional features", "ms-settings:optionalfeatures", "optional features"),
    "accounts": ("Your info", "ms-settings:yourinfo", "account profile microsoft account"),
    "sign-in": ("Sign-in options", "ms-settings:signinoptions", "sign in pin password windows hello fingerprint face"),
    "email-accounts": ("Email & accounts", "ms-settings:emailandaccounts", "email accounts"),
    "datetime": ("Date & time", "ms-settings:dateandtime", "date time clock timezone time zone"),
    "language": ("Language & region", "ms-settings:regionlanguage", "language region keyboard locale"),
    "typing": ("Typing", "ms-settings:typing", "typing autocorrect keyboard"),
    "speech": ("Speech", "ms-settings:speech", "speech voice recognition"),
    "gaming": ("Game Mode", "ms-settings:gaming-gamemode", "game mode gaming performance"),
    "game-bar": ("Xbox Game Bar", "ms-settings:gaming-gamebar", "game bar xbox capture"),
    "captures": ("Captures", "ms-settings:gaming-gamedvr", "game clips recording captures"),
    "graphics": ("Graphics", "ms-settings:display-advancedgraphics", "gpu graphics preference"),
    "accessibility": ("Accessibility", "ms-settings:easeofaccess", "accessibility ease of access"),
    "text-size": ("Text size", "ms-settings:easeofaccess-display", "text size bigger font"),
    "narrator": ("Narrator", "ms-settings:easeofaccess-narrator", "narrator screen reader"),
    "magnifier": ("Magnifier", "ms-settings:easeofaccess-magnifier", "magnifier zoom"),
    "privacy": ("Privacy & security", "ms-settings:privacy", "privacy permissions"),
    "camera": ("Camera privacy", "ms-settings:privacy-webcam", "camera webcam permission"),
    "microphone": ("Microphone privacy", "ms-settings:privacy-microphone", "microphone mic permission"),
    "location": ("Location", "ms-settings:privacy-location", "location gps"),
    "windows-update": ("Windows Update", "ms-settings:windowsupdate", "update updates patch"),
    "security": ("Windows Security", "ms-settings:windowsdefender", "antivirus defender security virus"),
    "recovery": ("Recovery", "ms-settings:recovery", "reset recovery restore"),
    "activation": ("Activation", "ms-settings:activation", "activation product key license"),
    "troubleshoot": ("Troubleshoot", "ms-settings:troubleshoot", "troubleshooter fix problems"),
    "developers": ("For developers", "ms-settings:developers", "developer mode"),
    "focus": ("Focus", "ms-settings:focus", "focus sessions do not disturb"),
}


def settings_lookup(q: str) -> str | None:
    q = normalize(q).replace("settings", "").strip()
    q = re.sub(r"^(?:(?:open|show|go to|take me to|the|my|windows)\s+)+", "", q)
    if not q or q in ("open", "show", "the", "my", "windows", "app", "page"):
        return None
    best, sc = None, 0.0
    for k, (title, _uri, kw) in SETTINGS.items():
        cands = [k.replace("-", " "), title.lower()] + kw.split()
        s = max((1.0 if q == c else 0.9 if c.startswith(q) or q in c.split() else difflib.SequenceMatcher(None, q, c).ratio() * 0.8) for c in cands)
        if q in title.lower() or q in kw:
            s = max(s, 0.85)
        if s > sc:
            best, sc = k, s
    return best if sc >= 0.75 else None


def h_open_settings(conn, params: dict) -> dict:
    key = str(params.get("page") or "")
    if key not in SETTINGS:
        raise ValueError("unknown settings page")
    if os.name != "nt":
        raise ValueError("Windows Settings pages need Windows")
    os.startfile(SETTINGS[key][1])  # type: ignore[attr-defined]
    try:
        import atelier_pc

        atelier_pc.log("open_settings", {"page": key})
    except Exception:
        pass
    return {"opened": SETTINGS[key][0]}


try:
    from atelier_tools import confirm_handler as _ch

    _ch("pc_open_settings")(h_open_settings)
except Exception:  # pragma: no cover
    pass


# ---------------------------------------------------------------------------
# Prompt templates (#54): {{field}} placeholders, run as "/name ..."
# ---------------------------------------------------------------------------
DEFAULT_TEMPLATES: list[dict[str, Any]] = [
    {"name": "explain", "title": "Explain a concept", "prompt": "Explain {{topic}} step by step for a sophomore EE student. Start with the intuition, then the maths, then one worked example. Cite the library if it has it."},
    {"name": "eli5", "title": "Explain it simply", "prompt": "Explain {{topic}} in plain words with one everyday analogy, in under 120 words."},
    {"name": "derive", "title": "Walk through a derivation", "prompt": "Derive {{result}} from first principles. Number each step and say which law or identity it uses."},
    {"name": "compare", "title": "Compare two things", "prompt": "Compare {{a}} and {{b}}: what each is, where they differ, and when you'd use which. End with a 3-row table."},
    {"name": "flashcards", "title": "Make flashcards", "prompt": "Write {{count}} question/answer flashcards on {{topic}} from my library. One fact per card."},
    {"name": "check", "title": "Check my work", "prompt": "Check this step by step and point to the first mistake, if any, without solving the rest for me:\n\n{{work}}"},
    {"name": "summarize", "title": "Summarize a paper", "prompt": "Summarize {{paper}} in five bullets: question, method, key result, limits, why it matters for fusion."},
    {"name": "email", "title": "Draft an email", "prompt": "Draft a short, friendly email to {{to}} about {{about}}. Sound like a student, not a press release. Don't send it."},
]
_FIELD = re.compile(r"\{\{\s*([a-zA-Z_][\w-]{0,30})\s*\}\}")
_TLOCK = threading.Lock()


def template_fields(prompt: str) -> list[str]:
    return list(dict.fromkeys(_FIELD.findall(prompt or "")))


def _tpl_public(t: dict[str, Any]) -> dict[str, Any]:
    return {"name": t["name"], "title": t.get("title") or t["name"], "prompt": t["prompt"], "fields": template_fields(t["prompt"]),
            "builtin": any(d["name"] == t["name"] for d in DEFAULT_TEMPLATES)}


def load_templates() -> list[dict[str, Any]]:
    try:
        d = json.loads(Path(TEMPLATES_PATH).read_text(encoding="utf-8"))
        items = d.get("templates") if isinstance(d, dict) else d
        if isinstance(items, list):
            out = [t for t in items if isinstance(t, dict) and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,30}", str(t.get("name") or "")) and t.get("prompt")]
            return [_tpl_public(t) for t in out]
    except (OSError, ValueError):
        pass
    return [_tpl_public(t) for t in DEFAULT_TEMPLATES]


def _save_templates(ts: list[dict[str, Any]]) -> None:
    p = Path(TEMPLATES_PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"templates": [{k: t[k] for k in ("name", "title", "prompt")} for t in ts]}, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def save_template(name: str, prompt: str, title: str = "") -> dict[str, Any]:
    name = re.sub(r"[^a-z0-9_-]", "", (name or "").strip().lower().lstrip("/"))[:31]
    if not name or not re.match(r"[a-z0-9]", name):
        raise ValueError("template name: letters, digits, - or _")
    if not (prompt or "").strip() or len(prompt) > 8000:
        raise ValueError("prompt is empty or too long")
    with _TLOCK:
        ts = [t for t in load_templates() if t["name"] != name]
        t = _tpl_public({"name": name, "title": (title or name).strip()[:80], "prompt": prompt.strip()})
        _save_templates(ts + [t])
    return t


def delete_template(name: str) -> bool:
    name = (name or "").strip().lower().lstrip("/")
    with _TLOCK:
        ts = load_templates()
        keep = [t for t in ts if t["name"] != name]
        if len(keep) == len(ts):
            return False
        _save_templates(keep)
    return True


def fill_template(t: dict[str, Any], args: str) -> tuple[str, list[str]]:
    """-> (prompt with fields filled, missing fields). args: 'value' (one field), 'a | b' (in order) or 'a=x; b=y'."""
    fields = template_fields(t["prompt"])
    args = (args or "").strip()
    vals: dict[str, str] = {}
    kv = re.findall(r"(?:^|[;|])\s*([a-zA-Z_][\w-]*)\s*[=:]\s*([^;|]+)", args)
    if kv and all(k in fields for k, _ in kv):
        vals = {k: v.strip() for k, v in kv}
    elif len(fields) == 1 and args:
        vals = {fields[0]: args}
    elif args:
        parts = [p.strip() for p in re.split(r"\s*\|\s*|\s*;\s*", args) if p.strip()]
        if len(parts) == 1 and len(fields) == 2:
            parts = [p.strip() for p in re.split(r"\s+(?:and|vs\.?|versus|to)\s+", args, maxsplit=1) if p.strip()]
        vals = dict(zip(fields, parts))
    missing = [f for f in fields if not vals.get(f)]
    return _FIELD.sub(lambda m: vals.get(m.group(1), m.group(0)), t["prompt"]), missing


def run_template(conn: sqlite3.Connection, text: str) -> dict[str, Any] | None:
    m = re.match(r"^/([a-z0-9][\w-]{0,30})\b\s*(.*)$", text.strip(), re.I | re.S)
    if not m:
        return None
    name, args = m.group(1).lower(), m.group(2)
    ts = load_templates()
    if name in ("templates", "commands", "help"):
        body = "\n".join(f"- /{t['name']} " + " | ".join(f"{{{f}}}" for f in t["fields"]) + f" — {t['title']}" for t in ts)
        return _out("templates", f"{len(ts)} templates.\n\n---\n\n{body}", speak=f"You have {len(ts)} templates; they're on screen.", card=body)
    t = next((x for x in ts if x["name"] == name), None)
    if t is None:
        close = difflib.get_close_matches(name, [x["name"] for x in ts], n=1, cutoff=0.6)
        return _out("templates", f"No template /{name}." + (f" Did you mean /{close[0]}?" if close else " Say /templates to list them."))
    prompt, missing = fill_template(t, args)
    if missing:
        hint = f"/{t['name']} " + (" | ".join(missing) if len(t["fields"]) > 1 else missing[0])
        return _out("templates", f"/{t['name']} needs {', '.join(missing)}. Try: {hint}")
    res = _out("templates", prompt)
    res["rewrite"] = prompt
    return res


# ---------------------------------------------------------------------------
# Dispatcher: templates, reminder follow-ups, chains
# ---------------------------------------------------------------------------
_SPLIT = re.compile(r"\s*,?\s+(?:and then|and also|and|then|also|plus)\s+|\s*[;,]\s*(?:then\s+)?", re.I)
_HALF = re.compile(r"\band a half\b", re.I)
_MATHY = re.compile(r"[=^\\]|\b[xyzuv]'+|\bd[a-z]/d[a-z]\b")


def split_chain(text: str) -> list[str]:
    t = _HALF.sub("\x00", text)
    parts = [p.replace("\x00", "and a half").strip(" ,") for p in _SPLIT.split(t)]
    return [p for p in parts if p]


def _merge(outs: list[dict[str, Any]]) -> dict[str, Any]:
    reply = " ".join(o["reply"].split("\n\n---")[0].strip() for o in outs)
    speak = " ".join((o.get("speak") or o["reply"].split("\n\n---")[0]).strip() for o in outs)
    kw = {k: [x for o in outs for x in (o.get(k) or [])] for k in ("ui_actions", "tool_events", "pending_actions", "paper_sources", "vault_sources")}
    res = _out("chain", reply, speak=speak, **kw)
    res["parts"] = [o["skill"] for o in outs]
    return res


def dispatch(conn: sqlite3.Connection, text: str, single: Callable[[str], dict[str, Any] | None],
             known: Callable[[str], bool]) -> dict[str, Any] | None:
    """Whole-utterance handling before single routing: /templates and chained commands."""
    t = text.strip()
    if t.startswith("/"):
        return run_template(conn, t)
    parts = split_chain(t)
    if _MATHY.search(t):  # "hint on y'' + 4y = 0, y(0)=1" is one maths problem, not a chain
        parts = [t]
    try:  # df-chat: "nice, thanks" is one thought, not two commands
        import atelier_chatroute

        if atelier_chatroute.whole_only(t):
            return None
    except Exception:
        pass
    if 2 <= len(parts) <= 4 and all(known(p) for p in parts):
        outs = []
        for p in parts:
            o = single(p)
            if o is not None:
                outs.append(o)
        if outs:
            return outs[0] if len(outs) == 1 else _merge(outs)
    return None


# ---------------------------------------------------------------------------
# Command palette backend (#51)
# ---------------------------------------------------------------------------
_PLOCK = threading.Lock()
_APPS_CACHE: dict[str, Any] = {"t": 0.0, "apps": []}
HALF_LIFE = 14 * 86400
CORE_COMMANDS = [
    ("brief", "Morning brief", "brief me"), ("next", "What's next", "what's next"), ("reminders", "My reminders", "what are my reminders"),
    ("status", "System status", "status"), ("wrap", "Wrap up the day", "wrap up"), ("arxiv", "New on arXiv", "what's new on arxiv"),
    ("library", "Open the library", "open the library"), ("graph", "Open the concept map", "open the concept map"),
    ("notes", "Open my notes", "open my notes"), ("daily", "Open today's note", "open today's note"),
    ("cancel-timer", "Cancel timers", "cancel the timer"), ("weather", "Weather", "what's the weather"),
]


def _initials(title: str) -> str:
    ws = re.findall(r"[A-Za-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", title))
    return "".join(w[0] for w in ws).lower()


def fuzzy_score(q: str, title: str, keywords: str = "") -> float:
    """0..1: exact/prefix > word-prefix > acronym > substring > subsequence > keyword > edit ratio."""
    q = q.strip().lower()
    t = title.lower()
    if not q:
        return 0.3
    if t == q:
        return 1.0
    if t.startswith(q):
        return 0.95 - min(0.05, (len(t) - len(q)) / 400)
    words = re.findall(r"[a-z0-9]+", t)
    qw = q.split()
    if qw and all(any(w.startswith(x) for w in words) for x in qw):
        return 0.88
    ini = _initials(title)
    if len(q) >= 2 and " " not in q and ini.startswith(q):
        return 0.86 if len(q) == len(ini) else 0.82
    if q in t:
        return 0.78
    if keywords:
        kws = keywords.lower().split()
        if all(any(k.startswith(x) for k in kws) for x in qw):
            return 0.72
    it = iter(t)
    if " " not in q and all(c in it for c in q):
        first = t.find(q[0])
        span = len(t) - first
        return 0.45 + 0.25 * min(1.0, len(q) / max(1, span))
    r = difflib.SequenceMatcher(None, q, t[:len(q) + 3]).ratio()
    return r * 0.6 if r >= 0.6 else 0.0


def _load_picks() -> dict[str, Any]:
    try:
        d = json.loads(Path(PICKS_PATH).read_text(encoding="utf-8"))
        if isinstance(d, dict):
            return {"items": d.get("items") or {}, "queries": d.get("queries") or {}}
    except (OSError, ValueError):
        pass
    return {"items": {}, "queries": {}}


def _decayed(n: float, t: float, now: float) -> float:
    return n * 0.5 ** (max(0.0, now - t) / HALF_LIFE)


def record_pick(item_id: str, q: str = "", now: float | None = None) -> dict[str, Any]:
    """Remember that `item_id` was chosen for query `q` (stored locally in palette_picks.json)."""
    now = now or time.time()
    item_id = str(item_id)[:200]
    qk = normalize(q)[:40]
    with _PLOCK:
        d = _load_picks()
        e = d["items"].get(item_id) or {"n": 0.0, "t": now}
        d["items"][item_id] = {"n": round(_decayed(e["n"], e["t"], now) + 1, 4), "t": now}
        if qk:
            qd = d["queries"].setdefault(qk, {})
            qd[item_id] = qd.get(item_id, 0) + 1
        if len(d["items"]) > 600:
            d["items"] = dict(sorted(d["items"].items(), key=lambda kv: -_decayed(kv[1]["n"], kv[1]["t"], now))[:400])
        if len(d["queries"]) > 600:
            d["queries"] = dict(list(d["queries"].items())[-400:])
        p = Path(PICKS_PATH)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(d), encoding="utf-8")
            os.replace(tmp, p)
        except OSError:
            pass
    return d["items"][item_id]


def _app_items() -> list[dict[str, Any]]:
    if time.time() - _APPS_CACHE["t"] > 120:
        try:
            import atelier_pc

            _APPS_CACHE["apps"] = [a["name"] for a in atelier_pc.apps()]
        except Exception:
            _APPS_CACHE["apps"] = []
        _APPS_CACHE["t"] = time.time()
    seen, out = set(), []
    for n in _APPS_CACHE["apps"]:
        if n.lower() in seen or re.search(r"uninstall|readme|help|license|release notes", n, re.I):
            continue
        seen.add(n.lower())
        out.append({"id": f"app:{n.lower()}", "kind": "app", "title": n, "subtitle": "App",
                    "run": {"type": "confirm", "action": "pc_open_app", "params": {"name": n}}})
    return out


def catalog() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for it in INTENTS:
        if it.palette:
            items.append({"id": f"cmd:{it.name}", "kind": "command", "title": it.title, "subtitle": f"Say “{it.example}”",
                          "keywords": " ".join(sorted({w for s in it.samples[:12] for w in s.split()})) + " " + it.example,
                          "run": {"type": "say", "text": it.example}})
    for key, title, say in CORE_COMMANDS:
        items.append({"id": f"cmd:{key}", "kind": "command", "title": title, "subtitle": f"Say “{say}”", "keywords": say,
                      "run": {"type": "say", "text": say}})
    for k, (title, uri, kw) in SETTINGS.items():
        items.append({"id": f"setting:{k}", "kind": "setting", "title": f"{title} settings", "subtitle": uri, "keywords": kw,
                      "run": {"type": "confirm", "action": "pc_open_settings", "params": {"page": k}}})
    for t in load_templates():
        items.append({"id": f"template:{t['name']}", "kind": "template", "title": f"/{t['name']} — {t['title']}",
                      "subtitle": "Fill in: " + ", ".join(t["fields"]) if t["fields"] else "Prompt template", "keywords": t["name"],
                      "run": {"type": "template", "name": t["name"], "fields": t["fields"], "say": f"/{t['name']} "}})
    return items + _app_items()


def palette(q: str = "", limit: int = 12, now: float | None = None) -> dict[str, Any]:
    """Ranked actions for the command palette.

    GET /api/palette?q=<text>&limit=<n> returns:
        {"q": str,
         "items": [{"id": "app:spotify" | "cmd:media_pause" | "setting:bluetooth" | "template:explain" | "ask",
                    "kind": "app" | "command" | "setting" | "template" | "ask",
                    "title": str, "subtitle": str, "score": float,
                    "run": {"type": "say", "text": str}                     # send text to the chat (POST /api/jarvis/chat)
                         | {"type": "confirm", "action": str, "params": {}} # picking it is the OK: POST /api/jarvis/confirm-action
                         | {"type": "template", "name": str, "fields": [str], "say": "/name "}  # put "/name " in the box
                   }, ...]}
    The last item is always "Ask Atelier: <q>" (kind "ask", run type "say") when q is not empty.
    After the user runs an item, POST /api/palette/pick {"id": item.id, "q": q} so it ranks higher next time.
    Locking and closing apps are never "confirm" items; they go through chat so they still ask.
    """
    now = now or time.time()
    qn = normalize(q)
    picks = _load_picks()
    qboost = picks["queries"].get(qn[:40], {})
    scored = []
    for it in catalog():
        base = fuzzy_score(qn, it["title"], it.get("keywords", ""))
        if it["kind"] == "command" and qn:
            base = max(base, fuzzy_score(qn, it["subtitle"][5:-1]) * 0.95)
        if qn and base < 0.4:
            continue
        p = picks["items"].get(it["id"])
        hist = min(0.25, 0.07 * math.log2(1 + _decayed(p["n"], p["t"], now))) if p else 0.0
        bonus = min(0.3, 0.12 * qboost.get(it["id"], 0))
        kind_w = {"app": 0.02, "command": 0.01, "setting": 0.0, "template": 0.0}.get(it["kind"], 0)
        sc = round(base + hist + bonus + kind_w, 4) if qn else round(hist + bonus + (0.3 if it["kind"] == "command" else 0.1), 4)
        scored.append({k: v for k, v in it.items() if k != "keywords"} | {"score": sc})
    scored.sort(key=lambda x: (-x["score"], x["title"].lower()))
    out = scored[:max(1, min(int(limit or 12), 50))]
    if qn:
        out.append({"id": "ask", "kind": "ask", "title": f"Ask Atelier: {q.strip()}", "subtitle": "Send to Atelier", "score": 0.0,
                    "run": {"type": "say", "text": q.strip()}})
    return {"q": q, "items": out}


# ---------------------------------------------------------------------------
# HTTP glue (server.py calls these; each returns (json, status) or None if the path isn't ours)
# ---------------------------------------------------------------------------
def api_get(path: str, qs: dict[str, list[str]]) -> tuple[Any, int] | None:
    if path == "/api/palette":
        q = (qs.get("q") or [""])[0]
        try:
            lim = int((qs.get("limit") or ["12"])[0])
        except ValueError:
            lim = 12
        return palette(q, lim), 200
    if path == "/api/templates":
        return {"templates": load_templates(), "path": str(TEMPLATES_PATH)}, 200
    return None


def palette_run(conn: sqlite3.Connection, body: dict[str, Any]) -> dict[str, Any]:
    """POST /api/palette/run {"item": <palette item>, "query": q} from the palette window.
    Returns {"ok", "ask"} to send text to the chat, or {"ok", "text"} after running a picked app/setting."""
    item = body.get("item") if isinstance(body.get("item"), dict) else {}
    run = item.get("run") if isinstance(item.get("run"), dict) else {}
    q = str(body.get("query") or "")
    if item.get("id"):
        record_pick(str(item["id"]), q)
    kind = run.get("type")
    if kind == "say":
        return {"ok": True, "ask": str(run.get("text") or q)}
    if kind == "template":
        return {"ok": True, "ask": str(run.get("say") or "").strip() or q}
    if kind == "confirm":
        action, params = str(run.get("action") or ""), run.get("params") if isinstance(run.get("params"), dict) else {}
        if action in NEVER_TRUSTED:  # lock/close always go through chat so they still ask
            return {"ok": True, "ask": item.get("title") or q}
        import atelier_tools

        if action in getattr(atelier_tools, "CONFIRMED", {}):
            res = atelier_tools.execute_confirmed(conn, action, params)
        else:
            import jarvis_engine

            res = jarvis_engine.execute_confirmed_action(conn, action, params)
        txt = res.get("summary") or res.get("message") or res.get("result") if isinstance(res, dict) else res
        return {"ok": True, "text": str(txt or "Done.")}
    return {"ok": True, "ask": q} if q else {"ok": False, "error": "nothing to run"}


def api_post(conn: sqlite3.Connection, path: str, body: dict[str, Any]) -> tuple[Any, int] | None:
    if path == "/api/palette/run":
        try:
            return palette_run(conn, body), 200
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:300]}, 200
    if path == "/api/palette/pick":
        iid = str(body.get("id") or "")
        if not iid:
            return {"ok": False, "error": "id is required"}, 400
        return {"ok": True, "pick": record_pick(iid, str(body.get("q") or ""))}, 200
    if path == "/api/templates":
        op = str(body.get("op") or "save")
        try:
            if op == "delete":
                return {"ok": delete_template(str(body.get("name") or ""))}, 200
            if op == "fill":
                t = next((x for x in load_templates() if x["name"] == str(body.get("name") or "").lstrip("/")), None)
                if t is None:
                    return {"ok": False, "error": "no such template"}, 404
                vals = body.get("values") if isinstance(body.get("values"), dict) else {}
                prompt, missing = fill_template(t, "; ".join(f"{k}={v}" for k, v in vals.items()))
                return {"ok": not missing, "prompt": prompt, "missing": missing}, 200
            return {"ok": True, "template": save_template(str(body.get("name") or ""), str(body.get("prompt") or ""), str(body.get("title") or ""))}, 201
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}, 400
    if path == "/api/companion/reminder-action":
        return reminder_action(conn, body)
    return None
