"""Local wake word: detector engines, fuzzy match, settings validation. No audio hardware needed."""

from __future__ import annotations

import array
import importlib.util
import io
import math
import sys
import tempfile
import types
import unittest
import wave
from pathlib import Path
from unittest import mock

import numpy  # noqa: F401  (loaded up front: patch.dict(sys.modules) must not unload it)

import atelier_brain as brain
import atelier_wake as W


def tone(secs: float, amp: float = 0.3, lead: float = 0.3, tail: float = 0.3) -> array.array:
    pcm = array.array("h", [0] * int(lead * W.SR))
    pcm.extend(int(amp * 32767 * math.sin(2 * math.pi * 220 * i / W.SR)) for i in range(int(secs * W.SR)))
    pcm.extend([0] * int(tail * W.SR))
    return pcm


def wav_secs(data: bytes) -> float:
    with wave.open(io.BytesIO(data)) as w:
        return w.getnframes() / w.getframerate()


def cfg(**kw):
    s = {"wake_word_enabled": True, "wake_engine": "auto", "wake_sensitivity": 5, "wake_model_path": "",
         "wake_word": "atelier", "ears_provider": "builtin"}
    s.update(kw)
    return s


class Match(unittest.TestCase):
    def test_hits(self):
        for t in ("Atelier, what's the weather?", "hey atelier open my notes", "a tally a set a timer", "Attelier lights", "hotelier"):
            self.assertTrue(W.match_text(t)["hit"], t)
        self.assertEqual(W.match_text("Hey Atelier, what's the weather?")["rest"], "what's the weather")

    def test_misses(self):
        for t in ("", "the hotel is near", "at the library", "tell me a story", "let's eat later"):
            self.assertFalse(W.match_text(t)["hit"], t)

    def test_custom_word_and_sensitivity(self):
        self.assertTrue(W.match_text("okay nova play music", "nova", 0.8)["hit"])
        loose, strict = W.thresholds(10), W.thresholds(1)
        self.assertLess(loose["model"], strict["model"])
        self.assertLess(loose["fuzzy"], strict["fuzzy"])
        self.assertEqual(W.thresholds("junk"), W.thresholds(5))


class Pcm(unittest.TestCase):
    def test_roundtrip_and_format(self):
        pcm = tone(0.2)
        self.assertEqual(list(W.read_wav(W.to_wav(pcm))), list(pcm))
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(44100); w.writeframes(b"\0\0" * 100)
        with self.assertRaises(ValueError):
            W.read_wav(buf.getvalue())
        with self.assertRaises(ValueError):
            W.read_wav(b"not a wav")
        with self.assertRaises(ValueError):
            W.read_wav(W.to_wav(array.array("h", [0] * int(5 * W.SR))))

    def test_energy_gate(self):
        self.assertIsNone(W.voiced_span(array.array("h", [0] * W.SR)))
        span = W.voiced_span(tone(0.5))
        self.assertIsNotNone(span)
        self.assertGreaterEqual(span[2], 400)


class Fallback(unittest.TestCase):
    def make(self, text="Atelier open my notes", err=None, **kw):
        self.calls = []

        def tr(audio):
            self.calls.append(wav_secs(audio))
            return {"error": err} if err else {"text": text}
        s = cfg(**kw)
        return W.WakeDetector(transcribe=tr, settings=lambda: s)

    def test_silence_never_transcribed(self):
        d = self.make()
        r = d.detect(W.to_wav(array.array("h", [3] * W.SR)))
        self.assertEqual((r["hit"], r.get("gated")), (False, True))
        self.assertEqual(self.calls, [])

    def test_hit_transcribes_short_window(self):
        d = self.make()
        r = d.detect(W.to_wav(tone(2.5)))
        self.assertTrue(r["hit"])
        self.assertEqual(r["engine"], "fallback")
        self.assertEqual(r["rest"], "open my notes")
        self.assertLessEqual(self.calls[0], W.WINDOW_S + 1e-6)

    def test_miss_and_errors(self):
        self.assertFalse(self.make(text="pass the salt").detect(W.to_wav(tone(1)))["hit"])
        self.assertIsNone(self.make(err="Transcription is turned off.").detect(W.to_wav(tone(1)))["hit"])
        self.assertIsNone(self.make().detect(b"junk")["hit"])

    def test_off_and_browser_ears_fall_back(self):
        r = self.make(wake_word_enabled=False).detect(W.to_wav(tone(1)))
        self.assertEqual((r["hit"], r["engine"]), (None, "off"))
        r = self.make(ears_provider="browser").detect(W.to_wav(tone(1)))
        self.assertIsNone(r["hit"])
        self.assertEqual(self.calls, [])

    def test_model_requested_but_missing(self):
        d = self.make(wake_engine="model")
        with mock.patch.object(W.importlib.util, "find_spec", return_value=None):
            r = d.resolve()
        self.assertEqual(r["engine"], "fallback")
        self.assertIn("isn't installed", r["detail"])
        self.assertTrue(r["ready"])


class FakeModel:
    score = 0.9
    fail = False
    instances = 0

    def __init__(self, wakeword_models, inference_framework="onnx"):
        if FakeModel.fail:
            raise RuntimeError("feature models missing")
        FakeModel.instances += 1
        self.frames = 0

    def reset(self):
        self.frames = 0

    def predict(self, x):
        assert len(x) == W.OWW_CHUNK
        self.frames += 1
        return {"atelier": FakeModel.score if self.frames == 5 else 0.01}


class ModelEngine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "atelier.onnx"
        self.path.write_bytes(b"onnx")
        pkg = types.ModuleType("openwakeword")
        mod = types.ModuleType("openwakeword.model")
        mod.Model = FakeModel
        pkg.model = mod
        p = mock.patch.dict(sys.modules, {"openwakeword": pkg, "openwakeword.model": mod})
        p.start()
        self.addCleanup(p.stop)
        real = importlib.util.find_spec
        f = mock.patch.object(W.importlib.util, "find_spec", side_effect=lambda n, *a: object() if n == "openwakeword" else real(n, *a))
        f.start()
        self.addCleanup(f.stop)
        FakeModel.score, FakeModel.fail, FakeModel.instances = 0.9, False, 0
        self.calls = []

    def det(self, **kw):
        s = cfg(wake_model_path=str(self.path), **kw)
        return W.WakeDetector(transcribe=lambda a: self.calls.append(a) or {"text": "atelier"}, settings=lambda: s)

    def test_hit_and_miss_without_transcription(self):
        d = self.det()
        self.assertEqual(d.resolve()["engine"], "model")
        r = d.detect(W.to_wav(tone(1.2)))
        self.assertEqual((r["hit"], r["engine"]), (True, "model"))
        FakeModel.score = 0.1
        self.assertFalse(d.detect(W.to_wav(tone(1.2)))["hit"])
        self.assertEqual(self.calls, [])
        self.assertEqual(FakeModel.instances, 1)  # cached

    def test_sensitivity_moves_threshold(self):
        FakeModel.score = 0.4
        self.assertFalse(self.det(wake_sensitivity=1).detect(W.to_wav(tone(1.2)))["hit"])
        self.assertTrue(self.det(wake_sensitivity=10).detect(W.to_wav(tone(1.2)))["hit"])

    def test_broken_model_falls_back(self):
        FakeModel.fail = True
        d = self.det()
        r = d.detect(W.to_wav(tone(1.2)))
        self.assertEqual((r["hit"], r["engine"]), (True, "fallback"))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(d.resolve()["engine"], "fallback")  # remembered until the file changes

    def test_fallback_engine_ignores_model(self):
        self.det(wake_engine="fallback").detect(W.to_wav(tone(1.2)))
        self.assertEqual(FakeModel.instances, 0)
        self.assertEqual(len(self.calls), 1)


class Settings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for p in (mock.patch.object(brain, "SETTINGS_PATH", Path(self.tmp.name) / "s.json"),
                  mock.patch.object(brain, "get_secret", return_value="")):
            p.start()
            self.addCleanup(p.stop)

    def test_defaults(self):
        s = brain.load_settings()
        self.assertEqual((s["wake_word_enabled"], s["wake_engine"], s["wake_sensitivity"], s["wake_model_path"]), (True, "auto", 5, ""))

    def test_validation(self):
        self.assertEqual(brain.save_settings({"wake_sensitivity": 0})["wake_sensitivity"], 1)
        self.assertEqual(brain.save_settings({"wake_sensitivity": "99"})["wake_sensitivity"], 10)
        self.assertEqual(brain.save_settings({"wake_engine": "model", "wake_word_enabled": False})["wake_engine"], "model")
        for bad in ({"wake_sensitivity": "x"}, {"wake_engine": "cloud"}, {"wake_word_enabled": "yes"},
                    {"wake_model_path": "C:/x/model.bin"}, {"wake_model_path": str(Path(self.tmp.name) / "none.onnx")}):
            with self.assertRaises(ValueError, msg=bad):
                brain.save_settings(bad)
        m = Path(self.tmp.name) / "atelier.tflite"
        m.write_bytes(b"x")
        self.assertEqual(brain.save_settings({"wake_model_path": f'"{m}"'})["wake_model_path"], str(m))
        m.unlink()
        self.assertEqual(brain.save_settings({"wake_sensitivity": 3})["wake_sensitivity"], 3)  # stale path doesn't block other saves
        self.assertEqual(brain.save_settings({"wake_model_path": ""})["wake_model_path"], "")


if __name__ == "__main__":
    unittest.main()
