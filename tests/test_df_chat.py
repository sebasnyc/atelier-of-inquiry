"""df-chat: everyday chat routing with the brain off — check-ins, reminder times and dates, crossing off, due lists,
course names, exam dates, quick notes, Study room, follow-up merging, maths, small talk."""

import datetime as dt
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import atelier_chatroute as CR
import atelier_commands as C
import atelier_companion as ac
import atelier_courses as courses
import atelier_mathcheck as M
import atelier_presence as P
import atelier_scheduler as sched
import db
import jarvis_engine as je

NOW = dt.datetime(2026, 12, 16, 9, 4)  # a Wednesday morning


def when(text, now=NOW):
    return sched.parse_when(text, now)["due"]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        path = self.d / "t.sqlite"
        db.init_db(path)
        self.conn = db.get_connection(path)
        sched._READY.clear()
        sched.ensure(self.conn)
        for p in (mock.patch.object(ac, "_brain_online", lambda: False), mock.patch.object(je, "VAULT_DIR", self.d / "vault"),
                  mock.patch.object(P, "PATH", self.d / "presence.json"), mock.patch.object(C, "_events", lambda now: None),
                  mock.patch.object(ac, "weather", lambda city=None: {"ok": False})):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.conn.close()
        sched._READY.clear()
        self.tmp.cleanup()

    def say(self, text):
        return ac.route(self.conn, text)

    def skill(self, text):
        r = self.say(text)
        return r["skill"] if r else None

    def reminders(self):
        return [r for r in je.list_memory(self.conn, status="active") if r["category"] == "reminder"]


# ---------------------------------------------------------------------------
class TestCheckins(Base):
    def test_wave_off_silences_scheduled_checkins(self):
        s = sched.Scheduler()
        s.last_checkin = 0
        fired = []
        with mock.patch.object(sched, "_settings", lambda: {"checkin_enabled": True, "checkin_interval_min": 15}), \
                mock.patch.object(sched.hub, "clients", lambda: 1), mock.patch.object(sched, "_present", lambda: True), \
                mock.patch.object(sched, "trigger_checkin", lambda **kw: fired.append(kw)):
            P.checkin("wave_off")
            s._maybe_checkin(time.time())
            self.assertEqual(fired, [])
            self.assertTrue(P.checkins_paused())
            P.checkin("reset")
            self.assertFalse(P.checkins_paused())
            s._maybe_checkin(time.time())
            self.assertEqual(len(fired), 1)

    def test_quiet_mode_also_pauses(self):
        P._set_state(quiet_until=time.time() + 600)
        self.assertTrue(P.checkins_paused())

    def test_late_night_uses_settings(self):
        s = {"late_night_start": "20:00", "late_night_end": "22:00"}
        self.assertTrue(sched.is_late_night(dt.datetime(2026, 1, 1, 21, 0), s))
        self.assertFalse(sched.is_late_night(dt.datetime(2026, 1, 1, 23, 30), s))
        self.assertTrue(sched.is_late_night(dt.datetime(2026, 1, 1, 6, 30), {}))  # defaults 23:00-07:00
        self.assertFalse(sched.is_late_night(dt.datetime(2026, 1, 1, 7, 30), {}))
        with mock.patch.object(sched, "is_late_night", lambda now: True):
            self.assertEqual(sched.trigger_checkin(emit=False)["focus"], "late")
        with mock.patch.object(sched, "is_late_night", lambda now: False):
            self.assertNotEqual(sched.trigger_checkin(emit=False)["focus"], "late")

    def test_how_am_i_doing_is_progress_not_wellness(self):
        self.assertEqual(self.skill("how am I doing"), "progress")
        self.assertEqual(self.skill("how am i doing with my cards"), "progress")
        self.assertIn("Level", self.say("what's my streak")["reply"])
        for t in ("wellness check", "check on me", "I need a stretch break", "hydration check"):
            self.assertEqual(self.skill(t), "checkin", t)


# ---------------------------------------------------------------------------
class TestReminderTimes(unittest.TestCase):
    def test_bare_hours(self):
        self.assertEqual(when("tomorrow at 3 to go to office hours"), dt.datetime(2026, 12, 17, 15, 0))
        self.assertEqual(when("tomorrow at 7 to run"), dt.datetime(2026, 12, 17, 7, 0))
        self.assertEqual(when("at 10 to call mom"), dt.datetime(2026, 12, 16, 10, 0))
        self.assertEqual(when("at 8 to review"), dt.datetime(2026, 12, 16, 20, 0))  # 8 AM already gone
        self.assertEqual(when("at 3 to x"), dt.datetime(2026, 12, 16, 15, 0))
        self.assertEqual(when("at 3 am tomorrow to x"), dt.datetime(2026, 12, 17, 3, 0))
        self.assertEqual(when("tonight at 9 to email"), dt.datetime(2026, 12, 16, 21, 0))
        self.assertEqual(when("at noon to eat"), dt.datetime(2026, 12, 16, 12, 0))
        self.assertEqual(when("at midnight to sleep"), dt.datetime(2026, 12, 17, 0, 0))
        self.assertEqual(when("tomorrow morning at 5 to fly"), dt.datetime(2026, 12, 17, 5, 0))
        self.assertEqual(sched.parse_when("every monday at 3 to lab", NOW)["due"], dt.datetime(2026, 12, 21, 15, 0))

    def test_dates(self):
        self.assertEqual(when("on the 20th to pay rent"), dt.datetime(2026, 12, 20, 9, 0))
        self.assertEqual(when("on the 5th to x"), dt.datetime(2027, 1, 5, 9, 0))
        self.assertEqual(when("on 1/5 to register"), dt.datetime(2027, 1, 5, 9, 0))
        self.assertEqual(when("dec 31 to back up"), dt.datetime(2026, 12, 31, 9, 0))
        self.assertEqual(when("the 3rd of march to x"), dt.datetime(2027, 3, 3, 9, 0))
        self.assertEqual(when("this friday at 5 to submit"), dt.datetime(2026, 12, 18, 17, 0))
        self.assertEqual(when("next tuesday to bring it"), dt.datetime(2026, 12, 22, 9, 0))
        p = sched.parse_when("on 1/5 to register for classes", NOW)
        self.assertEqual(p["text"], "register for classes")
        self.assertEqual(sched.parse_when("do 1/2 of the homework tomorrow", NOW)["text"], "do 1/2 of the homework")


class TestReminderRouting(Base):
    def test_dated_reminders_route_and_schedule(self):
        for t in ("remind me on the 20th to pay rent", "remind me on 1/5 to register for classes", "remind me dec 31 to back up my laptop",
                  "remind me this friday at 5 to submit the lab report", "remind me next tuesday to bring the multimeter"):
            r = self.say(t)
            self.assertEqual(r["skill"], "reminder_add", t)
        rows = self.conn.execute("SELECT COUNT(*) FROM companion_schedule WHERE kind = 'reminder' AND status = 'active'").fetchone()[0]
        self.assertEqual(rows, 5)  # every one has a due time, none silently dropped
        r = self.say("remind me tomorrow at 3 to go to office hours")
        self.assertIn("3 PM", r["reply"])


# ---------------------------------------------------------------------------
class TestDone(Base):
    def setUp(self):
        super().setUp()
        sched.add_reminder(self.conn, "email Prof Ardebili about BARS", None)
        sched.add_reminder(self.conn, "email Leon about the ideathon", None)
        sched.add_reminder(self.conn, "submit the lab report", None)

    def open(self):
        return sorted(r["content"] for r in self.reminders())

    def test_best_match_wins(self):
        r = self.say("cross off email prof ardebili")
        self.assertEqual(r["skill"], "reminder_done")
        self.assertIn("Ardebili", r["reply"])
        self.assertEqual(self.open(), ["email Leon about the ideathon", "submit the lab report"])

    def test_tie_asks(self):
        r = self.say("mark email done")
        self.assertIn("Which one", r["reply"])
        self.assertEqual(len(self.open()), 3)

    def test_weak_match_refused(self):
        r = self.say("cross off email the dean about parking")
        self.assertIn("couldn't find", r["reply"])
        self.assertEqual(len(self.open()), 3)

    def test_implicit_done(self):
        self.assertEqual(self.say("I finished the lab report")["skill"], "reminder_done")
        self.assertNotIn("submit the lab report", self.open())
        self.assertIsNone(self.say("I finished reading the tokamak paper"))

    def test_check_words_dont_cross_off(self):
        for t in ("check my answer: derivative of x^3 is 3x^2", "check arxiv", "check my notes for bootstrap current"):
            r = self.say(t)
            self.assertNotEqual(r and r["skill"], "reminder_done", t)
        self.assertEqual(self.skill("check arxiv"), "arxiv_news")
        self.assertEqual(self.skill("check my notes for bootstrap current"), "search")
        self.assertEqual(len(self.open()), 3)

    def test_other_done_forms(self):
        self.assertEqual(self.skill("check off the lab report"), "reminder_done")
        self.assertEqual(self.skill("delete the reminder about leon"), "reminder_done")
        self.assertEqual(self.open(), ["email Prof Ardebili about BARS"])


# ---------------------------------------------------------------------------
class TestDueList(Base):
    def test_lists_and_windows(self):
        now = dt.datetime.now()
        sched.add_reminder(self.conn, "pay rent", now + dt.timedelta(days=2))
        sched.add_reminder(self.conn, "renew passport", now + dt.timedelta(days=40))
        for t in ("what reminders do I have", "show my reminders", "any reminders?", "what do I need to do today"):
            self.assertEqual(self.skill(t), "reminder_list", t)
        allr = self.say("what reminders do I have")["reply"]
        self.assertIn("pay rent", allr)
        self.assertIn("renew passport", allr)
        wk = self.say("what's due this week")["reply"]
        self.assertIn("pay rent", wk)
        self.assertNotIn("passport", wk)
        self.assertIn("Nothing due", self.say("what's due tomorrow")["reply"]) if (now + dt.timedelta(days=2)).date() != (now + dt.timedelta(days=1)).date() else None

    def test_exams_in_list(self):
        day = dt.date.today() + dt.timedelta(days=4)
        CR.save_exam(self.conn, "calc3", "midterm", day)
        self.assertIn("Calc III midterm", self.say("what's due this week")["reply"])
        self.assertEqual(self.skill("what's coming up"), "next_up")


# ---------------------------------------------------------------------------
class TestCourses(Base):
    def test_aliases(self):
        cases = {"calc 3": "calc3", "calc III": "calc3", "Calculus 3": "calc3", "physics 2": "phys2", "phys 2": "phys2", "Physics II": "phys2",
                 "lin alg": "linalg", "linear alg": "linalg", "diffeq": "ode", "diff eq": "ode", "ODE": "ode", "orgo": "orgo",
                 "organic chem": "orgo", "my calc 3 class": "calc3"}
        for k, v in cases.items():
            self.assertEqual(courses.alias_slug(k), v, k)
            self.assertEqual(courses.resolve(self.conn, k)["slug"], v, k)
        self.assertIsNone(courses.alias_slug("calc 2"))
        self.assertEqual(courses.find_alias("my Calc III midterm is march 3")[0], "calc3")

    def test_exam_date_sets_reminders(self):
        r = self.say("my Calc 3 exam is on feb 20")
        self.assertEqual(r["skill"], "exam")
        self.assertTrue(r["reply"].startswith("Saved: Calc III exam on"))
        self.assertEqual(r["reply"].count("\n"), 0)
        c = courses.get(self.conn, "calc3")
        day = dt.date.fromisoformat(c["exam_date"])
        self.assertEqual((day.month, day.day), (2, 20))
        dues = sorted(dt.datetime.fromisoformat(m["due_at"]) for m in self.reminders())
        self.assertEqual([d.date() for d in dues], [day - dt.timedelta(days=3), day])
        self.assertEqual(dues[1].time(), dt.time(8, 0))
        r = self.say("Calc III midterm march 3")  # replaces, old reminders cleared
        self.assertIn("midterm", r["reply"])
        self.assertIn("Replaces", r["reply"])
        self.assertEqual(len(self.reminders()), 2)
        self.assertIn("Mar 3", self.say("when is my calc 3 exam")["reply"])

    def test_other_exam_forms(self):
        self.assertEqual(self.skill("my physics 2 final is may 18"), "exam")
        self.assertEqual(self.skill("lin alg quiz on feb 12"), "exam")
        r = self.say("I have an orgo exam on march 10 at 9am")
        self.assertIn("9 AM", r["reply"])
        self.assertIn("Which class", self.say("I have an exam tomorrow")["reply"])
        self.assertIsNone(self.say("my calc 3 exam went well"))
        self.assertIsNone(self.say("the final answer is 42"))
        self.assertIn("exams coming up", self.say("when are my exams")["reply"])

    def test_quiz_on_course_passes_course(self):
        seen = {}

        def fake(conn, name, args):
            seen.update(args)
            return {"ok": False, "result": "error: nothing indexed"}

        with mock.patch.object(C, "_run_tool", fake):
            self.say("quiz me on calc III")
        self.assertEqual(seen, {"course": "Calc III"})

    def test_open_course(self):
        r = self.say("open calc 3")
        self.assertEqual(r["skill"], "course")
        self.assertEqual(r["ui_actions"][0]["course"], "calc3")
        self.assertEqual(self.skill("open my orgo shelf"), "course")


# ---------------------------------------------------------------------------
class TestNotes(Base):
    def test_create_notes(self):
        r = self.say("add a note: ELM suppression via RMP coils works best at low collisionality")
        self.assertEqual(r["skill"], "note")
        r2 = self.say("new note ELM suppression ideas")
        self.assertIn("ELM suppression ideas", r2["reply"])
        self.assertTrue((self.d / "vault" / "Notes" / "ELM suppression ideas.md").is_file())
        self.assertEqual(self.skill("note that the Debye length scales with sqrt(T/n)"), "note")
        self.assertEqual(self.skill("take a note: buy more PLA filament"), "note")
        body = (self.d / "vault" / "Notes" / "Buy more PLA filament.md").read_text(encoding="utf-8")
        self.assertIn("Buy more PLA filament", body)
        r3 = self.say("add a note: buy more PLA filament")  # same title appends
        self.assertIn("Added to", r3["reply"])
        self.assertEqual(self.skill("note to self: call the lab"), "reminder_add")
        self.assertEqual(self.skill("remember that my lab partner is Leon"), "remember")


# ---------------------------------------------------------------------------
class TestRoomsAndStudy(Base):
    def test_open_study(self):
        for t in ("open study", "open the study room", "take me to study", "go to my flashcards"):
            r = self.say(t)
            self.assertEqual(r["skill"], "room", t)
            self.assertEqual(r["ui_actions"][0]["room"], "study")
        self.assertTrue(C._is_room("study"))

    def test_cards_session_timers(self):
        r = self.say("review my flashcards")
        self.assertEqual(r["skill"], "cards")
        self.assertEqual(r["ui_actions"][0]["room"], "study")
        r = self.say("study orgo for an hour")
        self.assertEqual(r["skill"], "study_session")
        self.assertIn("60-minute", r["reply"])
        self.assertIn("Organic Chemistry", r["reply"])
        self.assertIn("already", self.say("let's study")["reply"])
        self.assertEqual(self.skill("end the study session"), "study_session")
        self.assertIsNone(self.say("study the bootstrap current"))
        self.assertEqual(self.say("how long is left on my timer")["reply"], "No timers running.")
        sched.add_timer(self.conn, 600, "tea")
        self.assertIn("left on tea", self.say("how much time is left")["reply"])

    def test_deadline(self):
        r = self.say("my lab report is due tomorrow at 5")
        self.assertEqual(r["skill"], "reminder_add")
        self.assertIn("5 PM", r["reply"])


# ---------------------------------------------------------------------------
class TestFollowups(unittest.TestCase):
    def test_merge_only_real_followups(self):
        h = [{"role": "user", "content": "summarize the newest plasma paper"}]
        q = je._build_retrieval_query("explain the bootstrap current simply", h)
        self.assertNotIn("plasma", q)
        self.assertIn("bootstrap", q)
        for t in ("explain that more simply", "why", "tell me more", "what about ITER", "how does it work"):
            self.assertIn("plasma", je._build_retrieval_query(t, h), t)
        self.assertNotIn("plasma", je._build_retrieval_query("why does the bootstrap current exist", h))


# ---------------------------------------------------------------------------
@unittest.skipUnless(M.available(), "SymPy not installed")
class TestMath(Base):
    def test_math_routes(self):
        cases = {"solve y'' + 4y = 0": "C1 sin(2x)", "eigenvalues of [[2,1],[1,2]]": "Eigenvalues: 1, 3",
                 "integrate x^2 sin(x)": "2x sin(x)", "derivative of x^3": "3x^2",
                 "check my answer: derivative of x^3 is 3x^2": "Yes", "check my answer: derivative of x^3 is 3x": "Not quite",
                 "solve x^2 - 5x + 6 = 0": "x = 2 or x = 3", "find the determinant of [[1,2],[3,4]]": "-2",
                 "what's the limit of sin(x)/x as x goes to 0": "1"}
        for t, want in cases.items():
            r = self.say(t)
            self.assertEqual(r["skill"], "math", t)
            self.assertIn(want, r["reply"], t)
        for t in ("solve this problem for me", "integrate the new papers into my library"):
            self.assertIsNone(self.say(t), t)

    def test_prefers_study_answer(self):
        with mock.patch.object(M, "answer", lambda text: "from answer()", create=True):
            self.assertEqual(self.say("derivative of x^3")["reply"], "from answer()")


class TestMathNoSympy(Base):
    def test_plain_message(self):
        with mock.patch.object(M, "available", lambda: False):
            r = self.say("derivative of x^3")
        self.assertEqual(r["skill"], "math")
        self.assertIn("SymPy", r["reply"])


# ---------------------------------------------------------------------------
class TestSmalltalk(Base):
    def test_offline_and_online(self):
        self.assertEqual(self.say("hey")["reply"], "Hey. What are we working on?")
        self.assertEqual(self.say("thank you so much")["reply"], "Anytime.")
        r = self.say("nice, thanks")
        self.assertEqual(r["skill"], "smalltalk")
        with mock.patch.object(ac, "_brain_online", lambda: True):
            self.assertIsNone(self.say("thanks"))
            self.assertIsNone(self.say("I'm tired"))


if __name__ == "__main__":
    unittest.main()
