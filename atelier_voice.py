"""A.T.E.L.I.E.R. ears and voice: Seneca-style transcription presets and text-to-speech (system / Fish Audio)."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave
from collections import OrderedDict
from pathlib import Path
from typing import Any

import atelier_brain as brain

GROQ_URL = "https://api.groq.com/openai/v1"
OPENAI_URL = "https://api.openai.com/v1"
FISH_ENDPOINT = "https://api.fish.audio/v1/tts"
FISH_MODELS = ("s2.1-pro-free", "s3-pro-free", "s2.1-pro", "s2-pro", "s3-pro")
FISH_FREE = ("s2.1-pro-free", "s3-pro-free")
FISH_FALLBACK = "s3-pro-free"  # Fish's documented free model for accounts with no API credit
FISH_LAST_ERROR = {"text": "", "status": 0}
FISH_SELF = "https://api.fish.audio/apikey/self"


def _ua() -> str:
    try:
        from version import __version__ as v
    except Exception:
        v = "dev"
    return f"ATELIER/{v} (+desktop)"
_FISH_TOLD = {"done": False}
MAX_AUDIO_IN = 25 * 1024 * 1024
MAX_AUDIO_OUT = 20 * 1024 * 1024
MAX_TRANSCRIPT = 8000
OLLAMA_STT_TIMEOUT = 120
_LOG = logging.getLogger("atelier.voice")
_THINK_RE = re.compile(r"<(think|thinking|reasoning)>.*?(?:</\1>|$)", re.S | re.I)

_WHISPER: dict[str, Any] = {}
_WLOCK = threading.Lock()
_CACHE: OrderedDict[str, tuple[bytes, str]] = OrderedDict()
_VOICES: list[str] | None = None
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ---------------------------------------------------------------------------
# Ears
# ---------------------------------------------------------------------------
def _ears_config(s: dict[str, Any]) -> dict[str, Any]:
    p = s["ears_provider"]
    if p == "local":
        return {"base": s["ears_local_url"], "model": s["ears_local_model"], "key": "", "local": True, "label": "LOCAL WHISPER"}
    if p == "ollama":
        return {"base": brain._root(s["local_base_url"]) + "/v1", "model": s["ollama_stt_model"] or "gemma4:e2b", "key": "", "local": True, "label": "OLLAMA"}
    if p == "groq":
        return {"base": GROQ_URL, "model": s["groq_model"], "key": brain.get_secret("groq_api_key"), "local": False, "label": "GROQ"}
    if p == "openai":
        return {"base": OPENAI_URL, "model": s["openai_stt_model"], "key": brain.get_secret("openai_api_key"), "local": False, "label": "OPENAI"}
    if p == "openrouter":
        return {"base": brain.OPENROUTER_URL, "model": s["openrouter_stt_model"], "key": brain.get_secret("openrouter_api_key"), "local": False, "label": "OPENROUTER"}
    return {}


def _multipart(fields: list[tuple[str, bytes, str | None, str | None]]) -> tuple[bytes, str]:
    b = "----atelier" + uuid.uuid4().hex
    out = bytearray()
    for name, data, filename, ctype in fields:
        out += f"--{b}\r\n".encode()
        disp = f'Content-Disposition: form-data; name="{name}"' + (f'; filename="{filename}"' if filename else "")
        out += (disp + "\r\n").encode()
        if ctype:
            out += f"Content-Type: {ctype}\r\n".encode()
        out += b"\r\n" + data + b"\r\n"
    out += f"--{b}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={b}"


# --- r2-voice: GPU ears (#4) + Whisper hotwords (#63) ---
_GPU = {"checked": False, "ok": False, "failed": ""}
_WARM = {"started": False}


def _cuda_ok() -> bool:
    if not _GPU["checked"]:
        _GPU["checked"] = True
        try:
            import ctranslate2  # ships with faster-whisper

            _GPU["ok"] = int(ctranslate2.get_cuda_device_count()) > 0
        except Exception:
            _GPU["ok"] = False
    return _GPU["ok"]


def ears_plan(s: dict[str, Any], model_name: str | None = None) -> dict[str, Any]:
    """Where built-in Whisper runs: CUDA float16 with the larger GPU model when a GPU works, else CPU int8."""
    base = model_name or s.get("builtin_whisper_model") or "base.en"
    want = s.get("whisper_device") or "auto"
    if want != "cpu" and not _GPU["failed"] and _cuda_ok():
        return {"device": "cuda", "compute": "float16", "model": (s.get("whisper_gpu_model") or base) if not model_name else base}
    note = ""
    if want == "cuda":
        note = _GPU["failed"] or "no CUDA GPU was found"
    return {"device": "cpu", "compute": "int8", "model": base, "note": note}


def _whisper(plan: dict[str, Any]):
    from faster_whisper import WhisperModel

    key = f"{plan['model']}|{plan['device']}|{plan['compute']}"
    with _WLOCK:
        m = _WHISPER.get(key)
        if m is None:
            _WHISPER.clear()
            try:
                m = WhisperModel(plan["model"], device=plan["device"], compute_type=plan["compute"])
            except Exception as e:
                if plan["device"] != "cuda":
                    raise
                _GPU["failed"] = f"the GPU couldn't load Whisper ({str(e)[:120]})"
                _LOG.warning("Whisper on CUDA failed (%s); using the CPU.", e)
                plan.update(device="cpu", compute="int8")
                key = f"{plan['model']}|cpu|int8"
                m = WhisperModel(plan["model"], device="cpu", compute_type="int8")
            _WHISPER[key] = m
        return m


def warm_ears(s: dict[str, Any] | None = None) -> bool:
    """Load built-in Whisper ahead of the first phrase (when it is the chosen ears and is set to stay loaded)."""
    try:
        s = s or brain.load_settings()
        if s.get("ears_provider") != "builtin" or not s.get("whisper_keep_loaded", True):
            return False
        if importlib.util.find_spec("faster_whisper") is None:
            return False
        _whisper(ears_plan(s))
        return True
    except Exception as e:
        _LOG.warning("Couldn't preload Whisper: %s", e)
        return False


def warm_ears_async() -> None:
    if _WARM["started"]:
        return
    _WARM["started"] = True
    threading.Thread(target=warm_ears, daemon=True, name="atelier-ears-warm").start()


def ears_status() -> dict[str, Any]:
    s = brain.load_settings()
    plan = ears_plan(s)
    loaded = [k for k in _WHISPER]
    return {"provider": s.get("ears_provider"), "device": plan["device"], "compute": plan["compute"], "model": plan["model"],
            "note": plan.get("note") or _GPU["failed"], "cuda": _cuda_ok(), "loaded": bool(loaded),
            "installed": importlib.util.find_spec("faster_whisper") is not None}


COMMAND_TERMS = ("Atelier", "timer", "reminder", "flashcards", "quiz", "morning brief", "wrap-up", "vault", "daily note",
                 "library", "concept map", "Spotify", "Discord", "Overwatch", "Valorant", "Marvel Rivals", "volume", "mute")
COURSE_TERMS = ("Calculus III", "ODE", "differential equations", "linear algebra", "eigenvalue", "eigenvector", "Wronskian",
                "Laplace transform", "Jacobian", "divergence", "curl", "Physics II", "Maxwell", "Faraday", "Gauss",
                "organic chemistry", "orgo", "SN2", "enantiomer", "tokamak", "stellarator", "plasma", "Grad-Shafranov")
_HOT = {"at": 0.0, "terms": []}


def build_hotwords(groups: list[list[str]], limit_chars: int = 480) -> list[str]:
    """Merge term groups (highest priority first), dropping duplicates and anything too long, within a size cap."""
    seen: set[str] = set()
    out: list[str] = []
    used = 0
    for g in groups:
        for t in g:
            t = re.sub(r"\s+", " ", str(t or "")).strip(" .,;:")
            k = t.lower()
            if not t or len(t) > 40 or k in seen or not re.search(r"[A-Za-z]", t):
                continue
            if used + len(t) + 2 > limit_chars:
                return out
            seen.add(k)
            out.append(t)
            used += len(t) + 2
    return out


def _db_terms() -> tuple[list[str], list[str]]:
    lib: list[str] = []
    notes: list[str] = []
    try:
        import db

        with db.get_connection() as conn:
            try:
                lib += [r[0] for r in conn.execute("SELECT name FROM concepts ORDER BY df DESC LIMIT 40")]
            except Exception:
                pass
            try:
                lib += [r[0] for r in conn.execute("SELECT name FROM tags ORDER BY id LIMIT 30")]
            except Exception:
                pass
            try:
                notes += [r[0] for r in conn.execute("SELECT title FROM vault_docs ORDER BY updated_at DESC LIMIT 25")]
            except Exception:
                pass
    except Exception:
        pass
    return lib, notes


def hotword_terms(s: dict[str, Any] | None = None, ttl: float = 600.0) -> list[str]:
    now = time.time()
    if _HOT["terms"] and now - _HOT["at"] < ttl:
        return list(_HOT["terms"])
    try:
        s = s or brain.load_settings()
    except Exception:
        s = {}
    apps = [str(e.get("name") or "") for e in (s.get("pc_apps") or []) if isinstance(e, dict)]
    lib, notes = _db_terms()
    terms = build_hotwords([list(COMMAND_TERMS[:1]), apps, list(COURSE_TERMS), lib, notes, list(COMMAND_TERMS[1:])])
    _HOT.update(at=now, terms=terms)
    return list(terms)


def _whisper_kwargs(m: Any, s: dict[str, Any]) -> dict[str, Any]:
    kw: dict[str, Any] = {"beam_size": 1, "vad_filter": True, "initial_prompt": "Atelier"}
    if not s.get("whisper_hotwords", True):
        return kw
    terms = hotword_terms(s)
    if not terms:
        return kw
    try:
        import inspect

        has_hot = "hotwords" in inspect.signature(m.transcribe).parameters
    except (TypeError, ValueError):
        has_hot = False
    if has_hot:
        kw["hotwords"] = " ".join(terms)
    else:
        kw["initial_prompt"] = "Atelier. " + ", ".join(terms[:30]) + "."
    return kw


def _builtin(audio: bytes, suffix: str, model_name: str | None, s: dict[str, Any] | None = None) -> dict[str, Any]:
    if importlib.util.find_spec("faster_whisper") is None:
        return {"error": "Built-in Whisper isn't installed (pip install faster-whisper), or choose Groq / a local server in settings.", "provider": "builtin"}
    s = s or brain.load_settings()
    plan = ears_plan(s, model_name)
    m = _whisper(plan)
    fd, tmp = tempfile.mkstemp(suffix=suffix if re.fullmatch(r"\.[a-z0-9]{2,5}", suffix or "") else ".webm")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(audio)
        segs, info = m.transcribe(tmp, **_whisper_kwargs(m, s))
        text = " ".join(sg.text.strip() for sg in segs).strip()
        return {"text": text[:MAX_TRANSCRIPT], "provider": "builtin", "language": getattr(info, "language", "en"), "device": plan["device"]}
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
# --- end r2-voice ---


def _post_stt(c: dict[str, Any], audio: bytes, ext: str, mime: str, timeout: float = 90) -> str:
    """POST to an OpenAI-compatible {base}/audio/transcriptions route and return the text."""
    body, ctype = _multipart([
        ("model", c["model"].encode(), None, None),
        ("response_format", b"json", None, None),
        ("file", audio, "speech" + ext, mime.split(";")[0]),
    ])
    headers = {"Content-Type": ctype, "Accept": "application/json"}
    if c["key"]:
        headers["Authorization"] = f"Bearer {c['key']}"
    req = urllib.request.Request(c["base"].rstrip("/") + "/audio/transcriptions", data=body, headers=headers, method="POST")
    tok = _egress(c.get("label", "cloud").title(), "audio") if not c["local"] else ""
    try:
        with brain.opener(c["local"]).open(req, timeout=timeout) as r:
            raw = r.read(256 * 1024 + 1)
    finally:
        _egress_end(tok)
    if len(raw) > 256 * 1024:
        raise ValueError("Transcription response exceeded the size limit.")
    data = json.loads(raw.decode("utf-8"))
    return str(data.get("text") or "").strip() if isinstance(data, dict) else ""


def _strip_thinking(text: str) -> str:
    text = _THINK_RE.sub("", text)
    for tag in ("</think>", "</thinking>", "</reasoning>"):
        if tag in text:
            text = text.rsplit(tag, 1)[1]
    return text.strip()


def _to_wav(audio: bytes, ext: str, mime: str) -> tuple[bytes, str, str]:
    """Ollama's documented input is WAV. The app's recorders already send WAV; anything else is decoded with
    faster-whisper's bundled PyAV when installed, otherwise sent as-is."""
    if audio[:4] == b"RIFF" and audio[8:12] == b"WAVE":
        return audio, ".wav", "audio/wav"
    if importlib.util.find_spec("faster_whisper") is not None:
        try:
            import numpy as np
            from faster_whisper import decode_audio

            pcm = decode_audio(io.BytesIO(audio), sampling_rate=16000)
            buf = io.BytesIO()
            with wave.open(buf, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes((np.clip(pcm, -1.0, 1.0) * 32767).astype("<i2").tobytes())
            return buf.getvalue(), ".wav", "audio/wav"
        except Exception as e:
            _LOG.warning("Couldn't convert %s audio to WAV for Ollama (%s); sending it as-is.", mime, e)
    else:
        _LOG.info("Sending %s audio to Ollama unconverted (no decoder installed).", mime)
    return audio, ext, mime


def _ollama_has(models: list[str], model: str) -> bool:
    return model in models or (":" not in model and f"{model}:latest" in models)


def _ollama(audio: bytes, ext: str, mime: str, c: dict[str, Any]) -> dict[str, Any]:
    root, model = c["base"][: -len("/v1")], c["model"]
    pull = f"Run: ollama pull {model}"
    try:
        wav, ext, mime = _to_wav(audio, ext, mime)
        text = _strip_thinking(_post_stt(c, wav, ext, mime, timeout=OLLAMA_STT_TIMEOUT))
        return {"text": text[:MAX_TRANSCRIPT], "provider": "ollama", "model": model}
    except urllib.error.HTTPError as e:
        try:
            detail = str(json.loads(e.read(4096).decode("utf-8", "replace")).get("error") or "")
        except Exception:
            detail = ""
        models = brain._ollama_models(root)
        low = detail.lower()
        if (models is not None and not _ollama_has(models, model)) or ("not found" in low and "model" in low):
            msg = f"Ollama doesn't have {model} yet. {pull}"
        elif e.code == 404:
            msg = f"Ollama at {root} has no /v1/audio/transcriptions route. Update Ollama to a version with audio support."
        elif "audio" in low or "support" in low:
            msg = f"{model} can't transcribe audio in Ollama ({detail[:120]}). Run: ollama pull gemma4:e2b and use that model."
        else:
            msg = f"Ollama transcription failed ({e.code}{': ' + detail[:120] if detail else ''})."
        return {"error": msg, "provider": "ollama"}
    except (TimeoutError, urllib.error.URLError, OSError) as e:
        if isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError):
            return {"error": f"Ollama took over {OLLAMA_STT_TIMEOUT}s to transcribe. The first clip loads {model} into memory; try again.", "provider": "ollama"}
        return {"error": f"Ollama isn't running at {root}. Start Ollama and try again (first time? {pull}).", "provider": "ollama"}
    except Exception as e:
        return {"error": f"Ollama transcription failed: {str(e)[:160]}", "provider": "ollama"}


def _ollama_with_fallback(audio: bytes, ext: str, mime: str, c: dict[str, Any], s: dict[str, Any]) -> dict[str, Any]:
    r = _ollama(audio, ext, mime, c)
    if "error" not in r:
        return r
    if importlib.util.find_spec("faster_whisper") is None:
        _LOG.warning("Ollama transcription failed: %s No fallback: built-in Whisper isn't installed.", r["error"])
        return r
    _LOG.warning("Ollama transcription failed: %s Falling back to built-in Whisper.", r["error"])
    try:
        fb = _builtin(audio, ext, None, s)
    except Exception as e:
        fb = {"error": str(e)[:160]}
    if "error" in fb:
        _LOG.warning("Built-in Whisper fallback failed too: %s", fb["error"])
        return r
    fb["fallback_from"] = "ollama"
    fb["fallback_reason"] = r["error"]
    return fb


def transcribe(audio: bytes, suffix: str = ".webm", mime: str = "audio/webm", purpose: str = "speech") -> dict[str, Any]:
    r = _transcribe(audio, suffix, mime)
    if r.get("text"):
        try:
            import atelier_hearing

            s = brain.load_settings()
            atelier_hearing.heard(r["text"], provider=str(r.get("provider") or ""), purpose=purpose, s=s,
                                  cloud=bool(atelier_hearing.cloud_paths(s)["ears"]) and r.get("provider") not in ("builtin", "ollama"))
        except Exception:
            _LOG.debug("hearing log failed", exc_info=True)
    return r


def _transcribe(audio: bytes, suffix: str, mime: str) -> dict[str, Any]:
    s = brain.load_settings()
    p = s["ears_provider"]
    try:
        if not audio or len(audio) < 200:
            return {"error": "No audio was captured.", "provider": p}
        if len(audio) > MAX_AUDIO_IN:
            return {"error": "The recording is too long.", "provider": p}
        if p == "builtin":
            return _builtin(audio, suffix, None, s)
        if p in ("browser", "off"):
            return {"error": "Server transcription is off; the browser handles speech in this mode." if p == "browser" else "Transcription is turned off.", "provider": p}
        c = _ears_config(s)
        if not c["model"]:
            return {"error": "Enter the transcription model name.", "provider": p}
        if not c["local"] and not c["key"]:
            return {"error": f"Add your {c['label'].title()} API key for transcription.", "provider": p}
        mime = mime if re.fullmatch(r"audio/[a-z0-9.+-]+(;\s*codecs=[a-z0-9.,-]+)?", mime or "") else "audio/webm"
        ext = suffix if re.fullmatch(r"\.[a-z0-9]{2,5}", suffix or "") else ".webm"
        if p == "ollama":
            return _ollama_with_fallback(audio, ext, mime, c, s)
        text = _post_stt(c, audio, ext, mime)
        return {"text": text[:MAX_TRANSCRIPT], "provider": p}
    except urllib.error.HTTPError as e:
        hint = {401: "the key was rejected", 403: "access was refused", 404: "the model or route wasn't found", 413: "the clip is too large", 429: "the rate limit was reached"}.get(e.code, "")
        return {"error": f"Transcription failed ({e.code}{': ' + hint if hint else ''}).", "provider": p}
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return {"error": f"Couldn't reach the transcription service ({e}).", "provider": p}
    except Exception as e:
        return {"error": f"Transcription failed: {str(e)[:160]}", "provider": p}


# ---------------------------------------------------------------------------
# Voice
# ---------------------------------------------------------------------------
_MD_RE = [
    (re.compile(r"```.*?```", re.S), " "),
    (re.compile(r"`([^`]*)`"), r"\1"),
    (re.compile(r"!\[[^\]]*\]\([^)]*\)"), " "),
    (re.compile(r"\[([^\]]+)\]\((?:https?://|/)[^)]*\)"), r"\1"),
    (re.compile(r"\[(?:Paper|Vault|Source|Note)[^\]]*\]", re.I), ""),
    (re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]"), lambda m: m.group(2) or m.group(1)),
    (re.compile(r"(?:https?://|www\.)[^\s)\]]*[^\s.,;:!?)\]]"), ""),
    (re.compile(r"^\s{0,3}#{1,6}\s*", re.M), ""),
    (re.compile(r"^\s*>\s?", re.M), ""),
    (re.compile(r"^\s*[-*+]\s+\[[ xX]\]\s*", re.M), ""),
    (re.compile(r"^\s*[-*+]\s+", re.M), ""),
    (re.compile(r"^\s*-{3,}\s*$", re.M), " "),
    (re.compile(r"(?<!\w)(\*\*|__|\*|_|~~)(\S(?:.*?\S)?)\1(?!\w)"), r"\2"),
    (re.compile(r"\|"), " "),
]


_NAME_RE = r"\bA\s*\.\s*T\s*\.\s*E\s*\.\s*L\s*\.\s*I\s*\.\s*E\s*\.\s*R\b"
_NAME_END = re.compile(_NAME_RE + r"\.(?=\s+[A-Z])")
_NAME_ANY = re.compile(_NAME_RE + r"\.?")


def speak_name(text: str) -> str:
    """Say the stylised A.T.E.L.I.E.R. as the one word "Atelier"."""
    return _NAME_ANY.sub("Atelier", _NAME_END.sub("Atelier.", text or ""))


def clean_for_speech(text: str) -> str:
    t = speak_name((text or "").split("|||", 1)[0])
    for rx, rep in _MD_RE:
        t = rx.sub(rep, t)
    t = re.sub(r"\be\.g\.,?", "for example,", t, flags=re.I)
    t = re.sub(r"\bi\.e\.,?", "that is,", t, flags=re.I)
    t = re.sub(r"\betc\.", "and so on.", t, flags=re.I)
    t = re.sub(r"[*#~`<>]", "", t).replace("_", " ")
    t = re.sub(r"\(\s*[,;]?\s*\)", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"\s+([,.;:!?])", r"\1", t)
    t = re.sub(r",\s*,", ",", t)
    if len(t) > 600:
        cut = t[:600]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        t = cut[: end + 1] if end > 150 else cut.rsplit(" ", 1)[0] + "…"
    return t


def _ps(script: str, env: dict[str, str], timeout: float = 40) -> subprocess.CompletedProcess:
    exe = shutil.which("powershell") or shutil.which("pwsh") or "powershell"
    return subprocess.run(
        [exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True, text=True, timeout=timeout, env={**os.environ, **env}, creationflags=_NO_WINDOW,
    )


_SAPI = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$picked = $false
if ($env:ATELIER_VOICE) { try { $s.SelectVoice($env:ATELIER_VOICE); $picked = $true } catch {} }
if (-not $picked) {
  $v = $s.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -eq 'en-GB' } |
       Sort-Object { if ($_.VoiceInfo.Gender -eq 'Male') { 0 } else { 1 } } | Select-Object -First 1
  if ($v) { $s.SelectVoice($v.VoiceInfo.Name) }
}
$s.Rate = [int]$env:ATELIER_RATE
$s.SetOutputToWaveFile($env:ATELIER_OUT)
$s.Speak([System.IO.File]::ReadAllText($env:ATELIER_TEXT, [System.Text.Encoding]::UTF8))
$s.Dispose()
"""


def _espeak() -> str | None:
    return shutil.which("espeak-ng") or shutil.which("espeak")


def _system_tts(text: str, s: dict[str, Any]) -> tuple[bytes, str] | None:
    fd, out = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        if os.name == "nt":
            fd2, txt = tempfile.mkstemp(suffix=".txt")
            with os.fdopen(fd2, "w", encoding="utf-8") as f:
                f.write(text)
            try:
                r = _ps(_SAPI, {"ATELIER_VOICE": s.get("system_voice") or "", "ATELIER_RATE": str(int(s.get("voice_rate") or 0)),
                                "ATELIER_OUT": out, "ATELIER_TEXT": txt})
            finally:
                try:
                    os.unlink(txt)
                except OSError:
                    pass
            if r.returncode != 0:
                return None
        else:
            exe = _espeak()
            if not exe:
                return None
            rate = 175 + int(s.get("voice_rate") or 0) * 15
            voice = s.get("system_voice") or "en-gb"
            r = subprocess.run([exe, "-v", voice, "-s", str(rate), "-w", out, text], capture_output=True, timeout=40)
            if r.returncode != 0:
                return None
        data = Path(out).read_bytes()
        return (data, "audio/wav") if data[:4] == b"RIFF" and len(data) > 44 else None
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        try:
            os.unlink(out)
        except OSError:
            pass


FISH_AGENT_SESSIONS = "https://api.fish.audio/v1/agent/sessions"


def fish_agent_status() -> dict[str, Any]:
    s = brain.load_settings()
    aid = (s.get("fish_agent_id") or "").strip()
    return {"enabled": bool(aid and s.get("fish_agent_enabled")), "agent_id": aid, "has_key": bool(brain.get_secret("fish_api_key"))}


def fish_agent_session() -> tuple[int, dict[str, Any]]:
    """Create a short-lived Fish Audio agent session; the API key never leaves this machine, the widget gets the token."""
    st = fish_agent_status()
    if not st["agent_id"]:
        return 400, {"error": "Add your Fish Audio agent ID in Settings → Voice."}
    key = brain.get_secret("fish_api_key")
    if not key:
        return 400, {"error": "Add your Fish Audio API key in Settings → Voice (or FISH_API_KEY in .env when running from source)."}
    req = urllib.request.Request(
        FISH_AGENT_SESSIONS, data=json.dumps({"agent_id": st["agent_id"]}).encode(), method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}", "User-Agent": _ua()},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.loads(r.read().decode("utf-8") or "{}")
            return 200, d if isinstance(d, dict) else {"error": "Fish Audio sent an unexpected reply."}
    except urllib.error.HTTPError as e:
        code = (e.headers.get("x-fish-error-code") or "").strip() if e.headers else ""
        try:
            detail = json.loads(e.read().decode("utf-8", "replace") or "{}")
        except Exception:
            detail = {}
        msg = str(detail.get("message") or detail.get("detail") or detail.get("error") or "")[:160] if isinstance(detail, dict) else ""
        hint = {
            400: "Fish Audio rejected the request. Check the agent ID.",
            401: "Fish Audio didn't accept the API key.",
            402: "Your Fish Audio account is out of Agent credit.",
            403: "This API key isn't allowed to start agent sessions." + (f" It needs the {e.headers.get('x-fish-required-scope')} scope." if e.headers and e.headers.get("x-fish-required-scope") else ""),
            404: "Fish Audio couldn't find that agent, or it isn't published.",
            429: "Too many calls at once. Try again in a minute.",
        }.get(e.code, f"Fish Audio returned an error ({e.code}).")
        if code == "insufficient_credit":
            hint = "Your Fish Audio account is out of Agent credit."
        return e.code if 400 <= e.code < 600 else 502, {"error": hint + (f" ({msg})" if msg and msg not in hint else "")}
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return 502, {"error": f"Couldn't reach Fish Audio ({e})."}


def _fish_http_hint(e: urllib.error.HTTPError, model: str, has_voice: bool) -> str:
    h = e.headers or {}
    code = (h.get("x-fish-error-code") or "").strip()
    need = (h.get("x-fish-required-scope") or "").strip()
    server = (h.get("server") or "").lower()
    raw = b""
    try:
        raw = e.read(4000)
    except Exception:
        pass
    msg = ""
    try:
        body = json.loads(raw.decode("utf-8", "replace") or "{}")
        if isinstance(body, dict):
            code = code or str(body.get("code") or "")
            msg = str(body.get("message") or body.get("detail") or body.get("reason") or "")[:160]
    except Exception:
        pass
    st = e.code
    html = raw.lstrip()[:15].lower().startswith((b"<!doctype", b"<html"))
    if st == 403 and ("cloudflare" in server or html) and not code:
        hint = "Fish Audio's firewall blocked the request before it reached your key (not a scope problem); try again, or update Atelier"
    elif st == 403 and code == "insufficient_scope":
        hint = f"this key is missing the {need or 'tts:write'} scope (add it on Fish Audio's API Keys page, or use a Classic key)"
    elif st == 403 and code == "origin_not_allowed":
        hint = "this key is limited to certain websites (allowed origins); remove that limit or make a new key for Atelier"
    elif st == 403 and code == "api_key_scope_forbidden":
        hint = f"this key's scopes don't cover this request{(' (needs ' + need + ')') if need else ''}"
    elif st == 403 and has_voice:
        hint = "Fish Audio refused this voice ID (it may be private to another account or removed); clear the voice ID or pick a public voice"
    elif st == 403:
        hint = f"Fish Audio refused the request ({code or 'no reason given'})"
    else:
        hint = {400: "Fish Audio rejected the request (often a voice ID that doesn't exist)",
                401: "the API key was refused (check it on Fish Audio's API Keys page and in settings)",
                402: ("this API key hit its spending limit (raise it on Fish Audio's API Keys page)"
                      if code == "api_key_spend_limit_exceeded" else
                      f"no API credit for {model} (check the balance on Fish Audio's API Billing page)"),
                429: "too many requests at once to Fish Audio, try again shortly",
                503: "Fish Audio is busy, try again shortly"}.get(st, f"HTTP {st}")
    return hint + (f": {msg}" if msg and msg not in hint else "")


def fish_diagnose() -> str:
    """After a 403: ask Fish what this key is (no scope needed) and whether the voice ID is the cause."""
    key = brain.get_secret("fish_api_key")
    if not key:
        return "no Fish Audio API key saved"
    s = brain.load_settings()
    out: list[str] = []
    req = urllib.request.Request(FISH_SELF, headers={"Authorization": f"Bearer {key}", "User-Agent": _ua(), "Accept": "application/json"})
    try:
        with brain.opener(False).open(req, timeout=20) as r:
            info = json.loads(r.read(20000).decode("utf-8", "replace") or "{}")
        kt = str(info.get("type") or info.get("key_type") or "").strip()
        sc = info.get("effective_scopes") or info.get("scopes") or []
        sc = [str(x) for x in sc] if isinstance(sc, list) else []
        if sc:
            out.append(f"key type {kt or '?'}, tts:write {'present' if 'tts:write' in sc else 'MISSING'}")
        elif kt:
            out.append(f"key type {kt}")
    except urllib.error.HTTPError as e:
        out.append(f"key check: HTTP {e.code}")
    except Exception as e:
        out.append(f"key check failed ({type(e).__name__})")
    if s.get("fish_voice"):
        bare = dict(s, fish_voice="")
        res = _fish_tts("Test.", bare, model=s.get("fish_model"))
        out.append("works without the voice ID, so that voice is the problem" if res else "fails without the voice ID too: " + FISH_LAST_ERROR["text"])
    return "; ".join(out)


def _fish_tts(text: str, s: dict[str, Any], model: str | None = None) -> tuple[bytes, str] | None:
    key = brain.get_secret("fish_api_key")
    model = fish_model(model or s.get("fish_model"))
    text = fish_text(text)
    voice = s.get("fish_voice") or ""
    FISH_LAST_ERROR["text"], FISH_LAST_ERROR["status"] = "", 0
    if not key:
        FISH_LAST_ERROR["text"] = "no Fish Audio API key saved"
        return None
    if model not in FISH_MODELS or (voice and not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", voice)) or len(text) > 4000:
        FISH_LAST_ERROR["text"] = "unsupported model, voice ID or text length"
        return None
    # short lines (the first clause of a reply, stock phrases) ask for Fish's lower-latency mode (#65)
    payload: dict[str, Any] = {"text": text, "format": "mp3", "latency": "balanced" if len(text) <= 80 else "normal"}
    if voice:
        payload["reference_id"] = voice
    req = urllib.request.Request(
        FISH_ENDPOINT, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}", "model": model,
                 "Accept": "audio/mpeg", "User-Agent": _ua()},
    )
    status = 0
    tok = _egress("Fish Audio", "voice")
    try:
        with brain.opener(False).open(req, timeout=60) as r:
            ctype = (r.headers.get("Content-Type") or "").lower()
            data = r.read(MAX_AUDIO_OUT + 1)
    except urllib.error.HTTPError as e:
        status = e.code
        FISH_LAST_ERROR["status"] = status
        FISH_LAST_ERROR["text"] = _fish_http_hint(e, model, bool(voice))
    except Exception as e:
        FISH_LAST_ERROR["text"] = f"couldn't reach Fish Audio ({type(e).__name__})"
    else:
        ok_magic = len(data) >= 16 and (data[:3] == b"ID3" or (data[0] == 0xFF and data[1] & 0xE0 == 0xE0))
        if len(data) > MAX_AUDIO_OUT:
            FISH_LAST_ERROR["text"] = "audio was too long"
        elif not ok_magic:
            FISH_LAST_ERROR["text"] = f"Fish Audio didn't return MP3 audio ({ctype or 'no type'})"
        else:
            return data, "audio/mpeg"
    finally:
        _egress_end(tok)
    # A paid model with no credits: fall back to the free tier so Atelier still speaks in the chosen voice.
    # Only when the chosen paid model truly can't be used (no credit / spend limit): speak with the free model and say so once.
    if status == 402 and model not in FISH_FREE:
        first = FISH_LAST_ERROR["text"]
        res = _fish_tts(text, s, model=FISH_FALLBACK)
        FISH_LAST_ERROR["text"] = first + (f"; used {FISH_FALLBACK} instead" if res else f"; {FISH_FALLBACK} failed too: " + FISH_LAST_ERROR["text"])
        if res and not _FISH_TOLD["done"]:
            _FISH_TOLD["done"] = True
            try:
                import atelier_scheduler
                atelier_scheduler.publish("bubble", f"Fish Audio: {first}. I'm using the free {FISH_FALLBACK} model until that's fixed.")
            except Exception:
                _LOG.warning("fish fallback notice failed")
        return res
    return None


# --- r2-voice: voice never quiet (#5): Fish -> local neural voice -> system voice; stock phrases on disk ---
_EMO = ("happy", "sad", "angry", "excited", "calm", "nervous", "confident", "surprised", "satisfied", "delighted", "scared",
        "worried", "upset", "frustrated", "curious", "sarcastic", "serious", "relaxed", "proud", "grateful", "empathetic",
        "whispering", "whisper", "soft tone", "shouting", "laughing", "chuckling", "sighing", "sigh", "sobbing", "gasping",
        "panting", "giggling", "embarrassed", "disappointed", "amused", "thoughtful", "gentle", "playful", "tired", "sleepy")
_EMO_ALT = "|".join(re.escape(e) for e in sorted(_EMO, key=len, reverse=True))
_PAREN_TAG = re.compile(r"\((" + _EMO_ALT + r")\)", re.I)
_ANY_TAG = re.compile(r"[\[(](?:" + _EMO_ALT + r")[\])]\s*", re.I)
STOCK_PHRASES = ("Yes?", "Timer set.", "Done.", "Done, all of them.", "Okay.", "Okay, I won't.", "Okay, I've cancelled them.",
                 "On it.", "One sec.", "Anytime.", "Sorry, I didn't catch that.", "Want me to pick up where I stopped?")
_STOCK_NORM = {re.sub(r"\W+", " ", p.lower()).strip() for p in STOCK_PHRASES}
_FALLBACK_TOLD = {"at": 0.0}
_STOCK_JOB = {"running": False, "done": 0, "failed": 0, "error": ""}
LAST_ENGINE = {"name": ""}


def fish_model(model: str | None) -> str:
    """Never send a retired S1 id: Fish serves 's1' requests with another model and drops (tag) cues."""
    m = (model or "s2-pro").strip().lower()
    return "s2-pro" if m.startswith(("s1", "speech-1")) else m


def fish_text(text: str) -> str:
    """Fish S2/S3 read emotion cues in [brackets]; convert the old S1 (paren) style."""
    return _PAREN_TAG.sub(lambda m: "[" + m.group(1).lower() + "]", text or "")


def plain_text(text: str) -> str:
    """Text for local voices: emotion cues removed so they aren't read out."""
    return re.sub(r"\s+", " ", _ANY_TAG.sub("", text or "")).strip()


def _egress(dest: str, what: str) -> str:
    try:
        import atelier_hearing

        return atelier_hearing.egress_begin(dest, what)
    except Exception:
        return ""


def _egress_end(tok: str) -> None:
    if tok:
        try:
            import atelier_hearing

            atelier_hearing.egress_end(tok)
        except Exception:
            pass


def _pcm_wav(samples: Any, sr: int) -> bytes:
    import numpy as np

    a = (np.clip(np.asarray(samples, dtype="float32").reshape(-1), -1.0, 1.0) * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sr))
        w.writeframes(a.tobytes())
    return buf.getvalue()


def local_neural_engine(s: dict[str, Any]) -> str:
    """'piper', 'kokoro' or '' for the optional local neural fallback voice."""
    mp = (s.get("local_tts_model") or "").strip()
    if not mp or not Path(mp).expanduser().is_file() or Path(mp).suffix.lower() != ".onnx":
        return ""
    p = Path(mp).expanduser()
    if shutil.which("piper") or (p.parent / ("piper.exe" if os.name == "nt" else "piper")).is_file():
        if (p.parent / (p.name + ".json")).is_file():
            return "piper"
    if importlib.util.find_spec("kokoro_onnx") is not None and list(p.parent.glob("voices*.bin")):
        return "kokoro"
    return ""


def _local_neural(text: str, s: dict[str, Any]) -> tuple[bytes, str] | None:
    eng = local_neural_engine(s)
    if not eng:
        return None
    p = Path(s["local_tts_model"]).expanduser()
    try:
        if eng == "piper":
            exe = shutil.which("piper") or str(p.parent / ("piper.exe" if os.name == "nt" else "piper"))
            fd, out = tempfile.mkstemp(suffix=".wav")
            os.close(fd)
            try:
                r = subprocess.run([exe, "--model", str(p), "--output_file", out], input=text.encode("utf-8"),
                                   capture_output=True, timeout=40, creationflags=_NO_WINDOW)
                data = Path(out).read_bytes() if r.returncode == 0 else b""
            finally:
                try:
                    os.unlink(out)
                except OSError:
                    pass
            return (data, "audio/wav") if data[:4] == b"RIFF" and len(data) > 44 else None
        from kokoro_onnx import Kokoro  # optional

        voices = sorted(p.parent.glob("voices*.bin"))[0]
        k = Kokoro(str(p), str(voices))
        samples, sr = k.create(text, voice=s.get("local_tts_voice") or "bf_emma", speed=1.0, lang="en-gb")
        return _pcm_wav(samples, sr), "audio/wav"
    except Exception as e:
        _LOG.warning("Local neural voice (%s) failed: %s", eng, e)
        return None


def fallback_tts(text: str, s: dict[str, Any]) -> tuple[bytes, str] | None:
    """The chain after Fish: local neural voice (when set up), then the system voice."""
    mode = s.get("tts_fallback") or "auto"
    if mode == "off":
        return None
    t = plain_text(text)
    if not t:
        return None
    if mode == "auto":
        res = _local_neural(t, s)
        if res:
            LAST_ENGINE["name"] = local_neural_engine(s)
            return res
    res = _system_tts(t, s)
    if res:
        LAST_ENGINE["name"] = "system"
    return res


def _norm_phrase(t: str) -> str:
    return re.sub(r"\W+", " ", (t or "").lower()).strip()


def is_stock(t: str) -> bool:
    return _norm_phrase(t) in _STOCK_NORM


def _stock_path(t: str, s: dict[str, Any]) -> Path:
    import db

    v = hashlib.sha256(f"{fish_model(s.get('fish_model'))}|{s.get('fish_voice') or ''}".encode()).hexdigest()[:12]
    return db.ROOT_DIR / "voice_cache" / v / (hashlib.sha256(_norm_phrase(t).encode()).hexdigest()[:16] + ".mp3")


def _stock_get(t: str, s: dict[str, Any]) -> tuple[bytes, str] | None:
    if not s.get("stock_phrases", True) or not is_stock(t):
        return None
    try:
        data = _stock_path(t, s).read_bytes()
        return (data, "audio/mpeg") if len(data) > 64 else None
    except OSError:
        return None


def _stock_put(t: str, s: dict[str, Any], data: bytes) -> None:
    if not s.get("stock_phrases", True) or not is_stock(t):
        return
    try:
        p = _stock_path(t, s)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    except OSError:
        pass


def stock_status() -> dict[str, Any]:
    s = brain.load_settings()
    have = [p for p in STOCK_PHRASES if _stock_path(p, s).is_file()]
    return {"phrases": list(STOCK_PHRASES), "cached": have, "enabled": bool(s.get("stock_phrases", True)),
            "fish": s.get("voice_provider") == "fish", **{k: v for k, v in _STOCK_JOB.items()}}


def render_stock(s: dict[str, Any] | None = None, force: bool = False) -> dict[str, Any]:
    """Render every stock phrase once in the Fish voice (network). Later they play from disk, offline too."""
    s = s or brain.load_settings()
    done = failed = 0
    for p in STOCK_PHRASES:
        path = _stock_path(p, s)
        if path.is_file() and not force:
            continue
        res = _fish_tts(p, s)
        if res:
            _stock_put(p, dict(s, stock_phrases=True), res[0])
            done += 1
        else:
            failed += 1
    return {"rendered": done, "failed": failed, "error": FISH_LAST_ERROR["text"] if failed else ""}


def render_stock_async() -> dict[str, Any]:
    s = brain.load_settings()
    if s.get("voice_provider") != "fish":
        return {**stock_status(), "error": "Stock phrases are recorded in the Fish Audio voice; pick Fish in Settings → Voice first."}
    if not _STOCK_JOB["running"]:
        _STOCK_JOB.update(running=True, error="")

        def job() -> None:
            try:
                r = render_stock(s)
                _STOCK_JOB.update(done=r["rendered"], failed=r["failed"], error=r["error"])
            except Exception as e:
                _STOCK_JOB.update(error=str(e)[:160])
            finally:
                _STOCK_JOB["running"] = False

        threading.Thread(target=job, daemon=True, name="atelier-stock-voice").start()
    return stock_status()


def _tell_fallback(why: str, engine: str) -> None:
    if time.time() - _FALLBACK_TOLD["at"] < 600:
        return
    _FALLBACK_TOLD["at"] = time.time()
    try:
        import atelier_scheduler

        name = {"system": "the system voice", "piper": "the local Piper voice", "kokoro": "the local Kokoro voice"}.get(engine, "a local voice")
        atelier_scheduler.publish("bubble", f"Fish Audio isn't answering ({why or 'no reason given'}), so I'm using {name} for now.")
    except Exception:
        pass


def afterthought_rule(s: dict[str, Any] | None = None) -> str:
    """Persona addition for #47: an optional held second line after |||."""
    try:
        s = s or brain.load_settings()
    except Exception:
        s = {}
    if not s.get("afterthought", True):
        return ""
    return ("\n- Rarely (at most one reply in five), when a genuinely useful second thought occurs after you finish, add it "
            "at the very end after a line containing only |||, in one short sentence. Never put anything else after |||.")


def synthesize(text: str) -> tuple[bytes, str] | None:
    try:
        s = brain.load_settings()
        p = s["voice_provider"]
        if p in ("browser", "off"):
            return None
        t = clean_for_speech(text)
        if not t:
            return None
        key = hashlib.sha256(json.dumps([p, s.get("system_voice"), s.get("voice_rate"), s.get("fish_model"), s.get("fish_voice"), t]).encode()).hexdigest()
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
        if p == "fish":
            res = _stock_get(t, s)
            if res:
                LAST_ENGINE["name"] = "stock"
                return res
            res = _fish_tts(t, s)
            if res:
                LAST_ENGINE["name"] = "fish"
                _stock_put(t, s, res[0])
            else:
                # Fish failed: speak anyway (local neural voice, then the system voice). Not cached, so Fish is tried again next line.
                why = FISH_LAST_ERROR["text"]
                fb = fallback_tts(t, s)
                if fb:
                    _tell_fallback(why, LAST_ENGINE["name"])
                return fb
        else:
            res = _system_tts(plain_text(t), s)
            if res:
                LAST_ENGINE["name"] = "system"
        if res:
            _CACHE[key] = res
            while len(_CACHE) > 16:
                _CACHE.popitem(last=False)
        return res
    except Exception:
        _LOG.debug("synthesize failed", exc_info=True)
        return None
# --- end r2-voice ---


def list_system_voices() -> list[str]:
    global _VOICES
    if _VOICES is not None:
        return list(_VOICES)
    voices: list[str] = []
    try:
        if os.name == "nt":
            r = _ps("Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis.SpeechSynthesizer).GetInstalledVoices() | "
                    "Where-Object { $_.Enabled } | ForEach-Object { $_.VoiceInfo.Name + '|' + $_.VoiceInfo.Culture.Name }", {}, timeout=20)
            for ln in r.stdout.splitlines():
                if "|" in ln:
                    voices.append(ln.split("|", 1)[0].strip())
        elif _espeak():
            voices = ["en-gb", "en-gb-scotland", "en-gb-x-rp", "en-us"]
    except Exception:
        voices = []
    _VOICES = voices
    return list(voices)


def voice_status() -> dict[str, Any]:
    s = brain.load_settings()
    ep = s["ears_provider"]
    if ep == "builtin":
        ears_ready = importlib.util.find_spec("faster_whisper") is not None
        ears = f"WHISPER · {s['builtin_whisper_model']}"
    elif ep in ("browser", "off"):
        ears_ready = ep == "browser"
        ears = "BROWSER SPEECH" if ep == "browser" else "OFF"
    else:
        c = _ears_config(s)
        ears_ready = bool(c["model"]) and (c["local"] or bool(c["key"]))
        ears = f"{c['label']} · {c['model']}"
    vp = s["voice_provider"]
    if vp == "system":
        voice_ready = os.name == "nt" or bool(_espeak())
        voice = "SYSTEM · " + (s["system_voice"] or ("en-GB" if os.name == "nt" else "espeak" if voice_ready else "browser fallback"))
    elif vp == "fish":
        voice_ready = bool(brain.get_secret("fish_api_key"))
        voice = f"FISH · {s['fish_model']}"
    else:
        voice_ready = vp == "browser"
        voice = "BROWSER VOICE" if vp == "browser" else "OFF"
    return {"ears": ears, "ears_ready": ears_ready, "voice": voice, "voice_ready": voice_ready,
            "wake_word": s["wake_word"], "hands_free": s["hands_free"]}
