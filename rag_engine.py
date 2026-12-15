"""Hybrid local RAG engine (vector + SQLite FTS5 + optional Ollama) and PDF highlight extractor."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict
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


DEFAULT_EMBED_MODEL = "nomic-embed-text"
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
_SRC = {"paper": ("paper_chunks", "paper_id"), "vault": ("vault_chunks", "doc_id")}
_LOCK = threading.RLock()
_MATS: dict[tuple, dict[str, Any]] = {}
_EMBEDDERS: dict[tuple, Any] = {}
_PROBE: dict[str, tuple[float, bool]] = {}
_QCACHE: OrderedDict = OrderedDict()
_RERANKERS: dict[str, Any] = {}


class EmbedError(RuntimeError):
    pass


def _meta(conn: sqlite3.Connection | None, key: str) -> str:
    if conn is None:
        return ""
    try:
        return db.get_meta(conn, key, "")
    except sqlite3.Error:
        return ""


def embed_config(conn: sqlite3.Connection | None = None) -> dict[str, str]:
    e = os.environ.get
    return {
        "backend": (e("ATELIER_EMBED_BACKEND") or _meta(conn, "embed_backend") or "auto").lower(),
        "model": e("ATELIER_EMBED_MODEL") or _meta(conn, "embed_model") or DEFAULT_EMBED_MODEL,
        "path": e("ATELIER_EMBED_PATH") or _meta(conn, "embed_path") or "",
        "url": (e("ATELIER_OLLAMA_URL") or _meta(conn, "ollama_url") or DEFAULT_OLLAMA_URL).rstrip("/"),
        "rerank": e("ATELIER_RERANK_MODEL") or _meta(conn, "rerank_model") or "",
        "store": (e("ATELIER_VEC_BACKEND") or "auto").lower(),
    }


def _prefixes(name: str) -> tuple[str, str]:
    mode = (os.environ.get("ATELIER_EMBED_PREFIX") or "auto").lower()
    n = name.lower()
    if mode == "nomic" or (mode == "auto" and "nomic" in n):
        return "search_query: ", "search_document: "
    if mode == "e5" or (mode == "auto" and "e5" in re.split(r"[^a-z0-9]", n)):
        return "query: ", "passage: "
    return "", ""


def _local_open(req: urllib.request.Request, timeout: float):
    return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout)


def _post(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST"
    )
    with _local_open(req, timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _norm(m: np.ndarray) -> np.ndarray:
    m = np.asarray(m, dtype=np.float32)
    if m.ndim == 1:
        m = m[None, :]
    n = np.linalg.norm(m, axis=1, keepdims=True)
    n[n < 1e-12] = 1.0
    return m / n


class Embedder:
    def __init__(self, kind: str, name: str, model: str, url: str = "", st: Any = None):
        self.kind, self.name, self.model, self.url, self.st = kind, name, model, url, st
        self.qp, self.dp = _prefixes(name)

    def embed(self, texts: list[str], *, query: bool = False, timeout: float = 120.0) -> np.ndarray:
        if not texts:
            return np.zeros((0, 0), dtype=np.float32)
        p = self.qp if query else self.dp
        xs = [p + (t or " ") for t in texts]
        if self.kind == "st":
            return _norm(self.st.encode(xs, batch_size=32, convert_to_numpy=True, show_progress_bar=False))
        try:
            d = _post(self.url + "/api/embed", {"model": self.model, "input": xs, "truncate": True, "keep_alive": "15m"}, timeout)
            vs = d.get("embeddings")
        except urllib.error.HTTPError as ex:
            if ex.code != 404:
                raise EmbedError(f"ollama embed failed: HTTP {ex.code}") from ex
            vs = None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as ex:
            _PROBE[self.url + "|" + self.model] = (time.monotonic(), False)
            raise EmbedError(f"ollama unreachable: {ex}") from ex
        if vs is None:
            vs = []
            for x in xs:
                try:
                    vs.append(_post(self.url + "/api/embeddings", {"model": self.model, "prompt": x}, timeout)["embedding"])
                except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError) as ex:
                    raise EmbedError(f"ollama embed failed: {ex}") from ex
        if not vs or len(vs) != len(xs):
            raise EmbedError("ollama returned no embeddings")
        return _norm(np.array(vs, dtype=np.float32))


def _ollama_has(url: str, model: str) -> bool:
    k = url + "|" + model
    hit = _PROBE.get(k)
    if hit and time.monotonic() - hit[0] < 30:
        return hit[1]
    ok = False
    try:
        with _local_open(urllib.request.Request(url + "/api/tags"), 1.5) as r:
            names = {m.get("name", "") for m in json.loads(r.read().decode("utf-8")).get("models") or []}
        ok = model in names or f"{model}:latest" in names or any(n.split(":")[0] == model for n in names)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        ok = False
    _PROBE[k] = (time.monotonic(), ok)
    return ok


def _st_embedder(src: str) -> Embedder | None:
    if importlib.util.find_spec("sentence_transformers") is None:
        return None
    key = ("st", src)
    with _LOCK:
        if key not in _EMBEDDERS:
            try:
                from sentence_transformers import SentenceTransformer

                fp = Path(src)
                meta: dict[str, Any] = {}
                if (fp / "atelier_embed.json").is_file():
                    try:
                        meta = json.loads((fp / "atelier_embed.json").read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        meta = {}
                trust = bool(meta.get("trust_remote_code")) or "nomic" in src.lower()
                st = SentenceTransformer(src, **({"trust_remote_code": True} if trust else {}))
                tag = ""
                if fp.is_dir():
                    mt = max((f.stat().st_mtime for f in fp.iterdir() if f.is_file()), default=0)
                    tag = "@" + format(int(mt), "x")[-6:]
                e = Embedder("st", "st:" + fp.name + tag, src, st=st)
                if "query_prefix" in meta and not os.environ.get("ATELIER_EMBED_PREFIX"):
                    e.qp, e.dp = str(meta.get("query_prefix") or ""), str(meta.get("doc_prefix") or "")
                _EMBEDDERS[key] = e
            except Exception:
                _EMBEDDERS[key] = None
        return _EMBEDDERS[key]


def get_embedder(conn: sqlite3.Connection | None = None) -> Embedder | None:
    """Return the configured semantic embedder, or None when none is reachable (hash fallback)."""
    c = embed_config(conn)
    b = c["backend"]
    if b in ("hash", "off", "none"):
        return None
    if c["path"] and b in ("auto", "st"):
        e = _st_embedder(c["path"])
        if e or b == "st":
            return e
    if b in ("auto", "ollama"):
        m = c["model"].removesuffix(":latest")
        if _ollama_has(c["url"], m):
            return Embedder("ollama", m, m, c["url"])
    if b == "st" or (b == "auto" and os.environ.get("ATELIER_ST_MODEL")):
        return _st_embedder(os.environ.get("ATELIER_ST_MODEL") or c["model"])
    return None


def _src_sql(kind: str) -> tuple[str, str]:
    if kind == "vault":
        return "vault_chunks", "c.heading || '. ' || c.text"
    return "paper_chunks", "COALESCE(p.title, '') || '. ' || c.text"


def embed_pending(
    conn: sqlite3.Connection,
    kind: str = "paper",
    *,
    emb: Embedder | None = None,
    batch: int = 32,
    limit: int = 0,
    parent_id: int | None = None,
    progress: Any = None,
) -> int:
    """Embed chunks of `kind` that have no vector for the active model yet. Resumable; commits per batch."""
    emb = emb or get_embedder(conn)
    if emb is None:
        return 0
    tbl, txt = _src_sql(kind)
    join = "LEFT JOIN papers p ON p.id = c.paper_id" if kind == "paper" else ""
    par = f" AND c.{_SRC[kind][1]} = ?" if parent_id is not None else ""
    sql = f"""
        SELECT c.id, {txt} AS t FROM {tbl} c {join}
        WHERE c.id > ? {par} AND NOT EXISTS (
            SELECT 1 FROM chunk_embeddings e WHERE e.kind = ? AND e.model = ? AND e.chunk_id = c.id)
        ORDER BY c.id LIMIT ?
    """
    done, last = 0, 0
    while True:
        n = batch if not limit else min(batch, limit - done)
        if n <= 0:
            break
        args = [last] + ([parent_id] if parent_id is not None else []) + [kind, emb.name, n]
        rows = conn.execute(sql, args).fetchall()
        if not rows:
            break
        vecs = emb.embed([r["t"][:6000] for r in rows])
        conn.executemany(
            "INSERT OR REPLACE INTO chunk_embeddings (kind, chunk_id, model, dim, vec) VALUES (?, ?, ?, ?, ?)",
            [(kind, r["id"], emb.name, int(v.shape[0]), v.astype(np.float32).tobytes()) for r, v in zip(rows, vecs)],
        )
        conn.commit()
        done += len(rows)
        last = rows[-1]["id"]
        if progress:
            progress(done)
    return done


def _auto_embed(conn: sqlite3.Connection, kind: str, parent_id: int) -> None:
    if os.environ.get("ATELIER_EMBED_ON_INDEX", "1") == "0":
        return
    try:
        emb = get_embedder(conn)
        if emb and conn.execute("SELECT 1 FROM chunk_embeddings WHERE model = ? LIMIT 1", (emb.name,)).fetchone():
            embed_pending(conn, kind, emb=emb, parent_id=parent_id)
    except (EmbedError, sqlite3.Error):
        pass


def _db_file(conn: sqlite3.Connection) -> str:
    try:
        return str(conn.execute("PRAGMA database_list").fetchone()[2])
    except sqlite3.Error:
        return ""


_VEC_OK = [importlib.util.find_spec("sqlite_vec") is not None]


def _vec_loaded(conn: sqlite3.Connection) -> bool:
    if not _VEC_OK[0]:
        return False
    try:
        conn.execute("SELECT vec_version()")
        return True
    except sqlite3.Error:
        pass
    try:
        import sqlite_vec

        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        return True
    except Exception:
        _VEC_OK[0] = False
        return False


def _matrix(conn: sqlite3.Connection, kind: str, model: str) -> dict[str, Any] | None:
    """Cached normalized matrix for (kind, model); model '' = legacy 256-dim hash vectors."""
    tbl, pcol = _SRC[kind]
    if model:
        sig = tuple(conn.execute(
            "SELECT COUNT(*), MAX(id) FROM chunk_embeddings WHERE kind = ? AND model = ?", (kind, model)
        ).fetchone())
    else:
        sig = tuple(conn.execute(f"SELECT COUNT(*), MAX(id) FROM {tbl}").fetchone())
    if not sig[0]:
        return None
    key = (_db_file(conn), kind, model)
    m = _MATS.get(key)
    if m and m["sig"] == sig:
        return m
    with _LOCK:
        m = _MATS.get(key)
        if m and m["sig"] == sig:
            return m
        if model:
            rows = conn.execute(
                f"SELECT e.chunk_id, c.{pcol} AS pid, e.vec FROM chunk_embeddings e JOIN {tbl} c ON c.id = e.chunk_id "
                "WHERE e.kind = ? AND e.model = ? ORDER BY e.chunk_id",
                (kind, model),
            ).fetchall()
        else:
            rows = conn.execute(f"SELECT id AS chunk_id, {pcol} AS pid, vec FROM {tbl} ORDER BY id").fetchall()
        dims = {}
        for r in rows:
            dims[len(r["vec"])] = dims.get(len(r["vec"]), 0) + 1
        if not dims:
            return None
        blen = max(dims, key=dims.get)
        rows = [r for r in rows if len(r["vec"]) == blen]
        mat = np.frombuffer(b"".join(r["vec"] for r in rows), dtype=np.float32).reshape(len(rows), blen // 4)
        m = {
            "sig": sig,
            "ids": np.fromiter((r["chunk_id"] for r in rows), dtype=np.int64, count=len(rows)),
            "pids": np.fromiter((r["pid"] for r in rows), dtype=np.int64, count=len(rows)),
            "mat": _norm(mat) if model else np.ascontiguousarray(mat),
        }
        m["pos"] = {int(c): i for i, c in enumerate(m["ids"])}
        _MATS[key] = m
        return m


def _qvec(emb: Embedder, q: str) -> np.ndarray | None:
    k = (emb.name, q)
    with _LOCK:
        v = _QCACHE.get(k)
        if v is not None:
            _QCACHE.move_to_end(k)
            return v
    try:
        v = emb.embed([q], query=True, timeout=20.0)[0]
    except EmbedError:
        return None
    with _LOCK:
        _QCACHE[k] = v
        while len(_QCACHE) > 256:
            _QCACHE.popitem(last=False)
    return v


def _knn(m: dict[str, Any], qv: np.ndarray, n: int, pids: set[int] | None) -> list[tuple[int, float]]:
    if m["mat"].shape[1] != qv.shape[0]:
        return []
    sims = m["mat"] @ qv
    if pids is not None:
        sims = np.where(np.isin(m["pids"], np.fromiter(pids, dtype=np.int64)), sims, -np.inf)
    n = min(n, len(sims))
    idx = np.argpartition(-sims, n - 1)[:n] if n < len(sims) else np.arange(len(sims))
    idx = idx[np.argsort(-sims[idx])]
    return [(int(m["ids"][i]), float(sims[i])) for i in idx if np.isfinite(sims[i])]


def _knn_sqlite_vec(conn, kind: str, model: str, qv: np.ndarray, n: int, pids: set[int] | None) -> list[tuple[int, float]] | None:
    if not _vec_loaded(conn):
        return None
    tbl, pcol = _SRC[kind]
    flt, args = "", [qv.astype(np.float32).tobytes(), kind, model, int(qv.shape[0])]
    if pids is not None:
        if not pids:
            return []
        flt = f" AND e.chunk_id IN (SELECT id FROM {tbl} WHERE {pcol} IN ({','.join('?' * len(pids))}))"
        args += list(pids)
    try:
        rows = conn.execute(
            f"SELECT e.chunk_id, 1.0 - vec_distance_cosine(e.vec, ?) AS s FROM chunk_embeddings e "
            f"WHERE e.kind = ? AND e.model = ? AND e.dim = ?{flt} ORDER BY s DESC LIMIT ?",
            [*args, n],
        ).fetchall()
    except sqlite3.Error:
        return None
    return [(int(r[0]), float(r[1])) for r in rows]


def semantic_status(conn: sqlite3.Connection, emb: Embedder | None = None) -> dict[str, Any]:
    c = embed_config(conn)
    emb = emb or get_embedder(conn)
    name = emb.name if emb else c["model"]
    out: dict[str, Any] = {"backend": emb.kind if emb else "hash", "model": name, "online": emb is not None}
    try:
        for kind, (tbl, _) in _SRC.items():
            tot = conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
            got = conn.execute(
                "SELECT COUNT(*) FROM chunk_embeddings WHERE kind = ? AND model = ?", (kind, name)
            ).fetchone()[0]
            out[kind] = {"chunks": tot, "embedded": got, "coverage": round(got / tot, 4) if tot else 0.0}
        out["models"] = [r[0] for r in conn.execute("SELECT DISTINCT model FROM chunk_embeddings").fetchall()]
    except sqlite3.Error:
        pass
    out["reranker"] = c["rerank"] or ""
    return out


def vector_ranks(
    conn: sqlite3.Connection, kind: str, q: str, n: int, pids: set[int] | None = None, mode: str = "auto"
) -> tuple[str, list[tuple[int, float]], list[tuple[int, float]]]:
    """Returns (mode_used, semantic hits, hash hits). Hash hits are filled when semantic is missing or partial."""
    sem: list[tuple[int, float]] = []
    used = "hash"
    cover = 0.0
    if mode != "hash":
        emb = get_embedder(conn)
        if emb is not None:
            st = conn.execute(
                "SELECT COUNT(*) FROM chunk_embeddings WHERE kind = ? AND model = ?", (kind, emb.name)
            ).fetchone()[0]
            if st:
                qv = _qvec(emb, q)
                if qv is not None:
                    store = embed_config(conn)["store"]
                    res = None
                    if store in ("auto", "sqlite-vec"):
                        res = _knn_sqlite_vec(conn, kind, emb.name, qv, n, pids)
                    if res is None:
                        m = _matrix(conn, kind, emb.name)
                        res = _knn(m, qv, n, pids) if m else []
                    sem, used = res, "semantic"
                    tot = conn.execute(f"SELECT COUNT(*) FROM {_SRC[kind][0]}").fetchone()[0]
                    cover = st / tot if tot else 1.0
    hsh: list[tuple[int, float]] = []
    if used == "hash" or (cover < 0.98 and mode != "semantic"):
        m = _matrix(conn, kind, "")
        if m:
            hsh = _knn(m, embed_text(q), n, pids)
    return used, sem, hsh


def _reranker(name: str) -> Any:
    if not name or importlib.util.find_spec("sentence_transformers") is None:
        return None
    with _LOCK:
        if name not in _RERANKERS:
            try:
                from sentence_transformers import CrossEncoder

                _RERANKERS[name] = CrossEncoder(name)
            except Exception:
                _RERANKERS[name] = None
        return _RERANKERS[name]


def rerank(conn: sqlite3.Connection | None, q: str, items: list[dict[str, Any]], key: str = "text") -> list[dict[str, Any]]:
    ce = _reranker(embed_config(conn)["rerank"])
    if ce is None or len(items) < 2:
        return items
    try:
        sc = ce.predict([(q, it[key][:2000]) for it in items], show_progress_bar=False)
    except Exception:
        return items
    for it, s in zip(items, sc):
        it["score"] = round(float(s), 4)
    return sorted(items, key=lambda it: it["score"], reverse=True)


def fuse(*lists: tuple[float, list[int]], k: float = 50.0) -> dict[int, float]:
    out: dict[int, float] = {}
    for w, ids in lists:
        for r, cid in enumerate(ids, start=1):
            out[cid] = out.get(cid, 0.0) + w / (k + r)
    return out


_FTS_STOP = frozenset(
    "a an and are as at be by can could did do does for from get got had has have how i if in into is it its "
    "like me my of on or our over should so than that the their them then there these they this those to up "
    "use used using was we what when where which while who why will with would you your about explain tell "
    "show give find help make makes made let lets".split()
)


def fts_expr(q: str) -> str:
    toks = list(dict.fromkeys(t for t in re.findall(r"[A-Za-z0-9_]+", q) if len(t) > 1 and t.lower() not in _FTS_STOP))
    return " OR ".join(f'"{t}"*' for t in toks[:8])


def sims_for(conn: sqlite3.Connection, kind: str, model: str, qv: np.ndarray, ids: list[int]) -> dict[int, float]:
    if not ids:
        return {}
    ph = ",".join("?" * len(ids))
    if model:
        rows = conn.execute(
            f"SELECT chunk_id, vec FROM chunk_embeddings WHERE kind = ? AND model = ? AND chunk_id IN ({ph})",
            [kind, model, *ids],
        ).fetchall()
    else:
        rows = conn.execute(f"SELECT id, vec FROM {_SRC[kind][0]} WHERE id IN ({ph})", ids).fetchall()
    out = {}
    for r in rows:
        v = np.frombuffer(r[1], dtype=np.float32)
        if v.shape[0] == qv.shape[0]:
            out[int(r[0])] = float(v @ qv) / (float(np.linalg.norm(v)) or 1.0)
    return out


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
    if inserted:
        _auto_embed(conn, "paper", paper_id)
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


def _domain_pids(conn: sqlite3.Connection, domain: str) -> set[int] | None:
    if not domain:
        return None
    return {r[0] for r in conn.execute("SELECT id FROM papers WHERE domain = ?", (domain,)).fetchall()}


def hybrid_search(
    conn: sqlite3.Connection,
    query: str,
    *,
    top_k: int = 10,
    domain: str = "",
    mode: str = "auto",
) -> list[dict[str, Any]]:
    """Hybrid semantic (or hashed) vector + BM25 (chunks_fts) search fused with RRF. mode: auto|semantic|hash."""
    q = query.strip()
    if not q:
        return []
    pool = max(top_k * 5, 60)
    pids = _domain_pids(conn, domain)
    used, sem, hsh = vector_ranks(conn, "paper", q, pool, pids, mode)

    fts_ids: list[int] = []
    expr = fts_expr(q)
    if expr:
        where_domain = " AND p.domain = ?" if domain else ""
        try:
            fts_ids = [
                r[0]
                for r in conn.execute(
                    f"""
                    SELECT c.id FROM chunks_fts f
                    JOIN paper_chunks c ON c.id = f.rowid
                    JOIN papers p ON p.id = c.paper_id
                    WHERE chunks_fts MATCH ? {where_domain}
                    ORDER BY bm25(chunks_fts) LIMIT ?
                    """,
                    (expr, *((domain,) if domain else ()), pool),
                ).fetchall()
            ]
        except sqlite3.OperationalError:
            pass

    if used == "semantic":
        sim = dict(sem)
        lists = [(1.0, [c for c, _ in sem]), (1.0, fts_ids)]
        if hsh:
            lists.append((0.5, [c for c, _ in hsh]))
    else:
        sim = dict(hsh)
        lists = [(1.0, [c for c, _ in hsh]), (1.25, fts_ids)]
    fused = fuse(*lists)
    if not fused:
        return []
    missing = [c for c in fused if c not in sim]
    if missing:
        emb = get_embedder(conn) if used == "semantic" else None
        qv = _qvec(emb, q) if emb else embed_text(q)
        sim.update(sims_for(conn, "paper", emb.name if emb else "", qv, missing))
    for c in fused:
        fused[c] += max(0.0, sim.get(c, 0.0)) * 0.015

    rr = bool(embed_config(conn)["rerank"])
    take = max(top_k * 3, 20) if rr else top_k
    order = sorted(fused, key=fused.get, reverse=True)[:take]
    ph = ",".join("?" * len(order))
    rows = {
        r["id"]: r
        for r in conn.execute(
            f"""
            SELECT c.id, c.paper_id, c.page_number, c.text,
                   p.title, p.domain, p.subtopic, p.year, p.arxiv_id
            FROM paper_chunks c JOIN papers p ON p.id = c.paper_id
            WHERE c.id IN ({ph})
            """,
            order,
        ).fetchall()
    }
    results = [
        {
            "chunk_id": cid,
            "paper_id": r["paper_id"],
            "title": r["title"],
            "domain": r["domain"],
            "subtopic": r["subtopic"],
            "year": r["year"],
            "arxiv_id": r["arxiv_id"],
            "page_number": r["page_number"],
            "score": round(fused[cid], 4),
            "cosine_sim": round(sim.get(cid, 0.0), 4),
            "text": r["text"],
        }
        for cid in order
        if (r := rows.get(cid)) is not None
    ]
    if rr:
        results = rerank(conn, q, results)
    return results[:top_k]


def _try_ollama_generate(prompt: str, model: str, base_url: str) -> str | None:
    url = base_url.rstrip("/") + "/api/generate"
    payload = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": 0.2, "num_predict": 1024},
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url, data=payload, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with _local_open(req, float(os.environ.get("ATELIER_GEN_TIMEOUT") or 180)) as resp:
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
