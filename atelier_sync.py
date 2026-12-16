"""One Atelier across laptop and desktop: LAN pairing and last-change-wins sync.

One machine (by default the desktop) is the home hub; the other pairs with a short code shown on the hub. Every sync
request is signed with a per-device shared secret and only accepted from private LAN addresses. No accounts, no cloud.
Off by default.

Items are tracked in sync_items (kind, key) with a content hash, a timestamp and the device that made the change.
The newest (ts, device) wins; deletes are tombstones. Stores are read and written through their own functions.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import ipaddress
import json
import math
import os
import secrets
import socket
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

import db

DEFAULT_PORT = 8766
KEYRING_SERVICE = "ATELIER"
PAIR_TTL, PAIR_TRIES = 300.0, 5
SKEW = 300.0
BATCH = 500
MAX_BODY = 32 * 1024 * 1024
MAX_NOTE = 2 * 1024 * 1024
TOMB_DAYS = 90
PEER_FRESH = 900.0       # a peer heard from within 15 min counts as online
FIRE_GRACE = 600.0       # a reminder still unfired 10 min after it was due fires here anyway
NOTE_EXT = (".md", ".markdown", ".txt")

KIND_TOGGLES = {
    "settings": "Settings", "voice": "Voice and companion", "memories": "Memories and about me",
    "reminders": "Reminders", "notes": "Notes", "study": "Flashcards", "courses": "Courses and exams",
    "trail": "Reading trail", "library": "Library notes and ratings",
}
DEFAULTS: dict[str, Any] = {
    "enabled": False, "role": "hub", "device_name": "", "hub_url": "", "port": DEFAULT_PORT, "interval": 120,
    "kinds": {k: True for k in KIND_TOGGLES},
}

# Per-machine settings never leave this PC: devices, hotkeys, GPU / model choice, local paths.
LOCAL_SETTINGS = frozenset({
    "mic_device", "speaker_device", "mic_mode", "hands_free", "hotkey", "screen_hotkey", "hold_to_talk",
    "local_base_url", "local_model", "vision_model", "model_profiles", "brain_provider", "brain_autostart",
    "brain_preload", "brain_keep_alive", "whisper_device", "whisper_gpu_model", "whisper_keep_loaded",
    "builtin_whisper_model", "ears_provider", "ears_local_url", "ears_local_model", "ollama_stt_model",
    "local_tts_model", "wake_model_path", "wake_engine", "wake_sensitivity", "system_voice", "pc_apps",
    "pc_folders", "backup_dir", "daily_backup", "backup_time", "companion_roam",
})
VOICE_SETTINGS = frozenset({
    "companion_avatar", "companion_outfit", "voice_fx", "voice_fx_amount", "voice_pitch", "voice_room",
    "voice_provider", "voice_rate", "fish_model", "fish_voice", "fish_agent_id", "fish_agent_enabled",
    "fish_agent_on_site", "tts_fallback", "stock_phrases", "speak_replies", "reply_mode", "barge_in", "wake_word",
    "wake_word_enabled", "conversation_mode", "afterthought", "late_night", "late_night_start", "late_night_end",
})
_SECRETISH = ("api_key", "secret", "password", "passwd", "token")

# RFC 3526 group 14 (2048-bit safe prime), generator 2: pairing key agreement that a LAN sniffer can't read.
_P = int(
    "FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD129024E088A67CC74020BBEA63B139B22514A08798E3404DD"
    "EF9519B3CD3A431B302B0A6DF25F14374FE1356D6D51C245E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7ED"
    "EE386BFB5A899FA5AE9F24117C4B1FE649286651ECE45B3DC2007CB8A163BF0598DA48361C55D39A69163FA8FD24CF5F"
    "83655D23DCA3AD961C62F356208552BB9ED529077096966D670C354E4ABC9804F1746C08CA18217C32905E462E36CE3B"
    "E39E772C180E86039B2783A2EC07A28FB5C55DF06F4C52C9DE2BCBF6955817183995497CEA956AE515D2261898FA0510"
    "15728E5A8AACAA68FFFFFFFFFFFFFFFF", 16)
_G = 2

_LOCK = threading.RLock()
_CFG_LOCK = threading.Lock()
_STATE: dict[str, Any] = {
    "pair": None, "nonces": {}, "fails": {}, "last_present": time.time(), "model": "", "model_at": 0.0,
    "last": None, "busy": False, "soon": threading.Event(), "thread": None, "installed": False,
}
_SRV: dict[str, Any] = {"http": None, "udp": None, "port": 0}
_READY: set[str] = set()


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _now() -> float:
    return time.time()


def _cjson(v: Any) -> str:
    return json.dumps(v, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _hash(v: Any) -> str:
    return hashlib.sha256(_cjson(v).encode("utf-8")).hexdigest()[:32]


def _iso_ts(s: Any) -> float | None:
    try:
        t = dt.datetime.fromisoformat(str(s).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.astimezone()
    return t.timestamp()


def _version() -> str:
    try:
        import version

        return str(version.__version__)
    except Exception:
        return "?"


def _secret_file_write(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


_LAN = tuple(ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "fc00::/7", "fe80::/10"))


def is_private(ip: str) -> bool:
    """Loopback or a private LAN address (not the internet, not carrier-grade NAT)."""
    try:
        a = ipaddress.ip_address((ip or "").split("%")[0].strip("[]"))
    except ValueError:
        return False
    if a.version == 6 and a.ipv4_mapped is not None:
        a = a.ipv4_mapped
    return a.is_loopback or any(a in n for n in _LAN if n.version == a.version)


# ---------------------------------------------------------------------------
# Config and peers (secrets in the keychain when there is one, else a 0600 file)
# ---------------------------------------------------------------------------
def _cfg_path() -> Path:
    return db.ROOT_DIR / "sync_settings.json"


def _peers_path() -> Path:
    return db.ROOT_DIR / "sync_peers.json"


def load() -> dict[str, Any]:
    with _CFG_LOCK:
        raw = _read_json(_cfg_path())
        changed = False
        if not raw.get("device_id"):
            raw["device_id"] = uuid.uuid4().hex
            changed = True
        if changed:
            _secret_file_write(_cfg_path(), raw)
    s = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS.items()}
    s.update({k: raw[k] for k in DEFAULTS if k in raw})
    s["device_id"] = raw["device_id"]
    s["enabled"] = bool(s["enabled"])
    s["role"] = "client" if s["role"] == "client" else "hub"
    s["device_name"] = str(s["device_name"] or "").strip()[:40] or socket.gethostname()[:40] or "Atelier"
    kinds = dict(DEFAULTS["kinds"])
    if isinstance(raw.get("kinds"), dict):
        kinds.update({k: bool(v) for k, v in raw["kinds"].items() if k in KIND_TOGGLES})
    s["kinds"] = kinds
    try:
        s["port"] = max(1024, min(65535, int(s["port"])))
    except (TypeError, ValueError):
        s["port"] = DEFAULT_PORT
    try:
        s["interval"] = max(30, min(3600, int(s["interval"])))
    except (TypeError, ValueError):
        s["interval"] = 120
    return s


def save(patch: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(patch, dict):
        raise ValueError("Settings must be an object.")
    load()
    with _CFG_LOCK:
        raw = _read_json(_cfg_path())
        old_kinds = dict(raw.get("kinds") or {})
        for k in ("enabled", "role", "device_name", "port", "interval"):
            if k not in patch:
                continue
            v = patch[k]
            if k == "enabled":
                v = bool(v)
            elif k == "role":
                if v not in ("hub", "client"):
                    raise ValueError("Role must be hub or client.")
            elif k == "device_name":
                v = " ".join(str(v or "").split())[:40]
            else:
                try:
                    v = int(v)
                except (TypeError, ValueError) as e:
                    raise ValueError(f"{k} must be a number.") from e
            raw[k] = v
        if isinstance(patch.get("kinds"), dict):
            kinds = dict(raw.get("kinds") or {})
            kinds.update({k: bool(v) for k, v in patch["kinds"].items() if k in KIND_TOGGLES})
            raw["kinds"] = kinds
        _secret_file_write(_cfg_path(), raw)
    if isinstance(patch.get("kinds"), dict) and patch["kinds"] != {k: old_kinds.get(k, True) for k in patch["kinds"]}:
        _reset_cursors()  # a kind switched back on: pull everything again (cheap, idempotent)
    return load()


def _keyring():
    try:
        import keyring

        keyring.get_keyring()
        return keyring
    except Exception:
        return None


def _peers() -> dict[str, Any]:
    d = _read_json(_peers_path())
    return d if isinstance(d.get("peers"), dict) else {"peers": {}}


def _write_peers(d: dict[str, Any]) -> None:
    _secret_file_write(_peers_path(), d)


def _put_secret(dev: str, secret: str) -> None:
    kr = _keyring()
    stored = False
    if kr is not None:
        try:
            kr.set_password(KEYRING_SERVICE, f"sync:{dev}", secret)
            stored = True
        except Exception:
            stored = False
    with _CFG_LOCK:
        d = _peers()
        p = d["peers"].setdefault(dev, {})
        if stored:
            p.pop("secret", None)
        else:
            p["secret"] = secret
        _write_peers(d)


def _get_secret(dev: str) -> str:
    kr = _keyring()
    if kr is not None:
        try:
            v = kr.get_password(KEYRING_SERVICE, f"sync:{dev}")
            if v:
                return v
        except Exception:
            pass
    return str(_peers()["peers"].get(dev, {}).get("secret") or "")


def _update_peer(dev: str, **kw: Any) -> None:
    with _CFG_LOCK:
        d = _peers()
        if dev in d["peers"]:
            d["peers"][dev].update(kw)
            _write_peers(d)


def peers() -> list[dict[str, Any]]:
    return [{"device_id": k, **{a: b for a, b in v.items() if a != "secret"}} for k, v in _peers()["peers"].items()]


def forget(dev: str) -> bool:
    with _CFG_LOCK:
        d = _peers()
        gone = d["peers"].pop(dev, None)
        _write_peers(d)
    kr = _keyring()
    if kr is not None:
        try:
            kr.delete_password(KEYRING_SERVICE, f"sync:{dev}")
        except Exception:
            pass
    return gone is not None


def _hub_peer() -> tuple[str, dict[str, Any]] | None:
    for k, v in _peers()["peers"].items():
        if v.get("role") == "hub":
            return k, v
    return None


def _reset_cursors() -> None:
    with _CFG_LOCK:
        d = _peers()
        for v in d["peers"].values():
            v["recv_seq"] = 0
        _write_peers(d)


# ---------------------------------------------------------------------------
# Sync tables (in the library database, beside the stores they track)
# ---------------------------------------------------------------------------
_SCHEMA = """
CREATE TABLE IF NOT EXISTS sync_items (
    kind TEXT NOT NULL, key TEXT NOT NULL, hash TEXT NOT NULL DEFAULT '', ts REAL NOT NULL, dev TEXT NOT NULL,
    deleted INTEGER NOT NULL DEFAULT 0, value TEXT, seq INTEGER NOT NULL, src TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (kind, key));
CREATE INDEX IF NOT EXISTS idx_sync_items_seq ON sync_items(seq);
CREATE TABLE IF NOT EXISTS sync_map (
    kind TEXT NOT NULL, local_id INTEGER NOT NULL, gid TEXT NOT NULL, PRIMARY KEY (kind, local_id), UNIQUE (kind, gid));
CREATE TABLE IF NOT EXISTS sync_log (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, msg TEXT NOT NULL);
"""


def ensure(conn: sqlite3.Connection) -> None:
    k = str(db.DB_PATH)
    try:
        k = str(conn.execute("PRAGMA database_list").fetchone()[2]) or k
    except sqlite3.Error:
        pass
    if k in _READY:
        return
    conn.executescript(_SCHEMA)
    conn.commit()
    _READY.add(k)


def _conn() -> sqlite3.Connection:
    c = db.get_connection()
    ensure(c)
    return c


def _seq_now(conn: sqlite3.Connection) -> int:
    try:
        return int(db.get_meta(conn, "sync.seq", "0") or 0)
    except ValueError:
        return 0


def _next_seq(conn: sqlite3.Connection) -> int:
    n = _seq_now(conn) + 1
    db.set_meta(conn, "sync.seq", str(n))
    return n


def log(conn: sqlite3.Connection, msg: str) -> None:
    conn.execute("INSERT INTO sync_log (ts, msg) VALUES (?, ?)", (_now(), msg[:300]))
    conn.execute("DELETE FROM sync_log WHERE id <= (SELECT MAX(id) FROM sync_log) - 200")
    conn.commit()


def recent_log(conn: sqlite3.Connection, n: int = 20) -> list[dict[str, Any]]:
    return [{"ts": r["ts"], "msg": r["msg"]} for r in conn.execute("SELECT ts, msg FROM sync_log ORDER BY id DESC LIMIT ?", (n,))]


def _gid(conn: sqlite3.Connection, kind: str, local_id: int) -> str:
    r = conn.execute("SELECT gid FROM sync_map WHERE kind = ? AND local_id = ?", (kind, local_id)).fetchone()
    if r:
        return r[0]
    g = uuid.uuid4().hex
    conn.execute("INSERT INTO sync_map (kind, local_id, gid) VALUES (?, ?, ?)", (kind, local_id, g))
    return g


def _local_id(conn: sqlite3.Connection, kind: str, gid: str) -> int | None:
    r = conn.execute("SELECT local_id FROM sync_map WHERE kind = ? AND gid = ?", (kind, gid)).fetchone()
    return int(r[0]) if r else None


def _map(conn: sqlite3.Connection, kind: str, local_id: int, gid: str) -> None:
    conn.execute("DELETE FROM sync_map WHERE kind = ? AND (local_id = ? OR gid = ?)", (kind, local_id, gid))
    conn.execute("INSERT INTO sync_map (kind, local_id, gid) VALUES (?, ?, ?)", (kind, local_id, gid))


def _table(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _cols(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


# ---------------------------------------------------------------------------
# Stores. scan -> {key: (value, ts hint)}; apply / delete write through the store's own functions.
# ---------------------------------------------------------------------------
class Ctx:
    def __init__(self, conn: sqlite3.Connection, device: str, name: str) -> None:
        self.conn, self.device, self.name = conn, device, name
        self._pk: dict[int, str] | None = None

    def pkeys(self) -> dict[int, str]:
        if self._pk is None:
            self._pk = {r["id"]: _pkey(r) for r in self.conn.execute("SELECT id, arxiv_id, doi, title FROM papers")}
        return self._pk

    def pid(self, pkey: str | None) -> int | None:
        if not pkey:
            return None
        kind, _, v = pkey.partition(":")
        col = {"arxiv": "arxiv_id = ?", "doi": "lower(doi) = ?", "title": "lower(title) = ?"}.get(kind)
        if not col:
            return None
        r = self.conn.execute(f"SELECT id FROM papers WHERE {col} ORDER BY id LIMIT 1", (v,)).fetchone()
        return int(r[0]) if r else None


def _pkey(r: Any) -> str:
    if r["arxiv_id"]:
        return f"arxiv:{r['arxiv_id']}"
    if r["doi"]:
        return f"doi:{str(r['doi']).lower()}"
    return f"title:{str(r['title'] or '').strip().lower()}"


class Kind:
    name = ""
    toggle = ""
    deletes = True          # propagate deletes as tombstones
    conflict_copy = False   # keep the losing local version beside the winner

    def scan(self, c: Ctx) -> dict[str, tuple[Any, float | None]]:
        raise NotImplementedError

    def apply(self, c: Ctx, key: str, value: Any) -> None:
        raise NotImplementedError

    def delete(self, c: Ctx, key: str) -> None:
        pass


# --- settings ---------------------------------------------------------------
def _brain():
    import atelier_brain

    return atelier_brain


def _secret_values() -> list[str]:
    b = _brain()
    out = []
    for n in b.SECRET_NAMES:
        try:
            v = b.get_secret(n)
        except Exception:
            v = ""
        if v and len(v) >= 6:
            out.append(v)
    return out


def setting_syncs(k: str) -> bool:
    b = _brain()
    kl = k.lower()
    return (k in b.DEFAULTS and k not in LOCAL_SETTINGS and k not in b.SECRET_NAMES and not kl.startswith("has_")
            and not any(s in kl for s in _SECRETISH))


class Settings(Kind):
    name, toggle, deletes = "settings", "settings", False
    voice = False

    def _mine(self, k: str) -> bool:
        return setting_syncs(k) and ((k in VOICE_SETTINGS) == self.voice)

    def scan(self, c: Ctx) -> dict[str, tuple[Any, float | None]]:
        b = _brain()
        raw = b._raw_settings()
        try:
            mt = b.SETTINGS_PATH.stat().st_mtime
        except OSError:
            mt = None
        sv = _secret_values()
        out = {}
        for k, v in raw.items():
            if not self._mine(k):
                continue
            dumped = _cjson(v)
            if any(s in dumped for s in sv):
                continue  # never let a key ride along inside an ordinary setting
            out[k] = (v, mt if v != b.DEFAULTS.get(k) else 0.0)  # an untouched default never beats a real choice
        return out

    def apply(self, c: Ctx, key: str, value: Any) -> None:
        if not self._mine(key):
            raise ValueError(f"{key} doesn't sync")
        _brain().save_settings({key: value})


class Voice(Settings):
    name, toggle = "voice", "voice"
    voice = True


# --- memories (facts, preferences, projects) --------------------------------
MEM_CATS = ("fact", "preference", "project")


def _je():
    import jarvis_engine

    return jarvis_engine


class Memories(Kind):
    name, toggle = "memories", "memories"

    @staticmethod
    def _k(cat: str, content: str) -> str:
        return hashlib.sha1(f"{cat}|{' '.join(content.split()).lower()}".encode("utf-8")).hexdigest()[:24]

    def scan(self, c: Ctx) -> dict[str, tuple[Any, float | None]]:
        out = {}
        q = f"SELECT * FROM jarvis_memory WHERE category IN ({','.join('?' * len(MEM_CATS))}) ORDER BY id"
        for r in c.conn.execute(q, MEM_CATS):
            k = self._k(r["category"], r["content"])
            out[k] = ({"category": r["category"], "key": r["key"], "content": r["content"], "status": r["status"]},
                      _iso_ts(r["updated_at"]))
        return out

    def _find(self, c: Ctx, key: str) -> int | None:
        q = f"SELECT id, category, content FROM jarvis_memory WHERE category IN ({','.join('?' * len(MEM_CATS))})"
        for r in c.conn.execute(q, MEM_CATS):
            if self._k(r["category"], r["content"]) == key:
                return int(r["id"])
        return None

    def apply(self, c: Ctx, key: str, value: Any) -> None:
        cat = value.get("category") if value.get("category") in MEM_CATS else "fact"
        status = "done" if value.get("status") == "done" else "active"
        mid = self._find(c, key)
        if mid is None:
            mid = _je().add_memory(c.conn, str(value.get("content") or ""), category=cat, key=str(value.get("key") or ""))["id"]
        c.conn.execute("UPDATE jarvis_memory SET key = ?, status = ?, updated_at = ? WHERE id = ?",
                       (str(value.get("key") or ""), status, db._now_iso(), mid))
        c.conn.commit()

    def delete(self, c: Ctx, key: str) -> None:
        mid = self._find(c, key)
        if mid is not None:
            _je().delete_memory(c.conn, mid)


# --- reminders (memory row + schedule row, with fired / done state) ----------
class Reminders(Kind):
    name, toggle = "reminders", "reminders"

    def _sched_ready(self, c: Ctx) -> bool:
        try:
            import atelier_scheduler

            atelier_scheduler.ensure(c.conn)
        except Exception:
            pass
        return _table(c.conn, "companion_schedule")

    def _sched(self, c: Ctx, mid: int) -> sqlite3.Row | None:
        return c.conn.execute("SELECT * FROM companion_schedule WHERE mem_id = ? AND kind = 'reminder' ORDER BY id DESC LIMIT 1",
                              (mid,)).fetchone()

    def scan(self, c: Ctx) -> dict[str, tuple[Any, float | None]]:
        has = self._sched_ready(c)
        out = {}
        for r in c.conn.execute("SELECT * FROM jarvis_memory WHERE category = 'reminder' ORDER BY id").fetchall():
            s = self._sched(c, r["id"]) if has else None
            sv = None
            hint = _iso_ts(r["updated_at"]) or 0.0
            if s is not None:
                sv = {"due_ts": s["due_ts"], "repeat": s["repeat"], "status": s["status"], "fired_ts": s["fired_ts"]}
                hint = max(hint, s["created_ts"] or 0.0, s["fired_ts"] or 0.0)
            out[_gid(c.conn, self.name, r["id"])] = (
                {"content": r["content"], "status": r["status"], "due_at": r["due_at"] or "", "sched": sv}, hint or None)
        c.conn.commit()
        return out

    def apply(self, c: Ctx, key: str, value: Any) -> None:
        has = self._sched_ready(c)
        mid = _local_id(c.conn, self.name, key)
        if mid is not None and not c.conn.execute("SELECT 1 FROM jarvis_memory WHERE id = ?", (mid,)).fetchone():
            mid = None
        status = "done" if value.get("status") == "done" else "active"
        if mid is None:
            mid = _je().add_memory(c.conn, str(value.get("content") or ""), category="reminder", due_at=str(value.get("due_at") or ""))["id"]
            _map(c.conn, self.name, mid, key)
        c.conn.execute("UPDATE jarvis_memory SET content = ?, status = ?, due_at = ?, updated_at = ? WHERE id = ?",
                       (str(value.get("content") or ""), status, str(value.get("due_at") or ""), db._now_iso(), mid))
        sv = value.get("sched")
        if has:
            s = self._sched(c, mid)
            if isinstance(sv, dict):
                st = sv.get("status") if sv.get("status") in ("active", "fired", "cancelled") else "active"
                args = (str(value.get("content") or ""), float(sv.get("due_ts") or 0), str(sv.get("repeat") or ""), st,
                        sv.get("fired_ts"))
                if s is None:
                    c.conn.execute("INSERT INTO companion_schedule (kind, text, due_ts, repeat, status, fired_ts, mem_id, created_ts) "
                                   "VALUES ('reminder', ?, ?, ?, ?, ?, ?, ?)", (*args, mid, _now()))
                else:
                    c.conn.execute("UPDATE companion_schedule SET text = ?, due_ts = ?, repeat = ?, status = ?, fired_ts = ? WHERE id = ?",
                                   (*args, s["id"]))
            elif s is not None:
                c.conn.execute("UPDATE companion_schedule SET status = 'cancelled' WHERE id = ? AND status = 'active'", (s["id"],))
        c.conn.commit()

    def delete(self, c: Ctx, key: str) -> None:
        mid = _local_id(c.conn, self.name, key)
        if mid is None:
            return
        if self._sched_ready(c):
            c.conn.execute("UPDATE companion_schedule SET status = 'cancelled' WHERE mem_id = ? AND status = 'active'", (mid,))
            c.conn.commit()
        _je().delete_memory(c.conn, mid)
        c.conn.execute("DELETE FROM sync_map WHERE kind = ? AND local_id = ?", (self.name, mid))
        c.conn.commit()


# --- vault notes --------------------------------------------------------------
def _vault() -> Path:
    return Path(_je().VAULT_DIR)


class Notes(Kind):
    name, toggle, conflict_copy = "notes", "notes", True

    def scan(self, c: Ctx) -> dict[str, tuple[Any, float | None]]:
        root = _vault()
        out: dict[str, tuple[Any, float | None]] = {}
        if not root.is_dir():
            return out
        for p in root.rglob("*"):
            rel = p.relative_to(root)
            if any(part.startswith(".") for part in rel.parts) or p.suffix.lower() not in NOTE_EXT or not p.is_file():
                continue
            if not self._wants(rel.as_posix()):
                continue
            try:
                st = p.stat()
                if st.st_size > MAX_NOTE:
                    continue
                text = p.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            out[rel.as_posix()] = ({"text": text}, st.st_mtime)
        return out

    def _wants(self, key: str) -> bool:
        return key.lower() != ME_NOTE.lower()  # the Me note rides with memories

    def _safe(self, key: str) -> Path:
        if not self._wants(key):
            raise ValueError("not this kind's note")
        root = _vault().resolve()
        t = (root / key).resolve()
        if not t.is_relative_to(root) or t.suffix.lower() not in NOTE_EXT or any(x.startswith(".") for x in Path(key).parts):
            raise ValueError("note path outside the vault")
        return t

    def apply(self, c: Ctx, key: str, value: Any) -> None:
        self._safe(key)
        text = value.get("text")
        if not isinstance(text, str):
            raise ValueError("note text missing")
        _je().save_vault_note(c.conn, key, text)

    def keep_copy(self, c: Ctx, key: str, text: str) -> str:
        if _is_template(text):
            return ""  # an untouched starter note isn't worth a copy
        p = Path(key)
        stamp = dt.datetime.now().strftime("%Y-%m-%d %H%M")
        who = "".join(ch for ch in c.name if ch.isalnum() or ch in " -_")[:24] or "this PC"
        rel = (p.parent / f"{p.stem} (conflict {who} {stamp}){p.suffix}").as_posix()
        _je().save_vault_note(c.conn, rel, text)
        return rel

    def delete(self, c: Ctx, key: str) -> None:
        t = self._safe(key)
        if not t.is_file():
            return
        # Move to a trash folder outside the vault instead of deleting: a synced delete can still be undone.
        trash = db.ROOT_DIR / "sync_trash" / dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        dst = trash / key
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.replace(t, dst)
        r = c.conn.execute("SELECT id FROM vault_docs WHERE rel_path = ? AND folder_label = 'vault'", (key,)).fetchone()
        if r:
            _je().delete_vault_doc(c.conn, r["id"])
            c.conn.commit()


ME_NOTE = "Me.md"


def _is_template(text: str) -> bool:
    try:
        import atelier_me

        return " ".join(text.split()) == " ".join(atelier_me.TEMPLATE.split())
    except Exception:
        return False


class MeNote(Notes):
    """About me: the Me note the brain always reads. Syncs with memories, never deleted by a sync."""
    name, toggle, deletes = "me", "memories", False

    def _wants(self, key: str) -> bool:
        return key.lower() == ME_NOTE.lower()

    def scan(self, c: Ctx) -> dict[str, tuple[Any, float | None]]:
        p = _vault() / ME_NOTE
        try:
            mt, text = p.stat().st_mtime, p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return {}
        return {ME_NOTE: ({"text": text}, 0.0 if _is_template(text) else mt)}  # the starter note never beats a real one


# --- flashcards and their review history --------------------------------------
_CARD_FIELDS = ("kind", "front", "back", "page", "ease", "interval", "reps", "lapses", "due", "last_review", "status",
                "created_at", "fsrs_s", "fsrs_d", "fsrs_state")


class Cards(Kind):
    name, toggle = "cards", "study"

    def _key(self, c: Ctx, r: Any) -> str:
        return f"src:{r['source_key']}" if r["source_key"] else _gid(c.conn, self.name, r["id"])

    def find(self, c: Ctx, key: str) -> int | None:
        if key.startswith("src:"):
            r = c.conn.execute("SELECT id FROM study_cards WHERE source_key = ?", (key[4:],)).fetchone()
            return int(r[0]) if r else None
        lid = _local_id(c.conn, self.name, key)
        if lid is not None and c.conn.execute("SELECT 1 FROM study_cards WHERE id = ?", (lid,)).fetchone():
            return lid
        return None

    def scan(self, c: Ctx) -> dict[str, tuple[Any, float | None]]:
        if not _table(c.conn, "study_cards"):
            return {}
        cols = _cols(c.conn, "study_cards")
        pk = c.pkeys()
        out = {}
        for r in c.conn.execute("SELECT * FROM study_cards ORDER BY id").fetchall():
            v = {f: r[f] for f in _CARD_FIELDS if f in cols}
            v["paper"] = pk.get(r["paper_id"]) if r["paper_id"] else None
            hint = max(_iso_ts(r["last_review"]) or 0.0, _iso_ts(r["created_at"]) or 0.0) or None
            out[self._key(c, r)] = (v, hint)
        c.conn.commit()
        return out

    def apply(self, c: Ctx, key: str, value: Any) -> None:
        if not _table(c.conn, "study_cards"):
            import atelier_study

            atelier_study.ensure(c.conn)
        cols = _cols(c.conn, "study_cards")
        v = {f: value.get(f) for f in _CARD_FIELDS if f in cols and f in value}
        v["paper_id"] = c.pid(value.get("paper"))
        v.setdefault("due", db._now_iso())
        v.setdefault("created_at", db._now_iso())
        lid = self.find(c, key)
        if lid is None:
            if key.startswith("src:"):
                v["source_key"] = key[4:]
            names = list(v)
            cur = c.conn.execute(f"INSERT INTO study_cards ({','.join(names)}) VALUES ({','.join('?' * len(names))})",
                                 [v[n] for n in names])
            if not key.startswith("src:"):
                _map(c.conn, self.name, int(cur.lastrowid), key)
        else:
            c.conn.execute(f"UPDATE study_cards SET {', '.join(f'{n} = ?' for n in v)} WHERE id = ?", [*v.values(), lid])
        c.conn.commit()

    def delete(self, c: Ctx, key: str) -> None:
        lid = self.find(c, key)
        if lid is not None:
            c.conn.execute("DELETE FROM study_cards WHERE id = ?", (lid,))
            c.conn.commit()


class Reviews(Kind):
    name, toggle, deletes = "reviews", "study", False
    _F = ("ts", "day", "rating", "elapsed_days", "stability", "difficulty", "retrievability", "interval", "state")

    def scan(self, c: Ctx) -> dict[str, tuple[Any, float | None]]:
        if not _table(c.conn, "study_review_log") or not _table(c.conn, "study_cards"):
            return {}
        cards = {r["id"]: r for r in c.conn.execute("SELECT id, source_key FROM study_cards")}
        out = {}
        for r in c.conn.execute("SELECT * FROM study_review_log ORDER BY id").fetchall():
            cr = cards.get(r["card_id"])
            if cr is None:
                continue
            ck = CARDS._key(c, cr)
            v = {f: r[f] for f in self._F}
            v["card"] = ck
            out[hashlib.sha1(f"{ck}|{r['ts']}|{r['rating']}".encode()).hexdigest()[:24]] = (v, _iso_ts(r["ts"]))
        c.conn.commit()
        return out

    def apply(self, c: Ctx, key: str, value: Any) -> None:
        if not _table(c.conn, "study_review_log"):
            import atelier_fsrs

            atelier_fsrs.ensure(c.conn)
        cid = CARDS.find(c, str(value.get("card") or ""))
        if cid is None:
            raise LookupError("card not here yet")
        c.conn.execute(f"INSERT INTO study_review_log (card_id, {', '.join(self._F)}) VALUES (?{', ?' * len(self._F)})",
                       (cid, *[value.get(f) for f in self._F]))
        c.conn.commit()


# --- courses (shelves and exam dates) -----------------------------------------
class Courses(Kind):
    name, toggle = "courses", "courses"
    _F = ("name", "code", "term", "color", "subtopics", "keywords", "exam_date", "archived")

    def scan(self, c: Ctx) -> dict[str, tuple[Any, float | None]]:
        if not _table(c.conn, "course_shelves"):
            return {}
        pk = c.pkeys()
        out = {}
        for r in c.conn.execute("SELECT * FROM course_shelves ORDER BY id").fetchall():
            v = {f: r[f] for f in self._F}
            works = []
            if _table(c.conn, "course_works"):
                for w in c.conn.execute("SELECT * FROM course_works WHERE course_id = ?", (r["id"],)):
                    if w["paper_id"] in pk:
                        works.append([pk[w["paper_id"]], w["chapters"], w["role"]])
            v["works"] = sorted(works)
            out[r["slug"]] = (v, _iso_ts(r["created_at"]))
        return out

    def apply(self, c: Ctx, key: str, value: Any) -> None:
        import atelier_courses

        atelier_courses.ensure(c.conn)
        v = [value.get(f) for f in self._F]
        v[-1] = int(bool(v[-1]))
        for i in (0, 1, 2, 3, 6):
            v[i] = str(v[i] or "")
        for i in (4, 5):
            v[i] = v[i] if isinstance(v[i], str) else json.dumps(v[i] or [])
        c.conn.execute(
            f"INSERT INTO course_shelves (slug, {', '.join(self._F)}, created_at) VALUES (?{', ?' * len(self._F)}, ?) "
            f"ON CONFLICT(slug) DO UPDATE SET {', '.join(f'{f} = excluded.{f}' for f in self._F)}",
            (key, *v, db._now_iso()))
        cid = c.conn.execute("SELECT id FROM course_shelves WHERE slug = ?", (key,)).fetchone()[0]
        for w in value.get("works") or []:  # works only ever add; a paper missing here is left for later
            pid = c.pid(w[0]) if isinstance(w, list) and w else None
            if pid is not None:
                c.conn.execute("INSERT OR IGNORE INTO course_works (course_id, paper_id, chapters, role, added_at) VALUES (?, ?, ?, ?, ?)",
                               (cid, pid, str(w[1] or ""), str(w[2] or "textbook"), db._now_iso()))
        c.conn.commit()

    def delete(self, c: Ctx, key: str) -> None:
        if _table(c.conn, "course_shelves"):
            c.conn.execute("DELETE FROM course_shelves WHERE slug = ?", (key,))
            c.conn.commit()


# --- reading trail --------------------------------------------------------------
class Trail(Kind):
    name, toggle, deletes = "trail", "trail", False
    _F = ("ts", "day", "page", "first_page", "seconds", "source")

    def scan(self, c: Ctx) -> dict[str, tuple[Any, float | None]]:
        if not _table(c.conn, "reading_trail"):
            return {}
        pk = c.pkeys()
        out = {}
        for r in c.conn.execute("SELECT * FROM reading_trail ORDER BY id").fetchall():
            p = pk.get(r["paper_id"])
            if not p:
                continue
            v = {f: r[f] for f in self._F}
            v["paper"] = p
            out[hashlib.sha1(f"{p}|{r['ts']}|{r['page']}".encode()).hexdigest()[:24]] = (v, _iso_ts(r["ts"]))
        return out

    def apply(self, c: Ctx, key: str, value: Any) -> None:
        pid = c.pid(value.get("paper"))
        if pid is None:
            raise LookupError("paper not here")
        if not _table(c.conn, "reading_trail"):
            import atelier_reader

            atelier_reader.ensure(c.conn)
        c.conn.execute(f"INSERT INTO reading_trail (paper_id, {', '.join(self._F)}) VALUES (?{', ?' * len(self._F)})",
                       (pid, *[value.get(f) for f in self._F]))
        c.conn.commit()


# --- library metadata and annotations (never PDFs) -------------------------------
class Library(Kind):
    name, toggle, deletes = "library", "library", False
    _META = ("title", "arxiv_id", "doi", "published_date", "year", "primary_category", "domain", "subtopic",
             "resource_type", "abstract", "key_takeaway", "abs_url", "pdf_url")

    def scan(self, c: Ctx) -> dict[str, tuple[Any, float | None]]:
        tags: dict[int, list[str]] = {}
        for r in c.conn.execute("SELECT pt.paper_id, t.name FROM paper_tags pt JOIN tags t ON t.id = pt.tag_id ORDER BY t.name"):
            tags.setdefault(r[0], []).append(r[1])
        out = {}
        for r in c.conn.execute("SELECT * FROM papers ORDER BY id").fetchall():
            try:
                authors = json.loads(r["authors_json"] or "[]")
            except ValueError:
                authors = []
            v = {"user": {"reading_status": r["reading_status"], "rating": r["rating"], "notes": r["notes"] or "",
                          "tags": tags.get(r["id"], [])},
                 "meta": {**{f: r[f] for f in self._META}, "authors": authors}}
            out[_pkey(r)] = (v, _iso_ts(r["updated_at"]))
        return out

    def apply(self, c: Ctx, key: str, value: Any) -> None:
        pid = c.pid(key)
        if pid is None:
            meta = dict(value.get("meta") or {})
            if not meta.get("title"):
                raise ValueError("paper without a title")
            meta["pdf_downloaded"] = False
            meta["local_pdf_path"] = ""
            pid = db.upsert_paper(c.conn, meta)
            c.conn.commit()
            c._pk = None
        u = value.get("user") or {}
        st = u.get("reading_status") if u.get("reading_status") in ("unread", "reading", "read", "favorite") else "unread"
        rating = u.get("rating") if isinstance(u.get("rating"), int) and 1 <= u["rating"] <= 5 else None
        db.update_paper_user_fields(c.conn, pid, reading_status=st, rating=rating, notes=str(u.get("notes") or ""),
                                    tags=[str(t) for t in (u.get("tags") or [])])


CARDS = Cards()
KINDS: list[Kind] = [Settings(), Voice(), Library(), Courses(), CARDS, Reviews(), Trail(), Memories(), MeNote(), Reminders(), Notes()]
BY_NAME = {k.name: k for k in KINDS}
_ORDER = {k.name: i for i, k in enumerate(KINDS)}


def _enabled_kinds(cfg: dict[str, Any]) -> list[Kind]:
    return [k for k in KINDS if cfg["kinds"].get(k.toggle, True)]


# ---------------------------------------------------------------------------
# Change detection and merge
# ---------------------------------------------------------------------------
def _row_item(r: Any) -> dict[str, Any]:
    return {"kind": r["kind"], "key": r["key"], "hash": r["hash"], "ts": r["ts"], "dev": r["dev"],
            "deleted": bool(r["deleted"]), "value": None if r["deleted"] or r["value"] is None else json.loads(r["value"])}


def refresh(conn: sqlite3.Connection, cfg: dict[str, Any] | None = None) -> dict[str, int]:
    """Record local changes since the last look (new/changed items, tombstones for deletes)."""
    cfg = cfg or load()
    me = cfg["device_id"]
    stats = {"changed": 0, "deleted": 0}
    with _LOCK:
        c = Ctx(conn, me, cfg["device_name"])
        for k in _enabled_kinds(cfg):
            try:
                cur = k.scan(c)
            except Exception as exc:
                log(conn, f"couldn't read {k.name}: {exc}")
                continue
            prev = {r["key"]: r for r in conn.execute("SELECT * FROM sync_items WHERE kind = ?", (k.name,))}
            now = _now()
            for key, (val, hint) in cur.items():
                h = _hash(val)
                p = prev.get(key)
                if p is not None and not p["deleted"] and p["hash"] == h:
                    continue
                hint = min(hint, now) if hint is not None and math.isfinite(hint) else None
                if p is None:
                    ts = hint if hint is not None else 0.0  # first look, age unknown: oldest, so it never overrides
                elif hint and hint > p["ts"]:
                    ts = hint
                else:
                    ts = max(now, p["ts"] + 0.001)
                conn.execute("INSERT OR REPLACE INTO sync_items (kind, key, hash, ts, dev, deleted, value, seq, src) "
                             "VALUES (?, ?, ?, ?, ?, 0, ?, ?, '')", (k.name, key, h, ts, me, _cjson(val), _next_seq(conn)))
                stats["changed"] += 1
            for key, p in prev.items():
                if key in cur or p["deleted"]:
                    continue
                if not k.deletes:
                    conn.execute("DELETE FROM sync_items WHERE kind = ? AND key = ?", (k.name, key))
                    continue
                conn.execute("UPDATE sync_items SET deleted = 1, value = NULL, hash = '', ts = ?, dev = ?, seq = ?, src = '' "
                             "WHERE kind = ? AND key = ?", (max(now, p["ts"] + 0.001), me, _next_seq(conn), k.name, key))
                stats["deleted"] += 1
            conn.commit()
        cut = _now() - TOMB_DAYS * 86400
        conn.execute("DELETE FROM sync_items WHERE deleted = 1 AND ts < ?", (cut,))
        conn.commit()
    return stats


def _valid(it: Any) -> bool:
    if not isinstance(it, dict) or it.get("kind") not in BY_NAME:
        return False
    k, d, ts = it.get("key"), it.get("dev"), it.get("ts")
    if not isinstance(k, str) or not 0 < len(k) <= 512 or not isinstance(d, str) or not 0 < len(d) <= 64:
        return False
    if not isinstance(ts, (int, float)) or not math.isfinite(ts):
        return False
    if not it.get("deleted") and not isinstance(it.get("value"), (dict, list, str, int, float, bool)) and it.get("value") is not None:
        return False
    return True


def merge(conn: sqlite3.Connection, items: list[dict[str, Any]], *, src: str, unseen_after: int,
          cfg: dict[str, Any] | None = None) -> dict[str, int]:
    """Apply remote items where they are newer. unseen_after: local seqs above it are changes the sender hasn't seen."""
    cfg = cfg or load()
    me = cfg["device_id"]
    on = {k.name for k in _enabled_kinds(cfg)}
    stats = {"applied": 0, "skipped": 0, "failed": 0, "conflicts": 0}
    good = [it for it in items if _valid(it)]
    stats["skipped"] += len(items) - len(good)
    good.sort(key=lambda it: (_ORDER[it["kind"]], it["ts"]))
    done: dict[str, list[str]] = {}
    with _LOCK:
        c = Ctx(conn, me, cfg["device_name"])
        for it in good:
            k = BY_NAME[it["kind"]]
            if k.name not in on:
                stats["skipped"] += 1
                continue
            ts = min(float(it["ts"]), _now() + 1.0)  # a clock far ahead can't win forever
            dead = bool(it.get("deleted"))
            val = None if dead else it.get("value")
            if not dead and len(_cjson(val)) > MAX_NOTE + 4096:
                stats["skipped"] += 1
                continue
            loc = conn.execute("SELECT * FROM sync_items WHERE kind = ? AND key = ?", (k.name, it["key"])).fetchone()
            if loc is not None and (loc["ts"], loc["dev"]) >= (ts, it["dev"]):
                stats["skipped"] += 1
                continue
            if dead and not k.deletes:
                stats["skipped"] += 1
                continue
            h = "" if dead else _hash(val)
            if loc is not None and not dead and not loc["deleted"] and loc["hash"] == h:
                conn.execute("UPDATE sync_items SET ts = ?, dev = ? WHERE kind = ? AND key = ?", (ts, it["dev"], k.name, it["key"]))
                conn.commit()
                stats["skipped"] += 1
                continue
            try:
                if (k.conflict_copy and loc is not None and not loc["deleted"] and loc["dev"] == me
                        and loc["seq"] > unseen_after and loc["value"]):
                    old = json.loads(loc["value"])
                    if isinstance(old, dict) and isinstance(old.get("text"), str):
                        rel = k.keep_copy(c, it["key"], old["text"])
                        if rel:
                            stats["conflicts"] += 1
                            log(conn, f"both PCs changed {it['key']}; kept this PC's version as {rel}")
                if dead:
                    k.delete(c, it["key"])
                else:
                    k.apply(c, it["key"], val)
            except Exception as exc:
                conn.rollback()
                stats["failed"] += 1
                log(conn, f"couldn't apply {k.name} {it['key'][:60]}: {exc}")
                continue
            conn.execute("INSERT OR REPLACE INTO sync_items (kind, key, hash, ts, dev, deleted, value, seq, src) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (k.name, it["key"], h, ts, it["dev"], int(dead), None if dead else _cjson(val), _next_seq(conn), src))
            conn.commit()
            stats["applied"] += 1
            if not dead:
                done.setdefault(k.name, []).append(it["key"])
        # Record what the store actually holds now (stores normalise values), so the next look sees no change
        # and the two PCs never bounce a value back and forth.
        for name, keys in done.items():
            try:
                c._pk = None
                cur = BY_NAME[name].scan(c)
            except Exception:
                continue
            for key in keys:
                if key in cur:
                    v = cur[key][0]
                    conn.execute("UPDATE sync_items SET hash = ?, value = ? WHERE kind = ? AND key = ? AND deleted = 0",
                                 (_hash(v), _cjson(v), name, key))
            conn.commit()
    return stats


def outgoing(conn: sqlite3.Connection, after: int, not_src: str, cfg: dict[str, Any] | None = None,
             limit: int = BATCH) -> tuple[list[dict[str, Any]], int, bool]:
    """Items changed after `after` that didn't come from `not_src`. Returns (items, cursor to store, more)."""
    cfg = cfg or load()
    names = [k.name for k in _enabled_kinds(cfg)]
    with _LOCK:
        top = _seq_now(conn)
        rows = conn.execute(f"SELECT * FROM sync_items WHERE seq > ? AND seq <= ? AND src != ? AND kind IN ({','.join('?' * len(names))}) "
                            "ORDER BY seq LIMIT ?", (after, top, not_src, *names, limit + 1)).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    return [_row_item(r) for r in rows], (rows[-1]["seq"] if more else top), more


# ---------------------------------------------------------------------------
# Signing
# ---------------------------------------------------------------------------
def _sig(secret: str, *parts: str) -> str:
    return hmac.new(bytes.fromhex(secret), "\n".join(parts).encode("utf-8"), hashlib.sha256).hexdigest()


def _bh(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def sign_request(dev: str, secret: str, method: str, path: str, body: bytes, now: float | None = None) -> dict[str, str]:
    t = str(int(now if now is not None else _now()))
    n = secrets.token_hex(12)
    return {"X-Sync-Device": dev, "X-Sync-Time": t, "X-Sync-Nonce": n,
            "X-Sync-Sig": _sig(secret, method, path, t, n, _bh(body))}


def verify_request(ip: str, method: str, path: str, headers: Any, body: bytes) -> tuple[int, str, str]:
    """Returns (status, error, device id). 200 means the request is from a paired device on the LAN."""
    if not is_private(ip):
        return 403, "Sync only answers private LAN addresses", ""
    dev = str(headers.get("X-Sync-Device") or "")
    t, n, sig = headers.get("X-Sync-Time") or "", headers.get("X-Sync-Nonce") or "", headers.get("X-Sync-Sig") or ""
    now = _now()
    with _LOCK:
        f = [x for x in _STATE["fails"].get(ip, []) if now - x < 300]
        _STATE["fails"][ip] = f
        if len(f) >= 10:
            return 429, "Too many failed attempts; try again later", ""
    secret = _get_secret(dev) if dev and len(dev) <= 64 else ""

    def fail(code: int, msg: str) -> tuple[int, str, str]:
        with _LOCK:
            _STATE["fails"].setdefault(ip, []).append(now)
        return code, msg, ""

    if not secret or not sig or not n or len(n) > 64:
        return fail(401, "This device isn't paired")
    try:
        tt = int(t)
    except ValueError:
        return fail(401, "Bad request time")
    if not hmac.compare_digest(sig, _sig(secret, method, path, t, n, _bh(body))):
        return fail(401, "Signature didn't match; pair again")
    if abs(now - tt) > SKEW:
        return 401, f"The two clocks differ by {abs(now - tt) / 60:.0f} min; set both to the right time", ""
    with _LOCK:
        seen = _STATE["nonces"]
        for k in [k for k, v in seen.items() if now - v > 2 * SKEW]:
            seen.pop(k, None)
        if (dev, n) in seen:
            return 401, "Replayed request", ""
        seen[(dev, n)] = now
    return 200, "", dev


# ---------------------------------------------------------------------------
# Pairing: the hub shows a short code; the laptop proves it knows it during a key exchange
# ---------------------------------------------------------------------------
def _int_bytes(x: int) -> bytes:
    return x.to_bytes(256, "big")


def open_pairing() -> dict[str, Any]:
    cfg = load()
    if cfg["role"] != "hub":
        raise ValueError("Only the hub shows a pairing code.")
    code = f"{secrets.randbelow(10 ** 6):06d}"
    with _LOCK:
        _STATE["pair"] = {"code": code, "until": _now() + PAIR_TTL, "tries": 0}
    return {"code": code, "expires_in": int(PAIR_TTL)}


def _pair_proof(code: str, label: str, *parts: str) -> str:
    return hmac.new(code.encode(), "\n".join((label, *parts)).encode(), hashlib.sha256).hexdigest()


def _derive(shared: int, code: str, a_hex: str, b_hex: str) -> str:
    k = hashlib.sha256(_int_bytes(shared)).digest()
    return hmac.new(k, f"atelier-sync|{a_hex}|{b_hex}|{code}".encode(), hashlib.sha256).hexdigest()


def _pub(x_hex: Any) -> int:
    try:
        v = int(str(x_hex), 16)
    except ValueError as e:
        raise ValueError("bad key") from e
    if not 1 < v < _P - 1:
        raise ValueError("bad key")
    return v


def handle_pair(ip: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Hub side of pairing."""
    if not is_private(ip):
        return 403, {"error": "Sync only answers private LAN addresses"}
    cfg = load()
    if not cfg["enabled"] or cfg["role"] != "hub":
        return 403, {"error": "Sync is off on the hub"}
    with _LOCK:
        p = _STATE["pair"]
        if not p or _now() > p["until"]:
            _STATE["pair"] = None
            return 403, {"error": "No pairing code is open on the hub; press Pair there first"}
    dev, name = str(body.get("device_id") or ""), " ".join(str(body.get("name") or "").split())[:40]
    nonce, a_hex = str(body.get("nonce") or ""), str(body.get("A") or "")
    if not (8 <= len(dev) <= 64 and dev.isalnum()) or not 16 <= len(nonce) <= 64 or dev == cfg["device_id"]:
        return 400, {"error": "Bad pairing request"}
    try:
        a = _pub(a_hex)
    except ValueError:
        return 400, {"error": "Bad pairing request"}
    want = _pair_proof(p["code"], "client", a_hex, nonce, dev)
    if not hmac.compare_digest(want, str(body.get("proof") or "")):
        with _LOCK:
            p["tries"] += 1
            if p["tries"] >= PAIR_TRIES:
                _STATE["pair"] = None
        return 403, {"error": "Wrong code"}
    with _LOCK:
        _STATE["pair"] = None  # single use
    b = secrets.randbits(256) | 1
    b_hex = format(pow(_G, b, _P), "x")
    secret = _derive(pow(a, b, _P), p["code"], a_hex, b_hex)
    with _CFG_LOCK:
        d = _peers()
        d["peers"][dev] = {"name": name or "Laptop", "role": "client", "paired_at": _now(), "ip": ip,
                           "version": str(body.get("version") or "")[:20]}
        _write_peers(d)
    _put_secret(dev, secret)
    with _conn() as conn:
        log(conn, f"paired with {name or dev[:8]}")
    return 200, {"device_id": cfg["device_id"], "name": cfg["device_name"], "B": b_hex, "version": _version(),
                 "proof": _pair_proof(p["code"], "hub", a_hex, b_hex, nonce, cfg["device_id"])}


def _opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def normalize_hub(addr: str, port: int = DEFAULT_PORT) -> str:
    a = (addr or "").strip()
    if not a:
        raise ValueError("Enter the hub's address, like 192.168.1.20.")
    if "://" not in a:
        a = "http://" + a
    u = urllib.parse.urlsplit(a)
    if u.scheme != "http" or not u.hostname or u.username or u.password or (u.path not in ("", "/")) or u.query:
        raise ValueError("Enter the hub's address, like 192.168.1.20 or 192.168.1.20:8766.")
    host = u.hostname
    try:
        ip = str(ipaddress.ip_address(host))
    except ValueError:
        try:
            ip = socket.getaddrinfo(host, None, socket.AF_INET)[0][4][0]
        except OSError as e:
            raise ValueError(f"Couldn't find {host} on the network.") from e
    if not is_private(ip):
        raise ValueError("The hub must be on your home network (a private address).")
    return f"http://{ip}:{u.port or port}"


def pair(addr: str, code: str) -> dict[str, Any]:
    """Client side: pair with the hub at `addr` using the code it shows."""
    cfg = load()
    code = "".join(ch for ch in str(code) if ch.isdigit())
    if len(code) != 6:
        raise ValueError("The code is the 6 digits shown on the hub.")
    url = normalize_hub(addr, cfg["port"])
    a = secrets.randbits(256) | 1
    a_hex = format(pow(_G, a, _P), "x")
    nonce = secrets.token_hex(16)
    body = {"device_id": cfg["device_id"], "name": cfg["device_name"], "A": a_hex, "nonce": nonce, "version": _version(),
            "proof": _pair_proof(code, "client", a_hex, nonce, cfg["device_id"])}
    req = urllib.request.Request(url + "/sync/pair", data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with _opener().open(req, timeout=15) as r:
            res = json.loads(r.read(1 << 20).decode())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read(4096).decode()).get("error")
        except Exception:
            msg = ""
        raise ValueError(msg or f"The hub said no ({e.code}).") from e
    except (OSError, ValueError) as e:
        raise ValueError(f"Couldn't reach the hub at {url}: {e}") from e
    hub_id, b_hex = str(res.get("device_id") or ""), str(res.get("B") or "")
    b = _pub(b_hex)
    if not hmac.compare_digest(_pair_proof(code, "hub", a_hex, b_hex, nonce, hub_id), str(res.get("proof") or "")):
        raise ValueError("The hub's answer didn't check out; pairing stopped.")
    if not (8 <= len(hub_id) <= 64 and hub_id.isalnum()):
        raise ValueError("Bad answer from the hub.")
    secret = _derive(pow(b, a, _P), code, a_hex, b_hex)
    with _CFG_LOCK:
        d = _peers()
        for k in [k for k, v in d["peers"].items() if v.get("role") == "hub"]:
            d["peers"].pop(k)
        d["peers"][hub_id] = {"name": str(res.get("name") or "Desktop")[:40], "role": "hub", "url": url, "paired_at": _now(),
                              "version": str(res.get("version") or "")[:20], "sent_seq": 0, "recv_seq": 0}
        _write_peers(d)
    _put_secret(hub_id, secret)
    save({"role": "client", "enabled": True})
    with _conn() as conn:
        log(conn, f"paired with hub {res.get('name') or hub_id[:8]}")
    kick()
    return {"ok": True, "hub": {"device_id": hub_id, "name": res.get("name"), "url": url}}


# ---------------------------------------------------------------------------
# Presence, model, device info
# ---------------------------------------------------------------------------
def note_presence(now: float | None = None) -> None:
    _STATE["last_present"] = now or _now()


def _poll_presence() -> None:
    try:
        import atelier_scheduler

        if atelier_scheduler._present():
            note_presence()
    except Exception:
        pass


def _model(refresh: bool = False) -> str:
    if refresh or not _STATE["model"]:
        try:
            b = _brain()
            s = b._raw_settings()
            prov = s.get("brain_provider") or "local"
            if prov == "local":
                m = s.get("local_model") or ""
                if not m and refresh:
                    m = b.configured_local_model()
                _STATE["model"] = m or "auto"
            else:
                _STATE["model"] = f"{prov}: {s.get(prov + '_model') or 'default'}"
        except Exception:
            _STATE["model"] = _STATE["model"] or "?"
        _STATE["model_at"] = _now()
    return _STATE["model"]


def device_info(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = cfg or load()
    return {"device_id": cfg["device_id"], "name": cfg["device_name"], "role": cfg["role"], "version": _version(),
            "model": _model(), "last_present": _STATE["last_present"], "time": _now(),
            "kinds": sorted(k for k, on in cfg["kinds"].items() if on)}


def _peer_from(info: Any, ip: str = "") -> dict[str, Any]:
    info = info if isinstance(info, dict) else {}
    out = {"last_seen": _now(), "name": str(info.get("name") or "")[:40], "version": str(info.get("version") or "")[:20],
           "model": str(info.get("model") or "")[:80]}
    try:
        lp = float(info.get("last_present") or 0)
        out["last_present"] = lp if math.isfinite(lp) else 0.0
    except (TypeError, ValueError):
        out["last_present"] = 0.0
    if ip:
        out["ip"] = ip
    return {k: v for k, v in out.items() if v != "" or k == "ip"}


def fire_here(due_ts: float, now: float | None = None) -> bool:
    """Should a due reminder fire on this PC? Yes unless another paired PC saw the user more recently."""
    now = now or _now()
    cfg = load()
    if not cfg["enabled"]:
        return True
    if now - due_ts > FIRE_GRACE:
        return True  # nobody fired it in time: better late here than never
    mine = _STATE["last_present"]
    for p in _peers()["peers"].values():
        if now - float(p.get("last_seen") or 0) > PEER_FRESH:
            continue
        theirs = float(p.get("last_present") or 0)
        if theirs > mine + 5 or (abs(theirs - mine) <= 5 and p.get("role") == "hub"):
            return False
    return True


def reminder_owner() -> str:
    cfg = load()
    if not cfg["enabled"] or not _peers()["peers"]:
        return "this PC"
    return "this PC" if fire_here(_now()) else "the other PC"


# ---------------------------------------------------------------------------
# Exchange (hub answers; laptop asks)
# ---------------------------------------------------------------------------
def handle_exchange(dev: str, ip: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    cfg = load()
    if not cfg["enabled"] or cfg["role"] != "hub":
        return 403, {"error": "Sync is off on the hub"}
    items = body.get("items") if isinstance(body.get("items"), list) else []
    try:
        since = max(0, int(body.get("since") or 0))
    except (TypeError, ValueError):
        since = 0
    with _conn() as conn:
        refresh(conn, cfg)
        st = merge(conn, items[: BATCH * 2], src=dev, unseen_after=since, cfg=cfg)
        out, upto, more = outgoing(conn, since, dev, cfg)
        if st["applied"] or st["failed"] or st["conflicts"]:
            log(conn, f"from {(body.get('device') or {}).get('name') or dev[:8]}: {st['applied']} in, {st['failed']} failed")
    _update_peer(dev, **_peer_from(body.get("device"), ip))
    return 200, {"device": device_info(cfg), "items": out, "upto": upto, "more": more, "merged": st}


def _signed_post(url: str, path: str, dev: str, secret: str, payload: dict[str, Any], timeout: float = 30) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    hdr = sign_request(dev, secret, "POST", path, body)
    req = urllib.request.Request(url + path, data=body, method="POST", headers={"Content-Type": "application/json", **hdr})
    try:
        with _opener().open(req, timeout=timeout) as r:
            raw = r.read(MAX_BODY + 1)
            rsig = r.headers.get("X-Sync-Sig") or ""
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read(4096).decode()).get("error")
        except Exception:
            msg = ""
        raise RuntimeError(msg or f"hub answered {e.code}") from e
    if len(raw) > MAX_BODY:
        raise RuntimeError("answer too large")
    if not hmac.compare_digest(rsig, _sig(secret, "resp", hdr["X-Sync-Nonce"], _bh(raw))):
        raise RuntimeError("the hub's answer wasn't signed with our key; pair again")
    return json.loads(raw.decode("utf-8"))


def sync_now(full: bool = False) -> dict[str, Any]:
    """Laptop side: push local changes and pull the hub's. Safe to call any time; offline just records the miss."""
    cfg = load()
    res: dict[str, Any] = {"ok": False, "at": _now(), "sent": 0, "received": 0, "applied": 0, "conflicts": 0}
    with _LOCK:
        if _STATE["busy"]:
            return {**res, "msg": "A sync is already running."}
        _STATE["busy"] = True
    try:
        if not cfg["enabled"]:
            res["msg"] = "Sync is off."
            return res
        hp = _hub_peer()
        if cfg["role"] == "hub" or hp is None:
            with _conn() as conn:
                refresh(conn, cfg)
            hub_role = cfg["role"] == "hub"
            res.update(ok=hub_role, msg="This is the hub; the laptop syncs with it." if hub_role else "Not paired with a hub yet.")
            return res
        hub_id, hub = hp
        secret = _get_secret(hub_id)
        if not secret:
            res["msg"] = "The pairing key is missing; pair again."
            return res
        sent_seq = 0 if full else int(hub.get("sent_seq") or 0)
        recv_seq = 0 if full else int(hub.get("recv_seq") or 0)
        with _conn() as conn:
            refresh(conn, cfg)
            for _ in range(50):
                out, new_sent, more_out = outgoing(conn, sent_seq, hub_id, cfg)
                ans = _signed_post(hub["url"], "/sync/exchange", cfg["device_id"], secret,
                                   {"device": device_info(cfg), "since": recv_seq, "items": out})
                items = ans.get("items") if isinstance(ans.get("items"), list) else []
                st = merge(conn, items, src=hub_id, unseen_after=sent_seq, cfg=cfg)
                sent_seq = new_sent
                try:
                    recv_seq = max(recv_seq, int(ans.get("upto") or 0))
                except (TypeError, ValueError):
                    pass
                res["sent"] += len(out)
                res["received"] += len(items)
                res["applied"] += st["applied"]
                res["conflicts"] += st["conflicts"]
                hk = (ans.get("device") or {}).get("kinds")
                if isinstance(hk, list) and hub.get("kinds") is not None and sorted(map(str, hk)) != hub.get("kinds"):
                    sent_seq = 0  # the hub switched a kind on: send it everything again (it skips what it has)
                    kick()
                _update_peer(hub_id, sent_seq=sent_seq, recv_seq=recv_seq, **_peer_from(ans.get("device")),
                             **({"kinds": sorted(map(str, hk))} if isinstance(hk, list) else {}))
                hub["kinds"] = sorted(map(str, hk)) if isinstance(hk, list) else hub.get("kinds")
                if not more_out and not ans.get("more"):
                    break
            res.update(ok=True, msg=f"Synced with {hub.get('name') or 'the hub'}: {res['sent']} sent, {res['applied']} updated here.")
            if res["applied"] or res["conflicts"]:
                log(conn, res["msg"])
        return res
    except Exception as exc:
        res["msg"] = f"Couldn't sync: {exc}. Working locally; it will catch up."
        try:
            with _conn() as conn:
                log(conn, res["msg"])
        except Exception:
            pass
        return res
    finally:
        with _LOCK:
            _STATE["busy"] = False
            _STATE["last"] = res


# ---------------------------------------------------------------------------
# Hub listener (only /sync/*) and LAN discovery
# ---------------------------------------------------------------------------
class SyncHandler(BaseHTTPRequestHandler):
    server_version = "AtelierSync/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def _send(self, status: int, payload: dict[str, Any], secret: str = "", nonce: str = "") -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if secret and nonce:
            self.send_header("X-Sync-Sig", _sig(secret, "resp", nonce, _bh(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass

    def do_GET(self) -> None:
        ip = self.client_address[0]
        if not is_private(ip):
            self._send(403, {"error": "Sync only answers private LAN addresses"})
            return
        if self.path == "/sync/hello":
            cfg = load()
            self._send(200, {"atelier_sync": 1, "name": cfg["device_name"], "role": cfg["role"], "enabled": cfg["enabled"]})
            return
        self._send(404, {"error": "Not found"})

    def do_POST(self) -> None:
        ip = self.client_address[0]
        if not is_private(ip):
            self.close_connection = True
            self._send(403, {"error": "Sync only answers private LAN addresses"})
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > MAX_BODY:
            self.close_connection = True
            self._send(413, {"error": "Too large"})
            return
        raw = self.rfile.read(n) if n else b""
        if self.path == "/sync/pair":
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except ValueError:
                self._send(400, {"error": "Invalid JSON"})
                return
            code, out = handle_pair(ip, body if isinstance(body, dict) else {})
            self._send(code, out)
            return
        if self.path != "/sync/exchange":
            self._send(404, {"error": "Not found"})
            return
        code, err, dev = verify_request(ip, "POST", self.path, self.headers, raw)
        if code != 200:
            self.close_connection = True
            self._send(code, {"error": err})
            return
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            body = {}
        try:
            code, out = handle_exchange(dev, ip, body if isinstance(body, dict) else {})
        except Exception as exc:
            code, out = 500, {"error": f"sync failed on the hub: {exc}"}
        self._send(code, out, _get_secret(dev), self.headers.get("X-Sync-Nonce") or "")


_DISCOVER = b"ATELIER-SYNC-DISCOVER/1"


def _udp_loop(sock: socket.socket) -> None:
    while True:
        try:
            data, addr = sock.recvfrom(256)
        except OSError:
            return
        if data != _DISCOVER or not is_private(addr[0]):
            continue
        cfg = load()
        if not cfg["enabled"] or cfg["role"] != "hub":
            continue
        msg = json.dumps({"atelier_sync": 1, "name": cfg["device_name"], "port": _SRV["port"], "version": _version()}).encode()
        try:
            sock.sendto(msg, addr)
        except OSError:
            pass


def listen(host: str = "0.0.0.0", port: int | None = None) -> str:
    """Start the hub's sync listener (and discovery). Returns host:port or raises OSError."""
    if _SRV["http"] is not None:
        return f"{host}:{_SRV['port']}"
    port = port or load()["port"]
    srv = ThreadingHTTPServer((host, port), SyncHandler)
    srv.daemon_threads = True
    _SRV.update(http=srv, port=srv.server_address[1])
    threading.Thread(target=srv.serve_forever, daemon=True, name="atelier-sync-hub").start()
    try:
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        u.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        u.bind((host, _SRV["port"]))
        _SRV["udp"] = u
        threading.Thread(target=_udp_loop, args=(u,), daemon=True, name="atelier-sync-find").start()
    except OSError:
        _SRV["udp"] = None
    return f"{host}:{_SRV['port']}"


def stop_listening() -> None:
    srv, u = _SRV["http"], _SRV["udp"]
    _SRV.update(http=None, udp=None, port=0)
    if u is not None:
        try:
            u.close()
        except OSError:
            pass
    if srv is not None:
        threading.Thread(target=lambda: (srv.shutdown(), srv.server_close()), daemon=True).start()


def discover(timeout: float = 1.5, port: int | None = None) -> list[dict[str, Any]]:
    """Ask the LAN for Atelier hubs (UDP broadcast). Returns [{name, url, version}]."""
    port = port or load()["port"]
    found: dict[str, dict[str, Any]] = {}
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.settimeout(0.3)
        targets = {"255.255.255.255"}
        try:
            import atelier_hub

            for ip in atelier_hub.lan_ips():
                targets.add(".".join(ip.split(".")[:3] + ["255"]))
        except Exception:
            pass
        for t in targets:
            try:
                s.sendto(_DISCOVER, (t, port))
            except OSError:
                pass
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                data, addr = s.recvfrom(1024)
            except socket.timeout:
                continue
            except OSError:
                break
            if not is_private(addr[0]):
                continue
            try:
                d = json.loads(data.decode())
            except ValueError:
                continue
            if d.get("atelier_sync") == 1:
                url = f"http://{addr[0]}:{int(d.get('port') or port)}"
                found[url] = {"name": str(d.get("name") or "")[:40], "url": url, "version": str(d.get("version") or "")[:20]}
    finally:
        s.close()
    return list(found.values())


def apply_config() -> dict[str, Any]:
    """Start or stop the hub listener to match settings."""
    cfg = load()
    out: dict[str, Any] = {"listening": ""}
    if cfg["enabled"] and cfg["role"] == "hub":
        if _SRV["http"] is not None and _SRV["port"] != cfg["port"]:
            stop_listening()
        try:
            out["listening"] = listen(port=cfg["port"])
        except OSError as exc:
            out["error"] = f"Couldn't open port {cfg['port']}: {exc}"
    else:
        stop_listening()
    return out


# ---------------------------------------------------------------------------
# Background: presence, local change detection, laptop sync timer; one-PC reminder firing
# ---------------------------------------------------------------------------
def kick() -> None:
    _STATE["soon"].set()


def _loop() -> None:
    last_local, last_sync, last_model, last_presence = 0.0, 0.0, 0.0, 0.0
    started = False
    while True:
        try:
            now = _now()
            if now - last_presence >= 15:
                last_presence = now
                _poll_presence()
            cfg = load()
            if cfg["enabled"]:
                if not started:
                    started = True
                    apply_config()
                if now - last_model >= 300:
                    last_model = now
                    _model(refresh=True)
                due = cfg["role"] == "client" and (now - last_sync >= cfg["interval"] or _STATE["soon"].is_set())
                if due:
                    _STATE["soon"].clear()
                    last_sync = last_local = now
                    sync_now()
                elif now - last_local >= 60:
                    last_local = now
                    with _conn() as conn:
                        refresh(conn, cfg)
        except Exception as exc:
            print(f"[sync] {exc}")
        _STATE["soon"].wait(5.0)


def _on_event(ev: dict[str, Any]) -> None:
    if ev.get("type") == "reminder":
        kick()  # a reminder fired here: tell the other PC soon


def install() -> None:
    """Hook the scheduler so a due reminder fires on one PC only, and start the background loop. Idempotent."""
    if _STATE["installed"]:
        return
    _STATE["installed"] = True
    try:
        import atelier_scheduler

        sch = atelier_scheduler.scheduler
        orig = sch._fire

        def _fire(conn: sqlite3.Connection, r: dict[str, Any], now: float, _orig: Callable = orig) -> None:
            if r.get("kind") == "reminder" and not fire_here(float(r.get("due_ts") or 0), now):
                return  # the other PC has the user; it fires there and the fired state syncs back
            return _orig(conn, r, now)

        sch._fire = _fire
        atelier_scheduler.hub.listen(_on_event)
    except Exception as exc:
        print(f"[sync] scheduler hook: {exc}")
    t = threading.Thread(target=_loop, daemon=True, name="atelier-sync")
    _STATE["thread"] = t
    t.start()


# ---------------------------------------------------------------------------
# Local API (loopback only; server.py checks that before calling)
# ---------------------------------------------------------------------------
def status() -> dict[str, Any]:
    cfg = load()
    me = device_info(cfg)
    ps = [{k: v for k, v in p.items() if k not in ("sent_seq", "recv_seq")} for p in peers()]
    with _LOCK:
        pair_open = _STATE["pair"] if _STATE["pair"] and _now() < _STATE["pair"]["until"] else None
        last = _STATE["last"]
    try:
        with _conn() as conn:
            lg = recent_log(conn, 12)
            if last is None:
                r = conn.execute("SELECT ts FROM sync_log ORDER BY id DESC LIMIT 1").fetchone()
                last = {"at": r[0], "msg": "", "ok": True} if r else None
    except sqlite3.Error:
        lg = []
    drift = [p["name"] for p in ps if p.get("version") and p["version"] != me["version"]]
    return {"enabled": cfg["enabled"], "role": cfg["role"], "device": me, "port": cfg["port"], "interval": cfg["interval"],
            "kinds": cfg["kinds"], "kind_labels": KIND_TOGGLES, "peers": ps, "last": last, "log": lg,
            "listening": f"{_SRV['port']}" if _SRV["http"] is not None else "",
            "pairing": {"code": pair_open["code"], "expires_in": int(pair_open["until"] - _now())} if pair_open else None,
            "reminders_fire_on": reminder_owner(), "version_drift": drift}


def api(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]] | None:
    body = body if isinstance(body, dict) else {}
    try:
        if method == "GET" and path == "/api/sync/status":
            return 200, status()
        if method == "GET" and path == "/api/sync/discover":
            return 200, {"hubs": discover()}
        if method != "POST":
            return None
        if path == "/api/sync/settings":
            save(body)
            r = apply_config()
            return 200, {**status(), **({"error": r["error"]} if r.get("error") else {})}
        if path == "/api/sync/pair/open":
            if not load()["enabled"]:
                save({"enabled": True})
            r = apply_config()
            if r.get("error"):
                return 400, {"error": r["error"]}
            return 200, open_pairing()
        if path == "/api/sync/pair":
            return 200, pair(str(body.get("hub") or ""), str(body.get("code") or ""))
        if path == "/api/sync/now":
            return 200, sync_now(full=bool(body.get("full")))
        if path == "/api/sync/forget":
            return 200, {"ok": forget(str(body.get("device_id") or ""))}
    except ValueError as exc:
        return 400, {"error": str(exc)}
    return None
