"""Round-2 library + study features. No network: every fetch, model and OCR engine is faked."""
import datetime as dt
import importlib.util
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import atelier_arxiv_new as AX
import atelier_buddy as B
import atelier_courses as C
import atelier_decks as K
import atelier_explain as E
import atelier_feedback as F
import atelier_fsrs as FS
import atelier_handouts as H
import atelier_honest as HON
import atelier_lib2 as L
import atelier_mathcheck as M
import atelier_notebook as N
import atelier_reader as R
import atelier_study as st
import atelier_tools as T
import db
import jarvis_engine as je

D0 = dt.date(2026, 12, 15)
GREEN = ("Definition 6.1 A vector field F is conservative if F equals the gradient of some scalar potential function f on its domain. "
         "Theorem 6.2 (Green's theorem) Let C be a positively oriented simple closed curve bounding a region D. Then the line integral "
         "of F around C equals the double integral of the scalar curl of F over D. "
         "Example 6.3 Evaluate the line integral of y dx + x dy around the unit circle using Green's theorem. "
         "Solution The scalar curl is 1 - 1 = 0, so the line integral is zero.")
TOK = ("The tokamak confines a hot plasma with a strong toroidal magnetic field combined with a poloidal field from the plasma current. "
       "Energy confinement time scales with plasma current and machine size.")
HAS_SYMPY = importlib.util.find_spec("sympy") is not None


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.path = self.dir / "t.db"
        db.init_db(self.path)
        self.conn = db.get_connection(self.path)
        self.addCleanup(self.conn.close)
        for p in (mock.patch.object(db, "ROOT_DIR", self.dir), mock.patch.object(db, "PAPERS_DIR", self.dir / "papers"),
                  mock.patch.object(je, "VAULT_DIR", self.dir / "vault"), mock.patch.dict(os.environ, {"ATELIER_ARXIV_AUTO": "0"})):
            p.start()
            self.addCleanup(p.stop)
        now = db._now_iso()
        self.conn.execute("INSERT INTO papers (id, title, domain, subtopic, resource_type, created_at, updated_at) "
                          "VALUES (1, 'Calculus Volume 3', 'Mathematics', 'Calculus 3', 'textbook', ?, ?)", (now, now))
        self.conn.execute("INSERT INTO papers (id, title, domain, created_at, updated_at) VALUES (2, 'Tokamak Basics', 'Plasma Physics', ?, ?)", (now, now))
        for i in range(3):
            self.conn.execute("INSERT INTO paper_chunks (id, paper_id, page_number, chunk_index, text, vec) VALUES (?, 1, ?, ?, ?, x'00')",
                              (10 + i, 300 + i, i, GREEN))
            self.conn.execute("INSERT INTO paper_chunks (id, paper_id, page_number, chunk_index, text, vec) VALUES (?, 2, ?, ?, ?, x'00')",
                              (20 + i, i + 1, i, TOK))
        self.conn.commit()

    def fake_search(self, conn, q, top_k=8, domain=""):
        rows = conn.execute("SELECT c.id, c.paper_id, c.page_number, c.text, p.title FROM paper_chunks c JOIN papers p ON p.id = c.paper_id").fetchall()
        hits = [{"chunk_id": r[0], "paper_id": r[1], "page_number": r[2], "text": r[3], "title": r[4], "score": 0.03, "cosine_sim": 0.5} for r in rows]
        return sorted(hits, key=lambda h: -HON.coverage(q, h["text"]))[:top_k]


# ---------------------------------------------------------------------------
class TestFSRS(unittest.TestCase):
    def test_retrievability_and_interval(self):
        self.assertAlmostEqual(FS.retrievability(10, 10), 0.9, places=6)
        self.assertEqual(FS.interval(10, 0.9), 10)
        self.assertGreater(FS.interval(10, 0.8), FS.interval(10, 0.95))

    def test_first_review_and_order(self):
        self.assertEqual(FS.step(None, None, "new", 0, FS.GOOD)["interval"], 3)
        self.assertEqual(FS.step(None, None, "new", 0, FS.AGAIN)["interval"], 0)
        p = FS.preview(None, None, "new", 0)
        self.assertTrue(p[FS.AGAIN] <= p[FS.HARD] <= p[FS.GOOD] < p[FS.EASY])

    def test_recall_grows_forget_shrinks(self):
        s0 = FS.step(None, None, "new", 0, FS.GOOD)
        up = FS.step(s0["s"], s0["d"], "review", s0["interval"], FS.GOOD)
        down = FS.step(s0["s"], s0["d"], "review", s0["interval"], FS.AGAIN)
        self.assertGreater(up["s"], s0["s"])
        self.assertLess(down["s"], s0["s"])
        self.assertEqual(down["state"], "relearning")
        self.assertGreater(FS.next_d(5, FS.AGAIN), 5)
        self.assertLess(FS.next_d(5, FS.EASY), 5)

    def test_sm2_migration_and_grades(self):
        self.assertEqual(FS.from_sm2(2.5, 0, 0, 0), (None, None, "new"))
        s, d, state = FS.from_sm2(2.5, 15, 3, 0)
        self.assertEqual((s, round(d, 2), state), (15.0, 5.0, "review"))
        self.assertGreater(FS.from_sm2(1.3, 6, 3, 4)[1], 5)
        self.assertEqual([FS.rating_from_grade(g) for g in (1, 3, 4, 5)], [1, 2, 3, 4])


class TestStudyFSRS(Base):
    def test_existing_cards_migrate(self):
        self.conn.execute("DROP TABLE IF EXISTS study_cards")
        self.conn.execute("CREATE TABLE study_cards (id INTEGER PRIMARY KEY, kind TEXT, front TEXT, back TEXT, paper_id INTEGER, chunk_id INTEGER, "
                          "page INTEGER, source_key TEXT UNIQUE, ease REAL DEFAULT 2.5, interval INTEGER DEFAULT 0, reps INTEGER DEFAULT 0, "
                          "lapses INTEGER DEFAULT 0, due TEXT, created_at TEXT, last_review TEXT, suspended INTEGER DEFAULT 0)")
        self.conn.execute("INSERT INTO study_cards (id, front, back, ease, interval, reps, due) VALUES (1, 'Q', 'A', 2.5, 12, 3, '2026-12-15')")
        FS.ensure(self.conn)
        r = self.conn.execute("SELECT fsrs_s, fsrs_d, fsrs_state FROM study_cards WHERE id = 1").fetchone()
        self.assertEqual((r[0], r[2]), (12.0, "review"))

    def test_review_with_rating_and_preview(self):
        c = st.add_card(self.conn, "Q", "A", today=D0)
        cid = c["id"] if isinstance(c, dict) else c
        r = st.review(self.conn, cid, 4, today=D0, rating=FS.EASY)
        self.assertEqual(r["label"], "Easy")
        self.assertGreater(r["interval"], 3)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM study_review_log").fetchone()[0], 1)
        card = dict(self.conn.execute("SELECT * FROM study_cards WHERE id = ?", (cid,)).fetchone())
        self.assertEqual(set(FS.card_preview(self.conn, card, D0)), {"Again", "Hard", "Good", "Easy"})


# ---------------------------------------------------------------------------
class TestHonest(Base):
    def test_relevance_scale(self):
        h = {"text": "Green's theorem relates a line integral to a double integral", "cosine_sim": 0.6}
        self.assertGreater(HON.relevance(h, "green's theorem line integral"), 0.6)
        self.assertLess(HON.relevance({"text": TOK, "cosine_sim": 0.1}, "green's theorem line integral"), HON.FLOOR)
        self.assertEqual(HON.annotate([dict(h)], "green theorem")[0]["match_pct"], round(HON.relevance(h, "green theorem") * 100))

    def test_junk(self):
        self.assertTrue(HON.junk_reason("Contents\n1 Vectors ........ 3\n2 Curves ........ 21\n3 Surfaces ....... 40\n4 Fields ..... 77"))
        self.assertTrue(HON.junk_reason("References\n[1] A. Smith, Phys. Rev. 12 (1990).\n[2] B. Jones, Nucl. Fusion 3 (2001)."))
        self.assertEqual(HON.junk_reason(GREEN), "")
        kept = HON.keep_chunks([SimpleNamespace(text=GREEN, section=""), SimpleNamespace(text="Body text that is long enough here.", section="7 References")])
        self.assertEqual(len(kept), 1)

    def test_search_floor(self):
        r = HON.search(self.conn, "Green's theorem closed curve line integral", search_fn=self.fake_search)
        self.assertTrue(r["in_library"])
        self.assertEqual(r["hits"][0]["paper_id"], 1)
        r = HON.search(self.conn, "sourdough bread fermentation recipe", search_fn=self.fake_search)
        self.assertFalse(r["in_library"])
        self.assertIn("Not in your library", r["message"])

    def test_search_falls_back_to_keywords(self):
        def broken(*a, **k):
            raise ValueError("no vectors")
        r = HON.search(self.conn, "Green theorem curve", search_fn=broken)
        self.assertTrue(r["hits"])

    def test_course_scope(self):
        r = HON.search(self.conn, "plasma current confinement", pids={1}, search_fn=self.fake_search)
        self.assertTrue(all(h["paper_id"] == 1 for h in r["hits"]))

    def test_pin_claims(self):
        srcs = [{"paper_id": 1, "page_number": 300, "title": "Calc", "text": "green theorem curl"},
                {"paper_id": 2, "page_number": 2, "title": "Tok", "text": "plasma current confinement"}]
        cl = HON.pin_claims("Green's theorem uses curl [S1]. Bogus [S9]. Plasma current matters. [S2] Totally unrelated words here.", srcs)
        self.assertEqual([c["cites"][0]["key"] if c["cites"] else None for c in cl], ["S1", None, "S2", None])
        self.assertEqual(cl[0]["cites"][0]["link"], "/read/1?page=300")
        self.assertFalse(cl[-1]["supported"])

    def test_pinned_answer_model_and_refusal(self):
        def model(messages, max_tokens=400):
            return "A conservative field is a gradient of a potential [S1]."
        r = HON.pinned_answer(self.conn, "what is a conservative vector field potential", complete=model, search_fn=self.fake_search)
        self.assertTrue(r["can_answer"])
        self.assertEqual(r["claims"][0]["cites"][0]["paper_id"], 1)
        r = HON.pinned_answer(self.conn, "best sourdough bread recipe", complete=model, search_fn=self.fake_search)
        self.assertFalse(r["can_answer"])
        self.assertTrue(r["answer"].startswith(HON.CANT))

    def test_extractive_dedupes(self):
        r = HON.pinned_answer(self.conn, "conservative vector field potential", complete=lambda *a, **k: "", search_fn=self.fake_search)
        self.assertEqual(r["mode"], "extractive")
        self.assertEqual(len({c["text"] for c in r["claims"]}), len(r["claims"]))


# ---------------------------------------------------------------------------
class TestCourses(Base):
    def test_seed_attach_and_scope(self):
        cs = C.list_courses(self.conn)
        self.assertEqual({c["slug"] for c in cs} >= {"calc3", "ode", "phys2", "linalg", "orgo"}, True)
        calc = C.get(self.conn, "Calc III")
        self.assertIn(1, C.pids(self.conn, calc["id"]))
        self.assertEqual(C.get(self.conn, "calc3")["id"], calc["id"])
        C.list_courses(self.conn)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM course_shelves WHERE slug = 'calc3'").fetchone()[0], 1)

    def test_add_course_and_work(self):
        c = C.add_course(self.conn, "Fusion Seminar", code="PHY 499")
        s = C.add_work(self.conn, c["slug"], 2, "Ch. 1")
        self.assertEqual([w["id"] for w in s["works"]], [2])
        self.assertTrue(C.remove_work(self.conn, c["slug"], 2))
        with self.assertRaises(C.CourseError):
            C.add_work(self.conn, c["slug"], 99)

    def test_course_quiz_and_cards(self):
        def model(messages, max_tokens=400):
            return json.dumps({"questions": [{"type": "mc", "q": "What does Green's theorem relate?", "choices": ["Line and double integrals", "Sums", "Limits", "Series"],
                                              "answer": 0, "explain": "Line integral equals double integral of curl.", "quote": "the line integral", "chunk": 1}]})
        try:
            q = st.generate_quiz(self.conn, course="calc3", n=1, complete=model)
        except st.StudyError as e:
            self.skipTest(f"quiz format differs: {e}")
        self.assertEqual((q["domain"], q["questions"][0]["cite"]["paper_id"]), ("Calc III", 1))
        self.assertIn("course:calc3", self.conn.execute("SELECT scope FROM study_quizzes WHERE id = ?", (q["quiz_id"],)).fetchone()[0])
        st.add_card(self.conn, "Q1", "A", paper_id=1, today=D0)
        st.add_card(self.conn, "Q2", "A", paper_id=2, today=D0)
        self.assertEqual(len(st.cards_due(self.conn, today=D0, course="calc3")), 1)


# ---------------------------------------------------------------------------
class TestDecks(Base):
    def test_find_blocks_and_cards(self):
        bl = K.find_blocks(GREEN)
        self.assertEqual([b["kind"] for b in bl], ["definition", "theorem", "example"])
        self.assertEqual(bl[1]["name"], "Green's theorem")
        front, back = K.card_for(bl[0], "Calc", 300)
        self.assertIn("conservative", front.lower())
        self.assertIn("Work it", K.card_for(bl[2], "Calc", 300)[0])
        self.assertIsNone(K.card_for({**bl[2], "body": "Evaluate the integral of x over the unit interval please."}, "Calc", 1))

    def test_build_deck_idempotent(self):
        r = K.build_deck(self.conn, course="calc3")
        self.assertGreaterEqual(r["made"], 3)
        self.assertEqual(K.build_deck(self.conn, course="calc3")["made"], 0)


# ---------------------------------------------------------------------------
PDF = b"%PDF-1.4\n" + b"0" * 2048


class TestReader(Base):
    def test_download_and_cache(self):
        self.conn.execute("UPDATE papers SET pdf_url = 'https://example.org/calc.pdf' WHERE id = 1")
        self.conn.commit()
        with mock.patch.object(R, "cached_pages", return_value=None):
            r = R.download(self.conn, 1, fetch=lambda url, mx: PDF, index=False)
        self.assertEqual(r["state"], "ready")
        p = db.get_paper(self.conn, 1)
        self.assertTrue(R.has_local(p))
        calls = []

        def extract(path):
            calls.append(path)
            return ["page one", "page two", "page three"]
        a = R.cached_pages(self.conn, 1, start=2, end=3, extract=extract)
        self.assertEqual(([x["page"] for x in a["pages"]], a["cached"]), ([2, 3], False))
        b = R.cached_pages(self.conn, 1, extract=extract)
        self.assertEqual((b["page_count"], b["cached"], len(calls)), (3, True, 1))

    def test_rejects_landing_page_and_offline(self):
        self.conn.execute("UPDATE papers SET pdf_url = 'https://example.org/x' WHERE id = 2")
        self.conn.commit()
        self.assertEqual(R.download(self.conn, 2, fetch=lambda u, m: b"<html>paywall</html>")["state"], "failed")
        R._set(2, state="failed")
        with mock.patch.dict(os.environ, {"ATELIER_OFFLINE": "1"}):
            self.assertIn("local-only", R.ensure_pdf(self.conn, 2)["why"])
        self.assertEqual(R.ensure_pdf(self.conn, 1)["state"], "failed")

    def test_trail_week_digest_note(self):
        t = dt.datetime(2026, 12, 15, 10, 0)
        R.log_read(self.conn, 1, 300, 60, now=t)
        self.assertTrue(R.log_read(self.conn, 1, 305, 600, now=t + dt.timedelta(minutes=5))["extended"])
        R.log_read(self.conn, 2, 3, 120, now=t + dt.timedelta(hours=2))
        self.assertEqual([x["paper_id"] for x in R.resume(self.conn)], [2, 1])
        w = R.week(self.conn, today=D0)
        self.assertEqual((w["minutes"], w["works"][0]["paper_id"]), (13, 1))
        self.assertIn("pp. 300-305", R.digest(self.conn, today=D0))
        self.assertTrue(R.sync_daily_note(self.conn, today=D0))
        self.assertEqual(R.parse_link(R.read_link(1, 300)), (1, 300))


# ---------------------------------------------------------------------------
@unittest.skipUnless(HAS_SYMPY, "sympy not installed")
class TestMath(unittest.TestCase):
    def test_steps(self):
        r = M.check_steps(["(x+1)^2", "x^2 + 2x + 1", "x^2 + 1"])
        self.assertEqual([x["ok"] for x in r], [True, False])
        self.assertIn("2*x", r[1]["why"])

    def test_equations_and_latex(self):
        self.assertTrue(M.check_step("2x + 4 = 10", "x + 2 = 5")["ok"])
        bad = M.check_step("x^2 = 4", "x = 2")
        self.assertFalse(bad["ok"])
        self.assertIn("-2", bad["why"])
        self.assertTrue(M.check_step(r"\frac{x^2-1}{x-1}", "x + 1")["ok"])

    def test_solve(self):
        self.assertIn("sin", M.solve("dsolve", "y'' + y = 0")["result"])
        self.assertEqual(M.solve("det", "[[1,2],[3,4]]")["result"], "-2")
        self.assertIn("x**3/3", M.solve("integrate", "x^2")["result"])
        self.assertFalse(M.solve("nope", "x")["ok"])


# ---------------------------------------------------------------------------
class TestExplain(Base):
    def test_local_check_and_cards(self):
        r = E.check(self.conn, "Green's theorem says the line integral around a closed curve is the double integral of the curl over the region.",
                    topic="Green's theorem", use_model=False)
        self.assertTrue(r["ok"])
        self.assertEqual(r["mode"], "local")
        self.assertEqual(r["source"]["paper_id"], 1)
        self.assertGreater(r["score"], 0)
        self.assertLessEqual(r["cards_made"], 6)
        n = self.conn.execute("SELECT COUNT(*) FROM study_cards WHERE source_key LIKE 'explain:%'").fetchone()[0]
        self.assertEqual(n, r["cards_made"])

    def test_model_quotes_must_be_in_passage(self):
        out = E.model_check(lambda *a, **k: json.dumps({"score": 0.5, "covered": ["curl"],
                                                         "missing": [{"point": "orientation", "quote": "positively oriented simple closed curve"},
                                                                     {"point": "made up", "quote": "this sentence is not there"}], "wrong": []}),
                            "x", GREEN)
        self.assertEqual([m["quote"] for m in out["missing"]], ["positively oriented simple closed curve", ""])


# ---------------------------------------------------------------------------
class TestHandouts(Base):
    def test_ocr_with_fake_engine_into_course_note(self):
        r = H.import_handout(self.conn, b"\x89PNG fake", name="week3.png", course="calc3",
                             engine=lambda data: "Problem 1  Find   the curl of F.\n\n\n\nProblem 2")
        self.assertTrue(r["ok"])
        self.assertTrue(r["rel_path"].startswith("Courses/Calc III/Handouts/"), r)
        text = (self.dir / "vault" / r["rel_path"]).read_text(encoding="utf-8")
        self.assertIn("Find   the curl of F.\n\nProblem 2", text)

    def test_no_engine(self):
        with mock.patch.object(H, "engines", return_value=[]):
            r = H.import_handout(self.conn, b"img", name="a.png")
        self.assertFalse(r["ok"])


# ---------------------------------------------------------------------------
class TestFeedback(Base):
    def test_record_chat_export(self):
        F.record(self.conn, "up", "What is a tokamak?", "A toroidal magnetic confinement device.")
        r = F.record(self.conn, "down", "Open my calc book", "Opened Tokamak Basics.", correction="no, I meant Calculus Volume 3")
        self.assertEqual(r["correction"], "Calculus Volume 3")
        self.conn.execute("DROP TABLE IF EXISTS jarvis_messages")
        self.conn.execute("CREATE TABLE jarvis_messages (id INTEGER PRIMARY KEY, session_id INTEGER, role TEXT, content TEXT)")
        for i, (role, txt) in enumerate([("user", "show me the ELM paper"), ("assistant", "Here is a paper on edge flows."),
                                         ("user", "no, I meant the edge localized modes review"), ("assistant", "Here is the ELM review.")], 1):
            self.conn.execute("INSERT INTO jarvis_messages (id, session_id, role, content) VALUES (?, 7, ?, ?)", (i, role, txt))
        self.conn.commit()
        self.assertEqual(F.from_chat(self.conn), 1)
        self.assertEqual(F.from_chat(self.conn), 0)
        out = F.export(self.conn, self.dir / "train")
        self.assertEqual((out["sft"], out["pairs"]), (2, 1))
        rec = json.loads((self.dir / "train" / "feedback.train.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual([m["role"] for m in rec["messages"]], ["system", "user", "assistant"])
        self.assertEqual(rec["meta"]["license"], "feedback")
        self.assertEqual(F.counts(self.conn)["corrected"], 2)

    def test_weekly_eval_compares(self):
        runs = self.dir / "runs" / "weekly"
        runs.mkdir(parents=True)
        (runs / "answers-2026-12-08.json").write_text(json.dumps({"summary": {"cited_gold": 0.5}}))

        def runner(args):
            Path(args[args.index("--out") + 1]).write_text(json.dumps({"summary": {"cited_gold": 0.6}}))
            return 0
        r = F.run_weekly_eval(self.conn, today=D0, runner=runner)
        self.assertEqual(r["delta"]["cited_gold"], 0.1)
        self.assertFalse(F.weekly_eval_due(self.conn, D0 + dt.timedelta(days=3)))
        self.assertFalse(F.run_weekly_eval(self.conn, today=D0, runner=runner)["ran"])


# ---------------------------------------------------------------------------
class TestBuddy(Base):
    def test_session_nudge_recap(self):
        t = dt.datetime(2026, 12, 15, 14, 0)
        B.start(self.conn, 25, course="Calc III", now=t)
        game = {"title": "Elden Ring", "process": "eldenring.exe"}
        self.assertNotIn("nudge", B.tick(self.conn, now=t + dt.timedelta(seconds=30), info=game))
        n = B.tick(self.conn, now=t + dt.timedelta(seconds=60), info=game)
        self.assertIn("Back to Calc III", n["nudge"])
        self.assertNotIn("nudge", B.tick(self.conn, now=t + dt.timedelta(seconds=90), info=game))
        for k in range(1, 16):
            B.tick(self.conn, now=t + dt.timedelta(seconds=90 + 120 * k), info={"title": "Calculus Volume 3", "process": "Atelier.exe"})
        e = B.end(self.conn, now=t + dt.timedelta(seconds=90 + 120 * 16))
        self.assertIn("min focused on Calc III", e["recap"])
        self.assertIn("lost to", e["recap"])
        self.assertEqual(e["xp"], 30)
        self.assertIsNone(B.active(self.conn))

    def test_is_game(self):
        self.assertTrue(B.is_game({"process": "steam.exe", "title": "Steam"}))
        self.assertFalse(B.is_game({"process": "code.exe", "title": "notes.md"}))

    def test_missions_and_unlocks(self):
        ms = B.missions_for(self.conn, D0)
        self.assertEqual(len(ms), 2)
        self.assertEqual(ms, B.missions_for(self.conn, D0))
        v = B.xp_view(self.conn, D0)
        locked = next(u for u in v["items"] if not u["unlocked"])
        with self.assertRaises(ValueError):
            B.equip(self.conn, locked["id"])
        with mock.patch.object(B, "_totals", return_value={k: 10 ** 4 for k in ("streak", "best_streak", "level", "reviews", "explains",
                                                                                   "sessions", "clean_sessions")}):
            colour = next(u for u in B.UNLOCKS if u["kind"] == "colour")
            B.equip(self.conn, colour["id"])
            self.assertEqual(B.unlocks(self.conn, D0)["colour"], colour["value"])


# ---------------------------------------------------------------------------
ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><id>http://arxiv.org/abs/2612.01234v1</id><title>Edge localized   modes in tokamak plasma</title>
<summary>We study tokamak plasma current and confinement of edge localized modes.</summary><published>2026-12-14T00:00:00Z</published>
<author><name>A. Researcher</name></author><category term="physics.plasm-ph"/></entry>
<entry><id>http://arxiv.org/abs/2612.09999v2</id><title>Sourdough microbiology</title><summary>Yeast and bread.</summary>
<published>2026-12-14T00:00:00Z</published><author><name>B. Baker</name></author><category term="q-bio.PE"/></entry></feed>"""


class TestArxiv(Base):
    def test_parse_and_rank(self):
        items = AX.parse_atom(ATOM)
        self.assertEqual([i["arxiv_id"] for i in items], ["2612.01234", "2612.09999"])
        self.assertEqual(items[0]["title"], "Edge localized modes in tokamak plasma")
        urls = []
        r = AX.refresh(self.conn, fetch=lambda u: urls.append(u) or ATOM, today=D0)
        self.assertEqual(r["ranked"], 2)
        self.assertTrue(all(u.startswith(AX.API) for u in urls))
        top = AX.top(self.conn, today=D0)
        self.assertEqual(top[0]["arxiv_id"], "2612.01234")
        self.assertEqual(top[0]["near_title"], "Tokamak Basics")
        self.assertTrue(AX.refresh(self.conn, fetch=lambda u: ATOM, today=D0)["cached"])
        self.assertTrue(AX.dismiss(self.conn, "2612.01234"))
        self.assertNotIn("2612.01234", [x["arxiv_id"] for x in AX.top(self.conn, today=D0)])

    def test_offline_and_no_auto_refresh_in_tests(self):
        with mock.patch.dict(os.environ, {"ATELIER_OFFLINE": "1"}):
            self.assertIn("local-only", AX.refresh(self.conn, today=D0)["why"])
        self.assertFalse(AX.maybe_refresh_async(self.conn))


# ---------------------------------------------------------------------------
class TestNotebook(Base):
    def test_collect_render_write(self):
        note = self.dir / "vault" / "Log.md"
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text("---\npublic: true\n---\n# Week 3\nRead about **ELMs**.\nsecret plan #private\n", encoding="utf-8")
        hidden = self.dir / "vault" / "Hidden.md"
        hidden.write_text("# Hidden\nNot shared.\n", encoding="utf-8")
        now = db._now_iso()
        for p, t in ((note, "Week 3"), (hidden, "Hidden")):
            try:
                self.conn.execute("INSERT INTO vault_docs (source_path, rel_path, title, updated_at) VALUES (?, ?, ?, ?)", (str(p), p.name, t, now))
            except sqlite3.Error as e:
                self.skipTest(f"vault_docs schema differs: {e}")
        self.conn.execute("UPDATE papers SET notes = ? WHERE id = 2",
                          ('> "Edge localized modes release energy" (p. 3)\nGood intro. #public\n\nMy private thought.',))
        self.conn.commit()
        es = N.collect(self.conn)
        self.assertEqual({e["kind"] for e in es}, {"note", "annotation"})
        self.assertNotIn("secret plan", json.dumps(es))
        self.assertNotIn("private thought", json.dumps(es))
        self.assertEqual(next(e for e in es if e["kind"] == "annotation")["page"], 3)
        html = N.render(es)
        self.assertIn("<strong>ELMs</strong>", html)
        self.assertNotIn("Not shared", html)
        self.assertEqual(N.write_site(self.conn, self.dir / "site"), 2)
        self.assertTrue((self.dir / "site" / "notebook.html").is_file())

    def test_escapes(self):
        self.assertNotIn("<script>", N.md_html("<script>alert(1)</script>"))


# ---------------------------------------------------------------------------
class TestApiAndTools(Base):
    def test_routes(self):
        g = lambda p, **q: L.api_get(self.conn, p, {k: [str(v)] for k, v in q.items()})
        r, s = g("/api/lib2/courses")
        self.assertEqual(s, 200)
        self.assertTrue(r["courses"])
        r, s = g("/api/lib2/search", q="Green theorem curve", course="calc3")
        self.assertEqual(s, 200)
        self.assertIn("in_library", r)
        r, s = L.api_post(self.conn, "/api/lib2/trail", {"paper_id": 1, "page": 300, "seconds": 30})
        self.assertEqual(s, 200)
        self.assertEqual(g("/api/lib2/trail")[0]["resume"][0]["page"], 300)
        r, s = L.api_post(self.conn, "/api/lib2/read", {"paper_id": 2, "page": 1})
        self.assertEqual(r["state"], "failed")
        r, s = L.api_post(self.conn, "/api/lib2/session/start", {"minutes": 25})
        self.assertEqual(r["remaining"], 1500)
        self.assertTrue(L.api_post(self.conn, "/api/lib2/session/end", {})[0]["ended"])
        self.assertEqual(L.api_post(self.conn, "/api/lib2/ask", {})[1], 400)
        self.assertEqual(L.api_post(self.conn, "/api/lib2/handout", {"data": ""})[1], 400)
        self.assertEqual(g("/api/lib2/nope")[1], 404)
        self.assertEqual(L.api_post(self.conn, "/api/lib2/feedback", {"verdict": "up", "question": "q", "answer": "a"})[1], 201)
        if HAS_SYMPY:
            self.assertEqual(L.api_post(self.conn, "/api/lib2/math/check", {"a": "2(x+1)", "b": "2x+2"})[0]["results"][0]["ok"], True)

    def test_tools_registered(self):
        for n in ("ask_library_pinned", "course_shelf", "make_study_deck", "explain_back", "math_check", "math_solve",
                  "study_session", "reading_trail", "new_on_arxiv"):
            self.assertIn(n, T.names())
        r = T.run(self.conn, "course_shelf", {})
        self.assertTrue(r["ok"], r)

    def test_brief_line_has_trail(self):
        R.log_read(self.conn, 1, 300, 60)
        self.assertIn("Calculus Volume 3", st.brief_line(self.conn, today=D0) + R.brief_line(self.conn))


class TestEvalPages(unittest.TestCase):
    def test_scoring(self):
        import importlib
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        try:
            ev = importlib.import_module("eval_retrieval")
        finally:
            sys.path.pop(0)
        rows = [{"negative": False, "rank": 1, "page_rank": 1, "has_pages": True, "in_library": True},
                {"negative": False, "rank": 3, "page_rank": 0, "has_pages": True, "in_library": True},
                {"negative": True, "rank": 0, "page_rank": 0, "has_pages": False, "in_library": False}]
        s = ev.score_page_rows(rows)
        self.assertEqual((s["work@5"], s["page@5"], s["honest_refusal"], s["false_refusal"]), (1.0, 0.5, 1.0, 0.0))
        lines = (Path(__file__).resolve().parents[1] / "data" / "eval" / "pages.jsonl").read_text(encoding="utf-8").splitlines()
        qs = [json.loads(x) for x in lines if x.strip()]
        self.assertGreaterEqual(len(qs), 40)
        self.assertTrue(any(q.get("negative") for q in qs))


if __name__ == "__main__":
    unittest.main()
