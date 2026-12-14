"""Local J.A.R.V.I.S. core: memory, personal Markdown vault RAG, safe tools, Whisper STT, and streaming chat."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sqlite3
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Iterator

import numpy as np

import db
import rag_engine

ALLOWED_VAULT_EXTS = {".md", ".markdown", ".txt", ".rst", ".py", ".ts", ".js", ".json"}
SKIP_DIR_NAMES = {".git", "node_modules", "__pycache__", ".venv", "venv", "papers", "site"}
ALLOWED_CONFIRMED_ACTIONS = {"ingest_arxiv", "index_vault_folder", "rebuild_static_public"}
VAULT_DIR = db.ROOT_DIR / "vault"

_WHISPER_MODEL: Any = None


def check_ollama(base_url: str = "http://127.0.0.1:11434") -> dict[str, Any]:
    url = base_url.rstrip("/") + "/api/tags"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            models = [m.get("name", "") for m in data.get("models") or [] if m.get("name")]
            return {"online": True, "models": models}
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        return {"online": False, "models": []}


def get_jarvis_status(conn: sqlite3.Connection, ollama_url: str = "http://127.0.0.1:11434") -> dict[str, Any]:
    ollama = check_ollama(ollama_url)
    whisper_installed = importlib.util.find_spec("faster_whisper") is not None
    vault_docs = conn.execute("SELECT COUNT(*) FROM vault_docs").fetchone()[0]
    vault_chunks = conn.execute("SELECT COUNT(*) FROM vault_chunks").fetchone()[0]
    paper_chunks = conn.execute("SELECT COUNT(*) FROM paper_chunks").fetchone()[0]
    active_facts = conn.execute(
        "SELECT COUNT(*) FROM jarvis_memory WHERE status = 'active' AND category != 'reminder'"
    ).fetchone()[0]
    active_reminders = conn.execute(
        "SELECT COUNT(*) FROM jarvis_memory WHERE status = 'active' AND category = 'reminder'"
    ).fetchone()[0]
    return {
        "ollama_online": ollama["online"],
        "ollama_models": ollama["models"],
        "whisper_installed": whisper_installed,
        "vault_docs": vault_docs,
        "vault_chunks": vault_chunks,
        "paper_chunks": paper_chunks,
        "active_facts": active_facts,
        "active_reminders": active_reminders,
    }


# ---------------------------------------------------------------------------
# Personal Markdown / Notes Vault Indexing & Hybrid Search
# ---------------------------------------------------------------------------
def _split_markdown_sections(text: str, fallback_title: str) -> list[tuple[str, str]]:
    lines = text.splitlines()
    sections: list[tuple[str, list[str]]] = []
    cur_heading = fallback_title
    cur_lines: list[str] = []
    for line in lines:
        m = re.match(r"^(#{1,4})\s+(.+)$", line.strip())
        if m:
            if "\n".join(cur_lines).strip():
                sections.append((cur_heading, cur_lines))
            cur_heading = m.group(2).strip()
            cur_lines = []
        else:
            cur_lines.append(line)
    if "\n".join(cur_lines).strip():
        sections.append((cur_heading, cur_lines))
    return [(h, "\n".join(ls).strip()) for h, ls in sections] or [(fallback_title, text.strip())]


def index_markdown_content(
    conn: sqlite3.Connection,
    *,
    source_path: str,
    rel_path: str,
    title: str,
    text: str,
    folder_label: str = "vault",
) -> dict[str, Any]:
    """Index raw Markdown or text content into vault_docs and vault_chunks."""
    digest = hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()
    now = db._now_iso()
    existing = conn.execute(
        "SELECT id, sha256 FROM vault_docs WHERE source_path = ?", (source_path,)
    ).fetchone()
    if existing and existing["sha256"] == digest:
        return {"doc_id": existing["id"], "status": "unchanged", "chunks": 0}

    if existing:
        doc_id = existing["id"]
        conn.execute(
            "UPDATE vault_docs SET rel_path=?, title=?, folder_label=?, sha256=?, char_count=?, updated_at=? WHERE id=?",
            (rel_path, title, folder_label, digest, len(text), now, doc_id),
        )
        conn.execute("DELETE FROM vault_chunks WHERE doc_id = ?", (doc_id,))
    else:
        cur = conn.execute(
            """
            INSERT INTO vault_docs (source_path, rel_path, title, folder_label, sha256, char_count, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (source_path, rel_path, title, folder_label, digest, len(text), now),
        )
        doc_id = int(cur.lastrowid)

    chunk_idx = 0
    for heading, sec_text in _split_markdown_sections(text, title):
        for piece in rag_engine._chunk_text(sec_text, chunk_size=850, overlap=140):
            vec = rag_engine.embed_text(f"{heading}. {piece}")
            conn.execute(
                "INSERT INTO vault_chunks (doc_id, chunk_index, heading, text, vec) VALUES (?, ?, ?, ?, ?)",
                (doc_id, chunk_idx, heading, piece, vec.tobytes()),
            )
            chunk_idx += 1

    if chunk_idx == 0 and text.strip():
        snippet = text.strip()[:850]
        vec = rag_engine.embed_text(f"{title}. {snippet}")
        conn.execute(
            "INSERT INTO vault_chunks (doc_id, chunk_index, heading, text, vec) VALUES (?, ?, ?, ?, ?)",
            (doc_id, 0, title, snippet, vec.tobytes()),
        )
        chunk_idx = 1

    conn.commit()
    return {"doc_id": doc_id, "status": "indexed", "chunks": chunk_idx}


def index_vault_folder(
    conn: sqlite3.Connection, folder_path: str | Path, folder_label: str | None = None
) -> dict[str, Any]:
    root = Path(folder_path).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Vault directory not found: {root}")

    label = folder_label or root.name or "vault"
    indexed_files = 0
    skipped_files = 0
    new_chunks = 0

    for path in root.rglob("*"):
        if any(part in SKIP_DIR_NAMES for part in path.parts):
            continue
        if not path.is_file() or path.suffix.lower() not in ALLOWED_VAULT_EXTS:
            continue
        try:
            if path.stat().st_size > 1_500_000:
                skipped_files += 1
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            skipped_files += 1
            continue
        if not text.strip():
            skipped_files += 1
            continue

        rel = str(path.relative_to(root)).replace("\\", "/")
        first_h = re.search(r"^#\s+(.+)$", text, flags=re.MULTILINE)
        title = first_h.group(1).strip() if first_h else path.stem
        res = index_markdown_content(
            conn,
            source_path=str(path),
            rel_path=rel,
            title=title,
            text=text,
            folder_label=label,
        )
        if res["status"] == "indexed":
            indexed_files += 1
            new_chunks += res["chunks"]
        else:
            skipped_files += 1

    conn.execute(
        """
        INSERT INTO vault_folders (folder_path, folder_label, last_synced_at)
        VALUES (?, ?, ?)
        ON CONFLICT(folder_path) DO UPDATE SET
            folder_label = excluded.folder_label,
            last_synced_at = excluded.last_synced_at
        """,
        (str(root), label, db._now_iso()),
    )
    conn.commit()
    total_docs = conn.execute("SELECT COUNT(*) FROM vault_docs").fetchone()[0]
    total_chunks = conn.execute("SELECT COUNT(*) FROM vault_chunks").fetchone()[0]
    return {
        "folder": str(root),
        "indexed_files": indexed_files,
        "skipped_files": skipped_files,
        "new_chunks": new_chunks,
        "total_docs": total_docs,
        "total_chunks": total_chunks,
    }


def sync_watched_vaults(conn: sqlite3.Connection) -> dict[str, int]:
    """Incremental SHA-256 sync for all registered Markdown vault folders."""
    rows = conn.execute("SELECT folder_path, folder_label FROM vault_folders").fetchall()
    total_updated = 0
    total_chunks = 0
    for r in rows:
        p = Path(r["folder_path"])
        if not p.is_dir():
            continue
        res = index_vault_folder(conn, p, folder_label=r["folder_label"])
        total_updated += res["indexed_files"]
        total_chunks += res["new_chunks"]
    return {"folders": len(rows), "indexed_files": total_updated, "new_chunks": total_chunks}


def _extract_vault_metadata(text: str) -> tuple[int, list[str]]:
    """Compute word count and deduplicated lowercase tags from YAML frontmatter and inline #tags."""
    word_count = len(re.findall(r"\S+", text))
    tags: set[str] = set()

    body = text
    fm_match = re.match(r"^---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n|$)", text, flags=re.DOTALL)
    if fm_match:
        fm = fm_match.group(1)
        body = text[fm_match.end() :]
        inline_fm = re.search(r"^tags\s*:\s*\[([^\]]*)\]", fm, flags=re.MULTILINE | re.IGNORECASE)
        if inline_fm:
            for item in inline_fm.group(1).split(","):
                t = item.strip().strip("\"'#").lower()
                if t:
                    tags.add(t)
        else:
            scalar_fm = re.search(r"^tags\s*:\s*([^\r\n]+)", fm, flags=re.MULTILINE | re.IGNORECASE)
            if scalar_fm and scalar_fm.group(1).strip():
                for item in scalar_fm.group(1).split(","):
                    t = item.strip().strip("\"'#").lower()
                    if t:
                        tags.add(t)
            else:
                list_fm = re.search(r"^tags\s*:\s*\r?\n((?:\s*-\s*[^\r\n]+\r?\n?)+)", fm, flags=re.MULTILINE | re.IGNORECASE)
                if list_fm:
                    for line in list_fm.group(1).splitlines():
                        t = line.strip().lstrip("-").strip().strip("\"'#").lower()
                        if t:
                            tags.add(t)

    scrubbed = re.sub(r"```.*?```", " ", body, flags=re.DOTALL)
    scrubbed = re.sub(r"`[^`\r\n]+`", " ", scrubbed)
    for m in re.finditer(r"(?:^|[\s(\[,])#([A-Za-z][A-Za-z0-9_/-]{0,40})\b", scrubbed):
        t = m.group(1).lower()
        if not re.fullmatch(r"[0-9a-f]{3}|[0-9a-f]{6}", t):
            tags.add(t)

    return word_count, sorted(tags)


def list_vault_docs(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT d.id, d.source_path, d.rel_path, d.title, d.folder_label, d.char_count, d.updated_at,
               (SELECT COUNT(*) FROM vault_chunks c WHERE c.doc_id = d.id) AS chunk_count
        FROM vault_docs d
        ORDER BY d.updated_at DESC, d.id DESC
        """
    ).fetchall()
    docs: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        text = _extract_note_content_from_doc(conn, r)
        word_count, tags = _extract_vault_metadata(text)
        d["word_count"] = word_count
        d["tags"] = tags
        docs.append(d)
    return docs


def delete_vault_doc(conn: sqlite3.Connection, doc_id: int) -> bool:
    cur = conn.execute("DELETE FROM vault_docs WHERE id = ?", (doc_id,))
    conn.commit()
    return cur.rowcount > 0


def hybrid_search_vault(conn: sqlite3.Connection, query: str, top_k: int = 5) -> list[dict[str, Any]]:
    q = query.strip()
    if not q:
        return []
    rows = conn.execute(
        """
        SELECT c.id, c.doc_id, c.heading, c.text, c.vec, d.title, d.rel_path, d.folder_label
        FROM vault_chunks c
        JOIN vault_docs d ON d.id = c.doc_id
        """
    ).fetchall()
    if not rows:
        return []

    q_vec = rag_engine.embed_text(q)
    mat = np.vstack([np.frombuffer(r["vec"], dtype=np.float32) for r in rows])
    sims = mat @ q_vec
    vec_order = np.argsort(-sims)
    vec_rank: dict[int, int] = {}
    row_by_id: dict[int, sqlite3.Row] = {}
    sim_by_id: dict[int, float] = {}
    for rank_i, idx in enumerate(vec_order[: max(top_k * 4, 30)], start=1):
        r = rows[int(idx)]
        cid = r["id"]
        vec_rank[cid] = rank_i
        row_by_id[cid] = r
        sim_by_id[cid] = float(sims[int(idx)])

    tokens = re.findall(r"[A-Za-z0-9_.-]+", q)
    fts_rank: dict[int, int] = {}
    if tokens:
        fts_expr = " OR ".join(f'"{t}"*' for t in tokens[:8])
        try:
            fts_rows = conn.execute(
                """
                SELECT c.id, c.doc_id, c.heading, c.text, c.vec, d.title, d.rel_path, d.folder_label
                FROM vault_chunks_fts f
                JOIN vault_chunks c ON c.id = f.rowid
                JOIN vault_docs d ON d.id = c.doc_id
                WHERE vault_chunks_fts MATCH ?
                ORDER BY bm25(vault_chunks_fts)
                LIMIT ?
                """,
                (fts_expr, top_k * 4),
            ).fetchall()
            for r_idx, r in enumerate(fts_rows, start=1):
                cid = r["id"]
                fts_rank[cid] = r_idx
                row_by_id[cid] = r
                if cid not in sim_by_id:
                    sim_by_id[cid] = float(np.frombuffer(r["vec"], dtype=np.float32) @ q_vec)
        except sqlite3.OperationalError:
            pass

    scored: list[tuple[float, int]] = []
    for cid in row_by_id:
        sc = 0.0
        if cid in vec_rank:
            sc += 1.0 / (40.0 + vec_rank[cid])
        if cid in fts_rank:
            sc += 1.35 / (40.0 + fts_rank[cid])
        sc += max(0.0, sim_by_id.get(cid, 0.0)) * 0.02
        scored.append((sc, cid))
    scored.sort(key=lambda x: x[0], reverse=True)

    return [
        {
            "chunk_id": cid,
            "doc_id": row_by_id[cid]["doc_id"],
            "title": row_by_id[cid]["title"],
            "rel_path": row_by_id[cid]["rel_path"],
            "folder_label": row_by_id[cid]["folder_label"],
            "heading": row_by_id[cid]["heading"],
            "score": round(sc, 4),
            "text": row_by_id[cid]["text"],
        }
        for sc, cid in scored[:top_k]
    ]


# ---------------------------------------------------------------------------
# Persistent Memory, Reminders & Multi-Turn Sessions
# ---------------------------------------------------------------------------
def list_memory(conn: sqlite3.Connection, status: str = "") -> list[dict[str, Any]]:
    sql = "SELECT * FROM jarvis_memory"
    params: tuple[Any, ...] = ()
    if status:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY CASE WHEN status = 'active' THEN 0 ELSE 1 END, id DESC"
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def add_memory(
    conn: sqlite3.Connection,
    content: str,
    *,
    category: str = "fact",
    key: str = "",
    due_at: str = "",
) -> dict[str, Any]:
    if category not in ("fact", "preference", "reminder", "project"):
        category = "fact"
    now = db._now_iso()
    cur = conn.execute(
        """
        INSERT INTO jarvis_memory (category, key, content, status, due_at, created_at, updated_at)
        VALUES (?, ?, ?, 'active', ?, ?, ?)
        """,
        (category, key.strip(), content.strip(), due_at.strip(), now, now),
    )
    conn.commit()
    return dict(conn.execute("SELECT * FROM jarvis_memory WHERE id = ?", (cur.lastrowid,)).fetchone())


def update_memory_status(conn: sqlite3.Connection, mem_id: int, status: str) -> dict[str, Any] | None:
    if status not in ("active", "done"):
        return None
    conn.execute(
        "UPDATE jarvis_memory SET status = ?, updated_at = ? WHERE id = ?",
        (status, db._now_iso(), mem_id),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM jarvis_memory WHERE id = ?", (mem_id,)).fetchone()
    return dict(row) if row else None


def delete_memory(conn: sqlite3.Connection, mem_id: int) -> bool:
    cur = conn.execute("DELETE FROM jarvis_memory WHERE id = ?", (mem_id,))
    conn.commit()
    return cur.rowcount > 0


def list_sessions(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT s.*, (SELECT COUNT(*) FROM jarvis_messages m WHERE m.session_id = s.id) AS message_count
        FROM jarvis_sessions s
        ORDER BY s.updated_at DESC, s.id DESC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def ensure_session(conn: sqlite3.Connection, session_id: int | None = None, title: str = "New Briefing") -> int:
    if session_id:
        row = conn.execute("SELECT id FROM jarvis_sessions WHERE id = ?", (session_id,)).fetchone()
        if row:
            return int(row["id"])
    now = db._now_iso()
    cur = conn.execute(
        "INSERT INTO jarvis_sessions (title, created_at, updated_at) VALUES (?, ?, ?)",
        (title[:80], now, now),
    )
    conn.commit()
    return int(cur.lastrowid)


def get_session_messages(conn: sqlite3.Connection, session_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, session_id, role, content, meta_json, created_at FROM jarvis_messages WHERE session_id = ? ORDER BY id ASC",
        (session_id,),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["meta"] = json.loads(d.pop("meta_json") or "{}")
        except json.JSONDecodeError:
            d["meta"] = {}
        out.append(d)
    return out


def append_message(
    conn: sqlite3.Connection, session_id: int, role: str, content: str, meta: dict[str, Any] | None = None
) -> dict[str, Any]:
    now = db._now_iso()
    cur = conn.execute(
        "INSERT INTO jarvis_messages (session_id, role, content, meta_json, created_at) VALUES (?, ?, ?, ?, ?)",
        (session_id, role, content, json.dumps(meta or {}, ensure_ascii=False), now),
    )
    conn.execute("UPDATE jarvis_sessions SET updated_at = ? WHERE id = ?", (now, session_id))
    conn.commit()
    row = conn.execute("SELECT * FROM jarvis_messages WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


# ---------------------------------------------------------------------------
# Safe Tools & Confirmation-Gated Actions
# ---------------------------------------------------------------------------
def _safe_list_workspace(subdir: str = "") -> list[str]:
    base = (db.ROOT_DIR / subdir).resolve() if subdir else db.ROOT_DIR.resolve()
    if not base.is_relative_to(db.ROOT_DIR.resolve()) or not base.is_dir():
        return []
    out: list[str] = []
    for p in sorted(base.iterdir()):
        if p.name.startswith(".") or p.name in SKIP_DIR_NAMES:
            continue
        rel = str(p.relative_to(db.ROOT_DIR)).replace("\\", "/")
        out.append(rel + ("/" if p.is_dir() else ""))
    return out[:60]


def _safe_read_workspace_file(rel_path: str) -> str:
    target = (db.ROOT_DIR / rel_path).resolve()
    if not target.is_relative_to(db.ROOT_DIR.resolve()) or not target.is_file():
        return ""
    try:
        return target.read_text(encoding="utf-8", errors="ignore")[:3000]
    except OSError:
        return ""


def _detect_tools_and_actions(conn: sqlite3.Connection, message: str) -> dict[str, Any]:
    low = message.strip().lower()
    tool_events: list[dict[str, Any]] = []
    pending_actions: list[dict[str, Any]] = []
    ui_actions: list[dict[str, Any]] = []
    direct_reply: str | None = None

    # 1. Explicit memory / reminder capture
    m_rem = re.match(r"^(?:remind\s+me\s+(?:to\s+)?|add\s+reminder[:\s]+)(.+)$", message.strip(), re.I)
    if m_rem:
        item = add_memory(conn, m_rem.group(1), category="reminder")
        tool_events.append({"tool": "add_reminder", "status": "ok", "summary": f"Saved reminder #{item['id']}"})
        direct_reply = f"Reminder logged (#{item['id']}): \"{item['content']}\". I will keep it active in your briefing panel."

    m_mem = re.match(r"^(?:remember(?:\s+that)?|save\s+memory)[:\s]+(.+)$", message.strip(), re.I)
    if not direct_reply and m_mem:
        item = add_memory(conn, m_mem.group(1), category="fact")
        tool_events.append({"tool": "save_memory", "status": "ok", "summary": f"Saved memory #{item['id']}"})
        direct_reply = f"Committed to persistent memory (#{item['id']}): \"{item['content']}\"."

    # 2. UI shortcuts
    if not direct_reply and any(k in low for k in ("daylight ivory", "light mode", "light theme")):
        ui_actions.append({"type": "set_theme", "value": "ivory"})
        tool_events.append({"tool": "ui_theme", "status": "ok", "summary": "Switched UI to Daylight Ivory"})
    elif not direct_reply and any(k in low for k in ("deep plum", "dark mode", "dark theme")):
        ui_actions.append({"type": "set_theme", "value": "dark"})
        tool_events.append({"tool": "ui_theme", "status": "ok", "summary": "Switched UI to Deep Plum"})

    m_open = re.search(r"\bopen\s+paper\s+#?(\d+)\b", low)
    if m_open:
        pid = int(m_open.group(1))
        ui_actions.append({"type": "open_paper", "paper_id": pid})
        tool_events.append({"tool": "open_paper", "status": "ok", "summary": f"Opened Paper #{pid} in Reading Room"})

    # 3. Confirmation-gated mutating actions
    m_arxiv = re.search(r"\b(?:add|ingest|fetch)\s+arxiv\s+([a-z-]+/\d{7}|\d{4}\.\d{4,5})\b", low)
    if m_arxiv:
        aid = m_arxiv.group(1)
        pending_actions.append(
            {
                "action": "ingest_arxiv",
                "label": f"Fetch, download PDF & index arXiv:{aid}",
                "params": {"arxiv_id": aid, "domain": "RAG", "subtopic": "General"},
            }
        )

    m_vault = re.search(r"(?:index|scan|ingest)\s+(?:folder|vault|markdowns?)\s+(?:at\s+)?([\"']?([A-Za-z]:\\[^\"']+|/[^\"']+)[\"']?)", message, re.I)
    if m_vault:
        folder = m_vault.group(2).strip()
        pending_actions.append(
            {
                "action": "index_vault_folder",
                "label": f"Scan & index Markdown/notes folder: {folder}",
                "params": {"folder": folder},
            }
        )

    if any(k in low for k in ("rebuild static", "rebuild public site", "export public site")):
        pending_actions.append(
            {
                "action": "rebuild_static_public",
                "label": "Rebuild site/ public export (private memory & notes stripped)",
                "params": {},
            }
        )

    # 4. Read-only workspace inspection when code/files mentioned
    if any(k in low for k in ("workspace files", "repo structure", "list files", "project files")):
        files = _safe_list_workspace()
        tool_events.append({"tool": "list_workspace_files", "status": "ok", "summary": f"{len(files)} entries", "data": files})

    for fname in ("server.py", "db.py", "rag_engine.py", "jarvis_engine.py", "portfolio.json"):
        if fname in low:
            snippet = _safe_read_workspace_file(fname)
            if snippet:
                tool_events.append({"tool": f"read:{fname}", "status": "ok", "summary": f"Loaded {len(snippet)} chars"})

    return {
        "tool_events": tool_events,
        "pending_actions": pending_actions,
        "ui_actions": ui_actions,
        "direct_reply": direct_reply,
    }


def execute_confirmed_action(conn: sqlite3.Connection, action: str, params: dict[str, Any]) -> dict[str, Any]:
    if action not in ALLOWED_CONFIRMED_ACTIONS:
        raise ValueError(f"Action not permitted: {action}")

    if action == "index_vault_folder":
        folder = (params.get("folder") or "").strip()
        if not folder:
            raise ValueError("folder is required")
        return index_vault_folder(conn, folder)

    if action == "rebuild_static_public":
        script = db.ROOT_DIR / "scripts" / "build_static_site.py"
        import sys

        proc = subprocess.run(
            [sys.executable, str(script), "--public"],
            cwd=str(db.ROOT_DIR),
            capture_output=True,
            text=True,
            timeout=45,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr or proc.stdout or "Static build failed")
        return {"status": "rebuilt", "output": proc.stdout.strip()}

    if action == "ingest_arxiv":
        # Delegate through server-compatible helper via arxiv API
        import xml.etree.ElementTree as ET

        aid = (params.get("arxiv_id") or "").strip()
        api_url = f"https://export.arxiv.org/api/query?id_list={aid}"
        req = urllib.request.Request(api_url, headers={"User-Agent": "AtelierJarvis/1.0"})
        with urllib.request.urlopen(req, timeout=25) as resp:
            root = ET.fromstring(resp.read())
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        entry = root.find("atom:entry", ns)
        if entry is None:
            raise ValueError(f"arXiv entry not found: {aid}")
        title = " ".join((entry.findtext("atom:title", "", ns) or "").split())
        summary = " ".join((entry.findtext("atom:summary", "", ns) or "").split())
        published = (entry.findtext("atom:published", "", ns) or "")[:10]
        authors = [a.findtext("atom:name", "", ns) for a in entry.findall("atom:author", ns) if a.findtext("atom:name", "", ns)]
        pdf_url = f"https://arxiv.org/pdf/{aid}.pdf"
        db.PAPERS_DIR.mkdir(parents=True, exist_ok=True)
        out_pdf = db.PAPERS_DIR / (aid.replace("/", "_") + ".pdf")
        local_pdf_path = ""
        pdf_downloaded = False
        pdf_size = None
        with urllib.request.urlopen(urllib.request.Request(pdf_url, headers={"User-Agent": "AtelierJarvis/1.0"}), timeout=45) as pr:
            pdf_bytes = pr.read()
        if pdf_bytes[:5] == b"%PDF-":
            out_pdf.write_bytes(pdf_bytes)
            local_pdf_path = f"papers/{out_pdf.name}"
            pdf_downloaded = True
            pdf_size = len(pdf_bytes)
        pid = db.upsert_paper(
            conn,
            {
                "arxiv_id": aid,
                "title": title,
                "authors": authors,
                "published_date": published,
                "domain": params.get("domain") or "RAG",
                "subtopic": params.get("subtopic") or "General",
                "abstract": summary,
                "key_takeaway": summary[:220],
                "abs_url": f"https://arxiv.org/abs/{aid}",
                "pdf_url": pdf_url,
                "local_pdf_path": local_pdf_path,
                "pdf_downloaded": pdf_downloaded,
                "pdf_size_bytes": pdf_size,
            },
        )
        conn.commit()
        chunks = rag_engine.index_paper(conn, pid) if pdf_downloaded else 0
        conn.commit()
        return {"paper_id": pid, "title": title, "indexed_chunks": chunks}

    raise ValueError(f"Unhandled action: {action}")


# ---------------------------------------------------------------------------
# Streaming Multi-Turn Chat Generator (SSE)
# ---------------------------------------------------------------------------
def stream_chat_events(
    conn: sqlite3.Connection,
    *,
    session_id: int | None,
    message: str,
    ollama_model: str = "llama3.2",
    ollama_url: str = "http://127.0.0.1:11434",
) -> Iterator[tuple[str, dict[str, Any]]]:
    sid = ensure_session(conn, session_id, title=message[:60] or "Briefing")
    append_message(conn, sid, "user", message)

    actions = _detect_tools_and_actions(conn, message)
    paper_hits = rag_engine.hybrid_search(conn, message, top_k=5)
    vault_hits = hybrid_search_vault(conn, message, top_k=5)
    memories = list_memory(conn, status="active")
    history = get_session_messages(conn, sid)[-10:]

    yield (
        "meta",
        {
            "session_id": sid,
            "paper_sources": paper_hits,
            "vault_sources": vault_hits,
            "tool_events": actions["tool_events"],
            "pending_actions": actions["pending_actions"],
            "ui_actions": actions["ui_actions"],
        },
    )

    if actions["direct_reply"]:
        full_reply = actions["direct_reply"]
        for tok in re.findall(r"\S+\s*", full_reply):
            yield ("token", {"delta": tok})
        saved = append_message(
            conn,
            sid,
            "assistant",
            full_reply,
            {"mode": "tool", "tool_events": actions["tool_events"]},
        )
        yield ("done", {"session_id": sid, "message_id": saved["id"], "mode": "tool"})
        return

    memory_block = "\n".join(f"- [{m['category']}] {m['content']}" for m in memories[:15]) or "(none recorded yet)"
    vault_block = "\n\n".join(
        f"[Vault: {v['rel_path']} · {v['heading']}]\n{v['text']}" for v in vault_hits
    ) or "(no personal vault markdowns indexed yet)"
    paper_block = "\n\n".join(
        f"[Paper #{p['paper_id']} | {p['title']} | p. {p['page_number']}]\n{p['text']}" for p in paper_hits
    )

    system_prompt = (
        "You are A.T.E.L.I.E.R. (Autonomous Tool-augmented Engine for Literature, Inference & Experimental Research) "
        "inside Atelier of Inquiry — a calm, concise, deeply technical local research & personal systems assistant.\n"
        "Use retrieved Personal Vault passages first when answering about the user's own notes/projects, and cite Papers as [Paper #ID, p. N] or Vault notes as [Vault: path].\n\n"
        f"Active Memory & Reminders:\n{memory_block}\n\n"
        f"Personal Markdown Vault Matches:\n{vault_block}\n\n"
        f"Research Library Matches:\n{paper_block}"
    )

    ollama_messages = [{"role": "system", "content": system_prompt}]
    for h in history[:-1]:
        if h["role"] in ("user", "assistant"):
            ollama_messages.append({"role": h["role"], "content": h["content"]})
    ollama_messages.append({"role": "user", "content": message})

    url = ollama_url.rstrip("/") + "/api/chat"
    payload = json.dumps(
        {"model": ollama_model, "messages": ollama_messages, "stream": True, "options": {"temperature": 0.25}}
    ).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")

    full_chunks: list[str] = []
    used_mode = "ollama"
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="ignore").strip()
                if not line:
                    continue
                obj = json.loads(line)
                delta = (obj.get("message") or {}).get("content") or ""
                if delta:
                    full_chunks.append(delta)
                    yield ("token", {"delta": delta})
                if obj.get("done"):
                    break
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        used_mode = "hybrid-extractive"

    if not full_chunks:
        used_mode = "hybrid-extractive"
        parts: list[str] = []
        if actions["tool_events"]:
            tool_lines = "; ".join(f"{t['tool']} ({t['summary']})" for t in actions["tool_events"])
            parts.append(f"Executed tools: {tool_lines}.")
        if actions["pending_actions"]:
            parts.append(f"Prepared {len(actions['pending_actions'])} action(s) awaiting your confirmation below.")
        if vault_hits:
            parts.append(
                "**From Your Personal Vault:**\n"
                + "\n".join(f"- [Vault: {v['rel_path']} · {v['heading']}]: {v['text'][:240]}..." for v in vault_hits[:3])
            )
        if paper_hits:
            parts.append(
                "**From Your 101-Paper Archive** *(start Ollama locally with `ollama run " + ollama_model + "` for conversational reasoning)*:\n"
                + "\n".join(f"- [Paper #{p['paper_id']} · {p['title']}, p. {p['page_number']}]: {p['text'][:240]}..." for p in paper_hits[:4])
            )
        if not parts:
            parts.append(
                "Ready. You can drop your Markdown notes in the Vault panel, ask me across your 101 PDFs (`Paper` + `Vault`), "
                "or say `remember ...` / `remind me to ...`."
            )
        synthesized = "\n\n".join(parts)
        for tok in re.findall(r"\S+\s*", synthesized):
            full_chunks.append(tok)
            yield ("token", {"delta": tok})

    full_reply = "".join(full_chunks)
    saved = append_message(
        conn,
        sid,
        "assistant",
        full_reply,
        {
            "mode": used_mode,
            "paper_sources": paper_hits,
            "vault_sources": vault_hits,
            "tool_events": actions["tool_events"],
        },
    )
    yield ("done", {"session_id": sid, "message_id": saved["id"], "mode": used_mode})


# ---------------------------------------------------------------------------
# Local Offline Speech-to-Text (faster-whisper)
# ---------------------------------------------------------------------------
def transcribe_audio_bytes(audio_bytes: bytes, suffix: str = ".webm") -> dict[str, Any]:
    global _WHISPER_MODEL
    if importlib.util.find_spec("faster_whisper") is None:
        return {"text": "", "error": "faster_whisper is not installed"}

    from faster_whisper import WhisperModel

    if _WHISPER_MODEL is None:
        _WHISPER_MODEL = WhisperModel("tiny.en", device="cpu", compute_type="int8")

    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(audio_bytes)
        tmp_path = Path(tmp.name)
    try:
        segments, info = _WHISPER_MODEL.transcribe(str(tmp_path), beam_size=1, vad_filter=True)
        text = " ".join(seg.text.strip() for seg in segments).strip()
        return {"text": text, "language": getattr(info, "language", "en")}
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Obsidian-Compatible Local Note Studio (`vault/`)
# ---------------------------------------------------------------------------
_WIKILINK_RE = re.compile(r"\[\[([^\[\]]+?)\]\]")
_PAPER_REF_RE = re.compile(r"\[\[Paper\s*#(\d+)(?:\s*\|[^\]\n]+)?\]\]", re.I)


def ensure_default_vault(conn: sqlite3.Connection) -> dict[str, Any]:
    """Create local Obsidian-compatible vault/ starter notes on first run and index them."""
    VAULT_DIR.mkdir(parents=True, exist_ok=True)
    existing_md = list(VAULT_DIR.rglob("*.md"))
    if not existing_md:
        (VAULT_DIR / "Home.md").write_text(
            "# A.T.E.L.I.E.R. Vault Home\n\n"
            "Welcome to your local Obsidian-compatible knowledge vault backed by **101 monographs** "
            "(`11,869` indexed PDF chunks).\n\n"
            "## Navigation\n"
            "- [[KV-Cache & Quantization Synthesis]]\n"
            "- [[Plasma Physics & RAG Bridges]]\n"
            "- [[Research Log]]\n\n"
            "## Quick Tips\n"
            "- Link notes using `[[Note Name]]` to build live backlinks and graph edges.\n"
            "- Cite any monograph in your database directly with `[[Paper #41]]` (PagedAttention) or use the **Cite Paper** button.\n"
            "- Drop an existing Obsidian folder into `vault/` anytime — changes auto-sync into **A.T.E.L.I.E.R.** every 45 seconds.\n",
            encoding="utf-8",
        )
        (VAULT_DIR / "KV-Cache & Quantization Synthesis.md").write_text(
            "# KV-Cache & Quantization Synthesis\n\n"
            "Architectural notes linking low-bit weights and memory-efficient local LLM serving.\n\n"
            "## Key Anchor Papers\n"
            "- [[Paper #41]] — Virtual memory block paging for KV-cache utilization.\n"
            "- [[Paper #34]] — NF4 double quantization + paged optimizers for 65B workstation tuning.\n"
            "- [[Paper #32]] — Layer-wise second-order weight quantization (GPTQ).\n"
            "- [[Paper #55]] — Precomputed KV caches for on-device RAG.\n\n"
            "## Open Experiments\n"
            "- Benchmark `Q4_K_M` vs 4-bit KV cache eviction on consumer VRAM.\n"
            "- Cross-reference with [[Home]] and [[Research Log]].\n",
            encoding="utf-8",
        )
        (VAULT_DIR / "Plasma Physics & RAG Bridges.md").write_text(
            "# Plasma Physics & RAG Bridges\n\n"
            "Exploring structural parallels between multiscale physical systems and hierarchical retrieval.\n\n"
            "## Anchors\n"
            "- [[Paper #21]] — Leiden community hierarchy in GraphRAG vs fractal cascades.\n"
            "- [[Paper #77]] — Solar-wind Alfvenic turbulence observations.\n"
            "- [[Paper #80]] — Small-scale magnetic reconnection driving coronal jets.\n"
            "- See [[Home]] and [[KV-Cache & Quantization Synthesis]].\n",
            encoding="utf-8",
        )
        (VAULT_DIR / "Research Log.md").write_text(
            "# Research Log\n\n"
            "Running lab notebook tied to [[Home]].\n\n"
            "## Milestones\n"
            "- Indexed 101 arXiv/OpenAlex PDFs into `papers_db.sqlite` (11,869 page chunks).\n"
            "- Paired hybrid sparse-dense retrieval with [[Paper #1]] (RAG) and [[Paper #16]] (Self-RAG).\n",
            encoding="utf-8",
        )
    return index_vault_folder(conn, VAULT_DIR, folder_label="vault")


def _extract_note_content_from_doc(conn: sqlite3.Connection, doc: sqlite3.Row) -> str:
    sp = doc["source_path"] or ""
    if not sp.startswith("upload://"):
        p = Path(sp)
        if p.is_file():
            try:
                return p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                pass
    chunks = conn.execute(
        "SELECT heading, text FROM vault_chunks WHERE doc_id = ? ORDER BY chunk_index ASC",
        (doc["id"],),
    ).fetchall()
    parts: list[str] = []
    last_h = None
    for c in chunks:
        if c["heading"] and c["heading"] != last_h:
            parts.append(f"# {c['heading']}\n\n{c['text']}")
            last_h = c["heading"]
        else:
            parts.append(c["text"])
    return "\n\n".join(parts)


def read_vault_note(
    conn: sqlite3.Connection, *, doc_id: int | None = None, rel_path: str | None = None, title: str | None = None
) -> dict[str, Any] | None:
    doc = None
    if doc_id is not None:
        doc = conn.execute("SELECT * FROM vault_docs WHERE id = ?", (doc_id,)).fetchone()
    elif rel_path:
        doc = conn.execute("SELECT * FROM vault_docs WHERE lower(rel_path) = lower(?)", (rel_path,)).fetchone()
    elif title:
        clean = title.strip().removesuffix(".md")
        doc = conn.execute(
            "SELECT * FROM vault_docs WHERE lower(title) = lower(?) OR lower(rel_path) = lower(?)",
            (clean, f"{clean}.md"),
        ).fetchone()
    if not doc:
        return None

    content = _extract_note_content_from_doc(conn, doc)
    wikilinks: list[str] = []
    paper_ids: list[int] = []
    for m in _WIKILINK_RE.finditer(content):
        target = m.group(1).split("|")[0].strip()
        pm = re.match(r"^(?:Paper\s*)?#(\d+)$", target, re.I)
        if pm:
            pid = int(pm.group(1))
            if pid not in paper_ids:
                paper_ids.append(pid)
        elif target and target not in wikilinks:
            wikilinks.append(target)

    cited_papers = []
    if paper_ids:
        placeholders = ",".join("?" for _ in paper_ids)
        rows = conn.execute(
            f"SELECT id, title, domain, year FROM papers WHERE id IN ({placeholders})",
            tuple(paper_ids),
        ).fetchall()
        cited_papers = [dict(r) for r in rows]

    # Compute live backlinks from all other vault docs
    stem = Path(doc["rel_path"]).stem.lower()
    note_title = (doc["title"] or "").lower()
    backlinks: list[dict[str, Any]] = []
    for other in conn.execute("SELECT * FROM vault_docs WHERE id != ?", (doc["id"],)).fetchall():
        other_txt = _extract_note_content_from_doc(conn, other)
        refs = [m.group(1).split("|")[0].strip().lower() for m in _WIKILINK_RE.finditer(other_txt)]
        if stem in refs or (note_title and note_title in refs) or doc["rel_path"].lower() in refs:
            backlinks.append({"id": other["id"], "title": other["title"], "rel_path": other["rel_path"]})

    return {
        "id": doc["id"],
        "rel_path": doc["rel_path"],
        "source_path": doc["source_path"],
        "title": doc["title"],
        "folder_label": doc["folder_label"],
        "updated_at": doc["updated_at"],
        "content": content,
        "wikilinks": wikilinks,
        "cited_papers": cited_papers,
        "backlinks": backlinks,
    }


def save_vault_note(conn: sqlite3.Connection, rel_path: str, content: str) -> dict[str, Any]:
    VAULT_DIR.mkdir(parents=True, exist_ok=True)
    clean_rel = rel_path.strip().replace("\\", "/").lstrip("/")
    if not clean_rel:
        clean_rel = "Untitled.md"
    if not any(clean_rel.lower().endswith(ext) for ext in (".md", ".markdown", ".txt")):
        clean_rel += ".md"

    target = (VAULT_DIR / clean_rel).resolve()
    if not target.is_relative_to(VAULT_DIR.resolve()):
        raise ValueError("Note path must reside inside vault/")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")

    first_h = re.search(r"^#\s+(.+)$", content, flags=re.MULTILINE)
    title = first_h.group(1).strip() if first_h else target.stem
    norm_rel = str(target.relative_to(VAULT_DIR)).replace("\\", "/")
    res = index_markdown_content(
        conn,
        source_path=str(target),
        rel_path=norm_rel,
        title=title,
        text=content,
        folder_label="vault",
    )
    return read_vault_note(conn, doc_id=res["doc_id"]) or {"id": res["doc_id"], "rel_path": norm_rel, "title": title, "content": content}


def delete_vault_note(conn: sqlite3.Connection, doc_id: int) -> bool:
    doc = conn.execute("SELECT source_path FROM vault_docs WHERE id = ?", (doc_id,)).fetchone()
    if not doc:
        return False
    sp = doc["source_path"] or ""
    if not sp.startswith("upload://"):
        p = Path(sp).resolve()
        if p.is_relative_to(VAULT_DIR.resolve()) and p.is_file():
            try:
                p.unlink()
            except OSError:
                pass
    return delete_vault_doc(conn, doc_id)


def rename_vault_note(conn: sqlite3.Connection, doc_id: int, new_rel_path: str) -> dict[str, Any]:
    existing = read_vault_note(conn, doc_id=doc_id)
    if not existing:
        raise FileNotFoundError("Note not found")
    content = existing["content"]
    delete_vault_note(conn, doc_id)
    return save_vault_note(conn, new_rel_path, content)


def ensure_daily_note(conn: sqlite3.Connection) -> dict[str, Any]:
    import datetime as dt

    today = dt.date.today().isoformat()
    rel = f"Daily/{today}.md"
    existing = read_vault_note(conn, rel_path=rel)
    if existing:
        return existing
    template = (
        f"---\ntags: [daily, briefing]\ndate: {today}\n---\n\n"
        f"# Daily Briefing — {today}\n\n"
        "## Focus\n- [ ] Review key papers & notes\n\n"
        "## Quick Captures\n\n"
        "## Reading & Synthesis\n- Linked from [[Home]]\n"
    )
    return save_vault_note(conn, rel, template)


def append_daily_note(conn: sqlite3.Connection, text: str) -> dict[str, Any]:
    """Append a timestamped bullet entry straight to today's Daily note & re-index."""
    import datetime as dt

    note = ensure_daily_note(conn)
    ts = dt.datetime.now().strftime("%H:%M")
    line = f"- `{ts}` — {text.strip()}"
    content = (note.get("content") or "").rstrip() + "\n" + line + "\n"
    return save_vault_note(conn, note["rel_path"], content)


def get_combined_graph(conn: sqlite3.Connection, include_vault: bool = True) -> dict[str, Any]:
    """Return concept graph enriched with Obsidian vault note nodes & [[wikilink]] / [[Paper]] edges."""
    base = db.get_concept_graph(conn)
    if not include_vault:
        return base

    nodes = [dict(n, node_type="paper") for n in base["nodes"]]
    edges = [dict(e, edge_type="paper_tag") for e in base["edges"]]
    docs = conn.execute("SELECT * FROM vault_docs ORDER BY id").fetchall()
    if not docs:
        return {"nodes": nodes, "edges": edges}

    note_id_map: dict[str, str] = {}
    for d in docs:
        nid = f"note-{d['id']}"
        stem = Path(d["rel_path"]).stem.lower()
        note_id_map[stem] = nid
        note_id_map[(d["title"] or "").lower()] = nid
        nodes.append(
            {
                "id": nid,
                "doc_id": d["id"],
                "node_type": "note",
                "title": d["title"],
                "rel_path": d["rel_path"],
                "domain": "Vault Note",
                "subtopic": d["folder_label"],
                "cited_by_count": 250,
                "tags": ["obsidian-note"],
            }
        )

    paper_ids = {n["id"] for n in nodes if n["node_type"] == "paper"}
    for d in docs:
        src_nid = f"note-{d['id']}"
        txt = _extract_note_content_from_doc(conn, d)
        for m in _WIKILINK_RE.finditer(txt):
            target = m.group(1).split("|")[0].strip()
            pm = re.match(r"^(?:Paper\s*)?#(\d+)$", target, re.I)
            if pm:
                pid = int(pm.group(1))
                if pid in paper_ids:
                    edges.append({"source": src_nid, "target": pid, "weight": 3.0, "shared_tags": ["cited"], "cross_domain": True, "edge_type": "paper_ref"})
            else:
                tgt_nid = note_id_map.get(target.lower().removesuffix(".md"))
                if tgt_nid and tgt_nid != src_nid:
                    edges.append({"source": src_nid, "target": tgt_nid, "weight": 2.5, "shared_tags": ["wikilink"], "cross_domain": False, "edge_type": "wikilink"})

    return {"nodes": nodes, "edges": edges}


def get_companion_briefing(
    conn: sqlite3.Connection, update_summary: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Return compact structured briefing for the Companion HUD Live Pulse."""
    import datetime as dt

    total_papers = conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0]
    pdfs_downloaded = conn.execute("SELECT COUNT(*) FROM papers WHERE pdf_downloaded = 1").fetchone()[0]
    status_rows = conn.execute(
        "SELECT reading_status, COUNT(*) AS cnt FROM papers GROUP BY reading_status"
    ).fetchall()
    status_map = {r["reading_status"]: int(r["cnt"]) for r in status_rows}

    paper_chunks = conn.execute("SELECT COUNT(*) FROM paper_chunks").fetchone()[0]
    vault_docs = conn.execute("SELECT COUNT(*) FROM vault_docs").fetchone()[0]
    vault_chunks = conn.execute("SELECT COUNT(*) FROM vault_chunks").fetchone()[0]

    active_facts = conn.execute(
        "SELECT COUNT(*) FROM jarvis_memory WHERE status = 'active' AND category != 'reminder'"
    ).fetchone()[0]
    active_reminders = conn.execute(
        "SELECT COUNT(*) FROM jarvis_memory WHERE status = 'active' AND category = 'reminder'"
    ).fetchone()[0]

    today = dt.date.today().isoformat()
    daily_rel = f"Daily/{today}.md"
    daily_file = VAULT_DIR / daily_rel
    daily_doc = conn.execute(
        "SELECT * FROM vault_docs WHERE lower(rel_path) = lower(?)", (daily_rel,)
    ).fetchone()

    daily_exists = daily_file.is_file() or (daily_doc is not None)
    line_count = 0
    word_count = 0
    if daily_file.is_file():
        try:
            txt = daily_file.read_text(encoding="utf-8", errors="ignore")
            line_count = len(txt.splitlines())
            word_count = len(re.findall(r"\S+", txt))
        except OSError:
            pass
    elif daily_doc is not None:
        txt = _extract_note_content_from_doc(conn, daily_doc)
        line_count = len(txt.splitlines())
        word_count = len(re.findall(r"\S+", txt))

    note_rows = conn.execute("SELECT notes FROM papers WHERE trim(notes) != ''").fetchall()
    margin_notes_papers = len(note_rows)
    margin_highlights_count = 0
    for nr in note_rows:
        notes_txt = nr["notes"] or ""
        quote_lines = sum(1 for ln in notes_txt.splitlines() if ln.lstrip().startswith(">"))
        margin_highlights_count += max(quote_lines, 1)

    return {
        "library": {
            "total_papers": int(total_papers),
            "pdfs_downloaded": int(pdfs_downloaded),
            "paper_chunks": int(paper_chunks),
            "unread_papers": status_map.get("unread", 0),
            "reading_papers": status_map.get("reading", 0),
            "read_papers": status_map.get("read", 0),
            "favorite_papers": status_map.get("favorite", 0),
            "vault_docs": int(vault_docs),
            "vault_chunks": int(vault_chunks),
        },
        "memory": {
            "active_reminders": int(active_reminders),
            "active_facts": int(active_facts),
            "total_active": int(active_reminders) + int(active_facts),
        },
        "daily_note": {
            "rel_path": daily_rel,
            "exists": bool(daily_exists),
            "line_count": int(line_count),
            "word_count": int(word_count),
            "doc_id": int(daily_doc["id"]) if daily_doc is not None else None,
        },
        "margin_highlights_count": int(margin_highlights_count),
        "margin_notes_papers": int(margin_notes_papers),
        "update": update_summary or {},
    }


def _search_margin_notes(conn: sqlite3.Connection, query: str, top_k: int = 5) -> list[dict[str, Any]]:
    """Search non-empty paper margin notes for query tokens or phrases."""
    q_low = query.strip().lower()
    if not q_low:
        return []
    tokens = [t for t in re.findall(r"[a-z0-9_.-]{2,}", q_low)]
    rows = conn.execute(
        "SELECT id, title, domain, notes FROM papers WHERE trim(notes) != ''"
    ).fetchall()
    hits: list[dict[str, Any]] = []
    for r in rows:
        notes = r["notes"] or ""
        notes_low = notes.lower()
        title_low = (r["title"] or "").lower()
        phrase_hit = q_low in notes_low
        tok_hits = sum(1 for t in tokens if t in notes_low or t in title_low) if tokens else 0
        if not phrase_hit and tok_hits == 0:
            continue
        score = 0.025 + (0.025 if phrase_hit else 0.0) + (0.02 * tok_hits / max(len(tokens), 1))
        idx = notes_low.find(q_low) if phrase_hit else -1
        if idx == -1 and tokens:
            for t in tokens:
                pos = notes_low.find(t)
                if pos != -1:
                    idx = pos
                    break
        if idx > 60:
            start = max(0, idx - 60)
            snippet = ("..." if start > 0 else "") + notes[start : start + 300].strip()
        else:
            snippet = notes[:300].strip()
        hits.append(
            {
                "source_type": "margin_note",
                "paper_id": int(r["id"]),
                "title": r["title"],
                "rel_path": f"Margin Notes · Paper #{r['id']}",
                "heading": f"Margin Notes ({r['domain']})",
                "score": round(score, 4),
                "text": snippet,
            }
        )
    hits.sort(key=lambda x: x["score"], reverse=True)
    return hits[:top_k]


def companion_search(conn: sqlite3.Connection, query: str, *, top_k: int = 8) -> dict[str, Any]:
    """Unified hybrid search across the 101-paper RAG corpus and Obsidian vault + margin notes."""
    q = query.strip()
    if not q:
        return {"query": "", "total_hits": 0, "paper_hits": [], "note_hits": []}

    paper_hits = rag_engine.hybrid_search(conn, q, top_k=top_k)
    vault_hits = [
        {**h, "source_type": "vault"}
        for h in hybrid_search_vault(conn, q, top_k=top_k)
    ]
    margin_hits = _search_margin_notes(conn, q, top_k=max(3, top_k // 2))
    note_hits = sorted(vault_hits + margin_hits, key=lambda x: x.get("score", 0.0), reverse=True)[:top_k]

    return {
        "query": q,
        "total_hits": len(paper_hits) + len(note_hits),
        "paper_hits": paper_hits,
        "note_hits": note_hits,
    }

