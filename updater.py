"""Auto-updater and live asset signature tracker for Atelier of Inquiry / J.A.R.V.I.S."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import db
import rag_engine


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


def _run_git(args: list[str], *, ssl_openssl: bool = False, timeout: int = 10) -> subprocess.CompletedProcess[str]:
    git_exe = _find_git()
    if not git_exe:
        raise FileNotFoundError("git executable not found")
    cmd = [git_exe]
    if ssl_openssl:
        cmd.extend(["-c", "http.sslBackend=openssl"])
    cmd.extend(args)
    return subprocess.run(
        cmd,
        cwd=str(db.ROOT_DIR),
        capture_output=True,
        text=True,
        timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def get_ui_signature() -> str:
    """Fast digest over UI + portfolio files so the running desktop window detects updates immediately."""
    h = hashlib.sha256()
    for rel in ("static/index.html", "static/manifest.json", "portfolio.json"):
        p = db.ROOT_DIR / rel
        if p.is_file():
            st = p.stat()
            h.update(f"{rel}:{st.st_mtime_ns}:{st.st_size};".encode("utf-8"))
    return h.hexdigest()[:12]


def get_app_version() -> dict[str, Any]:
    git_exe = _find_git()
    info: dict[str, Any] = {
        "git_available": bool(git_exe and (db.ROOT_DIR / ".git").exists()),
        "commit": "unknown",
        "branch": "main",
        "dirty": False,
        "ui_sig": get_ui_signature(),
    }
    if not info["git_available"]:
        return info
    try:
        r_sha = _run_git(["rev-parse", "--short", "HEAD"], timeout=4)
        if r_sha.returncode == 0:
            info["commit"] = r_sha.stdout.strip()
        r_br = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], timeout=4)
        if r_br.returncode == 0:
            info["branch"] = r_br.stdout.strip()
        r_st = _run_git(["status", "--porcelain"], timeout=4)
        if r_st.returncode == 0:
            info["dirty"] = bool(r_st.stdout.strip())
    except Exception:
        pass
    return info


def check_and_pull_update(*, apply: bool = True, timeout: int = 8) -> dict[str, Any]:
    """Fetch origin/<branch> and fast-forward pull when clean. Safe if offline or unconfigured."""
    ver = get_app_version()
    if not ver["git_available"]:
        return {"status": "no_git", **ver, "ahead": 0, "needs_reload": False}

    branch = ver["branch"] or "main"
    try:
        r_rem = _run_git(["remote", "get-url", "origin"], timeout=3)
        if r_rem.returncode != 0:
            return {"status": "no_remote", **ver, "ahead": 0, "needs_reload": False}

        r_fetch = _run_git(["fetch", "origin", branch, "--quiet"], ssl_openssl=True, timeout=timeout)
        if r_fetch.returncode != 0:
            return {
                "status": "offline",
                **ver,
                "ahead": 0,
                "needs_reload": False,
                "detail": (r_fetch.stderr or "").strip()[:180],
            }

        r_cnt = _run_git(["rev-list", "--count", f"HEAD..origin/{branch}"], timeout=4)
        ahead = int(r_cnt.stdout.strip() or "0") if r_cnt.returncode == 0 else 0
        if ahead == 0:
            return {"status": "up_to_date", **ver, "ahead": 0, "needs_reload": False}

        if not apply:
            return {"status": "update_available", **ver, "ahead": ahead, "needs_reload": False}

        if ver["dirty"]:
            return {
                "status": "dirty_skipped",
                **ver,
                "ahead": ahead,
                "needs_reload": False,
                "message": "Remote updates ready, but local uncommitted changes exist.",
            }

        old_commit = ver["commit"]
        r_pull = _run_git(["pull", "--ff-only", "origin", branch], ssl_openssl=True, timeout=timeout + 6)
        if r_pull.returncode != 0:
            return {
                "status": "pull_failed",
                **ver,
                "ahead": ahead,
                "needs_reload": False,
                "detail": (r_pull.stderr or "").strip()[:220],
            }

        db.init_db()
        with db.get_connection() as conn:
            rag_engine.index_all_papers(conn, force=False)
        new_ver = get_app_version()
        return {
            "status": "updated",
            "old_commit": old_commit,
            "commit": new_ver["commit"],
            "branch": new_ver["branch"],
            "dirty": new_ver["dirty"],
            "ui_sig": new_ver["ui_sig"],
            "ahead": ahead,
            "needs_reload": True,
        }
    except subprocess.TimeoutExpired:
        return {"status": "offline", **ver, "ahead": 0, "needs_reload": False, "detail": "Git fetch timed out"}
    except Exception as exc:
        return {"status": "error", **ver, "ahead": 0, "needs_reload": False, "detail": str(exc)[:180]}
