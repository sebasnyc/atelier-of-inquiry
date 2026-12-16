"""The agent loop: multi-step tasks that finish, a visible plan, stop between steps, talk mid-task,
trusted actions with an on-screen OK at the irreversible step, lean tool loading, and clean, honest replies.

run(conn, msgs, user_text) yields the same events the companion already streams ("token", "tool", "acts") plus:
  ("plan", {job, steps:[{n,text,status}]})       the task's steps and where each stands
  ("step", {job, n, name, label, status, ...})   each action: start / done / failed / waiting / declined / blocked / staged
  ("approval", {job, id, tool, label, offer})    waiting for the user's OK (only when the client opted in)
  ("job", {id, status})                          running / done / stopped
"""

from __future__ import annotations

import contextlib
import contextvars
import itertools
import re
import threading
import time
from typing import Any, Iterator

import atelier_agent_guard as guard
import atelier_brain as brain
import atelier_tools as tools
import atelier_toolpick as toolpick
import atelier_trust as trust

MAX_STEPS = 5
MAX_CALLS = 6
_IDS = itertools.count(1)
_LOCK = threading.Lock()
_CUR: "Job | None" = None
_OPTS: contextvars.ContextVar[dict[str, Any]] = contextvars.ContextVar("atelier_agent_opts", default={})


@contextlib.contextmanager
def turn_options(**kw: Any) -> Iterator[None]:
    """Per-request options, e.g. approvals=True when the client shows approval cards and can answer them."""
    tok = _OPTS.set({**_OPTS.get(), **kw})
    try:
        yield
    finally:
        _OPTS.reset(tok)


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------
class Job:
    def __init__(self, text: str) -> None:
        self.id = f"job{next(_IDS)}"
        self.text = text
        self.started = time.monotonic()
        self.cancel = threading.Event()
        self.steps: list[dict[str, Any]] = []      # actions taken
        self.plan: list[dict[str, Any]] = []       # what the user asked for, split into steps
        self.inbox: list[tuple[str, str]] = []     # asides to fold in between steps (add / change)
        self.waiting: dict[str, Any] | None = None
        self.answer: dict[str, Any] | None = None
        self.answered = threading.Event()
        self.status = "running"
        self.touched = time.monotonic()

    @property
    def running(self) -> bool:
        return self.status == "running"

    def report(self) -> dict[str, Any]:
        done = sum(1 for s in self.steps if s["status"] == "done")
        failed = sum(1 for s in self.steps if s["status"] in ("failed", "blocked", "declined"))
        doing = next((s["label"] for s in reversed(self.steps) if s["status"] in ("start", "waiting")), "")
        return {"id": self.id, "status": self.status, "seconds": round(time.monotonic() - self.started), "done": done, "failed": failed,
                "doing": doing, "waiting": (self.waiting or {}).get("label", ""), "plan": [dict(p) for p in self.plan],
                "steps": [dict(s) for s in self.steps[-6:]], "approval": self._approval()}

    def _approval(self) -> dict[str, Any] | None:  # df-screens: a waiting OK, for clients that poll /api/agent/job
        w = self.waiting
        if not w:
            return None
        left = max(0, round(getattr(self, "wait_until", 0.0) - time.monotonic()))
        return {**{k: v for k, v in w.items() if k != "params"}, "seconds_left": left}

    def status_line(self) -> str:
        r = self.report()
        if r["waiting"]:
            return f"I'm waiting for your OK to {r['waiting'][0].lower() + r['waiting'][1:]}."
        secs = r["seconds"]
        t = f"{secs} seconds" if secs < 90 else f"{secs // 60} minutes"
        bits = [f"{r['done']} step{'s' if r['done'] != 1 else ''} done", t]
        if r["failed"]:
            bits.insert(1, f"{r['failed']} didn't work")
        todo = [p for p in self.plan if p["status"] in ("todo", "doing")]
        line = ", ".join(bits)
        if r["doing"]:
            line += f", now: {r['doing']}"
        elif todo:
            line += f", next: {todo[0]['text']}"
        else:
            line += ", now: thinking"
        return line[0].upper() + line[1:] + "."


STALE = 240.0


def current() -> Job | None:
    """The running task, if any. A task that stopped making progress (e.g. its client went away) doesn't count."""
    j = _CUR
    if j is None or not j.running:
        return None
    if j.waiting is None and time.monotonic() - j.touched > STALE:
        return None
    return j


def _start(text: str) -> Job:
    global _CUR
    with _LOCK:
        if _CUR is not None and _CUR.running:
            _CUR.cancel.set()
        _CUR = Job(text)
        return _CUR


def stop(reason: str = "stop") -> bool:
    j = current()
    if not j:
        return False
    j.cancel.set()
    if j.waiting is not None:
        j.answer = {"ok": False, "always": False, "why": reason}
        j.answered.set()
    return True


def approve(job_id: str, ok: bool, always: bool = False, approval_id: str = "") -> bool:
    j = current()
    if not j or j.id != job_id or j.waiting is None:
        return False
    if approval_id and j.waiting.get("id") != approval_id:
        return False
    j.answer = {"ok": bool(ok), "always": bool(always)}
    j.answered.set()
    return True


def aside(text: str) -> dict[str, Any] | None:
    """Handle something the user said while a task runs. None when no task is running."""
    j = current()
    if not j:
        return None
    kind, say = guard.classify_aside(text)
    if kind == "stop":
        stop()
        say = "Stopping." if j.waiting else "Stopping after this step."
    elif kind == "status":
        say = j.status_line()
    elif kind in ("yes", "no"):
        if j.waiting is not None:
            label = j.waiting.get("label", "that")
            approve(j.id, kind == "yes")
            say = f"Going ahead: {label}." if kind == "yes" else "OK, I'll skip that."
        else:
            kind, say = "chat", "I'm in the middle of a task. Say stop to cancel it, or ask how it's going."
    elif kind in ("add", "change"):
        j.inbox.append((kind, text.strip()))
        say = say or ("Got it, I'll do that after this step." if kind == "add" else "Got it, I'll change course after this step.")
    else:
        say = say or "I'm in the middle of a task. I'll be with you when it's done, or say stop."
    return {"kind": kind, "say": say, "job": j.report()}


# ---------------------------------------------------------------------------
# Plans
# ---------------------------------------------------------------------------
_SPLIT = re.compile(r"\s*(?:;|\.\s+(?=then\b)|,?\s*\b(?:and\s+then|then|after\s+that|afterwards|and\s+finally|finally)\b,?)\s*|\n+\s*(?:\d+[.)]|[-*•])?\s*", re.I)


def split_plan(text: str) -> list[str]:
    """'open Spotify, then set a 25 minute timer and remind me at 5' -> 2+ steps; a single ask -> []."""
    parts = [p.strip(" ,.") for p in _SPLIT.split(text or "") if p and p.strip(" ,.")]
    parts = [p for p in parts if len(p) > 2 and guard.requested(p)]
    return parts[:8] if len(parts) >= 2 else []


def _plan_event(job: Job) -> tuple[str, dict[str, Any]]:
    return ("plan", {"job": job.id, "steps": [dict(p) for p in job.plan]})


def _advance(job: Job, state: str) -> bool:
    """Mark the current plan step (done / failed / waiting / skipped) after a round of actions. True if the plan changed."""
    for p in job.plan:
        if p["status"] in ("todo", "doing"):
            p["status"] = state
            nxt = next((q for q in job.plan if q["status"] == "todo"), None)
            if nxt:
                nxt["status"] = "doing"
            return True
    return False


# ---------------------------------------------------------------------------
# Tool calls with trust
# ---------------------------------------------------------------------------
def _label(name: str, args: dict[str, Any]) -> str:
    a = args or {}
    first = next((str(v) for k, v in a.items() if isinstance(v, (str, int, float)) and k not in ("k", "limit")), "")
    nice = name.replace("_", " ")
    return (f"{nice}: {first[:50]}" if first else nice)


def _wait_ok(job: Job, approval: dict[str, Any], seconds: float) -> dict[str, Any] | None:
    job.waiting, job.answer = approval, None
    job.answered.clear()
    end = time.monotonic() + seconds
    job.wait_until = end  # df-screens
    try:
        while time.monotonic() < end and not job.answered.is_set():
            job.answered.wait(0.2)
            if job.cancel.is_set() and not job.answered.is_set():
                return {"ok": False, "always": False, "why": "stop"}
        return job.answer if job.answered.is_set() else None
    finally:
        job.waiting = None


def _run_staged(conn, job: Job, name: str, pa: dict[str, Any], *, wait: float) -> Iterator[tuple[str, Any]]:
    """One staged action: decide by trust; run it, ask (wait for the OK) or block. Yields events; final ('_outcome', dict)."""
    action, params, label = pa.get("action", ""), pa.get("params") or {}, pa.get("label") or _label(name, pa.get("params") or {})
    d = trust.decide(name, params)
    if d == "never":
        trust.record(name, params, "blocked by your settings", False, "blocked", job.id)
        yield ("_outcome", {"state": "blocked", "text": f"blocked: the user has turned off {name}. Don't try again; tell them briefly."})
        return
    how = "auto"
    if d == "ask":
        if wait <= 0:
            trust.record(name, params, label, True, "staged", job.id)
            yield ("_outcome", {"state": "staged", "text": f"staged for the user's confirmation: {label}. Not done yet.", "pending": pa})
            return
        aid = f"{job.id}-{len(job.steps)}"
        approval = {"id": aid, "job": job.id, "tool": name, "action": action, "label": label, "params": params, "offer": trust.offer(name, params),
                    "card": trust.describe(action, params, label), "timeout_s": round(wait)}  # df-screens: plain words for the card
        yield ("approval", {k: v for k, v in approval.items() if k != "params"})
        ans = _wait_ok(job, approval, wait)
        if ans is None:
            trust.record(name, params, label, True, "staged", job.id)
            yield ("_outcome", {"state": "staged", "text": f"the user hasn't answered yet; still staged on screen: {label}. Not done yet.", "pending": pa})
            return
        if not ans.get("ok"):
            trust.record(name, params, label, False, "declined", job.id)
            why = "the user stopped the task" if ans.get("why") == "stop" else "the user said no"
            yield ("_outcome", {"state": "declined", "text": f"not done: {why}. Don't retry it."})
            return
        if ans.get("always") and approval["offer"]:
            trust.update({"allow": {"tool": approval["offer"]["tool"], "scope": approval["offer"]["scope"]}})
        how = "approved"
    wrapped = action == "agent_run_tool"
    real = (params.get("args") or {}) if wrapped else params
    ctx = trust.capture(name, real)
    try:
        res = tools.execute_confirmed(conn, action, params)
    except Exception as exc:
        trust.record(name, real, str(exc)[:160], False, "failed", job.id)
        yield ("_outcome", {"state": "failed", "text": f"error: {str(exc)[:300]}"})
        return
    trust.record(name, real, label, True, how, job.id,
                 undo=trust.undo_for(name, real, res.get("result") if wrapped and isinstance(res, dict) else res, ctx))
    yield ("_outcome", {"state": "done", "text": f"done ({'approved by the user' if how == 'approved' else 'allowed by the user ahead of time'}): {label}. Result: {str(res)[:600]}"})


def stages(name: str) -> bool:
    """True for tools that only stage an action for the user's OK (their description says so)."""
    t = tools._REG.get(name)
    return bool(t) and "confirm" in t["spec"]["function"].get("description", "").lower()


def _run_call(conn, job: Job, call: dict[str, Any], *, wait: float) -> Iterator[tuple[str, Any]]:
    name, args = call["name"], call.get("args") or {}
    label = _label(name, args)
    step = {"n": len(job.steps) + 1, "name": name, "label": label, "status": "start"}
    job.steps.append(step)
    ev = {"name": name, "args": args}
    yield ("tool", {**ev, "status": "start"})
    yield ("step", {"job": job.id, **step})
    gate = trust.free_allowed(name)
    if gate == "never":
        r = {"ok": False, "result": f"error: the user has turned off {name}. Don't try it again.", "summary": "turned off",
             "ui_actions": [], "pending_actions": [], "paper_sources": [], "vault_sources": []}
        trust.record(name, args, "turned off", False, "blocked", job.id)
    elif gate == "ask" and not stages(name):
        pa = {"action": "agent_run_tool", "label": f"Run {label}", "params": {"tool": name, "args": args}}
        r = {"ok": True, "result": "", "summary": "", "ui_actions": [], "pending_actions": [pa], "paper_sources": [], "vault_sources": []}
    else:
        ctx = trust.capture(name, args)
        r = tools.run(conn, name, args)
        if not r.get("pending_actions"):
            trust.record(name, args, r.get("summary", ""), r["ok"], "ran" if r["ok"] else "failed", job.id,
                         undo=trust.undo_for(name, args, r.get("result"), ctx) if r["ok"] else None)
    pend = list(r.get("pending_actions") or [])
    if pend:
        texts, left = [], []
        for pa in pend:
            if job.cancel.is_set():
                texts.append("not done: the user stopped the task.")
                continue
            out: dict[str, Any] = {}
            for kind, val in _run_staged(conn, job, name, pa, wait=wait):
                if kind == "_outcome":
                    out = val
                else:
                    if kind == "approval":
                        step["status"] = "waiting"
                        yield ("step", {"job": job.id, **step})
                    yield (kind, val)
            texts.append(out.get("text", ""))
            if out.get("state") == "staged":
                left.append(out["pending"])
            step["state"] = out.get("state")
        states = {s for s in [step.get("state")] if s}
        r = {**r, "pending_actions": left, "result": " | ".join(t for t in texts if t) or r.get("result", ""),
             "ok": not (states & {"failed", "blocked"})}
        r["summary"] = {"done": "done", "staged": "awaiting confirmation", "declined": "declined", "blocked": "turned off",
                        "failed": "failed"}.get(step.get("state", ""), r.get("summary") or "done")
    step["status"] = ("done" if r["ok"] and step.get("state", "done") == "done" else
                      step.get("state") if step.get("state") in ("staged", "declined", "blocked") else ("done" if r["ok"] else "failed"))
    step["summary"] = r.get("summary", "")
    yield ("tool", {**ev, "status": "done", "ok": r["ok"], "summary": r.get("summary", "")})
    yield ("step", {"job": job.id, **step})
    yield ("acts", {**r, "name": name})
    yield ("_result", r)


@tools.confirm_handler("agent_run_tool")
def h_run_tool(conn, params: dict) -> dict:
    """Runs a tool the user set to Ask, once they confirm on screen."""
    name = str(params.get("tool") or "")
    if name not in tools.names() or trust.free_allowed(name) == "never" or stages(name):
        raise ValueError(f"{name} can't be run this way")
    r = tools.run(conn, name, params.get("args") if isinstance(params.get("args"), dict) else {})
    if not r["ok"]:
        raise ValueError(r["summary"])
    return {"tool": name, "args": params.get("args") or {}, "result": r["result"], "summary": r["summary"]}


# ---------------------------------------------------------------------------
# The loop
# ---------------------------------------------------------------------------
def _allowed_specs() -> list[dict[str, Any]]:
    d = trust.load()
    return [s for s in tools.specs() if trust.level(s["function"]["name"], d) != "never"]


def _offer(job: Job, user_text: str, all_specs: list[dict[str, Any]], used: list[str]) -> list[dict[str, Any]]:
    if not brain._raw_settings().get("lean_tools", True):
        return all_specs
    focus = user_text
    todo = [p["text"] for p in job.plan if p["status"] in ("todo", "doing")]
    if todo:
        focus = todo[0] + " " + user_text
    if job.inbox:
        focus += " " + " ".join(t for _k, t in job.inbox)
    return toolpick.pick(focus, all_specs, keep=used)


def run(conn, msgs: list[dict[str, Any]], user_text: str = "") -> Iterator[tuple[str, Any]]:
    """The agent loop (replaces the companion's simple loop). msgs is extended in place."""
    if not user_text:
        user_text = next((str(m.get("content") or "") for m in reversed(msgs) if m.get("role") == "user"), "")
        user_text = user_text.rsplit("=====\n", 1)[-1]
    job = _start(user_text)
    try:
        yield ("job", {"id": job.id, "status": "running"})
        for ev in _loop(conn, msgs, job, user_text):
            job.touched = time.monotonic()
            yield ev
    except BaseException:
        job.status = "stopped"   # client went away or the brain failed: never leave a task marked running
        raise
    if job.status == "running":
        job.status = "stopped" if job.cancel.is_set() else "done"
    yield ("job", {"id": job.id, "status": job.status, "report": job.report()})


def _loop(conn, msgs: list[dict[str, Any]], job: Job, user_text: str) -> Iterator[tuple[str, Any]]:
    opts = _OPTS.get()
    s = brain._raw_settings()
    wait = float(s.get("agent_wait_for_ok", 90) or 0) if opts.get("approvals") else 0.0
    all_specs = _allowed_specs()
    names = {sp["function"]["name"] for sp in all_specs}
    plan = split_plan(user_text)
    if plan:
        job.plan = [{"n": i + 1, "text": t, "status": "doing" if i == 0 else "todo"} for i, t in enumerate(plan)]
        yield _plan_event(job)
        steps = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(plan))
        msgs.append({"role": "system", "content": f"This is a task with {len(plan)} steps. Do them in order, one tool call per step, "
                                                  f"then confirm briefly what was done:\n{steps}"})
    max_steps = MAX_STEPS + len(plan)
    used: list[str] = []
    ran_ok: set[str] = set()
    staged: set[str] = set()
    sgate = guard.SentenceGate(ran_ok)
    retried = False
    nudged: set[int] = set()
    for step in range(max_steps + 1):
        if job.cancel.is_set():
            yield ("token", ("\n\n" if step else "") + "Stopped.")
            job.status = "stopped"
            return
        while job.inbox:
            kind, text = job.inbox.pop(0)
            msgs.append({"role": "user", "content": ("Also, after the current step: " if kind == "add" else "Change of plan: ") + text})
            if kind == "add" and job.plan:
                job.plan.append({"n": len(job.plan) + 1, "text": text, "status": "todo"})
                yield _plan_event(job)
        last = step == max_steps
        if last:
            msgs.append({"role": "user", "content": "(Answer now from the tool results above; do not call more tools.)"})
        offer = None if last else _offer(job, user_text, all_specs, used)
        cleaner = guard.StreamCleaner(names)
        round_text: list[str] = []
        calls: list[dict[str, Any]] = []
        emitted = False
        for kind, val in brain.stream_agent(msgs, offer):
            if kind == "token":
                shown = cleaner.feed(val)
                round_text.append(shown)
                out = sgate.feed(shown)
                if out:
                    emitted = True
                    yield ("token", out)
            elif kind == "calls":
                calls = val
            if job.cancel.is_set():
                break
        tail = cleaner.flush()
        round_text.append(tail)
        out = sgate.feed(tail) + sgate.flush()
        if out:
            emitted = True
            yield ("token", out)
        text = guard.tidy("".join(round_text))
        if not calls:
            calls = [c for c in cleaner.calls() if c["name"] in names]
        if job.cancel.is_set():
            continue
        if calls and not last:
            if emitted:
                yield ("token", "\n\n")
            calls = calls[:MAX_CALLS]
            msgs.append({"role": "assistant", "content": text, "tool_calls": calls})
            states: list[str] = []
            for c in calls:
                if job.cancel.is_set():
                    msgs.append({"role": "tool", "tool_call_id": c["id"], "name": c["name"], "content": "not done: the user stopped the task."})
                    continue
                r: dict[str, Any] = {}
                for kind, val in _run_call(conn, job, c, wait=wait):
                    if kind == "_result":
                        r = val
                    else:
                        yield (kind, val)
                if c["name"] not in used:
                    used.append(c["name"])
                st = job.steps[-1].get("status")
                if r.get("ok") and st == "done":
                    ran_ok.add(c["name"])
                elif st == "staged":
                    staged.add(c["name"])
                states.append(str(st or ("done" if r.get("ok") else "failed")))
                msgs.append({"role": "tool", "tool_call_id": c["id"], "name": c["name"], "content": r.get("result", "")})
            back = sgate.release(ran_ok)
            if back:
                yield ("token", back)
            pstate = ("done" if all(x == "done" for x in states) else "failed" if any(x in ("failed", "blocked") for x in states)
                      else "waiting" if "staged" in states else "skipped")
            if job.plan and states and _advance(job, pstate):
                yield _plan_event(job)
            continue
        # A final answer: check it's honest, and that the plan is finished.
        back = sgate.release(ran_ok)
        if back:
            emitted = True
            yield ("token", back)
        bad = sgate.unbacked(staged)
        if bad and not retried and not last and guard.requested(user_text):
            retried = True
            sgate.held = []
            msgs.append({"role": "assistant", "content": guard.drop_sentences(text, [b["sentence"] for b in bad])})
            msgs.append({"role": "user", "content": guard.nudge(bad) + " Don't repeat what you already said."})
            continue
        if bad:
            sgate.held = []
            yield ("token", ("\n\n" if emitted or step else "") + guard.honest_line(bad))
        todo = [p for p in job.plan if p["status"] in ("todo", "doing")]
        if todo and not last and not job.cancel.is_set():
            p = todo[0]
            if p["n"] in nudged:
                p["status"] = "skipped"
                nxt = next((q for q in job.plan if q["status"] == "todo"), None)
                if nxt:
                    nxt["status"] = "doing"
                yield _plan_event(job)
                todo = [q for q in job.plan if q["status"] in ("todo", "doing")]
                if not todo:
                    return
                p = todo[0]
            nudged.add(p["n"])
            msgs.append({"role": "assistant", "content": text})
            msgs.append({"role": "user", "content": f"(Next step: \"{p['text']}\". Do it now with a tool, or say in one line why you can't.)"})
            if emitted:
                yield ("token", "\n\n")
            continue
        return
    if job.cancel.is_set():
        yield ("token", "\n\nStopped.")
        job.status = "stopped"
