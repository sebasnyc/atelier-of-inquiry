"""Privacy page data, the local-only switch and export / delete-all.

The switch is enforced in one place: socket.create_connection, which urllib, http.client and imaplib all go
through. With local-only on, anything but this PC and the home network is refused, and git (updates) is
told to allow only local repos. Every outbound connection is counted so the page can show what really left.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import json
import os
import shutil
import socket
import sqlite3
import tempfile
import threading
import time
import urllib.parse
import zipfile
from collections import deque
from pathlib import Path
from typing import Any

import db

PATH = db.ROOT_DIR / "privacy.json"
_LOCK = threading.Lock()
_CACHE: dict[str, Any] = {"mtime": None, "val": {"local_only": False}}
EGRESS: deque[dict[str, Any]] = deque(maxlen=300)
COUNTS: dict[str, int] = {}
BLOCKED: dict[str, int] = {}


class LocalOnlyBlocked(OSError):
    pass


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
def load() -> dict[str, Any]:
    try:
        m: Any = (str(PATH), PATH.stat().st_mtime)
    except OSError:
        m = (str(PATH), None)
    if m != _CACHE["mtime"]:
        val = {"local_only": False}
        if m[1] is not None:
            try:
                d = json.loads(PATH.read_text(encoding="utf-8"))
                if isinstance(d, dict):
                    val["local_only"] = bool(d.get("local_only"))
            except (OSError, ValueError):
                pass
        _CACHE.update(mtime=m, val=val)
    return dict(_CACHE["val"])


def local_only() -> bool:
    return bool(load()["local_only"])


def set_local_only(on: bool) -> dict[str, Any]:
    with _LOCK:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps({"local_only": bool(on)}), encoding="utf-8")
        os.replace(tmp, PATH)
        _CACHE["mtime"] = None
    _sync_git_env(bool(on))
    return load()


def _sync_git_env(on: bool) -> None:
    if on:
        os.environ["GIT_ALLOW_PROTOCOL"] = "file"
        os.environ["ATELIER_LOCAL_ONLY"] = "1"
    elif os.environ.get("ATELIER_LOCAL_ONLY") == "1":
        os.environ.pop("GIT_ALLOW_PROTOCOL", None)
        os.environ.pop("ATELIER_LOCAL_ONLY", None)


# ---------------------------------------------------------------------------
# The guard
# ---------------------------------------------------------------------------
_LOCAL_SUFFIXES = (".local", ".lan", ".home.arpa", ".internal")


def is_local_host(host: str) -> bool:
    h = (host or "").strip().strip("[]").lower().rstrip(".")
    if not h or h == "localhost" or h.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(h.split("%")[0])
        return ip.is_loopback or ip.is_private or ip.is_link_local
    except ValueError:
        pass
    return "." not in h or h.endswith(_LOCAL_SUFFIXES)


# host suffix -> service id (see SERVICES)
_HOST_SERVICE = (
    ("fish.audio", "fish"), ("openrouter.ai", "openrouter"), ("open-meteo.com", "weather"), ("arxiv.org", "arxiv"),
    ("openalex.org", "openalex"), ("groq.com", "groq"), ("openai.com", "openai"), ("github.com", "updates"),
    ("githubusercontent.com", "updates"), ("github.io", "website"), ("googleapis.com", "web"), ("gstatic.com", "web"),
    ("huggingface.co", "models"), ("hf.co", "models"),
)


def service_for(host: str) -> str:
    h = (host or "").lower().rstrip(".")
    for suf, sid in _HOST_SERVICE:
        if h == suf or h.endswith("." + suf):
            return sid
    if "calendar" in h or h.endswith("icloud.com") or "outlook" in h:
        return "calendar"
    if h.startswith("imap.") or "mail" in h:
        return "mail"
    return "other"


def _note(host: str, port: Any, blocked: bool) -> None:
    sid = service_for(host)
    rec = {"at": time.time(), "host": host, "port": port, "service": sid, "blocked": blocked}
    with _LOCK:
        EGRESS.append(rec)
        tgt = BLOCKED if blocked else COUNTS
        tgt[sid] = tgt.get(sid, 0) + 1


def check(host: str, port: Any = None) -> None:
    """Raise LocalOnlyBlocked when the switch is on and `host` is off this PC / home network. Records the attempt."""
    if is_local_host(host):
        return
    if local_only():
        _note(host, port, True)
        raise LocalOnlyBlocked(f"Local-only mode is on, so Atelier won't contact {host}.")
    _note(host, port, False)


_ORIG: dict[str, Any] = {}


def install_guard() -> bool:
    if "create_connection" in _ORIG:
        return False
    orig = socket.create_connection
    _ORIG["create_connection"] = orig

    def create_connection(address, *a, **kw):  # type: ignore[no-untyped-def]
        try:
            host, port = address[0], address[1]
        except (TypeError, IndexError):
            host, port = "", None
        check(str(host), port)
        return orig(address, *a, **kw)

    socket.create_connection = create_connection  # type: ignore[assignment]

    # Through an HTTPS proxy the socket goes to the proxy; the real destination is the tunnel host.
    import http.client

    orig_connect = http.client.HTTPConnection.connect
    _ORIG["http_connect"] = orig_connect

    def connect(self):  # type: ignore[no-untyped-def]
        th = getattr(self, "_tunnel_host", None)
        if th:
            check(str(th), getattr(self, "_tunnel_port", None))
        return orig_connect(self)

    http.client.HTTPConnection.connect = connect  # type: ignore[method-assign]
    _sync_git_env(local_only())
    return True


def uninstall_guard() -> None:
    if "create_connection" in _ORIG:
        socket.create_connection = _ORIG.pop("create_connection")  # type: ignore[assignment]
    if "http_connect" in _ORIG:
        import http.client

        http.client.HTTPConnection.connect = _ORIG.pop("http_connect")  # type: ignore[method-assign]


# ---------------------------------------------------------------------------
# What leaves the PC
# ---------------------------------------------------------------------------
def _settings() -> dict[str, Any]:
    try:
        import atelier_brain

        return atelier_brain.load_settings()
    except Exception:
        return {}


def _has(name: str) -> bool:
    try:
        import atelier_brain

        return bool(atelier_brain.get_secret(name))
    except Exception:
        return False


def _host(url: str) -> str:
    try:
        return urllib.parse.urlsplit(url or "").hostname or ""
    except ValueError:
        return ""


def services(s: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Every service Atelier can reach outside this PC, what it sends, and whether it's in use right now."""
    s = s if s is not None else _settings()
    bp, ep, vp = s.get("brain_provider", "local"), s.get("ears_provider", "builtin"), s.get("voice_provider", "system")
    cloud_host = _host(s.get("cloud_base_url", "")) or "your cloud provider"
    local_brain_off_pc = not is_local_host(_host(s.get("local_base_url", "")))
    rows = [
        {"id": "fish", "name": "Fish Audio", "host": "api.fish.audio", "sends": "The text I'm about to say, and your voice ID.",
         "when": "Each spoken reply with the Fish voice, and the Fish voice agent.",
         "on": vp == "fish" or bool(s.get("fish_agent_enabled") and s.get("fish_agent_id"))},
        {"id": "openrouter", "name": "OpenRouter", "host": "openrouter.ai",
         "sends": "Your messages, my notes about you that fit the question, and library passages.",
         "when": "Every chat while the brain is set to OpenRouter (and OpenRouter ears).",
         "on": bp == "openrouter" or ep == "openrouter"},
        {"id": "cloud", "name": "Cloud brain", "host": cloud_host, "sends": "Your messages and the context I add to them.",
         "when": "Every chat while the brain is set to Cloud.", "on": bp == "cloud"},
        {"id": "local_net", "name": "Brain on another computer", "host": _host(s.get("local_base_url", "")) or "",
         "sends": "Your messages and context.", "when": "Every chat.", "on": bp == "local" and local_brain_off_pc},
        {"id": "groq", "name": "Groq ears", "host": "api.groq.com", "sends": "Recordings of what you say to me.",
         "when": "Each voice command.", "on": ep == "groq"},
        {"id": "openai", "name": "OpenAI ears", "host": "api.openai.com", "sends": "Recordings of what you say to me.",
         "when": "Each voice command.", "on": ep == "openai"},
        {"id": "weather", "name": "Weather (Open-Meteo)", "host": "open-meteo.com", "sends": "Your city name.",
         "when": "The weather card, briefs and weather questions (at most every 10 minutes).", "on": True},
        {"id": "arxiv", "name": "arXiv", "host": "export.arxiv.org", "sends": "Paper IDs and your watch-list search terms.",
         "when": "The daily arXiv watch and when you add a paper.", "on": bool(s.get("arxiv_watch", True))},
        {"id": "openalex", "name": "OpenAlex", "host": "api.openalex.org", "sends": "Paper titles and IDs.",
         "when": "Looking up citations for papers in the library.", "on": True},
        {"id": "calendar", "name": "Your calendar", "host": "your iCal link's server", "sends": "A request for your calendar file.",
         "when": "Briefs and calendar questions.", "on": _has("calendar_ics_url")},
        {"id": "mail", "name": "Your mail (IMAP)", "host": s.get("imap_host") or "imap server",
         "sends": "Your mail login, to read sender, subject and date of unread mail.", "when": "The morning brief.",
         "on": bool(s.get("imap_user")) and _has("imap_password")},
        {"id": "updates", "name": "Updates (GitHub)", "host": "github.com", "sends": "Nothing about you: it asks for the newest version.",
         "when": "At start and every few minutes when updates are on.", "on": True},
        {"id": "website", "name": "Library sync (your website)", "host": _host(s.get("site_url", "")) or "github.io",
         "sends": "Nothing about you: it downloads the public library bundle.", "when": "At start and with updates.", "on": True},
        {"id": "web", "name": "Studio fonts (Google Fonts)", "host": "fonts.googleapis.com",
         "sends": "A normal web request for the studio's fonts.", "when": "When the studio window opens.", "on": True,
         "note": "Loaded by the studio page itself, so the switch can't stop it."},
    ]
    with _LOCK:
        cnt, blk = dict(COUNTS), dict(BLOCKED)
    for r in rows:
        r["calls"] = cnt.get(r["id"], 0)
        r["blocked"] = blk.get(r["id"], 0)
    return rows


def page() -> dict[str, Any]:
    with _LOCK:
        recent = list(EGRESS)[-40:]
    return {"local_only": local_only(), "services": services(), "recent": list(reversed(recent)),
            "stays_here": ["Your library and notes", "Chats and memories", "Reminders and timers", "Mic audio with built-in Whisper ears",
                           "The brain, when it is Ollama on this PC"]}


# ---------------------------------------------------------------------------
# Export / delete
# ---------------------------------------------------------------------------
PERSONAL_TABLES = ("jarvis_messages", "jarvis_sessions", "jarvis_memory", "memory_episodes", "memory_candidates", "memory_private",
                   "memory_vecs", "memory_queue", "companion_schedule", "study_log", "me_suggestions")
SETTINGS_FILES = ("companion_settings.json", "hub_settings.json", "privacy.json", "setup_state.json", "safe_start.json")


def export_all(dest_dir: str | Path | None = None, *, include_papers: bool = False) -> dict[str, Any]:
    """Zip the database (a consistent copy), the vault, settings (no keys) and logs into one file."""
    d = Path(dest_dir) if dest_dir else db.ROOT_DIR / "exports"
    d.mkdir(parents=True, exist_ok=True)
    out = d / f"atelier-export-{dt.datetime.now():%Y%m%d-%H%M%S}.zip"
    with tempfile.TemporaryDirectory() as td:
        snap = Path(td) / "papers_db.sqlite"
        if Path(db.DB_PATH).is_file():
            src = sqlite3.connect(str(db.DB_PATH))
            dst = sqlite3.connect(str(snap))
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            if snap.is_file():
                z.write(snap, "papers_db.sqlite")
            for sub in ("vault", "logs") + (("papers",) if include_papers else ()):
                base = db.ROOT_DIR / sub
                if base.is_dir():
                    for f in base.rglob("*"):
                        if f.is_file():
                            z.write(f, f"{sub}/{f.relative_to(base).as_posix()}")
            for name in SETTINGS_FILES:
                f = db.ROOT_DIR / name
                if f.is_file():
                    try:
                        data = json.loads(f.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        continue
                    if isinstance(data, dict):
                        data = {k: v for k, v in data.items() if not any(w in k.lower() for w in ("key", "token", "password", "secret", "ics"))}
                    z.writestr(f"settings/{name.lstrip('.')}", json.dumps(data, indent=2))
            z.writestr("README.txt", "Atelier export. papers_db.sqlite opens with any SQLite viewer. API keys are not included.\n")
    return {"ok": True, "path": str(out), "bytes": out.stat().st_size}


DELETE_PHRASE = "DELETE MY DATA"


def delete_all(confirm: str, *, notes: bool = False, keys: bool = False, conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    """Delete chats, memories, reminders and logs (and optionally notes, keys and settings). Backs up the database first."""
    if (confirm or "").strip().upper() != DELETE_PHRASE:
        raise ValueError(f'Type "{DELETE_PHRASE}" to confirm.')
    backup = ""
    try:
        import atelier_backup

        backup = atelier_backup.backup(tag="before-delete")["path"]
    except Exception as exc:
        if conn is None:
            raise RuntimeError(f"Couldn't make a safety backup first, so nothing was deleted ({exc}).")
    own = conn is None
    c = conn or db.get_connection()
    gone: dict[str, int] = {}
    try:
        for t in PERSONAL_TABLES:
            try:
                gone[t] = c.execute(f"DELETE FROM {t}").rowcount
            except sqlite3.Error:
                pass
        for k in ("me.first_seen", "me.asked", "report.last"):
            try:
                c.execute("DELETE FROM app_meta WHERE key LIKE ?", (k + "%",))
            except sqlite3.Error:
                pass
        if notes:
            try:
                gone["vault_docs"] = c.execute("DELETE FROM vault_docs").rowcount
            except sqlite3.Error:
                pass
        c.commit()
    finally:
        if own:
            c.close()
    removed: list[str] = []
    logs = db.ROOT_DIR / "logs"
    if logs.is_dir():
        shutil.rmtree(logs, ignore_errors=True)
        removed.append("logs")
    if notes and (db.ROOT_DIR / "vault").is_dir():
        shutil.rmtree(db.ROOT_DIR / "vault", ignore_errors=True)
        removed.append("vault")
    if keys:
        try:
            import atelier_brain

            atelier_brain.save_settings({n: "" for n in atelier_brain.SECRET_NAMES})
        except Exception:
            pass
        for name in SETTINGS_FILES:
            f = db.ROOT_DIR / name
            if f.is_file():
                f.unlink()
                removed.append(name)
    with _LOCK:
        EGRESS.clear()
    return {"ok": True, "backup": backup, "rows": gone, "removed": removed}
