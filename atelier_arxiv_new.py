"""New on arXiv for you: pull the newest listings in your categories, rank them by similarity to your own library
(TF-IDF profile + nearest work you own), keep the top few for the morning brief. Network is optional: with no
connection (or local-only mode) the last cached picks are used and nothing is fetched."""

from __future__ import annotations

import datetime as dt
import math
import os
import re
import sqlite3
import threading
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from typing import Any, Callable

import db

API = "https://export.arxiv.org/api/query"
DEFAULT_CATS = ("physics.plasm-ph",)
_NS = {"a": "http://www.w3.org/2005/Atom"}
_TOK = re.compile(r"[a-z][a-z0-9\-]{2,}")
_STOP = frozenset("""the and for with from that this these those are was were been have has had not but its their our into over
under using use used based via can may also than then such which while where when what how show shows shown paper we study
results result new approach method methods model models data two one first second high low large small present propose
proposed between both each other more most only well within without however here there they them it is be of in on to as at by
an or""".split())
_SCHEMA = """CREATE TABLE IF NOT EXISTS arxiv_new (
    arxiv_id TEXT PRIMARY KEY, title TEXT NOT NULL, abstract TEXT NOT NULL DEFAULT '', authors TEXT NOT NULL DEFAULT '',
    cats TEXT NOT NULL DEFAULT '', published TEXT NOT NULL DEFAULT '', score REAL NOT NULL DEFAULT 0, near_id INTEGER,
    near_title TEXT NOT NULL DEFAULT '', why TEXT NOT NULL DEFAULT '', fetched_day TEXT NOT NULL, dismissed INTEGER NOT NULL DEFAULT 0)"""
Fetch = Callable[[str], bytes]
_BUSY = threading.Lock()


def ensure(conn: sqlite3.Connection) -> None:
    conn.execute(_SCHEMA)


def toks(s: str) -> list[str]:
    return [t for t in _TOK.findall((s or "").lower()) if t not in _STOP]


def categories(conn: sqlite3.Connection, n: int = 3) -> list[str]:
    """Plasma physics always, plus the library's most common arXiv categories."""
    saved = db.get_meta(conn, "arxiv_new.cats")
    if saved:
        return [c.strip() for c in saved.split(",") if c.strip()]
    rows = conn.execute("SELECT primary_category, COUNT(*) n FROM papers WHERE primary_category LIKE '%.%' OR primary_category LIKE '%-%' "
                        "GROUP BY primary_category ORDER BY n DESC LIMIT ?", (n,)).fetchall()
    return list(dict.fromkeys(list(DEFAULT_CATS) + [r[0] for r in rows if r[0]]))


def parse_atom(xml: bytes | str) -> list[dict[str, Any]]:
    root = ET.fromstring(xml)
    out = []
    for e in root.findall("a:entry", _NS):
        raw_id = (e.findtext("a:id", "", _NS) or "").strip()
        m = re.search(r"abs/([^v\s]+)(v\d+)?$", raw_id)
        if not m:
            continue
        out.append({"arxiv_id": m.group(1), "title": " ".join((e.findtext("a:title", "", _NS) or "").split()),
                    "abstract": " ".join((e.findtext("a:summary", "", _NS) or "").split()),
                    "authors": ", ".join(" ".join((a.findtext("a:name", "", _NS) or "").split()) for a in e.findall("a:author", _NS))[:300],
                    "published": (e.findtext("a:published", "", _NS) or "")[:10],
                    "cats": ",".join(c.get("term", "") for c in e.findall("a:category", _NS))})
    return out


def _http(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Atelier/1.0 (personal research library)"})
    with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310 - fixed https endpoint
        return r.read(8_000_000)


def fetch_listings(cats: list[str], per_cat: int = 60, fetch: Fetch | None = None) -> list[dict[str, Any]]:
    out, seen = [], set()
    for c in cats:
        q = urllib.parse.urlencode({"search_query": f"cat:{c}", "sortBy": "submittedDate", "sortOrder": "descending",
                                    "max_results": per_cat})
        try:
            items = parse_atom((fetch or _http)(f"{API}?{q}"))
        except Exception:
            continue
        for it in items:
            if it["arxiv_id"] not in seen:
                seen.add(it["arxiv_id"])
                out.append(it)
    return out


class Profile:
    """TF-IDF over the library's titles + abstracts; the centroid is 'what the library is about'."""

    def __init__(self, docs: list[tuple[int, str, str]]):
        self.ids = [d[0] for d in docs]
        self.titles = [d[1] for d in docs]
        tf = [Counter(toks(d[1] + " " + d[1] + " " + d[2])) for d in docs]
        df = Counter(t for c in tf for t in c)
        n = max(1, len(docs))
        self.idf = {t: math.log((1 + n) / (1 + k)) + 1 for t, k in df.items()}
        self.vecs = [self._norm({t: (1 + math.log(c)) * self.idf[t] for t, c in d.items()}) for d in tf]
        cen: Counter = Counter()
        for v in self.vecs:
            cen.update(v)
        self.centroid = self._norm(dict(cen))

    @staticmethod
    def _norm(v: dict[str, float]) -> dict[str, float]:
        z = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {k: x / z for k, x in v.items()}

    def vec(self, text: str) -> dict[str, float]:
        c = Counter(toks(text))
        return self._norm({t: (1 + math.log(k)) * self.idf.get(t, math.log(len(self.ids) + 1) + 1) for t, k in c.items()})

    @staticmethod
    def cos(a: dict[str, float], b: dict[str, float]) -> float:
        if len(a) > len(b):
            a, b = b, a
        return sum(x * b.get(k, 0.0) for k, x in a.items())

    def score(self, title: str, abstract: str) -> dict[str, Any]:
        v = self.vec(f"{title} {title} {abstract}")
        cen = self.cos(v, self.centroid)
        sims = [self.cos(v, w) for w in self.vecs]
        j = max(range(len(sims)), key=sims.__getitem__) if sims else -1
        near = sims[j] if j >= 0 else 0.0
        why = sorted(v, key=lambda k: -(v[k] * self.centroid.get(k, 0)))[:4]
        return {"score": round(0.4 * cen + 0.6 * near, 4), "near_id": self.ids[j] if j >= 0 else None,
                "near_title": self.titles[j] if j >= 0 else "", "near_sim": round(near, 3),
                "why": ", ".join(w for w in why if self.centroid.get(w, 0) > 0)}


def library_profile(conn: sqlite3.Connection) -> Profile:
    rows = conn.execute("SELECT id, title, abstract FROM papers WHERE trim(title) != ''").fetchall()
    return Profile([(r[0], r[1] or "", r[2] or "") for r in rows])


def refresh(conn: sqlite3.Connection, *, fetch: Fetch | None = None, today: dt.date | None = None, force: bool = False) -> dict[str, Any]:
    """Fetch and rank today's listings (once a day unless forced)."""
    import atelier_reader

    ensure(conn)
    d = (today or dt.date.today()).isoformat()
    if not force and db.get_meta(conn, "arxiv_new.day") == d:
        return {"fetched": 0, "cached": True}
    if fetch is None and atelier_reader.offline(conn):
        return {"fetched": 0, "why": "local-only mode is on"}
    items = fetch_listings(categories(conn), fetch=fetch)
    if not items:
        return {"fetched": 0, "why": "couldn't reach arXiv (offline?)"}
    have = {r[0] for r in conn.execute("SELECT arxiv_id FROM papers WHERE arxiv_id IS NOT NULL")}
    prof = library_profile(conn)
    n = 0
    for it in items:
        if it["arxiv_id"] in have:
            continue
        s = prof.score(it["title"], it["abstract"])
        conn.execute("INSERT INTO arxiv_new (arxiv_id, title, abstract, authors, cats, published, score, near_id, near_title, why, fetched_day) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(arxiv_id) DO UPDATE SET score = excluded.score, "
                     "near_id = excluded.near_id, near_title = excluded.near_title, why = excluded.why",
                     (it["arxiv_id"], it["title"], it["abstract"][:3000], it["authors"], it["cats"], it["published"], s["score"],
                      s["near_id"], s["near_title"], s["why"], d))
        n += 1
    cutoff = ((today or dt.date.today()) - dt.timedelta(days=21)).isoformat()
    conn.execute("DELETE FROM arxiv_new WHERE fetched_day < ? AND dismissed = 0", (cutoff,))
    db.set_meta(conn, "arxiv_new.day", d)
    conn.commit()
    return {"fetched": len(items), "ranked": n}


def top(conn: sqlite3.Connection, n: int = 5, days: int = 7, today: dt.date | None = None) -> list[dict[str, Any]]:
    ensure(conn)
    since = ((today or dt.date.today()) - dt.timedelta(days=days)).isoformat()
    rows = conn.execute("SELECT * FROM arxiv_new WHERE dismissed = 0 AND fetched_day >= ? ORDER BY score DESC LIMIT ?", (since, n)).fetchall()
    return [dict(r) | {"abs_url": f"https://arxiv.org/abs/{r['arxiv_id']}"} for r in rows]


def dismiss(conn: sqlite3.Connection, arxiv_id: str) -> bool:
    ensure(conn)
    n = conn.execute("UPDATE arxiv_new SET dismissed = 1 WHERE arxiv_id = ?", (arxiv_id,)).rowcount
    conn.commit()
    return bool(n)


def maybe_refresh_async(conn: sqlite3.Connection | None = None) -> bool:
    """Daily refresh in the background (never blocks the brief or a request). Uses the same database file as conn."""
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("ATELIER_ARXIV_AUTO") == "0":
        return False  # never touch the network from tests, or when switched off
    path = None
    if conn is not None:
        try:
            if db.get_meta(conn, "arxiv_new.day") == dt.date.today().isoformat():
                return False
            path = next((r[2] for r in conn.execute("PRAGMA database_list") if r[1] == "main"), "") or None
        except sqlite3.Error:
            return False
        if not path:
            return False
    if not _BUSY.acquire(blocking=False):
        return False

    def go() -> None:
        try:
            with (db.get_connection(path) if path else db.get_connection()) as c:
                refresh(c)
        except Exception:
            pass
        finally:
            _BUSY.release()

    threading.Thread(target=go, daemon=True, name="atelier-arxiv-new").start()
    return True


def brief_line(conn: sqlite3.Connection) -> str:
    try:
        t = top(conn, 2, days=3)
    except sqlite3.Error:
        return ""
    if not t:
        return ""
    return "new on arXiv for you: " + "; ".join(f"“{x['title'][:90]}” (like {x['near_title'][:50]})" if x["near_title"] else f"“{x['title'][:90]}”"
                                                for x in t)
