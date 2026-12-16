# PyInstaller build specification for A.T.E.L.I.E.R. Desktop Companion
from pathlib import Path
from PyInstaller.utils.hooks import copy_metadata

base = Path(SPECPATH)

datas = [
    (str(base / "static"), "static"),
    (str(base / "site" / "knowledge_manifest.json"), "site"),
    (str(base / "portfolio.json"), "."),
    (str(base / "LICENSE.md"), "."),
    (str(base / "NOTICE.txt"), "."),
    (str(base / "models.json"), "."),
    (str(base / "data" / "semantic" / "glossary.json"), "data/semantic"),
] + (
    # gitignored build output: bundled only when present (offline first-run seed); otherwise the app syncs from the website
    [(str(base / "site" / "knowledge_bundle.json.gz"), "site")] if (base / "site" / "knowledge_bundle.json.gz").is_file() else []
) + copy_metadata("PySide6") + copy_metadata("numpy") + copy_metadata("pypdf") + copy_metadata("keyring")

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
        "atelier_tools",
        "atelier_pc",
        "atelier_screen",
        "atelier_hub",
        "atelier_semantic",
        "atelier_backup",
        "atelier_connectors",
        "atelier_memory",
        "atelier_study",
        "atelier_wake",
        "atelier_extract",
        "atelier_scheduler",
        "atelier_mcp",
        # r2-cmds
        "atelier_commands",
        # r2-voice
        "atelier_hearing", "atelier_holdkey",
        # r2-presence
        "atelier_presence", "atelier_claudecode", "atelier_quick",
        # r2-health
        "atelier_doctor", "atelier_health_api", "atelier_me", "atelier_privacy",
        "atelier_report", "atelier_safestart", "atelier_secrets", "atelier_setup",
        # r2-library
        "atelier_lib2", "atelier_fsrs", "atelier_honest", "atelier_courses", "atelier_decks",
        "atelier_reader", "atelier_explain", "atelier_mathcheck", "atelier_handouts",
        "atelier_feedback", "atelier_buddy", "atelier_arxiv_new", "atelier_notebook",
        # r2-agent
        "atelier_agent", "atelier_agent_api", "atelier_agent_guard", "atelier_query", "atelier_toolpick",
        "atelier_trust", "atelier_wakebrain", "atelier_web",
        # r2-desk
        "atelier_desk", "atelier_uia", "atelier_clipboard", "atelier_focus", "atelier_push", "atelier_mcpc", "atelier_deskqt",
        "psutil",
        "faster_whisper",
        "ctranslate2",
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
