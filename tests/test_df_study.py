"""df-study: search quality, reading trail, decks, buddy, math helper, handouts, query cleanup."""

from __future__ import annotations

import sqlite3

import pytest


# ---- 1. junk-page filter keeps real textbook pages ----
PROSE_EQ = """Chapter 7 Electrodynamics
7.1 Electromotive Force
In Chapter 5 we found that the current density is proportional to the force per unit charge,
J = σ f (7.1)
where σ is the conductivity of the material. For most substances the force that drives the charges is
the electromagnetic force, f = E + v × B, and since v is small we can drop the second term:
J = σ E (7.3)
This is Ohm's law. Problem 7.1 asks you to compute the resistance for n = 2
and for n = 3
of the configurations in Figure 7.2 when the radius is a and the length is L = 10
In Section 7.2 we will see that the emf around a loop is given by equation 7.9
Ex 7.1 Two concentric metal spherical shells, of radius a and b, are separated by weakly conducting material of conductivity σ.
Find the resistance between the shells, see Figure 7.4 on page 287
"""

PROSE_PLASMA = """1.4 Debye Shielding
A fundamental characteristic of the behavior of a plasma is its ability to shield out electric potentials that are applied to it.
Suppose we tried to put an electric field inside a plasma by inserting two charged balls connected to a battery (Fig. 1.2).
The balls would attract particles of the opposite charge, and almost immediately a cloud of ions would surround the negative ball
and a cloud of electrons would surround the positive ball. If the plasma were cold and there were no thermal motions, there would be
just as many charges in the cloud as in the ball. The Debye length is
λ_D = (ε0 KTe / n e^2)^1/2 (1.14)
Chapter 2 treats single particle motions; Chapter 3 the fluid picture. See Section 1.5 and Problem 1.6 at
the end of the chapter, also Problems 1.7 1.8 and 1.9
"""

INDEX_HEAD = """Index of refraction and dispersion
The index of refraction n of a medium is defined as the ratio of the speed of light in vacuum to its speed in the medium.
For most transparent materials n depends weakly on frequency, which is the phenomenon of dispersion. A prism separates white light
because each wavelength refracts by a slightly different angle. In a plasma the index of refraction is less than one for waves above
the plasma frequency, so the phase velocity exceeds c while the group velocity stays below it.
"""

COPYRIGHT_PROSE = """The magnetic moment of a gyrating particle is an adiabatic invariant. This was first shown in a classic paper
published by Alfvén, and it underlies the magnetic mirror. A particle moving into a region of stronger field slows its parallel motion
and may be reflected if its pitch angle is large enough. The loss cone is defined by sin^2 θ_m = B0/Bm.
"""

ODE_PROSE = """3.1 Homogeneous Equations with Constant Coefficients
Consider the second order linear equation
a y'' + b y' + c y = 0, (1)
where a, b and c are given real numbers. We seek solutions of the form y = e^{rt}. Substituting gives
a r^2 + b r + c = 0, (2)
which is called the characteristic equation. Its roots are
r1, r2 = (-b ± sqrt(b^2 - 4ac))/2a, (3)
Example 1
Find the general solution of y'' + 5y' + 6y = 0. (4)
Here r^2 + 5r + 6 = 0, so r = -2, r = -3, and y = c1 e^{-2t} + c2 e^{-3t}. (5)
Example 2
Solve y'' - y = 0, y(0) = 2, y'(0) = -1. (6)
"""

TOC = """Contents
Preface xi
1 Introduction 1
1.1 Occurrence of Plasmas in Nature . . . . . . . . . 1
1.2 Definition of Plasma . . . . . . . . . . . . . 3
1.3 Concept of Temperature . . . . . . . . . . . 4
1.4 Debye Shielding . . . . . . . . . . . . . . 8
1.5 The Plasma Parameter . . . . . . . . . . . 11
1.6 Criteria for Plasmas . . . . . . . . . . . 11
2 Single-Particle Motions 19
2.1 Introduction . . . . . . . . . . . . . . . 19
2.2 Uniform E and B Fields . . . . . . . . . . 19
"""

TOC_NODOTS = """CONTENTS
1 Vector Analysis 1
1.1 Vector Algebra 1
1.2 Differential Calculus 13
1.3 Integral Calculus 24
1.4 Curvilinear Coordinates 38
1.5 The Dirac Delta Function 45
1.6 The Theory of Vector Fields 52
2 Electrostatics 59
2.1 The Electric Field 59
2.2 Divergence and Curl of Electrostatic Fields 66
2.3 Electric Potential 77
"""

INDEX = """Index
Adiabatic invariants, 43, 44-49
Alfvén waves, 136-140
Bohm diffusion, 190, 199
Bootstrap current, 352
Debye length, 8-11
Diffusion, ambipolar, 172
Drift, curvature, 29
Drift, grad-B, 27-29
Landau damping, 245-260
Larmor radius, 20
Magnetic mirror, 33-36
"""

PROBLEMS = """Problems
1.1 Compute the Debye length for n = 10^16 m^-3 and KTe = 10
1.2 Show that the plasma parameter ND is large for a tokamak with n = 10^20
1.3 Chapter 2 drifts: find the gradient drift when B varies as 1/r for r = 2
1.4 Compute the Larmor radius of a 1 keV proton in a field of 5
1.5 Repeat Problem 1.4 for an electron with energy 10
1.6 Evaluate the plasma frequency for n = 10^18
1.7 A plasma column has radius a = 0.1 m and density 10^19
"""

TABLE_PROSE = """Table 4.1 Summary of plasma waves
Electron plasma oscillations, B0 = 0, ω^2 = ωp^2 + 3k^2 vth^2, 1
Ion acoustic waves, B0 = 0, ω^2 = k^2 vs^2, 2
Upper hybrid oscillations, k ⊥ B0, ω^2 = ωp^2 + ωc^2, 3
Lower hybrid oscillations, k ⊥ B0, ω^2 = ωl^2, 4
Electrostatic ion cyclotron waves, k ⊥ B0, ω^2 = Ωc^2 + k^2 vs^2, 5
Ordinary wave, k ⊥ B0, E1 ∥ B0, 6
Extraordinary wave, k ⊥ B0, E1 ⊥ B0, 7
These are the electrostatic and electromagnetic modes discussed in this chapter.
"""

REFS_PROSE = """Tokamak disruptions are sudden losses of confinement (Hender et al. 2007; de Vries et al. 2011). The thermal quench
lasts about 1 ms in ITER-size devices (Riccardo et al. 2005), followed by the current quench (Wesson et al. 1989). Runaway electrons
form during the current quench (Rosenbluth and Putvinski 1997; Breizman et al. 2019) and may carry several MA (Hollmann et al. 2015).
Mitigation by shattered pellet injection (Baylor et al. 2009; Commaux et al. 2010; Shiraki et al. 2016) is the ITER baseline.
"""

REFS = """References
[1] T. C. Hender et al., Nucl. Fusion 47, S128 (2007).
[2] P. C. de Vries et al., Nucl. Fusion 51, 053018 (2011).
[3] M. N. Rosenbluth and S. V. Putvinski, Nucl. Fusion 37, 1355 (1997).
[4] B. N. Breizman et al., Nucl. Fusion 59, 083001 (2019). doi:10.1088/1741-4326/ab1822
[5] E. M. Hollmann et al., Phys. Plasmas 22, 021802 (2015).
[6] L. R. Baylor et al., Nucl. Fusion 49, 085013 (2009).
[7] N. Commaux et al., Nucl. Fusion 50, 112001 (2010).
"""

FRONT = """Introduction to Plasma Physics and Controlled Fusion
Third Edition
Francis F. Chen
ISBN 978-3-319-22308-7
© Springer International Publishing Switzerland 2016
All rights reserved. No part of this work may be reproduced without written permission of the publisher.
Printed in Switzerland
"""

ARXIV_P1 = """Disruption prediction with machine learning on DIII-D
A. Author, B. Author
Abstract. We present a disruption predictor trained on thousands of discharges. The predictor gives warning times that are long enough
for the mitigation system to act, and it transfers to a second device with modest retraining. This work is licensed under a Creative
Commons Attribution 4.0 licence. The results suggest that the approach can be used on ITER where the cost of a missed alarm is high.
"""

AUTHORS = """Gyrokinetic simulation of ITG turbulence
John Smith1, Maria Garcia2, Wei Chen3, Anna Kowalski1
1 Princeton Plasma Physics Laboratory, Princeton University
2 Department of Physics, University of Wisconsin
3 Institute of Plasma Physics, Chinese Academy of Sciences
* corresponding author: jsmith@pppl.gov
"""


@pytest.mark.parametrize("name", ["PROSE_EQ", "PROSE_PLASMA", "INDEX_HEAD", "COPYRIGHT_PROSE", "ODE_PROSE", "PROBLEMS",
                                  "TABLE_PROSE", "REFS_PROSE", "ARXIV_P1"])
def test_real_pages_kept(name):
    import atelier_honest as h

    t = globals()[name]
    assert h.junk_reason(t) == ""
    assert h.junk_reason(" ".join(t.split())) == ""  # lines joined, as the extractor stores them


@pytest.mark.parametrize("name,why", [("TOC", "contents"), ("TOC_NODOTS", "contents"), ("INDEX", "index"), ("REFS", "references"),
                                      ("FRONT", "front matter")])
def test_junk_pages_dropped(name, why):
    import atelier_honest as h

    t = globals()[name]
    body = t.split("\n", 1)[1]  # a continuation page has no heading
    assert why in h.junk_reason(t)
    assert h.junk_reason(body) == why
    assert h.junk_reason(" ".join(body.split())) == why


def test_author_list_dropped():
    import atelier_honest as h

    assert h.junk_reason(AUTHORS) == "author list"


def test_heading_must_be_exact():
    import atelier_honest as h

    assert h.junk_reason(INDEX_HEAD, "Index of refraction") == ""
    assert h.junk_reason(PROSE_PLASMA, "2.3 Index notation") == ""
    assert h.junk_reason(INDEX, "Index").startswith("section:")


def test_pipeline_keeps_textbook_pages():
    import atelier_extract as ex
    import atelier_honest as h

    pages = [FRONT, TOC, TOC_NODOTS, PROSE_PLASMA, PROSE_EQ, INDEX_HEAD, COPYRIGHT_PROSE, ODE_PROSE, PROBLEMS, TABLE_PROSE,
             REFS_PROSE, REFS, INDEX]
    kept = h.keep_chunks(ex.chunk(ex.from_page_texts(pages)))
    text = " ".join(c.text for c in kept)
    for frag in ("Debye length is", "Ohm's law", "index of refraction n", "adiabatic invariant", "characteristic equation",
                 "Compute the Debye length", "Ion acoustic waves", "shattered pellet"):
        assert frag in text
    assert ". . . . ." not in text and "ISBN" not in text and "Nucl. Fusion 47" not in text


def test_toc_lines_are_not_headings():
    import atelier_extract as ex

    assert ex.guess_heading("2.1 The Electric Field 59", 70) is None
    assert ex.guess_heading("1.2 Definition of Plasma . . . . 3", 70) is None
    assert ex.guess_heading("1.4 Debye Shielding", 70)
    assert ex.guess_heading("7.3 Example 1", 70)


# ---- shared db fixture ----
@pytest.fixture
def conn(tmp_path, monkeypatch):
    import db
    import jarvis_engine as je

    monkeypatch.setattr(db, "ROOT_DIR", tmp_path)
    monkeypatch.setattr(db, "PAPERS_DIR", tmp_path / "papers")
    monkeypatch.setattr(je, "VAULT_DIR", tmp_path / "vault")
    monkeypatch.setenv("ATELIER_ARXIV_AUTO", "0")
    path = tmp_path / "t.db"
    db.init_db(path)
    c = db.get_connection(path)
    now = db._now_iso()
    c.execute("INSERT INTO papers (id, title, domain, resource_type, created_at, updated_at) VALUES (1, 'Chen Plasma Physics', 'Plasma Physics', 'textbook', ?, ?)", (now, now))
    c.execute("INSERT INTO papers (id, title, domain, created_at, updated_at) VALUES (2, 'Tokamak Disruptions Review', 'Plasma Physics', ?, ?)", (now, now))
    c.commit()
    yield c
    c.close()


# ---- 2. reading trail keeps the page per work ----
def test_resume_keeps_page_when_newest_row_has_none(conn):
    import datetime as dt

    import atelier_reader as r

    t0 = dt.datetime(2026, 12, 10, 9, 0)
    r.log_read(conn, 1, 42, 600, now=t0)
    r.log_read(conn, 2, 7, 300, now=t0 + dt.timedelta(minutes=15))
    r.log_read(conn, 1, None, 0, now=t0 + dt.timedelta(hours=3))  # reopened from the list: no page known yet
    res = r.resume(conn)
    assert [x["paper_id"] for x in res] == [1, 2]
    assert res[0]["page"] == 42 and res[1]["page"] == 7
    assert r.last_page(conn, 1) == 42 and r.last_page(conn, 2) == 7
    r.log_read(conn, 1, 55, 30, now=t0 + dt.timedelta(hours=3, minutes=1))
    assert r.resume(conn)[0]["page"] == 55
    assert "p. 55" in r.brief_line(conn)


def test_read_endpoint_returns_resume_page(conn, monkeypatch):
    import datetime as dt

    import atelier_lib2
    import atelier_reader as r

    r.log_read(conn, 1, 88, 60, now=dt.datetime(2026, 12, 1, 9, 0))
    monkeypatch.setattr(r, "ensure_pdf", lambda c, pid, background=True: {"state": "ready"})
    out, code = atelier_lib2.api_post(conn, "/api/lib2/read", {"paper_id": 1})
    assert code == 200 and out["resume_page"] == 88 and out["state"] == "ready"


# ---- 3. decks: the cap is on new cards per batch ----
def test_deck_batches_keep_making_cards(conn):
    import atelier_decks as K

    for i in range(25):
        body = (f"Definition {i + 1}.1 A plasma is called mode{i} stable if every small perturbation of the equilibrium number {i} "
                f"decays in time, so the energy principle gives a positive change in potential energy.")
        conn.execute("INSERT INTO paper_chunks (paper_id, page_number, chunk_index, text, vec) VALUES (1, ?, ?, ?, x'00')", (i + 1, i, body))
    conn.commit()
    made = [K.build_deck(conn, paper_id=1, limit=10)["made"] for _ in range(4)]
    assert made == [10, 10, 5, 0]
    assert conn.execute("SELECT COUNT(*) FROM study_cards").fetchone()[0] == 25


# ---- 4. buddy: wall-clock sessions, whole-name game matching ----
def test_session_without_ticks_counts_wall_clock(conn):
    import datetime as dt

    import atelier_buddy as B

    t = dt.datetime(2026, 12, 15, 14, 0)
    B.start(conn, 30, course="ODE", now=t)
    e = B.end(conn, now=t + dt.timedelta(minutes=25))
    assert e["focus_min"] == 25
    B.start(conn, 30, now=t + dt.timedelta(hours=1))
    e = B.end(conn, now=t + dt.timedelta(hours=9))  # left open overnight: only the planned 30 min count
    assert e["focus_min"] == 30


def test_session_minus_known_idle(conn):
    import datetime as dt

    import atelier_buddy as B
    import atelier_focus as F

    t = dt.datetime(2026, 12, 15, 14, 0)
    F.ensure(conn)
    conn.execute("INSERT INTO desk_focus (start, end, app, title, cat) VALUES (?, ?, '', '', 'away')",
                 ((t + dt.timedelta(minutes=5)).timestamp(), (t + dt.timedelta(minutes=15)).timestamp()))
    conn.execute("INSERT INTO desk_focus (start, end, app, title, cat) VALUES (?, ?, 'Overwatch', 'Overwatch', 'game')",
                 ((t + dt.timedelta(minutes=15)).timestamp(), (t + dt.timedelta(minutes=20)).timestamp()))
    B.start(conn, 45, course="Calc III", now=t)
    e = B.end(conn, now=t + dt.timedelta(minutes=40))
    assert e["focus_min"] == 25 and e["game_min"] == 5 and "Overwatch" in e["recap"]


@pytest.mark.parametrize("proc,title,want", [
    ("vscode.exe", "main.py", ""), ("Code.exe", "decoder.py - Visual Studio Code", ""), ("javaw.exe", "JabRef", ""),
    ("SumatraPDF.exe", "Steam tables.pdf", ""), ("AcroRd32.exe", "Steam tables.pdf - Adobe Acrobat Reader", ""),
    ("chrome.exe", "Overwatch patch notes - Google Chrome", ""), ("apexsql.exe", "ApexSQL", ""), ("codex.exe", "Codex", ""),
    ("cod.exe", "Call of Duty", "Call of Duty"), ("Overwatch.exe", "Overwatch", "Overwatch"), ("javaw.exe", "Minecraft 1.21", "Minecraft"),
    ("C:\\Games\\VALORANT-Win64-Shipping.exe", "VALORANT", "Valorant"), ("steam.exe", "Steam", "Steam"),
])
def test_game_matching(proc, title, want):
    import atelier_buddy as B

    assert B.is_game({"process": proc, "title": title}) == want


# ---- 5. math helper: LaTeX parsing, numeric checks with negatives, plain-language answer() ----
HAS_SYMPY = __import__("importlib").util.find_spec("sympy") is not None
needs_sympy = pytest.mark.skipif(not HAS_SYMPY, reason="sympy not installed")


@needs_sympy
@pytest.mark.parametrize("src,want", [
    (r"\frac{x}{2}", "x/2"), (r"\frac12", "1/2"), (r"\sqrt x", "sqrt(x)"), (r"\sqrt[3]{x}", "x**(1/3)"),
    (r"\sin x\cos x", "sin(x)*cos(x)"), (r"2\sin x \cos x", "2*sin(x)*cos(x)"), (r"x\sin x", "x*sin(x)"), ("xsin(x)", "x*sin(x)"),
    (r"\cos^{2}(x)", "cos(x)**2"), (r"\sin^2 x", "sin(x)**2"), (r"\tan^{-1} x", "atan(x)"), (r"2\cdot x", "2*x"),
    (r"x^{n+1}", "x**(n + 1)"), (r"e^{-x^2}", "exp(-x**2)"), ("x e^x", "x*exp(x)"), ("e^x(x-1)", "(x - 1)*exp(x)"),
    ("(x+1)(x-1)", "(x - 1)*(x + 1)"), (r"\frac{1}{2}x^2", "x**2/2"), ("ln|x|", "log(Abs(x))"), (r"\left(x+1\right)^2", "(x + 1)**2"),
    (r"\alpha x", "alpha*x"), ("sin 2x", "sin(2*x)"), ("y(x)", "y(x)"),
])
def test_latex_and_implicit_parsing(src, want):
    import atelier_mathcheck as M

    assert str(M.parse(src)) == want


@needs_sympy
@pytest.mark.parametrize("a,b,ok", [
    ("ln(x^2)", "2ln(x)", True),  # equal wherever both are real
    ("sqrt(x^2)", "x", False),    # only a negative sample shows this
    ("|x|", "x", False),
    (r"\frac{x^2-1}{x-1}", "x+1", True),
    (r"2\sin x\cos x", r"\sin 2x", True),
    ("x^2+2x+1", "(x+1)^2+1", False),
    ("x^3 - x", "x(x-1)(x+1)", True),
])
def test_step_equivalence_uses_negatives(a, b, ok):
    import atelier_mathcheck as M

    assert M.check_step(a, b)["ok"] is ok


@needs_sympy
def test_numeric_checker_samples_negatives_and_fractions():
    import sympy as sp

    import atelier_mathcheck as M

    x = sp.Symbol("x")
    pts = [p[x] for p in M._points([x], 12)]
    assert any(v < 0 for v in pts) and any(0 < abs(v) < 1 for v in pts)
    assert M._numeric_equal(sp.sqrt(x ** 2), x) is False
    assert M._numeric_equal(sp.log(x ** 2), 2 * sp.log(x)) is True  # negative points skipped as domain errors


@needs_sympy
@pytest.mark.parametrize("ask,expect", [
    ("solve y'' + 4y = 0", "y = C1 sin(2x) + C2 cos(2x)"),
    ("eigenvalues of [[2,1],[1,2]]", "λ = 1"),
    ("integrate x^2 sin(x)", "-x^2 cos(x) + 2x sin(x) + 2cos(x) + C"),
    ("derivative of x^3", "= 3x^2"),
    ("check my answer: derivative of x^3 is 3x^2", "Yes"),
    ("check my answer: derivative of x^3 is 3x", "Not quite"),
    ("is the integral of x e^x equal to e^x(x-1)", "Yes"),
    ("is the integral of x e^x equal to e^x(x+1)", "Not quite"),
    ("row reduce [[1,2],[3,4]]", "[[1, 0], [0, 1]]"),
    ("limit of sin(x)/x as x->0", "The limit is 1."),
    ("solve x^2 - 4 = 0", "x = -2 or x = 2"),
    ("solve y' = y, y(0) = 2", "y = 2e^x"),
    ("integrate x^2 from 0 to 1", "1/3"),
    ("second derivative of sin(x)", "-sin(x)"),
])
def test_answer_plain_language(ask, expect):
    import atelier_mathcheck as M

    out = M.answer(ask)
    assert expect in out
    assert len(out) < 200


@needs_sympy
def test_answer_ignores_non_math_and_bad_input():
    import atelier_mathcheck as M

    assert M.answer("what is the weather tomorrow") == ""
    assert M.answer("derivative of sin(") .startswith("I couldn't")


def test_answer_without_sympy(monkeypatch):
    import atelier_mathcheck as M

    monkeypatch.setattr(M, "available", lambda: False)
    assert "SymPy" in M.answer("integrate x^2") and "pip install sympy" in M.answer("integrate x^2")


# ---- 6. vault notes filtered by relevance; works with only an abstract are findable ----
def _note(title, text, rel=None, score=1.0):
    return {"title": title, "rel_path": rel or f"{title}.md", "text": text, "heading": "", "score": score, "source_type": "vault"}


def test_hub_notes_dropped_when_papers_asked():
    import atelier_companion as ac

    notes = [_note("Home", "Links: tokamak disruptions, gyrokinetics, ODE", score=9),
             _note("Research Log", "2026-12-01 read about tokamak disruptions", score=8),
             _note("2026-12-10", "skimmed tokamak disruptions", rel="Daily/2026-12-10.md", score=7),
             _note("Disruption mitigation", "Tokamak disruptions: shattered pellet injection", score=1),
             _note("Eigenvalues", "x' = Ax, find eigenvalues", score=5)]
    got = [n["title"] for n in ac.relevant_notes(notes, "tokamak disruptions", works_asked=True)]
    assert got == ["Disruption mitigation"]
    got = [n["title"] for n in ac.relevant_notes(notes, "tokamak disruptions", notes_asked=True)]
    assert got[0] == "Disruption mitigation" and "Eigenvalues" not in got and "Research Log" in got
    assert [n["title"] for n in ac.relevant_notes(notes, "research log")] == ["Research Log"]


def test_loose_notes_for_chat_questions():
    import atelier_companion as ac

    notes = [_note("Gyrokinetics", "Gyrokinetics averages over gyration; turbulence in tokamaks"), _note("Lab", "tokamak tour")]
    q = "gyrokinetic turbulence ballooning modes stellarators"
    assert ac.relevant_notes(notes, q) == []
    assert [n["title"] for n in ac.relevant_notes(notes, q, loose=True)] == ["Gyrokinetics"]


def test_relevant_works_prefers_full_matches_and_passages():
    import atelier_companion as ac

    hits = [{"paper_id": 1, "title": "LiDAR-Inertial Odometry with sensor fusion", "text": "", "source": "abstract", "relevance": 0.9},
            {"paper_id": 2, "title": "Hot-spot ignition in inertial confinement fusion", "text": "", "source": "abstract", "relevance": 0.6},
            {"paper_id": 3, "title": "Plasma Physics", "text": "Inertial confinement fusion compresses a pellet", "page_number": 40,
             "resource_type": "textbook", "relevance": 0.5},
            {"paper_id": 4, "title": "Unrelated", "text": "robots", "relevance": 1.0}]
    got = [h["paper_id"] for h in ac.relevant_works(hits, "inertial confinement fusion")]
    assert got == [3, 2]
    hits = [{"paper_id": 5, "title": "Representation learning from reinforcement learning", "text": ""},
            {"paper_id": 6, "title": "Tokamak feedback control with learning", "text": ""}]
    assert [h["paper_id"] for h in ac.relevant_works(hits, "reinforcement learning tokamak control")][0] == 6


def test_abstract_only_works_found_by_title_and_abstract(conn):
    import rag_engine

    now = "2026-12-16T00:00:00"
    conn.execute("INSERT INTO papers (id, title, abstract, domain, created_at, updated_at) VALUES (3, 'Free energy cascade', "
                 "'In gyrokinetic theory the nonlinearity drives turbulence.', 'Plasma Physics', ?, ?)", (now, now))
    conn.execute("INSERT INTO papers (id, title, abstract, domain, created_at, updated_at) VALUES (4, 'Visual-inertial fusion', "
                 "'Camera odometry.', 'Robotics', ?, ?)", (now, now))
    conn.commit()
    hits = rag_engine.hybrid_search(conn, "gyrokinetic turbulence", top_k=5)
    assert hits and hits[0]["paper_id"] == 3 and hits[0]["source"] == "abstract" and hits[0]["chunk_id"] is None
    assert hits[0]["relevance"] > 0.5
    assert [h["paper_id"] for h in rag_engine.hybrid_search(conn, "tokamak disruptions", top_k=5)] == [2]


# ---- 7. query cleanup keeps the topic, drops meta words ----
@pytest.mark.parametrize("ask, topic", [
    ("what does my library say about gyrokinetics", "gyrokinetics"),
    ("find papers on tokamak disruptions", "tokamak disruptions"),
    ("newest papers on ELM suppression", "ELM suppression"),
    ("what do my notes say on bootstrap current", "bootstrap current"),
    ("is there anything about RMP coils in my library", "RMP coils"),
    ("tokamak papers", "tokamak"),
    ("what is the Lawson criterion", "Lawson criterion"),
    ("what does Chen say about Landau damping", "Chen Landau damping"),
    ("how does a stellarator work?", "how does a stellarator"),
    ("how does the work-energy theorem work", "how does the work-energy theorem"),
    ("library science", "library science"),
    ("paper chromatography", "paper chromatography"),
])
def test_strip_meta_words(ask, topic):
    import atelier_query

    assert atelier_query.strip_command_words(ask) == topic


def test_rag_panel_badge_names_the_mode():
    from pathlib import Path

    html = (Path(__file__).resolve().parent.parent / "static" / "index.html").read_text(encoding="utf-8")
    assert "Grounded Excerpts (no local LLM)" not in html
    assert 'data.mode === "brain"' in html and "brain offline" in html


# ---- 8. handouts with the same title are both kept ----
def test_handouts_same_title_kept(conn):
    import atelier_handouts as H

    a = H.save_note(conn, "First sheet: Laplace transforms.", title="ODE Quiz")
    b = H.save_note(conn, "Second sheet: series solutions.", title="ODE Quiz")
    c = H.save_note(conn, "Third.", title="ODE Quiz")
    assert a["rel_path"] == "Handouts/ODE Quiz.md" and b["rel_path"] == "Handouts/ODE Quiz (2).md" and c["title"] == "ODE Quiz (3)"
    rows = conn.execute("SELECT rel_path FROM vault_docs WHERE rel_path LIKE 'Handouts/ODE Quiz%'").fetchall()
    assert len(rows) == 3


# ---- 9. only real follow-ups lean on the previous question ----
@pytest.mark.parametrize("ask, follow", [
    ("what about stellarators", True), ("more", True), ("tell me more about it", True), ("explain that", True),
    ("why does it heat up?", True), ("give me an example", True),
    ("why is the sky blue?", False), ("what is the Lawson criterion", False),
    ("how does it compare to ITER confinement scaling laws", False), ("find papers on gyrokinetics", False),
])
def test_is_followup(ask, follow):
    import atelier_query

    assert atelier_query.is_followup(ask) is follow
