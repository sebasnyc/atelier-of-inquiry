"""df-screens: approval card text and allow-always rules, the trust settings data, waiting approvals for polling clients,
the reminder Tomorrow snooze, and the screen hooks in orb.html / index.html. No network, no processes."""

import re
import threading
import time
import unittest
from pathlib import Path

import atelier_agent as agent
import atelier_agent_api as api
import atelier_commands as C
import atelier_trust as trust
from tests.test_r2_agent import Env
from tests.test_r2_cmds import Base

ROOT = Path(__file__).resolve().parent.parent


class TestDescribe(Env):
    def test_open_app_can_always(self):
        c = trust.describe("pc_open_app", {"name": "Spotify"}, "Open app: Spotify")
        self.assertEqual(c["title"], "Open Spotify")
        self.assertTrue(c["can_always"])
        self.assertEqual(c["scope"], "app:spotify")
        self.assertFalse(c["always_asks"])
        self.assertEqual(c["timeout_s"], trust.APPROVAL_TIMEOUT_S)

    def test_lock_and_close_always_ask(self):
        for action, params in (("pc_lock_screen", {}), ("pc_close_window", {"title": "Chrome"})):
            c = trust.describe(action, params, "x")
            self.assertFalse(c["can_always"], action)
            self.assertTrue(c["always_asks"], action)
            self.assertIn("always asks", c["why"])
        self.assertEqual(trust.describe("pc_lock_screen", {})["title"], "Lock your PC")
        self.assertEqual(trust.describe("pc_close_window", {"title": "Chrome"})["title"], "Close “Chrome”")

    def test_dangerous_args_never_always(self):
        c = trust.describe("pc_open_path", {"path": "C:/x/run.bat", "note": "rm -rf /"}, "Open run.bat")
        self.assertFalse(c["can_always"])
        self.assertIn("risky", c["why"])

    def test_wrapped_tool_and_links(self):
        c = trust.describe("agent_run_tool", {"tool": "open_url", "args": {"url": "https://www.arxiv.org/abs/1"}}, "Run open url")
        self.assertEqual(c["tool"], "open_url")
        self.assertEqual(c["title"], "Open arxiv.org in your browser")
        self.assertTrue(c["can_always"])
        self.assertEqual(trust.describe("memory_forget", {"id": 3}, "Forget: likes tea")["title"], "Forget a memory: likes tea")

    def test_describe_endpoint(self):
        code, d = api.api("POST", "/api/agent/describe", {}, {"actions": [{"action": "pc_open_app", "params": {"name": "Zotero"}, "label": "Open app: Zotero"},
                                                                         {"action": "pc_lock_screen", "params": {}}, "junk"]})
        self.assertEqual(code, 200)
        self.assertEqual([c["title"] for c in d["cards"]], ["Open Zotero", "Lock your PC"])
        self.assertEqual(d["timeout_s"], 60)

    def test_always_on_wrapped_confirm_grants_inner_scope(self):
        out = trust.after_confirm("agent_run_tool", {"tool": "open_url", "args": {"url": "https://arxiv.org/x"}}, {"result": "ok"}, always=True)
        self.assertEqual(out["always"]["scope"], "site:arxiv.org")
        self.assertEqual(trust.decide("open_url", {"url": "https://export.arxiv.org/y"}), "allow")
        out = trust.after_confirm("pc_lock_screen", {}, {"locked": True}, always=True)
        self.assertNotIn("always", out)
        self.assertEqual(trust.decide("lock_screen", {}), "ask")


class TestTrustScreen(Env):
    def test_levels_effective_and_default(self):
        trust.update({"mode": "auto"})
        self.assertEqual(trust.effective("set_timer"), "allow")
        self.assertEqual(trust.effective("lock_screen"), "ask")
        trust.update({"levels": {"set_timer": "never", "lock_screen": "always"}})
        self.assertEqual(trust.effective("set_timer"), "never")
        self.assertEqual(trust.effective("lock_screen"), "ask")  # always-ask can't be switched to always
        trust.update({"levels": {"set_timer": "default"}})
        self.assertNotIn("set_timer", trust.load()["levels"])
        trust.update({"mode": "chat"})
        self.assertEqual(trust.effective("set_timer"), "never")

    def test_screen_state(self):
        trust.update({"allow": {"tool": "open_app", "scope": "app:spotify"}})
        code, d = api.api("GET", "/api/agent/trust-screen", {}, None)
        self.assertEqual(code, 200)
        names = {t["name"]: t for t in d["tools"]}
        self.assertEqual(names["open_app"]["title"], "Open apps")
        self.assertIn(names["lock_screen"]["effective"], ("ask", "never"))
        self.assertTrue(names["lock_screen"]["always_asks"])
        self.assertTrue(names["search_library"]["reads"])
        self.assertEqual(d["scope_list"], [{"tool": "open_app", "scope": "app:spotify", "label": "Open spotify", "title": "Open apps"}])
        self.assertEqual(d["approval_timeout_s"], 60)
        code, d = api.api("POST", "/api/agent/trust", {}, {"forget": {"tool": "open_app", "scope": "app:spotify"}})
        self.assertEqual(trust.screen_state()["scope_list"], [])

    def test_timeline_undo_flag(self):
        trust.update({"mode": "auto"})
        self.run_agent([("", [("set_timer", {"seconds": 60})]), ("Timer set.", [])], "set a one minute timer")
        code, d = api.api("GET", "/api/agent/timeline", {"limit": ["5"]}, None)
        self.assertTrue(d["items"][0]["can_undo"])


class TestLiveApproval(Env):
    def test_report_shows_waiting_approval(self):
        seen = {}

        def on(ev):
            if ev[0] == "approval":
                seen["ev"] = ev[1]

                def check():
                    rep = agent.current().report()
                    seen["rep"] = rep
                    agent.approve(ev[1]["job"], False, False, ev[1]["id"])
                threading.Timer(0.1, check).start()
        self.run_agent([("", [("open_app", {"name": "Spotify"})]), ("OK.", [])], "open spotify", on=on, approvals=True)
        ev, rep = seen["ev"], seen["rep"]
        self.assertEqual(ev["card"]["title"], "Open Spotify")
        self.assertTrue(ev["card"]["can_always"])
        self.assertEqual(ev["timeout_s"], 2)
        self.assertNotIn("params", ev)
        self.assertEqual(rep["approval"]["id"], ev["id"])
        self.assertNotIn("params", rep["approval"])
        self.assertLessEqual(rep["approval"]["seconds_left"], 2)
        code, d = api.api("GET", "/api/agent/job", {}, None)
        self.assertIsNone((d.get("job") or {}).get("approval"))

    def test_lock_card_has_no_always(self):
        seen = {}

        def on(ev):
            if ev[0] == "approval":
                seen["card"] = ev[1]["card"]
                threading.Timer(0.05, agent.approve, args=(ev[1]["job"], False)).start()
        self.run_agent([("", [("lock_screen", {})]), ("OK.", [])], "lock my pc", on=on, approvals=True)
        self.assertFalse(seen["card"]["can_always"])
        self.assertEqual(seen["card"]["title"], "Lock your PC")


class TestReminderTomorrow(Base):
    def test_tomorrow_button(self):
        self.say("remind me in 10 minutes to stretch")
        row = self.active()[-1]
        import atelier_scheduler as sched
        sched.Scheduler().tick(self.conn, now=row["due_ts"] + 1)
        res, code = C.api_post(self.conn, "/api/companion/reminder-action", {"op": "snooze", "schedule_id": row["id"], "minutes": 1440})
        self.assertEqual(code, 200)
        self.assertAlmostEqual(res["reminder"]["due_ts"] - time.time(), 86400, delta=5)
        res, code = C.api_post(self.conn, "/api/companion/reminder-action", {"op": "undo"})
        self.assertEqual(code, 200)
        self.assertEqual(self.active(), [])


class TestHooks(unittest.TestCase):
    def test_js_and_hooks(self):
        js = (ROOT / "static" / "atelier_screens.js").read_text(encoding="utf-8")
        for name in ("CSS_APPROVAL", "CSS_PLAN", "CSS_TRUST", "CSS_REMINDER", "/api/agent/describe", "/api/agent/approve", "/api/agent/stop",
                     "/api/companion/reminder-action", "/api/agent/undo", "Allow once", "Always allow", "Deny", "Tomorrow"):
            self.assertIn(name, js)
        self.assertNotIn("JARVIS", js)
        orb = (ROOT / "static" / "orb.html").read_text(encoding="utf-8")
        idx = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        for page in (orb, idx):
            self.assertIn('<script src="/atelier_screens.js"></script>', page)
            self.assertIn("AtelierScreens.onChatEvent", page)
            self.assertIn("AtelierScreens.approvalRows", page)
            self.assertTrue(re.search(r"AtelierScreens\??\.reminder\(d\)", page))
        self.assertIn('id="asTrustMount"', idx)
        srv = (ROOT / "server.py").read_text(encoding="utf-8")
        self.assertIn('"/atelier_screens.js"', srv)


if __name__ == "__main__":
    unittest.main()
