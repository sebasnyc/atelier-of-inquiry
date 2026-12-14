"""SQLite + FTS5 database layer for the Local AI & RAG research paper database."""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent
DB_PATH = ROOT_DIR / "papers_db.sqlite"
PAPERS_DIR = ROOT_DIR / "papers"


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS papers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    arxiv_id TEXT UNIQUE,
    doi TEXT,
    openalex_id TEXT,
    title TEXT NOT NULL,
    authors_json TEXT NOT NULL DEFAULT '[]',
    authors_display TEXT NOT NULL DEFAULT '',
    published_date TEXT,
    year INTEGER,
    primary_category TEXT,
    domain TEXT NOT NULL DEFAULT 'RAG',
    subtopic TEXT NOT NULL DEFAULT '',
    abstract TEXT NOT NULL DEFAULT '',
    key_takeaway TEXT NOT NULL DEFAULT '',
    venue_or_comment TEXT DEFAULT '',
    cited_by_count INTEGER,
    abs_url TEXT DEFAULT '',
    pdf_url TEXT DEFAULT '',
    local_pdf_path TEXT DEFAULT '',
    pdf_downloaded INTEGER NOT NULL DEFAULT 0,
    pdf_size_bytes INTEGER,
    reading_status TEXT NOT NULL DEFAULT 'unread'
        CHECK (reading_status IN ('unread', 'reading', 'read', 'favorite')),
    rating INTEGER CHECK (rating IS NULL OR (rating >= 1 AND rating <= 5)),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_tags (
    paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (paper_id, tag_id)
);

CREATE INDEX IF NOT EXISTS idx_papers_year ON papers(year);
CREATE INDEX IF NOT EXISTS idx_papers_domain ON papers(domain);
CREATE INDEX IF NOT EXISTS idx_papers_subtopic ON papers(subtopic);
CREATE INDEX IF NOT EXISTS idx_papers_status ON papers(reading_status);
CREATE INDEX IF NOT EXISTS idx_papers_arxiv_id ON papers(arxiv_id);

CREATE VIRTUAL TABLE IF NOT EXISTS papers_fts USING fts5(
    title,
    authors_display,
    abstract,
    key_takeaway,
    subtopic,
    notes,
    content='papers',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS papers_ai AFTER INSERT ON papers BEGIN
    INSERT INTO papers_fts(
        rowid, title, authors_display, abstract, key_takeaway, subtopic, notes
    ) VALUES (
        new.id, new.title, new.authors_display, new.abstract, new.key_takeaway, new.subtopic, new.notes
    );
END;

CREATE TRIGGER IF NOT EXISTS papers_ad AFTER DELETE ON papers BEGIN
    INSERT INTO papers_fts(
        papers_fts, rowid, title, authors_display, abstract, key_takeaway, subtopic, notes
    ) VALUES (
        'delete', old.id, old.title, old.authors_display, old.abstract, old.key_takeaway, old.subtopic, old.notes
    );
END;

CREATE TRIGGER IF NOT EXISTS papers_au AFTER UPDATE ON papers BEGIN
    INSERT INTO papers_fts(
        papers_fts, rowid, title, authors_display, abstract, key_takeaway, subtopic, notes
    ) VALUES (
        'delete', old.id, old.title, old.authors_display, old.abstract, old.key_takeaway, old.subtopic, old.notes
    );
    INSERT INTO papers_fts(
        rowid, title, authors_display, abstract, key_takeaway, subtopic, notes
    ) VALUES (
        new.id, new.title, new.authors_display, new.abstract, new.key_takeaway, new.subtopic, new.notes
    );
END;

CREATE TABLE IF NOT EXISTS paper_chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL,
    chunk_index INTEGER NOT NULL,
    text TEXT NOT NULL,
    vec BLOB NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chunks_paper_id ON paper_chunks(paper_id);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text,
    content='paper_chunks',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON paper_chunks BEGIN
    INSERT INTO chunks_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON paper_chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;

CREATE TABLE IF NOT EXISTS jarvis_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL DEFAULT 'New Briefing',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jarvis_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES jarvis_sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'tool')),
    content TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jarvis_msg_session ON jarvis_messages(session_id);

CREATE TABLE IF NOT EXISTS jarvis_memory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL DEFAULT 'fact' CHECK (category IN ('fact', 'preference', 'reminder', 'project')),
    key TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'done')),
    due_at TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vault_docs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_path TEXT UNIQUE NOT NULL,
    rel_path TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    folder_label TEXT NOT NULL DEFAULT 'vault',
    sha256 TEXT NOT NULL DEFAULT '',
    char_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vault_chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL REFERENCES vault_docs(id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL,
    heading TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    vec BLOB NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_vault_chunks_doc ON vault_chunks(doc_id);

CREATE VIRTUAL TABLE IF NOT EXISTS vault_chunks_fts USING fts5(
    heading,
    text,
    content='vault_chunks',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS vault_chunks_ai AFTER INSERT ON vault_chunks BEGIN
    INSERT INTO vault_chunks_fts(rowid, heading, text) VALUES (new.id, new.heading, new.text);
END;

CREATE TRIGGER IF NOT EXISTS vault_chunks_ad AFTER DELETE ON vault_chunks BEGIN
    INSERT INTO vault_chunks_fts(vault_chunks_fts, rowid, heading, text)
    VALUES ('delete', old.id, old.heading, old.text);
END;

CREATE TABLE IF NOT EXISTS vault_folders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    folder_path TEXT UNIQUE NOT NULL,
    folder_label TEXT NOT NULL DEFAULT 'vault',
    last_synced_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
"""


def get_connection(db_path: Path = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: Path = DB_PATH) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with get_connection(db_path) as conn:
        conn.executescript(SCHEMA_SQL)


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def _format_authors(authors: list[str] | str) -> tuple[str, str]:
    if isinstance(authors, str):
        try:
            parsed = json.loads(authors)
            if isinstance(parsed, list):
                authors_list = [str(a).strip() for a in parsed if str(a).strip()]
            else:
                authors_list = [a.strip() for a in authors.split(",") if a.strip()]
        except json.JSONDecodeError:
            authors_list = [a.strip() for a in authors.split(",") if a.strip()]
    else:
        authors_list = [str(a).strip() for a in authors if str(a).strip()]
    return json.dumps(authors_list, ensure_ascii=False), ", ".join(authors_list)


def _extract_year(published_date: str | None, fallback_year: int | None = None) -> int | None:
    if fallback_year:
        return int(fallback_year)
    if not published_date:
        return None
    m = re.match(r"(\d{4})", str(published_date))
    return int(m.group(1)) if m else None


def upsert_paper(conn: sqlite3.Connection, data: dict[str, Any]) -> int:
    """Insert or update a paper record by arxiv_id (or title if arxiv_id missing)."""
    now = _now_iso()
    authors_json, authors_display = _format_authors(data.get("authors", []))
    published_date = data.get("published_date") or ""
    year = _extract_year(published_date, data.get("year"))
    arxiv_id = (data.get("arxiv_id") or "").strip() or None

    existing = None
    if arxiv_id:
        existing = conn.execute(
            "SELECT id, reading_status, rating, notes FROM papers WHERE arxiv_id = ?",
            (arxiv_id,),
        ).fetchone()
    if not existing and data.get("title"):
        existing = conn.execute(
            "SELECT id, reading_status, rating, notes FROM papers WHERE lower(title) = lower(?)",
            (data["title"].strip(),),
        ).fetchone()

    local_pdf_path = data.get("local_pdf_path") or ""
    pdf_downloaded = int(bool(data.get("pdf_downloaded", False)))
    pdf_size_bytes = data.get("pdf_size_bytes")

    if existing:
        paper_id = existing["id"]
        conn.execute(
            """
            UPDATE papers SET
                doi = COALESCE(?, doi),
                openalex_id = COALESCE(?, openalex_id),
                title = ?,
                authors_json = ?,
                authors_display = ?,
                published_date = COALESCE(NULLIF(?, ''), published_date),
                year = COALESCE(?, year),
                primary_category = COALESCE(NULLIF(?, ''), primary_category),
                domain = ?,
                subtopic = ?,
                abstract = ?,
                key_takeaway = CASE WHEN ? != '' THEN ? ELSE key_takeaway END,
                venue_or_comment = COALESCE(NULLIF(?, ''), venue_or_comment),
                cited_by_count = COALESCE(?, cited_by_count),
                abs_url = COALESCE(NULLIF(?, ''), abs_url),
                pdf_url = COALESCE(NULLIF(?, ''), pdf_url),
                local_pdf_path = CASE WHEN ? != '' THEN ? ELSE local_pdf_path END,
                pdf_downloaded = CASE WHEN ? = 1 THEN 1 ELSE pdf_downloaded END,
                pdf_size_bytes = COALESCE(?, pdf_size_bytes),
                updated_at = ?
            WHERE id = ?
            """,
            (
                data.get("doi"),
                data.get("openalex_id"),
                data["title"].strip(),
                authors_json,
                authors_display,
                published_date,
                year,
                data.get("primary_category") or "",
                data.get("domain", "RAG"),
                data.get("subtopic", ""),
                (data.get("abstract") or "").strip(),
                data.get("key_takeaway", ""),
                data.get("key_takeaway", ""),
                data.get("venue_or_comment") or "",
                data.get("cited_by_count"),
                data.get("abs_url") or "",
                data.get("pdf_url") or "",
                local_pdf_path,
                local_pdf_path,
                pdf_downloaded,
                pdf_size_bytes,
                now,
                paper_id,
            ),
        )
    else:
        cur = conn.execute(
            """
            INSERT INTO papers (
                arxiv_id, doi, openalex_id, title, authors_json, authors_display,
                published_date, year, primary_category, domain, subtopic,
                abstract, key_takeaway, venue_or_comment, cited_by_count,
                abs_url, pdf_url, local_pdf_path, pdf_downloaded, pdf_size_bytes,
                reading_status, rating, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                arxiv_id,
                data.get("doi"),
                data.get("openalex_id"),
                data["title"].strip(),
                authors_json,
                authors_display,
                published_date,
                year,
                data.get("primary_category") or "",
                data.get("domain", "RAG"),
                data.get("subtopic", ""),
                (data.get("abstract") or "").strip(),
                data.get("key_takeaway", ""),
                data.get("venue_or_comment") or "",
                data.get("cited_by_count"),
                data.get("abs_url") or "",
                data.get("pdf_url") or "",
                local_pdf_path,
                pdf_downloaded,
                pdf_size_bytes,
                data.get("reading_status", "unread"),
                data.get("rating"),
                data.get("notes", ""),
                now,
                now,
            ),
        )
        paper_id = cur.lastrowid

    tags = data.get("tags")
    if tags is not None:
        set_paper_tags(conn, paper_id, tags)

    return int(paper_id)


def set_paper_tags(conn: sqlite3.Connection, paper_id: int, tags: list[str]) -> None:
    clean_tags = sorted({t.strip().lower() for t in tags if t and t.strip()})
    conn.execute("DELETE FROM paper_tags WHERE paper_id = ?", (paper_id,))
    for tag in clean_tags:
        conn.execute("INSERT OR IGNORE INTO tags(name) VALUES (?)", (tag,))
        row = conn.execute("SELECT id FROM tags WHERE name = ?", (tag,)).fetchone()
        if row:
            conn.execute(
                "INSERT OR IGNORE INTO paper_tags(paper_id, tag_id) VALUES (?, ?)",
                (paper_id, row["id"]),
            )


def _row_to_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    try:
        d["authors"] = json.loads(d.pop("authors_json", "[]"))
    except json.JSONDecodeError:
        d["authors"] = []
    tag_rows = conn.execute(
        """
        SELECT t.name FROM tags t
        JOIN paper_tags pt ON pt.tag_id = t.id
        WHERE pt.paper_id = ?
        ORDER BY t.name
        """,
        (d["id"],),
    ).fetchall()
    d["tags"] = [r["name"] for r in tag_rows]
    d["pdf_downloaded"] = bool(d.get("pdf_downloaded"))
    return d


def _safe_fts_query(q: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_.-]+", q)
    if not tokens:
        return ""
    return " AND ".join(f'"{t}"*' for t in tokens)


def query_papers(
    conn: sqlite3.Connection,
    *,
    q: str = "",
    domain: str = "",
    subtopic: str = "",
    year: int | None = None,
    status: str = "",
    tag: str = "",
    has_pdf: bool | None = None,
    sort: str = "year_desc",
) -> list[dict[str, Any]]:
    where: list[str] = []
    params: list[Any] = []
    joins: list[str] = []

    fts_expr = _safe_fts_query(q) if q.strip() else ""
    if fts_expr:
        joins.append("JOIN papers_fts ON papers_fts.rowid = p.id")
        where.append("papers_fts MATCH ?")
        params.append(fts_expr)

    if domain:
        where.append("p.domain = ?")
        params.append(domain)
    if subtopic:
        where.append("p.subtopic = ?")
        params.append(subtopic)
    if year is not None:
        where.append("p.year = ?")
        params.append(year)
    if status:
        where.append("p.reading_status = ?")
        params.append(status)
    if has_pdf is not None:
        where.append("p.pdf_downloaded = ?")
        params.append(1 if has_pdf else 0)
    if tag:
        joins.append("JOIN paper_tags pt ON pt.paper_id = p.id")
        joins.append("JOIN tags t ON t.id = pt.tag_id")
        where.append("lower(t.name) = lower(?)")
        params.append(tag.strip())

    order_map = {
        "year_desc": "COALESCE(p.year, 0) DESC, p.published_date DESC, p.id DESC",
        "year_asc": "COALESCE(p.year, 0) ASC, p.published_date ASC, p.id ASC",
        "citations_desc": "COALESCE(p.cited_by_count, -1) DESC, COALESCE(p.year, 0) DESC",
        "title_asc": "lower(p.title) ASC",
        "relevance": "bm25(papers_fts)" if fts_expr else "COALESCE(p.year, 0) DESC",
    }
    order_sql = order_map.get(sort, order_map["year_desc"])

    sql = f"SELECT DISTINCT p.* FROM papers p {' '.join(joins)}"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += f" ORDER BY {order_sql}"

    rows = conn.execute(sql, params).fetchall()
    return [_row_to_dict(conn, r) for r in rows]


def get_paper(conn: sqlite3.Connection, paper_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    return _row_to_dict(conn, row) if row else None


def update_paper_user_fields(
    conn: sqlite3.Connection,
    paper_id: int,
    *,
    reading_status: str | None = None,
    rating: int | None = ...,
    notes: str | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any] | None:
    existing = conn.execute("SELECT id FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if not existing:
        return None
    updates: list[str] = []
    params: list[Any] = []
    if reading_status is not None:
        updates.append("reading_status = ?")
        params.append(reading_status)
    if rating is not ...:
        updates.append("rating = ?")
        params.append(rating)
    if notes is not None:
        updates.append("notes = ?")
        params.append(notes)
    if updates:
        updates.append("updated_at = ?")
        params.append(_now_iso())
        params.append(paper_id)
        conn.execute(f"UPDATE papers SET {', '.join(updates)} WHERE id = ?", params)
    if tags is not None:
        set_paper_tags(conn, paper_id, tags)
    conn.commit()
    return get_paper(conn, paper_id)


def get_stats(conn: sqlite3.Connection) -> dict[str, Any]:
    total = conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0]
    pdfs = conn.execute("SELECT COUNT(*) FROM papers WHERE pdf_downloaded = 1").fetchone()[0]
    by_domain = [
        dict(r)
        for r in conn.execute(
            "SELECT domain, COUNT(*) AS count FROM papers GROUP BY domain ORDER BY count DESC"
        ).fetchall()
    ]
    by_subtopic = [
        dict(r)
        for r in conn.execute(
            "SELECT subtopic, COUNT(*) AS count FROM papers GROUP BY subtopic ORDER BY count DESC"
        ).fetchall()
    ]
    by_year = [
        dict(r)
        for r in conn.execute(
            "SELECT year, COUNT(*) AS count FROM papers WHERE year IS NOT NULL GROUP BY year ORDER BY year DESC"
        ).fetchall()
    ]
    by_status = [
        dict(r)
        for r in conn.execute(
            "SELECT reading_status, COUNT(*) AS count FROM papers GROUP BY reading_status"
        ).fetchall()
    ]
    tags = [
        dict(r)
        for r in conn.execute(
            """
            SELECT t.name, COUNT(pt.paper_id) AS count
            FROM tags t
            JOIN paper_tags pt ON pt.tag_id = t.id
            GROUP BY t.id
            ORDER BY count DESC, t.name ASC
            """
        ).fetchall()
    ]
    return {
        "total_papers": total,
        "pdfs_downloaded": pdfs,
        "by_domain": by_domain,
        "by_subtopic": by_subtopic,
        "by_year": by_year,
        "by_status": by_status,
        "tags": tags,
    }


def to_bibtex(papers: list[dict[str, Any]]) -> str:
    entries: list[str] = []
    for p in papers:
        first_author = "unknown"
        if p.get("authors"):
            first_author = re.sub(r"[^a-zA-Z0-9]", "", p["authors"][0].split()[-1].lower()) or "author"
        year = p.get("year") or "nd"
        arxiv_clean = re.sub(r"[^a-zA-Z0-9]", "", (p.get("arxiv_id") or str(p["id"])))
        key = f"{first_author}{year}_{arxiv_clean}"
        authors_bib = " and ".join(p.get("authors") or ["Unknown"])
        lines = [
            f"@article{{{key},",
            f"  title = {{{p['title']}}},",
            f"  author = {{{authors_bib}}},",
            f"  year = {{{year}}},",
        ]
        if p.get("arxiv_id"):
            lines.append(f"  eprint = {{{p['arxiv_id']}}},")
            lines.append("  archivePrefix = {arXiv},")
        if p.get("primary_category"):
            lines.append(f"  primaryClass = {{{p['primary_category']}}},")
        if p.get("doi"):
            lines.append(f"  doi = {{{p['doi']}}},")
        if p.get("abs_url"):
            lines.append(f"  url = {{{p['abs_url']}}},")
        lines.append("}")
        entries.append("\n".join(lines))
    return "\n\n".join(entries) + ("\n" if entries else "")


def to_csv(papers: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    fields = [
        "id",
        "arxiv_id",
        "doi",
        "title",
        "authors_display",
        "year",
        "published_date",
        "domain",
        "subtopic",
        "cited_by_count",
        "reading_status",
        "rating",
        "tags",
        "abs_url",
        "pdf_url",
        "local_pdf_path",
        "pdf_downloaded",
        "key_takeaway",
        "abstract",
        "notes",
    ]
    writer = csv.DictWriter(buf, fieldnames=fields)
    writer.writeheader()
    for p in papers:
        row = {k: p.get(k, "") for k in fields}
        row["tags"] = ", ".join(p.get("tags") or [])
        writer.writerow(row)
    return buf.getvalue()


def get_concept_graph(conn: sqlite3.Connection) -> dict[str, Any]:
    """Build concept graph nodes and tag/bridge edges across all papers."""
    papers = query_papers(conn, sort="citations_desc")
    nodes = [
        {
            "id": p["id"],
            "title": p["title"],
            "domain": p["domain"],
            "subtopic": p["subtopic"],
            "year": p.get("year"),
            "cited_by_count": p.get("cited_by_count") or 0,
            "tags": p.get("tags") or [],
        }
        for p in papers
    ]
    tag_sets = {n["id"]: set(n["tags"]) for n in nodes}
    domain_of = {n["id"]: n["domain"] for n in nodes}
    subtopic_of = {n["id"]: n["subtopic"] for n in nodes}

    # Build top weighted edges per node (shared tags + cross-domain bridges)
    edges_map: dict[tuple[int, int], dict[str, Any]] = {}
    for i, a in enumerate(nodes):
        candidates: list[tuple[float, int, list[str], bool]] = []
        ta = tag_sets[a["id"]]
        for b in nodes[i + 1 :]:
            shared = sorted(ta & tag_sets[b["id"]])
            cross_domain = domain_of[a["id"]] != domain_of[b["id"]]
            same_sub = subtopic_of[a["id"]] == subtopic_of[b["id"]]
            if not shared and not same_sub:
                continue
            weight = len(shared) * 2.0 + (1.5 if cross_domain and shared else 0.0) + (0.6 if same_sub else 0.0)
            if len(shared) >= 1 or same_sub:
                candidates.append((weight, b["id"], shared, cross_domain))
        candidates.sort(key=lambda x: x[0], reverse=True)
        for weight, bid, shared, cross_domain in candidates[:4]:
            u, v = (a["id"], bid) if a["id"] < bid else (bid, a["id"])
            if (u, v) not in edges_map or weight > edges_map[(u, v)]["weight"]:
                edges_map[(u, v)] = {
                    "source": u,
                    "target": v,
                    "weight": round(weight, 2),
                    "shared_tags": shared,
                    "cross_domain": cross_domain,
                }
    return {"nodes": nodes, "edges": list(edges_map.values())}


def to_rss(papers: list[dict[str, Any]], title: str = "Atelier of Inquiry — Reading List", link: str = "") -> str:
    """Export papers as an RSS 2.0 XML feed."""
    import html

    items = []
    for p in papers[:50]:
        desc = html.escape(p.get("key_takeaway") or p.get("abstract") or "")
        ptitle = html.escape(p.get("title") or "")
        purl = html.escape(p.get("abs_url") or link)
        cat = html.escape(f"{p.get('domain', '')} / {p.get('subtopic', '')}")
        pub = html.escape(p.get("published_date") or str(p.get("year") or ""))
        items.append(
            f"  <item>\n"
            f"    <title>{ptitle}</title>\n"
            f"    <link>{purl}</link>\n"
            f"    <guid isPermaLink=\"false\">paper-{p['id']}</guid>\n"
            f"    <category>{cat}</category>\n"
            f"    <pubDate>{pub}</pubDate>\n"
            f"    <description>{desc}</description>\n"
            f"  </item>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0">\n<channel>\n'
        f"  <title>{html.escape(title)}</title>\n"
        f"  <link>{html.escape(link)}</link>\n"
        "  <description>Curated research papers on Local AI, RAG, and Plasma Physics.</description>\n"
        + "\n".join(items)
        + "\n</channel>\n</rss>\n"
    )


def get_meta(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM app_meta WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        """
        INSERT INTO app_meta (key, value, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
        """,
        (key, str(value), _now_iso()),
    )
