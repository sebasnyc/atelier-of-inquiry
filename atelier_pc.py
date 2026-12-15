"""A.T.E.L.I.E.R. PC control: allow-listed, audited agent tools in three tiers (free / confirm / never). Windows only."""

from __future__ import annotations

import datetime as dt
import difflib
import ipaddress
import json
import ntpath
import os
import re
import struct
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import atelier_scheduler as sched
import db
from atelier_tools import _i, _s, confirm_handler, tool

try:
    import psutil
except ImportError:
    psutil = None

FREE = ("media_control", "set_volume", "volume_step", "list_windows", "focus_window", "get_clipboard", "active_app",
        "system_info", "end_focus_mode")
CONFIRM = ("open_app", "open_url", "open_path", "set_clipboard", "close_window", "lock_screen", "focus_mode")
NEVER = ("run shell commands, scripts or command lines", "type keystrokes into other apps (type_into fills one field, with the user's OK)",
         "delete, move or overwrite files", "kill or terminate processes")
POLICY = {"free": FREE, "confirm": CONFIRM, "never": NEVER}
ACT = {n: "pc_" + n for n in CONFIRM}

UNSUP = "error: unsupported on this OS (PC control needs Windows)."
NEEDS_OK = " Needs the user's confirmation on screen: this only stages it, so say it's staged, never done."
LOG_PATH = db.ROOT_DIR / "pc_actions_log.json"
LOG_MAX = 500

SHELLS = frozenset("""cmd powershell powershell_ise pwsh wt windowsterminal conhost openconsole wsl wslhost bash sh zsh
wscript cscript mshta rundll32 regsvr32 msiexec python pythonw py pyw node java javaw perl ruby reg regedit schtasks sc net
net1 netsh certutil bitsadmin wmic msbuild installutil forfiles cmstp taskkill tskill format diskpart bcdedit vssadmin
cipher takeown icacls runas at hh""".split())
SCRIPT_EXT = frozenset(""".bat .cmd .ps1 .psm1 .psd1 .vbs .vbe .js .jse .wsf .wsh .hta .reg .scr .pif .com .py .pyw .pyc
.jar .msi .msp .cpl .inf .sh""".split())
EXEC_EXT = SCRIPT_EXT | frozenset(""".exe .lnk .url .appref-ms .application .msc .dll .sys .gadget .settingcontent-ms
.library-ms .search-ms .scf .diagcab .ws .xll .iso .img .vhd .vhdx""".split())
APP_EXT = (".exe", ".lnk")
_NAME_BLOCK = re.compile(r"command prompt|powershell|terminal|\bbash\b|\bwsl\b|\bubuntu\b|\bdebian\b|\bkali\b|uninstall|"
                         r"\bpython\s*\d|\bidle\b|\bcmd\b|registry editor|\bregedit\b", re.I)
_ARG_BLOCK = re.compile(r"\.(?:" + "|".join(e[1:] for e in SCRIPT_EXT if e != ".com") + r")\b|(?:^|[\\/\s\"'])(?:" +
                        "|".join(SHELLS) + r")\.exe\b", re.I)
_SH_RE = re.compile(r"(?<![a-z0-9_\-])(?:" + "|".join(sorted(SHELLS, key=len, reverse=True)) + r")\.exe(?![a-z0-9])")
_AUMID = re.compile(r"shell:AppsFolder\\[\w.\-]+![\w.\-]+", re.I)
_SETTINGS_URI = re.compile(r"ms-settings:[\w\-]*", re.I)
BUILTIN = {"Calculator": r"shell:AppsFolder\Microsoft.WindowsCalculator_8wekyb3d8bbwe!App", "Settings": "ms-settings:",
           "File Explorer": r"%WINDIR%\explorer.exe", "Notepad": r"%WINDIR%\System32\notepad.exe"}
VK = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2, "mute": 0xAD, "down": 0xAE, "up": 0xAF}

W: Any = None
_LOCK = threading.Lock()
_FOCUS: dict[int, list[int]] = {}


# ---------------------------------------------------------------------------
# Settings, audit log, helpers
# ---------------------------------------------------------------------------
def settings() -> dict[str, Any]:
    """Raw companion_settings.json (unfiltered, so pc_* / screen_* keys survive before atelier_brain knows them)."""
    try:
        import atelier_brain

        d = json.loads(Path(atelier_brain.SETTINGS_PATH).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def log(name: str, args: dict[str, Any], ok: bool = True, note: str = "") -> None:
    e = {"t": dt.datetime.now().isoformat(timespec="seconds"), "tool": name, "args": args, "ok": ok}
    if note:
        e["note"] = str(note)[:200]
    p = Path(LOG_PATH)
    with _LOCK:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            d = d if isinstance(d, list) else []
        except (OSError, ValueError):
            d = []
        d = (d + [e])[-LOG_MAX:]
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, p)
        except OSError:
            pass


def read_log(n: int = 50) -> list[dict[str, Any]]:
    try:
        d = json.loads(Path(LOG_PATH).read_text(encoding="utf-8"))
        return d[-n:] if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def win() -> Any:
    global W
    if W is None and os.name == "nt":
        try:
            W = _Win()
        except Exception:
            W = False
    return W or None


def _ok(name: str, args: dict, result: Any, summary: str) -> dict:
    log(name, args)
    return {"result": result, "summary": summary}


def _no(name: str, args: dict, msg: str, summary: str = "refused") -> dict:
    log(name, args, False, msg)
    return {"result": "error: " + msg, "summary": summary}


def _unsup(name: str, args: dict) -> dict:
    log(name, args, False, "unsupported OS")
    return {"result": UNSUP, "summary": "unsupported"}


def _stage(name: str, label: str, params: dict[str, Any]) -> dict:
    return {"result": f"staged for the user's confirmation: {label}. Not done yet.", "summary": "awaiting confirmation",
            "pending_actions": [{"action": ACT[name], "label": label, "params": params}]}


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9+#]+", " ", (s or "").lower()).split())


def _fail(name: str, args: dict, msg: str) -> None:
    log(name, args, False, msg)
    raise ValueError(msg)


# ---------------------------------------------------------------------------
# Allow-lists: apps, URLs, folders
# ---------------------------------------------------------------------------
def _az(b: bytes, o: int) -> str:
    e = b.find(b"\0", o)
    return b[o:e if e >= 0 else len(b)].decode("latin-1")


def _wz(b: bytes, o: int) -> str:
    e = o
    while e + 1 < len(b) and b[e:e + 2] != b"\0\0":
        e += 2
    return b[o:e].decode("utf-16-le", "replace")


def lnk_info(path: str | Path) -> dict[str, str]:
    """Minimal MS-SHLLINK parse: target path and arguments of a .lnk."""
    b = Path(path).read_bytes()[:262144]
    if len(b) < 76 or struct.unpack_from("<I", b, 0)[0] != 0x4C:
        raise ValueError("not a Windows shortcut")
    fl = struct.unpack_from("<I", b, 20)[0]
    o, tgt, env, rel, args = 76, "", "", "", ""
    if fl & 0x1:
        o += 2 + struct.unpack_from("<H", b, o)[0]
    if fl & 0x2:
        n, hs, lf = struct.unpack_from("<III", b, o)
        if lf & 1:
            lbo, cso = struct.unpack_from("<I", b, o + 16)[0], struct.unpack_from("<I", b, o + 24)[0]
            if hs >= 0x24:
                ulb, ucs = struct.unpack_from("<II", b, o + 28)
                if ulb:
                    tgt = _wz(b, o + ulb) + (_wz(b, o + ucs) if ucs else "")
            if not tgt:
                tgt = _az(b, o + lbo) + (_az(b, o + cso) if cso else "")
        o += n
    uni = bool(fl & 0x80)
    for bit in (0x4, 0x8, 0x10, 0x20, 0x40):
        if fl & bit and o + 2 <= len(b):
            c = struct.unpack_from("<H", b, o)[0]
            sz = c * (2 if uni else 1)
            v = b[o + 2:o + 2 + sz].decode("utf-16-le" if uni else "latin-1", "replace")
            o += 2 + sz
            if bit == 0x8:
                rel = v
            elif bit == 0x20:
                args = v
    while o + 8 <= len(b):
        sz, sig = struct.unpack_from("<II", b, o)
        if sz < 8:
            break
        if sig == 0xA0000001 and sz >= 788:
            env = _wz(b, o + 268) or _az(b, o + 8)
        o += sz
    if not (env or tgt) and rel:
        tgt = ntpath.normpath(ntpath.join(ntpath.dirname(str(path)), rel))
    return {"target": ntpath.expandvars(env or tgt), "args": args}


def _shell_bytes(b: bytes) -> str | None:
    for t in (b.decode("latin-1"), b.decode("utf-16-le", "ignore"), b[1:].decode("utf-16-le", "ignore")):
        m = _SH_RE.search(t.lower())
        if m:
            return m.group(0)[:-4]
    return None


def check_target(target: str, args: str = "", name: str = "") -> None:
    """Raise ValueError when launching this would run a shell, script host or script."""
    stem, ext = ntpath.splitext(ntpath.basename(target or ""))
    if name and _NAME_BLOCK.search(name):
        raise ValueError(f"'{name}' is a shell, interpreter or uninstaller; those are never opened")
    if stem.lower() in SHELLS or ext.lower() in SCRIPT_EXT:
        raise ValueError(f"{ntpath.basename(target)} is a shell, script host or script; those are never run")
    if args and _ARG_BLOCK.search(args):
        raise ValueError("that shortcut passes a script or shell on its command line; refused")


def check_lnk(path: str | Path, name: str = "") -> dict[str, str]:
    info = lnk_info(path)
    check_target(info["target"], info["args"], name)
    s = _shell_bytes(Path(path).read_bytes()[:262144])
    if s:
        raise ValueError(f"that shortcut points at {s}.exe; shells are never opened")
    return info


def start_menu_dirs() -> list[Path]:
    out = []
    for env in ("PROGRAMDATA", "APPDATA"):
        v = os.environ.get(env)
        if v:
            out.append(Path(v) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return out


def _user_apps() -> list[dict[str, str]]:
    out = []
    for e in settings().get("pc_apps") or []:
        if isinstance(e, str):
            e = {"name": ntpath.splitext(ntpath.basename(e))[0], "path": e}
        if isinstance(e, dict) and str(e.get("name") or "").strip() and str(e.get("path") or "").strip():
            out.append({"name": str(e["name"]).strip()[:80], "target": str(e["path"]).strip(), "src": "pc_apps"})
    return out


def apps() -> list[dict[str, str]]:
    out = [{"name": k, "target": v, "src": "builtin"} for k, v in BUILTIN.items()] if os.name == "nt" else []
    for d in start_menu_dirs():
        try:
            for p in sorted(d.rglob("*.lnk")):
                out.append({"name": p.stem, "target": str(p), "src": "start_menu"})
        except OSError:
            pass
    return out + _user_apps()


def check_app(a: dict[str, str]) -> str:
    """Validate an allow-list entry; returns the launch target or raises ValueError."""
    t = a["target"]
    if _AUMID.fullmatch(t) or _SETTINGS_URI.fullmatch(t):
        if _NAME_BLOCK.search(a["name"]) or re.search(r"terminal|powershell|wsl|ubuntu|python", t, re.I):
            raise ValueError(f"'{a['name']}' is a shell or interpreter; those are never opened")
        return t
    t = ntpath.expandvars(t)
    if not (ntpath.isabs(t) or os.path.isabs(t)) or t.startswith("\\\\"):
        raise ValueError(f"'{a['name']}': only absolute local paths to .exe/.lnk files are allowed")
    ext = ntpath.splitext(t)[1].lower()
    if ext not in APP_EXT:
        check_target(t, "", a["name"])
        raise ValueError(f"'{a['name']}': only .exe or .lnk files can be opened, not {ext or 'that'}")
    if not Path(t).is_file():
        raise ValueError(f"'{a['name']}': {t} does not exist (paths take no arguments)")
    if ext == ".lnk":
        check_lnk(t, a["name"])
    else:
        check_target(t, "", a["name"])
    return t


_NAME_OK = re.compile(r"[\w .+#()'&!-]{1,80}")


def resolve_app(name: str) -> dict[str, str]:
    q = (name or "").strip()
    if not _NAME_OK.fullmatch(q) or q.startswith("-") or re.search(r"\s[-/]\w", " " + q):
        raise ValueError("give an app name only (no paths, switches or command lines)")
    base = re.sub(r"\.exe$", "", q, flags=re.I)
    if base.lower() in SHELLS or _NAME_BLOCK.search(base):
        raise ValueError(f"'{q}' is a shell, interpreter or uninstaller; those are never opened")
    nq = _norm(base)
    best: list[tuple[float, dict[str, str]]] = []
    for a in apps():
        n = _norm(a["name"])
        if not n:
            continue
        cov = len(nq) / len(n) * 20
        sc = 100.0 if n == nq else 70 + cov if f" {nq} " in f" {n} " else 40 + cov if nq in n else \
            difflib.SequenceMatcher(None, n, nq).ratio() * 50
        if sc >= 40:
            best.append((sc + (1 if a["src"] == "pc_apps" else 0), a))
    if not best:
        raise ValueError(f"'{q}' isn't in the Start Menu or your pc_apps list")
    best.sort(key=lambda x: -x[0])
    top = best[0][0]
    tied = [a for s, a in best if s >= top - 2]
    if len({a["name"].lower() for a in tied}) > 1 and top < 100:
        raise ValueError("several apps match: " + ", ".join(sorted({a["name"] for a in tied})[:6]) + ". Say which.")
    a = dict(tied[0])
    a["launch"] = check_app(a)
    return a


def check_url(url: str) -> str:
    u = (url or "").strip()
    if not u or len(u) > 2000 or re.search(r"[\s\x00-\x1f\x7f\"<>\\^`{|}]", u):
        raise ValueError("not a valid URL")
    p = urlsplit(u)
    if p.scheme.lower() != "https":
        raise ValueError("only https:// links can be opened")
    h = (p.hostname or "").lower()
    if not h or p.username or p.password or "@" in p.netloc:
        raise ValueError("the link needs a plain host name (no user@)")
    if h == "localhost" or h.endswith((".localhost", ".local", ".internal")):
        raise ValueError("local and private-network addresses can't be opened")
    try:
        ip = ipaddress.ip_address(h.strip("[]"))
    except ValueError:
        ip = None
    if ip is not None and not ip.is_global:
        raise ValueError("local and private-network addresses can't be opened")
    if ip is None and "." not in h:
        raise ValueError("the link needs a full host name")
    return u


def _known_folder(fid: str) -> str | None:
    if os.name != "nt":
        return None
    try:
        import ctypes
        import uuid

        g = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(fid).bytes_le)
        p = ctypes.c_wchar_p()
        sh = ctypes.WinDLL("shell32")
        sh.SHGetKnownFolderPath.argtypes = (ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p))
        sh.SHGetKnownFolderPath.restype = ctypes.c_long
        if sh.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(p)) != 0:
            return None
        v = p.value
        ctypes.WinDLL("ole32").CoTaskMemFree(p)
        return v
    except Exception:
        return None


def default_folders() -> list[Path]:
    h = Path.home()
    ids = {"Documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7", "Downloads": "374DE290-123F-4565-9164-39C4925E467B",
           "Desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641"}
    return [Path(_known_folder(v) or h / k) for k, v in ids.items()] + [Path(db.ROOT_DIR)]


def folders() -> list[Path]:
    s = settings().get("pc_folders")
    fs = [Path(os.path.expanduser(str(x))) for x in s if str(x).strip()] if isinstance(s, list) and s else default_folders()
    out = []
    for f in fs:
        try:
            out.append(f.resolve())
        except OSError:
            pass
    return out


def check_path(path: str, roots: list[Path] | None = None) -> Path:
    raw = (path or "").strip().strip('"')
    if not raw or raw.startswith(("\\\\", "//")) or re.search(r"[\x00-\x1f<>|?*]", raw) or ":" in raw[2:]:
        raise ValueError("not a valid local path")
    roots = folders() if roots is None else roots
    cands = [Path(os.path.expanduser(raw))]
    if not cands[0].is_absolute():
        cands = [Path.home() / raw] + [r / raw for r in roots]
    for c in cands:
        try:
            p = c.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if not any(p == r or r in p.parents for r in roots):
            continue
        if p.is_file() and p.suffix.lower() in EXEC_EXT:
            raise ValueError(f"{p.name} is a program, script or shortcut; open_path only opens documents and folders")
        return p
    raise ValueError("that path isn't inside an approved folder (pc_folders: " + ", ".join(str(r) for r in roots) + ") or doesn't exist")


def _launch(target: str) -> None:
    os.startfile(target)  # type: ignore[attr-defined]


def _find(title: str) -> dict[str, Any]:
    q = (title or "").strip().lower()
    if not q:
        raise ValueError("give part of the window title")
    ws = W.windows()
    for test in (lambda t: t == q, lambda t: t.startswith(q), lambda t: q in t):
        hit = [x for x in ws if test(x["title"].lower())]
        if hit:
            return hit[0]
    raise ValueError(f"no open window matches '{title}'. Open: " + "; ".join(x["title"][:40] for x in ws[:8]))


# ---------------------------------------------------------------------------
# Free tier
# ---------------------------------------------------------------------------
@tool("media_control", "Media keys for whatever is playing (Spotify, browser, etc.). Runs immediately.",
      {"action": _s("play_pause | next | previous | stop", enum=["play_pause", "next", "previous", "stop"])}, ("action",))
def t_media(conn, action: str) -> dict:
    a = {"action": action}
    if not win():
        return _unsup("media_control", a)
    k = action.strip().lower().replace("-", "_").replace(" ", "_")
    k = {"play": "play_pause", "pause": "play_pause", "toggle": "play_pause", "skip": "next", "prev": "previous", "back": "previous"}.get(k, k)
    if k not in ("play_pause", "next", "previous", "stop"):
        return _no("media_control", a, "action must be play_pause, next, previous or stop", "bad action")
    W.vk(VK[k])
    return _ok("media_control", a, f"sent {k}", k.replace("_", "/"))


@tool("set_volume", "Set the master volume to a percentage (0-100). Runs immediately.", {"percent": _i("0-100")}, ("percent",))
def t_set_volume(conn, percent: int) -> dict:
    a = {"percent": percent}
    if not win():
        return _unsup("set_volume", a)
    p = max(0, min(100, int(percent)))
    if W.vol_set(p / 100):
        return _ok("set_volume", a, f"volume {p}%", f"{p}%")
    for _ in range(50):
        W.vk(VK["down"])
    for _ in range(round(p / 2)):
        W.vk(VK["up"])
    return _ok("set_volume", a, f"volume about {p}% (media keys, 2% steps)", f"~{p}%")


@tool("volume_step", "Nudge the volume up or down (default 10 points) or toggle mute. Runs immediately.",
      {"direction": _s("up | down | mute", enum=["up", "down", "mute"]), "amount": _i("Points to move, 1-50 (default 10)")}, ("direction",))
def t_volume_step(conn, direction: str, amount: int = 10) -> dict:
    a = {"direction": direction, "amount": amount}
    if not win():
        return _unsup("volume_step", a)
    d = direction.strip().lower()
    if d in ("mute", "unmute"):
        W.vk(VK["mute"])
        return _ok("volume_step", a, "toggled mute", "mute toggled")
    if d not in ("up", "down"):
        return _no("volume_step", a, "direction must be up, down or mute", "bad direction")
    n = max(1, min(50, int(amount or 10)))
    cur = W.vol_get()
    if cur is not None:
        v = max(0.0, min(1.0, cur + (n if d == "up" else -n) / 100))
        if W.vol_set(v):
            return _ok("volume_step", a, f"volume {round(v * 100)}%", f"{round(v * 100)}%")
    for _ in range(max(1, round(n / 2))):
        W.vk(VK[d])
    return _ok("volume_step", a, f"volume {d} ~{n} points (media keys)", f"{d} ~{n}")


@tool("list_windows", "List open app windows (title and process). Runs immediately.")
def t_list_windows(conn) -> dict:
    if not win():
        return _unsup("list_windows", {})
    ws = [{"title": x["title"][:120], "process": x["process"], **({"minimized": True} if x["minimized"] else {})} for x in W.windows()][:40]
    return _ok("list_windows", {}, ws or "no windows", f"{len(ws)} windows")


@tool("focus_window", "Bring a window to the front by part of its title. Runs immediately.", {"title": _s("Part of the window title")}, ("title",))
def t_focus_window(conn, title: str) -> dict:
    a = {"title": title}
    if not win():
        return _unsup("focus_window", a)
    try:
        x = _find(title)
    except ValueError as e:
        return _no("focus_window", a, str(e), "not found")
    ok = W.focus(x["hwnd"])
    if not ok:
        return _no("focus_window", a, f"Windows refused to switch to '{x['title'][:60]}'", "blocked")
    return _ok("focus_window", a, f"focused {x['title'][:80]} ({x['process']})", x["title"][:40])


@tool("get_clipboard", "Read the text on the clipboard. Runs immediately.")
def t_get_clipboard(conn) -> dict:
    if not win():
        return _unsup("get_clipboard", {})
    t = W.clip_get() or ""
    log("get_clipboard", {}, True, f"{len(t)} chars")
    return {"result": t[:3000] or "clipboard has no text", "summary": f"{len(t)} chars"}


def active_info() -> dict[str, Any]:
    if not win():
        return {}
    h = W.foreground()
    return W.info(h) if h else {}


@tool("active_app", "The foreground window's title and process name. Runs immediately.")
def t_active_app(conn) -> dict:
    if not win():
        return _unsup("active_app", {})
    x = active_info()
    if not x:
        return _ok("active_app", {}, "no foreground window", "none")
    return _ok("active_app", {}, {"title": x["title"], "process": x["process"]}, x["process"] or x["title"][:40])


def _dur(s: float) -> str:
    s = int(s)
    d, h, m = s // 86400, s % 86400 // 3600, s % 3600 // 60
    return (f"{d}d " if d else "") + f"{h}h {m}m"


def sysinfo() -> dict[str, Any]:
    out: dict[str, Any] = {}
    if psutil is not None:
        vm = psutil.virtual_memory()
        out["cpu_pct"] = psutil.cpu_percent(interval=0.2)
        out["cpu_cores"] = psutil.cpu_count()
        out["ram"] = {"used_gb": round((vm.total - vm.available) / 2**30, 1), "total_gb": round(vm.total / 2**30, 1), "pct": vm.percent}
        out["uptime"] = _dur(time.time() - psutil.boot_time())
        try:
            b = psutil.sensors_battery()
        except Exception:
            b = None
        out["battery"] = {"pct": round(b.percent), "plugged_in": b.power_plugged} if b else "none"
    w = win()
    if w:
        for k, v in w.sysinfo().items():
            out.setdefault(k, v)
    return out


@tool("system_info", "Battery, CPU, RAM, uptime and GPU name. Runs immediately.")
def t_system_info(conn) -> dict:
    i = sysinfo()
    if not i:
        return _unsup("system_info", {})
    b = i.get("battery")
    s = f"CPU {i['cpu_pct']:.0f}%" if "cpu_pct" in i else "info"
    if isinstance(b, dict):
        s += f" · battery {b['pct']}%"
    return _ok("system_info", {}, i, s)


def _restore(hs: list[int]) -> int:
    n = 0
    for h in hs:
        try:
            n += bool(W.restore(h))
        except Exception:
            pass
    return n


def _on_push(ev: dict) -> None:
    if ev.get("type") == "timer" and ev.get("timer_id") in _FOCUS and win():
        n = _restore(_FOCUS.pop(ev["timer_id"]))
        log("focus_mode_end", {"timer_id": ev["timer_id"]}, True, f"restored {n}")


@tool("end_focus_mode", "End focus mode now: restore the windows it minimized and cancel its timer. Runs immediately.")
def t_end_focus(conn) -> dict:
    if not win():
        return _unsup("end_focus_mode", {})
    if not _FOCUS:
        return _ok("end_focus_mode", {}, "focus mode isn't on", "not on")
    n = 0
    for tid in list(_FOCUS):
        n += _restore(_FOCUS.pop(tid))
        try:
            sched.cancel_timer(conn, tid)
        except Exception:
            pass
    return _ok("end_focus_mode", {}, f"focus mode off, restored {n} windows", f"{n} restored")


# ---------------------------------------------------------------------------
# Confirm tier: tools only stage; handlers re-validate and run
# ---------------------------------------------------------------------------
@tool("open_app", "Open an installed app by name (Start Menu shortcuts plus the user's pc_apps list only; never paths, "
      "command lines, shells or scripts)." + NEEDS_OK, {"name": _s("App name, e.g. 'Spotify', 'Obsidian'")}, ("name",))
def t_open_app(conn, name: str) -> dict:
    a = {"name": name}
    if not win():
        return _unsup("open_app", a)
    try:
        x = resolve_app(name)
    except (ValueError, OSError) as e:
        return _no("open_app", a, str(e))
    return _stage("open_app", f"Open app: {x['name']}", {"name": name})


@confirm_handler(ACT["open_app"])
def h_open_app(conn, params: dict) -> dict:
    a = {"name": str(params.get("name") or "")}
    if not win():
        _fail("open_app", a, UNSUP[7:])
    try:
        x = resolve_app(a["name"])
    except (ValueError, OSError) as e:
        _fail("open_app", a, str(e))
    _launch(x["launch"])
    log("open_app", {**a, "resolved": x["name"], "target": x["launch"]})
    return {"opened": x["name"]}


@tool("open_url", "Open an https:// link in the default browser." + NEEDS_OK, {"url": _s("https:// URL")}, ("url",))
def t_open_url(conn, url: str) -> dict:
    a = {"url": url}
    if not win():
        return _unsup("open_url", a)
    try:
        u = check_url(url)
    except ValueError as e:
        return _no("open_url", a, str(e))
    return _stage("open_url", f"Open {u[:90]}", {"url": u})


@confirm_handler(ACT["open_url"])
def h_open_url(conn, params: dict) -> dict:
    a = {"url": str(params.get("url") or "")}
    if not win():
        _fail("open_url", a, UNSUP[7:])
    try:
        u = check_url(a["url"])
    except ValueError as e:
        _fail("open_url", a, str(e))
    webbrowser.open(u)
    log("open_url", a)
    return {"opened": u}


@tool("open_path", "Open a document or folder that is inside the user's approved folders (pc_folders; default Documents, "
      "Downloads, Desktop and the Atelier data folder). Programs, scripts and shortcuts are refused." + NEEDS_OK,
      {"path": _s("Absolute path, or relative to an approved folder, e.g. 'Downloads/paper.pdf'")}, ("path",))
def t_open_path(conn, path: str) -> dict:
    a = {"path": path}
    if not win():
        return _unsup("open_path", a)
    try:
        p = check_path(path)
    except ValueError as e:
        return _no("open_path", a, str(e))
    return _stage("open_path", f"Open {'folder' if p.is_dir() else 'file'} {p}", {"path": str(p)})


@confirm_handler(ACT["open_path"])
def h_open_path(conn, params: dict) -> dict:
    a = {"path": str(params.get("path") or "")}
    if not win():
        _fail("open_path", a, UNSUP[7:])
    try:
        p = check_path(a["path"])
    except ValueError as e:
        _fail("open_path", a, str(e))
    _launch(str(p))
    log("open_path", a)
    return {"opened": str(p)}


@tool("set_clipboard", "Put text on the clipboard (replaces what's there)." + NEEDS_OK, {"text": _s("Text to copy")}, ("text",))
def t_set_clipboard(conn, text: str) -> dict:
    a = {"chars": len(text or "")}
    if not win():
        return _unsup("set_clipboard", a)
    if not text:
        return _no("set_clipboard", a, "no text", "empty")
    prev = text[:60].replace("\n", " ") + ("…" if len(text) > 60 else "")
    return _stage("set_clipboard", f"Copy to clipboard: “{prev}” ({len(text)} chars)", {"text": text})


@confirm_handler(ACT["set_clipboard"])
def h_set_clipboard(conn, params: dict) -> dict:
    t = str(params.get("text") or "")[:100000]
    a = {"chars": len(t)}
    if not win():
        _fail("set_clipboard", a, UNSUP[7:])
    if not t:
        _fail("set_clipboard", a, "no text")
    W.clip_set(t)
    log("set_clipboard", a)
    return {"copied": len(t)}


@tool("close_window", "Politely close a window by part of its title (like clicking X, so the app can ask to save; never "
      "force-kills)." + NEEDS_OK, {"title": _s("Part of the window title")}, ("title",))
def t_close_window(conn, title: str) -> dict:
    a = {"title": title}
    if not win():
        return _unsup("close_window", a)
    try:
        x = _find(title)
    except ValueError as e:
        return _no("close_window", a, str(e), "not found")
    return _stage("close_window", f"Close window “{x['title'][:70]}” ({x['process']})", {"title": x["title"], "hwnd": x["hwnd"]})


@confirm_handler(ACT["close_window"])
def h_close_window(conn, params: dict) -> dict:
    t = str(params.get("title") or "")
    a = {"title": t}
    if not win():
        _fail("close_window", a, UNSUP[7:])
    x = next((w for w in W.windows() if w["hwnd"] == params.get("hwnd") and w["title"] == t), None)
    if x is None:
        try:
            x = _find(t)
        except ValueError as e:
            _fail("close_window", a, str(e))
    W.close(x["hwnd"])
    log("close_window", {**a, "process": x["process"]})
    return {"closed": x["title"]}


@tool("lock_screen", "Lock the PC (Win+L)." + NEEDS_OK)
def t_lock(conn) -> dict:
    if not win():
        return _unsup("lock_screen", {})
    return _stage("lock_screen", "Lock the PC", {})


@confirm_handler(ACT["lock_screen"])
def h_lock(conn, params: dict) -> dict:
    if not win():
        _fail("lock_screen", {}, UNSUP[7:])
    if not W.lock():
        _fail("lock_screen", {}, "Windows refused to lock")
    log("lock_screen", {})
    return {"locked": True}


@tool("focus_mode", "Focus mode: minimize every window except the one in front, then restore them after N minutes "
      "(a server timer; end_focus_mode restores early)." + NEEDS_OK, {"minutes": _i("1-240")}, ("minutes",))
def t_focus_mode(conn, minutes: int) -> dict:
    a = {"minutes": minutes}
    if not win():
        return _unsup("focus_mode", a)
    m = max(1, min(240, int(minutes)))
    fg = active_info()
    keep = f" (keeping “{fg['title'][:50]}”)" if fg else ""
    return _stage("focus_mode", f"Focus mode for {m} min: minimize other windows{keep}", {"minutes": m})


@confirm_handler(ACT["focus_mode"])
def h_focus_mode(conn, params: dict) -> dict:
    try:
        m = max(1, min(240, int(params.get("minutes") or 25)))
    except (TypeError, ValueError):
        m = 25
    a = {"minutes": m}
    if not win():
        _fail("focus_mode", a, UNSUP[7:])
    fg, me = W.foreground(), os.getpid()
    hs = [x["hwnd"] for x in W.windows() if x["hwnd"] != fg and not x["minimized"] and x["pid"] != me]
    for h in hs:
        W.minimize(h)
    t = sched.add_timer(conn, m * 60, "focus mode")
    _FOCUS[t["id"]] = hs
    sched.hub.listen(_on_push)
    log("focus_mode", {**a, "minimized": len(hs), "timer_id": t["id"]})
    return {"minimized": len(hs), "minutes": m, "timer_id": t["id"]}


# ---------------------------------------------------------------------------
# Win32 layer (ctypes; private DLL handles so argtypes never leak into app.py's ctypes.windll use)
# ---------------------------------------------------------------------------
class _Win:
    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes as w

        self.c, self.w = ctypes, w
        u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.u, self.k = u, k
        H, P = w.HWND, ctypes.POINTER

        def p(f, res, *args):
            f.restype, f.argtypes = res, args

        p(u.GetForegroundWindow, H)
        p(u.GetWindowTextLengthW, ctypes.c_int, H)
        p(u.GetWindowTextW, ctypes.c_int, H, w.LPWSTR, ctypes.c_int)
        p(u.IsWindowVisible, w.BOOL, H)
        p(u.IsWindow, w.BOOL, H)
        p(u.IsIconic, w.BOOL, H)
        p(u.GetWindow, H, H, w.UINT)
        p(u.GetWindowLongW, w.LONG, H, ctypes.c_int)
        p(u.GetWindowThreadProcessId, w.DWORD, H, P(w.DWORD))
        self.ENUM = ctypes.WINFUNCTYPE(w.BOOL, H, w.LPARAM)
        p(u.EnumWindows, w.BOOL, self.ENUM, w.LPARAM)
        p(u.ShowWindow, w.BOOL, H, ctypes.c_int)
        p(u.ShowWindowAsync, w.BOOL, H, ctypes.c_int)
        p(u.SetForegroundWindow, w.BOOL, H)
        p(u.BringWindowToTop, w.BOOL, H)
        p(u.AttachThreadInput, w.BOOL, w.DWORD, w.DWORD, w.BOOL)
        p(u.PostMessageW, w.BOOL, H, w.UINT, w.WPARAM, w.LPARAM)
        p(u.GetWindowRect, w.BOOL, H, P(w.RECT))
        p(u.keybd_event, None, w.BYTE, w.BYTE, w.DWORD, ctypes.c_size_t)
        p(u.LockWorkStation, w.BOOL)
        p(u.OpenClipboard, w.BOOL, H)
        p(u.CloseClipboard, w.BOOL)
        p(u.EmptyClipboard, w.BOOL)
        p(u.IsClipboardFormatAvailable, w.BOOL, w.UINT)
        p(u.GetClipboardData, w.HANDLE, w.UINT)
        p(u.SetClipboardData, w.HANDLE, w.UINT, w.HANDLE)
        p(u.CreateWindowExW, H, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
          H, w.HMENU, w.HINSTANCE, w.LPVOID)
        p(u.DestroyWindow, w.BOOL, H)
        p(k.GlobalAlloc, w.HGLOBAL, w.UINT, ctypes.c_size_t)
        p(k.GlobalLock, w.LPVOID, w.HGLOBAL)
        p(k.GlobalUnlock, w.BOOL, w.HGLOBAL)
        p(k.GlobalFree, w.HGLOBAL, w.HGLOBAL)
        p(k.GetCurrentThreadId, w.DWORD)
        p(k.OpenProcess, w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
        p(k.CloseHandle, w.BOOL, w.HANDLE)
        p(k.QueryFullProcessImageNameW, w.BOOL, w.HANDLE, w.DWORD, w.LPWSTR, P(w.DWORD))
        p(k.GetTickCount64, ctypes.c_ulonglong)
        try:
            self.dwm = ctypes.WinDLL("dwmapi")
            p(self.dwm.DwmGetWindowAttribute, ctypes.c_long, H, w.DWORD, w.LPVOID, w.DWORD)
        except OSError:
            self.dwm = None

    # windows
    def title(self, h: int) -> str:
        n = self.u.GetWindowTextLengthW(h)
        if n <= 0:
            return ""
        b = self.c.create_unicode_buffer(n + 1)
        self.u.GetWindowTextW(h, b, n + 1)
        return b.value

    def _cloaked(self, h: int) -> bool:
        if not self.dwm:
            return False
        v = self.w.DWORD()
        return self.dwm.DwmGetWindowAttribute(h, 14, self.c.byref(v), 4) == 0 and bool(v.value)

    def proc(self, pid: int) -> str:
        h = self.k.OpenProcess(0x1000, False, pid)
        if not h:
            return ""
        try:
            b = self.c.create_unicode_buffer(1024)
            n = self.w.DWORD(1024)
            return ntpath.basename(b.value) if self.k.QueryFullProcessImageNameW(h, 0, b, self.c.byref(n)) else ""
        finally:
            self.k.CloseHandle(h)

    def info(self, h: int) -> dict[str, Any]:
        pid = self.w.DWORD()
        self.u.GetWindowThreadProcessId(h, self.c.byref(pid))
        return {"hwnd": h, "title": self.title(h), "pid": pid.value, "process": self.proc(pid.value), "minimized": bool(self.u.IsIconic(h))}

    def windows(self) -> list[dict[str, Any]]:
        hs: list[int] = []

        def cb(h, _):
            try:
                if h and self.u.IsWindowVisible(h) and not self.u.GetWindow(h, 4) and not self.u.GetWindowLongW(h, -20) & 0x80 \
                        and self.u.GetWindowTextLengthW(h) > 0 and not self._cloaked(h):
                    hs.append(h)
            except Exception:
                pass
            return True

        self.u.EnumWindows(self.ENUM(cb), 0)
        return [self.info(h) for h in hs]

    def foreground(self) -> int:
        return self.u.GetForegroundWindow() or 0

    def focus(self, h: int) -> bool:
        if self.u.IsIconic(h):
            self.u.ShowWindow(h, 9)
        fg = self.u.GetForegroundWindow()
        other = self.u.GetWindowThreadProcessId(fg, None) if fg else 0
        me = self.k.GetCurrentThreadId()
        att = bool(other and other != me and self.u.AttachThreadInput(me, other, True))
        try:
            self.u.BringWindowToTop(h)
            ok = self.u.SetForegroundWindow(h)
        finally:
            if att:
                self.u.AttachThreadInput(me, other, False)
        return bool(ok) or self.u.GetForegroundWindow() == h

    def close(self, h: int) -> bool:
        return bool(self.u.PostMessageW(h, 0x0010, 0, 0))

    def minimize(self, h: int) -> bool:
        return bool(self.u.ShowWindowAsync(h, 7))

    def restore(self, h: int) -> bool:
        return bool(self.u.IsWindow(h) and self.u.ShowWindowAsync(h, 4))

    def rect(self, h: int) -> tuple[int, int, int, int]:
        r = self.w.RECT()
        if not (self.dwm and self.dwm.DwmGetWindowAttribute(h, 9, self.c.byref(r), self.c.sizeof(r)) == 0):
            self.u.GetWindowRect(h, self.c.byref(r))
        return r.left, r.top, r.right, r.bottom

    def monitor(self, h: int) -> tuple[int, int, int, int]:
        c, w = self.c, self.w

        class MI(c.Structure):
            _fields_ = [("cbSize", w.DWORD), ("rcMonitor", w.RECT), ("rcWork", w.RECT), ("dwFlags", w.DWORD)]

        self.u.MonitorFromWindow.restype, self.u.MonitorFromWindow.argtypes = w.HMONITOR, (w.HWND, w.DWORD)
        self.u.GetMonitorInfoW.restype, self.u.GetMonitorInfoW.argtypes = w.BOOL, (w.HMONITOR, c.POINTER(MI))
        mi = MI()
        mi.cbSize = c.sizeof(MI)
        self.u.GetMonitorInfoW(self.u.MonitorFromWindow(h or None, 2), c.byref(mi))
        r = mi.rcMonitor
        return r.left, r.top, r.right, r.bottom

    def monitors(self) -> list[tuple[int, int, int, int]]:
        """Every monitor's rect, primary first (r2-desk: 'the other monitor')."""
        c, w = self.c, self.w
        out: list[tuple[int, int, int, int]] = []
        CB = c.WINFUNCTYPE(w.BOOL, w.HMONITOR, w.HDC, c.POINTER(w.RECT), w.LPARAM)

        def cb(_m, _d, r, _l):
            out.append((r.contents.left, r.contents.top, r.contents.right, r.contents.bottom))
            return True

        self.u.EnumDisplayMonitors.restype, self.u.EnumDisplayMonitors.argtypes = w.BOOL, (w.HDC, c.c_void_p, CB, w.LPARAM)
        self.u.EnumDisplayMonitors(None, None, CB(cb), 0)
        out.sort(key=lambda r: (r[0] != 0 or r[1] != 0, r[0], r[1]))
        return out

    # screen grab: physical pixels via per-thread DPI awareness, downscaled in GDI (HALFTONE), BGRA top-down
    def capture(self, region: str, max_side: int, rect: tuple[int, int, int, int] | None = None) -> tuple[int, int, bytes]:
        c, w, u = self.c, self.w, self.u
        f = getattr(u, "SetThreadDpiAwarenessContext", None)
        if f is not None:
            f.restype, f.argtypes = c.c_void_p, (c.c_void_p,)
        old = f(c.c_void_p(-4)) if f is not None else None
        try:
            h = self.foreground()
            l, t, r, b = rect if rect else self.rect(h) if region == "active" and h else self.monitor(h)
            return self.grab(l, t, r, b, max_side)
        finally:
            if f is not None and old:
                f(old)

    def grab(self, l: int, t: int, r: int, b: int, max_side: int) -> tuple[int, int, bytes]:
        c, w = self.c, self.w
        sw, sh = r - l, b - t
        if sw < 2 or sh < 2:
            raise OSError("nothing to capture")
        k = min(1.0, max_side / max(sw, sh))
        dw, dh = max(1, round(sw * k)), max(1, round(sh * k))
        g = c.WinDLL("gdi32")

        def p(fn, res, *args):
            fn.restype, fn.argtypes = res, args

        p(self.u.GetDC, w.HDC, w.HWND)
        p(self.u.ReleaseDC, c.c_int, w.HWND, w.HDC)
        p(g.CreateCompatibleDC, w.HDC, w.HDC)
        p(g.CreateCompatibleBitmap, w.HBITMAP, w.HDC, c.c_int, c.c_int)
        p(g.SelectObject, w.HGDIOBJ, w.HDC, w.HGDIOBJ)
        p(g.SetStretchBltMode, c.c_int, w.HDC, c.c_int)
        p(g.SetBrushOrgEx, w.BOOL, w.HDC, c.c_int, c.c_int, c.c_void_p)
        p(g.StretchBlt, w.BOOL, w.HDC, c.c_int, c.c_int, c.c_int, c.c_int, w.HDC, c.c_int, c.c_int, c.c_int, c.c_int, w.DWORD)
        p(g.GetDIBits, c.c_int, w.HDC, w.HBITMAP, w.UINT, w.UINT, c.c_void_p, c.c_void_p, w.UINT)
        p(g.DeleteObject, w.BOOL, w.HGDIOBJ)
        p(g.DeleteDC, w.BOOL, w.HDC)

        class BIH(c.Structure):
            _fields_ = [("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG), ("biPlanes", w.WORD), ("biBitCount", w.WORD),
                        ("biCompression", w.DWORD), ("biSizeImage", w.DWORD), ("biXPelsPerMeter", w.LONG), ("biYPelsPerMeter", w.LONG),
                        ("biClrUsed", w.DWORD), ("biClrImportant", w.DWORD), ("pad", w.DWORD * 3)]

        sdc = self.u.GetDC(None)
        mdc = g.CreateCompatibleDC(sdc)
        bmp = g.CreateCompatibleBitmap(sdc, dw, dh)
        try:
            old = g.SelectObject(mdc, bmp)
            g.SetStretchBltMode(mdc, 4)
            g.SetBrushOrgEx(mdc, 0, 0, None)
            ok = g.StretchBlt(mdc, 0, 0, dw, dh, sdc, l, t, sw, sh, 0x00CC0020 | 0x40000000)
            g.SelectObject(mdc, old)
            if not ok:
                raise OSError("screen copy failed")
            bi = BIH()
            bi.biSize, bi.biWidth, bi.biHeight, bi.biPlanes, bi.biBitCount = 40, dw, -dh, 1, 32
            buf = c.create_string_buffer(dw * dh * 4)
            if g.GetDIBits(mdc, bmp, 0, dh, buf, c.byref(bi), 0) != dh:
                raise OSError("reading the screen copy failed")
            return dw, dh, buf.raw
        finally:
            g.DeleteObject(bmp)
            g.DeleteDC(mdc)
            self.u.ReleaseDC(None, sdc)

    # input / session
    def vk(self, code: int) -> None:
        self.u.keybd_event(code, 0, 1, 0)
        self.u.keybd_event(code, 0, 3, 0)

    def lock(self) -> bool:
        return bool(self.u.LockWorkStation())

    # clipboard
    def _open_clip(self, owner: int | None) -> None:
        for _ in range(20):
            if self.u.OpenClipboard(owner):
                return
            time.sleep(0.05)
        raise OSError("the clipboard is busy")

    def clip_get(self) -> str:
        if not self.u.IsClipboardFormatAvailable(13):
            return ""
        self._open_clip(None)
        try:
            h = self.u.GetClipboardData(13)
            if not h:
                return ""
            p = self.k.GlobalLock(h)
            try:
                return self.c.wstring_at(p) if p else ""
            finally:
                self.k.GlobalUnlock(h)
        finally:
            self.u.CloseClipboard()

    def clip_set(self, text: str) -> None:
        data = text.encode("utf-16-le") + b"\0\0"
        hw = self.u.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, -3, None, None, None)
        try:
            self._open_clip(hw)
            try:
                self.u.EmptyClipboard()
                h = self.k.GlobalAlloc(0x2, len(data))
                p = self.k.GlobalLock(h)
                self.c.memmove(p, data, len(data))
                self.k.GlobalUnlock(h)
                if not self.u.SetClipboardData(13, h):
                    self.k.GlobalFree(h)
                    raise OSError("couldn't set the clipboard")
            finally:
                self.u.CloseClipboard()
        finally:
            if hw:
                self.u.DestroyWindow(hw)

    # Core Audio master volume (IMMDeviceEnumerator -> IMMDevice -> IAudioEndpointVolume), None when unavailable
    def _fn(self, ptr, i: int, *args):
        c = self.c
        vt = c.cast(ptr, c.POINTER(c.POINTER(c.c_void_p)))[0]
        return c.WINFUNCTYPE(c.c_long, c.c_void_p, *args)(vt[i])

    def _epv(self):
        import uuid

        c = self.c

        def g(s):
            return (c.c_byte * 16).from_buffer_copy(uuid.UUID(s).bytes_le)

        ole = c.WinDLL("ole32")
        ole.CoInitializeEx.restype, ole.CoInitializeEx.argtypes = c.c_long, (c.c_void_p, c.c_ulong)
        ole.CoCreateInstance.restype = c.c_long
        ole.CoCreateInstance.argtypes = (c.c_void_p, c.c_void_p, c.c_ulong, c.c_void_p, c.POINTER(c.c_void_p))
        ole.CoInitializeEx(None, 0)
        en, dev, ep = c.c_void_p(), c.c_void_p(), c.c_void_p()
        clsid, iid_en, iid_ep = g("BCDE0395-E52F-467C-8E3D-C4579291692E"), g("A95664D2-9614-4F35-A746-DE8DB63617E6"), \
            g("5CDF2C82-841E-4546-9722-0CF74078229A")
        if ole.CoCreateInstance(c.byref(clsid), None, 1, c.byref(iid_en), c.byref(en)) < 0 or not en:
            raise OSError("no audio device enumerator")
        try:
            if self._fn(en, 4, c.c_uint, c.c_uint, c.POINTER(c.c_void_p))(en, 0, 1, c.byref(dev)) < 0 or not dev:
                raise OSError("no default audio device")
            try:
                if self._fn(dev, 3, c.c_void_p, c.c_ulong, c.c_void_p, c.POINTER(c.c_void_p))(dev, c.byref(iid_ep), 0x17, None, c.byref(ep)) < 0:
                    raise OSError("no endpoint volume")
            finally:
                self._fn(dev, 2)(dev)
        finally:
            self._fn(en, 2)(en)
        return ep

    def vol_get(self) -> float | None:
        try:
            ep = self._epv()
        except Exception:
            return None
        try:
            v = self.c.c_float()
            return v.value if self._fn(ep, 9, self.c.POINTER(self.c.c_float))(ep, self.c.byref(v)) >= 0 else None
        finally:
            self._fn(ep, 2)(ep)

    def vol_set(self, v: float) -> bool:
        try:
            ep = self._epv()
        except Exception:
            return False
        try:
            return self._fn(ep, 7, self.c.c_float, self.c.c_void_p)(ep, max(0.0, min(1.0, v)), None) >= 0
        finally:
            self._fn(ep, 2)(ep)

    # system
    def sysinfo(self) -> dict[str, Any]:
        c, w = self.c, self.w
        out: dict[str, Any] = {"uptime": _dur(self.k.GetTickCount64() / 1000)}

        class MS(c.Structure):
            _fields_ = [("dwLength", w.DWORD), ("dwMemoryLoad", w.DWORD)] + [(n, c.c_ulonglong) for n in (
                "total", "avail", "tpf", "apf", "tv", "av", "aev")]

        class PS(c.Structure):
            _fields_ = [("ac", c.c_ubyte), ("flag", c.c_ubyte), ("pct", c.c_ubyte), ("saver", c.c_ubyte), ("life", w.DWORD), ("full", w.DWORD)]

        m = MS()
        m.dwLength = c.sizeof(MS)
        if self.k.GlobalMemoryStatusEx(c.byref(m)):
            out["ram"] = {"used_gb": round((m.total - m.avail) / 2**30, 1), "total_gb": round(m.total / 2**30, 1), "pct": m.dwMemoryLoad}
        ps = PS()
        if self.k.GetSystemPowerStatus(c.byref(ps)):
            out["battery"] = "none" if ps.flag & 128 or ps.pct == 255 else {"pct": ps.pct, "plugged_in": ps.ac == 1}
        gpu = self.gpu()
        if gpu:
            out["gpu"] = gpu
        return out

    def gpu(self) -> list[str]:
        try:
            import winreg

            names: list[str] = []
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}") as h:
                for i in range(32):
                    try:
                        sub = winreg.EnumKey(h, i)
                    except OSError:
                        break
                    if not sub.isdigit():
                        continue
                    try:
                        with winreg.OpenKey(h, sub) as s:
                            n = str(winreg.QueryValueEx(s, "DriverDesc")[0])
                    except OSError:
                        continue
                    if n not in names and "basic display" not in n.lower() and "remote" not in n.lower():
                        names.append(n)
            return names
        except Exception:
            return []
