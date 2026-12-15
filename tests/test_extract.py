import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

os.environ["ATELIER_EMBED_ON_INDEX"] = "0"

import atelier_extract as ax  # noqa: E402
import db  # noqa: E402
from tests._pdfgen import make_pdf  # noqa: E402

BODY = ("The plasma confinement time depends on the magnetic field strength and the density of the "
        "electrons in the core region of the device.")


def paper_pages() -> list[list[str]]:
    pages = []
    for i in range(1, 6):
        ls = ["Journal of Fusion Tests 2026"]
        if i == 1:
            ls += ["Abstract", "We study confinement in a small toroidal experi-",
                   "ment and report scaling laws for the energy time."]
        if i == 2:
            ls += ["1 Introduction"]
        if i == 4:
            ls += ["2 Methods", "2.1 Diagnostics"]
        ls += [f"{BODY[:-1]} in run {i}{k}." for k in range(6)]
        ls.append(str(i))
        pages.append(ls)
    return pages


class Cleanup(unittest.TestCase):
    def test_dehyphenate(self):
        self.assertEqual(ax.dehyphenate(["a toroidal experi-", "ment works"]), "a toroidal experiment works")
        self.assertEqual(ax.dehyphenate(["the X-", "Ray tube"]), "the X- Ray tube")
        self.assertEqual(ax.dehyphenate(["eﬃcient ﬁelds".translate(ax._LIG)]), "efficient fields")

    def test_running_headers_and_page_numbers(self):
        pages = [["Phys. Rev. E 104, 2021", f"body {i} text"] + ["more"] * 3 + [f"Page {i} of 5"] for i in range(5)]
        pages[2].insert(0, f"{12} Chapter 1 Kinematics")
        out = ax.strip_running(pages)
        for ls in out:
            self.assertNotIn("Phys. Rev. E 104, 2021", ls)
            self.assertFalse(any(x.startswith("Page ") for x in ls))
            self.assertTrue(any(x.startswith("body") for x in ls))

    def test_heading_guess(self):
        self.assertEqual(ax.guess_heading("3.2 Faraday's Law", 90)[0], 2)
        self.assertEqual(ax.guess_heading("Chapter 4 Waves", 90), (1, "Chapter 4 Waves"))
        self.assertEqual(ax.guess_heading("References", 90)[0], 1)
        self.assertIsNone(ax.guess_heading("12 electrons were counted in the detector during the long run", 70))
        self.assertIsNone(ax.guess_heading("E = mc^2", 90))
        self.assertIsNone(ax.guess_heading("2 The field is uniform.", 90))


class Backends(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pdf = make_pdf(paper_pages(), Path(self.tmp.name) / "p.pdf",
                            outline=[("Introduction", 1, 0), ("Methods", 3, 0), ("Diagnostics", 3, 1)])

    def test_pypdf_sections_pages_and_cleanup(self):
        ex = ax.extract(self.pdf, "pypdf")
        self.assertEqual(ex.backend, "pypdf")
        self.assertEqual(ex.pages, 5)
        paths = [s.path for s in ex.sections]
        self.assertIn(["Abstract"], paths)
        self.assertIn(["1 Introduction"], paths)
        self.assertIn(["2 Methods", "2.1 Diagnostics"], paths)
        chunks = ax.chunk(ex)
        text = "\n".join(c.text for c in chunks)
        self.assertNotIn("Journal of Fusion Tests", text)
        self.assertIn("toroidal experiment and", text)
        for c in chunks:
            self.assertLessEqual(len(c.text), ax.SIZE + 200)
            self.assertNotRegex(c.text, r"\n\d\n|\n\d$")
        diag = [c for c in chunks if c.section.endswith("2.1 Diagnostics")]
        self.assertTrue(diag and diag[0].page == 4 and diag[-1].page_end == 5)
        self.assertTrue(diag[0].text.startswith("2 Methods › 2.1 Diagnostics\n"))
        intro = [c for c in chunks if c.section == "1 Introduction"]
        self.assertEqual({c.page for c in intro}, {2, 3})

    def test_markdown_keeps_latex_and_pages(self):
        sep = "-" * 48
        md = (f"{{0}}{sep}\n\n# **1 Introduction**\n\nMaxwell's law $\\nabla \\cdot B = 0$ holds every-\nwhere.\n\n"
              f"$$\nE = -\\frac{{d\\Phi}}{{dt}}\n$$\n\n{{1}}{sep}\n\n## 1.1 Setup\n\n![](fig.png)\n\nThe coil has "
              + "many turns of copper wire wound tightly. " * 8)
        ex = ax.from_markdown(ax.split_marker_pages(md), "marker")
        self.assertEqual([s.path for s in ex.sections], [["1 Introduction"], ["1 Introduction", "1.1 Setup"]])
        intro = ex.sections[0]
        self.assertIn("$\\nabla \\cdot B = 0$ holds everywhere.", intro.paras[0].text)
        self.assertEqual(intro.paras[1].kind, "math")
        self.assertIn("\\frac{d\\Phi}{dt}", intro.paras[1].text)
        self.assertEqual(ex.sections[1].page, 2)
        chunks = ax.chunk(ex)
        self.assertIn("$$\nE = -\\frac{d\\Phi}{dt}\n$$", chunks[0].text)

    def test_tei_sections_formulas_pages(self):
        tei = """<TEI xmlns="http://www.tei-c.org/ns/1.0"><teiHeader><profileDesc><abstract><div>
          <p coords="1,1,1,1,1">We measure the energy confinement time in a compact device and compare it to scalings.</p>
          </div></abstract></profileDesc></teiHeader><text><body>
          <div><head n="1" coords="1,1,1,1,1">Introduction</head><p coords="1,2,2,2,2">""" + BODY * 2 + """</p></div>
          <div><head n="2.1" coords="3,1,1,1,1">Diagnostics</head><p coords="3,2,2,2,2">""" + BODY + """</p>
          <formula coords="4,1,1,1,1">τ E = W / P<label>(3)</label></formula></div>
          </body><back><div type="references"><listBibl><biblStruct/></listBibl></div></back></text></TEI>"""
        ex = ax.from_tei(tei)
        self.assertEqual([s.path for s in ex.sections], [["Abstract"], ["1 Introduction"], ["1 Introduction", "2.1 Diagnostics"]])
        diag = ex.sections[2]
        self.assertEqual(diag.page, 3)
        self.assertEqual((diag.paras[1].kind, diag.paras[1].page), ("math", 4))
        self.assertIn("(3)", diag.paras[1].text)

    def test_fallback_order_and_notes(self):
        calls = []

        def grobid(p):
            calls.append("grobid")
            raise ax.ExtractError("GROBID not reachable at http://127.0.0.1:8070")

        def marker(p):
            calls.append("marker")
            return None

        def thin(p):
            calls.append("pymupdf4llm")
            return ax.Extraction("pymupdf4llm", 1, [ax.Section(["x"], 1, [ax.Para("tiny", 1)])])

        fns = dict(ax.BACKENDS, grobid=grobid, marker=marker, pymupdf4llm=thin)
        ex = ax.extract(self.pdf, "grobid,marker,pymupdf4llm,pypdf", fns=fns)
        self.assertEqual(calls, ["grobid", "marker", "pymupdf4llm"])
        self.assertEqual(ex.backend, "pypdf")
        self.assertTrue(any("not reachable" in n for n in ex.notes))
        self.assertTrue(any("only 4 characters" in n for n in ex.notes))
        self.assertEqual(ax.backend_order("bogus"), list(ax.DEFAULT_ORDER))
        self.assertEqual(ax.backend_order("grobid"), ["grobid", "pypdf"])

    def test_grobid_off_without_url(self):
        with mock.patch.dict(os.environ, {"ATELIER_GROBID_URL": ""}), mock.patch.object(ax, "_setting", return_value=""):
            self.assertIsNone(ax.extract_grobid(self.pdf))


class Library(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        saved = (db.ROOT_DIR, db.PAPERS_DIR, db.DB_PATH)
        self.addCleanup(lambda: setattr(db, "ROOT_DIR", saved[0]) or setattr(db, "PAPERS_DIR", saved[1])
                        or setattr(db, "DB_PATH", saved[2]))
        db.ROOT_DIR, db.PAPERS_DIR, db.DB_PATH = root, root / "papers", root / "papers_db.sqlite"
        db.PAPERS_DIR.mkdir()
        env = mock.patch.dict(os.environ, {"ATELIER_PDF_BACKENDS": "pypdf", "ATELIER_EMBED_ON_INDEX": "0"})
        env.start()
        self.addCleanup(env.stop)
        db.init_db(db.DB_PATH)
        self.conn = db.get_connection(db.DB_PATH)
        self.addCleanup(self.conn.close)
        make_pdf(paper_pages(), db.PAPERS_DIR / "a.pdf")
        self.pid = self.add("Confinement in a Toy Tokamak", "papers/a.pdf")

    def add(self, title, rel, rtype="paper", **kw):
        cols = dict(title=title, local_pdf_path=rel, pdf_downloaded=1 if rel else 0, resource_type=rtype,
                    abstract="A short abstract about tokamaks.", domain="Plasma", created_at="x", updated_at="x", **kw)
        cur = self.conn.execute(f"INSERT INTO papers ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                list(cols.values()))
        self.conn.commit()
        return cur.lastrowid

    def fts(self, q):
        return self.conn.execute("SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH ?", (q,)).fetchone()[0]

    def test_rag_engine_uses_new_extractor_and_fts_stays_consistent(self):
        import rag_engine

        n = rag_engine.index_paper(self.conn, self.pid)
        self.conn.commit()
        self.assertGreater(n, 2)
        st = self.conn.execute("SELECT backend, ver, chunks FROM extract_state WHERE paper_id = ?", (self.pid,)).fetchone()
        self.assertEqual(tuple(st), ("pypdf", ax.EXTRACT_VER, n))
        self.assertGreater(self.fts("diagnostics"), 0)
        self.assertEqual(self.fts('"journal of fusion tests"'), 0)
        secs = self.conn.execute("SELECT COUNT(*) FROM chunk_sections").fetchone()[0]
        self.assertEqual(secs, n)
        self.assertTrue(ax.fts_check(self.conn, repair=False))

    def test_reindex_marks_vectors_stale_resumes_and_keeps_scanned(self):
        import reindex_pdfs as rx

        with mock.patch.dict(os.environ, {"ATELIER_EXTRACT": "legacy"}):
            import rag_engine

            rag_engine.index_paper(self.conn, self.pid)
        old_ids = [r[0] for r in self.conn.execute("SELECT id FROM paper_chunks WHERE paper_id = ?", (self.pid,))]
        self.conn.executemany("INSERT INTO chunk_embeddings (kind, chunk_id, model, dim, vec) VALUES ('paper', ?, 'm', 1, x'00000000')",
                              [(i,) for i in old_ids])
        self.conn.execute("INSERT INTO semantic_state (paper_id, hash) VALUES (?, 'h')", (self.pid,))
        self.conn.commit()
        self.assertEqual(ax.stale_vectors(self.conn, "m"), 0)

        rows = rx.select(self.conn, domain="plasma")
        self.assertEqual([r["id"] for r in rx.pending(rows, False)], [self.pid])
        st = rx.run(self.conn, rx.pending(rows, False), log=lambda m: None)
        self.assertEqual((st["done"], st["before"]), (1, len(old_ids)))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM chunk_embeddings").fetchone()[0], 0)
        self.assertEqual(ax.stale_vectors(self.conn, "m"), st["after"])
        self.assertIsNone(self.conn.execute("SELECT 1 FROM semantic_state WHERE paper_id = ?", (self.pid,)).fetchone())
        self.assertTrue(ax.fts_check(self.conn, repair=False))
        self.assertEqual(self.fts("tokamak OR confinement"), st["after"])

        self.assertEqual(rx.pending(rx.select(self.conn, ids=[self.pid]), False), [])
        self.assertEqual(len(rx.pending(rx.select(self.conn, ids=[self.pid]), True)), 1)
        self.assertEqual(rx.select(self.conn), [])

        empty = dict(ax.BACKENDS, pypdf=lambda p: ax.Extraction("pypdf", 3, []))
        st2 = rx.run(self.conn, rx.pending(rx.select(self.conn, ids=[self.pid]), True), fns=empty, log=lambda m: None)
        self.assertEqual((st2["kept"], st2["after"]), (1, st["after"]))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM paper_chunks").fetchone()[0], st["after"])

    def test_fill_textbooks_openstax_searchable_not_trainable(self):
        import export_training
        import fill_textbooks as ft

        tb = self.add("University Physics Volume 2 (OpenStax)", "", rtype="textbook",
                      pdf_url="https://openstax.org/details/books/university-physics-volume-2", license="CC-BY-4.0")
        src = Path(self.tmp.name) / "incoming"
        src.mkdir()
        pdf = make_pdf(paper_pages(), src / "university_physics_volume_2.pdf")
        pairs, _ = ft.match(ft.missing(self.conn), src, 0.62)
        self.assertEqual([p["id"] for p in pairs], [tb])
        r = ft.ingest(self.conn, tb, pdf)
        self.assertTrue(r["ok"] and r["openstax"])
        self.assertEqual(r["backend"], "pypdf")
        self.assertNotIn(tb, [m["id"] for m in ft.missing(self.conn)])
        hit = self.conn.execute("SELECT c.paper_id FROM chunks_fts f JOIN paper_chunks c ON c.id = f.rowid "
                                "WHERE chunks_fts MATCH 'diagnostics' AND c.paper_id = ?", (tb,)).fetchone()
        self.assertIsNotNone(hit)
        papers = export_training.load_papers(self.conn, [])
        self.assertEqual(export_training.license_gate(papers[tb], "all")[2], "openstax")
        lines = ft.summary([r, {"id": 9, "ok": False, "why": "not a valid PDF"}], 0)
        self.assertTrue(any("OpenStax" in x and "left out of training" in x for x in lines))
        self.assertTrue(any("1 not a valid PDF" in x for x in lines))

    def test_openstax_detected_from_publisher_field(self):
        import export_training

        self.assertTrue(export_training.is_openstax({"title": "Chemistry 2e", "authors_display": "OpenStax"}))


if __name__ == "__main__":
    unittest.main()
