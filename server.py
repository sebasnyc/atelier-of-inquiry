"""Lightweight local HTTP server & API for the Local AI & RAG paper database."""

from __future__ import annotations

import argparse
import base64
import os
import json
import mimetypes
import re
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import queue

import atelier_brain
import atelier_companion
import atelier_hearing  # r2-voice
import atelier_health_api  # r2-health
import atelier_hub
import atelier_memory
import atelier_presence  # r2-presence
import atelier_scheduler
import atelier_study
import atelier_tools
import atelier_voice
import atelier_wake
import db
import jarvis_engine
import rag_engine
import updater

_SYNC_STARTED = False

STATIC_DIR = db.STATIC_DIR
PORTFOLIO_PATH = db.PORTFOLIO_PATH
LOOPBACK = {"127.0.0.1", "localhost", "::1", "[::1]"}
EXTRA_HOSTS = {h.strip().lower() for h in os.environ.get("ATELIER_ALLOW_HOSTS", "").split(",") if h.strip()}
DESKTOP_HOOKS: dict[str, Any] = {}
DESKTOP_ACTIONS = ("size", "mask", "drag_zone", "open", "hide", "focus", "move")
_TOKRE = re.compile(r"token=[^&\s]+")


_SERVICES_STARTED = False
_SERVICES_LOCK = threading.Lock()


def start_companion_services() -> None:
    """Idempotent: create companion tables and start the reminder/timer/brief/arXiv scheduler."""
    global _SERVICES_STARTED
    with _SERVICES_LOCK:
        if _SERVICES_STARTED:
            return
        _SERVICES_STARTED = True
    try:
        with db.get_connection() as conn:
            atelier_scheduler.ensure(conn)
    except Exception as exc:
        print(f"[server] scheduler tables: {exc}")
    atelier_scheduler.start()
    try:  # r2-agent: wake its own brain at login (start Ollama hidden, preload the model)
        import atelier_wakebrain

        atelier_wakebrain.ensure_brain_async()
    except Exception as exc:
        print(f"[server] wake brain: {exc}")
    atelier_health_api.install()  # r2-health: scrubber, local-only guard, error log, upkeep thread
    # --- r2-desk: phone push listens to reminders/timers/brief (sends nothing unless configured) ---
    try:
        import atelier_push
        atelier_push.attach()
    except Exception as exc:
        print(f"[server] push: {exc}")
    # --- end r2-desk ---
    # --- df-sync: laptop/desktop sync (idle unless turned on in settings) ---
    try:
        import atelier_sync
        atelier_sync.install()
    except Exception as exc:
        print(f"[server] sync: {exc}")
    # --- end df-sync ---


def _timer_op(body: dict[str, Any]) -> tuple[dict[str, Any], int]:
    op = str(body.get("op") or ("create" if body.get("seconds") or body.get("duration") else "list")).lower()
    with db.get_connection() as conn:
        if op == "create":
            secs = body.get("seconds")
            try:
                secs = int(float(secs)) if secs is not None else atelier_scheduler.parse_duration(str(body.get("duration") or ""))
            except (TypeError, ValueError):
                secs = 0
            if secs <= 0:
                return {"ok": False, "error": "seconds (or duration like '10 minutes') required"}, 400
            t = atelier_scheduler.add_timer(conn, secs, str(body.get("label") or "timer")[:60])
            return {"ok": True, "timer": t, "timers": atelier_scheduler.list_timers(conn)}, 201
        if op == "cancel":
            tid = body.get("id")
            n = atelier_scheduler.cancel_timer(conn, int(tid) if str(tid or "").isdigit() else None)
            return {"ok": True, "cancelled": n, "timers": atelier_scheduler.list_timers(conn)}, 200
        if op == "list":
            return {"ok": True, "timers": atelier_scheduler.list_timers(conn)}, 200
    return {"ok": False, "error": "op must be create, list or cancel"}, 400


def _rag_ask(body: dict[str, Any]) -> dict[str, Any]:
    question = (body.get("question") or "").strip()
    top_k = max(1, min(int(body.get("top_k", 6) or 6), 20))
    domain = body.get("domain", "") or ""
    with db.get_connection() as conn:
        sources = rag_engine.hybrid_search(conn, question, top_k=top_k, domain=domain)
        if sources:
            try:
                st = atelier_brain.brain_status()
            except Exception:
                st = {"online": False}
            if st.get("online"):
                ctx = "\n\n".join(f"[Paper #{s['paper_id']} | {s['title']} | p. {s['page_number']}]\n{s['text']}" for s in sources)
                try:
                    ans = atelier_brain.complete([
                        {"role": "system", "content": "You are Atelier, a sharp, principled research librarian with quiet dry wit. Answer using ONLY the retrieved passages. "
                                                      "Cite inline as [Paper #ID, p. N]. If the passages fall short or miss the crux, say so plainly without hedging."},
                        {"role": "user", "content": f"Question: {question}\n\nRetrieved passages:\n{ctx}\n\nAnswer:"},
                    ], max_tokens=700)
                    if ans:
                        return {"question": question, "mode": "brain", "model": st.get("label"), "answer": ans, "sources": sources}
                except Exception:
                    pass
        return rag_engine.ask_library(conn, question, top_k=top_k, domain=domain,
                                      ollama_model=body.get("ollama_model") or "", ollama_url=body.get("ollama_url", "http://127.0.0.1:11434"))


def _hostname(value: str) -> str:
    v = (value or "").strip().lower()
    if v.startswith("["):
        return v[: v.find("]") + 1] if "]" in v else v
    return v.rsplit(":", 1)[0] if v.count(":") == 1 else v


def _num(v: Any, lo: float, hi: float) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return min(hi, max(lo, f)) if f == f else None


def _desktop_window(body: dict[str, Any]) -> dict[str, Any]:
    act = str(body.get("action") or "")
    hook = DESKTOP_HOOKS.get(act)
    if act not in DESKTOP_ACTIONS or hook is None:
        return {"ok": False}
    if act == "size":
        w, h = _num(body.get("w"), 120, 900), _num(body.get("h"), 120, 1400)
        if w is None or h is None:
            return {"ok": False, "error": "w and h required"}
        args: tuple = (int(w), int(h))
    elif act == "mask":
        rects = body.get("rects")
        if not isinstance(rects, list) or not rects:
            return {"ok": False, "error": "rects required"}
        clean = []
        for r in rects[:16]:
            vals = [_num(v, -2000, 2000) for v in r] if isinstance(r, list) and len(r) == 4 else [None]
            if None not in vals:
                clean.append([int(v) for v in vals])
        if not clean:
            return {"ok": False, "error": "rects required"}
        args = (clean,)
    elif act == "drag_zone":
        vals = [_num(body.get(k), 0, 2000) for k in ("x", "y", "w", "h")]
        if None in vals:
            return {"ok": False, "error": "x, y, w, h required"}
        args = tuple(int(v) for v in vals)
    elif act == "move":
        x, y = _num(body.get("x"), -16000, 16000), _num(body.get("y"), -16000, 16000)
        if x is None or y is None:
            return {"ok": False, "error": "x and y required"}
        args = (int(round(x)), int(round(y)))
    elif act == "open":
        h = str(body.get("hash") or "#archive").strip()
        if not re.fullmatch(r"#[A-Za-z0-9_/\-]{1,64}", h):
            return {"ok": False, "error": "bad hash"}
        args = (h,)
    else:
        args = ()
    try:
        hook(*args)
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:160]}
    return {"ok": True}


# --- r2-presence: chat wrapper (mood tags, waving off a check-in) ---
def _presence_chat(events: Any, msg: str, session_id: Any) -> Any:
    try:
        quick = atelier_presence.wave_off_reply(msg, session_id)
        if quick is not None:
            return iter(quick)
        return atelier_presence.wrap_chat(events, msg, atelier_scheduler.publish)
    except Exception:
        return events
# --- end r2-presence ---


class PaperDBHandler(BaseHTTPRequestHandler):
    server_version = "LocalAIRAGPapersDB/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        # Clean concise logging
        msg = _TOKRE.sub("token=***", format % args)
        print(f"[server] {self.address_string()} - {msg}")

    def _write_all(self, data: bytes) -> None:
        try:
            self.wfile.flush()
            self.connection.sendall(data)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self._write_all(body)

    def _send_text(
        self, text: str, content_type: str, filename: str | None = None, status: int = 200
    ) -> None:
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self._write_all(body)

    def _send_file(
        self, path: Path, content_type: str | None = None, inline_name: str | None = None
    ) -> None:
        if not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return
        ctype = content_type or mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if path.suffix.lower() in (".html", ".json", ".webmanifest", ".js"):
            self.send_header("Cache-Control", "no-store")
        if inline_name:
            self.send_header("Content-Disposition", f'inline; filename="{inline_name}"')
        self.end_headers()
        self._write_all(data)

    def end_headers(self) -> None:
        c = getattr(self, "_hub_cookie", "")
        if c:
            self._hub_cookie = ""
            self.send_header("Set-Cookie", c)
        super().end_headers()

    def _deny(self, status: int, err: str) -> None:
        body = json.dumps({"error": err}).encode("utf-8")
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if status == 401:
            self.send_header("WWW-Authenticate", 'Bearer realm="atelier"')
        self.send_header("Connection", "close")
        self.end_headers()
        self._write_all(body)

    def _local(self) -> bool:
        if atelier_hub.is_loopback(self.client_address[0]):
            return True
        self._send_json({"error": "Only available on the desktop itself"}, status=403)
        return False

    def _hub_gate(self) -> str | None:
        """Non-loopback clients need the hub token (Bearer, ?token= or cookie). Returns their Host or None if denied."""
        sp = urllib.parse.urlsplit(self.path)
        pairs = urllib.parse.parse_qsl(sp.query, keep_blank_values=True)
        qtok = next((v for k, v in pairs if k == "token"), "")
        code, err, from_q = atelier_hub.gate(self.client_address[0], self.headers.get("Authorization", ""),
                                             self.headers.get("Cookie", ""), qtok)
        if code != 200:
            self._deny(code, err)
            return None
        if qtok:
            q = urllib.parse.urlencode([(k, v) for k, v in pairs if k != "token"])
            self.path = urllib.parse.urlunsplit(("", "", sp.path, q, sp.fragment))
        if from_q:
            self._hub_cookie = atelier_hub.set_cookie_header()
        return _hostname(self.headers.get("Host", ""))

    def _guard(self) -> bool:
        """Loopback API (LAN with hub token): block DNS rebinding, cross-site requests and non-JSON writes."""
        self._hub_cookie = ""
        allowed = LOOPBACK | EXTRA_HOSTS
        if not atelier_hub.is_loopback(self.client_address[0]):
            h = self._hub_gate()
            if h is None:
                return False
            allowed = allowed | {h}
        if _hostname(self.headers.get("Host", "")) not in allowed:
            self._send_json({"error": "Forbidden host"}, status=403)
            return False
        origin = (self.headers.get("Origin") or "").strip()
        if origin:
            u = urllib.parse.urlsplit(origin)
            if origin == "null" or u.scheme not in ("http", "https") or _hostname(u.netloc) not in allowed:
                self._send_json({"error": "Forbidden origin"}, status=403)
                return False
        if self.command in ("POST", "PUT", "PATCH", "DELETE"):
            if (self.headers.get("Sec-Fetch-Site") or "").lower() == "cross-site":
                self._send_json({"error": "Forbidden cross-site request"}, status=403)
                return False
            if int(self.headers.get("Content-Length") or 0) > 0:
                ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                if ctype != "application/json":
                    self._send_json({"error": "Content-Type must be application/json"}, status=415)
                    return False
        return True

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    # --- r2-agent: /api/agent/* (task, stop, asides, approvals, trust, timeline + undo, wake brain) ---
    def _agent_api(self, method: str, body: Any = None) -> bool:
        parsed = urllib.parse.urlparse(self.path)
        if not parsed.path.startswith("/api/agent/"):
            return False
        import atelier_agent_api

        res = atelier_agent_api.api(method, parsed.path, urllib.parse.parse_qs(parsed.query), body or {})
        if res is None:
            return False
        self._send_json(res[1], status=res[0])
        return True
    # --- end r2-agent ---

    def _memory_api(self, method: str, body: Any = None) -> bool:
        parsed = urllib.parse.urlparse(self.path)
        if not parsed.path.startswith("/api/memory"):
            return False
        if body is None and method in ("PATCH", "PUT", "DELETE"):
            try:
                body = self._read_json_body()
            except json.JSONDecodeError:
                self._send_json({"error": "Invalid JSON"}, status=400)
                return True
        with db.get_connection() as conn:
            res = atelier_memory.api(conn, method, parsed.path, urllib.parse.parse_qs(parsed.query), body or {})
        if res is None:
            return False
        self._send_json(res[1], status=res[0])
        return True

    # --- r2-voice ---
    def _voice_api(self, method: str, body: Any) -> bool:
        parsed = urllib.parse.urlparse(self.path)
        res = atelier_hearing.api(method, parsed.path, urllib.parse.parse_qs(parsed.query), body)
        if res is None:
            return False
        self._send_json(res[1], status=res[0])
        return True
    # --- end r2-voice ---
    # --- r2-health: Doctor, privacy, setup, About me, report card ---
    def _health_api(self, method: str, body: Any = None) -> bool:
        parsed = urllib.parse.urlparse(self.path)
        if not atelier_health_api.handles(parsed.path):
            return False
        local = atelier_hub.is_loopback(self.client_address[0])
        res = atelier_health_api.api(method, parsed.path, urllib.parse.parse_qs(parsed.query), body or {},
                                     port=self.server.server_address[1], local=local)
        if res is None:
            return False
        self._send_json(res[1], status=res[0])
        return True
    # --- end r2-health ---
    # --- df-sync: /api/sync/* (this PC only) and /atelier_sync.js ---
    def _sync_api(self, method: str, body: Any = None) -> bool:
        path = urllib.parse.urlparse(self.path).path
        if method == "GET" and path == "/atelier_sync.js":
            self._send_file(STATIC_DIR / "atelier_sync.js", "application/javascript; charset=utf-8")
            return True
        if not path.startswith("/api/sync/"):
            return False
        if not self._local():
            return True
        import atelier_sync

        res = atelier_sync.api(method, path, body if isinstance(body, dict) else {})
        if res is None:
            self._send_json({"error": "Not found"}, status=404)
        else:
            self._send_json(res[1], status=res[0])
        return True
    # --- end df-sync ---

    def do_GET(self) -> None:
        if not self._guard():
            return
        if self._sync_api("GET"):  # df-sync
            return
        if self._memory_api("GET"):
            return
        if self._agent_api("GET"):  # r2-agent
            return
        if self._health_api("GET"):  # r2-health
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        # --- r2-voice: hearing log, trust light, wake samples, stock phrases ---
        if path == "/atelier_hearing.js":
            self._send_file(STATIC_DIR / "atelier_hearing.js", "application/javascript; charset=utf-8")
            return
        if self._voice_api("GET", {}):
            return
        # --- end r2-voice ---

        # --- r2-cmds: command palette + prompt templates (GET /api/palette?q=, GET /api/templates) ---
        if path in ("/api/palette", "/api/templates"):
            import atelier_commands

            res = atelier_commands.api_get(path, qs)
            if res is not None:
                self._send_json(res[0], status=res[1])
                return
        # --- end r2-cmds ---

        # --- r2-desk: palette page and the local-only desk API ---
        if path == "/palette.html":
            self._send_file(STATIC_DIR / path.lstrip("/"), "text/html; charset=utf-8")
            return
        if path.startswith("/api/desk/"):
            if not self._local():
                return
            import atelier_desk
            res, code = atelier_desk.api_get(path, qs)
            self._send_json(res, status=code)
            return
        # --- end r2-desk ---

        if path == "/" or path == "/index.html":
            self._send_file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
            return

        # --- df-screens: approval cards, plan view, trust page, reminder snooze (static/atelier_screens.js) ---
        if path == "/atelier_screens.js":
            self._send_file(STATIC_DIR / "atelier_screens.js", "application/javascript; charset=utf-8")
            return
        # --- end df-screens ---

        # --- df-view: math rendering (vendored KaTeX), plot cards, last plot for the studio ---
        if path == "/atelier_mathview.js":
            self._send_file(STATIC_DIR / "atelier_mathview.js", "application/javascript; charset=utf-8")
            return
        if path.startswith("/vendor/katex/"):
            m_kx = re.fullmatch(r"/vendor/katex/(katex\.min\.js|katex\.min\.css|contrib/auto-render\.min\.js|fonts/KaTeX_[A-Za-z0-9_-]{1,40}\.woff2|LICENSE|README\.txt)", path)
            if not m_kx:
                self.send_error(HTTPStatus.NOT_FOUND, "File not found")
                return
            name = m_kx.group(1)
            ctype = {"js": "application/javascript; charset=utf-8", "css": "text/css; charset=utf-8",
                     "woff2": "font/woff2"}.get(name.rsplit(".", 1)[-1], "text/plain; charset=utf-8")
            self._send_file(STATIC_DIR / "vendor" / "katex" / name, ctype)
            return
        if path == "/api/math/plot/last":
            import atelier_plot

            self._send_json(atelier_plot.last())
            return
        # --- end df-view ---

        if path in ("/atelier_orb.js", "/atelier_ferro.js", "/atelier_girl.js", "/atelier_wake.js", "/atelier_voicefx.js", "/atelier_speech.js", "/atelier_library2.js"):
            self._send_file(STATIC_DIR / path.lstrip("/"), "application/javascript; charset=utf-8")
            return

        # --- r2-presence: presence page, avatar packs, presence API ---
        if path == "/atelier_presence.js":
            self._send_file(STATIC_DIR / "atelier_presence.js", "application/javascript; charset=utf-8")
            return
        if path in ("/presence", "/presence.html"):
            self._send_file(STATIC_DIR / "presence.html", "text/html; charset=utf-8")
            return
        if path.startswith("/avatars/"):
            parts = urllib.parse.unquote(path[len("/avatars/"):]).split("/")
            hit = atelier_presence.pack_file(parts[0], parts[1]) if len(parts) == 2 else None
            if hit is None:
                self.send_error(HTTPStatus.NOT_FOUND, "Avatar file not found")
            else:
                self._send_file(hit[0], hit[1])
            return
        if path.startswith("/api/presence/"):
            res = atelier_presence.api_get(path, qs)
            if res is not None:
                self._send_json(res[0], status=res[1])
                return
        # --- end r2-presence ---

        if path == "/vendor/fish-agent/widget-1.2.1.js":
            self._send_file(STATIC_DIR / "vendor" / "fish-agent" / "widget-1.2.1.js", "application/javascript; charset=utf-8")
            return

        if path == "/api/fish/agent/status":
            self._send_json(atelier_voice.fish_agent_status())
            return

        if path in ("/orb", "/orb.html"):
            self._send_file(STATIC_DIR / "orb.html", "text/html; charset=utf-8")
            return

        if path == "/manifest.json":
            self._send_file(STATIC_DIR / "manifest.json", "application/manifest+json; charset=utf-8")
            return

        if path == "/knowledge_manifest.json":
            self._send_file(db.BUNDLE_DIR / "site" / "knowledge_manifest.json", "application/json; charset=utf-8")
            return

        if path == "/knowledge_bundle.json.gz":
            self._send_file(db.BUNDLE_DIR / "site" / "knowledge_bundle.json.gz", "application/gzip")
            return

        if path.startswith("/art/"):
            rel_name = urllib.parse.unquote(path[len("/art/"):])
            safe_name = Path(rel_name).name
            if not safe_name or safe_name != rel_name:
                self.send_error(HTTPStatus.BAD_REQUEST, "Invalid art filename")
                return
            self._send_file(STATIC_DIR / "art" / safe_name)
            return

        if path.startswith("/pdfs/"):
            rel_name = urllib.parse.unquote(path[len("/pdfs/"):])
            safe_name = Path(rel_name).name
            if not safe_name or safe_name != rel_name:
                self.send_error(HTTPStatus.BAD_REQUEST, "Invalid PDF filename")
                return
            self._send_file(db.PAPERS_DIR / safe_name, "application/pdf", inline_name=safe_name)
            return

        if path == "/api/portfolio":
            if PORTFOLIO_PATH.is_file():
                data = json.loads(PORTFOLIO_PATH.read_text(encoding="utf-8"))
            else:
                data = {}
            self._send_json(data)
            return

        # --- df-math: GET /api/math/mistakes, /api/math/hint (atelier_tutor) ---
        if path.startswith("/api/math/"):
            import atelier_tutor

            with db.get_connection() as conn:
                res, code = atelier_tutor.api_get(conn, path, qs)
            self._send_json(res, status=code)
            return
        # --- end df-math ---

        if path.startswith("/api/study/"):
            with db.get_connection() as conn:
                res, code = atelier_study.api_get(conn, path, qs)
            self._send_json(res, status=code)
            return

        # --- r2-library: /api/lib2/* (honest search, courses, read anything, trail, XP, arXiv, ...) ---
        if path.startswith("/api/lib2/"):
            import atelier_lib2

            with db.get_connection() as conn:
                res, code = atelier_lib2.api_get(conn, path, qs)
            self._send_json(res, status=code)
            return
        if path.startswith("/read/"):  # pinned-answer links: open the studio reader at the cited page
            m_rd = re.match(r"^/read/(\d+)$", path)
            pg = qs.get("page", [""])[0]
            self.send_response(HTTPStatus.FOUND)
            self.send_header("Location", f"/?read={m_rd.group(1) if m_rd else ''}&page={pg if pg.isdigit() else ''}")
            self.end_headers()
            return
        # --- end r2-library ---

        if path == "/api/stats":
            with db.get_connection() as conn:
                self._send_json(db.get_stats(conn))
            return

        if path == "/api/graph":
            inc_vault = qs.get("include_vault", ["false"])[0].lower() == "true"
            with db.get_connection() as conn:
                data = (
                    jarvis_engine.get_combined_graph(conn, include_vault=True)
                    if inc_vault
                    else db.get_concept_graph(conn)
                )
            self._send_json(data)
            return

        if path == "/api/rag/stats":
            with db.get_connection() as conn:
                self._send_json(rag_engine.get_index_stats(conn))
            return

        if path == "/api/rag/search":
            q = qs.get("q", [""])[0]
            dom = qs.get("domain", [""])[0]
            top_k_raw = qs.get("top_k", ["12"])[0]
            top_k = int(top_k_raw) if top_k_raw.isdigit() else 12
            with db.get_connection() as conn:
                hits = rag_engine.hybrid_search(conn, q, top_k=min(top_k, 30), domain=dom)
            self._send_json({"query": q, "count": len(hits), "hits": hits})
            return

        if path == "/api/papers":
            year_val = None
            if qs.get("year", [""])[0].isdigit():
                year_val = int(qs["year"][0])
            has_pdf_raw = qs.get("has_pdf", [""])[0].lower()
            has_pdf = True if has_pdf_raw == "true" else (False if has_pdf_raw == "false" else None)
            stage_raw = qs.get("stage", [""])[0].strip()
            stage_val = int(stage_raw) if stage_raw in ("1", "2", "3", "4") else 0
            with db.get_connection() as conn:
                papers = db.query_papers(
                    conn,
                    q=qs.get("q", [""])[0],
                    domain=qs.get("domain", [""])[0],
                    subtopic=qs.get("subtopic", [""])[0],
                    resource_type=qs.get("resource_type", [""])[0],
                    year=year_val,
                    status=qs.get("status", [""])[0],
                    tag=qs.get("tag", [""])[0],
                    has_pdf=has_pdf,
                    stage=stage_val,
                    sort=qs.get("sort", ["roadmap"])[0],
                )
            self._send_json({"count": len(papers), "papers": papers})
            return

        m = re.match(r"^/api/papers/(\d+)$", path)
        if m:
            paper_id = int(m.group(1))
            with db.get_connection() as conn:
                paper = db.get_paper(conn, paper_id)
            if not paper:
                self._send_json({"error": "Not found"}, status=404)
                return
            self._send_json(paper)
            return

        m_txt = re.match(r"^/api/papers/(\d+)/text$", path)
        if m_txt:  # r2-library: serve pages from the page-text cache (fast reopen of big textbooks)
            try:
                import atelier_reader

                with db.get_connection() as conn:
                    cached = atelier_reader.cached_pages(conn, int(m_txt.group(1)))
                if cached:
                    self._send_json(cached)
                    return
            except Exception:
                pass
        if m_txt:
            paper_id = int(m_txt.group(1))
            with db.get_connection() as conn:
                paper = db.get_paper(conn, paper_id)
            if not paper:
                self._send_json({"error": "Not found"}, status=404)
                return
            if not paper.get("pdf_downloaded") or not paper.get("local_pdf_path"):
                self._send_json({"error": "Local PDF not available"}, status=404)
                return
            pdf_path = db.ROOT_DIR / paper["local_pdf_path"]
            if not pdf_path.is_file():
                self._send_json({"error": "PDF file missing on disk"}, status=404)
                return
            try:
                from pypdf import PdfReader  # type: ignore

                reader = PdfReader(str(pdf_path))
                pages = []
                for idx, page in enumerate(reader.pages, start=1):
                    txt = page.extract_text() or ""
                    pages.append({"page": idx, "text": txt.strip()})
                self._send_json(
                    {
                        "paper_id": paper_id,
                        "page_count": len(pages),
                        "pages": pages,
                    }
                )
            except Exception as exc:
                self._send_json({"error": f"Failed to extract PDF text: {exc}"}, status=500)
            return

        m_cit = re.match(r"^/api/papers/(\d+)/citations$", path)
        if m_cit:
            paper_id = int(m_cit.group(1))
            lim = qs.get("limit", ["200"])[0]
            with db.get_connection() as conn:
                if not db.get_paper(conn, paper_id):
                    self._send_json({"error": "Not found"}, status=404)
                    return
                self._send_json(db.get_citations(conn, paper_id, limit=int(lim) if lim.isdigit() else 200))
            return

        m_hl = re.match(r"^/api/papers/(\d+)/highlights$", path)
        if m_hl:
            paper_id = int(m_hl.group(1))
            with db.get_connection() as conn:
                paper = db.get_paper(conn, paper_id)
            if not paper or not paper.get("pdf_downloaded") or not paper.get("local_pdf_path"):
                self._send_json({"error": "Local PDF not available"}, status=404)
                return
            pdf_path = db.ROOT_DIR / paper["local_pdf_path"]
            if not pdf_path.is_file():
                self._send_json({"error": "PDF missing on disk"}, status=404)
                return
            try:
                self._send_json(rag_engine.extract_paper_highlights(pdf_path))
            except Exception as exc:
                self._send_json({"error": f"Failed to extract highlights: {exc}"}, status=500)
            return

        if path == "/api/export":
            fmt = qs.get("format", ["json"])[0].lower()
            year_val = int(qs["year"][0]) if qs.get("year", [""])[0].isdigit() else None
            stage_raw = qs.get("stage", [""])[0].strip()
            stage_val = int(stage_raw) if stage_raw in ("1", "2", "3", "4") else 0
            public_only = qs.get("public", [""])[0].lower() == "true"
            with db.get_connection() as conn:
                papers = db.query_papers(
                    conn,
                    q=qs.get("q", [""])[0],
                    domain=qs.get("domain", [""])[0],
                    subtopic=qs.get("subtopic", [""])[0],
                    resource_type=qs.get("resource_type", [""])[0],
                    year=year_val,
                    status=qs.get("status", [""])[0],
                    tag=qs.get("tag", [""])[0],
                    stage=stage_val,
                )
            if public_only:
                for p in papers:
                    p["notes"] = ""
                    p["rating"] = None
                    p["reading_status"] = "unread"
            if fmt == "bibtex":
                self._send_text(
                    db.to_bibtex(papers),
                    "application/x-bibtex; charset=utf-8",
                    filename="local_ai_rag_papers.bib",
                )
            elif fmt == "csv":
                self._send_text(
                    db.to_csv(papers),
                    "text/csv; charset=utf-8",
                    filename="local_ai_rag_papers.csv",
                )
            elif fmt == "rss":
                self._send_text(
                    db.to_rss(papers),
                    "application/rss+xml; charset=utf-8",
                    filename="reading_list.xml",
                )
            else:
                self._send_text(
                    json.dumps(papers, indent=2, ensure_ascii=False),
                    "application/json; charset=utf-8",
                    filename="local_ai_rag_papers.json",
                )
            return

        if path == "/api/app/version":
            self._send_json(updater.get_app_version())
            return

        if path == "/atelier_setup.js":  # r2-health
            self._send_file(STATIC_DIR / "atelier_setup.js", "application/javascript; charset=utf-8")
            return

        if path == "/api/update/settings":  # r2-health: GET returned 404 before
            if self._local():
                self._send_json({"ok": True, "auto_update": atelier_hub.load()["auto_update"]})
            return

        if path == "/api/update/status":
            self._send_json(atelier_hub.status(refresh=qs.get("refresh", [""])[0] in ("1", "true")))
            return

        if path == "/api/hub/info":
            if self._local():
                port = self.server.server_address[1]
                self._send_json(atelier_hub.info(port, str(self.server.server_address[0])))
            return

        m_ch = re.match(r"^/api/rag/chunk/(\d+)$", path)
        if m_ch:
            with db.get_connection() as conn:
                r = conn.execute("SELECT c.id, c.paper_id, c.page_number, c.chunk_index, c.text, p.title, p.domain "
                                 "FROM paper_chunks c JOIN papers p ON p.id = c.paper_id WHERE c.id = ?", (int(m_ch.group(1)),)).fetchone()
            if not r:
                self._send_json({"error": "Not found"}, status=404)
                return
            self._send_json({"chunk_id": r["id"], **{k: r[k] for k in ("paper_id", "page_number", "chunk_index", "text", "title", "domain")}})
            return

        if path == "/api/companion/events":
            self._sse_events(qs)
            return

        if path == "/api/companion/schedule":
            start_companion_services()
            with db.get_connection() as conn:
                self._send_json(atelier_scheduler.snapshot(conn))
            return

        if path == "/api/companion/timers":
            res, code = _timer_op({"op": "list"})
            self._send_json(res, status=code)
            return

        if path == "/api/companion/arxiv":
            with db.get_connection() as conn:
                self._send_json({"watches": atelier_scheduler.watches(conn), "new": atelier_scheduler.hits(conn, "new", 50),
                                 "recent": atelier_scheduler.hits(conn, "", 50), "last_run": db.get_meta(conn, "companion.arxiv_date")})
            return

        if path == "/api/companion/ambient":
            self._send_json(atelier_companion.ambient())
            return

        if path == "/api/jarvis/wake":
            self._send_json(atelier_wake.detector().status())
            return

        if path == "/api/companion/settings":
            self._send_json({**atelier_brain.load_settings(), "system_voices": atelier_voice.list_system_voices()})
            return

        if path == "/api/companion/briefing":
            ver = updater.get_app_version()
            with db.get_connection() as conn:
                briefing = jarvis_engine.get_companion_briefing(conn, update_summary=ver)
            self._send_json(briefing)
            return

        if path == "/api/companion/search":
            q = qs.get("q", [""])[0]
            top_k_raw = qs.get("top_k", ["8"])[0]
            top_k = min(int(top_k_raw), 25) if top_k_raw.isdigit() and int(top_k_raw) > 0 else 8
            with db.get_connection() as conn:
                res = jarvis_engine.companion_search(conn, q, top_k=top_k)
            self._send_json(res)
            return

        if path == "/api/jarvis/status":
            ollama_url = qs.get("ollama_url", ["http://127.0.0.1:11434"])[0]
            with db.get_connection() as conn:
                st = jarvis_engine.get_jarvis_status(conn, ollama_url=ollama_url)
            self._send_json(st)
            return

        if path == "/api/jarvis/sessions":
            sid = qs.get("id", [""])[0]
            with db.get_connection() as conn:
                if sid.isdigit():
                    msgs = jarvis_engine.get_session_messages(conn, int(sid))
                    self._send_json({"session_id": int(sid), "messages": msgs})
                else:
                    self._send_json({"sessions": jarvis_engine.list_sessions(conn)})
            return

        if path == "/api/jarvis/memory":
            st_filter = qs.get("status", [""])[0]
            with db.get_connection() as conn:
                items = jarvis_engine.list_memory(conn, status=st_filter)
            self._send_json({"items": items})
            return

        if path == "/api/vault/tree":
            with db.get_connection() as conn:
                jarvis_engine.ensure_default_vault(conn)
                docs = jarvis_engine.list_vault_docs(conn)
            self._send_json({"vault_dir": str(jarvis_engine.VAULT_DIR), "docs": docs})
            return

        if path == "/api/vault/note":
            id_raw = qs.get("id", [""])[0]
            title_q = qs.get("title", [""])[0]
            rel_q = qs.get("rel_path", [""])[0]
            with db.get_connection() as conn:
                note = jarvis_engine.read_vault_note(
                    conn,
                    doc_id=int(id_raw) if id_raw.isdigit() else None,
                    title=title_q or None,
                    rel_path=rel_q or None,
                )
            if not note:
                self._send_json({"error": "Note not found"}, status=404)
                return
            self._send_json(note)
            return

        if path == "/api/jarvis/vault":
            q = qs.get("q", [""])[0].strip()
            with db.get_connection() as conn:
                docs = jarvis_engine.list_vault_docs(conn)
                hits = jarvis_engine.hybrid_search_vault(conn, q, top_k=8) if q else []
            self._send_json({"docs": docs, "hits": hits})
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Endpoint not found")

    def _sse_events(self, qs: dict[str, list[str]]) -> None:
        start_companion_services()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.close_connection = True
        self.end_headers()
        hub = atelier_scheduler.hub
        q = hub.subscribe()

        def emit(name: str, data: dict[str, Any]) -> None:
            self.wfile.write(f"event: {name}\ndata: {atelier_scheduler.dumps(data)}\n\n".encode("utf-8"))
            self.wfile.flush()

        try:
            self.wfile.write(b"retry: 3000\n\n")
            emit("ping", {"ts": time.time(), "clients": hub.clients()})
            try:
                since = float(qs.get("since", ["0"])[0] or 0)
            except ValueError:
                since = 0.0
            if since > 0:
                for ev in hub.since(since):
                    emit("companion", ev)
            while True:
                try:
                    ev = q.get(timeout=15)
                except queue.Empty:
                    emit("ping", {"ts": time.time(), "clients": hub.clients()})
                    continue
                emit("companion", ev)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError, ValueError):
            pass
        finally:
            hub.unsubscribe(q)

    def do_PATCH(self) -> None:
        if not self._guard():
            return
        if self._memory_api("PATCH"):
            return
        m_mem = re.match(r"^/api/jarvis/memory/(\d+)$", self.path)
        if m_mem:
            try:
                body = self._read_json_body()
            except json.JSONDecodeError:
                self._send_json({"error": "Invalid JSON"}, status=400)
                return
            st = body.get("status", "done")
            with db.get_connection() as conn:
                updated = jarvis_engine.update_memory_status(conn, int(m_mem.group(1)), st)
            if not updated:
                self._send_json({"error": "Memory item not found"}, status=404)
                return
            self._send_json(updated)
            return

        m = re.match(r"^/api/papers/(\d+)$", self.path)
        if not m:
            self._send_json({"error": "Not found"}, status=404)
            return
        paper_id = int(m.group(1))
        try:
            body = self._read_json_body()
        except json.JSONDecodeError:
            self._send_json({"error": "Invalid JSON"}, status=400)
            return

        rating_arg: Any = ...
        if "rating" in body:
            r = body["rating"]
            if r is None or r == "":
                rating_arg = None
            elif isinstance(r, int) and 1 <= r <= 5:
                rating_arg = r
            else:
                self._send_json({"error": "rating must be 1..5 or null"}, status=400)
                return

        status_arg = body.get("reading_status")
        if status_arg is not None and status_arg not in ("unread", "reading", "read", "favorite"):
            self._send_json({"error": "Invalid reading_status"}, status=400)
            return

        with db.get_connection() as conn:
            updated = db.update_paper_user_fields(
                conn,
                paper_id,
                reading_status=status_arg,
                rating=rating_arg,
                notes=body.get("notes"),
                tags=body.get("tags"),
            )
        if not updated:
            self._send_json({"error": "Paper not found"}, status=404)
            return
        self._send_json(updated)

    def do_DELETE(self) -> None:
        if not self._guard():
            return
        if self._memory_api("DELETE"):
            return
        if self._voice_api("DELETE", {}):  # r2-voice
            return
        m_mem = re.match(r"^/api/jarvis/memory/(\d+)$", self.path)
        if m_mem:
            with db.get_connection() as conn:
                ok = jarvis_engine.delete_memory(conn, int(m_mem.group(1)))
            self._send_json({"deleted": ok}, status=200 if ok else 404)
            return
        m_vault = re.match(r"^/api/jarvis/vault/(\d+)$", self.path)
        if m_vault:
            with db.get_connection() as conn:
                ok = jarvis_engine.delete_vault_note(conn, int(m_vault.group(1)))
            self._send_json({"deleted": ok}, status=200 if ok else 404)
            return
        self._send_json({"error": "Not found"}, status=404)

    def do_POST(self) -> None:
        if not self._guard():
            return
        try:
            body = self._read_json_body()
        except json.JSONDecodeError:
            self._send_json({"error": "Invalid JSON"}, status=400)
            return

        if self._memory_api("POST", body if isinstance(body, dict) else {}):
            return
        if self._agent_api("POST", body):  # r2-agent
            return
        if self._sync_api("POST", body):  # df-sync
            return
        # --- df-view: POST /api/math/plot {"text", "seeds"?, "math"?} -> sampled plot data ---
        if self.path == "/api/math/plot":
            import atelier_plot

            self._send_json(atelier_plot.api(body if isinstance(body, dict) else {}))
            return
        # --- end df-view ---

        # --- r2-cmds: palette picks, prompt templates, fired-reminder snooze/done/undo ---
        if self.path in ("/api/palette/pick", "/api/palette/run", "/api/templates", "/api/companion/reminder-action"):
            import atelier_commands

            with db.get_connection() as conn:
                atelier_scheduler.ensure(conn)
                res = atelier_commands.api_post(conn, self.path, body if isinstance(body, dict) else {})
            if res is not None:
                self._send_json(res[0], status=res[1])
                return
        # --- end r2-cmds ---
        if self._voice_api("POST", body):  # r2-voice
            return
        if self._health_api("POST", body if isinstance(body, dict) else {}):  # r2-health
            return

        # --- r2-desk: local-only desk API ---
        if self.path.startswith("/api/desk/"):
            if not self._local():
                return
            import atelier_desk
            res, code = atelier_desk.api_post(self.path.split("?", 1)[0], body if isinstance(body, dict) else {})
            self._send_json(res, status=code)
            return
        # --- end r2-desk ---

        if self.path == "/api/fish/agent/session":
            status, d = atelier_voice.fish_agent_session()
            self._send_json(d, status=status)
            return

        # --- r2-presence: Claude Code hook events (watch only) and presence API ---
        if self.path.startswith("/api/presence/"):
            ppath = urllib.parse.urlsplit(self.path).path
            if ppath == "/api/presence/claude":
                import atelier_claudecode
                pset = atelier_presence.load_settings()
                if pset.get("claude_code"):
                    atelier_presence.ensure_started()
                    atelier_claudecode.handle(body if isinstance(body, dict) else {}, atelier_scheduler.publish, pset)
                self.send_response(HTTPStatus.NO_CONTENT)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            res = atelier_presence.api_post(ppath, body if isinstance(body, dict) else {}, self.server.server_address[1])
            if res is not None:
                self._send_json(res[0], status=res[1])
                return
        # --- end r2-presence ---

        if self.path == "/api/desktop/window":
            self._send_json(_desktop_window(body if isinstance(body, dict) else {}))
            return

        if self.path == "/api/companion/checkin":
            kind = str(body.get("kind") or "") if isinstance(body, dict) else ""
            ev = atelier_scheduler.trigger_checkin(kind=kind)
            self._send_json({"ok": True, "event": ev})
            return

        if self.path == "/api/app/update":
            apply_flag = bool(body.get("apply", True)) if isinstance(body, dict) else True
            res = updater.check_and_pull_update(apply=apply_flag)
            self._send_json(res)
            return

        if self.path == "/api/update/apply":
            self._send_json(atelier_hub.apply())
            return

        if self.path == "/api/update/settings":
            if self._local():
                if isinstance(body, dict) and "auto_update" in body:
                    atelier_hub.save({"auto_update": bool(body["auto_update"])})
                self._send_json({"ok": True, "auto_update": atelier_hub.load()["auto_update"]})
            return

        if self.path == "/api/hub/enable":
            if not self._local():
                return
            b = body if isinstance(body, dict) else {}
            try:
                if "host" in b:
                    atelier_hub.save({"hub_host": str(b["host"] or "0.0.0.0")})
                on = bool(b.get("enabled", True))
                atelier_hub.enable(on, rotate=bool(b.get("rotate")))
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=400)
                return
            bound, port = str(self.server.server_address[0]), self.server.server_address[1]
            if on:
                atelier_hub.start_lan(PaperDBHandler, port, bound)
            else:
                atelier_hub.stop_lan()
            self._send_json({"ok": True, **atelier_hub.info(port, bound)})
            return

        if self.path == "/api/app/sync-website":
            force_flag = bool(body.get("force", True)) if isinstance(body, dict) else True
            source_url = (body.get("source_url") or updater.SITE_BASE_URL) if isinstance(body, dict) else updater.SITE_BASE_URL
            res = updater.sync_knowledge_from_website(source_url=str(source_url), force=force_flag)
            self._send_json(res)
            return

        if self.path == "/api/vault/daily":
            with db.get_connection() as conn:
                note = jarvis_engine.ensure_daily_note(conn)
            self._send_json(note)
            return

        if self.path == "/api/vault/daily/append":
            txt = (body.get("text") or "").strip()
            if not txt:
                self._send_json({"error": "text is required"}, status=400)
                return
            with db.get_connection() as conn:
                note = jarvis_engine.append_daily_note(conn, txt)
            self._send_json(note)
            return

        if self.path == "/api/vault/rename":
            doc_id = body.get("doc_id")
            new_rel = (body.get("rel_path") or "").strip()
            if not doc_id or not new_rel:
                self._send_json({"error": "doc_id and rel_path are required"}, status=400)
                return
            try:
                with db.get_connection() as conn:
                    renamed = jarvis_engine.rename_vault_note(conn, int(doc_id), new_rel)
                self._send_json(renamed)
            except (FileNotFoundError, ValueError) as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path == "/api/jarvis/chat":
            msg = (body.get("message") or "").strip()
            if not msg:
                self._send_json({"error": "message is required"}, status=400)
                return
            session_id = body.get("session_id")
            ollama_model = (body.get("ollama_model") or "").strip()
            ollama_url = (body.get("ollama_url") or "http://127.0.0.1:11434").strip()

            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.close_connection = True
            self.end_headers()
            try:
                with db.get_connection() as conn:
                    for ev_name, payload in _presence_chat(jarvis_engine.stream_chat_events(  # r2-presence: mood tags
                        conn,
                        session_id=int(session_id) if session_id else None,
                        message=msg,
                        ollama_model=ollama_model,
                        ollama_url=ollama_url,
                        approvals=bool(body.get("approvals")),  # r2-agent: client shows approval cards
                    ), msg, session_id):
                        chunk = f"event: {ev_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
                        self.wfile.write(chunk)
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            return

        if self.path == "/api/jarvis/memory":
            content = (body.get("content") or "").strip()
            if not content:
                self._send_json({"error": "content is required"}, status=400)
                return
            with db.get_connection() as conn:
                item = jarvis_engine.add_memory(
                    conn,
                    content,
                    category=body.get("category") or "fact",
                    key=body.get("key") or "",
                    due_at=body.get("due_at") or "",
                )
            self._send_json(item, status=201)
            return

        if self.path == "/api/jarvis/vault/index":
            folder = (body.get("folder") or "").strip()
            if not folder:
                self._send_json({"error": "folder path is required"}, status=400)
                return
            try:
                with db.get_connection() as conn:
                    res = jarvis_engine.index_vault_folder(conn, folder, folder_label=body.get("label"))
                self._send_json(res)
            except FileNotFoundError as exc:
                self._send_json({"error": str(exc)}, status=404)
            return

        if self.path == "/api/jarvis/vault/upload":
            files = body.get("files") or []
            if not isinstance(files, list) or not files:
                self._send_json({"error": "files array is required"}, status=400)
                return
            folder_label = (body.get("label") or "uploaded-notes").strip()
            indexed = 0
            total_chunks = 0
            with db.get_connection() as conn:
                for f in files[:200]:
                    name = str(f.get("name") or "note.md").strip()
                    text = str(f.get("content") or "")
                    if not text.strip():
                        continue
                    title_m = re.search(r"^#\s+(.+)$", text, flags=re.MULTILINE)
                    title = title_m.group(1).strip() if title_m else Path(name).stem
                    res = jarvis_engine.index_markdown_content(
                        conn,
                        source_path=f"upload://{folder_label}/{name}",
                        rel_path=name,
                        title=title,
                        text=text,
                        folder_label=folder_label,
                    )
                    if res["status"] == "indexed":
                        indexed += 1
                        total_chunks += res["chunks"]
            self._send_json({"indexed_files": indexed, "new_chunks": total_chunks})
            return

        if self.path == "/api/companion/timers":
            res, code = _timer_op(body if isinstance(body, dict) else {})
            self._send_json(res, status=code)
            return

        if self.path == "/api/companion/reminders":
            start_companion_services()
            with db.get_connection() as conn:
                r = atelier_tools.run(conn, "add_reminder", body if isinstance(body, dict) else {})
            self._send_json({"ok": r["ok"], "summary": r["summary"], "result": r["result"]}, status=201 if r["ok"] else 400)
            return

        # --- df-math: POST /api/math/solve {"text", "steps"}, /api/math/hint {"session_id", "text", "action"} ---
        if self.path.startswith("/api/math/"):
            import atelier_tutor

            with db.get_connection() as conn:
                res, code = atelier_tutor.api_post(conn, self.path, body if isinstance(body, dict) else {})
            self._send_json(res, status=code)
            return
        # --- end df-math ---

        if self.path.startswith("/api/study/"):
            with db.get_connection() as conn:
                res, code = atelier_study.api_post(conn, self.path, body if isinstance(body, dict) else {})
            self._send_json(res, status=code)
            return

        if self.path.startswith("/api/lib2/"):  # r2-library
            import atelier_lib2

            with db.get_connection() as conn:
                res, code = atelier_lib2.api_post(conn, self.path, body if isinstance(body, dict) else {})
            self._send_json(res, status=code)
            return

        if self.path == "/api/companion/wake":
            atelier_scheduler.wake()
            self._send_json({"ok": True})
            return

        if self.path == "/api/companion/brief":
            start_companion_services()
            try:
                ev = atelier_scheduler.brief(push=bool(body.get("push", True)) if isinstance(body, dict) else True)
                self._send_json({"ok": True, "event": ev})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)[:200]}, status=500)
            return

        if self.path == "/api/companion/arxiv":
            op = str(body.get("op") or "") if isinstance(body, dict) else ""
            with db.get_connection() as conn:
                if op == "add" and str(body.get("query") or "").strip():
                    self._send_json({"ok": True, "watch": atelier_scheduler.add_watch(conn, str(body["query"]))}, status=201)
                elif op == "remove" and str(body.get("id") or "").isdigit():
                    self._send_json({"ok": atelier_scheduler.remove_watch(conn, int(body["id"]))})
                elif op == "seen":
                    ids = body.get("ids") if isinstance(body.get("ids"), list) else None
                    self._send_json({"ok": True, "marked": atelier_scheduler.mark_hits(conn, ids, "seen")})
                elif op == "run":
                    self._send_json({"ok": True, **atelier_scheduler.run_watches(conn)})
                else:
                    self._send_json({"ok": False, "error": "op must be add, remove, seen or run"}, status=400)
            return

        if self.path == "/api/jarvis/confirm-action":
            action = (body.get("action") or "").strip()
            params = body.get("params") or {}
            try:
                with db.get_connection() as conn:
                    if action in atelier_tools.CONFIRMED:
                        result = atelier_tools.execute_confirmed(conn, action, params)
                    else:
                        result = jarvis_engine.execute_confirmed_action(conn, action, params)
                extra: dict[str, Any] = {}
                try:  # r2-agent: timeline + "always allow" after the first yes
                    import atelier_trust

                    extra = atelier_trust.after_confirm(action, params, result, always=bool(body.get("always")))
                except Exception:
                    pass
                self._send_json({"ok": True, "action": action, "result": result, **extra})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=400)
            return

        if self.path == "/api/jarvis/transcribe":
            b64 = body.get("audio_base64") or ""
            if not b64:
                self._send_json({"error": "audio_base64 is required"}, status=400)
                return
            head, _, data = b64.partition(",") if b64.startswith("data:") else ("", "", b64)
            mime = (body.get("mime") or (head[5:].split(";")[0] if head else "") or "audio/webm").strip()
            try:
                raw_audio = base64.b64decode(data)
            except Exception:
                self._send_json({"error": "Invalid base64 audio"}, status=400)
                return
            if len(raw_audio) > 25 * 1024 * 1024:
                self._send_json({"error": "Audio clip too large"}, status=413)
                return
            self._send_json(atelier_voice.transcribe(raw_audio, suffix=body.get("suffix") or ".webm", mime=mime))
            return

        if self.path == "/api/jarvis/wake":
            b64 = str(body.get("audio_base64") or "") if isinstance(body, dict) else ""
            if not b64:
                self._send_json({"error": "audio_base64 is required"}, status=400)
                return
            try:
                raw_audio = base64.b64decode(b64.partition(",")[2] if b64.startswith("data:") else b64)
            except Exception:
                self._send_json({"error": "Invalid base64 audio"}, status=400)
                return
            if len(raw_audio) > 512 * 1024:
                self._send_json({"error": "Wake clip too large"}, status=413)
                return
            self._send_json(atelier_wake.detector().detect(raw_audio))
            return

        if self.path == "/api/companion/settings":
            if isinstance(body, dict) and "wake_model_path" in body:
                atelier_wake.reset()
            try:
                self._send_json(atelier_brain.save_settings(body if isinstance(body, dict) else {}))
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path == "/api/companion/tts":
            text = str(body.get("text") or "").strip()
            if not text:
                self._send_json({"error": "text is required"}, status=400)
                return
            out = atelier_voice.synthesize(text[:4000])
            if not out:
                self.send_response(HTTPStatus.NO_CONTENT)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            audio, mime = out
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(audio)))
            self.send_header("Cache-Control", "no-store")
            s = atelier_brain.load_settings()
            self.send_header("X-Atelier-FX", json.dumps({k: s.get(k) for k in ("voice_fx", "voice_fx_amount", "voice_pitch", "voice_room")}))
            self.end_headers()
            self._write_all(audio)
            return

        if self.path == "/api/companion/test":
            target = str(body.get("target") or "")
            try:
                if target == "brain":
                    st = atelier_brain.brain_status()
                    if not st.get("online"):
                        self._send_json({"ok": False, "detail": st.get("detail") or f"{st.get('label')} is not reachable"})
                        return
                    reply = atelier_brain.complete(
                        [{"role": "system", "content": "Reply with one short sentence."},
                         {"role": "user", "content": "Say hello as Atelier in under ten words."}],
                        max_tokens=40,
                    )
                    self._send_json({"ok": bool(reply.strip()), "detail": f"{st.get('label')}: {reply.strip()[:160]}"})
                elif target == "ears":
                    vs = atelier_voice.voice_status()
                    self._send_json({"ok": bool(vs.get("ears_ready")), "detail": vs.get("ears") + ("" if vs.get("ears_ready") else " — not ready (install faster-whisper, add a key, or pick another option)")})
                elif target == "voice":
                    vs = atelier_voice.voice_status()
                    out = atelier_voice.synthesize("A.T.E.L.I.E.R. is ready.")
                    if out:
                        self._send_json({"ok": True, "detail": f"{vs.get('voice')}: {len(out[0]) // 1024} KB {out[1]}"})
                    else:
                        vp = atelier_brain.load_settings().get("voice_provider")
                        detail = "voice is off" if vp == "off" else "no server audio; the app will use the browser voice"
                        if vp == "fish" and atelier_voice.FISH_LAST_ERROR.get("text"):
                            detail = atelier_voice.FISH_LAST_ERROR["text"]
                            if atelier_voice.FISH_LAST_ERROR.get("status") == 403:
                                detail += " [" + atelier_voice.fish_diagnose() + "]"
                            detail += " — using the browser voice for now"
                        self._send_json({"ok": vp in ("browser", "system"), "detail": f"{vs.get('voice')}: {detail}"})
                elif target in ("calendar", "mail"):
                    import atelier_connectors

                    self._send_json(atelier_connectors.test_calendar() if target == "calendar" else atelier_connectors.test_mail())
                elif target == "wake":
                    ws = atelier_wake.detector().status()
                    self._send_json({"ok": bool(ws.get("ready")), "detail": f"{ws.get('engine')}: {ws.get('detail')}"})
                else:
                    self._send_json({"error": "target must be brain, ears, voice, wake, calendar or mail"}, status=400)
            except Exception as exc:
                self._send_json({"ok": False, "detail": str(exc)[:200]})
            return

        if self.path == "/api/rag/ask":
            if not (body.get("question") or "").strip():
                self._send_json({"error": "question is required"}, status=400)
                return
            self._send_json(_rag_ask(body))
            return

        if self.path == "/api/rag/index":
            with db.get_connection() as conn:
                res = rag_engine.index_all_papers(conn, force=bool(body.get("force", False)))
                stats = rag_engine.get_index_stats(conn)
            self._send_json({**res, **stats})
            return

        if self.path == "/api/papers/arxiv":
            raw_id = (body.get("arxiv_id") or "").strip()
            m_id = re.search(r"([a-z-]+/\d{7}|\d{4}\.\d{4,5})", raw_id)
            if not m_id:
                self._send_json({"error": "Provide a valid arXiv ID or URL (e.g. 2404.16130)"}, status=400)
                return
            arxiv_id = m_id.group(1)
            try:
                api_url = f"https://export.arxiv.org/api/query?id_list={arxiv_id}"
                req = urllib.request.Request(api_url, headers={"User-Agent": "AtelierOfInquiry/1.0"})
                with urllib.request.urlopen(req, timeout=25) as resp:
                    root = ET.fromstring(resp.read())
                ns = {"atom": "http://www.w3.org/2005/Atom"}
                entry = root.find("atom:entry", ns)
                if entry is None:
                    self._send_json({"error": f"arXiv entry not found: {arxiv_id}"}, status=404)
                    return
                title = " ".join((entry.findtext("atom:title", "", ns) or "").split())
                summary = " ".join((entry.findtext("atom:summary", "", ns) or "").split())
                published = (entry.findtext("atom:published", "", ns) or "")[:10]
                authors = [
                    a.findtext("atom:name", "", ns)
                    for a in entry.findall("atom:author", ns)
                    if a.findtext("atom:name", "", ns)
                ]
                cat_el = entry.find("{http://arxiv.org/schemas/atom}primary_category")
                primary_cat = cat_el.attrib.get("term", "") if cat_el is not None else ""
                pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"
                local_pdf_path = ""
                pdf_downloaded = False
                pdf_size = None

                db.PAPERS_DIR.mkdir(parents=True, exist_ok=True)
                safe_name = arxiv_id.replace("/", "_") + ".pdf"
                out_pdf = db.PAPERS_DIR / safe_name
                pdf_req = urllib.request.Request(pdf_url, headers={"User-Agent": "AtelierOfInquiry/1.0"})
                with urllib.request.urlopen(pdf_req, timeout=45) as pdf_resp:
                    pdf_bytes = pdf_resp.read()
                if pdf_bytes[:5] == b"%PDF-":
                    out_pdf.write_bytes(pdf_bytes)
                    local_pdf_path = f"papers/{safe_name}"
                    pdf_downloaded = True
                    pdf_size = len(pdf_bytes)

                record = {
                    "arxiv_id": arxiv_id,
                    "title": title,
                    "authors": authors,
                    "published_date": published,
                    "primary_category": primary_cat,
                    "domain": body.get("domain") or atelier_scheduler.infer_domain(primary_cat, title, summary)[0],
                    "subtopic": body.get("subtopic") or ("" if body.get("domain") else atelier_scheduler.infer_domain(primary_cat, title, summary)[1]),
                    "abstract": summary,
                    "key_takeaway": summary[:230].rstrip() + ("..." if len(summary) > 230 else ""),
                    "abs_url": f"https://arxiv.org/abs/{arxiv_id}",
                    "pdf_url": pdf_url,
                    "local_pdf_path": local_pdf_path,
                    "pdf_downloaded": pdf_downloaded,
                    "pdf_size_bytes": pdf_size,
                    "tags": body.get("tags") or [],
                }
                with db.get_connection() as conn:
                    pid = db.upsert_paper(conn, record)
                    conn.commit()
                    if pdf_downloaded:
                        rag_engine.index_paper(conn, pid)
                        conn.commit()
                    paper = db.get_paper(conn, pid)
                self._send_json(paper, status=201)
            except Exception as exc:
                self._send_json({"error": f"Failed to fetch arXiv paper: {exc}"}, status=502)
            return

        if self.path != "/api/papers":
            self._send_json({"error": "Not found"}, status=404)
            return

        title = (body.get("title") or "").strip()
        if not title:
            self._send_json({"error": "title is required"}, status=400)
            return

        with db.get_connection() as conn:
            paper_id = db.upsert_paper(conn, body)
            conn.commit()
            paper = db.get_paper(conn, paper_id)
        self._send_json(paper, status=201)

    def do_PUT(self) -> None:
        if not self._guard():
            return
        if self.path == "/api/vault/note":
            try:
                body = self._read_json_body()
            except json.JSONDecodeError:
                self._send_json({"error": "Invalid JSON"}, status=400)
                return
            rel_path = (body.get("rel_path") or "").strip()
            content = body.get("content")
            if not rel_path or content is None:
                self._send_json({"error": "rel_path and content are required"}, status=400)
                return
            try:
                with db.get_connection() as conn:
                    note = jarvis_engine.save_vault_note(conn, rel_path, str(content))
                self._send_json(note)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path != "/api/portfolio":
            self._send_json({"error": "Not found"}, status=404)
            return
        try:
            body = self._read_json_body()
        except json.JSONDecodeError:
            self._send_json({"error": "Invalid JSON"}, status=400)
            return
        if not isinstance(body, dict):
            self._send_json({"error": "Expected JSON object"}, status=400)
            return
        PORTFOLIO_PATH.write_text(
            json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        self._send_json(body)


def start_background_sync(
    *, vault_interval_sec: int = 45, update_interval_sec: int = 300
) -> None:
    """Start idempotent daemon threads syncing watched Markdown vaults & checking updates."""
    global _SYNC_STARTED
    if _SYNC_STARTED:
        return
    _SYNC_STARTED = True

    def _run_update_check() -> None:
        atelier_hub.tick()

    def _initial_boot_sync() -> None:
        time.sleep(12)
        _run_update_check()

    def _loop() -> None:
        last_update_check = time.monotonic()
        while True:
            time.sleep(vault_interval_sec)
            try:
                with db.get_connection() as conn:
                    jarvis_engine.sync_watched_vaults(conn)
            except Exception:
                pass
            now = time.monotonic()
            if now - last_update_check >= update_interval_sec:
                last_update_check = now
                _run_update_check()

    threading.Thread(target=_initial_boot_sync, daemon=True, name="atelier-boot-update").start()
    threading.Thread(target=_loop, daemon=True, name="atelier-bg-sync").start()


def attach_hub(httpd: ThreadingHTTPServer) -> list[str]:
    """Call after creating a loopback-bound server: adds LAN listeners when the hub is enabled."""
    try:
        return atelier_hub.start_lan(PaperDBHandler, httpd.server_address[1], str(httpd.server_address[0]))
    except Exception as exc:
        print(f"[server] hub: {exc}")
        return []


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Local AI & RAG Paper Database Web UI")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    args.host = atelier_hub.bind_host(args.host)

    db.init_db()
    with db.get_connection() as conn:
        jarvis_engine.ensure_default_vault(conn)
    start_background_sync()
    start_companion_services()
    server = ThreadingHTTPServer((args.host, args.port), PaperDBHandler)
    if not atelier_hub.is_loopback(args.host) and args.host not in ("0.0.0.0", "::", "localhost"):
        lo = ThreadingHTTPServer(("127.0.0.1", args.port), PaperDBHandler)
        threading.Thread(target=lo.serve_forever, daemon=True, name="atelier-loopback").start()
    print(f"Serving Local AI & RAG Paper Database at http://{args.host}:{args.port}")
    if args.host != "127.0.0.1" and atelier_hub.load()["hub_enabled"]:
        print("Hub on: LAN clients need the token (GET /api/hub/info from this machine)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server.")
        server.shutdown()


if __name__ == "__main__":
    main()
