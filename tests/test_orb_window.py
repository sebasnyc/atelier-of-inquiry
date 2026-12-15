import unittest

import app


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


if __name__ == "__main__":
    unittest.main()
