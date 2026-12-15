"""Claude Code companion: watch Claude Code through its hooks and let the avatar say what it's doing.

Install adds one small command per hook event to ~/.claude/settings.json (a backup goes to the Atelier data
folder first; the user's own hooks stay). Each command POSTs the hook's JSON to Atelier's local server with
curl and prints nothing, so it never answers or approves anything. Turning it off removes only our entries.
"""

from __future__ import annotations

import collections
import datetime as dt
import json
import ntpath
import os
import re
import shutil
import stat
import threading
import time
from pathlib import Path
from typing import Any

import db

MARK = "src=atelier-cc-hook"
EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Notification", "Stop", "SubagentStop", "PreCompact")
TOOL_EVENTS = ("PreToolUse", "PostToolUse")
BACKUP_DIR = db.ROOT_DIR / "backups" / "claude-settings"


def settings_path(home: Path | None = None) -> Path:
    return Path(home or Path.home()) / ".claude" / "settings.json"


def hook_command(port: int) -> str:
    url = f"http://127.0.0.1:{int(port)}/api/presence/claude?{MARK}"
    # -s: no progress or errors; -m 2: never hold Claude up; the server answers 204, so nothing reaches stdout.
    return f'curl -s -m 2 -X POST -H "Content-Type: application/json" --data-binary @- "{url}"'


def _ours(h: Any) -> bool:
    return isinstance(h, dict) and MARK in str(h.get("command") or "")


def _load(p: Path) -> tuple[dict[str, Any], bytes | None]:
    if not p.exists():
        return {}, None
    raw = p.read_bytes()
    if not raw.strip():
        return {}, raw
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{p} isn't valid JSON, so I left it alone ({exc.__class__.__name__}).") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{p} isn't a JSON object, so I left it alone.")
    if "hooks" in data and not isinstance(data["hooks"], dict):
        raise ValueError(f"'hooks' in {p} isn't an object, so I left it alone.")
    return data, raw


def _backup(raw: bytes | None, backup_dir: Path) -> str:
    if raw is None:
        return ""
    backup_dir.mkdir(parents=True, exist_ok=True)
    b = backup_dir / f"settings-{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    n = 1
    while b.exists():
        b = backup_dir / f"settings-{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}-{n}.json"
        n += 1
    b.write_bytes(raw)
    olds = sorted(backup_dir.glob("settings-*.json"))
    for o in olds[:-10]:  # keep the newest ten
        try:
            o.unlink()
        except OSError:
            pass
    return str(b)


def _save(p: Path, data: dict[str, Any]) -> None:
    target = p.resolve() if p.exists() else p  # a symlinked ~/.claude (dotfiles): write through to the real file
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = stat.S_IMODE(target.stat().st_mode) if target.exists() else None
    tmp = target.with_name(target.name + ".atelier-tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    if mode is not None:
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
    os.replace(tmp, target)


def _strip(hooks: dict[str, Any]) -> int:
    """Remove our entries in place; drop groups and events we emptied. Returns how many were removed."""
    n = 0
    for ev in list(hooks):
        groups = hooks[ev]
        if not isinstance(groups, list):
            continue
        keep = []
        for g in groups:
            if isinstance(g, dict) and isinstance(g.get("hooks"), list):
                before = len(g["hooks"])
                g["hooks"] = [h for h in g["hooks"] if not _ours(h)]
                n += before - len(g["hooks"])
                if not g["hooks"] and before:
                    continue
            keep.append(g)
        if keep:
            hooks[ev] = keep
        else:
            del hooks[ev]
    return n


def install(port: int, home: Path | None = None, backup_dir: Path | None = None) -> dict[str, Any]:
    p = settings_path(home)
    data, raw = _load(p)
    hooks = data.setdefault("hooks", {})
    before = json.dumps(hooks, sort_keys=True)
    _strip(hooks)
    cmd = {"type": "command", "command": hook_command(port), "timeout": 5}
    for ev in EVENTS:
        group: dict[str, Any] = {"hooks": [dict(cmd)]}
        if ev in TOOL_EVENTS:
            group = {"matcher": "*", **group}
        hooks.setdefault(ev, [])
        if not isinstance(hooks[ev], list):
            raise ValueError(f"hooks.{ev} in {p} isn't a list, so I left it alone.")
        hooks[ev].append(group)
    if json.dumps(hooks, sort_keys=True) == before:
        return {"ok": True, "changed": False, "path": str(p), "backup": ""}
    bk = _backup(raw, backup_dir or BACKUP_DIR)
    _save(p, data)
    return {"ok": True, "changed": True, "path": str(p), "backup": bk}


def uninstall(home: Path | None = None, backup_dir: Path | None = None) -> dict[str, Any]:
    p = settings_path(home)
    if not p.exists():
        return {"ok": True, "removed": 0, "path": str(p), "backup": ""}
    data, raw = _load(p)
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return {"ok": True, "removed": 0, "path": str(p), "backup": ""}
    n = _strip(hooks)
    if not n:
        return {"ok": True, "removed": 0, "path": str(p), "backup": ""}
    if not hooks:
        del data["hooks"]
    bk = _backup(raw, backup_dir or BACKUP_DIR)
    _save(p, data)
    return {"ok": True, "removed": n, "path": str(p), "backup": bk}


def installed(home: Path | None = None) -> dict[str, Any]:
    p = settings_path(home)
    try:
        data, _ = _load(p)
    except ValueError as exc:
        return {"installed": False, "error": str(exc), "path": str(p)}
    hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
    cmds = [h.get("command", "") for gs in hooks.values() if isinstance(gs, list) for g in gs if isinstance(g, dict)
            for h in (g.get("hooks") or []) if _ours(h)]
    port = None
    if cmds:
        m = re.search(r"127\.0\.0\.1:(\d+)/", cmds[0])
        port = int(m.group(1)) if m else None
    return {"installed": bool(cmds), "events": len(cmds), "port": port, "path": str(p),
            "curl": bool(shutil.which("curl"))}


# ---------------------------------------------------------------------------
# Secret scrubbing (local copy: everything Claude sends goes through this before captions, voice or logs)
# ---------------------------------------------------------------------------
_SECRET_PATTERNS = [
    re.compile(r"\b(?:sk-(?:or-v1-|ant-[a-z0-9]{2,8}-|proj-)?[A-Za-z0-9_\-]{16,})"),
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|hf_[A-Za-z0-9]{20,}|glpat-[A-Za-z0-9_\-]{16,})"),
    re.compile(r"\bxox[abposr]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"\bA(?:KIA|SIA)[A-Z0-9]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{6,}"),  # JWT
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]{0,4000}?-----END [A-Z ]*PRIVATE KEY-----"),
]
_KV = re.compile(r"(?i)\b([A-Za-z0-9_\-]{0,32}(?:pass(?:word|wd)?|secret|token|api[_-]?key|apikey|auth|credential|private[_-]?key|access[_-]?key)"
                 r"[A-Za-z0-9_\-]{0,16})(\s*[:=]\s*|\s+)(\"[^\"\n]{1,200}\"|'[^'\n]{1,200}'|[^\s\"'&;,]{3,200})")
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=\-]{8,}")
_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]{1,15}://)[^/\s:@]{1,64}:[^/\s@]{1,128}@")
_CURL_U = re.compile(r"(\s-u\s*|\s--user\s+)(\S+:\S+)")
_DB_P = re.compile(r"(\s-p)(?!\s)(\S{3,})")
_LONG = re.compile(r"\b[A-Za-z0-9+/_\-]{40,}={0,2}")


def redact(text: Any) -> str:
    t = str(text or "")
    for rx in _SECRET_PATTERNS:
        t = rx.sub("[secret]", t)
    t = _BEARER.sub(lambda m: m.group(1) + " [secret]", t)
    t = _USERINFO.sub(lambda m: m.group(1) + "[secret]@", t)
    t = _CURL_U.sub(lambda m: m.group(1) + "[secret]", t)
    t = _DB_P.sub(lambda m: m.group(1) + "[secret]", t)

    def kv(m: re.Match) -> str:
        key, sep, val = m.group(1), m.group(2), m.group(3)
        if sep.strip() == "" and not re.search(r"(?i)token|key|secret|pass", key):
            return m.group(0)
        if re.fullmatch(r"\d{1,6}", val.strip("\"'")) or val.lower() in ("none", "null", "true", "false", "first", "test"):
            return m.group(0)  # max_tokens=4096, "the secret: test first" stay readable
        if sep.strip() == "" and len(val) < 12:
            return m.group(0)
        return f"{key}{sep}[secret]"

    t = _KV.sub(kv, t)
    t = _LONG.sub(lambda m: m.group(0) if re.fullmatch(r"[a-f0-9]{40}", m.group(0)) or "/" in m.group(0) else "[secret]", t)
    return t


# ---------------------------------------------------------------------------
# Events -> captions
# ---------------------------------------------------------------------------
_EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
_READ_TOOLS = {"Read", "Grep", "Glob", "LS", "NotebookRead"}
_LOG: collections.deque = collections.deque(maxlen=400)
_LOCK = threading.Lock()
_LAST_READ: dict[str, float] = {}
_DAY: dict[str, Any] = {"date": "", "prompts": 0, "edits": 0, "files": set(), "commands": 0, "done": 0, "asks": 0}


def _clip(s: str, n: int) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def slim(ev: dict[str, Any]) -> dict[str, Any]:
    """Keep only what the avatar needs: never prompts, file contents or tool output."""
    ti = ev.get("tool_input") if isinstance(ev.get("tool_input"), dict) else {}
    out = {
        "event": str(ev.get("hook_event_name") or "")[:40],
        "session": str(ev.get("session_id") or "")[:12],
        "project": ntpath.basename(str(ev.get("cwd") or "").replace("/", "\\").rstrip("\\"))[:60],
        "tool": str(ev.get("tool_name") or "")[:40],
        "file": ntpath.basename(str(ti.get("file_path") or ti.get("notebook_path") or "").replace("/", "\\"))[:80],
        "command": redact(_clip(ti.get("command") or "", 120)),
        "description": redact(_clip(ti.get("description") or "", 100)),
        "pattern": redact(_clip(ti.get("pattern") or ti.get("query") or ti.get("url") or "", 60)),
        "message": redact(_clip(ev.get("message") or "", 160)),
        "ntype": str(ev.get("notification_type") or "")[:40],
        "source": str(ev.get("source") or ev.get("trigger") or "")[:20],
    }
    return out


def _short_cmd(cmd: str) -> str:
    c = re.sub(r"^(?:cd\s+\S+\s*&&\s*)+", "", cmd or "").strip()
    return _clip(c, 48)


def caption(s: dict[str, Any], now: float | None = None) -> dict[str, Any] | None:
    """-> {kind, text, speak, mood, alert} for one slimmed event, or None to stay quiet."""
    now = now or time.time()
    ev, tool, f = s["event"], s["tool"], s["file"]
    if ev == "UserPromptSubmit":
        return {"kind": "start", "text": "Claude's on it.", "speak": False, "mood": "thinking"}
    if ev == "PreToolUse":
        if tool in _EDIT_TOOLS:
            return {"kind": "edit", "text": f"Claude's editing {f or 'a file'}.", "speak": False, "mood": "thinking", "file": f}
        if tool in ("Bash", "PowerShell"):
            return {"kind": "run", "text": f"Claude's running {_short_cmd(s['command']) or 'a command'}.", "speak": False, "mood": "thinking"}
        if tool in _READ_TOOLS:
            key = s["session"]
            if now - _LAST_READ.get(key, 0) < 4:
                return None  # bursts of reads become one caption every 4 s
            _LAST_READ[key] = now
            return {"kind": "read", "text": f"Claude's reading {f or 'the code'}.", "speak": False, "mood": "calm"}
        if tool in ("WebFetch", "WebSearch"):
            return {"kind": "web", "text": "Claude's looking something up.", "speak": False, "mood": "thinking"}
        if tool in ("Task", "Agent"):
            return {"kind": "helper", "text": "Claude sent out a helper.", "speak": False, "mood": "excited"}
        if tool.startswith("mcp__"):
            return {"kind": "tool", "text": f"Claude's using {tool.split('__')[-1].replace('_', ' ')}.", "speak": False, "mood": "calm"}
        return {"kind": "tool", "text": f"Claude's using {tool or 'a tool'}.", "speak": False, "mood": "calm"} if tool else None
    if ev == "Notification":
        msg, nt = s["message"], s["ntype"]
        if nt == "permission_prompt" or re.search(r"permission|approve|allow", msg, re.I):
            what = re.sub(r"(?i)^claude needs your permission to use\s*", "", msg).strip(" .") or "go ahead"
            return {"kind": "ask", "text": f"Claude needs your OK: {_clip(what, 50)}?", "speak": True, "mood": "excited", "alert": True}
        if nt == "idle_prompt" or re.search(r"waiting for your input", msg, re.I):
            return {"kind": "waiting", "text": "Claude's waiting on you.", "speak": False, "mood": "calm", "alert": True}
        return {"kind": "note", "text": _clip(msg, 80) or "Claude has a note.", "speak": False, "mood": "calm"}
    if ev == "Stop":
        return {"kind": "done", "text": "Claude's done.", "speak": True, "mood": "happy"}
    if ev == "SubagentStop":
        return {"kind": "helper_done", "text": "A Claude helper finished.", "speak": False, "mood": "happy"}
    if ev == "PreCompact":
        return {"kind": "compact", "text": "Claude's tidying its memory.", "speak": False, "mood": "thinking", "glitch": True}
    if ev == "SessionStart" and s["source"] in ("", "startup"):
        return {"kind": "session", "text": f"Claude Code started{(' in ' + s['project']) if s['project'] else ''}.", "speak": False, "mood": "calm"}
    return None


def _count(s: dict[str, Any], cap: dict[str, Any] | None) -> None:
    today = dt.date.today().isoformat()
    if _DAY["date"] != today:
        _DAY.update(date=today, prompts=0, edits=0, files=set(), commands=0, done=0, asks=0)
    ev, tool = s["event"], s["tool"]
    if ev == "UserPromptSubmit":
        _DAY["prompts"] += 1
    elif ev == "PostToolUse" and tool in _EDIT_TOOLS:
        _DAY["edits"] += 1
        if s["file"]:
            _DAY["files"].add(s["file"])
    elif ev == "PostToolUse" and tool in ("Bash", "PowerShell"):
        _DAY["commands"] += 1
    if cap and cap["kind"] == "done":
        _DAY["done"] += 1
    if cap and cap["kind"] == "ask":
        _DAY["asks"] += 1


def handle(ev: dict[str, Any], publish=None, settings: dict[str, Any] | None = None) -> dict[str, Any] | None:
    if not isinstance(ev, dict):
        return None
    s = slim(ev)
    now = time.time()
    with _LOCK:
        cap = caption(s, now)
        _count(s, cap)
        if s["event"] in ("PostToolUse",) and s["tool"] in _EDIT_TOOLS:
            _LOG.append({"ts": now, "kind": "edited", "file": s["file"], "project": s["project"]})
        if cap:
            _LOG.append({"ts": now, "kind": cap["kind"], "text": cap["text"], "file": cap.get("file", ""), "project": s["project"]})
    if cap and publish:
        speak = bool(cap.get("speak")) and (settings or {}).get("claude_speak", True)
        try:
            publish("presence", cap["text"], kind="claude", cc=cap["kind"], speak=speak, mood=cap.get("mood"),
                    alert=bool(cap.get("alert")), glitch=bool(cap.get("glitch")), project=s["project"], session=s["session"])
        except Exception:
            pass
    return cap


def since(ts: float) -> list[dict[str, Any]]:
    with _LOCK:
        return [dict(e) for e in _LOG if e["ts"] > ts]


def status(home: Path | None = None) -> dict[str, Any]:
    with _LOCK:
        day = {**_DAY, "files": sorted(_DAY["files"])[:40]}
        recent = [dict(e) for e in list(_LOG)[-30:]]
    return {**installed(home), "today": day, "recent": recent}
