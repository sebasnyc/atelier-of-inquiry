"""Native Desktop Companion, Obsidian Studio & System-Tray App for A.T.E.L.I.E.R."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


# --- r2-health: a failed start is never silent, even when an import below breaks ---
_R2 = {"in_main": False}


def _r2_crash(exc: BaseException, where: str) -> None:
    """Write a scrubbed crash report, count the failed start, and tell the user where the report is."""
    path = None
    try:
        import atelier_doctor

        path = atelier_doctor.write_crash(exc, where)
    except Exception:
        try:
            import traceback

            d = ROOT_DIR / "logs"
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"crash-{time.strftime('%Y%m%d-%H%M%S')}.txt"
            path.write_text("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)), encoding="utf-8")
        except Exception:
            path = None
    extra, tell = "", None
    try:
        import atelier_safestart

        st = atelier_safestart.failed(where)
        tell = atelier_safestart.tell_native
        if st.get("offer_rollback"):
            extra = "\n\n" + st["message"] + " Start Atelier again and it will offer to roll back."
    except Exception:
        pass
    msg = f"Atelier couldn't start ({type(exc).__name__}: {str(exc)[:200]})."
    try:
        import atelier_secrets

        msg = atelier_secrets.scrub(msg)
    except Exception:
        pass
    msg += f"\n\nA crash report was saved to:\n{path}" if path else ""
    msg += "\n\nOpen Doctor (Settings → Health) and press Copy for Claude to get help." + extra
    if tell:
        tell("Atelier", msg)
    else:
        print(msg, file=sys.stderr)


def _r2_hook(t, v, tb) -> None:  # type: ignore[no-untyped-def]
    if issubclass(t, KeyboardInterrupt):
        sys.__excepthook__(t, v, tb)
        return
    if not _R2["in_main"]:
        _r2_crash(v, "import")
    else:
        try:
            import atelier_doctor

            atelier_doctor.log_error("unhandled: " + repr(v))
        except Exception:
            pass
    sys.__excepthook__(t, v, tb)


sys.excepthook = _r2_hook


def _r2_safe_start(args: Any) -> None:
    """Count this start; after two failed starts of a new version, offer to go back to the last one that worked."""
    try:
        import atelier_safestart as ss
    except Exception:
        return
    st = ss.begin()
    if st.get("offer_rollback") and ss.ask_rollback_native(st):
        res = ss.rollback()
        ss.tell_native("Atelier", res.get("message", ""))
        if res.get("ok"):
            subprocess.Popen([sys.executable, *sys.argv], cwd=str(ROOT_DIR))
            raise SystemExit(0)
    if ss.updates_on_hold():
        args.no_auto_update = True
# --- end r2-health ---

import atelier_brain  # noqa: E402
import atelier_scheduler  # noqa: E402
import db  # noqa: E402
import jarvis_engine  # noqa: E402
import server  # noqa: E402
import updater  # noqa: E402
import version  # noqa: E402

ICON_PATH = db.STATIC_DIR / "art" / "atelier_icon.ico"
IPC_SERVER_NAME = "ATELIER_Companion_IPC_v1"


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def _pick_free_port(host: str, preferred: int) -> int:
    if not _port_open(host, preferred):
        return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def _ps_quote(value: str) -> str:
    return value.replace("'", "''")


def install_desktop_shortcut() -> Path:
    fallback_desktop = Path.home() / "Desktop"
    if db.IS_FROZEN:
        target = str(Path(sys.executable).resolve())
        args = ""
        workdir = str(Path(sys.executable).resolve().parent)
    else:
        target = "wscript.exe"
        vbs_launcher = ROOT_DIR / "Atelier.vbs"
        args = f'"{_ps_quote(str(vbs_launcher))}"'
        workdir = str(ROOT_DIR)

    ps_script = (
        "$desktop = [Environment]::GetFolderPath('Desktop'); "
        f"if (-not $desktop) {{ $desktop = '{_ps_quote(str(fallback_desktop))}' }}; "
        "$shortcutPath = Join-Path $desktop 'A.T.E.L.I.E.R..lnk'; "
        "$ws = New-Object -ComObject WScript.Shell; "
        "$s = $ws.CreateShortcut($shortcutPath); "
        f"$s.TargetPath = '{_ps_quote(target)}'; "
        f"$s.Arguments = '{args}'; "
        f"$s.WorkingDirectory = '{_ps_quote(workdir)}'; "
        f"$s.IconLocation = '{_ps_quote(str(ICON_PATH))}'; "
        "$s.Description = 'A.T.E.L.I.E.R. — Desktop Companion & Research Library'; "
        "$s.Save(); "
        "Write-Output $shortcutPath"
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_script],
        check=True,
        capture_output=True,
        text=True,
    )
    out = proc.stdout.strip()
    return Path(out) if out else (fallback_desktop / "A.T.E.L.I.E.R..lnk")


def _run_package_verification() -> int:
    """Smoke-test DB init, bundled knowledge hydration, static assets, and local HTTP API."""
    db.init_db()
    with db.get_connection() as conn:
        paper_cnt = int(conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0])
        jarvis_engine.ensure_default_vault(conn)
    bundled_site = db.BUNDLE_DIR / "site"
    if paper_cnt == 0 and (bundled_site / "knowledge_bundle.json.gz").is_file():
        updater.sync_knowledge_from_website(local_site_dir=bundled_site, force=True)

    port = _pick_free_port("127.0.0.1", 18765)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), server.PaperDBHandler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/", timeout=5) as r1:
            assert r1.status == 200, f"Unexpected HTTP status {r1.status}"
        with opener.open(f"http://127.0.0.1:{port}/api/stats", timeout=5) as r2:
            assert r2.status == 200
            stats = json.loads(r2.read().decode("utf-8"))
        with opener.open(f"http://127.0.0.1:{port}/api/companion/briefing", timeout=5) as r3:
            assert r3.status == 200
            briefing = json.loads(r3.read().decode("utf-8"))
        print(
            json.dumps(
                {
                    "status": "ok",
                    "version": version.__version__,
                    "frozen": db.IS_FROZEN,
                    "total_papers": stats.get("total_papers"),
                    "chunk_count": briefing.get("update", {}).get("chunk_count"),
                }
            )
        )
        return 0
    finally:
        httpd.shutdown()
        httpd.server_close()


def _notify_running_instance(url_hash: str) -> bool:
    """Wake an existing single-instance Qt companion via QLocalSocket (without creating QCoreApplication)."""
    try:
        from PySide6.QtNetwork import QLocalSocket

        sock = QLocalSocket()
        sock.connectToServer(IPC_SERVER_NAME)
        if not sock.waitForConnected(250):
            return False
        payload = f"OPEN:{url_hash}\n".encode("utf-8")
        sock.write(payload)
        sock.flush()
        sock.waitForBytesWritten(300)
        sock.disconnectFromServer()
        return True
    except Exception:
        return False


_THEME_PALETTES = {
    "dark": {
        "dark_mode": 1,
        "caption": 0x0014070B,  # BGR for #0B0714
        "border": 0x005BC0EA,   # BGR for #EAC05B
        "bg": "#0b0714",
        "menu_bg": "#120b20",
        "menu_border": "rgba(234, 192, 91, 0.58)",
        "menu_fg": "#f7f0df",
        "menu_muted": "#a89ab8",
        "menu_hover_bg": "rgba(201, 164, 245, 0.16)",
        "menu_hover_fg": "#f6d98a",
        "menu_sep": "rgba(234, 192, 91, 0.24)",
    },
    "ivory": {
        "dark_mode": 0,
        "caption": 0x00DFECF2,  # BGR for #F2ECDF
        "border": 0x0014648C,   # BGR for #8C6414
        "bg": "#f2ecdf",
        "menu_bg": "#faf6ee",
        "menu_border": "rgba(140, 100, 20, 0.45)",
        "menu_fg": "#1b1528",
        "menu_muted": "#5d4f72",
        "menu_hover_bg": "rgba(74, 46, 120, 0.11)",
        "menu_hover_fg": "#331d59",
        "menu_sep": "rgba(114, 82, 16, 0.24)",
    },
    "solarcore": {
        "dark_mode": 1,
        "caption": 0x0022101E,  # BGR for #1E1022
        "border": 0x0052C1F4,   # BGR for #F4C152
        "bg": "#1e1022",
        "menu_bg": "#241229",
        "menu_border": "rgba(244, 193, 82, 0.58)",
        "menu_fg": "#fdf2dc",
        "menu_muted": "#c2a59c",
        "menu_hover_bg": "rgba(244, 193, 82, 0.16)",
        "menu_hover_fg": "#ffe094",
        "menu_sep": "rgba(244, 193, 82, 0.28)",
    },
}


def _norm_theme(raw: str | None) -> str:
    t = str(raw or "dark").strip().strip('"').lower()
    if t in ("ivory", "light", "linen", "gesso"):
        return "ivory"
    if t in ("solarcore", "dusk", "amber", "solar"):
        return "solarcore"
    return "dark"


def _menu_qss(theme: str) -> str:
    p = _THEME_PALETTES[_norm_theme(theme)]
    return f"""
    QMenu {{
        background-color: {p['menu_bg']};
        color: {p['menu_fg']};
        border: 1px solid {p['menu_border']};
        border-radius: 8px;
        padding: 6px;
        font-family: "Hanken Grotesk", "Segoe UI Variable Text", "Segoe UI", sans-serif;
        font-size: 13px;
    }}
    QMenu::item {{
        padding: 5px 22px 5px 12px;
        border-radius: 5px;
        color: {p['menu_fg']};
    }}
    QMenu::item:selected {{
        background-color: {p['menu_hover_bg']};
        color: {p['menu_hover_fg']};
    }}
    QMenu::item:disabled {{
        color: {p['menu_muted']};
    }}
    QMenu::separator {{
        height: 1px;
        background: {p['menu_sep']};
        margin: 4px 10px;
    }}
    """


def _set_dark_titlebar(hwnd: int, theme: str = "dark") -> None:
    if os.name != "nt" or not hwnd:
        return
    try:
        from ctypes import wintypes

        p = _THEME_PALETTES[_norm_theme(theme)]
        dm = ctypes.c_int(p["dark_mode"])
        dwm = ctypes.windll.dwmapi
        dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), 20, ctypes.byref(dm), ctypes.sizeof(dm))
        cap = ctypes.c_int(p["caption"])
        dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), 35, ctypes.byref(cap), ctypes.sizeof(cap))
        brd = ctypes.c_int(p["border"])
        dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), 34, ctypes.byref(brd), ctypes.sizeof(brd))
    except Exception:
        pass


def _bring_hwnd_front(hwnd: int) -> None:
    if os.name != "nt" or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        user32.ShowWindow(hwnd, 5)  # SW_SHOW (overrides inherited SW_HIDE if any)
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


_MODS = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8}


def parse_hotkey(spec: str) -> tuple[int, int] | None:
    """'Win+Alt+A' -> (modifiers | MOD_NOREPEAT, virtual key)."""
    parts = [p.strip().lower() for p in (spec or "").split("+") if p.strip()]
    if len(parts) < 2:
        return None
    mods = 0
    for p in parts[:-1]:
        if p not in _MODS:
            return None
        mods |= _MODS[p]
    k = parts[-1]
    if len(k) == 1 and k.isalnum():
        vk = ord(k.upper())
    elif k == "space":
        vk = 0x20
    elif k.startswith("f") and k[1:].isdigit() and 1 <= int(k[1:]) <= 12:
        vk = 0x6F + int(k[1:])
    else:
        return None
    return mods | 0x4000, vk


class GlobalHotkey:
    """RegisterHotKey on a private message-loop thread; no-op off Windows."""

    def __init__(self, spec: str, callback) -> None:
        self.spec, self.cb = spec, callback
        self.tid = 0
        self.ok: bool | None = None
        self._ready = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> bool:
        hk = parse_hotkey(self.spec)
        if os.name != "nt" or hk is None:
            self.ok = False
            return False
        self.thread = threading.Thread(target=self._run, args=hk, daemon=True, name="atelier-hotkey")
        self.thread.start()
        self._ready.wait(2.0)
        return bool(self.ok)

    def _run(self, mods: int, vk: int) -> None:
        from ctypes import wintypes

        user32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
        self.tid = k32.GetCurrentThreadId()
        self.ok = bool(user32.RegisterHotKey(None, 1, mods, vk))
        self._ready.set()
        if not self.ok:
            return
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312:
                    try:
                        self.cb()
                    except Exception:
                        pass
        finally:
            user32.UnregisterHotKey(None, 1)

    def stop(self) -> None:
        if os.name == "nt" and self.tid:
            try:
                ctypes.windll.user32.PostThreadMessageW(self.tid, 0x0012, 0, 0)
            except Exception:
                pass


ORB_SIZE = (270, 340)
# The orb window never resizes: a native resize repaints the transparent window a frame late, which made the orb
# jump whenever Type or the menu opened. It stays this size and a window mask decides what is drawn and clickable.
ORB_WINDOW = (380, 680)
ORB_HASHES = ("", "#", "#companion", "#orb")


def clamp_rect(x: int, y: int, w: int, h: int, work: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    wx, wy, ww, wh = work
    w, h = min(w, ww), min(h, wh)
    return max(wx, min(x, wx + ww - w)), max(wy, min(y, wy + wh - h)), w, h


def anchored_rect(cur: tuple[int, int, int, int], w: int, h: int, work: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """Resize keeping the bottom edge and horizontal centre fixed (the orb stays put), then clamp."""
    x, y, cw, ch = cur
    return clamp_rect(round(x + cw / 2 - w / 2), y + ch - h, w, h, work)


def orb_rect(cx: int, bottom: int, w: int, h: int, work: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """Place the fixed-size orb window by the orb's centre and bottom. The empty top of the window may sit above the
    screen (it is masked out), so only the side edges and the orb itself are kept on screen."""
    wx, wy, ww, wh = work
    x = max(wx, min(round(cx - w / 2), wx + ww - w))
    b = max(wy + ORB_SIZE[1], min(bottom, wy + wh))
    return x, b - h, w, h


def mask_rects(rects: Any, w: int, h: int) -> list[tuple[int, int, int, int]]:
    """Clip the page's visible boxes to the window; drop junk. At most 16 boxes."""
    out: list[tuple[int, int, int, int]] = []
    if not isinstance(rects, (list, tuple)):
        return out
    for r in list(rects)[:16]:
        if not isinstance(r, (list, tuple)) or len(r) != 4 or not all(isinstance(v, (int, float)) for v in r):
            continue
        x0, y0 = max(0, int(r[0])), max(0, int(r[1]))
        x1, y1 = min(w, int(r[0] + r[2])), min(h, int(r[1] + r[3]))
        if x1 > x0 and y1 > y0:
            out.append((x0, y0, x1 - x0, y1 - y0))
    return out


def rect_from_anchor(cx: int, bottom: int, w: int, h: int, work: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    return clamp_rect(round(cx - w / 2), bottom - h, w, h, work)


def default_orb_rect(w: int, h: int, work: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    wx, wy, ww, wh = work
    return clamp_rect(wx + ww - w - 24, wy + wh - h - 8, w, h, work)


def in_zone(x: float, y: float, zone: tuple[int, int, int, int] | None) -> bool:
    return bool(zone) and zone[0] <= x < zone[0] + zone[2] and zone[1] <= y < zone[1] + zone[3]


def _launch_native_qt_app(base_url: str, initial_hash: str, *, no_tray: bool, no_auto_update: bool) -> int:
    from PySide6.QtCore import QEvent, QObject, QPoint, QSettings, Qt, QTimer, QUrl, Signal
    from PySide6.QtGui import QAction, QColor, QDesktopServices, QGuiApplication, QIcon
    from PySide6.QtNetwork import QLocalServer
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QApplication, QMainWindow, QMenu, QMessageBox, QSystemTrayIcon, QVBoxLayout, QWidget

    if os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(version.APP_USER_MODEL_ID)
        except Exception:
            pass

    qapp = QApplication(sys.argv)
    qapp.setApplicationName("ATELIER")
    qapp.setApplicationDisplayName("A.T.E.L.I.E.R.")
    qapp.setOrganizationName("AtelierOfInquiry")
    qapp.setQuitOnLastWindowClosed(False)

    app_icon = QIcon(str(ICON_PATH)) if ICON_PATH.is_file() else QIcon()
    if not app_icon.isNull():
        qapp.setWindowIcon(app_icon)

    profile_path = db.ROOT_DIR / "WebProfile"
    profile_path.mkdir(parents=True, exist_ok=True)
    web_profile = QWebEngineProfile("AtelierDesktop", qapp)
    web_profile.setPersistentStoragePath(str(profile_path))
    web_profile.setCachePath(str(profile_path / "cache"))
    web_profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
    try:  # Qt 6.8+ remembers past mic decisions on disk; always ask our handler so a stale "no" can't stick
        web_profile.setPersistentPermissionsPolicy(QWebEngineProfile.PersistentPermissionsPolicy.AskEveryTime)
    except AttributeError:
        pass
    try:
        from PySide6.QtWebEngineCore import QWebEngineSettings
        web_profile.settings().setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)
    except Exception:
        pass

    try:
        from PySide6.QtWebEngineCore import QWebEnginePermission
    except ImportError:
        QWebEnginePermission = None

    def _loopback(url: QUrl) -> bool:
        return url.scheme() in ("http", "https") and (url.host() or "").lower().strip("[]") in ("127.0.0.1", "localhost", "::1")

    own_port = QUrl(base_url).port()

    def _own(url: QUrl) -> bool:
        # mic access (which also unlocks device labels and setSinkId speaker choice) only for the app's own server
        return _loopback(url) and url.port() == own_port

    class _AtelierPage(QWebEnginePage):
        def __init__(self, *a) -> None:
            super().__init__(*a)
            if QWebEnginePermission is not None and hasattr(self, "permissionRequested"):
                self.permissionRequested.connect(self._on_permission)
            else:
                self.featurePermissionRequested.connect(self._on_feature)

        def _on_permission(self, perm) -> None:
            ok = perm.permissionType() == QWebEnginePermission.PermissionType.MediaAudioCapture and _own(perm.origin())
            perm.grant() if ok else perm.deny()

        def _on_feature(self, origin: QUrl, feature) -> None:
            ok = feature == QWebEnginePage.Feature.MediaAudioCapture and _own(origin)
            pol = QWebEnginePage.PermissionPolicy
            self.setFeaturePermission(origin, feature, pol.PermissionGrantedByUser if ok else pol.PermissionDeniedByUser)

        def acceptNavigationRequest(self, url: QUrl, nav_type, is_main_frame: bool) -> bool:
            if is_main_frame and url.scheme() in ("http", "https"):
                host = (url.host() or "").lower()
                if host not in ("127.0.0.1", "localhost", "::1"):
                    webbrowser.open(url.toString())
                    return False
            return super().acceptNavigationRequest(url, nav_type, is_main_frame)

        def createWindow(self, _win_type):  # open target=_blank links in external browser
            tmp = _AtelierPage(web_profile, self)
            tmp.urlChanged.connect(lambda u: (webbrowser.open(u.toString()) if u.scheme() in ("http", "https") else None, tmp.deleteLater()))
            return tmp

    class AtelierWindow(QMainWindow):
        def __init__(self) -> None:
            super().__init__()
            self._force_quit = False
            self._always_on_top = False
            if not app_icon.isNull():
                self.setWindowIcon(app_icon)
            self.setWindowTitle("A.T.E.L.I.E.R. — Desktop Companion & Research Library")

            self.view = QWebEngineView(self)
            self.view.setPage(_AtelierPage(web_profile, self.view))
            self.view.page().setBackgroundColor(QColor(_THEME_PALETTES[active_theme[0]]["bg"]))
            self.setCentralWidget(self.view)

        def showEvent(self, event) -> None:
            super().showEvent(event)
            _set_dark_titlebar(int(self.winId()), active_theme[0])

        def closeEvent(self, event) -> None:
            if not self._force_quit and orb is not None:
                event.ignore()
                self.hide()
                return
            if not self._force_quit and not no_tray and tray is not None and tray.isVisible():
                event.ignore()
                self.hide()
                tray.showMessage(
                    "A.T.E.L.I.E.R.",
                    "Running in the system tray. Right-click or double-click the owl icon to reopen.",
                    app_icon,
                    2500,
                )
                return
            super().closeEvent(event)

        def open_hash(self, target_hash: str, *, reposition: bool = False) -> None:
            h = target_hash if target_hash.startswith("#") else f"#{target_hash}"
            is_hud = h == "#companion"
            avail = qapp.primaryScreen().availableGeometry() if qapp.primaryScreen() else None
            if reposition and avail is not None:
                if is_hud:
                    w = 520 if avail.width() >= 1600 else 485
                    ht = min(940, max(640, avail.height() - 48))
                    x = max(avail.left() + 12, avail.right() - w - 18)
                    y = avail.top() + max(12, (avail.height() - ht) // 2)
                    self.resize(w, ht)
                    self.move(x, y)
                else:
                    w = min(1440, avail.width() - 36)
                    ht = min(920, avail.height() - 40)
                    x = avail.left() + max(12, (avail.width() - w) // 2)
                    y = avail.top() + max(12, (avail.height() - ht) // 2)
                    self.resize(w, ht)
                    self.move(x, y)

            cur = self.view.url()
            target_url = QUrl(f"{base_url}/{h}")
            if not cur.isValid() or cur.host() != target_url.host() or cur.port() != target_url.port():
                self.view.setUrl(target_url)
            else:
                js_hash = json.dumps(h)
                self.view.page().runJavaScript(f"window.location.hash = {js_hash};")

            self.showNormal()
            self.raise_()
            self.activateWindow()
            _bring_hwnd_front(int(self.winId()))

        def toggle_on_top(self, checked: bool) -> None:
            self._always_on_top = checked
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, checked)
            self.show()
            _set_dark_titlebar(int(self.winId()), active_theme[0])

    def _work(pt: QPoint | None = None) -> tuple[int, int, int, int]:
        scr = (QGuiApplication.screenAt(pt) if pt is not None else None) or qapp.primaryScreen()
        g = scr.availableGeometry()
        return g.x(), g.y(), g.width(), g.height()

    class _Bridge(QObject):
        call = Signal(object)

    bridge = _Bridge()
    bridge.call.connect(lambda fn: fn())

    class OrbWindow(QWidget):
        """Seneca-style free-floating companion: frameless, transparent, always on top, draggable."""

        def __init__(self) -> None:
            super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
            self.setWindowTitle("A.T.E.L.I.E.R.")
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            if not app_icon.isNull():
                self.setWindowIcon(app_icon)
            self.zone: tuple[int, int, int, int] | None = None
            self._press: QPoint | None = None
            self._held = None  # (widget, press event) held back until we know a drag-zone press is a click
            self._replaying = False
            self._drag: QPoint | None = None  # press offset inside the window while we move it
            self._filtered: set[int] = set()
            self._last_proxy_id: int | None = None
            self._programmatic_move = False
            self._store = QSettings("AtelierOfInquiry", "ATELIER")
            lay = QVBoxLayout(self)
            lay.setContentsMargins(0, 0, 0, 0)
            self.view = QWebEngineView(self)
            self.view.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self.view.setStyleSheet("background: transparent;")
            self.view.setPage(_AtelierPage(web_profile, self.view))
            self.view.page().setBackgroundColor(QColor(0, 0, 0, 0))
            self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self.view.customContextMenuRequested.connect(lambda p: orb_menu.popup(self.view.mapToGlobal(p)))
            self.view.loadFinished.connect(lambda _ok: (self._hook_input(force=True), self._unzoom(), self._read_zone()))
            self._zone_timer = QTimer(self, interval=5000)
            self._zone_timer.timeout.connect(self._read_zone)
            self._zone_timer.start()
            # the orb never zooms: Ctrl+wheel / pinch are eaten in eventFilter, and any zoom that slips through snaps back
            zsig = getattr(self.view.page(), "zoomFactorChanged", None)
            if zsig is not None:
                zsig.connect(lambda *_: QTimer.singleShot(0, self._unzoom))
            lay.addWidget(self.view)
            self._save_timer = QTimer(self, singleShot=True, interval=400)
            self._save_timer.timeout.connect(self._save_pos)
            self._place()
            self.view.setUrl(QUrl(f"{base_url}/orb"))

        def _place(self) -> None:
            w, h = ORB_WINDOW
            cx, bottom = self._store.value("orb/cx"), self._store.value("orb/bottom")
            try:
                r = orb_rect(int(cx), int(bottom), w, h, _work(QPoint(int(cx), int(bottom) - 1)))
            except (TypeError, ValueError):
                wk = _work()
                r = orb_rect(wk[0] + wk[2] - ORB_SIZE[0] // 2 - 24, wk[1] + wk[3] - 8, w, h, wk)
            self.setGeometry(*r)
            self.set_mask([[(w - ORB_SIZE[0]) // 2, h - ORB_SIZE[1], ORB_SIZE[0], ORB_SIZE[1]]])

        def _save_pos(self) -> None:
            g = self.geometry()
            self._store.setValue("orb/cx", g.x() + g.width() // 2)
            self._store.setValue("orb/bottom", g.y() + g.height())

        def moveEvent(self, event) -> None:
            super().moveEvent(event)
            if not self._programmatic_move:
                self._save_timer.start()

        def clamp(self) -> None:
            g = self.geometry()
            cx, bottom = g.x() + g.width() // 2, g.y() + g.height()
            r = orb_rect(cx, bottom, g.width(), g.height(), _work(QPoint(cx, bottom - ORB_SIZE[1] // 2)))
            if r != (g.x(), g.y(), g.width(), g.height()):
                self.setGeometry(*r)

        def move_to(self, x: int, y: int) -> None:
            if self._drag is not None or not self.isVisible():
                return
            w, h = self.width(), self.height()
            r = orb_rect(int(x) + w // 2, int(y) + h, w, h, _work(QPoint(int(x) + w // 2, int(y) + h - 1)))
            if r != (self.x(), self.y(), w, h):
                self._programmatic_move = True
                try:
                    self.setGeometry(*r)
                finally:
                    self._programmatic_move = False

        def set_size(self, w: int, h: int) -> None:
            pass  # kept for older pages; the window is a fixed size now and set_mask shapes it

        def set_mask(self, rects) -> None:
            from PySide6.QtCore import QRect
            from PySide6.QtGui import QRegion

            boxes = mask_rects(rects, self.width(), self.height())
            if not boxes or tuple(boxes) == getattr(self, "_mask", None):
                return
            self._mask = tuple(boxes)
            reg = QRegion()
            for b in boxes:
                reg = reg.united(QRegion(QRect(*b)))
            self.setMask(reg)

        def set_zone(self, x: int, y: int, w: int, h: int) -> None:
            self.zone = (x, y, w, h)
            self._unzoom()

        def _read_zone(self) -> None:
            """Ask the page where the orb is; the HTTP drag_zone hook can miss, this can't."""
            if not self.isVisible() or self._drag is not None:
                return
            self._hook_input()  # a renderer restart swaps the child widget; filter the new one too
            js = ("(()=>{const e=document.getElementById('orb');if(!e)return null;const r=e.getBoundingClientRect();"
                  "return {z:r.width?[r.left,r.top,r.width,r.height].map(Math.round):null,"
                  "m:typeof window.__orbMask==='function'?window.__orbMask():null}})()")
            self.view.page().runJavaScript(js, 0, self._got_zone)

        def _got_zone(self, v) -> None:
            if not isinstance(v, dict):
                return
            z = v.get("z")
            if isinstance(z, list) and len(z) == 4 and all(isinstance(n, (int, float)) for n in z):
                self.zone = tuple(int(n) for n in z)
            if v.get("m"):
                self.set_mask(v["m"])

        def _unzoom(self) -> None:
            if abs(self.view.zoomFactor() - 1.0) > 1e-3:
                self.view.setZoomFactor(1.0)

        def focus_input(self) -> None:
            self.show()
            self.raise_()
            self.activateWindow()
            _bring_hwnd_front(int(self.winId()))
            self.view.setFocus()

        def _hook_input(self, force: bool = False) -> None:
            proxy = self.view.focusProxy()
            pid = id(proxy) if proxy is not None else None
            if not force and pid is not None and pid == self._last_proxy_id and pid in self._filtered:
                return
            for w in [proxy, *self.view.findChildren(QWidget)]:
                if w is not None and id(w) not in self._filtered:
                    self._filtered.add(id(w))
                    w.installEventFilter(self)
            self._last_proxy_id = pid

        def _replay(self, obj, ev) -> None:
            self._replaying = True
            try:
                QApplication.sendEvent(obj, ev)
            finally:
                self._replaying = False

        def eventFilter(self, obj, ev) -> bool:
            if self._replaying:
                return False
            t = ev.type()
            E = QEvent.Type
            if t == E.Wheel and ev.modifiers() & Qt.KeyboardModifier.ControlModifier:
                return True  # Ctrl+wheel / touchpad pinch → no zoom
            if t == E.NativeGesture and ev.gestureType() in (Qt.NativeGestureType.ZoomNativeGesture, Qt.NativeGestureType.SmartZoomNativeGesture):
                return True
            left = Qt.MouseButton.LeftButton
            if t in (E.MouseButtonPress, E.MouseButtonDblClick) and ev.button() == left:
                p = ev.position()
                if in_zone(p.x(), p.y(), self.zone):
                    # Hold the press back: a drag then never reaches the page as a press without a release (stuck
                    # pointer state, a stray click → mic toggle after the move). A plain click is replayed on release.
                    from PySide6.QtGui import QMouseEvent
                    held = QMouseEvent(t, ev.position(), ev.scenePosition(), ev.globalPosition(), ev.button(), ev.buttons(), ev.modifiers())
                    held.setTimestamp(ev.timestamp())
                    self._press, self._held = ev.globalPosition().toPoint(), (obj, held)
                    return True
                self._press = self._held = None
            elif t == E.MouseMove and (self._press is not None or self._drag is not None):
                if not ev.buttons() & left:
                    self._press = self._held = self._drag = None  # button went up somewhere we didn't see
                    return False
                gp = ev.globalPosition().toPoint()
                if self._drag is None and (gp - self._press).manhattanLength() > 5:
                    # drag the window ourselves: works for a frameless tool window on every OS, no SC_DRAGMOVE needed
                    self._drag, self._held = self._press - self.frameGeometry().topLeft(), None
                if self._drag is not None:
                    self.move(gp - self._drag)
                return True
            elif t == E.MouseButtonRelease and ev.button() == left:
                held, self._held = self._held, None
                pressed, self._press = self._press, None
                if self._drag is not None:
                    self._drag = None
                    self.clamp()
                    return True
                if pressed is not None and held is not None:
                    from PySide6.QtGui import QMouseEvent
                    rel = QMouseEvent(t, ev.position(), ev.scenePosition(), ev.globalPosition(), ev.button(), ev.buttons(), ev.modifiers())
                    rel.setTimestamp(ev.timestamp())
                    self._replay(held[0], held[1])
                    self._replay(obj, rel)
                    return True
            return False

        def toggle(self) -> None:
            if self.isVisible():
                self.hide()
            else:
                self.show()
                self.raise_()

    main_win: AtelierWindow | None = None

    def open_main(h: str, *, reposition: bool | None = None) -> None:
        nonlocal main_win
        fresh = main_win is None
        if fresh:
            main_win = AtelierWindow()
        rp = (fresh or not main_win.isVisible()) if reposition is None else reposition
        main_win.open_hash(h, reposition=rp)

    def show_orb() -> None:
        orb.show()
        orb.raise_()
        orb.clamp()

    def quit_app() -> None:
        if main_win is not None:
            main_win._force_quit = True
        if tray is not None:
            tray.hide()
        qapp.quit()

    tray: QSystemTrayIcon | None = None
    active_theme = [_norm_theme(QSettings("AtelierOfInquiry", "ATELIER").value("ui/theme", "dark"))]
    wheel = None
    tray_menu_ref: list[QMenu] = []

    def _apply_qt_theme(raw_theme: str) -> None:
        t = _norm_theme(raw_theme)
        active_theme[0] = t
        try:
            QSettings("AtelierOfInquiry", "ATELIER").setValue("ui/theme", t)
        except Exception:
            pass
        qss = _menu_qss(t)
        orb_menu.setStyleSheet(qss)
        for m in tray_menu_ref:
            m.setStyleSheet(qss)
        if main_win is not None:
            try:
                main_win.view.page().setBackgroundColor(QColor(_THEME_PALETTES[t]["bg"]))
                _set_dark_titlebar(int(main_win.winId()), t)
            except Exception:
                pass
        if wheel is not None and hasattr(wheel, "set_theme"):
            try:
                wheel.set_theme(t)
            except Exception:
                pass

    orb = OrbWindow()
    orb_menu = QMenu()
    orb_menu.setStyleSheet(_menu_qss(active_theme[0]))
    for label, fn in (
        ("Open Atelier", lambda: open_main("#archive")),
        ("3D Nebula Second Brain", lambda: open_main("#graph")),
        ("Settings", lambda: open_main("#companion/settings")),
        ("Hide companion", orb.hide),
        ("Quit A.T.E.L.I.E.R.", quit_app),
    ):
        orb_menu.addAction(label).triggered.connect(fn)

    def _queued(fn):
        return lambda *a: bridge.call.emit(lambda: fn(*a))

    server.DESKTOP_HOOKS.update(
        size=_queued(orb.set_size),
        mask=_queued(orb.set_mask),
        drag_zone=_queued(orb.set_zone),
        open=_queued(lambda h: open_main(h)),
        hide=_queued(orb.hide),
        focus=_queued(orb.focus_input),
        move=_queued(orb.move_to),
        theme=_queued(_apply_qt_theme),
    )
    qapp.screenAdded.connect(lambda *_: QTimer.singleShot(0, orb.clamp))
    qapp.screenRemoved.connect(lambda *_: QTimer.singleShot(0, orb.clamp))
    qapp.aboutToQuit.connect(server.DESKTOP_HOOKS.clear)

    def _hotkey_fire() -> None:
        listening = orb.isVisible()
        if not listening:
            show_orb()
        orb.focus_input()
        orb.view.page().runJavaScript(
            "window.dispatchEvent(new CustomEvent('atelier:hotkey', {detail: {action: %s}}));" % json.dumps("toggle" if listening else "listen"))
        atelier_scheduler.publish("state", "", state="hotkey", action="toggle" if listening else "listen")

    try:
        hk_spec = str(atelier_brain.load_settings().get("hotkey") or "Win+Alt+A")
    except Exception:
        hk_spec = "Win+Alt+A"
    # --- r2-voice: hold-to-talk (#13): hold the orb hotkey to talk from any app, let go to send ---
    def _hotkey_hold(action: str) -> None:
        if action == "hold" and not orb.isVisible():
            show_orb()
        orb.view.page().runJavaScript(
            "window.dispatchEvent(new CustomEvent('atelier:hotkey', {detail: {action: %s}}));" % json.dumps(action))

    def _hotkey_pressed() -> None:
        try:
            hold = bool(atelier_brain.load_settings().get("hold_to_talk", True))
            parsed = parse_hotkey(hk_spec)
        except Exception:
            hold, parsed = False, None
        if not hold or not parsed:
            bridge.call.emit(_hotkey_fire)
            return
        import atelier_holdkey
        atelier_holdkey.start(parsed[1], lambda: bridge.call.emit(_hotkey_fire),
                              lambda: bridge.call.emit(lambda: _hotkey_hold("hold")),
                              lambda: bridge.call.emit(lambda: _hotkey_hold("release")))

    hotkey = GlobalHotkey(hk_spec, _hotkey_pressed)
    # --- end r2-voice ---
    hotkey_ok = hotkey.start()
    qapp.aboutToQuit.connect(hotkey.stop)

    def _screen_fire() -> None:
        # Grab the foreground window first, before the orb appears over it.
        try:
            import atelier_screen
            atelier_screen.hotkey_screen_question()
        except Exception as exc:
            print(f"[app] screen hotkey: {exc}")
        show_orb()

    try:
        import atelier_screen
        shk_spec = atelier_screen.hotkey_spec()
    except Exception:
        shk_spec = "Win+Alt+S"
    screen_hotkey = GlobalHotkey(shk_spec, lambda: bridge.call.emit(_screen_fire))
    screen_hotkey_ok = screen_hotkey.start()
    qapp.aboutToQuit.connect(screen_hotkey.stop)

    # --- r2-presence: presence monitor, Claude Code hook port, Quick Tools wheel (hold Alt+Q) ---
    try:
        import atelier_presence

        atelier_presence.ensure_started()
        _pset = atelier_presence.load_settings()
        _own_port = int(base_url.rsplit(":", 1)[1])
        if _pset.get("claude_code"):
            import atelier_claudecode
            _st = atelier_claudecode.installed()
            if _st.get("installed") and _st.get("port") != _own_port:
                atelier_claudecode.install(_own_port)  # Atelier moved port: point our hooks at it
        if _pset.get("peek"):
            QTimer.singleShot(1200, orb.hide)
    except Exception as exc:
        _pset = {}
        print(f"[app] presence: {exc}")

    quick_hotkey = None
    if os.name == "nt" and _pset.get("quick_tools", True):
        try:
            import atelier_pc
            import atelier_quick

            qctx = atelier_quick.Ctx()
            qctx.orb_visible = orb.isVisible
            qctx.peek_on = lambda: bool(atelier_presence.load_settings().get("peek"))
            qctx.quiet_on = atelier_presence.is_quiet
            qctx.game_on = lambda: atelier_presence.MON.game.active
            qctx.gamebar_on = atelier_quick.gamebar_capture_on
            qctx.send_keys = atelier_quick.send_combo
            qctx.media_key = lambda name: atelier_pc.t_media(None, name)
            qctx.set_quiet = lambda on: atelier_presence.set_quiet(on, 60)
            qctx.hide_orb = orb.hide
            qctx.show_orb = show_orb
            qctx.set_peek = atelier_presence.set_peek

            def _break_timer(secs: int, label: str) -> None:
                with db.get_connection() as conn:
                    atelier_scheduler.add_timer(conn, secs, label)

            qctx.start_timer = _break_timer
            q_spec = str(_pset.get("quick_hotkey") or "Alt+Q")
            wheel = atelier_quick.make_wheel(qctx, lambda vk: bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000),
                                             atelier_quick.vk_for(q_spec))
            if hasattr(wheel, "set_theme"):
                wheel.set_theme(active_theme[0])
            quick_hotkey = GlobalHotkey(q_spec, lambda: bridge.call.emit(wheel.open))
            if quick_hotkey.start():
                qapp.aboutToQuit.connect(quick_hotkey.stop)
        except Exception as exc:
            print(f"[app] quick tools: {exc}")
    # --- end r2-presence ---
    # --- r2-desk: command palette (Ctrl+Space), text actions (Win+Alt+T), clipboard history, focus ledger ---
    desk_tools: dict = {}
    try:
        import atelier_deskqt
        desk_tools = atelier_deskqt.install(qapp, base_url, bridge, GlobalHotkey,
                                            lambda parent: _AtelierPage(web_profile, parent), _bring_hwnd_front)
    except Exception as exc:
        print(f"[app] desk tools: {exc}")
    # --- end r2-desk ---

    def route(h: str) -> None:
        h = (h or "").strip()
        if h in ORB_HASHES:
            show_orb()
        else:
            open_main(h)

    # Single-instance IPC listener
    ipc = QLocalServer(qapp)
    QLocalServer.removeServer(IPC_SERVER_NAME)
    if ipc.listen(IPC_SERVER_NAME):
        def _on_ipc() -> None:
            while ipc.hasPendingConnections():
                conn = ipc.nextPendingConnection()
                if conn is None:
                    continue
                if conn.waitForReadyRead(200):
                    msg = bytes(conn.readAll()).decode("utf-8", errors="ignore").strip()
                    if msg.startswith("OPEN:"):
                        route(msg.split(":", 1)[1])
                conn.disconnectFromServer()
        ipc.newConnection.connect(_on_ipc)

    if not no_tray and QSystemTrayIcon.isSystemTrayAvailable():
        tray = QSystemTrayIcon(app_icon, qapp)
        tray.setToolTip(f"A.T.E.L.I.E.R. v{version.__version__} — click to show or hide the orb")
        menu = QMenu()
        menu.setStyleSheet(_menu_qss(active_theme[0]))
        tray_menu_ref.append(menu)

        def _capture_clipboard() -> None:
            txt = qapp.clipboard().text().strip()
            if not txt:
                tray.showMessage("A.T.E.L.I.E.R.", "Clipboard has no text to capture.", app_icon, 2500)
                return
            try:
                body = json.dumps({"text": txt}).encode("utf-8")
                req = urllib.request.Request(
                    f"{base_url}/api/vault/daily/append",
                    data=body,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=8) as r:
                    res = json.loads(r.read().decode("utf-8"))
                tray.showMessage("Daily Note Updated", f"Appended clip to {res.get('rel_path', 'Daily Note')}.", app_icon, 3000)
            except Exception as exc:
                tray.showMessage("Clipboard Error", str(exc)[:140], app_icon, 3000)

        def _run_update_check() -> None:
            def _bg() -> None:
                try:
                    res = updater.check_and_pull_update(apply=True, timeout=15)
                    try:
                        import atelier_hub
                        msg = atelier_hub._summ(res)
                    except Exception:
                        msg = str(res.get("status", "unknown")).replace("_", " ").capitalize() + "."
                    if res.get("paper_count"):
                        msg += f" Library: {res['paper_count']} resources."
                    QTimer.singleShot(0, qapp, lambda: tray.showMessage("A.T.E.L.I.E.R. Sync", msg, app_icon, 3500))
                except Exception as exc:
                    err = f"Couldn't sync: {str(exc)[:120]}"  # bind now: exc is unset once the except block ends
                    QTimer.singleShot(0, qapp, lambda: tray.showMessage("A.T.E.L.I.E.R. Sync", err, app_icon, 3500))
            threading.Thread(target=_bg, daemon=True).start()

        def _make_shortcut() -> None:
            try:
                lnk = install_desktop_shortcut()
                tray.showMessage("Desktop Shortcut", f"Created {lnk.name}", app_icon, 3000)
            except Exception as exc:
                QMessageBox.warning(main_win, "Shortcut Error", str(exc))

        def _pin(checked: bool) -> None:
            if main_win is None:
                open_main("#archive")
            main_win.toggle_on_top(checked)

        a_orb = QAction("Show / Hide Companion", menu)
        a_orb.triggered.connect(orb.toggle)
        menu.addAction(a_orb)
        menu.addSeparator()
        more = QMenu("More", menu)
        more.setStyleSheet(_menu_qss(active_theme[0]))
        tray_menu_ref.append(more)
        for target, label, h in (
            (menu, "Open Atelier (Library)", "#archive"),
            (menu, "3D Nebula Second Brain", "#graph"),
            (menu, "Notes", "#notes"),
            (menu, "Today's Note", "#daily"),
            (more, "Website", "#room/website"),
            (more, "Companion Panel (docked)", "#companion"),
            (menu, "Settings — Brain · Ears · Voice", "#companion/settings"),
        ):
            target.addAction(label).triggered.connect(lambda _=False, h=h: open_main(h, reposition=True if h == "#companion" else None))
        menu.addSeparator()
        menu.addAction("Capture Clipboard to Daily Note").triggered.connect(_capture_clipboard)
        more.addAction("Open Local Notes Folder").triggered.connect(
            lambda: (db.VAULT_DIR.mkdir(parents=True, exist_ok=True), QDesktopServices.openUrl(QUrl.fromLocalFile(str(db.VAULT_DIR))))
        )
        more.addSeparator()
        a_top = QAction("Pin Main Window on Top", more)
        a_top.setCheckable(True)
        a_top.toggled.connect(_pin)
        more.addAction(a_top)
        more.addAction("Create Desktop Shortcut").triggered.connect(_make_shortcut)
        menu.addAction("Sync Website & App Updates").triggered.connect(_run_update_check)
        menu.addMenu(more)
        menu.addSeparator()
        menu.addAction("Quit A.T.E.L.I.E.R.").triggered.connect(quit_app)
        tray.setContextMenu(menu)

        def _activated(reason) -> None:
            if reason == QSystemTrayIcon.ActivationReason.Trigger:
                orb.toggle()
            elif reason == QSystemTrayIcon.ActivationReason.DoubleClick:
                open_main("#archive")

        tray.activated.connect(_activated)
        tray.show()
        taken = [s for s, ok in ((hk_spec, hotkey_ok), (shk_spec, screen_hotkey_ok)) if not ok]
        taken += desk_tools.get("taken", [])  # r2-desk
        if os.name == "nt" and taken:
            keys = " and ".join(taken)
            QTimer.singleShot(4000, lambda: tray.showMessage(
                "A.T.E.L.I.E.R.", f"{keys} {'is' if len(taken) == 1 else 'are'} taken by another app — pick another in Settings → Advanced.", app_icon, 5000))

    def _on_push(ev: dict) -> None:
        kind = ev.get("type")
        if kind not in ("reminder", "timer", "brief"):
            return
        try:
            on = bool(atelier_brain.load_settings().get("toasts", True))
        except Exception:
            on = True

        def show() -> None:
            was_visible = orb.isVisible()
            if kind in ("reminder", "timer") and not was_visible:
                show_orb()
            if on and not was_visible and tray is not None and tray.isVisible():
                title = {"reminder": "Reminder", "timer": "Timer", "brief": "Morning brief"}[kind]
                txt = str(ev.get("text") or "")
                tray.showMessage(f"A.T.E.L.I.E.R. — {title}", txt[:240] + ("…" if len(txt) > 240 else ""), app_icon, 8000)

        bridge.call.emit(show)

    atelier_scheduler.hub.listen(_on_push)
    qapp.aboutToQuit.connect(lambda: atelier_scheduler.hub.unlisten(_on_push))

    # Background startup sync so UI window opens instantaneously
    if not no_auto_update:
        def _startup_sync() -> None:
            try:
                upd = updater.check_and_pull_update(apply=True, timeout=10)
                if upd.get("needs_reload"):
                    QTimer.singleShot(0, qapp, lambda: [v.reload() for v in (orb.view, main_win.view if main_win else None) if v])
            except Exception:
                pass
        threading.Thread(target=_startup_sync, daemon=True).start()

    route(initial_hash)
    if initial_hash.strip() not in ORB_HASHES:
        show_orb()
    if main_win is not None:
        QTimer.singleShot(250, lambda: _bring_hwnd_front(int(main_win.winId())))
    return qapp.exec()


def _load_dotenv() -> None:
    """Source runs only: read KEY=VALUE lines from the repo's .env (gitignored) without overriding real env vars."""
    if getattr(sys, "frozen", False):
        return
    p = Path(__file__).resolve().parent / ".env"
    if not p.is_file():
        return
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip().removeprefix("export ").strip(), v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def main() -> None:
    _R2["in_main"] = True  # r2-health
    _load_dotenv()
    parser = argparse.ArgumentParser(description="Launch A.T.E.L.I.E.R. Desktop Companion & Research Library.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--hash", default="#companion", help="Initial view: #companion (floating orb), #archive, #graph, #notes, #daily, #room/<name>")
    parser.add_argument("--no-tray", action="store_true", help="Open window without tray icon")
    parser.add_argument("--no-auto-update", action="store_true", help="Skip startup update check")
    parser.add_argument("--safe-mode", action="store_true", help="Launch offline without network sync")
    parser.add_argument("--version", action="store_true", help="Print ATELIER version and exit")
    parser.add_argument("--verify-package", action="store_true", help="Run non-interactive smoke test and exit")
    parser.add_argument(
        "--create-shortcut",
        "--install-shortcut",
        dest="create_shortcut",
        action="store_true",
        help="Create A.T.E.L.I.E.R..lnk Desktop shortcut",
    )
    args = parser.parse_args()

    if args.version:
        print(f"ATELIER {version.__version__}")
        return
    if args.safe_mode:
        args.no_auto_update = True
    if args.create_shortcut:
        lnk = install_desktop_shortcut()
        print(f"Created shortcut: {lnk}")
        return
    if args.verify_package:
        raise SystemExit(_run_package_verification())

    # If a desktop companion is already running, focus it immediately and exit
    if _notify_running_instance(args.hash):
        return
    _r2_safe_start(args)  # r2-health

    db.init_db()
    with db.get_connection() as conn:
        paper_cnt = int(conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0])
        jarvis_engine.ensure_default_vault(conn)
    bundled_site = db.BUNDLE_DIR / "site"
    if paper_cnt == 0 and (bundled_site / "knowledge_bundle.json.gz").is_file():
        try:
            updater.sync_knowledge_from_website(local_site_dir=bundled_site, force=True)
        except Exception:
            pass
    if not args.no_auto_update:
        server.start_background_sync()

    listen_port = args.port
    httpd: ThreadingHTTPServer | None = None
    if not _port_open(args.host, listen_port):
        httpd = ThreadingHTTPServer((args.host, listen_port), server.PaperDBHandler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        for _ in range(25):
            if _port_open(args.host, listen_port):
                break
            time.sleep(0.04)
    else:
        # Another server holds 8765 cleanly; launch Qt view connected to it or pick a fresh port if unhealthy
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(f"http://{args.host}:{listen_port}/api/stats", timeout=1.5) as r:
                if r.status != 200:
                    raise RuntimeError("non-200")
        except Exception:
            listen_port = _pick_free_port(args.host, listen_port)
            httpd = ThreadingHTTPServer((args.host, listen_port), server.PaperDBHandler)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()

    if httpd is not None:
        server.start_companion_services()
        server.attach_hub(httpd)
    base_url = f"http://{args.host}:{listen_port}"
    try:
        rc = _launch_native_qt_app(
            base_url,
            args.hash,
            no_tray=args.no_tray,
            no_auto_update=args.no_auto_update,
        )
        if rc:
            raise SystemExit(rc)
    finally:
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    # --- r2-health: crash log on any startup exception ---
    try:
        main()
    except (SystemExit, KeyboardInterrupt):
        raise
    except BaseException as _exc:
        _r2_crash(_exc, "startup")
        raise SystemExit(1)
    else:
        try:
            import atelier_safestart

            atelier_safestart.clean_exit()
        except Exception:
            pass
    # --- end r2-health ---
