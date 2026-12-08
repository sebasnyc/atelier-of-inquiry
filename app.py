"""Desktop app & Windows system-tray launcher for Atelier of Inquiry / J.A.R.V.I.S."""

from __future__ import annotations

import argparse
import os
import shutil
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
sys.path.insert(0, str(ROOT_DIR))

import db  # noqa: E402
import server  # noqa: E402
import updater  # noqa: E402

ICON_PATH = ROOT_DIR / "static" / "art" / "atelier_icon.ico"


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.6):
            return True
    except OSError:
        return False


def _find_app_browser() -> Path | None:
    candidates = [
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    ]
    for p in candidates:
        if p.is_file():
            return p
    return None


def open_app_window(url: str) -> None:
    browser = _find_app_browser()
    profile_dir = Path(os.environ.get("LOCALAPPDATA", str(ROOT_DIR))) / "AtelierJarvis" / "WebAppProfile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    if browser:
        subprocess.Popen(
            [
                str(browser),
                f"--app={url}",
                f"--user-data-dir={profile_dir}",
                "--window-size=1420,920",
                "--no-first-run",
                "--no-default-browser-check",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        webbrowser.open(url)


def install_desktop_shortcut(target_hash: str = "#atelier") -> Path:
    desktop = Path.home() / "Desktop"
    shortcut = desktop / "Atelier.lnk"
    vbs_launcher = ROOT_DIR / "Atelier.vbs"
    ps_script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{str(shortcut)}'); "
        f"$s.TargetPath = 'wscript.exe'; "
        f"$s.Arguments = '\"{str(vbs_launcher)}\"'; "
        f"$s.WorkingDirectory = '{str(ROOT_DIR)}'; "
        f"$s.IconLocation = '{str(ICON_PATH)}'; "
        "$s.Description = 'A.T.E.L.I.E.R. — Autonomous Tool-augmented Engine for Literature, Inference & Experimental Research'; "
        "$s.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], check=True)
    return shortcut


def run_winforms_tray(host: str, port: int, initial_hash: str) -> None:
    """Host a persistent Windows Notification Area tray icon with quick-launch actions."""
    base_url = f"http://{host}:{port}"
    open_app_window(f"{base_url}/{initial_hash}")

    ps_tray = f"""
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$browser = '{str(_find_app_browser() or "")}'
$profile = '{str((Path(os.environ.get("LOCALAPPDATA", str(ROOT_DIR))) / "AtelierJarvis" / "WebAppProfile"))}'
$baseUrl = '{base_url}'

function Launch-View($hash) {{
  $u = "$baseUrl/$hash"
  if ($browser -and (Test-Path $browser)) {{
    Start-Process -FilePath $browser -ArgumentList @("--app=$u", "--user-data-dir=$profile", "--window-size=1420,920", "--no-first-run")
  }} else {{
    Start-Process $u
  }}
}}

$tray = New-Object System.Windows.Forms.NotifyIcon
$tray.Icon = New-Object System.Drawing.Icon('{str(ICON_PATH)}')
$tray.Text = 'A.T.E.L.I.E.R. — Autonomous Research Engine'
$tray.Visible = $true

$menu = New-Object System.Windows.Forms.ContextMenuStrip
$mNotes = $menu.Items.Add('Open Notes Studio (Obsidian App)')
$mDaily = $menu.Items.Add("Open Today's Daily Note")
$mAtelier = $menu.Items.Add('Open A.T.E.L.I.E.R. Companion')
[void]$menu.Items.Add('-')
$mArchive = $menu.Items.Add('Open 101-Paper Archive (App)')
$mGraph = $menu.Items.Add('Open Knowledge Graph (App)')
$mWeb = $menu.Items.Add('Open Website in Browser')
$mVaultDir = $menu.Items.Add('Open Local Vault Folder')
[void]$menu.Items.Add('-')
$mUpdate = $menu.Items.Add('Check for Updates')
$mQuit = $menu.Items.Add('Quit A.T.E.L.I.E.R.')

$mNotes.Add_Click({{ Launch-View '#notes' }})
$mDaily.Add_Click({{ Launch-View '#daily' }})
$mAtelier.Add_Click({{ Launch-View '#atelier' }})
$mArchive.Add_Click({{ Launch-View '#archive' }})
$mGraph.Add_Click({{ Launch-View '#graph' }})
$mWeb.Add_Click({{ Start-Process "$baseUrl/" }})
$mVaultDir.Add_Click({{ Start-Process 'explorer.exe' '{str(ROOT_DIR / "vault")}' }})
$mUpdate.Add_Click({{
  try {{
    $resp = Invoke-RestMethod -Uri "$baseUrl/api/app/update" -Method Post -Body '{{}}' -ContentType 'application/json' -TimeoutSec 15
    $msg = if ($resp.status -eq 'updated') {{ "Updated to commit $($resp.commit). Reloading window..." }} elseif ($resp.status -eq 'up_to_date') {{ "Already up to date ($($resp.commit))." }} else {{ "Update check: $($resp.status)" }}
    $tray.ShowBalloonTip(3500, 'Atelier of Inquiry', $msg, [System.Windows.Forms.ToolTipIcon]::Info)
    if ($resp.status -eq 'updated') {{ Launch-View '#atelier' }}
  }} catch {{
    $tray.ShowBalloonTip(3000, 'Atelier of Inquiry', 'Unable to reach update service.', [System.Windows.Forms.ToolTipIcon]::Warning)
  }}
}})
$mQuit.Add_Click({{
  $tray.Visible = $false
  $tray.Dispose()
  [System.Windows.Forms.Application]::Exit()
}})

$tray.ContextMenuStrip = $menu
$tray.Add_DoubleClick({{ Launch-View '#atelier' }})
[System.Windows.Forms.Application]::Run()
"""
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-STA", "-Command", ps_tray],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    _ = proc


def main() -> None:
    parser = argparse.ArgumentParser(description="Launch Atelier of Inquiry / J.A.R.V.I.S. desktop app.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--hash", default="#atelier", help="Initial section (#atelier, #portfolio, #archive, #graph)")
    parser.add_argument("--no-tray", action="store_true", help="Open desktop window and exit immediately")
    parser.add_argument("--no-auto-update", action="store_true", help="Skip startup git auto-update check")
    parser.add_argument("--install-shortcut", action="store_true", help="Create a Desktop .lnk shortcut")
    args = parser.parse_args()

    if args.install_shortcut:
        lnk = install_desktop_shortcut()
        print(f"Created shortcut: {lnk}")
        return

    if not args.no_auto_update:
        try:
            upd = updater.check_and_pull_update(apply=True, timeout=4)
            if upd.get("status") == "updated":
                print(f"[updater] Updated to {upd.get('commit')}; restarting launcher...")
                os.execv(sys.executable, [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:], "--no-auto-update"])
        except Exception:
            pass

    db.init_db()
    with db.get_connection() as conn:
        import jarvis_engine

        jarvis_engine.ensure_default_vault(conn)
    server.start_background_sync()
    httpd: ThreadingHTTPServer | None = None
    if not _port_open(args.host, args.port):
        httpd = ThreadingHTTPServer((args.host, args.port), server.PaperDBHandler)
        srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        srv_thread.start()
        # Wait briefly until HTTP responds cleanly
        for _ in range(25):
            if _port_open(args.host, args.port):
                break
            time.sleep(0.05)

    try:
        if args.no_tray or os.name != "nt":
            open_app_window(f"http://{args.host}:{args.port}/{args.hash}")
            if httpd is not None and not args.no_tray:
                while True:
                    time.sleep(1)
        else:
            run_winforms_tray(args.host, args.port, args.hash)
    finally:
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    main()
