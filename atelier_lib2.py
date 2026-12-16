"""HTTP routes (/api/lib2/*) and agent tools for the round-2 library + study features.

Wired from server.py with two small blocks; tools register when atelier_study loads (it is already a tool plugin).
"""

from __future__ import annotations

import base64
import binascii
import json
import sqlite3
from typing import Any

import db


def _int(v: Any, d: int = 0) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return d


def _course_pids(conn: sqlite3.Connection, course: str) -> set[int] | None:
    if not course:
        return None
    import atelier_courses

    return atelier_courses.pids(conn, course)


def api_get(conn: sqlite3.Connection, path: str, qs: dict[str, list[str]]) -> tuple[dict[str, Any], int]:
    q1 = lambda k, d="": (qs.get(k) or [d])[0]  # noqa: E731
    try:
        if path == "/api/lib2/search":
            import atelier_honest

            return atelier_honest.search(conn, q1("q"), top_k=min(_int(q1("top_k", "8"), 8), 30), domain=q1("domain"),
                                         pids=_course_pids(conn, q1("course"))), 200
        if path == "/api/lib2/courses":
            import atelier_courses

            return {"courses": atelier_courses.list_courses(conn)}, 200
        if path == "/api/lib2/course":
            import atelier_courses

            s = atelier_courses.shelf(conn, q1("c"))
            return (s, 200) if s else ({"error": "no such course"}, 404)
        if path == "/api/lib2/read/status":
            import atelier_reader

            pid = _int(q1("id"))
            st = atelier_reader.status(pid)
            p = db.get_paper(conn, pid)
            if p and atelier_reader.has_local(p):
                st = {"state": "ready", "file": p["local_pdf_path"].split("/")[-1]}
            return st, 200
        if path == "/api/lib2/pages":
            import atelier_reader

            r = atelier_reader.cached_pages(conn, _int(q1("id")), start=_int(q1("start")), end=_int(q1("end")))
            return (r, 200) if r else ({"error": "Local PDF not available"}, 404)
        if path == "/api/lib2/trail":
            import atelier_reader

            return {"resume": atelier_reader.resume(conn, _int(q1("limit", "5"), 5)), "week": atelier_reader.week(conn)}, 200
        if path == "/api/lib2/xp":
            import atelier_buddy

            return atelier_buddy.xp_view(conn), 200
        if path == "/api/lib2/session":
            import atelier_buddy

            return {"session": atelier_buddy.active(conn)}, 200
        if path == "/api/lib2/arxiv":
            import atelier_arxiv_new

            atelier_arxiv_new.maybe_refresh_async(conn)
            return {"items": atelier_arxiv_new.top(conn, _int(q1("n", "8"), 8)), "categories": atelier_arxiv_new.categories(conn),
                    "last": db.get_meta(conn, "arxiv_new.day")}, 200
        if path == "/api/lib2/handouts":
            import atelier_handouts

            return atelier_handouts.status(), 200
        if path == "/api/lib2/feedback":
            import atelier_feedback

            raw = db.get_meta(conn, "feedback.eval_result")
            return {"counts": atelier_feedback.counts(conn), "eval": json.loads(raw) if raw else None,
                    "eval_due": atelier_feedback.weekly_eval_due(conn)}, 200
        if path == "/api/lib2/math":
            import atelier_mathcheck

            return {"available": atelier_mathcheck.available(), "tasks": list(atelier_mathcheck.TASKS)}, 200
    except Exception as e:  # noqa: BLE001 - surface the reason to the panel
        return {"error": str(e)[:300]}, 400
    return {"error": "Not found"}, 404


def api_post(conn: sqlite3.Connection, path: str, b: dict[str, Any]) -> tuple[dict[str, Any], int]:
    s = lambda k, d="": str(b.get(k) if b.get(k) is not None else d)  # noqa: E731
    try:
        if path == "/api/lib2/ask":
            import atelier_honest

            q = s("question").strip()
            if not q:
                return {"error": "question is required"}, 400
            return atelier_honest.pinned_answer(conn, q, top_k=min(_int(b.get("top_k"), 6) or 6, 10), domain=s("domain"),
                                                pids=_course_pids(conn, s("course"))), 200
        if path == "/api/lib2/courses":
            import atelier_courses

            subs = b.get("subtopics") or []
            kws = b.get("keywords") or []
            return atelier_courses.add_course(conn, s("name"), code=s("code"), term=s("term"), color=s("color"),
                                              subtopics=[str(x) for x in subs] if isinstance(subs, list) else [str(subs)],
                                              keywords=[str(x) for x in kws] if isinstance(kws, list) else [str(kws)]), 201
        if path == "/api/lib2/course/work":
            import atelier_courses

            if b.get("remove"):
                return {"removed": atelier_courses.remove_work(conn, s("course"), _int(b.get("paper_id")))}, 200
            return atelier_courses.add_work(conn, s("course"), _int(b.get("paper_id")), s("chapters")), 200
        if path == "/api/lib2/course/exam":
            import atelier_courses

            return {"ok": atelier_courses.set_exam(conn, s("course"), s("date"))}, 200
        if path == "/api/lib2/read":
            import atelier_reader

            pid = _int(b.get("paper_id"))
            back = atelier_reader.last_page(conn, pid)  # df-study: reopen a work where you left it
            if b.get("log", True):
                atelier_reader.log_read(conn, pid, _int(b.get("page")) or None, 0, source=s("source", "reader"))
            return atelier_reader.ensure_pdf(conn, pid, background=True) | {"resume_page": back}, 200
        if path == "/api/lib2/trail":
            import atelier_reader

            return atelier_reader.log_read(conn, _int(b.get("paper_id")), _int(b.get("page")) or None, _int(b.get("seconds")),
                                           source=s("source", "reader")), 200
        if path == "/api/lib2/trail/digest":
            import atelier_reader

            return {"written": atelier_reader.sync_daily_note(conn), "digest": atelier_reader.digest(conn)}, 200
        if path == "/api/lib2/deck":
            import atelier_decks

            kinds = tuple(k for k in (b.get("kinds") or ["definition", "theorem", "example"]) if k in ("definition", "theorem", "example"))
            return atelier_decks.build_deck(conn, paper_id=_int(b.get("paper_id")), course=s("course"),
                                            kinds=kinds or ("definition", "theorem", "example"), limit=min(_int(b.get("limit"), 60) or 60, 200)), 200
        if path == "/api/lib2/explain":
            import atelier_explain

            r = atelier_explain.check(conn, s("text"), topic=s("topic"), chunk_id=_int(b.get("chunk_id")), paper_id=_int(b.get("paper_id")),
                                      course=s("course"))
            return r, 200 if r.get("ok") else 400
        if path == "/api/lib2/handout":
            import atelier_handouts

            if b.get("path"):
                return atelier_handouts.import_path(conn, s("path"), title=s("title"), course=s("course")), 200
            try:
                data = base64.b64decode(s("data").split(",", 1)[-1], validate=False)
            except (binascii.Error, ValueError):
                return {"error": "data must be base64"}, 400
            if not data or len(data) > 40 * 1024 * 1024:
                return {"error": "empty or too large (40 MB max)"}, 400
            return atelier_handouts.import_handout(conn, data, name=s("name"), title=s("title"), course=s("course")), 200
        if path == "/api/lib2/math/check":
            import atelier_mathcheck

            steps = [str(x) for x in (b.get("steps") or []) if str(x).strip()]
            if len(steps) < 2:
                steps = [s("a"), s("b")]
            return {"results": atelier_mathcheck.check_steps(steps[:20])}, 200
        if path == "/api/lib2/math/solve":
            import atelier_mathcheck

            return atelier_mathcheck.solve(s("task"), s("expr"), s("var", "x") or "x", at=s("at"), lo=s("lo"), hi=s("hi"), fn=s("fn", "y") or "y"), 200
        if path == "/api/lib2/session/start":
            import atelier_buddy

            return atelier_buddy.start(conn, _int(b.get("minutes"), 25) or 25, course=s("course"), goal=s("goal")), 200
        if path == "/api/lib2/session/tick":
            import atelier_buddy

            return atelier_buddy.tick(conn), 200
        if path == "/api/lib2/session/end":
            import atelier_buddy

            return atelier_buddy.end(conn, note=s("note")), 200
        if path == "/api/lib2/xp/equip":
            import atelier_buddy

            return atelier_buddy.equip(conn, s("id")), 200
        if path == "/api/lib2/feedback":
            import atelier_feedback

            return atelier_feedback.record(conn, s("verdict"), s("question"), s("answer"), correction=s("correction"),
                                           better_answer=s("better_answer"), session_id=_int(b.get("session_id")) or None,
                                           message_id=_int(b.get("message_id")) or None), 201
        if path == "/api/lib2/feedback/export":
            import atelier_feedback

            return atelier_feedback.export(conn), 200
        if path == "/api/lib2/feedback/eval":
            import threading

            import atelier_feedback

            dbfile = next((r[2] for r in conn.execute("PRAGMA database_list") if r[1] == "main"), "")

            def go() -> None:
                with db.get_connection(dbfile) as c:
                    atelier_feedback.run_weekly_eval(c, force=bool(b.get("force")))

            threading.Thread(target=go, daemon=True, name="atelier-eval").start()
            return {"started": True}, 202
        if path == "/api/lib2/arxiv/refresh":
            import atelier_arxiv_new

            return atelier_arxiv_new.refresh(conn, force=True), 200
        if path == "/api/lib2/arxiv/dismiss":
            import atelier_arxiv_new

            return {"dismissed": atelier_arxiv_new.dismiss(conn, s("arxiv_id"))}, 200
    except (ValueError, KeyError) as e:
        return {"error": str(e)[:300]}, 400
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {str(e)[:280]}"}, 400
    return {"error": "Not found"}, 404


# ---------------------------------------------------------------------------
# Agent tools (registered from atelier_study, which atelier_tools loads as a plugin)
# ---------------------------------------------------------------------------
def register(tool: Any, _i: Any, _s: Any) -> None:
    @tool("ask_library_pinned", "Answer a question ONLY from the user's library, with work + page on every claim. Says plainly when "
          "the library can't answer. Use for 'what does my textbook say about…', 'according to my library…'.",
          {"question": _s("The question"), "course": _s("Optional course shelf, e.g. 'Calc III', 'Orgo'")}, ("question",))
    def t_pinned(conn, question: str, course: str = "") -> dict:
        import atelier_honest

        r = atelier_honest.pinned_answer(conn, question, pids=_course_pids(conn, course))
        cites = []
        for c in r["claims"]:
            refs = ", ".join(f"{x['title']} p. {x['page']}" for x in c["cites"])
            cites.append(f"{c['text']} [{refs}]" if refs else f"{c['text']} [unsupported]")
        return {"result": {"can_answer": r["can_answer"], "answer": r["answer"], "claims": cites or None,
                           "closest": [f"{c['title']} p. {c['page']}" for c in r["closest"]]},
                "summary": "answered with page citations" if r["can_answer"] else "library can't answer"}

    @tool("course_shelf", "Show a course shelf (Calc III, Differential Equations, Physics II, Linear Algebra, Organic Chemistry, or one "
          "the user added): its textbooks, chapters, cards due. Or search inside it with `query`.",
          {"course": _s("Course name or code (empty lists all shelves)"), "query": _s("Optional search inside the course's works")})
    def t_course(conn, course: str = "", query: str = "") -> dict:
        import atelier_courses

        if not course:
            cs = atelier_courses.list_courses(conn)
            return {"result": {"courses": [{"name": c["name"], "code": c["code"], "works": len(c["works"]), "due": c["due"]} for c in cs]},
                    "summary": f"{len(cs)} course shelves"}

        if query:
            r = atelier_courses.search(conn, course, query, top_k=5)
            return {"result": {"in_library": r["in_library"], "message": r["message"],
                               "hits": [f"{h['title']} p. {h['page_number']} ({h['match_pct']}%): {h['text'][:200]}" for h in r["hits"]]},
                    "summary": f"{len(r['hits'])} hits in {r['course']}"}
        sh = atelier_courses.shelf(conn, course)
        if not sh:
            return {"result": {"courses": [c["name"] for c in atelier_courses.list_courses(conn)]}, "summary": "no such course"}
        return {"result": {"course": sh["name"], "due": sh["due"], "works": [f"{w['title']}{' · ' + w['chapters'] if w['chapters'] else ''}"
                                                                         for w in sh["works"]]}, "summary": f"{len(sh['works'])} works"}

    @tool("make_study_deck", "Turn textbook definitions, theorems and worked examples into review cards (for a work or a course).",
          {"paper_id": _i("Work id"), "course": _s("Course name instead of a work")})
    def t_deck(conn, paper_id: int = 0, course: str = "") -> dict:
        import atelier_decks

        r = atelier_decks.build_deck(conn, paper_id=paper_id, course=course)
        return {"result": r, "summary": f"{r['made']} new cards"}

    @tool("explain_back", "Check the user's own explanation of an idea against the textbook passage; name gaps and mistakes, and add "
          "cards for them. Use when the user explains something and wants it checked (Feynman check).",
          {"text": _s("The user's explanation"), "topic": _s("What they are explaining"), "course": _s("Optional course")}, ("text",))
    def t_explain(conn, text: str, topic: str = "", course: str = "") -> dict:
        import atelier_explain

        r = atelier_explain.check(conn, text, topic=topic, course=course)
        if not r.get("ok"):
            return {"result": r, "summary": "couldn't check"}
        return {"result": {"score": r["score"], "missing": [m["point"] for m in r["missing"]], "wrong": [w["point"] for w in r["wrong"]],
                           "source": f"{r['source']['title']} p. {r['source']['page']}", "cards_made": r["cards_made"]},
                "summary": f"{round(r['score'] * 100)}% covered"}

    @tool("math_check", "Check math work exactly with SymPy: is each step equal to the one before? Give steps in order "
          "(plain math or LaTeX), separated by ' ; '.", {"steps": _s("Steps separated by ' ; '")}, ("steps",))
    def t_math_check(conn, steps: str) -> dict:
        import atelier_mathcheck

        parts = [x.strip() for x in steps.split(";") if x.strip()]
        r = atelier_mathcheck.check_steps(parts)
        bad = next((x for x in r if x.get("ok") is False), None)
        return {"result": r, "summary": f"step {bad['step'] + 1} breaks" if bad else "all steps check out"}

    @tool("math_solve", "Exact math with SymPy: simplify, integrate, diff, dsolve (y'' + y = 0), solve, eigen, rref, det, inverse, "
          "limit, series, factor, expand. Matrices as [[1,2],[3,4]].",
          {"task": _s("One of the tasks"), "expr": _s("Expression, equation or matrix"), "var": _s("Variable (default x)"),
           "at": _s("Point for limit/series"), "lo": _s("Lower bound for a definite integral"), "hi": _s("Upper bound")}, ("task", "expr"))
    def t_math_solve(conn, task: str, expr: str, var: str = "x", at: str = "", lo: str = "", hi: str = "") -> dict:
        import atelier_mathcheck

        r = atelier_mathcheck.solve(task, expr, var or "x", at=at, lo=lo, hi=hi)
        return {"result": r, "summary": "done" if r.get("ok") else "failed"}

    @tool("study_session", "Start, check or end a focused study session (timer; nudges if a game takes focus; recap at the end).",
          {"action": _s("start | status | end"), "minutes": _i("Length for start (default 25)"), "course": _s("Course or subject")}, ("action",))
    def t_session(conn, action: str, minutes: int = 25, course: str = "") -> dict:
        import atelier_buddy

        a = (action or "").lower()
        if a.startswith("start"):
            r = atelier_buddy.start(conn, minutes or 25, course=course)
            return {"result": r, "summary": f"{r['planned_min']} min session", "ui_actions": [{"type": "open_room", "room": "study"}]}
        if a.startswith("end") or a.startswith("stop"):
            r = atelier_buddy.end(conn)
            return {"result": r, "summary": r.get("recap", "no session")[:80]}
        return {"result": atelier_buddy.tick(conn), "summary": "status"}

    @tool("reading_trail", "Where the user left off reading (resume) and what they read this week.")
    def t_trail(conn) -> dict:
        import atelier_reader

        r = atelier_reader.resume(conn, 3)
        w = atelier_reader.week(conn)
        return {"result": {"resume": [f"{x['title']} p. {x['page'] or 1}" for x in r],
                           "this_week": [f"{x['title']} ({x['minutes']} min)" for x in w["works"][:8]], "minutes": w["minutes"]},
                "summary": f"{w['minutes']} min this week"}

    @tool("new_on_arxiv", "New arXiv papers ranked by how close they are to the user's library (cached daily).")
    def t_arxiv(conn) -> dict:
        import atelier_arxiv_new

        t = atelier_arxiv_new.top(conn, 5)
        return {"result": [f"{x['title']} ({x['arxiv_id']}), like {x['near_title']}; topics: {x['why']}" for x in t] or "nothing cached yet",
                "summary": f"{len(t)} picks"}
