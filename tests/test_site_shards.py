"""Sharded website search index built from a fake knowledge bundle."""

from __future__ import annotations

import gzip
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import shard_bundle as sb  # noqa: E402


def _paper(pid, dom, lic, abstract="An abstract."):
    return {"id": pid, "title": f"Paper {pid}", "domain": dom, "subtopic": "s", "resource_type": "paper",
            "year": 2020, "arxiv_id": f"2001.0000{pid}", "license": lic, "abstract": abstract}


def _chunks(pid, dom, n, size=100):
    return [{"chunk_id": pid * 100 + i, "paper_id": pid, "page_number": i + 1, "chunk_index": i, "title": f"Paper {pid}",
             "domain": dom, "subtopic": "s", "resource_type": "paper", "year": 2020, "arxiv_id": f"2001.0000{pid}",
             "text": f"p{pid} c{i} " + "x" * size} for i in range(n)]


def _bundle():
    papers = [_paper(1, "Plasma", "CC-BY-4.0"), _paper(2, "Plasma", "arXiv-nonexclusive"),
              _paper(3, "RAG", "CC-BY-SA-4.0;no-ai-training"), _paper(4, "RAG", "unknown", abstract=""),
              _paper(5, "RAG", "CC0-1.0")]
    chunks = _chunks(1, "Plasma", 5) + _chunks(2, "Plasma", 4) + _chunks(3, "RAG", 3) + _chunks(4, "RAG", 2) + _chunks(5, "RAG", 2)
    return {"knowledge_hash": "abc123", "built_at": "2026-12-15T00:00:00+00:00", "papers": papers, "chunks": chunks,
            "graph": {"edges": [1, 2]}, "citations": {"1": {"c": [["T", 2019, "", 5]], "b": []}}}


class LicenseTests(unittest.TestCase):
    def test_open_labels(self):
        for lab in ("CC-BY-4.0", "CC-BY", "CC-BY-SA-3.0", "CC0-1.0", "CC-BY-4.0;no-ai-training", "public-domain"):
            self.assertTrue(sb.full_text_allowed(lab), lab)
        for lab in ("CC-BY-NC-4.0", "CC-BY-ND-4.0", "CC-BY-NC-SA-4.0", "arXiv-nonexclusive", "unknown", "", None, "MIT"):
            self.assertFalse(sb.full_text_allowed(lab), lab)

    def test_public_chunks_swaps_restricted_text_for_abstract(self):
        b = _bundle()
        out, restricted = sb.public_chunks(b["papers"], b["chunks"])
        self.assertEqual(restricted, {2, 4})
        by = {}
        for c in out:
            by.setdefault(c["paper_id"], []).append(c)
        self.assertEqual(len(by[1]), 5)
        self.assertEqual([c["text"] for c in by[2]], ["An abstract."])
        self.assertNotIn(4, by)  # no abstract -> nothing public
        full, none = sb.public_chunks(b["papers"], b["chunks"], license_filter=False)
        self.assertEqual(len(full), len(b["chunks"]))
        self.assertEqual(none, set())


class ShardTests(unittest.TestCase):
    def test_shards_by_domain_and_size(self):
        idx, shards = sb.build_shards(_bundle(), target_chars=500)
        self.assertEqual(idx["knowledge_hash"], "abc123")
        self.assertEqual(idx["abstract_only_papers"], 1)
        self.assertEqual(len(idx["shards"]), len(shards))
        seen = set()
        for meta, sh in zip(idx["shards"], shards):
            self.assertEqual(len(meta["d"]), 1)
            self.assertEqual(sorted(meta["p"]), sorted(int(k) for k in sh["papers"]))
            self.assertEqual(meta["n"], len(sh["chunks"]))
            for row in sh["chunks"]:
                self.assertEqual(len(row), 5)
                self.assertIn(str(row[1]), sh["papers"])
            self.assertTrue(seen.isdisjoint(meta["p"]))  # every paper lives in exactly one shard
            seen |= set(meta["p"])
        self.assertEqual(seen, {1, 2, 3, 5})
        self.assertGreater(len(shards), 2)  # 500-char target splits papers apart
        restricted = [sh["papers"]["2"] for sh in shards if "2" in sh["papers"]][0]
        self.assertEqual(restricted[6], "arXiv-nonexclusive")
        self.assertEqual(sum(m["n"] for m in idx["shards"]), idx["chunk_count"])

    def test_write_shards_and_manifest(self):
        b = _bundle()
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "search"
            out.mkdir()
            (out / "shard-999.json").write_text("stale")
            r = sb.write_shards(b, out)
            self.assertFalse((out / "shard-999.json").exists())
            idx = json.loads((out / "index.json").read_text())
            self.assertEqual(len(idx["shards"]), r["shards"])
            for meta in idx["shards"]:
                data = (out / meta["f"]).read_bytes()
                self.assertEqual(meta["bytes"], len(data))
                json.loads(data)
            self.assertEqual(json.loads((out / "citations.json").read_text()), b["citations"])
            gz = Path(td) / "b.json.gz"
            gz.write_bytes(gzip.compress(json.dumps(b).encode()))
            self.assertEqual(sb.load_bundle(gz)["knowledge_hash"], "abc123")
        m = sb.manifest_from_bundle(b)
        self.assertEqual((m["paper_count"], m["chunk_count"], m["domain_count"], m["edge_count"]), (5, 16, 2, 2))


class RepoWiringTests(unittest.TestCase):
    def test_bundle_not_tracked_and_built_at_deploy(self):
        gi = (ROOT / ".gitignore").read_text()
        self.assertIn("site/knowledge_bundle.json.gz", gi)
        self.assertIn("site/search/", gi)
        wf = (ROOT / ".github" / "workflows" / "pages.yml").read_text()
        self.assertIn("scripts/shard_bundle.py", wf)
        self.assertIn("knowledge-bundle", wf)

    def test_site_js_uses_shards(self):
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        for needle in ('SEARCH_BASE + "index.json"', "function loadShard(", "paperCitationsMount", "/citations?limit="):
            self.assertIn(needle, html)


if __name__ == "__main__":
    unittest.main()
