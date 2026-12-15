"""HTTP routes and background upkeep for Doctor, privacy, setup, About me and the report card.

server.py calls api() for /api/health/*, /api/privacy*, /api/setup, /api/me* and /api/report, and install() once at start.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any

import db

_STARTED = {"tick": False, "at": time.time(), "good": False}


def install() -> None:
    """Idempotent: secret scrubbing for logs and captions, the local-only guard, error hooks and the upkeep thread."""
    try:
        import atelier_secrets

        atelier_secrets.install_logging()
        try:
            import atelier_scheduler

            atelier_secrets.guard_captions(atelier_scheduler.hub)
        except Exception:
            pass
    except Exception:
        pass
    try:
        import atelier_privacy

        atelier_privacy.install_guard()
    except Exception:
        pass
    try:
        import atelier_doctor

        atelier_doctor.install_excepthooks()
    except Exception:
        pass
    if not _STARTED["tick"]:
        _STARTED["tick"] = True
        threading.Thread(target=_loop, daemon=True, name="atelier-health").start()


def _publish(text: str, **kw: Any) -> None:
    try:
        import atelier_scheduler

        atelier_scheduler.publish("bubble", text, speak=False, **kw)
    except Exception:
        pass


def tick(now: float | None = None) -> list[str]:
    """One pass of upkeep. Returns what it did (for tests)."""
    import datetime as dt

    did: list[str] = []
    now = now or time.time()
    if not _STARTED["good"] and now - _STARTED["at"] >= 45:
        _STARTED["good"] = True
        try:
            import atelier_safestart

            b = atelier_safestart.status().get("boot") or {}
            if b.get("state") in (None, "starting", "exited") or not b:
                atelier_safestart.mark_good()
                did.append("mark_good")
        except Exception:
            pass
    local = dt.datetime.fromtimestamp(now)
    try:
        with db.get_connection() as conn:
            import atelier_me

            atelier_me.ensure(conn)
            q = atelier_me.due_question(conn, local.date())
            key = "me.bubbled_on"
            if q and 10 <= local.hour < 21 and db.get_meta(conn, key, "") != local.date().isoformat():
                db.set_meta(conn, key, local.date().isoformat())
                conn.commit()
                _publish(f"Getting to know you ({q['day']} of {q['of']}): {q['question']} "
                         "Tell me here, or answer in Settings → About me.", kind="know_you", question_id=q["id"])
                did.append("question")
            import atelier_report

            if atelier_report.due(conn, local):
                rep = atelier_report.build(conn)
                try:
                    rel = atelier_report.save_note(conn, rep)
                except Exception:
                    rel = ""
                atelier_report.mark_sent(conn, local)
                sp = rep["speed"].get("median_s")
                line = (f"Your weekly report card is ready: {rep['did']['messages']} messages, "
                        f"{len(rep['remembered']['facts'])} new things remembered"
                        + (f", typical reply {sp} s" if sp else "") + ". " + (f"It's in Notes → {rel}." if rel else ""))
                _publish(line, kind="report_card")
                did.append("report")
    except Exception as exc:
        try:
            import atelier_doctor

            atelier_doctor.log_error(f"health tick: {exc}")
        except Exception:
            pass
    return did


def _loop() -> None:
    while True:
        time.sleep(60)
        tick()


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
_PREFIXES = ("/api/health", "/api/privacy", "/api/setup", "/api/me", "/api/report")
_LOCAL_ONLY = ("/api/health", "/api/privacy", "/api/setup")


def handles(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in _PREFIXES)


def api(method: str, path: str, qs: dict[str, list[str]], body: dict[str, Any], *, port: int | None = None,
        local: bool = True) -> tuple[int, Any] | None:
    if not handles(path):
        return None
    if not local and any(path == p or path.startswith(p + "/") for p in _LOCAL_ONLY):
        return 403, {"error": "Only available on the desktop itself"}
    body = body if isinstance(body, dict) else {}
    try:
        return _route(method, path, qs, body, port)
    except ValueError as exc:
        return 400, {"error": str(exc)}
    except Exception as exc:
        try:
            import atelier_doctor

            atelier_doctor.log_error(f"{method} {path}: {exc}")
        except Exception:
            pass
        import atelier_secrets

        return 500, {"error": atelier_secrets.scrub(str(exc))[:300]}


def _q(qs: dict[str, list[str]], k: str, d: str = "") -> str:
    return (qs.get(k) or [d])[0]


def _route(method: str, path: str, qs: dict[str, list[str]], body: dict[str, Any], port: int | None) -> tuple[int, Any]:
    if path.startswith("/api/health"):
        import atelier_doctor as doc
        import atelier_safestart as ss

        if path == "/api/health/doctor" and method == "GET":
            return 200, doc.run(port)
        if path == "/api/health/slow" and method == "GET":
            return 200, doc.why_slow()
        if path == "/api/health/copy" and method == "GET":
            return 200, doc.summary(port=port)
        if path == "/api/health/errors" and method == "GET":
            return 200, doc.recent_errors(20)
        if path == "/api/health/models" and method == "GET":
            c = _q(qs, "ctx")
            return 200, doc.models(int(c) if c.isdigit() else None)
        if path == "/api/health/safestart" and method == "GET":
            return 200, ss.status()
        if path == "/api/health/rollback" and method == "POST":
            if body.get("confirm") is not True:
                return 400, {"error": "Confirm the rollback first."}
            return 200, ss.rollback()
        if path == "/api/health/updates/resume" and method == "POST":
            return 200, ss.release_hold()
        return 404, {"error": "Not found"}

    if path.startswith("/api/privacy"):
        import atelier_privacy as pv

        if path == "/api/privacy" and method == "GET":
            return 200, pv.page()
        if path == "/api/privacy" and method == "POST":
            if "local_only" in body:
                pv.set_local_only(bool(body["local_only"]))
            return 200, pv.page()
        if path == "/api/privacy/export" and method == "POST":
            return 200, pv.export_all(include_papers=bool(body.get("include_papers")))
        if path == "/api/privacy/delete" and method == "POST":
            return 200, pv.delete_all(str(body.get("confirm") or ""), notes=bool(body.get("notes")), keys=bool(body.get("keys")))
        return 404, {"error": "Not found"}

    if path == "/api/setup":
        import atelier_setup as su

        if method == "GET":
            return 200, ({"state": su.state()} if _q(qs, "state") else su.checks())
        if method == "POST":
            return 200, su.update(body)
        return 404, {"error": "Not found"}

    if path.startswith("/api/me"):
        import atelier_me as me

        with db.get_connection() as conn:
            me.ensure(conn)
            if path == "/api/me" and method == "GET":
                return 200, me.page(conn)
            if path == "/api/me" and method == "POST":
                return 200, me.save(conn, str(body.get("text") or ""))
            if path == "/api/me/answer" and method == "POST":
                return 200, me.answer(conn, str(body.get("id") or ""), str(body.get("text") or ""))
            if path == "/api/me/skip" and method == "POST":
                return 200, me.skip(conn, str(body.get("id") or ""))
            m = re.fullmatch(r"/api/me/suggestion/(\d+)", path)
            if m and method == "POST":
                t = body.get("text")
                return 200, me.decide(conn, int(m.group(1)), bool(body.get("approve")), str(t) if isinstance(t, str) else None)
        return 404, {"error": "Not found"}

    if path == "/api/report" and method == "GET":
        import atelier_report as rp

        with db.get_connection() as conn:
            rep = rp.build(conn)
            if _q(qs, "save") in ("1", "true"):
                rep["note"] = rp.save_note(conn, rep)
        return 200, rep
    return 404, {"error": "Not found"}
