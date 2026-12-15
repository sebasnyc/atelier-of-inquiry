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
// a noisy, auto-gained mic: speech from 3 s to 6 s over steady noise must end soon after 6 s
let seed = 7; const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
const E = SP.ears(); let hot = 0, cap = null; out.ends = null;
for (let k = 0; k < 600 && out.ends === null; k++) {
  const t = k * 0.0427, talk = t > 3 && t < 6 && Math.sin(t * 25) > -0.3;
  const rms = talk ? 0.12 * (0.6 + 0.8 * rnd()) : 0.04 * (0.7 + 0.6 * rnd());
  E.learn(rms, 42.7);
  if (cap) { if (E.voiced(rms)) { cap.v += 42.7; cap.q = 0; } else cap.q += 42.7; if (cap.v > 300 && cap.q > 900) out.ends = [cap.t0, t]; continue; }
  if (rms > E.startThr()) { hot += 42.7; if (hot >= 90) { cap = { v: 120, q: 0, t0: t }; E.begin(); } } else hot = 0;
}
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
        start, end = o["ends"]
        self.assertGreater(start, 2.9)
        self.assertTrue(6.0 < end < 7.5, end)
        self.assertEqual(o["echo"], [True, False])
        self.assertGreater(o["barge"]["fired"], 20)
        self.assertFalse(o["barge"]["falseHit"])
        self.assertEqual(o["queue"], ["play one", "fallback fail two", "play three"])


JS2 = r"""
global.window = {};
require(process.argv[1]);
const SP = window.AtelierSpeech, out = {};
// the bug: a woken one-word "yes" must confirm a waiting action
out.wake = [SP.afterWake("yes", true), SP.afterWake("yes", false), SP.afterWake("no", true), SP.afterWake("", true),
            SP.afterWake("what's next", false), SP.afterWake("banana", true)];
out.match = ["a tell ya what time is it", "Atalia, open my notes", "hey Atelier yes", "plan an Italy trip", "set a daily reminder"]
  .map(t => SP.wakeMatch(t)).map(m => m.hit ? m.rest : null);
// afterthought: held, then dropped when the user does something
out.split = SP.splitAfter("Main. ```\na ||| b\n``` more.|||  Oh, and problem 4 matches.");
const clean = s => s.replace(/\s+/g, " ").trim();
const f = SP.feeder(clean, 14, { fast: true }), got = [];
const full = "The short answer, as it turns out, is yes. Second sentence is here.|||Oh, and one more.";
for (let i = 1; i <= full.length; i++) got.push(...f.take(full.slice(0, i), false, { count: 3 }));
got.push(...f.take(full, true, { chars: 500 }));
out.fast = got;
const slow = SP.feeder(clean), g2 = [];
for (let i = 1; i <= full.length; i++) g2.push(...slow.take(full.slice(0, i), false, { count: 3 }));
out.slow = g2;
out.closer = ["thanks", "Thank you, Atelier.", "okay that's all", "nothing else", "thanks, what about tomorrow"].map(SP.isCloser);
out.back = ["mm-hmm", "uh huh", "yeah yeah", "right", "yeah but why", "stop"].map(SP.isBackchannel);
out.resume = ["go on", "yes please", "keep going", "sure, continue", "no", "what time is it"].map(SP.isResume);
out.wait = ["wait", "hold on", "hang on please", "stop", "shut up"].map(SP.isWait);
// learned pause: a slow talker's 0.6 s pauses stretch the end-of-turn silence
const P = SP.pauses(); P.begin(); out.pauseBase = P.limit(750);
for (let r = 0; r < 6; r++) { for (let k = 0; k < 8; k++) P.frame(true, 43); for (let k = 0; k < 14; k++) P.frame(false, 43); }
P.frame(true, 43);
out.pause = [Math.round(P.ema), P.limit(750)];
const P2 = SP.pauses(300); out.pauseSeed = P2.limit(750);
const d = (h, m = 0) => new Date(2026, 0, 1, h, m);
out.night = [SP.night({}, d(23, 30)), SP.night({}, d(6, 59)), SP.night({}, d(7, 0)), SP.night({}, d(15)),
             SP.night({ late_night: "on" }, d(15)), SP.night({ late_night: "off" }, d(23, 30)),
             SP.night({ late_night_start: "20:00", late_night_end: "22:00" }, d(21)), SP.night({ late_night_start: "junk" }, d(23, 30))];
// talk-over: a seeded echo ratio (loud speakers) doesn't cut her off from her own voice
const b = SP.barge({ ratio: 2.2 }); let hit = false;
for (let k = 0; k < 40; k++) if (b.frame(0.2, 0.1, 43, 0.005)) hit = true;
out.barge = { seeded: hit, ratio: Math.round(b.ratio * 100) / 100, learned: b.learned > 0, bad: SP.barge({ ratio: 99 }).ratio };
// queue.remaining: what "wait" can resume
const Q = SP.queue({ fetch: async t => ({ t }), play: () => new Promise(r => setTimeout(() => r(true), 30)), fallback: async () => true, useServer: () => true });
Q.push("one."); Q.push("two."); Q.push("three.");
const AF = SP.afterthought({ mark: () => window.mark, deliver: t => out.after.push(t), delay: 20 });
out.after = []; window.mark = 0;
AF.hold("first thought");
const AF2 = SP.afterthought({ mark: () => window.mark, deliver: t => out.after.push(t), delay: 20 });
setTimeout(() => { out.remaining = Q.remaining(); }, 10);
setTimeout(() => { AF2.hold("dropped thought"); }, 50);
setTimeout(() => { window.mark = 1; }, 60);
setTimeout(() => { console.log(JSON.stringify(out)); }, 150);
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class SpeechHelpersR2(unittest.TestCase):
    def test_r2_helpers(self):
        r = subprocess.run(["node", "-e", JS2, str(ROOT / "static" / "atelier_speech.js")], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        o = json.loads(r.stdout)
        self.assertEqual(o["wake"], ["send", "ask", "send", "ask", "send", "ask"])
        self.assertEqual(o["match"], ["what time is it", "open my notes", "yes", None, None])
        self.assertEqual(o["split"]["after"], "Oh, and problem 4 matches.")
        self.assertIn("a ||| b", o["split"]["main"])
        self.assertEqual(o["fast"], ["The short answer,", "as it turns out, is yes.", "Second sentence is here."])
        self.assertEqual(o["slow"], ["The short answer, as it turns out, is yes.", "Second sentence is here."])
        self.assertEqual(o["closer"], [True, True, True, True, False])
        self.assertEqual(o["back"], [True, True, True, True, False, False])
        self.assertEqual(o["resume"], [True, True, True, True, False, False])
        self.assertEqual(o["wait"], [True, True, True, False, False])
        self.assertEqual(o["pauseBase"], 750)
        self.assertTrue(550 < o["pause"][0] < 650, o["pause"])
        self.assertGreater(o["pause"][1], 1100)
        self.assertEqual(o["pauseSeed"], 730)
        self.assertEqual(o["night"], [True, True, False, False, True, False, True, True])
        self.assertFalse(o["barge"]["seeded"])
        self.assertTrue(o["barge"]["learned"])
        self.assertEqual(o["barge"]["bad"], 0.8)
        self.assertEqual(o["remaining"], ["one.", "two.", "three."])
        self.assertEqual(o["after"], ["first thought"])


if __name__ == "__main__":
    unittest.main()
