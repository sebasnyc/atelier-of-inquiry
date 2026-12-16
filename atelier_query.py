"""Strip command words ("search for", "find me", "look up", "Atelier, ...") from text before it is used as a retrieval query."""

from __future__ import annotations

import re

_WAKE = r"(?:(?:hey|ok|okay|yo)\s+)?(?:atelier|atelia|atalia|ateliar|jarvis)\b[\s,.:;!-]*"
_POLITE = r"(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?|please\s+|i\s+(?:want|need)\s+(?:you\s+)?to\s+|i'?d\s+like\s+(?:you\s+)?to\s+|let'?s\s+)"
_VERB = (r"(?:search(?:\s+(?:the\s+)?(?:library|archive|notes|web|internet|online))?(?:\s+for)?|find(?:\s+me)?|look\s+up|lookup|look\s+for|"
         r"pull\s+up|bring\s+up|dig\s+up|show\s+me|get\s+me|fetch(?:\s+me)?|google|tell\s+me\s+about|what\s+do\s+(?:we|i)\s+have\s+on)\b")
_WHAT = (r"(?:(?:some|any|the|a|an|all|my)\s+)?(?:papers?|passages?|books?|textbooks?|articles?|sources?|notes?|stuff|things?|"
         r"something|anything|info(?:rmation)?|material|references?)\s+(?:on|about|for|regarding|covering|that\s+(?:cover|explain|discuss))\b")
_TAIL = (r"(?:\s+(?:in|from|on)\s+(?:my|the|our)\s+(?:library|archive|notes|vault|database|books|papers)|\s+for\s+me|\s+please|"
         r"\s+online|\s+on\s+the\s+(?:web|internet)|[\s,]+atelier)+[\s?.!]*$")

_HEAD_RE = re.compile(rf"^\s*(?:{_WAKE})?(?:{_POLITE})?(?:{_VERB})\s+(?:{_WHAT}\s*)?", re.I)
_WAKE_RE = re.compile(rf"^\s*{_WAKE}", re.I)
_WHAT_RE = re.compile(rf"^\s*{_WHAT}\s*", re.I)
_TAIL_RE = re.compile(_TAIL, re.I)


def strip_command_words(text: str) -> str:
    """'Atelier, find me papers on tokamak confinement in my library' -> 'tokamak confinement'.
    Returns the input unchanged when stripping would leave nothing."""
    raw = (text or "").strip()
    q = _WAKE_RE.sub("", raw)
    for _ in range(2):
        q2 = _HEAD_RE.sub("", q)
        q2 = _WHAT_RE.sub("", q2)
        if q2 == q:
            break
        q = q2
    q = _TAIL_RE.sub("", q).strip(" \t\n,.;:!?\"'")
    return q if len(q) >= 2 else raw
