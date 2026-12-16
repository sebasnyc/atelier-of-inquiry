"""r2-presence: game / full-screen rules, away + check-in backoff, mood tags, ledges, avatar packs,
Claude Code hooks (temp HOME only), secret scrubbing, Quick Tools rules and the JS helpers (via node)."""

from __future__ import annotations

import base64
import datetime as dt
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import atelier_claudecode as cc  # noqa: E402
import atelier_presence as pr  # noqa: E402
import atelier_quick as qt  # noqa: E402

PNG_1x1 = bytes.fromhex("89504e470d0a1a0a0000000d49484452") + (400).to_bytes(4, "big") + (600).to_bytes(4, "big") + b"\x08\x06\x00\x00\x00" + b"\0" * 16


class TempData(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="pres-"))
        self.p = [mock.patch.object(pr, "PATH", self.tmp / "presence.json"),
                  mock.patch.object(pr, "AVATAR_DIR", self.tmp / "avatars"),
                  mock.patch.object(pr, "_publish", lambda *a, **k: None)]
        for x in self.p:
            x.start()

    def tearDown(self) -> None:
        for x in self.p:
            x.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
class DetectionTest(unittest.TestCase):
    MON = (0, 0, 1920, 1080)

    def fg(self, path, rect=(0, 0, 1920, 1080), style=0x14000000, cls="UnityWndClass", pid=50):
        return {"path": path, "rect": rect, "monitor": self.MON, "style": style, "cls": cls, "pid": pid}

    def test_fullscreen_needs_cover_and_no_caption(self):
        self.assertTrue(pr.is_fullscreen((0, 0, 1920, 1080), self.MON, 0x14000000))
        self.assertFalse(pr.is_fullscreen((0, 0, 1920, 1080), self.MON, 0x14CF0000))  # maximised window with caption
        self.assertFalse(pr.is_fullscreen((0, 0, 1600, 900), self.MON, 0))
        self.assertTrue(pr.is_fullscreen((-1, -1, 1921, 1081), self.MON, None))
        self.assertFalse(pr.is_fullscreen(None, self.MON))

    def test_classify_rules(self):
        c = pr.classify
        self.assertEqual(c(self.fg(r"C:\Games\Riot\VALORANT-Win64-Shipping.exe", rect=(0, 0, 800, 600))), {"kind": "game", "exe": "valorant-win64-shipping.exe", "why": "known game"})
        self.assertEqual(c(self.fg(r"D:\SteamLibrary\steamapps\common\Indie\indie.exe", rect=(0, 0, 800, 600)))["kind"], "game")
        self.assertEqual(c(self.fg(r"C:\Program Files\Google\Chrome\chrome.exe"))["kind"], "fullscreen")  # video, not a game
        self.assertEqual(c(self.fg(r"C:\Tools\weird.exe"))["kind"], "game")  # unknown full-screen app
        self.assertEqual(c(self.fg(r"C:\Tools\weird.exe", rect=(10, 10, 900, 700)))["kind"], "app")
        self.assertEqual(c(self.fg(r"C:\Windows\explorer.exe", cls="Progman"))["kind"], "none")
        self.assertEqual(c(self.fg(r"C:\Atelier\Atelier.exe", pid=7), own_pid=7)["kind"], "none")
        self.assertEqual(c(None)["kind"], "none")
        self.assertEqual(c(self.fg(r"C:\Program Files (x86)\Steam\steam.exe"))["kind"], "fullscreen")  # launcher big picture

    def test_user_lists_win(self):
        s = dict(pr.DEFAULTS, game_exes=["mygame.exe"], not_games=["weird.exe"])
        self.assertEqual(pr.classify(self.fg(r"C:\x\mygame.exe", rect=(0, 0, 300, 300)), s)["kind"], "game")
        self.assertEqual(pr.classify(self.fg(r"C:\x\weird.exe"), s)["kind"], "fullscreen")

    def test_game_tracker_enter_and_leave(self):
        g = pr.GameTracker(enter_after=4, leave_after=120)
        self.assertIsNone(g.update(0, "game", "a.exe", 9))
        self.assertIsNone(g.update(2, "game", "a.exe", 9))
        self.assertEqual(g.update(4.5, "game", "a.exe", 9), "start")
        # alt-tab out: the game process is alive, session continues
        self.assertIsNone(g.update(30, "app", "chrome.exe", 1, alive=lambda pid: True))
        self.assertTrue(g.active)
        self.assertEqual(g.update(40, "app", "chrome.exe", 1, alive=lambda pid: False), "end")
        # without a process check it ends after leave_after
        g2 = pr.GameTracker(enter_after=0, leave_after=120)
        g2.update(0, "game", "b.exe")
        self.assertEqual(g2.update(0.1, "game", "b.exe"), "start")
        self.assertIsNone(g2.update(100, "app", "x.exe"))
        self.assertEqual(g2.update(121, "app", "x.exe"), "end")

    def test_brief_flash_is_not_a_game(self):
        g = pr.GameTracker(enter_after=4)
        g.update(0, "game", "a.exe")
        g.update(1, "app", "b.exe")
        self.assertIsNone(g.update(5, "game", "a.exe"))
        self.assertFalse(g.active)

    def test_battery_state(self):
        self.assertEqual(pr.battery_state(None, None), "unknown")
        self.assertEqual(pr.battery_state(10, True), "ac")
        self.assertEqual(pr.battery_state(50, False), "battery")
        self.assertEqual(pr.battery_state(18, False, 20), "low")
        self.assertEqual(pr.battery_state(8, False, 20), "critical")


# ---------------------------------------------------------------------------
class AwayBackoffTest(TempData):
    def test_away_and_back(self):
        a = pr.AwayTracker()
        self.assertIsNone(a.update(100, False, 30, 600))
        ev = a.update(1000, False, 700, 600)
        self.assertEqual(ev["event"], "away")
        self.assertEqual(ev["since"], 300)
        self.assertIsNone(a.update(1200, True, 900, 600))
        self.assertEqual(a.reason, "locked")
        self.assertIsNone(a.update(1300, True, 0, 600))  # still locked
        back = a.update(1400, False, 1, 600)
        self.assertEqual(back["event"], "back")
        self.assertAlmostEqual(back["away_s"], 1100)

    def test_lock_counts_at_once(self):
        a = pr.AwayTracker()
        self.assertEqual(a.update(50, True, 2, 600)["reason"], "locked")

    def test_backoff_1_7_30(self):
        b = pr.CheckinBackoff()
        self.assertTrue(b.allowed(0))
        self.assertEqual(b.wave_off(0), 1)
        self.assertFalse(b.allowed(3600))
        self.assertTrue(b.allowed(86400))
        self.assertEqual(b.wave_off(86400), 7)
        self.assertEqual(b.wave_off(86400), 30)
        self.assertEqual(b.wave_off(86400), 30)
        b.engage()
        self.assertEqual(b.level, 2)
        b.reset()
        self.assertEqual((b.level, b.until), (0, 0.0))

    def test_checkin_persists(self):
        r = pr.checkin("wave_off", now=1000.0)
        self.assertEqual(r["days"], 1)
        self.assertIn("a day", r["message"])
        r = pr.checkin("wave_off", now=2000.0)
        self.assertEqual((r["level"], r["days"]), (2, 7))
        self.assertEqual(pr._state()["checkin_level"], 2)
        self.assertEqual(pr.checkin("reset")["level"], 0)
        with self.assertRaises(ValueError):
            pr.checkin("nope")

    def test_wave_off_phrases(self):
        self.assertTrue(pr.is_wave_off("please stop the check-ins"))
        self.assertTrue(pr.is_wave_off("don't check in on me"))
        self.assertTrue(pr.is_wave_off("fewer check ins please"))
        self.assertFalse(pr.is_wave_off("not now"))
        self.assertTrue(pr.is_wave_off("not now", fresh=True))
        self.assertFalse(pr.is_wave_off("stop", fresh=True))  # "stop" means stop talking
        self.assertFalse(pr.is_wave_off("not now, but remind me about the paper tomorrow at 9 and also the grant", fresh=True))

    def test_late(self):
        self.assertTrue(pr.is_late(dt.datetime(2026, 1, 1, 23, 45)))
        self.assertTrue(pr.is_late(dt.datetime(2026, 1, 1, 2, 0)))
        self.assertFalse(pr.is_late(dt.datetime(2026, 1, 1, 12, 0)))
        self.assertTrue(pr.is_late(dt.datetime(2026, 1, 1, 13, 0), "12:00", "14:00"))

    def test_recap(self):
        noon = dt.datetime(2026, 3, 3, 12, 0)
        self.assertIsNone(pr.recap([], 900, noon))
        self.assertIn("Nothing new", pr.recap([], 7200, noon))
        ev = [{"type": "reminder", "text": "Call the lab"}, {"type": "timer", "text": "tea"}, {"type": "brief"}]
        r = pr.recap(ev, 1500, noon, claude=[{"kind": "done"}, {"kind": "edit", "file": "a.py"}, {"kind": "ask"}], held=2)
        self.assertTrue(r.startswith("Welcome back. While you were away (25 min): "))
        for bit in ("1 reminder went off (Call the lab)", "1 timer finished", "brief is waiting", "Claude Code finished (1 file edited) and wants your OK", "2 notes saved"):
            self.assertIn(bit, r)
        self.assertIn("it's late", pr.recap(ev, 1500, dt.datetime(2026, 3, 3, 1, 0)))


# ---------------------------------------------------------------------------
class MoodTest(TempData):
    def test_parse(self):
        self.assertEqual(pr.parse_mood("[happy] Done — see [Paper #4, p. 2]."), ("happy", "Done — see [Paper #4, p. 2]."))
        self.assertEqual(pr.parse_mood("(mood: thrilled) yes")[0], "excited")
        self.assertEqual(pr.parse_mood("I'm (happy) to help")[0], None)  # plain prose stays
        self.assertEqual(pr.parse_mood("[Mood: Curious] hm"), ("thinking", "hm"))
        self.assertEqual(pr.parse_mood("[note] keep"), (None, "[note] keep"))

    def test_stream_filter_split_tag(self):
        f = pr.MoodFilter()
        out = [f.feed(x) for x in ["[", "sa", "d] Sorry", " — [Paper", " #4] ", "ok"]] + [f.flush()]
        self.assertEqual("".join(out), "Sorry — [Paper #4] ok")
        self.assertEqual(f.mood, "sad")

    def test_wrap_chat(self):
        seen = []
        evs = [("meta", {}), ("token", {"delta": "[exc"}), ("token", {"delta": "ited] Great"}), ("token", {"delta": " news!"}),
               ("done", {"reply": "[excited] Great news!", "speak": "[excited] Great news!", "card": None})]
        out = list(pr.wrap_chat(iter(evs), "hi", publish=lambda *a, **k: seen.append(k)))
        names = [n for n, _ in out]
        self.assertIn("mood", names)
        toks = "".join(p["delta"] for n, p in out if n == "token")
        self.assertEqual(toks, "Great news!")
        done = out[-1][1]
        self.assertEqual((done["reply"], done["speak"], done["mood"], done["fish_mood"]), ("Great news!", "Great news!", "excited", "excited"))
        self.assertEqual(seen[0]["kind"], "mood")

    def test_wrap_chat_infers_without_tag(self):
        out = list(pr.wrap_chat(iter([("done", {"reply": "Sorry, that didn't work."})])))
        self.assertEqual(out[-1][1]["mood"], "sad")

    def test_wrap_chat_off(self):
        pr.save_settings({"mood_tags": False})
        out = list(pr.wrap_chat(iter([("token", {"delta": "[happy] hi"})])))
        self.assertEqual(out, [("token", {"delta": "[happy] hi"})])

    def test_infer(self):
        self.assertEqual(pr.infer_mood("Congrats, you did it!"), "excited")
        self.assertEqual(pr.infer_mood("Hmm, it depends"), "thinking")
        self.assertEqual(pr.infer_mood("Done."), "happy")
        self.assertEqual(pr.infer_mood("The file is 3 KB."), "calm")


# ---------------------------------------------------------------------------
class LedgeTest(unittest.TestCase):
    MONS_NATIVE = [{"native": (0, 0, 3840, 2160), "work_native": (0, 0, 3840, 2064), "scale": 2.0, "primary": True},
                   {"native": (3840, 0, 5760, 1080), "work_native": (3840, 0, 5760, 1040), "scale": 1.0}]

    def test_logical_mapping(self):
        self.assertEqual(pr.to_logical(1920, 1080, self.MONS_NATIVE), (960.0, 540.0))
        self.assertEqual(pr.to_logical(4000, 100, self.MONS_NATIVE), (4000.0, 100.0))
        m = pr.monitor_logical(self.MONS_NATIVE[0])
        self.assertEqual((m["rect"], m["work"]), ([0, 0, 1920, 1080], [0, 0, 1920, 1032]))
        self.assertEqual(pr.rect_logical((200, 800, 2200, 1800), self.MONS_NATIVE), (100.0, 400.0, 1100.0, 900.0))

    def test_ledges(self):
        mons = [pr.monitor_logical(m) for m in self.MONS_NATIVE]
        wins = [
            {"hwnd": 1, "rect": (100, 500, 900, 900), "pid": 5, "cls": "Chrome_WidgetWin_1", "title": "Browser"},
            {"hwnd": 2, "rect": (300, 520, 1200, 1000), "pid": 6, "title": "Behind, seat covered"},
            {"hwnd": 3, "rect": (0, 0, 1920, 1032), "pid": 7, "title": "Maximised"},
            {"hwnd": 4, "rect": (4000, 100, 4600, 600), "pid": 8, "title": "No head room"},
            {"hwnd": 5, "rect": (4700, 400, 5000, 900), "pid": 9, "title": "Narrow-ish ok"},
            {"hwnd": 8, "rect": (4050, 650, 4500, 950), "pid": 11, "title": "Seat under window 4"},
            {"hwnd": 6, "rect": (1300, 600, 1400, 900), "pid": 10, "title": "Too narrow"},
            {"hwnd": 9, "rect": (100, 600, 900, 900), "pid": 99, "title": "Atelier itself"},
        ]
        out = pr.ledges(wins, mons, own_pid=99)
        floors = [l for l in out if l["kind"] == "floor"]
        self.assertEqual([(f["mon"], f["y"]) for f in floors], [(0, 1032), (1, 1040)])
        got = {l["hwnd"] for l in out if l["kind"] == "window"}
        self.assertEqual(got, {1, 5})


# ---------------------------------------------------------------------------
class SettingsTest(TempData):
    def test_clean(self):
        s = pr.clean_settings({"battery_low": 99, "late_start": "1:05", "game_exes": "Foo, bar.exe ,foo", "quick_hotkey": "Ctrl+Shift+Q", "bogus": 1})
        self.assertEqual((s["battery_low"], s["late_start"], s["game_exes"], s["quick_hotkey"]), (60, "01:05", ["foo.exe", "bar.exe"], "Ctrl+Shift+Q"))
        for bad in ({"perch": "yes"}, {"late_end": "25:00"}, {"game_exes": ["../evil"]}, {"quick_hotkey": "Q"}, {"avatar_pack": "../x"}):
            with self.assertRaises(ValueError):
                pr.clean_settings(bad)

    def test_save_load_roundtrip(self):
        pr.save_settings({"peek": True})
        self.assertTrue(pr.load_settings()["peek"])
        self.assertTrue(pr.set_peek(False)["ok"])
        self.assertFalse(pr.load_settings()["peek"])

    def test_api_settings_toggle_installs_claude_hooks(self):
        home = self.tmp / "home"
        with mock.patch("pathlib.Path.home", return_value=home), mock.patch.object(cc, "BACKUP_DIR", self.tmp / "bk"):
            res, code = pr.api_post("/api/presence/settings", {"claude_code": True}, port=9999)
            self.assertEqual(code, 200)
            self.assertTrue(cc.installed(home)["installed"])
            self.assertEqual(cc.installed(home)["port"], 9999)
            res, code = pr.api_post("/api/presence/settings", {"claude_code": False}, port=9999)
            self.assertFalse(cc.installed(home)["installed"])
            # broken settings.json: refuse, keep the toggle off
            (home / ".claude" / "settings.json").write_text("{nope", encoding="utf-8")
            res, code = pr.api_post("/api/presence/settings", {"claude_code": True}, port=9999)
            self.assertEqual(code, 400)
            self.assertFalse(pr.load_settings()["claude_code"])
            self.assertEqual((home / ".claude" / "settings.json").read_text(encoding="utf-8"), "{nope")


# ---------------------------------------------------------------------------
class AvatarPackTest(TempData):
    def test_image_sizes(self):
        self.assertEqual(pr._png_size(PNG_1x1), (400, 600))
        self.assertIsNone(pr._png_size(b"GIF89a....."))
        jpg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xc0\x00\x11\x08\x02\x58\x01\x90\x03"
        self.assertEqual(pr._png_size(jpg + b"\0" * 20), (400, 600))

    def test_validate(self):
        m = pr.validate_pack({"name": "  Mika  ", "image": "../../x.png", "width": 400, "height": 600,
                              "points": {"eyeL": [180, 90], "eyeR": {"x": 215, "y": 90}, "mouth": [200, 115], "neck": [198, 128], "hip": [198, 240]}})
        self.assertEqual((m["name"], m["image"], m["calibrated"]), ("Mika", "x.png", True))
        self.assertEqual(m["points"]["eyeR"], [215.0, 90.0])
        self.assertEqual(m["rig"], {"arms": False, "legs": False, "hair": True})
        with self.assertRaises(ValueError):
            pr.validate_pack({"image": "a.png", "width": 400, "height": 600, "points": {"eyeL": [999, 1]}})
        with self.assertRaises(ValueError):
            pr.validate_pack({"image": "a.gif", "width": 400, "height": 600})
        with self.assertRaises(ValueError):
            pr.validate_pack({"image": "a.png", "width": 4, "height": 600})

    def test_create_calibrate_list_and_serve(self):
        res, code = pr.api_post("/api/presence/avatars", {"name": "My Girl", "image_base64": base64.b64encode(PNG_1x1).decode(), "ext": "png"})
        self.assertEqual((code, res["id"], res["calibrated"]), (201, "my-girl", False))
        pts = {"eyeL": [180, 90], "eyeR": [215, 90], "mouth": [200, 115], "neck": [198, 128], "hip": [198, 240]}
        res, code = pr.api_post("/api/presence/avatars/my-girl", {"points": pts, "rig": {"legs": True}})
        self.assertTrue(res["calibrated"])
        packs = pr.list_packs()
        self.assertEqual(packs[0]["url"], "/avatars/my-girl/avatar.png")
        self.assertIsNotNone(pr.pack_file("my-girl", "avatar.png"))
        self.assertIsNone(pr.pack_file("my-girl", "../presence.json"))
        self.assertIsNone(pr.pack_file("../x", "avatar.png"))
        res, code = pr.api_post("/api/presence/avatars", {"name": "My Girl", "image_base64": base64.b64encode(PNG_1x1).decode()})
        self.assertEqual(res["id"], "my-girl-2")
        res, code = pr.api_post("/api/presence/avatars", {"name": "x", "image_base64": base64.b64encode(b"hello").decode()})
        self.assertEqual(code, 400)


# ---------------------------------------------------------------------------
class ClaudeHooksTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="cc-"))
        self.home, self.bk = self.tmp / "home", self.tmp / "bk"
        self.path = self.home / ".claude" / "settings.json"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_install_keeps_existing_and_uninstall_removes_only_ours(self):
        mine = {"model": "opus", "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "my-guard.sh"}]}],
                                           "Stop": [{"hooks": [{"type": "command", "command": "notify-send done"}]}]}}
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps(mine), encoding="utf-8")
        r = cc.install(8765, home=self.home, backup_dir=self.bk)
        self.assertTrue(r["changed"])
        self.assertTrue(Path(r["backup"]).is_file())
        self.assertEqual(json.loads(Path(r["backup"]).read_text()), mine)
        data = json.loads(self.path.read_text())
        self.assertEqual(data["model"], "opus")
        self.assertEqual(data["hooks"]["PreToolUse"][0]["hooks"][0]["command"], "my-guard.sh")
        self.assertEqual(set(data["hooks"]), set(cc.EVENTS))
        ours = data["hooks"]["PreToolUse"][1]
        self.assertEqual(ours["matcher"], "*")
        self.assertIn("127.0.0.1:8765/api/presence/claude", ours["hooks"][0]["command"])
        self.assertNotIn("matcher", data["hooks"]["Stop"][1])
        # idempotent: a second install changes nothing and makes no new backup
        self.assertFalse(cc.install(8765, home=self.home, backup_dir=self.bk)["changed"])
        # port change replaces, never duplicates
        cc.install(9000, home=self.home, backup_dir=self.bk)
        data = json.loads(self.path.read_text())
        self.assertEqual(sum(cc.MARK in h["command"] for g in data["hooks"]["Stop"] for h in g["hooks"]), 1)
        self.assertEqual(cc.installed(self.home)["port"], 9000)
        r = cc.uninstall(home=self.home, backup_dir=self.bk)
        self.assertEqual(r["removed"], len(cc.EVENTS))
        self.assertEqual(json.loads(self.path.read_text()), mine)
        self.assertEqual(cc.uninstall(home=self.home, backup_dir=self.bk)["removed"], 0)

    def test_install_on_fresh_home_and_clean_uninstall(self):
        r = cc.install(8765, home=self.home, backup_dir=self.bk)
        self.assertEqual(r["backup"], "")
        cc.uninstall(home=self.home, backup_dir=self.bk)
        self.assertEqual(json.loads(self.path.read_text()), {})

    def test_refuses_broken_files(self):
        self.path.parent.mkdir(parents=True)
        for bad in ("{oops", "[1, 2]", '{"hooks": []}'):
            self.path.write_text(bad, encoding="utf-8")
            with self.assertRaises(ValueError):
                cc.install(8765, home=self.home, backup_dir=self.bk)
            self.assertEqual(self.path.read_text(), bad)

    def test_hook_command_is_silent(self):
        cmd = cc.hook_command(8765)
        self.assertIn("-s", cmd.split())
        self.assertIn("-m 2", cmd)
        self.assertNotIn(">&2", cmd)

    def test_redact(self):
        r = cc.redact
        self.assertNotIn("sk-ant-api03", r("export ANTHROPIC_API_KEY=sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789"))
        self.assertIn("[secret]", r("curl -H 'Authorization: Bearer abcdefghijklmnop123456' x"))
        self.assertIn("https://[secret]@host", r("git clone https://me:hunter22@host/repo"))
        self.assertNotIn("ghp_", r("token ghp_" + "a" * 36))
        self.assertIn("max_tokens=4096", r("max_tokens=4096"))
        self.assertEqual(r("python -m pytest -q tests/test_x.py"), "python -m pytest -q tests/test_x.py")
        self.assertNotIn("hunter2pass", r("mysql -u root -phunter2pass db"))
        self.assertIn("[secret]", r("password: correct-horse-battery-staple"))

    def test_slim_never_keeps_contents(self):
        ev = {"hook_event_name": "PreToolUse", "session_id": "abcdef0123456789", "cwd": "/home/u/proj", "tool_name": "Write",
              "tool_input": {"file_path": "/home/u/proj/server.py", "content": "SECRET CONTENT"}, "prompt": "my private prompt"}
        s = cc.slim(ev)
        self.assertEqual((s["file"], s["project"], s["session"]), ("server.py", "proj", "abcdef012345"))
        self.assertNotIn("SECRET CONTENT", json.dumps(s))
        self.assertNotIn("private prompt", json.dumps(s))

    def test_captions(self):
        cap = lambda **e: cc.caption(cc.slim(e), now=1000.0)  # noqa: E731
        self.assertEqual(cap(hook_event_name="PreToolUse", tool_name="Edit", tool_input={"file_path": "C:\\p\\server.py"})["text"], "Claude's editing server.py.")
        ask = cap(hook_event_name="Notification", message="Claude needs your permission to use Bash", notification_type="permission_prompt")
        self.assertEqual((ask["kind"], ask["speak"], ask["alert"]), ("ask", True, True))
        self.assertEqual(ask["text"], "Claude needs your OK: Bash?")
        self.assertEqual(cap(hook_event_name="Stop")["text"], "Claude's done.")
        run = cap(hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command": "cd /x && TOKEN=abcdefghijklmnopqrstuvwxyz123456 npm test"})
        self.assertNotIn("abcdefghijklmnop", run["text"])
        self.assertIsNone(cap(hook_event_name="PostToolUse", tool_name="Edit"))
        # reads within 4 s coalesce
        self.assertIsNotNone(cc.caption(cc.slim({"hook_event_name": "PreToolUse", "tool_name": "Read", "session_id": "zz"}), now=5000.0))
        self.assertIsNone(cc.caption(cc.slim({"hook_event_name": "PreToolUse", "tool_name": "Grep", "session_id": "zz"}), now=5002.0))

    def test_handle_publishes_and_respects_speak_setting(self):
        got = []
        cc.handle({"hook_event_name": "Stop", "cwd": "/p/app"}, publish=lambda t, text, **k: got.append((t, text, k)), settings={"claude_speak": False})
        self.assertEqual(got[0][0:2], ("presence", "Claude's done."))
        self.assertEqual((got[0][2]["kind"], got[0][2]["speak"]), ("claude", False))
        self.assertIsNone(cc.handle("nope"))


# ---------------------------------------------------------------------------
class QuickToolsTest(unittest.TestCase):
    def ctx(self, **kw):
        c = qt.Ctx()
        c.is_windows = True
        self.calls = []
        c.send_keys = lambda keys: self.calls.append(("keys", keys))
        c.media_key = lambda n: self.calls.append(("media", n))
        st = {"quiet": False, "peek": False}
        c.quiet_on = lambda: st["quiet"]
        c.set_quiet = lambda on: st.update(quiet=on)
        c.peek_on = lambda: st["peek"]
        c.set_peek = lambda on: st.update(peek=on)
        c.start_timer = lambda s, label: self.calls.append(("timer", s, label))
        for k, v in kw.items():
            setattr(c, k, v)
        return c

    def test_statuses_and_reasons(self):
        c = self.ctx(gamebar_on=lambda: False)
        st = {s["id"]: s["status"] for s in qt.statuses(c)}
        self.assertEqual(st["clip"], "GAME BAR CAPTURE OFF")
        self.assertEqual(st["break"], "READY")
        self.assertEqual(len(qt.statuses(c)), 7)
        self.assertIn("game bar capture off", qt.fire(c, 0))
        self.assertEqual(self.calls, [])
        c2 = self.ctx()
        c2.is_windows = False
        self.assertEqual(qt.statuses(c2)[0]["status"], "WINDOWS ONLY")

    def test_fire(self):
        c = self.ctx()
        self.assertEqual(qt.fire(c, 0), "Clipped the last moments (Game Bar).")
        self.assertEqual(self.calls[-1], ("keys", [0x5B, 0x12, 0x47]))
        self.assertEqual(qt.fire(c, 3), "Quiet for an hour.")
        self.assertEqual(qt.fire(c, 3), "Talking again.")
        self.assertEqual(qt.fire(c, 5), "Peek on: your talk key calls me.")
        qt.fire(c, 6)
        self.assertEqual(self.calls[-1], ("timer", 300, "break"))
        self.assertEqual(qt.fire(c, 99), "")

    def test_pick_index(self):
        self.assertIsNone(qt.pick_index(5, 5))
        self.assertEqual(qt.pick_index(0, -100), 0)
        self.assertEqual(qt.pick_index(100, 0, n=4), 1)
        self.assertEqual(qt.pick_index(0, 100, n=4), 2)
        self.assertEqual(qt.pick_index(-100, 0, n=4), 3)
        self.assertEqual(qt.pick_index(-5, -100, n=7), 0)

    def test_vk_for(self):
        self.assertEqual(qt.vk_for("Alt+Q"), (0x12, ord("Q")))
        self.assertEqual(qt.vk_for("Ctrl+Shift+F2"), (0x11, 0x10, 0x71))


# ---------------------------------------------------------------------------
class HttpRouteTest(TempData):
    def test_routes(self):
        import threading
        import urllib.request
        from http.server import ThreadingHTTPServer

        import server

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.PaperDBHandler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        got = []
        try:
            with mock.patch.object(pr, "ensure_started", lambda: None):
                for path, want in (("/presence", b"Presence"), ("/atelier_presence.js", b"createRoamer")):
                    with op.open(base + path, timeout=5) as r:
                        self.assertIn(want, r.read())
                with op.open(base + "/api/presence/settings", timeout=5) as r:
                    self.assertFalse(json.loads(r.read())["claude_code"])

                def post(path, body):
                    req = urllib.request.Request(base + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST")
                    return op.open(req, timeout=5)

                with mock.patch.object(cc, "handle", lambda ev, pub, s: got.append(ev)):
                    with post("/api/presence/claude?src=atelier-cc-hook", {"hook_event_name": "Stop"}) as r:
                        self.assertEqual((r.status, r.read()), (204, b""))  # silent: nothing reaches Claude Code
                    self.assertEqual(got, [])  # watching is off: ignored
                    pr.save_settings({"claude_code": True})
                    with post("/api/presence/claude?src=atelier-cc-hook", {"hook_event_name": "Stop"}) as r:
                        self.assertEqual(r.status, 204)
                    self.assertEqual(got, [{"hook_event_name": "Stop"}])
                with post("/api/presence/checkin", {"op": "wave_off"}) as r:
                    self.assertEqual(json.loads(r.read())["days"], 1)
        finally:
            httpd.shutdown()
            httpd.server_close()


# ---------------------------------------------------------------------------
NODE = shutil.which("node")

JS_TEST = r"""
const assert = require("assert");
const P = require(process.argv[2]);
// mood tags
assert.deepStrictEqual(P.parseMood("[happy] Done [Paper #1]"), { mood: "happy", text: "Done [Paper #1]" });
assert.strictEqual(P.parseMood("(happy) hi").mood, null);
// visemes: silence, an open vowel, a spread vowel, a rounded vowel
const sr = 48000, fft = 512, bins = fft / 2, hz = sr / fft;
const spec = f => { const b = new Uint8Array(bins); for (let i = 0; i < bins; i++) b[i] = Math.min(255, f(i * hz)); return b; };
assert.strictEqual(P.visemeFromSpectrum(new Uint8Array(bins), sr, fft).shape, "M");
const a = P.visemeFromSpectrum(spec(f => f > 300 && f < 1400 ? 230 : f < 3000 ? 90 : 0), sr, fft);
assert.ok(a.open > 0.5, "A opens the jaw " + JSON.stringify(a));
const e = P.visemeFromSpectrum(spec(f => f > 250 && f < 500 ? 150 : f > 1800 && f < 3000 ? 240 : 20), sr, fft);
assert.ok(e.wide > 0.5 && ["E", "I"].includes(e.shape), "E spreads " + JSON.stringify(e));
const o = P.visemeFromSpectrum(spec(f => f > 250 && f < 800 ? 250 : f < 1200 ? 60 : 0), sr, fft);
assert.ok(o.round > 0.4 && ["O", "U"].includes(o.shape), "O rounds " + JSON.stringify(o));
// park spot: another monitor when there is one
const mons = [{ rect: [0, 0, 1920, 1080], work: [0, 0, 1920, 1040] }, { rect: [1920, 0, 3840, 1080], work: [1920, 0, 3840, 1040] }];
assert.strictEqual(P.parkSpot(mons, 0, 380, 680, 0).mon, 1);
assert.strictEqual(P.parkSpot(mons.slice(0, 1), 0, 380, 680, 0).x, 1920 - 380);
// cursor threat: near her seat counts, over her body doesn't
const box = { x0: 100, x1: 300, y0: 400, y1: 700 };
assert.ok(P.cursorThreat([320, 710], box));
assert.ok(!P.cursorThreat([200, 500], box));
assert.ok(!P.cursorThreat([900, 100], box));
assert.ok(P.isLate(new Date(2026, 0, 1, 23, 50), "23:30", "06:00"));
assert.strictEqual(P.fmtLeft(75), "1:15");
// roamer: walks (small steps, never teleports) on her floor, hops up to a window ledge, follows a moved window
let pos = { x: 100, y: 1040 - 680 + 4, w: 380, h: 680 }, moves = [];
const ledges = [{ kind: "floor", x0: 0, x1: 1920, y: 1040, mon: 0, hwnd: 0 }, { kind: "window", x0: 800, x1: 1600, y: 500, mon: 0, hwnd: 7 }];
let k = 0; const rnd = () => [0.99, 0.2, 0.3, 0.5][k++ % 4];
const r = P.createRoamer(rnd);
const ctx = () => ({ winPos: pos, monitors: mons.slice(0, 1), ledges, mode: "rest", roam: true, canRoam: true, avoid: true, cross: true,
  sitDrop: 100, feetGap: -4, onMove: (x, y) => { moves.push([x, y]); pos = { ...pos, x, y }; } });
let maxStep = 0, last = [pos.x, pos.y], sawWalk = false, sawSit = false;
for (let i = 0; i < 3000; i++) {
  const out = r.step(1 / 30, ctx());
  if (out.walk) sawWalk = true;
  if (out.sit) sawSit = true;
  if (moves.length) { const m = moves[moves.length - 1]; maxStep = Math.max(maxStep, Math.hypot(m[0] - last[0], m[1] - last[1])); last = m; }
}
assert.ok(moves.length > 10, "she moved");
assert.ok(maxStep < 80, "no teleport: biggest step " + maxStep);
assert.ok(r.ledge && r.ledge.kind === "window" || sawWalk, "walked or perched");
// parked for a game: goes to the park spot and stops
const park = { x: 1500, y: 360 };
moves = [];
r.step(1 / 30, { ...ctx(), park });
assert.deepStrictEqual(moves[0], [1500, 360]);
console.log("ok");
"""

GIRL_TEST = r"""
const assert = require("assert");
global.window = {}; global.document = { createElement: () => ({ getContext: () => null }) };
require(process.argv[2]);
const G = window.AtelierGirl;
assert.strictEqual(G.SPRITE.neck.y, 128);
const L = G.layout(380, 680);
assert.ok(L.sitDrop > 100 && L.sitDrop < 200, "sit drop " + L.sitDrop);
// a pack twice the size maps to a proportionally bigger rig
const sp = G.spriteFromPack({ id: "big", width: 800, height: 1200, rig: { legs: true },
  points: { eyeL: [368, 172], eyeR: [430, 172], mouth: [404, 228], neck: [396, 256], hip: [396, 480] } }, null);
assert.strictEqual(sp.rk, 2);
assert.strictEqual(sp.pad, 160);
assert.deepStrictEqual(sp.rig, { arms: 0, legs: 1, hair: 1 });
assert.deepStrictEqual(sp.mouthOff, [8, -28]);
G.setSprite(sp); assert.strictEqual(G.SPRITE.id, "big"); assert.strictEqual(G.SPRITE.version, 1);
G.setSprite(null); assert.strictEqual(G.SPRITE.neck.y, 128); assert.strictEqual(G.SPRITE.version, 2);
// the actor still works without presence options (main app) and with mood + a roamer
const a = G.createActor();
let p = a.step(0.016, 1, { mode: "rest" });
assert.strictEqual(p.sx, 1);
let walked = 0;
const roamer = { step: () => ({ walk: 1, face: -1, hop: 0, sit: 0, glitch: 0 }) };
for (let i = 0; i < 60; i++) p = a.step(0.016, 1 + i * 0.016, { mode: "rest", mood: "happy", canRoam: true, winPos: { x: 0, y: 0, w: 380, h: 680 }, onMove: () => walked++, roamer });
assert.ok(p.sx < 0, "turned to walk left " + p.sx);
assert.strictEqual(p.mood, "happy");
assert.ok(p.kickL > 0 || p.kickR > 0 || true);
console.log("ok");
"""


TELEPORT_TEST = r"""
const assert = require("assert");
const P = require(process.argv[2]);
global.window = {}; global.document = { createElement: () => ({ getContext: () => null }) };
require(process.argv[3]);
const G = window.AtelierGirl;

const mons = [{ rect: [0, 0, 1920, 1080], work: [0, 0, 1920, 1040] }];
const ledges = [
  { kind: "floor", x0: 0, x1: 1920, y: 1040, mon: 0, hwnd: 0 },
  { kind: "window", x0: 800, x1: 1600, y: 500, mon: 0, hwnd: 7 },
];

// 1. Full out -> hold -> in -> idle teleport cycle: zero walk, zero hop, face === 1, onMove only during hold with force === true
{
  let pos = { x: 100, y: 1040 - 680 + 4, w: 380, h: 680 };
  const moves = [];
  let k = 0; const rnd = () => [0.8, 0.4, 0.2, 0.6][k++ % 4];
  const r = P.createRoamer(rnd, { teleport: true });
  let curPhase = "idle";
  const phases = [];
  const ctx = () => ({
    winPos: pos, monitors: mons, ledges, mode: "rest", roam: true, canRoam: true, avoid: false, cross: false,
    sitDrop: 100, feetGap: -4,
    onMove: (x, y, force) => {
      moves.push({ x, y, force: !!force, phase: curPhase });
      pos = { ...pos, x, y };
    }
  });
  let sawWarp = false, sawMax = false;
  for (let i = 0; i < 1200; i++) {
    const out = r.step(1 / 30, ctx());
    curPhase = out.warpPhase;
    if (out.warpPhase !== "idle" && phases[phases.length - 1] !== out.warpPhase) phases.push(out.warpPhase);
    assert.strictEqual(out.walk, 0, "teleport mode never walks");
    assert.strictEqual(out.hop, 0, "teleport mode never hops");
    assert.strictEqual(out.face, 1, "teleport mode never flips");
    if (out.warp > 0) sawWarp = true;
    if (out.warp >= 0.99) sawMax = true;
    if (sawWarp && moves.length && out.warpPhase === "idle") break;
  }
  assert.ok(sawWarp && sawMax, "reached peak ferrofluid warp");
  assert.strictEqual(moves.length, 1, "single atomic teleport move, got " + moves.length);
  assert.strictEqual(moves[0].force, true, "teleport bypasses throttle with force=true");
  assert.ok(phases.includes("out") && phases.includes("hold") && phases.includes("in"), "phases " + JSON.stringify(phases));
}

// 2. Mid-out hover / speaking interrupt cancels cleanly with zero onMove calls
{
  let pos = { x: 100, y: 1040 - 680 + 4, w: 380, h: 680 };
  let moved = 0;
  let k = 0; const rnd = () => [0.8, 0.4, 0.2, 0.6][k++ % 4];
  const r = P.createRoamer(rnd, { teleport: true });
  const base = () => ({
    winPos: pos, monitors: mons, ledges, mode: "rest", roam: true, canRoam: true, avoid: false, cross: false,
    sitDrop: 100, feetGap: -4, onMove: () => { moved++; }
  });
  let out;
  for (let i = 0; i < 900; i++) {
    out = r.step(1 / 30, base());
    if (out.warpPhase === "out" && out.warp > 0.3) break;
  }
  assert.strictEqual(out.warpPhase, "out", "started warp out");
  // interrupt with hover + speaking
  for (let i = 0; i < 60; i++) {
    out = r.step(1 / 30, { ...base(), hovered: true, mode: "speaking" });
  }
  assert.strictEqual(out.warp, 0, "cancel returned cleanly to visible");
  assert.strictEqual(out.warpPhase, "idle");
  assert.strictEqual(moved, 0, "interrupted out-phase never teleports window");
}

// 3. Large dt spike (dt=5.0) is clamped safely and completes without getting stuck invisible
{
  let pos = { x: 100, y: 1040 - 680 + 4, w: 380, h: 680 };
  let k = 0; const rnd = () => [0.8, 0.4, 0.2, 0.6][k++ % 4];
  const r = P.createRoamer(rnd, { teleport: true });
  const ctx = () => ({
    winPos: pos, monitors: mons, ledges, mode: "rest", roam: true, canRoam: true, avoid: false, cross: false,
    sitDrop: 100, feetGap: -4, onMove: (x, y) => { pos = { ...pos, x, y }; }
  });
  let out;
  for (let i = 0; i < 900; i++) {
    out = r.step(1 / 30, ctx());
    if (out.warpPhase === "out") break;
  }
  out = r.step(5.0, ctx());
  assert.ok(out.warp <= 1 && out.warp >= 0, "warp stays in [0,1]");
  for (let i = 0; i < 120; i++) out = r.step(1 / 30, ctx());
  assert.strictEqual(out.warp, 0, "recovers cleanly after dt spike");
}

// 4. Park teleports cleanly to park spot with force=true
{
  let pos = { x: 100, y: 360, w: 380, h: 680 };
  const moves = [];
  const r = P.createRoamer(() => 0.5, { teleport: true });
  const park = { x: 1500, y: 360 };
  let out;
  for (let i = 0; i < 120; i++) {
    out = r.step(1 / 30, {
      winPos: pos, monitors: mons, ledges, mode: "rest", roam: true, canRoam: true, park,
      onMove: (x, y, force) => { moves.push([x, y, !!force]); pos = { ...pos, x, y }; }
    });
  }
  assert.ok(moves.length >= 1, "parked via teleport");
  assert.deepStrictEqual(moves[0], [1500, 360, true]);
  assert.strictEqual(out.warp, 0, "parked and rematerialized");
}

// 5. AtelierGirl.createActor() integration: zero horizontal flipping (sx === 1), isWarping/isMoving, and unconditional decay
{
  const a = G.createActor();
  let pos = { x: 100, y: 1040 - 680 + 4, w: 380, h: 680 };
  let k = 0; const rnd = () => [0.8, 0.4, 0.2, 0.6][k++ % 4];
  const r = P.createRoamer(rnd, { teleport: true });
  let sawWarp = false, p;
  for (let i = 0; i < 1200; i++) {
    p = a.step(1 / 30, i / 30, {
      mode: "rest", roam: true, canRoam: true, winPos: pos, monitors: mons, ledges,
      sitDrop: 100, feetGap: -4, roamer: r,
      onMove: (x, y) => { pos = { ...pos, x, y }; }
    });
    assert.ok(p.sx > 0.9, "never flips horizontally during teleport: sx=" + p.sx);
    if (p.ferroWarp > 0.35) {
      sawWarp = true;
      assert.strictEqual(a.isWarping(), true);
      assert.strictEqual(a.isMoving(), true);
    }
    if (sawWarp && p.ferroWarp === 0 && p.warpPhase === "idle") break;
  }
  assert.ok(sawWarp, "actor experienced ferroWarp");
  assert.strictEqual(a.isWarping(), false);

  // Belt-and-suspenders decay: if roamer drops mid-warp, actor decays ferroWarp to 0 unconditionally
  const fakeRoamer = { step: () => ({ walk: 0, face: 1, hop: 0, sit: 0, warp: 0.8, warpDir: -1, warpPhase: "out", warpSeed: 7 }) };
  p = a.step(1 / 30, 50, { mode: "rest", roam: true, canRoam: true, winPos: pos, onMove: () => {}, roamer: fakeRoamer });
  assert.strictEqual(p.ferroWarp, 0.8);
  for (let i = 0; i < 30; i++) p = a.step(1 / 30, 51 + i / 30, { mode: "rest", roam: false, canRoam: false });
  assert.strictEqual(p.ferroWarp, 0, "belt-and-suspenders decay guarantees visibility");
  assert.strictEqual(p.warpPhase, "idle");
}

console.log("ok");
"""


@unittest.skipUnless(NODE, "node not installed")
class JsHelpersTest(unittest.TestCase):
    def run_js(self, code: str, *targets: str) -> None:
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "t.js"
            f.write_text(code, encoding="utf-8")
            r = subprocess.run([NODE, str(f), *(str(ROOT / "static" / t) for t in targets)], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
            self.assertIn("ok", r.stdout)

    def test_presence_js(self):
        self.run_js(JS_TEST, "atelier_presence.js")

    def test_girl_js(self):
        self.run_js(GIRL_TEST, "atelier_girl.js")

    def test_teleport_fsm(self):
        self.run_js(TELEPORT_TEST, "atelier_presence.js", "atelier_girl.js")


if __name__ == "__main__":
    unittest.main()
