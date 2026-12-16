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


# df-study: meta words around the topic ("what does my library say about X", "newest papers on X", "X papers")
_META = frozenset("""what whats what's which does do did my our library libraries papers paper notes note vault archive database
books textbooks sources articles works find say says said about on regarding show me newest latest recent newer any anything
something some all in from have has i we is are there tell search look for please got contain contains cover covers mention
mentions stuff info information material""".split())
_NOUNS = frozenset("""library libraries papers paper notes note vault archive database books textbooks sources articles works stuff info
information material newest latest recent newer""".split())
_MID_META = re.compile(r"\b(?:says?|said|have|has|got|contains?|covers?|mentions?|writes?)\s+(?:anything\s+|something\s+)?"
                       r"(?:about|on|regarding)\b|\b(?:in|from)\s+(?:my|our|the)\s+(?:library|notes|vault|archive|papers|database)\b", re.I)
_WORD = re.compile(r"\S+")


def _trim_meta(q: str) -> str:
    q = _MID_META.sub(" \x00 ", q)  # \x00 marks where the topic starts
    if re.match(r"\s*how\b", q, re.I):  # "how does X work (in Y)": "work" is not the topic; "work-energy theorem" is kept
        q = re.sub(r"(?<=\S)\s+works?\b(?=\s+(?:in|on|for|with|at|inside)\b|\s*[?.!]*$)", " ", q, flags=re.I)
    toks = _WORD.findall(q)
    norm = [t.lower().strip(",.;:!?\"'") for t in toks]
    i, j = 0, len(toks)
    k, last = 0, ""  # leading run of meta words and articles ("the newest papers on", "what is the")
    while k < j and (norm[k] in _META or norm[k] in ("the", "a", "an", "\x00")):
        last = norm[k] if norm[k] in _META or norm[k] == "\x00" else last
        k += 1
    if last and last not in _NOUNS:  # "library science", "paper chromatography": a meta noun right before the topic is part of it
        i = k
    while j > i and (norm[j - 1] in _META or norm[j - 1] == "\x00"):
        j -= 1
    return " ".join(t for t in toks[i:j] if t != "\x00")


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
    q = _trim_meta(q).strip(" \t\n,.;:!?\"'")
    return q if len(q) >= 2 else raw


_FOLLOW = re.compile(r"^\s*(?:(?:and|so|ok|okay|but)\s+)?(?:"
                     r"what about|how about|and what about|(?:tell me |say )?more(?:\s+(?:on|about)\s+(?:that|this|it|those|them))?\s*[?.!]*$|"
                     r"go on|elaborate\s*[?.!]*$|expand on (?:that|this|it)|explain (?:that|this|it|those|them)(?: more)?|in simpler terms|eli5|"
                     r"give (?:me )?(?:an(?:other)? )?example|another example|why (?:is|does|did|would) (?:that|this|it)|"
                     r"the (?:first|second|third|last|other) one|same (?:for|with)|what (?:does|did|is) (?:that|this|it)\b)", re.I)
_PRONOUN = re.compile(r"\b(?:it|that|this|those|these|they|them|its|their)\b", re.I)


def is_followup(text: str, topic: str = "") -> bool:
    """A real follow-up leans on the previous question: "what about X", "more", "explain that", or a pronoun with no topic
    of its own ("why does it heat up?"). "Why is the sky blue?" is a new question even though it starts with why."""
    t = (text or "").strip()
    if not t:
        return False
    if _FOLLOW.match(t):
        return True
    own = topic if topic else strip_command_words(t)
    words = [w for w in re.findall(r"[a-z0-9']+", own.lower()) if w not in _META and w not in _FILLER]
    return bool(_PRONOUN.search(t)) and len(words) <= 3


_FILLER = frozenset("""a an the of to and or is are was were be it that this those these they them its their why how when where
who can could would should will does do did more again also just""".split())
