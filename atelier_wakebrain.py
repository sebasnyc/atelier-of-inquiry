"""Wake its own brain: start Ollama hidden when it doesn't answer, preload the chosen model with keep_alive,
or fall back to OpenRouter when a key is saved. Every path ends in one short line the UI can speak."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import atelier_brain as brain

CREATE_NO_WINDOW = 0x08000000
_LOCK = threading.Lock()
_STATE: dict[str, Any] = {"last": None, "kicked": 0.0, "proc": None, "busy": False}
KICK_GAP = 60.0


def _local_host(base: str) -> bool:
    h = (urlsplit(base).hostname or "").lower()
    return h in ("127.0.0.1", "localhost", "::1")


def ollama_exe() -> str:
    """Path to ollama(.exe), or '' when it isn't installed."""
    p = shutil.which("ollama")
    if p:
        return p
    if os.name == "nt":
        for root in (os.environ.get("LOCALAPPDATA"), os.environ.get("ProgramFiles")):
            if root:
                for c in (Path(root) / "Programs" / "Ollama" / "ollama.exe", Path(root) / "Ollama" / "ollama.exe"):
                    if c.exists():
                        return str(c)
    return ""


def _popen(cmd: list[str]) -> Any:
    kw: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "close_fds": True}
    if os.name == "nt":
        kw["creationflags"] = CREATE_NO_WINDOW
    else:
        kw["start_new_session"] = True
    return subprocess.Popen(cmd, **kw)


def start_ollama(base: str, wait: float = 20.0) -> bool:
    """Start `ollama serve` with no console window and wait until it answers. Only for a local address."""
    if not _local_host(base):
        return False
    exe = ollama_exe()
    if not exe:
        return False
    try:
        _STATE["proc"] = _popen([exe, "serve"])
    except OSError:
        return False
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if brain._ollama_models(base, timeout=1.0) is not None:
            return True
        time.sleep(0.5)
    return False


def preload(base: str, model: str, keep_alive: str = "30m", timeout: float = 120.0) -> bool:
    """Load the model into memory now (an empty generate) so the first real reply is quick."""
    body = json.dumps({"model": model, "prompt": "", "keep_alive": keep_alive if keep_alive != "-1" else -1, "stream": False}).encode("utf-8")
    req = urllib.request.Request(brain._root(base) + "/api/generate", data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with brain.opener(True).open(req, timeout=timeout) as r:
            r.read()
        return True
    except Exception:
        return False


def _short(m: str) -> str:
    return m[:-7] if m.endswith(":latest") else m


def ensure_brain(*, start: bool | None = None, load: bool | None = None) -> dict[str, Any]:
    """Make sure a brain answers. Returns {ok, say, provider, model, started, preloaded, fallback}."""
    s = brain._raw_settings()
    start = s.get("brain_autostart", True) if start is None else start
    load = s.get("brain_preload", True) if load is None else load
    out: dict[str, Any] = {"ok": False, "provider": s["brain_provider"], "model": "", "started": False, "preloaded": False, "fallback": False}
    p = s["brain_provider"]
    if p == "offline":
        out["say"] = "My brain is switched off in settings."
        return _done(out)
    if p != "local":
        try:
            c = brain._resolve(s)
            out.update(ok=True, model=c["model"], say=f"My brain is ready: {c['label'].split(' · ', 1)[-1]}.")
        except Exception as e:
            out["say"] = f"My brain isn't reachable: {str(e)[:120]}"
        return _done(out)
    base = s["local_base_url"]
    models = brain._ollama_models(base)
    if models is None and start:
        out["started"] = start_ollama(base)
        models = brain._ollama_models(base) if out["started"] else None
    if models is not None:
        m = brain._pick_model(models, s["local_model"])
        if not m:
            out["say"] = ("Ollama is running, but it has no model named " + s["local_model"] + "." if s["local_model"]
                          else "Ollama is running but has no chat model yet. Pull one, for example qwen2.5:7b.")
            return _done(out)
        out.update(ok=True, model=m)
        if load:
            out["preloaded"] = preload(base, m, s.get("brain_keep_alive") or "30m")
        name = _short(m)
        if out["started"]:
            out["say"] = f"I started Ollama and loaded {name}." if out["preloaded"] else f"I started Ollama; {name} will load on first use."
        else:
            out["say"] = f"My brain is awake: {name} is loaded." if out["preloaded"] else f"My brain is ready: {name}."
        return _done(out)
    fb = brain._cloud_fallback(s)
    if fb is not None:
        out.update(ok=True, fallback=True, provider="openrouter", model=fb["model"], say="Ollama didn't answer, so I'm thinking through OpenRouter for now.")
        return _done(out)
    if not ollama_exe():
        out["say"] = "My brain is offline: Ollama isn't installed or running."
    elif not start:
        out["say"] = "My brain is offline: Ollama isn't running."
    else:
        out["say"] = "My brain is offline: I tried to start Ollama but it didn't answer."
    return _done(out)


def _done(out: dict[str, Any]) -> dict[str, Any]:
    out["at"] = time.time()
    _STATE["last"] = dict(out)
    try:
        brain._STATUS_CACHE["at"] = 0.0
    except Exception:
        pass
    return out


def last() -> dict[str, Any] | None:
    v = _STATE["last"]
    return dict(v) if v else None


def _run_bg(**kw: Any) -> None:
    try:
        ensure_brain(**kw)
    except Exception as e:
        _STATE["last"] = {"ok": False, "say": f"Waking my brain failed: {str(e)[:120]}", "at": time.time()}
    finally:
        _STATE["busy"] = False


def ensure_brain_async(**kw: Any) -> bool:
    """Start ensure_brain in the background (used at login). False if one is already running."""
    with _LOCK:
        if _STATE["busy"]:
            return False
        _STATE["busy"] = True
    threading.Thread(target=_run_bg, kwargs=kw, name="atelier-wake-brain", daemon=True).start()
    return True


def kick() -> bool:
    """Called when the local brain didn't answer: start Ollama in the background, at most once a minute."""
    now = time.monotonic()
    with _LOCK:
        if now - _STATE["kicked"] < KICK_GAP:
            return False
        _STATE["kicked"] = now
    return ensure_brain_async(load=False)
