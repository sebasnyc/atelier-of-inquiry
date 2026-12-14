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

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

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


def _set_dark_titlebar(hwnd: int) -> None:
    if os.name != "nt" or not hwnd:
        return
    try:
        val = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.wintypes.HWND(hwnd), 20, ctypes.byref(val), ctypes.sizeof(val)
        )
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


def _launch_native_qt_app(base_url: str, initial_hash: str, *, no_tray: bool, no_auto_update: bool) -> int:
    from PySide6.QtCore import Qt, QUrl, QTimer
    from PySide6.QtGui import QAction, QColor, QIcon
    from PySide6.QtNetwork import QLocalServer
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QApplication, QMainWindow, QMenu, QMessageBox, QSystemTrayIcon

    if os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(version.APP_USER_MODEL_ID)
        except Exception:
            pass

    qapp = QApplication(sys.argv)
    qapp.setApplicationName("ATELIER")
    qapp.setApplicationDisplayName("A.T.E.L.I.E.R.")
    qapp.setOrganizationName("AtelierOfInquiry")
    qapp.setQuitOnLastWindowClosed(bool(no_tray))

    app_icon = QIcon(str(ICON_PATH)) if ICON_PATH.is_file() else QIcon()
    if not app_icon.isNull():
        qapp.setWindowIcon(app_icon)

    profile_path = db.ROOT_DIR / "WebProfile"
    profile_path.mkdir(parents=True, exist_ok=True)
    web_profile = QWebEngineProfile("AtelierDesktop", qapp)
    web_profile.setPersistentStoragePath(str(profile_path))
    web_profile.setCachePath(str(profile_path / "cache"))
    web_profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)

    class _AtelierPage(QWebEnginePage):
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
            self.view.page().setBackgroundColor(QColor("#0a0810"))
            self.setCentralWidget(self.view)
            self.open_hash(initial_hash, reposition=True)

        def showEvent(self, event) -> None:
            super().showEvent(event)
            _set_dark_titlebar(int(self.winId()))

        def closeEvent(self, event) -> None:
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
            is_hud = h.startswith("#companion")
            avail = qapp.primaryScreen().availableGeometry() if qapp.primaryScreen() else None
            if reposition and avail is not None:
                if is_hud:
                    w = 485
                    ht = min(860, max(640, avail.height() - 48))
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
            _set_dark_titlebar(int(self.winId()))

    tray: QSystemTrayIcon | None = None
    win = AtelierWindow()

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
                        h = msg.split(":", 1)[1].strip() or "#companion"
                        win.open_hash(h, reposition=(h == "#companion" and not win.isVisible()))
                conn.disconnectFromServer()
        ipc.newConnection.connect(_on_ipc)

    if not no_tray and QSystemTrayIcon.isSystemTrayAvailable():
        tray = QSystemTrayIcon(app_icon, qapp)
        tray.setToolTip(f"A.T.E.L.I.E.R. v{version.__version__} — Desktop Companion & Vault")
        menu = QMenu()

        a_hud = QAction("Open Companion HUD", menu)
        a_notes = QAction("Open Obsidian Notes Studio", menu)
        a_daily = QAction("Open Today's Daily Note", menu)
        a_clip = QAction("Capture Clipboard to Daily Note", menu)
        a_lib = QAction("Open Research Library (433 Titles)", menu)
        a_uni = QAction("Open Grand Knowledge Universe", menu)
        a_web = QAction("Open Live Website", menu)
        a_folder = QAction("Open Local Vault Folder", menu)
        a_top = QAction("Pin Window Always on Top", menu)
        a_top.setCheckable(True)
        a_shortcut = QAction("Create Desktop Shortcut", menu)
        a_sync = QAction("Sync Website & App Updates", menu)
        a_quit = QAction("Quit A.T.E.L.I.E.R.", menu)

        a_hud.triggered.connect(lambda: win.open_hash("#companion", reposition=True))
        a_notes.triggered.connect(lambda: win.open_hash("#notes", reposition=True))
        a_daily.triggered.connect(lambda: win.open_hash("#daily", reposition=True))
        a_lib.triggered.connect(lambda: win.open_hash("#archive", reposition=True))
        a_uni.triggered.connect(lambda: win.open_hash("#graph", reposition=True))
        a_web.triggered.connect(lambda: webbrowser.open("https://atelier-of-inquiry.vercel.app/"))
        a_folder.triggered.connect(lambda: (db.VAULT_DIR.mkdir(parents=True, exist_ok=True), os.startfile(str(db.VAULT_DIR)) if os.name == "nt" else None))
        a_top.toggled.connect(win.toggle_on_top)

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
                with urllib.request.urlopen(req, timeout=8) as r:
                    res = json.loads(r.read().decode("utf-8"))
                tray.showMessage("Daily Note Updated", f"Appended clip to {res.get('rel_path', 'Daily Note')}.", app_icon, 3000)
            except Exception as exc:
                tray.showMessage("Clipboard Error", str(exc)[:140], app_icon, 3000)

        def _run_update_check() -> None:
            def _bg() -> None:
                try:
                    res = updater.check_and_pull_update(apply=True, timeout=15)
                    st = res.get("status", "unknown")
                    QTimer.singleShot(
                        0,
                        qapp,
                        lambda: tray.showMessage(
                            "A.T.E.L.I.E.R. Sync",
                            f"Status: {st} ({res.get('paper_count', '?')} resources, {res.get('chunk_count', '?')} chunks).",
                            app_icon,
                            3500,
                        ),
                    )
                except Exception as exc:
                    QTimer.singleShot(0, qapp, lambda: tray.showMessage("Sync Error", str(exc)[:140], app_icon, 3500))
            threading.Thread(target=_bg, daemon=True).start()

        def _make_shortcut() -> None:
            try:
                lnk = install_desktop_shortcut()
                tray.showMessage("Desktop Shortcut", f"Created {lnk.name}", app_icon, 3000)
            except Exception as exc:
                QMessageBox.warning(win, "Shortcut Error", str(exc))

        def _quit_app() -> None:
            win._force_quit = True
            tray.hide()
            qapp.quit()

        a_clip.triggered.connect(_capture_clipboard)
        a_sync.triggered.connect(_run_update_check)
        a_shortcut.triggered.connect(_make_shortcut)
        a_quit.triggered.connect(_quit_app)

        menu.addAction(a_hud)
        menu.addAction(a_notes)
        menu.addAction(a_daily)
        menu.addAction(a_clip)
        menu.addSeparator()
        menu.addAction(a_lib)
        menu.addAction(a_uni)
        menu.addAction(a_web)
        menu.addAction(a_folder)
        menu.addSeparator()
        menu.addAction(a_top)
        menu.addAction(a_shortcut)
        menu.addAction(a_sync)
        menu.addSeparator()
        menu.addAction(a_quit)
        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda reason: win.open_hash("#companion") if reason in (QSystemTrayIcon.ActivationReason.DoubleClick, QSystemTrayIcon.ActivationReason.Trigger) else None
        )
        tray.show()

    # Background startup sync so UI window opens instantaneously
    if not no_auto_update:
        def _startup_sync() -> None:
            try:
                upd = updater.check_and_pull_update(apply=True, timeout=10)
                if upd.get("needs_reload"):
                    QTimer.singleShot(0, qapp, lambda: win.view.reload())
            except Exception:
                pass
        threading.Thread(target=_startup_sync, daemon=True).start()

    win.show()
    _bring_hwnd_front(int(win.winId()))
    QTimer.singleShot(250, lambda: _bring_hwnd_front(int(win.winId())))
    return qapp.exec()


def main() -> None:
    parser = argparse.ArgumentParser(description="Launch A.T.E.L.I.E.R. Desktop Companion & Research Library.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--hash", default="#companion", help="Initial view (#companion, #notes, #daily, #archive, #graph)")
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
    main()
