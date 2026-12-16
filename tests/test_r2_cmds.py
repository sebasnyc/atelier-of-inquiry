"""r2-cmds: instant command layer, reminder fixes, snooze/undo, calendar anchors, find file, palette, templates."""

import datetime as dt
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import atelier_commands as C
import atelier_companion as ac
import atelier_pc as pc
import atelier_scheduler as sched
import atelier_tools as T
import db
from tests._fakes import FakeWin


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        path = self.d / "t.sqlite"
        db.init_db(path)
        self.conn = db.get_connection(path)
        sched._READY.clear()
        sched.ensure(self.conn)
        self.cfg = {}
        self.w = FakeWin()
        self.launched = []
        exe = self.d / "Spotify.exe"
        exe.write_bytes(b"MZ")
        self.cfg["pc_apps"] = [{"name": "Spotify", "path": str(exe)}]
        self.start = self.d / "Start Menu"
        self.start.mkdir()
        for p in (mock.patch.object(pc, "W", self.w), mock.patch.object(pc, "LOG_PATH", self.d / "log.json"),
                  mock.patch.object(pc, "settings", lambda: self.cfg), mock.patch.object(pc, "start_menu_dirs", lambda: [self.start]),
                  mock.patch.object(pc, "_launch", self.launched.append),
                  mock.patch.object(C, "PICKS_PATH", self.d / "picks.json"), mock.patch.object(C, "TEMPLATES_PATH", self.d / "tpl.json"),
                  mock.patch.object(C, "_events", lambda now: None)):
            p.start()
            self.addCleanup(p.stop)
        C._APPS_CACHE.update(t=0.0, apps=[])
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.conn.close()
        sched._READY.clear()
        self.tmp.cleanup()

    def say(self, text):
        return ac.route(self.conn, text)

    def active(self):
        return [dict(r) for r in self.conn.execute("SELECT * FROM companion_schedule WHERE kind='reminder' AND status='active' ORDER BY id")]


# ---------------------------------------------------------------------------
class TestTemplates(unittest.TestCase):
    def test_compile(self):
        cases = [("pause [the] [(music|song)]", ["pause", "pause the music", "pause music"], ["pausemusic", "pause thesong"]),
                 ("[turn] [the] (volume|sound|it) up", ["volume up", "turn the volume up", "turn it up"], ["turnit up"]),
                 ("open {app}", ["open spotify"], ["opened", "open"]),
                 ("(where('s| is)) [me] {q}", ["where's my stl", "where is the file"], ["whereis x"]),
                 ("volume {n:int}", ["volume 30", "volume thirty", "volume forty-five"], ["volume loud"]),
                 ("{d:dur} timer", ["25 minute timer", "an hour timer", "1 hour and 30 minutes timer"], ["big timer"])]
        for t, ok, bad in cases:
            p = C.compile_template(t)
            for x in ok:
                self.assertTrue(p.match(x), (t, x))
            for x in bad:
                self.assertFalse(p.match(x), (t, x))

    def test_expand_and_numbers(self):
        self.assertEqual(sorted(C.expand("pause [the] (music|song)")), ["pause music", "pause song", "pause the music", "pause the song"])
        self.assertEqual(C.expand("open {app}"), [])
        self.assertEqual([C.to_int(x) for x in ("30", "thirty", "forty-five", "twenty one", "nope")], [30, 30, 45, 21, None])

    def test_tiers(self):
        it, slots, conf = C.match("pause the music")
        self.assertEqual((it.name, conf), ("media_pause", 1.0))
        it, slots, conf = C.match("could you pause the music please")
        self.assertEqual((it.name, conf), ("media_pause", 0.96))
        it, slots, conf = C.match("pause the musik")  # whisper near-miss snaps
        self.assertEqual(it.name, "media_pause")
        self.assertTrue(C.MEDIUM <= conf < C.HIGH)
        self.assertIsNone(C.match("tell me about tokamak confinement scaling laws"))
        it, slots, _ = C.match("volume 35")
        self.assertEqual((it.name, slots["n"]), ("volume_set", "35"))

    def test_registry_examples_match_themselves(self):
        for it in C.INTENTS:
            self.assertIn(it.name, [h[0].name for h in C.matches(it.example)], it.example)


# ---------------------------------------------------------------------------
class TestReminderFixes(Base):
    PHRASES = [
        ("remind me in 10 minutes to stretch", "stretch", 600),
        ("remind me in an hour to call mom", "call mom", 3600),
        ("remind me in 90 seconds to check the oven", "check the oven", 90),
        ("remind me to drink water in 45 minutes", "drink water", 2700),
        ("remind me in half an hour to move the laundry", "move the laundry", 1800),
    ]

    def test_relative(self):
        for text, what, secs in self.PHRASES:
            t0 = time.time()
            r = self.say(text)
            self.assertEqual(r["skill"], "reminder_add", text)
            row = self.active()[-1]
            self.assertEqual(row["text"], what, text)
            self.assertAlmostEqual(row["due_ts"] - t0, secs, delta=3, msg=text)

    def test_clock_and_days(self):
        now = dt.datetime.now()
        for text, what, check in [
            ("remind me at 3pm to email Ardebili", "email Ardebili", lambda d: (d.hour, d.minute) == (15, 0)),
            ("remind me at 15:30 to start the lab", "start the lab", lambda d: (d.hour, d.minute) == (15, 30)),
            ("remind me tomorrow at 9 to submit the ODE homework", "submit the ODE homework",
             lambda d: d.date() == now.date() + dt.timedelta(days=1) and d.hour in (9, 21)),
            ("remind me on Friday at 10am to print the rocket fins", "print the rocket fins", lambda d: d.weekday() == 4 and d.hour == 10),
            ("remind me at 7 to check the print", "check the print", lambda d: d.hour in (7, 19)),
        ]:
            r = self.say(text)
            self.assertEqual(r["skill"], "reminder_add", text)
            row = self.active()[-1]
            self.assertEqual(row["text"], what, text)
            self.assertTrue(check(dt.datetime.fromtimestamp(row["due_ts"])), text)

    def test_arxiv_my_library(self):
        self.enterContext(mock.patch.object(sched, "arxiv_meta", lambda aid: None))
        for text in ("add arXiv 2401.12345 to my library", "add arxiv 2401.12345 to the library", "add 2401.12345"):
            r = self.say(text)
            self.assertEqual(r["skill"], "arxiv", text)
            self.assertEqual(r["pending_actions"][0]["params"]["arxiv_id"], "2401.12345")

    def test_named_timer_cancel(self):
        self.say("set a timer for 5 minutes for tea")
        self.say("set a timer for 20 minutes for pasta")
        r = self.say("cancel the tea timer")
        self.assertEqual(r["skill"], "timer_cancel")
        self.assertIn("Tea", r["reply"])
        left = [t["text"] for t in sched.list_timers(self.conn)]
        self.assertEqual(left, ["pasta"])
        self.assertIn("No soup timer", self.say("stop the soup timer")["reply"])
        self.assertEqual(self.say("cancel all timers")["reply"], "Timer cancelled.")
        self.assertEqual(sched.list_timers(self.conn), [])


# ---------------------------------------------------------------------------
class TestInstant(Base):
    def test_media_and_volume(self):
        VK = pc.VK
        for text, call in [("pause the music", ("vk", VK["play_pause"])), ("play music", ("vk", VK["play_pause"])),
                           ("next song", ("vk", VK["next"])), ("skip this track", ("vk", VK["next"])),
                           ("previous track", ("vk", VK["previous"])), ("mute the sound", ("vk", VK["mute"]))]:
            self.w.calls.clear()
            r = self.say(text)
            self.assertIn(call, self.w.calls, text)
            self.assertEqual(r["pending_actions"], [], text)
        self.say("volume 30")
        self.assertAlmostEqual(self.w.vol, 0.30)
        self.say("set the volume to seventy percent")
        self.assertAlmostEqual(self.w.vol, 0.70)
        self.say("turn it down by 20")
        self.assertAlmostEqual(self.w.vol, 0.50)
        self.say("louder")
        self.assertAlmostEqual(self.w.vol, 0.60)

    def test_more_phrasings(self):
        self.say("set volume to 45%")
        self.assertAlmostEqual(self.w.vol, 0.45)
        r = self.say("pomodoro")
        self.assertEqual(sched.list_timers(self.conn)[-1]["seconds"], 1500)
        self.assertIn("pomodoro", r["reply"])
        r = self.say("open github.com")
        self.assertEqual(r["pending_actions"][0]["params"], {"url": "https://github.com"})
        self.assertNotEqual(self.say("open settings")["skill"], "settings")
        self.assertIsNone(self.say("stop"))  # bare "stop" stays with barge-in / the brain

    def test_existing_skills_not_stolen(self):
        self.assertEqual(self.say("mute")["skill"], "mute")  # Atelier's own voice, not the PC
        self.assertEqual(self.say("open the library")["skill"], "room")
        self.assertEqual(self.say("open the concept map")["skill"], "room")
        self.assertEqual(self.say("close the library")["skill"], "room_close")
        self.assertEqual(self.say("go to sleep")["skill"], "sleep")
        self.assertEqual(self.say("switch to dark mode")["skill"], "theme")
        self.assertEqual(self.say("status")["skill"], "status")
        self.assertEqual(self.say("run diagnostics")["skill"], "status")

    def test_open_close_lock_ask_first(self):
        r = self.say("open spotify")
        self.assertEqual(r["pending_actions"][0]["action"], "pc_open_app")
        self.assertEqual(self.launched, [])
        self.cfg["trusted_actions"] = ["open_app"]
        self.say("launch spotify")
        self.assertEqual(len(self.launched), 1)
        self.cfg["trusted_actions"] = ["open_app", "lock_screen", "pc_lock_screen", "close_window", "pc_close_window"]
        r = self.say("lock the pc")
        self.assertEqual(r["pending_actions"][0]["action"], "pc_lock_screen")
        self.assertNotIn(("lock",), self.w.calls)
        r = self.say("close obsidian")
        self.assertEqual(r["pending_actions"][0]["action"], "pc_close_window")
        self.assertNotIn(("close", 4), self.w.calls)

    def test_switch(self):
        r = self.say("switch to spotify")
        self.assertIn(("focus", 2), self.w.calls)
        self.assertIn("Switched", r["reply"])

    def test_settings_page(self):
        r = self.say("open bluetooth settings")
        self.assertEqual(r["pending_actions"][0], {"action": "pc_open_settings", "label": "Open Settings: Bluetooth & devices",
                                                   "params": {"page": "bluetooth"}})
        self.assertIn("pc_open_settings", T.CONFIRMED)
        self.assertEqual(C.settings_lookup("wifi"), "wifi")
        self.assertEqual(C.settings_lookup("night light"), "nightlight")
        self.assertIsNone(C.settings_lookup("zzqx"))
        for k, (title, uri, kw) in C.SETTINGS.items():
            self.assertRegex(uri, r"^ms-settings:[a-z-]+$")

    def test_timer_shortcut_and_chain(self):
        r = self.say("25 minute timer and play music")
        self.assertEqual(r["skill"], "chain")
        self.assertEqual(r["parts"], ["timer", "media"])
        self.assertEqual(sched.list_timers(self.conn)[0]["seconds"], 1500)
        self.assertIn(("vk", pc.VK["play_pause"]), self.w.calls)
        r = self.say("pause the music, then volume 20")
        self.assertEqual(r["parts"], ["media", "volume"])
        self.assertIn("timer", [a["type"] for a in self.say("set a 10 minute timer then skip this song")["ui_actions"]])

    def test_chain_needs_every_part(self):
        r = self.say("remind me to buy milk and eggs")
        self.assertEqual(r["skill"], "reminder_add")
        self.assertEqual(self.active()[-1:] or [None], [None])  # no time -> list only
        self.assertIn("milk and eggs", r["reply"])
        r = self.say("set a timer for an hour and a half")
        self.assertEqual(sched.list_timers(self.conn)[-1]["seconds"], 5400)

    def test_quiz_and_screen(self):
        with mock.patch.object(T, "run", return_value={"ok": True, "result": json.dumps({"quiz_id": 1, "title": "Tokamaks", "questions": ["1", "2"]}),
                                                       "summary": "quiz", "ui_actions": [{"type": "open_room", "room": "study"}],
                                                       "pending_actions": []}) as run:
            r = self.say("quiz me on tokamaks")
            run.assert_called_with(self.conn, "start_quiz", {"topic": "tokamaks"})
            self.assertIn("2 questions", r["reply"])
        with mock.patch.object(T, "run", return_value={"ok": True, "result": "Active window: VS Code", "summary": "title only",
                                                       "pending_actions": [], "ui_actions": []}) as run:
            r = self.say("what's on my screen")
            self.assertEqual(run.call_args[0][1], "screen_context")
            self.assertIn("VS Code", r["reply"])

    def test_brain_gets_the_rest(self):
        for text in ("explain the grad-shafranov equation", "make it 15", "undo", "find papers on stellarators"):
            r = self.say(text)
            self.assertTrue(r is None or r["skill"] == "search", text)


# ---------------------------------------------------------------------------
class TestSnoozeUndo(Base):
    def test_undo_add(self):
        self.say("remind me in 10 minutes to stretch")
        mem = self.active()[-1]["mem_id"]
        r = self.say("undo that")
        self.assertIn("Removed", r["reply"])
        self.assertEqual(self.active(), [])
        self.assertIsNone(self.conn.execute("SELECT 1 FROM jarvis_memory WHERE id=?", (mem,)).fetchone())
        self.assertIsNone(self.say("undo"))  # nothing left of ours

    def test_make_it_relative_and_clock(self):
        self.say("remind me in 10 minutes to stretch")
        t0 = time.time()
        r = self.say("make it 15")
        self.assertEqual(r["skill"], "change")
        self.assertAlmostEqual(self.active()[-1]["due_ts"] - t0, 900, delta=3)
        self.say("remind me at 3pm to email Leon")
        self.say("make it 5")
        d = dt.datetime.fromtimestamp(self.active()[-1]["due_ts"])
        self.assertIn(d.hour, (5, 17))
        before = self.active()[-1]["due_ts"]
        self.say("push it to tomorrow")
        after = dt.datetime.fromtimestamp(self.active()[-1]["due_ts"])
        self.assertEqual(after.date(), dt.date.today() + dt.timedelta(days=1))
        self.assertEqual((after.hour, after.minute), (dt.datetime.fromtimestamp(before).hour, dt.datetime.fromtimestamp(before).minute))
        self.say("push it back an hour")
        self.assertEqual(dt.datetime.fromtimestamp(self.active()[-1]["due_ts"]), after + dt.timedelta(hours=1))
        r = self.say("undo")
        self.assertEqual(dt.datetime.fromtimestamp(self.active()[-1]["due_ts"]), after)
        self.assertIn("Put", r["reply"])

    def test_snooze_fired(self):
        self.say("remind me in 10 minutes to stretch")
        row = self.active()[-1]
        s = sched.Scheduler()
        pushed = []
        sched.hub.listen(pushed.append)
        self.addCleanup(sched.hub.unlisten, pushed.append)
        s.tick(self.conn, now=row["due_ts"] + 1)
        ev = [e for e in pushed if e["type"] == "reminder"][-1]
        self.assertEqual(ev["actions"][0]["op"], "snooze")
        self.assertEqual(self.active(), [])
        t0 = time.time()
        r = self.say("snooze 10")
        self.assertIn("Snoozed", r["reply"])
        new = self.active()[-1]
        self.assertAlmostEqual(new["due_ts"] - t0, 600, delta=3)
        self.assertEqual(new["text"], "stretch")
        self.say("undo the snooze")
        self.assertEqual(self.active(), [])

    def test_snooze_endpoint(self):
        self.say("remind me in 10 minutes to stretch")
        row = self.active()[-1]
        sched.Scheduler().tick(self.conn, now=row["due_ts"] + 1)
        res, code = C.api_post(self.conn, "/api/companion/reminder-action", {"op": "snooze", "schedule_id": row["id"], "minutes": 30})
        self.assertEqual(code, 200)
        self.assertAlmostEqual(res["reminder"]["due_ts"] - time.time(), 1800, delta=3)
        res, code = C.api_post(self.conn, "/api/companion/reminder-action", {"op": "done", "schedule_id": res["reminder"]["id"]})
        self.assertEqual(code, 200)
        self.assertEqual(self.active(), [])
        self.assertEqual(C.api_post(self.conn, "/api/companion/reminder-action", {"op": "snooze", "schedule_id": 999})[1], 404)
        self.assertEqual(C.api_post(self.conn, "/api/companion/reminder-action", {"op": "zap", "schedule_id": row["id"]})[1], 400)

    def test_snooze_nothing(self):
        self.assertIn("no reminder", self.say("snooze")["reply"])

    def test_timer_make_it(self):
        self.say("set a timer for 10 minutes")
        self.say("make it 15")
        ts = sched.list_timers(self.conn)
        self.assertEqual([t["seconds"] for t in ts], [900])
        self.say("undo")
        self.assertEqual(sched.list_timers(self.conn), [])


# ---------------------------------------------------------------------------
class TestCalendarAnchor(Base):
    def ev(self, title, start, mins=75):
        return {"title": title, "start": start, "end": start + dt.timedelta(minutes=mins), "all_day": False}

    def setUp(self):
        super().setUp()
        self.now = dt.datetime.now().astimezone().replace(second=0, microsecond=0)
        self.evs = [self.ev("Team sync", self.now + dt.timedelta(hours=1), 30),
                    self.ev("MAT 302 ODE class", self.now + dt.timedelta(hours=3)),
                    self.ev("Physics II lecture", self.now + dt.timedelta(hours=26))]

    def anchor(self, raw):
        return C.anchored_reminder(self.conn, raw, now=self.now, events=self.evs)

    def test_after_class(self):
        r = self.anchor("call mom after ODE class")
        self.assertIn("call mom", r["reply"])
        due = dt.datetime.fromtimestamp(self.active()[-1]["due_ts"]).astimezone()
        self.assertEqual(due, (self.evs[1]["end"]).astimezone())

    def test_before_next_meeting(self):
        r = self.anchor("grab the charger before my next meeting")
        due = dt.datetime.fromtimestamp(self.active()[-1]["due_ts"]).astimezone()
        self.assertEqual(due, self.evs[0]["start"] - dt.timedelta(minutes=10))
        self.assertIn("10 minutes before Team sync", r["reply"])
        self.anchor("review notes 30 minutes before physics")
        due = dt.datetime.fromtimestamp(self.active()[-1]["due_ts"]).astimezone()
        self.assertEqual(due, self.evs[2]["start"] - dt.timedelta(minutes=30))

    def test_next_class(self):
        self.anchor("stretch when my next class ends")
        due = dt.datetime.fromtimestamp(self.active()[-1]["due_ts"]).astimezone()
        self.assertEqual(due, self.evs[1]["end"])

    def test_not_an_anchor(self):
        self.assertIsNone(self.anchor("call mom when I get home"))
        self.assertIsNone(self.anchor("submit the report before friday"))
        self.assertIsNone(self.anchor("eat after 5pm"))
        self.assertIn("don't see", self.anchor("study before the chem exam")["reply"])

    def test_no_calendar(self):
        r = self.say("remind me to call mom after ODE class")
        self.assertIn("can't see your calendar", r["reply"])
        self.assertEqual(self.active(), [])
        r = self.say("remind me to stretch after dinner")
        self.assertEqual(r["skill"], "reminder_add")

    def test_through_route(self):
        with mock.patch.object(C, "_events", lambda now: self.evs):
            r = self.say("remind me after ODE class to call mom")
        self.assertIn("call mom", r["reply"])
        self.assertEqual(self.active()[-1]["text"], "call mom")


# ---------------------------------------------------------------------------
class TestFindFile(Base):
    def setUp(self):
        super().setUp()
        self.root = self.d / "Documents"
        (self.root / "rocket").mkdir(parents=True)
        (self.root / "gauntlet" / "v2").mkdir(parents=True)
        (self.root / ".git").mkdir()
        now = time.time()
        self.files = {"rocket/L1 cert rocket.ork": now - 86400, "rocket/old.ork": now - 20 * 86400,
                      "gauntlet/v2/gauntlet_forearm.stl": now - 3600, "gauntlet/notes.md": now,
                      "ODE homework 3.pdf": now - 7200, ".git/gauntlet.stl": now}
        for rel, mt in self.files.items():
            p = self.root / rel
            p.write_text("x")
            os.utime(p, (mt, mt))
        self.cfg["pc_folders"] = [str(self.root)]

    def test_find(self):
        y = dt.datetime.now()
        res = C.find_files("the OpenRocket file from yesterday", roots=[self.root], now=y)
        self.assertEqual([h["name"] for h in res["hits"]], ["L1 cert rocket.ork"])
        res = C.find_files("the gauntlet STL", roots=[self.root])
        self.assertEqual([h["name"] for h in res["hits"]], ["gauntlet_forearm.stl"])  # .git skipped
        res = C.find_files("ode homework pdf", roots=[self.root])
        self.assertEqual(res["hits"][0]["name"], "ODE homework 3.pdf")

    def test_voice(self):
        r = self.say("where's my gauntlet stl")
        self.assertEqual(r["skill"], "find_file")
        self.assertEqual(r["pending_actions"][0]["action"], "pc_open_path")
        r = self.say("open the openrocket file from yesterday")
        self.assertIn("L1 cert rocket.ork", r["reply"])
        self.assertIn("Confirm below", r["reply"])
        self.assertEqual(self.launched, [])
        self.assertIn("Nothing matching", self.say("find the jukebox stl")["reply"])

    def test_never_deletes(self):
        src = Path(C.__file__).read_text()
        for bad in ("os.remove", "unlink(", "shutil", "rmtree", "os.rename", ".rename("):
            self.assertNotIn(bad, src)


# ---------------------------------------------------------------------------
class TestPalette(Base):
    def test_scorer(self):
        self.assertEqual(C.fuzzy_score("spot", "Spotify"), C.fuzzy_score("spot", "Spotify"))
        self.assertGreater(C.fuzzy_score("spot", "Spotify"), C.fuzzy_score("spot", "Microsoft Teams Spot"))
        self.assertGreater(C.fuzzy_score("vsc", "Visual Studio Code"), 0.8)
        self.assertGreaterEqual(C.fuzzy_score("blue", "Bluetooth & devices settings"), 0.88)
        self.assertEqual(C.fuzzy_score("zzz", "Spotify"), 0.0)

    def test_palette_shape_and_ranking(self):
        C._APPS_CACHE.update(t=time.time(), apps=["Spotify", "Visual Studio Code", "Valorant", "Steam"])
        res = C.palette("vsc")
        self.assertEqual(res["items"][0]["title"], "Visual Studio Code")
        self.assertEqual(res["items"][0]["run"], {"type": "confirm", "action": "pc_open_app", "params": {"name": "Visual Studio Code"}})
        self.assertEqual(res["items"][-1]["kind"], "ask")
        for it in res["items"]:
            self.assertEqual(set(it), {"id", "kind", "title", "subtitle", "score", "run"})
        res = C.palette("bluetooth")
        self.assertEqual(res["items"][0]["id"], "setting:bluetooth")
        res = C.palette("pause")
        self.assertEqual(res["items"][0]["run"], {"type": "say", "text": "pause the music"})
        # re-rank by picks: "s" ties Spotify/Steam until Steam gets picked
        first = C.palette("st")["items"][0]["id"]
        other = "app:steam" if first != "app:steam" else "app:spotify"
        for _ in range(3):
            C.record_pick(other, "st")
        self.assertEqual(C.palette("st")["items"][0]["id"], other)
        self.assertTrue((self.d / "picks.json").exists())
        none = C.palette("")
        self.assertTrue(none["items"] and none["items"][-1]["kind"] != "ask")

    def test_no_unsafe_confirm_items(self):
        acts = {it["run"].get("action") for it in C.catalog() if it["run"]["type"] == "confirm"}
        self.assertFalse(acts & {"pc_lock_screen", "pc_close_window"})

    def test_api(self):
        res, code = C.api_get("/api/palette", {"q": ["wifi"], "limit": ["3"]})
        self.assertEqual(code, 200)
        self.assertLessEqual(len(res["items"]), 4)
        self.assertEqual(C.api_post(self.conn, "/api/palette/pick", {"id": "setting:wifi", "q": "wifi"})[1], 200)
        self.assertEqual(C.api_post(self.conn, "/api/palette/pick", {})[1], 400)
        self.assertIsNone(C.api_get("/api/other", {}))


# ---------------------------------------------------------------------------
class TestPromptTemplates(Base):
    def test_defaults_and_fill(self):
        ts = {t["name"]: t for t in C.load_templates()}
        self.assertEqual(ts["compare"]["fields"], ["a", "b"])
        p, miss = C.fill_template(ts["compare"], "tokamak | stellarator")
        self.assertEqual(miss, [])
        self.assertIn("tokamak and stellarator", p)
        p, miss = C.fill_template(ts["compare"], "tokamak vs stellarator")
        self.assertEqual(miss, [])
        p, miss = C.fill_template(ts["flashcards"], "count=5; topic=Debye shielding")
        self.assertIn("5 question", p)
        self.assertEqual(C.fill_template(ts["compare"], "tokamak")[1], ["b"])

    def test_slash_command_goes_to_brain(self):
        r = self.say("/explain magnetic reconnection")
        self.assertIn("Explain magnetic reconnection step by step", r["rewrite"])
        self.assertIn("needs", self.say("/compare")["reply"])
        self.assertIn("/explain", self.say("/explian x")["reply"])
        self.assertIn("templates", self.say("/templates")["reply"])

    def test_stream_turn_rewrites(self):
        seen = []

        def fake_chat(conn, text, prior):
            seen.append(text)
            yield ("token", "ok")
            yield ("mode", "brain:test")
        with mock.patch.object(ac, "_chat", fake_chat):
            evs = list(ac.stream_turn(self.conn, None, "/eli5 plasma"))
        self.assertIn("Explain plasma in plain words", seen[0])
        self.assertEqual(evs[-1][1]["reply"], "ok")

    def test_save_delete_api(self):
        res, code = C.api_post(self.conn, "/api/templates", {"name": "/Lab", "title": "Lab report", "prompt": "Outline a lab report on {{exp}}."})
        self.assertEqual((code, res["template"]["fields"]), (201, ["exp"]))
        self.assertIn("lab", [t["name"] for t in C.api_get("/api/templates", {})[0]["templates"]])
        self.assertIn("Outline a lab report on RC circuits", self.say("/lab RC circuits")["rewrite"])
        res, code = C.api_post(self.conn, "/api/templates", {"op": "fill", "name": "lab", "values": {"exp": "diodes"}})
        self.assertEqual(res["prompt"], "Outline a lab report on diodes.")
        self.assertTrue(C.api_post(self.conn, "/api/templates", {"op": "delete", "name": "lab"})[0]["ok"])
        self.assertEqual(C.api_post(self.conn, "/api/templates", {"name": "../x", "prompt": ""})[1], 400)
        self.assertTrue(any(it["kind"] == "template" for it in C.palette("expl")["items"]))


if __name__ == "__main__":
    unittest.main()
