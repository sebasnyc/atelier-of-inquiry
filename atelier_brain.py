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
}

_ENUMS = {
    "brain_provider": ("local", "openrouter", "cloud", "offline"),
    "ears_provider": ("builtin", "local", "groq", "openai", "openrouter", "browser", "off"),
    "voice_provider": ("system", "fish", "browser", "off"),
    "fish_model": ("s2.1-pro-free", "s2.1-pro", "s2-pro"),
    "units": ("F", "C"),
    "reply_mode": ("both", "voice", "bubbles"),
}
_BOOLS = ("openrouter_free_only", "speak_replies", "hands_free")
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
        site = urlsplit(cur["site_url"])
        if site.scheme not in ("http", "https") or not site.hostname:
            raise ValueError("The website URL must be http(s).")
        for k, v in secrets.items():
            _set_secret(k, v)
        _write_json(SETTINGS_PATH, {k: cur[k] for k in DEFAULTS})
        _STATUS_CACHE["at"] = 0.0
    return load_settings()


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
        "- Never claim to have opened, saved, sent or changed anything; the app performs actions separately and tells you when it has.\n\n"
        f"Now: {now:%A, %B %d, %Y, %I:%M %p}." + (f" {amb}" if amb else "") + "\n"
        f"Library: {lib.get('papers', '?')} works, {lib.get('chunks', '?')} indexed passages.\n"
        f"Remembered:\n{mem}\n"
        f"Open reminders:\n{rem}\n"
        f"Today's plan:\n{today}\n"
        "Things you can do on request: search the library and notes, remember facts, set and clear reminders, run timers, "
        "give a briefing, plan the day, write an end-of-day wrap-up into today's note, and open the library, concept map, notes or website."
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
