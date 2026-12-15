# A.T.E.L.I.E.R. — tools, push events, hotkey, scheduler

## Agent loop
Regex skills in `atelier_companion.py` still answer first (time, weather, timers, reminders, rooms, plan, wrap-up, arXiv…).
Everything else goes to the brain. When `agent_tools` is on and the model supports tool calls (Ollama `/api/show`
capabilities, or detected from the first 400 "does not support tools" error), `_agent` runs up to 5 tool rounds via
`atelier_brain.stream_agent` (streams prose, collects `tool_calls`; local models that print `{"name":…}` /
`<tool_call>` JSON are parsed too). Otherwise it falls back to the plain RAG chat.

## Tools (`atelier_tools.py`)
| Tool | Args | Effect |
|---|---|---|
| search_library | query, k?, domain? | hybrid search over PDF passages |
| read_chunk | chunk_id \| paper_id (+page) | full passage / page / abstract |
| open_paper | paper_id, page? | ui_action `open_paper` |
| citations_for | paper (id or title), limit? | read-only "cites" / "cited by" lists from the `citations` table (`scripts/fetch_citations.py`) |
| search_notes | query | vault + daily + margin notes |
| remember / recall | fact, category? / query | `jarvis_memory` |
| add_reminder | text, when?, repeat? | scheduled reminder (fires on time) |
| list_reminders / complete_reminder | – / id \| text, stop_repeat? | |
| set_timer / cancel_timer / list_timers | seconds, label / id? / – | server-side timers |
| append_daily / plan_today | text / items[] | today's note |
| open_room | library\|graph\|notes\|daily\|website | ui_action `open_room` |
| get_time / get_weather / system_status | – / city? / – | |
| calc | expression | safe AST evaluator; sympy (if installed) for `solve`, `diff`, `x^2-4=0`, `5*eV to joule` |
| arxiv_watch_add / arxiv_updates | query / mark_seen?, check_now? | watch list + new hits |
| ingest_arxiv, rebuild_site, index_notes_folder, open_external | … | **staged only** → `pending_actions`, user confirms |

Plasma helpers inside `calc` (SI; n in m⁻³, T in eV, B in T): `debye_length(n_e,T_e)`, `plasma_frequency(n_e[,m,Z])` (rad/s),
`plasma_frequency_hz`, `cyclotron_frequency(B[,m,q])`, `gyroradius(m,v_perp,B[,q])`, `larmor_radius(T,B[,m,q])` (thermal),
`thermal_velocity(T[,m])`, `alfven_speed(B,n_i[,m_i])`, `plasma_beta(n,T,B)`, `plasma_parameter`, `coulomb_log`, `ev_to_k`, `k_to_ev`.
Constants: `q_e m_e m_p amu k_B eps0 mu0 c h hbar eV N_A G g`.

Confirmed actions: `POST /api/jarvis/confirm-action {action, params}` → `atelier_tools.CONFIRMED`
(`open_external`, `ingest_arxiv` with domain inferred from the arXiv category) else `jarvis_engine.execute_confirmed_action`.

## Chat SSE (`POST /api/jarvis/chat`) additions
- `event: tool` `{"name","args","status":"start"|"done","ok"?,"summary"?}` — emitted around each tool call (and once, `done`, for skills).
- A second `event: meta` (skill `"agent"`) arrives after tool rounds with merged `tool_events`, `pending_actions`, `ui_actions`, sources.
- `done` also carries `pending_actions` and `tool_events`.
- ui_action `timer` now has `id` and `"server": true`: show a countdown, don't ring locally (the push event rings).

## Push channel
`GET /api/companion/events` (SSE). On connect: `retry: 3000`, then `event: ping {"ts","clients"}`; pings every 15 s.
`?since=<ts>` replays up to the last 50 events. Payloads:
```
event: companion
data: {"type":"say"|"bubble"|"reminder"|"timer"|"brief"|"state","id","text","speak":bool,"ts", ...extra}
```
| type | extra |
|---|---|
| reminder | reminder_id, schedule_id, repeat, late |
| timer | timer_id, label, seconds, late |
| brief | card (markdown) |
| bubble | kind (`wrap_nudge`) |
| state | state: `timer_set` (timer) · `timer_cancel` (timer_id) · `arxiv` (new) · `hotkey` (action `listen`\|`toggle`) |

Other endpoints: `GET/POST /api/companion/timers` (`{op:"create",seconds|duration,label}`, `{op:"cancel",id?}`, `{op:"list"}`),
`GET /api/companion/schedule`, `POST /api/companion/reminders {text, when?, repeat?}`, `POST /api/companion/wake` (marks presence for the brief),
`POST /api/companion/brief {push}`, `GET /api/companion/arxiv`, `POST /api/companion/arxiv {op: add|remove|seen|run}`.

## Scheduler (`atelier_scheduler.py`)
Thread started by `server.start_companion_services()` (server.py main, app.py when it owns the port). Ticks every 1 s.
Tables: `companion_schedule`, `arxiv_watch`, `arxiv_hits`. Times: "at 5pm", "in 20 minutes", "tomorrow 9am", "friday at 3",
"dec 20 at 3pm", "every monday 8am", "every day at 7", "every weekday at 8", "every 2 hours". Missed reminders fire on start (`late`).
- Morning brief: once a day after `brief_time` (before 14:00) when a client is connected and the user is present
  (SSE connect / `POST /wake` in the last 3 min, or Windows input in the last 90 s).
- Evening nudge: once after `wrap_time` unless today's note already has `## Wrap-up`.
- arXiv watch: once a day after `arxiv_time`; default watch `cat:physics.plasm-ph AND (abs:tokamak OR abs:stellarator)`; count goes into the brief.

Settings (`companion_settings.json`): `agent_tools`, `morning_brief`, `brief_time` ("07:30"), `evening_nudge`, `wrap_time` ("21:30"),
`arxiv_watch`, `arxiv_time` ("06:00"), `hotkey` ("Win+Alt+A"), `toasts`.

## Desktop (app.py)
- Global hotkey (`hotkey`, default Win+Alt+A) via `RegisterHotKey` on its own message-loop thread (Windows only).
  Hidden orb → shown + `window` CustomEvent `atelier:hotkey {action:"listen"}`; visible → `{action:"toggle"}`. Same as a `state/hotkey` push.
  The orb client should start push-to-talk on `listen` and stop/start on `toggle`.
- Tray toasts for reminder/timer/brief (`QSystemTrayIcon.showMessage`), orb re-shown for reminders and timers.

## CLI
`cli.py ask …`, `cli.py calc …`, `cli.py remind …`, `cli.py schedule`, `cli.py arxiv-check [--add QUERY]`.
