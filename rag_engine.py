"""Hybrid local RAG engine (vector + SQLite FTS5 + optional Ollama) and PDF highlight extractor."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np
from pypdf import PdfReader

import db

VECTOR_DIM = 256
_WORD_RE = re.compile(r"[a-z0-9]{2,}")
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "that", "with", "this", "from", "are", "was", "were",
        "have", "has", "been", "being", "which", "their", "they", "them", "these",
        "those", "into", "over", "such", "than", "then", "when", "where", "while",
        "also", "can", "could", "may", "might", "will", "would", "using", "used",
        "based", "paper", "show", "results", "method", "approach", "model", "models",
    }
)


def _tokenize(text: str) -> list[str]:
    words = [w for w in _WORD_RE.findall(text.lower()) if w not in _STOPWORDS]
    tokens = list(words)
    # Add stemmed prefixes (helps match quantization/quantized, retrieval/retrieve)
    for w in words:
        if len(w) >= 6:
            tokens.append(w[:5])
    # Add adjacent bigrams for phrase sensitivity
    for i in range(len(words) - 1):
        tokens.append(f"{words[i]}_{words[i + 1]}")
    return tokens


def embed_text(text: str) -> np.ndarray:
    """Compute a deterministic L2-normalized 256-dim signed feature-hash vector."""
    vec = np.zeros(VECTOR_DIM, dtype=np.float32)
    tokens = _tokenize(text)
    if not tokens:
        return vec
    for tok in tokens:
        digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
        h = int.from_bytes(digest[:4], "little")
        idx = h % VECTOR_DIM
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        weight = 1.4 if "_" in tok else 1.0
        vec[idx] += sign * weight
    norm = float(np.linalg.norm(vec))
    if norm > 1e-8:
        vec /= norm
    return vec


def _chunk_text(text: str, chunk_size: int = 900, overlap: int = 160) -> list[str]:
    clean = " ".join(text.split())
    if not clean:
        return []
    if len(clean) <= chunk_size:
        return [clean]
    chunks: list[str] = []
    start = 0
    while start < len(clean):
        end = min(len(clean), start + chunk_size)
        if end < len(clean):
            # Break near sentence or word boundary
            period = clean.rfind(". ", start + chunk_size // 2, end)
            space = clean.rfind(" ", start + chunk_size // 2, end)
            if period != -1:
                end = period + 1
            elif space != -1:
                end = space
        piece = clean[start:end].strip()
        if len(piece) >= 40:
            chunks.append(piece)
        if end >= len(clean):
            break
        start = max(end - overlap, start + 1)
    return chunks


def index_paper(conn: sqlite3.Connection, paper_id: int) -> int:
    """Extract PDF pages and store embedded chunks for a paper."""
    paper = db.get_paper(conn, paper_id)
    if not paper or not paper.get("pdf_downloaded") or not paper.get("local_pdf_path"):
        return 0
    pdf_path = db.ROOT_DIR / paper["local_pdf_path"]
    if not pdf_path.is_file():
        return 0

    conn.execute("DELETE FROM paper_chunks WHERE paper_id = ?", (paper_id,))
    reader = PdfReader(str(pdf_path))
    inserted = 0
    chunk_idx = 0

    for page_num, page in enumerate(reader.pages, start=1):
        try:
            page_text = page.extract_text() or ""
        except Exception:
            page_text = ""
        for chunk in _chunk_text(page_text):
            vec = embed_text(chunk)
            conn.execute(
                "INSERT INTO paper_chunks (paper_id, page_number, chunk_index, text, vec) VALUES (?, ?, ?, ?, ?)",
                (paper_id, page_num, chunk_idx, chunk, vec.tobytes()),
            )
            chunk_idx += 1
            inserted += 1

    # Fallback: index title + abstract if PDF had zero extractable text
    if inserted == 0 and paper.get("abstract"):
        fallback = f"{paper['title']}. {paper['abstract']}"
        vec = embed_text(fallback)
        conn.execute(
            "INSERT INTO paper_chunks (paper_id, page_number, chunk_index, text, vec) VALUES (?, ?, ?, ?, ?)",
            (paper_id, 1, 0, fallback, vec.tobytes()),
        )
        inserted = 1
    return inserted


def index_all_papers(conn: sqlite3.Connection, force: bool = False) -> dict[str, int]:
    """Index all downloaded PDFs into paper_chunks."""
    rows = conn.execute(
        "SELECT id FROM papers WHERE pdf_downloaded = 1 ORDER BY id"
    ).fetchall()
    indexed_papers = 0
    total_chunks = 0
    for row in rows:
        pid = row["id"]
        if not force:
            existing = conn.execute(
                "SELECT COUNT(*) FROM paper_chunks WHERE paper_id = ?", (pid,)
            ).fetchone()[0]
            if existing > 0:
                total_chunks += existing
                continue
        count = index_paper(conn, pid)
        conn.commit()
        if count > 0:
            indexed_papers += 1
            total_chunks += count
    return {"papers_newly_indexed": indexed_papers, "total_chunks": total_chunks}


def get_index_stats(conn: sqlite3.Connection) -> dict[str, int]:
    total_chunks = conn.execute("SELECT COUNT(*) FROM paper_chunks").fetchone()[0]
    indexed_papers = conn.execute("SELECT COUNT(DISTINCT paper_id) FROM paper_chunks").fetchone()[0]
    return {"indexed_papers": indexed_papers, "total_chunks": total_chunks}


def hybrid_search(
    conn: sqlite3.Connection,
    query: str,
    *,
    top_k: int = 10,
    domain: str = "",
) -> list[dict[str, Any]]:
    """Hybrid BM25 (chunks_fts) + dense vector cosine search fused with RRF."""
    q = query.strip()
    if not q:
        return []

    where_domain = " AND p.domain = ?" if domain else ""
    params_dom: tuple[Any, ...] = (domain,) if domain else ()

    # 1. Vector similarity over all chunks (fast matrix multiply in numpy)
    sql = f"""
        SELECT c.id, c.paper_id, c.page_number, c.text, c.vec,
               p.title, p.domain, p.subtopic, p.year, p.arxiv_id
        FROM paper_chunks c
        JOIN papers p ON p.id = c.paper_id
        WHERE 1=1 {where_domain}
    """
    rows = conn.execute(sql, params_dom).fetchall()
    if not rows:
        return []

    q_vec = embed_text(q)
    mat = np.vstack([np.frombuffer(r["vec"], dtype=np.float32) for r in rows])
    sims = mat @ q_vec

    # Vector rank map
    vec_order = np.argsort(-sims)
    vec_rank: dict[int, int] = {}
    row_by_id: dict[int, sqlite3.Row] = {}
    sim_by_id: dict[int, float] = {}
    for rank_i, idx in enumerate(vec_order[: max(top_k * 5, 60)], start=1):
        r = rows[int(idx)]
        cid = r["id"]
        vec_rank[cid] = rank_i
        row_by_id[cid] = r
        sim_by_id[cid] = float(sims[int(idx)])

    # 2. BM25 FTS5 rank map
    tokens = re.findall(r"[A-Za-z0-9_.-]+", q)
    fts_rank: dict[int, int] = {}
    if tokens:
        fts_expr = " OR ".join(f'"{t}"*' for t in tokens[:8])
        fts_sql = f"""
            SELECT c.id, c.paper_id, c.page_number, c.text, c.vec,
                   p.title, p.domain, p.subtopic, p.year, p.arxiv_id
            FROM chunks_fts f
            JOIN paper_chunks c ON c.id = f.rowid
            JOIN papers p ON p.id = c.paper_id
            WHERE chunks_fts MATCH ? {where_domain}
            ORDER BY bm25(chunks_fts)
            LIMIT ?
        """
        try:
            fts_rows = conn.execute(fts_sql, (fts_expr, *params_dom, top_k * 5)).fetchall()
            for r_idx, r in enumerate(fts_rows, start=1):
                cid = r["id"]
                fts_rank[cid] = r_idx
                row_by_id[cid] = r
                if cid not in sim_by_id:
                    sim_by_id[cid] = float(np.frombuffer(r["vec"], dtype=np.float32) @ q_vec)
        except sqlite3.OperationalError:
            pass

    # 3. Reciprocal Rank Fusion (RRF)
    rrf_k = 50.0
    scored: list[tuple[float, int]] = []
    for cid in row_by_id:
        score = 0.0
        if cid in vec_rank:
            score += 1.0 / (rrf_k + vec_rank[cid])
        if cid in fts_rank:
            score += 1.25 / (rrf_k + fts_rank[cid])
        score += max(0.0, sim_by_id.get(cid, 0.0)) * 0.015
        scored.append((score, cid))

    scored.sort(key=lambda x: x[0], reverse=True)

    results: list[dict[str, Any]] = []
    for score, cid in scored[:top_k]:
        r = row_by_id[cid]
        results.append(
            {
                "chunk_id": cid,
                "paper_id": r["paper_id"],
                "title": r["title"],
                "domain": r["domain"],
                "subtopic": r["subtopic"],
                "year": r["year"],
                "arxiv_id": r["arxiv_id"],
                "page_number": r["page_number"],
                "score": round(score, 4),
                "cosine_sim": round(sim_by_id.get(cid, 0.0), 4),
                "text": r["text"],
            }
        )
    return results


def _try_ollama_generate(prompt: str, model: str, base_url: str) -> str | None:
    url = base_url.rstrip("/") + "/api/generate"
    payload = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": 0.2, "num_predict": 512},
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url, data=payload, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            ans = (data.get("response") or "").strip()
            return ans or None
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        return None


def _extractive_synthesis(question: str, sources: list[dict[str, Any]]) -> str:
    if not sources:
        return "No indexed passages matched your query. Try indexing PDFs or broadening your question."
    q_tokens = set(_tokenize(question))
    bullets: list[str] = []
    seen_papers: set[int] = set()
    for src in sources[:6]:
        if src["paper_id"] in seen_papers and len(bullets) >= 3:
            continue
        seen_papers.add(src["paper_id"])
        sents = re.split(r"(?<=[.!?])\s+", src["text"])
        best_sent = max(
            sents,
            key=lambda s: len(set(_tokenize(s)) & q_tokens) if len(s) > 30 else -1,
            default=src["text"][:260],
        )
        bullets.append(
            f"• [Paper #{src['paper_id']} · {src['title']}, p. {src['page_number']}]: {best_sent.strip()}"
        )
    return (
        "Grounded extractive synthesis from your local PDF library "
        "(connect Ollama locally for full generative synthesis):\n\n"
        + "\n\n".join(bullets)
    )


def ask_library(
    conn: sqlite3.Connection,
    question: str,
    *,
    top_k: int = 6,
    domain: str = "",
    ollama_model: str = "llama3.2",
    ollama_url: str = "http://127.0.0.1:11434",
) -> dict[str, Any]:
    sources = hybrid_search(conn, question, top_k=top_k, domain=domain)
    if not sources:
        return {
            "question": question,
            "mode": "empty",
            "answer": "No matching passages found in the indexed PDFs.",
            "sources": [],
        }

    context_blocks = "\n\n".join(
        f"[Paper #{s['paper_id']} | {s['title']} | p. {s['page_number']}]\n{s['text']}"
        for s in sources
    )
    prompt = (
        "You are a precise scientific research assistant. Answer the user's question using ONLY "
        "the retrieved passages below. Cite sources inline as [Paper #ID, p. N].\n\n"
        f"Question: {question}\n\n"
        f"Retrieved Passages:\n{context_blocks}\n\n"
        "Answer:"
    )

    ollama_answer = _try_ollama_generate(prompt, ollama_model, ollama_url)
    if ollama_answer:
        return {
            "question": question,
            "mode": "ollama",
            "model": ollama_model,
            "answer": ollama_answer,
            "sources": sources,
        }
    return {
        "question": question,
        "mode": "extractive",
        "model": None,
        "answer": _extractive_synthesis(question, sources),
        "sources": sources,
    }


def extract_paper_highlights(pdf_path: Path, max_pages: int = 40) -> dict[str, Any]:
    """Extract Figure captions, Table captions, equation mentions, and image counts from a PDF."""
    reader = PdfReader(str(pdf_path))
    figures: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    equations: list[dict[str, Any]] = []
    pages_with_images = 0

    fig_re = re.compile(r"(?:^|\n)\s*((?:Figure|Fig\.?)\s+\d+[:.\s][^\n]{10,220})")
    tab_re = re.compile(r"(?:^|\n)\s*(Table\s+\d+[:.\s][^\n]{10,220})")
    eq_re = re.compile(r"((?:Eq\.?|Equation)\s*\(?\d+\)?[^\n]{0,120})")

    for page_num, page in enumerate(reader.pages[:max_pages], start=1):
        try:
            if getattr(page, "images", None) and len(page.images) > 0:
                pages_with_images += 1
        except Exception:
            pass
        try:
            txt = page.extract_text() or ""
        except Exception:
            continue

        for m in fig_re.finditer(txt):
            cap = " ".join(m.group(1).split())
            if len(figures) < 12:
                figures.append({"page": page_num, "caption": cap})
        for m in tab_re.finditer(txt):
            cap = " ".join(m.group(1).split())
            if len(tables) < 10:
                tables.append({"page": page_num, "caption": cap})
        for m in eq_re.finditer(txt):
            snippet = " ".join(m.group(1).split())
            if len(equations) < 12 and len(snippet) > 12:
                equations.append({"page": page_num, "snippet": snippet})

    return {
        "total_pages": len(reader.pages),
        "pages_with_images": pages_with_images,
        "figures": figures,
        "tables": tables,
        "equations": equations,
    }
