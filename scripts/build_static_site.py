"""Build standalone static website snapshot in site/index.html + JSON + RSS."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

import db  # noqa: E402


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
        # Export up to 3 representative dense page chunks per paper (~300 chunks) for client-side static RAG
        chunk_rows = conn.execute(
            """
            SELECT c.id AS chunk_id, c.paper_id, c.page_number, c.text,
                   p.title, p.domain, p.subtopic, p.year, p.arxiv_id
            FROM paper_chunks c
            JOIN papers p ON p.id = c.paper_id
            WHERE c.chunk_index IN (0, 2, 5)
            ORDER BY c.paper_id ASC, c.chunk_index ASC
            """
        ).fetchall()
        static_chunks = [
            {
                "chunk_id": r["chunk_id"],
                "paper_id": r["paper_id"],
                "page_number": r["page_number"],
                "title": r["title"],
                "domain": r["domain"],
                "subtopic": r["subtopic"],
                "year": r["year"],
                "arxiv_id": r["arxiv_id"],
                "text": (r["text"] or "")[:540],
            }
            for r in chunk_rows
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

    template = (ROOT_DIR / "static" / "index.html").read_text(encoding="utf-8")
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
    mode_lbl = "public (private notes stripped)" if args.public else "full"
    print(f"Built standalone static website at {site_dir / 'index.html'} ({len(papers)} papers, {mode_lbl}) + reading_list.xml")


if __name__ == "__main__":
    main()
