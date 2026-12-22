"""Build standalone static website snapshot in site/index.html + JSON + RSS.

The full knowledge bundle (site/knowledge_bundle.json.gz) and its search shards (site/search/) are build outputs and are
gitignored. --publish-bundle uploads the bundle to the rolling "knowledge-bundle" GitHub release, where the Pages
workflow picks it up and shards it at deploy time (scripts/shard_bundle.py).
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import html as html_lib
import json
import re
import shutil
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

import db  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shard_bundle  # noqa: E402

BUNDLE_RELEASE_TAG = "knowledge-bundle"

VOID_TAGS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
)
SKIP_PUBLIC_ART = frozenset({
    "atelier_icon.ico", "atelier_logo.png", "atelier_brand_source.jpg",
    "atelier_girl.png", "atelier_girl_cafe.png", "atelier_girl_koi.png",
    "atelier_girl_lounge.png", "atelier_girl_nocturne.png",
    "atelier_girl_scholar.png", "atelier_girl_solarcore.png", "atelier_girl_trench.png",
})
_META_DESC_RE = re.compile(r'<meta\s+name="description"\s+content="[^"]*"\s*/?>', re.IGNORECASE)
_OG_DESC_RE = re.compile(r'<meta\s+property="og:description"\s+content="[^"]*"\s*/?>', re.IGNORECASE)
_RSS_DESC_RE = re.compile(r"<description>[^<]*</description>")


def _dump_compact(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _rewrite_static_seo_meta(
    html_text: str,
    *,
    total_count: int,
    textbook_count: int,
    paper_count: int,
    domain_count: int,
    chunk_count: int,
) -> str:
    """Replace stale static SEO description tags with current catalog counts."""
    desc = html_lib.escape(
        (
            f"Atelier of Inquiry (@sebasnyc) — public offline-first research library of "
            f"{textbook_count} open textbooks and {paper_count} papers across {domain_count} technical disciplines."
        ),
        quote=True,
    )
    og_desc = html_lib.escape(
        (
            f"Public {total_count}-resource research database ({textbook_count} open textbooks, "
            f"{paper_count} papers, {chunk_count:,} indexed chunks) with hybrid search, concept universe, and PDF reader."
        ),
        quote=True,
    )
    html_text = _META_DESC_RE.sub(f'<meta name="description" content="{desc}" />', html_text, count=1)
    html_text = _OG_DESC_RE.sub(f'<meta property="og:description" content="{og_desc}" />', html_text, count=1)
    return html_text


def _sync_art_dir(art_src: Path, art_dst: Path) -> None:
    """Copy web art assets into site/art/ only when changed and drop desktop-only files."""
    if not art_src.is_dir():
        return
    art_dst.mkdir(parents=True, exist_ok=True)
    for stale_name in SKIP_PUBLIC_ART:
        stale_file = art_dst / stale_name
        if stale_file.is_file():
            stale_file.unlink()
    for img_file in art_src.iterdir():
        if not img_file.is_file() or img_file.name in SKIP_PUBLIC_ART:
            continue
        dst_file = art_dst / img_file.name
        src_stat = img_file.stat()
        if dst_file.is_file():
            dst_stat = dst_file.stat()
            if dst_stat.st_size == src_stat.st_size and int(dst_stat.st_mtime) == int(src_stat.st_mtime):
                continue
        shutil.copy2(img_file, dst_file)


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
    parser.add_argument("--no-license-filter", action="store_true",
                        help="Show full text for every license (default: abstract only unless CC-BY/CC-BY-SA/CC0)")
    parser.add_argument("--publish-bundle", action="store_true",
                        help=f"Upload the bundle to the '{BUNDLE_RELEASE_TAG}' GitHub release for the Pages deploy (needs gh)")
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
        citations = db.citations_export(conn)
        # Compact representative excerpt set (<= 2 per resource) embedded inline for fast initial boot;
        # papers without an open license (see shard_bundle.full_text_allowed) contribute their abstract only
        tier1_src, _ = shard_bundle.public_chunks(papers, full_chunks, license_filter=not args.no_license_filter)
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
                "text": c["text"][:320],
            }
            for c in tier1_src
            if c["chunk_index"] in (0, 2)
        ]

    if args.public:
        for p in papers:
            p["notes"] = ""
            p["rating"] = None
            p["reading_status"] = "unread"

    total_count = len(papers)
    textbook_count = sum(1 for p in papers if (p.get("resource_type") or "paper") == "textbook")
    paper_count = total_count - textbook_count
    domain_count = len({p.get("domain") for p in papers if p.get("domain")})

    portfolio_path = ROOT_DIR / "portfolio.json"
    portfolio = (
        json.loads(portfolio_path.read_text(encoding="utf-8"))
        if portfolio_path.is_file()
        else {}
    )

    site_dir = ROOT_DIR / "site"
    site_dir.mkdir(parents=True, exist_ok=True)
    _sync_art_dir(ROOT_DIR / "static" / "art", site_dir / "art")
    shutil.copytree(ROOT_DIR / "static" / "vendor", site_dir / "vendor", dirs_exist_ok=True)
    for shared_asset in ("atelier_theme.css", "atelier_theme.js", "atelier_nebula.js"):
        src_asset = ROOT_DIR / "static" / shared_asset
        if src_asset.is_file():
            shutil.copy2(src_asset, site_dir / shared_asset)

    manifest_src = ROOT_DIR / "static" / "manifest.json"
    if manifest_src.is_file():
        m_data = json.loads(manifest_src.read_text(encoding="utf-8"))
        m_data["name"] = "Atelier of Inquiry"
        m_data["short_name"] = "Atelier"
        m_data["start_url"] = "./#portfolio"
        if args.public:
            m_data["description"] = (
                f"Systems engineering portfolio and offline archive of {textbook_count} open textbooks "
                f"and {paper_count} papers across {domain_count} disciplines."
            )
            m_data["shortcuts"] = [
                {"name": "Research Archive", "short_name": "Archive", "url": "./#archive"},
                {"name": "Concept Map", "short_name": "Graph", "url": "./#graph"},
            ]
        (site_dir / "manifest.json").write_text(json.dumps(m_data, indent=2), encoding="utf-8")

    json_str = _dump_compact(papers)
    portfolio_str = _dump_compact(portfolio)
    graph_str = _dump_compact(graph)
    chunks_str = _dump_compact(static_chunks)

    (site_dir / "papers_data.json").write_text(json_str, encoding="utf-8")
    (site_dir / "portfolio_data.json").write_text(
        json.dumps(portfolio, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (site_dir / "graph_data.json").write_text(graph_str, encoding="utf-8")
    (site_dir / "rag_chunks_static.json").write_text(chunks_str, encoding="utf-8")
    rss_xml = db.to_rss(papers)
    rss_desc = html_lib.escape(
        f"Open textbooks and research papers across {domain_count} engineering, AI, cybersecurity, and plasma physics disciplines ({total_count} resources)."
    )
    rss_xml = _RSS_DESC_RE.sub(f"<description>{rss_desc}</description>", rss_xml, count=1)
    (site_dir / "reading_list.xml").write_text(rss_xml, encoding="utf-8")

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
        "citations": citations,
    }
    (site_dir / "knowledge_bundle.json.gz").write_bytes(
        gzip.compress(_dump_compact(knowledge_bundle).encode("utf-8"), compresslevel=6)
    )
    shard_info = shard_bundle.write_shards(
        knowledge_bundle, site_dir / "search", license_filter=not args.no_license_filter
    )
    knowledge_manifest = {
        "schema_version": 1,
        "knowledge_hash": knowledge_hash,
        "paper_count": total_count,
        "textbook_count": textbook_count,
        "domain_count": domain_count,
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
    template = _rewrite_static_seo_meta(
        template,
        total_count=total_count,
        textbook_count=textbook_count,
        paper_count=paper_count,
        domain_count=domain_count,
        chunk_count=len(full_chunks),
    )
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
    agent_id = ""
    try:
        sys.path.insert(0, str(ROOT_DIR))
        import atelier_brain
        st = atelier_brain.load_settings()
        if st.get("fish_agent_on_site") and st.get("fish_agent_id"):
            agent_id = str(st["fish_agent_id"])
    except Exception:
        pass
    inject_tag = inject_tag.replace("</script>\n  <script>", f"window.__FISH_PUBLIC_AGENT__ = {json.dumps(agent_id)};</script>\n  <script>", 1)
    static_html = template.replace("  <script>", inject_tag, 1)
    (site_dir / "index.html").write_text(static_html, encoding="utf-8")
    (site_dir / ".nojekyll").write_text("", encoding="utf-8")
    # --- r2-library: public research notebook (only notes/annotations marked #public / public: true) ---
    try:
        import atelier_notebook

        with db.get_connection() as nb_conn:
            n_pub = atelier_notebook.write_site(nb_conn, site_dir)
        print(f"Public notebook: {n_pub} entr{'y' if n_pub == 1 else 'ies'} -> {site_dir / 'notebook.html'}")
    except Exception as exc:  # noqa: BLE001
        print(f"Public notebook skipped: {exc}")
    mode_lbl = "public (private notes & studio UI stripped)" if args.public else "full"
    print(
        f"Built standalone static website at {site_dir / 'index.html'} "
        f"({total_count} resources: {textbook_count} textbooks, {paper_count} papers, {mode_lbl}) "
        f"+ reading_list.xml + .nojekyll + {shard_info['shards']} search shards"
    )
    if args.publish_bundle:
        publish_bundle(site_dir)


def publish_bundle(site_dir: Path) -> None:
    """Replace the bundle asset on the rolling prerelease (prerelease so /releases/latest never points at it)."""
    gh = shutil.which("gh")
    if not gh:
        raise SystemExit("gh CLI not found; install it or upload site/knowledge_bundle.json.gz to the release by hand")
    files = [str(site_dir / "knowledge_bundle.json.gz"), str(site_dir / "knowledge_manifest.json")]
    view = subprocess.run([gh, "release", "view", BUNDLE_RELEASE_TAG], cwd=ROOT_DIR, capture_output=True, text=True)
    if view.returncode != 0:
        subprocess.run(
            [gh, "release", "create", BUNDLE_RELEASE_TAG, "--prerelease", "--latest=false",
             "--title", "Atelier knowledge bundle", "--notes", "Search bundle used by the Pages deploy. Replaced on every build."],
            cwd=ROOT_DIR, check=True,
        )
    subprocess.run([gh, "release", "upload", BUNDLE_RELEASE_TAG, *files, "--clobber"], cwd=ROOT_DIR, check=True)
    print(f"Uploaded bundle to release '{BUNDLE_RELEASE_TAG}'. Commit site/knowledge_manifest.json and push to deploy.")


if __name__ == "__main__":
    main()
