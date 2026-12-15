"""Atelier library as an MCP server (stdio, JSON-RPC 2.0, newline-delimited). Read-only.

Local:  python atelier_mcp.py [--db path/to/papers_db.sqlite]
Remote: python atelier_mcp.py --hub http://192.168.1.20:8765 --token T   (or ATELIER_HUB_TOKEN)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

_OUT = sys.stdout.buffer
sys.stdout = sys.stderr

PROTO = "2025-06-18"
PROTOS = (PROTO, "2025-03-26", "2024-11-05")
ASK_SYS = ("You are a precise scientific research assistant. Answer using ONLY the retrieved passages. "
           "Cite inline as [Paper #ID, p. N]. If the passages don't answer it, say so.")
PAPER_KEYS = ("id", "title", "authors_display", "year", "domain", "subtopic", "resource_type", "arxiv_id",
              "key_takeaway", "pdf_downloaded", "reading_status")


def log(*a: Any) -> None:
    print("[atelier-mcp]", *a, file=sys.stderr, flush=True)


def _ver() -> str:
    try:
        import version

        return str(version.__version__)
    except Exception:
        return "0"


def _clip(s: Any, n: int) -> str:
    s = str(s or "")
    return s if len(s) <= n else s[:n].rstrip() + "…"


def _hit(h: dict[str, Any], n: int = 700) -> dict[str, Any]:
    return {"chunk_id": h.get("chunk_id"), "paper_id": h.get("paper_id"), "title": h.get("title"),
            "page": h.get("page_number"), "domain": h.get("domain"), "year": h.get("year"),
            "score": h.get("score"), "text": _clip(h.get("text"), n)}


def _slim(p: dict[str, Any]) -> dict[str, Any]:
    return {k: p.get(k) for k in PAPER_KEYS if k in p}


# ---------------------------------------------------------------------------
# Backends
# ---------------------------------------------------------------------------
class Local:
    def __init__(self, path: str | None) -> None:
        import db
        import rag_engine

        self.db, self.rag = db, rag_engine
        self.path = Path(path).expanduser().resolve() if path else db.DB_PATH
        if not self.path.is_file():
            raise FileNotFoundError(f"library database not found: {self.path}")
        log("local library:", self.path)

    def _c(self):
        return self.db.get_connection(self.path)

    def search(self, query: str, k: int, domain: str) -> dict[str, Any]:
        with self._c() as c:
            hits = self.rag.hybrid_search(c, query, top_k=k, domain=domain)
        return {"query": query, "count": len(hits), "hits": [_hit(h) for h in hits]}

    def chunk(self, cid: int) -> dict[str, Any]:
        with self._c() as c:
            r = c.execute("SELECT c.id, c.paper_id, c.page_number, c.chunk_index, c.text, p.title, p.domain "
                          "FROM paper_chunks c JOIN papers p ON p.id = c.paper_id WHERE c.id = ?", (cid,)).fetchone()
        if not r:
            raise LookupError(f"no chunk {cid}")
        return {"chunk_id": r["id"], **{k: r[k] for k in ("paper_id", "page_number", "chunk_index", "title", "domain", "text")}}

    def paper(self, pid: int) -> dict[str, Any]:
        with self._c() as c:
            p = self.db.get_paper(c, pid)
        if not p:
            raise LookupError(f"no paper {pid}")
        return p

    def papers(self, domain: str, limit: int) -> dict[str, Any]:
        with self._c() as c:
            ps = self.db.query_papers(c, domain=domain)
            doms = [{"domain": r[0], "papers": r[1]} for r in
                    c.execute("SELECT domain, COUNT(*) FROM papers GROUP BY domain ORDER BY domain").fetchall()]
        out: dict[str, Any] = {"count": len(ps), "papers": [_slim(p) for p in ps[:limit]]}
        if not domain or not ps:
            out["domains"] = doms
        return out

    def ask(self, question: str, k: int) -> dict[str, Any]:
        with self._c() as c:
            hits = self.rag.hybrid_search(c, question, top_k=k)
        if not hits:
            return {"question": question, "mode": "passages", "answer": "", "sources": []}
        try:
            import atelier_brain as b

            st = b.brain_status()
            if st.get("online"):
                ctx = "\n\n".join(f"[Paper #{h['paper_id']} | {h['title']} | p. {h['page_number']}]\n{h['text']}" for h in hits)
                ans = b.complete([{"role": "system", "content": ASK_SYS},
                                  {"role": "user", "content": f"Question: {question}\n\nRetrieved passages:\n{ctx}\n\nAnswer:"}],
                                 max_tokens=700)
                if ans:
                    return {"question": question, "mode": "brain", "model": st.get("label"), "answer": ans,
                            "sources": [_hit(h, 300) for h in hits]}
        except Exception as exc:
            log("brain unavailable:", exc)
        return {"question": question, "mode": "passages",
                "answer": "No language model is configured or reachable; here are the most relevant passages.",
                "sources": [_hit(h) for h in hits]}


class Remote:
    def __init__(self, base: str, token: str) -> None:
        u = urllib.parse.urlsplit(base.strip())
        if u.scheme not in ("http", "https") or not u.netloc:
            raise ValueError("--hub must look like http://192.168.1.20:8765")
        self.base, self.token = f"{u.scheme}://{u.netloc}", token.strip()
        log("remote hub:", self.base, "(token set)" if self.token else "(no token)")

    def _req(self, path: str, body: dict | None = None, timeout: float = 30) -> Any:
        h = {"Accept": "application/json"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            h["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=h, method="POST" if data else "GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read().decode("utf-8")).get("error") or e.reason
            except Exception:
                msg = e.reason
            if e.code == 404 and isinstance(msg, str) and "not found" in msg.lower():
                raise LookupError(msg)
            raise RuntimeError(f"hub {e.code}: {msg}")
        except urllib.error.URLError as e:
            raise RuntimeError(f"can't reach hub {self.base}: {e.reason}")

    def search(self, query: str, k: int, domain: str) -> dict[str, Any]:
        q = urllib.parse.urlencode({"q": query, "top_k": k, "domain": domain})
        r = self._req(f"/api/rag/search?{q}")
        hits = r.get("hits") or []
        return {"query": query, "count": len(hits), "hits": [_hit(h) for h in hits]}

    def chunk(self, cid: int) -> dict[str, Any]:
        return self._req(f"/api/rag/chunk/{cid}")

    def paper(self, pid: int) -> dict[str, Any]:
        return self._req(f"/api/papers/{pid}")

    def papers(self, domain: str, limit: int) -> dict[str, Any]:
        r = self._req("/api/papers?" + urllib.parse.urlencode({"domain": domain}))
        ps = r.get("papers") or []
        out: dict[str, Any] = {"count": len(ps), "papers": [_slim(p) for p in ps[:limit]]}
        if not domain or not ps:
            st = self._req("/api/stats")
            out["domains"] = [{"domain": d.get("domain"), "papers": d.get("count")} for d in st.get("domains") or []]
        return out

    def ask(self, question: str, k: int) -> dict[str, Any]:
        r = self._req("/api/rag/ask", {"question": question, "top_k": k}, timeout=180)
        r["sources"] = [_hit(h, 300) for h in r.get("sources") or []]
        return r


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------
def _sch(props: dict[str, Any], req: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": req, "additionalProperties": False}


RO = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
TOOLS = [
    {"name": "search_library", "title": "Search the library",
     "description": "Hybrid (semantic + keyword) search over the indexed passages of the Atelier paper and textbook library. "
                    "Returns chunk ids, paper ids, titles, pages and passage text.",
     "inputSchema": _sch({"query": {"type": "string", "description": "What to look for"},
                          "k": {"type": "integer", "minimum": 1, "maximum": 30, "description": "Max passages (default 8)"},
                          "domain": {"type": "string", "description": "Optional exact domain filter, e.g. 'Plasma Physics'"}}, ["query"])},
    {"name": "read_chunk", "title": "Read a passage",
     "description": "Full text of one library passage by chunk_id (from search_library).",
     "inputSchema": _sch({"chunk_id": {"type": "integer", "description": "Chunk id"}}, ["chunk_id"])},
    {"name": "get_paper", "title": "Get a paper",
     "description": "Metadata for one paper or textbook: title, authors, year, abstract, takeaway, links, tags, reading status.",
     "inputSchema": _sch({"paper_id": {"type": "integer", "description": "Paper id"}}, ["paper_id"])},
    {"name": "list_papers", "title": "List papers",
     "description": "List papers in roadmap order, optionally for one domain. With no domain, also lists the domains.",
     "inputSchema": _sch({"domain": {"type": "string", "description": "Exact domain name (optional)"},
                          "limit": {"type": "integer", "minimum": 1, "maximum": 500, "description": "Max papers (default 50)"}}, [])},
    {"name": "ask_library", "title": "Ask the library",
     "description": "Answer a question from the library with citations, using the configured Atelier brain when one is "
                    "available; otherwise returns the most relevant passages to answer from.",
     "inputSchema": _sch({"question": {"type": "string", "description": "The question"},
                          "k": {"type": "integer", "minimum": 1, "maximum": 20, "description": "Passages to use (default 6)"}}, ["question"])},
]
for _t in TOOLS:
    _t["annotations"] = RO
_NAMES = {t["name"] for t in TOOLS}


def _int(a: dict, k: str, d: int, lo: int, hi: int) -> int:
    try:
        v = int(a.get(k, d))
    except (TypeError, ValueError):
        raise ValueError(f"{k} must be an integer")
    return max(lo, min(hi, v))


def _str(a: dict, k: str, req: bool = False) -> str:
    v = a.get(k, "")
    if not isinstance(v, (str, int, float)) or v is True or v is False:
        raise ValueError(f"{k} must be a string")
    v = str(v).strip()
    if req and not v:
        raise ValueError(f"{k} is required")
    return v


def call(be: Any, name: str, a: dict[str, Any]) -> Any:
    if name == "search_library":
        return be.search(_str(a, "query", True), _int(a, "k", 8, 1, 30), _str(a, "domain"))
    if name == "read_chunk":
        if "chunk_id" not in a:
            raise ValueError("chunk_id is required")
        return be.chunk(_int(a, "chunk_id", 0, 0, 2**62))
    if name == "get_paper":
        if "paper_id" not in a:
            raise ValueError("paper_id is required")
        return be.paper(_int(a, "paper_id", 0, 0, 2**62))
    if name == "list_papers":
        return be.papers(_str(a, "domain"), _int(a, "limit", 50, 1, 500))
    if name == "ask_library":
        return be.ask(_str(a, "question", True), _int(a, "k", 6, 1, 20))
    raise KeyError(name)


# ---------------------------------------------------------------------------
# JSON-RPC
# ---------------------------------------------------------------------------
class Server:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args, self.be = args, None

    def backend(self) -> Any:
        if self.be is None:
            a = self.args
            if a.hub:
                self.be = Remote(a.hub, a.token or os.environ.get("ATELIER_HUB_TOKEN", ""))
            else:
                self.be = Local(a.db)
        return self.be

    def handle(self, msg: Any) -> dict[str, Any] | None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return _err(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if method is None and ("result" in msg or "error" in msg):
            return None
        if not isinstance(method, str) or not isinstance(params, dict):
            return _err(mid, -32600, "Invalid Request") if "id" in msg else None
        if "id" not in msg:
            return None
        try:
            if method == "initialize":
                want = str(params.get("protocolVersion") or PROTO)
                return _ok(mid, {"protocolVersion": want if want in PROTOS else PROTO,
                                 "capabilities": {"tools": {"listChanged": False}},
                                 "serverInfo": {"name": "atelier", "title": "Atelier of Inquiry library", "version": _ver()},
                                 "instructions": "Read-only access to the user's Atelier research library. Search first, "
                                                 "then read_chunk or get_paper for detail; cite as [Paper #ID, p. N]."})
            if method == "ping":
                return _ok(mid, {})
            if method == "tools/list":
                return _ok(mid, {"tools": TOOLS})
            if method == "tools/call":
                name = params.get("name")
                if name not in _NAMES:
                    return _err(mid, -32602, f"Unknown tool: {name}")
                a = params.get("arguments") or {}
                if not isinstance(a, dict):
                    return _err(mid, -32602, "arguments must be an object")
                try:
                    res = call(self.backend(), name, a)
                except (ValueError, LookupError, RuntimeError, FileNotFoundError) as exc:
                    return _ok(mid, {"content": [{"type": "text", "text": f"error: {exc}"}], "isError": True})
                except Exception as exc:
                    log(traceback.format_exc())
                    return _ok(mid, {"content": [{"type": "text", "text": f"error: {exc}"}], "isError": True})
                txt = json.dumps(res, ensure_ascii=False, default=str)
                return _ok(mid, {"content": [{"type": "text", "text": txt}], "isError": False})
            if method in ("resources/list", "prompts/list"):
                return _ok(mid, {method.split("/")[0]: []})
            return _err(mid, -32601, f"Method not found: {method}")
        except Exception as exc:
            log(traceback.format_exc())
            return _err(mid, -32603, str(exc)[:300])


def _ok(mid: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _err(mid: Any, code: int, msg: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": msg}}


def _send(obj: Any) -> None:
    _OUT.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n")
    _OUT.flush()


def main() -> None:
    ap = argparse.ArgumentParser(description="Atelier library MCP server (stdio)")
    ap.add_argument("--db", help="Path to papers_db.sqlite (local mode; default: the app's library)")
    ap.add_argument("--hub", help="Use a running Atelier server instead, e.g. http://192.168.1.20:8765")
    ap.add_argument("--token", help="Hub token (or set ATELIER_HUB_TOKEN)")
    args = ap.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    srv = Server(args)
    log("ready", f"({'remote ' + args.hub if args.hub else 'local'})")
    for raw in sys.stdin.buffer:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            _send(_err(None, -32700, "Parse error"))
            continue
        if isinstance(msg, list):
            out = [r for r in (srv.handle(m) for m in msg) if r is not None]
            if out:
                _send(out)
            elif not msg:
                _send(_err(None, -32600, "Invalid Request"))
            continue
        r = srv.handle(msg)
        if r is not None:
            _send(r)


if __name__ == "__main__":
    main()
