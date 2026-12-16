"""Safe start: a last-known-good marker, a count of failed starts, and a rollback offer.

app.py calls begin() first thing, failed() when startup raises, and mark_good() once the app has run for a
while. A start that never reached mark_good (hard crash, killed process) counts as failed at the next begin().
After two failed starts of a version that isn't the last good one, status() offers a rollback:
- git installs: `git reset --keep <good commit>` (refuses if it would lose local edits),
- zip installs: copy back the code snapshot taken when the good version last started,
- the installed .exe build: can't swap itself, so it says which release to reinstall.
A rollback also puts updates on hold so the broken version isn't pulled straight back.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import db

PATH = db.ROOT_DIR / "safe_start.json"
SNAP_DIR = db.ROOT_DIR / "versions"
FAILS_TO_OFFER = 2
RELEASES_URL = "https://github.com/sebasnyc/atelier-of-inquiry/releases"
_LOCK = threading.Lock()
_CODE_GLOBS = ("*.py", "*.txt", "*.json", "*.bat", "*.vbs", "*.ps1", "*.spec")
_CODE_DIRS = ("static", "scripts", "installer", "training")
_SKIP_JSON = {"companion_settings.json", "hub_settings.json", "privacy.json", "setup_state.json", "safe_start.json",
              "pc_actions_log.json", "portfolio.json"}


def _root() -> Path:
    return db.ROOT_DIR


def _read() -> dict[str, Any]:
    try:
        d = json.loads(PATH.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(d: dict[str, Any]) -> None:
    try:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=2), encoding="utf-8")
        os.replace(tmp, PATH)
    except OSError:
        pass


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def git_commit(root: Path | None = None) -> str:
    """HEAD commit read straight from .git (no git.exe needed)."""
    g = (root or _root()) / ".git"
    try:
        if g.is_file():  # worktree: "gitdir: ..."
            m = re.match(r"gitdir:\s*(.+)", g.read_text(encoding="utf-8").strip())
            g = Path(m.group(1)) if m else g
        head = (g / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref:"):
            return head[:40]
        ref = head.split(":", 1)[1].strip()
        common = g
        cd = g / "commondir"
        if cd.is_file():
            common = (g / cd.read_text(encoding="utf-8").strip()).resolve()
        for base in (g, common):
            f = base / ref
            if f.is_file():
                return f.read_text(encoding="utf-8").strip()[:40]
        for base in (g, common):
            pr = base / "packed-refs"
            if pr.is_file():
                for ln in pr.read_text(encoding="utf-8").splitlines():
                    if ln.endswith(" " + ref):
                        return ln.split()[0][:40]
    except (OSError, AttributeError):
        pass
    return ""


def _version() -> str:
    try:
        import version

        return str(version.__version__)
    except Exception:
        return "?"


def current() -> dict[str, str]:
    c = git_commit()
    v = _version()
    return {"id": f"{v}+{c[:7]}" if c else v, "version": v, "commit": c}


def install_kind() -> str:
    if getattr(sys, "frozen", False):
        return "frozen"
    return "git" if (_root() / ".git").exists() else "zip"


# ---------------------------------------------------------------------------
# Boot bookkeeping
# ---------------------------------------------------------------------------
def begin() -> dict[str, Any]:
    with _LOCK:
        d = _read()
        cur = current()
        boot = d.get("boot") or {}
        fails = d.setdefault("fails", {})
        if boot.get("state") == "starting" and boot.get("id") == cur["id"]:
            fails[cur["id"]] = int(fails.get(cur["id"], 0)) + 1
        d["boot"] = {**cur, "state": "starting", "started": _now()}
        _write(d)
    return status()


def failed(where: str = "startup") -> dict[str, Any]:
    with _LOCK:
        d = _read()
        cur = current()
        fails = d.setdefault("fails", {})
        fails[cur["id"]] = int(fails.get(cur["id"], 0)) + 1
        d["boot"] = {**cur, "state": "failed", "where": where, "started": (d.get("boot") or {}).get("started", _now())}
        _write(d)
    return status()


def mark_good() -> dict[str, Any]:
    """The app ran fine: remember this version (and snapshot its code on zip installs) as the one to fall back to."""
    with _LOCK:
        d = _read()
        cur = current()
        d.setdefault("fails", {})[cur["id"]] = 0
        d["boot"] = {**cur, "state": "ok", "started": (d.get("boot") or {}).get("started", _now())}
        good = [g for g in d.get("good") or [] if isinstance(g, dict) and g.get("id") != cur["id"]]
        entry = {**cur, "at": _now(), "snapshot": ""}
        if install_kind() == "zip":
            entry["snapshot"] = _snapshot(cur["id"])
        good.insert(0, entry)
        keep = good[:3]
        for old in good[3:]:
            if old.get("snapshot"):
                shutil.rmtree(old["snapshot"], ignore_errors=True)
        d["good"] = keep
        _write(d)
    return status()


def clean_exit() -> None:
    """A normal quit before mark_good() isn't a failed start."""
    with _LOCK:
        d = _read()
        b = d.get("boot") or {}
        if b.get("state") == "starting" and b.get("id") == current()["id"]:
            b["state"] = "exited"
            d["boot"] = b
            _write(d)


def _safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._+-]", "_", s)[:60]


def _code_files(root: Path) -> list[Path]:
    out: list[Path] = []
    for pat in _CODE_GLOBS:
        out += [p for p in root.glob(pat) if p.is_file() and p.name not in _SKIP_JSON]
    for sub in _CODE_DIRS:
        base = root / sub
        if base.is_dir():
            out += [p for p in base.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    return out


def _snapshot(vid: str) -> str:
    root = _root()
    dest = SNAP_DIR / _safe_name(vid)
    try:
        if dest.is_dir():
            return str(dest)
        tmp = dest.with_name(dest.name + ".part")
        shutil.rmtree(tmp, ignore_errors=True)
        for f in _code_files(root):
            t = tmp / f.relative_to(root)
            t.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, t)
        os.replace(tmp, dest)
        return str(dest)
    except OSError:
        return ""


# ---------------------------------------------------------------------------
# Status + rollback
# ---------------------------------------------------------------------------
def target(d: dict[str, Any] | None = None) -> dict[str, Any] | None:
    d = d if d is not None else _read()
    cur = current()["id"]
    return next((g for g in d.get("good") or [] if isinstance(g, dict) and g.get("id") != cur), None)


def status() -> dict[str, Any]:
    d = _read()
    cur = current()
    n = int((d.get("fails") or {}).get(cur["id"], 0))
    tgt = target(d)
    kind = install_kind()
    offer = n >= FAILS_TO_OFFER and tgt is not None
    msg = ""
    if offer:
        msg = (f"Atelier failed to start {n} times since it changed to {cur['version']}. "
               f"The last version that worked was {tgt['version']}.")
    return {"current": cur, "fails": n, "offer_rollback": offer, "target": tgt, "kind": kind, "message": msg,
            "hold": d.get("hold") or None, "boot": d.get("boot") or {}}


def _hold(bad: dict[str, str]) -> None:
    d = _read()
    d["hold"] = {"bad": bad["id"], "at": _now()}
    _write(d)
    try:
        import atelier_hub

        atelier_hub.save({"auto_update": False})
    except Exception:
        pass


def updates_on_hold() -> bool:
    return bool(_read().get("hold"))


def release_hold() -> dict[str, Any]:
    d = _read()
    d.pop("hold", None)
    _write(d)
    return status()


def rollback(runner: Any = None) -> dict[str, Any]:
    """Go back to the last good version. Ask the user first: this replaces the app's code files (never data)."""
    st = status()
    tgt = st["target"]
    if not tgt:
        return {"ok": False, "message": "There's no earlier working version on record."}
    bad = st["current"]
    kind = st["kind"]
    if kind == "frozen":
        return {"ok": False, "manual": True, "url": RELEASES_URL,
                "message": f"This build can't swap itself. Reinstall Atelier {tgt['version']} from the Releases page."}
    if kind == "git":
        if not tgt.get("commit"):
            return {"ok": False, "message": "The last good version has no commit on record."}
        git = shutil.which("git")
        run = runner or (lambda args: subprocess.run([git or "git", *args], cwd=str(_root()), capture_output=True, text=True, timeout=30,
                                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
        r = run(["reset", "--keep", tgt["commit"]])
        if getattr(r, "returncode", 1) != 0:
            return {"ok": False, "message": "Git refused the rollback (you may have local edits). Nothing was changed.",
                    "detail": str(getattr(r, "stderr", ""))[:300]}
    else:
        snap = Path(tgt.get("snapshot") or "")
        if not snap.is_dir():
            return {"ok": False, "message": "The saved copy of the last good version is missing."}
        root = _root()
        for f in snap.rglob("*"):
            if f.is_file():
                t = root / f.relative_to(snap)
                t.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, t)
    _hold(bad)
    with _LOCK:
        d = _read()
        d.setdefault("fails", {})[bad["id"]] = 0
        d["boot"] = {}
        _write(d)
    return {"ok": True, "message": f"Rolled back to {tgt['version']}. Updates are paused until you turn them back on. Restart Atelier.",
            "restart": True}


def ask_rollback_native(st: dict[str, Any]) -> bool:
    """Windows: a plain Yes/No box before the UI exists. Elsewhere returns False (the Doctor shows the offer)."""
    if os.name != "nt" or not st.get("offer_rollback"):
        return False
    try:
        import ctypes

        text = st["message"] + "\n\nRoll back to the version that worked? Your library, notes and settings stay as they are."
        MB_YESNO, MB_ICONWARNING, IDYES = 0x4, 0x30, 6
        return ctypes.windll.user32.MessageBoxW(None, text, "Atelier", MB_YESNO | MB_ICONWARNING) == IDYES
    except Exception:
        return False


def tell_native(title: str, text: str) -> None:
    if os.name != "nt":
        print(f"[{title}] {text}", file=sys.stderr)
        return
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
    except Exception:
        print(f"[{title}] {text}", file=sys.stderr)
