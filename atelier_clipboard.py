"""Clipboard history (#53) and selection grab (#52). Local SQLite only; text only.

Skipped on purpose: anything a password manager marks private (ExcludeClipboardContentFromMonitorProcessing,
CanIncludeInClipboardHistory = 0, Clipboard Viewer Ignore), copies from private/banking windows or excluded apps,
things that look like passwords or keys, and text over the size cap.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import os
import re
import sqlite3
import threading
import time
from typing import Any

import atelier_desk as desk
from atelier_tools import _i, _s, tool

EXCLUDE_FORMATS = ("ExcludeClipboardContentFromMonitorProcessing", "Clipboard Viewer Ignore")
HISTORY_FORMAT = "CanIncludeInClipboardHistory"
_KEY_RE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:sk|pk|rk)-[A-Za-z0-9_\-]{16,}|\bgh[pousr]_[A-Za-z0-9]{20,}|"
                     r"\bAKIA[0-9A-Z]{16}\b|\bxox[abpr]-[A-Za-z0-9-]{10,}|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.|"
                     r"\bAIza[0-9A-Za-z_\-]{30,}")
_SUPPRESS = {"until": 0.0}
_SCHEMA = """
CREATE TABLE IF NOT EXISTS desk_clips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    text TEXT NOT NULL,
    app TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL DEFAULT 0,
    hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS desk_clips_ts ON desk_clips(ts);
CREATE INDEX IF NOT EXISTS desk_clips_hash ON desk_clips(hash);
"""


def ensure(c: sqlite3.Connection) -> None:
    c.executescript(_SCHEMA)


def looks_secret(text: str) -> bool:
    t = text.strip()
    if _KEY_RE.search(t):
        return True
    if re.search(r"\s", t) or not 10 <= len(t) <= 128 or re.match(r"(?i)https?://|www\.|[a-z]:\\|/|10\.\d{4,}/", t):
        return False
    classes = sum(bool(re.search(p, t)) for p in (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))
    if classes >= 4 and not re.search(r"[a-z]{4,}|[A-Z]{4,}", t):
        return True
    return len(t) >= 20 and classes >= 3 and not re.search(r"[A-Za-z]{5,}", t)


def should_store(text: str, formats: dict[str, Any] | None, app: str = "", c: dict[str, Any] | None = None,
                 title: str = "") -> tuple[bool, str]:
    """(store?, reason). `formats` maps clipboard format names present to their data (bytes) or True."""
    c = c or desk.cfg()
    f = formats or {}
    if not c.get("clipboard_history", True):
        return False, "off"
    if any(n in f for n in EXCLUDE_FORMATS):
        return False, "marked private"
    h = f.get(HISTORY_FORMAT)
    if isinstance(h, (bytes, bytearray)) and len(h) >= 4 and int.from_bytes(bytes(h[:4]), "little") == 0:
        return False, "marked private"
    if not (text or "").strip():
        return False, "empty"
    if len(text) > int(c.get("clipboard_max_chars", 20000)):
        return False, "too big"
    a = re.sub(r"\.exe$", "", (app or "").lower())
    if a and a in {re.sub(r"\.exe$", "", x.lower()) for x in c.get("clipboard_exclude_apps") or []}:
        return False, "excluded app"
    if desk.private(app, title):
        return False, "private window"
    if looks_secret(text):
        return False, "looks like a password or key"
    return True, ""


def _hash(t: str) -> str:
    return hashlib.sha1(t.encode("utf-8", "replace")).hexdigest()


def add(c: sqlite3.Connection, text: str, app: str = "", now: float | None = None) -> int | None:
    ensure(c)
    now = now or time.time()
    h = _hash(text)
    last = c.execute("SELECT id, hash FROM desk_clips ORDER BY ts DESC, id DESC LIMIT 1").fetchone()
    if last and last["hash"] == h:
        c.execute("UPDATE desk_clips SET ts = ? WHERE id = ?", (now, last["id"]))
        return int(last["id"])
    c.execute("DELETE FROM desk_clips WHERE hash = ?", (h,))
    cur = c.execute("INSERT INTO desk_clips (ts, text, app, size, hash) VALUES (?, ?, ?, ?, ?)", (now, text, app[:80], len(text), h))
    prune(c, now=now)
    return cur.lastrowid


def prune(c: sqlite3.Connection, cfg: dict[str, Any] | None = None, now: float | None = None) -> None:
    cfg = cfg or desk.cfg()
    now = now or time.time()
    c.execute("DELETE FROM desk_clips WHERE ts < ?", (now - 86400 * int(cfg.get("clipboard_days", 30)),))
    c.execute("DELETE FROM desk_clips WHERE id NOT IN (SELECT id FROM desk_clips ORDER BY ts DESC, id DESC LIMIT ?)",
              (int(cfg.get("clipboard_max_items", 500)),))


def _ago(ts: float, now: float) -> str:
    s = max(0, int(now - ts))
    if s < 60:
        return "just now"
    if s < 3600:
        return f"{s // 60} min ago"
    if s < 86400:
        return f"{s // 3600} h ago"
    return dt.datetime.fromtimestamp(ts).strftime("%b %d")


def search(c: sqlite3.Connection, q: str = "", n: int = 50) -> list[dict[str, Any]]:
    ensure(c)
    n = max(1, min(int(n or 50), 200))
    words = [w for w in re.findall(r"\S+", q or "")][:6]
    sql, args = "SELECT id, ts, text, app, size FROM desk_clips", []
    if words:
        sql += " WHERE " + " AND ".join("(text LIKE ? ESCAPE '\\' OR app LIKE ? ESCAPE '\\')" for _ in words)
        for w in words:
            p = "%" + re.sub(r"([%_\\])", r"\\\1", w) + "%"
            args += [p, p]
    rows = c.execute(sql + " ORDER BY ts DESC, id DESC LIMIT ?", (*args, n)).fetchall()
    now = time.time()
    return [{"id": r["id"], "ts": r["ts"], "ago": _ago(r["ts"], now), "text": r["text"][:4000], "app": r["app"], "size": r["size"]}
            for r in rows]


def get(c: sqlite3.Connection, cid: int) -> str | None:
    ensure(c)
    r = c.execute("SELECT text FROM desk_clips WHERE id = ?", (cid,)).fetchone()
    return r["text"] if r else None


def delete(c: sqlite3.Connection, cid: int) -> bool:
    ensure(c)
    return c.execute("DELETE FROM desk_clips WHERE id = ?", (cid,)).rowcount > 0


def clear(c: sqlite3.Connection) -> int:
    ensure(c)
    return c.execute("DELETE FROM desk_clips").rowcount


def copy_back(cid: int) -> dict[str, Any]:
    import atelier_pc as pc

    with desk.opened() as c:
        t = get(c, cid)
    if t is None:
        return {"ok": False, "error": "that clip is gone"}
    if not pc.win():
        return {"ok": False, "error": "copying needs Windows", "text": t}
    try:
        pc.W.clip_set(t)
    except OSError:
        return {"ok": False, "error": "Clipboard busy"}
    return {"ok": True, "close": True, "copied": len(t)}


def set_text(text: str) -> dict[str, Any]:
    """The palette's Copy button (the user's own click), for when the web clipboard API is blocked."""
    import atelier_pc as pc

    if not text:
        return {"ok": False, "error": "nothing to copy"}
    if not pc.win():
        return {"ok": False, "error": "copying needs Windows"}
    pc.W.clip_set(text[:100000])
    return {"ok": True}


@tool("clipboard_history", "Search what the user copied recently on this PC (local clipboard history; private copies are "
      "never kept). Runs immediately.", {"query": _s("Words to look for (blank = most recent)"), "n": _i("Max items (default 8)")})
def t_clipboard_history(conn, query: str = "", n: int = 8) -> dict:
    with desk.opened() as c:
        rows = search(c, query, max(1, min(n, 20)))
    if not rows:
        return {"result": "nothing in clipboard history" + (" matches" if query else ""), "summary": "0 clips"}
    return {"result": [{"copied": r["ago"], "from": r["app"], "text": r["text"][:600]} for r in rows],
            "summary": f"{len(rows)} clips"}


# ---------------------------------------------------------------------------
# Win32: format check, watcher, selection grab
# ---------------------------------------------------------------------------
class _Clip:
    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes as w

        self.c = ctypes
        u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.u, self.k = u, k

        def p(f, res, *args):
            f.restype, f.argtypes = res, args

        p(u.GetClipboardSequenceNumber, w.DWORD)
        p(u.RegisterClipboardFormatW, w.UINT, w.LPCWSTR)
        p(u.IsClipboardFormatAvailable, w.BOOL, w.UINT)
        p(u.OpenClipboard, w.BOOL, w.HWND)
        p(u.CloseClipboard, w.BOOL)
        p(u.GetClipboardData, w.HANDLE, w.UINT)
        p(u.GetClipboardOwner, w.HWND)
        p(u.GetAsyncKeyState, ctypes.c_short, ctypes.c_int)
        p(u.keybd_event, None, w.BYTE, w.BYTE, w.DWORD, ctypes.c_size_t)
        p(k.GlobalLock, w.LPVOID, w.HGLOBAL)
        p(k.GlobalUnlock, w.BOOL, w.HGLOBAL)
        p(k.GlobalSize, ctypes.c_size_t, w.HGLOBAL)
        self.fmt = {n: u.RegisterClipboardFormatW(n) for n in (*EXCLUDE_FORMATS, HISTORY_FORMAT)}

    def seq(self) -> int:
        return int(self.u.GetClipboardSequenceNumber())

    def formats(self) -> dict[str, Any]:
        out: dict[str, Any] = {n: True for n in EXCLUDE_FORMATS if self.fmt[n] and self.u.IsClipboardFormatAvailable(self.fmt[n])}
        f = self.fmt[HISTORY_FORMAT]
        if f and self.u.IsClipboardFormatAvailable(f):
            out[HISTORY_FORMAT] = b"\0\0\0\0"
            if self.u.OpenClipboard(None):
                try:
                    h = self.u.GetClipboardData(f)
                    ptr = self.k.GlobalLock(h) if h else None
                    if ptr:
                        try:
                            out[HISTORY_FORMAT] = self.c.string_at(ptr, min(4, self.k.GlobalSize(h)))
                        finally:
                            self.k.GlobalUnlock(h)
                finally:
                    self.u.CloseClipboard()
        return out

    def owner_app(self) -> str:
        import atelier_pc as pc

        h = self.u.GetClipboardOwner()
        w = pc.win()
        if not w:
            return ""
        try:
            return w.info(h)["process"] if h else (w.info(w.foreground())["process"] if w.foreground() else "")
        except Exception:
            return ""

    def keys_up(self, timeout: float = 1.0) -> None:
        end = time.time() + timeout
        while time.time() < end and any(self.u.GetAsyncKeyState(v) & 0x8000 for v in (0x5B, 0x5C, 0x12, 0x10, 0x11)):
            time.sleep(0.02)

    def ctrl_c(self) -> None:
        for v in (0x5B, 0x5C, 0x12, 0x10):
            self.u.keybd_event(v, 0, 2, 0)
        self.u.keybd_event(0x11, 0, 0, 0)
        self.u.keybd_event(0x43, 0, 0, 0)
        self.u.keybd_event(0x43, 0, 2, 0)
        self.u.keybd_event(0x11, 0, 2, 0)


_C: Any = None


def _clip() -> Any:
    global _C
    if _C is None and os.name == "nt":
        try:
            _C = _Clip()
        except Exception:
            _C = False
    return _C or None


def capture_now(cl: Any = None) -> str:
    """Read the clipboard once and store it if allowed. Returns the skip reason ('' when stored)."""
    import atelier_pc as pc

    cl = cl or _clip()
    if not cl or not pc.win() or time.time() < _SUPPRESS["until"]:
        return "unavailable"
    fm = cl.formats()
    try:
        text = pc.W.clip_get() or ""
    except OSError:
        text = ""
    app = cl.owner_app()
    fg = pc.active_info()
    ok, why = should_store(text, fm, app, title=fg.get("title", "") if fg else "")
    if ok:
        with desk.opened() as c:
            add(c, text, app)
    return why


class Watcher(threading.Thread):
    def __init__(self, poll: float = 0.7) -> None:
        super().__init__(daemon=True, name="atelier-clipboard")
        self.poll, self.stop_ev = poll, threading.Event()

    def run(self) -> None:
        cl = _clip()
        if not cl:
            return
        last = cl.seq()
        while not self.stop_ev.wait(self.poll):
            try:
                s = cl.seq()
                if s != last:
                    last = s
                    if desk.cfg().get("clipboard_history", True):
                        time.sleep(0.15)
                        capture_now(cl)
            except Exception as exc:
                print(f"[clipboard] {exc}")

    def stop(self) -> None:
        self.stop_ev.set()


def grab_selection() -> tuple[str, str]:
    """(selected text, app). UI Automation first (no clipboard touch), then a Ctrl+C that restores the old text."""
    import atelier_pc as pc

    fg = pc.active_info()
    app = fg.get("process", "") if fg else ""
    try:
        import atelier_uia

        t = atelier_uia.selected_text()
        if t.strip():
            return t, app
    except Exception:
        pass
    cl = _clip()
    if not cl or not pc.win():
        return "", app
    try:
        old = pc.W.clip_get() if pc.W else ""
    except OSError:
        old = ""
    _SUPPRESS["until"] = time.time() + 2.0
    before = cl.seq()
    cl.keys_up()
    cl.ctrl_c()
    end = time.time() + 0.6
    while time.time() < end and cl.seq() == before:
        time.sleep(0.02)
    if cl.seq() == before:
        return "", app
    time.sleep(0.05)
    try:
        text = pc.W.clip_get() or ""
    except OSError:
        text = ""
    if old:
        try:
            pc.W.clip_set(old)
        except OSError:
            pass
    _SUPPRESS["until"] = time.time() + 1.0
    return text, app
