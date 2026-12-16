"""Maths tutor in chat: "show me the steps", the hint ladder, and the mistake journal (with a quiz on old mistakes).

Chat routes (ROUTES) are installed by atelier_chatroute ahead of its own table. Ladder and quiz state is kept per chat
session in memory and in the math_tutor table, so an open problem survives a restart. Replies use $...$ / $$...$$ for
maths; the turn also carries a structured "math" dict (see steps_math / hint_math) for the UI.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from typing import Any

import db

_TABLE = """CREATE TABLE IF NOT EXISTS math_tutor (
    session TEXT PRIMARY KEY, mode TEXT NOT NULL, state_json TEXT NOT NULL DEFAULT '{}', updated_at TEXT NOT NULL)"""
_TL = threading.local()
_MEM: dict[str, dict[str, Any] | None] = {}
_LAST: dict[str, str] = {}
_LOCK = threading.Lock()

TIPS = {
    "integration by parts": "Split the integrand into u (it gets simpler when you differentiate it) and dv (easy to integrate), then use ∫u dv = uv − ∫v du.",
    "substitution": "Look for an inside function whose derivative also shows up in the integrand, and call it u.",
    "partial fractions": "Factor the denominator and split the fraction into simple pieces A/(x − a) + B/(x − b).",
    "trig identity": "Rewrite with an identity such as sin²x = (1 − cos 2x)/2 so each piece is a standard integral.",
    "trig substitution": "A √(a² − x²) suggests x = a sin θ.",
    "standard integrals": "Every piece is in the table of basic antiderivatives.",
    "chain rule": "There's a function inside a function: differentiate the outside, keep the inside, then multiply by the inside's derivative.",
    "product rule": "Two factors multiplied: (fg)′ = f′g + fg′.",
    "quotient rule": "A fraction: (f/g)′ = (f′g − fg′)/g².",
    "basic rules": "Use the power rule and the basic derivatives term by term.",
    "characteristic equation": "Constant coefficients: try y = e^(rx) and solve the polynomial in r.",
    "undetermined coefficients": "Solve the homogeneous part first, then guess a particular solution shaped like the right side.",
    "separation of variables": "Get every y with dy on one side and every x with dx on the other, then integrate.",
    "integrating factor": "Write it as y′ + P(x)y = Q(x) and multiply through by μ = e^(∫P dx).",
    "exact equation": "Check ∂M/∂y = ∂N/∂x, then find F with F_x = M and F_y = N.",
    "row reduction": "Use row swaps, scaling and adding multiples of rows to get pivots of 1 with zeros above and below them.",
    "cofactor expansion": "Expand along a row (the one with the most zeros is easiest), with signs + − +.",
    "characteristic polynomial": "Solve det(A − λI) = 0 for λ, then find the null space of A − λI for each λ.",
    "row reduction of [A | I]": "Row reduce A with the identity next to it; the right half becomes the inverse.",
    "partial derivatives": "Differentiate in one variable while treating the others as constants.",
    "iterated double integral": "Do the inner integral first, treating the outer variable as a constant.",
    "iterated triple integral": "Work from the inside out, one variable at a time.",
    "Lagrange multipliers": "Set ∇f = λ∇g and solve those equations together with the constraint.",
    "factoring": "Get everything on one side, factor, and set each factor to zero.",
    "solving": "Get everything on one side and solve for the variable.",
}


def _steps():
    import atelier_steps

    return atelier_steps


def _M():
    import atelier_mathcheck

    return atelier_mathcheck


def _mk():
    import atelier_mistakes

    return atelier_mistakes


# ---------------------------------------------------------------------------
# Session state
# ---------------------------------------------------------------------------
def set_session(sid: Any) -> None:
    """The chat session the current turn belongs to (set by the companion before routing)."""
    _TL.sid = str(sid or "")


def current_session() -> str:
    return getattr(_TL, "sid", "") or "default"


def ensure(conn: sqlite3.Connection) -> None:
    conn.execute(_TABLE)


def load(conn: sqlite3.Connection, sid: str) -> dict[str, Any] | None:
    with _LOCK:
        if sid in _MEM:
            return _MEM[sid]
    st = None
    try:
        ensure(conn)
        r = conn.execute("SELECT state_json FROM math_tutor WHERE session = ?", (sid,)).fetchone()
        if r:
            st = json.loads(r[0] or "{}") or None
    except (sqlite3.Error, ValueError):
        st = None
    with _LOCK:
        _MEM[sid] = st
    return st


def save(conn: sqlite3.Connection, sid: str, st: dict[str, Any]) -> None:
    with _LOCK:
        _MEM[sid] = st
    ensure(conn)
    conn.execute("INSERT INTO math_tutor (session, mode, state_json, updated_at) VALUES (?, ?, ?, ?) "
                 "ON CONFLICT(session) DO UPDATE SET mode = excluded.mode, state_json = excluded.state_json, updated_at = excluded.updated_at",
                 (sid, st.get("mode", ""), json.dumps(st, ensure_ascii=False), db._now_iso()))
    conn.commit()


def clear(conn: sqlite3.Connection, sid: str) -> None:
    with _LOCK:
        _MEM[sid] = None
    try:
        ensure(conn)
        conn.execute("DELETE FROM math_tutor WHERE session = ?", (sid,))
        conn.commit()
    except sqlite3.Error:
        pass


def remember_last(sid: str, text: str) -> None:
    _LAST[sid] = text


# ---------------------------------------------------------------------------
# Show the steps
# ---------------------------------------------------------------------------
def steps_math(res: dict[str, Any]) -> dict[str, Any]:
    """The structured "math" field for a worked solution."""
    return {**_steps().public(res), "mode": "steps"}


def show_steps(text: str) -> dict[str, Any]:
    """{"reply", "speak", "math", "ok"} for a step-by-step ask."""
    S = _steps()
    if not S.available():
        return {"ok": False, "reply": S.NO_SYMPY, "speak": S.NO_SYMPY, "math": None}
    res = S.solve(text)
    if not res.get("ok"):
        why = res.get("why") or "I couldn't work that one out step by step."
        short = ""
        if res.get("kind"):
            try:
                short = _M().answer(S.clean_ask(text))
            except Exception:
                short = ""
        if short and not short.startswith("I couldn't") and short != _M().NO_SYMPY:
            why += f" SymPy's answer without steps: {short}"
        return {"ok": False, "reply": why, "speak": why, "math": None}
    return {"ok": True, "reply": S.to_text(res), "speak": f"{res['answer_text']}. The steps are on screen.", "math": steps_math(res)}


# ---------------------------------------------------------------------------
# Checking a typed step or answer against SymPy's working
# ---------------------------------------------------------------------------
def _clean_user(s: str) -> str:
    s = (s or "").strip().strip(" .?!")
    s = re.sub(r"^(?:that\s+)?(?:it'?s|it\s+is|the\s+answer\s+is|answer\s*[:=]?)\s*", "", s, flags=re.I)
    return s.strip()


def _nums(s: str) -> list[Any]:
    M = _M()
    out = []
    for part in re.split(r",|;|\bor\b|\band\b", s):
        p = re.sub(r"^\s*(?:[a-zA-Zλ]+\s*=)\s*", "", part).strip()
        if p:
            out.append(M.parse(p))
    return out


def check_against(res: dict[str, Any], text: str) -> dict[str, Any]:
    """{"ok": True/False/None, "final": bool, "why": str, "step": int} for what the student typed."""
    import sympy as sp

    S, M = _steps(), _M()
    kind = res.get("kind", "")
    u = _clean_user(text)
    if not u:
        return {"ok": None, "final": False, "why": "Type the step or answer you got."}
    try:
        if kind == "ode":
            eq, f, x, ics, _c = S._parse_ode(res["_expr"])
            U = M.parse(re.sub(r"^\s*y\s*(?:\(\s*[xt]\s*\))?\s*=\s*", "", u))
            U = U.rhs if isinstance(U, sp.Eq) else U
            good = bool(sp.checkodesol(eq, sp.Eq(f(x), U))[0])
            if good and ics:
                if all(S._zero(S._at(k, f, x, U) - v) for k, v in ics.items()):
                    return {"ok": True, "final": True, "why": "It satisfies the equation and the initial conditions."}
                return {"ok": False, "final": True, "why": "It solves the equation but doesn't meet the initial conditions."}
            if good:
                order = sp.ode_order(eq, f(x))
                consts = [c for c in U.free_symbols if c != x]
                if len(consts) < order:
                    return {"ok": False, "final": True, "why": f"It solves the equation, but the general solution needs {order} arbitrary constants."}
                return {"ok": True, "final": True, "why": "It satisfies the equation when you substitute it back."}
            return {"ok": False, "final": True, "why": "Substituting it back doesn't satisfy the equation."}
        if kind in ("equation", "eigen", "lagrange"):
            want = [sp.sympify(v) for v in re.findall(r"[^,\[\]]+", res.get("_final", "").strip("[]"))]
            got = _nums(u)
            hit = [any(S._zero(g - w) for w in want) for g in got]
            if got and all(hit) and len(got) >= len(want):
                return {"ok": True, "final": True, "why": "All of them check out."}
            if got and any(hit):
                return {"ok": False, "final": True, "why": "Some of those are right, but not all."}
            return {"ok": False, "final": True, "why": "Those don't match."}
        if kind in ("rref", "inverse", "det") and "[" in u:
            U = M._matrix(u[u.index("["): u.rindex("]") + 1])
            F = sp.sympify(res["_final"])
            ok = (U - F).is_zero_matrix if hasattr(F, "shape") and U.shape == F.shape else False
            return {"ok": ok, "final": True, "why": "That matrix matches." if ok else "That matrix doesn't match."}
        U = M.parse(re.sub(r"\s*\+\s*(?:C\d*|c|K|k)\s*$", "", u))
        U = U.rhs if isinstance(U, sp.Eq) else U
        F = sp.sympify(res.get("_final") or "0")
        x = sp.Symbol(res.get("_var") or "x")
        if kind == "integral" and F.has(x):
            if S._zero(sp.diff(U - F, x)):
                c = "" if re.search(r"\+\s*(?:C\d*|c|K|k)\s*$", u) else " Don't forget + C."
                return {"ok": True, "final": True, "why": "Its derivative gives back the integrand." + c}
        elif S._zero(U - F):
            return {"ok": True, "final": True, "why": "That's the answer."}
        for i, v in enumerate(res.get("_values") or [], 1):
            try:
                if S._zero(U - sp.sympify(v)):
                    return {"ok": True, "final": False, "why": "That matches a step on the way. Keep going.", "step": i}
            except Exception:
                continue
        return {"ok": False, "final": True, "why": "That doesn't match where this is heading."}
    except Exception:
        return {"ok": None, "final": False, "why": "I couldn't read that. Write it in plain form, like 2x cos(x^2)."}


# ---------------------------------------------------------------------------
# Hint ladder
# ---------------------------------------------------------------------------
def _tip(method: str) -> str:
    for part in [p.strip() for p in (method or "").split(",")]:
        if part in TIPS:
            return TIPS[part]
    return "Start by naming what kind of problem it is."


def _hints(res: dict[str, Any]) -> list[dict[str, str]]:
    st = res.get("steps") or []
    return st[:-1] if len(st) > 1 else []


def hint_math(st: dict[str, Any]) -> dict[str, Any]:
    res = st["res"]
    hs = _hints(res)
    lvl = st.get("level", 1)
    shown = hs[: max(0, lvl - 1)]
    out = {k: v for k, v in _steps().public(res).items() if k not in ("answer_text", "answer_latex", "check", "steps")}
    return out | {"mode": "hint", "hint": {"level": lvl, "of": 1 + len(hs)}, "steps": shown, "answer_text": "", "answer_latex": "", "check": ""}


_TAILQ = "Type your next step and I'll check it, or say “next hint” or “show answer”."


def _hint_reply(st: dict[str, Any]) -> str:
    res = st["res"]
    hs = _hints(res)
    lvl = st["level"]
    total = 1 + len(hs)
    if lvl <= 1:
        return f"Hint 1 of {total}: this is a **{res.get('method') or 'standard'}** problem. {_tip(res.get('method', ''))}\n\n{_TAILQ}"
    if lvl - 2 < len(hs):
        s = hs[lvl - 2]
        return f"Hint {lvl} of {total}: **{s['title']}** — {s['why']}\n\n$${s['latex']}$$\n\n{_TAILQ}"
    return "That's every hint short of the answer. Finish it and type your answer to check, or say “show answer”."


def hint_start(conn: sqlite3.Connection, sid: str, problem: str) -> dict[str, Any]:
    S = _steps()
    if not S.available():
        return {"ok": False, "reply": S.NO_SYMPY, "math": None}
    res = S.solve(problem)
    if not res.get("ok"):
        why = res.get("why") or ""
        return {"ok": False, "reply": "I can't work that one out exactly, so I won't guess at hints. " + why, "math": None}
    st = {"mode": "ladder", "problem": S.clean_ask(problem), "res": res, "level": 1, "logged": False}
    save(conn, sid, st)
    return {"ok": True, "reply": _hint_reply(st), "math": hint_math(st), "speak": f"Hint one. This is a {res.get('method')} problem."}


def hint_next(conn: sqlite3.Connection, sid: str, stuck: bool = False) -> dict[str, Any]:
    st = load(conn, sid)
    if not st or st.get("mode") != "ladder":
        return {"ok": False, "reply": "No problem open. Say “give me a hint on …” with the problem.", "math": None}
    total = 1 + len(_hints(st["res"]))
    if st["level"] >= total and stuck:
        return hint_answer(conn, sid)
    st["level"] = min(st["level"] + 1, total + 1)
    save(conn, sid, st)
    return {"ok": True, "reply": _hint_reply(st), "math": hint_math(st)}


def hint_answer(conn: sqlite3.Connection, sid: str) -> dict[str, Any]:
    st = load(conn, sid)
    if not st or st.get("mode") != "ladder":
        return {"ok": False, "reply": "No problem open. Say “give me a hint on …” with the problem.", "math": None}
    res = st["res"]
    clear(conn, sid)
    return {"ok": True, "reply": _steps().to_text(res), "math": steps_math(res), "speak": f"{res['answer_text']}."}


def hint_attempt(conn: sqlite3.Connection, sid: str, text: str) -> dict[str, Any] | None:
    st = load(conn, sid)
    if not st or st.get("mode") != "ladder":
        return None
    res = st["res"]
    v = check_against(res, text)
    if v["ok"] is None:
        return {"ok": True, "reply": v["why"], "math": hint_math(st)}
    if v["ok"] and v.get("final"):
        clear(conn, sid)
        return {"ok": True, "reply": f"Right. {v['why']}\n\n{_steps().to_text(res, header=False)}", "math": steps_math(res),
                "speak": "That's right."}
    if v["ok"]:
        return {"ok": True, "reply": f"Yes. {v['why']}", "math": hint_math(st)}
    et = ""
    try:
        et = _mk().classify(res.get("kind", ""), _clean_user(text), res.get("_final", ""), expr=res.get("_expr", "") if res.get("kind") != "ode" else "",
                            var=res.get("_var") or "x", wrong_text=text)
    except Exception:
        et = ""
    note = f" It looks like a {et}." if et and et not in ("other", "wrong method") else ""
    if not st.get("logged"):
        try:
            _mk().record(conn, st["problem"], _clean_user(text), _right_of(res), kind=res.get("kind", ""), text=st["problem"],
                         expr=res.get("_expr", "") if res.get("kind") != "ode" else "", var=res.get("_var") or "x", source="tutor",
                         error_type=et if et else "")
            st["logged"] = True
            save(conn, sid, st)
            note += " (Saved to your mistake journal.)"
        except Exception:
            pass
    return {"ok": True, "reply": f"Not right. {v['why']}{note} Try again, or say “next hint”.", "math": hint_math(st), "speak": "Not quite."}


def _right_of(res: dict[str, Any]) -> str:
    t = res.get("answer_text") or ""
    if res.get("kind") in ("integral", "derivative", "partial"):
        m = re.search(r"=\s*(.+)$", t)
        return m.group(1).strip() if m else t
    return t


# ---------------------------------------------------------------------------
# Mistakes: from a failed check, from "I got this wrong", listing and a quiz
# ---------------------------------------------------------------------------
_CHECK_RX = re.compile(r"^(?:(?:can\s+you\s+|please\s+)?(?:check|verify)(?:\s+(?:my\s+(?:answer|work)|this|that|if|whether))?\s*[:,-]?\s+|is\s+(?:it\s+true\s+that\s+)?)(?P<b>.+)$", re.I)
_CLAIM_RX = re.compile(r"^(?:the\s+)?(?P<n>(?:second |third |2nd |3rd )?)(?P<k>derivative|integral|antiderivative)\s+of\s+(?P<f>.+?)\s+"
                       r"(?:is\s+equal\s+to|equal\s+to|is\s+the\s+same\s+as|is|=|equals?|gives?)\s+(?P<g>.+?)(?:\s*,?\s*(?:right|correct))?$", re.I)


def parse_claim(body: str) -> dict[str, str] | None:
    """'derivative of sin(x^2) is cos(x^2)' -> problem, wrong, kind, expr."""
    body = re.sub(r"\s+", " ", (body or "").strip()).rstrip("?.! ")
    m = _CLAIM_RX.match(body)
    if m:
        k = "derivative" if m.group("k").lower() == "derivative" else "integral"
        f = m.group("f").strip()
        fx, var = _M()._wrt(f)
        return {"problem": f"{m.group('n')}{k} of {f}".strip(), "wrong": m.group("g").strip(), "kind": k,
                "expr": _M()._expr_part(fx), "var": var or "x"}
    m = re.match(r"^(.+?)\s*(?:=|==|equals|is\s+the\s+same\s+as)\s*(.+)$", body, re.I)
    if m and not _M()._is_ode(body):
        return {"problem": f"simplify {m.group(1).strip()}", "wrong": m.group(2).strip(), "kind": "algebra", "expr": m.group(1).strip(),
                "var": "x", "right": m.group(1).strip()}
    return None


def _right_for(claim: dict[str, str]) -> tuple[str, dict[str, Any] | None]:
    if claim.get("right"):
        return claim["right"], None
    res = _steps().solve(claim["problem"])
    if res.get("ok"):
        r = _right_of(res)
        return r, res
    return "", None


def log_failed_check(conn: sqlite3.Connection, text: str, reply: str) -> dict[str, Any] | None:
    """After a 'check my answer' came back wrong: save it to the journal. Returns the saved row or None."""
    if not re.match(r"^(?:not\s+quite|no\b|those\s+aren'?t\s+equal)", (reply or "").strip(), re.I):
        return None
    m = _CHECK_RX.match(re.sub(r"\s+", " ", text.strip()))
    if not m:
        return None
    claim = parse_claim(m.group("b"))
    if not claim:
        return None
    right, _res = _right_for(claim)
    return _mk().record(conn, claim["problem"], claim["wrong"], right, kind=claim["kind"], text=text, expr=claim.get("expr", ""),
                        var=claim.get("var", "x"), source="check")


def _drop_course(p: str) -> str:
    try:
        import atelier_courses

        fa = atelier_courses.find_alias(p)
        if fa:
            a, b = fa[1].span()
            head = re.sub(r"\s*(?:,|\b(?:for|in|from|on)\b)\s*(?:my\s+|the\s+)?$", "", p[:a], flags=re.I)
            return (head + p[b:]).strip(" ,") or p
    except Exception:
        pass
    return p


def log_wrong(conn: sqlite3.Connection, body: str) -> dict[str, Any]:
    """'I got this wrong: …' in its usual shapes."""
    b = re.sub(r"\s+", " ", (body or "").strip()).rstrip("?.! ")
    right_given = ""
    m = re.search(r",?\s*(?:but\s+)?(?:the\s+)?(?:right|correct|real|actual)?\s*answer\s+(?:is|was|should\s+be)\s+(.+)$", b, re.I)
    if m:
        right_given, b = m.group(1).strip(), b[: m.start()].strip(" ,")
    claim = parse_claim(re.sub(r"^(?:check(?:\s+my\s+answer)?\s*[:,-]?\s*)", "", b, flags=re.I))
    if not claim:
        m = re.match(r"^(.+?),?\s*(?:and\s+)?(?:i|I)\s+(?:wrote|put|got|said|answered|had)\s+(.+)$", b)
        if m:
            prob, wrong = m.group(1).strip(" ,:"), m.group(2).strip()
        else:
            prob, wrong = b, ""
        S = _steps()
        kind = S.detect(S.clean_ask(prob))
        expr, var = "", "x"
        res = S.solve(prob) if kind else {"ok": False}
        if res.get("ok"):
            expr, var = (res.get("_expr", "") if res.get("kind") != "ode" else ""), res.get("_var") or "x"
        claim = {"problem": _drop_course(S.clean_ask(prob) or prob), "wrong": wrong, "kind": kind, "expr": expr, "var": var}
        right = _right_of(res) if res.get("ok") else ""
    else:
        right, _res = _right_for(claim)
    right = right or right_given
    row = _mk().record(conn, claim["problem"], claim["wrong"], right, kind=claim["kind"], text=body,
                       expr=claim.get("expr", ""), var=claim.get("var", "x"), source="told")
    return row


def mistakes_reply(conn: sqlite3.Connection, course_text: str = "") -> str:
    mk = _mk()
    course = ""
    if course_text.strip():
        try:
            import atelier_courses

            c = atelier_courses.resolve(conn, course_text)
            course = c["slug"] if c else ""
        except Exception:
            course = ""
    s = mk.summary(conn, course)
    ms = mk.listing(conn, course, 10)
    if not ms:
        return "No mistakes saved yet. When a checked answer comes back wrong, or you say “I got this wrong: …”, it lands here."
    top = ", ".join(f"{k} ({v})" for k, v in list(s["by_type"].items())[:3])
    head = f"{s['count']} mistake{'s' * (s['count'] != 1)} saved" + (f" for {mk._course_name(conn, course)}" if course else "") + f". Most common: {top}."
    if s["due"]:
        head += f" {s['due']} due for review; say “quiz me on my mistakes”."
    lines = []
    for m in ms:
        where = f"{m['course_name']} · " if m.get("course_name") else ""
        lines.append(f"- {where}{m['problem']}: you wrote {m['wrong'] or '—'}" + (f", right is {m['right']}" if m.get("right") else "") + f" ({m['error_type']})")
    return f"{head}\n\n---\n\n" + "\n".join(lines)


def quiz_start(conn: sqlite3.Connection, sid: str, course_text: str = "") -> dict[str, Any]:
    mk = _mk()
    course = ""
    if course_text.strip():
        try:
            import atelier_courses

            c = atelier_courses.resolve(conn, course_text)
            course = c["slug"] if c else ""
        except Exception:
            course = ""
    due = mk.due_cards(conn, 10, course)
    items = []
    for d in due:
        m = mk.get(conn, d["mistake_id"])
        items.append({"mistake_id": m["id"], "card_id": d["card_id"], "problem": m["problem"], "right": m["right"], "kind": m["kind"], "due": True})
    practice = False
    if not items:
        practice = True
        for m in mk.listing(conn, course, 5):
            items.append({"mistake_id": m["id"], "card_id": m.get("card_id"), "problem": m["problem"], "right": m["right"], "kind": m["kind"], "due": False})
    if not items:
        return {"ok": False, "reply": "No mistakes saved yet, so there's nothing to quiz. Wrong checked answers land in the journal automatically.", "math": None}
    st = {"mode": "quiz", "items": items, "pos": 0, "right": 0}
    save(conn, sid, st)
    n = len(items)
    lead = f"Mistake quiz: {n} {'to practise' if practice else 'due'}." + (" None are due, so this is extra practice." if practice else "")
    return {"ok": True, "reply": f"{lead}\n\nQ1: {items[0]['problem']}\n\nType your answer, or say “skip question”.", "math": None}


def _quiz_next(conn: sqlite3.Connection, sid: str, st: dict[str, Any], prefix: str) -> dict[str, Any]:
    st["pos"] += 1
    items = st["items"]
    if st["pos"] >= len(items):
        clear(conn, sid)
        return {"ok": True, "reply": f"{prefix}\n\nDone: {st['right']} of {len(items)} right. Missed ones come back sooner.", "math": None}
    save(conn, sid, st)
    return {"ok": True, "reply": f"{prefix}\n\nQ{st['pos'] + 1}: {items[st['pos']]['problem']}", "math": None}


def quiz_answer(conn: sqlite3.Connection, sid: str, text: str, skip: bool = False) -> dict[str, Any] | None:
    st = load(conn, sid)
    if not st or st.get("mode") != "quiz":
        return None
    it = st["items"][st["pos"]]
    if skip:
        return _quiz_next(conn, sid, st, f"Skipped. The answer is {it['right'] or 'not saved'}.")
    ok = None
    res = _steps().solve(it["problem"]) if it.get("kind") else {"ok": False}
    if res.get("ok"):
        ok = check_against(res, text).get("ok")
    elif it.get("right"):
        ok = _M().check_step(_clean_user(text), it["right"]).get("ok")
    if ok is None:
        return {"ok": True, "reply": "I couldn't check that one. Type it in plain form, or say “skip question”.", "math": None}
    if it.get("due") and it.get("card_id"):
        try:
            import atelier_study

            atelier_study.review(conn, int(it["card_id"]), 0, rating=3 if ok else 1)
        except Exception:
            pass
    if ok:
        st["right"] += 1
        return _quiz_next(conn, sid, st, "Right.")
    return _quiz_next(conn, sid, st, f"Not quite. The answer is {it['right'] or _right_of(res)}.")


# ---------------------------------------------------------------------------
# Chat routes (installed in atelier_chatroute's table, ahead of its maths route)
# ---------------------------------------------------------------------------
def _out(skill: str, r: dict[str, Any], **kw: Any) -> Any:
    import atelier_companion

    o = atelier_companion.Out(skill, r["reply"], speak=r.get("speak"), **kw)
    if r.get("math"):
        o["math"] = r["math"]
    return o


def _mathy(text: str) -> bool:
    try:
        import atelier_chatroute as CR

        return bool(CR._MATHY.search(CR._MATH_WORDS.sub(" ", text)))
    except Exception:
        return True


def _active(conn: sqlite3.Connection, mode: str = "") -> dict[str, Any] | None:
    st = load(conn, current_session())
    if st and (not mode or st.get("mode") == mode):
        return st
    return None


_STEPS_RX = (
    r"^(?P<bare>(?:can\s+you\s+|please\s+|now\s+)?(?:show|give)\s+(?:me\s+)?(?:the\s+|all\s+the\s+|your\s+)?(?:steps|working|work(?:ing)?|full\s+solution)"
    r"(?:\s+(?:please|for\s+(?:that|this|it)|step\s+by\s+step))?|how\s+did\s+you\s+get\s+(?:that|this)|steps\s+please)"
    r"|^(?:can\s+you\s+|could\s+you\s+|please\s+)?(?:show\s+(?:me\s+)?(?:the\s+|all\s+the\s+)?(?:steps|working|work)\s+(?:for|to|of|on)"
    r"|walk\s+me\s+through|give\s+me\s+(?:the\s+)?steps\s+(?:for|to|of)|steps\s+(?:for|to)|explain\s+how\s+to"
    r"|how\s+(?:do|would|should|can)\s+(?:i|you|we)\s+(?=(?:solve|integrate|differentiate|find|compute|evaluate|do|get|take|row\s+reduce|work\s+out)\b)"
    r"|step\s+by\s+step\s*[:,-]?)\s*(?P<x>.+)"
    r"|^(?P<x2>.+?)\s*,?\s+(?:step\s+by\s+step|with\s+(?:the\s+)?steps|show(?:ing)?\s+(?:me\s+)?(?:the\s+|your\s+)?(?:steps|work(?:ing)?)|and\s+show\s+(?:me\s+)?(?:the\s+)?(?:steps|work(?:ing)?))"
)


def sk_steps(conn, text, low, m):
    gd = m.groupdict()
    sid = current_session()
    body = (gd.get("x") or gd.get("x2") or "").strip()
    if gd.get("bare") and not body:
        last = _LAST.get(sid)
        if not last:
            st = _active(conn, "ladder")
            if st:
                return _out("math_steps", hint_answer(conn, sid))
            return _out("math_steps", {"reply": "Which problem? Say it like “show me the steps for integrate x^2 sin(x)”."})
        body = last
    S = _steps()
    if not _mathy(body) or not S.detect(S.clean_ask(text if not gd.get("bare") else body)) and not S.detect(S.clean_ask(body)):
        return None  # "how do I solve this problem" — words, not maths
    r = show_steps(text if not gd.get("bare") else body)
    if r["ok"]:
        remember_last(sid, body)
    return _out("math_steps", r)


_HINT_START_RX = (
    r"^(?:give\s+me\s+|can\s+i\s+(?:get|have)\s+|i\s+(?:need|want)\s+|(?:could|can)\s+you\s+give\s+me\s+)?(?:a\s+|some\s+)?hints?\s+(?:on|for|with|about)\s+"
    r"(?:this\s+|the\s+)?(?:problem\s*)?[:,-]?\s*(?P<x>.+)"
    r"|^hints?\s*[:,-]\s*(?P<x2>.+)"
    r"|^(?:tutor|coach|guide)\s+me\s+(?:through|on|with)\s*(?:this\s+|the\s+)?(?:problem\s*)?[:,-]?\s*(?P<x3>.+)"
)


def sk_hint_start(conn, text, low, m):
    gd = m.groupdict()
    prob = (gd.get("x") or gd.get("x2") or gd.get("x3") or "").strip()
    S = _steps()
    if not _mathy(prob) or not S.detect(S.clean_ask(prob)):
        if re.fullmatch(r"(?:it|this|that)", prob, re.I) and _LAST.get(current_session()):
            prob = _LAST[current_session()]
        else:
            return _out("math_hint", {"reply": "Type the problem itself, like “hint for integrate x e^x” or “tutor me through y'' + 4y = 0”."})
    return _out("math_hint", hint_start(conn, current_session(), prob))


_HINT_MORE_RX = (
    r"^(?P<next>(?:(?:give\s+me\s+|can\s+i\s+(?:get|have)\s+|i\s+need\s+)?(?:a\s+|the\s+)?(?:next|another|one\s+more|more|a)\s+hint|hint\s+please|another\s+one|hint)"
    r"(?:\s+please)?)"
    r"|^(?P<stuck>i'?m\s+(?:still\s+)?stuck|still\s+stuck|stuck|i\s+don'?t\s+(?:get|know)\s+(?:it|this|what\s+to\s+do))"
    r"|^(?P<ans>(?:show|give|tell)\s+(?:me\s+)?(?:the\s+)?(?:full\s+)?(?:answer|solution)|i\s+give\s+up|reveal\s+(?:the\s+)?answer|just\s+(?:show|give)\s+(?:me\s+)?(?:the\s+)?answer)"
    r"|^(?P<skip>skip\s+(?:this|that|it|the)?\s*(?:one|question|problem)|skip\s+(?:this|that|it)|next\s+question|pass)"
    r"|^(?P<stop>(?:stop|end|quit|cancel)\s+(?:the\s+)?(?:hints?|tutor(?:ing)?|quiz|mistake\s+quiz|ladder))"
)


def sk_hint_more(conn, text, low, m):
    gd = m.groupdict()
    sid = current_session()
    st = load(conn, sid)
    mode = (st or {}).get("mode")
    if gd.get("stop"):
        if not st:
            return None
        clear(conn, sid)
        return _out("math_hint", {"reply": "Stopped. Say “give me a hint on …” any time."})
    if mode == "quiz":
        if gd.get("skip") or gd.get("ans"):
            return _out("math_quiz", quiz_answer(conn, sid, "", skip=True))
        return _out("math_quiz", {"reply": "No hints in the mistake quiz. Type your answer, or say “skip question”."})
    if gd.get("skip"):
        return None
    if mode != "ladder":
        if gd.get("ans") or gd.get("stuck"):
            return None
        return _out("math_hint", {"reply": "No problem open. Say “give me a hint on …” with the problem."})
    if gd.get("ans"):
        return _out("math_hint", hint_answer(conn, sid))
    return _out("math_hint", hint_next(conn, sid, stuck=bool(gd.get("stuck"))))


_FN_WORDS = r"(?:sin|cos|tan|sec|csc|cot|exp|log|ln|sqrt|sinh|cosh|tanh|arctan|arcsin|arccos|asin|acos|atan|pi|or|and|lambda)"
_MATHTAIL = rf"(?!.*\b(?!{_FN_WORDS}\b)[a-z]{{3,}}\b)(?=.*[\d^*/+=()'\[\]])"  # maths only: no ordinary words, some operator
_ATTEMPT_RX = (
    r"^(?:i\s+(?:got|get|have|think\s+it'?s|think\s+the\s+answer\s+is)|is\s+it|is\s+the\s+answer|(?:my|the)\s+answer\s+is|my\s+answer"
    r"|my\s+(?:next\s+)?step\s+is|my\s+step|next\s+step\s+is|it'?s)\s*(?:[:,]|-(?=\s))?\s*" + _MATHTAIL + r"(?P<a>.+)"
    r"|^" + _MATHTAIL + r"(?=.*[a-zA-Zλπ])(?![^\[]*\])(?!.*\[[^\]]*$)(?![^(]*\))(?!.*\([^)]*$)(?P<bare>[-\w\s^*/+().,=√π'λ\[\]]{1,120})"
)
_WORDY = re.compile(r"\b(?!(?:sin|cos|tan|sec|csc|cot|exp|log|sqrt|sinh|cosh|tanh|arctan|arcsin|arccos|asin|acos|atan|pi|or|and|lambda)\b)[a-z]{3,}\b", re.I)


def sk_attempt(conn, text, low, m):
    gd = m.groupdict()
    sid = current_session()
    st = load(conn, sid)
    if not st:
        return None
    a = (gd.get("a") or gd.get("bare") or "").strip()
    if _WORDY.search(re.sub(r"^(?:the\s+answer\s+is|it'?s|it\s+is)\s+", "", a, flags=re.I)) or not re.search(r"[\d^*/+=()\[\]']|\b[a-z]\b", a, re.I):
        return None  # ordinary words while a problem is open go on to the rest of the table
    if st.get("mode") == "quiz":
        return _out("math_quiz", quiz_answer(conn, sid, a))
    r = hint_attempt(conn, sid, a)
    return _out("math_hint", r) if r else None


_WRONG_RX = (
    r"^(?:i\s+got\s+(?:this|it|that|one|a\s+problem|the\s+\w+|\w+\s+\d+)?\s*wrong|i\s+messed\s+up(?:\s+on)?|i\s+made\s+a\s+mistake(?:\s+on)?"
    r"|(?:add|log|save|put)\s+(?:this\s+|a\s+)?(?:to\s+my\s+mistakes|mistake|to\s+(?:my\s+|the\s+)?mistake\s+journal)|mistake)\s*[:,-]\s*(?P<x>.+)"
)


def sk_wrong(conn, text, low, m):
    body = m.group("x").strip()
    row = log_wrong(conn, body)
    if not row:
        return _out("mistake", {"reply": "I couldn't save that one."})
    where = f" ({row['course_name']})" if row.get("course_name") else ""
    right = f" The right answer is {row['right']}." if row.get("right") else " I couldn't work out the right answer, so the card asks you to redo it."
    dup = " It was already in your journal." if row.get("duplicate") else ""
    return _out("mistake", {"reply": f"Saved to your mistake journal{where}: {row['problem']} — {row['error_type']}.{right}{dup} "
                                     "It's in your Mistakes deck for review."},
                tool_events=[{"tool": "save_mistake", "status": "ok", "summary": f"#{row['id']} · {row['error_type']}"}])


_MISTAKES_RX = (
    r"^(?P<quiz>(?:quiz|test|drill)\s+me\s+on\s+(?:my\s+)?(?:old\s+)?mistakes|(?:review|practi[cs]e|redo|go\s+over)\s+my\s+mistakes|mistake\s+quiz)"
    r"(?:\s+(?:for|in|from)\s+(?P<c>[\w&.' -]{2,30}))?"
    r"|^(?:(?:show|list|read|open)(?:\s+me)?\s+(?:all\s+)?my\s+mistakes|my\s+mistakes|(?:my\s+)?mistake\s+journal|what\s+mistakes\s+(?:do|have)\s+i\s+(?:make|made)"
    r"|what\s+do\s+i\s+(?:usually\s+|keep\s+)?get\s+wrong)(?:\s+(?:for|in|from)\s+(?P<c2>[\w&.' -]{2,30}))?"
)


def sk_mistakes(conn, text, low, m):
    gd = m.groupdict()
    if gd.get("quiz"):
        return _out("math_quiz", quiz_start(conn, current_session(), gd.get("c") or ""))
    reply = mistakes_reply(conn, gd.get("c2") or "")
    return _out("mistakes", {"reply": reply, "speak": reply.split("\n\n---")[0]})


def wrap_math(fn):
    """Wrap the everyday maths route: remember the ask (for a bare “show me the steps”) and log failed checks."""

    def sk_math(conn, text, low, m):
        out = fn(conn, text, low, m)
        if out is None:
            return None
        sid = current_session()
        try:
            if not _CHECK_RX.match(text.strip()):
                remember_last(sid, text)
            row = log_failed_check(conn, text, out.get("reply") or "")
            if row and row.get("id"):
                where = f", {row['course_name']}" if row.get("course_name") else ""
                out["reply"] = (out["reply"] or "").rstrip() + f" Saved to your mistake journal ({row['error_type']}{where})."
                out["tool_events"] = list(out.get("tool_events") or []) + [{"tool": "save_mistake", "status": "ok", "summary": f"#{row['id']} · {row['error_type']}"}]
        except Exception:
            pass
        return out

    return sk_math


ROUTES = [
    ("math_quiz", _MISTAKES_RX, sk_mistakes),
    ("mistake", _WRONG_RX, sk_wrong),
    ("math_hint_more", _HINT_MORE_RX, sk_hint_more),
    ("math_hint", _HINT_START_RX, sk_hint_start),
    ("math_steps", _STEPS_RX, sk_steps),
    ("math_attempt", _ATTEMPT_RX, sk_attempt),
]


def _guard_quiz_intent() -> None:
    """“quiz me on my mistakes” is ours: the instant quiz command (which runs before the skill table) passes on it."""
    try:
        import atelier_commands as C

        for it in C.INTENTS:
            if it.name == "quiz" and not getattr(it.fn, "_df_math", False):
                orig = it.fn

                def fn(conn, s, text, _o=orig):
                    if re.search(r"\bmistakes?\b", text or "", re.I):
                        return None
                    return _o(conn, s, text)

                fn._df_math = True  # type: ignore[attr-defined]
                it.fn = fn
    except Exception:
        pass


def install(defs: list[tuple[str, str, Any]]) -> list[tuple[str, str, Any]]:
    """Our routes first; the existing maths route wrapped."""
    _guard_quiz_intent()
    out = [(n, p, wrap_math(f) if n == "math" else f) for n, p, f in defs]
    return ROUTES + out


# ---------------------------------------------------------------------------
# HTTP (wired from server.py)
# ---------------------------------------------------------------------------
def api_post(conn: sqlite3.Connection, path: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
    text = str(body.get("text") or "").strip()
    if path == "/api/math/solve":
        if not text:
            return {"error": "text is required"}, 400
        if body.get("steps", True):
            S = _steps()
            res = S.solve(text)
            return {**S.public(res), "text": S.to_text(res)}, 200
        a = _M().answer(text)
        return {"ok": bool(a), "answer_text": a}, 200
    if path == "/api/math/hint":
        sid = str(body.get("session_id") or "api")
        action = str(body.get("action") or "").lower()
        st = load(conn, sid)
        if action == "start" or (not action and text and not st):
            if not text:
                return {"error": "text is required"}, 400
            r = hint_start(conn, sid, text)
        elif action in ("next", "stuck"):
            r = hint_next(conn, sid, stuck=action == "stuck")
        elif action in ("answer", "show"):
            r = hint_answer(conn, sid)
        elif action == "stop":
            clear(conn, sid)
            r = {"ok": True, "reply": "Stopped.", "math": None}
        elif action == "check" or (not action and text):
            r = (quiz_answer(conn, sid, text) if (st or {}).get("mode") == "quiz" else hint_attempt(conn, sid, text)) or \
                {"ok": False, "reply": "No problem open.", "math": None}
        else:
            r = {"ok": bool(st), "reply": _hint_reply(st) if st and st.get("mode") == "ladder" else "No problem open.",
                 "math": hint_math(st) if st and st.get("mode") == "ladder" else None}
        st2 = load(conn, sid)
        return {**r, "active": bool(st2), "mode": (st2 or {}).get("mode", "")}, 200
    return {"error": "Not found"}, 404


def api_get(conn: sqlite3.Connection, path: str, qs: dict[str, list[str]]) -> tuple[dict[str, Any], int]:
    if path == "/api/math/mistakes":
        return _mk().api_get(conn, qs)
    if path == "/api/math/hint":
        sid = (qs.get("session_id") or ["api"])[0]
        st = load(conn, sid)
        if st and st.get("mode") == "ladder":
            return {"active": True, "mode": "ladder", "reply": _hint_reply(st), "math": hint_math(st)}, 200
        return {"active": bool(st), "mode": (st or {}).get("mode", "")}, 200
    return {"error": "Not found"}, 404
