"""A.T.E.L.I.E.R. screen context: one-time, on-demand capture of the active window for a vision model. Nothing is stored."""

from __future__ import annotations

import asyncio
import importlib
import re
import struct
import threading
import zlib
from typing import Any, Callable

import atelier_brain as brain
import atelier_pc as pc
import atelier_scheduler as sched
from atelier_tools import _s, tool

MAX_SIDE = 1600
HOTKEY = "Win+Alt+S"
NO_VISION = ("To look at the screen I need a vision-capable brain model (e.g. qwen3.5:9b or gemma4); "
             "choose one under Brain in settings.")
ONCE = "One-time capture: the image went only to the brain for this answer and was not saved."
DEFAULT_Q = "What am I looking at? Briefly describe it and point out anything that needs my attention (errors, warnings, questions)."
SENSITIVE = (
    "1password", "bitwarden", "lastpass", "keepass", "keepassxc", "dashlane", "keeper", "nordpass", "proton pass", "roboform",
    "enpass", "credential manager", "password", "passwords", "passcode", "authenticator", "verification code", "sign in", "log in",
    "login", "bank", "banking", "online banking", "credit union", "chase", "wells fargo", "bank of america", "citibank",
    "capital one", "pnc", "td bank", "hsbc", "barclays", "santander", "schwab", "fidelity", "vanguard", "robinhood", "etrade",
    "e*trade", "coinbase", "binance", "kraken", "metamask", "exodus", "ledger live", "paypal", "venmo", "zelle", "cash app",
    "revolut", "credit karma", "brokerage", "crypto wallet",
)


class Unsupported(Exception):
    pass


def cfg() -> dict[str, Any]:
    s = pc.settings()
    extra = s.get("screen_sensitive_keywords")
    kws = list(SENSITIVE) + ([str(x).strip().lower() for x in extra if str(x).strip()] if isinstance(extra, list) else [])
    return {"enabled": s.get("screen_context_enabled", True) is not False, "keywords": kws}


def sensitive(title: str, proc: str = "", kws: list[str] | tuple[str, ...] | None = None) -> str | None:
    t, p = (title or "").lower(), re.sub(r"\.exe$", "", (proc or "").lower())
    for k in kws if kws is not None else cfg()["keywords"]:
        if re.search(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])", t) or (p and p.startswith(k.replace(" ", ""))):
            return k
    return None


# ---------------------------------------------------------------------------
# Capture
# ---------------------------------------------------------------------------
def png(w: int, h: int, bgra: bytes) -> bytes:
    rgb = bytearray(w * h * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = bgra[2::4], bgra[1::4], bgra[0::4]
    st = w * 3
    raw = b"".join(b"\0" + rgb[i * st:(i + 1) * st] for i in range(h))

    def ch(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    return b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(raw, 6)) + ch(b"IEND", b"")


def _qt() -> bytes | None:
    try:
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt, QThread
        from PySide6.QtGui import QGuiApplication
    except ImportError:
        return None
    app = QGuiApplication.instance()
    if app is None or QThread.currentThread() != app.thread() or app.primaryScreen() is None:
        return None
    img = app.primaryScreen().grabWindow(0).toImage()
    if img.isNull():
        return None
    if max(img.width(), img.height()) > MAX_SIDE:
        img = img.scaled(MAX_SIDE, MAX_SIDE, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return bytes(ba.data())


def capture(region: str = "active") -> bytes:
    """PNG of the foreground window ("active") or its monitor ("screen"), long side <= MAX_SIDE. Raises Unsupported."""
    region = "screen" if region == "screen" else "active"
    w = pc.win()
    if w is not None:
        try:
            return png(*w.capture(region, MAX_SIDE))
        except Exception:
            pass
    q = _qt()
    if q:
        return q
    raise Unsupported("screen capture is unsupported here (needs Windows, or the desktop app's UI thread)")


# ---------------------------------------------------------------------------
# Optional OCR via an already-installed Windows Runtime binding (pywinrt / winsdk)
# ---------------------------------------------------------------------------
def _winrt() -> tuple | None:
    for base in ("winrt.windows", "winsdk.windows"):
        try:
            return tuple(importlib.import_module(f"{base}.{m}") for m in ("media.ocr", "storage.streams", "graphics.imaging"))
        except Exception:
            continue
    return None


async def _ocr(data: bytes, ocr, streams, imaging) -> str:
    eng = ocr.OcrEngine.try_create_from_user_profile_languages()
    if eng is None:
        return ""
    s = streams.InMemoryRandomAccessStream()
    wr = streams.DataWriter(s)
    wr.write_bytes(data)
    await wr.store_async()
    wr.detach_stream()
    s.seek(0)
    dec = await imaging.BitmapDecoder.create_async(s)
    bmp = await dec.get_software_bitmap_async()
    return (await eng.recognize_async(bmp)).text or ""


def ocr(data: bytes, timeout: float = 10.0) -> str:
    mods = _winrt()
    if not mods or not data:
        return ""
    out: dict[str, str] = {}

    def run() -> None:
        try:
            out["t"] = asyncio.run(_ocr(data, *mods))
        except Exception:
            pass

    th = threading.Thread(target=run, daemon=True, name="atelier-ocr")
    th.start()
    th.join(timeout)
    return (out.get("t") or "").strip()[:4000]


# ---------------------------------------------------------------------------
# Screen context
# ---------------------------------------------------------------------------
def vision_ok() -> bool:
    f = getattr(brain, "vision_supported", None)
    try:
        return bool(f and f())
    except Exception:
        return False


def precheck(region: str = "active", fg: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Refusal dict when capture isn't allowed right now, else None."""
    c = cfg()
    if not c["enabled"]:
        return {"ok": False, "refused": "disabled", "captured": False,
                "text": "Screen context is turned off (screen_context_enabled). Nothing was captured."}
    fg = pc.active_info() if fg is None else fg
    wins = [fg] if fg else []
    if region == "screen" and pc.win():
        try:
            wins += [x for x in pc.W.windows() if not x.get("minimized")]
        except Exception:
            pass
    for x in wins:
        k = sensitive(x.get("title", ""), x.get("process", ""), c["keywords"])
        if k:
            return {"ok": False, "refused": "sensitive", "captured": False,
                    "text": f"I won't look: a window on screen looks private (matched “{k}”, e.g. a password manager or bank). Nothing was captured."}
    return None


def screen_context(question: str = "", region: str = "active", *, fg: dict[str, Any] | None = None, img: bytes | None = None,
                   capture_now: bool = True) -> dict[str, Any]:
    region = "screen" if region == "screen" else "active"
    fg = pc.active_info() if fg is None else fg
    stop = precheck(region, fg)
    if stop:
        return stop
    title, proc = fg.get("title", ""), fg.get("process", "")
    where = f"Active window: “{title}”" + (f" ({proc})" if proc else "") if title else "No active window title."
    vis = vision_ok()
    if not vis and _winrt() is None:
        return {"ok": True, "vision": False, "captured": False, "title": title, "process": proc, "text": f"{where}\n{NO_VISION}"}
    try:
        if img is None:
            if not capture_now:
                raise Unsupported("the screen wasn't captured")
            img = capture(region)
    except Unsupported as e:
        return {"ok": False, "vision": vis, "captured": False, "title": title, "process": proc,
                "text": f"{where}\nCouldn't capture: {e}." + ("" if vis else f"\n{NO_VISION}")}
    try:
        if vis:
            q = (question or "").strip() or DEFAULT_Q
            prompt = (f"Screenshot of the user's {'screen' if region == 'screen' else 'active window'}"
                      f"{f', titled “{title}”' if title else ''}{f' ({proc})' if proc else ''}.\nQuestion: {q}\n"
                      "Answer from the screenshot in a few sentences; quote exact error text when it matters. "
                      "Never read out passwords, keys, codes or account numbers if any are visible.")
            try:
                ans = str(getattr(brain, "describe_images")(prompt, [img], timeout=120, max_tokens=500)).strip()
            except Exception as e:
                ans = ""
                err = str(e)[:160]
            else:
                err = ""
            if ans:
                return {"ok": True, "vision": True, "captured": True, "one_time": True, "title": title, "process": proc,
                        "text": f"{ans}\n\n({where}. {ONCE})"}
            txt = ocr(img)
            return {"ok": False, "vision": True, "captured": True, "one_time": True, "title": title, "process": proc,
                    "text": f"{where}\nThe vision model didn't answer{f' ({err})' if err else ''}."
                            + (f"\nText on screen:\n{txt}" if txt else "") + f"\n({ONCE})"}
        txt = ocr(img)
        return {"ok": True, "vision": False, "captured": True, "one_time": True, "title": title, "process": proc,
                "text": f"{where}\n" + (f"Text on screen (OCR):\n{txt}\n" if txt else "No readable text found.\n") + f"{NO_VISION}\n({ONCE})"}
    finally:
        img = None


@tool("screen_context", "Look at the user's screen ONCE, right now: captures the active window (or whole screen), sends it to "
      "the vision model with the question, then discards it. Use only when the user asks about what's on their screen. "
      "Refuses on password-manager or banking windows. Runs immediately.",
      {"question": _s("What the user wants to know about their screen"), "region": _s("active (default) | screen", enum=["active", "screen"])})
def t_screen_context(conn, question: str = "", region: str = "active") -> dict:
    r = screen_context(question, region)
    pc.log("screen_context", {"question": question[:120], "region": region}, r.get("ok", False),
           r.get("refused") or ("vision" if r.get("vision") else "no vision") + (", captured once" if r.get("captured") else ""))
    if r.get("refused"):
        return {"result": "error: " + r["text"], "summary": "refused"}
    return {"result": r["text"], "summary": "one-time capture" if r.get("captured") else "window title only"}


def hotkey_spec() -> str:
    return str(pc.settings().get("screen_hotkey") or HOTKEY)


def hotkey_screen_question(question: str = "", *, background: bool = True,
                           publish: Callable[..., Any] | None = None) -> dict[str, Any]:
    """Win+Alt+S: grab the foreground window now (before the orb is shown; fast, no network), then answer off-thread via a
    `say` push. The image lives only in memory and is dropped after the answer (unused if there's no vision model or OCR)."""
    pub = publish or sched.publish
    fg = pc.active_info()
    stop = precheck("active", fg)
    if stop:
        pub("say", stop["text"], speak=True, kind="screen")
        pc.log("screen_hotkey", {}, False, stop["refused"])
        return stop
    try:
        img = capture("active")
    except Unsupported:
        img = None

    def job() -> dict[str, Any]:
        r = screen_context(question or DEFAULT_Q, "active", fg=fg, img=img, capture_now=False)
        head = f"**Screen — {fg.get('title', '')[:60]}**\n\n" if fg.get("title") else ""
        pub("say", head + r["text"], speak=True, kind="screen")
        pc.log("screen_hotkey", {"question": (question or "")[:120]}, r.get("ok", False), "captured once" if r.get("captured") else "")
        return r

    if not background:
        return job()
    pub("state", "", state="thinking")
    threading.Thread(target=job, daemon=True, name="atelier-screen").start()
    return {"ok": True, "status": "thinking", "title": fg.get("title", ""), "captured": img is not None}
