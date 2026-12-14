"""Build standalone Windows installer executable dist/ATELIER-Setup.exe via built-in iexpress.exe."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DIST_DIR = ROOT_DIR / "dist"


def build_setup_exe() -> Path:
    iexpress = shutil.which("iexpress.exe") or r"C:\Windows\System32\iexpress.exe"
    if not Path(iexpress).is_file():
        raise FileNotFoundError("Windows iexpress.exe not found")

    ps_installer = ROOT_DIR / "Install-ATELIER.ps1"
    if not ps_installer.is_file():
        raise FileNotFoundError(f"Missing {ps_installer}")

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    out_exe = DIST_DIR / "ATELIER-Setup.exe"
    if out_exe.exists():
        out_exe.unlink()

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        shutil.copy2(ps_installer, tmp_dir / "Install-ATELIER.ps1")
        cmd_shim = tmp_dir / "LaunchInstall.cmd"
        cmd_shim.write_text(
            "@echo off\r\npowershell.exe -NoProfile -ExecutionPolicy Bypass -File \"%~dp0Install-ATELIER.ps1\"\r\n",
            encoding="ascii",
        )
        sed_path = tmp_dir / "atelier_setup.sed"
        sed_content = f"""[Version]
Class=IEXPRESS
SEDVersion=3
[Options]
PackagePurpose=InstallApp
ShowInstallProgramWindow=0
HideExtractAnimation=0
UseLongFileName=1
InsideCompressed=0
CAB_FixedSize=0
CAB_ResvCodeSigning=0
RebootMode=N
InstallPrompt=Install A.T.E.L.I.E.R. Desktop Companion & sync knowledge with the Atelier of Inquiry website?
DisplayLicense=
FinishMessage=A.T.E.L.I.E.R. Desktop Companion installation completed.
TargetName={out_exe}
FriendlyName=A.T.E.L.I.E.R. Desktop Companion Installer
AppLaunched=LaunchInstall.cmd
PostInstallCmd=<None>
AdminQuietInstCmd=
UserQuietInstCmd=
SourceFiles=SourceFiles
[Strings]
FILE0="LaunchInstall.cmd"
FILE1="Install-ATELIER.ps1"
[SourceFiles]
SourceFiles0={tmp_dir}
[SourceFiles0]
%FILE0%=
%FILE1%=
"""
        sed_path.write_text(sed_content, encoding="ascii")
        subprocess.run([str(iexpress), "/N", str(sed_path)], check=True)

    if not out_exe.is_file() or out_exe.stat().st_size < 10240:
        raise RuntimeError(f"Failed to produce valid {out_exe}")
    print(f"Built Windows installer: {out_exe} ({out_exe.stat().st_size:,} bytes)")
    return out_exe


if __name__ == "__main__":
    build_setup_exe()
