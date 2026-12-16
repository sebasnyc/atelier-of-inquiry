"""Trusted actions and the action timeline.

Permissions: a mode (auto / ask / chat), a level per tool (always / ask / never) and "always allow" scopes that the
user grants after a first yes: one app, one folder or one site. Locking the PC, closing apps, deleting and anything
that matches a dangerous-command pattern always ask, whatever the mode or level says.

Timeline: every action the agent took or staged, in a small SQLite file, with undo where it can be done safely
(volume, media, timers, reminders, memories, focus mode; an opened app is undone by a close that still asks)."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import db

TRUST_PATH = db.ROOT_DIR / "agent_trust.json"
TIMELINE_PATH = db.ROOT_DIR / "agent_timeline.sqlite"
MODES = ("auto", "ask", "chat")
LEVELS = ("always", "ask", "never")
_LOCK = threading.Lock()

# Never run without a fresh yes: locking, closing, deleting, installing.
ALWAYS_ASK = frozenset({"lock_screen", "close_window", "apply_update", "forget_memory"})
_RISKY_NAME = re.compile(r"delete|remove|forget|erase|wipe|send|email_send|purchase|buy|pay|close|lock|kill|uninstall|format|shutdown|restart", re.I)

# Pending-action names -> the tool that stages them.
ACTION_TOOL = {"rebuild_static_public": "rebuild_site", "index_vault_folder": "index_notes_folder", "memory_forget": "forget_memory",
               "memory_edit": "edit_memory", "memory_approve": "remember", "memory_dismiss": "remember"}

# Dangerous text in any argument forces Ask (own list; idea from goose's security patterns).
DANGEROUS = [
    ("download_and_run", r"(?:iwr|irm|invoke-webrequest|invoke-restmethod|curl|wget)\b[^\n|]*\|\s*(?:iex|invoke-expression|sh|bash|python|pwsh|powershell)\b"),
    ("encoded_command", r"(?:powershell|pwsh)(?:\.exe)?\b[^\n]*\s-(?:e|enc|encodedcommand)\s+[a-z0-9+/=]{16,}"),
    ("base64_to_shell", r"base64\s+(?:-d|--decode)[^\n|]*\|\s*(?:sh|bash|zsh)"),
    ("format_drive", r"\bformat(?:\.com)?\s+[a-z]:|\bdiskpart\b|\bmkfs\b"),
    ("delete_everything", r"\brm\s+-[a-z]*r[a-z]*f?\s+(?:/|~|\$home|\*)|\b(?:del|erase)\s+/[sq]\b|\brmdir\s+/s\b|remove-item\b[^\n]*-recurse"),
    ("hosts_file", r"(?:system32[\\/]+drivers[\\/]+etc[\\/]+hosts|/etc/hosts)"),
    ("kill_security", r"(?:set-mppreference[^\n]*disable|stop-service[^\n]*(?:windefend|sense)|taskkill[^\n]*(?:msmpeng|defender))"),
    ("reverse_shell", r"(?:\bnc(?:at)?\b[^\n]*\s-e\s|/dev/tcp/|socket\.socket\([^\n]*connect)"),
    ("registry_delete", r"\breg(?:\.exe)?\s+delete\b|remove-itemproperty\b"),
    ("boot_config", r"\bbcdedit\b|\bvssadmin\s+delete\b"),
]
_DANGER = [(n, re.compile(p, re.I)) for n, p in DANGEROUS]


# ---------------------------------------------------------------------------
# Permission store
# ---------------------------------------------------------------------------
def _default() -> dict[str, Any]:
    return {"mode": "ask", "levels": {}, "scopes": {}}


def load() -> dict[str, Any]:
    try:
        d = json.loads(Path(TRUST_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    out = _default()
    if isinstance(d, dict):
        if d.get("mode") in MODES:
            out["mode"] = d["mode"]
        if isinstance(d.get("levels"), dict):
            out["levels"] = {str(k): v for k, v in d["levels"].items() if v in LEVELS}
        if isinstance(d.get("scopes"), dict):
            out["scopes"] = {str(k): sorted({str(x) for x in v if isinstance(x, str)})[:200] for k, v in d["scopes"].items() if isinstance(v, list)}
    return out


def _save(d: dict[str, Any]) -> None:
    p = Path(TRUST_PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, p)


def mode() -> str:
    return load()["mode"]


def update(patch: dict[str, Any]) -> dict[str, Any]:
    """Patch {mode?, levels?: {tool: level}, allow?: {tool, scope}, forget?: {tool, scope?}}. Returns the new state."""
    if not isinstance(patch, dict):
        raise ValueError("Send an object.")
    with _LOCK:
        d = load()
        if "mode" in patch:
            if patch["mode"] not in MODES:
                raise ValueError("mode must be auto, ask or chat")
            d["mode"] = patch["mode"]
        for k, v in (patch.get("levels") or {}).items():
            if v in ("", "default", None):  # df-screens: back to the mode's default
                d["levels"].pop(str(k), None)
                continue
            if v not in LEVELS:
                raise ValueError(f"level for {k} must be always, ask or never")
            if v == "always" and is_always_ask(str(k)):
                v = "ask"
            d["levels"][str(k)] = v
        a = patch.get("allow")
        if isinstance(a, dict) and a.get("tool") and a.get("scope"):
            if not is_always_ask(str(a["tool"])):
                d["scopes"].setdefault(str(a["tool"]), [])
                if a["scope"] not in d["scopes"][str(a["tool"])]:
                    d["scopes"][str(a["tool"])].append(str(a["scope"])[:300])
        f = patch.get("forget")
        if isinstance(f, dict) and f.get("tool"):
            t = str(f["tool"])
            if f.get("scope"):
                d["scopes"][t] = [s for s in d["scopes"].get(t, []) if s != f["scope"]]
            else:
                d["scopes"].pop(t, None)
                d["levels"].pop(t, None)
        _save(d)
    return state()


def state() -> dict[str, Any]:
    d = load()
    try:
        import atelier_tools as tools

        names = tools.names()
    except Exception:
        names = []
    return {**d, "always_ask": sorted(ALWAYS_ASK), "tools": [{"name": n, "level": level(n, d), "always_asks": is_always_ask(n)} for n in names]}


def is_always_ask(tool: str) -> bool:
    return tool in ALWAYS_ASK or bool(_RISKY_NAME.search(tool or ""))


def level(tool: str, d: dict[str, Any] | None = None) -> str:
    d = d or load()
    if d["mode"] == "chat":
        return "never"
    return d["levels"].get(tool, "ask" if is_always_ask(tool) else "")


def danger(args: Any) -> str:
    """Name of the first dangerous pattern found in any argument text, else ''."""
    text = json.dumps(args, ensure_ascii=False, default=str) if not isinstance(args, str) else args
    for n, rx in _DANGER:
        if rx.search(text):
            return n
    return ""


def tool_for_action(action: str) -> str:
    if action in ACTION_TOOL:
        return ACTION_TOOL[action]
    return action[3:] if action.startswith("pc_") else action


def _host(u: str) -> str:
    h = (urlsplit(u).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def _norm_path(p: str) -> str:
    return os.path.normcase(os.path.normpath(p)).rstrip("\\/")


def scope_of(tool: str, params: dict[str, Any]) -> str:
    """'app:spotify' / 'site:arxiv.org' / 'folder:c:\\users\\me\\documents' for the thing an action touches, or ''."""
    p = params or {}
    if tool == "open_app" and p.get("name"):
        return "app:" + " ".join(str(p["name"]).lower().split())
    url = str(p.get("url") or p.get("target") or "")
    if tool in ("open_url", "open_external") and re.match(r"^https?://", url, re.I):
        h = _host(url)
        return "site:" + h if h else ""
    path = str(p.get("path") or (p.get("target") if tool == "open_external" else "") or "")
    if tool in ("open_path", "open_external") and path:
        q = Path(path)
        folder = q if (q.exists() and q.is_dir()) else q.parent
        return "folder:" + _norm_path(str(folder))
    return ""


def _scope_ok(tool: str, scope: str, d: dict[str, Any]) -> bool:
    if not scope:
        return False
    allowed = d["scopes"].get(tool, [])
    if scope in allowed:
        return True
    if scope.startswith("folder:"):
        here = scope[7:]
        return any(a.startswith("folder:") and (here == a[7:] or here.startswith(a[7:] + os.sep)) for a in allowed)
    if scope.startswith("site:"):
        h = scope[5:]
        return any(a.startswith("site:") and h.endswith("." + a[5:]) for a in allowed)
    return False


def decide(tool: str, params: dict[str, Any] | None = None) -> str:
    """'allow' (run now), 'ask' (needs the user's OK) or 'never' for a staged action of `tool`."""
    d = load()
    if d["mode"] == "chat":
        return "never"
    lv = d["levels"].get(tool, "")
    if lv == "never":
        return "never"
    if is_always_ask(tool) or danger(params or {}):
        return "ask"
    if lv == "always" or _scope_ok(tool, scope_of(tool, params or {}), d):
        return "allow"
    if lv == "ask":
        return "ask"
    return "allow" if d["mode"] == "auto" else "ask"


def free_allowed(tool: str) -> str:
    """For tools that run immediately: 'run', 'ask' (the user set Ask) or 'never'."""
    lv = level(tool)
    return "never" if lv == "never" else "ask" if lv == "ask" else "run"


def offer(tool: str, params: dict[str, Any]) -> dict[str, Any] | None:
    """After a first yes: what 'always allow' would cover, or None when the action must keep asking."""
    if is_always_ask(tool) or danger(params or {}):
        return None
    sc = scope_of(tool, params or {})
    if not sc:
        return None
    kind, _, what = sc.partition(":")
    label = {"app": f"Always allow opening {what}", "site": f"Always allow opening links on {what}",
             "folder": f"Always allow opening files in {Path(what).name or what}"}.get(kind, "Always allow this")
    return {"tool": tool, "scope": sc, "label": label}


# ---------------------------------------------------------------------------
# Timeline
# ---------------------------------------------------------------------------
_SECRETISH = re.compile(r"key|token|secret|password|passwd|auth", re.I)


def _db() -> sqlite3.Connection:
    p = Path(TIMELINE_PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(p), timeout=5)
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS timeline (id INTEGER PRIMARY KEY AUTOINCREMENT, t TEXT, tool TEXT, args TEXT, summary TEXT,
                 ok INTEGER, how TEXT, job TEXT, undo TEXT, undone INTEGER DEFAULT 0)""")
    return c


def _safe_args(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in (args or {}).items():
        if _SECRETISH.search(str(k)):
            out[k] = "<hidden>"
        elif tool == "set_clipboard" and k == "text":
            out["chars"] = len(str(v))
        else:
            s = v if isinstance(v, (int, float, bool)) else str(v)[:200]
            out[k] = s
    return out


def record(tool: str, args: dict[str, Any], summary: str, ok: bool = True, how: str = "ran", job: str = "",
           undo: dict[str, Any] | None = None) -> int:
    """how: ran | auto | approved | staged | declined | blocked | undo | failed."""
    with _LOCK:
        c = _db()
        try:
            cur = c.execute("INSERT INTO timeline (t, tool, args, summary, ok, how, job, undo) VALUES (?,?,?,?,?,?,?,?)",
                            (dt.datetime.now().isoformat(timespec="seconds"), tool, json.dumps(_safe_args(tool, args), ensure_ascii=False),
                             str(summary or "")[:200], int(bool(ok)), how, job, json.dumps(undo) if undo else ""))
            c.commit()
            c.execute("DELETE FROM timeline WHERE id <= (SELECT MAX(id) - 2000 FROM timeline)")
            c.commit()
            return int(cur.lastrowid)
        finally:
            c.close()


def timeline(limit: int = 50, job: str = "") -> list[dict[str, Any]]:
    c = _db()
    try:
        sql = "SELECT * FROM timeline" + (" WHERE job = ?" if job else "") + " ORDER BY id DESC LIMIT ?"
        rows = c.execute(sql, ((job,) if job else ()) + (max(1, min(int(limit), 500)),)).fetchall()
    finally:
        c.close()
    out = []
    for r in rows:
        d = dict(r)
        d["args"] = json.loads(d["args"] or "{}")
        d["can_undo"] = bool(d.pop("undo")) and not d["undone"]
        d["ok"] = bool(d["ok"])
        d["undone"] = bool(d["undone"])
        out.append(d)
    return out


def _get(eid: int) -> dict[str, Any] | None:
    c = _db()
    try:
        r = c.execute("SELECT * FROM timeline WHERE id = ?", (int(eid),)).fetchone()
        return dict(r) if r else None
    finally:
        c.close()


def _mark_undone(eid: int) -> None:
    with _LOCK:
        c = _db()
        try:
            c.execute("UPDATE timeline SET undone = 1 WHERE id = ?", (int(eid),))
            c.commit()
        finally:
            c.close()


# --- undo -------------------------------------------------------------------
def capture(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    """State to remember before a tool runs, so it can be undone (e.g. the volume before a change)."""
    if tool in ("set_volume", "volume_step") and str((args or {}).get("direction", "")).lower() != "mute":
        try:
            import atelier_pc as pc

            w = pc.win()
            v = w.vol_get() if w else None
            if v is not None:
                return {"volume": round(float(v) * 100)}
        except Exception:
            pass
    return {}


def _parse(result: Any) -> Any:
    if isinstance(result, str):
        try:
            return json.loads(result)
        except ValueError:
            return result
    return result


def undo_for(tool: str, args: dict[str, Any], result: Any, ctx: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """How to undo a tool that ran (result: its result text/dict, or a confirm handler's dict)."""
    ctx, a, r = ctx or {}, args or {}, _parse(result)
    if tool in ("set_volume", "volume_step"):
        if str(a.get("direction", "")).lower() == "mute":
            return {"kind": "tool", "tool": "volume_step", "args": {"direction": "mute"}, "label": "toggle mute back"}
        if "volume" in ctx:
            return {"kind": "tool", "tool": "set_volume", "args": {"percent": ctx["volume"]}, "label": f"volume back to {ctx['volume']}%"}
        return None
    if tool == "media_control":
        back = {"next": "previous", "previous": "next", "play_pause": "play_pause"}.get(str(a.get("action", "")).lower())
        return {"kind": "tool", "tool": "media_control", "args": {"action": back}, "label": back.replace("_", "/")} if back else None
    if tool == "set_timer" and isinstance(r, dict) and r.get("timer_id"):
        return {"kind": "tool", "tool": "cancel_timer", "args": {"id": r["timer_id"]}, "label": "cancel the timer"}
    if tool == "add_reminder" and isinstance(r, dict) and r.get("mem_id"):
        return {"kind": "reminder", "mem_id": r["mem_id"], "label": "delete the reminder"}
    if tool == "remember":
        m = re.search(r"#(\d+)", r if isinstance(r, str) else json.dumps(r))
        return {"kind": "memory", "mem_id": int(m.group(1)), "label": "forget it again"} if m else None
    if tool == "focus_mode":
        return {"kind": "tool", "tool": "end_focus_mode", "args": {}, "label": "end focus mode"}
    if tool == "open_app" and isinstance(r, dict) and r.get("opened"):
        return {"kind": "close", "title": str(r["opened"]), "label": f"close {r['opened']} (asks first)"}
    if tool == "agent_run_tool" and isinstance(r, dict):
        return undo_for(str(r.get("tool", "")), r.get("args") or {}, r.get("result"), ctx)
    return None


def undo(conn: sqlite3.Connection, eid: int) -> dict[str, Any]:
    """Undo one timeline entry. Closing an app is staged (asks), never done directly."""
    e = _get(eid)
    if not e:
        return {"ok": False, "say": "I can't find that action."}
    if e["undone"]:
        return {"ok": False, "say": "That's already undone."}
    spec = json.loads(e["undo"]) if e["undo"] else None
    if not spec:
        return {"ok": False, "say": f"I can't undo {e['tool'].replace('_', ' ')}."}
    import atelier_tools as tools

    pend: list[dict[str, Any]] = []
    k = spec.get("kind")
    try:
        if k == "tool":
            r = tools.run(conn, spec["tool"], spec.get("args") or {})
            if not r["ok"]:
                return {"ok": False, "say": f"Undo failed: {r['summary']}"}
        elif k == "reminder":
            import atelier_scheduler as sched
            import jarvis_engine as je

            sched.cancel_for_memory(conn, int(spec["mem_id"]))
            je.delete_memory(conn, int(spec["mem_id"]))
        elif k == "memory":
            import jarvis_engine as je

            je.delete_memory(conn, int(spec["mem_id"]))
        elif k == "close":
            r = tools.run(conn, "close_window", {"title": spec["title"]})
            pend = r.get("pending_actions") or []
            if not pend:
                return {"ok": False, "say": f"Couldn't find a {spec['title']} window to close."}
        else:
            return {"ok": False, "say": "I can't undo that."}
    except Exception as exc:
        return {"ok": False, "say": f"Undo failed: {str(exc)[:120]}"}
    _mark_undone(eid)
    record(e["tool"], {"undo_of": eid}, spec.get("label", "undone"), True, "undo", e.get("job") or "")
    say = f"Closing {spec['title']} needs your OK on screen." if pend else f"Undone: {spec.get('label', e['tool'])}."
    return {"ok": True, "say": say, "pending_actions": pend}


def after_confirm(action: str, params: dict[str, Any], result: Any, always: bool = False, ok: bool = True) -> dict[str, Any]:
    """Called when the user confirms a staged action on screen: log it, grant 'always' if asked, and offer it otherwise."""
    tool = tool_for_action(action)
    eid = record(tool, params or {}, json.dumps(result, default=str)[:160] if not isinstance(result, str) else result[:160], ok, "approved",
                 undo=undo_for(tool, params or {}, result) if ok else None)
    out: dict[str, Any] = {"timeline_id": eid}
    if action == "agent_run_tool":  # df-screens: "always allow" covers the tool the wrapper ran
        tool, params = str((params or {}).get("tool") or ""), (params or {}).get("args") or {}
    off = offer(tool, params or {})
    if off and ok:
        if always:
            update({"allow": {"tool": off["tool"], "scope": off["scope"]}})
            out["always"] = off
        elif not _scope_ok(tool, off["scope"], load()):
            out["offer_always"] = off
    return out


# ---------------------------------------------------------------------------
# df-screens: plain words for approval cards and the trust settings page
# ---------------------------------------------------------------------------
# Seconds an approval card stays answerable. Matches the spoken-yes window in orb.html / index.html (answerPending, 60 s).
APPROVAL_TIMEOUT_S = 60

TITLES = {
    "open_app": "Open apps", "open_url": "Open web links", "open_path": "Open files and folders", "open_external": "Open links and files",
    "set_clipboard": "Copy to the clipboard", "close_window": "Close apps", "lock_screen": "Lock the PC", "focus_mode": "Focus mode",
    "end_focus_mode": "End focus mode", "media_control": "Play, pause, skip music", "set_volume": "Set the volume", "volume_step": "Turn the volume up or down",
    "focus_window": "Switch windows", "window_controls": "Move, resize, minimise windows", "click_element": "Click buttons in apps",
    "type_into": "Type into apps", "apply_update": "Install updates", "check_updates": "Check for updates", "backup_library": "Back up the library",
    "forget_memory": "Forget memories", "edit_memory": "Change memories", "remember": "Remember things", "add_reminder": "Add reminders",
    "complete_reminder": "Tick off reminders", "set_timer": "Set timers", "cancel_timer": "Cancel timers", "ingest_arxiv": "Download arXiv papers",
    "rebuild_site": "Rebuild the public website", "index_notes_folder": "Scan a notes folder", "append_daily": "Write in the daily note",
    "plan_today": "Plan the day", "arxiv_watch_add": "Watch arXiv topics", "web_lookup": "Look things up on the web",
    "screen_context": "Read the screen", "get_clipboard": "Read the clipboard", "clipboard_history": "Read clipboard history",
    "mail_unread": "Read unread mail", "calendar_today": "Read today's calendar", "calendar_next": "Read the next event",
}
# Tools that only read or look things up: listed apart on the settings page.
_READS = re.compile(r"^(?:search_|read_|recall|list_|get_|citations_|system_|active_app|calc|arxiv_updates|new_on_arxiv|memory_search|"
                    r"calendar_|mail_|cards_due|study_stats|reading_trail|course_shelf|ask_library|math_|explain_back|check_updates|screen_context)")


def title_for(tool: str) -> str:
    return TITLES.get(tool) or (tool or "action").replace("_", " ").capitalize()


def _clip(s: Any, n: int = 60) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def plain(tool: str, params: dict[str, Any] | None, label: str = "") -> str:
    """'Open Spotify', 'Lock your PC', 'Close the window “Chrome”' — what an action will do, in plain words."""
    p = params or {}
    if tool == "open_app" and p.get("name"):
        return f"Open {_clip(p['name'], 50)}"
    if tool in ("open_url", "open_external") and re.match(r"^https?://", str(p.get("url") or p.get("target") or ""), re.I):
        h = _host(str(p.get("url") or p.get("target")))
        return f"Open {h} in your browser" if h else "Open a web link"
    if tool in ("open_path", "open_external") and (p.get("path") or p.get("target")):
        name = Path(str(p.get("path") or p.get("target"))).name or str(p.get("path") or p.get("target"))
        return f"Open {_clip(name, 50)}"
    if tool == "set_clipboard":
        n = len(str(p.get("text") or ""))
        return f"Copy {n} character{'s' if n != 1 else ''} to your clipboard" if n else "Copy text to your clipboard"
    if tool == "close_window":
        return f"Close “{_clip(p.get('title'), 50)}”" if p.get("title") else "Close a window"
    if tool == "lock_screen":
        return "Lock your PC"
    if tool == "focus_mode":
        m = p.get("minutes")
        return f"Start focus mode for {m} minutes" if m else "Start focus mode"
    if tool == "apply_update":
        return "Install the update and restart Atelier"
    if tool == "forget_memory":
        return "Forget a memory" + (f": {_clip(label.split(':', 1)[-1], 60)}" if ":" in label else "")
    if tool == "edit_memory":
        return "Change a memory"
    if tool == "remember":
        return "Save what I learned from this conversation" if "Keep nothing" not in label else "Keep nothing from this conversation"
    if tool == "ingest_arxiv":
        return f"Download and file arXiv:{p.get('arxiv_id')}" if p.get("arxiv_id") else "Download and file an arXiv paper"
    if tool == "rebuild_site":
        return "Rebuild the public website"
    if tool == "index_notes_folder":
        return f"Scan the notes folder {Path(str(p.get('folder') or '')).name or 'you picked'}"
    if tool == "click_element":
        return f"Click “{_clip(p.get('name') or p.get('element') or p.get('label'), 40)}”" if (p.get("name") or p.get("element") or p.get("label")) else "Click a button in an app"
    if tool == "type_into":
        return "Type into an app"
    if label:
        return _clip(label, 90)
    return title_for(tool)


def describe(action: str, params: dict[str, Any] | None = None, label: str = "") -> dict[str, Any]:
    """Everything an approval card needs for one staged action. can_always is False for actions that must always ask."""
    params = params or {}
    tool, real = tool_for_action(action), params
    if action == "agent_run_tool":
        tool, real = str(params.get("tool") or ""), params.get("args") if isinstance(params.get("args"), dict) else {}
    off = offer(tool, real)
    bad = danger(real)
    why = ("This always asks first." if is_always_ask(tool) else
           "This looks risky, so it always asks first." if bad else "")
    return {"action": action, "tool": tool, "title": plain(tool, real, label), "detail": _clip(label, 160) if label else "",
            "can_always": bool(off), "always_label": off["label"] if off else "", "scope": off["scope"] if off else "",
            "always_asks": is_always_ask(tool) or bool(bad), "why": why, "timeout_s": APPROVAL_TIMEOUT_S}


def effective(tool: str, d: dict[str, Any] | None = None) -> str:
    """What happens when the agent wants `tool` with no special scope: 'allow', 'ask' or 'never'."""
    d = d or load()
    if d["mode"] == "chat" or d["levels"].get(tool) == "never":
        return "never"
    if is_always_ask(tool):
        return "ask"
    lv = d["levels"].get(tool, "")
    if lv == "always":
        return "allow"
    if lv == "ask":
        return "ask"
    return "allow" if d["mode"] == "auto" else "ask"


def screen_state() -> dict[str, Any]:
    """state() plus plain titles, the effective result per tool and labelled always-allow scopes, for the settings page."""
    st = state()
    d = {k: st[k] for k in ("mode", "levels", "scopes")}
    for t in st["tools"]:
        t["title"] = title_for(t["name"])
        t["effective"] = effective(t["name"], d)
        t["reads"] = bool(_READS.match(t["name"]))
    scopes = []
    for tool, lst in d["scopes"].items():
        for sc in lst:
            kind, _, what = sc.partition(":")
            nice = {"app": f"Open {what}", "site": f"Links on {what}", "folder": f"Files in {what}"}.get(kind, sc)
            scopes.append({"tool": tool, "scope": sc, "label": nice, "title": title_for(tool)})
    st["scope_list"] = scopes
    st["approval_timeout_s"] = APPROVAL_TIMEOUT_S
    return st
