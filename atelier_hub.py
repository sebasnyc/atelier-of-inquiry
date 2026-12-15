"""A.T.E.L.I.E.R. hub: ask-before-update, LAN access with a bearer token, and their tools."""

from __future__ import annotations

import hmac
import ipaddress
import json
import os
import secrets
import socket
import threading
import time
from http.server import ThreadingHTTPServer
from typing import Any

import db

SETTINGS_PATH = db.ROOT_DIR / "hub_settings.json"
DEFAULTS: dict[str, Any] = {"auto_update": False, "hub_enabled": False, "hub_host": "0.0.0.0"}
KEYRING_SERVICE = "ATELIER"
COOKIE = "atelier_hub"
MAX_FAILS, FAIL_WINDOW = 8, 300.0

_LOCK = threading.Lock()
_TOK: dict[str, Any] = {"v": None}
_UPD: dict[str, Any] = {"last": None, "at": 0.0, "key": "", "notified": "", "busy": False}
_FAILS: dict[str, list[float]] = {}
_LAN: list[ThreadingHTTPServer] = []


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
def _read() -> dict[str, Any]:
    try:
        d = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(d: dict[str, Any]) -> None:
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(d, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, SETTINGS_PATH)


def load() -> dict[str, Any]:
    raw = _read()
    s = dict(DEFAULTS)
    s.update({k: raw[k] for k in DEFAULTS if k in raw})
    s["auto_update"] = bool(s["auto_update"])
    s["hub_enabled"] = bool(s["hub_enabled"])
    s["hub_host"] = str(s["hub_host"] or "0.0.0.0").strip()
    return s


def save(patch: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        raw = _read()
        for k in DEFAULTS:
            if k in patch:
                raw[k] = patch[k]
        if "hub_host" in raw:
            h = str(raw["hub_host"] or "").strip() or "0.0.0.0"
            try:
                ipaddress.IPv4Address(h)
            except ValueError:
                raise ValueError("hub_host must be an IPv4 address such as 0.0.0.0 or 192.168.1.20")
            raw["hub_host"] = h
        _write(raw)
    return load()


# ---------------------------------------------------------------------------
# Token (keyring when available, else the settings file)
# ---------------------------------------------------------------------------
def _keyring():
    try:
        import keyring

        keyring.get_keyring()
        return keyring
    except Exception:
        return None


def token() -> str:
    if _TOK["v"] is not None:
        return _TOK["v"]
    v = ""
    kr = _keyring()
    if kr is not None:
        try:
            v = kr.get_password(KEYRING_SERVICE, "hub_token") or ""
        except Exception:
            v = ""
    v = v or str(_read().get("hub_token") or "")
    _TOK["v"] = v
    return v


def _set_token(v: str) -> None:
    stored = False
    kr = _keyring()
    if kr is not None:
        try:
            kr.set_password(KEYRING_SERVICE, "hub_token", v)
            stored = True
        except Exception:
            pass
    with _LOCK:
        raw = _read()
        if stored:
            raw.pop("hub_token", None)
        else:
            raw["hub_token"] = v
        _write(raw)
    _TOK["v"] = v


def enable(on: bool, rotate: bool = False) -> dict[str, Any]:
    if on and (rotate or not token()):
        _set_token(secrets.token_urlsafe(24))
    save({"hub_enabled": bool(on)})
    _FAILS.clear()
    return load()


# ---------------------------------------------------------------------------
# Auth for non-loopback requests
# ---------------------------------------------------------------------------
def is_loopback(ip: str) -> bool:
    try:
        a = ipaddress.ip_address((ip or "").split("%")[0])
    except ValueError:
        return False
    if a.version == 6 and a.ipv4_mapped is not None:
        a = a.ipv4_mapped
    return a.is_loopback


def _cookie_tok(raw: str) -> str:
    for part in (raw or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE:
            return v.strip()
    return ""


def gate(ip: str, auth: str, cookie: str, qtok: str) -> tuple[int, str, bool]:
    """Check a LAN request. Returns (http status, error, set_cookie). 200 means allowed."""
    s = load()
    tok = token()
    if not s["hub_enabled"] or not tok:
        return 401, "Hub access is off on this desktop", False
    now = time.time()
    with _LOCK:
        f = [t for t in _FAILS.get(ip, []) if now - t < FAIL_WINDOW]
        _FAILS[ip] = f
        if len(f) >= MAX_FAILS:
            return 429, "Too many failed attempts; try again later", False
    a = (auth or "").strip()
    bearer = a[7:].strip() if a.lower().startswith("bearer ") else ""
    given = [(bearer, False), ((qtok or "").strip(), True), (_cookie_tok(cookie), False)]
    given = [(g, c) for g, c in given if g]
    if not given:
        return 401, "Token required", False
    for g, from_q in given:
        if hmac.compare_digest(g.encode("utf-8"), tok.encode("utf-8")):
            return 200, "", from_q
    with _LOCK:
        _FAILS.setdefault(ip, []).append(now)
        if len(_FAILS) > 4096:
            _FAILS.clear()
    return 401, "Invalid token", False


def set_cookie_header() -> str:
    return f"{COOKIE}={token()}; Path=/; HttpOnly; SameSite=Strict; Max-Age=31536000"


# ---------------------------------------------------------------------------
# LAN listeners and info
# ---------------------------------------------------------------------------
def lan_ips() -> list[str]:
    out: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.255.255.255", 1))
            out.append(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    try:
        for r in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            out.append(r[4][0])
    except OSError:
        pass
    seen: list[str] = []
    for ip in out:
        if ip not in seen and not is_loopback(ip) and not ip.startswith("169.254."):
            seen.append(ip)
    return seen


def bind_host(default: str = "127.0.0.1") -> str:
    s = load()
    if s["hub_enabled"] and (is_loopback(default) or default == "localhost"):
        return s["hub_host"]
    return default


def _wild(h: str) -> bool:
    return h in ("0.0.0.0", "::", "")


def lan_listening(bound: str) -> bool:
    return bool(_LAN) or not is_loopback(bound) and bound != "localhost"


def start_lan(handler: type, port: int, bound: str = "127.0.0.1") -> list[str]:
    """Add LAN listeners beside a loopback-bound server (runtime enable, or app.py). Returns addresses listened on."""
    if not load()["hub_enabled"] or lan_listening(bound):
        return [f"{h.server_address[0]}:{h.server_address[1]}" for h in _LAN]
    h0 = load()["hub_host"]
    hosts = lan_ips() if _wild(h0) else [h0]
    tried = [h0] if _wild(h0) else []
    for h in tried + hosts:
        try:
            srv = ThreadingHTTPServer((h, port), handler)
        except OSError:
            continue
        srv.daemon_threads = True
        _LAN.append(srv)
        threading.Thread(target=srv.serve_forever, daemon=True, name=f"atelier-hub-{h}").start()
        if _wild(h):
            break
    return [f"{h.server_address[0]}:{h.server_address[1]}" for h in _LAN]


def stop_lan() -> None:
    while _LAN:
        srv = _LAN.pop()
        threading.Thread(target=lambda s=srv: (s.shutdown(), s.server_close()), daemon=True).start()


def info(port: int, bound: str = "127.0.0.1") -> dict[str, Any]:
    s = load()
    tok = token() if s["hub_enabled"] else ""
    ips = lan_ips()
    listening = s["hub_enabled"] and lan_listening(bound)
    return {
        "enabled": s["hub_enabled"], "host": s["hub_host"], "port": port, "bound": bound,
        "listening_lan": listening, "extra_listeners": [f"{h.server_address[0]}:{h.server_address[1]}" for h in _LAN],
        "token": tok, "lan_ips": ips,
        "urls": [f"http://{ip}:{port}/orb?token={tok}" for ip in ips] if tok else [],
        "ollama_hint": [f"http://{ip}:11434" for ip in ips],
        "restart_needed": bool(s["hub_enabled"] and not listening),
    }


# ---------------------------------------------------------------------------
# Updates: ask before pulling
# ---------------------------------------------------------------------------
def _upd():
    import updater

    return updater


def _remote_key(r: dict[str, Any]) -> str:
    if r.get("latest_version"):
        return "v" + str(r["latest_version"])
    br = r.get("branch") or "main"
    try:
        p = _upd()._run_git(["rev-parse", f"origin/{br}"], timeout=4)
        if p.returncode == 0 and p.stdout.strip():
            return p.stdout.strip()[:12]
    except Exception:
        pass
    return f"{br}+{r.get('ahead', 0)}"


def _summ(r: dict[str, Any]) -> str:
    st = r.get("status")
    if st == "update_available":
        if r.get("latest_version"):
            return f"Version {r['latest_version']} is available (you have {r.get('app_version')})."
        n = int(r.get("ahead") or 0)
        return f"{n} new commit{'s' if n != 1 else ''} on {r.get('branch') or 'main'} ready to pull."
    if st == "updated":
        if r.get("old_commit"):
            return f"Updated {r['old_commit']} to {r.get('commit')}; restart Atelier to load it."
        return "Up to date (library knowledge refreshed)."
    return {
        "up_to_date": "Up to date.", "offline": "Couldn't reach the update server.",
        "no_git": "No git checkout here; updates come from releases.", "no_remote": "No git remote configured.",
        "dirty_skipped": "Update ready, but local uncommitted changes block it.", "pull_failed": "The pull failed.",
        "installer_launched": "The installer is running.", "error": "Update check failed.",
    }.get(str(st), str(st or "unknown"))


def check(notify: bool = True) -> dict[str, Any]:
    r = _upd().check_and_pull_update(apply=False, timeout=8)
    key = _remote_key(r) if r.get("status") == "update_available" else ""
    with _LOCK:
        _UPD.update(last=r, at=time.time(), key=key)
        fire = bool(notify and key and key != _UPD["notified"])
        if fire:
            _UPD["notified"] = key
    if fire:
        try:
            import atelier_scheduler as sched

            sched.publish("bubble", f"Update available: {_summ(r)} Say \"apply update\" or click to install.",
                          update={"key": key, "ahead": r.get("ahead", 0), "branch": r.get("branch"),
                                  "latest_version": r.get("latest_version")},
                          pending_actions=[pending(r)])
        except Exception:
            pass
    return r


def apply() -> dict[str, Any]:
    with _LOCK:
        if _UPD["busy"]:
            return {"status": "busy", "summary": "An update is already running."}
        _UPD["busy"] = True
    try:
        r = _upd().check_and_pull_update(apply=True, timeout=8)
    finally:
        with _LOCK:
            _UPD["busy"] = False
    with _LOCK:
        _UPD.update(last=r, at=time.time(), key="" if r.get("status") in ("updated", "up_to_date") else _UPD["key"])
    return {**r, "summary": _summ(r)}


def tick() -> None:
    """Called by the background loop every few minutes."""
    try:
        if load()["auto_update"]:
            r = _upd().check_and_pull_update(apply=True, timeout=8)
            with _LOCK:
                _UPD.update(last=r, at=time.time())
        else:
            check(notify=True)
    except Exception:
        pass


def status(refresh: bool = False) -> dict[str, Any]:
    if refresh or _UPD["last"] is None:
        check(notify=False)
    with _LOCK:
        r = _UPD["last"] or {}
        return {"auto_update": load()["auto_update"], "checked_at": _UPD["at"], "status": r.get("status"),
                "summary": _summ(r), "update_available": r.get("status") == "update_available", "remote": _UPD["key"],
                "branch": r.get("branch"), "commit": r.get("commit"), "ahead": r.get("ahead", 0),
                "latest_version": r.get("latest_version"), "detail": r.get("detail") or r.get("message") or "",
                "busy": _UPD["busy"]}


def pending(r: dict[str, Any] | None = None) -> dict[str, Any]:
    r = r or _UPD["last"] or {}
    what = _summ(r) if r.get("status") == "update_available" else "Pull the latest update"
    return {"action": "apply_update", "label": f"Apply update: {what}".rstrip("."), "params": {}}


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------
try:
    import atelier_tools as _t
except ImportError:
    _t = None

if _t is not None:
    @_t.tool("check_updates", "Check whether a new version of Atelier is available (does not install anything).")
    def t_check_updates(conn) -> dict:
        st = status(refresh=True)
        out = {"result": st, "summary": st["summary"]}
        if st["update_available"]:
            out["pending_actions"] = [pending()]
        return out

    @_t.tool("apply_update", "Stage installing the available Atelier update (the user confirms on screen).")
    def t_apply_update(conn) -> dict:
        st = status()
        if not st["update_available"]:
            st = status(refresh=True)
        if not st["update_available"]:
            return {"result": f"nothing to apply: {st['summary']}", "summary": st["summary"]}
        return {"result": "staged for confirmation", "summary": "awaiting confirmation", "pending_actions": [pending()]}

    @_t.confirm_handler("apply_update")
    def c_apply_update(conn, params: dict) -> dict:
        return apply()
