"""Math step checker with SymPy (optional): is step B equivalent to step A, plus integrate / differentiate / dsolve /
eigenvalues / rref / limit / series / solve. SymPy is exact; the language model only narrates the result.

Accepts plain math ("x^2 + 2x + 1", "sin(x)^2") or simple LaTeX ("\\frac{x}{2}", "\\sqrt{x}", "e^{2x}").
Every call runs with a time limit, because simplify can take forever on hard inputs.
"""

from __future__ import annotations

import random
import re
import threading
from typing import Any, Callable

TIMEOUT = 8.0


def available() -> bool:
    try:
        import sympy  # noqa: F401

        return True
    except Exception:
        return False


class MathError(Exception):
    pass


def _timed(fn: Callable[[], Any], timeout: float = TIMEOUT) -> Any:
    box: dict[str, Any] = {}

    def run() -> None:
        try:
            box["v"] = fn()
        except Exception as e:  # noqa: BLE001
            box["e"] = e

    th = threading.Thread(target=run, daemon=True, name="atelier-sympy")
    th.start()
    th.join(timeout)
    if th.is_alive():
        raise MathError(f"SymPy took longer than {timeout:.0f}s on this one")
    if "e" in box:
        raise box["e"]
    return box.get("v")


# ---------------------------------------------------------------------------
# Parsing: LaTeX or plain math -> an explicit SymPy string (every product has a *, every function its parentheses)
# ---------------------------------------------------------------------------
_FUNCS = {"sin": "sin", "cos": "cos", "tan": "tan", "sec": "sec", "csc": "csc", "cot": "cot", "sinh": "sinh", "cosh": "cosh",
          "tanh": "tanh", "asin": "asin", "acos": "acos", "atan": "atan", "arcsin": "asin", "arccos": "acos", "arctan": "atan",
          "asinh": "asinh", "acosh": "acosh", "atanh": "atanh", "arsinh": "asinh", "ln": "log", "log": "log", "exp": "exp",
          "sqrt": "sqrt", "abs": "Abs", "Abs": "Abs", "sign": "sign", "floor": "floor", "ceil": "ceiling", "erf": "erf",
          "gamma": "gamma", "Derivative": "Derivative", "Integral": "Integral"}
_INV = {"sin": "asin", "cos": "acos", "tan": "atan", "sinh": "asinh", "cosh": "acosh", "tanh": "atanh"}
_GREEK = ("alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu nu xi omicron rho sigma tau "
          "upsilon phi varphi chi psi omega Gamma Delta Theta Lambda Xi Sigma Phi Psi Omega").split()
_CONST = {"pi": "pi", "oo": "oo", "infty": "oo", "inf": "oo", "e": "E", "E": "E", "I": "I"}
_NAMES = sorted(set(_FUNCS) | set(_GREEK) | set(_CONST) - {"e", "E", "I"}, key=len, reverse=True)
_TOKEN = re.compile(r"\s*(?:(\d+\.\d*|\.\d+|\d+)|([A-Za-z_][A-Za-z_]*\d*)|(\*\*|[-+*/^(),=\[\]!'<>]))")


def _brace(s: str, i: int) -> tuple[str, int]:
    """Content of the {...} group starting at s[i] == '{', and the index after it."""
    depth, j = 0, i
    while j < len(s):
        if s[j] == "{":
            depth += 1
        elif s[j] == "}":
            depth -= 1
            if depth == 0:
                return s[i + 1: j], j + 1
        j += 1
    raise MathError("unbalanced braces")


def _arg(s: str, i: int) -> tuple[str, int]:
    """One LaTeX argument at s[i]: a {group}, a \\command, or a single character."""
    while i < len(s) and s[i] == " ":
        i += 1
    if i >= len(s):
        raise MathError("missing argument")
    if s[i] == "{":
        return _brace(s, i)
    if s[i] == "\\":
        m = re.match(r"\\[A-Za-z]+", s[i:])
        if m:
            return m.group(0), i + len(m.group(0))
    return s[i], i + 1


def latex_to_plain(s: str) -> str:
    s = s.strip().strip("$")
    if re.search(r"\\frac\s*\{\s*d\s*\}\s*\{\s*d", s) or re.search(r"\\frac\s*\{\s*d\w*\s*\}\s*\{\s*d\w+\s*\}", s):
        raise MathError("for derivatives, write 'derivative of ...' (d/dx notation isn't an expression)")
    s = re.sub(r"\\(left|right|big|Big|bigg|Bigg)\b\s*([|.]?)", lambda m: "|" if m.group(2) == "|" else "", s)
    s = re.sub(r"\\(displaystyle|,|;|!|:|quad|qquad)", " ", s)
    s = re.sub(r"\\(?:operatorname|mathrm|text|mathit|mathbf)\s*\{([^{}]*)\}", r" \1 ", s)
    s = (s.replace("\\cdot", "*").replace("\\times", "*").replace("\\div", "/").replace("\\infty", " oo ").replace("\\lvert", "|")
         .replace("\\rvert", "|").replace("\\vert", "|"))
    out, i = "", 0
    while i < len(s):
        if s.startswith("\\frac", i) or s.startswith("\\dfrac", i) or s.startswith("\\tfrac", i):
            i += 5 if s.startswith("\\frac", i) else 6
            a, i = _arg(s, i)
            b, i = _arg(s, i)
            out += f" (({latex_to_plain(a)})/({latex_to_plain(b)})) "
        elif s.startswith("\\sqrt", i):
            i += 5
            n = ""
            if i < len(s) and s[i] == "[":
                j = s.index("]", i)
                n, i = s[i + 1: j], j + 1
            a, i = _arg(s, i)
            out += f" (({latex_to_plain(a)})**(1/({latex_to_plain(n)}))) " if n else f" sqrt({latex_to_plain(a)}) "
        elif s[i] == "{":
            a, i = _brace(s, i)
            out += f"({latex_to_plain(a)})"
        elif s[i] == "\\":
            m = re.match(r"\\([A-Za-z]+)", s[i:])
            out += (f" {m.group(1)} " if m else " ")
            i += len(m.group(0)) if m else 1
        else:
            out += s[i]
            i += 1
    return out


def _abs_bars(s: str) -> str:
    """|x| -> Abs(x): bars alternate open / close, with an operator or start before an opening bar."""
    out, open_ = [], 0
    for k, ch in enumerate(s):
        if ch != "|":
            out.append(ch)
            continue
        prev = "".join(out).rstrip()[-1:] if out else ""
        if open_ and prev not in ("", "(", "+", "-", "*", "/", "^", ",", "="):
            out.append(")")
            open_ -= 1
        else:
            out.append(" Abs(")
            open_ += 1
    return "".join(out) + ")" * open_


def _split_name(w: str) -> list[str]:
    """'xsin' -> ['x', 'sin'], 'theta' -> ['theta'], 'ab' -> ['a', 'b'], 'C1' -> ['C1']."""
    if w in _FUNCS or w in _CONST or w in _GREEK or re.fullmatch(r"[A-Za-z]\d+|[A-Za-z]_\w+", w):
        return [w]
    out, i = [], 0
    while i < len(w):
        for n in _NAMES:
            if w.startswith(n, i) and (n not in _GREEK or len(n) > 2 or i == 0):
                out.append(n)
                i += len(n)
                break
        else:
            m = re.match(r"[A-Za-z]\d*", w[i:])
            out.append(m.group(0) if m else w[i])
            i += len(m.group(0)) if m else 1
    return out


def _tokens(s: str) -> list[tuple[str, str]]:
    toks, i = [], 0
    s = s.rstrip()
    while i < len(s):
        m = _TOKEN.match(s, i)
        if not m or m.end() == i:
            raise MathError(f"can't read '{s[i:i + 12].strip()}'")
        i = m.end()
        if m.group(1):
            toks.append(("num", m.group(1)))
        elif m.group(2):
            toks += [("fn" if p in _FUNCS else "name", p) for p in _split_name(m.group(2))]
        else:
            toks.append(("op", "**" if m.group(3) in ("^", "**") else m.group(3)))
    return toks


def _operand_end(toks: list[tuple[str, str]], i: int) -> bool:
    k, v = toks[i]
    return k in ("num", "name") or v in (")", "!", "'")


def _operand_start(toks: list[tuple[str, str]], i: int) -> bool:
    k, v = toks[i]
    return k in ("num", "name", "fn") or v == "("


def _group(toks: list[tuple[str, str]], i: int) -> tuple[list[tuple[str, str]], int]:
    """A parenthesised group starting at toks[i] == '(' (returned with its parentheses)."""
    depth, j = 0, i
    while j < len(toks):
        if toks[j][1] == "(":
            depth += 1
        elif toks[j][1] == ")":
            depth -= 1
            if depth == 0:
                return toks[i: j + 1], j + 1
        j += 1
    return toks[i:] + [("op", ")")] * depth, len(toks)


def _power(toks: list[tuple[str, str]], i: int) -> tuple[list[tuple[str, str]], int]:
    """The exponent after '**' at toks[i]: a sign, then a number, name, group, or function call."""
    out = []
    while i < len(toks) and toks[i][1] in ("-", "+"):
        out.append(toks[i])
        i += 1
    if i >= len(toks):
        return out, i
    if toks[i][1] == "(":
        g, i = _group(toks, i)
        return out + g, i
    if toks[i][0] == "fn":
        f, i = _call(toks, i)
        return out + f, i
    return out + [toks[i]], i + 1


def _call(toks: list[tuple[str, str]], i: int) -> tuple[list[tuple[str, str]], int]:
    """A function at toks[i] with its argument; handles sin^2 x, sin^{-1} x, sin x, sin 2x, sin(x)."""
    name = _FUNCS[toks[i][1]]
    i += 1
    pw: list[tuple[str, str]] = []
    if i < len(toks) and toks[i][1] == "**":
        pw, i = _power(toks, i + 1)
    if i < len(toks) and toks[i][1] == "(":
        arg, i = _group(toks, i)
        arg = _explicit(arg[1:-1])
    elif i < len(toks) and toks[i][0] == "fn":  # ln |x| -> log(Abs(x)), sin sqrt x
        arg, i = _call(toks, i)
    else:  # bare argument: a number and/or names (with powers) up to the next operator or function
        arg = []
        while i < len(toks) and (toks[i][0] in ("num", "name") or (toks[i][1] == "**" and arg)):
            if toks[i][1] == "**":
                p, i = _power(toks, i + 1)
                arg += [("op", "**")] + p
                continue
            if arg and arg[-1][1] not in ("**",) and toks[i][0] in ("num", "name"):
                arg.append(("op", "*"))
            arg.append(toks[i])
            i += 1
        if not arg:
            raise MathError(f"{name} needs an argument")
    if [v for _, v in pw] in (["-", "1"], ["(", "-", "1", ")"]) and name in _INV:
        return [("fn", _INV[name]), ("op", "(")] + arg + [("op", ")")], i
    call = [("fn", name), ("op", "(")] + arg + [("op", ")")]
    if pw:
        return [("op", "(")] + call + [("op", ")"), ("op", "**")] + pw, i
    return call, i


def _explicit(toks: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Expand functions and put a * between every pair of adjacent operands."""
    out: list[tuple[str, str]] = []
    i = 0
    while i < len(toks):
        if toks[i][0] == "fn":
            piece, i = _call(toks, i)
        elif toks[i][1] == "(":
            g, i = _group(toks, i)
            piece = [("op", "(")] + _explicit(g[1:-1]) + [("op", ")")]
        else:
            piece, i = [toks[i]], i + 1
        if out and _operand_end(out, len(out) - 1) and _operand_start(piece, 0):
            prev = out[-1]
            # y(x), f(t): an applied function name keeps its call
            if not (prev[0] == "name" and prev[1] in _applied() and piece[0][1] == "("):
                out.append(("op", "*"))
        out += piece
    return out


_TL = threading.local()


def _applied() -> set[str]:
    """Names used as functions in the text being parsed (y(x), f(t)); per thread, since checks run in worker threads."""
    if not hasattr(_TL, "applied"):
        _TL.applied = set()
    return _TL.applied


def _clean(s: str) -> str:
    """Plain, explicit SymPy text for LaTeX or everyday math."""
    s = (s or "").strip()
    s = (s.replace("−", "-").replace("·", "*").replace("×", "*").replace("÷", "/").replace("π", "pi").replace("∞", "oo")
         .replace("√", "sqrt").replace("²", "^2").replace("³", "^3"))
    if "\\" in s or "{" in s:
        s = latex_to_plain(s)
    s = _abs_bars(s)
    toks = _tokens(s)
    out = []
    for k, v in _explicit(toks):
        if k == "name":
            v = _CONST.get(v, v)
        out.append(v)
    t = ""
    for v in out:
        t += v if (not t or v in ")],!'" or t[-1] in "([") else (" " + v if v[:1].isalnum() and t[-1:].isalnum() else v)
    return t


def _sympify(s: str) -> Any:
    from sympy import E, Function, I, Symbol, oo, pi
    from sympy.parsing.sympy_parser import parse_expr, standard_transformations

    loc: dict[str, Any] = {"E": E, "pi": pi, "oo": oo, "I": I}
    for name in _applied():
        loc[name] = Function(name)
    for t in set(re.findall(r"\b[A-Za-z_][A-Za-z_0-9]*\b", s)) - set(loc) - set(_FUNCS.values()):
        loc[t] = Symbol(t)
    return parse_expr(s, local_dict=loc, transformations=standard_transformations, evaluate=True)


def parse(s: str) -> Any:
    """An expression, or an Eq for 'a = b'."""
    from sympy import Eq

    _applied().clear()
    _applied().update(n for n in ("y", "f", "g", "u", "v") if re.search(rf"(?<![A-Za-z]){n}\s*\(", s or ""))
    t = _clean(s)
    if not t:
        raise MathError("empty expression")
    if t.count("=") == 1 and not re.search(r"[<>!=]=|=[<>=]", t):
        a, b = t.split("=")
        return Eq(_sympify(a), _sympify(b), evaluate=False)
    return _sympify(t)


# ---------------------------------------------------------------------------
# Equivalence
# ---------------------------------------------------------------------------
_SAMPLES = (-2.7, 0.45, -1 / 3, 1.6, -0.6, 1 / 7, 2.9, -1.3, 5 / 3, -0.15, 3.3, -3.7)


def _points(syms: list[Any], n: int = 40):
    """Sample points with negatives and fractions as well as positives (seeded, so results are repeatable)."""
    rng = random.Random(7)
    for k in range(n):
        if len(syms) == 1 and k < len(_SAMPLES):
            yield {syms[0]: _SAMPLES[k]}
            continue
        vals = {}
        for s_ in syms:
            v = rng.choice(_SAMPLES) if rng.random() < 0.5 else rng.uniform(-4, 4)
            vals[s_] = v if abs(v) > 0.05 else 0.37
        yield vals


def _val(expr: Any, vals: dict[Any, float]) -> complex | None:
    """expr at a real point, or None where it isn't defined there as a real number (domain error, pole, overflow)."""
    try:
        v = complex(expr.evalf(subs=vals))
    except Exception:
        return None
    if v != v or abs(v) == float("inf") or abs(v.imag) > 1e-9 * max(1.0, abs(v)):
        return None
    return v


def _numeric_equal(a: Any, b: Any, trials: int = 6) -> bool | None:
    """True when a and b agree at enough real points where both are defined, False at the first real disagreement."""
    syms = sorted((getattr(a, "free_symbols", set()) | getattr(b, "free_symbols", set())), key=str)
    ok = 0
    for vals in _points(syms):
        va, vb = _val(a, vals), _val(b, vals)
        if va is None or vb is None:
            continue  # outside one side's domain: skip, don't judge
        if abs(va - vb) > 1e-7 * max(1.0, abs(va), abs(vb)):
            return False
        ok += 1
        if ok >= trials:
            return True
    return None


def _numeric_zero(expr: Any, trials: int = 6) -> bool | None:
    return _numeric_equal(expr, 0 * expr, trials)


def _same(a: Any, b: Any) -> tuple[bool | None, str]:
    from sympy import simplify

    d = a - b
    try:
        if simplify(d) == 0:
            return True, "simplify"
    except Exception:
        pass
    n = _numeric_equal(a, b)
    return n, "numeric"


def check_step(prev: str, nxt: str, timeout: float = TIMEOUT) -> dict[str, Any]:
    """Is `nxt` a valid rewrite of `prev`? Equations count as equivalent if they have the same solutions
    (one side minus the other agrees up to a nonzero constant factor)."""
    if not available():
        return {"ok": None, "why": "SymPy isn't installed (pip install sympy)."}

    def run() -> dict[str, Any]:
        from sympy import Eq, nsimplify, simplify

        a, b = parse(prev), parse(nxt)
        if isinstance(a, Eq) != isinstance(b, Eq):
            return {"ok": None, "why": "One step is an equation and the other isn't."}
        if isinstance(a, Eq):
            da, db_ = a.lhs - a.rhs, b.lhs - b.rhs
            same, how = _same(da, db_)
            if not same:
                try:
                    ratio = simplify(da / db_)
                    if ratio.is_number and ratio != 0:
                        same, how = True, f"scaled by {nsimplify(ratio)}"
                except Exception:
                    pass
            if not same and _numeric_zero(da) is not None:
                r = _ratio_const(da, db_)
                if r:
                    same, how = True, "scaled"
        else:
            same, how = _same(a, b)
        out = {"ok": same, "method": how, "a": str(a), "b": str(b)}
        if same is False and isinstance(a, Eq):
            try:
                from sympy import solve as _solve

                syms = sorted(a.free_symbols | b.free_symbols, key=str)
                if len(syms) == 1:
                    sa, sb = set(_solve(a, syms[0])), set(_solve(b, syms[0]))
                    if sa == sb:
                        return out | {"ok": True, "method": "same solutions"}
                    lost, extra = sa - sb, sb - sa
                    out["why"] = (f"Solutions changed: before {sorted(map(str, sa))}, after {sorted(map(str, sb))}."
                                  + (f" Lost {sorted(map(str, lost))}." if lost else "") + (f" Gained {sorted(map(str, extra))}." if extra else ""))
                    return out
            except Exception:
                pass
        if same is False:
            try:
                diff = simplify((a.lhs - a.rhs) - (b.lhs - b.rhs)) if isinstance(a, Eq) else simplify(a - b)
                out["difference"] = str(diff)
                out["why"] = f"These differ by {diff}."
            except Exception:
                out["why"] = "These aren't equal."
        elif same is None:
            out["why"] = "Couldn't decide (try simpler forms)."
        return out

    try:
        return _timed(run, timeout)
    except MathError as e:
        return {"ok": None, "why": str(e)}
    except Exception as e:  # noqa: BLE001 - parse errors are the common case
        return {"ok": None, "why": f"Couldn't read that: {str(e)[:120]}"}


def _ratio_const(a: Any, b: Any) -> bool:
    syms = sorted((a.free_symbols | b.free_symbols), key=str)
    ratios = []
    for vals in _points(syms, 24):
        x, y = _val(a, vals), _val(b, vals)
        if x is None or y is None or abs(y) < 1e-9:
            continue
        ratios.append(x / y)
    return len(ratios) >= 4 and all(abs(r - ratios[0]) < 1e-6 * max(1, abs(ratios[0])) for r in ratios) and abs(ratios[0]) > 1e-9


def check_steps(steps: list[str], timeout: float = TIMEOUT) -> list[dict[str, Any]]:
    """Check each step against the one before it; the first failing step is where the work went wrong."""
    return [{"step": i + 1, **check_step(steps[i], steps[i + 1], timeout)} for i in range(len(steps) - 1)]


# ---------------------------------------------------------------------------
# Solvers
# ---------------------------------------------------------------------------
def _ode_text(s: str, var: str, fn: str) -> str:
    t = _clean(s)
    t = re.sub(rf"\b{fn}'''", f"Derivative({fn}({var}),{var},3)", t)
    t = re.sub(rf"\b{fn}''", f"Derivative({fn}({var}),{var},2)", t)
    t = re.sub(rf"\b{fn}'", f"Derivative({fn}({var}),{var})", t)
    t = re.sub(rf"\b{fn}\b(?!\()", f"{fn}({var})", t)
    return t


def _matrix(s: str) -> Any:
    import ast

    from sympy import Matrix, sympify

    rows = ast.literal_eval(re.sub(r"[A-Za-z_]\w*", lambda m: repr(m.group(0)), s.strip()))
    return Matrix([[sympify(x) for x in r] for r in rows])


TASKS = ("simplify", "integrate", "diff", "dsolve", "solve", "eigen", "rref", "det", "inverse", "limit", "series", "factor", "expand")


def solve(task: str, expr: str, var: str = "x", *, at: str = "", lo: str = "", hi: str = "", fn: str = "y",
          timeout: float = TIMEOUT) -> dict[str, Any]:
    """Run one exact computation. Returns {ok, result, latex} or {ok: False, why}."""
    if not available():
        return {"ok": False, "why": "SymPy isn't installed (pip install sympy)."}
    task = (task or "").lower().strip()
    if task not in TASKS:
        return {"ok": False, "why": f"Task must be one of: {', '.join(TASKS)}"}

    def run() -> dict[str, Any]:
        import sympy as sp

        x = sp.Symbol(var or "x")
        if task in ("eigen", "rref", "det", "inverse"):
            m = _matrix(expr)
            if task == "eigen":
                res = [{"value": str(v), "multiplicity": int(k), "vectors": [str(list(vec)) for vec in vs]} for v, k, vs in m.eigenvects()]
                return {"ok": True, "result": res, "latex": sp.latex(m.eigenvals())}
            if task == "rref":
                r, piv = m.rref()
                return {"ok": True, "result": str(r.tolist()), "pivots": list(piv), "latex": sp.latex(r)}
            if task == "det":
                d = m.det()
                return {"ok": True, "result": str(d), "latex": sp.latex(d)}
            inv = m.inv()
            return {"ok": True, "result": str(inv.tolist()), "latex": sp.latex(inv)}
        if task == "dsolve":
            f = sp.Function(fn)
            t = _ode_text(expr, var or "x", fn)
            if "=" in t:
                a, b = t.split("=", 1)
                eq = sp.Eq(sp.sympify(a, locals={fn: f, var: x}), sp.sympify(b, locals={fn: f, var: x}))
            else:
                eq = sp.Eq(sp.sympify(t, locals={fn: f, var: x}), 0)
            sol = sp.dsolve(eq, f(x))
            return {"ok": True, "result": str(sol), "latex": sp.latex(sol)}
        e = parse(expr)
        if task == "solve":
            sol = sp.solve(e, x)
            return {"ok": True, "result": [str(s) for s in sol], "latex": sp.latex(sol)}
        if isinstance(e, sp.Eq):
            e = e.lhs - e.rhs
        if task == "integrate":
            r = sp.integrate(e, (x, parse(lo), parse(hi))) if lo and hi else sp.integrate(e, x)
        elif task == "diff":
            r = sp.diff(e, x)
        elif task == "limit":
            r = sp.limit(e, x, parse(at or "0"))
        elif task == "series":
            r = sp.series(e, x, parse(at or "0"), 6).removeO()
        elif task == "factor":
            r = sp.factor(e)
        elif task == "expand":
            r = sp.expand(e)
        else:
            r = sp.simplify(e)
        return {"ok": True, "result": str(r), "latex": sp.latex(r)}

    try:
        return _timed(run, timeout)
    except MathError as e:
        return {"ok": False, "why": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "why": f"Couldn't do that: {str(e)[:160]}"}


# ---------------------------------------------------------------------------
# Plain-language asks: answer("integrate x^2 sin(x)") -> one short plain answer
# ---------------------------------------------------------------------------
NO_SYMPY = "I need SymPy for exact math, and it isn't installed here. Add it with: pip install sympy"
_LEAD = re.compile(r"^\s*(?:(?:hey|ok|okay|so|please|pls|atelier)[\s,]+)*(?:can you|could you|would you|will you|help me|i need to|"
                   r"i want to|let'?s|now)?\s*(?:please\s+)?", re.I)
_MATRIX = re.compile(r"\[\s*\[.*\]\s*\]", re.S)


def _fmt(e: Any) -> str:
    """SymPy result -> short plain text: x^2, 3x, e^(2x), x sin(x), ln(x)."""
    s = str(e)
    s = re.sub(r"exp\(([A-Za-z0-9_]+)\)", r"e^\1", s)
    s = re.sub(r"exp\(", "e^(", s).replace("**", "^")
    s = re.sub(r"\bE\b", "e", s)
    s = re.sub(r"\bI\b", "i", s)
    s = re.sub(r"(?<![\w^.])(\d+(?:\.\d+)?)\*(?=[A-Za-z(])", r"\1", s)  # 2*x -> 2x (not x^2*sin)
    s = re.sub(r"\*(?=\()", "", s)  # x*(x + 1) -> x(x + 1)
    s = re.sub(r"(?<=\))\*(?=[A-Za-z])", "", s)  # (x - 1)*e^x -> (x - 1)e^x
    s = re.sub(r"(?<=[\w)])\*(?=[A-Za-z])", " ", s)  # x^2*sin(x) -> x^2 sin(x), C1*sin -> C1 sin
    return s.replace("log(", "ln(").replace("oo", "∞")


def _expr_part(t: str) -> str:
    t = re.sub(r"\s*(?:\?|\.)\s*$", "", t.strip())
    t = re.sub(r"^(?:the\s+)?(?:function|expression|equation)\s+", "", t, flags=re.I)
    return re.sub(r"\s+(?:dx|dt|dy|du)\s*$", "", t).strip()


def _var(e: Any, prefer: str = "") -> Any:
    import sympy as sp

    if prefer:
        return sp.Symbol(prefer)
    fs = sorted(getattr(e, "free_symbols", set()), key=str)
    for v in ("x", "t", "y", "z", "s", "r", "theta", "u", "n"):
        for f in fs:
            if str(f) == v:
                return f
    return fs[0] if fs else sp.Symbol("x")


def _wrt(t: str) -> tuple[str, str]:
    m = re.search(r"\s+(?:with respect to|wrt|w\.r\.t\.?|in terms of|d)\s*([A-Za-z]\w*)\s*$", t, re.I)
    return (t[: m.start()], m.group(1)) if m else (t, "")


def _ans_deriv(body: str) -> tuple[Any, Any, Any, int]:
    import sympy as sp

    body, v = _wrt(body)
    n = 1
    m = re.match(r"^(second|third|2nd|3rd)\s+", body, re.I)
    if m:
        n = 2 if m.group(1).lower() in ("second", "2nd") else 3
        body = body[m.end():]
    e = parse(_expr_part(body))
    x = _var(e, v)
    return e, x, sp.diff(e, x, n), n


def _ans_integral(body: str) -> tuple[Any, Any, Any, tuple[Any, Any] | None]:
    import sympy as sp

    m = re.search(r"\s+from\s+(.+?)\s+to\s+(.+)$", body, re.I)
    lims = None
    if m:
        body, lims = body[: m.start()], (parse(m.group(1)), parse(_expr_part(m.group(2))))
    body, v = _wrt(body)
    e = parse(_expr_part(body))
    x = _var(e, v)
    if lims:
        return e, x, sp.integrate(e, (x, *lims)), lims
    return e, x, sp.integrate(e, x), None


def _is_ode(t: str) -> bool:
    return bool(re.search(r"\b[yfu]\s*'|d\s*\^?\s*\d?\s*[yfu]\s*/\s*d[xt]|\by\s*\(\s*[xt]\s*\)", t))


def _ode(t: str) -> str:
    import sympy as sp

    var = "t" if re.search(r"/\s*dt\b|\(t\)|\bt\b", t) and not re.search(r"\bx\b", t) else "x"
    t = re.sub(r"d\s*\^?\s*2\s*y\s*/\s*d[xt]\s*\^?\s*2", "y''", t)
    t = re.sub(r"dy\s*/\s*d[xt]", "y'", t)
    t = re.sub(r"\by\s*\(\s*[xt]\s*\)", "y", t)
    conds = re.findall(r"\by\s*(''|')?\s*\(\s*([-\d./]+)\s*\)\s*=\s*([-\w./^ ]+?)(?=,|;|\band\b|$)", t)
    t = re.split(r",|;|\bwith\b|\bwhere\b", t)[0]
    f, x = sp.Function("y"), sp.Symbol(var)
    txt = _ode_text(t, var, "y")
    loc = {"y": f, var: x, "E": sp.E, "e": sp.E}
    if "=" in txt:
        a, b = txt.split("=", 1)
        eq = sp.Eq(sp.sympify(a, locals=loc), sp.sympify(b, locals=loc))
    else:
        eq = sp.Eq(sp.sympify(txt, locals=loc), 0)
    ics = {}
    for d, at, val in conds:
        pt, vv = sp.sympify(at), parse(val)
        key = f(x).diff(x, len(d)).subs(x, pt) if d else f(pt)
        ics[key] = vv
    sol = sp.dsolve(eq, f(x), ics=ics or None)
    sols = sol if isinstance(sol, list) else [sol]
    return " or ".join(f"y = {_fmt(s_.rhs)}" for s_ in sols)


def _matrix_task(word: str, t: str) -> str:
    import sympy as sp

    m = _matrix(_MATRIX.search(t).group(0))
    if word == "eigen":
        parts = []
        for val, mult, vecs in m.eigenvects():
            vs = ", ".join("[" + ", ".join(_fmt(sp.nsimplify(c)) for c in vec) + "]" for vec in vecs)
            parts.append(f"λ = {_fmt(val)}" + (f" (×{mult})" if mult > 1 else "") + (f", vector {vs}" if vs else ""))
        return "Eigenvalues: " + "; ".join(parts) + "."
    if word == "rref":
        r, piv = m.rref()
        return f"RREF: {[[_fmt(c) for c in row] for row in r.tolist()]}".replace("'", "") + f" (pivot columns {', '.join(str(p + 1) for p in piv)})."
    if word == "det":
        return f"Determinant: {_fmt(m.det())}."
    if word == "inverse":
        if m.det() == 0:
            return "That matrix is singular (determinant 0), so it has no inverse."
        return f"Inverse: {[[_fmt(c) for c in row] for row in m.inv().tolist()]}".replace("'", "") + "."
    if word == "rank":
        return f"Rank: {m.rank()}."
    return ""


def _yes(same: bool | None) -> str:
    return "Yes." if same else ("No." if same is False else "I couldn't decide.")


def _answer(text: str) -> str:
    import sympy as sp

    t = _LEAD.sub("", (text or "").strip()).strip()
    t = re.sub(r"\s+", " ", t).rstrip("?. ")
    low = t.lower()
    # --- checks: "check my answer: derivative of x^3 is 3x^2", "is the integral of x e^x equal to e^x(x-1)"
    chk = re.match(r"^(?:check(?: (?:my (?:answer|work)|this|that|if|whether))?\s*[:,-]?\s+|is (?:it true that )?|does |verify (?:that )?)(.+)$", t, re.I)
    if chk:
        body = chk.group(1)
        m = re.match(r"^(?:the )?((?:second |third |2nd |3rd )?)(derivative|integral|antiderivative)\s+of\s+(.+?)\s+"
                     r"(?:is equal to|equal to|is the same as|is|=|equals?|gives?)\s+(.+)$", body, re.I)
        if m:
            kind, lhs, claim = m.group(2).lower(), m.group(1) + m.group(3), _expr_part(m.group(4))
            cl = parse(claim)
            if kind == "derivative":
                e, x, d, n = _ans_deriv(lhs)
                same = _same(d, cl)[0]
                dd = f"d/d{x}" if n == 1 else f"d^{n}/d{x}^{n}"
                return (f"Yes: {dd} {_fmt(e)} = {_fmt(sp.simplify(d))}." if same else
                        f"Not quite. {dd} {_fmt(e)} = {_fmt(sp.simplify(d))}, and you have {_fmt(cl)}." if same is False else
                        f"I couldn't decide. SymPy gets {dd} {_fmt(e)} = {_fmt(sp.simplify(d))}.")
            e, x, r, lims = _ans_integral(lhs)
            if lims:
                same = _same(r, cl)[0]
                return f"{_yes(same)} The integral is {_fmt(sp.simplify(r))}." if same is not None else f"I couldn't decide; SymPy gets {_fmt(r)}."
            same = _same(sp.diff(cl, x), e)[0]  # an antiderivative is right when its derivative gives back the integrand
            if same:
                return f"Yes: {_fmt(cl)} is an antiderivative of {_fmt(e)} (any constant works)."
            return f"Not quite. ∫ {_fmt(e)} d{x} = {_fmt(sp.simplify(r))} + C; the derivative of yours is {_fmt(sp.simplify(sp.diff(cl, x)))}."
        m = re.match(r"^(.+?)\s+(?:equal to|equals?|the same as|=)\s+(.+)$", body, re.I)
        if m and not _is_ode(body):
            a_, b_ = _expr_part(m.group(1)), _expr_part(m.group(2))
            r = check_step(a_, b_)
            return f"{_yes(r.get('ok'))}" + (f" {r['why']}" if r.get("why") and r.get("ok") is not True else "")
    # --- matrices
    if _MATRIX.search(t):
        for word, pat in (("eigen", r"eigen"), ("rref", r"row[- ]?reduc|rref|echelon|gauss"), ("det", r"determinant|\bdet\b"),
                          ("inverse", r"invers|\binvert\b"), ("rank", r"\brank\b")):
            if re.search(pat, low):
                return _matrix_task(word, t)
    # --- ODEs
    if _is_ode(t):
        body = re.sub(r"^(?:solve|find the (?:general )?solution (?:of|to)|general solution (?:of|to))\s*:?\s*(?:the (?:ode|equation|de)\s*)?", "", t, flags=re.I)
        return _ode(body)
    # --- calculus
    m = re.match(r"^(?:find |what(?:'s| is) |compute |take |get )?(?:the )?(?:(second|third|2nd|3rd) )?(?:derivative|d/d([a-z]))\s*(?:of\s+)?(.+)$", t, re.I) \
        or re.match(r"^differentiate\s+()()(.+)$", t, re.I)
    if m:
        body = (f"{m.group(1)} " if m.group(1) else "") + m.group(3) + (f" with respect to {m.group(2)}" if m.group(2) else "")
        e, x, d, n = _ans_deriv(body)
        return f"{'d/d' + str(x) if n == 1 else f'd^{n}/d{x}^{n}'} {_fmt(e)} = {_fmt(sp.simplify(d))}"
    m = re.match(r"^(?:find |what(?:'s| is) |compute |evaluate )?(?:the )?(?:(?:definite |indefinite )?integral|antiderivative|integrate|∫)\s*(?:of\s+)?(.+)$", t, re.I)
    if m:
        e, x, r, lims = _ans_integral(m.group(1))
        if isinstance(r, sp.Integral):
            return f"SymPy can't find a closed form for ∫ {_fmt(e)} d{x}."
        if lims:
            nv = r.evalf()
            return f"∫ from {_fmt(lims[0])} to {_fmt(lims[1])} of {_fmt(e)} d{x} = {_fmt(r)}" + (f" ≈ {float(nv):.6g}" if not r.is_Integer and nv.is_real else "")
        return f"∫ {_fmt(e)} d{x} = {_fmt(r)} + C"
    m = re.match(r"^(?:find |what(?:'s| is) |compute |evaluate )?(?:the )?(?:limit|lim)\s*(?:of\s+)?(.+?)\s+as\s+([a-z])\s*(?:->|→|approaches|goes to|tends to)\s*(.+)$", t, re.I)
    if m:
        e, x = parse(_expr_part(m.group(1))), sp.Symbol(m.group(2))
        pt = m.group(3).strip()
        side = "+" if re.search(r"\+$|from (?:the )?right|from above", pt) else ("-" if re.search(r"(?<=\d)-$|from (?:the )?left|from below", pt) else "+-")
        pt = re.sub(r"\s*(?:from (?:the )?(?:right|left|above|below))$|(?<=\d)[+-]$", "", pt)
        pt = {"infinity": "oo", "inf": "oo", "-infinity": "-oo"}.get(pt.lower(), pt)
        r = sp.limit(e, x, parse(pt), side) if side != "+-" else sp.limit(e, x, parse(pt))
        return f"The limit is {_fmt(r)}."
    m = re.match(r"^(?:find |what(?:'s| is) |compute )?(?:the )?(?:taylor |maclaurin |power )?series (?:of|for)\s+(.+?)(?:\s+(?:at|about|around)\s+([a-z])?\s*=?\s*(.+))?$", t, re.I)
    if m:
        e = parse(_expr_part(m.group(1)))
        x = _var(e, m.group(2) or "")
        at = parse(m.group(3)) if m.group(3) else 0
        return f"{_fmt(e)} ≈ {_fmt(sp.series(e, x, at, 6).removeO())} + …"
    for word, fn in (("factor", sp.factor), ("expand", sp.expand), ("simplify", sp.simplify)):
        m = re.match(rf"^{word}\s+(.+)$", t, re.I)
        if m:
            return _fmt(fn(parse(_expr_part(m.group(1)))))
    # --- algebra: "solve x^2 - 4 = 0 for x"
    m = re.match(r"^(?:solve|find the roots of|roots of|find the zeros of|zeros of|what are the roots of)\s*:?\s*(.+?)(?:\s+for\s+([a-z]))?$", t, re.I)
    if m:
        e = parse(_expr_part(m.group(1)))
        x = _var(e, m.group(2) or "")
        sol = sp.solve(e, x)
        if not sol:
            return f"No solutions for {x}."
        return " or ".join(f"{x} = {_fmt(s_)}" for s_ in sol) if not isinstance(sol[0], dict) else str(sol)
    return ""


def answer(text: str, timeout: float = TIMEOUT) -> str:
    """One short plain answer for an everyday math ask ("integrate x^2 sin(x)", "eigenvalues of [[2,1],[1,2]]",
    "check my answer: derivative of x^3 is 3x^2"). '' when the text isn't a math ask this understands."""
    if not available():
        return NO_SYMPY
    try:
        return _timed(lambda: _answer(text), timeout) or ""
    except MathError as e:
        return f"I couldn't work that out: {e}."
    except Exception as e:  # noqa: BLE001 - bad input is the common case
        return f"I couldn't read that math ({str(e)[:80]}). Try plain form, like x^2 sin(x)."
