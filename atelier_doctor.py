"""Doctor: one check of brain, voice, ears, mic, GPU memory and ports, with plain-words fixes.

Also: "why is she slow?" (Ollama /api/ps size vs size_vram, VRAM fill, busiest process), the model shelf's
fits-your-GPU lights, the crash/error log, and the redacted "Copy for Claude" summary.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from pathlib import Path
from typing import Any

import atelier_secrets
import db

LOG_DIR = db.ROOT_DIR / "logs"
ERR_LOG = "errors.log"
ERR_MAX = 512 * 1024
GB = 1024 ** 3
_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Crash + error log
# ---------------------------------------------------------------------------
def _version() -> str:
    try:
        import version

        return str(version.__version__)
    except Exception:
        return "?"


def write_crash(exc: BaseException | None = None, where: str = "startup", log_dir: Path | None = None) -> Path | None:
    """Write a scrubbed crash report. Never raises: a crash while logging a crash must not hide the first one."""
    try:
        d = log_dir or LOG_DIR
        d.mkdir(parents=True, exist_ok=True)
        if exc is None:
            exc = sys.exc_info()[1]
        tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)) if exc else "(no exception info)"
        body = (f"Atelier crash report\nwhen: {dt.datetime.now().isoformat(timespec='seconds')}\nwhere: {where}\n"
                f"version: {_version()}\npython: {sys.version.split()[0]}\nos: {platform.platform()}\n"
                f"frozen: {bool(getattr(sys, 'frozen', False))}\n\n{tb}")
        p = d / f"crash-{dt.datetime.now():%Y%m%d-%H%M%S}.txt"
        p.write_text(atelier_secrets.scrub(body), encoding="utf-8")
        _prune_crashes(d)
        return p
    except Exception:
        return None


def _prune_crashes(d: Path, keep: int = 20) -> None:
    files = sorted(d.glob("crash-*.txt"))
    for f in files[:-keep]:
        try:
            f.unlink()
        except OSError:
            pass


def log_error(msg: str, log_dir: Path | None = None) -> None:
    try:
        d = log_dir or LOG_DIR
        d.mkdir(parents=True, exist_ok=True)
        p = d / ERR_LOG
        if p.is_file() and p.stat().st_size > ERR_MAX:
            os.replace(p, p.with_suffix(".log.1"))
        line = f"{dt.datetime.now().isoformat(timespec='seconds')} {atelier_secrets.scrub(msg).strip()}\n"
        with _LOCK, p.open("a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def install_excepthooks() -> None:
    """Unhandled errors in the main thread or a worker thread land in logs/errors.log (scrubbed)."""
    if getattr(sys, "_r2_hooked", False):
        return
    sys._r2_hooked = True  # type: ignore[attr-defined]
    prev = sys.excepthook

    def hook(t, v, tb):  # type: ignore[no-untyped-def]
        log_error("unhandled: " + "".join(traceback.format_exception(t, v, tb))[-4000:])
        prev(t, v, tb)

    sys.excepthook = hook
    prev_th = threading.excepthook

    def th_hook(args):  # type: ignore[no-untyped-def]
        if args.exc_type is not SystemExit:
            name = getattr(args.thread, "name", "?")
            log_error(f"thread {name}: " + "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback))[-4000:])
        prev_th(args)

    threading.excepthook = th_hook


def recent_errors(n: int = 5, days: int = 7, log_dir: Path | None = None) -> dict[str, Any]:
    d = log_dir or LOG_DIR
    cutoff = time.time() - days * 86400
    crashes = []
    if d.is_dir():
        for f in sorted(d.glob("crash-*.txt"), reverse=True):
            try:
                if f.stat().st_mtime < cutoff:
                    continue
                txt = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            last = [ln for ln in txt.strip().splitlines() if ln.strip()][-1:] or [""]
            crashes.append({"file": f.name, "at": dt.datetime.fromtimestamp(f.stat().st_mtime).isoformat(timespec="seconds"),
                            "error": last[0][:300]})
    errs: list[str] = []
    p = d / ERR_LOG
    if p.is_file():
        try:
            tail = p.read_text(encoding="utf-8", errors="replace").splitlines()[-400:]
        except OSError:
            tail = []
        for ln in tail:
            if re.match(r"^\d{4}-\d{2}-\d{2}T", ln):
                errs.append(ln[:300])
            elif errs and ln.strip() and not ln.startswith(" "):
                errs[-1] = (errs[-1] + " | " + ln.strip())[:300]
    return {"crashes": crashes[:n], "errors": errs[-n:][::-1], "dir": str(d)}


# ---------------------------------------------------------------------------
# Facts: GPU, Ollama, CPU, RAM
# ---------------------------------------------------------------------------
def _run(cmd: list[str], timeout: float = 4.0) -> str | None:
    exe = shutil.which(cmd[0])
    if not exe:
        return None
    try:
        r = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def parse_nvidia_gpu(out: str) -> dict[str, Any] | None:
    for ln in (out or "").strip().splitlines():
        parts = [p.strip() for p in ln.split(",")]
        if len(parts) >= 3:
            try:
                used, total = float(parts[1]), float(parts[2])
            except ValueError:
                continue
            util = None
            if len(parts) >= 4:
                try:
                    util = float(parts[3])
                except ValueError:
                    util = None
            return {"name": parts[0], "used_gb": round(used / 1024, 2), "total_gb": round(total / 1024, 2), "util_pct": util}
    return None


def parse_nvidia_apps(out: str) -> list[dict[str, Any]]:
    apps = []
    for ln in (out or "").strip().splitlines():
        parts = [p.strip() for p in ln.split(",")]
        if len(parts) >= 3:
            try:
                apps.append({"pid": int(parts[0]), "name": os.path.basename(parts[1]), "used_gb": round(float(parts[2]) / 1024, 2)})
            except ValueError:
                continue
    return sorted(apps, key=lambda a: -a["used_gb"])


def gpu() -> dict[str, Any] | None:
    out = _run(["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu", "--format=csv,noheader,nounits"])
    g = parse_nvidia_gpu(out or "")
    if g:
        apps = _run(["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory", "--format=csv,noheader,nounits"])
        g["apps"] = parse_nvidia_apps(apps or "")
    return g


def _ollama_root() -> str:
    try:
        import atelier_brain

        base = atelier_brain.load_settings().get("local_base_url") or "http://127.0.0.1:11434/v1"
    except Exception:
        base = "http://127.0.0.1:11434/v1"
    return re.sub(r"/v1/?$", "", base.rstrip("/"))


def _ollama(path: str, body: dict[str, Any] | None = None, timeout: float = 3.0) -> Any:
    url = _ollama_root() + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST" if data else "GET")
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with op.open(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def ollama_ps() -> list[dict[str, Any]] | None:
    try:
        d = _ollama("/api/ps")
    except Exception:
        return None
    out = []
    for m in (d or {}).get("models") or []:
        size, vram = int(m.get("size") or 0), int(m.get("size_vram") or 0)
        out.append({"name": m.get("name") or m.get("model") or "?", "size": size, "size_vram": vram,
                    "gpu_pct": round(100 * vram / size) if size else None, "expires_at": m.get("expires_at", "")})
    return out


def ollama_tags() -> list[dict[str, Any]] | None:
    try:
        d = _ollama("/api/tags")
    except Exception:
        return None
    return [{"name": m.get("name", ""), "size": int(m.get("size") or 0), "details": m.get("details") or {}}
            for m in (d or {}).get("models") or [] if m.get("name")]


def ollama_show(name: str) -> dict[str, Any] | None:
    try:
        return _ollama("/api/show", {"model": name}, timeout=4.0)
    except Exception:
        return None


def system() -> dict[str, Any]:
    out: dict[str, Any] = {"cpu_pct": None, "ram_pct": None, "ram_total_gb": None, "ram_avail_gb": None, "top_proc": None}
    try:
        import psutil
    except ImportError:
        return out
    try:
        vm = psutil.virtual_memory()
        out.update(ram_pct=round(vm.percent, 1), ram_total_gb=round(vm.total / GB, 1), ram_avail_gb=round(vm.available / GB, 1))
        procs = list(psutil.process_iter(["name"]))
        for p in procs:
            try:
                p.cpu_percent(None)
            except Exception:
                pass
        out["cpu_pct"] = round(psutil.cpu_percent(interval=0.4), 1)
        best = None
        for p in procs:
            try:
                c = p.cpu_percent(None)
            except Exception:
                continue
            if p.info.get("name") in ("System Idle Process", "Idle") or not p.pid:
                continue
            if best is None or c > best[0]:
                best = (c, p.info.get("name") or "?")
        if best:
            out["top_proc"] = {"name": best[1], "cpu_pct": round(best[0] / max(1, psutil.cpu_count() or 1), 1)}
    except Exception:
        pass
    return out


# ---------------------------------------------------------------------------
# Fits-your-GPU lights (#55)
# ---------------------------------------------------------------------------
def kv_bytes(model_info: dict[str, Any], ctx: int) -> int:
    """f16 KV cache for `ctx` tokens: 2 (K and V) x layers x ctx x kv_heads x head_dim x 2 bytes."""
    mi = model_info or {}
    arch = str(mi.get("general.architecture") or "")

    def g(k: str) -> int:
        v = mi.get(f"{arch}.{k}")
        if isinstance(v, list):
            v = max(v) if v else 0
        try:
            return int(v or 0)
        except (TypeError, ValueError):
            return 0

    layers, emb, heads = g("block_count"), g("embedding_length"), g("attention.head_count")
    kvh = g("attention.head_count_kv") or heads
    hd = g("attention.key_length") or (emb // heads if heads else 0)
    if not (layers and kvh and hd):
        return 0
    return 2 * layers * ctx * kvh * hd * 2


def context_length(model_info: dict[str, Any]) -> int:
    mi = model_info or {}
    arch = str(mi.get("general.architecture") or "")
    try:
        return int(mi.get(f"{arch}.context_length") or 0)
    except (TypeError, ValueError):
        return 0


def fit_light(model_bytes: int, kv: int, vram_total_gb: float | None, ram_avail_gb: float | None = None) -> tuple[str, str]:
    """GREEN: all of it fits in VRAM. YELLOW: spills into system RAM (slower). RED: won't fit at all."""
    if not vram_total_gb:
        return "unknown", "No NVIDIA GPU found, so it runs on the CPU."
    need = (model_bytes + kv) / GB + 0.5
    room = vram_total_gb - 0.6
    if need <= room:
        return "green", f"Fits on your GPU ({need:.1f} of {vram_total_gb:.0f} GB)."
    ram = ram_avail_gb if ram_avail_gb is not None else 8.0
    if need <= room + ram * 0.7:
        return "yellow", f"Needs {need:.1f} GB, so part runs from system RAM and replies are slower."
    return "red", f"Needs {need:.1f} GB; too big for this PC."


def models(ctx: int | None = None) -> dict[str, Any]:
    tags = ollama_tags()
    if tags is None:
        return {"ok": False, "reason": "Ollama isn't answering, so I can't list models.", "models": []}
    g = gpu()
    sysf = system()
    ps = {m["name"]: m for m in (ollama_ps() or [])}
    rows = []
    for t in tags:
        if "embed" in t["name"].lower():
            continue
        show = ollama_show(t["name"]) or {}
        mi = show.get("model_info") or {}
        mctx = context_length(mi)
        use_ctx = ctx or min(mctx or 4096, 8192)
        kv = kv_bytes(mi, use_ctx)
        light, why = fit_light(t["size"], kv, g["total_gb"] if g else None, sysf.get("ram_avail_gb"))
        caps = show.get("capabilities") if isinstance(show.get("capabilities"), list) else []
        loaded = ps.get(t["name"])
        rows.append({"name": t["name"], "size_gb": round(t["size"] / GB, 2), "kv_gb": round(kv / GB, 2), "context": mctx,
                     "params": (t.get("details") or {}).get("parameter_size", ""), "quant": (t.get("details") or {}).get("quantization_level", ""),
                     "capabilities": caps, "light": light, "why": why,
                     "loaded_gpu_pct": loaded["gpu_pct"] if loaded else None})
    order = {"green": 0, "yellow": 1, "unknown": 2, "red": 3}
    rows.sort(key=lambda r: (order.get(r["light"], 9), -r["size_gb"]))
    return {"ok": True, "gpu": g, "models": rows, "context": ctx or "model default, up to 8192"}


# ---------------------------------------------------------------------------
# Why is she slow? (#44)
# ---------------------------------------------------------------------------
def slow_reasons(f: dict[str, Any]) -> list[dict[str, str]]:
    """Pure: facts -> [{problem, fix}]. Facts keys: brain, ps, gpu, sys, model."""
    out: list[dict[str, str]] = []
    brain = f.get("brain") or {}
    g = f.get("gpu") or None
    s = f.get("sys") or {}
    ps = f.get("ps")
    if not brain.get("online"):
        out.append({"problem": "My brain isn't answering, so I'm falling back to simple replies.",
                    "fix": brain.get("detail") or "Start Ollama (or check the Brain settings)."})
    local = brain.get("provider") == "local"
    if local and ps is not None:
        for m in ps:
            pct = m.get("gpu_pct")
            if pct is not None and pct < 85:
                out.append({"problem": f"Only {pct}% of my brain ({m['name']}) fits on your GPU; the rest runs on the CPU.",
                            "fix": "Close the game or other GPU apps, or switch to a smaller model on the Models page."})
        if brain.get("online") and not ps:
            out.append({"problem": "My model isn't loaded, so the next reply waits while it loads (often 5 to 20 seconds).",
                        "fix": "It stays loaded while you chat. To keep it longer, set OLLAMA_KEEP_ALIVE=30m and restart Ollama."})
    if g and g.get("total_gb"):
        if g["used_gb"] / g["total_gb"] >= 0.9:
            hog = next((a for a in g.get("apps") or [] if "ollama" not in a["name"].lower()), None)
            who = f", mostly {hog['name']} ({hog['used_gb']:.1f} GB)" if hog else ""
            out.append({"problem": f"Your GPU memory is nearly full ({g['used_gb']:.1f} of {g['total_gb']:.0f} GB{who}).",
                        "fix": f"Close {hog['name']}" + " if you don't need it." if hog else "Close a game or other GPU-heavy app."})
    cpu = s.get("cpu_pct")
    if cpu is not None and cpu >= 85:
        top = s.get("top_proc") or {}
        who = f", mostly {top['name']}" if top.get("name") else ""
        out.append({"problem": f"Your CPU is busy ({cpu:.0f}%{who}).",
                    "fix": f"Close {top['name']} if you don't need it." if top.get("name") else "Close apps you aren't using."})
    ram = s.get("ram_pct")
    if ram is not None and ram >= 90:
        out.append({"problem": f"System memory is almost full ({ram:.0f}%).", "fix": "Close some apps or browser tabs."})
    if brain.get("online") and brain.get("provider") == "openrouter" and "free" in str(brain.get("model", "")):
        out.append({"problem": "Free OpenRouter models are shared, so replies can queue.",
                    "fix": "Use the local brain, or pick a paid model in Brain settings."})
    return out


def slow_none(brain: dict[str, Any]) -> str:
    if brain.get("provider") == "local":
        return "Nothing on your PC is slowing me down right now: my model is on the GPU and there's room to spare."
    if brain.get("provider") in ("openrouter", "cloud"):
        return "Nothing on your PC is slowing me down. If I'm slow, it's the cloud service I'm using."
    return "Nothing on your PC is slowing me down right now."


def _brain_status() -> dict[str, Any]:
    try:
        import atelier_brain

        return atelier_brain.brain_status()
    except Exception as exc:
        return {"online": False, "detail": str(exc)[:200], "provider": "?"}


def why_slow() -> dict[str, Any]:
    facts = {"brain": _brain_status(), "ps": ollama_ps(), "gpu": gpu(), "sys": system()}
    reasons = slow_reasons(facts)
    text = " ".join(f"{r['problem']} {r['fix']}" for r in reasons) if reasons else slow_none(facts["brain"])
    return {"reasons": reasons, "text": text, "facts": atelier_secrets.scrub_obj(facts)}


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------
def _row(rid: str, name: str, state: str, detail: str, fix: str = "", action: str = "") -> dict[str, str]:
    return {"id": rid, "name": name, "state": state, "detail": detail, "fix": fix, "action": action}


def _port_open(host: str, port: int, timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def checks(port: int | None = None) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    try:
        import atelier_brain

        s = atelier_brain.load_settings()
    except Exception:
        s = {}
    b = _brain_status()
    if b.get("online"):
        rows.append(_row("brain", "Brain", "ok", f"{b.get('label', '')} is answering."))
    elif b.get("provider") == "offline":
        rows.append(_row("brain", "Brain", "off", "Set to offline: I only read back library passages.", "Pick a brain in Settings.", "settings"))
    else:
        fix = "Start Ollama, then press Check again." if b.get("provider") == "local" else "Check the key and model in Brain settings."
        rows.append(_row("brain", "Brain", "check", str(b.get("detail") or "Not answering.")[:200], fix, "settings"))

    if s.get("brain_provider", "local") == "local":
        tags = ollama_tags()
        root = _ollama_root()
        if tags is None:
            rows.append(_row("ollama", "Ollama", "check", f"Nothing answered at {root}.",
                             "Install Ollama from ollama.com, or start it from the Start menu.", ""))
        else:
            chat = [t["name"] for t in tags if "embed" not in t["name"].lower()]
            if chat:
                rows.append(_row("ollama", "Ollama", "ok", f"{len(chat)} model{'s' if len(chat) != 1 else ''}: {', '.join(chat[:4])}.", "", "models"))
            else:
                rows.append(_row("ollama", "Ollama", "check", "Running, but no chat model is installed.",
                                 "Open a terminal and run: ollama pull qwen2.5:7b", "models"))

    try:
        import atelier_voice

        vs = atelier_voice.voice_status()
    except Exception as exc:
        vs = {"voice": "?", "voice_ready": False, "ears": "?", "ears_ready": False, "_err": str(exc)}
    if s.get("voice_provider") == "off":
        rows.append(_row("voice", "Voice", "off", "Voice is off; I reply in bubbles.", "Turn a voice on in Settings.", "settings"))
    elif vs.get("voice_ready"):
        extra = ""
        try:
            import atelier_voice as av

            last = (getattr(av, "FISH_LAST_ERROR", {}) or {}).get("text") if s.get("voice_provider") == "fish" else ""
            if last:
                extra = f" Last Fish problem: {str(last)[:120]}"
        except Exception:
            pass
        rows.append(_row("voice", "Voice", "check" if extra else "ok", f"{vs.get('voice')} is set up.{extra}",
                         "Press Test voice in Settings; if Fish fails I fall back to the system voice." if extra else "", "test_voice"))
    else:
        fix = "Paste your Fish Audio API key in Settings." if s.get("voice_provider") == "fish" else "Pick another voice in Settings."
        rows.append(_row("voice", "Voice", "check", f"{vs.get('voice')} isn't ready.", fix, "settings"))

    if s.get("ears_provider") == "off":
        rows.append(_row("ears", "Ears", "off", "Speech-to-text is off.", "Turn ears on in Settings.", "settings"))
    elif vs.get("ears_ready"):
        rows.append(_row("ears", "Ears", "ok", f"{vs.get('ears')} is ready."))
    else:
        fix = ("Built-in Whisper needs faster-whisper: run  pip install faster-whisper" if s.get("ears_provider", "builtin") == "builtin"
               else "Check the ears key and model in Settings.")
        rows.append(_row("ears", "Ears", "check", f"{vs.get('ears')} isn't ready.", fix, "settings"))

    rows.append(_row("mic", "Microphone", "check", "Checked in the app (it needs the window's mic permission).",
                     "Press Test mic and speak; the bar should move.", "test_mic"))

    g = gpu()
    if g is None:
        rows.append(_row("gpu", "GPU memory", "off", "No NVIDIA GPU found (or nvidia-smi is missing): the brain runs on the CPU.",
                         "That's fine, just slower. Install the NVIDIA driver if you have an NVIDIA card."))
    else:
        full = g["used_gb"] / g["total_gb"] if g["total_gb"] else 0
        hog = next((a for a in g.get("apps") or [] if "ollama" not in a["name"].lower()), None)
        state = "check" if full >= 0.9 else "ok"
        rows.append(_row("gpu", "GPU memory", state, f"{g['name']}: {g['used_gb']:.1f} of {g['total_gb']:.0f} GB used.",
                         (f"Close {hog['name']} to free memory." if hog else "Close a game or other GPU app.") if state == "check" else "",
                         "why_slow"))

    if port:
        rows.append(_row("ports", "Ports", "ok", f"Atelier is serving on 127.0.0.1:{port}."))
    if s.get("brain_provider", "local") == "local":
        m = re.match(r"https?://([^/:]+)(?::(\d+))?", _ollama_root())
        if m:
            h, p = m.group(1), int(m.group(2) or 11434)
            if not _port_open(h, p):
                rows.append(_row("ollama_port", "Ollama port", "check", f"Nothing is listening on {h}:{p}.",
                                 "Start Ollama. If it uses another port, change the Base URL in Brain settings."))

    try:
        import installer

        miss = installer.missing_packages()
        if miss:
            names = " ".join(r[0] for r in miss)
            rows.append(_row("packages", "Packages", "check", "Missing: " + ", ".join(r[1] for r in miss) + ".",
                             f"Run: python -m pip install {names}"))
        else:
            rows.append(_row("packages", "Packages", "ok", "Everything in requirements.txt is installed."))
    except Exception:
        pass

    try:
        free = shutil.disk_usage(db.ROOT_DIR).free / GB
        if free < 2:
            rows.append(_row("disk", "Disk", "check", f"Only {free:.1f} GB free.", "Free some space; backups and models need room."))
    except OSError:
        pass

    errs = recent_errors(3)
    if errs["crashes"]:
        c = errs["crashes"][0]
        rows.append(_row("crashes", "Crashes", "check", f"{len(errs['crashes'])} crash report(s) this week; latest: {c['error']}",
                         "Press Copy for Claude and paste it into Claude Code.", "copy"))
    try:
        import atelier_safestart

        ss = atelier_safestart.status()
        if ss.get("offer_rollback"):
            rows.append(_row("rollback", "Last update", "check", ss.get("message", ""), "Press Roll back to return to the version that worked.", "rollback"))
    except Exception:
        pass
    try:
        with db.get_connection() as conn:
            import atelier_memory

            q = atelier_memory.queue_count(conn)
        if q:
            rows.append(_row("memory_queue", "Memory", "check", f"{q} chat(s) wait to be summarised until the brain is back.",
                             "Nothing to do: I'll catch up when the brain answers."))
    except Exception:
        pass
    return rows


def run(port: int | None = None) -> dict[str, Any]:
    rows = checks(port)
    slow = why_slow()
    worst = "ok" if all(r["state"] in ("ok", "off") for r in rows) else "check"
    return {"rows": atelier_secrets.scrub_obj(rows), "slow": slow, "state": worst, "version": _version(),
            "errors": recent_errors(5), "at": dt.datetime.now().isoformat(timespec="seconds")}


# ---------------------------------------------------------------------------
# Copy for Claude (#43)
# ---------------------------------------------------------------------------
def summary(report: dict[str, Any] | None = None, port: int | None = None) -> dict[str, Any]:
    """A short plain-text summary for pasting into Claude Code. Keys, chats, names, emails and home folders are left out."""
    r = report or run(port)
    lines = [f"Atelier {r.get('version')} on {platform.system()} {platform.release()}, Python {sys.version.split()[0]}"
             f"{' (installed build)' if getattr(sys, 'frozen', False) else ''}"]
    for row in r.get("rows", []):
        if row["id"] == "mic":
            continue
        lines.append(f"{row['name']}: {row['state'].upper()} - {row['detail']}" + (f" Fix tried: {row['fix']}" if row["state"] == "check" and row.get("fix") else ""))
    slow = r.get("slow") or {}
    if slow.get("reasons"):
        lines.append("Slow: " + " ".join(x["problem"] for x in slow["reasons"]))
    errs = r.get("errors") or {}
    for c in (errs.get("crashes") or [])[:2]:
        lines.append(f"Crash {c['at']}: {c['error']}")
    for e in (errs.get("errors") or [])[:3]:
        lines.append(f"Error: {e}")
    text, counts = atelier_secrets.scrub_report("\n".join(lines), names=True)
    left = ["CHATS"] + sorted(counts)
    if "PATHS" not in left:
        left.append("FILE PATHS")
    left = ["FILE PATHS" if x == "PATHS" else x for x in left]
    return {"text": text, "left_out": sorted(set(left))}
