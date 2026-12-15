"""What Atelier heard and where audio went.

- Hearing log: the last 20 things the ears transcribed (deletable, kept on this PC only).
- Trust light: a record of every time audio left this PC (Fish Audio voice, cloud transcription),
  so the companion can light a small indicator while it happens.
- Wake samples: ~20 recordings of the user saying the wake word, for scripts/train_wake_word.py.
- api(): the /api/voice/* routes server.py hands over.
"""

from __future__ import annotations

import base64
import json
import re
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any

import db

ROOT: Path = db.ROOT_DIR
LOG_MAX = 20
EGRESS_MAX = 40
ACTIVE_S = 2.5
SAMPLE_MAX = 40
SAMPLE_KINDS = ("pos", "neg")

_LOCK = threading.Lock()
_HEARD: deque[dict[str, Any]] = deque(maxlen=LOG_MAX)
_LOADED = {"done": False}
_EGRESS: deque[dict[str, Any]] = deque(maxlen=EGRESS_MAX)
_INFLIGHT: dict[str, dict[str, Any]] = {}


def _settings() -> dict[str, Any]:
    import atelier_brain
    return atelier_brain.load_settings()


def _log_path() -> Path:
    return ROOT / "hearing_log.json"


# ---------------------------------------------------------------------------
# Hearing log
# ---------------------------------------------------------------------------
def _load() -> None:
    if _LOADED["done"]:
        return
    _LOADED["done"] = True
    try:
        rows = json.loads(_log_path().read_text(encoding="utf-8"))
        for r in rows[-LOG_MAX:] if isinstance(rows, list) else []:
            if isinstance(r, dict) and isinstance(r.get("text"), str) and r.get("id"):
                _HEARD.append(r)
    except (OSError, ValueError):
        pass


def _save() -> None:
    try:
        ROOT.mkdir(parents=True, exist_ok=True)
        tmp = _log_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(list(_HEARD), ensure_ascii=False), encoding="utf-8")
        tmp.replace(_log_path())
    except OSError:
        pass


def heard(text: str, *, provider: str = "", cloud: bool = False, purpose: str = "speech", s: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Record one transcript. Returns the entry, or None when the log is off or the text is empty."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        s = s if s is not None else _settings()
    except Exception:
        s = {}
    if not s.get("hearing_log", True):
        return None
    e = {"id": uuid.uuid4().hex[:12], "ts": round(time.time(), 2), "text": text[:400], "provider": provider[:40],
         "cloud": bool(cloud), "purpose": purpose if purpose in ("speech", "wake", "barge") else "speech"}
    with _LOCK:
        _load()
        _HEARD.append(e)
        _save()
    return e


def log() -> list[dict[str, Any]]:
    with _LOCK:
        _load()
        return list(reversed(_HEARD))


def forget(entry_id: str | None = None) -> int:
    """Delete one entry (by id) or all of them; returns how many were removed."""
    with _LOCK:
        _load()
        before = len(_HEARD)
        if entry_id is None:
            _HEARD.clear()
        else:
            keep = [e for e in _HEARD if e.get("id") != entry_id]
            _HEARD.clear()
            _HEARD.extend(keep)
        n = before - len(_HEARD)
        _save()
    return n


# ---------------------------------------------------------------------------
# Trust light: audio leaving this PC
# ---------------------------------------------------------------------------
def egress_begin(dest: str, what: str = "audio") -> str:
    tok = uuid.uuid4().hex[:10]
    with _LOCK:
        _INFLIGHT[tok] = {"dest": dest, "what": what, "ts": time.time()}
        _EGRESS.append({"dest": dest, "what": what, "ts": round(time.time(), 2)})
    return tok


def egress_end(tok: str) -> None:
    with _LOCK:
        _INFLIGHT.pop(tok, None)


def cloud_paths(s: dict[str, Any]) -> dict[str, str]:
    """Which parts of the voice pipeline send data off this PC with the current settings ('' = stays local)."""
    ears = {"groq": "Groq", "openai": "OpenAI", "openrouter": "OpenRouter"}.get(s.get("ears_provider") or "", "")
    voice = "Fish Audio" if s.get("voice_provider") == "fish" else ""
    brain = {"openrouter": "OpenRouter", "cloud": "a cloud model"}.get(s.get("brain_provider") or "", "")
    return {"ears": ears, "voice": voice, "brain": brain}


def trust(now: float | None = None, s: dict[str, Any] | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    try:
        s = s if s is not None else _settings()
    except Exception:
        s = {}
    with _LOCK:
        live = [dict(v) for v in _INFLIGHT.values() if now - v["ts"] < 120]
        recent = [dict(e) for e in _EGRESS if now - e["ts"] < ACTIVE_S]
        last = dict(_EGRESS[-1]) if _EGRESS else None
        hist = [dict(e) for e in list(_EGRESS)[-10:]][::-1]
    act = live or recent
    return {"enabled": bool(s.get("trust_light", True)), "active": bool(act), "dest": act[-1]["dest"] if act else "",
            "last": last, "recent": hist, "cloud": cloud_paths(s)}


# ---------------------------------------------------------------------------
# Wake word samples (#14)
# ---------------------------------------------------------------------------
def _word(s: dict[str, Any] | None = None) -> str:
    try:
        s = s if s is not None else _settings()
    except Exception:
        s = {}
    return re.sub(r"[^a-z]", "", (s.get("wake_word") or "atelier").lower()) or "atelier"


def samples_dir(word: str | None = None) -> Path:
    return ROOT / "wake_samples" / (word or _word())


def samples_status(word: str | None = None) -> dict[str, Any]:
    d = samples_dir(word)
    counts = {k: len(list((d / k).glob("*.wav"))) if (d / k).is_dir() else 0 for k in SAMPLE_KINDS}
    return {"word": word or _word(), "dir": str(d), "counts": counts, "target": 20, "max": SAMPLE_MAX,
            "ready": counts["pos"] >= 20}


def save_sample(audio: bytes, kind: str = "pos", word: str | None = None) -> dict[str, Any]:
    import atelier_wake

    if kind not in SAMPLE_KINDS:
        raise ValueError("kind must be pos or neg.")
    pcm = atelier_wake.read_wav(audio)  # 16 kHz mono 16-bit, <= 4 s; raises ValueError otherwise
    if len(pcm) < atelier_wake.SR * 0.4:
        raise ValueError("That clip is too short. Say the word once, clearly.")
    span = atelier_wake.voiced_span(pcm)
    if not span or span[2] < 150:
        raise ValueError("I didn't hear anything in that clip.")
    d = samples_dir(word) / kind
    d.mkdir(parents=True, exist_ok=True)
    have = sorted(d.glob("*.wav"))
    if len(have) >= SAMPLE_MAX:
        raise ValueError(f"You already have {SAMPLE_MAX} clips. Delete them to start over.")
    n = 1 + max([int(m.group(1)) for p in have if (m := re.fullmatch(r"sample_(\d+)\.wav", p.name))] or [0])
    (d / f"sample_{n:03d}.wav").write_bytes(atelier_wake.to_wav(pcm))
    return samples_status(word)


def clear_samples(kind: str | None = None, word: str | None = None) -> dict[str, Any]:
    d = samples_dir(word)
    for k in SAMPLE_KINDS if kind is None else (kind,):
        if k in SAMPLE_KINDS and (d / k).is_dir():
            for p in (d / k).glob("sample_*.wav"):
                try:
                    p.unlink()
                except OSError:
                    pass
    return samples_status(word)


# ---------------------------------------------------------------------------
# HTTP routes (/api/voice/*)
# ---------------------------------------------------------------------------
def _b64(v: Any) -> bytes:
    v = str(v or "")
    if v.startswith("data:"):
        v = v.partition(",")[2]
    return base64.b64decode(v, validate=False)


def api(method: str, path: str, qs: dict[str, list[str]], body: Any) -> tuple[int, Any] | None:
    if not path.startswith("/api/voice/"):
        return None
    import atelier_voice

    atelier_voice.warm_ears_async()
    body = body if isinstance(body, dict) else {}
    sub = path[len("/api/voice/"):].strip("/")
    try:
        if sub == "trust" and method == "GET":
            return 200, trust()
        if sub == "heard":
            if method == "GET":
                return 200, {"items": log(), "enabled": bool(_settings().get("hearing_log", True))}
            if method == "DELETE":
                return 200, {"deleted": forget(None)}
        m = re.fullmatch(r"heard/([0-9a-f]{6,32})", sub)
        if m and method == "DELETE":
            n = forget(m.group(1))
            return (200 if n else 404), {"deleted": n}
        if sub == "wake-samples":
            if method == "GET":
                return 200, samples_status()
            if method == "POST":
                raw = _b64(body.get("audio_base64"))
                if not raw or len(raw) > 512 * 1024:
                    return 400, {"error": "Send one short WAV clip."}
                return 200, save_sample(raw, str(body.get("kind") or "pos"))
            if method == "DELETE":
                k = (qs.get("kind") or [None])[0]
                return 200, clear_samples(k if k in SAMPLE_KINDS else None)
        if sub == "stock":
            if method == "GET":
                return 200, atelier_voice.stock_status()
            if method == "POST":
                return 200, atelier_voice.render_stock_async()
        if sub == "ears" and method == "GET":
            return 200, atelier_voice.ears_status()
        if sub == "hotwords" and method == "GET":
            return 200, {"terms": atelier_voice.hotword_terms()}
    except ValueError as e:
        return 400, {"error": str(e)}
    return 404, {"error": "Not found"}
