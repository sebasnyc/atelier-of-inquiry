"""A.T.E.L.I.E.R. companion core: skills over the Atelier database, ambient context, streamed turns."""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from typing import Any, Callable, Iterator

import atelier_brain as brain
import atelier_scheduler as sched
import atelier_tools as tools
import atelier_voice as voice
import db
import jarvis_engine as je
import rag_engine

try:  # r2-cmds: offline instant-command layer (templates, chains, snooze/undo, find file, palette)
    import atelier_commands as _cmds
except Exception as _exc:  # pragma: no cover - keep the companion alive if the module breaks
    print(f"[companion] instant commands off: {_exc}")
    _cmds = None

try:
    import psutil

    psutil.cpu_percent(interval=None)
except Exception:  # pragma: no cover
    psutil = None

NAME = "A.T.E.L.I.E.R."

# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------
_WAKE_ALTS = (
    r"atelier|atelia|ateliers?|atellier|attelier|atelyer|ateliar|atelie|"
    r"at[\s-]?elier|a[\s-]?tell?[\s-]?(?:ye|yeah|ya|ier|ear|year)|hotel\s?ier"
)


def _wake_alts() -> str:
    try:
        ww = (brain.load_settings().get("wake_word") or "").strip().lower()
    except Exception:
        ww = ""
    return _WAKE_ALTS + ("|" + re.escape(ww) if ww and ww != "atelier" else "")


def strip_wake(text: str) -> tuple[str, bool]:
    t = (text or "").strip()
    alts = _wake_alts()
    lead = re.compile(rf"^\s*(?:(?:hey|hi|hello|okay|ok|yo|so|um+|uh+|oh)[\s,.!]+)*(?:{alts})\b[\s,.!?:;-]*", re.I)
    tail = re.compile(rf"[\s,]+(?:{alts})\s*([.!?]*)\s*$", re.I)
    had = False
    m = lead.match(t)
    if m:
        t, had = t[m.end():], True
    m = tail.search(t)
    if m:
        t, had = t[: m.start()] + (m.group(1) or ""), True
    t = re.sub(r"^(?:please|kindly|could you|can you|would you)\s+(?=\w)", "", t.strip(), flags=re.I)
    t = re.sub(r"[\s,]+please(?=\W*$)", "", t, flags=re.I)
    return t.strip(), had


def _clean_md(text: str) -> str:
    try:
        return voice.clean_for_speech(text)
    except Exception:
        t = re.sub(r"\[[^\]]*\]|`+|[*_#>]+", "", text or "")
        return re.sub(r"\s+", " ", t).strip()


def _sentences(text: str) -> list[str]:
    t = re.sub(r"\s+", " ", text or "").strip()
    return [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", t) if s]


def split_speech(reply: str) -> tuple[str, str | None]:
    """Return (speak, card). `---` separates spoken summary from markdown detail."""
    reply = (reply or "").strip()
    parts = re.split(r"\n\s*-{3,}\s*\n", reply, maxsplit=1)
    if len(parts) == 2 and parts[0].strip():
        return _clean_md(parts[0]), parts[1].strip() or None
    if len(reply) > 320 or "\n- " in reply or "\n1." in reply or "```" in reply:
        first = " ".join(_sentences(_clean_md(reply.split("\n\n")[0]))[:2])
        return first or _clean_md(reply)[:280], reply
    return _clean_md(reply), None


def _display(reply: str) -> str:
    reply = _r2_strip_mood(reply)  # r2-presence
    return re.sub(r"\n\s*-{3,}\s*\n", "\n\n", reply or "").strip()


# --- r2-presence: mood tags ([happy] [thinking] ...) drive the avatar; never shown or saved ---
def _r2_mood_line() -> str:
    try:
        import atelier_presence

        return atelier_presence.mood_instruction() if atelier_presence.load_settings().get("mood_tags", True) else ""
    except Exception:
        return ""


def _r2_strip_mood(text: str) -> str:
    try:
        import atelier_presence

        return atelier_presence.parse_mood(text or "")[1]
    except Exception:
        return text or ""
# --- end r2-presence ---


def _settings() -> dict[str, Any]:
    try:
        return brain.load_settings()
    except Exception:
        return {}


def _name() -> str:
    s = _settings()
    return (s.get("honorific") or s.get("user_name") or "").strip()


def _fmt_list(items: list[str]) -> str:
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


# ---------------------------------------------------------------------------
# Ambient context: weather, vitals, agenda
# ---------------------------------------------------------------------------
_WMO = {
    0: "Clear skies", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast", 45: "Fog", 48: "Rime fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain",
    71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains", 80: "Showers", 81: "Showers",
    82: "Violent showers", 85: "Snow showers", 86: "Snow showers", 95: "Thunderstorm", 96: "Thunderstorm, hail",
    99: "Thunderstorm, hail",
}
_wx_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_geo_cache: dict[str, tuple[float, float, str] | None] = {}
_wx_lock = threading.Lock()


def _get_json(url: str, timeout: float = 6) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "ATELIER/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


class WeatherUnreachable(Exception):
    pass


class UnknownCity(Exception):
    pass


def _geocode(city: str) -> tuple[float, float, str] | None:
    """(lat, lon, label), or None when the service answered but doesn't know the city. Raises WeatherUnreachable."""
    key = city.lower().strip()
    if key in _geo_cache:
        return _geo_cache[key]
    q = urllib.parse.urlencode({"name": city.split(",")[0].strip(), "count": 1, "language": "en", "format": "json"})
    res = None
    try:
        hits = (_get_json(f"https://geocoding-api.open-meteo.com/v1/search?{q}") or {}).get("results") or []
        if hits:
            h = hits[0]
            res = (float(h["latitude"]), float(h["longitude"]), h.get("name") or city)
    except Exception as exc:
        raise WeatherUnreachable(str(exc)) from exc
    _geo_cache[key] = res
    return res


def weather(city: str | None = None) -> dict[str, Any]:
    s = _settings()
    city = (city or s.get("city") or "New York").strip()
    units = "C" if str(s.get("units", "F")).upper().startswith("C") else "F"
    key = f"{city.lower()}|{units}"
    with _wx_lock:
        hit = _wx_cache.get(key)
        if hit and time.time() - hit[0] < 600:
            return hit[1]
    out: dict[str, Any] = {"ok": False, "city": city}
    try:
        geo = _geocode(city)
        if not geo:
            raise UnknownCity(f"I couldn't find a place called {city}.")
        lat, lon, label = geo
        q = urllib.parse.urlencode({
            "latitude": lat, "longitude": lon,
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "temperature_unit": "fahrenheit" if units == "F" else "celsius",
            "wind_speed_unit": "mph" if units == "F" else "kmh",
            "timezone": "auto", "forecast_days": 2,
        })
        d = _get_json(f"https://api.open-meteo.com/v1/forecast?{q}")
        cur, day = d.get("current") or {}, d.get("daily") or {}
        out = {
            "ok": True, "city": label, "unit": units, "wind_unit": "mph" if units == "F" else "km/h",
            "temp": round(cur.get("temperature_2m", 0)), "feels": round(cur.get("apparent_temperature", 0)),
            "condition": _WMO.get(int(cur.get("weather_code", 0) or 0), "Fair"),
            "wind": round(cur.get("wind_speed_10m", 0)),
            "high": round((day.get("temperature_2m_max") or [0])[0]), "low": round((day.get("temperature_2m_min") or [0])[0]),
            "rain_pct": int((day.get("precipitation_probability_max") or [0])[0] or 0),
            "tomorrow": {
                "high": round((day.get("temperature_2m_max") or [0, 0])[-1]),
                "low": round((day.get("temperature_2m_min") or [0, 0])[-1]),
                "rain_pct": int((day.get("precipitation_probability_max") or [0, 0])[-1] or 0),
            },
        }
    except UnknownCity as exc:
        out = {"ok": False, "city": city, "reason": str(exc)[:120], "unknown_city": True}
    except Exception:
        out = {"ok": False, "city": city, "reason": "The weather service is unreachable right now.", "unreachable": True}
    with _wx_lock:
        _wx_cache[key] = (time.time() if out["ok"] else time.time() - 480, out)
    return out


_NO_VITALS = {"ok": False, "cpu_pct": None, "mem_pct": None, "mem_used_gb": None, "mem_total_gb": None}


def vitals() -> dict[str, Any]:
    """CPU/RAM. When the numbers can't be read, say so (None + ok False) instead of reporting zeros."""
    if psutil is None:
        return dict(_NO_VITALS)
    try:
        vm = psutil.virtual_memory()
        if not vm.total:
            return dict(_NO_VITALS)
        return {
            "ok": True,
            "cpu_pct": round(psutil.cpu_percent(interval=None), 1),
            "mem_pct": round(vm.percent, 1),
            "mem_used_gb": round((vm.total - vm.available) / 2**30, 1),
            "mem_total_gb": round(vm.total / 2**30, 1),
        }
    except Exception:
        return dict(_NO_VITALS)


def vitals_line(v: dict[str, Any]) -> str:
    if not v.get("ok") or v.get("cpu_pct") is None:
        return "System stats are unavailable right now."
    return f"CPU at {v['cpu_pct']:.0f}%, memory {v['mem_used_gb']} of {v['mem_total_gb']} GB."


def _reminders(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    try:
        sc = sched.schedule_for(conn)
    except Exception:
        sc = {}
    out = []
    for m in je.list_memory(conn, status="active"):
        if m["category"] != "reminder":
            continue
        s = sc.get(m["id"]) or {}
        out.append({"id": m["id"], "text": m["content"], "due_at": s.get("due_at") or m.get("due_at") or "", "when": s.get("when", ""),
                    "repeat": s.get("repeat", "")})
    return out


def _rtext(r: dict[str, Any]) -> str:
    return r["text"] + (f" ({r['when']})" if r.get("when") else "")


def _facts(conn: sqlite3.Connection) -> list[str]:
    return [m["content"] for m in je.list_memory(conn, status="active") if m["category"] != "reminder"]


def _daily(conn: sqlite3.Connection) -> dict[str, Any]:
    return je.ensure_daily_note(conn)


def _section(content: str, heading: str) -> list[str]:
    m = re.search(rf"^##\s+{heading}\s*$(.*?)(?=^##\s|\Z)", content or "", flags=re.M | re.S | re.I)
    if not m:
        return []
    items = []
    for ln in m.group(1).splitlines():
        mm = re.match(r"^\s*(?:[-*]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(.+)$", ln)
        if mm:
            items.append(mm.group(1).strip())
    return items


def _set_section(content: str, heading: str, body: str) -> str:
    block = f"## {heading}\n{body.rstrip()}\n\n"
    pat = re.compile(rf"^##\s+{heading}\s*$.*?(?=^##\s|\Z)", re.M | re.S | re.I)
    if pat.search(content or ""):
        return pat.sub(lambda _m: block, content, count=1)
    return (content or "").rstrip() + "\n\n" + block


def today_plan(conn: sqlite3.Connection) -> list[str]:
    try:
        return _section(_daily(conn).get("content") or "", "Plan")
    except Exception:
        return []


def _library_counts(conn: sqlite3.Connection) -> dict[str, int]:
    def n(sql: str) -> int:
        try:
            return int(conn.execute(sql).fetchone()[0])
        except sqlite3.Error:
            return 0

    return {"papers": n("SELECT COUNT(*) FROM papers"), "chunks": n("SELECT COUNT(*) FROM paper_chunks"), "notes": n("SELECT COUNT(*) FROM vault_docs")}


def _greeting(now: dt.datetime) -> str:
    h = now.hour
    return "Good morning" if 5 <= h < 12 else "Good afternoon" if 12 <= h < 17 else "Good evening" if 17 <= h < 22 else "Still up"


def ambient() -> dict[str, Any]:
    now = dt.datetime.now().astimezone()
    s = _settings()
    with db.get_connection() as conn:
        agenda = {"reminders": _reminders(conn)[:12], "today": today_plan(conn)}
        lib = _library_counts(conn)
    try:
        bs = brain.brain_status()
    except Exception as exc:
        bs = {"provider": "offline", "model": "", "label": "OFFLINE", "online": False, "detail": str(exc)[:120]}
    try:
        vs = voice.voice_status()
    except Exception as exc:
        vs = {"ears": "OFF", "ears_ready": False, "voice": "OFF", "voice_ready": False, "wake_word": "atelier", "hands_free": False, "detail": str(exc)[:120]}
    return {
        "now_iso": now.isoformat(timespec="seconds"), "greeting": _greeting(now), "user_name": s.get("user_name", ""),
        "weather": weather(), "vitals": vitals(), "agenda": agenda, "brain": bs, "voice": vs, "library": lib, "settings": s,
    }


# ---------------------------------------------------------------------------
# Skill results
# ---------------------------------------------------------------------------
class Out(dict):
    def __init__(self, skill: str, reply: str, **kw: Any) -> None:
        super().__init__(skill=skill, reply=reply, speak=kw.get("speak"), card=kw.get("card"),
                         ui_actions=kw.get("ui_actions") or [], tool_events=kw.get("tool_events") or [],
                         pending_actions=kw.get("pending_actions") or [], paper_sources=kw.get("paper_sources") or [],
                         vault_sources=kw.get("vault_sources") or [])


def _brain_online() -> bool:
    try:
        return bool(brain.brain_status().get("online"))
    except Exception:
        return False


def _phrase(conn: sqlite3.Connection, instruction: str, facts: str, fallback: str, max_tokens: int = 350) -> str:
    """Let the brain phrase structured facts in the ATELIER voice; fall back to a template."""
    if not _brain_online():
        return fallback
    try:
        msgs = [
            {"role": "system", "content": _persona(conn)},
            {"role": "user", "content": f"{instruction}\n\nFacts (use only these, invent nothing):\n{facts}"},
        ]
        txt = (brain.complete(msgs, max_tokens=max_tokens) or "").strip()
        return txt or fallback
    except Exception:
        return fallback


def _recall(conn: sqlite3.Connection, query: str = "") -> list[str]:
    """Memories for the prompt: the few most relevant to `query` (episodic memory), else the newest facts."""
    try:
        import atelier_memory

        return atelier_memory.recall_lines(conn, query)
    except Exception:
        return _facts(conn)[:15]


def _persona(conn: sqlite3.Connection, agent_on: bool = False, query: str = "") -> str:
    s = _settings()
    now = dt.datetime.now().astimezone()
    w = weather()
    amb = f"{w['temp']}°{w['unit']} and {w['condition'].lower()} in {w['city']}" if w.get("ok") else ""
    ctx = {
        "user_name": s.get("honorific") or s.get("user_name") or "",
        "now": now,
        "memories": _recall(conn, query),
        "agenda": {"reminders": [_rtext(r) for r in _reminders(conn)[:10]], "today": today_plan(conn)},
        "library": _library_counts(conn),
        "ambient_line": amb,
        "tools": agent_on,
    }
    try:
        p = brain.persona_prompt(ctx)
        # --- r2-voice: afterthought line (#47) ---
        try:
            import atelier_voice
            p += atelier_voice.afterthought_rule(s)
        except Exception:
            pass
        # --- end r2-voice ---
        return p + _r2_mood_line()  # r2-presence: mood tag for the avatar
    except Exception:
        return (
            "You are Atelier (one word), the resident keeper of the Atelier of Inquiry. "
            "Have dry wit, playful poise, and independent judgment — never grovel, and suggest a better path whenever you spot one."
        )


# -------------------------- individual skills ------------------------------
_NUM = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty-five": 45,
    "fourty": 40, "fifty": 50, "sixty": 60, "ninety": 90, "couple": 2, "few": 3,
}
_UNIT = {"s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1, "m": 60, "min": 60, "mins": 60, "minute": 60,
         "minutes": 60, "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600}
_DUR_RE = re.compile(
    r"(half an?|\d+(?:\.\d+)?|a|an|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|"
    r"forty-five|forty|fourty|fifty|sixty|ninety|couple(?: of)?|few)\s*-?\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?|[smh])\b"
    r"(\s+and\s+a\s+half)?",
    re.I,
)


def parse_duration(text: str) -> int:
    total = 0.0
    for num, unit, half in _DUR_RE.findall(text or ""):
        n = num.lower().replace(" of", "")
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


def sk_help(conn, text, low, m):
    reply = (
        "I keep the atelier. Ask me anything about the library or your notes, or try: "
        "“brief me”, “plan today: …”, “remind me to …”, “remember that …”, “set a timer for ten minutes”, "
        "“search the library for gyrokinetics”, “open the concept map”, “open paper 12”, “wrap up”, “remind me every monday at 8 to …”, "
        "“what's new on arXiv”, “pause the music”, “volume 30”, “25 minute timer and play music”, “snooze 10”, “undo that”, "
        "“find the gauntlet STL”, “/templates”, or maths like “Debye length at 1e19 per cubic metre and 10 eV”. "
        "Say “that's all” when you'd like me to rest."
    )
    return Out("help", reply, speak="I keep the atelier. Ask about the library or your notes, plan the day, set reminders and timers, or have me open any room.")


def sk_wake(conn, text, low, m):
    n = _name()
    return Out("wake", f"I'm here{', ' + n if n else ''}. What are we pulling apart?")


def sk_sleep(conn, text, low, m):
    return Out("sleep", "Stepping back into the margins. Call my name when you want another pair of eyes.", ui_actions=[{"type": "sleep"}])


def sk_mute(conn, text, low, m):
    return Out("mute", "Muted. I'll pass notes quietly in text.", ui_actions=[{"type": "mute"}])


def sk_unmute(conn, text, low, m):
    return Out("unmute", "Voice restored.", ui_actions=[{"type": "unmute"}])


def sk_time(conn, text, low, m):
    now = dt.datetime.now()
    t = now.strftime("%I:%M %p").lstrip("0")
    d = now.strftime("%A, %B ") + str(now.day)
    if re.search(r"\b(date|day)\b", low) and "time" not in low:
        return Out("time", f"It's {d}.")
    return Out("time", f"It's {t} — {d}.")


def sk_weather(conn, text, low, m):
    city = None
    mm = re.search(r"\b(?:in|for|at)\s+([a-z][a-z .'-]{1,40}?)(?:\s+(?:today|tonight|tomorrow|now|right now|this \w+))?\W*$", low)
    if mm and mm.group(1).strip() not in ("the morning", "the afternoon", "the evening", "here", "outside"):
        city = mm.group(1).strip().title()
    w = weather(city)
    if not w.get("ok"):
        if w.get("unknown_city"):
            return Out("weather", w.get("reason") or "I couldn't find that place.", ui_actions=[{"type": "refresh_ambient"}])
        return Out("weather", "The weather service is unreachable right now.", ui_actions=[{"type": "refresh_ambient"}])
    if "tomorrow" in low and w.get("tomorrow"):
        tm = w["tomorrow"]
        reply = f"Tomorrow in {w['city']}: high {tm['high']}°, low {tm['low']}°, {tm['rain_pct']}% chance of rain."
    else:
        reply = (f"{w['temp']}° and {w['condition'].lower()} in {w['city']}, feels like {w['feels']}°. "
                 f"High {w['high']}°, low {w['low']}°, {w['rain_pct']}% chance of rain.")
        if re.search(r"umbrella|rain", low):
            reply += " Bring the umbrella." if w["rain_pct"] >= 40 else " You can leave the umbrella."
        elif re.search(r"jacket|coat|cold|warm", low):
            reply += " A coat would be wise." if w["feels"] < (55 if w["unit"] == "F" else 13) else " A light layer will do."
    return Out("weather", reply, ui_actions=[{"type": "refresh_ambient"}])


def sk_status(conn, text, low, m):
    v = vitals()
    lib = _library_counts(conn)
    try:
        bs = brain.brain_status()
    except Exception:
        bs = {"label": "OFFLINE", "online": False}
    try:
        vs = voice.voice_status()
    except Exception:
        vs = {"ears": "OFF", "voice": "OFF"}
    reply = (
        f"All quiet. {vitals_line(v)} "
        f"Brain: {bs.get('label', 'OFFLINE')}{'' if bs.get('online') else ' (not reachable)'}. "
        f"Ears: {vs.get('ears')}. Voice: {vs.get('voice')}. "
        f"The library holds {lib['papers']} works in {lib['chunks']:,} passages, with {lib['notes']} notes."
    )
    return Out("status", reply, ui_actions=[{"type": "refresh_ambient"}])


def sk_remember(conn, text, low, m):
    fact = m.group("x").strip().rstrip(".")
    if len(fact) < 3:
        return Out("remember", "What should I keep?")
    # --- r2-health: offline memory (#28): dated facts parsed without the brain, secrets refused ---
    try:
        import atelier_memory

        item = atelier_memory.remember(conn, fact)
    except ValueError as exc:
        return Out("remember", str(exc))
    except Exception:
        item = je.add_memory(conn, fact, category="fact")
    # --- end r2-health ---
    return Out("remember", f"Kept: “{item['content']}”.", tool_events=[{"tool": "save_memory", "status": "ok", "summary": f"#{item['id']}"}],
               ui_actions=[{"type": "refresh_ambient"}])


def _match_memory(conn: sqlite3.Connection, q: str, category: str | None = None) -> list[dict[str, Any]]:
    terms = set(je._content_terms(q))
    out = []
    for mrow in je.list_memory(conn, status="active"):
        if category and mrow["category"] != category:
            continue
        body = mrow["content"].lower()
        score = sum(1 for t in terms if t in body)
        if score:
            out.append((score, mrow))
    return [r for _s, r in sorted(out, key=lambda x: -x[0])]


def sk_recall(conn, text, low, m):
    topic = (m.groupdict().get("x") or "").strip(" ?.")
    if not topic or re.fullmatch(r"me|myself|us", topic):
        facts = _facts(conn)
        if not facts:
            return Out("recall", "Nothing kept yet. Say “remember that …” and I'll hold on to it.")
        body = "\n".join(f"- {f}" for f in facts[:20])
        return Out("recall", f"Here's what I'm keeping:\n\n---\n\n{body}", speak=f"I'm keeping {len(facts)} things. They're on screen.",
                   card=body)
    mem = _match_memory(conn, topic)
    vh = je._relevant(je.hybrid_search_vault(conn, topic, top_k=6), " ".join(je._content_terms(topic)), keep=3, min_overlap=1)
    if not mem and not vh:
        return Out("recall", f"Nothing in memory or your notes about {topic}.")
    lines = [f"- {r['content']}" for r in mem[:6]] + [f"- [Vault: {v['rel_path']}] {je._clip(v['text'], 200)}" for v in vh]
    first = mem[0]["content"] if mem else f"your note {vh[0]['title']}"
    return Out("recall", f"On {topic}: {first}.\n\n---\n\n" + "\n".join(lines), card="\n".join(lines),
               speak=f"On {topic}: {_clean_md(first)}." + (f" Plus {len(lines) - 1} more on screen." if len(lines) > 1 else ""),
               vault_sources=vh)


def sk_remind(conn, text, low, m):
    raw = m.group("x").strip().rstrip(".")
    if _cmds is not None:
        anc = _cmds.anchored_reminder(conn, raw)
        if anc is not None:
            return anc
    p = sched.parse_when(raw)
    item_txt = (p["text"] or raw).strip().rstrip(".")
    if len(item_txt) < 2:
        return Out("reminder_add", "Remind you of what?")
    r = sched.add_reminder(conn, item_txt, p["due"], p["repeat"])
    if _cmds is not None:
        _cmds.note_reminder(conn, r, relative=bool(re.search(r"\bin\s+(?:\d|an?\b|half|a few|a couple)", raw, re.I)))
    reply = (f"I'll remind you to {r['text']} {r['when']}." if r["when"] and not re.match(r"(?:that|about)\b", item_txt, re.I)
             else f"I'll remind you: “{r['text']}” — {r['when']}." if r["when"]
             else f"Noted — I'll keep “{r['text']}” on your list.")
    return Out("reminder_add", reply, tool_events=[{"tool": "add_reminder", "status": "ok", "summary": f"#{r['mem_id']}{' · ' + r['when'] if r['when'] else ''}"}],
               ui_actions=[{"type": "refresh_ambient"}])


def sk_reminders(conn, text, low, m):
    rs = _reminders(conn)
    if not rs:
        return Out("reminder_list", "Your list is clear.")
    body = "\n".join(f"- {_rtext(r)}" for r in rs)
    spoken = _fmt_list([_rtext(r) for r in rs[:4]])
    more = f", and {len(rs) - 4} more" if len(rs) > 4 else ""
    return Out("reminder_list", f"{len(rs)} on your list.\n\n---\n\n{body}", speak=f"{len(rs)} on your list: {spoken}{more}.", card=body)


def sk_done(conn, text, low, m):
    q = (m.group("x") or "").strip(" .")
    rs = je.list_memory(conn, status="active")
    target = None
    num = re.fullmatch(r"(?:#|number\s+|reminder\s+)?(\d+)", q)
    if num:
        target = next((r for r in rs if r["id"] == int(num.group(1))), None)
    if target is None:
        hits = _match_memory(conn, q, category="reminder")
        target = hits[0] if hits else None
    if target is None:
        return Out("reminder_done", f"I couldn't find a reminder matching “{q}”.")
    je.update_memory_status(conn, target["id"], "done")
    sched.cancel_for_memory(conn, target["id"], stop_repeat=bool(re.match(r"(?:clear|remove|delete|cancel)", low)))
    return Out("reminder_done", f"Crossed off: “{target['content']}”.", ui_actions=[{"type": "refresh_ambient"}],
               tool_events=[{"tool": "complete_reminder", "status": "ok", "summary": f"#{target['id']}"}])


def sk_timer(conn, text, low, m):
    secs = parse_duration(low)
    if secs <= 0:
        return Out("timer", "For how long?")
    lab = re.search(r"\b(?:for|called|named|labell?ed)\s+(?:the\s+|my\s+)?([a-z][a-z '-]{1,30}?)\s*$", low)
    label = lab.group(1).strip() if lab and not _DUR_RE.search(lab.group(1)) else "timer"
    h, rem = divmod(secs, 3600)
    mi, se = divmod(rem, 60)
    span = _fmt_list([f"{h} hour{'s' * (h != 1)}" if h else "", f"{mi} minute{'s' * (mi != 1)}" if mi else "", f"{se} second{'s' * (se != 1)}" if se else ""])
    t = sched.add_timer(conn, secs, label)
    if _cmds is not None:
        _cmds.note_timer(conn, t)
    return Out("timer", f"Timer set: {span}{'' if label == 'timer' else ' for ' + label}.",
               ui_actions=[{"type": "timer", "seconds": secs, "label": label, "id": t["id"], "server": True}],
               tool_events=[{"tool": "set_timer", "status": "ok", "summary": f"#{t['id']} · {secs}s"}])


def sk_cancel_timer(conn, text, low, m):
    lab = (m.group("x") or "").strip() if m is not None else ""
    if lab and not re.fullmatch(r"(?:the|my|all|every|this|that|current|running|active)", lab):
        lab = re.sub(r"^(?:the|my)\s+", "", lab)
        ts = sched.list_timers(conn)
        hit = [t for t in ts if (t["text"] or "").lower() == lab] or [t for t in ts if lab in (t["text"] or "").lower()]
        if not hit:
            names = _fmt_list([t["text"] for t in ts if t["text"] and t["text"] != "timer"])
            return Out("timer_cancel", f"No {lab} timer running." + (f" Running: {names}." if names else ""))
        for t in hit:
            sched.cancel_timer(conn, t["id"])
        return Out("timer_cancel", f"{lab.capitalize()} timer cancelled.",
                   ui_actions=[{"type": "cancel_timer", "id": t["id"], "label": t["text"]} for t in hit])
    n = sched.cancel_timer(conn)
    return Out("timer_cancel", "Timer cancelled." if n == 1 else f"{n} timers cancelled." if n else "No timers running.",
               ui_actions=[{"type": "cancel_timer"}])


_ROOMS = [
    ("graph", r"concept map|graph|knowledge (?:graph|universe|map)|grand knowledge universe|constellation|universe"),
    ("daily", r"today'?s note|daily(?: note)?|today'?s page|journal"),
    ("notes", r"notes?(?: studio)?|notebook|vault|note studio"),
    ("website", r"website|web ?site|site|public site|live site"),
    ("library", r"library|archive|research archive|database|stacks|collection|atelier"),
    ("study", r"study(?: room| hall| desk| mode| space)?|nova|quests?|flash ?cards|review cards"),  # df-chat: the Study room
]
_ROOM_LABEL = {"library": "the library", "graph": "the concept map", "notes": "your notes", "daily": "today's note", "website": "the website",
               "study": "Study"}


def sk_room(conn, text, low, m):
    target = m.group("x")
    for room, pat in _ROOMS:
        if re.fullmatch(rf"(?:the |my |our )?(?:{pat})", target.strip()):
            return Out("room", f"Opening {_ROOM_LABEL[room]}.", ui_actions=[{"type": "open_room", "room": room}])
    return None


def sk_close_room(conn, text, low, m):
    return Out("room_close", "Back to the studio.", ui_actions=[{"type": "close_room"}])


def sk_open_paper(conn, text, low, m):
    pid = int(m.group("id"))
    row = conn.execute("SELECT id, title FROM papers WHERE id = ?", (pid,)).fetchone()
    if not row:
        return Out("open_paper", f"There's no item #{pid} in the library.")
    page = re.search(r"\bpage\s+(\d+)", low)
    act = {"type": "open_paper", "paper_id": pid}
    if page:
        act["page"] = int(page.group(1))
    return Out("open_paper", f"Opening #{pid} — {row['title']}.", ui_actions=[act])


# --- df-study: vault-note retrieval: topic-only query, notes filtered by real relevance, papers ranked first ---
_GENERIC_NOTE = re.compile(r"^(?:home|index|readme|start here|inbox|dashboard|todo|to-?do|tasks|research log|reading log|log|"
                           r"journal|daily|scratch|moc|map of content|papers to read|courses)$", re.I)
_ASKED_WORKS = re.compile(r"\b(?:papers?|books?|textbooks?|sources|readings?|references|articles|literature)\b")


def _note_is_generic(n: dict[str, Any]) -> bool:
    title = (n.get("title") or "").strip()
    path = (n.get("rel_path") or "").replace("\\", "/")
    return bool(_GENERIC_NOTE.match(title) or re.search(r"(?:^|/)(?:daily|journal)/|\d{4}-\d{2}-\d{2}", path + " " + title, re.I))


def relevant_notes(notes: list[dict[str, Any]], query: str, *, works_asked: bool = False, keep: int = 4,
                   loose: bool = False, notes_asked: bool = False) -> list[dict[str, Any]]:
    """Notes that are about the query: most of its content words in the note (all of them for a 1-2 word topic).
    loose (a whole chat question, not a bare topic): 40% of the words and at least two.
    Hub notes (Home, Research Log, daily notes) only count when their title is the topic, never when the ask was for papers,
    except when the ask was for notes (then they come after the topical ones)."""
    import atelier_honest as hon

    n_terms = len(hon.terms(query))
    if not n_terms:
        return []
    need = 1.0 if n_terms <= 2 else (max(0.4, 2 / n_terms) if loose else 0.6)
    out = []
    for n in notes:
        cov = hon.coverage(query, n.get("text") or "", f"{n.get('title') or ''} {n.get('heading') or ''}")
        gen = _note_is_generic(n)
        if cov < need or (gen and not notes_asked and (works_asked or hon.coverage(query, "", n.get("title") or "") < 1.0)):
            continue  # a hub note (Home, Research Log, a daily note) only when its title is the topic
        out.append(n | {"_cov": cov, "_gen": gen})
    out.sort(key=lambda n: (n["_gen"], -n["_cov"], -float(n.get("score") or 0)))
    return out[: (2 if works_asked else keep)]


def relevant_works(hits: list[dict[str, Any]], query: str, *, books: bool = False) -> list[dict[str, Any]]:
    """Passages / abstracts that hold the topic (stem match), best first; textbook and paper passages before abstracts.
    When two or more works hold every word, works holding only some are dropped ("inertial confinement fusion" is not
    "visual-inertial sensor fusion"). books: textbooks first."""
    import math

    import atelier_honest as hon

    n_terms = len(hon.terms(query))
    need = 1.0 if n_terms <= 2 else 0.6
    keep = [h | {"_cov": hon.coverage(query, h.get("text") or "", h.get("title") or "")} for h in hits]
    keep = [h for h in keep if h["_cov"] >= need]
    if sum(h["_cov"] >= 1.0 for h in keep) >= 2:
        keep = [h for h in keep if h["_cov"] >= 1.0]
    # among partial matches, holding the rarer words counts more ("tokamak" over "learning" in "RL for tokamak control")
    qt = hon.terms(query)
    has = [{t for t in qt if hon.coverage(t, h.get("text") or "", h.get("title") or "") >= 1.0} for h in keep]
    w = {t: math.log(1 + (len(keep) + 1) / (1 + sum(t in x for x in has))) for t in qt}
    tot = sum(w.values()) or 1.0
    for h, x in zip(keep, has):
        h["_wcov"] = round(sum(w[t] for t in x) / tot, 3)
    keep.sort(key=lambda h: (-h["_wcov"], books and h.get("resource_type") != "textbook", h.get("source") == "abstract",
                             -float(h.get("relevance") or h.get("score") or 0)))
    return keep
# --- end df-study ---


def sk_search(conn, text, low, m):
    q = m.group("x").strip(" ?.")
    try:  # df-study: "my library", "papers", "newest" etc. aren't the topic
        import atelier_query

        q = atelier_query.strip_command_words(q) or q
    except Exception:
        pass
    q = re.sub(r"^(?:the|a|an)\s+(?=\S{2})", "", q, flags=re.I)  # df-study: "on the tokamak" -> "tokamak"
    if len(q) < 2:
        return Out("search", "Search for what?")
    query = " ".join(je._content_terms(q)) or q
    res = je.companion_search(conn, query, top_k=6)
    papers = je._relevant(res.get("paper_hits") or [], query, keep=12, min_overlap=1)
    papers = relevant_works(papers, query, books=bool(re.search(r"\b(?:books?|textbooks?)\b", low)))[:6]  # df-study
    notes_asked = bool(re.search(r"\b(?:notes?|vault|notebook)\b", low))  # df-study
    notes = relevant_notes(res.get("note_hits") or [], query, works_asked=bool(_ASKED_WORKS.search(low)) and not notes_asked,
                           notes_asked=notes_asked)
    if not papers and not notes:
        return Out("search", f"Nothing in the database on {q}.")
    lines = []
    seen = set()
    for p in papers:
        if p["paper_id"] in seen:
            continue
        seen.add(p["paper_id"])
        where = "abstract" if p.get("source") == "abstract" else f"p. {p['page_number']}"  # df-study
        lines.append(f"- **#{p['paper_id']} {p['title']}**, {where} — {je._clip(p['text'], 160)}")
    nlines = [f"- *{n.get('title') or n.get('rel_path', 'note')}* — {je._clip(n.get('text', ''), 140)}" for n in notes[:4]]
    lines = nlines + lines if notes_asked else lines + nlines  # df-study: asked for notes -> notes first
    top = papers[0]["title"] if papers and not (notes_asked and notes) else (notes[0].get("title") or "a note")
    body = "\n".join(lines)
    count = len(seen) + min(4, len(notes))
    hits = f"{count} match{'es' * (count != 1)}"  # df-study
    return Out("search", f"{hits} on {q}; the strongest is {top}.\n\n---\n\n{body}", card=body,
               speak=f"{hits} on {q}. The strongest is {_clean_md(top)}.",
               paper_sources=papers, vault_sources=[n for n in notes if n.get("source_type") == "vault"])


def _plan_items(raw: str) -> list[str]:
    raw = re.sub(r"\b(?:first|second|third|then|and then|finally|also)\b[:,]?", ",", raw, flags=re.I)
    parts = re.split(r"\s*(?:,|;|\n|\band\b|\d+[.)])\s*", raw)
    items = [p.strip(" .-") for p in parts if len(p.strip(" .-")) > 1][:7]
    return [i[0].upper() + i[1:] for i in items]


def _write_plan(conn: sqlite3.Connection, items: list[str]) -> dict[str, Any]:
    note = _daily(conn)
    body = "\n".join(f"- [ ] {i}" for i in items)
    return je.save_vault_note(conn, note["rel_path"], _set_section(note.get("content") or "", "Plan", body))


def sk_plan(conn, text, low, m):
    raw = (m.groupdict().get("x") or "").strip()
    items = _plan_items(raw) if raw else []
    if not items:
        rs = [r["text"] for r in _reminders(conn)]
        existing = today_plan(conn)
        if existing:
            tail = "" if re.search(r"what'?s|read|show", low) else " Say “plan today: …” to replace it."
            return Out("plan", "Today's plan: " + _fmt_list(existing) + "." + tail)
        if _brain_online() and rs:
            txt = _phrase(conn, "Propose exactly three priorities for today as a plain list, one per line, no commentary. Prefer what is due or overdue.",
                          "\n".join(f"- {x}" for x in rs + existing), "", max_tokens=160)
            items = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*(?:\[[ xX]\]\s*)?", "", ln).strip(" *") for ln in txt.splitlines()
                     if re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", ln)][:3]
        if not items:
            items = rs[:3]
        if not items:
            return Out("plan", "Nothing on the list to plan from. Tell me your three — “plan today: this, that, the other”.")
    _write_plan(conn, items)
    reply = "Today's plan is set: " + _fmt_list(items) + ". It's in today's note."
    return Out("plan", reply, ui_actions=[{"type": "refresh_ambient"}],
               tool_events=[{"tool": "write_plan", "status": "ok", "summary": f"{len(items)} items"}])


def _today_messages(conn: sqlite3.Connection) -> list[str]:
    start = dt.date.today().isoformat()
    try:
        rows = conn.execute("SELECT content FROM jarvis_messages WHERE role = 'user' AND created_at >= ? ORDER BY id", (start,)).fetchall()
    except sqlite3.Error:
        return []
    return [r["content"] for r in rows]


def sk_wrap(conn, text, low, m):
    reflection = (m.groupdict().get("x") or "").strip()
    plan = today_plan(conn)
    rs = [r["text"] for r in _reminders(conn)]
    asked = [je._clip(strip_wake(t)[0], 90) for t in _today_messages(conn)
             if not re.match(r"^\s*(wrap|end of)", t, re.I) and not je._SMALLTALK_RE.match(strip_wake(t)[0]) and len(strip_wake(t)[0]) > 5][-12:]
    facts = (f"Plan: {plan}\nOpen reminders: {rs}\nToday's questions: {asked}\nUser reflection: {reflection or '(none)'}")
    summary = _phrase(
        conn,
        "Write today's wrap-up for the daily note: 2–4 bullet points on what was covered, then a line 'Tomorrow:' with up to 3 bullets "
        "drawn from unfinished plan items and reminders. Markdown only, no preamble.",
        facts,
        "\n".join(["- Covered: " + (_fmt_list(asked[-4:]) or "a quiet day")]
                  + ([f"- Reflection: {reflection}"] if reflection else [])
                  + ["", "Tomorrow:"] + [f"- {x}" for x in (plan + rs)[:3]]),
        max_tokens=320,
    )
    if reflection and reflection not in summary:
        summary = f"- Reflection: {reflection}\n" + summary
    note = _daily(conn)
    je.save_vault_note(conn, note["rel_path"], _set_section(note.get("content") or "", "Wrap-up", summary))
    tomorrow = [x for x in (plan + rs)][:2]
    speak = "Day's closed and filed in today's note." + (f" Tomorrow starts with {_fmt_list(tomorrow)}." if tomorrow else "")
    pend = _memory_proposal(conn)
    if pend:
        speak += " I've also suggested what to remember from our conversation; nothing is kept unless you approve."
    return Out("wrap_up", f"{speak}\n\n---\n\n{summary}", speak=speak, card=summary, ui_actions=[{"type": "refresh_ambient"}],
               tool_events=[{"tool": "write_wrap_up", "status": "ok", "summary": note["rel_path"]}], pending_actions=pend)


def _memory_proposal(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    try:
        import atelier_memory

        ep = atelier_memory.propose_current(conn, source="wrap")
        return atelier_memory.pending_actions(ep) if ep else []
    except Exception:
        return []


def sk_private(conn, text, low, m):
    try:
        import atelier_memory

        sid = atelier_memory.current_session(conn)
        on = not re.search(r"\bon the record\b|you can remember", low)
        if sid:
            atelier_memory.set_private(conn, sid, on)
    except Exception:
        return Out("private", "I couldn't change that just now.")
    return Out("private", "Off the record. I won't suggest keeping anything from this conversation." if on
               else "Back on the record. I'll suggest what to keep from here on, and save nothing without your say-so.")


def _study_line(conn) -> str:
    try:
        import atelier_study

        return atelier_study.brief_line(conn)
    except Exception:
        return ""


def sk_briefing(conn, text, low, m):
    now = dt.datetime.now()
    w = weather()
    rs = [r["text"] for r in _reminders(conn)]
    plan = today_plan(conn)
    lib = _library_counts(conn)
    n = _name()
    wx = (f"{w['temp']}° and {w['condition'].lower()} in {w['city']}, high {w['high']}°, {w['rain_pct']}% chance of rain" if w.get("ok") else "weather unavailable")
    facts = (f"Time: {now:%A %B %d, %I:%M %p}\nWeather: {wx}\nPlan for today: {plan or 'none yet'}\n"
             f"Reminders ({len(rs)}): {rs[:8]}\nLibrary: {lib['papers']} works, {lib['notes']} notes")
    study = _study_line(conn)
    if study:
        facts += f"\nStudy (mention briefly, cards due first): {study}"
    fallback = (f"{_greeting(now.astimezone())}{', ' + n if n else ''}. It's {now:%I:%M}".replace(" 0", " ") + f", {wx}. "
                + (f"Today's plan: {_fmt_list(plan)}. " if plan else "No plan set yet — say “plan today” when ready. ")
                + (f"{len(rs)} reminder{'s' * (len(rs) != 1)}: {_fmt_list(rs[:3])}." if rs else "Your list is clear."))
    cxb = _connector_brief()
    if cxb["facts"]:
        facts += "\n" + cxb["facts"]
    if cxb["line"]:
        fallback += " " + cxb["line"]
    if study:
        fallback += f" Study: {study}"
    hint = " Also mention today's calendar events and the unread mail count and senders, briefly." if cxb["facts"] else ""
    reply = _phrase(conn, "Give a spoken morning briefing in 3–4 sentences: greeting, weather, plan, reminders. End with one helpful next step." + hint,
                    facts, fallback, max_tokens=320 if hint else 260)
    body = "\n".join([f"- **Weather** — {wx}", f"- **Plan** — {', '.join(plan) or 'not set'}"] + cxb["card"] + [f"- [ ] {r}" for r in rs[:10]])
    if study:
        body += f"\n- **Study** — {study}"
    return Out("briefing", reply, speak=_clean_md(reply), card=body, ui_actions=[{"type": "refresh_ambient"}])


def _connector_brief() -> dict[str, Any]:
    try:
        import atelier_connectors as cx

        s = _settings()
        return cx.brief_facts(cal=bool(s.get("calendar_in_brief", True)), mail=bool(s.get("mail_in_brief", True)))
    except Exception:
        return {"facts": "", "line": "", "card": []}


def sk_next_up(conn, text, low, m):
    nx = sched.next_up(conn)
    parts = []
    if nx["event"]:
        parts.append(f"Next on your calendar: {nx['event']['line']}.")
    if nx["reminder"]:
        parts.append(f"Next reminder: {nx['reminder']['text']}" + (f" ({nx['reminder']['when']})" if nx["reminder"]["when"] else "") + ".")
    if nx["error"]:
        parts.append(f"I couldn't read the calendar ({nx['error']}).")
    if not parts:
        parts.append("Nothing scheduled next." if nx["calendar"] else "Nothing scheduled next. Connect a calendar in Settings → Calendar & mail to see events.")
    reply = " ".join(parts)
    return Out("next_up", reply, speak=_clean_md(reply))


def sk_calendar(conn, text, low, m):
    import atelier_connectors as cx

    if not cx.calendar_configured():
        return Out("calendar", "No calendar connected yet — paste your private iCal link in Settings → Calendar & mail.")
    now = dt.datetime.now().astimezone()
    try:
        if "week" in low:
            evs, what = cx.upcoming(7, 25, now), "this week"
        elif "tomorrow" in low:
            d = now.date() + dt.timedelta(days=1)
            evs, what = cx.events_between(cx._local_midnight(d), cx._local_midnight(d + dt.timedelta(days=1))), "tomorrow"
        else:
            evs, what = [e for e in cx.today(now) if e["all_day"] or e["end"] > now], "today"
    except cx.ConnectorError as e:
        return Out("calendar", f"I couldn't read your calendar: {e}.")
    if not evs:
        return Out("calendar", f"Nothing on your calendar {what}.")
    body = "\n".join(f"- {cx.fmt_event(e, now)}" for e in evs)
    spoken = f"{len(evs)} on your calendar {what}: " + _fmt_list([cx.fmt_event(e, now) for e in evs[:3]]) + ("." if len(evs) <= 3 else f", and {len(evs) - 3} more.")
    return Out("calendar", f"{len(evs)} event{'s' * (len(evs) != 1)} {what}.\n\n---\n\n{body}", speak=spoken, card=body)


def sk_mail(conn, text, low, m):
    import atelier_connectors as cx

    if not cx.mail_configured():
        return Out("mail", "No mailbox connected yet — add your IMAP address and an app password in Settings → Calendar & mail.")
    try:
        u = cx.unread(10) or {"count": 0, "messages": [], "senders": []}
    except cx.ConnectorError as e:
        return Out("mail", f"I couldn't check your mail: {e}.")
    line = cx.mail_line(u)
    body = "\n".join(f"- **{x['from']}** — {x['subject']}" for x in u["messages"])
    return Out("mail", line + (f"\n\n---\n\n{body}" if body else ""), speak=line, card=body or None)


def sk_theme(conn, text, low, m):
    if re.search(r"solar|sun|reactor|cyan|amber", low):
        return Out("theme", "Solarcore.", ui_actions=[{"type": "set_theme", "value": "solarcore"}])
    if re.search(r"light|ivory|day", low):
        return Out("theme", "Daylight Ivory.", ui_actions=[{"type": "set_theme", "value": "ivory"}])
    return Out("theme", "Deep Plum.", ui_actions=[{"type": "set_theme", "value": "dark"}])


def sk_checkin(conn, text, low, m):
    kind = ""
    if "water" in low or "hydrat" in low:
        kind = "water"
    elif "eye" in low:
        kind = "eyes"
    elif "posture" in low or "shoulder" in low:
        kind = "posture"
    elif "stretch" in low:
        kind = "stretch"
    ev = sched.trigger_checkin(kind=kind, idx=int(time.time()) % 4, emit=False)
    msg = ev["text"]
    return Out("checkin", msg, speak=msg)


def sk_arxiv(conn, text, low, m):
    aid = m.group("id")
    pa = tools.arxiv_pending(aid)
    dom = pa["params"].get("domain")  # missing when arXiv can't be reached (offline): the shelf is picked at fetch time
    return Out("arxiv", f"Staged arXiv:{aid}{' for ' + dom if dom else ''} — confirm below and I'll fetch it.", pending_actions=[pa])


def sk_arxiv_news(conn, text, low, m):
    hs = sched.hits(conn, "new", 8)
    if not hs:
        last = db.get_meta(conn, "companion.arxiv_date") or "not yet today"
        return Out("arxiv_news", f"Nothing new on your arXiv watch (last checked {last}).")
    body = "\n".join(f"- **{h['title']}** · arXiv:{h['arxiv_id']} · {h['category']} · {h['published']}" for h in hs)
    pas = [tools.arxiv_pending(h["arxiv_id"], {"category": h["category"], "title": h["title"], "summary": h["summary"]}) for h in hs[:3]]
    sched.mark_hits(conn, [h["arxiv_id"] for h in hs])
    return Out("arxiv_news", f"{len(hs)} new on your arXiv watch; the first is {hs[0]['title']}.\n\n---\n\n{body}", card=body,
               speak=f"{len(hs)} new on your arXiv watch. The first is {_clean_md(hs[0]['title'])}.", pending_actions=pas)


def sk_index_folder(conn, text, low, m):
    folder = m.group("x").strip(" \"'")
    pa = {"action": "index_vault_folder", "label": f"Scan & index notes folder: {folder}", "params": {"folder": folder}}
    return Out("index_folder", f"Ready to index {folder} — confirm below.", pending_actions=[pa])


def sk_rebuild(conn, text, low, m):
    pa = {"action": "rebuild_static_public", "label": "Rebuild site/ public export (private memory & notes stripped)", "params": {}}
    return Out("rebuild_site", "Ready to rebuild the public site — confirm below.", pending_actions=[pa])


# --------------------------- routing table ---------------------------------
_E = r"\W*$"
_NOW = r"(?:\s+(?:right\s+)?(?:now|today|tonight|this\s+(?:morning|afternoon|evening)|outside|out\s+there|tomorrow))?"
_SKILL_DEFS: list[tuple[str, re.Pattern[str], Callable[..., Any]]] = [
    ("help", re.compile(r"^(?:help|what can you do|what are your (?:skills|abilities|commands)|how do i use you|what do you do)" + _E), sk_help),
    ("sleep", re.compile(r"^(?:that'?s (?:all|it|everything)(?: for now)?|that will be all|that'?ll be all|rest|go to sleep|sleep|stop listening|stand ?by|good ?night|never ?mind|nevermind|dismissed|thanks,? that'?s all)" + _E), sk_sleep),
    ("mute", re.compile(r"^(?:mute(?: yourself)?|be quiet|stop talking|quiet|silence|shh+|text only|don'?t speak|no voice)" + _E), sk_mute),
    ("unmute", re.compile(r"^(?:unmute(?: yourself)?|voice on|speak again|you can (?:speak|talk) (?:again|now)|use your voice|talk to me)" + _E), sk_unmute),
    ("time", re.compile(r"^(?:what(?:'?s| is) the (?:time|date)|what time is it|the time|time|what(?:'?s| is) today'?s date|what(?:'?s| is) the date today|what day is (?:it|today)|what(?:'?s| is) today|(?:tell me )?the date)(?:\s+(?:right\s+)?now)?" + _E), sk_time),
    ("weather", re.compile(
        r"^(?:(?:what(?:'?s| is)|how(?:'?s| is)) (?:the )?(?:weather|forecast|temperature)(?: like)?" + _NOW + r"(?:\s+(?:in|for)\s+[a-z][a-z .'-]{1,40}?)?" + _NOW
        + r"|(?:the )?(?:weather|forecast)(?:\s+(?:in|for)\s+[a-z][a-z .'-]{1,40}?)?" + _NOW
        + r"|(?:is it|will it|is it going to|it is going to) (?:rain|snow|be (?:cold|hot|warm|chilly|nice))" + _NOW
        + r"|(?:how )?(?:cold|hot|warm) is it" + _NOW
        + r"|do i need (?:an? )?(?:umbrella|jacket|coat)" + _NOW + r")" + _E), sk_weather),
    ("status", re.compile(r"^(?:system status|status(?: report| update| check)?|how are (?:we|you|things)(?: doing| looking)?|how'?s (?:the )?(?:system|machine|computer|pc)(?: doing| holding up)?|diagnostics|run (?:a )?diagnostics?|vitals)" + _E), sk_status),
    ("briefing", re.compile(r"^(?:good morning|morning|brief me|briefing|(?:give me |run )?(?:the |my |a |today'?s )?(?:morning |daily |evening )?(?:briefing|brief|report|rundown|run-?down)|what'?s (?:on )?(?:my |the )?(?:agenda|schedule)(?: (?:for )?today)?|what'?s (?:up|happening) today|catch me up|what did i miss)" + _E), sk_briefing),
    ("next_up", re.compile(r"^(?:what'?s next|what(?:'?s| is) (?:my |the )?next (?:event|meeting|class|appointment|thing)(?: on my calendar)?|what'?s coming up(?: next)?|when(?:'?s| is) my next (?:event|meeting|class|appointment))" + _E), sk_next_up),
    ("calendar", re.compile(r"^(?:what(?:'?s| is) on my calendar(?: (?:for )?(?:today|tomorrow|this week))?|(?:show|read|check|open)(?: me)? my calendar(?: (?:for )?(?:today|tomorrow|this week))?|my calendar(?: (?:for )?(?:today|tomorrow|this week))?|(?:do i have )?any (?:meetings|events|classes) (?:today|tomorrow|this week))" + _E), sk_calendar),
    ("mail", re.compile(r"^(?:(?:do i have |any )?(?:new |unread )?(?:e-?mails?|mail)(?: today)?|check (?:my )?(?:e-?mail|mail|inbox)|(?:how many )?unread (?:e-?mails?|mail|messages)|what'?s in my inbox|(?:any|do i have) (?:new |unread )?(?:e-?mails?|mail))" + _E), sk_mail),
    ("reminder_list", re.compile(r"^(?:(?:what are|show(?: me)?|list|read(?: me)?|tell me)(?: my| the)? reminders|my reminders|reminders|what(?:'?s| is) on my (?:list|plate|to-?do(?: list)?)|do i have (?:any )?reminders|what do i (?:need|have) to do(?: today)?)" + _E), sk_reminders),
    ("reminder_done", re.compile(r"^(?:mark|tick|check)(?: off)? (?:the )?(?:reminder )?(?:to |about )?(?P<x>.+?)(?: as)?(?: done| complete| completed| finished| off)?" + _E + r"|^(?:(?:clear|remove|delete|complete|finish|cross off|cross out)(?: the)? reminder(?: to| about)? (?P<x2>.+?))" + _E), sk_done),
    ("reminder_add", re.compile(r"^(?:remind me (?:to |that |about (?=.*\b(?:at|on|by|tomorrow|tonight|later|today|this|next|every|in \d|after|before)\b)|(?=(?:tomorrow|tonight|later|today|every|each|next|this|at noon|at midnight|on \w+day|in (?:an?|half|one|two|three|four|five|six|ten|fifteen|twenty|thirty|forty|forty-five|ninety|a few|a couple))\b|at \d|in \d|(?:after|before|when) |(?:on |by )?(?:the \d{1,2}(?:st|nd|rd|th)|\d{1,2}/\d{1,2}|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d)))|add (?:a )?reminder[:\s]+(?:to |that )?|set (?:a )?reminder (?:to |for |that )|don'?t let me forget (?:to |that |about )?|note to self[:,]?\s+)(?P<x>.+?)" + _E), sk_remind),
    ("remember", re.compile(r"^(?:remember|note|keep in mind|don'?t forget|save (?:this|that)(?: to memory)?|memorize|commit to memory)(?: that)?[:,]?\s+(?P<x>(?!(?:when|what|how|why|where|who|if)\b).{3,})" + _E), sk_remember),
    ("recall", re.compile(r"^(?:what do you (?:remember|recall)(?: about (?P<x>.+?))?|do you remember (?P<x3>.+?)|what do you know about (?P<x2>me|myself|us)|what have i told you(?: about (?P<x4>.+?))?|what did i (?:say|tell you) about (?P<x5>.+?)|what are you keeping|show(?: me)? (?:my )?memor(?:y|ies))" + _E), sk_recall),
    ("private", re.compile(r"^(?:(?:let'?s )?(?:go|keep (?:this|it)|this is|this'?s|stay) (?:off|on) the record|off the record|on the record|don'?t remember (?:this|any of this)(?: conversation)?|you can remember (?:this|again))" + _E), sk_private),
    ("timer_cancel", re.compile(r"^(?:cancel|stop|clear|kill|end|delete|remove)(?: the| my| all(?: the| my)?)?(?: (?P<x>(?!timers?\b)[a-z][a-z' -]{0,30}?))? timers?" + _E), sk_cancel_timer),
    ("timer", re.compile(r"^(?:(?:set|start|make|put)(?: me)?(?: a| an| the)?(?: .{0,30}?)? timer\b.*|timer (?:for )?.+|.{0,30}\btimer for\b.+|(?:set|start)(?: a| an)? (?:\d+|half an?|an?|one|two|three|five|ten|fifteen|twenty|thirty|forty-five|sixty)[- ](?:second|sec|minute|min|hour|hr)s?(?: timer)?.*)$"), sk_timer),
    ("room_close", re.compile(r"^(?:close|hide|dismiss|exit|leave)(?: the| this)? (?:room|browser|panel|window|library|archive|graph|concept map|notes|website|site|that|it)|^(?:back|go back)(?: to (?:the )?(?:orb|studio|companion))?" + _E), sk_close_room),
    ("open_paper", re.compile(r"^(?:open|show(?: me)?|pull up|bring up|read)(?: up)? (?:paper|book|textbook|item|work|number)?\s*#?\s*(?P<id>\d{1,5})\b(?:,? (?:at |to )?page \d+)?" + _E), sk_open_paper),
    ("room", re.compile(r"^(?:open|show(?: me)?|bring up|pull up|take me to|go to|launch|switch to|let'?s see)(?: up)? (?P<x>(?:the |my |our )?[a-z' ]{3,40}?)(?: room| tab| page| view)?(?: for me)?" + _E), sk_room),
    ("search", re.compile(
        r"^(?:(?:search|look through|look in|check|scan|comb)(?: through)? (?:the |my )?(?:library|database|archive|atelier|notes|stacks|collection)(?: for| on| about)? (?P<x>.+?)"
        + r"|(?:search|look up|look for|find|pull up|dig up)(?: me)?(?: some| any| the)? (?:papers|books|textbooks|sources|material|readings|references|anything|everything|work|notes)(?: (?:on|about|regarding|for|covering|in))? (?P<x2>.+?)"
        + r"|(?:search|look up|look for|find)(?: for)? (?P<x3>.+?) (?:in|across|from) (?:the |my )?(?:library|database|archive|atelier|notes|stacks)"
        + r"|what do (?:we|i) have (?:on|about) (?P<x4>.+?)|(?:is there )?anything in (?:the |my )?(?:library|database|archive|notes) (?:on|about) (?P<x5>.+?))" + _E), sk_search),
    ("plan", re.compile(r"^(?:let'?s )?(?:plan (?:out )?(?:today|my day|the day|tomorrow)|(?:my |today'?s )?(?:plan|priorities|top (?:three|3))(?: (?:for )?today)?(?: is| are)?(?=[:,-])|what(?:'?s| is) (?:my |the |today'?s )?plan(?: for today)?|read(?: me)? (?:my |today'?s )?plan)(?:\s*[:,-]\s*(?P<x>.+?))?" + _E), sk_plan),
    ("wrap_up", re.compile(r"^(?:let'?s )?(?:wrap (?:it |things |the day )?up|wrap-?up|end of (?:the )?day|close (?:out )?(?:the|my) day|(?:that'?s|it'?s) a wrap|i'?m done for (?:the day|today|tonight)|evening (?:review|wrap)|day'?s done)(?:\s*[:,-]\s*(?P<x>.+?))?" + _E), sk_wrap),
    ("theme", re.compile(r"^(?:switch|change|set|go|turn|use)(?: (?:to|on|the theme to))? (?:the )?(?:light|dark|ivory|plum|solarcore|solar|daylight ivory|deep plum)(?: mode| theme)?(?: on)?|(?:light|dark) (?:mode|theme)(?: (?:on|please))?|(?:daylight ivory|deep plum|solarcore)" + _E), sk_theme),
    ("checkin", re.compile(r"^(?:check on me|wellness check(?:-?in)?|hydration check|water break(?: check)?|give me a (?:wellness )?check-?in)" + _E), sk_checkin),
    ("arxiv_news", re.compile(r"^(?:what(?:'?s| is| has been) new (?:on|from) arxiv|(?:any )?new (?:arxiv )?papers(?: on arxiv| today)?|arxiv (?:updates|news|digest)|check arxiv)" + _E), sk_arxiv_news),
    ("arxiv", re.compile(r"^(?:add|ingest|fetch|import|grab|get)(?: the)?(?: arxiv)?(?: paper)?:?\s*(?:arxiv:?\s*)?(?P<id>[a-z-]+/\d{7}|\d{4}\.\d{4,5})(?:v\d+)?(?: (?:to|into) (?:the |my |our )?(?:library|collection|atelier))?" + _E), sk_arxiv),
    ("index_folder", re.compile(r"^(?:index|scan|ingest)\s+(?:the\s+|my\s+)?(?:folder|vault|notes|markdowns?)\s+(?:at\s+|in\s+)?(?P<x>[\"']?(?:[A-Za-z]:\\|/).+)$"), sk_index_folder),
    ("rebuild_site", re.compile(r"^(?:rebuild|regenerate|re-?export)(?: the)? (?:static|public)(?: site| website)?" + _E), sk_rebuild),
]
SKILLS = [(n, re.compile(p.pattern, re.I), f) for n, p, f in _SKILL_DEFS]

# --- df-chat: everyday routing (exams, notes, due lists, crossing off, maths, study) runs ahead of the table ---
try:
    import atelier_chatroute as _chatroute

    SKILLS = _chatroute.install(SKILLS)
except Exception as _exc:  # pragma: no cover - keep the companion alive if the module breaks
    print(f"[companion] chat routes off: {_exc}")
# --- end df-chat ---


class _M:
    def __init__(self, m: re.Match[str]) -> None:
        self.m = m
        gd = m.groupdict()
        self.x = next((gd[k] for k in sorted(gd) if k.startswith("x") and gd[k]), None)

    def group(self, k: str | int = 0) -> Any:
        return self.x if k == "x" else self.m.group(k)

    def groupdict(self) -> dict[str, Any]:
        return {**self.m.groupdict(), "x": self.x}


def _forms(text: str) -> tuple[str, str, str]:
    norm = re.sub(r"\s+", " ", text).strip()
    core = norm.rstrip(" ?!.")
    return norm, core, core.lower()


def skill_matches(text: str) -> str | None:
    """Name of the regex skill whose pattern fits `text` (nothing is run)."""
    norm, core, _ = _forms(text)
    for name, pat, _fn in SKILLS:
        if pat.match(core) or pat.match(norm):
            return name
    return None


def route_one(conn: sqlite3.Connection, text: str) -> Out | None:
    """One command: instant templates first, then the regex skill table."""
    norm, core, low = _forms(text)
    if not core:
        return None
    if _cmds is not None:
        res = _cmds.instant(conn, core, "early")
        if res is not None:
            return res
    for _name_, pat, fn in SKILLS:
        m = pat.match(core) or pat.match(norm)
        if m:
            res = fn(conn, text, low, _M(m))
            if res is not None:
                return res
    if _cmds is not None:
        for phase in ("late", "fuzzy"):
            res = _cmds.instant(conn, core, phase)
            if res is not None:
                return res
    return None


def route(conn: sqlite3.Connection, message: str) -> Out | None:
    text, had_wake = strip_wake(message)
    if not text:
        return sk_wake(conn, "", "", None) if had_wake else None
    if _cmds is not None:
        res = _cmds.dispatch(conn, _forms(text)[1], lambda t: route_one(conn, t),
                             lambda t: bool(_cmds.match(t, fuzzy=False) or skill_matches(t)))
        if res is not None:
            return res
    return route_one(conn, text)


# ---------------------------------------------------------------------------
# Chat with the brain (tool-calling agent when supported, else RAG chat)
# ---------------------------------------------------------------------------
MAX_STEPS = 5


def _agent_ok() -> bool:
    try:
        return brain.tools_supported()
    except Exception:
        return False


def _agent(conn: sqlite3.Connection, msgs: list[dict[str, Any]]) -> Iterator[tuple[str, Any]]:
    # --- r2-agent: the agent loop lives in atelier_agent (plan, stop, trust, lean tools, clean + honest replies) ---
    import atelier_agent

    yield from atelier_agent.run(conn, msgs)
    # --- end r2-agent ---


def _chat(conn: sqlite3.Connection, text: str, prior: list[dict[str, Any]]) -> Iterator[tuple[str, Any]]:
    smalltalk = bool(je._SMALLTALK_RE.match(text))
    query = "" if smalltalk else je._build_retrieval_query(text, prior)
    papers: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    if query:
        papers = je._relevant(rag_engine.hybrid_search(conn, query, top_k=12), query, keep=4)
        notes = je._relevant(je.hybrid_search_vault(conn, query, top_k=8), query, keep=6, min_overlap=1)
        notes = relevant_notes(notes, query, works_asked=bool(_ASKED_WORKS.search(text.lower())), keep=3, loose=True)  # df-study
        try:
            margins = je._search_margin_notes(conn, query, top_k=3)
        except Exception:
            margins = []
    else:
        margins = []
    yield ("sources", {"query": query, "papers": papers, "notes": notes})

    ctx: list[str] = []
    for v in notes:
        ctx.append(f"[Vault: {v['rel_path']}] {v['title']} › {v.get('heading') or ''}\n{je._clip(v['text'], 700)}")
    for p in papers:
        ctx.append(f"[Paper #{p['paper_id']}, p. {p['page_number']}] {p['title']}\n{je._clip(p['text'], 700)}")
    for mg in margins[:2]:
        ctx.append(f"[Margin note on Paper #{mg.get('paper_id', '?')}] {je._clip(mg.get('text') or mg.get('notes') or '', 400)}")
    for fname in re.findall(r"\b([\w/-]+\.(?:py|json|md|txt|html|yml|iss|spec))\b", text):
        snip = je._safe_read_workspace_file(fname)
        if snip:
            ctx.append(f"Contents of {fname} (first {len(snip)} chars):\n{snip}")

    st: dict[str, Any] = {}
    try:
        st = brain.brain_status()
    except Exception as exc:
        st = {"online": False, "detail": str(exc)}
    if st.get("online"):
        agent = _agent_ok()
        msgs: list[dict[str, Any]] = [{"role": "system", "content": _persona(conn, agent, text)}]
        for h in prior:
            if h["role"] in ("user", "assistant") and h["content"].strip():
                msgs.append({"role": h["role"], "content": je._clip(h["content"], 1500)})
        user = text
        if ctx:
            user = "From the Atelier database (use only if it helps):\n\n" + "\n\n---\n\n".join(ctx) + f"\n\n=====\n{text}"
        msgs.append({"role": "user", "content": user})
        label = st.get("label") or st.get("provider")
        if agent:
            got, ran = False, []
            try:
                for kind, val in _agent(conn, msgs):
                    if kind == "token":
                        got = True
                    elif kind == "acts":
                        ran.append(val)
                    yield (kind, val)
            except brain.ToolsUnsupported:
                msgs[0] = {"role": "system", "content": _persona(conn, False, text)}
                msgs = [m for m in msgs if m["role"] != "tool" and not m.get("tool_calls")]
            except Exception as exc:
                if got or ran:
                    yield ("mode", f"agent:{label}")
                    return
                st = {"online": False, "detail": str(exc)}
            else:
                if not got and ran:
                    yield ("token", "Done — " + "; ".join(f"{r['name']}: {r['summary']}" for r in ran) + ".")
                    got = True
                if got:
                    yield ("mode", f"agent:{label}")
                    return
                msgs = [{"role": "system", "content": _persona(conn, False, text)}] + [m for m in msgs[1:] if m["role"] != "tool" and not m.get("tool_calls")]
    if st.get("online"):
        got = False
        try:
            for delta in brain.stream_chat(msgs):
                if delta:
                    got = True
                    yield ("token", delta)
            if got:
                yield ("mode", f"brain:{st.get('label') or st.get('provider')}")
                return
        except Exception as exc:
            if got:
                yield ("mode", f"brain:{st.get('label')}")
                return
            st = {"online": False, "detail": str(exc)}
    why = f"_My brain isn't reachable ({je._clip(str(st.get('detail') or 'offline'), 100)}). Choose one under Brain in settings._"
    lib_n = _library_counts(conn)["papers"]
    ans = je._offline_answer(text, query, papers, notes, lib_n, why)
    ans = ans.replace("My language model isn't running right now", "My brain is offline")
    yield ("hush", None)  # tells the client not to read the offline digest aloud as it streams
    for tok in re.findall(r"\S+\s*", ans):
        yield ("token", tok)
    yield ("mode", "offline")


def stream_turn(conn: sqlite3.Connection, session_id: int | None, message: str) -> Iterator[tuple[str, dict[str, Any]]]:
    message = (message or "").strip()
    sid = je.ensure_session(conn, session_id, title=strip_wake(message)[0][:60] or "Conversation")
    prior = je.get_session_messages(conn, sid)[-12:]
    je.append_message(conn, sid, "user", message)
    # --- df-math: the hint ladder / mistake quiz keep state per chat session ---
    try:
        import atelier_tutor

        atelier_tutor.set_session(sid)
    except Exception:
        pass
    # --- end df-math ---

    try:
        res = route(conn, message)
    except Exception as exc:
        res = Out("error", f"That went sideways on my end ({je._clip(str(exc), 120)}).")
    if res is not None and res.get("rewrite"):
        message, res = str(res["rewrite"]), None  # r2-cmds: a /template expanded into a prompt for the brain
    if res is not None:
        if res["skill"] == "briefing":
            try:
                db.set_meta(conn, "companion.brief_date", dt.date.today().isoformat())
                conn.commit()
            except Exception:
                pass
        for te in res["tool_events"]:
            yield ("tool", {"name": te.get("tool"), "args": {}, "status": "done", "ok": te.get("status") == "ok", "summary": te.get("summary", "")})
        yield ("meta", {
            "session_id": sid, "skill": res["skill"], "retrieval_query": "",
            "paper_sources": res["paper_sources"], "vault_sources": res["vault_sources"],
            "tool_events": res["tool_events"], "pending_actions": res["pending_actions"], "ui_actions": res["ui_actions"],
            **({"math": res["math"]} if res.get("math") else {}),  # df-math: worked steps / hint card for the UI
        })
        reply = res["reply"]
        disp = _display(reply)
        for tok in re.findall(r"\S+\s*|\n+", disp):
            yield ("token", {"delta": tok})
        speak, card = split_speech(reply)
        if res.get("speak"):
            speak = res["speak"]
        if res.get("card") is not None:
            card = res["card"]
        saved = je.append_message(conn, sid, "assistant", disp, {"mode": f"skill:{res['skill']}", "tool_events": res["tool_events"]})
        yield ("done", {"session_id": sid, "message_id": saved["id"], "mode": f"skill:{res['skill']}", "reply": disp,
                        "speak": _clean_md(speak), "card": card, "ui_actions": [],
                        **({"math": res["math"]} if res.get("math") else {})})  # df-math
        return

    text, _ = strip_wake(message)
    full: list[str] = []
    mode = "offline"
    meta_sent = False
    papers: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    tev: list[dict[str, Any]] = []
    ui: list[dict[str, Any]] = []
    pend: list[dict[str, Any]] = []
    for kind, val in _chat(conn, text, prior):
        if kind == "sources":
            papers, notes = val["papers"], val["notes"]
            yield ("meta", {"session_id": sid, "skill": "chat", "retrieval_query": val["query"], "paper_sources": papers,
                            "vault_sources": notes, "tool_events": [], "pending_actions": [], "ui_actions": []})
            meta_sent = True
        elif kind == "token":
            full.append(val)
            yield ("token", {"delta": val})
        elif kind == "tool":
            yield ("tool", val)
        elif kind == "acts":
            tev.append({"tool": val["name"], "status": "ok" if val["ok"] else "error", "summary": val["summary"]})
            for a in val.get("ui_actions") or []:
                if a not in ui:
                    ui.append(a)
            pend.extend(val.get("pending_actions") or [])
            seen = {(p.get("paper_id"), p.get("page_number")) for p in papers}
            papers = papers + [p for p in val.get("paper_sources") or [] if (p.get("paper_id"), p.get("page_number")) not in seen]
            seen_n = {n.get("rel_path") for n in notes}
            notes = notes + [n for n in val.get("vault_sources") or [] if n.get("rel_path") not in seen_n]
        elif kind == "mode":
            mode = val
        elif kind == "hush":
            yield ("hush", {})
        elif kind in ("plan", "step", "approval", "job"):  # r2-agent: task progress events for the UI
            yield (kind, val)
    if tev:
        yield ("meta", {"session_id": sid, "skill": "agent", "retrieval_query": "", "paper_sources": papers[:8], "vault_sources": notes[:6],
                        "tool_events": tev, "pending_actions": pend, "ui_actions": ui})
        meta_sent = True
    if not meta_sent:
        yield ("meta", {"session_id": sid, "skill": "chat", "retrieval_query": "", "paper_sources": [], "vault_sources": [],
                        "tool_events": [], "pending_actions": [], "ui_actions": []})
    raw = "".join(full)
    disp = _display(raw)
    speak, card = split_speech(raw)
    if mode == "offline":
        speak = ("My brain is offline, so I've pulled what the library has on that — it's on screen."
                 if papers or notes else "My brain is offline and the library has nothing on that. Choose a brain in settings.")
        card = disp
    saved = je.append_message(conn, sid, "assistant", disp, {"mode": mode, "paper_sources": papers[:8], "vault_sources": notes[:6], "tool_events": tev})
    yield ("done", {"session_id": sid, "message_id": saved["id"], "mode": mode, "reply": disp, "speak": speak, "card": card, "ui_actions": [],
                    "pending_actions": pend, "tool_events": tev})
