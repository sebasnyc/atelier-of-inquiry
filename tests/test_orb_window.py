import tempfile
import unittest
from pathlib import Path

import app
import atelier_brain
import server


class OrbWindowTest(unittest.TestCase):
    work = (0, 0, 1920, 1040)

    def test_orb_rect_keeps_orb_put(self):
        x, y, w, h = app.orb_rect(1700, 1000, 380, 680, self.work)
        self.assertEqual((x + w // 2, y + h), (1700, 1000))

    def test_orb_rect_top_may_leave_screen_but_orb_stays(self):
        x, y, w, h = app.orb_rect(960, 200, 380, 680, self.work)
        self.assertLess(y, 0)
        self.assertEqual(y + h, app.ORB_SIZE[1])

    def test_orb_rect_clamps_sides_and_bottom(self):
        self.assertEqual(app.orb_rect(5, 5000, 380, 680, self.work)[:2], (0, 1040 - 680))
        self.assertEqual(app.orb_rect(5000, 900, 380, 680, self.work)[0], 1920 - 380)

    def test_mask_rects_clips_and_drops_junk(self):
        got = app.mask_rects([[-10, 600, 100, 200], ["x", 1, 2, 3], [10, 10, 0, 5], [370, 0, 50, 50]], 380, 680)
        self.assertEqual(got, [(0, 600, 90, 80), (370, 0, 10, 50)])
        self.assertEqual(app.mask_rects("nope", 380, 680), [])

    def test_desktop_window_move_hook(self):
        moved = []
        old = server.DESKTOP_HOOKS.get("move")
        server.DESKTOP_HOOKS["move"] = lambda x, y: moved.append((x, y))
        try:
            self.assertEqual(server._desktop_window({"action": "move", "x": 140.4, "y": 512.8}), {"ok": True})
            self.assertEqual(moved, [(140, 513)])
            bad = server._desktop_window({"action": "move", "x": 140})
            self.assertFalse(bad["ok"])
        finally:
            if old is None:
                server.DESKTOP_HOOKS.pop("move", None)
            else:
                server.DESKTOP_HOOKS["move"] = old

    def test_companion_avatar_settings_and_persona(self):
        old_path = atelier_brain.SETTINGS_PATH
        try:
            with tempfile.TemporaryDirectory() as tmp:
                atelier_brain.SETTINGS_PATH = Path(tmp) / "companion_settings.json"
                st = atelier_brain.save_settings({"companion_avatar": "orb", "companion_roam": False})
                self.assertEqual(st["companion_avatar"], "orb")
                self.assertEqual(st["companion_outfit"], "nocturne")
                self.assertIs(st["companion_roam"], False)
                st2 = atelier_brain.save_settings({"companion_avatar": "girl", "companion_outfit": "nocturne", "companion_roam": True, "checkin_enabled": True, "checkin_interval_min": 45})
                self.assertEqual(st2["companion_avatar"], "girl")
                self.assertEqual(st2["companion_outfit"], "nocturne")
                self.assertIs(st2["companion_roam"], True)
                self.assertIs(st2["checkin_enabled"], True)
                self.assertEqual(st2["checkin_interval_min"], 45)
                # Legacy outfit names migrate cleanly to new names
                st3 = atelier_brain.save_settings({"companion_outfit": "haori"})
                self.assertEqual(st3["companion_outfit"], "kimono")
                with self.assertRaises(ValueError):
                    atelier_brain.save_settings({"companion_avatar": "invalid"})
                with self.assertRaises(ValueError):
                    atelier_brain.save_settings({"companion_outfit": "invalid"})
        finally:
            atelier_brain.SETTINGS_PATH = old_path

        prompt = atelier_brain.persona_prompt({})
        self.assertIn("Better counsel first", prompt)
        self.assertIn("not subservient", prompt)
        self.assertTrue((Path(server.STATIC_DIR) / "atelier_girl.js").is_file())
        for art_name in ("atelier_girl.png", "atelier_girl_cafe.png", "atelier_girl_scholar.png", "atelier_girl_nocturne.png", "atelier_girl_koi.png", "atelier_girl_trench.png", "atelier_girl_lounge.png", "atelier_girl_solarcore.png"):
            self.assertTrue((Path(server.STATIC_DIR) / "art" / art_name).is_file())


if __name__ == "__main__":
    unittest.main()
