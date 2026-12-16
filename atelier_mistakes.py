"""Mistake journal: wrong answers saved with the right one, the course and the kind of slip, and turned into cards in a
"Mistakes" deck (study_cards kind 'mistake') so FSRS brings them back.

Error types are simple heuristics on the SymPy forms: sign error, chain rule missing, product rule missing,
constant of integration missing, arithmetic, wrong method (and "other" when nothing fits).
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any

import db

DECK = "Mistakes"
KIND = "mistake"
_SCHEMA = """CREATE TABLE IF NOT EXISTS math_mistakes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, problem TEXT NOT NULL, wrong TEXT NOT NULL DEFAULT '', right TEXT NOT NULL DEFAULT '',
    course TEXT NOT NULL DEFAULT '', error_type TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '', card_id INTEGER, created_at TEXT NOT NULL)"""
_KIND_COURSE = {"ode": "ode", "rref": "linalg", "det": "linalg", "eigen": "linalg", "inverse": "linalg", "gradient": "calc3",
                "partial": "calc3", "multiple": "calc3", "lagrange": "calc3"}


def ensure(conn: sqlite3.Connection) -> None:
    conn.execute(_SCHEMA)


# ---------------------------------------------------------------------------
# Classifying the slip
# ---------------------------------------------------------------------------
def _zero(e: Any) -> bool:
    import atelier_steps as S

    return S._zero(e)


def _nochain(e: Any, x: Any) -> Any:
    """The derivative you get if you forget every inner derivative (chain rule left out)."""
    import sympy as sp

    if not e.has(x):
        return sp.Integer(0)
    if e == x:
        return sp.Integer(1)
    if e.is_Add:
        return sp.Add(*[_nochain(a, x) for a in e.args])
    if e.is_Mul:
        fs = list(e.args)
        return sp.Add(*[sp.Mul(*(fs[:i] + [_nochain(fs[i], x)] + fs[i + 1:])) for i in range(len(fs))])
    if e.is_Pow and not e.exp.has(x):
        return e.exp * e.base ** (e.exp - 1)
    if isinstance(e, sp.Function) and len(e.args) == 1:
        u = sp.Dummy("u")
        return sp.diff(e.func(u), u).subs(u, e.args[0])
    return sp.diff(e, x)


def classify(kind: str, wrong: str, right: str, *, expr: str = "", var: str = "x", wrong_text: str = "") -> str:
    """Name the slip from the wrong and right answers (plain or LaTeX math)."""
    try:
        import sympy as sp

        import atelier_mathcheck as M
    except Exception:
        return "other"
    wt = wrong_text or wrong or ""
    try:
        W = _rhs(M.parse(_strip_c(wrong)))
        R = _rhs(M.parse(_strip_c(right)))
    except Exception:
        return "other"
    x = sp.Symbol(var or "x")
    try:
        F = M.parse(expr) if expr and kind in ("integral", "derivative") else None
    except Exception:
        F = None
    try:
        D = sp.expand(W - R)
        if kind == "integral" and _zero(sp.diff(D, x)):
            if not re.search(r"\+\s*(?:c\b|k\b|C\d*)|\bconstant\b", wt):
                return "constant of integration missing"
            return "other"
        if _zero(W + R):
            return "sign error"
        Re = sp.expand(R)
        for t in sp.Add.make_args(Re):
            if len(sp.Add.make_args(Re)) > 1 and _zero(Re - 2 * t - W):
                return "sign error"
        if kind == "integral" and F is not None:
            dW = sp.diff(W, x)
            if _zero(dW + F):
                return "sign error"
            try:
                ratio = sp.simplify(dW / F)
                if ratio.is_number and ratio != 1:
                    return "arithmetic"
            except Exception:
                pass
        if kind == "derivative" and F is not None:
            nc = _nochain(F, x)
            if _zero(W - nc) and not _zero(nc - R):
                return "chain rule missing"
            if F.is_Mul:
                fs = [a for a in F.args if a.has(x)]
                if len(fs) == 2 and _zero(W - sp.diff(fs[0], x) * sp.diff(fs[1], x) * (F / (fs[0] * fs[1]))):
                    return "product rule missing"
            num, den = sp.fraction(sp.together(F))
            if den.has(x) and _zero(W - sp.diff(num, x) / sp.diff(den, x)):
                return "quotient rule missing"
        if D.is_number and D != 0:
            return "arithmetic"
        try:
            q = sp.simplify(W / R)
            if q.is_number and q not in (1, -1):
                return "arithmetic"
        except Exception:
            pass
        same_shape = {type(a) for a in sp.preorder_traversal(W) if isinstance(a, sp.Function)} == \
                     {type(a) for a in sp.preorder_traversal(R) if isinstance(a, sp.Function)}
        if same_shape and len(sp.Add.make_args(Re)) == len(sp.Add.make_args(sp.expand(W))):
            return "arithmetic"
        return "wrong method"
    except Exception:
        return "other"


def _strip_c(s: str) -> str:
    s = re.sub(r"\s*\+\s*(?:C\d*|c|K|k)\s*$", "", (s or "").strip())
    s = re.sub(r"^\s*y\s*=\s*", "", s)
    return s.strip().rstrip(".")


def _rhs(e: Any) -> Any:
    import sympy as sp

    return e.rhs if isinstance(e, sp.Eq) else e


# ---------------------------------------------------------------------------
# Saving, listing, cards
# ---------------------------------------------------------------------------
def course_for(conn: sqlite3.Connection | None, text: str, kind: str = "") -> str:
    try:
        import atelier_courses

        fa = atelier_courses.find_alias(text or "")
        if fa:
            return fa[0]
    except Exception:
        pass
    return _KIND_COURSE.get(kind, "")


def _course_name(conn: sqlite3.Connection, slug: str) -> str:
    if not slug:
        return ""
    try:
        import atelier_courses

        c = atelier_courses.get(conn, slug)
        return c["name"] if c else slug
    except Exception:
        return slug


def record(conn: sqlite3.Connection, problem: str, wrong: str, right: str, *, kind: str = "", course: str = "", text: str = "",
           expr: str = "", var: str = "x", source: str = "", error_type: str = "") -> dict[str, Any]:
    """Save one mistake and its card. Returns the stored row (with course name and card id)."""
    ensure(conn)
    problem = (problem or "").strip()[:500]
    course = course or course_for(conn, f"{text} {problem}", kind)
    et = error_type or (classify(kind, wrong, right, expr=expr, var=var, wrong_text=wrong) if wrong and right else "other")
    dup = conn.execute("SELECT id FROM math_mistakes WHERE problem = ? AND wrong = ?", (problem, (wrong or "")[:300])).fetchone()
    if dup:
        return get(conn, dup[0]) | {"duplicate": True}
    cur = conn.execute("INSERT INTO math_mistakes (problem, wrong, right, course, error_type, kind, source, created_at) VALUES (?,?,?,?,?,?,?,?)",
                       (problem, (wrong or "")[:300], (right or "")[:500], course, et, kind, source, db._now_iso()))
    mid = cur.lastrowid
    card_id = None
    try:
        import atelier_study

        cname = _course_name(conn, course)
        front = f"{DECK} · {cname}: {problem}" if cname else f"{DECK}: {problem}"
        back = (f"{right}" if right else "Work it out and check it with SymPy.") + (f"\n\nLast time you wrote {wrong} ({et})." if wrong else "")
        card_id = atelier_study.add_card(conn, front, back, kind=KIND, source_key=f"mistake:{mid}")
        if card_id:
            conn.execute("UPDATE math_mistakes SET card_id = ? WHERE id = ?", (card_id, mid))
    except Exception:
        pass
    conn.commit()
    return get(conn, mid)


def get(conn: sqlite3.Connection, mid: int) -> dict[str, Any]:
    ensure(conn)
    r = conn.execute("SELECT * FROM math_mistakes WHERE id = ?", (int(mid),)).fetchone()
    if not r:
        return {}
    d = {k: r[k] for k in r.keys()}
    d["course_name"] = _course_name(conn, d["course"])
    return d


def listing(conn: sqlite3.Connection, course: str = "", limit: int = 50) -> list[dict[str, Any]]:
    ensure(conn)
    if course:
        rows = conn.execute("SELECT id FROM math_mistakes WHERE course = ? ORDER BY id DESC LIMIT ?", (course, int(limit))).fetchall()
    else:
        rows = conn.execute("SELECT id FROM math_mistakes ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
    out = []
    for r in rows:
        d = get(conn, r[0])
        if d.get("card_id"):
            c = conn.execute("SELECT due, status FROM study_cards WHERE id = ?", (d["card_id"],)).fetchone()
            if c:
                d["due"], d["card_status"] = c["due"], c["status"]
        out.append(d)
    return out


def summary(conn: sqlite3.Connection, course: str = "") -> dict[str, Any]:
    ms = listing(conn, course, 500)
    by_type: dict[str, int] = {}
    by_course: dict[str, int] = {}
    for m in ms:
        by_type[m["error_type"] or "other"] = by_type.get(m["error_type"] or "other", 0) + 1
        k = m["course_name"] or "Unfiled"
        by_course[k] = by_course.get(k, 0) + 1
    return {"count": len(ms), "by_type": dict(sorted(by_type.items(), key=lambda kv: -kv[1])),
            "by_course": by_course, "due": len(due_cards(conn, course=course))}


def due_cards(conn: sqlite3.Connection, limit: int = 50, course: str = "") -> list[dict[str, Any]]:
    """Mistake cards due today or earlier (oldest due first)."""
    import datetime as dt

    import atelier_study

    atelier_study.ensure(conn)
    ensure(conn)
    q = ("SELECT c.id card_id, c.front, c.back, c.due, m.id mistake_id FROM study_cards c JOIN math_mistakes m ON m.card_id = c.id "
         "WHERE c.kind = ? AND c.status = 'active' AND c.due <= ?")
    args: list[Any] = [KIND, dt.date.today().isoformat()]
    if course:
        q += " AND m.course = ?"
        args.append(course)
    q += " ORDER BY c.due, c.id LIMIT ?"
    args.append(int(limit))
    return [{k: r[k] for k in r.keys()} for r in conn.execute(q, args).fetchall()]


def api_get(conn: sqlite3.Connection, qs: dict[str, list[str]]) -> tuple[dict[str, Any], int]:
    q1 = lambda k, d="": (qs.get(k) or [d])[0]  # noqa: E731
    course = q1("course")
    if course:
        try:
            import atelier_courses

            c = atelier_courses.resolve(conn, course)
            course = c["slug"] if c else course
        except Exception:
            pass
    try:
        limit = max(1, min(500, int(q1("limit", "50"))))
    except ValueError:
        limit = 50
    return {"mistakes": listing(conn, course, limit), **summary(conn, course), "deck": DECK}, 200
