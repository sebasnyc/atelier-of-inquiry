"""Course shelves: spring classes (Calc III, ODE, Physics II, Linear Algebra, Orgo, plus your own) with their
textbooks/chapters; search, quizzes, cards and quests scoped to one course."""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

import db

_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS course_shelves (
        id INTEGER PRIMARY KEY AUTOINCREMENT, slug TEXT UNIQUE NOT NULL, name TEXT NOT NULL, code TEXT NOT NULL DEFAULT '',
        term TEXT NOT NULL DEFAULT '', color TEXT NOT NULL DEFAULT '', subtopics TEXT NOT NULL DEFAULT '[]',
        keywords TEXT NOT NULL DEFAULT '[]', exam_date TEXT NOT NULL DEFAULT '', archived INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS course_works (
        course_id INTEGER NOT NULL REFERENCES course_shelves(id) ON DELETE CASCADE,
        paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
        chapters TEXT NOT NULL DEFAULT '', role TEXT NOT NULL DEFAULT 'textbook', added_at TEXT NOT NULL,
        PRIMARY KEY (course_id, paper_id))""",
]

# Spring 2027 plan. Chapters are reading hints for the shelf, edit them freely.
SPRING = [
    {"slug": "calc3", "name": "Calc III", "code": "MAT 303", "color": "#c9a45c", "subtopics": ["Calculus 3"],
     "keywords": ["multivariable", "vector calculus", "calculus volume 3"],
     "chapters": {"calculus volume 3": "Ch. 2 Vectors in Space · 3 Vector-Valued Functions · 4 Several Variables · 5 Multiple Integration · 6 Vector Calculus"}},
    {"slug": "ode", "name": "Differential Equations", "code": "MAT 501", "color": "#7fb3d5", "subtopics": ["Differential Equations"],
     "keywords": ["diffy qs", "ordinary differential"],
     "chapters": {"diffy qs": "Ch. 0 Intro · 1 First order · 2 Higher order linear · 3 Systems · 6 Laplace transform"}},
    {"slug": "phys2", "name": "Physics II", "code": "PHY 225", "color": "#b58bd6", "subtopics": ["Physics 2"],
     "keywords": ["electromagnet", "maxwell", "university physics volume 2", "electricity and magnetism"], "chapters": {}},
    {"slug": "linalg", "name": "Linear Algebra", "code": "MAT 315", "color": "#8fc79a", "subtopics": ["Linear Algebra"],
     "keywords": ["linear algebra"], "chapters": {"linear algebra (4th": "One Linear Systems · Two Vector Spaces · Three Maps · Four Determinants · Five Similarity"}},
    {"slug": "orgo", "name": "Organic Chemistry", "code": "CHE 230", "color": "#e39a7b", "subtopics": ["Organic Chemistry"],
     "keywords": ["organic chem", "chemistry 2e"], "chapters": {"chemistry 2e": "Ch. 20 Organic Chemistry (bridge until you add an orgo text)"}},
]


class CourseError(Exception):
    pass


def ensure(conn: sqlite3.Connection) -> None:
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'course_works'").fetchone():
        return
    for s in _SCHEMA:
        conn.execute(s)
    conn.commit()


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:40] or "course"


def _row(r: sqlite3.Row) -> dict[str, Any]:
    d = {k: r[k] for k in r.keys()}
    for k in ("subtopics", "keywords"):
        try:
            d[k] = json.loads(d.get(k) or "[]")
        except json.JSONDecodeError:
            d[k] = []
    return d


def add_course(conn: sqlite3.Connection, name: str, *, code: str = "", term: str = "", color: str = "", subtopics: list[str] | None = None,
               keywords: list[str] | None = None, slug: str = "") -> dict[str, Any]:
    ensure(conn)
    name = (name or "").strip()
    if not name:
        raise CourseError("A course needs a name.")
    sl = slug or slugify(name)
    conn.execute("INSERT OR IGNORE INTO course_shelves (slug, name, code, term, color, subtopics, keywords, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (sl, name[:80], code[:20], term[:20], color[:16], json.dumps(subtopics or []), json.dumps(keywords or []), db._now_iso()))
    c = get(conn, sl)
    auto_attach(conn, c["id"])
    conn.commit()
    return get(conn, sl)


def seed_spring(conn: sqlite3.Connection, term: str = "Spring 2027") -> int:
    """Create the five spring shelves once and attach matching works. Returns shelves created."""
    ensure(conn)
    if db.get_meta(conn, "courses.seeded"):
        return 0
    n = 0
    for c in SPRING:
        if conn.execute("SELECT 1 FROM course_shelves WHERE slug = ?", (c["slug"],)).fetchone():
            continue
        conn.execute("INSERT INTO course_shelves (slug, name, code, term, color, subtopics, keywords, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (c["slug"], c["name"], c["code"], term, c["color"], json.dumps(c["subtopics"]), json.dumps(c["keywords"]), db._now_iso()))
        cid = conn.execute("SELECT id FROM course_shelves WHERE slug = ?", (c["slug"],)).fetchone()[0]
        auto_attach(conn, cid, chapter_hints=c["chapters"])
        n += 1
    db.set_meta(conn, "courses.seeded", "1")
    conn.commit()
    return n


def get(conn: sqlite3.Connection, course: str | int) -> dict[str, Any] | None:
    seed_spring(conn)
    if isinstance(course, int) or str(course).isdigit():
        r = conn.execute("SELECT * FROM course_shelves WHERE id = ?", (int(course),)).fetchone()
    else:
        c = str(course or "").strip()
        r = conn.execute("SELECT * FROM course_shelves WHERE slug = ? OR lower(name) = lower(?) OR lower(code) = lower(?)",
                         (slugify(c), c, c)).fetchone()
        if r is None and c:
            r = conn.execute("SELECT * FROM course_shelves WHERE lower(name) LIKE ? ORDER BY id LIMIT 1", (f"%{c.lower()}%",)).fetchone()
    return _row(r) if r else None


def auto_attach(conn: sqlite3.Connection, course_id: int, chapter_hints: dict[str, str] | None = None) -> int:
    """Attach works whose subtopic is one of the course's, or whose title matches a keyword. Textbooks first."""
    c = get(conn, course_id)
    if not c:
        return 0
    subs = [s.lower() for s in c["subtopics"]]
    kws = [k.lower() for k in c["keywords"]]
    n = 0
    for p in conn.execute("SELECT id, title, subtopic, resource_type FROM papers").fetchall():
        t = (p["title"] or "").lower()
        if (p["subtopic"] or "").lower() in subs or any(k in t for k in kws):
            ch = next((v for k, v in (chapter_hints or {}).items() if k in t), "")
            role = "textbook" if (p["resource_type"] or "") == "textbook" else "reading"
            cur = conn.execute("INSERT OR IGNORE INTO course_works (course_id, paper_id, chapters, role, added_at) VALUES (?, ?, ?, ?, ?)",
                               (course_id, p["id"], ch, role, db._now_iso()))
            n += cur.rowcount
    return n


def add_work(conn: sqlite3.Connection, course: str | int, paper_id: int, chapters: str = "", role: str = "") -> dict[str, Any]:
    c = get(conn, course)
    if not c:
        raise CourseError(f"No course '{course}'.")
    p = conn.execute("SELECT resource_type FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if not p:
        raise CourseError(f"No work #{paper_id}.")
    role = role or ("textbook" if p[0] == "textbook" else "reading")
    conn.execute("INSERT INTO course_works (course_id, paper_id, chapters, role, added_at) VALUES (?, ?, ?, ?, ?) "
                 "ON CONFLICT(course_id, paper_id) DO UPDATE SET chapters = excluded.chapters, role = excluded.role",
                 (c["id"], paper_id, chapters[:300], role, db._now_iso()))
    conn.commit()
    return shelf(conn, c["id"])


def remove_work(conn: sqlite3.Connection, course: str | int, paper_id: int) -> bool:
    c = get(conn, course)
    if not c:
        return False
    n = conn.execute("DELETE FROM course_works WHERE course_id = ? AND paper_id = ?", (c["id"], paper_id)).rowcount
    conn.commit()
    return bool(n)


def set_exam(conn: sqlite3.Connection, course: str | int, date: str) -> bool:
    c = get(conn, course)
    if not c or (date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date)):
        return False
    conn.execute("UPDATE course_shelves SET exam_date = ? WHERE id = ?", (date, c["id"]))
    conn.commit()
    return True


def pids(conn: sqlite3.Connection, course: str | int) -> set[int]:
    c = get(conn, course)
    if not c:
        return set()
    return {r[0] for r in conn.execute("SELECT paper_id FROM course_works WHERE course_id = ?", (c["id"],))}


def shelf(conn: sqlite3.Connection, course: str | int) -> dict[str, Any] | None:
    c = get(conn, course)
    if not c:
        return None
    works = [dict(r) for r in conn.execute(
        "SELECT p.id, p.title, p.resource_type, p.subtopic, p.pdf_downloaded, w.chapters, w.role, "
        "(SELECT COUNT(*) FROM paper_chunks k WHERE k.paper_id = p.id) AS chunks "
        "FROM course_works w JOIN papers p ON p.id = w.paper_id WHERE w.course_id = ? "
        "ORDER BY w.role = 'textbook' DESC, p.title", (c["id"],))]
    due = 0
    if works and conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'study_cards'").fetchone():
        ids = [w["id"] for w in works]
        due = conn.execute(f"SELECT COUNT(*) FROM study_cards WHERE status = 'active' AND due <= date('now', 'localtime') "
                           f"AND paper_id IN ({','.join('?' * len(ids))})", ids).fetchone()[0]
    return c | {"works": works, "due": due, "indexed": sum(1 for w in works if w["chunks"])}


def list_courses(conn: sqlite3.Connection, seed: bool = True) -> list[dict[str, Any]]:
    ensure(conn)
    if seed:
        seed_spring(conn)
    return [shelf(conn, r[0]) for r in conn.execute("SELECT id FROM course_shelves WHERE archived = 0 ORDER BY id")]


def course_of_day(conn: sqlite3.Connection, day_ordinal: int) -> dict[str, Any] | None:
    """Rotate through shelves that have indexed works (for the daily quiz quest)."""
    ensure(conn)
    rows = [r[0] for r in conn.execute(
        "SELECT DISTINCT s.id FROM course_shelves s JOIN course_works w ON w.course_id = s.id "
        "JOIN paper_chunks c ON c.paper_id = w.paper_id WHERE s.archived = 0 ORDER BY s.id")]
    return get(conn, rows[day_ordinal % len(rows)]) if rows else None


def search(conn: sqlite3.Connection, course: str | int, q: str, top_k: int = 8) -> dict[str, Any]:
    import atelier_honest

    c = get(conn, course)
    if not c:
        raise CourseError(f"No course '{course}'.")
    res = atelier_honest.search(conn, q, top_k=top_k, pids=pids(conn, c["id"]))
    return res | {"course": c["name"], "slug": c["slug"]}


# --- df-chat: everyday names for the spring shelves ("calc 3", "calc III", "lin alg", "diffeq", "orgo") ---
_N3 = r"(?:3|iii|three)"
_N2 = r"(?:2|ii|two)"
ALIASES: list[tuple[str, str]] = [
    ("calc3", rf"calc(?:ulus)?\s*-?\s*{_N3}|multi\s*-?\s*var(?:iable)?(?:\s+calc(?:ulus)?)?|vector\s+calc(?:ulus)?"),
    ("ode", r"odes?|diff\s*-?\s*eqs?|diffeqs?|differential\s+equations?|diffy\s*q'?s"),
    ("phys2", rf"(?:university\s+)?phys(?:ics)?\s*-?\s*{_N2}|e\s*(?:&|and)\s*m|electricity\s+(?:and|&)\s+magnetism"),
    ("linalg", r"lin(?:ear)?\s*\.?\s*alg(?:ebra)?\.?|linalg"),
    ("orgo", r"orgo|o-?chem|organic(?:\s+chem(?:istry)?)?"),
]
COURSE_RX = re.compile(r"(?<![\w-])(?:" + "|".join(f"(?P<{s}>{p})" for s, p in ALIASES) + r")(?![\w-])", re.I)
_LEAD = re.compile(r"^(?:my|the|our|for|in)\s+|\s+(?:class|course|shelf|lecture)$", re.I)


def alias_slug(text: str) -> str | None:
    """Slug when `text` (alone, give or take 'my'/'class') names a spring course."""
    t = (text or "").strip(" ?.!,")
    for _ in range(3):
        t = _LEAD.sub("", t).strip()
    m = COURSE_RX.fullmatch(t)
    return next((k for k, v in m.groupdict().items() if v), None) if m else None


def find_alias(text: str) -> tuple[str, re.Match[str]] | None:
    """First course alias inside a longer sentence: ('calc3', match)."""
    m = COURSE_RX.search(text or "")
    if not m:
        return None
    return next(k for k, v in m.groupdict().items() if v), m


def resolve(conn: sqlite3.Connection, text: str) -> dict[str, Any] | None:
    """A course shelf from how people say it: alias, slug, name, code, or a unique part of the name."""
    t = (text or "").strip(" ?.!,")
    if not t:
        return None
    slug = alias_slug(t)
    if slug:
        return get(conn, slug)
    for _ in range(3):
        t = _LEAD.sub("", t).strip()
    if len(t) < 3:
        return None
    return get(conn, t)
# --- end df-chat ---
