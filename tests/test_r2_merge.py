import unittest
from unittest import mock

import atelier_commands as C


class PaletteRun(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(C, "record_pick", lambda *a, **k: {}))

    def test_say_and_ask(self):
        r = C.palette_run(None, {"item": {"id": "ask", "run": {"type": "say", "text": "hi"}}, "query": "hi"})
        self.assertEqual(r, {"ok": True, "ask": "hi"})

    def test_lock_goes_through_chat(self):
        r = C.palette_run(None, {"item": {"id": "x", "title": "Lock PC", "run": {"type": "confirm", "action": "pc_lock_screen"}}})
        self.assertEqual(r["ask"], "Lock PC")

    def test_confirm_runs_tool(self):
        import atelier_tools
        with mock.patch.object(atelier_tools, "CONFIRMED", {"pc_open_app": 1}, create=True), \
             mock.patch.object(atelier_tools, "execute_confirmed", lambda c, a, p: {"summary": "Opened Spotify"}, create=True):
            r = C.palette_run(None, {"item": {"id": "app:spotify", "run": {"type": "confirm", "action": "pc_open_app", "params": {"name": "Spotify"}}}})
        self.assertEqual(r["text"], "Opened Spotify")


if __name__ == "__main__":
    unittest.main()
