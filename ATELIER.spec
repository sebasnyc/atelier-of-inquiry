# PyInstaller build specification for A.T.E.L.I.E.R. Desktop Companion
from pathlib import Path
from PyInstaller.utils.hooks import copy_metadata

base = Path(SPECPATH)

datas = [
    (str(base / "static"), "static"),
    (str(base / "site" / "knowledge_manifest.json"), "site"),
    (str(base / "site" / "knowledge_bundle.json.gz"), "site"),
    (str(base / "portfolio.json"), "."),
    (str(base / "LICENSE.md"), "."),
    (str(base / "NOTICE.txt"), "."),
] + copy_metadata("PySide6") + copy_metadata("numpy") + copy_metadata("pypdf") + copy_metadata("keyring")

a = Analysis(
    [str(base / "app.py")],
    pathex=[str(base)],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineCore",
        "PySide6.QtNetwork",
        "numpy",
        "pypdf",
        "atelier_brain",
        "atelier_voice",
        "atelier_companion",
        "psutil",
        "keyring",
        "keyring.backends",
        "keyring.backends.Windows",
        "win32ctypes.core",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["matplotlib", "tkinter", "PyQt5", "PyQt6", "scipy"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ATELIER",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(base / "static" / "art" / "atelier_icon.ico"),
    version=str(base / "installer" / "version_info.txt"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="ATELIER",
)
