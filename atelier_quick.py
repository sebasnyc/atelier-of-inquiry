"""Quick Tools wheel: hold Alt+Q (over a game or anywhere) for a ring of seven tools.

Each tool shows READY or why it can't run. Point toward one and let go to fire it, or press 1-7 while the
wheel is up; Esc or letting go in the middle does nothing. The window never takes focus, so a game keeps
its input. Tool rules are plain Python (tested anywhere); the wheel itself needs PySide6 on Windows.
"""

from __future__ import annotations

import math
import os
from typing import Any, Callable

READY = "READY"


class Ctx:
    """Everything the tools need from the app. The desktop app fills these in; tests use fakes."""

    is_windows: bool = os.name == "nt"
    orb_visible: Callable[[], bool] = staticmethod(lambda: True)
    peek_on: Callable[[], bool] = staticmethod(lambda: False)
    quiet_on: Callable[[], bool] = staticmethod(lambda: False)
    game_on: Callable[[], bool] = staticmethod(lambda: False)
    gamebar_on: Callable[[], bool | None] = staticmethod(lambda: None)
    media_playing: Callable[[], bool | None] = staticmethod(lambda: None)
    send_keys: Callable[[list[int]], None] = staticmethod(lambda keys: None)
    media_key: Callable[[str], None] = staticmethod(lambda name: None)
    set_quiet: Callable[[bool], None] = staticmethod(lambda on: None)
    hide_orb: Callable[[], None] = staticmethod(lambda: None)
    show_orb: Callable[[], None] = staticmethod(lambda: None)
    set_peek: Callable[[bool], None] = staticmethod(lambda on: None)
    start_timer: Callable[[int, str], None] = staticmethod(lambda secs, label: None)


VK_LWIN, VK_MENU, VK_G = 0x5B, 0x12, 0x47


def _clip_status(c: Ctx) -> str:
    if not c.is_windows:
        return "WINDOWS ONLY"
    if c.gamebar_on() is False:
        return "GAME BAR CAPTURE OFF"
    return READY


def _clip_run(c: Ctx) -> str:
    c.send_keys([VK_LWIN, VK_MENU, VK_G])
    return "Clipped the last moments (Game Bar)."


def _media_status(c: Ctx) -> str:
    if not c.is_windows:
        return "WINDOWS ONLY"
    return "NOTHING PLAYING" if c.media_playing() is False else READY


def _toggle(c: Ctx, what: str) -> str:
    if what == "quiet":
        on = not c.quiet_on()
        c.set_quiet(on)
        return "Quiet for an hour." if on else "Talking again."
    on = not c.peek_on()
    c.set_peek(on)
    return "Peek on: your talk key calls me." if on else "Peek off."


TOOLS: list[dict[str, Any]] = [
    {"id": "clip", "name": "Clip that", "status": _clip_status, "run": _clip_run},
    {"id": "skip", "name": "Skip song", "status": _media_status,
     "run": lambda c: (c.media_key("next"), "Skipped.")[1]},
    {"id": "pause", "name": "Pause music", "status": lambda c: READY if c.is_windows else "WINDOWS ONLY",
     "run": lambda c: (c.media_key("play_pause"), "Play/pause.")[1]},
    {"id": "quiet", "name": "Quiet", "status": lambda c: "ON" if c.quiet_on() else READY, "run": lambda c: _toggle(c, "quiet")},
    {"id": "hide", "name": "Hide", "status": lambda c: READY if c.orb_visible() else "HIDDEN · SHOW",
     "run": lambda c: (c.hide_orb(), "Hidden.")[1] if c.orb_visible() else (c.show_orb(), "Here.")[1]},
    {"id": "peek", "name": "Peek", "status": lambda c: "ON" if c.peek_on() else READY, "run": lambda c: _toggle(c, "peek")},
    {"id": "break", "name": "5-min break", "status": lambda c: READY,
     "run": lambda c: (c.start_timer(300, "break"), "Break timer: 5 minutes.")[1]},
]


def statuses(c: Ctx) -> list[dict[str, str]]:
    out = []
    for i, t in enumerate(TOOLS):
        try:
            st = t["status"](c)
        except Exception:
            st = "UNAVAILABLE"
        out.append({"id": t["id"], "name": t["name"], "key": str(i + 1), "status": st})
    return out


def runnable(status: str) -> bool:
    return status in (READY, "ON") or status.endswith("· SHOW")


def fire(c: Ctx, index: int) -> str:
    if not 0 <= index < len(TOOLS):
        return ""
    t = TOOLS[index]
    st = statuses(c)[index]["status"]
    if not runnable(st):
        return f"{t['name']}: {st.lower()}."
    try:
        return t["run"](c) or t["name"]
    except Exception as exc:
        return f"{t['name']} failed: {str(exc)[:60]}"


def pick_index(dx: float, dy: float, n: int = len(TOOLS), dead: float = 36) -> int | None:
    """Slot under a pointer offset from the wheel centre (slot 0 at the top, clockwise); None in the middle."""
    if math.hypot(dx, dy) < dead or n <= 0:
        return None
    ang = (math.degrees(math.atan2(dx, -dy)) + 360) % 360
    return int(((ang + 180 / n) % 360) // (360 / n))


def gamebar_capture_on() -> bool | None:
    if os.name != "nt":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\GameDVR") as k:
            return bool(winreg.QueryValueEx(k, "AppCaptureEnabled")[0])
    except OSError:
        return None


def send_combo(keys: list[int]) -> None:
    if os.name != "nt":
        return
    import ctypes

    u = ctypes.windll.user32
    for k in keys:
        u.keybd_event(k, 0, 0, 0)
    for k in reversed(keys):
        u.keybd_event(k, 0, 2, 0)


# ---------------------------------------------------------------------------
# The wheel window (PySide6, Windows)
# ---------------------------------------------------------------------------
def make_wheel(ctx: Ctx, key_down: Callable[[int], bool], hotkey_vks: tuple[int, ...]):
    from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
    from PySide6.QtGui import QColor, QCursor, QFont, QGuiApplication, QPainter, QPen
    from PySide6.QtWidgets import QWidget

    class Wheel(QWidget):
        SIZE = 420

        def __init__(self) -> None:
            flags = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                     | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus)
            super().__init__(None, flags)
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            self.resize(self.SIZE, self.SIZE)
            self.items: list[dict[str, str]] = []
            self.sel: int | None = None
            self.note = ""
            self.timer = QTimer(self, interval=30)
            self.timer.timeout.connect(self._poll)
            self.hide_t = QTimer(self, singleShot=True, interval=900)
            self.hide_t.timeout.connect(self.hide)
            self.down: set[int] = set()

        def open(self) -> None:
            if self.isVisible() and self.timer.isActive():
                return
            self.items = statuses(ctx)
            self.sel, self.note = None, ""
            scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            g = scr.geometry()
            self.move(g.x() + (g.width() - self.SIZE) // 2, g.y() + (g.height() - self.SIZE) // 2)
            self.down = {vk for vk in range(0x31, 0x38) if key_down(vk)}
            self.hide_t.stop()
            self.show()
            self.raise_()
            self.timer.start()

        def _finish(self, idx: int | None) -> None:
            self.timer.stop()
            if idx is None:
                self.hide()
                return
            self.sel = idx
            self.note = fire(ctx, idx)
            self.items = statuses(ctx)
            self.update()
            self.hide_t.start()

        def _poll(self) -> None:
            if key_down(0x1B):  # Esc
                self._finish(None)
                return
            for i in range(len(TOOLS)):
                vk = 0x31 + i
                if key_down(vk):
                    if vk not in self.down:
                        self._finish(i)
                        return
                else:
                    self.down.discard(vk)
            c = self.geometry().center()
            p = QCursor.pos()
            s = pick_index(p.x() - c.x(), p.y() - c.y())
            if s != self.sel:
                self.sel = s
                self.update()
            if not all(key_down(vk) for vk in hotkey_vks):
                self._finish(self.sel)

        def paintEvent(self, _e) -> None:
            qp = QPainter(self)
            qp.setRenderHint(QPainter.RenderHint.Antialiasing)
            W = self.SIZE
            cx = cy = W / 2
            n = len(self.items) or 1
            qp.setPen(Qt.PenStyle.NoPen)
            qp.setBrush(QColor(14, 10, 22, 205))
            qp.drawEllipse(QPointF(cx, cy), W / 2 - 4, W / 2 - 4)
            qp.setBrush(QColor(30, 22, 44, 230))
            qp.drawEllipse(QPointF(cx, cy), 54, 54)
            f = QFont("Segoe UI", 9)
            for i, it in enumerate(self.items):
                a = math.radians(i * 360 / n)
                x, y = cx + math.sin(a) * 140, cy - math.cos(a) * 140
                ok = runnable(it["status"])
                if i == self.sel:
                    qp.setBrush(QColor(176, 138, 230, 120))
                    qp.drawEllipse(QPointF(x, y), 50, 50)
                f.setPointSize(10)
                f.setBold(True)
                qp.setFont(f)
                qp.setPen(QColor(241, 232, 247) if ok else QColor(150, 140, 160))
                qp.drawText(QRectF(x - 60, y - 24, 120, 20), Qt.AlignmentFlag.AlignCenter, f"{it['key']}  {it['name']}")
                f.setPointSize(8)
                f.setBold(False)
                qp.setFont(f)
                qp.setPen(QColor(139, 201, 176) if ok else QColor(238, 160, 120))
                qp.drawText(QRectF(x - 70, y - 2, 140, 18), Qt.AlignmentFlag.AlignCenter, it["status"])
                qp.setPen(Qt.PenStyle.NoPen)
            qp.setPen(QPen(QColor(238, 208, 148)))
            f.setPointSize(9)
            qp.setFont(f)
            qp.drawText(QRectF(cx - 52, cy - 40, 104, 80), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                        self.note or "let go to fire\n1–7 · Esc")
            qp.end()

    return Wheel()


def vk_for(spec: str) -> tuple[int, ...]:
    """Virtual keys that must stay held for a hotkey like 'Alt+Q'."""
    mods = {"alt": 0x12, "ctrl": 0x11, "control": 0x11, "shift": 0x10, "win": 0x5B}
    out = []
    for p in [x.strip().lower() for x in (spec or "").split("+") if x.strip()]:
        if p in mods:
            out.append(mods[p])
        elif len(p) == 1 and p.isalnum():
            out.append(ord(p.upper()))
        elif p == "space":
            out.append(0x20)
        elif p.startswith("f") and p[1:].isdigit():
            out.append(0x6F + int(p[1:]))
    return tuple(out)
