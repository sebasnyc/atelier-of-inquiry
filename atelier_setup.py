"""First-light setup wizard (#26): state, and the checks the wizard shows. Skippable; reruns from settings.

Steps: name, avatar, GPU, Ollama + models, mic and wake test, Fish key + voice, calendar. The UI lives in
static/atelier_setup.js; answers are saved through the normal settings API so nothing here duplicates validation.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from typing import Any

import db

PATH = db.ROOT_DIR / "setup_state.json"
STEPS = ("name", "avatar", "gpu", "brain", "mic", "voice", "calendar")


def _read() -> dict[str, Any]:
    try:
        d = json.loads(PATH.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(d: dict[str, Any]) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2), encoding="utf-8")
    os.replace(tmp, PATH)


def state() -> dict[str, Any]:
    d = _read()
    return {"done": bool(d.get("done")), "skipped": bool(d.get("skipped")), "steps": d.get("steps") or {},
            "show": not (d.get("done") or d.get("skipped")), "at": d.get("at", "")}


def update(patch: dict[str, Any]) -> dict[str, Any]:
    d = _read()
    if "step" in patch and patch["step"] in STEPS:
        d.setdefault("steps", {})[patch["step"]] = str(patch.get("result") or "done")[:40]
    for k in ("done", "skipped"):
        if k in patch:
            d[k] = bool(patch[k])
    if patch.get("reset"):
        d = {}
    d["at"] = dt.datetime.now().isoformat(timespec="seconds")
    _write(d)
    return state()


def recommend_model(vram_gb: float | None) -> dict[str, str]:
    """A starting model for this GPU (qwen2.5 handles Atelier's tools well)."""
    if not vram_gb:
        return {"model": "qwen2.5:3b", "why": "No NVIDIA GPU found, so a small model keeps replies quick on the CPU."}
    if vram_gb < 7:
        return {"model": "qwen2.5:3b", "why": f"{vram_gb:.0f} GB of GPU memory fits a 3B model with room for the voice."}
    if vram_gb < 12:
        return {"model": "qwen2.5:7b", "why": f"{vram_gb:.0f} GB fits the 7B model fully on the GPU."}
    return {"model": "qwen2.5:14b", "why": f"{vram_gb:.0f} GB fits a 14B model; qwen2.5:7b is faster if you game at the same time."}


def checks() -> dict[str, Any]:
    import atelier_doctor as doc

    try:
        import atelier_brain

        s = atelier_brain.load_settings()
    except Exception:
        s = {}
    g = doc.gpu()
    rec = recommend_model(g["total_gb"] if g else None)
    tags = doc.ollama_tags()
    chat = [t["name"] for t in tags or [] if "embed" not in t["name"].lower()]
    if tags is None:
        brain = {"ok": False, "detail": "Ollama isn't answering.",
                 "fix": f"Install Ollama from ollama.com, start it, then run: ollama pull {rec['model']}"}
    elif not chat:
        brain = {"ok": False, "detail": "Ollama is running but has no chat model.", "fix": f"Run: ollama pull {rec['model']}"}
    else:
        brain = {"ok": True, "detail": f"Models: {', '.join(chat[:5])}.", "fix": ""}
    return {
        "settings": {k: s.get(k) for k in ("user_name", "companion_avatar", "voice_provider", "fish_voice", "wake_word", "brain_provider")},
        "has": {k: bool(s.get(f"has_{k}")) for k in ("fish_api_key", "calendar_ics_url")},
        "gpu": g, "recommend": rec, "brain": brain, "models": chat, "state": state(),
    }
