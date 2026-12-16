"""df-view: Graph it (parser, safe evaluator, sampler), chat routing, math rendering rules and LaTeX read aloud."""

import json
import math
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np

import atelier_plot as P

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "static" / "atelier_mathview.js"
NODE = shutil.which("node")


class SafeExprTest(unittest.TestCase):
    def test_rejects_code(self):
        for bad in ("__import__('os')", "__import__", "x.real", "os.system('ls')", "(lambda: 1)()", "[1, 2]", "'a'",
                    "x if x else 1", "globals()", "open('f')", "x[0]", "1; 2", "sin(x=1)", "exp(x, y, x)", "eval('1')",
                    "x.__class__", "{1}", "a", "().__class__", "x @ x", "x // 2", "x ** y ** __builtins__"):
            with self.subTest(bad=bad), self.assertRaises(P.PlotError):
                P.Expr(bad)

    def test_rejects_deep_and_long(self):
        with self.assertRaises(P.PlotError):
            P.Expr("-" * 60 + "x")
        with self.assertRaises(P.PlotError):
            P.Expr("x+" * 200 + "x")

    def test_implicit_products_and_functions(self):
        e = P.Expr("2x sin x")
        self.assertAlmostEqual(float(e(x=1.0)), 2 * math.sin(1.0))
        self.assertAlmostEqual(float(P.Expr("xy")(x=2.0, y=3.0)), 6.0)
        self.assertAlmostEqual(float(P.Expr("3(x+1)^2")(x=1.0)), 12.0)
        self.assertAlmostEqual(float(P.Expr("|x| + ln(e)")(x=-2.0)), 3.0)
        self.assertAlmostEqual(float(P.Expr("e^(-x^2)")(x=0.0)), 1.0)
        self.assertAlmostEqual(float(P.Expr("sin^2(x)")(x=0.5)), math.sin(0.5) ** 2)
        self.assertEqual(P.Expr("x^2 - y^2").names, {"x", "y"})
        self.assertAlmostEqual(P.number("2pi"), 2 * math.pi)
        with self.assertRaises(P.PlotError):
            P.number("x")

    def test_variables_limited(self):
        with self.assertRaises(P.PlotError):
            P.Expr("x + y", allowed={"x"})

    def test_huge_powers_dont_hang(self):
        v = P.Expr("x^x^x^x^x")(x=np.array([3.0]))
        self.assertTrue(np.all(np.isinf(v) | np.isfinite(v)))


class ParseTest(unittest.TestCase):
    def kind(self, q):
        return P.parse(q)["kind"]

    def test_the_six_asks(self):
        self.assertEqual(self.kind("graph z = x^2 - y^2"), "surface")
        self.assertEqual(self.kind("plot sin(x)/x"), "curve")
        s = P.parse("slope field for y' = x - y")
        self.assertEqual((s["kind"], s["exprs"]), ("slope", ["x - y"]))
        s = P.parse("phase portrait of x' = y, y' = -x")
        self.assertEqual((s["kind"], s["exprs"]), ("phase", ["y", "-x"]))
        s = P.parse("vector field (y, -x)")
        self.assertEqual((s["kind"], s["exprs"]), ("vector", ["y", "-x"]))
        s = P.parse("plot the surface x^2 + y^2 for x,y in -2..2")
        self.assertEqual((s["kind"], s["exprs"][0].strip(), s["ranges"]["x"], s["ranges"]["y"]), ("surface", "x^2 + y^2", (-2.0, 2.0), (-2.0, 2.0)))

    def test_more_forms(self):
        self.assertEqual(self.kind("contour plot of x^2 + y^2"), "surface")
        self.assertEqual(P.parse("contour plot of x^2 + y^2")["view"], "contour")
        self.assertEqual(self.kind("plot x = cos(t), y = sin(2t)"), "parametric")
        self.assertEqual(self.kind("graph r = 1 + cos(theta)"), "polar")
        self.assertEqual(self.kind("direction field for dy/dx = x*y"), "slope")
        self.assertEqual(P.parse("vector field F = <x, y>")["exprs"], ["x", "y"])
        s = P.parse("plot sin x and cos x for x from -pi to pi")
        self.assertEqual((s["kind"], len(s["exprs"])), ("curve", 2))
        self.assertAlmostEqual(s["ranges"]["x"][1], math.pi)
        self.assertEqual(P.parse("plot x^2 on [-2, 2]")["ranges"]["_"], (-2.0, 2.0))
        # a minus sign is not a range
        self.assertEqual(P.parse("plot y = 2 - 3x")["ranges"], {})

    def test_not_a_plot(self):
        for q in ("plot 2 hours of study", "graph", "vector field", "plot __import__('os').system('x')"):
            with self.subTest(q=q), self.assertRaises(P.PlotError):
                P.parse(q)


class SampleTest(unittest.TestCase):
    def test_curve(self):
        r = P.plot("plot sin(x)/x")
        self.assertTrue(r["ok"])
        pts = r["series"][0]["points"]
        self.assertGreaterEqual(len(pts), 600)
        good = [p for p in pts if p]
        self.assertTrue(all(abs(y - (math.sin(x) / x)) < 1e-3 for x, y in good))
        self.assertLess(r["y"][0], -0.2)
        self.assertGreater(r["y"][1], 1.0)
        json.dumps(r)  # plain JSON

    def test_asymptotes_break(self):
        r = P.plot("plot tan(x)")
        self.assertIn(None, r["series"][0]["points"])

    def test_surface(self):
        r = P.plot("plot the surface x^2 + y^2 for x,y in -2..2")
        g = r["grid"]
        self.assertEqual((len(g["xs"]), len(g["ys"]), len(g["z"]), len(g["z"][0])), (41, 41, 41, 41))
        self.assertEqual((r["x"], r["y"]), ([-2.0, 2.0], [-2.0, 2.0]))
        self.assertAlmostEqual(g["z"][0][0], 8.0)
        self.assertAlmostEqual(g["z"][20][20], 0.0)

    def test_slope_field(self):
        r = P.plot("slope field for y' = x - y")
        self.assertEqual(len(r["segments"]), 21 * 21)
        x1, y1, x2, y2 = r["segments"][0]
        m = (y2 - y1) / (x2 - x1)
        xc, yc = (x1 + x2) / 2, (y1 + y2) / 2
        self.assertAlmostEqual(m, xc - yc, places=2)
        self.assertTrue(r["trajectories"])
        seeded = P.api({"text": "slope field for y' = x - y", "seeds": [[0, 1]]})
        self.assertEqual(len(seeded["trajectories"]), 1)

    def test_phase_rk4_circle(self):
        r = P.plot("phase portrait of x' = y, y' = -x")
        self.assertTrue(r["arrows"])
        for tr in r["trajectories"]:
            radii = [math.hypot(a, b) for a, b in tr]
            self.assertLess(max(radii) - min(radii), 0.02 * max(radii) + 1e-3)

    def test_vector_field(self):
        r = P.plot("vector field (y, -x)")
        self.assertEqual(len(r["arrows"]), 17 * 17)
        x, y, u, v, m = r["arrows"][-1]
        self.assertAlmostEqual(u * x + v * y, 0, places=6)  # (y, -x) is perpendicular to (x, y)
        self.assertEqual(r["trajectories"], [])

    def test_errors_and_api(self):
        self.assertFalse(P.plot("plot 2 hours")["ok"])
        self.assertFalse(P.api({"text": "plot x", "seeds": "nope"})["ok"])
        r = P.api({"text": "solve y' = x - y", "math": {"kind": "ode", "answer_text": "y = x - 1 + C e^{-x}"}})
        self.assertEqual(r["kind"], "slope")
        r = P.api({"text": "integral of x^2 sin(x)", "math": {"kind": "integral", "answer_text": "-x^2 cos(x)"}})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["kind"], "curve")
        self.assertEqual(P.last()["kind"], "curve")


class ChatRouteTest(unittest.TestCase):
    def test_route_table(self):
        import atelier_chatroute as R

        self.assertEqual(R.SKILLS[0][0], "plot")
        rx = R.SKILLS[0][1]
        for q in ("graph z = x^2 - y^2", "plot sin(x)/x", "slope field for y' = x - y", "phase portrait of x' = y, y' = -x",
                  "vector field (y, -x)", "plot the surface x^2 + y^2 for x,y in -2..2", "Plot sin(x)/x?"):
            self.assertTrue(rx.match(q), q)
        for q in ("plot my essay outline", "draw a picture of a cat", "graph the data", "what is the plot of hamlet"):
            self.assertFalse(rx.match(q), q)

    def test_skill_reply_carries_plot(self):
        import atelier_chatroute as R

        out = R.sk_plot(None, "plot sin(x)/x", "plot sin(x)/x", None)
        self.assertEqual(out["skill"], "plot")
        self.assertTrue(out["reply"].startswith("Curve: y = sin(x)/x."))
        ua = out["ui_actions"][0]
        self.assertEqual((ua["type"], ua["plot"]["kind"]), ("plot", "curve"))
        self.assertNotIn("$", out["speak"])


class VendorTest(unittest.TestCase):
    def test_katex_files(self):
        k = ROOT / "static" / "vendor" / "katex"
        for f in ("katex.min.js", "katex.min.css", "contrib/auto-render.min.js", "LICENSE", "README.txt"):
            self.assertTrue((k / f).is_file(), f)
        self.assertTrue(list((k / "fonts").glob("KaTeX_*.woff2")))
        self.assertIn("MIT", (k / "LICENSE").read_text(encoding="utf-8"))
        self.assertRegex((k / "README.txt").read_text(encoding="utf-8"), r"0\.\d+\.\d+")

    def test_http_routes(self):
        import threading
        import urllib.error
        import urllib.request
        from http.server import ThreadingHTTPServer

        import server

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.PaperDBHandler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        try:
            for path, ctype in (("/atelier_mathview.js", "javascript"), ("/vendor/katex/katex.min.js", "javascript"),
                                ("/vendor/katex/katex.min.css", "text/css"), ("/vendor/katex/fonts/KaTeX_Main-Regular.woff2", "font/woff2")):
                with op.open(base + path, timeout=5) as r:
                    self.assertIn(ctype, r.headers.get("Content-Type"), path)
            for bad in ("/vendor/katex/../../server.py", "/vendor/katex/katex.js", "/vendor/katex/fonts/x.ttf"):
                with self.assertRaises(urllib.error.HTTPError):
                    op.open(base + bad, timeout=5)
            req = urllib.request.Request(base + "/api/math/plot", data=json.dumps({"text": "vector field (y, -x)"}).encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
            with op.open(req, timeout=10) as r:
                d = json.loads(r.read())
            self.assertEqual(d["kind"], "vector")
            with op.open(base + "/api/math/plot/last", timeout=5) as r:
                self.assertEqual(json.loads(r.read())["kind"], "vector")
        finally:
            httpd.shutdown()
            httpd.server_close()


JS_TEST = r"""
const assert = require("assert");
const M = require(process.argv[2]);
const maths = t => M.find(t).filter(x => x.type === "math").map(x => x.tex);
assert.deepStrictEqual(maths("$5 and $10"), []);
assert.deepStrictEqual(maths("It costs $5, maybe $6."), []);
assert.deepStrictEqual(maths("between $3 and $4$"), []);
assert.deepStrictEqual(maths("$ x $"), []);
assert.deepStrictEqual(maths("$x$5"), []);
assert.deepStrictEqual(maths("Area is $\\pi r^2$, price $3.50"), ["\\pi r^2"]);
assert.deepStrictEqual(maths("price $3.50 vs $x$"), ["x"]);
assert.deepStrictEqual(maths("a \\$5 b $y$"), ["y"]);
assert.deepStrictEqual(maths("`$x$` stays code"), []);
assert.deepStrictEqual(M.find("$$\\int_0^1 x\\,dx$$").map(x => [x.tex, x.display]), [["\\int_0^1 x\\,dx", true]]);
assert.deepStrictEqual(maths("\\(a+b\\) and \\[c^2\\]"), ["a+b", "c^2"]);
assert.strictEqual(M.words("\\frac{a}{b}"), "a over b");
assert.strictEqual(M.words("x^2"), "x squared");
assert.strictEqual(M.words("\\int"), "the integral of");
assert.strictEqual(M.words("\\int_0^1 x^2 \\, dx"), "the integral from 0 to 1 of x squared d x");
assert.strictEqual(M.words("\\frac{dy}{dx} = x - y"), "d y by d x equals x minus y");
assert.strictEqual(M.words("\\lim_{x \\to 0} \\frac{\\sin x}{x}"), "the limit as x approaches 0 of sine x over x");
assert.strictEqual(M.words("\\sqrt{x}"), "the square root of x");
assert.strictEqual(M.speakable("So $x^2$ costs $5 and $10."), "So x squared costs $5 and $10.");
assert.strictEqual(M.speakable("Answer: \\(e^{-x^2}\\)."), "Answer: e to the minus x squared.");
assert.ok(!/[\\{}^$]/.test(M.speakable("cut mid formula $\\frac{1}{2} + x^2")));
assert.strictEqual(M.md(s => "<p>" + s + "</p>", "no math $5"), "<p>no math $5</p>");
assert.ok(/class="am-tex/.test(M.md(s => "<p>" + s + "</p>", "see $a*b*c$")));
assert.ok(!/<em>/.test(M.md(s => s.replace(/\*([^*]+)\*/g, "<em>$1</em>"), "see $a*b*c$")));
console.log("ok");
"""


@unittest.skipUnless(NODE, "node not installed")
class JsTest(unittest.TestCase):
    def test_js_rules(self):
        with tempfile.TemporaryDirectory() as d:
            t = Path(d) / "t.js"
            t.write_text(JS_TEST, encoding="utf-8")
            r = subprocess.run([NODE, str(t), str(JS)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertIn("ok", r.stdout)

    def test_js_syntax(self):
        r = subprocess.run([NODE, "--check", str(JS)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_inline_hooks_present(self):
        idx = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        orb = (ROOT / "static" / "orb.html").read_text(encoding="utf-8")
        for page in (idx, orb):
            for needle in (r'src="/atelier_mathview\.js"', r"AtelierMath\.speakable", r"AtelierMath\??\.chatDone", r"AtelierMath\.md\("):
                self.assertTrue(re.search(needle, page), needle)
        self.assertTrue('h === "#plot"' in idx)


if __name__ == "__main__":
    unittest.main()
