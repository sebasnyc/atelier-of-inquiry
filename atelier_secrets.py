"""One secret scrubber for logs, crash files, captions, brain context and the "Copy for Claude" summary.

scrub(text) -> text with keys, passwords, tokens, cookies, URL logins, emails and home-folder names replaced.
scrub_report(text) -> (text, {"KEYS": n, "EMAILS": n, "PATHS": n, "NAMES": n}) so the UI can say what was left out.
Every pattern has bounded repeats so a hostile string can't make it slow.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any, Callable

K, E, P, N = "KEYS", "EMAILS", "PATHS", "NAMES"

# (category, pattern, replacement). Replacement may use groups.
_RULES: list[tuple[str, re.Pattern[str], str]] = [
    # provider keys
    (K, re.compile(r"\bsk-or-v1-[A-Za-z0-9]{16,200}"), "<key>"),
    (K, re.compile(r"\bsk-ant-[A-Za-z0-9_-]{16,200}"), "<key>"),
    (K, re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,200}"), "<key>"),
    (K, re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,255}"), "<key>"),
    (K, re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,255}"), "<key>"),
    (K, re.compile(r"\bhf_[A-Za-z0-9]{20,100}"), "<key>"),
    (K, re.compile(r"\bgsk_[A-Za-z0-9]{20,100}"), "<key>"),
    (K, re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,200}"), "<key>"),
    (K, re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "<key>"),
    (K, re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"), "<key>"),
    (K, re.compile(r"\beyJ[A-Za-z0-9_-]{8,500}\.[A-Za-z0-9_-]{8,1000}\.[A-Za-z0-9_-]{8,500}"), "<key>"),  # JWT
    (K, re.compile(r"(?<![A-Fa-f0-9])[a-f0-9]{32}(?![A-Fa-f0-9])"), "<key>"),  # Fish-style 32-hex keys (40-hex commits survive)
    # headers and cookies
    (K, re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,500}"), r"\1 <key>"),
    (K, re.compile(r"(?i)\b(authorization|x-api-key|api-key|cookie|set-cookie)(\s*[:=]\s*)[^\r\n]{1,500}"), r"\1\2<redacted>"),
    # URL logins and secret query values
    (K, re.compile(r"(?i)\b([a-z][a-z0-9+.-]{1,15}://)[^/\s:@]{1,64}:[^/\s@]{1,200}@"), r"\1<user>:<redacted>@"),
    (K, re.compile(r"(?i)([?&](?:key|token|api_key|apikey|access_token|auth|sig|signature|password|secret)=)[^&\s#\"']{1,500}"), r"\1<redacted>"),
    (K, re.compile(r"(?i)(/private-)[A-Za-z0-9]{8,100}"), r"\1<redacted>"),  # secret iCal links
    # command lines
    (K, re.compile(r"(?i)(\bcurl\b[^\n]{0,300}?\s(?:-u|--user)\s+)[^\s:]{1,64}:\S{1,200}"), r"\1<user>:<redacted>"),
    (K, re.compile(r"(?i)(\bmysql\b[^\n]{0,300}?\s-p)(?!\s)\S{1,200}"), r"\1<redacted>"),
    (K, re.compile(r"(?i)(\bdocker\s+login\b[^\n]{0,300}?\s(?:-p|--password)[ =])\S{1,200}"), r"\1<redacted>"),
    # key=value / key: value. Value must look like a secret (8+ chars, or 4+ with a digit) so prose stays readable.
    (K, re.compile(
        r"(?i)(?<![A-Za-z0-9_])((?:pass(?:word|wd|phrase)?|pwd|secret|token|api[_-]?key|access[_-]?key|client[_-]?secret|auth)"
        r"(?![A-Za-z0-9_])\"?\s*[:=]\s*\"?)(?=[^\s\"',;&]{0,200}\d|[^\s\"',;&]{8})([^\s\"',;&]{4,200})"), r"\1<redacted>"),
    # ID numbers
    (K, re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "<id>"),
    (K, re.compile(r"\b(?:\d[ -]?){13,19}\b"), "<number>"),
    # people and places
    (E, re.compile(r"\b[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}\b"), "<email>"),
    (P, re.compile(r"(?i)\b([A-Z]:\\(?:Users|Documents and Settings)\\)[^\\/\s\"']{1,64}"), r"\1<user>"),
    (P, re.compile(r"(/(?:home|Users)/)[^/\s\"']{1,64}"), r"\1<user>"),
]

_KNOWN: dict[str, Any] = {"vals": [], "at": 0.0, "names": []}
_EXTRA: set[str] = set()
_LOCK = threading.Lock()


def register_secret(value: str) -> None:
    """Treat this exact string as a secret everywhere (used for values held in memory, and by tests)."""
    v = (value or "").strip()
    if len(v) >= 6:
        with _LOCK:
            _EXTRA.add(v)


def _known() -> tuple[list[str], list[str]]:
    """Saved secrets and the user's name, read at most once a minute."""
    now = time.monotonic()
    if now - _KNOWN["at"] > 60:
        vals: list[str] = []
        names: list[str] = []
        try:
            import atelier_brain as b

            for n in b.SECRET_NAMES:
                try:
                    v = b.get_secret(n)
                except Exception:
                    v = ""
                if v and len(v) >= 6:
                    vals.append(v)
            s = b.load_settings()
            for k in ("user_name", "honorific", "imap_user"):
                v = str(s.get(k) or "").strip()
                if len(v) >= 3:
                    names.append(v)
        except Exception:
            pass
        _KNOWN.update(vals=vals, names=names, at=now)
    with _LOCK:
        extra = list(_EXTRA)
    return sorted(set(_KNOWN["vals"]) | set(extra), key=len, reverse=True), list(_KNOWN["names"])


def scrub_report(text: Any, *, names: bool = False) -> tuple[str, dict[str, int]]:
    s = "" if text is None else str(text)
    counts: dict[str, int] = {}
    if not s:
        return s, counts
    vals, nm = _known()
    for v in vals:
        if v in s:
            counts[K] = counts.get(K, 0) + s.count(v)
            s = s.replace(v, "<key>")
    for cat, rx, rep in _RULES:
        s, n = rx.subn(rep, s)
        if n:
            counts[cat] = counts.get(cat, 0) + n
    if names:
        for v in nm:
            if "@" in v:
                continue
            s, n = re.subn(rf"(?i)\b{re.escape(v)}\b", "<name>", s)
            if n:
                counts[N] = counts.get(N, 0) + n
    return s, counts


def scrub(text: Any, *, names: bool = False) -> str:
    return scrub_report(text, names=names)[0]


def scrub_obj(obj: Any, *, names: bool = False, _depth: int = 0) -> Any:
    """Scrub every string inside a JSON-like value."""
    if _depth > 8:
        return obj
    if isinstance(obj, str):
        return scrub(obj, names=names)
    if isinstance(obj, dict):
        return {k: scrub_obj(v, names=names, _depth=_depth + 1) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [scrub_obj(v, names=names, _depth=_depth + 1) for v in obj]
    return obj


class ScrubFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            clean = scrub(msg)
            if clean != msg:
                record.msg, record.args = clean, None
        except Exception:
            pass
        return True


_INSTALLED: dict[str, bool] = {}


def install_logging() -> None:
    if _INSTALLED.get("log"):
        return
    _INSTALLED["log"] = True
    f = ScrubFilter()
    root = logging.getLogger()
    root.addFilter(f)
    for h in root.handlers:
        h.addFilter(f)
    atl = logging.getLogger("atelier")
    atl.addFilter(f)


def guard_captions(hub: Any) -> bool:
    """Wrap a publish hub so every bubble/caption text is scrubbed before the orb, voice or day log see it."""
    if getattr(hub, "_r2_scrubbed", False):
        return False
    orig: Callable[[dict], dict] = hub.publish

    def publish(ev: dict[str, Any]) -> dict[str, Any]:
        try:
            ev = dict(ev)
            for k in ("text", "detail", "title", "speak_text"):
                if isinstance(ev.get(k), str):
                    ev[k] = scrub(ev[k])
        except Exception:
            pass
        return orig(ev)

    hub.publish = publish
    hub._r2_scrubbed = True
    return True
