"""Graph it: turn a plain ask ("plot sin(x)/x", "slope field for y' = x - y") into sampled data the studio draws.

No eval anywhere: expressions are tokenised, rewritten (implicit products, ^ -> **), parsed with `ast` and walked by a
small interpreter that knows only arithmetic, a fixed list of maths functions and the plot's own variables.
numpy does the sampling; SymPy is not needed.
"""

from __future__ import annotations

import ast
import math
import re
import threading
from typing import Any, Callable

import numpy as np

MAX_LEN = 300
MAX_DEPTH = 40
MAX_POW = 64.0


class PlotError(ValueError):
    pass


# ---------------------------------------------------------------------------
# Safe expressions
# ---------------------------------------------------------------------------
def _sec(a):
    return 1 / np.cos(a)


def _csc(a):
    return 1 / np.sin(a)


def _cot(a):
    return 1 / np.tan(a)


def _log(a, b=None):
    return np.log(a) if b is None else np.log(a) / np.log(b)


def _sign(a):
    return np.sign(a)


def _heaviside(a):
    return np.where(np.asarray(a) >= 0, 1.0, 0.0)


FUNCS: dict[str, Callable[..., Any]] = {
    "sin": np.sin, "cos": np.cos, "tan": np.tan, "sec": _sec, "csc": _csc, "cot": _cot,
    "asin": np.arcsin, "acos": np.arccos, "atan": np.arctan, "atan2": np.arctan2,
    "sinh": np.sinh, "cosh": np.cosh, "tanh": np.tanh, "asinh": np.arcsinh, "acosh": np.arccosh, "atanh": np.arctanh,
    "exp": np.exp, "log": _log, "log10": np.log10, "log2": np.log2, "sqrt": np.sqrt, "cbrt": np.cbrt,
    "abs": np.abs, "sign": _sign, "floor": np.floor, "ceil": np.ceil, "heaviside": _heaviside,
    "min": np.minimum, "max": np.maximum,
}
ALIASES = {"arcsin": "asin", "arccos": "acos", "arctan": "atan", "ln": "log", "sgn": "sign", "step": "heaviside",
           "arcsinh": "asinh", "arccosh": "acosh", "arctanh": "atanh"}
CONSTS = {"pi": math.pi, "e": math.e, "tau": math.tau}
VARS = {"x", "y", "z", "t", "r", "theta", "u", "v"}
_NAMES = sorted(set(FUNCS) | set(ALIASES) | set(CONSTS) | VARS, key=len, reverse=True)

_TOK = re.compile(r"\s*(?:(?P<num>\d+\.?\d*(?:e[+-]?\d+)?|\.\d+(?:e[+-]?\d+)?)|(?P<id>[a-z_][a-z0-9_]*)|(?P<op>\*\*|[-+*/^(),]))", re.I)


def _split_ident(w: str) -> list[str]:
    """'xsin' -> ['x', 'sin']; 'xy' -> ['x', 'y']. Unknown words raise."""
    out, i = [], 0
    while i < len(w):
        for n in _NAMES:
            if w.startswith(n, i):
                out.append(n)
                i += len(n)
                break
        else:
            raise PlotError(f"I don't know “{w}”.")
    return out


def _tokens(s: str) -> list[tuple[str, str]]:
    s = s.strip()
    toks: list[tuple[str, str]] = []
    pos = 0
    while pos < len(s):
        m = _TOK.match(s, pos)
        if not m or m.end() == pos:
            if s[pos:].strip() == "":
                break
            raise PlotError(f"I can't read “{s[pos:pos + 12]}”.")
        pos = m.end()
        if m.group("num"):
            toks.append(("num", m.group("num")))
        elif m.group("id"):
            w = m.group("id").lower()
            for n in ([w] if w in FUNCS or w in ALIASES or w in CONSTS or w in VARS else _split_ident(w)):
                n = ALIASES.get(n, n)
                toks.append(("fn" if n in FUNCS else "name", n))
        else:
            op = m.group("op")
            toks.append(("op", "**" if op == "^" else op))
    return toks


def _ends_operand(t: tuple[str, str]) -> bool:
    return t[0] in ("num", "name") or t == ("op", ")")


def _starts_operand(t: tuple[str, str]) -> bool:
    return t[0] in ("num", "name", "fn") or t == ("op", "(")


def _atom_end(toks: list[tuple[str, str]], i: int) -> int:
    """Index just past one operand starting at i (with a trailing ^power), for 'sin x' -> sin(x)."""
    if i >= len(toks):
        raise PlotError("Something is missing after a function name.")
    if toks[i] == ("op", "-"):
        return _atom_end(toks, i + 1)
    if toks[i][0] == "fn":
        j = i + 1
        if j < len(toks) and toks[j] == ("op", "("):
            j = _close(toks, j)
        else:
            j = _atom_end(toks, j)
    elif toks[i] == ("op", "("):
        j = _close(toks, i)
    elif toks[i][0] in ("num", "name"):
        j = i + 1
    else:
        raise PlotError("Something is missing after a function name.")
    while j < len(toks) and toks[j] == ("op", "**"):
        j = _atom_end(toks, j + 1)
    return j


def _close(toks: list[tuple[str, str]], i: int) -> int:
    depth = 0
    for j in range(i, len(toks)):
        if toks[j] == ("op", "("):
            depth += 1
        elif toks[j] == ("op", ")"):
            depth -= 1
            if depth == 0:
                return j + 1
    raise PlotError("A bracket isn't closed.")


def _explicit(toks: list[tuple[str, str]]) -> str:
    """Write implicit products and bare function arguments out: '2x sin x' -> '2*x*sin(x)'."""
    out: list[str] = []
    i = 0
    prev: tuple[str, str] | None = None
    while i < len(toks):
        t = toks[i]
        if prev is not None and _ends_operand(prev) and _starts_operand(t):
            out.append("*")
        if t[0] == "fn" and i + 1 < len(toks) and toks[i + 1] == ("op", "**"):  # sin^2(x) -> sin(x)**(2)
            j = _atom_end(toks, i + 2)
            k = _atom_end(toks, j)
            out.append(f"{t[1]}({_explicit(toks[j:k])})**({_explicit(toks[i + 2:j])})")
            prev = ("op", ")")
            i = k
            continue
        if t[0] == "fn" and (i + 1 >= len(toks) or toks[i + 1] != ("op", "(")):
            j = _atom_end(toks, i + 1)
            out.append(f"{t[1]}({_explicit(toks[i + 1:j])})")
            prev = ("op", ")")
            i = j
            continue
        out.append(t[1])
        prev = t
        i += 1
    return " ".join(out)


_BIN = {ast.Add: np.add, ast.Sub: np.subtract, ast.Mult: np.multiply, ast.Div: np.divide}


class Expr:
    """A parsed, checked expression: Expr('x^2 - y^2')(x=X, y=Y)."""

    def __init__(self, src: str, allowed: set[str] | None = None) -> None:
        s = str(src or "").strip()
        if not s:
            raise PlotError("There's no formula to plot.")
        if len(s) > MAX_LEN:
            raise PlotError("That formula is too long.")
        s = s.replace("π", "pi").replace("θ", "theta").replace("√", "sqrt").replace("·", "*").replace("×", "*").replace("−", "-")
        s = re.sub(r"\|([^|]+)\|", r"abs(\1)", s)
        if re.search(r"[^\w\s.+\-*/^(),]", s):
            raise PlotError(f"I can't read “{src}”.")
        self.src = src
        self.code = _explicit(_tokens(s))
        try:
            tree = ast.parse(self.code, mode="eval")
        except SyntaxError:
            raise PlotError(f"I can't read “{src}”.") from None
        self.names: set[str] = set()
        _check(tree.body, 0, self.names, allowed if allowed is not None else VARS)
        self.tree = tree.body

    def __call__(self, **env: Any) -> Any:
        with np.errstate(all="ignore"):
            return _run(self.tree, env)


def _check(n: ast.AST, depth: int, names: set[str], allowed: set[str]) -> None:
    if depth > MAX_DEPTH:
        raise PlotError("That formula is nested too deeply.")
    if isinstance(n, ast.Constant):
        if not isinstance(n.value, (int, float)) or isinstance(n.value, bool):
            raise PlotError("Only numbers are allowed.")
        return
    if isinstance(n, ast.Name):
        if n.id in CONSTS:
            return
        if n.id not in allowed:
            raise PlotError(f"“{n.id}” isn't a variable here.")
        names.add(n.id)
        return
    if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
        return _check(n.operand, depth + 1, names, allowed)
    if isinstance(n, ast.BinOp) and (type(n.op) in _BIN or isinstance(n.op, ast.Pow)):
        _check(n.left, depth + 1, names, allowed)
        _check(n.right, depth + 1, names, allowed)
        return
    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in FUNCS and not n.keywords:
        if not 1 <= len(n.args) <= 2:
            raise PlotError(f"{n.func.id} takes one or two inputs.")
        for a in n.args:
            if isinstance(a, ast.Starred):
                raise PlotError("That isn't allowed in a formula.")
            _check(a, depth + 1, names, allowed)
        return
    raise PlotError("That isn't allowed in a formula.")


def _run(n: ast.AST, env: dict[str, Any]) -> Any:
    if isinstance(n, ast.Constant):
        return float(n.value)
    if isinstance(n, ast.Name):
        return CONSTS[n.id] if n.id in CONSTS else env[n.id]
    if isinstance(n, ast.UnaryOp):
        v = _run(n.operand, env)
        return -v if isinstance(n.op, ast.USub) else v
    if isinstance(n, ast.BinOp):
        a, b = _run(n.left, env), _run(n.right, env)
        if isinstance(n.op, ast.Pow):
            b = np.clip(b, -MAX_POW, MAX_POW)
            return np.power(np.asarray(a, dtype=float), b)
        return _BIN[type(n.op)](a, b)
    if isinstance(n, ast.Call):
        return FUNCS[n.func.id](*[_run(a, env) for a in n.args])
    raise PlotError("That isn't allowed in a formula.")


def number(s: str) -> float:
    """A constant such as '2pi' or '-3/2' (no variables)."""
    v = float(np.asarray(Expr(s, allowed=set())()))
    if not math.isfinite(v):
        raise PlotError(f"“{s}” isn't a number.")
    return v


def latex(src: str) -> str:
    """Light LaTeX for a formula as typed (titles only)."""
    s = str(src).strip()
    s = re.sub(r"\bsqrt\s*\(([^()]*)\)", r"\\sqrt{\1}", s)
    s = re.sub(r"\b(sin|cos|tan|sec|csc|cot|sinh|cosh|tanh|exp|log|ln)\b", r"\\\1", s)
    s = re.sub(r"\b(pi|theta)\b", r"\\\1", s)
    s = re.sub(r"\^\s*\(([^()]*)\)", r"^{\1}", s)
    s = re.sub(r"\^\s*(-?[\w.]+)", r"^{\1}", s)
    return s.replace("*", r" \cdot ")


# ---------------------------------------------------------------------------
# Reading the ask
# ---------------------------------------------------------------------------
_LEAD = re.compile(r"^\s*(?:(?:can|could|would)\s+you\s+|please\s+)?(?:graph|plot|draw|sketch|show(?:\s+me)?|visuali[sz]e|make)\b\s*(?:me\s+)?(?:a\s+|an\s+|the\s+)?(?:graph\s+of\s+|plot\s+of\s+)?", re.I)
_NUM = r"[-+]?\s*(?:[\d.]+\s*\*?\s*)?(?:pi|π|e|[\d.]+)(?:\s*/\s*[\d.]+)?"
_RANGE = re.compile(
    rf"\b(?:for|with|where|on|over)?\s*(?P<v>\b[a-zθ](?:\s*,\s*[a-zθ])*|\btheta)\s*"
    rf"(?:(?:in|from|∈|between)\s*\[?\s*(?P<a>{_NUM})\s*(?:\.\.|\s+to\s+|\s+and\s+|,|:|…)\s*(?P<b>{_NUM})\s*\]?"
    rf"|=\s*(?P<a2>{_NUM})\s*(?:\.\.|\s+to\s+|…)\s*(?P<b2>{_NUM}))(?![\w(])",
    re.I)
_BARE_RANGE = re.compile(rf"\b(?:on|over|for)\s*\[\s*(?P<a>{_NUM})\s*,\s*(?P<b>{_NUM})\s*\]", re.I)


def _ranges(text: str) -> tuple[str, dict[str, tuple[float, float]]]:
    out: dict[str, tuple[float, float]] = {}

    def take(m: re.Match[str]) -> str:
        ga, gb = m.group("a") or m.group("a2"), m.group("b") or m.group("b2")
        a, b = number(ga.replace(" ", "")), number(gb.replace(" ", ""))
        if a == b:
            raise PlotError("That range is empty.")
        lo, hi = min(a, b), max(a, b)
        for v in re.split(r"\s*,\s*", m.group("v").lower()):
            out["theta" if v == "θ" else v] = (lo, hi)
        return " "

    text = _RANGE.sub(take, text)

    def bare(m: re.Match[str]) -> str:
        a, b = number(m.group("a").replace(" ", "")), number(m.group("b").replace(" ", ""))
        out.setdefault("_", (min(a, b), max(a, b)))
        return " "

    text = _BARE_RANGE.sub(bare, text)
    return re.sub(r"\s+(?:and|for|with|where|on|over)\s*$", "", text.strip(" ,.;")), out


def _split_top(s: str, seps: str = ",;") -> list[str]:
    parts, depth, cur = [], 0, ""
    for ch in s:
        if ch in "([<{":
            depth += 1
        elif ch in ")]>}":
            depth -= 1
        if depth == 0 and ch in seps:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    parts.append(cur)
    return [p.strip() for p in parts if p.strip()]


def _tuple(s: str) -> list[str] | None:
    s = s.strip()
    m = re.fullmatch(r"(?:f|F|v|V)?\s*(?:\(\s*x\s*,\s*y\s*\))?\s*=?\s*[(<⟨\[](.*)[)>⟩\]]", s)
    if not m:
        m2 = re.fullmatch(r"(.+?)\s*\*?\s*i\s*([+-]\s*.+?)\s*\*?\s*j", s)  # P i + Q j
        return [m2.group(1), m2.group(2).replace(" ", "")] if m2 else None
    parts = _split_top(m.group(1), ",")
    return parts if len(parts) in (2, 3) else None


_DERIV = r"(?:{v}\s*'|{v}\s*′|d{v}\s*/\s*d[tx]|\\dot\s*\{{?{v}\}}?|{v}\s*_?dot)"


def parse(text: str) -> dict[str, Any]:
    """The plot spec for an ask: {"kind", "exprs", "ranges", ...}. Raises PlotError when it isn't a plot."""
    raw = str(text or "").strip()
    if not raw:
        raise PlotError("Tell me what to plot.")
    if len(raw) > 400:
        raise PlotError("That ask is too long to plot.")
    t = _LEAD.sub("", raw).strip().rstrip("?.!")
    t, rng = _ranges(t)
    low = t.lower()

    # slope / direction field: y' = f(x, y)
    m = re.match(r"^(?:a\s+|the\s+)?(?:slope|direction)\s+field\s*(?:for|of)?\s*(?:the\s+(?:ode|equation)\s*)?(?P<rest>.*)$", t, re.I)
    if m:
        rest = m.group("rest")
        e = re.match(r"^\s*" + _DERIV.format(v="y") + r"\s*=\s*(?P<f>.+)$", rest, re.I)
        f = (e.group("f") if e else rest).strip()
        if not f:
            raise PlotError("Give the equation, like slope field for y' = x - y.")
        return {"kind": "slope", "exprs": [f], "ranges": rng, "title": f"y' = {f}"}

    # phase portrait: x' = f, y' = g
    m = re.match(r"^(?:a\s+|the\s+)?phase\s+(?:portrait|plane|diagram)\s*(?:for|of)?\s*(?:the\s+system\s*)?(?P<rest>.*)$", t, re.I)
    sys_m = re.match(r"^\s*" + _DERIV.format(v="x") + r"\s*=\s*(?P<f>.+?)\s*(?:,|;|\band\b)\s*" + _DERIV.format(v="y") + r"\s*=\s*(?P<g>.+)$",
                     (m.group("rest") if m else t), re.I)
    if m or sys_m:
        if not sys_m:
            tup = _tuple(m.group("rest")) if m else None
            if not tup or len(tup) != 2:
                raise PlotError("Give the system, like phase portrait of x' = y, y' = -x.")
            f, g = tup
        else:
            f, g = sys_m.group("f"), sys_m.group("g")
        return {"kind": "phase", "exprs": [f.strip(), g.strip()], "ranges": rng, "title": f"x' = {f.strip()},  y' = {g.strip()}"}

    # vector field
    m = re.match(r"^(?:a\s+|the\s+)?(?:2d\s+)?vector\s+field\s*(?:for|of)?\s*(?P<rest>.+)$", t, re.I)
    if m:
        tup = _tuple(m.group("rest"))
        if not tup or len(tup) != 2:
            raise PlotError("Give the field as (P, Q), like vector field (y, -x).")
        return {"kind": "vector", "exprs": [tup[0], tup[1]], "ranges": rng, "title": f"F = ({tup[0]}, {tup[1]})"}

    # polar r = f(theta)
    m = re.match(r"^(?:the\s+)?(?:polar\s+(?:curve|graph|plot)?\s*(?:of)?\s*)?r\s*=\s*(?P<f>.+)$", t, re.I)
    if m and (re.search(r"theta|θ|\bt\b", m.group("f"), re.I) or low.startswith("polar")):
        f = re.sub(r"θ", "theta", m.group("f"))
        return {"kind": "polar", "exprs": [f], "ranges": rng, "title": f"r = {m.group('f')}"}

    # parametric x = f(t), y = g(t)
    m = re.match(r"^(?:the\s+)?(?:parametric\s+(?:curve|plot)?\s*(?:of)?\s*)?x\s*(?:\(t\))?\s*=\s*(?P<f>.+?)\s*(?:,|;|\band\b)\s*y\s*(?:\(t\))?\s*=\s*(?P<g>.+)$", t, re.I)
    if m:
        return {"kind": "parametric", "exprs": [m.group("f"), m.group("g")], "ranges": rng, "title": f"({m.group('f')}, {m.group('g')})"}
    m = re.match(r"^(?:the\s+)?parametric\s+(?:curve|plot)?\s*(?:of)?\s*(?P<rest>.+)$", t, re.I)
    if m:
        tup = _tuple(m.group("rest"))
        if tup and len(tup) == 2:
            return {"kind": "parametric", "exprs": tup, "ranges": rng, "title": f"({tup[0]}, {tup[1]})"}

    # surface / contour: z = f(x, y)
    contour = bool(re.search(r"\b(?:contour|level\s+curves?|heat\s*map)\b", low))
    surface_word = bool(re.search(r"\b(?:surface|3d|3-d)\b", low))
    body = re.sub(r"^(?:the\s+)?(?:3d\s+|3-d\s+)?(?:surface|contour\s+(?:plot|map|lines)?|level\s+curves?|heat\s*map)\s*(?:of|for)?\s*", "", t, flags=re.I)
    body = re.sub(r"\s*(?:in\s+)?3d$", "", body, flags=re.I).strip()
    zm = re.match(r"^(?:z|f\s*\(\s*x\s*,\s*y\s*\))\s*=\s*(?P<f>.+)$", body, re.I)
    if zm or surface_word or contour:
        f = (zm.group("f") if zm else body).strip()
        e = Expr(f, allowed={"x", "y"})
        return {"kind": "surface", "exprs": [f], "ranges": rng, "view": "contour" if contour else "3d",
                "title": f"z = {f}", "_vars": sorted(e.names)}

    # curves: y = f(x), several split by ; or ' and ' or top-level commas
    pieces = [p for chunk in re.split(r"\s*;\s*|\s+and\s+", body) for p in _split_top(chunk, ",")]
    exprs: list[str] = []
    for p in pieces:
        p = re.sub(r"^(?:y|f\s*\(\s*x\s*\)|g\s*\(\s*x\s*\))\s*=\s*", "", p.strip(), flags=re.I)
        if p:
            exprs.append(p)
    if not exprs:
        raise PlotError("Tell me what to plot, like plot sin(x)/x.")
    names: set[str] = set()
    for p in exprs[:6]:
        names |= Expr(p, allowed={"x", "y", "t"}).names
    if "y" in names and len(exprs) == 1:
        return {"kind": "surface", "exprs": exprs, "ranges": rng, "view": "3d", "title": f"z = {exprs[0]}"}
    if "y" in names:
        raise PlotError("Each curve should use x only.")
    var = "t" if names == {"t"} else "x"
    return {"kind": "curve", "exprs": exprs[:6], "ranges": rng, "var": var,
            "title": ",  ".join(f"y = {p}" for p in exprs[:6])}


# ---------------------------------------------------------------------------
# Sampling
# ---------------------------------------------------------------------------
def _fin(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return round(f, 6) if math.isfinite(f) else None


def _arr(v: Any, shape: tuple[int, ...]) -> np.ndarray:
    a = np.asarray(v, dtype=float)
    return np.broadcast_to(a, shape).astype(float) if a.shape != shape else a


def _robust(vals: np.ndarray, pad: float = 0.08) -> tuple[float, float]:
    v = vals[np.isfinite(vals)]
    if v.size == 0:
        return (-1.0, 1.0)
    lo, hi = np.percentile(v, 2), np.percentile(v, 98)
    full_lo, full_hi = float(v.min()), float(v.max())
    if full_hi - full_lo <= 1.5 * (hi - lo) + 1e-12:  # no wild spikes: show everything
        lo, hi = full_lo, full_hi
    if hi - lo < 1e-9:
        lo, hi = lo - 1, hi + 1
    span = hi - lo
    return (float(lo - pad * span), float(hi + pad * span))


def _xr(rng: dict[str, tuple[float, float]], v: str, default: tuple[float, float]) -> tuple[float, float]:
    return rng.get(v) or rng.get("_") or default


def _curve(spec: dict[str, Any]) -> dict[str, Any]:
    var = spec.get("var", "x")
    x0, x1 = _xr(spec["ranges"], var, (-10.0, 10.0) if var == "x" else (0.0, 10.0))
    n = 600
    xs = np.linspace(x0, x1, n)
    series, ally = [], []
    for src in spec["exprs"]:
        y = _arr(Expr(src, allowed={var})(**{var: xs}), xs.shape)
        series.append((src, y))
        ally.append(y)
    yr = spec["ranges"].get("y") or _robust(np.concatenate(ally))
    span = yr[1] - yr[0]
    out = []
    for src, y in series:
        pts: list[list[float] | None] = []
        for i in range(n):
            yi = y[i]
            if not math.isfinite(yi) or abs(yi - (yr[0] + yr[1]) / 2) > 50 * span:
                pts.append(None)
                continue
            if pts and pts[-1] is not None and abs(yi - pts[-1][1]) > 3 * span:  # asymptote: break the line
                pts.append(None)
            pts.append([_fin(xs[i]), _fin(yi)])
        out.append({"label": src, "latex": latex(src), "points": pts})
    return {"x": [x0, x1], "y": list(yr), "series": out, "xlabel": var, "ylabel": "y"}


def _param(spec: dict[str, Any]) -> dict[str, Any]:
    if spec["kind"] == "polar":
        v = "theta" if re.search(r"theta", spec["exprs"][0]) else "t"
        t0, t1 = _xr(spec["ranges"], v, (0.0, 2 * math.pi))
        ts = np.linspace(t0, t1, 800)
        r = _arr(Expr(spec["exprs"][0], allowed={v})(**{v: ts}), ts.shape)
        xs, ys = r * np.cos(ts), r * np.sin(ts)
    else:
        t0, t1 = _xr(spec["ranges"], "t", (0.0, 2 * math.pi))
        ts = np.linspace(t0, t1, 800)
        xs = _arr(Expr(spec["exprs"][0], allowed={"t"})(t=ts), ts.shape)
        ys = _arr(Expr(spec["exprs"][1], allowed={"t"})(t=ts), ts.shape)
    xr, yr = _robust(xs), _robust(ys)
    pts = [[_fin(a), _fin(b)] if math.isfinite(a) and math.isfinite(b) else None for a, b in zip(xs, ys)]
    return {"x": spec["ranges"].get("x") or list(xr), "y": spec["ranges"].get("y") or list(yr), "equal": True,
            "series": [{"label": spec["title"], "latex": "", "points": pts}], "xlabel": "x", "ylabel": "y"}


def _surface(spec: dict[str, Any]) -> dict[str, Any]:
    x0, x1 = _xr(spec["ranges"], "x", (-3.0, 3.0))
    y0, y1 = spec["ranges"].get("y") or (spec["ranges"]["x"] if "x" in spec["ranges"] else spec["ranges"].get("_") or (-3.0, 3.0))
    n = 41
    xs, ys = np.linspace(x0, x1, n), np.linspace(y0, y1, n)
    X, Y = np.meshgrid(xs, ys)
    Z = _arr(Expr(spec["exprs"][0], allowed={"x", "y"})(x=X, y=Y), X.shape)
    zr = spec["ranges"].get("z") or _robust(Z, pad=0.0)
    Zc = np.where(np.isfinite(Z) & (Z >= zr[0] - 0.5 * (zr[1] - zr[0])) & (Z <= zr[1] + 0.5 * (zr[1] - zr[0])), Z, np.nan)
    return {"x": [x0, x1], "y": [float(y0), float(y1)], "z": list(zr), "view": spec.get("view", "3d"),
            "grid": {"xs": [_fin(v) for v in xs], "ys": [_fin(v) for v in ys], "z": [[_fin(v) for v in row] for row in Zc]},
            "xlabel": "x", "ylabel": "y", "zlabel": "z"}


def _field(f: Expr, g: Expr | None, x0: float, x1: float, y0: float, y1: float, n: int) -> tuple[np.ndarray, ...]:
    xs, ys = np.linspace(x0, x1, n), np.linspace(y0, y1, n)
    X, Y = np.meshgrid(xs, ys)
    if g is None:  # slope field: direction (1, f)
        U, V = np.ones_like(X), _arr(f(x=X, y=Y), X.shape)
    else:
        U, V = _arr(f(x=X, y=Y), X.shape), _arr(g(x=X, y=Y), X.shape)
    return X, Y, U, V


def _rk4(fx: Callable[[float, float], tuple[float, float]], x: float, y: float, h: float, steps: int,
         box: tuple[float, float, float, float]) -> list[list[float]]:
    bx0, bx1, by0, by1 = box
    wx, wy = bx1 - bx0, by1 - by0
    pts = [[x, y]]
    for _ in range(steps):
        k1 = fx(x, y)
        k2 = fx(x + h / 2 * k1[0], y + h / 2 * k1[1])
        k3 = fx(x + h / 2 * k2[0], y + h / 2 * k2[1])
        k4 = fx(x + h * k3[0], y + h * k3[1])
        x += h / 6 * (k1[0] + 2 * k2[0] + 2 * k3[0] + k4[0])
        y += h / 6 * (k1[1] + 2 * k2[1] + 2 * k3[1] + k4[1])
        if not (math.isfinite(x) and math.isfinite(y)) or not (bx0 - wx < x < bx1 + wx and by0 - wy < y < by1 + wy):
            break
        pts.append([x, y])
    return pts


def _traj(spec: dict[str, Any], f: Expr, g: Expr | None, box: tuple[float, float, float, float],
          seeds: list[tuple[float, float]]) -> list[list[list[float] | None]]:
    x0, x1, y0, y1 = box
    if g is None:
        def fx(a: float, b: float) -> tuple[float, float]:
            with np.errstate(all="ignore"):
                return 1.0, float(f(x=a, y=b))
        h, steps = (x1 - x0) / 300, 300
    else:
        def fx(a: float, b: float) -> tuple[float, float]:
            with np.errstate(all="ignore"):
                return float(f(x=a, y=b)), float(g(x=a, y=b))
        scale = max(x1 - x0, y1 - y0)
        h, steps = 0.01 * scale / max(1.0, scale / 4), 1200
    out = []
    for sx, sy in seeds[:24]:
        back = _rk4(fx, sx, sy, -h, steps, box)
        fwd = _rk4(fx, sx, sy, h, steps, box)
        line = back[::-1] + fwd[1:]
        if len(line) > 1:
            stride = max(1, len(line) // 160)
            out.append([[_fin(a), _fin(b)] for a, b in line[::stride]])
    return out


def _vec(spec: dict[str, Any], seeds: list[tuple[float, float]] | None = None) -> dict[str, Any]:
    kind = spec["kind"]
    default = (-3.0, 3.0) if kind != "slope" else (-4.0, 4.0)
    x0, x1 = _xr(spec["ranges"], "x", default)
    y0, y1 = spec["ranges"].get("y") or (spec["ranges"]["x"] if "x" in spec["ranges"] else spec["ranges"].get("_") or default)
    f = Expr(spec["exprs"][0], allowed={"x", "y", "t"} if kind == "slope" else {"x", "y"})
    if kind == "slope" and "t" in f.names:  # y' = f(t, y): the horizontal axis is t
        f = Expr(re.sub(r"\bt\b", "x", spec["exprs"][0]), allowed={"x", "y"})
    g = Expr(spec["exprs"][1], allowed={"x", "y"}) if kind != "slope" else None
    n = 21 if kind == "slope" else 17
    X, Y, U, V = _field(f, g, x0, x1, y0, y1, n)
    cw, ch = (x1 - x0) / (n - 1), (y1 - y0) / (n - 1)
    un, vn = U / (x1 - x0), V / (y1 - y0)  # direction in screen-ish units
    mag = np.hypot(un, vn)
    with np.errstate(all="ignore"):
        dx, dy = np.where(mag > 0, un / mag, 0), np.where(mag > 0, vn / mag, 0)
    out: dict[str, Any] = {"x": [x0, x1], "y": [float(y0), float(y1)], "xlabel": "t" if kind == "slope" and spec["exprs"][0] != f.src else "x", "ylabel": "y"}
    if kind == "slope":
        segs = []
        for j in range(n):
            for i in range(n):
                if not (math.isfinite(dx[j, i]) and math.isfinite(dy[j, i])):
                    continue
                hx, hy = 0.38 * dx[j, i] * cw, 0.38 * dy[j, i] * ch
                segs.append([_fin(X[j, i] - hx), _fin(Y[j, i] - hy), _fin(X[j, i] + hx), _fin(Y[j, i] + hy)])
        out["segments"] = segs
        sd = seeds or [(0.0, y0 + (y1 - y0) * k / 6) for k in range(1, 6)]
    else:
        true_mag = np.hypot(U, V)
        finite = true_mag[np.isfinite(true_mag)]
        top = float(finite.max()) if finite.size else 1.0
        arrows = []
        for j in range(n):
            for i in range(n):
                if not (math.isfinite(dx[j, i]) and math.isfinite(dy[j, i])) or not math.isfinite(true_mag[j, i]):
                    continue
                rel = float(true_mag[j, i] / top) if top > 0 else 0.0
                length = 0.42 if kind == "phase" else 0.15 + 0.7 * rel
                arrows.append([_fin(X[j, i]), _fin(Y[j, i]), _fin(dx[j, i] * cw * length), _fin(dy[j, i] * ch * length), round(rel, 3)])
        out["arrows"] = arrows
        sd = seeds or ([] if kind == "vector" else
                       [(x0 + (x1 - x0) * a, y0 + (y1 - y0) * b) for a, b in
                        ((0.5, 0.65), (0.5, 0.8), (0.5, 0.95), (0.65, 0.5), (0.8, 0.5), (0.2, 0.3), (0.3, 0.2), (0.75, 0.75), (0.25, 0.75), (0.75, 0.25))])
    out["trajectories"] = _traj(spec, f, g, (x0, x1, float(y0), float(y1)), list(sd)) if sd else []
    return out


_LAST: dict[str, Any] = {}
_LOCK = threading.Lock()


def plot(text: str, seeds: list[Any] | None = None) -> dict[str, Any]:
    """Sampled plot data for an ask, or {"ok": False, "error"}. Never raises."""
    try:
        spec = parse(text)
        kind = spec["kind"]
        sd = None
        if seeds:
            sd = [(float(a), float(b)) for a, b in seeds[:24] if math.isfinite(float(a)) and math.isfinite(float(b))]
        if kind == "curve":
            data = _curve(spec)
        elif kind in ("parametric", "polar"):
            data = _param(spec)
        elif kind == "surface":
            data = _surface(spec)
        else:
            data = _vec(spec, sd)
    except PlotError as exc:
        return {"ok": False, "error": str(exc)}
    except (ValueError, TypeError, ZeroDivisionError, OverflowError, KeyError, IndexError, RecursionError, MemoryError) as exc:
        return {"ok": False, "error": f"I couldn't plot that ({type(exc).__name__})."}
    words = {"curve": "Curve", "parametric": "Parametric curve", "polar": "Polar curve", "surface": "Surface",
             "slope": "Slope field", "vector": "Vector field", "phase": "Phase portrait"}
    if kind == "curve" and len(data.get("series") or []) > 1:
        words["curve"] = "Curves"
    if kind == "surface" and data.get("view") == "contour":
        words["surface"] = "Contour map"
    res = {"ok": True, "kind": kind, "title": spec["title"], "latex": latex(spec["title"]), "ask": str(text)[:300],
           "text": f"{words[kind]}: {spec['title']}.", **data}
    with _LOCK:
        _LAST.clear()
        _LAST.update(res)
    return res


def last() -> dict[str, Any]:
    with _LOCK:
        return dict(_LAST) if _LAST else {"ok": False, "error": "Nothing plotted yet."}


def from_math(math_dict: dict[str, Any] | None, text: str = "") -> dict[str, Any]:
    """'Graph it' on a steps card: plot what the problem is about."""
    m = math_dict if isinstance(math_dict, dict) else {}
    t = str(text or "").strip()
    kind = str(m.get("kind") or "").lower()
    ode = re.search(r"\by\s*'\s*=\s*(.+)$|\bdy\s*/\s*dx\s*=\s*(.+)$", t, re.I)
    if ode and "''" not in t:
        return plot("slope field for y' = " + (ode.group(1) or ode.group(2)))
    tries: list[str] = []
    if t:
        tries.append(t)
        inner = re.sub(r"^(?:what(?:'s|\s+is)\s+|find\s+|compute\s+|calculate\s+)?(?:the\s+)?(?:integral|antiderivative|derivative|limit)\s+of\s+", "", t, flags=re.I)
        inner = re.sub(r"\s+(?:with\s+respect\s+to|wrt|dx|from|as)\b.*$", "", inner, flags=re.I)
        inner = re.sub(r"^(?:integrate|differentiate|d/dx)\s+", "", inner, flags=re.I)
        tries.append(inner)
    ans = str(m.get("answer_text") or "")
    if ans and "ode" not in kind:
        tries.append(re.sub(r"\s*\+\s*C\b", "", re.sub(r"^.*?=\s*", "", ans)))
    err = "I couldn't find something to graph in that problem."
    for q in tries:
        r = plot(q)
        if r.get("ok"):
            return r
        err = r.get("error") or err
    return {"ok": False, "error": err}


def api(body: dict[str, Any]) -> dict[str, Any]:
    """POST /api/math/plot {"text", "seeds"?, "math"?}."""
    body = body if isinstance(body, dict) else {}
    if isinstance(body.get("math"), dict):
        return from_math(body["math"], str(body.get("text") or ""))
    seeds = body.get("seeds")
    if seeds is not None and not (isinstance(seeds, list) and all(isinstance(s, (list, tuple)) and len(s) == 2 for s in seeds)):
        return {"ok": False, "error": "seeds should be a list of [x, y] points."}
    return plot(str(body.get("text") or ""), seeds=seeds)


# chat phrases that are plot asks (used by atelier_chatroute's df-view block)
ASK_RX = (
    r"^(?:(?:can|could|would)\s+you\s+|please\s+)?(?:graph|plot|sketch|draw|visuali[sz]e)\s+(?!(?:my|the|a|an|this|that|some)\s+(?:essay|story|plan|route|outline|plot\b|course|schedule|day|week))(?=.*(?:[=^()*/+\-\d]|\b[xyzt]\b|\b(?:sin|cos|tan|exp|log|ln|sqrt|surface|field|portrait|contour)\b)).+"
    r"|^(?:(?:show\s+me|give\s+me|make)\s+)?(?:a\s+|the\s+)?(?:slope|direction|vector)\s+field\s+(?:for|of)?\s*.+"
    r"|^(?:(?:show\s+me|give\s+me|make|draw)\s+)?(?:a\s+|the\s+)?phase\s+(?:portrait|plane|diagram)\s+(?:for|of)?\s*.+"
)
