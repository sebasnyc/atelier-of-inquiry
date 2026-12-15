"""Windows installer, knowledge hydrator, shortcut & Add/Remove Programs manager for A.T.E.L.I.E.R."""

from __future__ import annotations

import argparse
import importlib.util
import io
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

DEFAULT_INSTALL_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "ATELIER"
REPO_GIT_URL = "https://github.com/sebasnyc/atelier-of-inquiry.git"
REPO_ZIP_URL = "https://github.com/sebasnyc/atelier-of-inquiry/archive/refs/heads/main.zip"
SITE_URL = "https://sebasnyc.github.io/atelier-of-inquiry"


def _find_git() -> str | None:
    hit = shutil.which("git")
    if hit:
        return hit
    for cand in (
        Path(r"C:\Program Files\Git\cmd\git.exe"),
        Path(r"C:\Program Files (x86)\Git\cmd\git.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Git" / "cmd" / "git.exe",
    ):
        if cand.is_file():
            return str(cand)
    return None


# pip name -> import name where they differ (everything else: lower-case, "-" -> "_")
IMPORT_NAMES = {
    "pyside6": "PySide6",
    "faster-whisper": "faster_whisper",
    "sentence-transformers": "sentence_transformers",
    "sqlite-vec": "sqlite_vec",
    "marker-pdf": "marker",
    "winrt-windows.media.ocr": "winrt.windows.media.ocr",
    "winrt-windows.graphics.imaging": "winrt.windows.graphics.imaging",
    "winrt-windows.storage.streams": "winrt.windows.storage.streams",
}


def _marker_ok(marker: str) -> bool:
    """Tiny evaluator for the markers we use (sys_platform / os_name ==/!= 'x', joined by 'and')."""
    for part in (marker or "").split(" and "):
        m = re.fullmatch(r"\s*(sys_platform|os_name)\s*(==|!=)\s*[\"']([^\"']+)[\"']\s*", part)
        if not m:
            continue
        have = sys.platform if m.group(1) == "sys_platform" else os.name
        if (have == m.group(3)) != (m.group(2) == "=="):
            return False
    return True


def requirements(path: Path | None = None) -> list[tuple[str, str, str]]:
    """[(pip spec, pip name, import name)] for every active line of requirements.txt."""
    p = path or Path(__file__).resolve().parent / "requirements.txt"
    out: list[tuple[str, str, str]] = []
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return [("numpy", "numpy", "numpy"), ("pypdf", "pypdf", "pypdf")]
    for raw in lines:
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        spec, _, marker = line.partition(";")
        if marker and not _marker_ok(marker):
            continue
        spec = spec.strip()
        m = re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", spec)
        if not m:
            continue
        name = m.group(0)
        mod = IMPORT_NAMES.get(name.lower(), name.lower().replace("-", "_"))
        out.append((spec, name, mod))
    return out


def _importable(mod: str) -> bool:
    try:
        return importlib.util.find_spec(mod) is not None
    except (ImportError, ValueError):
        return False


def missing_packages(path: Path | None = None) -> list[tuple[str, str, str]]:
    return [r for r in requirements(path) if not _importable(r[2])]


def _ensure_python_deps() -> None:
    missing = missing_packages()
    if not missing:
        return
    print(f"[installer] Installing Python dependencies: {', '.join(r[1] for r in missing)}")
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--quiet", *[r[0] for r in missing]],
        check=True,
    )


def _sync_repo_files(install_dir: Path) -> None:
    install_dir.mkdir(parents=True, exist_ok=True)
    git_exe = _find_git()
    if git_exe:
        if (install_dir / ".git").is_dir():
            print(f"[installer] Pulling latest updates in {install_dir}...")
            subprocess.run(
                [git_exe, "-c", "http.sslBackend=openssl", "pull", "--ff-only", "origin", "main"],
                cwd=str(install_dir),
                check=False,
            )
            return
        if not any(install_dir.iterdir()):
            print(f"[installer] Cloning {REPO_GIT_URL} -> {install_dir}...")
            res = subprocess.run(
                [git_exe, "-c", "http.sslBackend=openssl", "clone", "--branch", "main", REPO_GIT_URL, str(install_dir)],
                check=False,
            )
            if res.returncode == 0:
                return

    print(f"[installer] Downloading latest repository snapshot from GitHub -> {install_dir}...")
    req = urllib.request.Request(REPO_ZIP_URL, headers={"User-Agent": "ATELIER-Installer/1.0"})
    with urllib.request.urlopen(req, timeout=40) as resp:
        zip_bytes = resp.read()
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            parts = Path(info.filename).parts
            if len(parts) < 2:
                continue
            rel = Path(*parts[1:])
            rel_posix = rel.as_posix()
            if rel_posix.startswith(("vault/", "papers/", "dist/")) or rel_posix == "papers_db.sqlite":
                continue
            dest = install_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(zf.read(info.filename))


def _ps_quote(value: str) -> str:
    return value.replace("'", "''")


def _register_windows_integration(install_dir: Path, *, autostart: bool = True) -> None:
    if os.name != "nt":
        return
    vbs_path = install_dir / "Atelier.vbs"
    icon_path = install_dir / "static" / "art" / "atelier_icon.ico"
    uninstall_cmd = f'"{sys.executable}" "{install_dir / "installer.py"}" --install-dir "{install_dir}" --uninstall'

    ps_script = f"""
$ErrorActionPreference = 'Stop'
$ws = New-Object -ComObject WScript.Shell
$desktop = [Environment]::GetFolderPath('Desktop')
if (-not $desktop -and $env:USERPROFILE) {{ $desktop = Join-Path $env:USERPROFILE 'Desktop' }}
$programs = [Environment]::GetFolderPath('Programs')
if (-not $programs -and $env:APPDATA) {{ $programs = Join-Path $env:APPDATA 'Microsoft\\Windows\\Start Menu\\Programs' }}
$lnkTargets = @()
if ($desktop -and (Test-Path $desktop)) {{ $lnkTargets += (Join-Path $desktop 'A.T.E.L.I.E.R..lnk') }}
if ($programs -and (Test-Path $programs)) {{ $lnkTargets += (Join-Path $programs 'A.T.E.L.I.E.R..lnk') }}
foreach ($lnkPath in $lnkTargets) {{
  $s = $ws.CreateShortcut($lnkPath)
  $s.TargetPath = 'wscript.exe'
  $s.Arguments = '"{_ps_quote(str(vbs_path))}"'
  $s.WorkingDirectory = '{_ps_quote(str(install_dir))}'
  $s.IconLocation = '{_ps_quote(str(icon_path))}'
  $s.Description = 'A.T.E.L.I.E.R. Desktop Companion & Obsidian Research Vault'
  $s.Save()
}}
$uninstKey = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\ATELIER'
New-Item -Path $uninstKey -Force | Out-Null
Set-ItemProperty -Path $uninstKey -Name 'DisplayName' -Value 'A.T.E.L.I.E.R. Desktop Companion'
Set-ItemProperty -Path $uninstKey -Name 'Publisher' -Value 'Atelier of Inquiry'
Set-ItemProperty -Path $uninstKey -Name 'DisplayIcon' -Value '{_ps_quote(str(icon_path))}'
Set-ItemProperty -Path $uninstKey -Name 'InstallLocation' -Value '{_ps_quote(str(install_dir))}'
Set-ItemProperty -Path $uninstKey -Name 'URLInfoAbout' -Value '{SITE_URL}'
Set-ItemProperty -Path $uninstKey -Name 'UninstallString' -Value '{_ps_quote(uninstall_cmd)}'
Set-ItemProperty -Path $uninstKey -Name 'NoModify' -Value 1 -Type DWord
Set-ItemProperty -Path $uninstKey -Name 'NoRepair' -Value 1 -Type DWord
$runKey = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run'
"""
    if autostart:
        ps_script += (
            f"Set-ItemProperty -Path $runKey -Name 'ATELIER' -Value 'wscript.exe \"{_ps_quote(str(vbs_path))}\"' \n"
        )
    else:
        ps_script += "Remove-ItemProperty -Path $runKey -Name 'ATELIER' -ErrorAction SilentlyContinue\n"

    subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], check=True)


def _uninstall_windows_integration(install_dir: Path) -> None:
    if os.name != "nt":
        return
    ps_script = """
$desk = [Environment]::GetFolderPath('Desktop')
$prog = [Environment]::GetFolderPath('Programs')
if ($desk) {{ Remove-Item (Join-Path $desk 'A.T.E.L.I.E.R..lnk') -ErrorAction SilentlyContinue }}
if ($prog) {{ Remove-Item (Join-Path $prog 'A.T.E.L.I.E.R..lnk') -ErrorAction SilentlyContinue }}
Remove-Item 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\ATELIER' -Recurse -ErrorAction SilentlyContinue
Remove-ItemProperty -Path 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run' -Name 'ATELIER' -ErrorAction SilentlyContinue
"""
    subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], check=False)
    print(f"[installer] Removed A.T.E.L.I.E.R. shortcuts and Windows startup/uninstall entries (data preserved at {install_dir}).")


def _hydrate_knowledge(install_dir: Path, *, offline_only: bool = False) -> None:
    code = "\n".join(
        [
            "import json",
            "from pathlib import Path",
            "import db, jarvis_engine, updater",
            "db.init_db()",
            "with db.get_connection() as c:",
            "    jarvis_engine.ensure_default_vault(c)",
            f"local_dir = Path('site') if {offline_only!r} else None",
            "res = updater.sync_knowledge_from_website(local_site_dir=local_dir, force=True, timeout=20)",
            "print('[installer] Knowledge sync:', json.dumps(res))",
        ]
    )
    subprocess.run([sys.executable, "-c", code], cwd=str(install_dir), check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Install or update A.T.E.L.I.E.R. Desktop Companion.")
    parser.add_argument("--install-dir", default=str(DEFAULT_INSTALL_DIR), help="Target installation folder")
    parser.add_argument("--in-place", action="store_true", help="Install/configure using the current script folder")
    parser.add_argument("--autostart", action="store_true", default=True, help="Register A.T.E.L.I.E.R. to start with Windows (default)")
    parser.add_argument("--no-autostart", dest="autostart", action="store_false", help="Do not register Windows startup auto-run")
    parser.add_argument("--no-launch", action="store_true", help="Do not launch the app when installation completes")
    parser.add_argument("--offline", action="store_true", help="Hydrate only from bundled site/ knowledge files")
    parser.add_argument("--uninstall", action="store_true", help="Remove Windows shortcuts and registry entries")
    args = parser.parse_args()

    here = Path(__file__).resolve().parent
    install_dir = here if args.in_place else Path(args.install_dir).expanduser().resolve()

    if args.uninstall:
        _uninstall_windows_integration(install_dir)
        return 0

    if not args.in_place and install_dir != here:
        _sync_repo_files(install_dir)

    _ensure_python_deps()
    _hydrate_knowledge(install_dir, offline_only=args.offline)
    _register_windows_integration(install_dir, autostart=args.autostart)
    print(f"[installer] A.T.E.L.I.E.R. installed cleanly in {install_dir}")

    if not args.no_launch and os.name == "nt":
        vbs = install_dir / "Atelier.vbs"
        if vbs.is_file():
            subprocess.Popen(["wscript.exe", str(vbs)], cwd=str(install_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
