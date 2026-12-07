"""Lightweight local HTTP server & API for the Local AI & RAG paper database."""

from __future__ import annotations

import argparse
import json
import mimetypes
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import db
import rag_engine

STATIC_DIR = db.ROOT_DIR / "static"
PORTFOLIO_PATH = db.ROOT_DIR / "portfolio.json"


class PaperDBHandler(BaseHTTPRequestHandler):
    server_version = "LocalAIRAGPapersDB/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        # Clean concise logging
        print(f"[server] {self.address_string()} - {format % args}")

    def _write_all(self, data: bytes) -> None:
        try:
            self.wfile.flush()
            self.connection.sendall(data)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self._write_all(body)

    def _send_text(
        self, text: str, content_type: str, filename: str | None = None, status: int = 200
    ) -> None:
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self._write_all(body)

    def _send_file(
        self, path: Path, content_type: str | None = None, inline_name: str | None = None
    ) -> None:
        if not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return
        ctype = content_type or mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if inline_name:
            self.send_header("Content-Disposition", f'inline; filename="{inline_name}"')
        self.end_headers()
        self._write_all(data)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/" or path == "/index.html":
            self._send_file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
            return

        if path.startswith("/art/"):
            rel_name = urllib.parse.unquote(path[len("/art/"):])
            safe_name = Path(rel_name).name
            if not safe_name or safe_name != rel_name:
                self.send_error(HTTPStatus.BAD_REQUEST, "Invalid art filename")
                return
            self._send_file(STATIC_DIR / "art" / safe_name)
            return

        if path.startswith("/pdfs/"):
            rel_name = urllib.parse.unquote(path[len("/pdfs/"):])
            safe_name = Path(rel_name).name
            if not safe_name or safe_name != rel_name:
                self.send_error(HTTPStatus.BAD_REQUEST, "Invalid PDF filename")
                return
            self._send_file(db.PAPERS_DIR / safe_name, "application/pdf", inline_name=safe_name)
            return

        if path == "/api/portfolio":
            if PORTFOLIO_PATH.is_file():
                data = json.loads(PORTFOLIO_PATH.read_text(encoding="utf-8"))
            else:
                data = {}
            self._send_json(data)
            return

        if path == "/api/stats":
            with db.get_connection() as conn:
                self._send_json(db.get_stats(conn))
            return

        if path == "/api/graph":
            with db.get_connection() as conn:
                self._send_json(db.get_concept_graph(conn))
            return

        if path == "/api/rag/stats":
            with db.get_connection() as conn:
                self._send_json(rag_engine.get_index_stats(conn))
            return

        if path == "/api/rag/search":
            q = qs.get("q", [""])[0]
            dom = qs.get("domain", [""])[0]
            top_k_raw = qs.get("top_k", ["12"])[0]
            top_k = int(top_k_raw) if top_k_raw.isdigit() else 12
            with db.get_connection() as conn:
                hits = rag_engine.hybrid_search(conn, q, top_k=min(top_k, 30), domain=dom)
            self._send_json({"query": q, "count": len(hits), "hits": hits})
            return

        if path == "/api/papers":
            year_val = None
            if qs.get("year", [""])[0].isdigit():
                year_val = int(qs["year"][0])
            has_pdf_raw = qs.get("has_pdf", [""])[0].lower()
            has_pdf = True if has_pdf_raw == "true" else (False if has_pdf_raw == "false" else None)
            with db.get_connection() as conn:
                papers = db.query_papers(
                    conn,
                    q=qs.get("q", [""])[0],
                    domain=qs.get("domain", [""])[0],
                    subtopic=qs.get("subtopic", [""])[0],
                    year=year_val,
                    status=qs.get("status", [""])[0],
                    tag=qs.get("tag", [""])[0],
                    has_pdf=has_pdf,
                    sort=qs.get("sort", ["year_desc"])[0],
                )
            self._send_json({"count": len(papers), "papers": papers})
            return

        m = re.match(r"^/api/papers/(\d+)$", path)
        if m:
            paper_id = int(m.group(1))
            with db.get_connection() as conn:
                paper = db.get_paper(conn, paper_id)
            if not paper:
                self._send_json({"error": "Not found"}, status=404)
                return
            self._send_json(paper)
            return

        m_txt = re.match(r"^/api/papers/(\d+)/text$", path)
        if m_txt:
            paper_id = int(m_txt.group(1))
            with db.get_connection() as conn:
                paper = db.get_paper(conn, paper_id)
            if not paper:
                self._send_json({"error": "Not found"}, status=404)
                return
            if not paper.get("pdf_downloaded") or not paper.get("local_pdf_path"):
                self._send_json({"error": "Local PDF not available"}, status=404)
                return
            pdf_path = db.ROOT_DIR / paper["local_pdf_path"]
            if not pdf_path.is_file():
                self._send_json({"error": "PDF file missing on disk"}, status=404)
                return
            try:
                from pypdf import PdfReader  # type: ignore

                reader = PdfReader(str(pdf_path))
                pages = []
                for idx, page in enumerate(reader.pages, start=1):
                    txt = page.extract_text() or ""
                    pages.append({"page": idx, "text": txt.strip()})
                self._send_json(
                    {
                        "paper_id": paper_id,
                        "page_count": len(pages),
                        "pages": pages,
                    }
                )
            except Exception as exc:
                self._send_json({"error": f"Failed to extract PDF text: {exc}"}, status=500)
            return

        m_hl = re.match(r"^/api/papers/(\d+)/highlights$", path)
        if m_hl:
            paper_id = int(m_hl.group(1))
            with db.get_connection() as conn:
                paper = db.get_paper(conn, paper_id)
            if not paper or not paper.get("pdf_downloaded") or not paper.get("local_pdf_path"):
                self._send_json({"error": "Local PDF not available"}, status=404)
                return
            pdf_path = db.ROOT_DIR / paper["local_pdf_path"]
            if not pdf_path.is_file():
                self._send_json({"error": "PDF missing on disk"}, status=404)
                return
            try:
                self._send_json(rag_engine.extract_paper_highlights(pdf_path))
            except Exception as exc:
                self._send_json({"error": f"Failed to extract highlights: {exc}"}, status=500)
            return

        if path == "/api/export":
            fmt = qs.get("format", ["json"])[0].lower()
            year_val = int(qs["year"][0]) if qs.get("year", [""])[0].isdigit() else None
            public_only = qs.get("public", [""])[0].lower() == "true"
            with db.get_connection() as conn:
                papers = db.query_papers(
                    conn,
                    q=qs.get("q", [""])[0],
                    domain=qs.get("domain", [""])[0],
                    subtopic=qs.get("subtopic", [""])[0],
                    year=year_val,
                    status=qs.get("status", [""])[0],
                    tag=qs.get("tag", [""])[0],
                )
            if public_only:
                for p in papers:
                    p["notes"] = ""
                    p["rating"] = None
                    p["reading_status"] = "unread"
            if fmt == "bibtex":
                self._send_text(
                    db.to_bibtex(papers),
                    "application/x-bibtex; charset=utf-8",
                    filename="local_ai_rag_papers.bib",
                )
            elif fmt == "csv":
                self._send_text(
                    db.to_csv(papers),
                    "text/csv; charset=utf-8",
                    filename="local_ai_rag_papers.csv",
                )
            elif fmt == "rss":
                self._send_text(
                    db.to_rss(papers),
                    "application/rss+xml; charset=utf-8",
                    filename="reading_list.xml",
                )
            else:
                self._send_text(
                    json.dumps(papers, indent=2, ensure_ascii=False),
                    "application/json; charset=utf-8",
                    filename="local_ai_rag_papers.json",
                )
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Endpoint not found")

    def do_PATCH(self) -> None:
        m = re.match(r"^/api/papers/(\d+)$", self.path)
        if not m:
            self._send_json({"error": "Not found"}, status=404)
            return
        paper_id = int(m.group(1))
        try:
            body = self._read_json_body()
        except json.JSONDecodeError:
            self._send_json({"error": "Invalid JSON"}, status=400)
            return

        rating_arg: Any = ...
        if "rating" in body:
            r = body["rating"]
            if r is None or r == "":
                rating_arg = None
            elif isinstance(r, int) and 1 <= r <= 5:
                rating_arg = r
            else:
                self._send_json({"error": "rating must be 1..5 or null"}, status=400)
                return

        status_arg = body.get("reading_status")
        if status_arg is not None and status_arg not in ("unread", "reading", "read", "favorite"):
            self._send_json({"error": "Invalid reading_status"}, status=400)
            return

        with db.get_connection() as conn:
            updated = db.update_paper_user_fields(
                conn,
                paper_id,
                reading_status=status_arg,
                rating=rating_arg,
                notes=body.get("notes"),
                tags=body.get("tags"),
            )
        if not updated:
            self._send_json({"error": "Paper not found"}, status=404)
            return
        self._send_json(updated)

    def do_POST(self) -> None:
        try:
            body = self._read_json_body()
        except json.JSONDecodeError:
            self._send_json({"error": "Invalid JSON"}, status=400)
            return

        if self.path == "/api/rag/ask":
            question = (body.get("question") or "").strip()
            if not question:
                self._send_json({"error": "question is required"}, status=400)
                return
            with db.get_connection() as conn:
                ans = rag_engine.ask_library(
                    conn,
                    question,
                    top_k=int(body.get("top_k", 6)),
                    domain=body.get("domain", ""),
                    ollama_model=body.get("ollama_model", "llama3.2"),
                    ollama_url=body.get("ollama_url", "http://127.0.0.1:11434"),
                )
            self._send_json(ans)
            return

        if self.path == "/api/rag/index":
            with db.get_connection() as conn:
                res = rag_engine.index_all_papers(conn, force=bool(body.get("force", False)))
                stats = rag_engine.get_index_stats(conn)
            self._send_json({**res, **stats})
            return

        if self.path == "/api/papers/arxiv":
            raw_id = (body.get("arxiv_id") or "").strip()
            m_id = re.search(r"([a-z-]+/\d{7}|\d{4}\.\d{4,5})", raw_id)
            if not m_id:
                self._send_json({"error": "Provide a valid arXiv ID or URL (e.g. 2404.16130)"}, status=400)
                return
            arxiv_id = m_id.group(1)
            try:
                api_url = f"https://export.arxiv.org/api/query?id_list={arxiv_id}"
                req = urllib.request.Request(api_url, headers={"User-Agent": "AtelierOfInquiry/1.0"})
                with urllib.request.urlopen(req, timeout=25) as resp:
                    root = ET.fromstring(resp.read())
                ns = {"atom": "http://www.w3.org/2005/Atom"}
                entry = root.find("atom:entry", ns)
                if entry is None:
                    self._send_json({"error": f"arXiv entry not found: {arxiv_id}"}, status=404)
                    return
                title = " ".join((entry.findtext("atom:title", "", ns) or "").split())
                summary = " ".join((entry.findtext("atom:summary", "", ns) or "").split())
                published = (entry.findtext("atom:published", "", ns) or "")[:10]
                authors = [
                    a.findtext("atom:name", "", ns)
                    for a in entry.findall("atom:author", ns)
                    if a.findtext("atom:name", "", ns)
                ]
                cat_el = entry.find("{http://arxiv.org/schemas/atom}primary_category")
                primary_cat = cat_el.attrib.get("term", "") if cat_el is not None else ""
                pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"
                local_pdf_path = ""
                pdf_downloaded = False
                pdf_size = None

                db.PAPERS_DIR.mkdir(parents=True, exist_ok=True)
                safe_name = arxiv_id.replace("/", "_") + ".pdf"
                out_pdf = db.PAPERS_DIR / safe_name
                pdf_req = urllib.request.Request(pdf_url, headers={"User-Agent": "AtelierOfInquiry/1.0"})
                with urllib.request.urlopen(pdf_req, timeout=45) as pdf_resp:
                    pdf_bytes = pdf_resp.read()
                if pdf_bytes[:5] == b"%PDF-":
                    out_pdf.write_bytes(pdf_bytes)
                    local_pdf_path = f"papers/{safe_name}"
                    pdf_downloaded = True
                    pdf_size = len(pdf_bytes)

                record = {
                    "arxiv_id": arxiv_id,
                    "title": title,
                    "authors": authors,
                    "published_date": published,
                    "primary_category": primary_cat,
                    "domain": body.get("domain") or "RAG",
                    "subtopic": body.get("subtopic") or "",
                    "abstract": summary,
                    "key_takeaway": summary[:230].rstrip() + ("..." if len(summary) > 230 else ""),
                    "abs_url": f"https://arxiv.org/abs/{arxiv_id}",
                    "pdf_url": pdf_url,
                    "local_pdf_path": local_pdf_path,
                    "pdf_downloaded": pdf_downloaded,
                    "pdf_size_bytes": pdf_size,
                    "tags": body.get("tags") or [],
                }
                with db.get_connection() as conn:
                    pid = db.upsert_paper(conn, record)
                    conn.commit()
                    if pdf_downloaded:
                        rag_engine.index_paper(conn, pid)
                        conn.commit()
                    paper = db.get_paper(conn, pid)
                self._send_json(paper, status=201)
            except Exception as exc:
                self._send_json({"error": f"Failed to fetch arXiv paper: {exc}"}, status=502)
            return

        if self.path != "/api/papers":
            self._send_json({"error": "Not found"}, status=404)
            return

        title = (body.get("title") or "").strip()
        if not title:
            self._send_json({"error": "title is required"}, status=400)
            return

        with db.get_connection() as conn:
            paper_id = db.upsert_paper(conn, body)
            conn.commit()
            paper = db.get_paper(conn, paper_id)
        self._send_json(paper, status=201)

    def do_PUT(self) -> None:
        if self.path != "/api/portfolio":
            self._send_json({"error": "Not found"}, status=404)
            return
        try:
            body = self._read_json_body()
        except json.JSONDecodeError:
            self._send_json({"error": "Invalid JSON"}, status=400)
            return
        if not isinstance(body, dict):
            self._send_json({"error": "Expected JSON object"}, status=400)
            return
        PORTFOLIO_PATH.write_text(
            json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        self._send_json(body)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Local AI & RAG Paper Database Web UI")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    db.init_db()
    server = ThreadingHTTPServer((args.host, args.port), PaperDBHandler)
    print(f"Serving Local AI & RAG Paper Database at http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server.")
        server.shutdown()


if __name__ == "__main__":
    main()
