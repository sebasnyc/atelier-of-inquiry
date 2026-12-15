"""Episodic memory: proposed session summaries + candidate facts (saved only on approval), relevance recall."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import re
import sqlite3
import time
from typing import Any

import numpy as np

import atelier_tools as tools
import db
import jarvis_engine as je
import rag_engine

MAX_FACTS = 5
CATS = ("fact", "preference", "project")

SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_episodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER,
    summary TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    source TEXT NOT NULL DEFAULT 'quiet',
    first_msg_id INTEGER NOT NULL DEFAULT 0,
    last_msg_id INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mem_ep_status ON memory_episodes(status);
CREATE INDEX IF NOT EXISTS idx_mem_ep_session ON memory_episodes(session_id);
CREATE TABLE IF NOT EXISTS memory_candidates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id INTEGER NOT NULL REFERENCES memory_episodes(id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'fact',
    status TEXT NOT NULL DEFAULT 'pending',
    mem_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_mem_cand_ep ON memory_candidates(episode_id);
CREATE TABLE IF NOT EXISTS memory_private (
    session_id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS memory_vecs (
    kind TEXT NOT NULL,
    ref_id INTEGER NOT NULL,
    model TEXT NOT NULL,
    hash TEXT NOT NULL,
    vec BLOB NOT NULL,
    PRIMARY KEY (kind, ref_id, model)
);
CREATE TABLE IF NOT EXISTS memory_queue (
    session_id INTEGER PRIMARY KEY,
    queued_at TEXT NOT NULL DEFAULT ''
);
"""

_DONE: set[str] = set()


def ensure(conn: sqlite3.Connection) -> None:
    """Additive, idempotent schema: new tables only, existing data untouched."""
    try:
        k = str(conn.execute("PRAGMA database_list").fetchone()[2])
    except sqlite3.Error:
        k = ""
    if k and k in _DONE:
        return
    conn.executescript(SCHEMA)
    if k:
        _DONE.add(k)


# ---------------------------------------------------------------------------
# Settings (kept in app_meta so no settings schema change is needed)
# ---------------------------------------------------------------------------
def settings(conn: sqlite3.Connection) -> dict[str, Any]:
    try:
        on = db.get_meta(conn, "memory.enabled", "1") != "0"
        q = int(db.get_meta(conn, "memory.quiet_minutes", "20") or 20)
    except (sqlite3.Error, ValueError):
        on, q = True, 20
    return {"enabled": on, "quiet_minutes": max(2, min(q, 720))}


def save_settings(conn: sqlite3.Connection, patch: dict[str, Any]) -> dict[str, Any]:
    if "enabled" in patch:
        db.set_meta(conn, "memory.enabled", "1" if bool(patch["enabled"]) else "0")
    if "quiet_minutes" in patch:
        try:
            db.set_meta(conn, "memory.quiet_minutes", str(max(2, min(int(patch["quiet_minutes"]), 720))))
        except (TypeError, ValueError):
            raise ValueError("quiet_minutes must be a number")
    conn.commit()
    return settings(conn)


# ---------------------------------------------------------------------------
# Privacy
# ---------------------------------------------------------------------------
def is_private(conn: sqlite3.Connection, sid: int | None) -> bool:
    if not sid:
        return False
    ensure(conn)
    return conn.execute("SELECT 1 FROM memory_private WHERE session_id = ?", (sid,)).fetchone() is not None


def set_private(conn: sqlite3.Connection, sid: int, on: bool = True) -> bool:
    ensure(conn)
    if on:
        conn.execute("INSERT OR IGNORE INTO memory_private (session_id, created_at) VALUES (?, ?)", (sid, db._now_iso()))
        conn.execute("DELETE FROM memory_episodes WHERE session_id = ? AND status = 'pending'", (sid,))
    elif conn.execute("DELETE FROM memory_private WHERE session_id = ?", (sid,)).rowcount:
        last = conn.execute("SELECT MAX(id) FROM jarvis_messages WHERE session_id = ?", (sid,)).fetchone()[0]
        if last:
            now = db._now_iso()
            conn.execute("INSERT INTO memory_episodes (session_id, status, source, last_msg_id, created_at, updated_at) "
                         "VALUES (?, 'skipped', 'private', ?, ?, ?)", (sid, int(last), now, now))
    conn.commit()
    return on


def current_session(conn: sqlite3.Connection) -> int | None:
    r = conn.execute("SELECT session_id FROM jarvis_messages ORDER BY id DESC LIMIT 1").fetchone()
    return int(r[0]) if r else None


_SECRET = re.compile(
    r"(pass(?:word|phrase|code)|\bpin\b|api[ _-]?key|secret|token|private key|seed phrase|recovery phrase|"
    r"social security|\bssn\b|routing number|account number|credit card|cvv|\b\d{3}-\d{2}-\d{4}\b|\b(?:\d[ -]?){12,19}\b)",
    re.I,
)


def _safe_fact(t: str) -> bool:
    return 3 <= len(t) <= 300 and not _SECRET.search(t)


# ---------------------------------------------------------------------------
# Text similarity helpers
# ---------------------------------------------------------------------------
_STOP = frozenset(
    "the and for that with this from are was were have has been being which their they them these those into over such "
    "than then when where while also can could may might will would what who how why you your yours about just like "
    "want wants need needs does did doing done get got make made know think tell said say says user users atelier "
    "today yesterday tomorrow really very some any all its it's i'm i've don't let's".split()
)


def _toks(text: str) -> set[str]:
    ws = [w for w in re.findall(r"[a-z0-9][a-z0-9+#.-]*[a-z0-9+#]|[a-z0-9]", (text or "").lower()) if len(w) >= 3 and w not in _STOP]
    return set(ws) | {w[:5] for w in ws if len(w) >= 6}


def _kw(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / math.sqrt(len(a) * len(b))


def _dupe(t: str, existing: list[str]) -> bool:
    a = _toks(t)
    n = re.sub(r"\W+", " ", t.lower()).strip()
    for e in existing:
        if n == re.sub(r"\W+", " ", e.lower()).strip():
            return True
        b = _toks(e)
        if a and b and len(a & b) / len(a | b) >= 0.75:
            return True
    return False


# ---------------------------------------------------------------------------
# Proposals
# ---------------------------------------------------------------------------
def _brain():
    import atelier_brain

    return atelier_brain


def _brain_online() -> bool:
    try:
        return bool(_brain().brain_status().get("online"))
    except Exception:
        return False


def _facts(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [m for m in je.list_memory(conn, status="active") if m["category"] != "reminder"]


def _done_upto(conn: sqlite3.Connection, sid: int) -> int:
    r = conn.execute("SELECT MAX(last_msg_id) FROM memory_episodes WHERE session_id = ?", (sid,)).fetchone()
    return int(r[0] or 0)


def _pending_msgs(conn: sqlite3.Connection, sid: int) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(
        "SELECT id, role, content, created_at FROM jarvis_messages WHERE session_id = ? AND id > ? AND role IN ('user', 'assistant') ORDER BY id",
        (sid, _done_upto(conn, sid))).fetchall()]


def _meaningful(msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [m for m in msgs if m["role"] == "user" and len((m["content"] or "").strip()) > 8 and not je._SMALLTALK_RE.match(m["content"])]


_PROMPT = (
    "You distill one conversation between the user and their assistant Atelier into memory. Reply with JSON only:\n"
    '{"summary": "...", "facts": [{"text": "...", "category": "fact|preference|project"}]}\n'
    "- summary: 1-2 plain sentences on what was discussed or decided, past tense, about \"the user\". Empty string if trivial.\n"
    f"- facts: at most {MAX_FACTS} durable things about the user worth knowing weeks from now: their work, projects, goals, decisions, "
    "preferences, people they mention. One short sentence each, stated as fact about the user.\n"
    "- Leave out small talk, one-off questions, anything the assistant said on its own, and anything already known (listed below).\n"
    "- Never include passwords, keys, codes, account or ID numbers. Leave out health, money or relationship details unless the user "
    "plainly asked for them to be remembered.\n"
    "- If nothing is worth keeping, return {\"summary\": \"\", \"facts\": []}."
)


def _parse(raw: str) -> dict[str, Any]:
    s = re.sub(r"```(?:json)?", "", raw or "")
    s = re.sub(r"<think>.*?</think>", "", s, flags=re.S)
    m = re.search(r"\{.*\}", s, re.S)
    if not m:
        return {"summary": "", "facts": []}
    try:
        d = json.loads(m.group(0))
    except json.JSONDecodeError:
        return {"summary": "", "facts": []}
    if not isinstance(d, dict):
        return {"summary": "", "facts": []}
    facts = []
    for f in d.get("facts") or []:
        if isinstance(f, str):
            f = {"text": f}
        if not isinstance(f, dict):
            continue
        t = re.sub(r"\s+", " ", str(f.get("text") or f.get("fact") or "")).strip().strip("-• ")
        c = str(f.get("category") or "fact").lower()
        facts.append({"text": t, "category": c if c in CATS else "fact"})
    return {"summary": re.sub(r"\s+", " ", str(d.get("summary") or "")).strip()[:600], "facts": facts}


def propose(conn: sqlite3.Connection, sid: int, *, source: str = "quiet", min_user: int = 2) -> dict[str, Any] | None:
    """Ask the brain for a summary + candidate facts for a session's unprocessed messages. Stores a *pending* episode."""
    ensure(conn)
    if not sid or not settings(conn)["enabled"] or is_private(conn, sid):
        return None
    msgs = _pending_msgs(conn, sid)
    if len(_meaningful(msgs)) < min_user:
        return None
    lines = [f"{'User' if m['role'] == 'user' else 'Atelier'}: {je._clip(m['content'], 600)}" for m in msgs]
    convo = "\n".join(lines)[-7000:]
    known = [f["content"] for f in _facts(conn)]
    k_list = "\n".join(f"- {k}" for k in known[:40]) or "(none)"
    raw = _brain().complete([
        {"role": "system", "content": _PROMPT},
        {"role": "user", "content": f"Already known:\n{k_list}\n\nConversation:\n{convo}"},
    ], max_tokens=500)
    d = _parse(raw)
    facts: list[dict[str, str]] = []
    for f in d["facts"]:
        if _safe_fact(f["text"]) and not _dupe(f["text"], known + [x["text"] for x in facts]):
            facts.append(f)
        if len(facts) >= MAX_FACTS:
            break
    summary = d["summary"] if not _SECRET.search(d["summary"]) else ""
    now = db._now_iso()
    status = "pending" if (summary or facts) else "skipped"
    cur = conn.execute(
        "INSERT INTO memory_episodes (session_id, summary, status, source, first_msg_id, last_msg_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (sid, summary, status, source, msgs[0]["id"], msgs[-1]["id"], now, now))
    eid = int(cur.lastrowid)
    for f in facts:
        conn.execute("INSERT INTO memory_candidates (episode_id, content, category) VALUES (?, ?, ?)", (eid, f["text"], f["category"]))
    conn.commit()
    return get_episode(conn, eid) if status == "pending" else None


def get_episode(conn: sqlite3.Connection, eid: int) -> dict[str, Any] | None:
    ensure(conn)
    r = conn.execute("SELECT * FROM memory_episodes WHERE id = ?", (eid,)).fetchone()
    if not r:
        return None
    ep = dict(r)
    ep["facts"] = [dict(c) for c in conn.execute("SELECT * FROM memory_candidates WHERE episode_id = ? ORDER BY id", (eid,)).fetchall()]
    return ep


def pending_actions(ep: dict[str, Any]) -> list[dict[str, Any]]:
    fs = [f["content"] for f in ep["facts"] if f["status"] == "pending"]
    what = "; ".join(fs) if fs else ep["summary"]
    n = len(fs)
    lbl = (f"Keep {n} memor{'y' if n == 1 else 'ies'}" if n else "Keep this conversation's summary") + f": {je._clip(what, 220)}"
    return [
        {"action": "memory_approve", "label": lbl, "params": {"episode_id": ep["id"]}},
        {"action": "memory_dismiss", "label": "Keep nothing from this conversation", "params": {"episode_id": ep["id"]}},
    ]


def proposal_text(ep: dict[str, Any]) -> str:
    body = [f"From our conversation, here's what I'd keep. Nothing is saved unless you approve."]
    if ep["summary"]:
        body.append(f"Summary: {ep['summary']}")
    body += [f"- {f['content']}" for f in ep["facts"] if f["status"] == "pending"]
    return "\n".join(body)


def list_pending(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    ensure(conn)
    ids = [r[0] for r in conn.execute("SELECT id FROM memory_episodes WHERE status = 'pending' ORDER BY id DESC LIMIT 20").fetchall()]
    return [e for e in (get_episode(conn, i) for i in ids) if e]


def approve(conn: sqlite3.Connection, eid: int, *, summary: str | None = None, facts: list[dict[str, Any]] | None = None,
            keep_summary: bool = True) -> dict[str, Any]:
    """Save an episode. `facts` (optional) = [{id, keep, text?, category?}] lets the user pick and edit; default keeps all."""
    ep = get_episode(conn, eid)
    if not ep:
        raise ValueError("No such memory proposal")
    if ep["status"] != "pending":
        raise ValueError(f"That proposal is already {ep['status']}")
    edits = {int(f["id"]): f for f in (facts or []) if isinstance(f, dict) and str(f.get("id", "")).isdigit()}
    saved = []
    known = [f["content"] for f in _facts(conn)]
    for c in ep["facts"]:
        e = edits.get(c["id"], {}) if facts is not None else {"keep": True}
        if not e.get("keep", False):
            conn.execute("UPDATE memory_candidates SET status = 'dismissed' WHERE id = ?", (c["id"],))
            continue
        text = re.sub(r"\s+", " ", str(e.get("text") or c["content"])).strip()
        cat = e.get("category") if e.get("category") in CATS else c["category"]
        if not text or _dupe(text, known):
            conn.execute("UPDATE memory_candidates SET status = 'dismissed' WHERE id = ?", (c["id"],))
            continue
        item = je.add_memory(conn, text, category=cat, key=f"episode:{eid}")
        known.append(text)
        conn.execute("UPDATE memory_candidates SET status = 'approved', content = ?, category = ?, mem_id = ? WHERE id = ?",
                     (text, cat, item["id"], c["id"]))
        saved.append(item["id"])
    s = ep["summary"] if summary is None else re.sub(r"\s+", " ", str(summary)).strip()[:600]
    st = "active" if (keep_summary and s) else "dismissed" if not saved else "facts_only"
    conn.execute("UPDATE memory_episodes SET summary = ?, status = ?, updated_at = ? WHERE id = ?", (s, st, db._now_iso(), eid))
    conn.commit()
    return {"episode_id": eid, "summary_kept": st == "active", "facts_saved": len(saved), "memory_ids": saved}


def dismiss(conn: sqlite3.Connection, eid: int) -> dict[str, Any]:
    ensure(conn)
    cur = conn.execute("UPDATE memory_episodes SET status = 'dismissed', updated_at = ? WHERE id = ? AND status = 'pending'", (db._now_iso(), eid))
    conn.execute("UPDATE memory_candidates SET status = 'dismissed' WHERE episode_id = ? AND status = 'pending'", (eid,))
    conn.commit()
    return {"episode_id": eid, "dismissed": cur.rowcount > 0}


# ---------------------------------------------------------------------------
# Browse / edit / delete
# ---------------------------------------------------------------------------
def list_all(conn: sqlite3.Connection) -> dict[str, Any]:
    ensure(conn)
    eps = [dict(r) for r in conn.execute("SELECT * FROM memory_episodes WHERE status = 'active' ORDER BY id DESC LIMIT 200").fetchall()]
    return {"facts": _facts(conn), "episodes": eps, "pending": list_pending(conn), "settings": settings(conn)}


def edit(conn: sqlite3.Connection, kind: str, mid: int, text: str, category: str = "") -> dict[str, Any]:
    ensure(conn)
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if not text:
        raise ValueError("text is required")
    now = db._now_iso()
    if kind == "episode":
        cur = conn.execute("UPDATE memory_episodes SET summary = ?, updated_at = ? WHERE id = ? AND status = 'active'", (text[:600], now, mid))
    elif kind == "fact":
        if category and category in CATS:
            cur = conn.execute("UPDATE jarvis_memory SET content = ?, category = ?, updated_at = ? WHERE id = ? AND category != 'reminder'",
                               (text, category, now, mid))
        else:
            cur = conn.execute("UPDATE jarvis_memory SET content = ?, updated_at = ? WHERE id = ? AND category != 'reminder'", (text, now, mid))
    else:
        raise ValueError("kind must be fact or episode")
    conn.execute("DELETE FROM memory_vecs WHERE kind = ? AND ref_id = ?", (kind, mid))
    conn.commit()
    if not cur.rowcount:
        raise ValueError(f"No {kind} #{mid}")
    return {"kind": kind, "id": mid, "text": text}


def delete(conn: sqlite3.Connection, kind: str, mid: int) -> bool:
    ensure(conn)
    if kind == "episode":
        ok = conn.execute("DELETE FROM memory_episodes WHERE id = ?", (mid,)).rowcount > 0
    elif kind == "fact":
        ok = conn.execute("DELETE FROM jarvis_memory WHERE id = ? AND category != 'reminder'", (mid,)).rowcount > 0
    else:
        raise ValueError("kind must be fact or episode")
    conn.execute("DELETE FROM memory_vecs WHERE kind = ? AND ref_id = ?", (kind, mid))
    conn.commit()
    return ok


# ---------------------------------------------------------------------------
# Relevance recall
# ---------------------------------------------------------------------------
def _embedder(conn: sqlite3.Connection):
    try:
        return rag_engine.get_embedder(conn)
    except Exception:
        return None


def _vecs(conn: sqlite3.Connection, emb: Any, items: list[dict[str, Any]]) -> dict[tuple[str, int], np.ndarray]:
    out: dict[tuple[str, int], np.ndarray] = {}
    miss: list[dict[str, Any]] = []
    for it in items:
        h = hashlib.blake2b(it["text"].encode("utf-8"), digest_size=8).hexdigest()
        it["_h"] = h
        r = conn.execute("SELECT hash, vec FROM memory_vecs WHERE kind = ? AND ref_id = ? AND model = ?", (it["kind"], it["id"], emb.name)).fetchone()
        if r and r["hash"] == h:
            out[(it["kind"], it["id"])] = np.frombuffer(r["vec"], dtype=np.float32)
        else:
            miss.append(it)
    if miss:
        vs = emb.embed([m["text"] for m in miss[:64]], timeout=15.0)
        for m, v in zip(miss, vs):
            v = np.asarray(v, dtype=np.float32)
            conn.execute("INSERT OR REPLACE INTO memory_vecs (kind, ref_id, model, hash, vec) VALUES (?, ?, ?, ?, ?)",
                         (m["kind"], m["id"], emb.name, m["_h"], v.tobytes()))
            out[(m["kind"], m["id"])] = v
        conn.commit()
    return out


def _items(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    ensure(conn)
    its = [{"kind": "fact", "id": f["id"], "text": f["content"], "category": f["category"], "at": f["created_at"]} for f in _facts(conn)]
    for r in conn.execute("SELECT id, summary, created_at FROM memory_episodes WHERE status = 'active' AND summary != '' ORDER BY id DESC LIMIT 300"):
        its.append({"kind": "episode", "id": r["id"], "text": r["summary"], "category": "episode", "at": r["created_at"]})
    return its


def recall(conn: sqlite3.Connection, query: str, *, k_facts: int = 5, k_episodes: int = 2, budget: int = 1400,
           semantic: bool = True) -> list[dict[str, Any]]:
    """Top few facts/episodes by similarity to `query` (embeddings when on, keyword overlap otherwise)."""
    items = _items(conn)
    if not items:
        return []
    q = (query or "").strip()
    if not q or je._SMALLTALK_RE.match(q) or not _toks(q):
        prefs = [i for i in items if i["category"] == "preference"][:3]
        rest = [i for i in items if i["kind"] == "fact" and i not in prefs][: max(0, 4 - len(prefs))]
        return _budget([dict(i, score=0.0) for i in prefs + rest], budget)
    qt = _toks(q)
    sims: dict[tuple[str, int], float] = {}
    if semantic:
        emb = _embedder(conn)
        if emb is not None:
            try:
                qv = rag_engine._qvec(emb, q)
                if qv is not None:
                    vs = _vecs(conn, emb, items)
                    sims = {k: float(v @ qv) for k, v in vs.items() if v.shape == qv.shape}
            except Exception:
                sims = {}
    scored = []
    for it in items:
        kw = _kw(qt, _toks(it["text"]))
        sem = sims.get((it["kind"], it["id"]))
        if sem is not None:
            s = 0.7 * sem + 0.3 * kw
            ok = sem >= 0.5 or kw >= 0.2
        else:
            s = kw
            ok = kw >= 0.12
        if it["category"] == "preference":
            s += 0.03
        if ok:
            scored.append(dict(it, score=round(s, 4)))
    scored.sort(key=lambda x: (-x["score"], -x["id"]))
    f = [x for x in scored if x["kind"] == "fact"][:k_facts]
    e = [x for x in scored if x["kind"] == "episode"][:k_episodes]
    return _budget(sorted(f + e, key=lambda x: -x["score"]), budget)


def _budget(items: list[dict[str, Any]], budget: int) -> list[dict[str, Any]]:
    out, used = [], 0
    for it in items:
        n = len(it["text"])
        if used + n > budget and out:
            break
        out.append(it)
        used += n
    return out


def line(it: dict[str, Any]) -> str:
    if it["kind"] == "episode":
        return f"(Earlier conversation, {str(it.get('at') or '')[:10]}) {it['text']}"
    return it["text"]


def recall_lines(conn: sqlite3.Connection, query: str) -> list[str]:
    """What the brain is told about the user: the Me note first (always), then the memories that fit the question."""
    out: list[str] = []
    try:
        import atelier_me

        out = atelier_me.brain_lines()
    except Exception:
        out = []
    return out + [line(i) for i in recall(conn, query)]


# ---------------------------------------------------------------------------
# Quiet-session job (called from the scheduler)
# ---------------------------------------------------------------------------
_LAST = {"run": 0.0}
_TRIED: dict[int, tuple[int, float]] = {}


def should_run(now: float | None = None, every: float = 90.0) -> bool:
    now = now or time.time()
    if now - _LAST["run"] < every:
        return False
    _LAST["run"] = now
    return True


def quiet_sessions(conn: sqlite3.Connection, now: dt.datetime | None = None) -> list[int]:
    ensure(conn)
    cfg = settings(conn)
    if not cfg["enabled"]:
        return []
    now = now or dt.datetime.now(dt.timezone.utc)
    cutoff = (now - dt.timedelta(minutes=cfg["quiet_minutes"])).replace(microsecond=0).isoformat()
    horizon = (now - dt.timedelta(hours=48)).replace(microsecond=0).isoformat()
    rows = conn.execute(
        "SELECT session_id, MAX(id) AS last_id, MAX(created_at) AS last_at FROM jarvis_messages GROUP BY session_id "
        "HAVING last_at >= ? AND last_at <= ? ORDER BY last_id DESC LIMIT 20", (horizon, cutoff)).fetchall()
    out = [q for q in queued(conn) if not is_private(conn, q)]
    for r in rows:
        sid, last_id = int(r["session_id"]), int(r["last_id"])
        if sid in out:
            continue
        if is_private(conn, sid) or _done_upto(conn, sid) >= last_id:
            continue
        t = _TRIED.get(sid)
        if t and t[0] == last_id and time.time() - t[1] < 1800:
            continue
        if len(_meaningful(_pending_msgs(conn, sid))) >= 2:
            out.append(sid)
    return out


def quiet_job(publish: Any = None) -> list[int]:
    """Propose memories for sessions that went quiet; push each proposal as an orb bubble with approve/dismiss."""
    if publish is None:
        import atelier_scheduler

        publish = atelier_scheduler.publish
    done = []
    with db.get_connection() as conn:
        sids = quiet_sessions(conn)
        if not sids:
            return []
        if not _brain_online():
            enqueue(conn, sids)
            return []
        for sid in sids[:2]:
            dequeue(conn, sid)
            last = int(conn.execute("SELECT MAX(id) FROM jarvis_messages WHERE session_id = ?", (sid,)).fetchone()[0] or 0)
            _TRIED[sid] = (last, time.time())
            try:
                ep = propose(conn, sid, source="quiet")
            except Exception as exc:
                print(f"[memory] {exc}")
                continue
            if ep:
                publish("bubble", proposal_text(ep), speak=False, kind="memory_proposal", episode_id=ep["id"],
                        pending_actions=pending_actions(ep))
                done.append(ep["id"])
    return done


def propose_current(conn: sqlite3.Connection, sid: int | None = None, source: str = "wrap") -> dict[str, Any] | None:
    sid = sid or current_session(conn)
    if not sid or not _brain_online():
        return None
    return propose(conn, sid, source=source, min_user=1)


# ---------------------------------------------------------------------------
# Confirm handlers + agent tools
# ---------------------------------------------------------------------------
def _eid(p: dict[str, Any]) -> int:
    try:
        return int(p.get("episode_id"))
    except (TypeError, ValueError):
        raise ValueError("episode_id is required")


@tools.confirm_handler("memory_approve")
def _h_approve(conn, p):
    ensure(conn)
    facts = p.get("facts") if isinstance(p.get("facts"), list) else None
    return approve(conn, _eid(p), summary=p.get("summary"), facts=facts, keep_summary=p.get("keep_summary", True) is not False)


@tools.confirm_handler("memory_dismiss")
def _h_dismiss(conn, p):
    return dismiss(conn, _eid(p))


@tools.confirm_handler("memory_forget")
def _h_forget(conn, p):
    return {"deleted": delete(conn, str(p.get("kind") or "fact"), int(p.get("id") or 0))}


@tools.confirm_handler("memory_edit")
def _h_edit(conn, p):
    return edit(conn, str(p.get("kind") or "fact"), int(p.get("id") or 0), str(p.get("text") or ""), str(p.get("category") or ""))


@tools.tool("memory_search", "Find what Atelier has remembered (facts and past-conversation summaries) relevant to a topic, with ids.",
            {"query": tools._s("Topic or question")}, ("query",))
def t_memory_search(conn, query: str) -> dict:
    hits = recall(conn, query, k_facts=8, k_episodes=4, budget=3000)
    rows = [{"kind": h["kind"], "id": h["id"], "text": h["text"], "date": str(h.get("at") or "")[:10]} for h in hits]
    return {"result": rows or "nothing remembered about that", "summary": f"{len(rows)} memories"}


@tools.tool("forget_memory", "Stage deleting a remembered fact or conversation summary (the user confirms on screen).",
            {"kind": tools._s("fact | episode", enum=["fact", "episode"]), "id": tools._i("Id from memory_search")}, ("kind", "id"))
def t_forget(conn, kind: str, id: int) -> dict:
    hit = next((i for i in _items(conn) if i["kind"] == kind and i["id"] == id), None)
    if not hit:
        return {"result": f"error: no {kind} #{id}", "summary": "not found"}
    pa = {"action": "memory_forget", "label": f"Forget: {je._clip(hit['text'], 120)}", "params": {"kind": kind, "id": id}}
    return {"result": "staged for confirmation", "summary": "awaiting confirmation", "pending_actions": [pa]}


@tools.tool("edit_memory", "Stage rewording a remembered fact or conversation summary (the user confirms on screen).",
            {"kind": tools._s("fact | episode", enum=["fact", "episode"]), "id": tools._i("Id from memory_search"),
             "text": tools._s("The corrected wording")}, ("kind", "id", "text"))
def t_edit(conn, kind: str, id: int, text: str) -> dict:
    hit = next((i for i in _items(conn) if i["kind"] == kind and i["id"] == id), None)
    if not hit:
        return {"result": f"error: no {kind} #{id}", "summary": "not found"}
    pa = {"action": "memory_edit", "label": f"Change “{je._clip(hit['text'], 70)}” to “{je._clip(text, 90)}”",
          "params": {"kind": kind, "id": id, "text": text}}
    return {"result": "staged for confirmation", "summary": "awaiting confirmation", "pending_actions": [pa]}


# ---------------------------------------------------------------------------
# Memory that works offline (#28): a queue for chats to summarise later, and "remember ..." parsed without the LLM
# ---------------------------------------------------------------------------
def enqueue(conn: sqlite3.Connection, sids: list[int]) -> int:
    ensure(conn)
    n = 0
    for sid in sids:
        n += conn.execute("INSERT OR IGNORE INTO memory_queue (session_id, queued_at) VALUES (?, ?)", (int(sid), db._now_iso())).rowcount
    conn.commit()
    return n


def dequeue(conn: sqlite3.Connection, sid: int) -> None:
    ensure(conn)
    conn.execute("DELETE FROM memory_queue WHERE session_id = ?", (int(sid),))
    conn.commit()


def queued(conn: sqlite3.Connection) -> list[int]:
    ensure(conn)
    return [int(r[0]) for r in conn.execute("SELECT session_id FROM memory_queue ORDER BY queued_at LIMIT 50").fetchall()]


def queue_count(conn: sqlite3.Connection) -> int:
    ensure(conn)
    return int(conn.execute("SELECT COUNT(*) FROM memory_queue").fetchone()[0])


_MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}
_WDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MON_RE = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_DATE_RES = (
    ("iso", re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")),
    ("md", re.compile(rf"\b{_MON_RE}\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?\b", re.I)),
    ("dm", re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MON_RE}\.?(?:,?\s+(\d{{4}}))?\b", re.I)),
    ("num", re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b")),
    ("rel", re.compile(r"\b(today|tonight|tomorrow|day after tomorrow)\b", re.I)),
    ("in", re.compile(r"\bin\s+(\d{1,3}|a|an|one|two|three|four|five|six|seven|ten)\s+(day|week)s?\b", re.I)),
    ("wd", re.compile(r"\b(?:(next|this|on)\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", re.I)),
)
_TIME_RE = re.compile(r"\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b|\bat\s+(\d{1,2}):(\d{2})\b", re.I)
_WORDNUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "ten": 10}


def _mk(y: int, m: int, d: int) -> dt.date | None:
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def find_date(text: str, today: dt.date | None = None) -> tuple[dt.date | None, str]:
    """First date in `text` (no year -> the next one coming) and the words that said it."""
    today = today or dt.date.today()
    for kind, rx in _DATE_RES:
        m = rx.search(text or "")
        if not m:
            continue
        d: dt.date | None = None
        g = m.groups()
        if kind == "iso":
            d = _mk(int(g[0]), int(g[1]), int(g[2]))
        elif kind in ("md", "dm"):
            mon, day, yr = (g[0], g[1], g[2]) if kind == "md" else (g[1], g[0], g[2])
            mi = _MONTHS.get(mon.lower()[:3])
            if mi:
                y = int(yr) if yr else today.year
                d = _mk(y, mi, int(day))
                if d and not yr and d < today:
                    d = _mk(y + 1, mi, int(day))
        elif kind == "num":
            y = int(g[2]) if g[2] else today.year
            if y < 100:
                y += 2000
            d = _mk(y, int(g[0]), int(g[1]))
            if d and not g[2] and d < today:
                d = _mk(y + 1, int(g[0]), int(g[1]))
        elif kind == "rel":
            w = g[0].lower()
            d = today + dt.timedelta(days=2 if w.startswith("day after") else 1 if w == "tomorrow" else 0)
        elif kind == "in":
            n = int(g[0]) if g[0].isdigit() else _WORDNUM.get(g[0].lower(), 1)
            d = today + dt.timedelta(days=n * (7 if g[1].lower() == "week" else 1))
        elif kind == "wd":
            want = _WDAYS.index(g[1].lower())
            ahead = (want - today.weekday()) % 7
            if ahead == 0 and (g[0] or "").lower() != "this":
                ahead = 7
            d = today + dt.timedelta(days=ahead)
        if d:
            return d, m.group(0)
    return None, ""


def find_time(text: str) -> str:
    m = _TIME_RE.search(text or "")
    if not m:
        return ""
    if m.group(3):
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        h = h % 12 + (12 if m.group(3).lower() == "pm" else 0)
    else:
        h, mi = int(m.group(4)), int(m.group(5))
    return f"{h:02d}:{mi:02d}" if 0 <= h < 24 and 0 <= mi < 60 else ""


def _third_person(t: str) -> str:
    t = t.strip().rstrip(".!")
    m = re.match(r"^i\s+([a-z]+)\b", t, flags=re.I)
    if m and m.group(1).lower() not in ("am", "was", "will", "would", "can", "could", "should", "might", "must", "did", "do", "had"):
        v = m.group(1)
        v = "has" if v.lower() == "have" else v if v.lower().endswith("s") else v[:-1] + "ies" if re.search(r"[^aeiou]y$", v) else \
            v + "es" if re.search(r"(sh|ch|x|z|o)$", v) else v + "s"
        t = "The user " + v + t[m.end():]
    elif re.match(r"^i\s+do\b", t, flags=re.I):
        t = re.sub(r"^i\s+do\b", "The user does", t, flags=re.I)
    subs = ((r"^i'?m\b", "The user is"), (r"^i am\b", "The user is"), (r"^i'?ve\b", "The user has"), (r"^i\b", "The user"),
            (r"^my\b", "The user's"), (r"^me\b", "The user"))
    for a, b in subs:
        nt = re.sub(a, b, t, count=1, flags=re.I)
        if nt != t:
            t = nt
            break
    t = re.sub(r"\bmy\b", "their", t, flags=re.I)
    t = re.sub(r"\b(?:i'm|i am)\b", "they are", t, flags=re.I)
    t = re.sub(r"\bi\b", "they", t)
    return t[:1].upper() + t[1:]


_PREF_RE = re.compile(r"\b(prefer|like|love|hate|dislike|favou?rite|rather|enjoy|can'?t stand)\b", re.I)
_PROJ_RE = re.compile(r"\b(project|building|working on|build|research|thesis|club|cosplay|prop)\b", re.I)


def parse_remember(text: str, today: dt.date | None = None) -> dict[str, Any]:
    """'my Calc III midterm is March 12' -> a dated fact, with no model needed."""
    raw = re.sub(r"\s+", " ", (text or "")).strip()
    raw = re.sub(r"^(?:that|this)[:,]?\s+", "", raw, flags=re.I)
    d, said = find_date(raw, today)
    tm = find_time(raw)
    content = _third_person(raw)
    due = ""
    if d:
        due = d.isoformat() + (f"T{tm}" if tm else "")
        nice = f"{d:%a} {d:%b} {d.day}, {d.year}" + (f" at {tm}" if tm else "")
        if said and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", said):
            content = f"{content} ({nice})"
    cat = "preference" if _PREF_RE.search(raw) else "project" if _PROJ_RE.search(raw) and not d else "fact"
    return {"content": content, "category": cat, "due_at": due, "date": d.isoformat() if d else ""}


def remember(conn: sqlite3.Connection, text: str, today: dt.date | None = None) -> dict[str, Any]:
    """Save a 'remember ...' line as a fact right away (no brain needed). Secrets are refused."""
    p = parse_remember(text, today)
    if len(p["content"]) < 3:
        raise ValueError("What should I keep?")
    if not _safe_fact(p["content"]):
        raise ValueError("That looks like a password or number I shouldn't keep, so I left it out.")
    existing = [f["content"] for f in _facts(conn)]
    if _dupe(p["content"], existing):
        hit = next((f for f in _facts(conn) if _dupe(p["content"], [f["content"]])), None)
        if hit:
            return dict(hit, duplicate=True)
    item = je.add_memory(conn, p["content"], category=p["category"], due_at=p["due_at"])
    return dict(item, duplicate=False)


def upcoming(conn: sqlite3.Connection, days: int = 14, today: dt.date | None = None) -> list[dict[str, Any]]:
    """Dated facts coming up (exams, deadlines) for briefs and the report card."""
    today = today or dt.date.today()
    end = today + dt.timedelta(days=days)
    out = []
    for f in _facts(conn):
        due = str(f.get("due_at") or "")[:10]
        try:
            d = dt.date.fromisoformat(due)
        except ValueError:
            continue
        if today <= d <= end:
            out.append({"id": f["id"], "text": f["content"], "date": d.isoformat(), "days": (d - today).days})
    return sorted(out, key=lambda x: x["date"])


# ---------------------------------------------------------------------------
# HTTP API (dispatched from server.py): returns (status, payload) or None when the path isn't ours
# ---------------------------------------------------------------------------
def api(conn: sqlite3.Connection, method: str, path: str, qs: dict[str, list[str]], body: dict[str, Any]) -> tuple[int, Any] | None:
    ensure(conn)
    body = body if isinstance(body, dict) else {}
    if path == "/api/memory" and method == "GET":
        q = (qs.get("q") or [""])[0]
        out = list_all(conn)
        if q:
            out["recall"] = recall(conn, q)
        return 200, out
    if path == "/api/memory/remember" and method == "POST":
        try:
            return 200, remember(conn, str(body.get("text") or ""))
        except ValueError as exc:
            return 400, {"error": str(exc)}
    if path == "/api/memory/queue" and method == "GET":
        return 200, {"waiting": queue_count(conn), "upcoming": upcoming(conn)}
    if path == "/api/memory/proposals" and method == "GET":
        return 200, {"pending": list_pending(conn)}
    if path == "/api/memory/settings":
        if method == "POST":
            try:
                return 200, save_settings(conn, body)
            except ValueError as exc:
                return 400, {"error": str(exc)}
        return 200, settings(conn)
    if path == "/api/memory/private":
        sid = body.get("session_id") if method == "POST" else (qs.get("session_id") or [""])[0]
        if not str(sid or "").isdigit():
            return 400, {"error": "session_id is required"}
        if method == "POST":
            set_private(conn, int(sid), bool(body.get("private", True)))
        return 200, {"session_id": int(sid), "private": is_private(conn, int(sid))}
    if path == "/api/memory/propose" and method == "POST":
        sid = body.get("session_id")
        sid = int(sid) if str(sid or "").isdigit() else current_session(conn)
        if not sid:
            return 400, {"error": "No conversation yet"}
        if is_private(conn, sid):
            return 200, {"ok": False, "reason": "This conversation is off the record."}
        if not _brain_online():
            return 200, {"ok": False, "reason": "The brain is offline; choose one under Brain in settings."}
        try:
            ep = propose(conn, sid, source="manual", min_user=1)
        except Exception as exc:
            return 502, {"ok": False, "error": str(exc)[:200]}
        if not ep:
            return 200, {"ok": False, "reason": "Nothing new worth keeping from this conversation."}
        return 200, {"ok": True, "episode": ep, "pending_actions": pending_actions(ep)}
    m = re.match(r"^/api/memory/proposals/(\d+)/(approve|dismiss)$", path)
    if m and method == "POST":
        try:
            if m.group(2) == "dismiss":
                return 200, dismiss(conn, int(m.group(1)))
            facts = body.get("facts") if isinstance(body.get("facts"), list) else None
            return 200, approve(conn, int(m.group(1)), summary=body.get("summary"), facts=facts, keep_summary=body.get("keep_summary", True) is not False)
        except ValueError as exc:
            return 400, {"error": str(exc)}
    m = re.match(r"^/api/memory/(fact|episode)/(\d+)$", path)
    if m:
        kind, mid = m.group(1), int(m.group(2))
        if method == "DELETE":
            ok = delete(conn, kind, mid)
            return (200 if ok else 404), {"deleted": ok}
        if method in ("PATCH", "PUT", "POST"):
            try:
                return 200, edit(conn, kind, mid, str(body.get("text") or ""), str(body.get("category") or ""))
            except ValueError as exc:
                return 400, {"error": str(exc)}
    if path.startswith("/api/memory"):
        return 404, {"error": "Not found"}
    return None
