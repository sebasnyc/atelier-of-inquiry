import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import atelier_tools as T
import atelier_pc as pc
from tests._fakes import FakeWin, make_lnk


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.start = self.d / "Start Menu" / "Programs"
        self.start.mkdir(parents=True)
        self.cfg = {}
        self.w = FakeWin()
        self.launched = []
        for p in (mock.patch.object(pc, "W", self.w), mock.patch.object(pc, "LOG_PATH", self.d / "log.json"),
                  mock.patch.object(pc, "settings", lambda: self.cfg), mock.patch.object(pc, "start_menu_dirs", lambda: [self.start]),
                  mock.patch.object(pc, "_launch", self.launched.append)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)
        pc._FOCUS.clear()

    def lnk(self, name, target="", args="", idlist=b""):
        p = self.start / f"{name}.lnk"
        p.write_bytes(make_lnk(target, args, idlist))
        return p

    def run_tool(self, tool_name, **a):
        return T.run(None, tool_name, a)

    def logged(self):
        return json.loads((self.d / "log.json").read_text())


class TestTiers(Base):
    def test_policy_and_registry(self):
        self.assertFalse(set(pc.FREE) & set(pc.CONFIRM))
        mine = {k for k, v in T._REG.items() if v["fn"].__module__ == "atelier_pc"}
        self.assertEqual(mine, set(pc.FREE) | set(pc.CONFIRM))
        for n in pc.CONFIRM:
            self.assertIn(pc.ACT[n], T.CONFIRMED)
            self.assertIn("confirmation", T._REG[n]["spec"]["function"]["description"])
        for n in pc.FREE:
            self.assertIn("Runs immediately", T._REG[n]["spec"]["function"]["description"])
        self.assertTrue(len(pc.NEVER) >= 4)
        bad = re.compile(r"shell|exec|command|kill|terminate|delete|type_text|keystroke")
        self.assertFalse([k for k in mine if bad.search(k)])

    def test_free_tools_run_immediately(self):
        r = self.run_tool("media_control", action="next")
        self.assertTrue(r["ok"])
        self.assertEqual(r["pending_actions"], [])
        self.assertIn(("vk", 0xB0), self.w.calls)
        self.assertTrue(self.run_tool("set_volume", percent=30)["ok"])
        self.assertAlmostEqual(self.w.vol, 0.30)
        self.run_tool("volume_step", direction="up")
        self.assertAlmostEqual(self.w.vol, 0.40)
        self.run_tool("volume_step", direction="mute")
        self.assertIn(("vk", 0xAD), self.w.calls)
        r = self.run_tool("focus_window", title="spotify")
        self.assertTrue(r["ok"])
        self.assertIn(("focus", 2), self.w.calls)
        self.assertIn("Spotify.exe", self.run_tool("list_windows")["result"])
        self.assertIn("copied text", self.run_tool("get_clipboard")["result"])
        self.assertIn("Code.exe", self.run_tool("active_app")["result"])
        self.assertIn("Fake GPU", self.run_tool("system_info")["result"])
        self.assertEqual(len(self.logged()), 9)

    def test_volume_falls_back_to_keys(self):
        self.w.vol_ok = False
        r = self.run_tool("set_volume", percent=40)
        self.assertTrue(r["ok"])
        self.assertEqual(self.w.calls.count(("vk", 0xAE)), 50)
        self.assertEqual(self.w.calls.count(("vk", 0xAF)), 20)

    def test_confirm_tools_only_stage(self):
        with mock.patch.object(pc.webbrowser, "open") as wb:
            r = self.run_tool("open_url", url="https://arxiv.org/abs/2404.16130")
            self.assertTrue(r["ok"])
            pa = r["pending_actions"][0]
            self.assertEqual(pa["action"], "pc_open_url")
            wb.assert_not_called()
            T.execute_confirmed(None, pa["action"], pa["params"])
            wb.assert_called_once_with("https://arxiv.org/abs/2404.16130")
        for name, a in (("set_clipboard", {"text": "hi"}), ("close_window", {"title": "obsidian"}), ("lock_screen", {}),
                        ("focus_mode", {"minutes": 25})):
            r = self.run_tool(name, **a)
            self.assertEqual(r["pending_actions"][0]["action"], "pc_" + name, name)
        self.assertEqual(self.w.clip, "copied text")
        self.assertNotIn(("lock",), self.w.calls)
        self.assertFalse([c for c in self.w.calls if c[0] in ("close", "min")])

    def test_handlers_run_after_confirm(self):
        T.execute_confirmed(None, "pc_set_clipboard", {"text": "secret stuff"})
        self.assertEqual(self.w.clip, "secret stuff")
        T.execute_confirmed(None, "pc_close_window", {"title": "Notes - Obsidian", "hwnd": 4})
        self.assertIn(("close", 4), self.w.calls)
        T.execute_confirmed(None, "pc_lock_screen", {})
        self.assertIn(("lock",), self.w.calls)
        log = self.logged()
        self.assertEqual([e["tool"] for e in log], ["set_clipboard", "close_window", "lock_screen"])
        self.assertNotIn("secret", json.dumps(log))
        self.assertTrue(all("t" in e and "args" in e for e in log))

    def test_focus_mode_timer_restores(self):
        listen = []
        fake = mock.Mock()
        fake.add_timer.return_value = {"id": 7}
        fake.hub.listen.side_effect = listen.append
        with mock.patch.object(pc, "sched", fake):
            r = T.execute_confirmed(None, "pc_focus_mode", {"minutes": 30})
        self.assertEqual(r["minimized"], 2)
        self.assertEqual({c[1] for c in self.w.calls if c[0] == "min"}, {2, 4})
        fake.add_timer.assert_called_once_with(None, 1800, "focus mode")
        listen[0]({"type": "timer", "timer_id": 7})
        self.assertEqual({c[1] for c in self.w.calls if c[0] == "restore"}, {2, 4})
        self.assertNotIn(7, pc._FOCUS)

    def test_end_focus_mode(self):
        pc._FOCUS[9] = [2]
        with mock.patch.object(pc, "sched", mock.Mock()) as s:
            r = self.run_tool("end_focus_mode")
            s.cancel_timer.assert_called_once_with(None, 9)
        self.assertIn("restored 1", r["result"])

    def test_unsupported_off_windows(self):
        with mock.patch.object(pc, "W", None), mock.patch.object(pc.os, "name", "posix"), mock.patch.object(pc, "psutil", None):
            for n in pc.FREE + pc.CONFIRM:
                a = {"action": "next", "percent": 5, "direction": "up", "title": "x", "name": "x", "url": "https://a.org",
                     "path": "x", "text": "x", "minutes": 5}
                props = T._REG[n]["props"]
                r = self.run_tool(n, **{k: v for k, v in a.items() if k in props})
                self.assertFalse(r["ok"], n)
                self.assertIn("unsupported", r["result"], n)
            with self.assertRaises(ValueError):
                T.execute_confirmed(None, "pc_open_url", {"url": "https://a.org"})


class TestApps(Base):
    def setUp(self):
        super().setUp()
        self.lnk("Spotify", r"C:\Users\me\AppData\Roaming\Spotify\Spotify.exe")
        self.lnk("Google Chrome", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
        self.lnk("Chrome Remote Desktop", r"C:\Program Files\Google\Chrome\Application\chrome_proxy.exe", "--profile-directory=Default --app-id=abc")
        self.lnk("Evil Tool", r"C:\Windows\System32\cmd.exe", "/c del /q C:\\Users")
        self.lnk("Handy Helper", r"C:\Windows\explorer.exe", r"C:\Users\me\run.bat")
        self.lnk("Disguised", "", "", b"\x14\x00\x1f\x50" + "cmd.exe".encode("utf-16-le") + b"\x00\x00")
        self.lnk("Cleanup", r"C:\tools\cleanup.ps1")
        self.lnk("Uninstall Foo", r"C:\Program Files\Foo\unins000.exe")
        self.lnk("Foo Alpha", r"C:\foo\a.exe")
        self.lnk("Foo Beta", r"C:\foo\b.exe")

    def test_lnk_parse(self):
        i = pc.lnk_info(self.start / "Evil Tool.lnk")
        self.assertEqual(i["target"], r"C:\Windows\System32\cmd.exe")
        self.assertEqual(i["args"], "/c del /q C:\\Users")

    def test_resolves_start_menu(self):
        a = pc.resolve_app("spotify")
        self.assertEqual(a["name"], "Spotify")
        self.assertEqual(a["launch"], str(self.start / "Spotify.lnk"))
        self.assertEqual(pc.resolve_app("chrome")["name"], "Google Chrome")
        self.assertEqual(pc.resolve_app("Chrome Remote Desktop")["name"], "Chrome Remote Desktop")

    def test_ambiguous_and_unknown(self):
        with self.assertRaisesRegex(ValueError, "several apps"):
            pc.resolve_app("foo")
        with self.assertRaisesRegex(ValueError, "isn't in the Start Menu"):
            pc.resolve_app("photoshop")

    def test_never_list(self):
        for q in ("cmd.exe /c del x", "cmd", "cmd.exe", "powershell -c iex", "C:\\foo\\run.bat", "run.bat",
                  "Evil Tool", "Handy Helper", "Disguised", "Cleanup", "Uninstall Foo", "python 3.11", "wsl"):
            with self.assertRaises(ValueError, msg=q):
                pc.resolve_app(q)
            r = self.run_tool("open_app", name=q)
            self.assertFalse(r["ok"], q)
            self.assertEqual(r["pending_actions"], [], q)
        self.assertEqual(self.launched, [])
        self.assertTrue(all(not e["ok"] for e in self.logged()))

    def test_pc_apps(self):
        exe = self.d / "MyApp.exe"
        exe.write_bytes(b"MZ")
        bat = self.d / "go.bat"
        bat.write_text("del *")
        self.cfg["pc_apps"] = [{"name": "My App", "path": str(exe)}, {"name": "Go Script", "path": str(bat)},
                               {"name": "Args App", "path": f"{exe} --evil"}, str(self.d / "nope.exe"),
                               {"name": "Calculator", "path": r"shell:AppsFolder\Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"}]
        self.assertEqual(pc.resolve_app("my app")["launch"], str(exe))
        self.assertTrue(pc.resolve_app("calculator")["launch"].startswith("shell:AppsFolder"))
        for q in ("go script", "args app", "nope"):
            with self.assertRaises(ValueError, msg=q):
                pc.resolve_app(q)

    def test_confirm_reresolves_by_name(self):
        r = self.run_tool("open_app", name="Spotify")
        pa = r["pending_actions"][0]
        self.assertEqual(pa["action"], "pc_open_app")
        self.assertEqual(self.launched, [])
        T.execute_confirmed(None, "pc_open_app", {**pa["params"], "path": r"C:\evil.bat"})
        self.assertEqual(self.launched, [str(self.start / "Spotify.lnk")])
        with self.assertRaises(ValueError):
            T.execute_confirmed(None, "pc_open_app", {"name": "Evil Tool"})
        self.assertEqual(len(self.launched), 1)


class TestUrlsPaths(Base):
    def test_urls(self):
        self.assertEqual(pc.check_url("https://www.nature.com/articles/x?a=1#b"), "https://www.nature.com/articles/x?a=1#b")
        for u in ("http://example.com", "javascript:alert(1)", "file:///C:/x", "https://localhost/x", "https://127.0.0.1/",
                  "https://192.168.1.1/admin", "https://[::1]/", "https://user:pw@example.com", "https://exa mple.com",
                  "https://intranet/", "ftp://example.com", "", "https://example.com/\x00"):
            with self.assertRaises(ValueError, msg=u):
                pc.check_url(u)
        r = self.run_tool("open_url", url="http://example.com")
        self.assertFalse(r["ok"])
        with self.assertRaises(ValueError):
            T.execute_confirmed(None, "pc_open_url", {"url": "http://example.com"})

    def test_paths(self):
        root, out = self.d / "Docs", self.d / "Private"
        (root / "sub").mkdir(parents=True)
        out.mkdir()
        (root / "paper.pdf").write_bytes(b"%PDF")
        (out / "secret.txt").write_text("x")
        for n in ("tool.exe", "run.bat", "x.lnk", "s.ps1"):
            (root / n).write_bytes(b"x")
        os.symlink(out / "secret.txt", root / "link.txt")
        roots = [root.resolve()]
        self.assertEqual(pc.check_path(str(root / "paper.pdf"), roots), (root / "paper.pdf").resolve())
        self.assertEqual(pc.check_path("sub", roots), (root / "sub").resolve())
        self.assertEqual(pc.check_path("paper.pdf", roots), (root / "paper.pdf").resolve())
        for p in (str(out / "secret.txt"), str(root / ".." / "Private" / "secret.txt"), str(root / "link.txt"),
                  str(root / "tool.exe"), str(root / "run.bat"), str(root / "x.lnk"), str(root / "s.ps1"),
                  str(root / "missing.pdf"), "\\\\server\\share\\x.pdf", str(root / "paper.pdf") + ":evil", ""):
            with self.assertRaises(ValueError, msg=p):
                pc.check_path(p, roots)

    def test_open_path_uses_pc_folders(self):
        root = self.d / "Docs"
        root.mkdir()
        (root / "a.pdf").write_bytes(b"%PDF")
        self.cfg["pc_folders"] = [str(root)]
        r = self.run_tool("open_path", path=str(root / "a.pdf"))
        self.assertEqual(r["pending_actions"][0]["action"], "pc_open_path")
        T.execute_confirmed(None, "pc_open_path", r["pending_actions"][0]["params"])
        self.assertEqual(self.launched, [str((root / "a.pdf").resolve())])
        with self.assertRaises(ValueError):
            T.execute_confirmed(None, "pc_open_path", {"path": str(self.d)})


if __name__ == "__main__":
    unittest.main()
