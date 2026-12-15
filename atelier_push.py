"""Phone push (#24) through an ntfy topic the user sets. Off by default; nothing is sent until a topic URL is saved.

Only titles go out ("Reminder: hand in ODE homework", "Timer done", "Your morning brief is ready"), never notes, mail,
calendar or brief contents. Mode "away" sends when the PC is locked or idle for 2+ minutes; "always" sends every time.
On iPhone: install the ntfy app, subscribe to the same topic (use a long random topic name: anyone who knows it can read it).
"""

from __future__ import annotations

import ipaddress
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

import atelier_desk as desk

AWAY_AFTER = 120
MAX_PER_HOUR = 30
TOPIC_RE = re.compile(r"/[A-Za-z0-9_-]{1,64}")
_STATE: dict[str, Any] = {"sent": [], "last": None, "attached": False}
_LOCK = threading.Lock()


def check_url(url: str) -> str:
    """https://ntfy.sh/<topic> (or a self-hosted server). Plain http only for this PC or the LAN."""
    u = urlsplit((url or "").strip())
    if u.scheme not in ("https", "http") or not u.hostname or u.username or u.password or u.query or u.fragment:
        raise ValueError("Push URL must look like https://ntfy.sh/your-topic")
    if not TOPIC_RE.fullmatch(u.path or ""):
        raise ValueError("Push URL needs one topic name after the host, e.g. https://ntfy.sh/atelier-k3v9x2")
    if u.scheme == "http":
        h = u.hostname
        try:
            ip = ipaddress.ip_address(h)
            ok = ip.is_private or ip.is_loopback
        except ValueError:
            ok = h == "localhost" or h.endswith(".local") or h.endswith(".lan")
        if not ok:
            raise ValueError("Use https for a push server on the internet")
    return f"{u.scheme}://{u.netloc}{u.path}"


def hint(url: str) -> str:
    u = urlsplit(url or "")
    t = (u.path or "/").strip("/")
    return f"{u.scheme}://{u.hostname}/{'•' * 4}{t[-3:]}" if t else ""


def _title_of(text: str) -> str:
    t = re.sub(r"\s*\(It was due at [^)]*\)\.?\s*$", "", (text or "").strip())
    t = re.sub(r"^Reminder:\s*", "", t).strip().rstrip(".")
    return re.sub(r"\s+", " ", t)[:120]


def payload(ev: dict[str, Any], kinds: list[str] | tuple[str, ...]) -> dict[str, Any] | None:
    """Title-only message for a scheduler event, or None if this kind isn't pushed."""
    k = ev.get("type")
    if k not in kinds:
        return None
    if k == "reminder":
        t = _title_of(str(ev.get("text") or ""))
        return {"title": "Reminder", "message": t or "Reminder", "tags": "bell", "priority": "4"}
    if k == "timer":
        lab = str(ev.get("label") or "").strip()
        lab = "" if lab.lower() == "timer" else re.sub(r"\s+", " ", lab)[:80]
        return {"title": "Timer", "message": f"{lab} timer is done" if lab else "Time's up", "tags": "alarm_clock", "priority": "4"}
    if k == "brief":
        return {"title": "Morning brief", "message": "Your morning brief is ready.", "tags": "sunrise", "priority": "3"}
    return None


def should_send(mode: str, idle: float | None, is_locked: bool | None) -> bool:
    if mode == "always":
        return True
    if mode != "away":
        return False
    if is_locked:
        return True
    return idle is None or idle >= AWAY_AFTER


def _allowed(now: float) -> bool:
    with _LOCK:
        _STATE["sent"] = [t for t in _STATE["sent"] if now - t < 3600]
        if len(_STATE["sent"]) >= MAX_PER_HOUR:
            return False
        _STATE["sent"].append(now)
        return True


def send(url: str, p: dict[str, Any], token: str = "", timeout: float = 10, opener: Any = None) -> tuple[bool, str]:
    h = {"Title": "Atelier: " + p["title"], "Tags": p.get("tags", ""), "Priority": p.get("priority", "3"),
         "Content-Type": "text/plain; charset=utf-8"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(check_url(url), data=p["message"].encode("utf-8"), headers=h, method="POST")
    op = opener or urllib.request.build_opener()
    err = ""
    for _ in range(2):
        try:
            with op.open(req, timeout=timeout) as r:
                if 200 <= r.status < 300:
                    return True, ""
                err = f"HTTP {r.status}"
        except urllib.error.HTTPError as e:
            err = f"HTTP {e.code}"
            if 400 <= e.code < 500:
                break
        except (urllib.error.URLError, OSError) as e:
            err = str(getattr(e, "reason", e))[:120]
        time.sleep(1.5)
    return False, err or "failed"


def _record(ok: bool, err: str, kind: str) -> None:
    _STATE["last"] = {"ts": time.time(), "ok": ok, "error": err, "kind": kind}


def on_event(ev: dict[str, Any]) -> None:
    """Scheduler hub listener. Returns fast; the network call runs on its own thread."""
    if ev.get("type") not in ("reminder", "timer", "brief"):
        return
    c = desk.cfg()
    url = desk.secret("push_url")
    if not url or c.get("push_mode", "off") == "off":
        return
    p = payload(ev, c.get("push_kinds") or [])
    if p is None or not should_send(c["push_mode"], desk.idle_seconds(), desk.locked()) or not _allowed(time.time()):
        return
    tok = desk.secret("push_token")
    threading.Thread(target=lambda: _record(*send(url, p, tok), ev["type"]), daemon=True, name="atelier-push").start()


def attach() -> None:
    if _STATE["attached"]:
        return
    import atelier_scheduler

    atelier_scheduler.hub.listen(on_event)
    _STATE["attached"] = True


def status() -> dict[str, Any]:
    c = desk.cfg()
    url = desk.secret("push_url")
    return {"configured": bool(url), "url_hint": hint(url), "mode": c.get("push_mode", "off"), "kinds": c.get("push_kinds"),
            "has_token": bool(desk.secret("push_token")), "last": _STATE["last"]}


def test() -> dict[str, Any]:
    url = desk.secret("push_url")
    if not url:
        return {"ok": False, "error": "Save a topic URL first."}
    ok, err = send(url, {"title": "Test", "message": "Push from Atelier works.", "tags": "white_check_mark", "priority": "3"},
                   desk.secret("push_token"))
    _record(ok, err, "test")
    return {"ok": ok, "error": err}
