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


def _ps_quote(value: str) -> str:
    return value.replace("'", "''")


def install_desktop_shortcut() -> Path:
    vbs_launcher = ROOT_DIR / "Atelier.vbs"
    fallback_desktop = Path.home() / "Desktop"
    ps_script = (
        "$desktop = [Environment]::GetFolderPath('Desktop'); "
        f"if (-not $desktop) {{ $desktop = '{_ps_quote(str(fallback_desktop))}' }}; "
        "$shortcutPath = Join-Path $desktop 'A.T.E.L.I.E.R.lnk'; "
        "$ws = New-Object -ComObject WScript.Shell; "
        "$s = $ws.CreateShortcut($shortcutPath); "
        "$s.TargetPath = 'wscript.exe'; "
        f"$s.Arguments = '\"{_ps_quote(str(vbs_launcher))}\"'; "
        f"$s.WorkingDirectory = '{_ps_quote(str(ROOT_DIR))}'; "
        f"$s.IconLocation = '{_ps_quote(str(ICON_PATH))}'; "
        "$s.Description = 'A.T.E.L.I.E.R. — Desktop Companion & Obsidian Research Vault'; "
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
    return Path(out) if out else (fallback_desktop / "A.T.E.L.I.E.R.lnk")


def run_winforms_tray(host: str, port: int, initial_hash: str) -> None:
    """Host persistent Windows System Tray icon with Companion HUD, Obsidian Studio, and Website modes."""
    base_url = f"http://{host}:{port}"
    open_app_window(f"{base_url}/{initial_hash}", companion_hud=(initial_hash == "#companion"))

    browser_path = _ps_quote(str(_find_app_browser() or ""))
    prof_base = _ps_quote(str(Path(os.environ.get("LOCALAPPDATA", str(ROOT_DIR))) / "AtelierCompanion"))
    vault_dir = _ps_quote(str(ROOT_DIR / "vault"))
    root_dir_ps = _ps_quote(str(ROOT_DIR))
    vbs_path_ps = _ps_quote(str(ROOT_DIR / "Atelier.vbs"))
    icon_path_ps = _ps_quote(str(ICON_PATH))

    ps_tray = f"""
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$browser = '{browser_path}'
$profBase = '{prof_base}'
$baseUrl = '{base_url}'
$rootDir = '{root_dir_ps}'
$vbsPath = '{vbs_path_ps}'
$iconPath = '{icon_path_ps}'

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
$tray.Icon = New-Object System.Drawing.Icon($iconPath)
$tray.Text = 'A.T.E.L.I.E.R. — Desktop Companion & Vault'
$tray.Visible = $true

$menu = New-Object System.Windows.Forms.ContextMenuStrip
$mComp = $menu.Items.Add('Open A.T.E.L.I.E.R. Companion (HUD)')
$mNotes = $menu.Items.Add('Open Obsidian Notes Studio')
$mDaily = $menu.Items.Add("Open Today's Daily Note")
$mClip = $menu.Items.Add('Capture Clipboard to Daily Note')
[void]$menu.Items.Add('-')
$mArchive = $menu.Items.Add('Open 101-Paper Archive (App)')
$mGraph = $menu.Items.Add('Open Knowledge Graph (App)')
$mWeb = $menu.Items.Add('Open Website in Browser')
$mVaultDir = $menu.Items.Add('Open Local Vault Folder')
[void]$menu.Items.Add('-')
$mShortcut = $menu.Items.Add('Create Desktop Shortcut')
$mUpdate = $menu.Items.Add('Sync Website & Updates')
$mQuit = $menu.Items.Add('Quit A.T.E.L.I.E.R.')

$mComp.Add_Click({{ Launch-AppView '#companion' $true }})
$mNotes.Add_Click({{ Launch-AppView '#notes' $false }})
$mDaily.Add_Click({{ Launch-AppView '#daily' $false }})
$mClip.Add_Click({{
  try {{
    $clipText = [System.Windows.Forms.Clipboard]::GetText()
    if ([string]::IsNullOrWhiteSpace($clipText)) {{
      $tray.ShowBalloonTip(3000, 'A.T.E.L.I.E.R.', 'Clipboard has no text to capture.', [System.Windows.Forms.ToolTipIcon]::Warning)
      return
    }}
    $json = (@{{ text = $clipText.Trim() }} | ConvertTo-Json -Compress)
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($json)
    $resp = Invoke-RestMethod -Uri "$baseUrl/api/vault/daily/append" -Method Post -Body $bytes -ContentType 'application/json; charset=utf-8' -TimeoutSec 10
    $tray.ShowBalloonTip(3500, 'A.T.E.L.I.E.R. — Daily Note', "Captured clipboard to $($resp.rel_path).", [System.Windows.Forms.ToolTipIcon]::Info)
  }} catch {{
    $tray.ShowBalloonTip(3500, 'A.T.E.L.I.E.R. — Daily Note', "Clipboard capture failed: $($_.Exception.Message)", [System.Windows.Forms.ToolTipIcon]::Error)
  }}
}})
$mArchive.Add_Click({{ Launch-AppView '#archive' $false }})
$mGraph.Add_Click({{ Launch-AppView '#graph' $false }})
$mWeb.Add_Click({{ Start-Process "$baseUrl/" }})
$mVaultDir.Add_Click({{ Start-Process 'explorer.exe' '{vault_dir}' }})
$mShortcut.Add_Click({{
  try {{
    $desktop = [Environment]::GetFolderPath('Desktop')
    $shortcutPath = Join-Path $desktop 'A.T.E.L.I.E.R.lnk'
    $ws = New-Object -ComObject WScript.Shell
    $s = $ws.CreateShortcut($shortcutPath)
    $s.TargetPath = 'wscript.exe'
    $s.Arguments = '"' + $vbsPath + '"'
    $s.WorkingDirectory = $rootDir
    $s.IconLocation = $iconPath
    $s.Description = 'A.T.E.L.I.E.R. — Desktop Companion & Obsidian Research Vault'
    $s.Save()
    $tray.ShowBalloonTip(3500, 'A.T.E.L.I.E.R.', 'Created Desktop shortcut: A.T.E.L.I.E.R.lnk', [System.Windows.Forms.ToolTipIcon]::Info)
  }} catch {{
    $tray.ShowBalloonTip(3500, 'A.T.E.L.I.E.R.', "Failed to create Desktop shortcut: $($_.Exception.Message)", [System.Windows.Forms.ToolTipIcon]::Error)
  }}
}})
$mUpdate.Add_Click({{
  try {{
    $resp = Invoke-RestMethod -Uri "$baseUrl/api/app/update" -Method Post -Body '{{}}' -ContentType 'application/json' -TimeoutSec 25
    $ws = $resp.website_sync
    $kNote = if ($ws -and $ws.paper_count) {{ " Knowledge: $($ws.paper_count) papers, $($ws.chunk_count) chunks." }} else {{ "" }}
    if ($resp.status -eq 'updated') {{
      $tray.ShowBalloonTip(4000, 'A.T.E.L.I.E.R. — Updated', "Synced to $($resp.commit).$kNote", [System.Windows.Forms.ToolTipIcon]::Info)
      Launch-AppView '#companion' $true
    }} elseif ($resp.status -eq 'up_to_date') {{
      $tray.ShowBalloonTip(3500, 'A.T.E.L.I.E.R. — Up to date', "Code & website knowledge are in sync ($($resp.commit)).$kNote", [System.Windows.Forms.ToolTipIcon]::Info)
    }} elseif ($resp.status -eq 'dirty_skipped') {{
      $tray.ShowBalloonTip(4000, 'A.T.E.L.I.E.R. — Synced knowledge', "Website knowledge synced; local code edits skipped pull.$kNote", [System.Windows.Forms.ToolTipIcon]::Warning)
    }} else {{
      $detail = if ($resp.detail) {{ ": $($resp.detail)" }} else {{ "" }}
      $tray.ShowBalloonTip(4000, 'A.T.E.L.I.E.R. — Update notice', "Status: $($resp.status)$detail$kNote", [System.Windows.Forms.ToolTipIcon]::Info)
    }}
  }} catch {{
    $tray.ShowBalloonTip(3500, 'A.T.E.L.I.E.R. — Update error', "Unable to reach update service: $($_.Exception.Message)", [System.Windows.Forms.ToolTipIcon]::Error)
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
    parser.add_argument(
        "--create-shortcut",
        "--install-shortcut",
        dest="create_shortcut",
        action="store_true",
        help="Create A.T.E.L.I.E.R.lnk Desktop shortcut",
    )
    args = parser.parse_args()

    if args.create_shortcut:
        lnk = install_desktop_shortcut()
        print(f"Created shortcut: {lnk}")
        return

    if not args.no_auto_update:
        try:
            upd = updater.check_and_pull_update(apply=True, timeout=6)
            if upd.get("status") == "updated" and upd.get("ahead", 0) > 0:
                print(f"[updater] Updated code to {upd.get('commit')}; restarting launcher...")
                os.execv(sys.executable, [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:], "--no-auto-update"])
        except Exception:
            pass

    db.init_db()
    with db.get_connection() as conn:
        paper_cnt = int(conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0])
        jarvis_engine.ensure_default_vault(conn)
    if paper_cnt == 0 and not args.no_auto_update:
        try:
            updater.sync_knowledge_from_website(force=True, timeout=15)
        except Exception:
            pass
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
