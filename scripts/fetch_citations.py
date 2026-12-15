"""Fill the citations table from OpenAlex: "cites" (referenced works) and "cited by" edges for papers with a DOI/arXiv id.

Polite by default: User-Agent "ATELIER", one request at a time with a minimum gap, timeouts, retries with
backoff on 429/5xx. Resumable: finished papers are recorded in citation_fetch_state and skipped on rerun.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import db  # noqa: E402

API = "https://api.openalex.org"
UA = "ATELIER"
META = "id,doi,display_name,publication_year"
_OA_RE = re.compile(r"(W\d+)$", re.I)

Fetch = Callable[[str, float], "tuple[int, bytes, str | None]"]


def norm_oa(x: Any) -> str:
    m = _OA_RE.search(str(x or "").strip().rstrip("/"))
    return m.group(1).upper() if m else ""


def norm_doi(x: Any) -> str:
    d = str(x or "").strip().lower()
    d = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", d)
    return d if d.startswith("10.") else ""


def arxiv_doi(aid: Any) -> str:
    a = re.sub(r"v\d+$", "", str(aid or "").strip())
    return f"10.48550/arxiv.{a.lower()}" if a else ""


def _urllib_fetch(url: str, timeout: float) -> tuple[int, bytes, str | None]:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), None
    except urllib.error.HTTPError as e:
        return e.code, b"", e.headers.get("Retry-After") if e.headers else None


class Client:
    """Rate-limited OpenAlex GETs. `fetch(url, timeout) -> (status, body, retry_after)` is injectable for tests."""

    def __init__(self, fetch: Fetch | None = None, *, delay: float = 0.5, timeout: float = 20.0, retries: int = 4,
                 mailto: str = "", sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.fetch = fetch or _urllib_fetch
        self.delay, self.timeout, self.retries, self.mailto = delay, timeout, retries, mailto
        self.sleep, self.clock = sleep, clock
        self.last = -1e9
        self.calls = 0

    def url(self, path: str, params: dict[str, Any] | None = None) -> str:
        p = dict(params or {})
        if self.mailto:
            p["mailto"] = self.mailto
        q = urllib.parse.urlencode(p, safe=":|,*/")
        return f"{API}{path}" + (f"?{q}" if q else "")

    def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """JSON body, None on 404. Raises RuntimeError when retries run out."""
        url = self.url(path, params)
        err = ""
        for attempt in range(self.retries + 1):
            wait = self.delay - (self.clock() - self.last)
            if wait > 0:
                self.sleep(wait)
            self.last = self.clock()
            self.calls += 1
            try:
                status, body, retry_after = self.fetch(url, self.timeout)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                status, body, retry_after, err = 0, b"", None, str(exc)
            if status == 200:
                return json.loads(body.decode("utf-8"))
            if status == 404:
                return None
            if status and status not in (429,) and status < 500:
                raise RuntimeError(f"HTTP {status} for {url}")
            err = err or f"HTTP {status}"
            if attempt < self.retries:
                try:
                    back = float(retry_after) if retry_after else 0.0
                except ValueError:
                    back = 0.0
                self.sleep(min(max(back, 2.0 * (2 ** attempt)), 60.0))
        raise RuntimeError(f"{err or 'request failed'} for {url}")


def resolve_work(cl: Client, paper: dict[str, Any]) -> dict[str, Any] | None:
    sel = {"select": META + ",referenced_works"}
    keys = []
    if norm_oa(paper.get("openalex_id")):
        keys.append(norm_oa(paper["openalex_id"]))
    if norm_doi(paper.get("doi")):
        keys.append("doi:" + norm_doi(paper["doi"]))
    if paper.get("arxiv_id"):
        keys.append("doi:" + arxiv_doi(paper["arxiv_id"]))
    for k in keys:
        w = cl.get("/works/" + urllib.parse.quote(k, safe=":/"), sel)
        if w:
            return w
    return None


def fetch_meta(cl: Client, ids: list[str], batch: int = 50) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i in range(0, len(ids), batch):
        part = ids[i:i + batch]
        r = cl.get("/works", {"filter": "openalex:" + "|".join(part), "select": META, "per-page": len(part)}) or {}
        out.extend(r.get("results") or [])
    return out


def fetch_cited_by(cl: Client, oa: str, max_n: int = 200) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cursor = "*"
    while cursor and len(out) < max_n:
        r = cl.get("/works", {"filter": f"cites:{oa}", "select": META, "per-page": min(200, max_n), "cursor": cursor}) or {}
        res = r.get("results") or []
        out.extend(res)
        cursor = (r.get("meta") or {}).get("next_cursor") if res else None
    return out[:max_n]


class Library:
    """Lookup of library papers by OpenAlex id and DOI (arXiv ids map to their 10.48550 DOI)."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.by_oa: dict[str, int] = {}
        self.by_doi: dict[str, int] = {}
        for r in conn.execute("SELECT id, openalex_id, doi, arxiv_id FROM papers").fetchall():
            if norm_oa(r["openalex_id"]):
                self.by_oa[norm_oa(r["openalex_id"])] = r["id"]
            if norm_doi(r["doi"]):
                self.by_doi[norm_doi(r["doi"])] = r["id"]
            if r["arxiv_id"]:
                self.by_doi.setdefault(arxiv_doi(r["arxiv_id"]), r["id"])

    def match(self, w: dict[str, Any]) -> int | None:
        return self.by_oa.get(norm_oa(w.get("id"))) or self.by_doi.get(norm_doi(w.get("doi")))


def _edge(conn: sqlite3.Connection, pid: int, d: str, w: dict[str, Any], lib: Library, now: str) -> bool:
    oa = norm_oa(w.get("id"))
    if not oa:
        return False
    other = lib.match(w)
    if other == pid:
        return False
    conn.execute(
        "INSERT OR REPLACE INTO citations (paper_id, direction, other_openalex, other_paper_id, title, year, doi, fetched_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (pid, d, oa, other, str(w.get("display_name") or w.get("title") or "")[:500],
         w.get("publication_year"), norm_doi(w.get("doi")), now),
    )
    return True


def process_paper(conn: sqlite3.Connection, cl: Client, paper: dict[str, Any], lib: Library, max_cited_by: int = 200) -> dict[str, Any]:
    pid = int(paper["id"])
    now = db._now_iso()
    w = resolve_work(cl, paper)
    if not w or not norm_oa(w.get("id")):
        conn.execute("INSERT OR REPLACE INTO citation_fetch_state (paper_id, status, fetched_at) VALUES (?, 'not_found', ?)", (pid, now))
        return {"paper_id": pid, "status": "not_found"}
    oa = norm_oa(w["id"])
    if not norm_oa(paper.get("openalex_id")):
        conn.execute("UPDATE papers SET openalex_id = ? WHERE id = ? AND COALESCE(openalex_id, '') = ''",
                     (f"https://openalex.org/{oa}", pid))
        lib.by_oa[oa] = pid
    refs = [norm_oa(x) for x in (w.get("referenced_works") or []) if norm_oa(x)]
    cites = fetch_meta(cl, refs) if refs else []
    got = {norm_oa(x.get("id")) for x in cites}
    cites += [{"id": r} for r in refs if r not in got]
    cited_by = fetch_cited_by(cl, oa, max_cited_by) if max_cited_by > 0 else []
    conn.execute("DELETE FROM citations WHERE paper_id = ?", (pid,))
    nc = sum(_edge(conn, pid, "cites", x, lib, now) for x in cites)
    nb = sum(_edge(conn, pid, "cited_by", x, lib, now) for x in cited_by)
    conn.execute(
        "INSERT OR REPLACE INTO citation_fetch_state (paper_id, openalex_id, status, cites_n, cited_by_n, fetched_at) "
        "VALUES (?, ?, 'ok', ?, ?, ?)", (pid, oa, nc, nb, now))
    return {"paper_id": pid, "status": "ok", "openalex_id": oa, "cites": nc, "cited_by": nb}


def relink(conn: sqlite3.Connection) -> int:
    """Point unlinked edges at library papers whose OpenAlex id became known later in the run."""
    lib = Library(conn)
    n = 0
    for r in conn.execute("SELECT rowid, other_openalex, doi, paper_id FROM citations WHERE other_paper_id IS NULL").fetchall():
        pid = lib.match({"id": r["other_openalex"], "doi": r["doi"]})
        if pid and pid != r["paper_id"]:
            conn.execute("UPDATE citations SET other_paper_id = ? WHERE rowid = ?", (pid, r["rowid"]))
            n += 1
    return n


def pending(conn: sqlite3.Connection, *, force: bool = False, ids: list[int] | None = None) -> list[dict[str, Any]]:
    sql = ("SELECT p.id, p.title, p.doi, p.arxiv_id, p.openalex_id FROM papers p "
           "LEFT JOIN citation_fetch_state s ON s.paper_id = p.id "
           "WHERE (COALESCE(p.doi, '') != '' OR COALESCE(p.arxiv_id, '') != '' OR COALESCE(p.openalex_id, '') != '')")
    if not force:
        sql += " AND s.paper_id IS NULL"
    rows = [dict(r) for r in conn.execute(sql + " ORDER BY p.id").fetchall()]
    return [r for r in rows if not ids or r["id"] in ids]


def run(conn: sqlite3.Connection, cl: Client, *, force: bool = False, limit: int = 0, ids: list[int] | None = None,
        max_cited_by: int = 200, log: Callable[[str], None] = print) -> dict[str, int]:
    db.ensure_citations_schema(conn)
    todo = pending(conn, force=force, ids=ids)
    if limit:
        todo = todo[:limit]
    lib = Library(conn)
    counts = {"ok": 0, "not_found": 0, "failed": 0}
    fails = 0
    for i, p in enumerate(todo, 1):
        try:
            r = process_paper(conn, cl, p, lib, max_cited_by)
            conn.commit()
            fails = 0
            counts[r["status"]] += 1
            log(f"[{i}/{len(todo)}] #{p['id']} {r['status']:9} cites={r.get('cites', 0):<4} cited_by={r.get('cited_by', 0):<4} {p['title'][:60]}")
        except (RuntimeError, ValueError) as exc:
            conn.rollback()
            counts["failed"] += 1
            fails += 1
            log(f"[{i}/{len(todo)}] #{p['id']} failed: {str(exc)[:120]}")
            if fails >= 5:
                log("OpenAlex failed 5 times in a row; stopping. Rerun to resume where this left off.")
                break
    counts["relinked"] = relink(conn)
    conn.commit()
    return counts


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="")
    ap.add_argument("--force", action="store_true", help="refetch papers that already have edges")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--ids", default="", help="comma-separated paper ids")
    ap.add_argument("--delay", type=float, default=0.5, help="minimum seconds between requests")
    ap.add_argument("--timeout", type=float, default=20.0)
    ap.add_argument("--max-cited-by", type=int, default=200, help="cap on citing works stored per paper (0 = skip)")
    ap.add_argument("--mailto", default="", help="optional contact email for OpenAlex's polite pool")
    a = ap.parse_args()

    path = Path(a.db) if a.db else db.DB_PATH
    db.init_db(path)
    ids = [int(x) for x in a.ids.split(",") if x.strip().isdigit()] or None
    cl = Client(delay=max(0.1, a.delay), timeout=a.timeout, mailto=a.mailto)
    with db.get_connection(path) as conn:
        counts = run(conn, cl, force=a.force, limit=a.limit, ids=ids, max_cited_by=max(0, a.max_cited_by))
    print(" · ".join(f"{k} {v}" for k, v in counts.items()), f"· {cl.calls} requests")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
