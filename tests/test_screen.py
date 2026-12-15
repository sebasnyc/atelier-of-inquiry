import struct
import tempfile
import types
import unittest
import zlib
from pathlib import Path
from unittest import mock

import atelier_tools as T
import atelier_pc as pc
import atelier_screen as scr
from tests._fakes import FakeWin


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = {}
        self.w = FakeWin()
        self.brain = types.SimpleNamespace(vision=True, prompts=[], fail=None)
        b = self.brain

        def describe(prompt, images, *, timeout=120, max_tokens=500):
            b.prompts.append((prompt, images))
            if b.fail:
                raise b.fail
            return "VS Code with a NameError on line 12."

        b.vision_supported = lambda: b.vision
        b.describe_images = describe
        for p in (mock.patch.object(pc, "W", self.w), mock.patch.object(pc, "LOG_PATH", Path(self.tmp.name) / "log.json"),
                  mock.patch.object(pc, "settings", lambda: self.cfg), mock.patch.object(scr, "brain", b),
                  mock.patch.object(scr, "_winrt", lambda: None)):
            p.start()
            self.addCleanup(p.stop)


class TestSensitive(Base):
    def test_keywords(self):
        self.assertIn(scr.sensitive("Chase Online Banking - Microsoft Edge"), ("chase", "banking"))
        self.assertEqual(scr.sensitive("Vault", "1Password.exe"), "1password")
        self.assertEqual(scr.sensitive("Database - KeePassXC", "KeePassXC.exe"), "keepass")
        self.assertIsNone(scr.sensitive("app.py - Visual Studio Code", "Code.exe"))
        self.assertIsNone(scr.sensitive("Citizen Kane - Wikipedia"))
        self.assertIsNone(scr.sensitive("My Lab Notebook"))
        self.cfg["screen_sensitive_keywords"] = ["payroll"]
        self.assertEqual(scr.sensitive("Payroll Portal"), "payroll")

    def test_refuses_sensitive_window(self):
        self.w.wins[0]["title"] = "Bank of America | Online Banking"
        r = scr.screen_context("what's this?")
        self.assertEqual(r["refused"], "sensitive")
        self.assertEqual(self.w.caps, 0)
        self.assertEqual(self.brain.prompts, [])
        self.assertNotIn("Bank of America |", r["text"])
        t = T.run(None, "screen_context", {"question": "what's this?"})
        self.assertFalse(t["ok"])
        self.assertEqual(self.w.caps, 0)

    def test_screen_region_checks_every_visible_window(self):
        self.w.wins[1]["title"] = "Bitwarden"
        self.assertIsNone(scr.precheck("active"))
        self.assertEqual(scr.precheck("screen")["refused"], "sensitive")
        self.w.wins[1]["minimized"] = True
        self.assertIsNone(scr.precheck("screen"))

    def test_disabled_setting(self):
        self.cfg["screen_context_enabled"] = False
        r = scr.screen_context()
        self.assertEqual(r["refused"], "disabled")
        self.assertEqual(self.w.caps, 0)


class TestContext(Base):
    def test_vision_on(self):
        r = scr.screen_context("why is this failing?")
        self.assertTrue(r["ok"] and r["captured"] and r["one_time"])
        self.assertIn("NameError", r["text"])
        self.assertIn("One-time capture", r["text"])
        prompt, imgs = self.brain.prompts[0]
        self.assertIn("app.py - Visual Studio Code", prompt)
        self.assertIn("why is this failing?", prompt)
        self.assertEqual(len(imgs), 1)
        self.assertTrue(imgs[0].startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(self.w.calls[-1], ("capture", "active"))

    def test_vision_off_no_ocr_skips_capture(self):
        self.brain.vision = False
        r = scr.screen_context("what's this?")
        self.assertFalse(r["captured"])
        self.assertEqual(self.w.caps, 0)
        self.assertIn("app.py - Visual Studio Code", r["text"])
        self.assertIn("qwen3.5:9b", r["text"])

    def test_vision_off_with_ocr(self):
        self.brain.vision = False
        with mock.patch.object(scr, "_winrt", lambda: ("ocr",)), mock.patch.object(scr, "ocr", lambda img: "Traceback: NameError"):
            r = scr.screen_context()
        self.assertTrue(r["captured"])
        self.assertIn("Traceback: NameError", r["text"])
        self.assertIn("vision-capable", r["text"])

    def test_brain_without_vision_api(self):
        with mock.patch.object(scr, "brain", types.SimpleNamespace()):
            self.assertFalse(scr.vision_ok())
            r = scr.screen_context()
        self.assertIn("vision-capable", r["text"])
        self.assertEqual(self.w.caps, 0)

    def test_vision_error_falls_back(self):
        self.brain.fail = TimeoutError("model timed out")
        r = scr.screen_context()
        self.assertFalse(r["ok"])
        self.assertIn("model timed out", r["text"])
        self.assertIn("One-time capture", r["text"])

    def test_unsupported_capture(self):
        with mock.patch.object(pc, "W", None), mock.patch.object(pc.os, "name", "posix"):
            r = scr.screen_context()
        self.assertFalse(r["ok"])
        self.assertIn("unsupported", r["text"])

    def test_tool_result(self):
        r = T.run(None, "screen_context", {"question": "explain"})
        self.assertTrue(r["ok"])
        self.assertEqual(r["summary"], "one-time capture")
        self.assertEqual(r["pending_actions"], [])

    def test_png(self):
        w, h = 3, 2
        bgra = bytes(range(w * h * 4))
        data = scr.png(w, h, bgra)
        self.assertEqual(struct.unpack(">II", data[16:24]), (w, h))
        n = struct.unpack(">I", data[33:37])[0]
        raw = zlib.decompress(data[41:41 + n])
        self.assertEqual(len(raw), h * (1 + w * 3))
        self.assertEqual(raw[1:4], bytes([2, 1, 0]))


class TestHotkey(Base):
    def test_captures_first_then_answers(self):
        pushed = []
        r = scr.hotkey_screen_question(background=False, publish=lambda *a, **k: pushed.append((a, k)))
        self.assertTrue(r["ok"])
        self.assertEqual(self.w.caps, 1)
        (args, kw), = pushed
        self.assertEqual(args[0], "say")
        self.assertIn("NameError", args[1])
        self.assertEqual(kw["kind"], "screen")

    def test_background_publishes_thinking(self):
        pushed = []
        done = mock.MagicMock()
        with mock.patch.object(scr.threading, "Thread") as th:
            th.return_value = done
            r = scr.hotkey_screen_question(publish=lambda *a, **k: pushed.append(a))
        self.assertEqual(r["status"], "thinking")
        self.assertEqual(pushed[0][0], "state")
        self.assertEqual(self.w.caps, 1)
        done.start.assert_called_once()

    def test_refusal_is_spoken_not_captured(self):
        self.w.wins[0]["process"] = "Bitwarden.exe"
        pushed = []
        r = scr.hotkey_screen_question(publish=lambda *a, **k: pushed.append(a))
        self.assertEqual(r["refused"], "sensitive")
        self.assertEqual(pushed[0][0], "say")
        self.assertEqual(self.w.caps, 0)

    def test_spec(self):
        self.assertEqual(scr.hotkey_spec(), "Win+Alt+S")
        self.cfg["screen_hotkey"] = "Ctrl+Alt+S"
        self.assertEqual(scr.hotkey_spec(), "Ctrl+Alt+S")


if __name__ == "__main__":
    unittest.main()
