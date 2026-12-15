"""A.T.E.L.I.E.R. ears and voice: Seneca-style transcription presets and text-to-speech (system / Fish Audio)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import urllib.error
import urllib.request
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any

import atelier_brain as brain

GROQ_URL = "https://api.groq.com/openai/v1"
OPENAI_URL = "https://api.openai.com/v1"
FISH_ENDPOINT = "https://api.fish.audio/v1/tts"
FISH_MODELS = ("s2.1-pro-free", "s2.1-pro", "s2-pro")
MAX_AUDIO_IN = 25 * 1024 * 1024
MAX_AUDIO_OUT = 20 * 1024 * 1024
MAX_TRANSCRIPT = 8000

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


def _builtin(audio: bytes, suffix: str, model_name: str) -> dict[str, Any]:
    if importlib.util.find_spec("faster_whisper") is None:
        return {"error": "Built-in Whisper isn't installed (pip install faster-whisper), or choose Groq / a local server in settings.", "provider": "builtin"}
    from faster_whisper import WhisperModel

    with _WLOCK:
        m = _WHISPER.get(model_name)
        if m is None:
            _WHISPER.clear()
            m = _WHISPER[model_name] = WhisperModel(model_name, device="cpu", compute_type="int8")
    fd, tmp = tempfile.mkstemp(suffix=suffix if re.fullmatch(r"\.[a-z0-9]{2,5}", suffix or "") else ".webm")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(audio)
        segs, info = m.transcribe(tmp, beam_size=1, vad_filter=True, initial_prompt="Atelier")
        text = " ".join(sg.text.strip() for sg in segs).strip()
        return {"text": text[:MAX_TRANSCRIPT], "provider": "builtin", "language": getattr(info, "language", "en")}
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def transcribe(audio: bytes, suffix: str = ".webm", mime: str = "audio/webm") -> dict[str, Any]:
    s = brain.load_settings()
    p = s["ears_provider"]
    try:
        if not audio or len(audio) < 200:
            return {"error": "No audio was captured.", "provider": p}
        if len(audio) > MAX_AUDIO_IN:
            return {"error": "The recording is too long.", "provider": p}
        if p == "builtin":
            return _builtin(audio, suffix, s["builtin_whisper_model"] or "base.en")
        if p in ("browser", "off"):
            return {"error": "Server transcription is off; the browser handles speech in this mode." if p == "browser" else "Transcription is turned off.", "provider": p}
        c = _ears_config(s)
        if not c["model"]:
            return {"error": "Enter the transcription model name.", "provider": p}
        if not c["local"] and not c["key"]:
            return {"error": f"Add your {c['label'].title()} API key for transcription.", "provider": p}
        mime = mime if re.fullmatch(r"audio/[a-z0-9.+-]+(;\s*codecs=[a-z0-9.,-]+)?", mime or "") else "audio/webm"
        ext = suffix if re.fullmatch(r"\.[a-z0-9]{2,5}", suffix or "") else ".webm"
        body, ctype = _multipart([
            ("model", c["model"].encode(), None, None),
            ("response_format", b"json", None, None),
            ("file", audio, "speech" + ext, mime.split(";")[0]),
        ])
        headers = {"Content-Type": ctype, "Accept": "application/json"}
        if c["key"]:
            headers["Authorization"] = f"Bearer {c['key']}"
        req = urllib.request.Request(c["base"].rstrip("/") + "/audio/transcriptions", data=body, headers=headers, method="POST")
        with brain.opener(c["local"]).open(req, timeout=90) as r:
            raw = r.read(256 * 1024 + 1)
        if len(raw) > 256 * 1024:
            return {"error": "Transcription response exceeded the size limit.", "provider": p}
        data = json.loads(raw.decode("utf-8"))
        text = str(data.get("text") or "").strip()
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


def clean_for_speech(text: str) -> str:
    t = text or ""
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


def _fish_tts(text: str, s: dict[str, Any]) -> tuple[bytes, str] | None:
    key = brain.get_secret("fish_api_key")
    model = s.get("fish_model") or "s2.1-pro-free"
    voice = s.get("fish_voice") or ""
    if not key or model not in FISH_MODELS or (voice and not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", voice)) or len(text) > 4000:
        return None
    payload: dict[str, Any] = {"text": text, "format": "mp3", "latency": "normal"}
    if voice:
        payload["reference_id"] = voice
    req = urllib.request.Request(
        FISH_ENDPOINT, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}", "model": model, "Accept": "audio/mpeg"},
    )
    try:
        with brain.opener(False).open(req, timeout=60) as r:
            ctype = (r.headers.get("Content-Type") or "").lower()
            data = r.read(MAX_AUDIO_OUT + 1)
    except Exception:
        return None
    ok_type = ctype.startswith("audio/") or ctype.startswith("application/octet-stream")
    ok_magic = len(data) >= 16 and (data[:3] == b"ID3" or (data[0] == 0xFF and data[1] & 0xE0 == 0xE0))
    if len(data) > MAX_AUDIO_OUT or not ok_type or not ok_magic:
        return None
    return data, "audio/mpeg"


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
        res = _fish_tts(t, s) if p == "fish" else _system_tts(t, s)
        if res:
            _CACHE[key] = res
            while len(_CACHE) > 16:
                _CACHE.popitem(last=False)
        return res
    except Exception:
        return None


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
