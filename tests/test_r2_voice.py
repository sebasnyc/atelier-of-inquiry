"""r2 voice: GPU ears, hotwords, TTS fallback chain, stock phrases, Fish request, hearing log, trust light,
wake samples, phonetic wake, hold-to-talk, wake-word training script. No network, GPU, mic or Windows needed."""

from __future__ import annotations

import array
import base64
import importlib.machinery
import json
import math
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy  # noqa: F401

import atelier_brain as brain
import atelier_hearing as H
import atelier_holdkey as HK
import atelier_voice as V
import atelier_wake as W
import db

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import train_wake_word as TW  # noqa: E402


def tone(secs=0.8, amp=0.3, lead=0.2):
    pcm = array.array("h", [0] * int(lead * W.SR))
    pcm.extend(int(amp * 32767 * math.sin(2 * math.pi * 220 * i / W.SR)) for i in range(int(secs * W.SR)))
    pcm.extend([0] * int(0.2 * W.SR))
    return W.to_wav(pcm)


class Tmp(unittest.TestCase):
    """Settings, data folder and module state isolated per test."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        for p in (mock.patch.object(brain, "SETTINGS_PATH", self.dir / "s.json"),
                  mock.patch.object(brain, "get_secret", return_value="k"),
                  mock.patch.object(H, "ROOT", self.dir),
                  mock.patch.object(db, "ROOT_DIR", self.dir)):
            p.start()
            self.addCleanup(p.stop)
        H._HEARD.clear(); H._EGRESS.clear(); H._INFLIGHT.clear(); H._LOADED["done"] = False
        V._CACHE.clear(); V._WHISPER.clear(); V._HOT.update(at=0.0, terms=[])
        V._GPU.update(checked=False, ok=False, failed=""); V._FALLBACK_TOLD["at"] = 0.0

    def save(self, **kw):
        return brain.save_settings(kw)


class Settings(Tmp):
    def test_defaults_and_validation(self):
        s = brain.load_settings()
        for k, v in {"whisper_device": "auto", "tts_fallback": "auto", "late_night": "auto", "conversation_mode": True,
                     "hold_to_talk": True, "hearing_log": True, "trust_light": True, "afterthought": True, "stock_phrases": True}.items():
            self.assertEqual(s[k], v, k)
        self.assertEqual(self.save(whisper_device="cuda", late_night="on", hearing_log=False)["whisper_device"], "cuda")
        with self.assertRaises(ValueError):
            self.save(whisper_device="tpu")
        with self.assertRaises(ValueError):
            self.save(hold_to_talk="yes")


class GpuEars(Tmp):
    def test_plan(self):
        s = dict(brain.load_settings(), builtin_whisper_model="base.en")
        with mock.patch.object(V, "_cuda_ok", return_value=True):
            self.assertEqual(V.ears_plan(s), {"device": "cuda", "compute": "float16", "model": "small.en"})
            self.assertEqual(V.ears_plan(dict(s, whisper_device="cpu"))["device"], "cpu")
            self.assertEqual(V.ears_plan(dict(s, whisper_gpu_model=""))["model"], "base.en")
        with mock.patch.object(V, "_cuda_ok", return_value=False):
            p = V.ears_plan(dict(s, whisper_device="cuda"))
            self.assertEqual((p["device"], p["compute"], p["model"]), ("cpu", "int8", "base.en"))
            self.assertIn("CUDA", p["note"])

    def fake_fw(self, cuda_fails=False, hotwords=True):
        made = []

        class Seg:
            text = " tokamak notes "

        class Model:
            def __init__(self, name, device="cpu", compute_type="int8"):
                if device == "cuda" and cuda_fails:
                    raise RuntimeError("cublas64_12.dll not found")
                made.append((name, device, compute_type))
                self.kw = None

            if hotwords:
                def transcribe(self, path, beam_size=1, vad_filter=True, initial_prompt=None, hotwords=None):
                    Model.last = dict(initial_prompt=initial_prompt, hotwords=hotwords)
                    return [Seg()], types.SimpleNamespace(language="en")
            else:
                def transcribe(self, path, beam_size=1, vad_filter=True, initial_prompt=None):
                    Model.last = dict(initial_prompt=initial_prompt)
                    return [Seg()], types.SimpleNamespace(language="en")

        mod = types.ModuleType("faster_whisper")
        mod.__spec__ = importlib.machinery.ModuleSpec("faster_whisper", None)
        mod.WhisperModel = Model
        return mod, made, Model

    def test_cuda_failure_falls_back_to_cpu_and_hotwords_are_passed(self):
        mod, made, Model = self.fake_fw(cuda_fails=True)
        s = brain.load_settings()
        with mock.patch.dict(sys.modules, {"faster_whisper": mod}), mock.patch.object(V, "_cuda_ok", return_value=True), \
             mock.patch.object(V, "_db_terms", return_value=(["Grad-Shafranov"], ["Calc III notes"])):
            r = V._builtin(b"x" * 400, ".wav", None, s)
            self.assertEqual(r["text"], "tokamak notes")
            self.assertEqual(made, [("small.en", "cpu", "int8")])
            self.assertIn("GPU couldn't load", V._GPU["failed"])
            self.assertIn("Grad-Shafranov", Model.last["hotwords"])
            # later plans stay on the CPU, and the model stays loaded
            self.assertEqual(V.ears_plan(s)["device"], "cpu")
            V._builtin(b"x" * 400, ".wav", None, s)
            self.assertEqual(len(made), 2)  # plan changed model to base.en on CPU; loaded once more, then cached
            V._builtin(b"x" * 400, ".wav", None, s)
            self.assertEqual(len(made), 2)

    def test_old_faster_whisper_gets_terms_in_the_prompt(self):
        mod, made, Model = self.fake_fw(hotwords=False)
        with mock.patch.dict(sys.modules, {"faster_whisper": mod}), mock.patch.object(V, "_cuda_ok", return_value=False), \
             mock.patch.object(V, "_db_terms", return_value=([], [])):
            V._builtin(b"x" * 400, ".wav", None, brain.load_settings())
            self.assertTrue(Model.last["initial_prompt"].startswith("Atelier. "))
            self.assertIn("eigenvalue", Model.last["initial_prompt"])
            V._HOT.update(at=0.0, terms=[])
            V._builtin(b"x" * 400, ".wav", None, dict(brain.load_settings(), whisper_hotwords=False))
            self.assertEqual(Model.last["initial_prompt"], "Atelier")

    def test_build_hotwords(self):
        out = V.build_hotwords([["Atelier"], ["Spotify", "spotify", "  ", "x" * 50, "123"], ["Laplace transform"]], limit_chars=40)
        self.assertEqual(out, ["Atelier", "Spotify", "Laplace transform"])
        self.assertEqual(V.build_hotwords([["aaaa", "bbbb", "cccc"]], limit_chars=12), ["aaaa", "bbbb"])

    def test_ears_status(self):
        with mock.patch.object(V, "_cuda_ok", return_value=False):
            st = V.ears_status()
        self.assertEqual(st["device"], "cpu")
        self.assertIn("installed", st)


MP3 = b"ID3" + b"\0" * 64


class FakeResp:
    def __init__(self, data=MP3):
        self.data, self.headers = data, {"Content-Type": "audio/mpeg"}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        return self.data


class Fish(Tmp):
    def test_text_helpers(self):
        self.assertEqual(V.fish_model("s1"), "s2-pro")
        self.assertEqual(V.fish_model("speech-1.6"), "s2-pro")
        self.assertEqual(V.fish_model("s3-pro"), "s3-pro")
        self.assertEqual(V.fish_text("(happy) Nice. (whispering) quiet"), "[happy] Nice. [whispering] quiet")
        self.assertEqual(V.fish_text("f(x) = 2"), "f(x) = 2")
        self.assertEqual(V.plain_text("[happy] Nice, (sigh) done."), "Nice, done.")
        self.assertEqual(V.clean_for_speech("Main line. ||| Oh, and one more."), "Main line.")

    def test_request_uses_new_tag_style_and_records_egress(self):
        sent = []

        class Op:
            def open(self, req, timeout=0):
                sent.append(req)
                self.inflight = H.trust()["active"]
                return FakeResp()
        op = Op()
        s = dict(brain.load_settings(), fish_model="s2-pro", voice_provider="fish")
        with mock.patch.object(brain, "opener", return_value=op):
            res = V._fish_tts("(happy) Timer set.", s)
        self.assertEqual(res, (MP3, "audio/mpeg"))
        body = json.loads(sent[0].data)
        self.assertEqual(body["text"], "[happy] Timer set.")
        self.assertEqual(body["latency"], "balanced")
        self.assertEqual(sent[0].get_header("Model"), "s2-pro")
        self.assertTrue(op.inflight)
        t = H.trust(s=s)
        self.assertEqual(t["last"]["dest"], "Fish Audio")
        self.assertEqual(t["cloud"]["voice"], "Fish Audio")
        self.assertFalse(H._INFLIGHT)


class NeverQuiet(Tmp):
    def setUp(self):
        super().setUp()
        self.save(voice_provider="fish")

    def test_fish_failure_uses_system_voice_and_says_so_once(self):
        wav = (b"RIFF" + b"\0" * 60, "audio/wav")
        told = []
        with mock.patch.object(V, "_fish_tts", return_value=None), mock.patch.object(V, "_system_tts", return_value=wav) as sy, \
             mock.patch("atelier_scheduler.publish", side_effect=lambda *a, **k: told.append(a)):
            self.assertEqual(V.synthesize("[happy] Here is the answer."), wav)
            self.assertEqual(sy.call_args[0][0], "Here is the answer.")
            self.assertEqual(V.synthesize("Second line."), wav)
        self.assertEqual(len(told), 1)
        self.assertIn("system voice", told[0][1])
        self.assertEqual(V._CACHE, {})  # fallback audio isn't cached, so Fish is tried again next time

    def test_fallback_off_stays_quiet(self):
        self.save(tts_fallback="off")
        with mock.patch.object(V, "_fish_tts", return_value=None), mock.patch.object(V, "_system_tts") as sy:
            self.assertIsNone(V.synthesize("Hello there."))
        sy.assert_not_called()

    def test_local_neural_comes_first(self):
        model = self.dir / "en_GB-voice.onnx"
        model.write_bytes(b"x")
        (self.dir / "en_GB-voice.onnx.json").write_text("{}")
        self.save(local_tts_model=str(model))
        with mock.patch.object(V.shutil, "which", side_effect=lambda n: "/usr/bin/piper" if n == "piper" else None):
            self.assertEqual(V.local_neural_engine(brain.load_settings()), "piper")
        with mock.patch.object(V, "_fish_tts", return_value=None), mock.patch.object(V, "_local_neural", return_value=(b"RIFFn", "audio/wav")), \
             mock.patch.object(V, "local_neural_engine", return_value="piper"), mock.patch.object(V, "_system_tts") as sy, \
             mock.patch("atelier_scheduler.publish"):
            self.assertEqual(V.synthesize("Hi."), (b"RIFFn", "audio/wav"))
        sy.assert_not_called()

    def test_stock_phrases_play_from_disk_when_fish_is_down(self):
        with mock.patch.object(V, "_fish_tts", return_value=(MP3, "audio/mpeg")):
            self.assertEqual(V.synthesize("Yes?"), (MP3, "audio/mpeg"))
            V.synthesize("Not a stock line.")
        files = list((self.dir / "voice_cache").rglob("*.mp3"))
        self.assertEqual(len(files), 1)
        V._CACHE.clear()
        with mock.patch.object(V, "_fish_tts", return_value=None) as f, mock.patch.object(V, "_system_tts") as sy:
            self.assertEqual(V.synthesize("yes?"), (MP3, "audio/mpeg"))
        f.assert_not_called()
        sy.assert_not_called()
        self.assertIn("Yes?", V.stock_status()["cached"])

    def test_render_stock(self):
        with mock.patch.object(V, "_fish_tts", return_value=(MP3, "audio/mpeg")) as f:
            r = V.render_stock(brain.load_settings())
            self.assertEqual(r["rendered"], len(V.STOCK_PHRASES))
            self.assertEqual(V.render_stock(brain.load_settings())["rendered"], 0)
        self.assertEqual(f.call_count, len(V.STOCK_PHRASES))

    def test_afterthought_rule(self):
        self.assertIn("|||", V.afterthought_rule(brain.load_settings()))
        self.assertEqual(V.afterthought_rule(dict(brain.load_settings(), afterthought=False)), "")


class HearingLog(Tmp):
    def test_log_keeps_last_20_and_deletes(self):
        for i in range(25):
            H.heard(f"line {i}", provider="builtin")
        items = H.log()
        self.assertEqual(len(items), 20)
        self.assertEqual(items[0]["text"], "line 24")
        self.assertEqual(H.forget(items[0]["id"]), 1)
        self.assertEqual(len(H.log()), 19)
        H._HEARD.clear(); H._LOADED["done"] = False  # reload from disk
        self.assertEqual(len(H.log()), 19)
        self.assertEqual(H.forget(), 19)
        self.assertEqual(H.log(), [])

    def test_off_and_empty(self):
        self.assertIsNone(H.heard("  "))
        self.assertIsNone(H.heard("hello", s={"hearing_log": False}))

    def test_transcribe_records_with_purpose_and_cloud(self):
        self.save(ears_provider="groq")
        with mock.patch.object(V, "_transcribe", return_value={"text": "open my notes", "provider": "groq"}):
            V.transcribe(b"x" * 300)
        with mock.patch.object(V, "_transcribe", return_value={"error": "nope", "provider": "groq"}):
            V.transcribe(b"x" * 300)
        with mock.patch.object(V, "transcribe", return_value={"text": "atelier"}) as t:
            W._transcribe(b"wav")
        self.assertEqual(t.call_args.kwargs["purpose"], "wake")
        e = H.log()[0]
        self.assertEqual((e["text"], e["cloud"], e["purpose"]), ("open my notes", True, "speech"))
        self.assertEqual(len(H.log()), 1)

    def test_trust_light_window(self):
        tok = H.egress_begin("Groq", "audio")
        self.assertTrue(H.trust(s={})["active"])
        H.egress_end(tok)
        self.assertTrue(H.trust(s={})["active"])           # just finished: still lit briefly
        import time
        self.assertFalse(H.trust(now=time.time() + 10, s={})["active"])
        self.assertEqual(H.cloud_paths({"ears_provider": "builtin", "voice_provider": "system", "brain_provider": "local"}),
                         {"ears": "", "voice": "", "brain": ""})


class WakeSamples(Tmp):
    def test_save_count_clear(self):
        st = H.save_sample(tone(), "pos", word="atelier")
        self.assertEqual(st["counts"], {"pos": 1, "neg": 0})
        H.save_sample(tone(), "pos", word="atelier")
        H.save_sample(tone(), "neg", word="atelier")
        self.assertEqual(sorted(p.name for p in (self.dir / "wake_samples" / "atelier" / "pos").iterdir()), ["sample_001.wav", "sample_002.wav"])
        with self.assertRaises(ValueError):
            H.save_sample(W.to_wav(array.array("h", [0] * W.SR)), "pos", word="atelier")  # silence
        with self.assertRaises(ValueError):
            H.save_sample(tone(), "maybe", word="atelier")
        with self.assertRaises(ValueError):
            H.save_sample(b"junk", "pos", word="atelier")
        self.assertEqual(H.clear_samples(word="atelier")["counts"], {"pos": 0, "neg": 0})


class Api(Tmp):
    def call(self, method, path, body=None, qs=None):
        with mock.patch.object(V, "warm_ears_async"):
            return H.api(method, path, qs or {}, body)

    def test_routes(self):
        self.assertIsNone(self.call("GET", "/api/memory/x"))
        code, d = self.call("GET", "/api/voice/trust")
        self.assertEqual(code, 200)
        self.assertIn("cloud", d)
        H.heard("hello there")
        code, d = self.call("GET", "/api/voice/heard")
        hid = d["items"][0]["id"]
        self.assertEqual(self.call("DELETE", f"/api/voice/heard/{hid}"), (200, {"deleted": 1}))
        self.assertEqual(self.call("DELETE", f"/api/voice/heard/{hid}")[0], 404)
        b64 = "data:audio/wav;base64," + base64.b64encode(tone()).decode()
        code, d = self.call("POST", "/api/voice/wake-samples", {"audio_base64": b64, "kind": "pos"})
        self.assertEqual((code, d["counts"]["pos"]), (200, 1))
        self.assertEqual(self.call("POST", "/api/voice/wake-samples", {"audio_base64": "", "kind": "pos"})[0], 400)
        self.assertEqual(self.call("DELETE", "/api/voice/wake-samples", qs={"kind": ["pos"]})[1]["counts"]["pos"], 0)
        self.assertEqual(self.call("GET", "/api/voice/nope")[0], 404)
        code, d = self.call("POST", "/api/voice/stock", {})
        self.assertIn("Fish", d["error"])


class Phonetic(unittest.TestCase):
    def test_sounds_like(self):
        for t in ("atalia", "atellya", "atelie", "heyatelier", "ateller", "atteliers"):
            self.assertTrue(W.sounds_like(t), t)
        for t in ("italy", "hotel", "adaily", "atlas", "tellme", "eatlater"):
            self.assertFalse(W.sounds_like(t), t)
        self.assertTrue(W.sounds_like("novah", "nova"))

    def test_match_text(self):
        self.assertEqual(W.match_text("a tell ya what's on today")["rest"], "what's on today")
        self.assertEqual(W.match_text("Atalia set a timer")["rest"], "set a timer")
        self.assertTrue(W.match_text("at Elie")["hit"])
        for t in ("plan an Italy trip", "set a daily reminder", "the hotel is near"):
            self.assertFalse(W.match_text(t)["hit"], t)
        self.assertGreaterEqual(W.match_text("Atalia")["score"], W.thresholds(1)["fuzzy"])


class HoldKey(unittest.TestCase):
    def run_seq(self, downs, **kw):
        ev, t = [], [0.0]
        it = iter(downs)
        r = HK.watch(lambda: next(it, False), lambda: ev.append("tap"), lambda: ev.append("hold"), lambda: ev.append("release"),
                     sleep=lambda s: t.__setitem__(0, t[0] + s), clock=lambda: t[0], **kw)
        return r, ev

    def test_tap_hold_timeout(self):
        self.assertEqual(self.run_seq([True] * 5), ("tap", ["tap"]))                     # 150 ms
        self.assertEqual(self.run_seq([True] * 30), ("hold", ["hold", "release"]))      # 900 ms
        self.assertEqual(self.run_seq([True] * 999, max_s=1.0), ("timeout", ["hold", "release"]))
        self.assertEqual(self.run_seq([False]), ("tap", ["tap"]))

    def test_off_windows_taps_at_once(self):
        ev = []
        with mock.patch.object(HK.os, "name", "posix"):
            self.assertFalse(HK.start(65, lambda: ev.append("tap"), lambda: ev.append("hold"), lambda: None))
        self.assertEqual(ev, ["tap"])
        self.assertFalse(HK.key_down(65))


class TrainScript(unittest.TestCase):
    def test_dry_run_writes_config_and_plan(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "s" / "pos").mkdir(parents=True)
            for i in range(3):
                (d / "s" / "pos" / f"sample_{i:03d}.wav").write_bytes(tone())
            rc = TW.main(["--samples-dir", str(d / "s"), "--out", str(d / "o"), "--steps", "100"])
            self.assertEqual(rc, 1)  # not ready: few clips, no data paths
            txt = (d / "o" / "atelier.yml").read_text()
            self.assertIn('target_phrase:\n  - "atelier"', txt)
            self.assertIn("steps: 100", txt)
            self.assertIn('"hotel"', txt)
            plan = TW.plan(d / "o" / "atelier.yml")
            self.assertEqual([p[-1] for p in plan], ["--generate_clips", "--augment_clips", "--train_model"])
            self.assertEqual(len(TW.find_samples(d / "s")["pos"]), 3)
            probs = TW.problems(types.SimpleNamespace(piper=None, negatives=None, validation=None), TW.find_samples(d / "s"))
            self.assertTrue(any("3 wake-word clips" in p for p in probs))


class ServerWiring(unittest.TestCase):
    def test_server_and_app_hooks_present(self):
        src = (ROOT / "server.py").read_text(encoding="utf-8")
        self.assertIn("atelier_hearing.api(", src)
        self.assertIn('"/atelier_hearing.js"', src)
        app = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertIn("atelier_holdkey.start(", app)
        for page in ("orb.html", "index.html"):
            self.assertIn('src="/atelier_hearing.js"', (ROOT / "static" / page).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
