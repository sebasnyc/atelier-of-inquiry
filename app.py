"""Desktop companion & Windows system-tray launcher for A.T.E.L.I.E.R. & Obsidian Vault."""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT_DIR))

import db  # noqa: E402
import jarvis_engine  # noqa: E402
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


def _get_work_area() -> tuple[int, int]:
    """Return primary screen (width, height) cleanly on Windows."""
    if os.name == "nt":
        try:
            import ctypes

            user32 = ctypes.windll.user32
            return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))
        except Exception:
            pass
    return 1440, 900


def open_app_window(url: str, *, companion_hud: bool = False) -> None:
    browser = _find_app_browser()
    profile_base = Path(os.environ.get("LOCALAPPDATA", str(ROOT_DIR))) / "AtelierCompanion"
    profile_dir = profile_base / ("CompanionHUD" if companion_hud else "WorkspaceStudio")
    profile_dir.mkdir(parents=True, exist_ok=True)
    if browser:
        sw, sh = _get_work_area()
        if companion_hud:
            w, h = 470, min(840, max(640, sh - 80))
            x, y = max(20, sw - w - 24), max(20, (sh - h) // 2)
        else:
            w, h = min(1440, sw - 40), min(920, sh - 60)
            x, y = max(12, (sw - w) // 2), max(12, (sh - h) // 2)
        subprocess.Popen(
            [
                str(browser),
                f"--app={url}",
                f"--user-data-dir={profile_dir}",
                f"--window-size={w},{h}",
                f"--window-position={x},{y}",
                "--no-first-run",
                "--no-default-browser-check",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        webbrowser.open(url)


def install_desktop_shortcut() -> Path:
    desktop = Path.home() / "Desktop"
    shortcut = desktop / "Atelier.lnk"
    vbs_launcher = ROOT_DIR / "Atelier.vbs"
    ps_script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{str(shortcut)}'); "
        "$s.TargetPath = 'wscript.exe'; "
        f"$s.Arguments = '\"{str(vbs_launcher)}\"'; "
        f"$s.WorkingDirectory = '{str(ROOT_DIR)}'; "
        f"$s.IconLocation = '{str(ICON_PATH)}'; "
        "$s.Description = 'A.T.E.L.I.E.R. — Desktop Companion & Obsidian Research Vault'; "
        "$s.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], check=True)
    return shortcut


def run_winforms_tray(host: str, port: int, initial_hash: str) -> None:
    """Host persistent Windows System Tray icon with Companion HUD, Obsidian Studio, and Website modes."""
    base_url = f"http://{host}:{port}"
    open_app_window(f"{base_url}/{initial_hash}", companion_hud=(initial_hash == "#companion"))

    browser_path = str(_find_app_browser() or "")
    prof_base = str(Path(os.environ.get("LOCALAPPDATA", str(ROOT_DIR))) / "AtelierCompanion")
    vault_dir = str(ROOT_DIR / "vault")

    ps_tray = f"""
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$browser = '{browser_path}'
$profBase = '{prof_base}'
$baseUrl = '{base_url}'

function Launch-AppView($hash, $isHud) {{
  $u = "$baseUrl/$hash"
  $prof = Join-Path $profBase $(if ($isHud) {{ 'CompanionHUD' }} else {{ 'WorkspaceStudio' }})
  $area = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
  if ($isHud) {{
    $w = 470; $h = [Math]::Min(840, [Math]::Max(640, $area.Height - 40))
    $x = [Math]::Max(16, $area.Right - $w - 20); $y = [Math]::Max(16, $area.Top + [int](($area.Height - $h) / 2))
  }} else {{
    $w = [Math]::Min(1440, $area.Width - 32); $h = [Math]::Min(920, $area.Height - 36)
    $x = [Math]::Max(12, $area.Left + [int](($area.Width - $w) / 2)); $y = [Math]::Max(12, $area.Top + 16)
  }}
  if ($browser -and (Test-Path $browser)) {{
    Start-Process -FilePath $browser -ArgumentList @("--app=$u", "--user-data-dir=$prof", "--window-size=$w,$h", "--window-position=$x,$y", "--no-first-run")
  }} else {{
    Start-Process $u
  }}
}}

$tray = New-Object System.Windows.Forms.NotifyIcon
$tray.Icon = New-Object System.Drawing.Icon('{str(ICON_PATH)}')
$tray.Text = 'A.T.E.L.I.E.R. — Desktop Companion & Vault'
$tray.Visible = $true

$menu = New-Object System.Windows.Forms.ContextMenuStrip
$mComp = $menu.Items.Add('Open A.T.E.L.I.E.R. Companion (HUD)')
$mNotes = $menu.Items.Add('Open Obsidian Notes Studio')
$mDaily = $menu.Items.Add("Open Today's Daily Note")
[void]$menu.Items.Add('-')
$mArchive = $menu.Items.Add('Open 101-Paper Archive (App)')
$mGraph = $menu.Items.Add('Open Knowledge Graph (App)')
$mWeb = $menu.Items.Add('Open Website in Browser')
$mVaultDir = $menu.Items.Add('Open Local Vault Folder')
[void]$menu.Items.Add('-')
$mUpdate = $menu.Items.Add('Check for Updates')
$mQuit = $menu.Items.Add('Quit A.T.E.L.I.E.R.')

$mComp.Add_Click({{ Launch-AppView '#companion' $true }})
$mNotes.Add_Click({{ Launch-AppView '#notes' $false }})
$mDaily.Add_Click({{ Launch-AppView '#daily' $false }})
$mArchive.Add_Click({{ Launch-AppView '#archive' $false }})
$mGraph.Add_Click({{ Launch-AppView '#graph' $false }})
$mWeb.Add_Click({{ Start-Process "$baseUrl/" }})
$mVaultDir.Add_Click({{ Start-Process 'explorer.exe' '{vault_dir}' }})
$mUpdate.Add_Click({{
  try {{
    $resp = Invoke-RestMethod -Uri "$baseUrl/api/app/update" -Method Post -Body '{{}}' -ContentType 'application/json' -TimeoutSec 15
    $msg = if ($resp.status -eq 'updated') {{ "Updated to $($resp.commit)." }} elseif ($resp.status -eq 'up_to_date') {{ "Already up to date ($($resp.commit))." }} else {{ "Update check: $($resp.status)" }}
    $tray.ShowBalloonTip(3500, 'A.T.E.L.I.E.R.', $msg, [System.Windows.Forms.ToolTipIcon]::Info)
    if ($resp.status -eq 'updated') {{ Launch-AppView '#companion' $true }}
  }} catch {{
    $tray.ShowBalloonTip(3000, 'A.T.E.L.I.E.R.', 'Unable to reach update service.', [System.Windows.Forms.ToolTipIcon]::Warning)
  }}
}})
$mQuit.Add_Click({{
  $tray.Visible = $false
  $tray.Dispose()
  [System.Windows.Forms.Application]::Exit()
}})

$tray.ContextMenuStrip = $menu
$tray.Add_DoubleClick({{ Launch-AppView '#companion' $true }})
[System.Windows.Forms.Application]::Run()
"""
    subprocess.run(
        ["powershell", "-NoProfile", "-STA", "-Command", ps_tray],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Launch A.T.E.L.I.E.R. Desktop Companion & Obsidian App.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--hash", default="#companion", help="Initial view (#companion, #notes, #daily, #atelier, #archive, #graph)")
    parser.add_argument("--no-tray", action="store_true", help="Open window without tray daemon")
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
        jarvis_engine.ensure_default_vault(conn)
    server.start_background_sync()

    httpd: ThreadingHTTPServer | None = None
    if not _port_open(args.host, args.port):
        httpd = ThreadingHTTPServer((args.host, args.port), server.PaperDBHandler)
        srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        srv_thread.start()
        for _ in range(25):
            if _port_open(args.host, args.port):
                break
            time.sleep(0.05)

    try:
        if args.no_tray or os.name != "nt":
            open_app_window(f"http://{args.host}:{args.port}/{args.hash}", companion_hud=(args.hash == "#companion"))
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
