"""Show the steps: real step-by-step working from SymPy (integrals, derivatives, ODEs, linear algebra, Calc III).

solve(text) -> {"ok", "kind", "method", "problem", "problem_latex", "answer_text", "answer_latex", "steps", "check"}
Each step is {"title": short words, "latex": LaTeX, "why": one plain sentence}. "check" says how the answer was verified,
and is "" when it wasn't. SymPy does the maths; nothing here is guessed. SymPy is optional: without it solve() says so.
"""

from __future__ import annotations

import re
from typing import Any

import atelier_mathcheck as M

NO_SYMPY = "Step-by-step working needs the optional SymPy add-on, and it isn't installed here."
MAX_STEPS = 18


class CantDo(Exception):
    pass


def available() -> bool:
    return M.available()


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
class _Ctx:
    def __init__(self) -> None:
        self.steps: list[dict[str, str]] = []
        self.names: dict[Any, Any] = {}
        self.values: list[str] = []  # plain SymPy text of intermediate results (the tutor checks typed steps against them)

    def L(self, e: Any) -> str:
        import sympy as sp

        if self.names and hasattr(e, "subs"):
            e = e.subs(self.names)
        return sp.latex(e, ln_notation=True, fold_func_brackets=True)

    def add(self, title: str, latex: str, why: str, value: Any = None) -> None:
        if len(self.steps) < MAX_STEPS:
            self.steps.append({"title": title, "latex": latex, "why": why})
        if value is not None:
            try:
                self.values.append(str(value.subs(self.names) if self.names and hasattr(value, "subs") else value))
            except Exception:
                pass


def _plain(e: Any) -> str:
    return M._fmt(e)


def _result(kind: str, method: str, problem: str, problem_latex: str, ans: Any, ans_latex: str, ctx: _Ctx,
            check: str = "", answer_text: str = "", *, expr: Any = None, var: Any = None) -> dict[str, Any]:
    """`ans`, `expr` (the integrand / function) and `var` are kept as plain SymPy text under _-keys for the tutor."""
    return {"_final": "" if ans is None else str(ans), "_expr": "" if expr is None else str(expr), "_var": "" if var is None else str(var),
            "ok": True, "kind": kind, "method": method, "problem": problem, "problem_latex": problem_latex,
            "answer_text": answer_text or _plain(ans), "answer_latex": ans_latex, "steps": ctx.steps, "check": check,
            "_values": ctx.values}


def public(res: dict[str, Any]) -> dict[str, Any]:
    """The dict without internal keys (what the UI and the API get)."""
    return {k: v for k, v in (res or {}).items() if not k.startswith("_")}


def _fail(kind: str, why: str, problem: str = "") -> dict[str, Any]:
    return {"ok": False, "kind": kind, "method": "", "problem": problem, "problem_latex": "", "answer_text": "",
            "answer_latex": "", "steps": [], "check": "", "why": why}


def _zero(e: Any) -> bool:
    import sympy as sp

    try:
        if sp.simplify(e) == 0:
            return True
    except Exception:
        pass
    try:
        return bool(M._numeric_zero(e))
    except Exception:
        return False


# ---------------------------------------------------------------------------
# What is being asked
# ---------------------------------------------------------------------------
_LEADS = re.compile(
    r"^\s*(?:(?:hey|ok|okay|so|please|pls|atelier)[\s,]+)*"
    r"(?:(?:can|could|would|will)\s+you\s+)?(?:please\s+)?"
    r"(?:show\s+(?:me\s+)?(?:the\s+|all\s+the\s+)?(?:steps|working|work|method|solution)(?:\s+(?:for|to|of|on))?"
    r"|(?:give\s+me|walk\s+me\s+through|explain)\s+(?:the\s+)?(?:steps|working|solution)?(?:\s+(?:for|to|of|on))?"
    r"|walk\s+me\s+through|explain\s+how\s+to|how\s+(?:do|would|should|can)\s+(?:i|you|we)(?=\s+(?:solve|integrate|differentiate|find|compute|do|evaluate|get|take|row|work))"
    r"|steps\s+(?:for|to|of)|work\s+(?:out|through)|step\s+by\s+step(?:\s*[:,]?\s*)?)?\s*[:,-]?\s*", re.I)
_TAIL = re.compile(r"\s*(?:,?\s*(?:step\s+by\s+step|with\s+(?:the\s+)?steps|showing\s+(?:the\s+)?(?:steps|work(?:ing)?)|show\s+(?:the\s+)?steps|"
                   r"and\s+show\s+(?:me\s+)?(?:the\s+)?(?:steps|work(?:ing)?)))+\s*$", re.I)
_MATRIX = re.compile(r"\[\s*\[.*\]\s*\]", re.S)


def clean_ask(text: str) -> str:
    t = re.sub(r"\s+", " ", (text or "").strip()).rstrip("?.! ")
    for _ in range(2):
        t = _LEADS.sub("", t, count=1).strip()
        t = _TAIL.sub("", t).strip()
    t = re.sub(r"^(?:do|work\s+out|work\s+through)\s+", "", t, flags=re.I)
    return t.strip(" :,")


def detect(t: str) -> str:
    low = t.lower()
    if _MATRIX.search(t):
        if re.search(r"eigen", low):
            return "eigen"
        if re.search(r"determinant|\bdet\b", low):
            return "det"
        if re.search(r"invers|\binvert\b", low):
            return "inverse"
        return "rref"
    if re.search(r"lagrange|subject\s+to|\bconstraint\b|constrained", low):
        return "lagrange"
    if re.search(r"\bgradient\b|\bgrad\b|∇", low):
        return "gradient"
    if re.search(r"\b(?:double|triple|iterated)\s+integral\b|∬|∭|\bd[a-z]\s*d[a-z]\b", low):
        return "multiple"
    if re.search(r"\bpartial\b|∂|\bf_[a-z]{1,3}\b", low):
        return "partial"
    if M._is_ode(t):
        return "ode"
    if re.search(r"integra|antiderivative|∫", low):
        return "integral"
    if re.search(r"derivative|differentiate|d/d[a-z]", low):
        return "derivative"
    if re.match(r"^(?:solve|find\s+the\s+roots\s+of|roots\s+of|find\s+the\s+zeros\s+of|zeros\s+of)\b", low) and re.search(r"[=\d^]", t):
        return "equation"
    return ""


def solve(text: str, *, timeout: float = 15.0) -> dict[str, Any]:
    """Full worked steps for a maths ask. Always returns a dict; ok=False with a plain `why` when it can't."""
    if not available():
        return _fail("", NO_SYMPY)
    t = clean_ask(text)
    kind = detect(t)
    fn = {"integral": _integral, "derivative": _derivative, "ode": _ode, "rref": _rref, "det": _det, "eigen": _eigen,
          "inverse": _inverse, "gradient": _gradient, "partial": _partial, "multiple": _multiple, "lagrange": _lagrange,
          "equation": _equation}.get(kind)
    if fn is None:
        return _fail("", "I can show steps for integrals, derivatives, ODEs, matrices (RREF, determinant, eigen, inverse), "
                         "gradients, partials, double integrals, Lagrange multipliers and equations.", t)
    try:
        return M._timed(lambda: fn(t), timeout)
    except M.MathError as e:
        return _fail(kind, f"SymPy ran out of time on this one ({e}).", t)
    except CantDo as e:
        return _fail(kind, str(e), t)
    except Exception as e:  # noqa: BLE001 - odd input is the common case
        return _fail(kind, f"I couldn't work that one out step by step ({str(e)[:100]}).", t)


# ---------------------------------------------------------------------------
# Integrals (manualintegrate's rule tree, told in plain words)
# ---------------------------------------------------------------------------
_ATOM_WHY = {
    "PowerRule": "Power rule: add one to the exponent and divide by the new exponent.",
    "ReciprocalRule": "The integral of 1/u is ln|u|.",
    "ExpRule": "An exponential integrates to itself (divided by the log of its base when the base isn't e).",
    "SinRule": "The integral of sin is −cos.",
    "CosRule": "The integral of cos is sin.",
    "Sec2Rule": "sec² is the derivative of tan.",
    "Csc2Rule": "csc² is the derivative of −cot.",
    "SecTanRule": "sec·tan is the derivative of sec.",
    "CscCotRule": "csc·cot is the derivative of −csc.",
    "ConstantRule": "A constant integrates to the constant times the variable.",
    "ArctanRule": "1/(1+u²) is the derivative of arctan.",
    "ArcsinRule": "1/√(1−u²) is the derivative of arcsin.",
    "SinhRule": "The integral of sinh is cosh.",
    "CoshRule": "The integral of cosh is sinh.",
}


def _ev(rule: Any) -> Any:
    try:
        return rule.eval()
    except AttributeError:  # older SymPy: rules are tuples evaluated by a module function
        from sympy.integrals.manualintegrate import _manualintegrate

        return _manualintegrate(rule)


def _name(rule: Any) -> str:
    return type(rule).__name__


def _atomic(rule: Any) -> bool:
    try:
        from sympy.integrals.manualintegrate import AtomicRule

        return isinstance(rule, AtomicRule)
    except ImportError:
        return _name(rule) in _ATOM_WHY


def _is_pf(rule: Any) -> bool:
    import sympy as sp

    try:
        f, x = rule.integrand, rule.variable
        return f.is_rational_function(x) and sp.denom(sp.together(f)).has(x) and len(sp.Add.make_args(sp.apart(f, x))) > 1
    except Exception:
        return False


def _pick(rule: Any) -> Any:
    while _name(rule) == "AlternativeRule":
        alts = list(rule.alternatives)
        rule = next((a for a in alts if _name(a) == "RewriteRule" and _is_pf(a)), None) or next(
            (a for a in alts if _name(a) == "URule"), alts[0])
    return rule


_UNAMES = ("u", "w", "v", "s", "z")


def _walk(rule: Any, c: _Ctx, depth: int = 0, method: list[str] | None = None) -> None:
    method = method if method is not None else []
    rule = _pick(rule)
    n = _name(rule)
    if n == "DontKnowRule":
        raise CantDo("SymPy has no step-by-step method for this integral.")
    f, x = rule.integrand, rule.variable
    I = rf"\int {c.L(f)}\,d{c.L(x)}"
    if _atomic(rule):
        r = _ev(rule)
        c.add("Standard integral", f"{I} = {c.L(r)}", _ATOM_WHY.get(n, "This is a standard antiderivative from the table."), r)
        return
    if n == "ConstantTimesRule":
        sub = _pick(rule.substep)
        if _atomic(sub):
            r = _ev(rule)
            c.add("Standard integral", f"{I} = {c.L(rule.constant)}\\int {c.L(rule.other)}\\,d{c.L(x)} = {c.L(r)}",
                  "Pull the constant out front, then use the standard antiderivative.", r)
            return
        if rule.constant not in (1, -1) or depth == 0:
            c.add("Pull out the constant", f"{I} = {c.L(rule.constant)}\\int {c.L(rule.other)}\\,d{c.L(x)}",
                  "A constant factor can move outside the integral.")
        _walk(sub, c, depth + 1, method)
        return
    if n == "AddRule":
        parts = [rf"\int {c.L(s.integrand)}\,d{c.L(x)}" for s in rule.substeps]
        c.add("Split the sum", f"{I} = " + " + ".join(parts), "The integral of a sum is the sum of the integrals, so do each term.")
        simple = []
        for s in rule.substeps:
            s2 = _pick(s)
            if _atomic(s2) or (_name(s2) == "ConstantTimesRule" and _atomic(_pick(s2.substep))):
                simple.append(s2)
            else:
                _walk(s2, c, depth + 1, method)
        if simple:
            c.add("Integrate the simple terms",
                  r" \qquad ".join(rf"\int {c.L(s.integrand)}\,d{c.L(x)} = {c.L(_ev(s))}" for s in simple),
                  "Each of these is a standard antiderivative.")
        return
    if n == "URule":
        import sympy as sp

        g = rule.u_func
        dg = sp.diff(g, x)
        sub = _pick(rule.substep)
        if not dg.has(x) and (_atomic(sub) or (_name(sub) == "ConstantTimesRule" and _atomic(_pick(sub.substep)))):
            r = _ev(rule)  # a linear inside like x + 2: no need for a separate substitution step
            c.add("Standard integral", f"{I} = {c.L(r)}",
                  f"With u = {_plain(g)} (du = {_plain(dg)} dx) this is a standard antiderivative.", r)
            return
        uname = _UNAMES[min(len(c.names), len(_UNAMES) - 1)]

        usym = sp.Symbol(uname)
        c.names[rule.u_var] = usym
        method.append("substitution")
        c.add("Substitute", rf"{uname} = {c.L(g)}, \quad d{uname} = {c.L(dg)}\,d{c.L(x)} \quad\Rightarrow\quad "
                            rf"\int {c.L(rule.substep.integrand)}\,d{uname}",
              f"The inside function {_plain(g)} has its derivative sitting in the integrand, so substituting {uname} makes it simpler.")
        _walk(rule.substep, c, depth + 1, method)
        r = _ev(rule)
        c.add("Substitute back", f"{I} = {c.L(r)}", f"Put {uname} = {_plain(g)} back in.", r)
        return
    if n == "PartsRule":
        import sympy as sp

        u, dv = rule.u, rule.dv
        du = sp.diff(u, x)
        v = _ev(rule.v_step) if rule.v_step is not None else sp.integrate(dv, x)
        method.append("integration by parts")
        sec = rule.second_step
        rest = ""
        if sec is not None:
            si = sec.integrand
            rest = (rf" - \int {c.L(-si)}\,d{c.L(x)}" if si.could_extract_minus_sign() else rf" + \int {c.L(si)}\,d{c.L(x)}")
        c.add("Integration by parts",
              rf"u = {c.L(u)},\ dv = {c.L(dv)}\,d{c.L(x)},\ du = {c.L(du)}\,d{c.L(x)},\ v = {c.L(v)}"
              rf" \quad\Rightarrow\quad {I} = {c.L(u * v)}{rest}",
              f"Use parts again on what's left, with u = {_plain(u)}." if method.count("integration by parts") > 1 else
              f"∫u dv = uv − ∫v du. Pick u = {_plain(u)} because it gets simpler when you differentiate it (LIATE).")
        if sec is not None:
            _walk(sec, c, depth + 1, method)
        r = _ev(rule)
        c.add("Combine", f"{I} = {c.L(r)}", "Put uv and the remaining integral together.", r)
        return
    if n == "CyclicPartsRule":
        r = _ev(rule)
        method.append("integration by parts")
        c.add("Parts twice, then solve", f"{I} = {c.L(r)}",
              "Integrating by parts twice brings the original integral back, so move it to the left side and solve for it.", r)
        return
    if n in ("RewriteRule", "CompleteSquareRule"):
        import sympy as sp

        rw = rule.rewritten
        if n == "CompleteSquareRule":
            title, why = "Complete the square", "Completing the square turns the quadratic into a standard form."
        elif _is_pf(rule):
            title, why = "Partial fractions", "Split the rational function into simple fractions that each integrate to a log or a power."
            method.append("partial fractions")
        elif f.has(sp.sin, sp.cos, sp.tan, sp.sec, sp.csc, sp.cot):
            title, why = "Trig identity", "Rewrite with a trig identity so each piece has a standard antiderivative."
            method.append("trig identity")
        else:
            title, why = "Rewrite", "Rewrite the integrand in a form that is easier to integrate."
        c.add(title, rf"{I} = \int {c.L(rw)}\,d{c.L(x)}", why)
        _walk(rule.substep, c, depth + 1, method)
        return
    if n == "TrigSubstitutionRule":
        import sympy as sp

        th = sp.Symbol("theta")
        c.names[rule.theta] = th
        method.append("trig substitution")
        c.add("Trig substitution", rf"{c.L(x)} = {c.L(rule.func)} \quad\Rightarrow\quad \int {c.L(rule.rewritten)}\,d\theta",
              "A square root of a quadratic suggests a trig substitution that turns it into a single trig function.")
        _walk(rule.substep, c, depth + 1, method)
        r = _ev(rule)
        c.add("Back to the variable", f"{I} = {c.L(r)}", "Use a right triangle to write θ back in terms of the original variable.", r)
        return
    r = _ev(rule)
    c.add("Integrate", f"{I} = {c.L(r)}", "SymPy applies a standard rule here.", r)


def _integral(t: str) -> dict[str, Any]:
    import sympy as sp
    from sympy.integrals.manualintegrate import integral_steps

    body = re.sub(r"^(?:find |what(?:'s| is) |compute |evaluate |take |get |solve )?(?:the )?(?:(?:definite |indefinite )?integral|antiderivative|integrate|∫)\s*(?:of\s+)?",
                  "", t, flags=re.I)
    if body == t and not re.search(r"integra|∫", t, re.I):
        raise CantDo("I couldn't find the integral in that.")
    e, x, _r, lims = M._ans_integral(body)
    c = _Ctx()
    rule = integral_steps(e, x)
    method: list[str] = []
    _walk(rule, c, 0, method)
    F = sp.simplify(_ev(rule)) if not c.values else _ev(rule)
    if isinstance(F, sp.Integral) or F.has(sp.Integral):
        raise CantDo("SymPy can't finish this integral in closed form.")
    ok = _zero(sp.diff(F, x) - e)
    meth = method[0] if method else "standard integrals"
    prob = rf"\int {c.L(e)}\,d{c.L(x)}"
    if lims:
        a, b = lims
        val = sp.simplify(F.subs(x, b) - F.subs(x, a))
        c.add("Evaluate at the limits", rf"\left[{c.L(F)}\right]_{{{c.L(a)}}}^{{{c.L(b)}}} = {c.L(val)}",
              "Fundamental theorem of calculus: antiderivative at the top limit minus at the bottom.", val)
        ref = sp.integrate(e, (x, a, b))
        ok = ok and _zero(val - ref)
        prob = rf"\int_{{{c.L(a)}}}^{{{c.L(b)}}} {c.L(e)}\,d{c.L(x)}"
        return _result("integral", meth, t, prob, val, f"{prob} = {c.L(val)}", c,
                       "verified by differentiating the antiderivative and by SymPy's definite integral" if ok else "",
                       f"∫ from {_plain(a)} to {_plain(b)} of {_plain(e)} d{x} = {_plain(val)}", expr=e, var=x)
    return _result("integral", meth, t, prob, F, f"{prob} = {c.L(F)} + C", c,
                   "verified by differentiating the answer back" if ok else "",
                   f"∫ {_plain(e)} d{x} = {_plain(F)} + C", expr=e, var=x)


# ---------------------------------------------------------------------------
# Derivatives (product / quotient / chain rule named as they are used)
# ---------------------------------------------------------------------------
def _simple(e: Any, x: Any) -> bool:
    import sympy as sp

    if not e.has(x) or e == x:
        return True
    cst, rest = e.as_independent(x, as_Add=False)
    if rest == x:
        return True
    if rest.is_Pow and rest.base == x and not rest.exp.has(x):
        return True
    if isinstance(rest, sp.Function) and len(rest.args) == 1 and rest.args[0] == x:
        return True
    return False


def _d(e: Any, x: Any, c: _Ctx, depth: int = 0, rules: list[str] | None = None) -> None:
    import sympy as sp

    rules = rules if rules is not None else []
    if depth > 5 or len(c.steps) >= MAX_STEPS or not e.has(x):
        return
    dx = rf"\frac{{d}}{{d{c.L(x)}}}"
    D = lambda g: sp.diff(g, x)  # noqa: E731
    if e.is_Add:
        terms = sp.Add.make_args(e)
        c.add("Sum rule", rf"{dx}\left[{c.L(e)}\right] = " + " + ".join(rf"{dx}\left[{c.L(s)}\right]" for s in terms),
              "Differentiate term by term.")
        rules.append("sum")
        for s in terms:
            if not _simple(s, x):
                _d(s, x, c, depth + 1, rules)
        easy = [s for s in terms if _simple(s, x) and s.has(x)]
        if easy:
            c.add("Basic terms", r" \qquad ".join(rf"{dx}\left[{c.L(s)}\right] = {c.L(D(s))}" for s in easy),
                  "Power rule and the basic derivatives (sin → cos, eˣ → eˣ, ln x → 1/x).")
        return
    if _simple(e, x):
        c.add("Basic derivative", rf"{dx}\left[{c.L(e)}\right] = {c.L(D(e))}", "A standard derivative (power rule or a table entry).", D(e))
        return
    if e.is_Mul:
        cst, rest = e.as_independent(x, as_Add=False)
        if cst != 1:
            c.add("Constant multiple", rf"{dx}\left[{c.L(e)}\right] = {c.L(cst)}\,{dx}\left[{c.L(rest)}\right]",
                  "Constants come out of the derivative.")
            _d(rest, x, c, depth + 1, rules)
            return
        num, den = sp.fraction(sp.together(e))
        if den.has(x) and num != 1:
            rules.append("quotient")
            c.add("Quotient rule",
                  rf"{dx}\left[\frac{{{c.L(num)}}}{{{c.L(den)}}}\right] = \frac{{\left({c.L(D(num))}\right)\left({c.L(den)}\right) - "
                  rf"\left({c.L(num)}\right)\left({c.L(D(den))}\right)}}{{\left({c.L(den)}\right)^{{2}}}}",
                  "For f/g: (f′g − fg′) / g², low d-high minus high d-low over low squared.", D(e))
            for g in (num, den):
                if not _simple(g, x) and not g.is_Add:
                    _d(g, x, c, depth + 1, rules)
            return
        fs = [a for a in sp.Mul.make_args(e) if a.has(x)]
        f, g = fs[0], sp.Mul(*fs[1:])
        rules.append("product")
        c.add("Product rule", rf"{dx}\left[{c.L(f)}\cdot {c.L(g)}\right] = \left({c.L(D(f))}\right){c.L(g)} + {c.L(f)}\left({c.L(D(g))}\right)",
              "For f·g: f′g + fg′, differentiate one factor at a time.", D(e))
        for h in (f, g):
            if not _simple(h, x):
                _d(h, x, c, depth + 1, rules)
        return
    if e.is_Pow:
        b, p = e.base, e.exp
        if not p.has(x):
            if b == x:
                return
            rules.append("chain")
            c.add("Power rule + chain rule", rf"{dx}\left[{c.L(e)}\right] = {c.L(p)}\left({c.L(b)}\right)^{{{c.L(p - 1)}}}\cdot {c.L(D(b))}",
                  f"Bring the power down, lower it by one, then multiply by the derivative of the inside ({_plain(b)}).", D(e))
            if not _simple(b, x) and not b.is_Add:
                _d(b, x, c, depth + 1, rules)
            return
        if not b.has(x):
            rules.append("chain")
            c.add("Exponential + chain rule", rf"{dx}\left[{c.L(e)}\right] = {c.L(e)}\ln\left({c.L(b)}\right)\cdot {c.L(D(p))}",
                  "a^g differentiates to a^g · ln a · g′.", D(e))
            return
        c.add("Logarithmic differentiation", rf"{dx}\left[{c.L(e)}\right] = {c.L(e)}\,{dx}\left[{c.L(p)}\ln {c.L(b)}\right] = {c.L(sp.simplify(D(e)))}",
              "With the variable in both base and exponent, take ln of both sides first.", D(e))
        return
    if isinstance(e, sp.Function) and len(e.args) == 1:
        g = e.args[0]
        u = sp.Dummy("u")
        outer = sp.diff(e.func(u), u).subs(u, g)
        rules.append("chain")
        c.add("Chain rule", rf"{dx}\left[{c.L(e)}\right] = {c.L(outer)}\cdot {dx}\left[{c.L(g)}\right] = {c.L(outer)}\cdot\left({c.L(D(g))}\right)",
              f"Outside function first ({e.func.__name__}), evaluated at the inside, times the derivative of the inside ({_plain(g)}).", D(e))
        if not _simple(g, x) and not g.is_Add:
            _d(g, x, c, depth + 1, rules)
        return
    c.add("Differentiate", rf"{dx}\left[{c.L(e)}\right] = {c.L(D(e))}", "SymPy's derivative.", D(e))


def _tidy(e: Any) -> Any:
    """The shortest of a few equivalent forms."""
    import sympy as sp

    cands = [e]
    for fn in (sp.simplify, lambda z: sp.factor(sp.cancel(z)), sp.expand, lambda z: sp.together(sp.expand(z))):
        try:
            cands.append(fn(e))
        except Exception:
            pass
    return min(cands, key=lambda z: (sp.count_ops(z), len(str(z))))


def _fd_check(e: Any, d: Any, x: Any) -> bool:
    """Independent check: the derivative agrees with a central finite difference at a few points."""
    import sympy as sp

    f = sp.lambdify(x, e, "math")
    g = sp.lambdify(x, d, "math")
    good = 0
    for p in (0.37, 1.21, 2.05, -0.83, 0.61):
        try:
            h = 1e-5
            fd = (f(p + h) - f(p - h)) / (2 * h)
            gv = g(p)
            if isinstance(fd, complex) or isinstance(gv, complex):
                continue
            if abs(fd - gv) > 1e-4 * max(1.0, abs(gv)):
                return False
            good += 1
        except Exception:
            continue
    return good >= 3


def _derivative(t: str) -> dict[str, Any]:
    import sympy as sp

    m = re.match(r"^(?:find |what(?:'s| is) |compute |take |get )?(?:the )?(?:(second|third|2nd|3rd) )?(?:derivative|d/d([a-z]))\s*(?:of\s+)?(.+)$", t, re.I) \
        or re.match(r"^differentiate\s+()()(.+)$", t, re.I)
    if not m:
        raise CantDo("I couldn't find the function to differentiate.")
    body = (f"{m.group(1)} " if m.group(1) else "") + m.group(3) + (f" with respect to {m.group(2)}" if m.group(2) else "")
    e, x, d, n = M._ans_deriv(body)
    c = _Ctx()
    rules: list[str] = []
    cur = e
    for k in range(n):
        if n > 1:
            c.add(f"Derivative {k + 1}", rf"\text{{Differentiate }} {c.L(cur)}", "Higher derivatives: differentiate again.")
        _d(cur, x, c, 0, rules)
        cur = sp.diff(cur, x)
    ans = _tidy(d)
    c.add("Simplify", rf"\frac{{d{'^' + str(n) if n > 1 else ''}}}{{d{c.L(x)}{'^' + str(n) if n > 1 else ''}}}\left[{c.L(e)}\right] = {c.L(ans)}",
          "Tidy up the result.", ans)
    ok = n == 1 and _fd_check(e, ans, x)
    names = {"product": "product rule", "quotient": "quotient rule", "chain": "chain rule"}
    used = [names[r] for r in dict.fromkeys(rules) if r in names]
    dd = f"d/d{x}" if n == 1 else f"d^{n}/d{x}^{n}"
    return _result("derivative", ", ".join(used) or "basic rules", t, rf"\frac{{d}}{{d{c.L(x)}}}\left[{c.L(e)}\right]", ans,
                   rf"\frac{{d{'^' + str(n) if n > 1 else ''}}}{{d{c.L(x)}{'^' + str(n) if n > 1 else ''}}}\left[{c.L(e)}\right] = {c.L(ans)}", c,
                   "verified numerically against a finite difference" if ok else "", f"{dd} {_plain(e)} = {_plain(ans)}",
                   expr=e, var=x)


# ---------------------------------------------------------------------------
# ODEs
# ---------------------------------------------------------------------------
def _parse_ode(t: str) -> tuple[Any, Any, Any, dict[Any, Any], list[tuple[str, str, str]]]:
    import sympy as sp

    t = re.sub(r"^(?:solve|find the (?:general |particular )?solution (?:of|to)|(?:general|particular) solution (?:of|to)|the ode|the de)\s*:?\s*",
               "", t, flags=re.I)
    t = re.sub(r"^(?:the (?:ode|equation|de|ivp|initial value problem)\s*)", "", t, flags=re.I)
    var = "t" if re.search(r"/\s*dt\b|\(t\)|\bt\b", t) and not re.search(r"\bx\b", t) else "x"
    t = re.sub(r"d\s*\^?\s*2\s*y\s*/\s*d[xt]\s*\^?\s*2", "y''", t)
    t = re.sub(r"dy\s*/\s*d[xt]", "y'", t)
    t = re.sub(r"\by\s*\(\s*[xt]\s*\)", "y", t)
    conds = re.findall(r"\by\s*(''|')?\s*\(\s*([-\d./]+)\s*\)\s*=\s*([-\w./^ ]+?)(?=,|;|\band\b|$)", t)
    t = re.split(r",|;|\bwith\b|\bwhere\b|\bgiven\b|\bif\b", t)[0]
    f, x = sp.Function("y"), sp.Symbol(var)
    txt = M._ode_text(t, var, "y")
    loc = {"y": f, var: x, "E": sp.E, "e": sp.E}
    if "=" in txt:
        a, b = txt.split("=", 1)
        eq = sp.Eq(sp.sympify(a, locals=loc), sp.sympify(b, locals=loc))
    else:
        eq = sp.Eq(sp.sympify(txt, locals=loc), 0)
    ics = {}
    for dd, at, val in conds:
        pt, vv = sp.sympify(at), M.parse(val.strip())
        key = f(x).diff(x, len(dd)).subs(x, pt) if dd else f(pt)
        ics[key] = vv
    return eq, f, x, ics, conds


def _ode_latex(e: Any, f: Any, x: Any) -> str:
    """y, y', y'' instead of SymPy's y(x) and d/dx forms."""
    import sympy as sp

    for n in range(4, 0, -1):
        e = e.subs(sp.Derivative(f(x), (x, n)), sp.Symbol("y" + "'" * n))
    return L_(e.subs(f(x), sp.Symbol("y")))


def _at(key: Any, f: Any, x: Any, rhs: Any) -> Any:
    """Value of an initial-condition key (y(0), y'(0) as Subs) for the solution y = rhs."""
    import sympy as sp

    return sp.simplify(key.replace(f, sp.Lambda(x, rhs)).doit())


def _char_poly(expr: Any, f: Any, x: Any, r: Any) -> Any:
    import sympy as sp

    return sp.expand(sp.simplify((expr.subs(f(x), sp.exp(r * x))).doit() / sp.exp(r * x)))


def _homog_part(expr: Any, f: Any, x: Any) -> tuple[Any, Any]:
    import sympy as sp

    terms = sp.Add.make_args(sp.expand(expr))
    h = sp.Add(*[s for s in terms if s.has(f(x))])
    return h, sp.expand(-(expr - h))  # lhs(y) = g(x)


def _roots_text(roots: dict[Any, int]) -> tuple[str, str]:
    import sympy as sp

    rs = list(roots)
    if any(not sp.im(r_).is_zero for r_ in rs):
        a = sp.re(rs[0])
        b = abs(sp.im(rs[0]))
        return "complex", f"Complex roots {_plain(a)} ± {_plain(b)}i give e^({_plain(a)}x)(C1 cos({_plain(b)}x) + C2 sin({_plain(b)}x))."
    if any(k > 1 for k in roots.values()):
        return "repeated", "A repeated root r gives e^(rx) and x·e^(rx) as the two solutions."
    return "real", "Distinct real roots r give one e^(rx) solution each; the general solution adds them."


def _ode(t: str) -> dict[str, Any]:
    import sympy as sp

    eq, f, x, ics, conds = _parse_ode(t)
    expr = sp.expand(eq.lhs - eq.rhs)
    hints = sp.classify_ode(eq, f(x))
    low = t.lower()
    order = sp.ode_order(eq, f(x))
    pref = ["nth_linear_constant_coeff_homogeneous", "nth_linear_constant_coeff_undetermined_coefficients"]
    pref += ["1st_exact"] if "exact" in low else []
    pref += ["1st_linear"] if "integrating factor" in low else []
    pref += ["separable", "1st_linear", "1st_exact", "Bernoulli"]
    if order == 1:
        pref = [p for p in pref if not p.startswith("nth_linear")] + pref[:2]
    hint = next((h for h in pref if h in hints), None)
    c = _Ctx()
    L = c.L
    Y = sp.Symbol("y")
    r = sp.Symbol("r")
    try:
        gen = sp.dsolve(eq, f(x), hint=hint) if hint else sp.dsolve(eq, f(x))
    except Exception:
        gen = sp.dsolve(eq, f(x))
    if isinstance(gen, list):
        gen = gen[0]
    method = {"nth_linear_constant_coeff_homogeneous": "characteristic equation",
              "nth_linear_constant_coeff_undetermined_coefficients": "undetermined coefficients",
              "separable": "separation of variables", "1st_linear": "integrating factor", "1st_exact": "exact equation",
              "Bernoulli": "Bernoulli substitution"}.get(hint or "", (hint or "SymPy's method").replace("_", " "))
    if hint in ("nth_linear_constant_coeff_homogeneous", "nth_linear_constant_coeff_undetermined_coefficients"):
        h, g = _homog_part(expr, f, x)
        cp = _char_poly(h, f, x, r)
        roots = sp.roots(sp.Poly(cp, r))
        c.add("Characteristic equation", rf"y = e^{{rx}} \;\Rightarrow\; {L(cp)} = 0",
              "For constant coefficients, try y = e^(rx): each derivative becomes a factor of r.")
        rt = ", ".join(f"r = {L(k)}" + (rf"\ (\times {m})" if m > 1 else "") for k, m in roots.items())
        c.add("Roots", rt, "Solve the characteristic polynomial for r.")
        case, why = _roots_text(roots)
        free = sorted(gen.rhs.free_symbols - {x}, key=str)
        yp = sp.simplify(gen.rhs.subs({s: 0 for s in free})) if g != 0 else sp.Integer(0)
        yh = sp.expand(gen.rhs - yp)
        c.add("Homogeneous solution", rf"y_h = {L(yh)}", why, yh)
        if g != 0:
            c.add("Guess a particular solution", rf"\text{{Right side }} {L(g)} \;\Rightarrow\; y_p \text{{ has the same form}}",
                  "Undetermined coefficients: guess the shape of the forcing term, times x if it overlaps y_h.")
            c.add("Match coefficients", rf"y_p = {L(yp)}", "Plug the guess into the equation and match like terms to find the coefficients.", yp)
            c.add("General solution", rf"y = y_h + y_p = {L(gen.rhs)}", "The general solution is the homogeneous part plus one particular solution.", gen.rhs)
    elif hint == "separable":
        der = sp.solve(eq, f(x).diff(x))
        if not der:
            raise CantDo("I couldn't isolate y′ to separate the variables.")
        rhs = der[0].subs(f(x), Y)
        sep = sp.separatevars(rhs, symbols=[x, Y], dict=True)
        if not sep:
            raise CantDo("SymPy couldn't separate the variables.")
        gx = sep.get(x, 1) * sep.get("coeff", 1)
        hy = sep.get(Y, 1)
        c.add("Separate the variables", rf"\frac{{dy}}{{d{L(x)}}} = {L(rhs)} \;\Rightarrow\; \frac{{dy}}{{{L(hy)}}} = {L(gx)}\,d{L(x)}",
              "Get every y on one side with dy and every x on the other with dx.")
        Hy = sp.integrate(1 / hy, Y)
        Gx = sp.integrate(gx, x)
        c.add("Integrate both sides", rf"\int \frac{{dy}}{{{L(hy)}}} = \int {L(gx)}\,d{L(x)} \;\Rightarrow\; {L(Hy)} = {L(Gx)} + C",
              "One constant of integration on the right covers both sides.")
        c.add("Solve for y", rf"y = {L(gen.rhs)}", "Isolate y; constants like e^C are renamed C₁.", gen.rhs)
    elif hint == "1st_linear":
        der = sp.solve(eq, f(x).diff(x))
        rhs = sp.expand(der[0].subs(f(x), Y))
        A = rhs.coeff(Y)
        Q = sp.simplify(rhs - A * Y)
        P = sp.simplify(-A)
        mu = sp.simplify(sp.exp(sp.integrate(P, x)))
        c.add("Standard form", rf"y' + {L(P)}\,y = {L(Q)}", "Write it as y′ + P(x)y = Q(x).")
        c.add("Integrating factor", rf"\mu = e^{{\int {L(P)}\,d{L(x)}}} = {L(mu)}", "μ = e^(∫P dx) makes the left side one derivative.")
        c.add("Multiply through", rf"\left({L(mu)}\,y\right)' = {L(sp.simplify(mu * Q))}", "After multiplying by μ, the left side is the product rule for (μy)′.")
        inte = sp.integrate(sp.simplify(mu * Q), x)
        c.add("Integrate", rf"{L(mu)}\,y = {L(inte)} + C", "Integrate both sides.")
        c.add("Solve for y", rf"y = {L(gen.rhs)}", "Divide by μ.", gen.rhs)
    elif hint == "1st_exact":
        Nn = expr.coeff(f(x).diff(x))
        Mm = sp.expand(expr - Nn * f(x).diff(x))
        Mx, Ny = Mm.subs(f(x), Y), Nn.subs(f(x), Y)
        c.add("Exactness test", rf"M = {L(Mx)},\ N = {L(Ny)},\quad \frac{{\partial M}}{{\partial y}} = {L(sp.diff(Mx, Y))} = \frac{{\partial N}}{{\partial x}} = {L(sp.diff(Ny, x))}",
              "M dx + N dy = 0 is exact when ∂M/∂y = ∂N/∂x.")
        F = sp.integrate(Mx, x)
        F = F + sp.integrate(sp.simplify(Ny - sp.diff(F, Y)), Y)
        c.add("Find the potential", rf"F(x, y) = {L(F)} = C", "Integrate M in x, then fix the leftover function of y from N.")
        c.add("Solve for y", rf"y = {L(gen.rhs)}", "Solve F = C for y.", gen.rhs)
    else:
        c.add("Method", rf"\text{{{method}}}", f"SymPy classifies this as: {method}.")
        c.add("General solution", rf"y = {L(gen.rhs)}", "SymPy's general solution.", gen.rhs)
    final = gen
    if ics:
        free = sorted(gen.rhs.free_symbols - {x}, key=str)
        eqs = []
        for key, val in ics.items():
            lhs = _at(key, f, x, gen.rhs)
            eqs.append(sp.Eq(sp.simplify(lhs), val))
        sol = sp.solve(eqs, free, dict=True)
        if not sol:
            raise CantDo("The initial conditions don't fit this general solution.")
        c.add("Use the initial conditions", r",\quad ".join(L(q) for q in eqs) + r" \;\Rightarrow\; " + r",\ ".join(f"{L(k)} = {L(v)}" for k, v in sol[0].items()),
              "Plug the initial values into the general solution (and its derivative) and solve for the constants.")
        final = sp.Eq(f(x), sp.simplify(gen.rhs.subs(sol[0])))
        c.add("Particular solution", rf"y = {L(final.rhs)}", "Put the constants back in.", final.rhs)
    tid = sp.expand(final.rhs)
    if sp.count_ops(tid) <= sp.count_ops(final.rhs) + (2 if ics else 1):
        final = sp.Eq(f(x), tid)
    ok = False
    try:
        ok = bool(sp.checkodesol(eq, final)[0])
        if ok and ics:
            ok = all(_zero(_at(key, f, x, final.rhs) - val) for key, val in ics.items())
    except Exception:
        ok = False
    prob = rf"{_ode_latex(eq.lhs, f, x)} = {_ode_latex(eq.rhs, f, x)}"
    if conds:
        prob += r",\ " + r",\ ".join(rf"y{d}({a}) = {L(M.parse(v.strip()))}" for d, a, v in conds)
    return _result("ode", method, t, prob, final.rhs, rf"y = {L(final.rhs)}", c, "verified by substituting back" if ok else "",
                   f"y = {_plain(final.rhs)}", expr=t, var=x)


# ---------------------------------------------------------------------------
# Linear algebra
# ---------------------------------------------------------------------------
def _mat(t: str) -> Any:
    return M._matrix(_MATRIX.search(t).group(0))


def _rowops(A: Any, c: _Ctx, label: str = "") -> Any:
    """Gauss-Jordan to RREF, one step per row operation, with the matrix after it."""
    import sympy as sp

    A = A.copy()
    rows, cols = A.shape
    r = 0
    L = c.L
    for col in range(cols if not label else cols // 2):
        if r >= rows:
            break
        piv = next((i for i in range(r, rows) if A[i, col] != 0), None)
        if piv is None:
            continue
        if piv != r:
            A.row_swap(piv, r)
            c.add("Swap rows", rf"R_{{{r + 1}}} \leftrightarrow R_{{{piv + 1}}} \quad {L(A)}",
                  f"Bring a nonzero entry into the pivot spot of column {col + 1}.")
        k = A[r, col]
        if k != 1:
            A[r, :] = A[r, :] / k
            c.add("Scale a row", rf"R_{{{r + 1}}} \to {L(sp.Integer(1) / k)}\,R_{{{r + 1}}} \quad {L(A)}", "Make the pivot a 1.")
        for i in range(rows):
            if i != r and A[i, col] != 0:
                k = A[i, col]
                A[i, :] = A[i, :] - k * A[r, :]
                sign = "-" if k > 0 else "+" if k.is_real else "-"
                kk = abs(k) if k.is_real else k
                coef = "" if kk == 1 else L(kk)
                c.add("Eliminate", rf"R_{{{i + 1}}} \to R_{{{i + 1}}} {sign} {coef}R_{{{r + 1}}} \quad {L(A)}",
                      f"Clear the entry {'below' if i > r else 'above'} the pivot in column {col + 1}.")
        r += 1
    return A


def _rref(t: str) -> dict[str, Any]:
    A = _mat(t)
    c = _Ctx()
    c.add("Start", c.L(A), "Row reduce to reduced row echelon form: pivots of 1, zeros above and below each pivot.")
    R = _rowops(A, c)
    ref, piv = A.rref()
    ok = R == ref
    return _result("rref", "row reduction", t, c.L(A), R, rf"\operatorname{{rref}} = {c.L(R)}", c,
                   "matches SymPy's rref" if ok else "",
                   f"RREF: {[[_plain(x) for x in row] for row in R.tolist()]}".replace("'", "") + f", pivot columns {', '.join(str(p + 1) for p in piv)}")


def _det(t: str) -> dict[str, Any]:
    import sympy as sp

    A = _mat(t)
    if A.shape[0] != A.shape[1]:
        raise CantDo("A determinant needs a square matrix.")
    c = _Ctx()
    L = c.L
    n = A.shape[0]
    d = A.det()
    if n == 2:
        a, b, cc, dd = A[0, 0], A[0, 1], A[1, 0], A[1, 1]
        mine = a * dd - b * cc
        c.add("2×2 formula", rf"\det = ad - bc = ({L(a)})({L(dd)}) - ({L(b)})({L(cc)}) = {L(mine)}", "For a 2×2 matrix, multiply the diagonals and subtract.", mine)
    elif n == 3:
        terms, vals = [], []
        for j in range(3):
            minor = A.minor_submatrix(0, j)
            s = "+" if j % 2 == 0 else "-"
            terms.append(rf"{s} ({L(A[0, j])})\det{L(minor)}")
            vals.append(rf"{s} ({L(A[0, j])})({L(minor.det())})")
        mine = sum((-1) ** j * A[0, j] * A.minor_submatrix(0, j).det() for j in range(3))
        c.add("Cofactor expansion", r"\det = " + " ".join(terms).lstrip("+ "), "Expand along the first row with alternating signs + − +.")
        c.add("2×2 minors", r"\det = " + " ".join(vals).lstrip("+ ") + f" = {L(mine)}", "Each minor is a 2×2 determinant.", mine)
    else:
        U = A.copy()
        sign, prod = 1, sp.Integer(1)
        for col in range(n):
            piv = next((i for i in range(col, n) if U[i, col] != 0), None)
            if piv is None:
                prod = sp.Integer(0)
                break
            if piv != col:
                U.row_swap(piv, col)
                sign = -sign
            for i in range(col + 1, n):
                U[i, :] = U[i, :] - U[i, col] / U[col, col] * U[col, :]
            prod *= U[col, col]
        c.add("Row reduce to triangular", L(U), "Row swaps flip the sign; adding multiples of rows leaves the determinant alone.")
        mine = sign * prod
        c.add("Multiply the diagonal", rf"\det = {'-' if sign < 0 else ''}{L(prod)}", "A triangular matrix's determinant is the product of its diagonal.", mine)
    ok = _zero(mine - d)
    return _result("det", "cofactor expansion" if n <= 3 else "row reduction", t, rf"\det{L(A)}", d, rf"\det A = {L(d)}", c,
                   "matches SymPy's determinant" if ok else "", f"Determinant: {_plain(d)}")


def _eigen(t: str) -> dict[str, Any]:
    import sympy as sp

    A = _mat(t)
    if A.shape[0] != A.shape[1]:
        raise CantDo("Eigenvalues need a square matrix.")
    c = _Ctx()
    L = c.L
    lam = sp.Symbol("lambda")
    n = A.shape[0]
    B = A - lam * sp.eye(n)
    p = sp.expand(B.det())
    c.add("Characteristic polynomial", rf"\det(A - \lambda I) = \det{L(B)} = {L(p)}",
          "Eigenvalues are the λ that make A − λI singular, so its determinant must be zero.")
    fp = sp.factor(p)
    roots = sp.roots(sp.Poly(p, lam))
    if sum(roots.values()) != n:
        raise CantDo("SymPy couldn't find all the eigenvalues exactly.")
    c.add("Solve for λ", rf"{L(fp)} = 0 \;\Rightarrow\; " + r",\ ".join(rf"\lambda = {L(k)}" + (rf"\ (\times {m})" if m > 1 else "") for k, m in roots.items()),
          "Set the characteristic polynomial to zero and factor.")
    ok = True
    parts = []
    for val in roots:
        Nm = (A - val * sp.eye(n))
        vecs = Nm.nullspace()
        vecs = [sp.simplify(v * sp.lcm([sp.fraction(sp.nsimplify(x))[1] for x in v])) for v in vecs]
        for v in vecs:
            ok = ok and (A * v - val * v).is_zero_matrix
        c.add(f"Eigenvector for λ = {_plain(val)}", rf"(A - ({L(val)})I)\,\mathbf{{v}} = 0:\ {L(Nm)} \;\Rightarrow\; " + r",\ ".join(rf"\mathbf{{v}} = {L(v)}" for v in vecs),
              "Solve the homogeneous system; any nonzero multiple of v also works.")
        parts.append((val, roots[val], vecs))
    txt = "; ".join(f"λ = {_plain(v)}" + (f" (×{m})" if m > 1 else "") + (", vector " + ", ".join("[" + ", ".join(_plain(x) for x in vec) + "]" for vec in vecs) if vecs else "")
                    for v, m, vecs in parts)
    ans_l = r",\quad ".join(rf"\lambda = {L(v)}:\ " + r",\ ".join(L(vec) for vec in vecs) for v, _m, vecs in parts)
    return _result("eigen", "characteristic polynomial", t, L(A), [v for v, _m, _vs in parts], ans_l, c, "verified by checking A v = λ v" if ok else "",
                   "Eigenvalues: " + txt)


def _inverse(t: str) -> dict[str, Any]:
    import sympy as sp

    A = _mat(t)
    n = A.shape[0]
    if A.shape[0] != A.shape[1]:
        raise CantDo("Only square matrices have inverses.")
    if A.det() == 0:
        raise CantDo("That matrix is singular (determinant 0), so it has no inverse.")
    c = _Ctx()
    aug = A.row_join(sp.eye(n))
    c.add("Augment with I", c.L(aug), "Row reduce [A | I]; when the left side becomes I, the right side is A⁻¹.")
    R = _rowops(aug, c, label="aug")
    inv = R[:, n:]
    ok = (A * inv - sp.eye(n)).is_zero_matrix
    return _result("inverse", "row reduction of [A | I]", t, c.L(A), inv, rf"A^{{-1}} = {c.L(inv)}", c, "verified by checking A·A⁻¹ = I" if ok else "",
                   f"Inverse: {[[_plain(x) for x in row] for row in inv.tolist()]}".replace("'", ""))


# ---------------------------------------------------------------------------
# Calc III
# ---------------------------------------------------------------------------
def _fexpr(t: str) -> str:
    t = re.sub(r"^(?:find |what(?:'s| is) |compute |take |get )?(?:the )?", "", t, flags=re.I)
    t = re.sub(r"^.*?\b(?:of|for)\s+", "", t, count=1, flags=re.I) if re.search(r"\b(?:of|for)\s", t) else t
    t = re.sub(r"^[a-zA-Z]\s*\([a-z,\s]+\)\s*=\s*", "", t)
    t = re.sub(r"^[fgh]\s*=\s*", "", t)
    return t.strip()


def _vars(e: Any) -> list[Any]:
    order = {"x": 0, "y": 1, "z": 2, "t": 3}
    return sorted(e.free_symbols, key=lambda s: (order.get(str(s), 9), str(s)))


def _point(t: str) -> tuple[str, list[str] | None]:
    m = re.search(r"\s+at\s*(?:the\s+point\s*)?\(([^()]+)\)\s*$", t, re.I)
    if not m:
        return t, None
    return t[: m.start()], [p.strip() for p in m.group(1).split(",")]


def _gradient(t: str) -> dict[str, Any]:
    import sympy as sp

    body, pt = _point(t)
    e = M.parse(M._expr_part(_fexpr(re.sub(r"\bgrad(?:ient)?\b|∇", "gradient", body, flags=re.I))))
    vs = _vars(e)
    if not vs:
        raise CantDo("I couldn't find any variables in that function.")
    c = _Ctx()
    L = c.L
    parts = []
    for v in vs:
        dv = sp.diff(e, v)
        others = ", ".join(str(o) for o in vs if o != v)
        c.add(f"∂f/∂{v}", rf"\frac{{\partial f}}{{\partial {L(v)}}} = {L(dv)}",
              f"Differentiate with respect to {v}, holding {others or 'nothing else'} constant.", dv)
        parts.append(dv)
    g = sp.Matrix(parts).T
    vec = r"\left\langle " + ", ".join(L(p) for p in parts) + r" \right\rangle"
    c.add("Gradient", rf"\nabla f = {vec}", "The gradient collects the partial derivatives into a vector.")
    ans_l, txt, ans = rf"\nabla f = {vec}", "∇f = ⟨" + ", ".join(_plain(p) for p in parts) + "⟩", g
    if pt and len(pt) == len(vs):
        sub = {v: M.parse(p) for v, p in zip(vs, pt)}
        vals = [sp.simplify(p.subs(sub)) for p in parts]
        vv = r"\left\langle " + ", ".join(L(p) for p in vals) + r" \right\rangle"
        c.add("Evaluate at the point", rf"\nabla f({', '.join(pt)}) = {vv}", "Plug the point into each component.")
        ans_l = rf"\nabla f({', '.join(pt)}) = {vv}"
        txt = f"∇f({', '.join(pt)}) = ⟨" + ", ".join(_plain(p) for p in vals) + "⟩"
    return _result("gradient", "partial derivatives", t, rf"\nabla\left({L(e)}\right)", ans, ans_l, c, "", txt, expr=e)


def _partial(t: str) -> dict[str, Any]:
    import sympy as sp

    body, pt = _point(t)
    seq: list[str] = []
    m = re.search(r"\bf_([a-z]{1,3})\b", body)
    if m:
        seq = list(m.group(1))
        body = body[: m.start()] + body[m.end():]
    m = re.search(r"(?:with\s+respect\s+to|wrt|∂/∂)\s*([a-z])(?:\s*(?:then|and)\s*([a-z]))?", body, re.I)
    if m and not seq:
        seq = [m.group(1)] + ([m.group(2)] if m.group(2) else [])
    body = re.sub(r"\s*(?:with\s+respect\s+to|wrt)\s*[a-z](?:\s*(?:then|and)\s*[a-z])?\s*$", "", body, flags=re.I)
    body = re.sub(r"∂/∂[a-z]\s*", "", body)
    body = re.sub(r"\b(?:second\s+|mixed\s+)?partial(?:\s+derivatives?)?\b", "", body, flags=re.I).strip()
    body = re.sub(r"^(?:of|for)\s+", "", body.strip(), flags=re.I)
    e = M.parse(M._expr_part(_fexpr(body) if re.search(r"\b(?:of|for)\s", body) else re.sub(r"^[a-zA-Z]\s*\([a-z,\s]+\)\s*=\s*", "", body)))
    if not seq:
        return _gradient("gradient of " + body + (f" at ({', '.join(pt)})" if pt else ""))
    c = _Ctx()
    L = c.L
    cur = e
    vs = _vars(e)
    for v in seq:
        s = sp.Symbol(v)
        nxt = sp.diff(cur, s)
        others = ", ".join(str(o) for o in vs if str(o) != v)
        c.add(f"Differentiate in {v}", rf"\frac{{\partial}}{{\partial {v}}}\left[{L(cur)}\right] = {L(nxt)}",
              f"Treat {others or 'the other variables'} as constants.", nxt)
        cur = nxt
    ans = sp.simplify(cur)
    label = "f_{" + "".join(seq) + "}"
    if pt and len(pt) == len(vs):
        val = sp.simplify(ans.subs({v: M.parse(p) for v, p in zip(vs, pt)}))
        c.add("Evaluate at the point", rf"{label}({', '.join(pt)}) = {L(val)}", "Plug in the point.", val)
        return _result("partial", "partial derivatives", t, L(e), val, rf"{label}({', '.join(pt)}) = {L(val)}", c, "",
                       f"f_{''.join(seq)}({', '.join(pt)}) = {_plain(val)}")
    return _result("partial", "partial derivatives", t, L(e), ans, rf"{label} = {L(ans)}", c, "", f"f_{''.join(seq)} = {_plain(ans)}")


_RANGE = [re.compile(r"\b([a-z])\s*(?:=|from)\s*([^,;]+?)\s*(?:to|\.\.)\s*([^,;]+?)(?=\s*(?:,|;|\band\b|\b[a-z]\s*(?:=|from)\s|$))", re.I),
          re.compile(r"([-\w./^()]+)\s*<=?\s*([a-z])\s*<=?\s*([-\w./^()]+)")]


def _multiple(t: str) -> dict[str, Any]:
    import sympy as sp

    body = re.sub(r"^(?:find |what(?:'s| is) |compute |evaluate )?(?:the )?(?:(?:double|triple|iterated)\s+integral|integrate|∬|∭)\s*(?:of\s+)?",
                  "", t, flags=re.I)
    ranges: list[tuple[str, str, str]] = []
    for m in _RANGE[1].finditer(body):
        ranges.append((m.group(2), m.group(1), m.group(3)))
    if not ranges:
        for m in _RANGE[0].finditer(body):
            ranges.append((m.group(1), m.group(2).strip(), m.group(3).strip()))
    cut = len(body)
    for pat in (r"\s+d[a-z]\s*d[a-z](?:\s*d[a-z])?\b", r"\s+(?:over|where|for|with)\s", r",", r"\s+[a-z]\s*(?:=|from)\s", r"\s+[-\w./^()]+\s*<=?\s*[a-z]\s*<"):
        mm = re.search(pat, body)
        if mm:
            cut = min(cut, mm.start())
    integrand = body[:cut].strip()
    diffs = re.findall(r"\bd([a-z])\b", body[cut:cut + 12]) if re.match(r"\s+d[a-z]", body[cut:]) else []
    if not ranges:
        raise CantDo("Give the limits, like “double integral of x*y, x from 0 to 1, y from 0 to 2”.")
    lim = {v: (M.parse(a), M.parse(b)) for v, a, b in ranges}
    order = [v for v in diffs if v in lim] or []
    if len(order) != len(lim):
        names = list(lim)
        dep = lambda v: any(lim[v][0].has(sp.Symbol(w)) or lim[v][1].has(sp.Symbol(w)) for w in names if w != v)  # noqa: E731
        order = sorted(names, key=lambda v: (0 if dep(v) else 1, names.index(v)))
    e = M.parse(M._expr_part(integrand))
    c = _Ctx()
    L = c.L
    cur = e
    prob = e
    for v in order:
        s = sp.Symbol(v)
        a, b = lim[v]
        F = sp.integrate(cur, s)
        nxt = sp.simplify(F.subs(s, b) - F.subs(s, a))
        others = ", ".join(w for w in order if w != v)
        c.add(f"Integrate in {v}", rf"\int_{{{L(a)}}}^{{{L(b)}}} {L(cur)}\,d{v} = \left[{L(F)}\right]_{{{v}={L(a)}}}^{{{L(b)}}} = {L(nxt)}",
              f"Inner integral first: treat {others or 'the rest'} as constants and evaluate at the limits." if v == order[0] else
              "Now integrate the result over the next variable.", nxt)
        cur = nxt
        prob = sp.Integral(prob, (s, a, b))
    val = sp.simplify(cur)
    check = ""
    const = all(not (a.free_symbols | b.free_symbols) for a, b in lim.values())
    if const and len(order) > 1:
        other = e
        for v in reversed(order):
            a, b = lim[v]
            other = sp.integrate(other, (sp.Symbol(v), a, b))
        if _zero(other - val):
            check = "verified by integrating in the other order"
    else:
        ref = e
        for v in order:
            a, b = lim[v]
            ref = sp.integrate(ref, (sp.Symbol(v), a, b))
        if _zero(ref - val):
            check = "verified with SymPy's iterated integral"
    name = {2: "double", 3: "triple"}.get(len(order), "iterated")
    return _result("multiple", f"iterated {name} integral", t, L(prob), val, f"{L(prob)} = {L(val)}", c, check,
                   f"The {name} integral is {_plain(val)}")


def _lagrange(t: str) -> dict[str, Any]:
    import sympy as sp

    low = t.lower()
    goal = "max" if re.search(r"\bmax", low) and not re.search(r"\bmin", low) else "min" if re.search(r"\bmin", low) and not re.search(r"\bmax", low) else "both"
    s = re.sub(r"^(?:use\s+)?(?:the\s+)?(?:method\s+of\s+)?lagrange\s+multipliers?\s*(?:to\s+|for\s+|on\s+)?[:,]?\s*", "", t, flags=re.I)
    s = re.sub(r"^(?:find\s+(?:the\s+)?)?(?:(?:maximum|minimum|max|min|extreme\s+values?|extrema)(?:\s+(?:and|or)\s+(?:maximum|minimum|max|min))?\s+(?:value\s+)?(?:of\s+)?"
               r"|(?:maximize|minimize|optimi[sz]e|extremize)\s+)", "", s, flags=re.I)
    m = re.match(r"^(.+?)\s*(?:,\s*)?(?:subject\s+to|given(?:\s+that)?|with\s+(?:the\s+)?constraint|constraint\s*:?|such\s+that|on\s+the\s+(?:curve|circle|surface|ellipse|line|plane))\s*:?\s*(.+)$", s, re.I)
    if not m:
        raise CantDo("Say it like “maximize x*y subject to x + y = 10”.")
    fs, gs = m.group(1).strip(" ,"), m.group(2).strip(" .")
    fs = re.sub(r"^[fgh]\s*(?:\([a-z,\s]+\))?\s*=\s*", "", fs)
    gs = re.sub(r"^[gh]\s*(?:\([a-z,\s]+\))?\s*=\s*", "", gs) if gs.count("=") > 1 else gs
    f = M.parse(fs)
    g = M.parse(gs)
    if isinstance(g, sp.Eq):
        G = sp.expand(g.lhs - g.rhs)
        glabel = rf"{L_(g.lhs)} = {L_(g.rhs)}"
    else:
        G = g
        glabel = rf"{L_(g)} = 0"
    vs = _vars(f + G)
    lam = sp.Symbol("lambda")
    c = _Ctx()
    L = c.L
    eqs = [sp.Eq(sp.diff(f, v), lam * sp.diff(G, v)) for v in vs] + [sp.Eq(G, 0)]
    c.add("Set up", r"\nabla f = \lambda \nabla g:\quad " + r",\ ".join(rf"{L(q.lhs)} = {L(q.rhs)}" for q in eqs[:-1]) + rf",\quad {glabel}",
          "At a constrained max or min, the gradient of f is parallel to the gradient of the constraint.")
    sols = sp.solve(eqs, vs + [lam], dict=True)
    sols = [s_ for s_ in sols if all(sp.im(s_.get(v, 0)) == 0 for v in vs)]
    if not sols:
        raise CantDo("SymPy found no real critical points for this system.")
    pts = []
    for s_ in sols:
        p = tuple(sp.simplify(s_[v]) for v in vs)
        if p not in [q[0] for q in pts]:
            pts.append((p, sp.simplify(f.subs({v: s_[v] for v in vs})), s_.get(lam)))
    c.add("Solve the system", r",\quad ".join(rf"({', '.join(L(x) for x in p)}),\ \lambda = {L(lv)}" for p, _fv, lv in pts),
          "Solve the gradient equations together with the constraint.")
    c.add("Evaluate f", r",\quad ".join(rf"f({', '.join(L(x) for x in p)}) = {L(fv)}" for p, fv, _ in pts), "Plug each candidate into f.")
    real = [(p, fv) for p, fv, _ in pts if fv.is_real]
    ok = all(_zero(G.subs(dict(zip(vs, p)))) for p, _ in real) and bool(real)
    if not real:
        raise CantDo("The candidates aren't real numbers, so there's no max or min to compare.")
    hi = max(real, key=lambda q: float(q[1]))
    lo = min(real, key=lambda q: float(q[1]))
    pt = lambda p: "(" + ", ".join(_plain(x) for x in p) + ")"  # noqa: E731
    lines = []
    if goal in ("max", "both"):
        lines.append(f"max {_plain(hi[1])} at {pt(hi[0])}")
    if goal in ("min", "both") and (goal == "min" or lo[1] != hi[1]):
        lines.append(f"min {_plain(lo[1])} at {pt(lo[0])}")
    if goal == "both" and len(real) == 1:
        lines = [f"critical value {_plain(hi[1])} at {pt(hi[0])}"]
    c.add("Compare", r",\quad ".join(lines).replace("critical value", r"\text{critical value}").replace("max", r"\text{max}").replace("min", r"\text{min}"),
          "Only one candidate: check whether it's a max or a min by testing another point on the constraint." if goal == "both" and len(real) == 1 else
          "The largest value is the constrained max and the smallest the min (for a closed, bounded constraint)." if goal == "both" else
          "Pick the candidate with the " + ("largest" if goal == "max" else "smallest") + " value.")
    ans_l = r",\quad ".join(lines).replace("critical value", r"\text{critical value}").replace("max", r"\text{max}").replace("min", r"\text{min}").replace(" at ", r"\text{ at }")
    return _result("lagrange", "Lagrange multipliers", t, rf"f = {L(f)},\ {glabel}", [fv for _p, fv in real], ans_l, c,
                   "verified by substituting back into the constraint" if ok else "", "; ".join(lines))


def L_(e: Any) -> str:
    import sympy as sp

    return sp.latex(e, ln_notation=True, fold_func_brackets=True)


def _equation(t: str) -> dict[str, Any]:
    import sympy as sp

    m = re.match(r"^(?:solve|find\s+the\s+roots\s+of|roots\s+of|find\s+the\s+zeros\s+of|zeros\s+of)\s*:?\s*(.+?)(?:\s+for\s+([a-z]))?$", t, re.I)
    if not m:
        raise CantDo("I couldn't find the equation.")
    e = M.parse(M._expr_part(m.group(1)))
    x = M._var(e, m.group(2) or "")
    c = _Ctx()
    L = c.L
    if isinstance(e, sp.Eq):
        ex = sp.expand(e.lhs - e.rhs)
        if e.rhs != 0:
            c.add("Move everything to one side", rf"{L(e.lhs)} = {L(e.rhs)} \;\Rightarrow\; {L(ex)} = 0", "Subtract the right side so the equation reads … = 0.")
    else:
        ex = sp.expand(e)
    fx = sp.factor(ex)
    sols = sp.solve(ex, x)
    if fx != ex and fx.is_Mul:
        c.add("Factor", rf"{L(fx)} = 0", "Factor the polynomial.")
        c.add("Zero product rule", r",\quad ".join(rf"{L(fa)} = 0" for fa in sp.Mul.make_args(fx) if fa.has(x)),
              "A product is zero only when one of its factors is zero.")
    elif sp.Poly(ex, x).degree() == 2 if ex.is_polynomial(x) else False:
        a, b, cc = sp.Poly(ex, x).all_coeffs()
        c.add("Quadratic formula", rf"x = \frac{{-b \pm \sqrt{{b^2 - 4ac}}}}{{2a}},\ a = {L(a)},\ b = {L(b)},\ c = {L(cc)}",
              "It doesn't factor nicely, so use the quadratic formula.")
    if not sols:
        raise CantDo(f"No solutions for {x}.")
    c.add("Solutions", r",\quad ".join(rf"{L(x)} = {L(s_)}" for s_ in sols), "Solve each piece for the variable.")
    ok = all(_zero(ex.subs(x, s_)) for s_ in sols)
    return _result("equation", "factoring" if fx != ex else "solving", t, rf"{L(e.lhs)} = {L(e.rhs)}" if isinstance(e, sp.Eq) else rf"{L(e)} = 0",
                   sols, r",\quad ".join(rf"{L(x)} = {L(s_)}" for s_ in sols), c, "verified by substituting back" if ok else "",
                   " or ".join(f"{x} = {_plain(s_)}" for s_ in sols))


# ---------------------------------------------------------------------------
# Reply text: plain words with $...$ inline and $$...$$ display math (the UI renders it)
# ---------------------------------------------------------------------------
def to_text(res: dict[str, Any], *, header: bool = True) -> str:
    if not res.get("ok"):
        return res.get("why") or "I couldn't work that one out."
    lines = []
    if header:
        lines.append(f"{res['answer_text']}.")
        lines.append("")
        lines.append("---")
        lines.append("")
    meth = res.get("method") or ""
    if meth:
        lines.append(f"**Method:** {meth}")
        lines.append("")
    for i, s in enumerate(res.get("steps") or [], 1):
        lines.append(f"**{i}. {s['title']}** — {s['why']}")
        lines.append("")
        lines.append(f"$${s['latex']}$$")
        lines.append("")
    lines.append(f"**Answer:** $${res['answer_latex']}$$")
    if res.get("check"):
        lines.append("")
        lines.append(f"Checked: {res['check']}.")
    return "\n".join(lines).strip()
