"""Read anything + reading trail.

* ensure_pdf: opening a work with no local PDF fetches its open-access PDF (pdf_url / arXiv) in the background,
  indexes it, and warms the page cache. Status is polled by the studio, which then opens at the cited page.
* Page cache: extracted page text is stored in SQLite so big textbooks open instantly the second time.
* Reading trail: where you left off per work, what you read this week, a weekly digest in the daily vault note.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import sqlite3
import threading
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

import db

MAX_BYTES = 250 * 1024 * 1024
_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS page_text_cache (paper_id INTEGER NOT NULL, page INTEGER NOT NULL, text TEXT NOT NULL,
        PRIMARY KEY (paper_id, page))""",
    """CREATE TABLE IF NOT EXISTS page_cache_state (paper_id INTEGER PRIMARY KEY, pages INTEGER NOT NULL, size INTEGER NOT NULL,
        mtime REAL NOT NULL, cached_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS reading_trail (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, day TEXT NOT NULL,
        paper_id INTEGER NOT NULL, page INTEGER, first_page INTEGER, seconds INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL DEFAULT 'reader')""",
    "CREATE INDEX IF NOT EXISTS idx_trail_day ON reading_trail(day)",
    "CREATE INDEX IF NOT EXISTS idx_trail_paper ON reading_trail(paper_id, ts)",
]
_JOBS: dict[int, dict[str, Any]] = {}
_LOCK = threading.Lock()
Fetch = Callable[[str, int], bytes]


def ensure(conn: sqlite3.Connection) -> None:
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'idx_trail_paper'").fetchone():
        return
    for s in _SCHEMA:
        conn.execute(s)
    conn.commit()


# ---------------------------------------------------------------------------
# Fetching open-access PDFs
# ---------------------------------------------------------------------------
def pdf_source(paper: dict[str, Any]) -> str:
    u = (paper.get("pdf_url") or "").strip()
    if not u and paper.get("arxiv_id"):
        u = f"https://arxiv.org/pdf/{paper['arxiv_id']}"
    return u if re.match(r"^https?://", u, re.I) else ""


def local_name(paper: dict[str, Any]) -> str:
    if paper.get("arxiv_id"):
        return re.sub(r"[^\w.-]", "_", paper["arxiv_id"]) + ".pdf"
    slug = re.sub(r"[^a-z0-9]+", "-", (paper.get("title") or "work").lower()).strip("-")[:50]
    return f"work{paper['id']}-{slug}.pdf"


def has_local(paper: dict[str, Any]) -> bool:
    return bool(paper.get("pdf_downloaded") and paper.get("local_pdf_path") and (db.ROOT_DIR / paper["local_pdf_path"]).is_file())


def _http_fetch(url: str, max_bytes: int) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Atelier/1.0 (personal research library)", "Accept": "application/pdf"})
    with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 - http(s) only, checked by pdf_source
        data = r.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("PDF is larger than the download limit")
    return data


def offline(conn: sqlite3.Connection | None = None) -> bool:
    if os.environ.get("ATELIER_OFFLINE") == "1":
        return True
    try:
        return conn is not None and (db.get_meta(conn, "privacy.local_only") or "") in ("1", "true", "on")
    except sqlite3.Error:
        return False


def status(paper_id: int) -> dict[str, Any]:
    with _LOCK:
        return dict(_JOBS.get(paper_id) or {"state": "idle"})


def _set(pid: int, **kw: Any) -> None:
    with _LOCK:
        _JOBS.setdefault(pid, {}).update(kw)


def download(conn: sqlite3.Connection, paper_id: int, *, fetch: Fetch | None = None, index: bool = True) -> dict[str, Any]:
    """Fetch, validate, store and index one work's PDF (runs in the caller's thread)."""
    p = db.get_paper(conn, paper_id)
    if not p:
        return {"state": "failed", "why": "no such work"}
    if has_local(p):
        _set(paper_id, state="ready", why="")
        return status(paper_id)
    url = pdf_source(p)
    if not url:
        _set(paper_id, state="failed", why="no open-access PDF link for this work")
        return status(paper_id)
    _set(paper_id, state="downloading", why="", url=url)
    try:
        data = (fetch or _http_fetch)(url, MAX_BYTES)
    except Exception as e:  # noqa: BLE001
        _set(paper_id, state="failed", why=f"download failed: {str(e)[:120]}")
        return status(paper_id)
    if not data.startswith(b"%PDF-") or len(data) < 1024:
        _set(paper_id, state="failed", why="the link didn't return a PDF (paywall or landing page?)")
        return status(paper_id)
    db.PAPERS_DIR.mkdir(parents=True, exist_ok=True)
    name = local_name(p)
    out = db.PAPERS_DIR / name
    tmp = out.with_suffix(".part")
    tmp.write_bytes(data)
    tmp.replace(out)
    rel = os.path.relpath(out, db.ROOT_DIR).replace("\\", "/")
    conn.execute("UPDATE papers SET local_pdf_path = ?, pdf_downloaded = 1, pdf_size_bytes = ? WHERE id = ?", (rel, len(data), paper_id))
    conn.commit()
    _set(paper_id, state="indexing" if index else "ready", bytes=len(data), file=name)
    if index:
        try:
            import rag_engine

            if not conn.execute("SELECT 1 FROM paper_chunks WHERE paper_id = ? AND length(text) > 400 LIMIT 1", (paper_id,)).fetchone():
                rag_engine.index_paper(conn, paper_id)
                conn.commit()
            cached_pages(conn, paper_id)
        except Exception as e:  # noqa: BLE001 - the PDF is still readable
            _set(paper_id, note=f"indexing skipped: {str(e)[:100]}")
    _set(paper_id, state="ready")
    return status(paper_id)


def ensure_pdf(conn: sqlite3.Connection, paper_id: int, *, background: bool = True, fetch: Fetch | None = None,
               connect: Callable[[], sqlite3.Connection] | None = None) -> dict[str, Any]:
    """Ready now, or start a background fetch and return its status."""
    p = db.get_paper(conn, paper_id)
    if not p:
        return {"state": "failed", "why": "no such work"}
    if has_local(p):
        return {"state": "ready", "file": Path(p["local_pdf_path"]).name}
    cur = status(paper_id)
    if cur.get("state") in ("downloading", "indexing", "queued"):
        return cur
    if not pdf_source(p):
        return {"state": "failed", "why": "no open-access PDF link for this work"}
    if offline(conn):
        return {"state": "failed", "why": "local-only mode is on, so nothing is downloaded"}
    if not background:
        return download(conn, paper_id, fetch=fetch)
    _set(paper_id, state="queued", why="")

    def run() -> None:
        c = (connect or db.get_connection)()
        try:
            download(c, paper_id, fetch=fetch)
        except Exception as e:  # noqa: BLE001
            _set(paper_id, state="failed", why=str(e)[:160])
        finally:
            c.close()

    threading.Thread(target=run, daemon=True, name=f"atelier-fetch-{paper_id}").start()
    return status(paper_id)


# ---------------------------------------------------------------------------
# Page text cache
# ---------------------------------------------------------------------------
def _extract_pages(path: Path) -> list[str]:
    from pypdf import PdfReader

    out = []
    for pg in PdfReader(str(path)).pages:
        try:
            out.append((pg.extract_text() or "").strip())
        except Exception:
            out.append("")
    return out


def cached_pages(conn: sqlite3.Connection, paper_id: int, *, start: int = 0, end: int = 0,
                 extract: Callable[[Path], list[str]] | None = None) -> dict[str, Any] | None:
    """{paper_id, page_count, pages:[{page,text}], cached} from the cache, re-extracting when the file changed."""
    ensure(conn)
    p = db.get_paper(conn, paper_id)
    if not p or not has_local(p):
        return None
    f = db.ROOT_DIR / p["local_pdf_path"]
    st = f.stat()
    row = conn.execute("SELECT pages, size, mtime FROM page_cache_state WHERE paper_id = ?", (paper_id,)).fetchone()
    hit = bool(row and row[1] == st.st_size and abs(row[2] - st.st_mtime) < 1.0)
    if not hit:
        texts = (extract or _extract_pages)(f)
        conn.execute("DELETE FROM page_text_cache WHERE paper_id = ?", (paper_id,))
        conn.executemany("INSERT INTO page_text_cache (paper_id, page, text) VALUES (?, ?, ?)",
                         [(paper_id, i, t) for i, t in enumerate(texts, start=1)])
        conn.execute("INSERT OR REPLACE INTO page_cache_state (paper_id, pages, size, mtime, cached_at) VALUES (?, ?, ?, ?, ?)",
                     (paper_id, len(texts), st.st_size, st.st_mtime, db._now_iso()))
        conn.commit()
        n = len(texts)
    else:
        n = row[0]
    lo, hi = max(1, start or 1), min(n, end or n)
    pages = [{"page": r[0], "text": r[1]} for r in conn.execute(
        "SELECT page, text FROM page_text_cache WHERE paper_id = ? AND page BETWEEN ? AND ? ORDER BY page", (paper_id, lo, hi))]
    return {"paper_id": paper_id, "page_count": n, "pages": pages, "cached": hit}


# ---------------------------------------------------------------------------
# Reading trail
# ---------------------------------------------------------------------------
def _now() -> dt.datetime:
    return dt.datetime.now()


def log_read(conn: sqlite3.Connection, paper_id: int, page: int | None = None, seconds: int = 0, source: str = "reader",
             now: dt.datetime | None = None) -> dict[str, Any]:
    """Record reading. Continuous reading of one work (gap < 20 min) extends the same trail entry."""
    ensure(conn)
    t = now or _now()
    seconds = max(0, min(int(seconds or 0), 3600))
    page = int(page) if page else None
    last = conn.execute("SELECT id, paper_id, ts, page FROM reading_trail ORDER BY id DESC LIMIT 1").fetchone()
    if last and last[1] == paper_id:
        try:
            gap = (t - dt.datetime.fromisoformat(last[2])).total_seconds()
        except ValueError:
            gap = 1e9
        if gap < 1200:
            conn.execute("UPDATE reading_trail SET ts = ?, page = COALESCE(?, page), seconds = seconds + ? WHERE id = ?",
                         (t.isoformat(timespec="seconds"), page, seconds, last[0]))
            conn.commit()
            return {"id": last[0], "extended": True}
    cur = conn.execute("INSERT INTO reading_trail (ts, day, paper_id, page, first_page, seconds, source) VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (t.isoformat(timespec="seconds"), t.date().isoformat(), paper_id, page, page, seconds, source[:20]))
    conn.commit()
    return {"id": cur.lastrowid, "extended": False}


def last_page(conn: sqlite3.Connection, paper_id: int) -> int | None:
    """The last page you were on in this work: the newest trail row that knows its page (a later row may not)."""
    ensure(conn)
    r = conn.execute("SELECT page FROM reading_trail WHERE paper_id = ? AND page IS NOT NULL AND page > 0 ORDER BY ts DESC, id DESC LIMIT 1",
                     (paper_id,)).fetchone()
    return int(r[0]) if r else None


def resume(conn: sqlite3.Connection, limit: int = 5) -> list[dict[str, Any]]:
    """Where you left off: per work, its last known page, most recently read work first."""
    ensure(conn)
    rows = conn.execute(
        "SELECT t.paper_id, MAX(t.ts) AS ts, MAX(t.id) AS last_id, p.title, p.resource_type FROM reading_trail t "
        "JOIN papers p ON p.id = t.paper_id GROUP BY t.paper_id ORDER BY ts DESC, last_id DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for r in rows:
        out.append({"paper_id": r["paper_id"], "page": last_page(conn, r["paper_id"]), "ts": r["ts"], "title": r["title"],
                    "resource_type": r["resource_type"]})
    return out


def week(conn: sqlite3.Connection, today: dt.date | None = None, days: int = 7) -> dict[str, Any]:
    ensure(conn)
    d = today or dt.date.today()
    since = (d - dt.timedelta(days=days - 1)).isoformat()
    rows = conn.execute(
        "SELECT t.paper_id, p.title, COUNT(*) AS sessions, SUM(t.seconds) AS secs, MIN(t.first_page) AS lo, MAX(t.page) AS hi, "
        "MAX(t.ts) AS last FROM reading_trail t JOIN papers p ON p.id = t.paper_id WHERE t.day >= ? "
        "GROUP BY t.paper_id ORDER BY secs DESC, last DESC", (since,)).fetchall()
    works = [dict(r) | {"minutes": round((r["secs"] or 0) / 60)} for r in rows]
    by_day = {r[0]: round((r[1] or 0) / 60) for r in conn.execute(
        "SELECT day, SUM(seconds) FROM reading_trail WHERE day >= ? GROUP BY day", (since,))}
    return {"since": since, "works": works, "minutes": sum(w["minutes"] for w in works), "days": by_day}


def digest(conn: sqlite3.Connection, today: dt.date | None = None) -> str:
    w = week(conn, today)
    if not w["works"]:
        return "- Nothing read this week yet."
    lines = [f"- {w['minutes']} min across {len(w['works'])} work{'s' * (len(w['works']) != 1)} since {w['since']}"]
    for x in w["works"][:8]:
        pg = f"pp. {x['lo']}-{x['hi']}" if x["lo"] and x["hi"] and x["hi"] != x["lo"] else (f"p. {x['hi']}" if x["hi"] else "")
        lines.append(f"- {x['title']}{' · ' + pg if pg else ''} · {x['minutes']} min")
    r = resume(conn, 1)
    if r:
        lines.append(f"- Resume: {r[0]['title']}" + (f", p. {r[0]['page']}" if r[0]["page"] else ""))
    return "\n".join(lines)


def sync_daily_note(conn: sqlite3.Connection, today: dt.date | None = None) -> bool:
    """Write '## Reading this week' into today's daily note."""
    try:
        import atelier_study
        import jarvis_engine as je

        note = je.ensure_daily_note(conn)
        je.save_vault_note(conn, note["rel_path"], atelier_study._set_section(note.get("content") or "", "Reading this week", digest(conn, today)))
        return True
    except Exception:
        return False


def brief_line(conn: sqlite3.Connection) -> str:
    try:
        r = resume(conn, 1)
    except sqlite3.Error:
        return ""
    if not r:
        return ""
    return f"resume {r[0]['title']}" + (f" at p. {r[0]['page']}" if r[0]["page"] else "")


def read_link(paper_id: int, page: int | None) -> str:
    return f"/read/{int(paper_id)}" + (f"?page={int(page)}" if page else "")


def parse_link(link: str) -> tuple[int, int | None] | None:
    m = re.match(r"^/read/(\d+)(?:\?(.*))?$", link or "")
    if not m:
        return None
    q = urllib.parse.parse_qs(m.group(2) or "")
    pg = (q.get("page") or [""])[0]
    return int(m.group(1)), int(pg) if pg.isdigit() else None
