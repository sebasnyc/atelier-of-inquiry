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
# Parsing
# ---------------------------------------------------------------------------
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


def latex_to_plain(s: str) -> str:
    s = s.strip().strip("$")
    s = re.sub(r"\\(left|right|displaystyle|,|;|!|quad|qquad)", " ", s)
    s = s.replace("\\cdot", "*").replace("\\times", "*").replace("\\div", "/").replace("\\pi", "pi").replace("\\infty", "oo")
    for f in ("sin", "cos", "tan", "sec", "csc", "cot", "ln", "log", "exp", "sinh", "cosh", "tanh", "arcsin", "arccos", "arctan"):
        s = s.replace("\\" + f, f)
    out, i = "", 0
    while i < len(s):
        if s.startswith("\\frac", i) or s.startswith("\\dfrac", i):
            i = s.index("{", i)
            a, i = _brace(s, i)
            while i < len(s) and s[i] == " ":
                i += 1
            b, i = _brace(s, i)
            out += f"(({latex_to_plain(a)})/({latex_to_plain(b)}))"
        elif s.startswith("\\sqrt", i):
            i += 5
            if i < len(s) and s[i] == "[":
                j = s.index("]", i)
                n, i = s[i + 1: j], j + 1
                a, i = _brace(s, i)
                out += f"(({latex_to_plain(a)})**(1/({n})))"
            else:
                a, i = _brace(s, i)
                out += f"sqrt({latex_to_plain(a)})"
        elif s[i] == "{":
            a, i = _brace(s, i)
            out += f"({latex_to_plain(a)})"
        elif s[i] == "\\":
            m = re.match(r"\\([A-Za-z]+)", s[i:])
            out += (m.group(1) if m else "")
            i += len(m.group(0)) if m else 1
        else:
            out += s[i]
            i += 1
    return out


def _clean(s: str) -> str:
    s = (s or "").strip()
    if "\\" in s or "{" in s:
        s = latex_to_plain(s)
    s = s.replace("^", "**").replace("−", "-").replace("·", "*").replace("×", "*")
    s = re.sub(r"\bln\(", "log(", s)
    return s


def _sympify(s: str) -> Any:
    from sympy.parsing.sympy_parser import (convert_xor, implicit_multiplication_application, parse_expr,
                                            standard_transformations)

    tr = standard_transformations + (implicit_multiplication_application, convert_xor)
    from sympy import E, Function, Symbol, pi

    loc = {"e": E, "pi": pi, "E": E}
    for name in ("y", "f", "g", "u", "v"):
        if re.search(rf"\b{name}\s*\(", s):
            loc[name] = Function(name)
    for t in set(re.findall(r"\b[a-zA-Z]\b", s)) - set(loc):
        loc[t] = Symbol(t)
    return parse_expr(s, local_dict=loc, transformations=tr, evaluate=True)


def parse(s: str) -> Any:
    """An expression, or an Eq for 'a = b'."""
    from sympy import Eq

    t = _clean(s)
    if not t:
        raise MathError("empty expression")
    if t.count("=") == 1 and "==" not in t and "<=" not in t and ">=" not in t:
        a, b = t.split("=")
        return Eq(_sympify(a), _sympify(b), evaluate=False)
    return _sympify(t)


# ---------------------------------------------------------------------------
# Equivalence
# ---------------------------------------------------------------------------
def _numeric_zero(expr: Any, trials: int = 8) -> bool | None:
    syms = sorted(expr.free_symbols, key=str)
    rng = random.Random(7)
    ok = 0
    for _ in range(trials * 3):
        vals = {s: rng.uniform(0.3, 2.7) for s in syms}
        try:
            v = complex(expr.evalf(subs=vals))
        except Exception:
            continue
        if v != v:  # nan
            continue
        if abs(v) > 1e-7 * max(1.0, abs(v)):
            return False
        ok += 1
        if ok >= trials:
            return True
    return None


def _same(a: Any, b: Any) -> tuple[bool | None, str]:
    from sympy import simplify

    d = a - b
    try:
        if simplify(d) == 0:
            return True, "simplify"
    except Exception:
        pass
    n = _numeric_zero(d)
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
    rng = random.Random(3)
    ratios = []
    for _ in range(12):
        vals = {s: rng.uniform(0.3, 2.7) for s in syms}
        try:
            x, y = complex(a.evalf(subs=vals)), complex(b.evalf(subs=vals))
        except Exception:
            continue
        if abs(y) < 1e-9:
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
