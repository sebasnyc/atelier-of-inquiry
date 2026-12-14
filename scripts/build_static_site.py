"""Build standalone static website snapshot in site/index.html + JSON + RSS."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import shutil
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

import db  # noqa: E402

VOID_TAGS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
)


class _StudioMutationStripper(HTMLParser):
    """Record exact source spans of HTML elements carrying `.studio-mutation`."""

    def __init__(self, html: str) -> None:
        super().__init__(convert_charrefs=False)
        self.html = html
        self.line_starts: list[int] = []
        offset = 0
        for line in html.splitlines(keepends=True):
            self.line_starts.append(offset)
            offset += len(line)
        self.skip_depth = 0
        self.span_start = 0
        self.spans: list[tuple[int, int]] = []

    def _pos_to_idx(self, lineno: int, col: int) -> int:
        if lineno <= 0:
            return col
        idx = min(lineno - 1, len(self.line_starts) - 1)
        return self.line_starts[idx] + col

    @staticmethod
    def _has_studio_mutation(attrs: list[tuple[str, str | None]]) -> bool:
        for k, v in attrs:
            if k.lower() == "class" and v:
                return "studio-mutation" in v.split()
        return False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if self.skip_depth > 0:
            if t not in VOID_TAGS:
                self.skip_depth += 1
            return
        if self._has_studio_mutation(attrs):
            start_idx = self._pos_to_idx(*self.getpos())
            raw_tag = self.get_starttag_text() or ""
            if t in VOID_TAGS or raw_tag.rstrip().endswith("/>"):
                self.spans.append((start_idx, start_idx + len(raw_tag)))
            else:
                self.skip_depth = 1
                self.span_start = start_idx

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.skip_depth == 0 and self._has_studio_mutation(attrs):
            start_idx = self._pos_to_idx(*self.getpos())
            raw_tag = self.get_starttag_text() or ""
            self.spans.append((start_idx, start_idx + len(raw_tag)))

    def handle_endtag(self, tag: str) -> None:
        if self.skip_depth <= 0 or tag.lower() in VOID_TAGS:
            return
        self.skip_depth -= 1
        if self.skip_depth == 0:
            end_start = self._pos_to_idx(*self.getpos())
            close_gt = self.html.find(">", end_start)
            end_idx = (close_gt + 1) if close_gt != -1 else end_start
            self.spans.append((self.span_start, end_idx))


def strip_studio_mutations(html: str) -> str:
    """Remove all DOM elements carrying the `studio-mutation` class."""
    parser = _StudioMutationStripper(html)
    parser.feed(html)
    parser.close()
    if not parser.spans:
        return html
    out: list[str] = []
    cursor = 0
    for start, end in parser.spans:
        if start >= cursor:
            out.append(html[cursor:start])
            cursor = end
    out.append(html[cursor:])
    return "".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build static snapshot in site/")
    parser.add_argument(
        "--public",
        action="store_true",
        help="Strip private personal notes, ratings, and reading_status for public hosting",
    )
    args = parser.parse_args()

    db.init_db()
    with db.get_connection() as conn:
        papers = db.query_papers(conn)
        graph = db.get_concept_graph(conn)
        # Complete RAG corpus across all papers (compressed into knowledge_bundle.json.gz for 1:1 app equivalence)
        all_chunk_rows = conn.execute(
            """
            SELECT c.id AS chunk_id, c.paper_id, c.page_number, c.chunk_index, c.text,
                   p.title, p.domain, p.subtopic, p.resource_type, p.year, p.arxiv_id
            FROM paper_chunks c
            JOIN papers p ON p.id = c.paper_id
            ORDER BY c.paper_id ASC, c.chunk_index ASC
            """
        ).fetchall()
        full_chunks = [
            {
                "chunk_id": r["chunk_id"],
                "paper_id": r["paper_id"],
                "page_number": r["page_number"],
                "chunk_index": r["chunk_index"],
                "title": r["title"],
                "domain": r["domain"],
                "subtopic": r["subtopic"],
                "resource_type": r["resource_type"] or "paper",
                "year": r["year"],
                "arxiv_id": r["arxiv_id"],
                "text": r["text"] or "",
            }
            for r in all_chunk_rows
        ]
        # Compact representative excerpt set (<= 3 per paper) embedded inline for instant initial boot
        static_chunks = [
            {
                "chunk_id": c["chunk_id"],
                "paper_id": c["paper_id"],
                "page_number": c["page_number"],
                "title": c["title"],
                "domain": c["domain"],
                "subtopic": c["subtopic"],
                "resource_type": c["resource_type"],
                "year": c["year"],
                "arxiv_id": c["arxiv_id"],
                "text": c["text"][:540],
            }
            for c in full_chunks
            if c["chunk_index"] in (0, 2, 5)
        ]

    if args.public:
        for p in papers:
            p["notes"] = ""
            p["rating"] = None
            p["reading_status"] = "unread"

    portfolio_path = ROOT_DIR / "portfolio.json"
    portfolio = (
        json.loads(portfolio_path.read_text(encoding="utf-8"))
        if portfolio_path.is_file()
        else {}
    )

    site_dir = ROOT_DIR / "site"
    site_dir.mkdir(parents=True, exist_ok=True)
    art_src = ROOT_DIR / "static" / "art"
    if art_src.is_dir():
        art_dst = site_dir / "art"
        art_dst.mkdir(parents=True, exist_ok=True)
        for img_file in art_src.iterdir():
            if img_file.is_file():
                shutil.copy2(img_file, art_dst / img_file.name)
    manifest_src = ROOT_DIR / "static" / "manifest.json"
    if manifest_src.is_file():
        m_data = json.loads(manifest_src.read_text(encoding="utf-8"))
        m_data["name"] = "Atelier of Inquiry"
        m_data["start_url"] = "./#portfolio"
        if args.public:
            m_data["shortcuts"] = [
                {"name": "Research Archive", "short_name": "Archive", "url": "./#archive"},
                {"name": "Concept Map", "short_name": "Graph", "url": "./#graph"},
            ]
        (site_dir / "manifest.json").write_text(json.dumps(m_data, indent=2), encoding="utf-8")

    json_str = json.dumps(papers, ensure_ascii=False)
    portfolio_str = json.dumps(portfolio, ensure_ascii=False)
    graph_str = json.dumps(graph, ensure_ascii=False)
    chunks_str = json.dumps(static_chunks, ensure_ascii=False)

    (site_dir / "papers_data.json").write_text(
        json.dumps(papers, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (site_dir / "portfolio_data.json").write_text(
        json.dumps(portfolio, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (site_dir / "graph_data.json").write_text(
        json.dumps(graph, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (site_dir / "rag_chunks_static.json").write_text(
        chunks_str, encoding="utf-8"
    )
    (site_dir / "reading_list.xml").write_text(
        db.to_rss(papers), encoding="utf-8"
    )

    k_hash_src = json.dumps(
        {
            "papers": papers,
            "portfolio": portfolio,
            "chunk_count": len(full_chunks),
            "edge_count": len(graph.get("edges") or []),
        },
        sort_keys=True,
        ensure_ascii=False,
    ).encode("utf-8")
    knowledge_hash = hashlib.sha256(k_hash_src).hexdigest()[:16]
    built_at = db._now_iso()
    knowledge_bundle = {
        "schema_version": 1,
        "knowledge_hash": knowledge_hash,
        "built_at": built_at,
        "papers": papers,
        "portfolio": portfolio,
        "graph": graph,
        "chunks": full_chunks,
    }
    (site_dir / "knowledge_bundle.json.gz").write_bytes(
        gzip.compress(json.dumps(knowledge_bundle, ensure_ascii=False).encode("utf-8"), compresslevel=9)
    )
    knowledge_manifest = {
        "schema_version": 1,
        "knowledge_hash": knowledge_hash,
        "paper_count": len(papers),
        "chunk_count": len(full_chunks),
        "edge_count": len(graph.get("edges") or []),
        "built_at": built_at,
    }
    (site_dir / "knowledge_manifest.json").write_text(
        json.dumps(knowledge_manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    with db.get_connection() as conn:
        db.set_meta(conn, "website_knowledge_hash", knowledge_hash)
        db.set_meta(conn, "website_synced_at", built_at)
        db.set_meta(conn, "website_sync_source", "build_static_site")
        conn.commit()

    template = (ROOT_DIR / "static" / "index.html").read_text(encoding="utf-8")
    if args.public:
        template = strip_studio_mutations(template)
    safe_papers = json_str.replace("</script>", "<\\/script>")
    safe_portfolio = portfolio_str.replace("</script>", "<\\/script>")
    safe_graph = graph_str.replace("</script>", "<\\/script>")
    safe_chunks = chunks_str.replace("</script>", "<\\/script>")
    inject_tag = (
        f"<script>window.__STATIC_PAPERS__ = {safe_papers}; "
        f"window.__STATIC_PORTFOLIO__ = {safe_portfolio}; "
        f"window.__STATIC_GRAPH__ = {safe_graph}; "
        f"window.__STATIC_CHUNKS__ = {safe_chunks};</script>\n  <script>"
    )
    static_html = template.replace("  <script>", inject_tag, 1)
    (site_dir / "index.html").write_text(static_html, encoding="utf-8")
    (site_dir / ".nojekyll").write_text("", encoding="utf-8")
    mode_lbl = "public (private notes & studio UI stripped)" if args.public else "full"
    print(f"Built standalone static website at {site_dir / 'index.html'} ({len(papers)} papers, {mode_lbl}) + reading_list.xml + .nojekyll")


if __name__ == "__main__":
    main()
