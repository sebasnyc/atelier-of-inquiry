"""Auto-updater and equivocal website<->app knowledge sync for A.T.E.L.I.E.R."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

import db
import rag_engine
import version

SITE_BASE_URL = "https://sebasnyc.github.io/atelier-of-inquiry"
REPO_URL = "https://github.com/sebasnyc/atelier-of-inquiry.git"
REPO_ARCHIVE_URL = "https://github.com/sebasnyc/atelier-of-inquiry/archive/refs/heads/main.zip"
RELEASES_API_URL = "https://api.github.com/repos/sebasnyc/atelier-of-inquiry/releases/latest"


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


def _run_git(
    args: list[str], *, ssl_openssl: bool = False, timeout: int = 10
) -> subprocess.CompletedProcess[str]:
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
    """Fast digest over UI + portfolio + synced knowledge files."""
    h = hashlib.sha256()
    candidates = [
        ("static/index.html", db.STATIC_DIR / "index.html"),
        ("static/manifest.json", db.STATIC_DIR / "manifest.json"),
        ("portfolio.json", db.PORTFOLIO_PATH),
        ("site/knowledge_manifest.json", db.BUNDLE_DIR / "site" / "knowledge_manifest.json"),
    ]
    for rel, p in candidates:
        if p.is_file():
            st = p.stat()
            h.update(f"{rel}:{st.st_mtime_ns}:{st.st_size};".encode("utf-8"))
    return h.hexdigest()[:12]


def _get_local_knowledge_state() -> dict[str, Any]:
    state: dict[str, Any] = {
        "knowledge_hash": "",
        "knowledge_synced_at": "",
        "paper_count": 0,
        "chunk_count": 0,
    }
    try:
        db.init_db()
        with db.get_connection() as conn:
            state["knowledge_hash"] = db.get_meta(conn, "website_knowledge_hash", "")
            state["knowledge_synced_at"] = db.get_meta(conn, "website_synced_at", "")
            state["paper_count"] = int(conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0])
            state["chunk_count"] = int(conn.execute("SELECT COUNT(*) FROM paper_chunks").fetchone()[0])
    except Exception:
        pass
    return state


def get_app_version() -> dict[str, Any]:
    git_exe = _find_git()
    kstate = _get_local_knowledge_state()
    info: dict[str, Any] = {
        "app_version": getattr(version, "__version__", "1.1.0"),
        "frozen": bool(db.IS_FROZEN),
        "git_available": bool(not db.IS_FROZEN and git_exe and (db.ROOT_DIR / ".git").exists()),
        "commit": "release-" + getattr(version, "__version__", "1.1.0") if db.IS_FROZEN else "unknown",
        "branch": "main",
        "dirty": False,
        "ui_sig": get_ui_signature(),
        "site_url": SITE_BASE_URL,
        **kstate,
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


def _http_get_bytes(url: str, timeout: int = 12) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "ATELIER-Desktop-Updater/1.0",
            "Cache-Control": "no-cache",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def sync_bundle_payload(
    bundle: dict[str, Any], *, source_label: str = "website", force: bool = False
) -> dict[str, Any]:
    """Apply an exported website knowledge_bundle cleanly into local SQLite + portfolio.json."""
    db.init_db()
    papers = bundle.get("papers") or []
    chunks = bundle.get("chunks") or []
    portfolio = bundle.get("portfolio")
    remote_hash = str(bundle.get("knowledge_hash") or "")

    # Group chunks by paper key (arxiv_id fallback to remote paper_id or title)
    chunks_by_key: dict[str, list[dict[str, Any]]] = {}
    for ch in chunks:
        key = str(ch.get("arxiv_id") or "").strip() or f"title::{(ch.get('title') or '').strip().lower()}"
        chunks_by_key.setdefault(key, []).append(ch)

    papers_synced = 0
    chunks_restored = 0
    with db.get_connection() as conn:
        for p in papers:
            p_copy = dict(p)
            # Never overwrite an already-downloaded local PDF flag with false from public bundle
            local_pdf_rel = p_copy.get("local_pdf_path") or ""
            if local_pdf_rel and (db.ROOT_DIR / local_pdf_rel).is_file():
                p_copy["pdf_downloaded"] = True
                p_copy["pdf_size_bytes"] = (db.ROOT_DIR / local_pdf_rel).stat().st_size
            else:
                p_copy["pdf_downloaded"] = False
            local_pid = db.upsert_paper(conn, p_copy)
            papers_synced += 1

            key = str(p_copy.get("arxiv_id") or "").strip() or f"title::{(p_copy.get('title') or '').strip().lower()}"
            site_chunks = chunks_by_key.get(key, [])
            existing_count = int(
                conn.execute("SELECT COUNT(*) FROM paper_chunks WHERE paper_id = ?", (local_pid,)).fetchone()[0]
            )
            has_local_pdf = bool(local_pdf_rel and (db.ROOT_DIR / local_pdf_rel).is_file())
            # Hydrate chunks from website when local DB lacks them (or force sync on non-local PDFs)
            if site_chunks and (existing_count == 0 or (force and not has_local_pdf) or (not has_local_pdf and existing_count != len(site_chunks))):
                conn.execute("DELETE FROM paper_chunks WHERE paper_id = ?", (local_pid,))
                for idx, ch in enumerate(site_chunks):
                    txt = str(ch.get("text") or "").strip()
                    if not txt:
                        continue
                    vec = rag_engine.embed_text(txt)
                    conn.execute(
                        "INSERT INTO paper_chunks (paper_id, page_number, chunk_index, text, vec) VALUES (?, ?, ?, ?, ?)",
                        (
                            local_pid,
                            int(ch.get("page_number") or 1),
                            int(ch.get("chunk_index") if ch.get("chunk_index") is not None else idx),
                            txt,
                            vec.tobytes(),
                        ),
                    )
                    chunks_restored += 1

        if isinstance(portfolio, dict) and portfolio:
            portfolio_path = db.ROOT_DIR / "portfolio.json"
            prev_port_hash = db.get_meta(conn, "website_portfolio_hash", "")
            remote_port_bytes = json.dumps(portfolio, sort_keys=True, ensure_ascii=False).encode("utf-8")
            remote_port_hash = hashlib.sha256(remote_port_bytes).hexdigest()[:16]
            cur_local_hash = ""
            if portfolio_path.is_file():
                try:
                    cur_obj = json.loads(portfolio_path.read_text(encoding="utf-8"))
                    cur_local_hash = hashlib.sha256(
                        json.dumps(cur_obj, sort_keys=True, ensure_ascii=False).encode("utf-8")
                    ).hexdigest()[:16]
                except Exception:
                    cur_local_hash = ""
            if (not portfolio_path.is_file()) or force or (cur_local_hash == prev_port_hash) or not prev_port_hash:
                if cur_local_hash != remote_port_hash:
                    portfolio_path.write_text(
                        json.dumps(portfolio, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
                    )
            db.set_meta(conn, "website_portfolio_hash", remote_port_hash)

        if remote_hash:
            db.set_meta(conn, "website_knowledge_hash", remote_hash)
        db.set_meta(conn, "website_synced_at", db._now_iso())
        db.set_meta(conn, "website_sync_source", source_label)
        conn.commit()

        total_papers = int(conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0])
        total_chunks = int(conn.execute("SELECT COUNT(*) FROM paper_chunks").fetchone()[0])

    return {
        "status": "synced",
        "source": source_label,
        "knowledge_hash": remote_hash,
        "papers_synced": papers_synced,
        "chunks_restored": chunks_restored,
        "paper_count": total_papers,
        "chunk_count": total_chunks,
    }


def sync_knowledge_from_website(
    *,
    source_url: str = SITE_BASE_URL,
    local_site_dir: Path | None = None,
    force: bool = False,
    timeout: int = 12,
) -> dict[str, Any]:
    """Synchronize local SQLite DB + portfolio with the published website knowledge bundle."""
    kstate = _get_local_knowledge_state()
    base = source_url.rstrip("/")
    manifest: dict[str, Any] | None = None
    origin = "local_site" if local_site_dir else base

    if local_site_dir is not None:
        m_path = local_site_dir / "knowledge_manifest.json"
        b_path = local_site_dir / "knowledge_bundle.json.gz"
        if not m_path.is_file() or not b_path.is_file():
            return {"status": "missing_local_bundle", **kstate}
        manifest = json.loads(m_path.read_text(encoding="utf-8"))
        remote_hash = str(manifest.get("knowledge_hash") or "")
        remote_papers = int(manifest.get("paper_count") or 0)
        remote_chunks = int(manifest.get("chunk_count") or 0)
        if (
            not force
            and remote_hash
            and kstate["knowledge_hash"] == remote_hash
            and kstate["paper_count"] >= remote_papers
            and kstate["chunk_count"] >= remote_chunks
        ):
            return {"status": "up_to_date", "source": origin, **kstate}
        raw_gz = b_path.read_bytes()
        bundle = json.loads(gzip.decompress(raw_gz).decode("utf-8"))
        return sync_bundle_payload(bundle, source_label=origin, force=force)

    try:
        manifest_bytes = _http_get_bytes(f"{base}/knowledge_manifest.json", timeout=timeout)
        manifest = json.loads(manifest_bytes.decode("utf-8"))
        remote_hash = str(manifest.get("knowledge_hash") or "")
        remote_papers = int(manifest.get("paper_count") or 0)
        remote_chunks = int(manifest.get("chunk_count") or 0)
        if (
            not force
            and remote_hash
            and kstate["knowledge_hash"] == remote_hash
            and kstate["paper_count"] >= remote_papers
            and kstate["chunk_count"] >= remote_chunks
        ):
            return {"status": "up_to_date", "source": base, **kstate}
        bundle_gz = _http_get_bytes(f"{base}/knowledge_bundle.json.gz", timeout=max(timeout, 25))
        bundle = json.loads(gzip.decompress(bundle_gz).decode("utf-8"))
        return sync_bundle_payload(bundle, source_label=base, force=force)
    except Exception as exc:
        # Offline fallback: hydrate from bundled site/ if local DB is incomplete
        repo_site = db.BUNDLE_DIR / "site"
        if (repo_site / "knowledge_manifest.json").is_file() and (repo_site / "knowledge_bundle.json.gz").is_file():
            try:
                res = sync_knowledge_from_website(local_site_dir=repo_site, force=force)
                res["fallback_from_error"] = str(exc)[:140]
                return res
            except Exception:
                pass
        return {"status": "offline", "source": base, "detail": str(exc)[:180], **kstate}


def _parse_semver(tag: str) -> tuple[int, ...]:
    nums = [int(x) for x in tag.lstrip("vV").split(".") if x.isdigit()]
    return tuple(nums)


def _parse_sums(raw: bytes) -> dict[str, str]:
    out: dict[str, str] = {}
    for ln in raw.decode("utf-8", "replace").splitlines():
        parts = ln.strip().split(None, 1)
        if len(parts) == 2 and len(parts[0]) == 64:
            out[parts[1].lstrip("*").strip()] = parts[0].lower()
    return out


def _check_frozen_release_update(*, apply: bool = True, timeout: int = 10) -> dict[str, Any]:
    """Check GitHub Releases for a newer Windows-x64-Setup.exe when running frozen ATELIER.exe."""
    ver = get_app_version()
    cur_ver = str(ver.get("app_version") or "1.1.0")
    res: dict[str, Any] = {"status": "up_to_date", **ver, "ahead": 0, "needs_reload": False}
    try:
        raw = _http_get_bytes(RELEASES_API_URL, timeout=timeout)
        rel = json.loads(raw.decode("utf-8"))
        latest_tag = str(rel.get("tag_name") or "").lstrip("vV")
        if latest_tag and _parse_semver(latest_tag) > _parse_semver(cur_ver):
            setup_url = ""
            setup_name = ""
            sums_url = ""
            for asset in rel.get("assets") or []:
                nm = str(asset.get("name") or "")
                url = str(asset.get("browser_download_url") or "")
                if nm.lower().endswith("windows-x64-setup.exe") and not setup_url:
                    setup_url, setup_name = url, nm
                elif nm == "SHA256SUMS.txt":
                    sums_url = url
            res["status"] = "update_available"
            res["latest_version"] = latest_tag
            res["setup_url"] = setup_url
            is_portable = (db.ROOT_DIR.name == "AtelierData")
            if apply and setup_url and os.name == "nt" and not is_portable:
                if not sums_url:
                    raise ValueError("release has no SHA256SUMS.txt; not installing")
                want = _parse_sums(_http_get_bytes(sums_url, timeout=timeout)).get(setup_name)
                if not want:
                    raise ValueError(f"SHA256SUMS.txt has no entry for {setup_name}")
                data = _http_get_bytes(setup_url, timeout=max(timeout, 45))
                if hashlib.sha256(data).hexdigest() != want:
                    res["status"] = "verify_failed"
                    raise ValueError(f"{setup_name} hash mismatch; not installing")
                tmp_exe = db.ROOT_DIR / f"_update_{setup_name}"
                tmp_exe.write_bytes(data)
                subprocess.Popen(
                    [str(tmp_exe), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/ATELIERUPDATE=1"],
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                res["status"] = "installer_launched"
    except Exception as exc:
        res["release_check_note"] = str(exc)[:140]
    ws_res = sync_knowledge_from_website(force=False, timeout=timeout)
    if ws_res.get("status") == "synced" and res.get("status") == "up_to_date":
        res["status"] = "updated"
        res["needs_reload"] = True
    res["website_sync"] = ws_res
    res.update(_get_local_knowledge_state())
    return res


def _sync_code_from_zip(timeout: int = 25) -> dict[str, Any]:
    """Fallback app updater when installed without .git (extracts latest GitHub main archive safely)."""
    raw = _http_get_bytes(REPO_ARCHIVE_URL, timeout=timeout)
    updated_files = 0
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            parts = Path(info.filename).parts
            if len(parts) < 2:
                continue
            rel = Path(*parts[1:])
            rel_posix = rel.as_posix()
            # Preserve user's personal files/DB/papers/vault
            if rel_posix.startswith(("vault/", "papers/", "dist/")) or rel_posix in ("papers_db.sqlite",):
                continue
            dest = db.ROOT_DIR / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            data = zf.read(info.filename)
            if dest.is_file() and dest.read_bytes() == data:
                continue
            dest.write_bytes(data)
            updated_files += 1
    return {"status": "updated" if updated_files > 0 else "up_to_date", "updated_files": updated_files}


def check_and_pull_update(*, apply: bool = True, timeout: int = 8) -> dict[str, Any]:
    """Sync both app code/release AND live website knowledge bundle."""
    if db.IS_FROZEN:
        return _check_frozen_release_update(apply=apply, timeout=timeout)
    ver = get_app_version()
    branch = ver["branch"] or "main"

    if not ver["git_available"]:
        code_res: dict[str, Any] = {"status": "no_git", **ver, "ahead": 0, "needs_reload": False}
        if apply:
            try:
                zip_res = _sync_code_from_zip(timeout=max(timeout, 20))
                code_res["status"] = zip_res["status"]
                code_res["needs_reload"] = zip_res["status"] == "updated"
                code_res["updated_files"] = zip_res["updated_files"]
            except Exception as exc:
                code_res["status"] = "offline"
                code_res["detail"] = str(exc)[:180]
        ws_res = sync_knowledge_from_website(force=False, timeout=timeout)
        code_res["website_sync"] = ws_res
        code_res.update(_get_local_knowledge_state())
        return code_res

    try:
        r_rem = _run_git(["remote", "get-url", "origin"], timeout=3)
        if r_rem.returncode != 0:
            ws_res = sync_knowledge_from_website(force=False, timeout=timeout)
            return {"status": "no_remote", **ver, "ahead": 0, "needs_reload": False, "website_sync": ws_res}

        r_fetch = _run_git(["fetch", "origin", branch, "--quiet"], ssl_openssl=True, timeout=timeout)
        if r_fetch.returncode != 0:
            ws_res = sync_knowledge_from_website(force=False, timeout=timeout)
            return {
                "status": "offline",
                **ver,
                "ahead": 0,
                "needs_reload": False,
                "detail": (r_fetch.stderr or "").strip()[:180],
                "website_sync": ws_res,
            }

        r_cnt = _run_git(["rev-list", "--count", f"HEAD..origin/{branch}"], timeout=4)
        ahead = int(r_cnt.stdout.strip() or "0") if r_cnt.returncode == 0 else 0
        if ahead == 0:
            ws_res = sync_knowledge_from_website(force=False, timeout=timeout)
            status = "updated" if ws_res.get("status") == "synced" else "up_to_date"
            return {
                "status": status,
                **get_app_version(),
                "ahead": 0,
                "needs_reload": ws_res.get("status") == "synced",
                "website_sync": ws_res,
            }

        if not apply:
            return {"status": "update_available", **ver, "ahead": ahead, "needs_reload": False}

        if ver["dirty"]:
            ws_res = sync_knowledge_from_website(force=False, timeout=timeout)
            return {
                "status": "dirty_skipped",
                **ver,
                "ahead": ahead,
                "needs_reload": False,
                "message": "Remote updates ready, but local uncommitted changes exist.",
                "website_sync": ws_res,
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
        ws_res = sync_knowledge_from_website(force=False, timeout=timeout)
        new_ver = get_app_version()
        return {
            "status": "updated",
            "old_commit": old_commit,
            "commit": new_ver["commit"],
            "branch": new_ver["branch"],
            "dirty": new_ver["dirty"],
            "ui_sig": new_ver["ui_sig"],
            "knowledge_hash": new_ver["knowledge_hash"],
            "paper_count": new_ver["paper_count"],
            "chunk_count": new_ver["chunk_count"],
            "ahead": ahead,
            "needs_reload": True,
            "website_sync": ws_res,
        }
    except subprocess.TimeoutExpired:
        return {"status": "offline", **ver, "ahead": 0, "needs_reload": False, "detail": "Git fetch timed out"}
    except Exception as exc:
        return {"status": "error", **ver, "ahead": 0, "needs_reload": False, "detail": str(exc)[:180]}
