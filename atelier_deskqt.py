"""Desktop wiring for the desk tools (Qt side): the command palette window, the text-actions hotkey, and the clipboard
history / focus ledger watchers. Called once from app.py; everything here is optional and fails soft."""

from __future__ import annotations

from typing import Any, Callable

import atelier_desk as desk

PALETTE_SIZE = (660, 440)
SETTINGS_SIZE = (720, 660)


def install(qapp: Any, base_url: str, bridge: Any, hotkey_cls: Any, page_factory: Callable[[Any], Any],
            bring_front: Callable[[int], None] | None = None) -> dict[str, Any]:
    from PySide6.QtCore import QEvent, Qt, QUrl
    from PySide6.QtGui import QColor, QCursor, QGuiApplication
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QVBoxLayout, QWidget

    class Palette(QWidget):
        def __init__(self) -> None:
            super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
            self.setWindowTitle("Atelier palette")
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            lay = QVBoxLayout(self)
            lay.setContentsMargins(0, 0, 0, 0)
            self.view = QWebEngineView(self)
            self.view.setPage(page_factory(self.view))
            self.view.page().setBackgroundColor(QColor(0, 0, 0, 0))
            self.view.page().windowCloseRequested.connect(self.hide)
            lay.addWidget(self.view)
            self.loaded = False
            self.mode = "palette"

        def place(self, size: tuple[int, int]) -> None:
            scr = QGuiApplication.screenAt(QCursor.pos()) or qapp.primaryScreen()
            g = scr.availableGeometry()
            w, h = min(size[0], g.width() - 40), min(size[1], g.height() - 40)
            self.setGeometry(g.x() + (g.width() - w) // 2, g.y() + max(20, (g.height() - h) // 4), w, h)

        def open(self, mode: str = "palette") -> None:
            self.mode = mode
            self.place(SETTINGS_SIZE if mode == "settings" else PALETTE_SIZE)
            if not self.loaded:
                self.view.setUrl(QUrl(f"{base_url}/palette.html#{mode}"))
                self.loaded = True
            else:
                self.view.page().runJavaScript(f"window.atelierPalette && window.atelierPalette.open({mode!r});")
            self.show()
            self.raise_()
            self.activateWindow()
            self.view.setFocus()
            if bring_front:
                try:
                    bring_front(int(self.winId()))
                except Exception:
                    pass

        def toggle(self, mode: str = "palette") -> None:
            if self.isVisible() and self.isActiveWindow() and self.mode == mode:
                self.hide()
            else:
                self.open(mode)

        def changeEvent(self, ev) -> None:
            super().changeEvent(ev)
            if ev.type() == QEvent.Type.ActivationChange and not self.isActiveWindow() and self.mode != "settings":
                self.hide()

    pal = Palette()
    desk.HOOKS.update(hide=lambda: bridge.call.emit(pal.hide),
                      mode=lambda m="palette": bridge.call.emit(lambda: pal.open(str(m)[:20])))
    if "open" not in desk.HOOKS:
        try:
            import server

            hk = server.DESKTOP_HOOKS.get("open")
            if hk:
                desk.HOOKS["open"] = hk
        except Exception:
            pass
    c = desk.cfg()
    out: dict[str, Any] = {"palette": pal, "hotkeys": [], "taken": []}

    def _text_fire() -> None:  # runs on the hotkey thread: copy the selection before the palette takes focus
        try:
            import atelier_clipboard

            text, app = atelier_clipboard.grab_selection()
        except Exception as exc:
            print(f"[desk] selection: {exc}")
            text, app = "", ""
        desk.set_selection(text, app)
        bridge.call.emit(lambda: pal.open("text"))

    for spec, fn in ((c.get("palette_hotkey") or "", lambda: bridge.call.emit(lambda: pal.toggle("palette"))),
                     (c.get("text_hotkey") or "", _text_fire)):
        if not spec:
            continue
        hk = hotkey_cls(spec, fn)
        if hk.start():
            out["hotkeys"].append(hk)
            qapp.aboutToQuit.connect(hk.stop)
        else:
            out["taken"].append(spec)

    threads = []
    try:
        import atelier_clipboard
        import atelier_focus

        threads = [atelier_clipboard.Watcher(), atelier_focus.Watcher()]
        for t in threads:
            t.start()
            qapp.aboutToQuit.connect(t.stop)
    except Exception as exc:
        print(f"[desk] watchers: {exc}")
    out["threads"] = threads
    try:
        import atelier_push

        atelier_push.attach()
    except Exception as exc:
        print(f"[desk] push: {exc}")
    return out

