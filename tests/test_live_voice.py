"""Live voice: speak-as-it-thinks signal, talk-over setting, and the shared JS speech helpers."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import atelier_brain as brain
import atelier_companion as ac

ROOT = Path(__file__).resolve().parents[1]


class BargeSetting(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for p in (mock.patch.object(brain, "SETTINGS_PATH", Path(self.tmp.name) / "s.json"),
                  mock.patch.object(brain, "get_secret", return_value="")):
            p.start()
            self.addCleanup(p.stop)

    def test_on_by_default_and_toggles(self):
        self.assertIs(brain.load_settings()["barge_in"], True)
        self.assertIs(brain.save_settings({"barge_in": False})["barge_in"], False)


class HushPassThrough(unittest.TestCase):
    def test_offline_hush_reaches_the_client_before_tokens(self):
        def fake_chat(conn, text, prior):
            yield ("hush", None)
            yield ("token", "Offline digest. ")
            yield ("mode", "offline")
        conn = mock.MagicMock()
        with mock.patch.object(ac, "route", return_value=None), mock.patch.object(ac, "_chat", fake_chat), \
             mock.patch.object(ac.je, "ensure_session", return_value=1), mock.patch.object(ac.je, "get_session_messages", return_value=[]), \
             mock.patch.object(ac.je, "append_message", return_value={"id": 7}):
            kinds = [k for k, _ in ac.stream_turn(conn, None, "what is entropy")]
        self.assertIn("hush", kinds)
        self.assertLess(kinds.index("hush"), kinds.index("token"))
        self.assertEqual(kinds[-1], "done")


JS = r"""
global.window = {};
require(process.argv[1]);
const SP = window.AtelierSpeech, out = {};
const clean = s => s.replace(/```[\s\S]*?```/g, " ").replace(/[*_#>|`]/g, "").replace(/\s+/g, " ").trim();
const full = "Sure. That is a fair question about orbs. Here is code:\n```py\nprint('a. b.')\n```\nAfter the code it works. Last bit\n---\nDetail one. Detail two.";
const f = SP.feeder(clean); const got = [];
for (let i = 1; i <= full.length; i++) got.push(...f.take(full.slice(0, i), false, { count: 2 }));
got.push(...f.take(full, true, { chars: 500 }));
out.chunks = got;
out.answers = ["yes", "Yes please.", "go ahead", "no", "cancel that", "yes but change it", "okay so what does it do"].map(SP.answer);
out.stop = [SP.isStop("stop"), SP.isStop("okay stop please"), SP.isStop("stop the timer")];
out.echo = [SP.selfEcho("that is a fair question", "That is a fair question about orbs."), SP.selfEcho("open my calendar", "Here is the weather")];
const b = SP.barge(); let fired = -1;
for (let k = 0; k < 40; k++) if (b.frame(k < 20 ? 0.08 : 0.5, 0.1, 43, 0.005) && fired < 0) fired = k;
const quiet = SP.barge(); let falseHit = false;
for (let k = 0; k < 60; k++) if (quiet.frame(0.09, 0.1, 43, 0.005)) falseHit = true;
out.barge = { fired, falseHit };
const log = [];
const Q = SP.queue({ fetch: async t => (t.includes("fail") ? null : { t }), play: async a => (log.push("play " + a.t), true),
  fallback: async t => (log.push("fallback " + t), true), useServer: () => true });
Q.push("one"); Q.push("fail two"); Q.push("three");
Q.idle().then(() => { out.queue = log; console.log(JSON.stringify(out)); });
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class SpeechHelpers(unittest.TestCase):
    def test_js_helpers(self):
        r = subprocess.run(["node", "-e", JS, str(ROOT / "static" / "atelier_speech.js")], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        o = json.loads(r.stdout)
        self.assertEqual(o["chunks"], ["Sure. That is a fair question about orbs.", "Here is code: After the code it works.", "Last bit"])
        self.assertEqual(o["answers"], ["yes", "yes", "yes", "no", "no", None, None])
        self.assertEqual(o["stop"], [True, True, False])
        self.assertEqual(o["echo"], [True, False])
        self.assertGreater(o["barge"]["fired"], 20)
        self.assertFalse(o["barge"]["falseHit"])
        self.assertEqual(o["queue"], ["play one", "fallback fail two", "play three"])


if __name__ == "__main__":
    unittest.main()
