import datetime as dt
import json
import random
import tempfile
import unittest
from pathlib import Path

import atelier_study as st
import atelier_tools as T
import db

D0 = dt.date(2026, 12, 15)
TXT = ("The tokamak confines a hot plasma with a strong toroidal magnetic field combined with a poloidal field from the plasma current. "
       "Energy confinement time scales with plasma current and machine size, which motivates larger devices. "
       "Edge localized modes release bursts of energy onto the divertor and must be mitigated in a reactor. ")


class FakeModel:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, messages, max_tokens=400):
        self.calls.append(messages)
        r = self.replies.pop(0) if self.replies else ""
        if isinstance(r, Exception):
            raise r
        return r


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name) / "t.db"
        db.init_db(path)
        self.conn = db.get_connection(path)
        self.addCleanup(self.conn.close)
        now = db._now_iso()
        self.conn.execute("INSERT INTO papers (id, title, domain, notes, created_at, updated_at) VALUES (1, 'Tokamak Basics', 'Plasma Physics', ?, ?, ?)",
                          ('> "Edge localized modes release bursts of energy onto the divertor" (p. 3)\nWatch ELM mitigation.\n\n'
                           "Confinement time grows with plasma current, which is why ITER is big.", now, now))
        for i in range(4):
            self.conn.execute("INSERT INTO paper_chunks (id, paper_id, page_number, chunk_index, text, vec) VALUES (?, 1, ?, ?, ?, x'00')",
                              (10 + i, i + 1, i, TXT))
        self.conn.commit()


class TestScheduling(unittest.TestCase):
    def test_sm2_sequence(self):
        e, i, r = st.sm2(2.5, 0, 0, 4)
        self.assertEqual((i, r), (1, 1))
        self.assertAlmostEqual(e, 2.5)
        e, i, r = st.sm2(e, i, r, 4)
        self.assertEqual((i, r), (6, 2))
        e, i, r = st.sm2(e, i, r, 5)
        self.assertEqual((i, r), (15, 3))
        self.assertAlmostEqual(e, 2.6)

    def test_sm2_lapse_and_floor(self):
        e, i, r = st.sm2(2.5, 30, 5, 1)
        self.assertEqual((i, r), (1, 0))
        self.assertAlmostEqual(e, 1.96)
        for _ in range(10):
            e, i, r = st.sm2(e, i, r, 0)
        self.assertEqual(e, 1.3)

    def test_levels(self):
        self.assertEqual(st.level_info(0)["level"], 1)
        self.assertEqual(st.level_info(99)["level"], 1)
        self.assertEqual(st.level_info(100)["level"], 2)
        li = st.level_info(450)
        self.assertEqual((li["level"], li["level_floor"], li["next_level_xp"]), (3, 300, 600))
        self.assertAlmostEqual(li["progress"], 0.5)

    def test_streak(self):
        days = {(D0 - dt.timedelta(days=k)).isoformat() for k in (0, 1, 2, 4)}
        self.assertEqual(st.streak_from_days(days, D0), 3)
        days.discard(D0.isoformat())
        self.assertEqual(st.streak_from_days(days, D0), 2)
        self.assertEqual(st.streak_from_days(set(), D0), 0)


class TestCards(Base):
    def test_review_reschedules_and_awards_xp(self):
        cid = st.add_card(self.conn, "Q?", "A", today=D0)
        self.assertEqual(st.due_count(self.conn, today=D0), 1)
        r = st.review(self.conn, cid, 4, today=D0)
        self.assertEqual(r["due"], "2026-12-18")  # FSRS: new card rated Good -> 3 days
        self.assertEqual(st.due_count(self.conn, today=D0), 0)
        self.assertEqual(st.due_count(self.conn, today=D0 + dt.timedelta(days=3)), 1)
        s = st.stats(self.conn, today=D0)
        self.assertGreaterEqual(s["xp"], st.XP_REVIEW[4])
        self.assertEqual(s["streak"], 1)

    def test_import_notes_idempotent(self):
        items = st.parse_notes(self.conn.execute("SELECT notes FROM papers WHERE id = 1").fetchone()[0])
        self.assertEqual([i["kind"] for i in items], ["highlight", "note"])
        self.assertEqual(items[0]["page"], 3)
        self.assertEqual(items[0]["comment"], "Watch ELM mitigation.")
        self.assertEqual(st.import_notes(self.conn, today=D0)["made"], 2)
        self.assertEqual(st.import_notes(self.conn, today=D0)["made"], 0)
        c = st.cards_due(self.conn, today=D0)
        hl = next(x for x in c if x["kind"] == "highlight")
        self.assertIn("_____", hl["front"])
        self.assertEqual(hl["page"], 3)
        self.assertEqual(hl["title"], "Tokamak Basics")

    def test_review_quest_completes_once(self):
        for k in range(12):
            st.add_card(self.conn, f"Q{k}", "A", today=D0)
        q = st.quests_for(self.conn, today=D0)
        self.assertEqual(q[0]["target"], 10)
        self.assertIn("plasma physics", q[1]["text"])
        done = []
        for c in st.cards_due(self.conn, limit=10, today=D0):
            done += st.review(self.conn, c["id"], 5, today=D0)["quests_completed"]
        self.assertEqual(done, ["Review 10 cards"])
        st.review(self.conn, st.cards_due(self.conn, today=D0)[0]["id"], 5, today=D0)
        n = self.conn.execute("SELECT COUNT(*) FROM study_log WHERE kind = 'quest'").fetchone()[0]
        self.assertEqual(n, 1)


MC_OK = json.dumps([
    {"type": "mc", "question": "What do ELMs release?", "choices": ["A) Bursts of energy", "B) Neutrinos", "C) Light", "D) Nothing"],
     "answer": "A", "explanation": "They dump energy on the divertor.", "source": 2},
    {"type": "short", "question": "What does confinement time scale with?", "answer": "Plasma current and machine size.", "source": 1},
    {"type": "mc", "question": "bad", "choices": ["x", "y"], "answer": 7, "source": 1},
])


class TestQuiz(Base):
    def test_generate_with_fake_model(self):
        m = FakeModel("Sure:\n```json\n" + MC_OK + "\n```")
        q = st.generate_quiz(self.conn, paper_id=1, n=3, complete=m, rng=random.Random(1))
        self.assertEqual(q["mode"], "brain")
        self.assertEqual(len(q["questions"]), 2)
        mc = q["questions"][0]
        self.assertEqual(mc["choices"][0], "Bursts of energy")
        self.assertNotIn("answer", mc)
        self.assertEqual(mc["cite"]["paper_id"], 1)
        self.assertIn(mc["cite"]["chunk_id"], (10, 11, 12, 13))
        self.assertIn("Passages", m.calls[0][1]["content"])
        self.assertIsNotNone(st.get_quiz(self.conn, q["quiz_id"]))

    def test_grade_mc_local_short_by_model_and_cards(self):
        q = st.generate_quiz(self.conn, paper_id=1, n=3, complete=FakeModel(MC_OK), rng=random.Random(1))
        grader = FakeModel('[{"i": 1, "score": 0.2, "feedback": "Missing machine size."}]')
        r = st.grade_quiz(self.conn, q["quiz_id"], {"0": 0, "1": "temperature"}, complete=grader, today=D0)
        self.assertEqual(len(grader.calls), 1)
        self.assertTrue(r["results"][0]["correct"])
        self.assertFalse(r["results"][1]["correct"])
        self.assertEqual(r["graded_by"], "brain")
        self.assertEqual(r["cards_made"], 1)
        self.assertEqual(r["xp"], st.XP_QUIZ_DONE + st.XP_MC + round(st.XP_SHORT * 0.2))
        card = st.cards_due(self.conn, today=D0)[0]
        self.assertIn("confinement", card["front"])
        self.assertIn("p. ", card["back"])
        again = st.grade_quiz(self.conn, q["quiz_id"], {"0": 1}, complete=grader, today=D0)
        self.assertEqual(again["score"], r["score"])
        self.assertIsNone(st.get_quiz(self.conn, q["quiz_id"]))
        quests = {x["id"]: x for x in st.stats(self.conn, today=D0)["quests"]}
        self.assertTrue(quests["quiz"]["done"])

    def test_grade_falls_back_when_model_fails(self):
        q = st.generate_quiz(self.conn, paper_id=1, n=3, complete=FakeModel(MC_OK), rng=random.Random(1))
        r = st.grade_quiz(self.conn, q["quiz_id"], [0, "plasma current and machine size"], complete=FakeModel(RuntimeError("down")), today=D0)
        self.assertEqual(r["correct"], 2)
        self.assertEqual(r["cards_made"], 0)

    def test_offline_cloze_when_model_returns_junk(self):
        q = st.generate_quiz(self.conn, paper_id=1, n=2, complete=FakeModel("no json here"), rng=random.Random(3))
        self.assertEqual(q["mode"], "offline")
        self.assertTrue(all(x["type"] == "short" and "_____" in x["question"] for x in q["questions"]))
        raw = json.loads(self.conn.execute("SELECT questions_json FROM study_quizzes WHERE id = ?", (q["quiz_id"],)).fetchone()[0])
        r = st.grade_quiz(self.conn, q["quiz_id"], [raw[0]["answer"], ""], complete=FakeModel(), today=D0)
        self.assertTrue(r["results"][0]["correct"])
        self.assertFalse(r["results"][1]["correct"])

    def test_no_chunks(self):
        with self.assertRaises(st.StudyError):
            st.generate_quiz(self.conn, paper_id=99, complete=FakeModel(MC_OK))

    def test_tools_registered(self):
        for n in ("start_quiz", "cards_due", "study_stats"):
            self.assertIn(n, T.names())
        r = T.run(self.conn, "study_stats", {})
        self.assertTrue(r["ok"])
        self.assertIn("level", r["result"])

    def test_brief_line(self):
        self.assertEqual(st.brief_line(self.conn, today=D0), "")
        st.add_card(self.conn, "Q", "A", today=D0)
        self.assertTrue(st.brief_line(self.conn, today=D0).startswith("1 review card due"))


if __name__ == "__main__":
    unittest.main()
