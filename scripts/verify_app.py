"""End-to-end verification tests for database, FTS5 search, CLI, HTTP API, and PDFs."""

from __future__ import annotations

import argparse
import http.client
import json
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

import db  # noqa: E402
import server  # noqa: E402
import updater  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="End-to-end verification tests")
    parser.add_argument(
        "--alexandria",
        action="store_true",
        help="Assert post-ingestion Alexandria totals (>= 300 resources, >= 30 textbooks, all RAG-indexed)",
    )
    args = parser.parse_args()

    db.init_db()

    # 1. Verify database contents & FTS5 search
    with db.get_connection() as conn:
        stats = db.get_stats(conn)
        assert stats["total_papers"] >= 101, f"Expected >= 101 resources, got {stats['total_papers']}"
        assert stats["pdfs_downloaded"] >= 101, f"Expected >= 101 PDFs, got {stats['pdfs_downloaded']}"
        assert "by_type" in stats and "paper" in stats["by_type"] and "textbook" in stats["by_type"]
        assert stats["by_type"]["paper"] + stats["by_type"]["textbook"] == stats["total_papers"]
        assert "domains" in stats and len(stats["domains"]) >= 4
        if args.alexandria:
            assert stats["total_papers"] >= 300, f"Expected >= 300 Alexandria resources, got {stats['total_papers']}"
            assert stats["by_type"]["textbook"] >= 30, f"Expected >= 30 textbooks, got {stats['by_type']['textbook']}"
            assert len(stats["domains"]) >= 10, f"Expected >= 10 domains, got {len(stats['domains'])}"

        rag_hits = db.query_papers(conn, q="retrieval", domain="RAG")
        assert len(rag_hits) >= 10, f"Expected >= 10 RAG hits, got {len(rag_hits)}"

        local_hits = db.query_papers(conn, q="quantization", domain="Local AI")
        assert len(local_hits) >= 5, f"Expected >= 5 Local AI quantization hits, got {len(local_hits)}"

        plasma_hits = db.query_papers(conn, q="tokamak", domain="Plasma Physics")
        assert len(plasma_hits) >= 5, f"Expected >= 5 Plasma Physics tokamak hits, got {len(plasma_hits)}"

        bridge_hits = db.query_papers(conn, subtopic="On-Device & Private RAG")
        assert len(bridge_hits) >= 6, f"Expected >= 6 On-Device & Private RAG bridge hits, got {len(bridge_hits)}"

        # Check all local PDFs exist on disk and start with %PDF-
        all_papers = db.query_papers(conn)
        missing_pdfs = []
        for p in all_papers:
            if p["pdf_downloaded"]:
                pdf_path = ROOT_DIR / p["local_pdf_path"]
                if not pdf_path.is_file():
                    missing_pdfs.append(p["arxiv_id"])
                else:
                    with pdf_path.open("rb") as pf:
                        if pf.read(5) != b"%PDF-":
                            missing_pdfs.append(p["arxiv_id"])
        assert not missing_pdfs, f"Invalid/missing PDFs: {missing_pdfs}"

    # 2. Spin up server on ephemeral port and probe endpoints
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.PaperDBHandler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)

        def req(method: str, path: str, body: dict | None = None):
            headers = {}
            raw = None
            if body is not None:
                raw = json.dumps(body).encode("utf-8")
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=raw, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, dict(resp.getheaders()), data

        status, _, data = req("GET", "/")
        html = data.decode("utf-8")
        assert status == 200
        assert "portfolioView" in html
        assert "oilCanvas" in html
        assert "symbioteEdgeCanvas" in html
        assert "./art/wave_glitch.jpg" in html
        assert "resourceTypeFilter" in html
        assert "typeFilterPills" in html
        assert "stageFilterPills" in html
        assert "subtopicJumpBar" in html
        assert "collapseAllBtn" in html and "expandAllBtn" in html
        assert "graphLegend" in html
        assert "graphSearchInput" in html

        vercel_path = ROOT_DIR / "vercel.json"
        assert vercel_path.is_file(), "Missing vercel.json at repo root"
        vercel_cfg = json.loads(vercel_path.read_text(encoding="utf-8"))
        assert vercel_cfg.get("outputDirectory") == "site"
        assert vercel_cfg.get("cleanUrls") is True
        assert any(
            h.get("source") == "/knowledge_bundle.json.gz"
            and any(hdr.get("key") == "Content-Type" and hdr.get("value") == "application/gzip" for hdr in h.get("headers", []))
            for h in vercel_cfg.get("headers", [])
        ), "vercel.json must configure Content-Type: application/gzip for /knowledge_bundle.json.gz"

        for art_name in ("wave_glitch.jpg", "sakura_wave.jpg", "poster_koi.jpg", "icon-192.png", "atelier_icon.ico"):
            status, _, img_bytes = req("GET", f"/art/{art_name}")
            assert status == 200
            assert len(img_bytes) > 5000

        status, _, m_data = req("GET", "/manifest.json")
        assert status == 200
        assert "Atelier" in json.loads(m_data.decode("utf-8"))["name"]

        status, _, data = req("GET", "/api/portfolio")
        assert status == 200
        orig_pf = json.loads(data.decode("utf-8"))
        assert "name" in orig_pf and "projects" in orig_pf

        status, _, data = req("PUT", "/api/portfolio", {**orig_pf, "location": "Test City"})
        assert status == 200
        assert json.loads(data.decode("utf-8"))["location"] == "Test City"

        status, _, _ = req("PUT", "/api/portfolio", orig_pf)
        assert status == 200

        status, _, data = req("GET", "/api/stats")
        assert status == 200
        api_stats = json.loads(data.decode("utf-8"))
        assert api_stats["total_papers"] == stats["total_papers"]
        assert "by_type" in api_stats and "domains" in api_stats

        status, _, data = req("GET", "/api/papers?resource_type=paper")
        assert status == 200
        assert json.loads(data.decode("utf-8"))["count"] == stats["by_type"]["paper"]

        status, _, data = req("GET", "/api/papers?resource_type=textbook")
        assert status == 200
        assert json.loads(data.decode("utf-8"))["count"] == stats["by_type"]["textbook"]

        status, _, data = req("GET", "/api/papers?stage=1")
        assert status == 200
        stage1_payload = json.loads(data.decode("utf-8"))
        assert stage1_payload["count"] >= 10, f"Expected >= 10 Foundation (stage=1) entries, got {stage1_payload['count']}"
        assert all(p.get("learning_stage") == 1 for p in stage1_payload["papers"])

        status, _, data = req("GET", "/api/export?format=json&resource_type=paper")
        assert status == 200
        assert len(json.loads(data.decode("utf-8"))) == stats["by_type"]["paper"]

        status, _, data = req("GET", "/api/papers?sort=roadmap")
        assert status == 200
        roadmap_payload = json.loads(data.decode("utf-8"))
        assert roadmap_payload["count"] == stats["total_papers"]
        rm_papers = roadmap_payload["papers"]
        assert rm_papers[0]["roadmap_step"] == 1 and rm_papers[-1]["roadmap_step"] == stats["total_papers"]
        assert all(p.get("learning_stage") in (1, 2, 3, 4) and p.get("learning_label") for p in rm_papers)
        dom_indices = [db.domain_sort_key(p["domain"])[0] for p in rm_papers]
        assert dom_indices == sorted(dom_indices), "Roadmap sort must order domains in DOMAIN_ROADMAP_ORDER"
        stat_dom_indices = [db.domain_sort_key(d["domain"])[0] for d in api_stats["domains"]]
        assert stat_dom_indices == sorted(stat_dom_indices), "Stats domains must follow DOMAIN_ROADMAP_ORDER"

        status, _, data = req("GET", "/api/papers?q=GraphRAG")
        assert status == 200
        assert json.loads(data.decode("utf-8"))["count"] >= 3

        status, _, data = req("GET", "/api/export?format=bibtex&domain=Local%20AI")
        assert status == 200
        assert "@article{" in data.decode("utf-8")

        status, _, data = req("GET", "/api/export?format=csv")
        assert status == 200
        assert "arxiv_id,doi,title" in data.decode("utf-8")

        # Test PATCH round-trip and restore original state
        status, _, data = req("GET", "/api/papers/1")
        assert status == 200
        orig = json.loads(data.decode("utf-8"))

        status, _, data = req(
            "PATCH",
            "/api/papers/1",
            {"reading_status": "favorite", "rating": 5, "notes": "Test note"},
        )
        assert status == 200
        patched = json.loads(data.decode("utf-8"))
        assert patched["reading_status"] == "favorite"
        assert patched["rating"] == 5
        assert patched["notes"] == "Test note"

        status, _, _ = req(
            "PATCH",
            "/api/papers/1",
            {
                "reading_status": orig["reading_status"],
                "rating": orig["rating"],
                "notes": orig["notes"],
            },
        )
        assert status == 200

        # Test serving a downloaded local PDF + text extraction reader endpoint
        first_pdf_paper = next(p for p in all_papers if p["pdf_downloaded"])
        pdf_name = Path(first_pdf_paper["local_pdf_path"]).name
        status, headers, data = req("GET", f"/pdfs/{pdf_name}")
        assert status == 200
        assert "inline" in (headers.get("Content-Disposition") or "")
        assert data[:5] == b"%PDF-"

        status, _, data = req("GET", f"/api/papers/{first_pdf_paper['id']}/text")
        assert status == 200
        txt_payload = json.loads(data.decode("utf-8"))
        assert txt_payload["page_count"] >= 1
        assert len(txt_payload["pages"]) == txt_payload["page_count"]

        status, _, data = req("GET", f"/api/papers/{first_pdf_paper['id']}/highlights")
        assert status == 200
        hl_payload = json.loads(data.decode("utf-8"))
        assert hl_payload["total_pages"] >= 1

        status, _, data = req("GET", "/api/graph")
        assert status == 200
        graph_payload = json.loads(data.decode("utf-8"))
        assert len(graph_payload["nodes"]) == stats["total_papers"]
        assert len(graph_payload["edges"]) >= 10

        status, _, data = req("GET", "/api/rag/stats")
        assert status == 200
        rag_stats = json.loads(data.decode("utf-8"))
        assert rag_stats["indexed_papers"] >= 101
        if args.alexandria:
            assert rag_stats["indexed_papers"] == stats["total_papers"], (
                f"Expected all {stats['total_papers']} resources RAG-indexed, got {rag_stats['indexed_papers']}"
            )
        assert rag_stats["total_chunks"] > 1000

        status, _, data = req("GET", "/api/rag/search?q=quantization+kv+cache&top_k=5")
        assert status == 200
        rag_hits = json.loads(data.decode("utf-8"))
        assert rag_hits["count"] >= 1

        status, _, data = req(
            "POST",
            "/api/rag/ask",
            {"question": "How does KV-cache compression reduce memory?", "top_k": 4},
        )
        assert status == 200
        rag_ans = json.loads(data.decode("utf-8"))
        assert rag_ans["mode"] in ("ollama", "extractive")
        assert len(rag_ans["sources"]) >= 1

        status, _, data = req("GET", "/api/export?format=rss&public=true")
        assert status == 200
        rss_xml = data.decode("utf-8")
        assert "<rss" in rss_xml and "<item>" in rss_xml

        # Verify static build artifacts & zero placeholder markers in portfolio
        assert "[Sample Project]" not in json.dumps(orig_pf)
        site_html = Path(ROOT_DIR / "site" / "index.html").read_text(encoding="utf-8")
        assert "window.__STATIC_CHUNKS__" in site_html
        assert "static-public-mode" in site_html
        static_chunks = json.loads(
            Path(ROOT_DIR / "site" / "rag_chunks_static.json").read_text(encoding="utf-8")
        )
        assert len(static_chunks) >= 100

        # Verify Atelier status, memory CRUD, Markdown vault upload/search, and SSE chat
        status, _, data = req("GET", "/api/jarvis/status")
        assert status == 200
        j_st = json.loads(data.decode("utf-8"))
        assert "whisper_installed" in j_st and j_st["paper_chunks"] == rag_stats["total_chunks"]

        status, _, data = req("POST", "/api/jarvis/memory", {"content": "Test Atelier fact", "category": "fact"})
        assert status == 201
        mem_item = json.loads(data.decode("utf-8"))
        status, _, data = req("PATCH", f"/api/jarvis/memory/{mem_item['id']}", {"status": "done"})
        assert status == 200 and json.loads(data.decode("utf-8"))["status"] == "done"
        status, _, _ = req("DELETE", f"/api/jarvis/memory/{mem_item['id']}")
        assert status == 200

        with db.get_connection() as c_prep:
            c_prep.execute(
                "DELETE FROM vault_docs WHERE rel_path IN ('verify_note.md', '_VerifyTest.md', '_VerifyRenamed.md')"
            )
            c_prep.commit()

        status, _, data = req(
            "POST",
            "/api/jarvis/vault/upload",
            {"label": "verify", "files": [{"name": "verify_note.md", "content": "# Cryo Torus Note\nTokamak divertor heat flux mitigation via detached plasma test."}]},
        )
        assert status == 200
        assert json.loads(data.decode("utf-8"))["indexed_files"] == 1

        status, _, data = req("GET", "/api/jarvis/vault?q=divertor+heat+flux")
        assert status == 200
        v_payload = json.loads(data.decode("utf-8"))
        assert len(v_payload["hits"]) >= 1
        uploaded_doc_id = next(d["id"] for d in v_payload["docs"] if d["rel_path"] == "verify_note.md")

        # Test SSE chat streaming (closes cleanly on Connection: close)
        sse_conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
        sse_conn.request(
            "POST",
            "/api/jarvis/chat",
            body=json.dumps({"message": "divertor heat flux test"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        sse_resp = sse_conn.getresponse()
        assert sse_resp.status == 200
        sse_raw = sse_resp.read().decode("utf-8")
        sse_conn.close()
        assert "event: meta" in sse_raw and "event: token" in sse_raw and "event: done" in sse_raw
        assert "verify_note.md" in sse_raw

        # Test auto-updater & live asset signature endpoints
        status, _, data = req("GET", "/api/app/version")
        assert status == 200
        ver_payload = json.loads(data.decode("utf-8"))
        assert "commit" in ver_payload and len(ver_payload.get("ui_sig") or "") >= 8

        status, _, data = req("POST", "/api/app/update", {"apply": False})
        assert status == 200
        upd_payload = json.loads(data.decode("utf-8"))
        assert "status" in upd_payload

        # Verify equivocal website <-> app knowledge bundle & sync endpoint
        manifest_path = ROOT_DIR / "site" / "knowledge_manifest.json"
        bundle_path = ROOT_DIR / "site" / "knowledge_bundle.json.gz"
        assert manifest_path.is_file() and bundle_path.is_file()
        manifest_obj = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest_obj["paper_count"] == stats["total_papers"]
        assert manifest_obj["chunk_count"] == rag_stats["total_chunks"]
        status, _, data = req("GET", "/knowledge_manifest.json")
        assert status == 200
        status, _, data = req("GET", "/knowledge_bundle.json.gz")
        assert status == 200 and len(data) > 100_000
        local_sync = updater.sync_knowledge_from_website(local_site_dir=ROOT_DIR / "site", force=False)
        assert local_sync["paper_count"] == stats["total_papers"]
        assert local_sync["chunk_count"] == rag_stats["total_chunks"]

        # Test Obsidian-style vault tree, note save/read, wikilinks & backlinks, and combined graph
        status, _, data = req("GET", "/api/vault/tree")
        assert status == 200
        tree_payload = json.loads(data.decode("utf-8"))
        assert len(tree_payload["docs"]) >= 1
        assert "word_count" in tree_payload["docs"][0] and "tags" in tree_payload["docs"][0]

        # Test Companion Briefing & Unified Hybrid Search (papers + vault/margin notes)
        status, _, data = req("GET", "/api/companion/briefing")
        assert status == 200
        briefing = json.loads(data.decode("utf-8"))
        assert briefing["library"]["total_papers"] == stats["total_papers"]
        assert "unread_papers" in briefing["library"]
        assert "active_reminders" in briefing["memory"] and "active_facts" in briefing["memory"]
        assert "rel_path" in briefing["daily_note"] and "exists" in briefing["daily_note"] and "line_count" in briefing["daily_note"]
        assert "margin_highlights_count" in briefing
        assert "commit" in briefing["update"]

        status, _, data = req("GET", "/api/companion/search?q=quantization")
        assert status == 200
        c_search = json.loads(data.decode("utf-8"))
        assert c_search["query"] == "quantization"
        assert len(c_search["paper_hits"]) >= 1
        assert len(c_search["note_hits"]) >= 1

        status, _, data = req(
            "PUT",
            "/api/vault/note",
            {
                "rel_path": "_VerifyTest.md",
                "content": "# Verify Link Note\nSee [[Home]] and [[Paper #41]].\n",
            },
        )
        assert status == 200
        test_note = json.loads(data.decode("utf-8"))
        assert any(p["id"] == 41 for p in test_note["cited_papers"])
        assert "Home" in test_note["wikilinks"]

        status, _, data = req("GET", "/api/vault/note?title=Home")
        assert status == 200
        home_note = json.loads(data.decode("utf-8"))
        assert any(b["rel_path"] == "_VerifyTest.md" for b in home_note["backlinks"])

        status, _, data = req("GET", "/api/graph?include_vault=true")
        assert status == 200
        comb_graph = json.loads(data.decode("utf-8"))
        assert any(n.get("node_type") == "note" for n in comb_graph["nodes"])

        status, _, data = req(
            "POST",
            "/api/vault/rename",
            {"doc_id": test_note["id"], "rel_path": "_VerifyRenamed.md"},
        )
        assert status == 200
        renamed_note = json.loads(data.decode("utf-8"))
        assert renamed_note["rel_path"] == "_VerifyRenamed.md"

        req("DELETE", f"/api/jarvis/vault/{renamed_note['id']}")

        status, _, data = req(
            "POST",
            "/api/vault/daily/append",
            {"text": "Verify companion quick capture entry"},
        )
        assert status == 200
        daily_appended = json.loads(data.decode("utf-8"))
        assert daily_appended["rel_path"].startswith("Daily/")
        assert "Verify companion quick capture entry" in daily_appended["content"]
        req("DELETE", f"/api/jarvis/vault/{daily_appended['id']}")

        # Clean up test vault doc and test session
        req("DELETE", f"/api/jarvis/vault/{uploaded_doc_id}")
        with db.get_connection() as c_clean:
            c_clean.execute("DELETE FROM jarvis_sessions WHERE title LIKE 'divertor heat flux%'")
            c_clean.commit()

        conn.close()
        print(
            f"VERIFICATION PASSED: {stats['total_papers']} papers, "
            f"{stats['pdfs_downloaded']} valid local PDFs, "
            f"{rag_stats['total_chunks']} RAG chunks, {len(graph_payload['edges'])} graph edges, "
            f"RSS/BibTeX/CSV export + Web UI all verified."
        )
    finally:
        httpd.shutdown()


if __name__ == "__main__":
    main()
