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

    _WHEEL_THEMES = {
        "dark": {
            "disc": (14, 9, 25, 224),
            "hub": (21, 15, 36, 242),
            "gold": (234, 192, 91, 220),
            "gold_soft": (234, 192, 91, 88),
            "spoke": (234, 192, 91, 46),
            "sel": (201, 164, 245, 78),
            "sel_ring": (234, 192, 91, 210),
            "ink": (247, 240, 223, 255),
            "dim": (168, 154, 184, 215),
            "ok": (139, 201, 176, 245),
            "off": (227, 130, 122, 235),
            "hub_ink": (234, 192, 91, 255),
        },
        "ivory": {
            "disc": (250, 246, 238, 236),
            "hub": (242, 236, 223, 248),
            "gold": (140, 100, 20, 215),
            "gold_soft": (140, 100, 20, 82),
            "spoke": (114, 82, 16, 48),
            "sel": (74, 46, 120, 56),
            "sel_ring": (140, 100, 20, 220),
            "ink": (27, 21, 40, 255),
            "dim": (93, 79, 114, 215),
            "ok": (37, 100, 80, 245),
            "off": (154, 56, 70, 240),
            "hub_ink": (51, 36, 110, 255),
        },
        "solarcore": {
            "disc": (34, 17, 38, 228),
            "hub": (43, 22, 48, 244),
            "gold": (244, 193, 82, 225),
            "gold_soft": (244, 193, 82, 92),
            "spoke": (244, 193, 82, 52),
            "sel": (244, 193, 82, 74),
            "sel_ring": (255, 224, 148, 220),
            "ink": (253, 242, 220, 255),
            "dim": (194, 165, 156, 215),
            "ok": (140, 199, 189, 245),
            "off": (232, 124, 100, 240),
            "hub_ink": (244, 193, 82, 255),
        },
    }

    class Wheel(QWidget):
        SIZE = 440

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
            self.theme = "dark"
            self.timer = QTimer(self, interval=30)
            self.timer.timeout.connect(self._poll)
            self.hide_t = QTimer(self, singleShot=True, interval=900)
            self.hide_t.timeout.connect(self.hide)
            self.down: set[int] = set()

        def set_theme(self, theme: str) -> None:
            t = str(theme or "dark").strip().lower()
            self.theme = t if t in _WHEEL_THEMES else "dark"
            if self.isVisible():
                self.update()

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
            pal = _WHEEL_THEMES.get(self.theme, _WHEEL_THEMES["dark"])
            qc = lambda t: QColor(*t)  # noqa: E731
            qp = QPainter(self)
            qp.setRenderHint(QPainter.RenderHint.Antialiasing)
            W = self.SIZE
            cx = cy = W / 2
            R = W / 2 - 10
            n = len(self.items) or 1

            # Outer Maki-e lacquer disc with double antique-gold rim
            qp.setPen(QPen(qc(pal["gold"]), 1.6))
            qp.setBrush(qc(pal["disc"]))
            qp.drawEllipse(QPointF(cx, cy), R, R)
            dash_pen = QPen(qc(pal["gold_soft"]), 1.0, Qt.PenStyle.DashLine)
            qp.setPen(dash_pen)
            qp.setBrush(Qt.BrushStyle.NoBrush)
            qp.drawEllipse(QPointF(cx, cy), R - 13, R - 13)

            # Fine 15° astrolabe ticks
            qp.setPen(QPen(qc(pal["spoke"]), 1.0))
            for deg in range(0, 360, 15):
                ar = math.radians(deg)
                inner = R - (10 if deg % 45 == 0 else 5)
                qp.drawLine(
                    QPointF(cx + math.sin(ar) * inner, cy - math.cos(ar) * inner),
                    QPointF(cx + math.sin(ar) * (R - 1), cy - math.cos(ar) * (R - 1)),
                )

            # Radial spoke hairlines separating tools
            qp.setPen(QPen(qc(pal["spoke"]), 1.0))
            for i in range(n):
                sa = math.radians((i - 0.5) * 360 / n)
                qp.drawLine(
                    QPointF(cx + math.sin(sa) * 66, cy - math.cos(sa) * 66),
                    QPointF(cx + math.sin(sa) * (R - 16), cy - math.cos(sa) * (R - 16)),
                )

            # Selected sector gold pointer arc & soft halo
            if self.sel is not None and 0 <= self.sel < n:
                a_sel = math.radians(self.sel * 360 / n)
                sx, sy = cx + math.sin(a_sel) * 142, cy - math.cos(a_sel) * 142
                qp.setPen(QPen(qc(pal["sel_ring"]), 1.2))
                qp.setBrush(qc(pal["sel"]))
                qp.drawEllipse(QPointF(sx, sy), 52, 52)
                qp.setPen(QPen(qc(pal["gold"]), 1.8))
                qp.drawLine(
                    QPointF(cx + math.sin(a_sel) * 66, cy - math.cos(a_sel) * 66),
                    QPointF(cx + math.sin(a_sel) * 86, cy - math.cos(a_sel) * 86),
                )

            # Tool labels
            f_title = QFont("Hanken Grotesk", 10)
            f_status = QFont("Azeret Mono", 7)
            for i, it in enumerate(self.items):
                a = math.radians(i * 360 / n)
                x, y = cx + math.sin(a) * 142, cy - math.cos(a) * 142
                ok = runnable(it["status"])
                f_title.setPointSize(10)
                f_title.setBold(i == self.sel)
                qp.setFont(f_title)
                qp.setPen(qc(pal["ink"]) if ok else qc(pal["dim"]))
                qp.drawText(QRectF(x - 62, y - 22, 124, 20), Qt.AlignmentFlag.AlignCenter, f"{it['key']}  {it['name']}")
                f_status.setPointSize(7)
                qp.setFont(f_status)
                qp.setPen(qc(pal["ok"]) if ok else qc(pal["off"]))
                qp.drawText(QRectF(x - 70, y - 1, 140, 18), Qt.AlignmentFlag.AlignCenter, it["status"])

            # Inner Maki-e Moon Ring hub
            qp.setPen(QPen(qc(pal["gold"]), 1.4))
            qp.setBrush(qc(pal["hub"]))
            qp.drawEllipse(QPointF(cx, cy), 62, 62)

            if self.note:
                qp.setPen(QPen(qc(pal["hub_ink"])))
                f_title.setPointSize(9)
                f_title.setBold(False)
                qp.setFont(f_title)
                qp.drawText(QRectF(cx - 52, cy - 38, 104, 76), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.note)
            else:
                qp.setPen(QPen(qc(pal["ink"])))
                fk = QFont("Kaisei Tokumin", 16)
                qp.setFont(fk)
                qp.drawText(QRectF(cx - 48, cy - 32, 96, 30), Qt.AlignmentFlag.AlignCenter, "洄游")
                qp.setPen(QPen(qc(pal["hub_ink"])))
                f_status.setPointSize(7)
                qp.setFont(f_status)
                qp.drawText(QRectF(cx - 50, cy + 2, 100, 32), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, "1–7 · ESC\nrelease")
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
