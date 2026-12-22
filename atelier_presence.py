"""Companion presence on the desktop: game and battery awareness, perching ledges, welcome back, mood tags.

Pure rules live at the top (tested on any OS). Windows probes are guarded and return nothing elsewhere.
Settings and small state are kept in their own file (presence.json in the data folder) so the main settings
schema stays untouched.
"""

from __future__ import annotations

import datetime as dt
import json
import ntpath
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

try:
    import psutil  # type: ignore
except Exception:  # optional
    psutil = None

import db

PATH = db.ROOT_DIR / "presence.json"
AVATAR_DIR = db.ROOT_DIR / "avatars"
_LOCK = threading.RLock()

# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
DEFAULTS: dict[str, Any] = {
    "game_aware": True,           # notice full-screen apps and known games
    "park_in_games": True,        # move to the screen edge and stop roaming
    "pause_mic_in_games": True,   # hands-free listening off while a game runs (voice chat bleed)
    "unload_gpu_in_games": True,  # ask a local Ollama brain to free VRAM while a game runs
    "hold_nudges_in_games": True, # keep check-ins and briefs until the game ends
    "battery_aware": True,        # no roaming on battery; a nudge when low
    "battery_low": 20,
    "perch": True,                # sit on window title bars and the taskbar
    "avoid_cursor": True,
    "cross_monitors": True,
    "welcome_back": True,
    "welcome_speak": False,
    "away_minutes": 10,
    "late_start": "23:30",
    "late_end": "06:00",
    "peek": False,
    "quick_tools": True,
    "quick_hotkey": "Alt+Q",
    "mood_tags": True,
    "visemes": True,
    "avatar_pack": "",
    "claude_code": False,
    "claude_speak": True,
    "game_exes": [],
    "not_games": [],
}
_BOOLS = {k for k, v in DEFAULTS.items() if isinstance(v, bool)}
_INTS = {"battery_low": (5, 60), "away_minutes": (2, 240)}
_TIMES = ("late_start", "late_end")
_EXE_RE = re.compile(r"[\w .+()-]{1,80}\.exe", re.I)
_HOTKEY_RE = re.compile(r"(?:(?:win|ctrl|alt|shift)\+){1,4}(?:[a-z0-9]|f(?:[1-9]|1[0-2])|space)", re.I)
_PACK_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}")


def _read() -> dict[str, Any]:
    try:
        d = json.loads(PATH.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _write(d: dict[str, Any]) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2), encoding="utf-8")
    os.replace(tmp, PATH)


def load_settings() -> dict[str, Any]:
    with _LOCK:
        raw = _read().get("settings") or {}
    s = dict(DEFAULTS)
    s.update({k: v for k, v in raw.items() if k in DEFAULTS})
    return s


def clean_settings(patch: dict[str, Any], cur: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate a partial settings patch onto `cur`. Raises ValueError with a plain message."""
    if not isinstance(patch, dict):
        raise ValueError("Settings must be an object.")
    out = dict(cur or DEFAULTS)
    for k, v in patch.items():
        if k not in DEFAULTS:
            continue
        if k in _BOOLS:
            if not isinstance(v, bool):
                raise ValueError(f"{k} must be on or off.")
        elif k in _INTS:
            lo, hi = _INTS[k]
            try:
                v = max(lo, min(hi, int(v)))
            except (TypeError, ValueError) as e:
                raise ValueError(f"{k} must be a number from {lo} to {hi}.") from e
        elif k in _TIMES:
            m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", str(v or "").strip())
            if not m:
                raise ValueError("Times should be 24-hour, like 23:30.")
            v = f"{int(m.group(1)):02d}:{m.group(2)}"
        elif k in ("game_exes", "not_games"):
            items = v if isinstance(v, list) else re.split(r"[,\n]", str(v or ""))
            clean = []
            for it in items:
                it = str(it).strip().lower()
                if not it:
                    continue
                if not it.endswith(".exe"):
                    it += ".exe"
                if not _EXE_RE.fullmatch(it):
                    raise ValueError(f"'{it}' doesn't look like a program name (like overwatch.exe).")
                if it not in clean:
                    clean.append(it)
            v = clean[:60]
        elif k == "quick_hotkey":
            v = str(v or "").strip()
            if not _HOTKEY_RE.fullmatch(v):
                raise ValueError("The Quick Tools key should look like Alt+Q.")
        elif k == "avatar_pack":
            v = str(v or "").strip().lower()
            if v and not _PACK_RE.fullmatch(v):
                raise ValueError("Unknown avatar pack.")
        out[k] = v
    return out


def save_settings(patch: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        d = _read()
        s = clean_settings(patch, load_settings())
        d["settings"] = {k: s[k] for k in DEFAULTS}
        _write(d)
    return s


def _state() -> dict[str, Any]:
    with _LOCK:
        st = _read().get("state")
    return st if isinstance(st, dict) else {}


def _set_state(**kv: Any) -> dict[str, Any]:
    with _LOCK:
        d = _read()
        st = d.get("state") if isinstance(d.get("state"), dict) else {}
        st.update(kv)
        d["state"] = st
        _write(d)
        return st


# ---------------------------------------------------------------------------
# Game and full-screen rules
# ---------------------------------------------------------------------------
KNOWN_GAMES = {
    "overwatch.exe", "valorant.exe", "valorant-win64-shipping.exe", "marvel-win64-shipping.exe", "marvelrivals.exe",
    "cs2.exe", "csgo.exe", "r5apex.exe", "r5apex_dx12.exe", "fortniteclient-win64-shipping.exe", "league of legends.exe",
    "rocketleague.exe", "dota2.exe", "eldenring.exe", "gta5.exe", "gta5_enhanced.exe", "destiny2.exe", "cod.exe",
    "modernwarfare.exe", "rainbowsix.exe", "rainbowsix_vulkan.exe", "minecraft.windows.exe", "javaw.exe_minecraft",
    "palworld-win64-shipping.exe", "helldivers2.exe", "starrail.exe", "genshinimpact.exe", "zenlesszonezero.exe",
    "deadlock.exe", "thefinals.exe", "pubg.exe", "tslgame.exe", "bf2042.exe", "eft.exe", "escapefromtarkov.exe",
    "cyberpunk2077.exe", "witcher3.exe", "bg3.exe", "bg3_dx11.exe", "hades2.exe", "terraria.exe", "stardew valley.exe",
    "factorio.exe", "osu!.exe", "robloxplayerbeta.exe", "wow.exe", "ffxiv_dx11.exe", "poe2.exe", "pathofexile.exe",
}
LAUNCHERS = {
    "steam.exe", "steamwebhelper.exe", "epicgameslauncher.exe", "riotclientservices.exe", "riotclientux.exe",
    "riotclientuxrender.exe", "battle.net.exe", "eadesktop.exe", "origin.exe", "upc.exe", "galaxyclient.exe",
    "xboxpcapp.exe", "gamebar.exe", "discord.exe", "obs64.exe", "nvidia overlay.exe", "nvidia app.exe",
}
BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "opera_gx.exe", "vivaldi.exe", "arc.exe"}
MEDIA = {
    "vlc.exe", "mpc-hc64.exe", "mpc-be64.exe", "potplayermini64.exe", "wmplayer.exe", "microsoft.media.player.exe",
    "netflix.exe", "powerpnt.exe", "mpv.exe", "spotify.exe", "zoom.exe", "teams.exe", "ms-teams.exe", "acrord32.exe",
    "sumatrapdf.exe", "photos.exe", "applicationframehost.exe",
}
SHELL_CLASSES = {
    "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow",
    "XamlExplorerHostIslandWindow", "TopLevelWindowForOverflowXamlIsland", "ForegroundStaging", "MultitaskingViewFrame",
    "NotifyIconOverflowWindow", "TaskListThumbnailWnd", "#32768",
}
GAME_PATH_HINTS = ("\\steamapps\\common\\", "\\riot games\\", "\\epic games\\", "\\xboxgames\\", "\\battle.net\\",
                   "\\ubisoft game launcher\\games\\", "\\gog galaxy\\games\\", "\\ea games\\")
WS_CAPTION = 0x00C00000


def exe_name(path: str) -> str:
    return ntpath.basename(str(path or "")).strip().lower()


def is_fullscreen(rect: tuple | list | None, mon: tuple | list | None, style: int | None = None, tol: int = 2) -> bool:
    """rect/mon are (left, top, right, bottom). Covers the whole monitor and has no full caption."""
    if not rect or not mon:
        return False
    l, t, r, b = rect
    ml, mt, mr, mb = mon
    covers = l <= ml + tol and t <= mt + tol and r >= mr - tol and b >= mb - tol
    if not covers:
        return False
    return style is None or (int(style) & WS_CAPTION) != WS_CAPTION


def classify(fg: dict[str, Any] | None, settings: dict[str, Any] | None = None, own_pid: int | None = None) -> dict[str, Any]:
    """-> {kind: none|app|fullscreen|game, exe, why}. fg: exe (name or full path), cls, rect, monitor, style, pid."""
    s = settings or DEFAULTS
    if not fg:
        return {"kind": "none", "exe": "", "why": "no window"}
    path = str(fg.get("path") or fg.get("exe") or "")
    exe = exe_name(path)
    if own_pid is not None and fg.get("pid") == own_pid:
        return {"kind": "none", "exe": exe, "why": "own window"}
    if fg.get("cls") in SHELL_CLASSES or exe in ("explorer.exe", "searchhost.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe", "lockapp.exe", "logonui.exe"):
        return {"kind": "none", "exe": exe, "why": "desktop"}
    full = is_fullscreen(fg.get("rect"), fg.get("monitor"), fg.get("style"))
    not_games = {x.lower() for x in s.get("not_games") or []}
    games = KNOWN_GAMES | {x.lower() for x in s.get("game_exes") or []}
    if exe in not_games:
        return {"kind": "fullscreen" if full else "app", "exe": exe, "why": "marked not a game"}
    if exe in games:
        return {"kind": "game", "exe": exe, "why": "known game"}
    if exe in LAUNCHERS:
        return {"kind": "fullscreen" if full else "app", "exe": exe, "why": "launcher"}
    low = path.replace("/", "\\").lower()
    if any(h in low for h in GAME_PATH_HINTS) and (full or exe not in BROWSERS):
        return {"kind": "game", "exe": exe, "why": "game folder"}
    if full:
        if exe in BROWSERS or exe in MEDIA:
            return {"kind": "fullscreen", "exe": exe, "why": "full-screen video or slides"}
        return {"kind": "game", "exe": exe, "why": "full-screen app"}
    return {"kind": "app", "exe": exe, "why": ""}


class GameTracker:
    """Turns foreground samples into game sessions. A session starts once a game has been in front for
    `enter_after` seconds and lasts while its process runs (or, without a process check, until it has been
    out of sight for `leave_after` seconds). Alt-tabbing out mid-match doesn't end it."""

    def __init__(self, enter_after: float = 4.0, leave_after: float = 120.0) -> None:
        self.enter_after, self.leave_after = enter_after, leave_after
        self.active = False
        self.exe = ""
        self.pid: int | None = None
        self.since = 0.0
        self.seen = 0.0
        self._cand: tuple[str, int | None, float] | None = None

    def update(self, now: float, kind: str, exe: str = "", pid: int | None = None,
               alive: Callable[[int], bool | None] | None = None) -> str | None:
        if kind == "game":
            if self.active and (exe == self.exe):
                self.seen, self.pid = now, pid or self.pid
                return None
            if not self.active:
                if self._cand and self._cand[0] == exe:
                    if now - self._cand[2] >= self.enter_after:
                        self.active, self.exe, self.pid, self.since, self.seen = True, exe, pid, now, now
                        self._cand = None
                        return "start"
                else:
                    self._cand = (exe, pid, now)
                return None
        else:
            self._cand = None
        if self.active:
            ok = alive(self.pid) if (alive and self.pid) else None
            if ok is False or (ok is None and now - self.seen >= self.leave_after):
                self.active, self.exe, self.pid = False, "", None
                return "end"
        return None

    def as_dict(self, now: float | None = None) -> dict[str, Any]:
        now = now or time.time()
        return {"on": self.active, "exe": self.exe, "minutes": round((now - self.since) / 60, 1) if self.active else 0}


def battery_state(percent: float | None, plugged: bool | None, low: int = 20) -> str:
    if percent is None:
        return "unknown"
    if plugged:
        return "ac"
    if percent <= max(5, low // 2):
        return "critical"
    if percent <= low:
        return "low"
    return "battery"


# ---------------------------------------------------------------------------
# Away / welcome back / check-in backoff
# ---------------------------------------------------------------------------
class AwayTracker:
    """locked or idle past `away_after` seconds -> away; any input after that -> back (with how long)."""

    def __init__(self) -> None:
        self.away = False
        self.since = 0.0
        self.reason = ""

    def update(self, now: float, locked: bool | None, idle: float | None, away_after: float) -> dict[str, Any] | None:
        gone = bool(locked) or (idle is not None and idle >= away_after)
        if gone and not self.away:
            self.away, self.reason = True, "locked" if locked else "idle"
            self.since = now - (0 if locked or idle is None else idle)
            return {"event": "away", "reason": self.reason, "since": self.since}
        if self.away and not gone and not locked:
            self.away = False
            return {"event": "back", "reason": self.reason, "away_s": max(0.0, now - self.since), "since": self.since}
        if self.away and locked and self.reason == "idle":
            self.reason = "locked"
        return None


BACKOFF_DAYS = (1, 7, 30)


class CheckinBackoff:
    """Waving off a check-in pauses them for 1 day, then 7, then 30. A thank-you steps back one level."""

    def __init__(self, level: int = 0, until: float = 0.0) -> None:
        self.level, self.until = max(0, min(len(BACKOFF_DAYS), int(level))), float(until)

    def allowed(self, now: float) -> bool:
        return now >= self.until

    def wave_off(self, now: float) -> int:
        self.level = min(len(BACKOFF_DAYS), self.level + 1)
        days = BACKOFF_DAYS[self.level - 1]
        self.until = now + days * 86400
        return days

    def engage(self) -> None:
        self.level = max(0, self.level - 1)

    def reset(self) -> None:
        self.level, self.until = 0, 0.0

    def as_dict(self) -> dict[str, Any]:
        return {"level": self.level, "until": self.until}


def _hm(v: str) -> int:
    h, m = (int(x) for x in str(v).split(":"))
    return h * 60 + m


def is_late(now: dt.datetime, start: str = "23:30", end: str = "06:00") -> bool:
    cur, a, b = now.hour * 60 + now.minute, _hm(start), _hm(end)
    return (a <= cur or cur < b) if a > b else (a <= cur < b)


def _ago(secs: float) -> str:
    m = int(secs // 60)
    if m < 60:
        return f"{max(1, m)} min"
    h, m = divmod(m, 60)
    return f"{h} h" + (f" {m} min" if m and h < 3 else "")


def recap(events: list[dict[str, Any]], away_s: float, now: dt.datetime | None = None,
          claude: list[dict[str, Any]] | None = None, held: int = 0,
          late_start: str = "23:30", late_end: str = "06:00") -> str | None:
    """A short 'while you were away' line, or None when there's nothing worth saying."""
    now = now or dt.datetime.now()
    rem = [e for e in events if e.get("type") == "reminder"]
    tim = [e for e in events if e.get("type") == "timer" and not e.get("due_ts")]
    brief = any(e.get("type") == "brief" for e in events)
    parts: list[str] = []
    if rem:
        first = re.sub(r"\s+", " ", str(rem[0].get("text") or "")).strip()
        first = first[:60] + ("…" if len(first) > 60 else "")
        parts.append(f"{len(rem)} reminder{'s' if len(rem) > 1 else ''} went off" + (f" ({first})" if first and len(rem) == 1 else ""))
    if tim:
        parts.append(f"{len(tim)} timer{'s' if len(tim) > 1 else ''} finished")
    if brief:
        parts.append("your brief is waiting")
    if claude:
        done = sum(1 for c in claude if c.get("kind") == "done")
        ask = sum(1 for c in claude if c.get("kind") == "ask")
        edits = len({c.get("file") for c in claude if c.get("file")})
        bit = "Claude Code " + ("finished" if done else "was busy")
        if edits:
            bit += f" ({edits} file{'s' if edits > 1 else ''} edited)"
        if ask:
            bit += " and wants your OK"
        parts.append(bit)
    if held:
        parts.append(f"{held} note{'s' if held > 1 else ''} saved for you")
    late = is_late(now, late_start, late_end)
    if not parts:
        if away_s < 3600:
            return None
        return "Welcome back. It's late, so I'll keep quiet." if late else f"Welcome back — you were away {_ago(away_s)}. Nothing new."
    lead = "Welcome back" + (" — it's late" if late else "") + f". While you were away ({_ago(away_s)}): "
    return lead + "; ".join(parts) + "."


# ---------------------------------------------------------------------------
# Mood tags
# ---------------------------------------------------------------------------
MOODS = ("happy", "thinking", "sad", "excited", "calm")
MOOD_ALIASES = {
    "happy": "happy", "glad": "happy", "playful": "happy", "amused": "happy", "proud": "happy", "warm": "happy", "smug": "happy",
    "thinking": "thinking", "curious": "thinking", "thoughtful": "thinking", "pondering": "thinking", "focused": "thinking",
    "sad": "sad", "sorry": "sad", "concerned": "sad", "worried": "sad", "apologetic": "sad", "gentle": "sad",
    "excited": "excited", "surprised": "excited", "eager": "excited", "thrilled": "excited", "delighted": "excited",
    "calm": "calm", "neutral": "calm", "serious": "calm", "relaxed": "calm", "sleepy": "calm",
}
# Fish Audio emotion words the voice side can wrap in its own markers.
FISH_TAGS = {"happy": "happy", "thinking": "curious", "sad": "sad", "excited": "excited", "calm": "relaxed"}
_TAG_RE = re.compile(r"\[\s*(?:mood\s*:\s*)?([a-z]{3,12})\s*\]|\(\s*mood\s*:\s*([a-z]{3,12})\s*\)", re.I)


def mood_word(w: str) -> str | None:
    return MOOD_ALIASES.get(str(w or "").strip().lower())


def parse_mood(text: str) -> tuple[str | None, str]:
    """Strip mood tags like [happy] or (mood: excited); return (last mood, clean text). Other brackets
    (citations like [Paper #4, p. 2]) are left alone."""
    mood: str | None = None

    def sub(m: re.Match) -> str:
        nonlocal mood
        w = mood_word(m.group(1) or m.group(2))
        if not w:
            return m.group(0)
        mood = w
        return ""

    out = _TAG_RE.sub(sub, text or "")
    if mood is not None:
        out = re.sub(r"[ \t]{2,}", " ", out)
        out = re.sub(r"^[ \t]+", "", out, flags=re.M)
    return mood, out


class MoodFilter:
    """Streaming version: feed token deltas, get clean deltas; a tag split across tokens is held back briefly."""

    def __init__(self) -> None:
        self.buf = ""
        self.mood: str | None = None
        self.moods: list[str] = []

    def feed(self, delta: str) -> str:
        self.buf += delta or ""
        i = max(self.buf.rfind("["), self.buf.rfind("("))
        hold = ""
        tail = self.buf[i:] if i >= 0 else ""
        if tail and len(tail) <= 20 and (
                re.fullmatch(r"\[\s*(?:mood\s*:?\s*)?[a-z]{0,12}\s*", tail, re.I)
                or re.fullmatch(r"\(\s*(?:m(?:o(?:o(?:d(?:\s*:?\s*[a-z]{0,12}\s*)?)?)?)?)?", tail, re.I)):
            self.buf, hold = self.buf[:i], tail
        mood, clean = parse_mood(self.buf)
        if mood:
            self.mood = mood
            self.moods.append(mood)
        self.buf = hold
        return clean

    def flush(self) -> str:
        mood, clean = parse_mood(self.buf)
        if mood:
            self.mood = mood
            self.moods.append(mood)
        self.buf = ""
        return clean


_EXCITED = re.compile(r"!|\b(?:great news|nice|awesome|let's go|amazing|congrat|you did it|perfect)\b", re.I)
_SAD = re.compile(r"\b(?:sorry|unfortunately|couldn't|can't|failed|bad news|afraid|no luck|didn't work)\b", re.I)
_THINK = re.compile(r"\b(?:hmm|let me think|maybe|perhaps|it depends|not sure|i wonder)\b|\?\s*$", re.I)
_HAPPY = re.compile(r"\b(?:done|sure|of course|glad|happy to|here you go|nice one|good)\b", re.I)


def infer_mood(text: str) -> str:
    t = (text or "")[:400]
    if _SAD.search(t):
        return "sad"
    if len(_EXCITED.findall(t)) >= 2 or re.search(r"\b(?:congrat|amazing|let's go)\b", t, re.I):
        return "excited"
    if _THINK.search(t):
        return "thinking"
    if _HAPPY.search(t) or "!" in t:
        return "happy"
    return "calm"


def mood_instruction() -> str:
    return ("\n\nMood: begin every reply with exactly one mood tag from [happy] [thinking] [sad] [excited] [calm] "
            "that fits how you feel saying it, e.g. \"[happy] Done — it's on your list.\" The tag is hidden from the user.")


_CUR_MOOD: dict[str, Any] = {"mood": "calm", "at": 0.0}


def set_mood(mood: str | None) -> None:
    if mood in MOODS:
        _CUR_MOOD.update(mood=mood, at=time.time())


def current_mood() -> str:
    return _CUR_MOOD["mood"] if time.time() - _CUR_MOOD["at"] < 120 else "calm"


def wrap_chat(events, message: str = "", publish: Callable[..., Any] | None = None):
    """Wrap a stream of (event, payload) chat events: strip mood tags from tokens and the final reply, add
    `mood` to `done`, emit `event: mood` as soon as it's known (and publish it for the avatar)."""
    on = load_settings().get("mood_tags", True)
    mf = MoodFilter()
    told: str | None = None
    text: list[str] = []

    def tell(m: str):
        nonlocal told
        if m and m != told:
            told = m
            set_mood(m)
            if publish:
                try:
                    publish("presence", "", kind="mood", mood=m, fish=FISH_TAGS.get(m, m))
                except Exception:
                    pass
            return [("mood", {"mood": m, "fish": FISH_TAGS.get(m, m)})]
        return []

    for name, payload in events:
        if name == "token" and on:
            delta = payload.get("delta", "") if isinstance(payload, dict) else str(payload or "")
            clean = mf.feed(delta)
            yield from tell(mf.mood) if mf.mood else []
            if clean:
                text.append(clean)
                yield ("token", {**payload, "delta": clean} if isinstance(payload, dict) else {"delta": clean})
            continue
        if name == "done" and isinstance(payload, dict):
            rest = mf.flush() if on else ""
            if rest:
                text.append(rest)
                yield ("token", {"delta": rest})
            p = dict(payload)
            mood = mf.mood
            for k in ("reply", "speak", "card"):
                if isinstance(p.get(k), str):
                    m2, p[k] = parse_mood(p[k])
                    mood = mood or m2
            if not mood:
                mood = infer_mood(p.get("reply") or "".join(text))
            yield from tell(mood)
            p["mood"] = mood
            p["fish_mood"] = FISH_TAGS.get(mood, mood)
            yield ("done", p)
            continue
        yield (name, payload)


# ---------------------------------------------------------------------------
# Ledges for perching (all in Qt logical pixels)
# ---------------------------------------------------------------------------
def to_logical(x: float, y: float, monitors: list[dict[str, Any]]) -> tuple[float, float]:
    """Physical -> logical the way Qt 6 maps per-monitor DPI: the monitor's top-left stays, distances shrink."""
    for m in monitors:
        l, t, r, b = m["native"]
        if l <= x < r and t <= y < b:
            s = m.get("scale") or 1.0
            return l + (x - l) / s, t + (y - t) / s
    return float(x), float(y)


def rect_logical(rect: tuple, monitors: list[dict[str, Any]]) -> tuple[float, float, float, float]:
    l, t, r, b = rect
    cx, cy = (l + r) / 2, (t + b) / 2
    for m in monitors:
        ml, mt, mr, mb = m["native"]
        if ml <= cx < mr and mt <= cy < mb:
            s = m.get("scale") or 1.0
            return ml + (l - ml) / s, mt + (t - mt) / s, ml + (r - ml) / s, mt + (b - mt) / s
    return float(l), float(t), float(r), float(b)


def monitor_logical(m: dict[str, Any]) -> dict[str, Any]:
    l, t, r, b = m["native"]
    s = m.get("scale") or 1.0
    wl, wt, wr, wb = m.get("work_native") or m["native"]
    return {
        "rect": [l, t, round(l + (r - l) / s), round(t + (b - t) / s)],
        "work": [round(l + (wl - l) / s), round(t + (wt - t) / s), round(l + (wr - l) / s), round(t + (wb - t) / s)],
        "scale": s, "primary": bool(m.get("primary")),
    }


def _overlaps(a: tuple, b: tuple) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def ledges(windows: list[dict[str, Any]], monitors: list[dict[str, Any]], *, own_pid: int | None = None,
           min_width: int = 240, head_room: int = 360, limit: int = 6) -> list[dict[str, Any]]:
    """Places to sit, in logical px. `windows` front-to-back with logical `rect`; `monitors` logical (monitor_logical).
    A window's top edge counts when it's wide enough, has room above it on its monitor, isn't maximised or
    full-screen, and no window in front covers the seat strip. Each monitor's work-area bottom is a floor.
    head_room matches the companion window's own limit (its bottom stays 340 px below the work-area top)."""
    out: list[dict[str, Any]] = []
    for i, m in enumerate(monitors):
        wl, wt, wr, wb = m["work"]
        out.append({"kind": "floor", "x0": wl, "x1": wr, "y": wb, "mon": i, "hwnd": 0})
    front: list[tuple] = []
    n = 0
    for w in windows:
        if n >= limit:
            break
        r = tuple(w.get("rect") or ())
        if len(r) != 4 or (own_pid is not None and w.get("pid") == own_pid):
            continue
        if w.get("minimized") or w.get("cloaked") or w.get("cls") in SHELL_CLASSES:
            continue
        mi = next((i for i, m in enumerate(monitors) if m["rect"][0] <= (r[0] + r[2]) / 2 < m["rect"][2]
                   and m["rect"][1] <= (r[1] + r[3]) / 2 < m["rect"][3]), None)
        if mi is None:
            front.append(r)
            continue
        n += 1
        wl, wt, wr, wb = monitors[mi]["work"]
        maxed = r[0] <= wl + 8 and r[1] <= wt + 8 and r[2] >= wr - 8
        x0, x1 = max(r[0], wl), min(r[2], wr)
        strip = (x0, r[1] - 60, x1, r[1] + 4)
        ok = (not maxed and x1 - x0 >= min_width and r[1] - wt >= head_room and r[1] < wb - 40
              and not any(_overlaps(strip, f) for f in front))
        if ok:
            out.append({"kind": "window", "x0": round(x0), "x1": round(x1), "y": round(r[1]), "mon": mi, "hwnd": int(w.get("hwnd") or 0),
                        "title": str(w.get("title") or "")[:60]})
        front.append(r)
    return out


# ---------------------------------------------------------------------------
# Windows probes (guarded)
# ---------------------------------------------------------------------------
class _W32:
    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes as w

        self.c, self.w = ctypes, w
        u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.u, self.k = u, k
        H, P = w.HWND, ctypes.POINTER

        def p(f, res, *args):
            f.restype, f.argtypes = res, args

        p(u.GetForegroundWindow, H)
        p(u.GetWindowTextLengthW, ctypes.c_int, H)
        p(u.GetWindowTextW, ctypes.c_int, H, w.LPWSTR, ctypes.c_int)
        p(u.GetClassNameW, ctypes.c_int, H, w.LPWSTR, ctypes.c_int)
        p(u.IsWindowVisible, w.BOOL, H)
        p(u.IsIconic, w.BOOL, H)
        p(u.GetWindowLongW, w.LONG, H, ctypes.c_int)
        p(u.GetWindowThreadProcessId, w.DWORD, H, P(w.DWORD))
        p(u.GetWindowRect, w.BOOL, H, P(w.RECT))
        p(u.GetCursorPos, w.BOOL, P(w.POINT))
        p(u.GetAsyncKeyState, ctypes.c_short, ctypes.c_int)
        p(u.OpenInputDesktop, w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
        p(u.SwitchDesktop, w.BOOL, w.HANDLE)
        p(u.CloseDesktop, w.BOOL, w.HANDLE)
        p(u.MonitorFromWindow, w.HMONITOR, H, w.DWORD)
        self.ENUM = ctypes.WINFUNCTYPE(w.BOOL, H, w.LPARAM)
        p(u.EnumWindows, w.BOOL, self.ENUM, w.LPARAM)
        self.MENUM = ctypes.WINFUNCTYPE(w.BOOL, w.HMONITOR, w.HDC, P(w.RECT), w.LPARAM)
        p(u.EnumDisplayMonitors, w.BOOL, w.HDC, P(w.RECT), self.MENUM, w.LPARAM)
        p(k.OpenProcess, w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
        p(k.CloseHandle, w.BOOL, w.HANDLE)
        p(k.QueryFullProcessImageNameW, w.BOOL, w.HANDLE, w.DWORD, w.LPWSTR, P(w.DWORD))
        p(k.GetExitCodeProcess, w.BOOL, w.HANDLE, P(w.DWORD))

        class MI(ctypes.Structure):
            _fields_ = [("cbSize", w.DWORD), ("rcMonitor", w.RECT), ("rcWork", w.RECT), ("dwFlags", w.DWORD)]

        self.MI = MI
        p(u.GetMonitorInfoW, w.BOOL, w.HMONITOR, P(MI))
        try:
            self.dwm = ctypes.WinDLL("dwmapi")
            p(self.dwm.DwmGetWindowAttribute, ctypes.c_long, H, w.DWORD, w.LPVOID, w.DWORD)
        except OSError:
            self.dwm = None
        try:
            self.sh = ctypes.WinDLL("shcore")
            p(self.sh.GetDpiForMonitor, ctypes.c_long, w.HMONITOR, ctypes.c_int, P(w.UINT), P(w.UINT))
        except OSError:
            self.sh = None

    def _text(self, h: int) -> str:
        n = self.u.GetWindowTextLengthW(h)
        if n <= 0:
            return ""
        b = self.c.create_unicode_buffer(n + 1)
        self.u.GetWindowTextW(h, b, n + 1)
        return b.value

    def _cls(self, h: int) -> str:
        b = self.c.create_unicode_buffer(128)
        self.u.GetClassNameW(h, b, 128)
        return b.value

    def _cloaked(self, h: int) -> bool:
        if not self.dwm:
            return False
        v = self.w.DWORD()
        return self.dwm.DwmGetWindowAttribute(h, 14, self.c.byref(v), 4) == 0 and bool(v.value)

    def rect(self, h: int) -> tuple[int, int, int, int]:
        r = self.w.RECT()
        if not (self.dwm and self.dwm.DwmGetWindowAttribute(h, 9, self.c.byref(r), self.c.sizeof(r)) == 0):
            self.u.GetWindowRect(h, self.c.byref(r))
        return r.left, r.top, r.right, r.bottom

    def pid(self, h: int) -> int:
        v = self.w.DWORD()
        self.u.GetWindowThreadProcessId(h, self.c.byref(v))
        return int(v.value)

    def path(self, pid: int) -> str:
        h = self.k.OpenProcess(0x1000, False, pid)
        if not h:
            return ""
        try:
            b = self.c.create_unicode_buffer(1024)
            n = self.w.DWORD(1024)
            return b.value if self.k.QueryFullProcessImageNameW(h, 0, b, self.c.byref(n)) else ""
        finally:
            self.k.CloseHandle(h)

    def alive(self, pid: int) -> bool | None:
        h = self.k.OpenProcess(0x1000, False, pid)
        if not h:
            return False
        try:
            code = self.w.DWORD()
            if not self.k.GetExitCodeProcess(h, self.c.byref(code)):
                return None
            return code.value == 259
        finally:
            self.k.CloseHandle(h)

    def monitor_of(self, h: int) -> tuple[int, int, int, int]:
        mi = self.MI()
        mi.cbSize = self.c.sizeof(self.MI)
        self.u.GetMonitorInfoW(self.u.MonitorFromWindow(h or None, 2), self.c.byref(mi))
        r = mi.rcMonitor
        return r.left, r.top, r.right, r.bottom

    def monitors(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []

        def cb(hm, _hdc, _rc, _lp):
            mi = self.MI()
            mi.cbSize = self.c.sizeof(self.MI)
            if self.u.GetMonitorInfoW(hm, self.c.byref(mi)):
                scale = 1.0
                if self.sh:
                    x, y = self.w.UINT(), self.w.UINT()
                    if self.sh.GetDpiForMonitor(hm, 0, self.c.byref(x), self.c.byref(y)) == 0 and x.value:
                        scale = x.value / 96.0
                r, wk = mi.rcMonitor, mi.rcWork
                out.append({"native": (r.left, r.top, r.right, r.bottom), "work_native": (wk.left, wk.top, wk.right, wk.bottom),
                            "scale": scale, "primary": bool(mi.dwFlags & 1)})
            return True

        self.u.EnumDisplayMonitors(None, None, self.MENUM(cb), 0)
        return out

    def windows(self, limit: int = 30) -> list[dict[str, Any]]:
        hs: list[int] = []

        def cb(h, _):
            try:
                if h and self.u.IsWindowVisible(h) and not self.u.IsIconic(h) and not (self.u.GetWindowLongW(h, -20) & 0x80) \
                        and self.u.GetWindowTextLengthW(h) > 0 and not self._cloaked(h):
                    hs.append(h)
            except Exception:
                pass
            return len(hs) < limit

        self.u.EnumWindows(self.ENUM(cb), 0)
        return [{"hwnd": int(h), "rect": self.rect(h), "pid": self.pid(h), "cls": self._cls(h), "title": self._text(h)} for h in hs]

    def foreground(self) -> dict[str, Any] | None:
        h = self.u.GetForegroundWindow()
        if not h:
            return None
        pid = self.pid(h)
        return {"hwnd": int(h), "pid": pid, "path": self.path(pid), "cls": self._cls(h), "title": self._text(h),
                "rect": self.rect(h), "monitor": self.monitor_of(h), "style": int(self.u.GetWindowLongW(h, -16)) & 0xFFFFFFFF}

    def cursor(self) -> tuple[int, int] | None:
        pt = self.w.POINT()
        return (pt.x, pt.y) if self.u.GetCursorPos(self.c.byref(pt)) else None

    def locked(self) -> bool | None:
        h = self.u.OpenInputDesktop(0, False, 0x0100)
        if not h:
            return True
        try:
            return not bool(self.u.SwitchDesktop(h))
        finally:
            self.u.CloseDesktop(h)

    def key_down(self, vk: int) -> bool:
        return bool(self.u.GetAsyncKeyState(vk) & 0x8000)


_W: _W32 | None | bool = None


def w32() -> _W32 | None:
    global _W
    if _W is None:
        if os.name != "nt":
            _W = False
        else:
            try:
                _W = _W32()
            except Exception:
                _W = False
    return _W or None


def idle_seconds() -> float | None:
    try:
        import atelier_scheduler

        return atelier_scheduler._idle_seconds()
    except Exception:
        return None


def battery() -> dict[str, Any]:
    if psutil is None:
        return {"percent": None, "plugged": None}
    try:
        b = psutil.sensors_battery()
    except Exception:
        b = None
    if b is None:
        return {"percent": None, "plugged": None}
    return {"percent": round(float(b.percent)), "plugged": bool(b.power_plugged)}


def pid_alive(pid: int) -> bool | None:
    if psutil is not None:
        try:
            return bool(psutil.pid_exists(pid))
        except Exception:
            pass
    w = w32()
    return w.alive(pid) if w else None


# ---------------------------------------------------------------------------
# Local brain: free the GPU during games
# ---------------------------------------------------------------------------
def _ollama_base() -> str | None:
    try:
        import atelier_brain

        s = atelier_brain.load_settings()
    except Exception:
        return None
    if s.get("brain_provider", "local") != "local":
        return None
    u = urllib.parse.urlsplit(str(s.get("local_base_url") or "http://127.0.0.1:11434/v1"))
    if (u.hostname or "").lower() not in ("127.0.0.1", "localhost", "::1"):
        return None  # only ever poke a brain on this PC
    path = re.sub(r"/v1/?$", "", u.path or "")
    return f"{u.scheme}://{u.netloc}{path}"


def _local_json(url: str, body: dict | None = None, timeout: float = 8.0) -> Any:
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST" if data else "GET")
    with op.open(req, timeout=timeout) as r:
        return json.loads(r.read().decode() or "{}")


def unload_brain() -> list[str]:
    base = _ollama_base()
    if not base:
        return []
    try:
        names = [m.get("name") or m.get("model") for m in (_local_json(base + "/api/ps", timeout=3).get("models") or [])]
    except Exception:
        return []
    done = []
    for n in names:
        if not n:
            continue
        try:
            _local_json(base + "/api/generate", {"model": n, "keep_alive": 0}, timeout=10)
            done.append(n)
        except Exception:
            pass
    return done


def rewarm_brain(models: list[str]) -> None:
    base = _ollama_base()
    for n in (models or [])[:2]:
        try:
            _local_json(base + "/api/generate", {"model": n}, timeout=120) if base else None
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Monitor thread
# ---------------------------------------------------------------------------
def _publish(type_: str, text: str = "", **kw: Any) -> None:
    try:
        import atelier_scheduler

        atelier_scheduler.publish(type_, text, **kw)
    except Exception:
        pass


class Monitor:
    def __init__(self) -> None:
        self.game = GameTracker()
        self.away = AwayTracker()
        self.lock = threading.Lock()
        self.snap: dict[str, Any] = {}
        self.snap_at = 0.0
        self.windows_cache: list[dict[str, Any]] | None = None
        self.windows_at = 0.0
        self.fg: dict[str, Any] = {"kind": "none", "exe": ""}
        self.bat: dict[str, Any] = {"percent": None, "plugged": None, "state": "unknown"}
        self.bat_at = 0.0
        self.bat_warned = False
        self.unloaded: list[str] = []
        self._game_gen = 0
        self.thread: threading.Thread | None = None
        self.stop = threading.Event()
        self.own_pid = os.getpid()
        self.last_checkin = 0.0

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self._loop, daemon=True, name="atelier-presence")
        self.thread.start()

    # one Win32 sample, split TTL: cheap fg/cursor/locked cached 0.4s, expensive EnumWindows+DWM cached 1.8s
    def sample(self, with_windows: bool = False) -> dict[str, Any]:
        now = time.time()
        with self.lock:
            snap_fresh = bool(self.snap) and (now - self.snap_at < 0.4)
            wins_fresh = self.windows_cache is not None and (now - self.windows_at < 1.8)
            if snap_fresh and (not with_windows or wins_fresh):
                if with_windows and self.snap.get("windows") is None:
                    return {**self.snap, "windows": self.windows_cache}
                return self.snap
            cached_snap = self.snap
            cached_wins = self.windows_cache if wins_fresh else None
        w = w32()
        if snap_fresh and w and with_windows and cached_wins is None:
            snap = dict(cached_snap)
            try:
                mons = snap.get("monitors_native") or w.monitors()
                wins = w.windows()
                for x in wins:
                    x["rect"] = rect_logical(x["rect"], mons)
                snap["windows"] = wins
                with self.lock:
                    self.windows_cache, self.windows_at = wins, now
                    self.snap = snap
                return snap
            except Exception as exc:
                snap["error"] = str(exc)[:120]
                return snap
        snap = {"ok": bool(w), "fg": None, "monitors": [], "windows": None, "cursor": None, "locked": None}
        new_wins: list[dict[str, Any]] | None = None
        if w:
            try:
                mons = w.monitors()
                snap["monitors_native"] = mons
                snap["monitors"] = [monitor_logical(m) for m in mons]
                snap["fg"] = w.foreground()
                c = w.cursor()
                snap["cursor"] = [round(v) for v in to_logical(c[0], c[1], mons)] if c else None
                snap["locked"] = w.locked()
                if with_windows:
                    if cached_wins is not None:
                        snap["windows"] = cached_wins
                    else:
                        wins = w.windows()
                        for x in wins:
                            x["rect"] = rect_logical(x["rect"], mons)
                        snap["windows"] = wins
                        new_wins = wins
                elif cached_wins is not None:
                    snap["windows"] = cached_wins
            except Exception as exc:
                snap["error"] = str(exc)[:120]
        with self.lock:
            self.snap, self.snap_at = snap, now
            if new_wins is not None:
                self.windows_cache, self.windows_at = new_wins, now
        return snap

    def _loop(self) -> None:
        while not self.stop.wait(1.0):
            try:
                self.tick(time.time())
            except Exception as exc:
                print(f"[presence] {exc}")

    def tick(self, now: float) -> None:
        s = load_settings()
        snap = self.sample()
        fg = snap.get("fg")
        if not s["game_aware"]:
            self.fg = {"kind": "app", "exe": ""}
            models: list[str] = []
            was_active = False
            with self.lock:
                if self.game.active:
                    self.game.active = False
                    self.game.exe = ""
                    self.game.pid = None
                    self.game.since = 0.0
                    self.game.seen = 0.0
                    self.game._cand = None
                    self._game_gen += 1
                    models, self.unloaded = self.unloaded, []
                    was_active = True
                else:
                    self.game._cand = None
            if was_active:
                _publish("presence", "", kind="game", on=False)
                if models:
                    threading.Thread(target=rewarm_brain, args=(models,), daemon=True).start()
        else:
            cls = classify(fg, s, self.own_pid)
            self.fg = cls
            gen: int | None = None
            models = []
            with self.lock:
                ev = self.game.update(now, cls["kind"], cls["exe"], (fg or {}).get("pid"), pid_alive)
                if ev == "start":
                    self._game_gen += 1
                    gen = self._game_gen
                elif ev == "end":
                    self._game_gen += 1
                    models, self.unloaded = self.unloaded, []
            if ev == "start":
                _publish("presence", "", kind="game", on=True, exe=cls["exe"])
                if s["unload_gpu_in_games"]:
                    threading.Thread(target=self._unload, args=(gen,), daemon=True).start()
            elif ev == "end":
                _publish("presence", "", kind="game", on=False)
                if models:
                    threading.Thread(target=rewarm_brain, args=(models,), daemon=True).start()
        if now - self.bat_at > 30:
            self.bat_at = now
            b = battery()
            b["state"] = battery_state(b["percent"], b["plugged"], s["battery_low"])
            self.bat = b
            if b["state"] in ("low", "critical") and not self.bat_warned and s["battery_aware"]:
                self.bat_warned = True
                _publish("presence", f"Battery's at {b['percent']}% — worth plugging in.", kind="battery", state=b["state"])
            elif b["state"] in ("ac", "battery") and (b["percent"] or 0) > s["battery_low"] + 5:
                self.bat_warned = False
        a = self.away.update(now, snap.get("locked"), idle_seconds(), s["away_minutes"] * 60)
        if a and a["event"] == "back":
            self._welcome(now, a, s)

    def _unload(self, gen: int | None = None) -> None:
        models = unload_brain()
        if not models:
            return
        with self.lock:
            stale = (gen is not None and gen != self._game_gen) or not self.game.active
            if not stale:
                for m in models:
                    if m not in self.unloaded:
                        self.unloaded.append(m)
                return
        rewarm_brain(models)

    def _welcome(self, now: float, a: dict[str, Any], s: dict[str, Any]) -> None:
        if not s["welcome_back"] or a["away_s"] < s["away_minutes"] * 60 or self.game.active:
            return
        st = _state()
        bo = CheckinBackoff(st.get("checkin_level", 0), st.get("checkin_until", 0))
        if not bo.allowed(now):
            return
        events: list[dict[str, Any]] = []
        try:
            import atelier_scheduler

            events = [e for e in atelier_scheduler.hub.since(a["since"]) if e.get("type") != "presence"]
        except Exception:
            pass
        cc = []
        try:
            import atelier_claudecode

            cc = atelier_claudecode.since(a["since"])
        except Exception:
            pass
        line = recap(events, a["away_s"], dt.datetime.now(), cc,
                     late_start=s["late_start"], late_end=s["late_end"])
        if not line:
            return
        self.last_checkin = now
        _set_state(last_checkin=now)
        _publish("presence", line, kind="welcome", speak=bool(s["welcome_speak"]), away_s=round(a["away_s"]))

    def state(self, with_ledges: bool = False) -> dict[str, Any]:
        s = load_settings()
        snap = self.sample(with_windows=with_ledges and s["perch"])
        now = time.time()
        st = _state()
        out: dict[str, Any] = {
            "ok": snap.get("ok", False),
            "game": {**self.game.as_dict(now), "kind": self.fg.get("kind"), "fg_exe": self.fg.get("exe")},
            "fullscreen": self.fg.get("kind") in ("fullscreen", "game"),
            "battery": self.bat,
            "away": {"on": self.away.away, "reason": self.away.reason},
            "late": is_late(dt.datetime.now(), s["late_start"], s["late_end"]),
            "quiet": float(st.get("quiet_until") or 0) > now,
            "checkins": {"level": st.get("checkin_level", 0), "until": st.get("checkin_until", 0)},
            "mood": current_mood(),
            "next_reminder": next_reminder(),
            "settings": s,
            "monitors": snap.get("monitors") or [],
            "cursor": snap.get("cursor"),
        }
        fg = snap.get("fg") or {}
        if fg.get("rect") and snap.get("monitors_native"):
            try:
                r = rect_logical(fg["rect"], snap["monitors_native"])
                out["fg_center"] = [round((r[0] + r[2]) / 2), round((r[1] + r[3]) / 2)]
            except Exception:
                pass
        if with_ledges and snap.get("windows") is not None:
            out["ledges"] = ledges(snap["windows"], out["monitors"], own_pid=self.own_pid)
        return out


MON = Monitor()
_STARTED = False


def ensure_started() -> None:
    global _STARTED
    if _STARTED:
        return
    _STARTED = True
    MON.start()


# ---------------------------------------------------------------------------
# Check-ins and quiet
# ---------------------------------------------------------------------------
_WAVE_ANY = re.compile(r"\b(?:(?:stop|quit|no more|enough(?: with)?|pause|less|fewer)\s+(?:the\s+|those\s+|these\s+)?"
                       r"(?:check[- ]?ins?|checking in|welcome[- ]backs?|greetings)|don'?t (?:check (?:in|on me)|greet me))\b", re.I)
_WAVE_SHORT = re.compile(r"^\s*(?:not now|no thanks|nah|go away|leave me alone|later|not today|i'?m busy)\b", re.I)


def is_wave_off(text: str, fresh: bool = False) -> bool:
    """An explicit 'stop the check-ins' always counts; a short brush-off only right after a check-in."""
    t = (text or "").strip()
    if _WAVE_ANY.search(t):
        return True
    return fresh and len(t.split()) <= 6 and bool(_WAVE_SHORT.search(t))


def checkin(op: str, now: float | None = None) -> dict[str, Any]:
    now = now or time.time()
    st = _state()
    bo = CheckinBackoff(st.get("checkin_level", 0), st.get("checkin_until", 0))
    days = 0
    if op == "wave_off":
        days = bo.wave_off(now)
    elif op == "thanks":
        bo.engage()
    elif op == "reset":
        bo.reset()
    else:
        raise ValueError("op must be wave_off, thanks or reset")
    _set_state(checkin_level=bo.level, checkin_until=bo.until)
    msg = (f"Got it — no check-ins for {'a day' if days == 1 else f'{days} days'}." if days else
           "Check-ins are back on." if op == "reset" else "")
    return {"ok": True, "level": bo.level, "until": bo.until, "days": days, "message": msg}


def recently_checked_in(now: float | None = None, within: float = 300) -> bool:
    now = now or time.time()
    return now - float(_state().get("last_checkin") or MON.last_checkin or 0) < within


def wave_off_reply(message: str, session_id: Any = None):
    """If the user waves off a fresh check-in, answer at once without the brain. Returns an event list or None."""
    if not is_wave_off(message, fresh=recently_checked_in()):
        return None
    r = checkin("wave_off")
    line = r["message"]
    return [("meta", {"session_id": session_id, "skill": "presence", "retrieval_query": "", "paper_sources": [], "vault_sources": [],
                      "tool_events": [], "pending_actions": [], "ui_actions": []}),
            ("token", {"delta": line}),
            ("done", {"session_id": session_id, "mode": "skill:presence", "reply": line, "speak": line, "card": None, "ui_actions": [], "mood": "calm"})]


def set_quiet(on: bool, minutes: int = 60) -> dict[str, Any]:
    until = time.time() + max(1, minutes) * 60 if on else 0
    _set_state(quiet_until=until)
    _publish("presence", "", kind="quiet", on=bool(on), until=until)
    return {"ok": True, "quiet": bool(on), "until": until}


def is_quiet() -> bool:
    return float(_state().get("quiet_until") or 0) > time.time()


_NEXT: dict[str, Any] = {"at": 0.0, "val": None}


def next_reminder() -> dict[str, Any] | None:
    """The next due reminder (cached 15 s; the orb asks every second)."""
    if time.time() - _NEXT["at"] < 15:
        return _NEXT["val"]
    val = None
    try:
        import atelier_scheduler

        with db.get_connection() as conn:
            for r in atelier_scheduler.upcoming(conn, 5):
                if r["due_ts"] >= time.time():
                    val = {"text": str(r.get("text") or "")[:80], "due_ts": r["due_ts"], "when": r.get("when", "")}
                    break
    except Exception:
        val = None
    _NEXT.update(at=time.time(), val=val)
    return val


def set_peek(on: bool) -> dict[str, Any]:
    s = save_settings({"peek": bool(on)})
    _publish("presence", "", kind="peek", on=bool(on))
    return {"ok": True, "peek": s["peek"]}


# ---------------------------------------------------------------------------
# Avatar packs: <data>/avatars/<id>/avatar.json + image
# ---------------------------------------------------------------------------
POINTS = ("eyeL", "eyeR", "mouth", "neck", "face", "hip", "knee", "shoulderL", "shoulderR", "skin")
REQUIRED_POINTS = ("eyeL", "eyeR", "mouth", "neck", "hip")
IMAGE_EXT = {".png": "image/png", ".webp": "image/webp", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
MAX_IMAGE = 8 * 1024 * 1024


def _pack_dir(pid: str) -> Path:
    if not _PACK_RE.fullmatch(pid or ""):
        raise ValueError("Unknown avatar pack.")
    return AVATAR_DIR / pid


def validate_pack(meta: dict[str, Any], img_size: tuple[int, int] | None = None) -> dict[str, Any]:
    """Clean an avatar.json: name, image, width, height, points {name: [x, y]}, rig {arms, legs, hair}."""
    if not isinstance(meta, dict):
        raise ValueError("avatar.json must be an object.")
    name = re.sub(r"\s+", " ", str(meta.get("name") or "Custom")).strip()[:40] or "Custom"
    image = ntpath.basename(str(meta.get("image") or "avatar.png"))
    if Path(image).suffix.lower() not in IMAGE_EXT:
        raise ValueError("The avatar image must be PNG, WebP or JPEG.")
    try:
        W, H = (int(meta.get("width") or (img_size or (0, 0))[0]), int(meta.get("height") or (img_size or (0, 0))[1]))
    except (TypeError, ValueError) as e:
        raise ValueError("width and height must be numbers.") from e
    if not (32 <= W <= 4096 and 32 <= H <= 4096):
        raise ValueError("The image should be between 32 and 4096 pixels on each side.")
    pts: dict[str, list[float]] = {}
    raw = meta.get("points") if isinstance(meta.get("points"), dict) else {}
    for k in POINTS:
        v = raw.get(k)
        if v is None:
            continue
        if isinstance(v, dict):
            v = [v.get("x"), v.get("y")]
        if not (isinstance(v, (list, tuple)) and len(v) == 2 and all(isinstance(n, (int, float)) for n in v)):
            raise ValueError(f"Point {k} should be [x, y].")
        x, y = float(v[0]), float(v[1])
        if not (0 <= x <= W and 0 <= y <= H):
            raise ValueError(f"Point {k} is outside the image.")
        pts[k] = [round(x, 1), round(y, 1)]
    rig = meta.get("rig") if isinstance(meta.get("rig"), dict) else {}
    out = {"name": name, "image": image, "width": W, "height": H, "points": pts,
           "rig": {"arms": bool(rig.get("arms")), "legs": bool(rig.get("legs")), "hair": rig.get("hair", True) is not False},
           "calibrated": all(k in pts for k in REQUIRED_POINTS)}
    return out


def _png_size(data: bytes) -> tuple[int, int] | None:
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
        if data[12:16] == b"VP8X":
            return 1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little")
        if data[12:16] == b"VP8L" and len(data) >= 25:
            b = data[21:25]
            return 1 + (((b[1] & 0x3F) << 8) | b[0]), 1 + (((b[3] & 0xF) << 10) | (b[2] << 2) | ((b[1] & 0xC0) >> 6))
        if data[12:16] == b"VP8 " and data[23:26] == b"\x9d\x01\x2a":
            return int.from_bytes(data[26:28], "little") & 0x3FFF, int.from_bytes(data[28:30], "little") & 0x3FFF
    if data[:2] == b"\xff\xd8":
        i = 2
        while i + 1 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            mk = data[i + 1]
            if mk == 0xFF:
                i += 1
                continue
            if mk == 0x01 or 0xD0 <= mk <= 0xD9:
                i += 2
                continue
            if mk in (0xC0, 0xC1, 0xC2):
                if i + 9 > len(data):
                    return None
                return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
            if i + 4 > len(data):
                return None
            seg_len = int.from_bytes(data[i + 2:i + 4], "big")
            if seg_len < 2:
                return None
            i += 2 + seg_len
    return None


def list_packs() -> list[dict[str, Any]]:
    out = []
    if not AVATAR_DIR.is_dir():
        return out
    for d in sorted(AVATAR_DIR.iterdir()):
        if not d.is_dir() or not _PACK_RE.fullmatch(d.name):
            continue
        try:
            meta = validate_pack(json.loads((d / "avatar.json").read_text(encoding="utf-8")))
        except Exception as exc:
            out.append({"id": d.name, "name": d.name, "ok": False, "error": str(exc)[:120]})
            continue
        if not (d / meta["image"]).is_file():
            out.append({"id": d.name, "name": meta["name"], "ok": False, "error": "image missing"})
            continue
        out.append({"id": d.name, "ok": True, **meta, "url": f"/avatars/{d.name}/{meta['image']}"})
    return out


def create_pack(name: str, data: bytes, ext: str) -> dict[str, Any]:
    ext = "." + str(ext or "png").lower().lstrip(".")
    if ext not in IMAGE_EXT:
        raise ValueError("The avatar image must be PNG, WebP or JPEG.")
    if not data or len(data) > MAX_IMAGE:
        raise ValueError("The image must be under 8 MB.")
    size = _png_size(data)
    if not size:
        raise ValueError("That file doesn't look like a PNG, WebP or JPEG image.")
    base = re.sub(r"[^a-z0-9]+", "-", (name or "custom").lower()).strip("-")[:32] or "custom"
    pid, n = base, 2
    while (AVATAR_DIR / pid).exists():
        pid, n = f"{base}-{n}", n + 1
    meta = validate_pack({"name": name or "Custom", "image": "avatar" + ext, "width": size[0], "height": size[1], "points": {}})
    d = _pack_dir(pid)
    d.mkdir(parents=True, exist_ok=False)
    (d / meta["image"]).write_bytes(data)
    (d / "avatar.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return {"id": pid, **meta}


def save_pack(pid: str, patch: dict[str, Any]) -> dict[str, Any]:
    d = _pack_dir(pid)
    meta = json.loads((d / "avatar.json").read_text(encoding="utf-8"))
    for k in ("name", "points", "rig"):
        if k in patch:
            meta[k] = patch[k]
    meta = validate_pack(meta)
    (d / "avatar.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return {"id": pid, **meta}


def pack_file(pid: str, name: str) -> tuple[Path, str] | None:
    try:
        d = _pack_dir(pid)
    except ValueError:
        return None
    name = ntpath.basename(name or "")
    ext = Path(name).suffix.lower()
    ctype = "application/json; charset=utf-8" if name == "avatar.json" else IMAGE_EXT.get(ext)
    p = d / name
    if not ctype or not p.is_file():
        return None
    return p, ctype


# ---------------------------------------------------------------------------
# HTTP API (called from server.py)
# ---------------------------------------------------------------------------
def api_get(path: str, qs: dict[str, list[str]]) -> tuple[Any, int] | None:
    if path == "/api/presence/state":
        ensure_started()
        return MON.state(with_ledges=qs.get("ledges", ["0"])[0] == "1"), 200
    if path == "/api/presence/settings":
        return load_settings(), 200
    if path == "/api/presence/avatars":
        return {"packs": list_packs(), "selected": load_settings()["avatar_pack"]}, 200
    if path == "/api/presence/claude":
        import atelier_claudecode as cc

        return cc.status(), 200
    return None


def api_post(path: str, body: dict[str, Any], port: int = 8765) -> tuple[Any, int] | None:
    try:
        if path == "/api/presence/settings":
            old = load_settings()
            s = save_settings(body)
            if s["claude_code"] != old["claude_code"]:
                import atelier_claudecode as cc

                try:
                    cc.install(port) if s["claude_code"] else cc.uninstall()
                except Exception as exc:
                    save_settings({"claude_code": old["claude_code"]})
                    return {"error": f"Claude Code hooks: {exc}"}, 400
            _publish("presence", "", kind="settings")
            return s, 200
        if path == "/api/presence/checkin":
            return checkin(str(body.get("op") or "")), 200
        if path == "/api/presence/quiet":
            return set_quiet(bool(body.get("on", True)), int(body.get("minutes") or 60)), 200
        if path == "/api/presence/peek":
            return set_peek(bool(body.get("on", True))), 200
        if path == "/api/presence/avatars":
            import base64

            raw = base64.b64decode(str(body.get("image_base64") or ""), validate=False)
            return create_pack(str(body.get("name") or ""), raw, str(body.get("ext") or "png")), 201
        m = re.fullmatch(r"/api/presence/avatars/([a-z0-9][a-z0-9_-]{0,47})", path)
        if m:
            return save_pack(m.group(1), body), 200
    except ValueError as exc:
        return {"error": str(exc)}, 400
    except FileNotFoundError:
        return {"error": "Not found"}, 404
    return None
