"""FSRS-5 spaced repetition for study cards, written from the published formulas (no fsrs package).

Ratings: 1 Again, 2 Hard, 3 Good, 4 Easy. Day granularity (cards keep an ISO `due` date).
Card memory state lives in study_cards columns fsrs_s (stability, days), fsrs_d (difficulty 1-10), fsrs_state.
Old SM-2 cards are migrated once: stability from their interval, difficulty from their ease.
"""

from __future__ import annotations

import datetime as dt
import math
import sqlite3
from typing import Any

# FSRS-5 default weights (the published defaults; fit your own later with an optimizer if you like)
W = (0.40255, 1.18385, 3.173, 15.69105, 7.1949, 0.5345, 1.4604, 0.0046, 1.54575, 0.1192, 1.01925,
     1.9395, 0.11, 0.29605, 2.2698, 0.2315, 2.9898, 0.51655, 0.6621)
DECAY = -0.5
FACTOR = 0.9 ** (1 / DECAY) - 1  # 19/81: makes R(S, S) = 0.9
MAX_IVL = 36500
AGAIN, HARD, GOOD, EASY = 1, 2, 3, 4
LABELS = {AGAIN: "Again", HARD: "Hard", GOOD: "Good", EASY: "Easy"}

_COLS = (("fsrs_s", "REAL"), ("fsrs_d", "REAL"), ("fsrs_state", "TEXT NOT NULL DEFAULT 'new'"))
_LOG = """CREATE TABLE IF NOT EXISTS study_review_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, card_id INTEGER NOT NULL, ts TEXT NOT NULL, day TEXT NOT NULL,
    rating INTEGER NOT NULL, elapsed_days INTEGER NOT NULL, stability REAL, difficulty REAL,
    retrievability REAL, interval INTEGER NOT NULL, state TEXT NOT NULL)"""


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def retrievability(elapsed: float, s: float) -> float:
    """Probability of recall after `elapsed` days at stability s."""
    if s <= 0:
        return 0.0
    return (1 + FACTOR * max(0.0, elapsed) / s) ** DECAY


def interval(s: float, retention: float = 0.9) -> int:
    """Days until recall probability drops to `retention`."""
    r = _clamp(retention, 0.7, 0.99)
    days = s / FACTOR * (r ** (1 / DECAY) - 1)
    return int(_clamp(round(days), 1, MAX_IVL))


def init_s(g: int) -> float:
    return max(0.1, W[g - 1])


def init_d(g: int) -> float:
    return _clamp(W[4] - math.exp(W[5] * (g - 1)) + 1, 1, 10)


def next_d(d: float, g: int) -> float:
    delta = -W[6] * (g - 3)
    d2 = d + delta * (10 - d) / 9  # linear damping (FSRS-5)
    d3 = W[7] * init_d(EASY) + (1 - W[7]) * d2  # mean reversion
    return _clamp(d3, 1, 10)


def s_recall(d: float, s: float, r: float, g: int) -> float:
    hard = W[15] if g == HARD else 1.0
    easy = W[16] if g == EASY else 1.0
    inc = math.exp(W[8]) * (11 - d) * s ** (-W[9]) * (math.exp((1 - r) * W[10]) - 1) * hard * easy
    return s * (1 + inc)


def s_forget(d: float, s: float, r: float) -> float:
    sf = W[11] * d ** (-W[12]) * ((s + 1) ** W[13] - 1) * math.exp((1 - r) * W[14])
    return min(sf, s / math.exp(W[17] * W[18]))


def s_short(s: float, g: int) -> float:
    return s * math.exp(W[17] * (g - 3 + W[18]))


def step(s: float | None, d: float | None, state: str, elapsed: int, g: int, retention: float = 0.9) -> dict[str, Any]:
    """One review. Returns new {s, d, state, interval (days, 0 = again today), r (recall prob before review)}."""
    g = int(_clamp(int(g), 1, 4))
    if not s or not d or state == "new":
        s2, d2, r = init_s(g), init_d(g), 0.0
    else:
        r = retrievability(elapsed, s)
        d2 = next_d(d, g)
        if elapsed < 1:
            s2 = s_short(s, g)
        elif g == AGAIN:
            s2 = s_forget(d, s, r)
        else:
            s2 = s_recall(d, s, r, g)
    s2 = _clamp(s2, 0.1, MAX_IVL)
    if g == AGAIN:
        return {"s": s2, "d": d2, "state": "relearning" if state in ("review", "relearning") else "learning",
                "interval": 0, "r": r}
    ivl = interval(s2, retention)
    return {"s": s2, "d": d2, "state": "review", "interval": ivl, "r": r}


def preview(s: float | None, d: float | None, state: str, elapsed: int, retention: float = 0.9) -> dict[int, int]:
    """Interval in days each rating would give (for button labels), kept in Hard <= Good <= Easy order."""
    out = {g: step(s, d, state, elapsed, g, retention)["interval"] for g in (AGAIN, HARD, GOOD, EASY)}
    out[GOOD] = max(out[GOOD], out[HARD])
    out[EASY] = max(out[EASY], out[GOOD] + 1)
    return out


def from_sm2(ease: float, ivl: int, reps: int, lapses: int) -> tuple[float | None, float | None, str]:
    """Best-guess FSRS state for an SM-2 card: S ~ its interval (SM-2 aimed at ~90%), D from ease."""
    if not reps and not ivl:
        return None, None, "new"
    s = float(max(1, ivl or 1))
    d = _clamp(5 - (float(ease or 2.5) - 2.5) * 3.33 + 0.3 * min(int(lapses or 0), 5), 1, 10)
    return s, d, "review"


def rating_from_grade(grade: int) -> int:
    """Map the old 0-5 grades (1 again, 3 hard, 4 good, 5 easy) onto FSRS 1-4. 1-4 pass through if flagged."""
    return {0: AGAIN, 1: AGAIN, 2: AGAIN, 3: HARD, 4: GOOD, 5: EASY}.get(int(grade), GOOD)


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
def ensure(conn: sqlite3.Connection) -> None:
    have = {r[1] for r in conn.execute("PRAGMA table_info(study_cards)")}
    if not have:
        return
    added = False
    for name, typ in _COLS:
        if name not in have:
            conn.execute(f"ALTER TABLE study_cards ADD COLUMN {name} {typ}")
            added = True
    conn.execute(_LOG)
    if added:
        migrate(conn)


def migrate(conn: sqlite3.Connection) -> int:
    """Give every reviewed SM-2 card an FSRS state. Idempotent (only rows without fsrs_s and with reviews)."""
    rows = conn.execute("SELECT id, ease, interval, reps, lapses FROM study_cards WHERE fsrs_s IS NULL AND (reps > 0 OR interval > 0)").fetchall()
    for r in rows:
        s, d, state = from_sm2(r[1], r[2], r[3], r[4])
        conn.execute("UPDATE study_cards SET fsrs_s = ?, fsrs_d = ?, fsrs_state = ? WHERE id = ?", (s, d, state, r[0]))
    return len(rows)


def retention_for(conn: sqlite3.Connection, course: str = "") -> float:
    import db

    for k in ((f"study.retention.{course}",) if course else ()) + ("study.retention",):
        try:
            v = float(db.get_meta(conn, k) or 0)
            if 0.7 <= v <= 0.99:
                return v
        except (ValueError, sqlite3.Error):
            pass
    return 0.9


def review_card(conn: sqlite3.Connection, card_id: int, rating: int, today: dt.date, retention: float | None = None) -> dict[str, Any]:
    """Apply an FSRS rating to a stored card; writes the card and the review log. Caller commits."""
    import db

    ensure(conn)
    r = conn.execute("SELECT * FROM study_cards WHERE id = ?", (card_id,)).fetchone()
    if not r:
        raise KeyError(card_id)
    last = r["last_review"]
    try:
        elapsed = (today - dt.date.fromisoformat(last[:10])).days if last else 0
    except ValueError:
        elapsed = 0
    ret = retention if retention else retention_for(conn)
    out = step(r["fsrs_s"], r["fsrs_d"], r["fsrs_state"] or "new", elapsed, rating, ret)
    due = (today + dt.timedelta(days=out["interval"])).isoformat()
    lapse = 1 if rating == AGAIN and (r["fsrs_state"] or "new") == "review" else 0
    conn.execute("UPDATE study_cards SET fsrs_s = ?, fsrs_d = ?, fsrs_state = ?, interval = ?, reps = reps + 1, "
                 "lapses = lapses + ?, due = ?, last_review = ? WHERE id = ?",
                 (round(out["s"], 4), round(out["d"], 4), out["state"], out["interval"], lapse, due, today.isoformat(), card_id))
    conn.execute("INSERT INTO study_review_log (card_id, ts, day, rating, elapsed_days, stability, difficulty, retrievability, "
                 "interval, state) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (card_id, db._now_iso(), today.isoformat(), rating, elapsed, out["s"], out["d"], round(out["r"], 4),
                  out["interval"], out["state"]))
    return {"due": due, "interval": out["interval"], "stability": round(out["s"], 2), "difficulty": round(out["d"], 2),
            "state": out["state"], "rating": rating, "label": LABELS[rating]}


def card_preview(conn: sqlite3.Connection, card: dict[str, Any], today: dt.date) -> dict[str, int]:
    last = card.get("last_review")
    try:
        el = (today - dt.date.fromisoformat(last[:10])).days if last else 0
    except ValueError:
        el = 0
    return {LABELS[k]: v for k, v in preview(card.get("fsrs_s"), card.get("fsrs_d"), card.get("fsrs_state") or "new", el,
                                             retention_for(conn)).items()}


def true_retention(conn: sqlite3.Connection, days: int = 30, today: dt.date | None = None) -> float | None:
    """Share of reviews of review-state cards (elapsed >= 1 day) in the last `days` that weren't Again."""
    ensure(conn)
    since = ((today or dt.date.today()) - dt.timedelta(days=days)).isoformat()
    row = conn.execute("SELECT COUNT(*), SUM(rating > 1) FROM study_review_log WHERE day >= ? AND elapsed_days >= 1", (since,)).fetchone()
    return round(row[1] / row[0], 3) if row and row[0] else None
