"""A.T.E.L.I.E.R. tools: JSON-schema function specs + handlers for the agent loop, safe calc with plasma helpers."""

from __future__ import annotations

import ast
import datetime as dt
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Any, Callable

import atelier_scheduler as sched
import db
import jarvis_engine as je
import rag_engine

_REG: dict[str, dict[str, Any]] = {}
CONFIRMED = {"open_external", "ingest_arxiv"}
_HANDLERS: dict[str, Callable[[sqlite3.Connection, dict[str, Any]], dict[str, Any]]] = {}
PLUGINS = ("atelier_pc", "atelier_screen", "atelier_hub", "atelier_semantic", "atelier_backup", "atelier_memory", "atelier_connectors", "atelier_study")
PLUGINS = PLUGINS + ("atelier_web", "atelier_agent")  # r2-agent: web lookup tool; agent loop's "run a tool set to Ask" handler


def confirm_handler(action: str) -> Callable:
    """Register fn(conn, params) -> dict, run when the user confirms a pending action named `action`."""
    def deco(fn: Callable) -> Callable:
        _HANDLERS[action] = fn
        CONFIRMED.add(action)
        return fn
    return deco


def tool(name: str, desc: str, props: dict[str, dict] | None = None, req: tuple[str, ...] = ()) -> Callable:
    def deco(fn: Callable) -> Callable:
        _REG[name] = {"fn": fn, "props": props or {}, "req": req, "spec": {"type": "function", "function": {
            "name": name, "description": desc,
            "parameters": {"type": "object", "properties": props or {}, "required": list(req)}}}}
        return fn
    return deco


def _s(desc: str, **kw: Any) -> dict:
    return {"type": "string", "description": desc, **kw}


def _i(desc: str, **kw: Any) -> dict:
    return {"type": "integer", "description": desc, **kw}


def specs(names: list[str] | None = None) -> list[dict]:
    return [v["spec"] for k, v in _REG.items() if names is None or k in names]


def names() -> list[str]:
    return list(_REG)


def _coerce(props: dict[str, dict], args: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in (args or {}).items():
        sch = props.get(k)
        if sch is None or v is None:
            continue
        t = sch.get("type")
        try:
            if t == "integer":
                v = int(float(v))
            elif t == "number":
                v = float(v)
            elif t == "boolean":
                v = v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "on")
            elif t == "array":
                if isinstance(v, str):
                    v = [x.strip(" -•\t") for x in re.split(r"[\n;,]", v) if x.strip(" -•\t")]
                v = [str(x) for x in v][:20]
            elif t == "string":
                v = str(v)[:2000]
        except (TypeError, ValueError):
            continue
        out[k] = v
    return out


def run(conn: sqlite3.Connection, name: str, args: dict[str, Any]) -> dict[str, Any]:
    t = _REG.get(name)
    if t is None:
        return {"ok": False, "result": f"error: no tool named {name}. Available: {', '.join(_REG)}", "summary": "unknown tool"}
    a = _coerce(t["props"], args if isinstance(args, dict) else {})
    miss = [k for k in t["req"] if a.get(k) in (None, "", [])]
    if miss:
        return {"ok": False, "result": f"error: missing {', '.join(miss)}", "summary": f"missing {', '.join(miss)}"}
    try:
        r = t["fn"](conn, **a) or {}
    except Exception as exc:
        return {"ok": False, "result": f"error: {exc}"[:400], "summary": str(exc)[:80]}
    res = r.get("result", "")
    txt = res if isinstance(res, str) else json.dumps(res, ensure_ascii=False, default=str)
    ok = not txt.startswith("error:")
    if len(txt) > 3500:
        txt = txt[:3500] + "…(truncated)"
    return {"ok": ok, "result": txt, "summary": r.get("summary") or "done",
            **{k: r.get(k) or [] for k in ("ui_actions", "pending_actions", "paper_sources", "vault_sources")}}


def _ac():
    import atelier_companion

    return atelier_companion


# ---------------------------------------------------------------------------
# Library & notes
# ---------------------------------------------------------------------------
@tool("search_library", "Hybrid search over the user's library of papers and textbooks (indexed PDF passages). Returns chunk ids, paper ids, pages and snippets.",
      {"query": _s("What to look for"), "k": _i("Max passages (default 6)"), "domain": _s("Optional domain filter, e.g. 'Plasma Physics'")}, ("query",))
def t_search_library(conn, query: str, k: int = 6, domain: str = "") -> dict:
    hits = rag_engine.hybrid_search(conn, query, top_k=max(1, min(k, 12)), domain=domain)
    rows = [{"chunk_id": h["chunk_id"], "paper_id": h["paper_id"], "title": h["title"], "page": h["page_number"],
             "domain": h.get("domain"), "snippet": je._clip(h["text"], 420)} for h in hits]
    return {"result": rows or "no matches", "summary": f"{len(rows)} passages", "paper_sources": hits[:6]}


@tool("read_chunk", "Read full text from the library: a chunk by chunk_id, or a paper's page (paper_id + page), or a paper's abstract/opening (paper_id).",
      {"chunk_id": _i("Chunk id from search_library"), "paper_id": _i("Paper id"), "page": _i("Page number")})
def t_read_chunk(conn, chunk_id: int = 0, paper_id: int = 0, page: int = 0) -> dict:
    if chunk_id:
        rows = conn.execute("SELECT c.paper_id, c.page_number, c.text, p.title FROM paper_chunks c JOIN papers p ON p.id = c.paper_id WHERE c.id = ?", (chunk_id,)).fetchall()
    elif paper_id and page:
        rows = conn.execute("SELECT c.paper_id, c.page_number, c.text, p.title FROM paper_chunks c JOIN papers p ON p.id = c.paper_id "
                            "WHERE c.paper_id = ? AND c.page_number = ? ORDER BY c.chunk_index", (paper_id, page)).fetchall()
    elif paper_id:
        p = conn.execute("SELECT id, title, authors_display, year, abstract, key_takeaway FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if not p:
            return {"result": f"no paper #{paper_id}", "summary": "not found"}
        rows = conn.execute("SELECT c.paper_id, c.page_number, c.text, p.title FROM paper_chunks c JOIN papers p ON p.id = c.paper_id "
                            "WHERE c.paper_id = ? ORDER BY c.page_number, c.chunk_index LIMIT 2", (paper_id,)).fetchall()
        head = {k: p[k] for k in p.keys()}
        return {"result": {"paper": head, "opening": [je._clip(r["text"], 1200) for r in rows]}, "summary": f"#{paper_id} {je._clip(p['title'], 40)}"}
    else:
        return {"result": "error: give chunk_id, or paper_id (+ page)", "summary": "nothing to read"}
    if not rows:
        return {"result": "nothing found", "summary": "not found"}
    text = "\n".join(r["text"] for r in rows)
    r0 = rows[0]
    return {"result": {"paper_id": r0["paper_id"], "title": r0["title"], "page": r0["page_number"], "text": je._clip(text, 3000)},
            "summary": f"#{r0['paper_id']} p.{r0['page_number']}",
            "paper_sources": [{"paper_id": r0["paper_id"], "title": r0["title"], "page_number": r0["page_number"], "text": je._clip(text, 300)}]}


@tool("open_paper", "Open a paper from the library in the reader on screen.", {"paper_id": _i("Paper id"), "page": _i("Optional page")}, ("paper_id",))
def t_open_paper(conn, paper_id: int, page: int = 0) -> dict:
    row = conn.execute("SELECT id, title FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if not row:
        return {"result": f"no paper #{paper_id}", "summary": "not found"}
    act = {"type": "open_paper", "paper_id": paper_id, **({"page": page} if page else {})}
    return {"result": f"opened #{paper_id} {row['title']}", "summary": f"#{paper_id}", "ui_actions": [act]}


@tool("citations_for", "Read-only: what a library paper cites and what cites it (OpenAlex citation graph). Items with paper_id are in the library.",
      {"paper": _s("Paper id, or part of its title"), "limit": _i("Max items per list (default 15)")}, ("paper",))
def t_citations_for(conn, paper: str, limit: int = 15) -> dict:
    ref = str(paper).strip().lstrip("#")
    row = conn.execute("SELECT id, title FROM papers WHERE id = ?", (int(ref),)).fetchone() if ref.isdigit() else None
    if row is None:
        row = conn.execute("SELECT id, title FROM papers WHERE title LIKE ? ORDER BY length(title) LIMIT 1", (f"%{ref}%",)).fetchone()
    if row is None:
        return {"result": f"no paper matching {je._clip(ref, 60)}", "summary": "not found"}
    c = db.get_citations(conn, row["id"], limit=max(1, min(limit, 50)))
    if not c["fetched"] and not c["cites"] and not c["cited_by"]:
        return {"result": f"no citation data for #{row['id']} yet (run scripts/fetch_citations.py)", "summary": "no data"}

    def fmt(xs):
        return [{k: v for k, v in (("paper_id", x["paper_id"]), ("title", je._clip(x["title"], 120)), ("year", x["year"]), ("doi", x["doi"])) if v}
                for x in xs]
    res = {"paper_id": row["id"], "title": row["title"], "cites": fmt(c["cites"]), "cited_by": fmt(c["cited_by"])}
    return {"result": res, "summary": f"#{row['id']}: cites {len(c['cites'])}, cited by {len(c['cited_by'])}"}


@tool("search_notes", "Search the user's notes vault, daily notes and margin notes on papers.", {"query": _s("What to look for")}, ("query",))
def t_search_notes(conn, query: str) -> dict:
    vh = je.hybrid_search_vault(conn, query, top_k=6)
    try:
        mg = je._search_margin_notes(conn, query, top_k=3)
    except Exception:
        mg = []
    rows = [{"note": v.get("rel_path"), "title": v.get("title"), "heading": v.get("heading"), "snippet": je._clip(v.get("text", ""), 400)} for v in vh]
    rows += [{"margin_note_on_paper": m.get("paper_id"), "snippet": je._clip(m.get("text") or m.get("notes") or "", 300)} for m in mg]
    return {"result": rows or "no matches", "summary": f"{len(rows)} notes", "vault_sources": vh[:4]}


# ---------------------------------------------------------------------------
# Memory, reminders, timers
# ---------------------------------------------------------------------------
@tool("remember", "Save a lasting fact or preference about the user or their work.",
      {"fact": _s("The fact, in one sentence"), "category": _s("fact | preference | project", enum=["fact", "preference", "project"])}, ("fact",))
def t_remember(conn, fact: str, category: str = "fact") -> dict:
    item = je.add_memory(conn, fact, category=category if category in ("fact", "preference", "project") else "fact")
    return {"result": f"saved #{item['id']}", "summary": f"#{item['id']}", "ui_actions": [{"type": "refresh_ambient"}]}


@tool("recall", "Look up what has been remembered (facts, preferences, projects) plus matching notes.", {"query": _s("Topic; empty for everything")})
def t_recall(conn, query: str = "") -> dict:
    ac = _ac()
    if not query.strip():
        return {"result": [m["content"] for m in je.list_memory(conn, status="active") if m["category"] != "reminder"][:30], "summary": "all memory"}
    mem = [m["content"] for m in ac._match_memory(conn, query)][:8]
    vh = je._relevant(je.hybrid_search_vault(conn, query, top_k=6), " ".join(je._content_terms(query)), keep=3, min_overlap=1)
    return {"result": {"memory": mem, "notes": [{"note": v["rel_path"], "snippet": je._clip(v["text"], 250)} for v in vh]},
            "summary": f"{len(mem)} memories, {len(vh)} notes", "vault_sources": vh}


@tool("add_reminder", "Create a reminder. With a time it fires on schedule (spoken + notification); repeat for recurring.",
      {"text": _s("What to remind about"), "when": _s("Natural time: 'at 5pm', 'in 20 minutes', 'tomorrow 9am', 'friday at 3'"),
       "repeat": _s("Optional: 'daily', 'weekdays', 'weekends', 'monday', 'monday,wednesday', 'every 2 hours'")}, ("text",))
def t_add_reminder(conn, text: str, when: str = "", repeat: str = "") -> dict:
    spec = " ".join(x for x in (when, ("every " + repeat if repeat and not repeat.lower().startswith(("every", "daily", "weekdays", "weekends")) else repeat)) if x)
    p = sched.parse_when(spec) if spec else sched.parse_when(text)
    body = (sched.parse_when(text)["text"] if spec else p["text"]) or text
    if spec and p["due"] is None:
        return {"result": f"error: couldn't understand the time '{spec}'. Try 'at 5pm', 'in 20 minutes', 'tomorrow 9am'.", "summary": "bad time"}
    r = sched.add_reminder(conn, body, p["due"], p["repeat"])
    return {"result": r, "summary": f"{body[:40]}{' · ' + r['when'] if r['when'] else ''}", "ui_actions": [{"type": "refresh_ambient"}]}


@tool("list_reminders", "List open reminders with their due times.")
def t_list_reminders(conn) -> dict:
    sc = sched.schedule_for(conn)
    rows = [{"id": m["id"], "text": m["content"], "when": (sc.get(m["id"]) or {}).get("when", ""), "repeat": (sc.get(m["id"]) or {}).get("repeat", "")}
            for m in je.list_memory(conn, status="active") if m["category"] == "reminder"]
    return {"result": rows or "no open reminders", "summary": f"{len(rows)} open"}


@tool("complete_reminder", "Mark a reminder done (by id or matching text). stop_repeat=true also ends a recurring one.",
      {"id": _i("Reminder id"), "text": _s("Words from the reminder"), "stop_repeat": {"type": "boolean", "description": "End recurrence too"}})
def t_complete_reminder(conn, id: int = 0, text: str = "", stop_repeat: bool = False) -> dict:
    target = None
    if id:
        target = next((m for m in je.list_memory(conn, status="active") if m["id"] == id and m["category"] == "reminder"), None)
    if target is None and text:
        hits = _ac()._match_memory(conn, text, category="reminder")
        target = hits[0] if hits else None
    if target is None:
        return {"result": "no matching open reminder", "summary": "not found"}
    je.update_memory_status(conn, target["id"], "done")
    sched.cancel_for_memory(conn, target["id"], stop_repeat=stop_repeat)
    return {"result": f"done: {target['content']}", "summary": f"#{target['id']}", "ui_actions": [{"type": "refresh_ambient"}]}


@tool("set_timer", "Start a countdown timer (runs server-side, survives reloads, announces when done).",
      {"seconds": _i("Duration in seconds"), "label": _s("Short label, e.g. 'tea'")}, ("seconds",))
def t_set_timer(conn, seconds: int, label: str = "timer") -> dict:
    if seconds <= 0:
        return {"result": "error: seconds must be positive", "summary": "bad duration"}
    t = sched.add_timer(conn, seconds, label or "timer")
    return {"result": {"timer_id": t["id"], "ends": t["due_at"]}, "summary": f"{label or 'timer'} · {seconds}s",
            "ui_actions": [{"type": "timer", "seconds": t["seconds"], "label": t["text"], "id": t["id"], "server": True}]}


@tool("cancel_timer", "Cancel a running timer by id, or all timers if no id.", {"id": _i("Timer id")})
def t_cancel_timer(conn, id: int = 0) -> dict:
    n = sched.cancel_timer(conn, id or None)
    return {"result": f"cancelled {n}", "summary": f"{n} cancelled", "ui_actions": [{"type": "cancel_timer", **({"id": id} if id else {})}]}


@tool("list_timers", "List running timers with remaining seconds.")
def t_list_timers(conn) -> dict:
    ts = [{"id": t["id"], "label": t["text"], "remaining_s": t["remaining"]} for t in sched.list_timers(conn)]
    return {"result": ts or "no timers running", "summary": f"{len(ts)} running"}


# ---------------------------------------------------------------------------
# Daily note, plan, rooms
# ---------------------------------------------------------------------------
@tool("append_daily", "Append a timestamped line to today's daily note.", {"text": _s("Line to add")}, ("text",))
def t_append_daily(conn, text: str) -> dict:
    note = je.append_daily_note(conn, text)
    return {"result": f"appended to {note.get('rel_path')}", "summary": note.get("rel_path", "daily")}


@tool("plan_today", "Replace today's plan (the '## Plan' checklist in today's note) with these items.",
      {"items": {"type": "array", "items": {"type": "string"}, "description": "1-7 short tasks in priority order"}}, ("items",))
def t_plan_today(conn, items: list[str]) -> dict:
    items = [i.strip()[0].upper() + i.strip()[1:] for i in items if i.strip()][:7]
    if not items:
        return {"result": "error: no items", "summary": "empty"}
    _ac()._write_plan(conn, items)
    return {"result": f"plan set: {items}", "summary": f"{len(items)} items", "ui_actions": [{"type": "refresh_ambient"}]}


_ROOMS = ("library", "graph", "notes", "daily", "website")


@tool("open_room", "Open a room of the Atelier app on screen.", {"name": _s("library | graph (concept map) | notes | daily (today's note) | website", enum=list(_ROOMS))}, ("name",))
def t_open_room(conn, name: str) -> dict:
    n = name.lower().strip()
    n = {"concept map": "graph", "map": "graph", "archive": "library", "today": "daily", "site": "website", "vault": "notes"}.get(n, n)
    if n not in _ROOMS:
        return {"result": f"error: rooms are {', '.join(_ROOMS)}", "summary": "unknown room"}
    return {"result": f"opened {n}", "summary": n, "ui_actions": [{"type": "open_room", "room": n}]}


# ---------------------------------------------------------------------------
# World & system
# ---------------------------------------------------------------------------
@tool("get_time", "Current local date and time.")
def t_get_time(conn) -> dict:
    now = dt.datetime.now().astimezone()
    return {"result": now.strftime("%A %B %d %Y, %I:%M %p %Z"), "summary": now.strftime("%I:%M %p").lstrip("0")}


@tool("get_weather", "Current weather and today's/tomorrow's forecast.", {"city": _s("Optional city; default is the user's")})
def t_get_weather(conn, city: str = "") -> dict:
    w = _ac().weather(city or None)
    if not w.get("ok"):
        return {"result": {"ok": False, "error": w.get("reason") or "The weather service is unreachable right now."}, "summary": "unavailable"}
    return {"result": w, "summary": f"{w.get('temp')}° {w.get('condition', '')}".strip()}


@tool("system_status", "PC vitals (CPU, memory), brain/voice status and library size.")
def t_system_status(conn) -> dict:
    ac = _ac()
    try:
        import atelier_brain

        bs = atelier_brain.brain_status()
    except Exception:
        bs = {}
    v = ac.vitals()
    return {"result": {"vitals": v, "brain": bs.get("label"), "library": ac._library_counts(conn),
                       "timers": len(sched.list_timers(conn)), "scheduler_clients": sched.hub.clients()},
            "summary": f"CPU {v['cpu_pct']:.0f}%" if v.get("cpu_pct") is not None else "stats unavailable"}


# ---------------------------------------------------------------------------
# Calc (restricted evaluator) + plasma helpers
# ---------------------------------------------------------------------------
Q_E, M_E, M_P, K_B, EPS0, MU0, C = 1.602176634e-19, 9.1093837015e-31, 1.67262192369e-27, 1.380649e-23, 8.8541878128e-12, 1.25663706212e-6, 2.99792458e8


def debye_length(n_e, T_e):
    """m; n_e [m^-3], T_e [eV]"""
    return math.sqrt(EPS0 * T_e * Q_E / (n_e * Q_E ** 2))


def plasma_frequency(n_e, m=M_E, Z=1):
    """rad/s; n [m^-3]"""
    return math.sqrt(n_e * (Z * Q_E) ** 2 / (EPS0 * m))


def plasma_frequency_hz(n_e, m=M_E, Z=1):
    return plasma_frequency(n_e, m, Z) / (2 * math.pi)


def cyclotron_frequency(B, m=M_E, q=Q_E):
    """rad/s"""
    return abs(q) * B / m


def gyroradius(m, v_perp, B, q=Q_E):
    """m; SI"""
    return m * v_perp / (abs(q) * B)


def thermal_velocity(T, m=M_E):
    """m/s, sqrt(kT/m); T [eV]"""
    return math.sqrt(T * Q_E / m)


def larmor_radius(T, B, m=M_E, q=Q_E):
    """m; thermal gyroradius, T [eV]"""
    return gyroradius(m, thermal_velocity(T, m), B, q)


def alfven_speed(B, n_i, m_i=M_P):
    return B / math.sqrt(MU0 * n_i * m_i)


def plasma_beta(n, T, B):
    """n [m^-3], T [eV], B [T]"""
    return n * T * Q_E / (B ** 2 / (2 * MU0))


def plasma_parameter(n_e, T_e):
    return 4 / 3 * math.pi * n_e * debye_length(n_e, T_e) ** 3


def coulomb_log(n_e, T_e):
    """NRL electron-ion, n_e [m^-3], T_e [eV]"""
    n = n_e * 1e-6
    return 23 - math.log(math.sqrt(n) * T_e ** -1.5) if T_e < 10 else 24 - math.log(math.sqrt(n) / T_e)


def ev_to_k(T):
    return T * Q_E / K_B


def k_to_ev(T):
    return T * K_B / Q_E


_CONST = {"pi": math.pi, "e": math.e, "tau": math.tau, "inf": math.inf, "q_e": Q_E, "qe": Q_E, "e_charge": Q_E, "m_e": M_E, "me": M_E,
          "m_p": M_P, "mp": M_P, "amu": 1.66053906660e-27, "m_u": 1.66053906660e-27, "k_B": K_B, "kB": K_B, "eps0": EPS0, "epsilon0": EPS0,
          "mu0": MU0, "c": C, "h": 6.62607015e-34, "hbar": 1.054571817e-34, "N_A": 6.02214076e23, "eV": Q_E, "G": 6.67430e-11, "g": 9.80665,
          "sigma_SB": 5.670374419e-8, "R": 8.314462618}
_FUNCS: dict[str, Callable] = {
    "sqrt": math.sqrt, "cbrt": lambda x: math.copysign(abs(x) ** (1 / 3), x), "exp": math.exp, "log": math.log, "ln": math.log,
    "log10": math.log10, "log2": math.log2, "sin": math.sin, "cos": math.cos, "tan": math.tan, "asin": math.asin, "acos": math.acos,
    "atan": math.atan, "atan2": math.atan2, "sinh": math.sinh, "cosh": math.cosh, "tanh": math.tanh, "abs": abs, "round": round,
    "min": min, "max": max, "floor": math.floor, "ceil": math.ceil, "hypot": math.hypot, "degrees": math.degrees, "radians": math.radians,
    "factorial": lambda n: math.factorial(int(n)) if 0 <= n <= 170 else math.inf,
    "gamma": math.gamma, "erf": math.erf,
    "debye_length": debye_length, "plasma_frequency": plasma_frequency, "plasma_frequency_hz": plasma_frequency_hz,
    "cyclotron_frequency": cyclotron_frequency, "gyrofrequency": cyclotron_frequency, "gyroradius": gyroradius, "larmor_radius": larmor_radius,
    "thermal_velocity": thermal_velocity, "alfven_speed": alfven_speed, "plasma_beta": plasma_beta, "plasma_parameter": plasma_parameter,
    "coulomb_log": coulomb_log, "ev_to_k": ev_to_k, "k_to_ev": k_to_ev,
}
_SYM_FUNCS = {"solve", "diff", "integrate", "simplify", "expand", "factor", "limit", "series", "Eq", "Symbol", "symbols", "N", "Rational",
              "sqrt", "exp", "log", "sin", "cos", "tan", "asin", "acos", "atan", "sinh", "cosh", "tanh", "Abs", "oo", "pi", "E", "I",
              "convert_to", "Matrix", "det", "summation", "product", "nsolve", "dsolve", "Function", "Derivative", "apart", "together", "trigsimp"}
_OPS = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod, ast.FloorDiv, ast.UAdd, ast.USub)


def _check(node: ast.AST, *, symbolic: bool) -> None:
    for n in ast.walk(node):
        if isinstance(n, (ast.Expression, ast.Load, ast.operator, ast.unaryop)):
            if isinstance(n, (ast.operator, ast.unaryop)) and not isinstance(n, _OPS):
                raise ValueError(f"operator {type(n).__name__} not allowed")
            continue
        if isinstance(n, (ast.BinOp, ast.UnaryOp, ast.keyword)):
            continue
        if isinstance(n, ast.Constant):
            if not isinstance(n.value, (int, float, complex)) or isinstance(n.value, bool):
                raise ValueError("only numbers allowed")
            continue
        if isinstance(n, ast.Name):
            if n.id.startswith("_"):
                raise ValueError("bad name")
            if not symbolic and n.id not in _CONST and n.id not in _FUNCS:
                raise ValueError(f"unknown name '{n.id}'")
            continue
        if isinstance(n, ast.Call):
            if not isinstance(n.func, ast.Name):
                raise ValueError("only plain function calls")
            ok = (n.func.id in _SYM_FUNCS) if symbolic else (n.func.id in _FUNCS)
            if not ok:
                raise ValueError(f"function '{n.func.id}' not allowed")
            continue
        if symbolic and isinstance(n, (ast.Tuple, ast.List, ast.Compare, ast.Eq)):
            continue
        raise ValueError(f"{type(n).__name__} not allowed")


def _num_eval(node: ast.AST) -> Any:
    if isinstance(node, ast.Expression):
        return _num_eval(node.body)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return _CONST[node.id] if node.id in _CONST else _FUNCS[node.id]
    if isinstance(node, ast.UnaryOp):
        v = _num_eval(node.operand)
        return -v if isinstance(node.op, ast.USub) else +v
    if isinstance(node, ast.BinOp):
        a, b = _num_eval(node.left), _num_eval(node.right)
        op = node.op
        if isinstance(op, ast.Pow):
            if abs(b) > 1000 or (isinstance(a, int) and isinstance(b, int) and abs(a) > 1 and b > 300):
                a = float(a)
            return a ** b
        if isinstance(op, ast.Mult) and isinstance(a, int) and isinstance(b, int) and a.bit_length() + b.bit_length() > 4000:
            raise ValueError("number too large")
        return {ast.Add: lambda: a + b, ast.Sub: lambda: a - b, ast.Mult: lambda: a * b, ast.Div: lambda: a / b,
                ast.Mod: lambda: a % b, ast.FloorDiv: lambda: a // b}[type(op)]()
    if isinstance(node, ast.Call):
        fn = _FUNCS[node.func.id]
        return fn(*[_num_eval(x) for x in node.args], **{k.arg: _num_eval(k.value) for k in node.keywords})
    raise ValueError("unsupported")


def _fmt(v: Any) -> str:
    if isinstance(v, float):
        if v != v or v in (math.inf, -math.inf):
            return str(v)
        return f"{v:.6g}" if abs(v) >= 1e-4 and abs(v) < 1e9 or v == 0 else f"{v:.6e}"
    return str(v)


def _sympy_eval(expr: str) -> str:
    import sympy as sp
    from sympy.parsing.sympy_parser import parse_expr, standard_transformations

    tr = standard_transformations
    ns = {k: getattr(sp, k) for k in _SYM_FUNCS if hasattr(sp, k)}
    if " to " in expr and re.search(r"[a-zA-Z]", expr.split(" to ")[-1]):
        from sympy.physics import units as u

        left, right = expr.rsplit(" to ", 1)
        uns = {k: getattr(u, k) for k in dir(u) if not k.startswith("_") and isinstance(getattr(u, k), sp.Expr)}
        for part in (left, right):
            _check(ast.parse(part.replace("^", "**"), mode="eval"), symbolic=True)
        val = parse_expr(left.replace("^", "**"), local_dict={**ns, **uns}, transformations=tr)
        tgt = parse_expr(right.replace("^", "**"), local_dict={**ns, **uns}, transformations=tr)
        return str(sp.N(u.convert_to(val, tgt), 6))
    if "=" in expr and "==" not in expr and not re.match(r"\s*solve\(", expr):
        l, r = expr.split("=", 1)
        for part in (l, r):
            _check(ast.parse(part.replace("^", "**"), mode="eval"), symbolic=True)
        eq = sp.Eq(parse_expr(l.replace("^", "**"), local_dict=ns, transformations=tr), parse_expr(r.replace("^", "**"), local_dict=ns, transformations=tr))
        return str(sp.solve(eq))
    _check(ast.parse(expr.replace("^", "**"), mode="eval"), symbolic=True)
    res = parse_expr(expr.replace("^", "**"), local_dict=ns, transformations=tr)
    return str(res)


def calc(expr: str) -> str:
    e = (expr or "").strip().replace("×", "*").replace("÷", "/").replace("−", "-")
    e = re.sub(r"(?<=\d)[eE]\+(?=\d)", "e", e)
    if len(e) > 400:
        raise ValueError("expression too long")
    try:
        tree = ast.parse(e.replace("^", "**"), mode="eval")
        _check(tree, symbolic=False)
        return _fmt(_num_eval(tree))
    except (SyntaxError, ValueError, KeyError) as exc:
        try:
            import sympy  # noqa: F401
        except ImportError:
            raise ValueError(f"{exc} (install sympy for symbolic maths and unit conversion)") from exc
        return _sympy_eval(e)


@tool("calc", "Exact maths. Numeric: + - * / ^ %, sqrt, exp, ln/log, trig, constants (pi, e, q_e, m_e, m_p, k_B, eps0, mu0, c, h, eV). "
      "Plasma (SI, n in m^-3, T in eV, B in tesla): debye_length(n_e,T_e), plasma_frequency(n_e[,m,Z]) rad/s, plasma_frequency_hz, "
      "cyclotron_frequency(B[,m,q]), gyroradius(m,v_perp,B[,q]), larmor_radius(T,B[,m,q]) thermal, thermal_velocity(T[,m]), "
      "alfven_speed(B,n_i[,m_i]), plasma_beta(n,T,B), plasma_parameter(n_e,T_e), coulomb_log(n_e,T_e), ev_to_k(T), k_to_ev(T). "
      "If sympy is installed: symbolic (diff(x^3,x), integrate(sin(x),x), solve, 'x^2-4=0') and units ('5*eV to joule').",
      {"expression": _s("The expression")}, ("expression",))
def t_calc(conn, expression: str) -> dict:
    v = calc(expression)
    return {"result": v, "summary": f"= {v[:40]}"}


# ---------------------------------------------------------------------------
# arXiv
# ---------------------------------------------------------------------------
@tool("arxiv_watch_add", "Add an arXiv watch query; new matching papers are checked daily and mentioned in the morning brief.",
      {"query": _s("Topic words, or raw arXiv syntax like 'cat:physics.plasm-ph AND abs:stellarator'")}, ("query",))
def t_arxiv_watch_add(conn, query: str) -> dict:
    w = sched.add_watch(conn, query)
    return {"result": {"watch_id": w["id"], "query": w["query"]}, "summary": w["query"][:50]}


@tool("arxiv_updates", "List arXiv watch queries and new (unreviewed) papers they found. mark_seen=true clears the 'new' flag.",
      {"mark_seen": {"type": "boolean", "description": "Mark listed papers as seen"}, "check_now": {"type": "boolean", "description": "Query arXiv right now first (slow)"}})
def t_arxiv_updates(conn, mark_seen: bool = False, check_now: bool = False) -> dict:
    if check_now:
        sched.run_watches(conn, per_query=15, pause=3.0)
    hs = sched.hits(conn, "new", 12)
    if mark_seen and hs:
        sched.mark_hits(conn, [h["arxiv_id"] for h in hs])
    return {"result": {"watches": [w["query"] for w in sched.watches(conn)],
                       "new": [{"arxiv_id": h["arxiv_id"], "title": h["title"], "category": h["category"], "published": h["published"],
                                "abstract": je._clip(h["summary"], 260)} for h in hs]},
            "summary": f"{len(hs)} new"}


def arxiv_pending(aid: str, meta: dict | None = None) -> dict[str, Any]:
    meta = meta if meta is not None else sched.arxiv_meta(aid)
    if not meta:
        return {"action": "ingest_arxiv", "label": f"Fetch, download PDF & index arXiv:{aid} (shelf chosen from its arXiv category)",
                "params": {"arxiv_id": aid}}
    dom, sub = sched.infer_domain(meta.get("category", ""), meta.get("title", ""), meta.get("summary", ""))
    title = je._clip(meta.get("title", ""), 70)
    return {"action": "ingest_arxiv", "label": f"Fetch, download PDF & index arXiv:{aid}{' — ' + title if title else ''} → {dom}",
            "params": {"arxiv_id": aid, "domain": dom, "subtopic": sub}}


@tool("ingest_arxiv", "Stage an arXiv paper for download + indexing into the library (the user confirms on screen).",
      {"arxiv_id": _s("e.g. 2404.16130")}, ("arxiv_id",))
def t_ingest_arxiv(conn, arxiv_id: str) -> dict:
    m = re.search(r"([a-z-]+/\d{7}|\d{4}\.\d{4,5})", arxiv_id)
    if not m:
        return {"result": "error: not an arXiv id", "summary": "bad id"}
    pa = arxiv_pending(m.group(1))
    return {"result": f"staged for confirmation: {pa['label']}", "summary": "awaiting confirmation", "pending_actions": [pa]}


@tool("rebuild_site", "Stage a rebuild of the public static website export (the user confirms on screen).")
def t_rebuild_site(conn) -> dict:
    pa = {"action": "rebuild_static_public", "label": "Rebuild site/ public export (private memory & notes stripped)", "params": {}}
    return {"result": "staged for confirmation", "summary": "awaiting confirmation", "pending_actions": [pa]}


@tool("index_notes_folder", "Stage indexing of a local Markdown folder into the notes vault (the user confirms).", {"folder": _s("Absolute folder path")}, ("folder",))
def t_index_folder(conn, folder: str) -> dict:
    pa = {"action": "index_vault_folder", "label": f"Scan & index notes folder: {folder}", "params": {"folder": folder}}
    return {"result": "staged for confirmation", "summary": "awaiting confirmation", "pending_actions": [pa]}


@tool("open_external", "Stage opening a web page (http/https) in the browser, or a file/folder inside the Atelier data folder, on the PC (the user confirms).",
      {"target": _s("https URL, or a path relative to the Atelier data folder such as 'vault/Daily'")}, ("target",))
def t_open_external(conn, target: str) -> dict:
    _resolve_target(target)
    pa = {"action": "open_external", "label": f"Open {je._clip(target, 80)}", "params": {"target": target}}
    return {"result": "staged for confirmation", "summary": "awaiting confirmation", "pending_actions": [pa]}


def _resolve_target(target: str) -> str | Path:
    t = (target or "").strip()
    if re.match(r"^https?://[^\s]+$", t, re.I):
        return t
    root = db.ROOT_DIR.resolve()
    p = (root / t).resolve() if not Path(t).is_absolute() else Path(t).resolve()
    if p != root and root not in p.parents:
        raise ValueError("only http(s) links or paths inside the Atelier data folder can be opened")
    if not p.exists():
        raise ValueError(f"{p} does not exist")
    return p


def execute_confirmed(conn: sqlite3.Connection, action: str, params: dict[str, Any]) -> dict[str, Any]:
    if action == "ingest_arxiv":
        p = dict(params or {})
        m = re.search(r"([a-z-]+/\d{7}|\d{4}\.\d{4,5})", str(p.get("arxiv_id") or ""))
        if not m:
            raise ValueError("arxiv_id is required")
        p["arxiv_id"] = m.group(1)
        if not p.get("domain"):
            meta = sched.arxiv_meta(p["arxiv_id"]) or {}
            p["domain"], p["subtopic"] = sched.infer_domain(meta.get("category", ""), meta.get("title", ""), meta.get("summary", ""))
        res = je.execute_confirmed_action(conn, "ingest_arxiv", p)
        sched.mark_hits(conn, [p["arxiv_id"]], "ingested")
        return {**res, "domain": p["domain"], "subtopic": p.get("subtopic", "")}
    if action == "open_external":
        tgt = _resolve_target(str(params.get("target") or ""))
        if isinstance(tgt, str):
            webbrowser.open(tgt)
        elif os.name == "nt":
            os.startfile(str(tgt))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(tgt)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"opened": str(tgt)}
    if action in _HANDLERS:
        return _HANDLERS[action](conn, dict(params or {}))
    raise ValueError(f"Action not permitted: {action}")


def load_plugins() -> list[str]:
    import importlib
    ok = []
    for m in PLUGINS:
        try:
            importlib.import_module(m)
            ok.append(m)
        except ImportError:
            pass
    return ok


load_plugins()
