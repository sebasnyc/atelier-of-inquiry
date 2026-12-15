"""Library backups: online SQLite snapshots, verify, prune, restore."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

import db

KEEP = 14
_NAME_RE = re.compile(r"^papers_db-(\d{8})-(\d{4,6})(?:-([a-z0-9]+))?\.sqlite$")


def _setting(key: str, default: Any = None) -> Any:
    try:
        import atelier_brain as brain
    except Exception:
        return default
    s = brain.load_settings()
    if key in s:
        return s[key]
    return brain._read_json(brain.SETTINGS_PATH).get(key, default)


def backup_dir(dest_dir: str | Path | None = None) -> Path:
    d = dest_dir or os.environ.get("ATELIER_BACKUP_DIR") or (_setting("backup_dir", "") or "").strip()
    p = Path(os.path.expandvars(os.path.expanduser(str(d)))) if d else db.ROOT_DIR / "backups"
    return p


def _check(path: Path) -> str:
    c = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return "; ".join(str(r[0]) for r in c.execute("PRAGMA quick_check").fetchall())
    finally:
        c.close()


def _counts(path: Path) -> dict[str, int]:
    c = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("papers", "paper_chunks")}
    except sqlite3.Error:
        return {}
    finally:
        c.close()


def _copy(src: Path, dst: Path) -> None:
    s = sqlite3.connect(str(src), timeout=30)
    d = sqlite3.connect(str(dst))
    try:
        s.execute("PRAGMA busy_timeout = 30000")
        s.backup(d, pages=4096, sleep=0.01)
        d.execute("PRAGMA journal_mode = DELETE")
    finally:
        d.close()
        s.close()


def list_backups(dest_dir: str | Path | None = None) -> list[dict[str, Any]]:
    d = backup_dir(dest_dir)
    if not d.is_dir():
        return []
    out = []
    for p in d.iterdir():
        m = _NAME_RE.match(p.name)
        if not m or not p.is_file():
            continue
        st = p.stat()
        out.append({"path": str(p), "name": p.name, "bytes": st.st_size, "kind": m.group(3) or "auto",
                    "created": dt.datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                    "_key": (st.st_mtime, m.group(1) + m.group(2).ljust(6, "0"))})
    out.sort(key=lambda b: (b["_key"], b["name"]), reverse=True)
    for b in out:
        b.pop("_key")
    return out


def _prune(d: Path, keep: int) -> list[str]:
    regular = [b for b in list_backups(d) if b["kind"] == "auto"]
    gone = []
    for b in regular[max(1, keep):]:
        try:
            Path(b["path"]).unlink()
            gone.append(b["name"])
        except OSError:
            pass
    return gone


def backup(dest_dir: str | Path | None = None, keep: int = KEEP, *, src: str | Path | None = None, tag: str = "") -> dict[str, Any]:
    t0 = time.time()
    src = Path(src or db.DB_PATH)
    if not src.is_file():
        raise FileNotFoundError(f"no library database at {src}")
    d = backup_dir(dest_dir)
    d.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
    sfx = f"-{tag}" if tag else ""
    out = d / f"papers_db-{stamp}{sfx}.sqlite"
    if out.exists():
        out = d / f"papers_db-{dt.datetime.now():%Y%m%d-%H%M%S}{sfx}.sqlite"
    part = out.with_name(out.name + ".part")
    part.unlink(missing_ok=True)
    try:
        _copy(src, part)
        qc = _check(part)
        if qc != "ok":
            raise RuntimeError(f"quick_check failed: {qc[:300]}")
        os.replace(part, out)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    pruned = [] if tag else _prune(d, keep)
    res = {"ok": True, "path": str(out), "dir": str(d), "bytes": out.stat().st_size, "quick_check": qc,
           **_counts(out), "pruned": pruned, "kept": len([b for b in list_backups(d) if b["kind"] == "auto"]),
           "seconds": round(time.time() - t0, 2)}
    if not tag and src.resolve() == Path(db.DB_PATH).resolve():
        try:
            with db.get_connection(src) as c:
                db.set_meta(c, "backup.last", db._now_iso())
                db.set_meta(c, "backup.last_path", str(out))
                c.commit()
        except sqlite3.Error:
            pass
    return res


def restore(path: str | Path, *, target: str | Path | None = None, safety_dir: str | Path | None = None) -> dict[str, Any]:
    """Overwrite the live DB with a backup. Takes a safety backup of the live DB first. Close the app before running."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(str(p))
    qc = _check(p)
    if qc != "ok":
        raise RuntimeError(f"backup failed quick_check, not restoring: {qc[:300]}")
    n = _counts(p)
    if not n.get("papers"):
        raise RuntimeError("backup has no papers table rows, not restoring")
    tgt = Path(target or db.DB_PATH)
    safety = backup(safety_dir, src=tgt, tag="prerestore") if tgt.is_file() else None
    s = sqlite3.connect(f"{p.resolve().as_uri()}?mode=ro", uri=True)
    d = sqlite3.connect(str(tgt), timeout=30)
    try:
        d.execute("PRAGMA busy_timeout = 30000")
        s.backup(d)
        d.commit()
        try:
            d.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass
    finally:
        d.close()
        s.close()
    after = _check(tgt)
    return {"ok": after == "ok", "restored_from": str(p), "target": str(tgt), "quick_check": after, **_counts(tgt),
            "safety_backup": safety["path"] if safety else None}


def _parse(ts: str) -> dt.datetime | None:
    try:
        t = dt.datetime.fromisoformat(str(ts).strip())
    except ValueError:
        return None
    return t.astimezone()


def daily_backup_due(last_iso: str | None, now: dt.datetime | None = None, at: str = "03:00") -> bool:
    """True when no backup has run since the most recent `at` (local time). Catches up if the PC was off at `at`."""
    now = (now or dt.datetime.now()).astimezone()
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", (at or "03:00").strip()) or re.fullmatch(r"(\d+):(\d+)", "03:00")
    edge = now.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
    if now < edge:
        edge -= dt.timedelta(days=1)
    last = _parse(last_iso) if last_iso else None
    return last is None or last < edge


def scheduled_backup() -> dict[str, Any]:
    """Scheduler job: back up with settings, record outcome in app_meta."""
    try:
        res = backup()
    except Exception as exc:
        res = {"ok": False, "error": str(exc)}
        try:
            with db.get_connection() as c:
                db.set_meta(c, "backup.last_error", f"{db._now_iso()} {exc}"[:500])
                c.commit()
        except sqlite3.Error:
            pass
    return res


def _fmt_mb(n: int) -> str:
    return f"{n / 1048576:.1f} MB"


try:
    from atelier_tools import tool as _tool
except Exception:
    _tool = None

if _tool:
    @_tool("backup_library", "Back up the library database now (verified snapshot into the backups folder; old ones pruned).")
    def t_backup_library(conn) -> dict:
        r = backup()
        return {"result": {k: r[k] for k in ("path", "bytes", "papers", "paper_chunks", "pruned", "kept") if k in r},
                "summary": f"saved {Path(r['path']).name} ({_fmt_mb(r['bytes'])})"}

    @_tool("list_backups", "List library database backups (newest first) and when the last one ran.")
    def t_list_backups(conn) -> dict:
        bs = list_backups()
        last = db.get_meta(conn, "backup.last")
        rows = [{"name": b["name"], "size": _fmt_mb(b["bytes"]), "created": b["created"], "kind": b["kind"]} for b in bs[:20]]
        return {"result": {"dir": str(backup_dir()), "last_backup": last or "never", "backups": rows or "none yet"},
                "summary": f"{len(bs)} backups"}


if __name__ == "__main__":
    print(json.dumps(backup(), indent=2))
