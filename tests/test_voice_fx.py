import tempfile
import unittest
from pathlib import Path
from unittest import mock

import atelier_brain as brain


class VoiceFxSettings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for p in (mock.patch.object(brain, "SETTINGS_PATH", Path(self.tmp.name) / "s.json"),
                  mock.patch.object(brain, "get_secret", return_value="")):
            p.start()
            self.addCleanup(p.stop)

    def test_defaults_are_untouched(self):
        s = brain.load_settings()
        self.assertEqual((s["voice_fx"], s["voice_fx_amount"], s["voice_pitch"], s["voice_room"]), ("original", 6, 0, 0))

    def test_ranges_and_enum(self):
        s = brain.save_settings({"voice_fx": "helmet", "voice_fx_amount": 99, "voice_pitch": "-9", "voice_room": 4})
        self.assertEqual((s["voice_fx"], s["voice_fx_amount"], s["voice_pitch"], s["voice_room"]), ("helmet", 10, -6, 4))
        for bad in ({"voice_fx": "chipmunk"}, {"voice_pitch": "x"}):
            with self.assertRaises(ValueError):
                brain.save_settings(bad)


if __name__ == "__main__":
    unittest.main()
