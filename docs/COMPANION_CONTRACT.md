# A.T.E.L.I.E.R. Companion — Build Contract

Upgrade the existing ferrofluid-orb companion (`#companion` HUD + `#jarvis`/`#atelier` console in `static/index.html`)
into a voice companion named **A.T.E.L.I.E.R.** (spoken and written in replies as "Atelier"; inspired by JARVIS-style
assistants, but its own character that never calls itself JARVIS). Its memory is the Atelier database
(`papers_db.sqlite`: library, notes vault, daily notes, margin notes, `jarvis_memory`). Brain / ears / voice choices
mirror Project Seneca (`/home/claude/sebasnyc/project-seneca-prototype/desktop/seneca_desktop/tutor_core.py`,
`voice_core.py`, `voice_window.py`, `fish_audio.py`).

## Ownership
| Fork | Files |
|---|---|
| A — providers | `atelier_brain.py`, `atelier_voice.py` |
| B — core + server | `atelier_companion.py`, `jarvis_engine.py` (delegate `stream_chat_events`; transcribe hook), `server.py`, `.gitignore` |
| C — UI | `static/index.html` |
| D — desktop/packaging | `app.py`, `requirements.txt` (new), `requirements-build.txt`, `ATELIER.spec`, `.github/workflows/windows-release.yml`, `README.md` |

Style: lean, minimal comments, short names, stdlib + numpy (+ optional psutil, keyring, faster_whisper with graceful fallback). Python 3.12.

## Persona (owned by A, `persona_prompt`)
A.T.E.L.I.E.R. is the resident intelligence of the Atelier of Inquiry — a night studio of violet ink, wisteria, Van Gogh
swirls and koi turning upstream (洄游, "the return"), watched over by Athena's owl. Keeper, archivist and chief of staff:
sharp competence and quiet anticipation, the temperament of a well-read artisan. Calm, precise, warm, dry understated wit;
literate but never purple (at most one image per reply). Addresses the user by name sparingly (never "sir" unless they
set honorific). Spoken-first: 1–3 sentences; for long answers a short spoken summary, a line `---`, then markdown detail.
Connects questions to the library/notes and cites `[Paper #ID, p. N]` / `[Vault: path]` only when used; never invents
citations; says plainly when something isn't in the database. Offers one next step when useful. Never claims to have
done an action the system didn't do.

## A — `atelier_brain.py`
```python
SETTINGS_PATH = db.ROOT_DIR / "companion_settings.json"
DEFAULTS: dict
SECRET_NAMES = ("openrouter_api_key", "cloud_api_key", "groq_api_key", "openai_api_key", "fish_api_key")
class BrainUnavailable(Exception): ...
load_settings() -> dict            # public: no secrets; adds has_<secret>: bool for each SECRET_NAMES
save_settings(patch: dict) -> dict # secrets in patch stored via keyring (service "ATELIER") else ROOT_DIR/".companion_secrets.json"; "" clears; validates like Seneca ProviderConfig (local=loopback http(s), cloud=https, OpenRouter free => model openrouter/free or *:free + max_price 0)
get_secret(name: str) -> str
persona_prompt(ctx: dict) -> str   # ctx keys: user_name, now (datetime), memories [str], agenda {reminders:[str], today:[str]}, library {papers, chunks}, ambient_line str
brain_status() -> dict             # {"provider","model","label","online": bool,"detail"}; cached ~10 s
stream_chat(messages: list[dict], *, temperature=0.4, max_tokens=900) -> Iterator[str]   # raises BrainUnavailable
complete(messages: list[dict], *, max_tokens=400) -> str
```
Settings (defaults): `user_name ""`, `honorific ""`, `brain_provider "local"` (local|openrouter|cloud|offline),
`local_base_url "http://127.0.0.1:11434/v1"`, `local_model ""` (auto: best installed chat model; skip embed models),
`openrouter_model "openrouter/free"`, `openrouter_free_only true`, `cloud_base_url "https://api.openai.com/v1"`, `cloud_model ""`,
`ears_provider "builtin"` (builtin|local|groq|openai|openrouter|browser|off), `builtin_whisper_model "base.en"`,
`ears_local_url "http://127.0.0.1:8000/v1"`, `ears_local_model "whisper-1"`, `groq_model "whisper-large-v3-turbo"`,
`openai_stt_model "whisper-1"`, `openrouter_stt_model "openai/whisper-large-v3"`,
`voice_provider "system"` (system|fish|browser|off), `system_voice ""`, `voice_rate 0` (-5..5), `fish_model "s2.1-pro-free"`
(s2.1-pro-free|s2.1-pro|s2-pro), `fish_voice ""`, `speak_replies true`, `hands_free false`, `wake_word "atelier"`,
`city "New York"`, `units "F"`, `site_url "https://sebasnyc.github.io/atelier-of-inquiry/"`.
Local + Ollama (port 11434 or `/api/tags` answers): use native `/api/chat` streaming with `num_ctx 8192`, `keep_alive "30m"`.
Other local servers (LM Studio etc.) and cloud/OpenRouter: OpenAI-compatible `POST {base}/chat/completions` with `stream:true`,
parse `data:` lines → `choices[0].delta.content`, `[DONE]`. OpenRouter headers `HTTP-Referer: https://sebasnyc.github.io/atelier-of-inquiry/`,
`X-Title: ATELIER`; free-only adds `"provider":{"max_price":{"prompt":0,"completion":0,"request":0}}`. Redirects not followed with keys.
Timeouts: connect/first byte 180 s for local, 60 s cloud. Labels: e.g. `"OLLAMA · qwen2.5:7b"`, `"OPENROUTER · free"`, `"CLOUD · gpt-4o-mini"`, `"OFFLINE"`.

## A — `atelier_voice.py`
```python
transcribe(audio: bytes, suffix=".webm", mime="audio/webm") -> dict   # {"text","provider"} | {"error","provider"}
synthesize(text: str) -> tuple[bytes, str] | None                      # None => client uses browser speechSynthesis
voice_status() -> dict    # {"ears": label, "ears_ready": bool, "voice": label, "voice_ready": bool, "wake_word": str, "hands_free": bool}
list_system_voices() -> list[str]
clean_for_speech(text: str) -> str   # strip markdown, citations [..], URLs, code; "e.g."→"for example"; collapse whitespace; ≤ 600 chars at sentence end
```
Ears: builtin = faster-whisper in-process (`builtin_whisper_model`, int8 cpu, vad_filter, beam 1, initial_prompt "Atelier");
local/groq(`https://api.groq.com/openai/v1`)/openai(`https://api.openai.com/v1`)/openrouter = OpenAI-compatible multipart
`POST {base}/audio/transcriptions` (file + model + response_format=json), Bearer key. browser/off → `{"error": ...}`.
Voice: system = Windows SAPI via PowerShell System.Speech → WAV (`system_voice` name, else first en-GB voice, else default; rate) ;
on non-Windows espeak-ng/espeak (`-v en-gb`) → WAV if present; else None. fish = `POST https://api.fish.audio/v1/tts` Bearer,
header `model`, JSON `{text, format:"mp3", latency:"normal", reference_id?}` → mp3 (validate like Seneca). browser/off → None.
Cache last 16 syntheses by hash. Never raise from transcribe/synthesize.

## B — `atelier_companion.py`
```python
ambient() -> dict
stream_turn(conn, session_id: int | None, message: str) -> Iterator[tuple[str, dict]]
```
`ambient()` → `{"now_iso","greeting","user_name","weather": {"ok":true,"city","temp","feels","high","low","condition","wind","rain_pct","unit"} | {"ok":false},
"vitals": {"cpu_pct","mem_pct","mem_used_gb","mem_total_gb"}, "agenda": {"reminders":[{"id","text"}], "today":[str]},
"brain": brain_status(), "voice": voice_status(), "library": {"papers","chunks","notes"}, "settings": load_settings()}`.
Weather via Open-Meteo (geocode `city`), 10-min cache, never raises. Vitals via psutil (fallback zeros).

`stream_turn` events (SSE via existing `/api/jarvis/chat`):
```
meta  {session_id, skill, retrieval_query, paper_sources, vault_sources, tool_events, pending_actions, ui_actions}
token {delta}
done  {session_id, message_id, mode, reply, speak, card, ui_actions}
```
`speak` = clean short spoken text; `card` = long markdown detail or null (split on `---`, else first 2 sentences spoken when reply > ~320 chars).
Strip wake word / filler first ("atelier," "hey atelier", "okay atelier", fuzzy: atelia, a tell ye, at elier). Deterministic skills
(must not false-trigger on ordinary questions): time/date, weather, status ("how are we doing", "system status"), briefing
("good morning", "brief me", "briefing"), remember/recall ("what do you remember about X"), reminders add/list/done,
timer ("set a timer for 10 minutes for tea"), rooms ("open the library/archive", "show the concept map/graph", "open my notes",
"open today's note", "open the website") + close, open paper #N, search the database ("search the library for X", "find papers on X" → card + sources),
plan today ("plan today: a, b, c" → today's daily note section "## Plan"; without items brain proposes top 3 from reminders), wrap up
("wrap up", "end of day" → brain summarises today's session + reflection into daily note "## Wrap-up"), sleep ("that's all", "rest", "stop listening"),
mute/unmute voice, theme, add arxiv (pending action, existing), help. Everything else → brain with RAG (reuse `_build_retrieval_query`,
`_relevant`, `rag_engine.hybrid_search`, `hybrid_search_vault`, `_search_margin_notes`), memory, agenda, session history; offline → `_offline_answer`.
Briefing/plan/wrap phrase via brain when online, else templates.

ui_actions: `set_theme{value}`, `open_paper{paper_id,page?}`, `open_room{room: library|graph|notes|daily|website}`, `close_room`,
`timer{seconds,label}`, `sleep`, `mute`, `unmute`, `refresh_ambient`.

## B — server endpoints
| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/companion/ambient` | – | ambient JSON |
| GET | `/api/companion/settings` | – | `load_settings()` + `system_voices` |
| POST | `/api/companion/settings` | partial | `load_settings()` / 400 `{error}` |
| POST | `/api/companion/tts` | `{text}` | 200 audio (`Content-Type` = mime) or 204 |
| POST | `/api/companion/test` | `{target: brain|ears|voice}` | `{ok, detail}` |
| POST | `/api/jarvis/transcribe` | `{audio_base64, suffix, mime}` | `atelier_voice.transcribe` result |
| POST | `/api/jarvis/chat` | `{message, session_id}` | SSE from `stream_turn` |
Guard all requests: `Host` must be 127.0.0.1/localhost/[::1] (any port) else 403; if `Origin` present it must be http(s) loopback else 403;
non-GET with a body must be `Content-Type: application/json` else 415.

## C — UI (static/index.html)
Companion HUD (docked ~485×840 window, `body.companion-hud-mode`) becomes orb-first; the full console view gets the same orb.
- Hero ferrofluid orb (~300 px tall in HUD): glossy black ferrofluid with Rosensweig spikes, violet rim light, ink droplets, hand-drawn
  dashed ellipses (like `ASIDE_SKETCH_SVG`), faint 洄游 watermark; motion per state: rest (slow breathing), listening (spikes follow mic level),
  thinking (orbiting ink, slow rotation), speaking (spikes follow TTS analyser). Theme-aware (Deep Plum / Daylight Ivory). Respects calm-motion.
- Marginalia around orb (Instrument Serif + IBM Plex Mono): time/date, weather, CPU/MEM hairline bars, brain/ears/voice labels, reminders count;
  state word in italic serif ("at rest", "listening", "thinking", "speaking") + mono hint ("Say “Atelier” · hold Space · click the orb").
- Transcript lines (YOU / A.T.E.L.I.E.R.) under orb; existing feed, search, capture, memory below (rail blocks collapsed by default).
- Voice loop: click orb or hold Space (when not typing) = push-to-talk; Esc stops speech; Hands-free toggle = always-on mic with VAD,
  utterance → `/api/jarvis/transcribe`, fuzzy wake word ("atelier") → command (rest of utterance or next utterance within 8 s);
  6 s follow-up window after a reply without wake word. MediaRecorder webm/opus. `ears_provider == "browser"` uses Web Speech if present.
- Spoken replies: POST `/api/companion/tts` → play via AudioContext + analyser; 204 → `speechSynthesis` (prefer en-GB voice).
- Rooms: optional in-app browser overlay inside the companion with tabs Library (`/#archive`), Concept Map (`/#graph`), Notes (`/#notes`),
  Daily (`/#daily`), Website (`settings.site_url`) + "Open full" (navigate main window) + close. Iframes lazy & kept alive. When the page is
  inside an iframe add `body.embedded-room` hiding the poster sheet/footer for compact rooms.
- Settings drawer "Brain · Ears · Voice" (Seneca-style): provider radio + fields per contract, key inputs (password; show "saved" when has_*),
  Test buttons (`/api/companion/test`), name, city/units, wake word, hands-free, speak replies. Replace the old Ollama model select.
- Handle all ui_actions; timers show a chip and speak on expiry.
- Relabel companion copy from "Obsidian vault" to the Atelier database (notes) where it's companion-facing.

## D — desktop
`app.py`: grant microphone (MediaAudioCapture) only for loopback origins via `featurePermissionRequested`/`setFeaturePermission`
and the PySide6 ≥6.8 `permissionRequested` API when present; deny everything else. Companion window a bit taller/wider if screen allows.
`requirements.txt` runtime deps (numpy, pypdf, PySide6, psutil, keyring; faster-whisper optional line). Build reqs + spec hiddenimports
(`atelier_brain`, `atelier_voice`, `atelier_companion`, psutil, keyring backends), CI installs psutil/keyring. README section: Companion setup
(brain/ears/voice options, Ollama quick start, OpenRouter free key, Groq/Fish keys, hands-free privacy note). `.gitignore` settings/secrets owned by B.

## v4 — main window companion (static/index.html, `#companion` / `#jarvis`)
- Theme: `window.applyAtelierTheme(name|"next", persist=true)` cycles Deep Plum → Daylight Ivory → Solarcore (`body.solarcore-theme`:
  cyan/amber variables, hue-shifted art). Same `localStorage["atelier.theme"]` key as the orb, restored on load, synced by `storage`
  event; `set_theme` ui_action and the command palette use it.
- Orb: passes `theme` and `fx {tool, alert}` to `AtelierOrb.render`; states rest/listening/thinking/speaking/sleep + tool/alert
  overlays as in ORB_CONTRACT v4 (auto-sleep after 10 min idle; hover/key wakes). Frame budget 60 fps active, 30 fps idle or calm
  motion, 12 fps asleep; paused when the view or document is hidden.
- Chat SSE `event: tool` → `.tool-chip` row in the reply meta (spinner/✓/✗ + summary) and `ATELIER.onTool()` (pulse + hint);
  `ATELIER.toolLabel(name, args)` gives the human label.
- Timers and push events: same client rules as the orb (server timers with `op:"cancel"`, client fallback; EventSource with
  `?since=`, dedupe, backoff, silent on 404). While the floating orb is alive (BroadcastChannel heartbeat < 5 s old) the main
  window shows push text but leaves chimes and speech to the orb.

## v4 — expected server events (implemented by the Python side)
`GET /api/companion/events` (SSE, `retry`, `event: ping`, `event: companion`, `?since=<ts>`): data
`{type: say|bubble|reminder|timer|brief|state, id, text, speak, ts, …}`; timer adds `timer_id, label, seconds`; brief adds `card`;
state adds `state` (`timer_set{timer}`, `timer_cancel{timer_id}`, `arxiv{new}`, `awake`, or an orb mode).
`GET/POST /api/companion/timers` (list; create `{seconds,label}`; cancel `{id, op:"cancel"}`).
