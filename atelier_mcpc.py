"""Connect any MCP server (#25): import a Claude-Desktop-style config, run servers over stdio (or streamable HTTP),
and expose their tools to the agent as mcp_<server>_<tool>.

Each tool is free (runs at once), ask (staged for the user's OK, like PC control) or off. The default follows the tool's own
annotations: readOnlyHint -> free, anything else -> ask. Imported servers start switched off; nothing runs until the user
turns one on. Tool output is third-party data and reaches the model wrapped as untrusted. Config: mcp_servers.json.
"""

from __future__ import annotations

import atexit
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import atelier_tools as T
import db

CFG_PATH = db.ROOT_DIR / "mcp_servers.json"
PROTO = "2025-06-18"
WARN_AT = 25
MAX_TOOLS = 128
NAME_RE = re.compile(r"[A-Za-z0-9_-]{1,40}")
PERMS = ("free", "ask", "off")
ACTION = "mcp_call"
_LOCK = threading.RLock()
_CLIENTS: dict[str, Any] = {}
_REGISTERED: set[str] = set()


class McpError(Exception):
    pass


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
def load() -> dict[str, Any]:
    try:
        d = json.loads(Path(CFG_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    s = d.get("servers") if isinstance(d, dict) else None
    return {"servers": s if isinstance(s, dict) else {}}


def save(cfg: dict[str, Any]) -> None:
    p = Path(CFG_PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def _entry(name: str, raw: Any) -> dict[str, Any]:
    if not NAME_RE.fullmatch(name or ""):
        raise ValueError("name must be letters, digits, - or _ (max 40)")
    if not isinstance(raw, dict):
        raise ValueError("server entry must be an object")
    url = raw.get("url") or raw.get("serverUrl")
    typ = str(raw.get("type") or raw.get("transport") or "").lower()
    out: dict[str, Any] = {}
    if url:
        if not isinstance(url, str) or not re.match(r"https?://[^\s/]+", url):
            raise ValueError("url must be http(s)")
        if typ == "sse":
            raise ValueError("old SSE transport isn't supported; use the server's /mcp (streamable HTTP) URL")
        hd = raw.get("headers") or {}
        if not isinstance(hd, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in hd.items()):
            raise ValueError("headers must map text to text")
        out.update(url=url.strip(), headers=hd)
    else:
        cmd = raw.get("command")
        if not isinstance(cmd, str) or not cmd.strip():
            raise ValueError("needs a command (or a url)")
        args = raw.get("args") or []
        if not isinstance(args, list) or not all(isinstance(a, (str, int, float)) for a in args):
            raise ValueError("args must be a list of text")
        env = raw.get("env") or {}
        if not isinstance(env, dict) or not all(isinstance(k, str) and isinstance(v, (str, int, float)) for k, v in env.items()):
            raise ValueError("env must map text to text")
        out.update(command=cmd.strip(), args=[str(a) for a in args], env={k: str(v) for k, v in env.items()})
        if isinstance(raw.get("cwd"), str) and raw["cwd"].strip():
            out["cwd"] = raw["cwd"].strip()
    t = raw.get("timeout")
    out["timeout"] = max(3, min(600, int(t))) if isinstance(t, (int, float)) and not isinstance(t, bool) else 30
    return out


def parse_import(text_or_obj: Any) -> dict[str, Any]:
    """Accepts Claude Desktop ({"mcpServers": {...}}), VS Code ({"servers": {...}}) or a bare {name: entry} map."""
    d = text_or_obj
    if isinstance(d, str):
        try:
            d = json.loads(d)
        except ValueError as e:
            raise ValueError(f"not valid JSON: {e}")
    if not isinstance(d, dict):
        raise ValueError("config must be a JSON object")
    m = d.get("mcpServers") if isinstance(d.get("mcpServers"), dict) else d.get("servers") if isinstance(d.get("servers"), dict) else d
    if isinstance(m.get("mcp"), dict) and isinstance(m["mcp"].get("servers"), dict):
        m = m["mcp"]["servers"]
    ok, bad = {}, []
    for name, raw in m.items():
        try:
            ok[str(name)] = _entry(str(name), raw)
        except (ValueError, TypeError) as e:
            bad.append({"name": str(name)[:40], "reason": str(e)})
    if not ok and not bad:
        raise ValueError("no servers found in that config")
    return {"servers": ok, "skipped": bad}


def import_config(text_or_obj: Any) -> dict[str, Any]:
    p = parse_import(text_or_obj)
    with _LOCK:
        cfg = load()
        added, updated = [], []
        for name, e in p["servers"].items():
            old = cfg["servers"].get(name)
            if old:
                keep = {k: old[k] for k in ("enabled", "perms", "cache") if k in old}
                cfg["servers"][name] = {**e, **keep}
                updated.append(name)
                stop(name)
            else:
                cfg["servers"][name] = {**e, "enabled": False, "perms": {}, "cache": []}
                added.append(name)
        save(cfg)
    sync_tools()
    return {"ok": True, "added": added, "updated": updated, "skipped": p["skipped"],
            "note": "Imported servers are off. Turn one on to start it." if added else ""}


def masked(e: dict[str, Any]) -> dict[str, Any]:
    out = {k: e.get(k) for k in ("command", "args", "url", "cwd", "timeout", "enabled", "error") if k in e}
    out["env"] = {k: "•••" for k in (e.get("env") or {})}
    out["headers"] = {k: "•••" for k in (e.get("headers") or {})}
    out["tools"] = [{"name": t["name"], "description": (t.get("description") or "")[:160], "perm": perm_of(e, t),
                     "read_only": bool((t.get("annotations") or {}).get("readOnlyHint"))} for t in e.get("cache") or []]
    return out


def perm_of(e: dict[str, Any], t: dict[str, Any]) -> str:
    p = (e.get("perms") or {}).get(t["name"])
    if p in PERMS:
        return p
    a = t.get("annotations") or {}
    return "free" if a.get("readOnlyHint") is True and a.get("destructiveHint") is not True else "ask"


def status() -> dict[str, Any]:
    cfg = load()
    n = len(_REGISTERED)
    return {"servers": {k: masked(v) for k, v in cfg["servers"].items()}, "tool_count": n,
            "warning": f"{n} MCP tools are on. Over {WARN_AT} makes small local models pick tools badly; switch some off."
            if n > WARN_AT else ""}


# ---------------------------------------------------------------------------
# Clients
# ---------------------------------------------------------------------------
class Stdio:
    def __init__(self, name: str, e: dict[str, Any]) -> None:
        self.name, self.e = name, e
        self.p: subprocess.Popen | None = None
        self.ids = iter(range(1, 1 << 30))
        self.wait: dict[int, queue.Queue] = {}
        self.err: list[str] = []
        self.lock = threading.Lock()

    def start(self) -> None:
        cmd = shutil.which(self.e["command"]) or self.e["command"]
        env = {**os.environ, **(self.e.get("env") or {})}
        flags = 0x08000000 if os.name == "nt" else 0
        try:
            self.p = subprocess.Popen([cmd, *self.e.get("args", [])], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, env=env, cwd=self.e.get("cwd") or None, creationflags=flags)
        except OSError as exc:
            raise McpError(f"couldn't start {self.e['command']}: {exc.strerror or exc}")
        threading.Thread(target=self._read, daemon=True, name=f"mcp-{self.name}").start()
        threading.Thread(target=self._drain, daemon=True, name=f"mcp-{self.name}-err").start()

    def alive(self) -> bool:
        return self.p is not None and self.p.poll() is None

    def _drain(self) -> None:
        for raw in self.p.stderr:  # type: ignore[union-attr]
            self.err = (self.err + [raw.decode("utf-8", "replace").rstrip()[:200]])[-5:]

    def _read(self) -> None:
        for raw in self.p.stdout:  # type: ignore[union-attr]
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            for m in msg if isinstance(msg, list) else [msg]:
                if not isinstance(m, dict):
                    continue
                if "method" in m and "id" in m:  # server -> client request: we offer nothing
                    res = {"roots": []} if m["method"] == "roots/list" else {} if m["method"] == "ping" else None
                    self._write({"jsonrpc": "2.0", "id": m["id"], **({"result": res} if res is not None else
                                                                   {"error": {"code": -32601, "message": "not supported"}})})
                elif "id" in m and m["id"] in self.wait:
                    self.wait[m["id"]].put(m)
        for q in list(self.wait.values()):
            q.put({"error": {"message": "server exited" + (f": {self.err[-1]}" if self.err else "")}})

    def _write(self, obj: Any) -> None:
        with self.lock:
            try:
                self.p.stdin.write(json.dumps(obj).encode("utf-8") + b"\n")  # type: ignore[union-attr]
                self.p.stdin.flush()  # type: ignore[union-attr]
            except (OSError, ValueError) as exc:
                raise McpError(f"server pipe closed: {exc}")

    def request(self, method: str, params: dict[str, Any], timeout: float) -> Any:
        i = next(self.ids)
        q: queue.Queue = queue.Queue()
        self.wait[i] = q
        try:
            self._write({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
            try:
                m = q.get(timeout=timeout)
            except queue.Empty:
                raise McpError(f"{self.name} didn't answer {method} within {int(timeout)} s")
        finally:
            self.wait.pop(i, None)
        if "error" in m:
            raise McpError(str((m["error"] or {}).get("message") or "error")[:300])
        return m.get("result") or {}

    def notify(self, method: str) -> None:
        self._write({"jsonrpc": "2.0", "method": method})

    def close(self) -> None:
        if self.p and self.p.poll() is None:
            try:
                self.p.stdin.close()  # type: ignore[union-attr]
                self.p.wait(2)
            except Exception:
                self.p.kill()


class Http:
    def __init__(self, name: str, e: dict[str, Any]) -> None:
        self.name, self.e = name, e
        self.sid = ""
        self.ids = iter(range(1, 1 << 30))

    def start(self) -> None:
        pass

    def alive(self) -> bool:
        return True

    def _post(self, obj: dict[str, Any], timeout: float) -> Any:
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": PROTO,
             **(self.e.get("headers") or {})}
        if self.sid:
            h["Mcp-Session-Id"] = self.sid
        req = urllib.request.Request(self.e["url"], data=json.dumps(obj).encode("utf-8"), headers=h, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                self.sid = r.headers.get("Mcp-Session-Id") or self.sid
                body = r.read().decode("utf-8", "replace")
                ctype = r.headers.get("Content-Type") or ""
        except urllib.error.HTTPError as exc:
            raise McpError(f"{self.name}: HTTP {exc.code}")
        except (urllib.error.URLError, OSError) as exc:
            raise McpError(f"can't reach {self.name}: {getattr(exc, 'reason', exc)}")
        if "id" not in obj:
            return None
        msgs = [json.loads(ln[5:]) for ln in body.splitlines() if ln.startswith("data:") and ln[5:].strip().startswith("{")] \
            if "event-stream" in ctype else [json.loads(body)] if body.strip() else []
        for m in msgs:
            if isinstance(m, dict) and m.get("id") == obj["id"]:
                if "error" in m:
                    raise McpError(str((m["error"] or {}).get("message") or "error")[:300])
                return m.get("result") or {}
        raise McpError(f"{self.name} sent no answer")

    def request(self, method: str, params: dict[str, Any], timeout: float) -> Any:
        return self._post({"jsonrpc": "2.0", "id": next(self.ids), "method": method, "params": params}, timeout)

    def notify(self, method: str) -> None:
        self._post({"jsonrpc": "2.0", "method": method}, 10)

    def close(self) -> None:
        pass


def client(name: str) -> Any:
    with _LOCK:
        c = _CLIENTS.get(name)
        if c is not None and c.alive():
            return c
        e = load()["servers"].get(name)
        if not e:
            raise McpError(f"no MCP server named {name}")
        c = (Http if e.get("url") else Stdio)(name, e)
        c.start()
        try:
            c.request("initialize", {"protocolVersion": PROTO, "capabilities": {},
                                     "clientInfo": {"name": "atelier", "version": "1"}}, e.get("timeout", 30))
            c.notify("notifications/initialized")
        except McpError:
            c.close()
            raise
        _CLIENTS[name] = c
        return c


def stop(name: str) -> None:
    with _LOCK:
        c = _CLIENTS.pop(name, None)
    if c:
        c.close()


@atexit.register
def stop_all() -> None:
    for n in list(_CLIENTS):
        stop(n)


def refresh(name: str) -> dict[str, Any]:
    """Start (if needed), list its tools and cache them so they register without starting the server next launch."""
    e = load()["servers"].get(name)
    if not e:
        raise ValueError(f"no MCP server named {name}")
    tools: list[dict[str, Any]] = []
    try:
        c = client(name)
        cur = None
        for _ in range(20):
            r = c.request("tools/list", {"cursor": cur} if cur else {}, e.get("timeout", 30))
            tools += [t for t in r.get("tools") or [] if isinstance(t, dict) and isinstance(t.get("name"), str)]
            cur = r.get("nextCursor")
            if not cur or len(tools) >= MAX_TOOLS:
                break
        err = ""
    except McpError as exc:
        err = str(exc)
    with _LOCK:
        cfg = load()
        s = cfg["servers"].get(name)
        if s is not None:
            if not err:
                s["cache"] = [{"name": t["name"][:64], "description": str(t.get("description") or "")[:1000],
                               "inputSchema": t.get("inputSchema") if isinstance(t.get("inputSchema"), dict) else {},
                               "annotations": t.get("annotations") if isinstance(t.get("annotations"), dict) else {}}
                              for t in tools[:MAX_TOOLS]]
            s["error"] = err
            save(cfg)
    sync_tools()
    return {"ok": not err, "error": err, "tools": [t["name"] for t in tools]}


# ---------------------------------------------------------------------------
# Agent tools
# ---------------------------------------------------------------------------
def tool_name(server: str, tool: str) -> str:
    n = re.sub(r"[^A-Za-z0-9_]", "_", f"mcp_{server}_{tool}")
    return n[:64]


def _props(schema: dict[str, Any]) -> tuple[dict[str, dict], tuple[str, ...]]:
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    clean = {k: v for k, v in list(props.items())[:30] if isinstance(k, str) and isinstance(v, dict)}
    req = tuple(r for r in schema.get("required") or [] if r in clean)
    return clean, req


def result_text(server: str, r: dict[str, Any]) -> str:
    parts = []
    for c in r.get("content") or []:
        if isinstance(c, dict):
            parts.append(str(c.get("text") or "") if c.get("type") == "text" else f"[{c.get('type', 'item')} omitted]")
    if not parts and r.get("structuredContent") is not None:
        parts.append(json.dumps(r["structuredContent"], ensure_ascii=False)[:3000])
    body = "\n".join(p for p in parts if p).strip()[:3000] or "(no output)"
    try:
        import atelier_connectors

        body = atelier_connectors.untrusted(f"MCP server {server}", body)
    except Exception:
        pass
    return ("error: " if r.get("isError") else "") + body


def call(server: str, tool: str, args: dict[str, Any]) -> str:
    e = load()["servers"].get(server)
    if not e or not e.get("enabled"):
        raise McpError(f"MCP server {server} is off")
    t = next((x for x in e.get("cache") or [] if x["name"] == tool), None)
    if t is None or perm_of(e, t) == "off":
        raise McpError(f"{tool} is switched off")
    r = client(server).request("tools/call", {"name": tool, "arguments": args or {}}, e.get("timeout", 30))
    return result_text(server, r)


def _make(server: str, t: dict[str, Any], perm: str):
    def fn(_conn, /, **kw: Any) -> dict:
        if perm == "ask":
            label = f"Run {t['name']} on MCP server {server}" + (f" with {json.dumps(kw, ensure_ascii=False)[:160]}" if kw else "")
            return {"result": f"staged for the user's confirmation: {label}. Not done yet.", "summary": "awaiting confirmation",
                    "pending_actions": [{"action": ACTION, "label": label, "params": {"server": server, "tool": t["name"], "args": kw}}]}
        try:
            return {"result": call(server, t["name"], kw), "summary": f"{server}: {t['name']}"}
        except McpError as exc:
            return {"result": f"error: {exc}", "summary": "MCP error"}
    return fn


def sync_tools() -> list[str]:
    """(Re)register cached tools of enabled servers; drop the rest."""
    with _LOCK:
        for n in _REGISTERED:
            T._REG.pop(n, None)
        _REGISTERED.clear()
        for server, e in load()["servers"].items():
            if not e.get("enabled"):
                continue
            for t in e.get("cache") or []:
                perm = perm_of(e, t)
                n = tool_name(server, t["name"])
                if perm == "off" or n in T._REG or len(_REGISTERED) >= MAX_TOOLS:
                    continue
                props, req = _props(t.get("inputSchema") or {})
                desc = f"[MCP {server}] {(t.get('description') or t['name'])[:400]}" + (T_NEEDS_OK if perm == "ask" else " Runs immediately.")
                T.tool(n, desc, props, req)(_make(server, t, perm))
                _REGISTERED.add(n)
        return sorted(_REGISTERED)


T_NEEDS_OK = " Needs the user's confirmation on screen: this only stages it, so say it's staged, never done."


@T.confirm_handler(ACTION)
def h_mcp_call(conn, params: dict) -> dict:
    try:
        return {"output": call(str(params.get("server") or ""), str(params.get("tool") or ""), params.get("args") or {})}
    except McpError as exc:
        raise ValueError(str(exc))


def set_server(name: str, body: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        cfg = load()
        e = cfg["servers"].get(name)
        if e is None:
            raise ValueError(f"no MCP server named {name}")
        if body.get("remove") is True:
            cfg["servers"].pop(name)
            save(cfg)
            stop(name)
            sync_tools()
            return {"ok": True, "removed": name}
        if "timeout" in body:
            try:
                e["timeout"] = max(3, min(600, int(body["timeout"])))
            except (TypeError, ValueError):
                raise ValueError("timeout must be seconds")
        perms = body.get("tools")
        if isinstance(perms, dict):
            e.setdefault("perms", {}).update({str(k)[:64]: v for k, v in perms.items() if v in PERMS})
        turned_on = body.get("enabled") is True and not e.get("enabled")
        if "enabled" in body:
            e["enabled"] = bool(body["enabled"])
            if not e["enabled"]:
                stop(name)
        save(cfg)
    if turned_on:
        r = refresh(name)
        return {"ok": r["ok"], "error": r["error"], "server": masked(load()["servers"][name]), **status()}
    sync_tools()
    return {"ok": True, "server": masked(load()["servers"][name]), **status()}


def api(op: str, body: dict[str, Any]) -> tuple[Any, int]:
    if op == "import":
        return import_config(body.get("config") if "config" in body else body), 200
    name = str(body.get("name") or "")
    if op == "server":
        return set_server(name, body), 200
    if op == "refresh":
        return refresh(name), 200
    return {"error": "Not found"}, 404


try:
    sync_tools()
except Exception as _exc:  # a broken config must never stop the app
    print(f"[mcp] {_exc}")
