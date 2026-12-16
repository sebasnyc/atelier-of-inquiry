"""df-math: show the steps (SymPy step trees), the hint ladder and the mistake journal (+ Mistakes deck with FSRS)."""

import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import atelier_commands as C
import atelier_companion as ac
import atelier_mathcheck as M
import atelier_mistakes as MK
import atelier_presence as P
import atelier_steps as S
import atelier_study as study
import atelier_tutor as T
import db
import jarvis_engine as je


def titles(res):
    return [s["title"] for s in res["steps"]]


@unittest.skipUnless(M.available(), "SymPy not installed")
class TestSteps(unittest.TestCase):
    def solve(self, text, kind, method_part="", answer_part="", checked=True):
        r = S.solve(text)
        self.assertTrue(r["ok"], f"{text}: {r.get('why')}")
        self.assertEqual(r["kind"], kind, text)
        if method_part:
            self.assertIn(method_part, r["method"], text)
        if answer_part:
            self.assertIn(answer_part, r["answer_text"], text)
        if checked:
            self.assertTrue(r["check"], text)
        self.assertTrue(r["steps"], text)
        for s in r["steps"]:
            self.assertEqual(set(s), {"title", "latex", "why"}, text)
            self.assertTrue(all(isinstance(v, str) and v for v in s.values()), text)
        self.assertTrue(r["answer_latex"])
        return r

    # --- integrals
    def test_integration_by_parts(self):
        r = self.solve("integrate x^2 sin(x)", "integral", "integration by parts", "-x^2 cos(x) + 2x sin(x) + 2cos(x) + C")
        self.assertEqual(titles(r).count("Integration by parts"), 2)
        self.assertIn("differentiating", r["check"])

    def test_u_substitution(self):
        r = self.solve("integrate 2x cos(x^2)", "integral", "substitution", "sin(x^2) + C")
        self.assertIn("Substitute", titles(r))
        self.assertIn("Substitute back", titles(r))
        self.assertIn(r"u = x^{2}", next(s["latex"] for s in r["steps"] if s["title"] == "Substitute"))

    def test_partial_fractions(self):
        r = self.solve("integrate (3x+1)/((x-1)(x+2))", "integral", "partial fractions")
        self.assertEqual(titles(r)[0], "Partial fractions")

    def test_trig_identity(self):
        r = self.solve("integrate sin(x)^2", "integral", "trig identity", "x/2 - sin(2x)/4")
        self.assertEqual(titles(r)[0], "Trig identity")

    def test_definite_integral(self):
        r = self.solve("integral of x e^x from 0 to 1", "integral", "integration by parts", "= 1")
        self.assertEqual(titles(r)[-1], "Evaluate at the limits")

    def test_no_method_is_said_plainly(self):
        r = S.solve("integrate x^x")
        self.assertFalse(r["ok"])
        self.assertIn("no step-by-step method", r["why"])
        self.assertEqual(r["steps"], [])

    # --- derivatives
    def test_chain_rule(self):
        r = self.solve("derivative of sin(x^2)", "derivative", "chain rule", "2x cos(x^2)")
        self.assertIn("Chain rule", titles(r))

    def test_product_and_quotient_rules(self):
        self.assertIn("Product rule", titles(self.solve("derivative of x^2 e^x", "derivative", "product rule")))
        r = self.solve("differentiate (x^2+1)/(x-3)", "derivative", "quotient rule", "(x^2 - 6x - 1)/(x - 3)^2")
        self.assertIn("Quotient rule", titles(r))

    # --- ODEs
    def test_constant_coefficient_homogeneous(self):
        r = self.solve("y'' + 4y = 0", "ode", "characteristic equation", "C1 sin(2x) + C2 cos(2x)")
        self.assertEqual(titles(r)[:3], ["Characteristic equation", "Roots", "Homogeneous solution"])
        self.assertIn("r^{2} + 4 = 0", r["steps"][0]["latex"])
        self.assertEqual(r["check"], "verified by substituting back")
        self.assertNotIn("yx", r["problem_latex"])

    def test_first_order_linear_integrating_factor(self):
        r = self.solve("solve y' + 2y = e^x", "ode", "integrating factor", "C1 e^(-2x) + e^x/3")
        self.assertIn("Integrating factor", titles(r))
        self.assertIn("e^{2 x}", next(s["latex"] for s in r["steps"] if s["title"] == "Integrating factor"))

    def test_separable(self):
        r = self.solve("solve y' = xy", "ode", "separation of variables", "C1 e^(x^2/2)")
        self.assertEqual(titles(r)[0], "Separate the variables")

    def test_initial_value_problem(self):
        r = self.solve("solve y'' - 3y' + 2y = 0, y(0)=1, y'(0)=0", "ode", "characteristic equation", "2e^x")
        self.assertIn("Use the initial conditions", titles(r))
        self.assertIn("C_{1} = 2", next(s["latex"] for s in r["steps"] if s["title"] == "Use the initial conditions"))

    def test_undetermined_coefficients(self):
        r = self.solve("solve y''-3y'+2y = x", "ode", "undetermined coefficients", "x/2 + 3/4")
        self.assertIn("Match coefficients", titles(r))

    # --- linear algebra
    def test_rref_3x3_row_operations(self):
        r = self.solve("rref of [[1,2,3],[4,5,6],[7,8,10]]", "rref", "row reduction", "[[1, 0, 0], [0, 1, 0], [0, 0, 1]]")
        ops = [s for s in r["steps"] if s["title"] in ("Swap rows", "Scale a row", "Eliminate")]
        self.assertGreaterEqual(len(ops), 6)
        self.assertIn(r"R_{2} \to R_{2} - 4R_{1}", ops[0]["latex"])
        self.assertIn(r"\begin{matrix}", ops[0]["latex"])  # the matrix after each operation

    def test_eigen_2x2(self):
        r = self.solve("eigenvalues of [[2,1],[1,2]]", "eigen", "characteristic polynomial", "λ = 3, vector [1, 1]")
        self.assertIn(r"\lambda^{2} - 4 \lambda + 3", r["steps"][0]["latex"])
        self.assertEqual(r["check"], "verified by checking A v = λ v")

    def test_determinant_and_inverse(self):
        self.solve("determinant of [[1,2,3],[0,1,4],[5,6,0]]", "det", "cofactor expansion", "Determinant: 1")
        self.solve("inverse of [[1,2],[3,4]]", "inverse", "", "3/2")

    # --- Calc III
    def test_gradient(self):
        r = self.solve("gradient of x^2 y + sin(z)", "gradient", "partial derivatives", "⟨2x y, x^2, cos(z)⟩", checked=False)
        self.assertEqual(titles(r)[:3], ["∂f/∂x", "∂f/∂y", "∂f/∂z"])
        self.assertIn("⟨2, 4⟩", self.solve("gradient of x^2+y^2 at (1,2)", "gradient", checked=False)["answer_text"])

    def test_partial(self):
        self.solve("f_xy of x^2 y^3", "partial", answer_part="6x y^2", checked=False)

    def test_double_integral_iterated(self):
        r = self.solve("double integral of x y dy dx, y from 0 to x, x from 0 to 1", "multiple", "double", "1/8")
        self.assertEqual(titles(r), ["Integrate in y", "Integrate in x"])
        r = self.solve("double integral of x*y, x from 0 to 1, y from 0 to 2", "multiple", answer_part="1")
        self.assertEqual(r["check"], "verified by integrating in the other order")

    def test_lagrange(self):
        r = self.solve("maximize x*y subject to x + y = 10", "lagrange", "Lagrange", "max 25 at (5, 5)")
        self.assertEqual(titles(r)[0], "Set up")
        r = self.solve("maximize x+y subject to x^2+y^2=1", "lagrange", answer_part="max sqrt(2)")

    def test_equation(self):
        self.solve("solve x^2 - 5x + 6 = 0", "equation", "factoring", "x = 2 or x = 3")

    # --- text and shape
    def test_reply_text_uses_dollar_math(self):
        r = S.solve("integrate x e^x")
        t = S.to_text(r)
        self.assertTrue(t.startswith("∫ x e^x dx = x e^x - e^x + C."))
        self.assertIn("\n---\n", t)
        self.assertIn("$$", t)
        self.assertIn("Checked: verified by differentiating the answer back.", t)
        pub = S.public(r)
        self.assertFalse([k for k in pub if k.startswith("_")])
        self.assertEqual({"kind", "answer_text", "answer_latex", "steps", "check"} - set(pub), set())

    def test_without_sympy(self):
        with mock.patch.object(M, "available", lambda: False):
            r = S.solve("integrate x^2")
            self.assertFalse(r["ok"])
            self.assertIn("SymPy", r["why"])
            self.assertIn("SymPy", T.show_steps("integrate x^2")["reply"])


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        path = self.d / "t.sqlite"
        db.init_db(path)
        self.conn = db.get_connection(path)
        for p in (mock.patch.object(ac, "_brain_online", lambda: False), mock.patch.object(je, "VAULT_DIR", self.d / "vault"),
                  mock.patch.object(P, "PATH", self.d / "presence.json"), mock.patch.object(C, "_events", lambda now: None)):
            p.start()
            self.addCleanup(p.stop)
        T._MEM.clear()
        T._LAST.clear()
        T.set_session("t1")
        self.addCleanup(self.conn.close)
        self.addCleanup(self.tmp.cleanup)

    def say(self, text):
        return ac.route(self.conn, text)


@unittest.skipUnless(M.available(), "SymPy not installed")
class TestChat(Base):
    def test_steps_route_and_math_field(self):
        for t in ("show me the steps for integrate x^2 sin(x)", "how do I solve y'' + 4y = 0", "solve y' + 2y = e^x step by step",
                  "walk me through the integral of 1/(x^2-1)", "step by step: eigenvalues of [[2,1],[1,2]]"):
            r = self.say(t)
            self.assertEqual(r["skill"], "math_steps", t)
            self.assertEqual(r["math"]["mode"], "steps", t)
            self.assertTrue(r["math"]["steps"], t)
            self.assertIn("$$", r["reply"], t)

    def test_words_are_not_maths(self):
        r = self.say("how do I solve this problem")
        self.assertTrue(r is None or r["skill"] != "math_steps")

    def test_plain_math_stays_one_line_then_show_steps(self):
        r = self.say("integrate x e^x")
        self.assertEqual(r["skill"], "math")
        self.assertNotIn("$$", r["reply"])
        self.assertIsNone(r.get("math"))
        r = self.say("show me the steps")
        self.assertEqual(r["skill"], "math_steps")
        self.assertEqual(r["math"]["kind"], "integral")

    def test_stream_events_carry_math(self):
        evs = list(ac.stream_turn(self.conn, None, "show me the steps for derivative of sin(x^2)"))
        meta = next(p for e, p in evs if e == "meta")
        done = next(p for e, p in evs if e == "done")
        self.assertEqual(meta["math"]["kind"], "derivative")
        self.assertEqual(done["math"]["steps"], meta["math"]["steps"])
        self.assertIn("$$", done["reply"])
        evs = list(ac.stream_turn(self.conn, None, "integrate x^2"))
        self.assertNotIn("math", next(p for e, p in evs if e == "done"))

    def test_split_fragments_are_not_commands(self):
        self.assertIsNone(ac.skill_matches("1]"))
        self.assertIsNone(ac.skill_matches("[2"))
        self.assertEqual(self.say("eigenvalues of [[2,1],[1,2]]")["skill"], "math")


@unittest.skipUnless(M.available(), "SymPy not installed")
class TestHintLadder(Base):
    def test_ladder_flow(self):
        r = self.say("give me a hint on integrate x e^x")
        self.assertEqual(r["skill"], "math_hint")
        self.assertIn("Hint 1 of 3", r["reply"])
        self.assertIn("integration by parts", r["reply"])
        self.assertNotIn("x e^x - e^x", r["reply"])
        self.assertEqual(r["math"]["mode"], "hint")
        self.assertEqual(r["math"]["hint"], {"level": 1, "of": 3})
        self.assertEqual(r["math"]["steps"], [])
        self.assertEqual(r["math"]["answer_latex"], "")
        r = self.say("next hint")
        self.assertIn("Hint 2 of 3", r["reply"])
        self.assertEqual(len(r["math"]["steps"]), 1)
        r = self.say("another hint")
        self.assertIn("Hint 3 of 3", r["reply"])
        r = self.say("next hint")
        self.assertIn("every hint short of the answer", r["reply"])
        r = self.say("show answer")
        self.assertIn("x e^x - e^x + C", r["reply"])
        self.assertEqual(r["math"]["mode"], "steps")
        self.assertIn("No problem open", self.say("next hint")["reply"])

    def test_typed_steps_are_checked(self):
        self.say("tutor me through derivative of sin(x^2)")
        r = self.say("I got cos(x^2)")
        self.assertIn("Not right", r["reply"])
        self.assertIn("chain rule missing", r["reply"])
        ms = MK.listing(self.conn)
        self.assertEqual(len(ms), 1)
        self.assertEqual(ms[0]["source"], "tutor")
        r = self.say("2x cos(x^2)")
        self.assertTrue(r["reply"].startswith("Right."))
        self.assertIsNone(T.load(self.conn, "t1"))

    def test_intermediate_step_counts_as_on_track(self):
        T.hint_start(self.conn, "t1", "integrate x^2 sin(x)")
        r = self.say("my step is -2x sin(x) - 2cos(x)")
        self.assertIn("matches a step", r["reply"])

    def test_ode_answer_needs_all_constants(self):
        self.say("hint for problem: y'' + 4y = 0")
        self.assertIn("2 arbitrary constants", self.say("y = C1 cos(2x)")["reply"])
        self.assertIn("Right", self.say("y = C1 cos(2x) + C2 sin(2x)")["reply"])

    def test_ladder_survives_restart(self):
        self.say("give me a hint on solve y' = xy")
        T._MEM.clear()  # a restart: memory is gone, the sqlite row is not
        r = self.say("next hint")
        self.assertIn("Hint 2", r["reply"])
        self.assertIn("Separate the variables", r["reply"])

    def test_sessions_are_separate(self):
        self.say("give me a hint on integrate x e^x")
        T.set_session("t2")
        self.assertIn("No problem open", self.say("next hint")["reply"])
        T.set_session("t1")
        self.assertIn("Hint 2", self.say("next hint")["reply"])

    def test_ordinary_words_pass_through_while_open(self):
        self.say("give me a hint on integrate x e^x")
        r = self.say("remind me to call mom at 5pm")
        self.assertNotEqual(r["skill"], "math_hint")

    def test_api_hint(self):
        res, code = T.api_post(self.conn, "/api/math/hint", {"session_id": "a", "text": "derivative of x^2 e^x"})
        self.assertEqual(code, 200)
        self.assertTrue(res["active"])
        self.assertEqual(res["math"]["hint"]["level"], 1)
        res, _ = T.api_post(self.conn, "/api/math/hint", {"session_id": "a", "action": "next"})
        self.assertEqual(res["math"]["hint"]["level"], 2)
        res, _ = T.api_post(self.conn, "/api/math/hint", {"session_id": "a", "text": "x^2 e^x + 2x e^x"})
        self.assertIn("Right", res["reply"])
        self.assertFalse(res["active"])
        res, code = T.api_post(self.conn, "/api/math/solve", {"text": "integrate x^2 sin(x)"})
        self.assertEqual(code, 200)
        self.assertEqual(res["kind"], "integral")
        self.assertIn("$$", res["text"])
        res, code = T.api_post(self.conn, "/api/math/solve", {"text": "integrate x^2 sin(x)", "steps": False})
        self.assertIn("2x sin(x)", res["answer_text"])
        self.assertEqual(T.api_post(self.conn, "/api/math/solve", {})[1], 400)


@unittest.skipUnless(M.available(), "SymPy not installed")
class TestMistakes(Base):
    def test_classify(self):
        self.assertEqual(MK.classify("derivative", "cos(x^2)", "2x cos(x^2)", expr="sin(x^2)"), "chain rule missing")
        self.assertEqual(MK.classify("integral", "x^2", "x^2 + C", expr="2x"), "constant of integration missing")
        self.assertEqual(MK.classify("integral", "-sin(x^2)", "sin(x^2)", expr="2x cos(x^2)"), "sign error")
        self.assertEqual(MK.classify("derivative", "2x cos(x)", "2x sin(x) + x^2 cos(x)", expr="x^2 sin(x)"), "product rule missing")
        self.assertEqual(MK.classify("derivative", "2x^2", "3x^2", expr="x^3"), "arithmetic")
        self.assertEqual(MK.classify("derivative", "2x - 3", "2x + 3", expr="x^2 + 3x"), "sign error")
        self.assertEqual(MK.classify("ode", "C1 e^(2x)", "C1 sin(2x) + C2 cos(2x)"), "wrong method")

    def test_failed_check_is_saved_with_course_and_card(self):
        r = self.say("check my answer: derivative of x^3 is 2x^2")
        self.assertIn("Not quite", r["reply"])
        self.assertIn("Saved to your mistake journal (arithmetic)", r["reply"])
        self.assertIn("Yes", self.say("check my answer: derivative of x^3 is 3x^2")["reply"])
        ms = MK.listing(self.conn)
        self.assertEqual(len(ms), 1)
        m = ms[0]
        self.assertEqual((m["problem"], m["wrong"], m["right"], m["error_type"]), ("derivative of x^3", "2x^2", "3x^2", "arithmetic"))
        card = self.conn.execute("SELECT * FROM study_cards WHERE id = ?", (m["card_id"],)).fetchone()
        self.assertEqual(card["kind"], "mistake")
        self.assertTrue(card["front"].startswith("Mistakes"))
        self.assertEqual(card["due"], dt.date.today().isoformat())

    def test_i_got_this_wrong(self):
        r = self.say("I got this wrong: integrate 2x, I wrote x^2")
        self.assertEqual(r["skill"], "mistake")
        self.assertIn("constant of integration missing", r["reply"])
        r = self.say("I got this wrong: y'' + 4y = 0 for diffeq, I wrote y = C1 e^(2x)")
        m = MK.listing(self.conn)[0]
        self.assertEqual(m["course"], "ode")
        self.assertEqual(m["problem"], "y'' + 4y = 0")
        self.assertIn("C1 sin(2x) + C2 cos(2x)", m["right"])
        r = self.say("I got this wrong: derivative of sin(x^2) is cos(x^2)")
        self.assertIn("chain rule missing", r["reply"])
        r = self.say("mistake: rref of [[1,2],[3,4]], I wrote [[1,0],[0,0]]")
        self.assertEqual(MK.listing(self.conn)[0]["course"], "linalg")

    def test_course_from_kind_and_alias(self):
        self.assertEqual(MK.course_for(self.conn, "gradient of x y", "gradient"), "calc3")
        self.assertEqual(MK.course_for(self.conn, "eigen stuff", "eigen"), "linalg")
        self.assertEqual(MK.course_for(self.conn, "integrate x for orgo", "integral"), "orgo")
        self.assertEqual(MK.course_for(self.conn, "integrate x", "integral"), "")

    def test_list_quiz_and_fsrs(self):
        self.assertIn("No mistakes saved yet", self.say("show my mistakes")["reply"])
        self.say("I got this wrong: derivative of sin(x^2) is cos(x^2)")
        self.say("I got this wrong: integrate 2x, I wrote x^2")
        r = self.say("show my mistakes")
        self.assertEqual(r["skill"], "mistakes")
        self.assertIn("2 mistakes saved", r["reply"])
        self.assertIn("chain rule missing", r["reply"])
        self.assertEqual(len(MK.due_cards(self.conn)), 2)
        r = self.say("quiz me on my mistakes")
        self.assertEqual(r["skill"], "math_quiz")
        self.assertIn("Q1: derivative of sin(x^2)", r["reply"])
        r = self.say("2x cos(x^2)")
        self.assertIn("Right.", r["reply"])
        self.assertIn("Q2: integrate 2x", r["reply"])
        r = self.say("x^3")
        self.assertIn("Not quite. The answer is x^2 + C", r["reply"])
        self.assertIn("Done: 1 of 2 right", r["reply"])
        due = MK.due_cards(self.conn)  # FSRS: the right one moves out of today, the missed one (Again) comes back today
        self.assertEqual([d["front"] for d in due], ["Mistakes: integrate 2x"])
        chain = next(m for m in MK.listing(self.conn) if m["error_type"] == "chain rule missing")
        self.assertGreater(chain["due"], dt.date.today().isoformat())
        logs = self.conn.execute("SELECT rating FROM study_review_log ORDER BY id").fetchall()
        self.assertEqual([r_["rating"] for r_ in logs], [3, 1])

    def test_quiz_skip_and_practice_when_nothing_due(self):
        self.say("I got this wrong: integrate 2x, I wrote x^2")
        r = self.say("quiz me on my mistakes")
        self.assertIn("1 due", r["reply"])
        r = self.say("skip question")
        self.assertIn("Skipped. The answer is x^2 + C", r["reply"])
        self.conn.execute("UPDATE study_cards SET due = '2099-01-01'")
        self.conn.commit()
        self.assertIn("extra practice", self.say("review my mistakes")["reply"])

    def test_api_mistakes(self):
        self.say("I got this wrong: derivative of sin(x^2) is cos(x^2)")
        self.say("I got this wrong: y'' + 4y = 0 for ode, I wrote y = C1 e^(2x)")
        res, code = T.api_get(self.conn, "/api/math/mistakes", {})
        self.assertEqual(code, 200)
        self.assertEqual(res["count"], 2)
        self.assertEqual(res["deck"], "Mistakes")
        self.assertEqual(set(res["by_type"]), {"chain rule missing", "wrong method"})
        res, _ = T.api_get(self.conn, "/api/math/mistakes", {"course": ["diffeq"]})
        self.assertEqual(res["count"], 1)
        self.assertEqual(res["mistakes"][0]["course_name"], "Differential Equations")

    def test_study_due_includes_mistake_cards(self):
        self.say("I got this wrong: integrate 2x, I wrote x^2")
        self.assertEqual(study.due_count(self.conn), 1)


if __name__ == "__main__":
    unittest.main()


class TestMathNotChained(unittest.TestCase):
    def test_ivp_with_commas_is_one_ask(self):
        import atelier_commands as ac
        calls = []
        r = ac.dispatch(None, "give me a hint on y'' + 4y = 0, y(0)=1, y'(0)=0", lambda p: calls.append(p) or {"skill": "x", "reply": p}, lambda p: True)
        self.assertTrue(r is None or calls in ([], ["give me a hint on y'' + 4y = 0, y(0)=1, y'(0)=0"]))
        self.assertEqual(ac.split_chain("set a timer for 5 minutes and play music"), ["set a timer for 5 minutes", "play music"])
