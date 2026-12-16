"""Local wake word for Atelier: decide on-device whether a short clip holds "Atelier" so only real
commands reach the transcriber.

Engines
- model:    openWakeWord (optional, lazy import) with a custom "atelier" .onnx/.tflite model.
- fallback: energy gate + transcribe only a ~1.5 s window + fuzzy match. Still skips most calls:
            silence/noise is dropped locally and long chatter costs one short clip instead of the whole phrase.
"""

from __future__ import annotations

import array
import difflib
import importlib.util
import io
import math
import re
import sys
import threading
import wave
from pathlib import Path
from typing import Any, Callable

SR = 16000
FRAME = 320  # 20 ms
WINDOW_S = 1.5
MAX_CLIP_S = 4.0
OWW_CHUNK = 1280  # 80 ms, what openWakeWord expects
ENGINES = ("auto", "model", "fallback")
MODEL_EXTS = (".onnx", ".tflite")
_FILLER = {"hey", "hi", "okay", "ok", "yo", "so", "oh"}
_ALTS = {"atelier": [r"a ?tel+i?[ae]r?s?", r"at+[ae]l+[iy]?[ae]r?h?", r"a ?tell? ?(?:ye|yeah|ya)", r"a ?tally ?a", r"hotelier", r"atelie"]}


def thresholds(sensitivity: Any) -> dict[str, float]:
    try:
        s = max(1, min(10, int(sensitivity)))
    except (TypeError, ValueError):
        s = 5
    k = s - 1
    return {"model": round(0.8 - k * 0.06, 3), "fuzzy": round(0.9 - k * 0.03, 3),
            "energy": round(4.0 - k * 0.25, 3), "voiced_ms": 200 - k * 10}


# ---------------------------------------------------------------------------
# PCM helpers (pure Python; no numpy needed for the fallback)
# ---------------------------------------------------------------------------
def read_wav(data: bytes) -> array.array:
    try:
        with wave.open(io.BytesIO(data)) as w:
            if w.getnchannels() != 1 or w.getsampwidth() != 2 or w.getframerate() != SR:
                raise ValueError("Wake audio must be 16 kHz mono 16-bit WAV.")
            n = w.getnframes()
            if n > MAX_CLIP_S * SR:
                raise ValueError("Wake clip is too long.")
            pcm = array.array("h")
            pcm.frombytes(w.readframes(n))
    except (wave.Error, EOFError) as e:
        raise ValueError(f"Not a WAV clip ({e}).") from e
    if sys.byteorder == "big":
        pcm.byteswap()
    return pcm


def to_wav(pcm: array.array) -> bytes:
    out = array.array("h", pcm)
    if sys.byteorder == "big":
        out.byteswap()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(out.tobytes())
    return buf.getvalue()


def frame_rms(pcm: array.array) -> list[float]:
    out = []
    for i in range(0, len(pcm) - FRAME + 1, FRAME):
        s = 0
        for x in pcm[i:i + FRAME]:
            s += x * x
        out.append(math.sqrt(s / FRAME) / 32768.0)
    return out


def voiced_span(pcm: array.array, mult: float = 3.0, min_rms: float = 0.008, max_thr: float = 0.04) -> tuple[int, int, int] | None:
    """(first_frame, last_frame, voiced_ms) of frames above an adaptive energy threshold, or None.
    The noise floor is the 10th-percentile frame; the threshold is capped so a loud room can't mute speech."""
    r = frame_rms(pcm)
    if not r:
        return None
    floor = sorted(r)[len(r) // 10]
    thr = max(min_rms, min(floor * mult, max_thr))
    v = [i for i, x in enumerate(r) if x > thr]
    if not v:
        return None
    return v[0], v[-1], len(v) * FRAME * 1000 // SR


# ---------------------------------------------------------------------------
# Phonetic match (#45): "a tell ya", "Atalia", "at Elie" -> atelier
# ---------------------------------------------------------------------------
_LEADS = ("okay", "hey", "ok", "hi", "yo", "oh")
_CLS = {**{c: "t" for c in "t"}, "d": "d", **{c: "k" for c in "kgcq"}, **{c: "p" for c in "pb"}, **{c: "f" for c in "fv"},
        **{c: "s" for c in "sz"}, **{c: "n" for c in "mn"}}


def sound(text: str) -> str:
    """A coarse sound skeleton: vowel runs -> V, h dropped, look-alike consonants merged, doubles collapsed."""
    t = re.sub(r"[^a-z]", "", (text or "").lower())
    t = t.replace("ph", "f").replace("ck", "k").replace("sh", "j").replace("ch", "j").replace("th", "T").replace("qu", "kw")
    out: list[str] = []
    for i, ch in enumerate(t):
        if ch == "h":
            continue
        c = "V" if ch in "aeiou" or (ch == "y" and i > 0) else _CLS.get(ch, ch)
        if out and out[-1] == c:
            continue
        out.append(c)
    return "".join(out)


def _first_vowel(text: str) -> str:
    m = re.search(r"[aeiou]", text)
    return {"a": "ae", "e": "ae", "i": "i", "o": "ou", "u": "ou"}.get(m.group(0) if m else "", "")


def sounds_like(cand: str, word: str = "atelier") -> bool:
    cand = re.sub(r"[^a-z]", "", (cand or "").lower())
    word = re.sub(r"[^a-z]", "", (word or "").lower())
    for lead in _LEADS:
        if cand.startswith(lead) and len(cand) - len(lead) >= 4 and not word.startswith(lead):
            cand = cand[len(lead):]
            break
    if len(cand) < 4 or len(word) < 3:
        return False
    a, w = sound(cand), sound(word)
    ok = a == w or (w.endswith("Vr") and a == w[:-1]) or a == w + "s"
    if not ok:
        return False
    if word[0] in "aeiou":  # a leading vowel must be the same kind ("Italy" is not "Atelier")
        return _first_vowel(cand) == _first_vowel(word)
    return True


# ---------------------------------------------------------------------------
# Fuzzy text match
# ---------------------------------------------------------------------------
def match_text(text: str, word: str = "atelier", ratio: float = 0.78) -> dict[str, Any]:
    word = re.sub(r"[^a-z]", "", (word or "atelier").lower()) or "atelier"
    toks = re.findall(r"[a-z']+", (text or "").lower())
    alts = [re.compile(p + r"\Z") for p in _ALTS.get(word, [])]
    best = (0.0, -1, -1)
    for i in range(len(toks)):
        for j in range(i + 1, min(len(toks), i + 3) + 1):
            cand = "".join(toks[i:j]).replace("'", "")
            spaced = " ".join(toks[i:j])
            if not (0.6 * len(word) <= len(cand) <= 1.6 * len(word)):
                if not any(a.match(spaced) for a in alts):
                    continue
            sc = 1.0 if cand == word or any(a.match(spaced) or a.match(cand) for a in alts) else \
                difflib.SequenceMatcher(None, cand, word).ratio()
            if sc < 0.9 and sounds_like(cand, word):
                sc = 0.9
            if sc > best[0] + 1e-9:
                best = (sc, i, j)
    sc, i, j = best
    if i < 0 or sc < ratio:
        return {"hit": False, "score": round(sc, 3), "rest": " ".join(toks)}
    head = toks[:i]
    while head and head[-1] in _FILLER:
        head.pop()
    return {"hit": True, "score": round(sc, 3), "rest": " ".join(head + toks[j:]).strip()}


# ---------------------------------------------------------------------------
# Detector
# ---------------------------------------------------------------------------
def _settings() -> dict[str, Any]:
    import atelier_brain
    return atelier_brain.load_settings()


def _transcribe(audio: bytes) -> dict[str, Any]:
    import atelier_voice
    return atelier_voice.transcribe(audio, suffix=".wav", mime="audio/wav", purpose="wake")


class WakeDetector:
    def __init__(self, transcribe: Callable[[bytes], dict[str, Any]] | None = None,
                 settings: Callable[[], dict[str, Any]] | None = None) -> None:
        self._transcribe = transcribe or _transcribe
        self._settings = settings or _settings
        self._lock = threading.Lock()
        self._models: dict[str, Any] = {}
        self.model_errors: dict[str, str] = {}

    # --- engine choice -----------------------------------------------------
    def _model_ready(self, s: dict[str, Any]) -> tuple[bool, str]:
        if importlib.util.find_spec("openwakeword") is None:
            return False, "openWakeWord isn't installed"
        p = (s.get("wake_model_path") or "").strip()
        if not p:
            return False, "no custom \"atelier\" model file is set (openWakeWord has no built-in Atelier model)"
        if not Path(p).expanduser().is_file():
            return False, "the wake model file wasn't found"
        err = self.model_errors.get(str(Path(p).expanduser()))
        if err:
            return False, err
        return True, ""

    def resolve(self, s: dict[str, Any] | None = None) -> dict[str, Any]:
        s = s or self._settings()
        if not s.get("wake_word_enabled", True):
            return {"engine": "off", "ready": False, "detail": "Local wake word is off; hands-free transcribes each phrase."}
        want = s.get("wake_engine") or "auto"
        note = ""
        if want in ("auto", "model"):
            ok, why = self._model_ready(s)
            if ok:
                return {"engine": "model", "ready": True, "detail": f"openWakeWord · {Path(s['wake_model_path']).name}"}
            if want == "model":
                note = f"Local model unavailable ({why}); using the fallback. "
        if s.get("ears_provider") in ("browser", "off"):
            return {"engine": "fallback", "ready": False,
                    "detail": note + "The fallback needs a server-side Ears option (not Browser speech or Off)."}
        return {"engine": "fallback", "ready": True,
                "detail": note + f"Energy gate + {WINDOW_S:g} s transcription window (install openWakeWord and a model to stay fully local)."}

    def status(self) -> dict[str, Any]:
        s = self._settings()
        r = self.resolve(s)
        return {**r, "enabled": bool(s.get("wake_word_enabled", True)), "requested": s.get("wake_engine") or "auto",
                "wake_word": s.get("wake_word") or "atelier", "sensitivity": s.get("wake_sensitivity", 5),
                "window_s": WINDOW_S, "openwakeword_installed": importlib.util.find_spec("openwakeword") is not None}

    # --- openWakeWord ------------------------------------------------------
    def _model(self, path: str):
        with self._lock:
            m = self._models.get(path)
            if m is None:
                from openwakeword.model import Model  # optional dependency, imported lazily
                fw = "tflite" if path.lower().endswith(".tflite") else "onnx"
                try:
                    m = Model(wakeword_models=[path], inference_framework=fw)
                except TypeError:
                    m = Model(wakeword_models=[path])
                self._models = {path: m}
            return m

    def _model_score(self, pcm: array.array, path: str) -> float:
        import numpy as np

        m = self._model(path)
        x = np.frombuffer(pcm.tobytes(), dtype=np.int16)
        best = 0.0
        with self._lock:
            if hasattr(m, "reset"):
                m.reset()
            for i in range(0, len(x) - OWW_CHUNK + 1, OWW_CHUNK):
                scores = m.predict(x[i:i + OWW_CHUNK]) or {}
                if scores:
                    best = max(best, max(float(v) for v in scores.values()))
        return best

    # --- detect ------------------------------------------------------------
    def detect(self, audio: bytes, s: dict[str, Any] | None = None) -> dict[str, Any]:
        s = s or self._settings()
        r = self.resolve(s)
        eng = r["engine"]
        if not r["ready"]:
            return {"hit": None, "engine": eng, "error": r["detail"]}
        try:
            pcm = read_wav(audio)
        except ValueError as e:
            return {"hit": None, "engine": eng, "error": str(e)}
        th = thresholds(s.get("wake_sensitivity", 5))
        span = voiced_span(pcm, th["energy"])
        if not span or span[2] < th["voiced_ms"]:
            return {"hit": False, "engine": eng, "gated": True, "score": 0.0}
        if eng == "model":
            path = str(Path(s["wake_model_path"]).expanduser())
            try:
                sc = self._model_score(pcm, path)
                return {"hit": sc >= th["model"], "engine": "model", "score": round(sc, 3)}
            except Exception as e:  # bad model, missing feature models, numpy/onnx trouble
                err = self.model_errors[path] = f"openWakeWord failed: {str(e)[:120]}"
                eng = "fallback"
                if s.get("ears_provider") in ("browser", "off"):
                    return {"hit": None, "engine": eng, "error": err}
        a = max(0, span[0] * FRAME - SR // 5)
        clip = pcm[a:a + int(WINDOW_S * SR)]
        t = self._transcribe(to_wav(clip)) or {}
        if t.get("error") or not isinstance(t.get("text"), str):
            return {"hit": None, "engine": eng, "error": t.get("error") or "No transcript."}
        m = match_text(t["text"], s.get("wake_word") or "atelier", th["fuzzy"])
        return {"hit": m["hit"], "engine": eng, "score": m["score"], "text": t["text"][:200],
                "rest": m["rest"] if m["hit"] else "", "transcribed_s": round(len(clip) / SR, 2)}


_DETECTOR: WakeDetector | None = None


def detector() -> WakeDetector:
    global _DETECTOR
    if _DETECTOR is None:
        _DETECTOR = WakeDetector()
    return _DETECTOR


def reset() -> None:
    """Forget cached models and load errors (after the model file changes)."""
    if _DETECTOR is not None:
        _DETECTOR.model_errors.clear()
        _DETECTOR._models = {}
