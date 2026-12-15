"""Lean tool loading: offer the model only the 6-10 tools that fit this request.

Scores each tool by word overlap between the request and the tool's name and description, plus a small table of
everyday words ("louder", "skip", "song") that map to tools. A few core tools are always offered."""

from __future__ import annotations

import re
from typing import Any, Iterable

CORE = ("search_library", "remember", "add_reminder", "calc")
MIN_TOOLS, MAX_TOOLS = 6, 10

HINTS: dict[str, tuple[str, ...]] = {
    r"\b(?:volume|louder|quieter|softer|turn\s+(?:it\s+)?(?:up|down)|mute|unmute|too\s+loud)\b": ("set_volume", "volume_step"),
    r"\b(?:song|music|track|spotify|play|pause|resume|skip|next|previous|playing)\b": ("media_control",),
    r"\b(?:remind|reminder|reminders|don'?t\s+let\s+me\s+forget)\b": ("add_reminder", "list_reminders", "complete_reminder"),
    r"\b(?:timer|countdown|minutes?|seconds?)\b": ("set_timer", "cancel_timer", "list_timers"),
    r"\b(?:open|launch|start|run)\b": ("open_app", "open_url", "open_path", "open_room", "open_paper"),
    r"\b(?:window|windows|switch\s+to|bring\s+up|close)\b": ("list_windows", "focus_window", "close_window", "active_app"),
    r"\b(?:lock)\b": ("lock_screen",),
    r"\b(?:focus|distraction|concentrate|deep\s+work)\b": ("focus_mode", "end_focus_mode"),
    r"\b(?:screen|looking\s+at|this\s+page|this\s+window|what'?s\s+on)\b": ("screen_context", "active_app"),
    r"\b(?:clipboard|copy|copied|paste)\b": ("get_clipboard", "set_clipboard"),
    r"\b(?:paper|papers|library|book|textbook|passage|page|chapter|cite|citation|source)\b": ("search_library", "read_chunk", "open_paper", "citations_for"),
    r"\b(?:note|notes|vault|obsidian|journal|daily)\b": ("search_notes", "append_daily"),
    r"\b(?:plan|agenda|today'?s\s+tasks|to-?do)\b": ("plan_today", "list_reminders", "calendar_today"),
    r"\b(?:calendar|meeting|class|schedule|event|tomorrow|today)\b": ("calendar_today", "calendar_next"),
    r"\b(?:mail|email|inbox|unread)\b": ("mail_unread",),
    r"\b(?:weather|rain|temperature|cold|hot|umbrella)\b": ("get_weather",),
    r"\b(?:time|date|day\s+is\s+it|clock)\b": ("get_time",),
    r"\b(?:calc|calculate|compute|solve|integral|derivative|equation|debye|plasma|frequency|convert|how\s+much\s+is|\d+\s*[-+*/^]\s*\d+)\b": ("calc",),
    r"\b(?:arxiv|preprint|new\s+papers)\b": ("arxiv_updates", "arxiv_watch_add", "ingest_arxiv"),
    r"\b(?:remember|recall|forget|what\s+do\s+you\s+know)\b": ("remember", "recall", "memory_search", "forget_memory"),
    r"\b(?:quiz|flashcards?|cards|study|review|xp|streak)\b": ("start_quiz", "cards_due", "study_stats"),
    r"\b(?:battery|cpu|ram|memory\s+usage|gpu|status|slow)\b": ("system_info", "system_status"),
    r"\b(?:update|version|upgrade)\b": ("check_updates",),
    r"\b(?:backup|back\s+up)\b": ("backup_library", "list_backups"),
    r"\b(?:web|online|internet|google|look\s+up|latest|news|current|who\s+is|website)\b": ("web_lookup",),
}
_HINTS = [(re.compile(k, re.I), v) for k, v in HINTS.items()]

_STOP = frozenset("""a an the and or but of to in on at by for with from as is are was were be been it its this that these those i me my
you your we our can could would should will please atelier hey ok okay just now then also some any what which who how when where why do does
did get got make let us up down out about into over""".split())


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", (text or "").lower().replace("_", " ")) if w not in _STOP and len(w) > 1 and not w.isdigit()]


def _stem(w: str) -> str:
    for suf in ("ing", "ers", "er", "es", "ed", "s"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def _name(spec: dict[str, Any]) -> str:
    return spec.get("function", spec).get("name", "")


def score(text: str, spec: dict[str, Any]) -> float:
    fn = spec.get("function", spec)
    name, desc = fn.get("name", ""), fn.get("description", "")
    q = {_stem(w) for w in _words(text)}
    if not q:
        return 0.0
    nw = {_stem(w) for w in _words(name)}
    dw = {_stem(w) for w in _words(desc)}
    s = 3.0 * len(q & nw) + 1.0 * len(q & dw)
    for rx, tools in _HINTS:
        if name in tools and rx.search(text):
            s += 4.0
    return s


def pick(text: str, specs: list[dict[str, Any]], *, keep: Iterable[str] = (), k: int = MAX_TOOLS,
         core: Iterable[str] = CORE, min_k: int = MIN_TOOLS) -> list[dict[str, Any]]:
    """The specs worth offering for `text`: core tools, tools in `keep` (already used this task), then the best scorers."""
    if len(specs) <= k:
        return list(specs)
    by = {_name(s): s for s in specs}
    chosen: list[str] = []
    for n in list(keep) + list(core):
        if n in by and n not in chosen:
            chosen.append(n)
    ranked = sorted(((score(text, s), i, _name(s)) for i, s in enumerate(specs)), key=lambda x: (-x[0], x[1]))
    for sc, _i, n in ranked:
        if len(chosen) >= k:
            break
        if n in chosen:
            continue
        if sc <= 0 and len(chosen) >= min_k:
            break
        chosen.append(n)
    return [by[n] for n in chosen[:max(k, len(list(keep)))]]
