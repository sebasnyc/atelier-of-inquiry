"""HTTP endpoints for the agent (/api/agent/...): running task, stop, asides, approvals, trust settings,
action timeline with undo, and waking the brain. server.py calls api() and sends what it returns."""

from __future__ import annotations

from typing import Any

import atelier_agent as agent
import atelier_trust as trust
import atelier_wakebrain as wake


def api(method: str, path: str, qs: dict[str, list[str]], body: Any) -> tuple[int, Any] | None:
    if not path.startswith("/api/agent/"):
        return None
    b = body if isinstance(body, dict) else {}
    route = path[len("/api/agent/"):].strip("/")
    try:
        if method == "GET":
            if route == "job":
                j = agent.current()
                return 200, {"running": j is not None, "job": j.report() if j else None, "say": j.status_line() if j else "Nothing is running."}
            if route == "trust":
                return 200, trust.state()
            if route == "timeline":
                lim = qs.get("limit", ["50"])[0]
                return 200, {"items": trust.timeline(int(lim) if lim.isdigit() else 50, qs.get("job", [""])[0])}
            if route == "brain":
                return 200, wake.last() or {"ok": None, "say": ""}
            if route == "trust-screen":  # df-screens: the trust settings page
                return 200, trust.screen_state()
            return 404, {"error": "unknown agent endpoint"}
        if method != "POST":
            return 405, {"error": "use GET or POST"}
        if route == "stop":
            ok = agent.stop()
            return 200, {"ok": ok, "say": "Stopping after this step." if ok else "Nothing is running."}
        if route == "aside":
            res = agent.aside(str(b.get("text") or ""))
            return 200, res or {"kind": "none", "say": ""}
        if route == "approve":
            ok = agent.approve(str(b.get("job") or ""), bool(b.get("ok")), bool(b.get("always")), str(b.get("id") or ""))
            return (200 if ok else 409), {"ok": ok}
        if route == "trust":
            return 200, trust.update(b)
        if route == "describe":  # df-screens: plain words + allow-always for approval cards
            acts = b.get("actions") if isinstance(b.get("actions"), list) else []
            cards = [trust.describe(str(a.get("action") or ""), a.get("params") if isinstance(a.get("params"), dict) else {}, str(a.get("label") or ""))
                     for a in acts[:20] if isinstance(a, dict)]
            return 200, {"cards": cards, "timeout_s": trust.APPROVAL_TIMEOUT_S}
        if route == "undo":
            import db

            eid = b.get("id")
            if not str(eid or "").isdigit():
                return 400, {"error": "id is required"}
            with db.get_connection() as conn:
                return 200, trust.undo(conn, int(eid))
        if route == "brain":
            if b.get("wait"):
                return 200, wake.ensure_brain()
            started = wake.ensure_brain_async()
            return 202, {"started": started, "say": "Waking my brain." if started else "Already waking my brain."}
        if route == "web":
            import atelier_web

            return 200, atelier_web.lookup(str(b.get("query") or ""), str(b.get("url") or ""))
        return 404, {"error": "unknown agent endpoint"}
    except ValueError as e:
        return 400, {"error": str(e)}
