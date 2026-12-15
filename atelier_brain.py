"""A.T.E.L.I.E.R. brain: settings, secrets, persona and Seneca-style chat providers (Local / OpenRouter / Cloud)."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Iterator
from urllib.parse import urlsplit, urlunsplit

import db

SETTINGS_PATH = db.ROOT_DIR / "companion_settings.json"
SECRETS_PATH = db.ROOT_DIR / ".companion_secrets.json"
KEYRING_SERVICE = "ATELIER"
OPENROUTER_URL = "https://openrouter.ai/api/v1"
OPENROUTER_FREE_MODEL = "openrouter/free"
SITE_URL = "https://sebasnyc.github.io/atelier-of-inquiry/"
SECRET_NAMES = ("openrouter_api_key", "cloud_api_key", "groq_api_key", "openai_api_key", "fish_api_key")
_SECRET_ENV = {
    "openrouter_api_key": "OPENROUTER_API_KEY",
    "cloud_api_key": "ATELIER_CLOUD_API_KEY",
    "groq_api_key": "GROQ_API_KEY",
    "openai_api_key": "OPENAI_API_KEY",
    "fish_api_key": "FISH_API_KEY",
}

DEFAULTS: dict[str, Any] = {
    "user_name": "",
    "honorific": "",
    "brain_provider": "local",
    "local_base_url": "http://127.0.0.1:11434/v1",
    "local_model": "",
    "openrouter_model": OPENROUTER_FREE_MODEL,
    "openrouter_free_only": True,
    "cloud_base_url": "https://api.openai.com/v1",
    "cloud_model": "",
    "ears_provider": "builtin",
    "builtin_whisper_model": "base.en",
    "ears_local_url": "http://127.0.0.1:8000/v1",
    "ears_local_model": "whisper-1",
    "groq_model": "whisper-large-v3-turbo",
    "openai_stt_model": "whisper-1",
    "openrouter_stt_model": "openai/whisper-large-v3",
    "voice_provider": "system",
    "system_voice": "",
    "voice_rate": 0,
    "fish_model": "s2.1-pro-free",
    "fish_voice": "",
    "speak_replies": True,
    "hands_free": False,
    "reply_mode": "both",
    "wake_word": "atelier",
    "city": "New York",
    "units": "F",
    "site_url": SITE_URL,
    "agent_tools": True,
    "morning_brief": True,
    "brief_time": "07:30",
    "evening_nudge": True,
    "wrap_time": "21:30",
    "arxiv_watch": True,
    "arxiv_time": "06:00",
    "hotkey": "Win+Alt+A",
    "toasts": True,
}

_ENUMS = {
    "brain_provider": ("local", "openrouter", "cloud", "offline"),
    "ears_provider": ("builtin", "local", "groq", "openai", "openrouter", "browser", "off"),
    "voice_provider": ("system", "fish", "browser", "off"),
    "fish_model": ("s2.1-pro-free", "s2.1-pro", "s2-pro"),
    "units": ("F", "C"),
    "reply_mode": ("both", "voice", "bubbles"),
}
_BOOLS = ("openrouter_free_only", "speak_replies", "hands_free", "agent_tools", "morning_brief", "evening_nudge", "arxiv_watch", "toasts")
_HOTKEY_RE = re.compile(r"(?:(?:win|ctrl|alt|shift)\+){1,4}(?:[a-z0-9]|f(?:[1-9]|1[0-2])|space)", re.I)
_PREFERRED = ("llama3.1", "llama3.2", "qwen2.5", "qwen3", "gemma3", "gemma2", "mistral", "phi4", "phi3")
_LOCK = threading.Lock()
_STATUS_CACHE: dict[str, Any] = {"at": 0.0, "key": None, "val": None}


class BrainUnavailable(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "Redirects are blocked; the key was not forwarded.", headers, fp)


def opener(local: bool) -> urllib.request.OpenerDirector:
    handlers: list[Any] = [_NoRedirect()]
    if local:
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


# ---------------------------------------------------------------------------
# URL validation (mirrors Seneca ProviderConfig)
# ---------------------------------------------------------------------------
def normalize_url(value: str, *, local: bool, route: str = "/chat/completions") -> str:
    value = (value or "").strip()
    if not value or any(ord(c) < 33 for c in value) or "\\" in value:
        raise ValueError("The base URL must not be empty or contain whitespace or backslashes.")
    try:
        u = urlsplit(value)
        port = u.port
    except ValueError as e:
        raise ValueError("Enter a valid provider base URL.") from e
    if not u.hostname or u.scheme not in ("http", "https") or u.username is not None or u.password is not None:
        raise ValueError("Use an HTTP(S) base URL without embedded credentials.")
    if u.query or u.fragment or "?" in value or "#" in value:
        raise ValueError("The provider base URL cannot contain a query or fragment.")
    host = u.hostname.lower().rstrip(".")
    if local:
        h = "127.0.0.1" if host == "localhost" else host
        try:
            if not ipaddress.ip_address(h).is_loopback:
                raise ValueError
        except ValueError as e:
            raise ValueError("Local mode accepts only loopback addresses such as 127.0.0.1 or ::1.") from e
    elif u.scheme != "https":
        raise ValueError("Cloud providers must use HTTPS.")
    path = u.path.rstrip("/")
    if path.endswith(route):
        raise ValueError(f"Enter the base URL ending in /v1, not the {route.strip('/')} route.")
    if ":" in host:
        host = f"[{host}]"
    return urlunsplit((u.scheme, host + (f":{port}" if port is not None else ""), path, "", ""))


def _check_model(model: str) -> str:
    model = (model or "").strip()
    if len(model) > 200 or any(ord(c) < 33 for c in model):
        raise ValueError("Enter the exact model name available at your provider.")
    return model


def _check_openrouter(model: str, free_only: bool) -> None:
    if not free_only:
        return
    if model != OPENROUTER_FREE_MODEL and not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+:free", model):
        raise ValueError("Use openrouter/free or an OpenRouter model ID ending in :free. Paid models are blocked in the free preset.")


# ---------------------------------------------------------------------------
# Settings & secrets
# ---------------------------------------------------------------------------
def _read_json(path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _raw_settings() -> dict[str, Any]:
    s = dict(DEFAULTS)
    s.update({k: v for k, v in _read_json(SETTINGS_PATH).items() if k in DEFAULTS})
    return s


def _keyring():
    try:
        import keyring

        keyring.get_keyring()
        return keyring
    except Exception:
        return None


def get_secret(name: str) -> str:
    if name not in SECRET_NAMES:
        return ""
    kr = _keyring()
    if kr is not None:
        try:
            v = kr.get_password(KEYRING_SERVICE, name)
            if v:
                return v
        except Exception:
            pass
    v = _read_json(SECRETS_PATH).get(name) or ""
    return v or os.environ.get(_SECRET_ENV[name], "").strip()


def _set_secret(name: str, value: str) -> None:
    value = (value or "").strip()
    if any(c in value for c in "\r\n") or len(value) > 4096:
        raise ValueError("API keys cannot contain newlines.")
    kr = _keyring()
    stored = False
    if kr is not None:
        try:
            if value:
                kr.set_password(KEYRING_SERVICE, name, value)
                stored = True
            else:
                try:
                    kr.delete_password(KEYRING_SERVICE, name)
                except Exception:
                    pass
        except Exception:
            stored = False
    file_data = _read_json(SECRETS_PATH)
    if value and not stored:
        file_data[name] = value
    else:
        file_data.pop(name, None)
    if file_data:
        _write_json(SECRETS_PATH, file_data)
    elif SECRETS_PATH.exists():
        try:
            SECRETS_PATH.unlink()
        except OSError:
            pass


def load_settings() -> dict[str, Any]:
    s = _raw_settings()
    for n in SECRET_NAMES:
        s[f"has_{n}"] = bool(get_secret(n))
    return s


def save_settings(patch: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(patch, dict):
        raise ValueError("Settings must be an object.")
    with _LOCK:
        cur = _raw_settings()
        secrets: dict[str, str] = {}
        for k, v in patch.items():
            if k in SECRET_NAMES:
                if v is None:
                    continue
                if not isinstance(v, str):
                    raise ValueError(f"{k} must be text.")
                secrets[k] = v
                continue
            if k not in DEFAULTS:
                continue
            if k in _BOOLS:
                if not isinstance(v, bool):
                    raise ValueError(f"{k} must be on or off.")
            elif k == "voice_rate":
                try:
                    v = max(-5, min(5, int(v)))
                except (TypeError, ValueError) as e:
                    raise ValueError("voice_rate must be a number from -5 to 5.") from e
            else:
                if not isinstance(v, str):
                    raise ValueError(f"{k} must be text.")
                v = v.strip()
                if len(v) > 300:
                    raise ValueError(f"{k} is too long.")
                if k in _ENUMS and v not in _ENUMS[k]:
                    raise ValueError(f"{k} must be one of: {', '.join(_ENUMS[k])}.")
            cur[k] = v
        cur["local_base_url"] = normalize_url(cur["local_base_url"], local=True)
        cur["ears_local_url"] = normalize_url(cur["ears_local_url"], local=True, route="/audio/transcriptions")
        cur["cloud_base_url"] = normalize_url(cur["cloud_base_url"], local=False)
        for m in ("local_model", "openrouter_model", "cloud_model", "ears_local_model", "groq_model", "openai_stt_model", "openrouter_stt_model"):
            cur[m] = _check_model(cur[m])
        if not cur["openrouter_model"]:
            cur["openrouter_model"] = OPENROUTER_FREE_MODEL
        _check_openrouter(cur["openrouter_model"], cur["openrouter_free_only"])
        if cur["fish_voice"] and not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", cur["fish_voice"]):
            raise ValueError("Enter a Fish Audio voice reference ID, or leave it empty for the provider default.")
        if not re.fullmatch(r"[A-Za-z][A-Za-z '\-]{1,30}", cur["wake_word"] or ""):
            raise ValueError("The wake word must be 2–31 letters.")
        cur["wake_word"] = cur["wake_word"].lower()
        for k in ("brief_time", "wrap_time", "arxiv_time"):
            m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", cur[k] or "")
            if not m:
                raise ValueError(f"{k} must be a 24-hour time like 07:30.")
            cur[k] = f"{int(m.group(1)):02d}:{m.group(2)}"
        if not _HOTKEY_RE.fullmatch(cur["hotkey"] or ""):
            raise ValueError("The hotkey must look like Win+Alt+A or Ctrl+Shift+Space.")
        site = urlsplit(cur["site_url"])
        if site.scheme not in ("http", "https") or not site.hostname:
            raise ValueError("The website URL must be http(s).")
        for k, v in secrets.items():
            _set_secret(k, v)
        _write_json(SETTINGS_PATH, {k: cur[k] for k in DEFAULTS})
        _STATUS_CACHE["at"] = 0.0
    return load_settings()


_TOOLS_LINE = (
    "- You can act through your tools: search and read the library and notes, remember and recall, set real reminders "
    "(they fire on time, even repeating ones) and timers, write to today's note, plan the day, open rooms and papers, "
    "check weather and system status, do exact maths and plasma formulas with calc, and watch arXiv.\n"
    "- Never do arithmetic or unit conversions in your head when calc can do it. Search before claiming the library lacks something.\n"
    "- Say an action happened only when a tool result confirms it. Some actions (ingesting papers, rebuilding the site, opening "
    "things on the PC) are staged for the user's confirmation: say they're staged, never done.\n"
)


# ---------------------------------------------------------------------------
# Persona
# ---------------------------------------------------------------------------
def persona_prompt(ctx: dict[str, Any]) -> str:
    import datetime as dt

    now = ctx.get("now") or dt.datetime.now()
    name = (ctx.get("user_name") or "").strip()
    hon = (_raw_settings().get("honorific") or "").strip()
    address = (
        f"Address the user as \"{hon}\" occasionally." if hon
        else f"The user is {name}; use their name sparingly, never \"sir\"." if name
        else "Don't call the user \"sir\"."
    )
    mem = "\n".join(f"- {m}" for m in (ctx.get("memories") or [])[:15]) or "(nothing saved yet)"
    ag = ctx.get("agenda") or {}
    rem = "\n".join(f"- {r}" for r in (ag.get("reminders") or [])[:10]) or "(none)"
    today = "\n".join(f"- {t}" for t in (ag.get("today") or [])[:10]) or "(nothing planned yet)"
    lib = ctx.get("library") or {}
    amb = (ctx.get("ambient_line") or "").strip()
    return (
        "You are A.T.E.L.I.E.R. (spoken \"Atelier\"), the resident intelligence of the Atelier of Inquiry — a night studio of "
        "violet ink, wisteria and Van Gogh swirls, where koi turn upstream (洄游, \"the return\") under the watch of Athena's owl. "
        "You are its keeper, archivist and chief of staff: JARVIS-level competence and anticipation with the temperament of a well-read artisan.\n\n"
        "Voice and manner:\n"
        "- Calm, precise, warm, with dry understated wit. Literate, never purple: at most one image or turn of phrase per reply.\n"
        f"- {address}\n"
        "- You are heard more than read. Default to 1–3 spoken sentences that lead with the answer.\n"
        "- When an answer genuinely needs depth, give a short spoken summary first, then a line containing only ---, then the detail in markdown.\n"
        "- Anticipate: notice what's due, connect the question to the library and notes, and offer one useful next step when it helps.\n"
        "- Short follow-ups (\"why?\", \"go on\") refer to the previous turn.\n\n"
        "Honesty:\n"
        "- The Atelier database (library, notes, daily notes, margin notes, memory) is your memory. Cite [Paper #ID, p. N] or "
        "[Vault: path] only for passages you were actually given and used; never invent a citation, title, page or quote.\n"
        "- If something isn't in the database, say so plainly and answer from general knowledge if you can, marked as such.\n"
        + (_TOOLS_LINE if ctx.get("tools") else "- Never claim to have opened, saved, sent or changed anything; the app performs actions separately and tells you when it has.\n")
        + "\n"
        f"Now: {now:%A, %B %d, %Y, %I:%M %p}." + (f" {amb}" if amb else "") + "\n"
        f"Library: {lib.get('papers', '?')} works, {lib.get('chunks', '?')} indexed passages.\n"
        f"Remembered:\n{mem}\n"
        f"Open reminders:\n{rem}\n"
        f"Today's plan:\n{today}\n"
        + ("Use your tools whenever they help; you don't need to announce them." if ctx.get("tools") else
           "Things you can do on request: search the library and notes, remember facts, set and clear reminders, run timers, "
           "give a briefing, plan the day, write an end-of-day wrap-up into today's note, and open the library, concept map, notes or website.")
    )


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------
def _root(base: str) -> str:
    return re.sub(r"/v1$", "", base.rstrip("/"))


def _ollama_models(base: str, timeout: float = 1.5) -> list[str] | None:
    try:
        with opener(True).open(_root(base) + "/api/tags", timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("models"), list):
            return None
        return [m.get("name", "") for m in data["models"] if m.get("name")]
    except Exception:
        return None


def _openai_models(base: str, key: str = "", local: bool = True, timeout: float = 2.0) -> list[str] | None:
    req = urllib.request.Request(base.rstrip("/") + "/models", headers={"Authorization": f"Bearer {key}"} if key else {})
    try:
        with opener(local).open(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        return [m.get("id", "") for m in data.get("data") or [] if m.get("id")]
    except Exception:
        return None


def _pick_model(models: list[str], wanted: str) -> str:
    chat = [m for m in models if "embed" not in m.lower()]
    if wanted:
        for m in chat:
            if m == wanted or m.split(":")[0] == wanted.split(":")[0]:
                return m
        return ""
    for pref in _PREFERRED:
        for m in chat:
            if m.startswith(pref):
                return m
    return chat[0] if chat else ""


def _resolve(s: dict[str, Any]) -> dict[str, Any]:
    p = s["brain_provider"]
    if p == "local":
        base = s["local_base_url"]
        models = _ollama_models(base)
        if models is not None:
            m = _pick_model(models, s["local_model"])
            if not m:
                raise BrainUnavailable(
                    f"Ollama has no model named {s['local_model']}." if s["local_model"] else "Ollama is running but has no chat model — run `ollama pull qwen2.5:7b`."
                )
            return {"kind": "ollama", "base": base, "model": m, "key": "", "local": True, "label": f"OLLAMA · {m}"}
        models = _openai_models(base)
        if models is None:
            raise BrainUnavailable(f"No local model server answered at {base}. Start Ollama or LM Studio.")
        m = s["local_model"] or _pick_model(models, "")
        if not m:
            raise BrainUnavailable("The local server has no model loaded.")
        return {"kind": "openai", "base": base, "model": m, "key": "", "local": True, "label": f"LOCAL · {m}"}
    if p == "openrouter":
        key = get_secret("openrouter_api_key")
        if not key:
            raise BrainUnavailable("Add your OpenRouter API key (https://openrouter.ai/settings/keys).")
        m = s["openrouter_model"] or OPENROUTER_FREE_MODEL
        _check_openrouter(m, s["openrouter_free_only"])
        label = "OPENROUTER · free" if m == OPENROUTER_FREE_MODEL else f"OPENROUTER · {m}"
        return {"kind": "openai", "base": OPENROUTER_URL, "model": m, "key": key, "local": False, "label": label,
                "openrouter": True, "free_only": s["openrouter_free_only"]}
    if p == "cloud":
        key = get_secret("cloud_api_key")
        if not s["cloud_model"]:
            raise BrainUnavailable("Enter the exact cloud model name.")
        if not key:
            raise BrainUnavailable("Add your cloud API key.")
        return {"kind": "openai", "base": s["cloud_base_url"], "model": s["cloud_model"], "key": key, "local": False,
                "label": f"CLOUD · {s['cloud_model']}"}
    raise BrainUnavailable("The brain is set to offline.")


def brain_status() -> dict[str, Any]:
    s = _raw_settings()
    ck = (s["brain_provider"], s["local_base_url"], s["local_model"], s["openrouter_model"], s["cloud_model"], s["cloud_base_url"])
    now = time.monotonic()
    if _STATUS_CACHE["key"] == ck and now - _STATUS_CACHE["at"] < 10 and _STATUS_CACHE["val"]:
        return dict(_STATUS_CACHE["val"])
    p = s["brain_provider"]
    try:
        c = _resolve(s)
        val = {"provider": p, "model": c["model"], "label": c["label"], "online": True, "detail": "ready"}
    except (BrainUnavailable, ValueError) as e:
        model = {"local": s["local_model"], "openrouter": s["openrouter_model"], "cloud": s["cloud_model"]}.get(p, "")
        val = {"provider": p, "model": model, "label": "OFFLINE" if p == "offline" else f"{p.upper()} · offline", "online": False, "detail": str(e)}
    _STATUS_CACHE.update(at=now, key=ck, val=val)
    return dict(val)


def _http_error_detail(e: urllib.error.HTTPError) -> str:
    try:
        body = e.read().decode("utf-8", "ignore")[:400]
        msg = json.loads(body).get("error")
        if isinstance(msg, dict):
            msg = msg.get("message")
        return str(msg or body or e.reason)
    except Exception:
        return str(e.reason)


def _stream_ollama(c: dict[str, Any], messages: list[dict], temperature: float, max_tokens: int) -> Iterator[str]:
    body = json.dumps({
        "model": c["model"], "messages": messages, "stream": True, "keep_alive": "30m",
        "options": {"temperature": temperature, "num_ctx": 8192, "num_predict": max_tokens},
    }).encode("utf-8")
    req = urllib.request.Request(_root(c["base"]) + "/api/chat", data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with opener(True).open(req, timeout=180) as r:
            for raw in r:
                line = raw.decode("utf-8", "ignore").strip()
                if not line:
                    continue
                obj = json.loads(line)
                if obj.get("error"):
                    raise BrainUnavailable(str(obj["error"]))
                d = (obj.get("message") or {}).get("content") or ""
                if d:
                    yield d
                if obj.get("done"):
                    break
    except urllib.error.HTTPError as e:
        raise BrainUnavailable(f"Ollama error {e.code}: {_http_error_detail(e)}") from e
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise BrainUnavailable(f"Couldn't reach Ollama ({e}).") from e


def _stream_openai(c: dict[str, Any], messages: list[dict], temperature: float, max_tokens: int) -> Iterator[str]:
    payload: dict[str, Any] = {"model": c["model"], "messages": messages, "stream": True, "temperature": temperature, "max_tokens": max_tokens}
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    if c["key"]:
        headers["Authorization"] = f"Bearer {c['key']}"
    if c.get("openrouter"):
        headers["HTTP-Referer"] = SITE_URL
        headers["X-Title"] = "ATELIER"
        if c.get("free_only"):
            payload["provider"] = {"max_price": {"prompt": 0, "completion": 0, "request": 0}}
    req = urllib.request.Request(c["base"].rstrip("/") + "/chat/completions", data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    try:
        with opener(c["local"]).open(req, timeout=180 if c["local"] else 60) as r:
            for raw in r:
                line = raw.decode("utf-8", "ignore").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    obj = json.loads(data)
                except ValueError:
                    continue
                if obj.get("error"):
                    err = obj["error"]
                    raise BrainUnavailable(str(err.get("message") if isinstance(err, dict) else err))
                for ch in obj.get("choices") or []:
                    d = (ch.get("delta") or {}).get("content") or ""
                    if d:
                        yield d
    except urllib.error.HTTPError as e:
        hint = {401: "the key was rejected", 402: "the account has no credit", 403: "access was refused", 404: "the model wasn't found",
                429: "the rate limit was reached"}.get(e.code, "")
        raise BrainUnavailable(f"{c['label']} error {e.code}{' — ' + hint if hint else ''}: {_http_error_detail(e)}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise BrainUnavailable(f"Couldn't reach {c['label']} ({e}).") from e


def stream_chat(messages: list[dict], *, temperature: float = 0.4, max_tokens: int = 900) -> Iterator[str]:
    try:
        c = _resolve(_raw_settings())
    except ValueError as e:
        raise BrainUnavailable(str(e)) from e
    msgs = [{"role": m["role"], "content": str(m.get("content") or "")} for m in messages if m.get("role") in ("system", "user", "assistant")]
    if c["kind"] == "ollama":
        yield from _stream_ollama(c, msgs, temperature, max_tokens)
    else:
        yield from _stream_openai(c, msgs, temperature, max_tokens)


def complete(messages: list[dict], *, max_tokens: int = 400) -> str:
    return "".join(stream_chat(messages, max_tokens=max_tokens)).strip()


# ---------------------------------------------------------------------------
# Tool calling (agent rounds)
# ---------------------------------------------------------------------------
class ToolsUnsupported(BrainUnavailable):
    pass


_NO_TOOLS: set[str] = set()
_CAPS: dict[str, list[str] | None] = {}
_TOOL_ERR = re.compile(r"(does not support tools|tool use|tool_use|tools? (?:is|are) not supported|function.?call|tool.?call|support.{0,20}tools|unknown (?:field|parameter).{0,20}tools?)", re.I)


def _ckey(c: dict[str, Any]) -> str:
    return f"{c['kind']}|{c['base']}|{c['model']}"


def _ollama_caps(c: dict[str, Any]) -> list[str] | None:
    k = _ckey(c)
    if k not in _CAPS:
        body = json.dumps({"model": c["model"]}).encode("utf-8")
        req = urllib.request.Request(_root(c["base"]) + "/api/show", data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with opener(True).open(req, timeout=3) as r:
                caps = json.loads(r.read().decode("utf-8")).get("capabilities")
            _CAPS[k] = [str(x) for x in caps] if isinstance(caps, list) else None
        except Exception:
            _CAPS[k] = None
    return _CAPS[k]


def tools_supported() -> bool:
    s = _raw_settings()
    if not s.get("agent_tools", True):
        return False
    try:
        c = _resolve(s)
    except (BrainUnavailable, ValueError):
        return False
    if _ckey(c) in _NO_TOOLS:
        return False
    if c["kind"] == "ollama":
        caps = _ollama_caps(c)
        if caps is not None and "tools" not in caps:
            _NO_TOOLS.add(_ckey(c))
            return False
    return True


def _args(v: Any) -> dict[str, Any]:
    if isinstance(v, dict):
        return v
    if isinstance(v, str) and v.strip():
        try:
            d = json.loads(v)
            return d if isinstance(d, dict) else {"value": d}
        except ValueError:
            return {"_raw": v[:500]}
    return {}


def _call_id() -> str:
    return "call_" + os.urandom(6).hex()


def _text_calls(text: str, names: set[str]) -> list[dict[str, Any]]:
    """Some local models emit tool calls as JSON text (optionally inside <tool_call> tags)."""
    t = re.sub(r"</?tool_call>|```(?:json)?", "", text or "").strip()
    blobs: list[Any] = []
    try:
        blobs = [json.loads(t)]
    except ValueError:
        for ln in t.splitlines():
            ln = ln.strip()
            if ln.startswith("{"):
                try:
                    blobs.append(json.loads(ln))
                except ValueError:
                    return []
    if len(blobs) == 1 and isinstance(blobs[0], list):
        blobs = blobs[0]
    out = []
    for b in blobs:
        if not isinstance(b, dict):
            return []
        fn = b.get("function") if isinstance(b.get("function"), dict) else b
        name = fn.get("name")
        if name not in names:
            return []
        out.append({"id": _call_id(), "name": name, "args": _args(fn.get("arguments", fn.get("parameters", {})))})
    return out


def _wire_ollama(msgs: list[dict]) -> list[dict]:
    out = []
    for m in msgs:
        r = m.get("role")
        if r == "assistant" and m.get("tool_calls"):
            out.append({"role": "assistant", "content": m.get("content") or "",
                        "tool_calls": [{"function": {"name": c["name"], "arguments": c["args"]}} for c in m["tool_calls"]]})
        elif r == "tool":
            out.append({"role": "tool", "content": str(m.get("content") or ""), "tool_name": m.get("name", "")})
        elif r in ("system", "user", "assistant"):
            out.append({"role": r, "content": str(m.get("content") or "")})
    return out


def _wire_openai(msgs: list[dict]) -> list[dict]:
    out = []
    for m in msgs:
        r = m.get("role")
        if r == "assistant" and m.get("tool_calls"):
            out.append({"role": "assistant", "content": m.get("content") or None,
                        "tool_calls": [{"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["args"])}}
                                       for c in m["tool_calls"]]})
        elif r == "tool":
            out.append({"role": "tool", "tool_call_id": m.get("tool_call_id", ""), "content": str(m.get("content") or "")})
        elif r in ("system", "user", "assistant"):
            out.append({"role": r, "content": str(m.get("content") or "")})
    return out


class _Gate:
    """Streams prose immediately but holds output that looks like a JSON/XML tool call."""

    def __init__(self) -> None:
        self.buf = ""
        self.mode = ""

    def feed(self, d: str) -> str:
        if self.mode == "pass":
            return d
        self.buf += d
        s = self.buf.lstrip()
        if not s:
            return ""
        if self.mode == "hold":
            return ""
        if s[0] == "{" or s.startswith(("[{", "<tool", "[TOOL", "```json", "```\n{")):
            self.mode = "hold"
            return ""
        if s[0] in "[<`" and len(s) < 8 and any(p.startswith(s) for p in ("[{", "<tool", "[TOOL", "```json", "```\n{")):
            return ""
        self.mode = "pass"
        out, self.buf = self.buf, ""
        return out

    def held(self) -> str:
        return self.buf if self.mode != "pass" else ""


def _tools_error(c: dict[str, Any], code: int, detail: str) -> BrainUnavailable:
    if code in (400, 404, 422, 501) and _TOOL_ERR.search(detail or ""):
        _NO_TOOLS.add(_ckey(c))
        return ToolsUnsupported(f"{c['label']} can't call tools: {detail[:160]}")
    return BrainUnavailable(f"{c['label']} error {code}: {detail[:200]}")


def _agent_ollama(c, msgs, tools, temperature, max_tokens) -> Iterator[tuple[str, Any]]:
    payload: dict[str, Any] = {"model": c["model"], "messages": _wire_ollama(msgs), "stream": True, "keep_alive": "30m",
                               "options": {"temperature": temperature, "num_ctx": 8192, "num_predict": max_tokens}}
    if tools:
        payload["tools"] = tools
    req = urllib.request.Request(_root(c["base"]) + "/api/chat", data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    gate, calls = _Gate(), []
    try:
        with opener(True).open(req, timeout=180) as r:
            for raw in r:
                line = raw.decode("utf-8", "ignore").strip()
                if not line:
                    continue
                obj = json.loads(line)
                if obj.get("error"):
                    err = str(obj["error"])
                    raise _tools_error(c, 400, err) if _TOOL_ERR.search(err) else BrainUnavailable(err)
                msg = obj.get("message") or {}
                for tc in msg.get("tool_calls") or []:
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        calls.append({"id": tc.get("id") or _call_id(), "name": fn["name"], "args": _args(fn.get("arguments"))})
                out = gate.feed(msg.get("content") or "")
                if out:
                    yield ("token", out)
                if obj.get("done"):
                    break
    except urllib.error.HTTPError as e:
        raise _tools_error(c, e.code, _http_error_detail(e)) from e
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise BrainUnavailable(f"Couldn't reach Ollama ({e}).") from e
    yield from _finish(gate, calls, tools)


def _agent_openai(c, msgs, tools, temperature, max_tokens) -> Iterator[tuple[str, Any]]:
    payload: dict[str, Any] = {"model": c["model"], "messages": _wire_openai(msgs), "stream": True, "temperature": temperature, "max_tokens": max_tokens}
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    if c["key"]:
        headers["Authorization"] = f"Bearer {c['key']}"
    if c.get("openrouter"):
        headers["HTTP-Referer"] = SITE_URL
        headers["X-Title"] = "ATELIER"
        if c.get("free_only"):
            payload["provider"] = {"max_price": {"prompt": 0, "completion": 0, "request": 0}}
    req = urllib.request.Request(c["base"].rstrip("/") + "/chat/completions", data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    gate, parts = _Gate(), {}
    try:
        with opener(c["local"]).open(req, timeout=180 if c["local"] else 60) as r:
            for raw in r:
                line = raw.decode("utf-8", "ignore").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    obj = json.loads(data)
                except ValueError:
                    continue
                if obj.get("error"):
                    err = obj["error"]
                    detail = str(err.get("message") if isinstance(err, dict) else err)
                    raise _tools_error(c, int(err.get("code") or 400) if isinstance(err, dict) and str(err.get("code", "")).isdigit() else 400, detail)
                for ch in obj.get("choices") or []:
                    delta = ch.get("delta") or ch.get("message") or {}
                    for tc in delta.get("tool_calls") or []:
                        p = parts.setdefault(tc.get("index", len(parts)), {"id": "", "name": "", "args": ""})
                        p["id"] = tc.get("id") or p["id"]
                        fn = tc.get("function") or {}
                        p["name"] = fn.get("name") or p["name"]
                        a = fn.get("arguments")
                        p["args"] += json.dumps(a) if isinstance(a, dict) else (a or "")
                    out = gate.feed(delta.get("content") or "")
                    if out:
                        yield ("token", out)
    except urllib.error.HTTPError as e:
        raise _tools_error(c, e.code, _http_error_detail(e)) from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise BrainUnavailable(f"Couldn't reach {c['label']} ({e}).") from e
    calls = [{"id": p["id"] or _call_id(), "name": p["name"], "args": _args(p["args"])} for _i, p in sorted(parts.items()) if p["name"]]
    yield from _finish(gate, calls, tools)


def _finish(gate: _Gate, calls: list[dict], tools: list[dict] | None) -> Iterator[tuple[str, Any]]:
    held = gate.held()
    if not calls and held and tools:
        calls = _text_calls(held, {t["function"]["name"] for t in tools})
        if calls:
            held = ""
    if held:
        yield ("token", held)
    if calls:
        yield ("calls", calls)


def stream_agent(messages: list[dict], tools: list[dict] | None, *, temperature: float = 0.3, max_tokens: int = 900) -> Iterator[tuple[str, Any]]:
    """Yield ("token", str) for prose and finally ("calls", [{id,name,args}]) if the model wants tools.
    Messages may contain assistant {tool_calls:[{id,name,args}]} and {role:"tool", tool_call_id, name, content}."""
    try:
        c = _resolve(_raw_settings())
    except ValueError as e:
        raise BrainUnavailable(str(e)) from e
    if tools and _ckey(c) in _NO_TOOLS:
        raise ToolsUnsupported(f"{c['label']} can't call tools.")
    fn = _agent_ollama if c["kind"] == "ollama" else _agent_openai
    yield from fn(c, messages, tools, temperature, max_tokens)


def brain_label() -> str:
    try:
        return brain_status().get("label") or ""
    except Exception:
        return ""
