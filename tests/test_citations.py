"""Citation graph: OpenAlex fetcher against a fake API, schema helpers, agent tool and HTTP route."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import db  # noqa: E402
import fetch_citations as fc  # noqa: E402

OA = "https://openalex.org/"
META = {
    "W1": {"id": OA + "W1", "doi": "https://doi.org/10.48550/arxiv.2101.00001", "display_name": "Paper One", "publication_year": 2021},
    "W2": {"id": OA + "W2", "doi": "https://doi.org/10.1000/b", "display_name": "Paper Two", "publication_year": 2019},
    "W3": {"id": OA + "W3", "doi": None, "display_name": "Paper Three", "publication_year": 2023},
    "W900": {"id": OA + "W900", "doi": "https://doi.org/10.9/x", "display_name": "Outside Ref", "publication_year": 2010},
    "W901": {"id": OA + "W901", "doi": None, "display_name": "Outside Citer", "publication_year": 2024},
}
REFS = {"W1": ["W2", "W900"], "W2": [], "W3": ["W1"]}
KEYS = {"doi:10.48550/arxiv.2101.00001": "W1", "doi:10.1000/b": "W2", "W3": "W3"}
CITED_BY = {"W1": [["W3"], ["W901"]], "W2": [["W1"]], "W3": [[]]}


class FakeOpenAlex:
    def __init__(self) -> None:
        self.urls: list[str] = []

    def __call__(self, url: str, timeout: float):
        self.urls.append(url)
        u = urllib.parse.urlsplit(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        path = urllib.parse.unquote(u.path)
        if path.startswith("/works/"):
            w = KEYS.get(path[len("/works/"):])
            if not w:
                return 404, b"", None
            return 200, json.dumps({**META[w], "referenced_works": [OA + r for r in REFS[w]]}).encode(), None
        f = q["filter"]
        if f.startswith("openalex:"):
            res = [META[i] for i in f[len("openalex:"):].split("|") if i in META]
            return 200, json.dumps({"results": res, "meta": {}}).encode(), None
        pages = CITED_BY[f[len("cites:"):]]
        i = 0 if q.get("cursor") == "*" else int(q["cursor"])
        nxt = str(i + 1) if i + 1 < len(pages) else None
        return 200, json.dumps({"results": [META[x] for x in pages[i]], "meta": {"next_cursor": nxt}}).encode(), None


def _client(fetch, **kw):
    return fc.Client(fetch, delay=0, sleep=lambda s: None, **kw)


class DBCase(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.path = Path(self.td.name) / "t.sqlite"
        db.init_db(self.path)
        self.conn = db.get_connection(self.path)
        now = db._now_iso()
        for pid, title, aid, doi, oa in ((1, "Paper One", "2101.00001v2", None, None), (2, "Paper Two", None, "https://doi.org/10.1000/B", None),
                                         (3, "Paper Three", None, None, OA + "W3"), (4, "No Ids", None, None, None)):
            self.conn.execute("INSERT INTO papers (id, title, arxiv_id, doi, openalex_id, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                              (pid, title, aid, doi, oa, now, now))
        self.conn.commit()

    def tearDown(self) -> None:
        self.conn.close()
        self.td.cleanup()

    def fetch_all(self, **kw):
        return fc.run(self.conn, _client(FakeOpenAlex()), log=lambda m: None, **kw)


class ClientTests(unittest.TestCase):
    def test_rate_limit_retry_and_errors(self):
        t = [0.0]
        slept: list[float] = []

        def sleep(s):
            slept.append(s)
            t[0] += s

        seq = [(200, b"{}", None), (200, b"{}", None), (429, b"", "7"), (200, b'{"ok":1}', None), (404, b"", None), (400, b"", None)]
        seen = []

        def fetch(url, timeout):
            seen.append((url, timeout))
            return seq.pop(0)

        cl = fc.Client(fetch, delay=1.0, timeout=9, sleep=sleep, clock=lambda: t[0], mailto="a@b.c")
        cl.get("/works/W1")
        cl.get("/works/W1")
        self.assertEqual(slept, [1.0])
        self.assertEqual(cl.get("/works", {"filter": "cites:W1"}), {"ok": 1})
        self.assertIn(7.0, slept)
        self.assertIsNone(cl.get("/works/W404"))
        with self.assertRaises(RuntimeError):
            cl.get("/works/bad")
        self.assertTrue(all(to == 9 for _, to in seen))
        self.assertIn("filter=cites:W1", seen[2][0])
        self.assertIn("mailto=a%40b.c", seen[0][0])

    def test_gives_up_after_retries(self):
        def boom(url, timeout):
            raise urllib.error.URLError("down")

        with self.assertRaises(RuntimeError):
            _client(boom, retries=2).get("/works/W1")

    def test_normalisers(self):
        self.assertEqual(fc.norm_oa("https://openalex.org/w123"), "W123")
        self.assertEqual(fc.norm_doi("https://doi.org/10.1/AbC"), "10.1/abc")
        self.assertEqual(fc.norm_doi("not a doi"), "")
        self.assertEqual(fc.arxiv_doi("2101.00001v3"), "10.48550/arxiv.2101.00001")


class FetchTests(DBCase):
    def test_edges_links_and_resume(self):
        counts = self.fetch_all()
        self.assertEqual((counts["ok"], counts["not_found"], counts["failed"]), (3, 0, 0))
        oa1 = self.conn.execute("SELECT openalex_id FROM papers WHERE id = 1").fetchone()[0]
        self.assertEqual(oa1, OA + "W1")
        c1 = db.get_citations(self.conn, 1)
        self.assertTrue(c1["fetched"])
        self.assertEqual([(x["paper_id"], x["title"]) for x in c1["cites"]], [(2, "Paper Two"), (None, "Outside Ref")])
        self.assertEqual([(x["paper_id"], x["title"]) for x in c1["cited_by"]], [(3, "Paper Three"), (None, "Outside Citer")])
        self.assertEqual(c1["cites"][1]["doi"], "10.9/x")
        c2 = db.get_citations(self.conn, 2)
        self.assertEqual([x["paper_id"] for x in c2["cited_by"]], [1])
        c3 = db.get_citations(self.conn, 3)
        self.assertEqual([x["paper_id"] for x in c3["cites"]], [1])
        self.assertEqual(db.get_citations(self.conn, 4)["cites"], [])

        fake = FakeOpenAlex()
        again = fc.run(self.conn, _client(fake), log=lambda m: None)
        self.assertEqual((again["ok"], fake.urls), (0, []))
        forced = fc.run(self.conn, _client(FakeOpenAlex()), force=True, ids=[2], log=lambda m: None)
        self.assertEqual(forced["ok"], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM citations WHERE paper_id = 2").fetchone()[0], 1)

    def test_not_found_and_failures_are_resumable(self):
        def fail(url, timeout):
            return 503, b"", None

        r = fc.run(self.conn, _client(fail, retries=0), log=lambda m: None)
        self.assertEqual(r["failed"], 3)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM citation_fetch_state").fetchone()[0], 0)
        KEYS_BACKUP = dict(KEYS)
        try:
            KEYS.pop("W3")
            r = self.fetch_all()
            self.assertEqual((r["ok"], r["not_found"]), (2, 1))
        finally:
            KEYS.update(KEYS_BACKUP)

    def test_static_export(self):
        self.fetch_all()
        ex = db.citations_export(self.conn, per_side=5)
        self.assertEqual(ex["1"]["c"][0], ["Paper Two", 2019, "10.1000/b", 2])
        self.assertEqual(len(ex["1"]["b"]), 2)
        self.assertIn("3", ex)


class ToolAndRouteTests(DBCase):
    def test_agent_tool(self):
        import atelier_tools

        r = atelier_tools.run(self.conn, "citations_for", {"paper": "1"})
        self.assertTrue(r["ok"])
        self.assertIn("no citation data", r["result"])
        self.fetch_all()
        r = atelier_tools.run(self.conn, "citations_for", {"paper": "Paper Two"})
        data = json.loads(r["result"])
        self.assertEqual(data["paper_id"], 2)
        self.assertEqual(data["cited_by"][0]["paper_id"], 1)
        self.assertIn("not found", atelier_tools.run(self.conn, "citations_for", {"paper": "zzz nothing"})["summary"])

    def test_http_route(self):
        import server

        self.fetch_all()
        real = db.get_connection
        with mock.patch.object(db, "get_connection", lambda *a, **k: real(self.path)):
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.PaperDBHandler)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            try:
                op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                base = f"http://127.0.0.1:{httpd.server_address[1]}"
                with op.open(base + "/api/papers/1/citations?limit=1", timeout=5) as r:
                    body = json.loads(r.read())
                self.assertEqual(len(body["cites"]), 1)
                self.assertEqual(body["cites"][0]["paper_id"], 2)
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    op.open(base + "/api/papers/999/citations", timeout=5)
                self.assertEqual(cm.exception.code, 404)
            finally:
                httpd.shutdown()
                httpd.server_close()


if __name__ == "__main__":
    unittest.main()
