"""Clean and honest replies for the agent loop.

- StreamCleaner / clean_reply: take <think> blocks and tool calls the model wrote as plain text (JSON, <tool_call>,
  <function=...>, [TOOL_CALLS], ```json fences) out of what is shown and spoken, while keeping them so they still run.
  Code in backticks that isn't a tool call stays untouched.
- Claims: find sentences that say an action happened ("reminder set", "I opened Spotify") when no matching tool ran.
- Asides: sort what the user says while a task runs (stop / status / yes / no / add / change / chat) by pattern.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Iterable

# ---------------------------------------------------------------------------
# Leak scrubber
# ---------------------------------------------------------------------------
_PAIRS = {
    "<think>": ("</think>", False), "<thinking>": ("</thinking>", False), "<reasoning>": ("</reasoning>", False),
    "<tool_call>": ("</tool_call>", True), "<function=": ("</function>", True), "<|tool_call_begin|>": ("<|tool_call_end|>", True),
    "<|tool_calls_section_begin|>": ("<|tool_calls_section_end|>", True),
}
_REST = ("[TOOL_CALLS]",)
_MARKS = tuple(_PAIRS) + _REST + ("```", "`", "{")


def _tail(s: str, marks: Iterable[str]) -> int:
    best = 0
    for m in marks:
        for k in range(min(len(m) - 1, len(s)), best, -1):
            if s.endswith(m[:k]):
                best = k
                break
    return best


def _brace_end(s: str) -> int:
    """Index of the brace that closes s[0] == '{', or -1 if not closed yet."""
    depth, in_str, esc = 0, False, False
    for i, ch in enumerate(s):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
            if depth == 0:
                return i
    return -1


def _brain():
    import atelier_brain

    return atelier_brain


def parse_calls(blob: str, names: set[str] | None) -> list[dict[str, Any]]:
    """Tool calls in a text blob ({id,name,args}); [] when it isn't one. With no names, any {"name", "arguments"} counts."""
    if not (blob or "").strip():
        return []
    b = _brain()
    if names:
        return b._text_calls(blob, set(names))
    t = re.sub(r"</?tool_call>|```(?:json)?|\[TOOL_CALLS\]", "\n", blob).strip()
    vals = b._objs(t) or []
    if len(vals) == 1 and isinstance(vals[0], list):
        vals = vals[0]
    out = []
    for v in vals:
        fn = v.get("function") if isinstance(v, dict) and isinstance(v.get("function"), dict) else v
        if not (isinstance(fn, dict) and isinstance(fn.get("name"), str) and ("arguments" in fn or "parameters" in fn)):
            return []
        out.append({"id": b._call_id(), "name": fn["name"], "args": b._args(fn.get("arguments", fn.get("parameters")))})
    return out


class StreamCleaner:
    """Feed streamed text; get back only what may be shown and spoken. .calls() returns the tool calls found."""

    def __init__(self, names: Iterable[str] = ()) -> None:
        self.names = set(names)
        self.buf = ""
        self.state = ""          # "" | pair opener | "rest" | "fence" | "tick" | "brace"
        self.blobs: list[str] = []
        self.thoughts: list[str] = []

    def _is_call(self, blob: str) -> bool:
        return bool(parse_calls(blob, self.names))

    def feed(self, d: str) -> str:
        self.buf += d or ""
        return self._run(False)

    def flush(self) -> str:
        out = self._run(True)
        return out

    def _run(self, final: bool) -> str:
        out: list[str] = []
        while self.buf:
            s = self.buf
            if not self.state:
                low = s.lower()
                best, mark = -1, ""
                for m in _MARKS:
                    i = low.find(m.lower())
                    while m == "{" and i >= 0:
                        nxt = s[i + 1:].lstrip()
                        if not nxt and not final:
                            break           # can't tell yet: hold from here
                        if nxt.startswith('"'):
                            break
                        i = low.find("{", i + 1)
                    if m == "`" and i >= 0 and s.startswith("```", i):
                        continue           # the fence mark handles it
                    if i >= 0 and (best < 0 or i < best or (i == best and len(m) > len(mark))):
                        best, mark = i, m
                if best < 0:
                    k = 0 if final else _tail(s, _MARKS)
                    out.append(s[: len(s) - k])
                    self.buf = s[len(s) - k:]
                    break
                out.append(s[:best])
                self.buf = s[best:]
                self.state = {"```": "fence", "`": "tick", "{": "brace"}.get(mark, "rest" if mark in _REST else mark)
                continue
            if self.state in _PAIRS:
                close, is_call = _PAIRS[self.state]
                j = s.lower().find(close.lower(), len(self.state))
                if j < 0:
                    if final:
                        (self.blobs if is_call else self.thoughts).append(s)
                        self.buf, self.state = "", ""
                    break
                end = j + len(close)
                (self.blobs if is_call else self.thoughts).append(s[:end])
                self.buf, self.state = s[end:], ""
                continue
            if self.state == "rest":
                if final:
                    self.blobs.append(s)
                    self.buf, self.state = "", ""
                break
            if self.state == "fence":
                j = s.find("```", 3)
                if j < 0:
                    if final:
                        if self._is_call(s):
                            self.blobs.append(s)
                        else:
                            out.append(s)
                        self.buf, self.state = "", ""
                    break
                block = s[: j + 3]
                if self._is_call(block):
                    self.blobs.append(block)
                else:
                    out.append(block)
                self.buf, self.state = s[j + 3:], ""
                continue
            if self.state == "tick":
                j = s.find("`", 1)
                nl = s.find("\n", 1)
                if j < 0 or (0 <= nl < j):
                    if j < 0 and not final and nl < 0 and len(s) < 300:
                        break
                    out.append(s[0])
                    self.buf, self.state = s[1:], ""
                    continue
                out.append(s[: j + 1])
                self.buf, self.state = s[j + 1:], ""
                continue
            if self.state == "brace":
                j = _brace_end(s)
                if j < 0:
                    if final or len(s) > 6000:
                        if final and self._is_call(s):
                            self.blobs.append(s)
                            self.buf = ""
                        else:
                            out.append(s[0])
                            self.buf = s[1:]
                        self.state = ""
                        continue
                    break
                blob = s[: j + 1]
                if self._is_call(blob):
                    self.blobs.append(blob)
                else:
                    out.append(blob)
                self.buf, self.state = s[j + 1:], ""
                continue
            break
        return "".join(out)

    def calls(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for b in self.blobs:
            out += parse_calls(b, self.names)
        return out


def tidy(text: str) -> str:
    t = re.sub(r"[ \t]+\n", "\n", text or "")
    t = re.sub(r"\n{3,}", "\n\n", t)
    t = re.sub(r"(?<=[^\s]) {2,}(?=[^\s])", " ", t)
    return t.strip()


def clean_reply(text: str, names: Iterable[str] = ()) -> tuple[str, list[dict[str, Any]]]:
    """(text safe to show and speak, tool calls that were written as text)."""
    text = text or ""
    lo = text.lower()
    for op, cl in (("<think>", "</think>"), ("<thinking>", "</thinking>"), ("<reasoning>", "</reasoning>")):
        i = lo.find(cl)
        if i >= 0 and op not in lo[:i]:  # reasoning sent without its opening tag
            text, lo = text[i + len(cl):], lo[i + len(cl):]
    c = StreamCleaner(names)
    shown = c.feed(text) + c.flush()
    return tidy(shown), c.calls()


def clean_text(text: str) -> str:
    return clean_reply(text)[0]


# ---------------------------------------------------------------------------
# Honest-claims guard
# ---------------------------------------------------------------------------
_I = r"\b(?:i(?:'ve|\s+have|\s+just)?|done|all\s+set|ok(?:ay)?|got\s+it)[,!\s]+"
CLAIMS: list[dict[str, Any]] = [
    {"key": "reminder", "tools": {"add_reminder"},
     "re": rf"(?:{_I}(?:set|added|created|scheduled|made)\b.{{0,40}}\breminder|\breminder\b.{{0,30}}\b(?:is|'s|has\s+been)\s+(?:now\s+)?(?:set|added|scheduled|created)|"
           r"\bi'll\s+remind\s+you\b|\breminder\s+(?:set|added|created|scheduled)\b|\byou'll\s+get\s+a\s+reminder)",
     "say": "I haven't actually set that reminder yet.", "staged": "That reminder is waiting for your OK."},
    {"key": "timer", "tools": {"set_timer"},
     "re": rf"(?:\btimer\b.{{0,25}}\b(?:is\s+)?(?:set|started|running|going)\b|{_I}(?:set|started)\b.{{0,30}}\btimer)",
     "say": "I haven't started that timer yet.", "staged": "That timer is waiting for your OK."},
    {"key": "open", "tools": {"open_app", "open_url", "open_path", "open_external", "open_room", "open_paper", "focus_window"},
     "re": rf"(?:{_I}(?:opened|launched|started\s+up|pulled\s+up|brought\s+up|switched\s+to)\b|\b(?:is|it's|are)\s+(?:now\s+)?(?:open|opened|up\s+on\s+(?:your|the)\s+screen)\b)",
     "say": "I haven't opened that yet.", "staged": "Opening that is waiting for your OK on screen."},
    {"key": "media", "tools": {"media_control"},
     "re": rf"(?:{_I}(?:skipped|paused|resumed|played|stopped)\b|\b(?:song|track|music|playback)\s+(?:is\s+)?(?:skipped|paused|resumed)\b)",
     "say": "I haven't touched the music yet.", "staged": "That's waiting for your OK."},
    {"key": "volume", "tools": {"set_volume", "volume_step"},
     "re": rf"(?:\bvolume\b.{{0,15}}\b(?:is\s+)?(?:now\s+)?(?:set|at|turned|up|down|lowered|raised)\b|{_I}(?:turned|set|muted|unmuted|lowered|raised)\b.{{0,25}}\b(?:volume|sound|audio)\b|{_I}muted\b)",
     "say": "I haven't changed the volume yet.", "staged": "That's waiting for your OK."},
    {"key": "memory", "tools": {"remember"},
     "re": rf"(?:{_I}(?:saved|noted|stored|memorized)\b|\bi(?:'ll|\s+will)\s+remember\b|\bsaved\s+(?:that|it)\s+to\s+(?:my\s+)?memory)",
     "say": "I haven't saved that yet.", "staged": "Saving that is waiting for your OK."},
    {"key": "note", "tools": {"append_daily", "plan_today"},
     "re": r"(?:\b(?:added|wrote|written|appended|put)\s+(?:it\s+|that\s+)?(?:to|in|into)\s+(?:today's|your\s+daily|the\s+daily)\s+note|\b(?:your\s+|today's\s+)?plan\s+(?:is\s+)?(?:now\s+)?(?:set|updated)\b)",
     "say": "I haven't written that to today's note yet.", "staged": "That's waiting for your OK."},
    {"key": "close", "tools": {"close_window"},
     "re": rf"(?:{_I}closed\b|\b(?:is|it's)\s+(?:now\s+)?closed\b)",
     "say": "I haven't closed anything.", "staged": "Closing it is waiting for your OK on screen."},
    {"key": "lock", "tools": {"lock_screen"},
     "re": rf"(?:{_I}locked\b|\b(?:pc|computer|screen|laptop)\s+(?:is\s+)?(?:now\s+)?locked\b)",
     "say": "I haven't locked the PC.", "staged": "Locking the PC is waiting for your OK on screen."},
    {"key": "cards", "tools": lambda n: bool(re.search(r"card|deck", n)),
     "re": rf"(?:{_I}(?:made|created|added|built)\b.{{0,30}}\b(?:flash)?cards?\b|\bcards?\s+(?:are|is)\s+(?:now\s+)?(?:ready|added|made))",
     "say": "I haven't made those cards yet.", "staged": "Those cards are waiting for your OK."},
    {"key": "web", "tools": {"web_lookup"},
     "re": rf"(?:{_I}(?:searched|looked)\b.{{0,15}}\b(?:online|the\s+web|the\s+internet|it\s+up\s+online))",
     "say": "I haven't looked that up online yet.", "staged": "That's waiting for your OK."},
]
for _c in CLAIMS:
    _c["rx"] = re.compile(_c["re"], re.I)

_NOT_CLAIM = re.compile(
    r"(?:\?\s*$|\b(?:can't|cannot|couldn't|won't|wasn't|haven't|hasn't|didn't|isn't|not|never|unable|failed|"
    r"should\s+i|shall\s+i|want\s+me\s+to|would\s+you\s+like|do\s+you\s+want|if\s+you\s+(?:want|like|confirm)|once\s+you|"
    r"staged|waiting\s+for\s+your|needs?\s+your\s+ok|on\s+screen\s+to\s+confirm|when\s+you\s+approve|i\s+can|i\s+could|let\s+me\s+know)\b)",
    re.I,
)
_SENT = re.compile(r"[^.!?\n]+(?:[.!?]+[\"')\]]*|\n|$)")

_ASK = re.compile(
    r"\b(?:remind|set|start|open|launch|play|pause|resume|skip|next|mute|unmute|turn|volume|louder|quieter|lock|close|save|remember|"
    r"note|add|write|make|create|plan|timer|search|look\s+up|find|put|switch|focus)\b",
    re.I,
)


def _tool_in(group: dict[str, Any], names: Iterable[str]) -> bool:
    t = group["tools"]
    return any(t(n) if callable(t) else n in t for n in names)


def sentences(text: str) -> list[str]:
    return [m.group(0) for m in _SENT.finditer(text or "") if m.group(0).strip()]


def claim_of(sentence: str) -> dict[str, Any] | None:
    """The claim group a sentence asserts as done, or None. Questions, offers and negations never count."""
    s = (sentence or "").strip()
    if not s or _NOT_CLAIM.search(s):
        return None
    for g in CLAIMS:
        if g["rx"].search(s):
            return g
    return None


def false_claims(text: str, ran_ok: Iterable[str], staged: Iterable[str] = ()) -> list[dict[str, Any]]:
    ran_ok, staged = set(ran_ok), set(staged)
    out = []
    for s in sentences(text):
        g = claim_of(s)
        if g and not _tool_in(g, ran_ok):
            out.append({"key": g["key"], "sentence": s, "staged": _tool_in(g, staged),
                        "say": g["staged"] if _tool_in(g, staged) else g["say"]})
    return out


def drop_sentences(text: str, bad: Iterable[str]) -> str:
    bad = {b.strip() for b in bad}
    return tidy("".join(s for s in sentences(text) if s.strip() not in bad))


def requested(user_text: str) -> bool:
    """Did the user ask for an action (not just a question)?"""
    return bool(_ASK.search(user_text or ""))


def nudge(claims: list[dict[str, Any]]) -> str:
    said = "; ".join(f"\"{c['sentence'].strip()[:120]}\"" for c in claims[:3])
    return (f"(Check: you said {said}, but no tool did that this turn. If the user asked for it, call the tool now. "
            "Otherwise reply again without saying it happened.)")


def honest_line(claims: list[dict[str, Any]]) -> str:
    seen, lines = set(), []
    for c in claims:
        if c["say"] not in seen:
            seen.add(c["say"])
            lines.append(c["say"])
    return " ".join(lines) + ("" if any(c["staged"] for c in claims) else " Ask me again and I'll do it properly.")


class SentenceGate:
    """Streams sentences that make no claim at once and holds claim sentences until a matching tool has run."""

    def __init__(self, ran: set[str] | None = None) -> None:
        self.buf = ""
        self.held: list[tuple[dict[str, Any], str]] = []
        self.ran = ran if ran is not None else set()   # tools that already ran OK; their claims pass straight through

    def feed(self, d: str) -> str:
        self.buf += d or ""
        out = []
        while True:
            m = re.search(r"[.!?]+[\"')\]]*(?:\s|$)|\n", self.buf)
            if not m or (m.end() == len(self.buf) and not self.buf.endswith(("\n", " "))):
                break
            s, self.buf = self.buf[: m.end()], self.buf[m.end():]
            out.append(self._one(s))
        return "".join(out)

    def _one(self, s: str) -> str:
        g = claim_of(s)
        if g and not _tool_in(g, self.ran):
            self.held.append((g, s))
            return ""
        return s

    def flush(self) -> str:
        s, self.buf = self.buf, ""
        return self._one(s) if s.strip() else s

    def release(self, ran_ok: Iterable[str]) -> str:
        """Emit held claims that a tool has now backed up; keep the rest held."""
        ran_ok = set(ran_ok)
        out, keep = [], []
        for g, s in self.held:
            (out if _tool_in(g, ran_ok) else keep).append((g, s))
        self.held = keep
        return "".join(s for _g, s in out)

    def unbacked(self, staged: Iterable[str] = ()) -> list[dict[str, Any]]:
        staged = set(staged)
        return [{"key": g["key"], "sentence": s, "staged": _tool_in(g, staged), "say": g["staged"] if _tool_in(g, staged) else g["say"]}
                for g, s in self.held]


# ---------------------------------------------------------------------------
# Asides while a task runs
# ---------------------------------------------------------------------------
_FILL = r"(?:\s*(?:atelier|please|now|that|it|there|for\s+now|thanks|ok(?:ay)?)[\s,.!]*)*"
_STOP = re.compile(rf"^\W*(?:(?:hey|ok)\s+)?(?:atelier[\s,]+)?(?:stop|cancel|abort|halt|quit|never\s*mind|forget\s+it|hold\s+on|wait|"
                   rf"stop\s+(?:that|it|everything|the\s+task)|that'?s\s+enough|enough|pause\s+the\s+task|kill\s+it){_FILL}\W*$", re.I)
_STATUS = re.compile(r"\b(?:how'?s\s+it\s+going|how\s+(?:is|are)\s+(?:it|things|that|we)\s+(?:going|doing)|how\s+long|are\s+you\s+(?:done|finished)|"
                     r"(?:what'?s\s+the\s+)?status|progress|what\s+are\s+you\s+(?:doing|up\s+to)|where\s+are\s+(?:you|we)\s+at|how\s+far|"
                     r"almost\s+done|still\s+(?:working|going)|what\s+step)\b", re.I)
_YES = re.compile(r"^\W*(?:atelier[\s,]+)?(?:yes|yeah|yep|yup|sure|ok(?:ay)?|do\s+it|go\s+ahead|go\s+for\s+it|approved?|confirm(?:ed)?|"
                  r"sounds\s+good|fine|alright|please\s+do)\b[\w\s,.!]{0,20}$", re.I)
_NO = re.compile(r"^\W*(?:atelier[\s,]+)?(?:no|nope|nah|don'?t|do\s+not|deny|denied|skip\s+(?:that|it)|not\s+that|cancel\s+that)\b[\w\s,.!']{0,30}$", re.I)
_ADD = re.compile(r"^\W*(?:(?:oh|and)\s+)?(?:also|and\s+also|plus|add|and\s+then|after\s+that|then|when\s+you'?re\s+done|one\s+more\s+thing)\b", re.I)
_CHANGE = re.compile(r"^\W*(?:actually|instead|wait[,\s]|no[,\s]+(?:use|make|do|open|pick)|change|make\s+it|switch\s+to|use\s+\w+.*\binstead\b)|\binstead\b", re.I)


def classify_aside(text: str, brain_sort: Callable[[str], tuple[str, str]] | None = None) -> tuple[str, str]:
    """('stop'|'status'|'yes'|'no'|'add'|'change'|'chat', say). Patterns first; brain_sort(text) only for the rest."""
    t = (text or "").strip()
    if not t:
        return "chat", ""
    if _STOP.match(t):
        return "stop", ""
    if _STATUS.search(t) and len(t) < 80:
        return "status", ""
    if _YES.match(t):
        return "yes", ""
    if _NO.match(t):
        return "no", ""
    if _CHANGE.search(t):
        return "change", ""
    if _ADD.match(t):
        return "add", ""
    if brain_sort is not None:
        try:
            k, say = brain_sort(t)
            if k in ("add", "change", "stop", "chat"):
                return k, say
        except Exception:
            pass
    return "chat", ""


SORT_PROMPT = ("The user spoke while you were in the middle of a task. Sort what they said. Reply in exactly two lines:\n"
               "SORT: ADD|CHANGE|STOP|CHAT\nSAY: <one short spoken reply>\n"
               "ADD = an extra thing to do after the task; CHANGE = alters the task; STOP = cancel; CHAT = anything else.")


def parse_sort(reply: str) -> tuple[str, str]:
    m = re.search(r"SORT:\s*(ADD|CHANGE|STOP|CHAT)", reply or "", re.I)
    s = re.search(r"SAY:\s*(.+)", reply or "")
    return (m.group(1).lower() if m else "chat"), (s.group(1).strip()[:200] if s else "")
