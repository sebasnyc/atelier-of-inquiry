# A.T.E.L.I.E.R. Floating Orb — Build Contract

The companion lives on its own on the desktop like Seneca's avatar (`project-seneca-prototype/desktop/seneca_desktop/window.py`
CompanionWindow + `companion_hud.py` + `quick_chat.py`): a frameless, transparent, always-on-top ferrofluid orb you can drag
anywhere, with **Type** and **Hold mic** controls. You can speak or type to it; it answers with audio, chat bubbles, or both
(`reply_mode`). The full Atelier app (library, concept map, notes, daily, website, settings) opens in the main window on demand.
Backend from `docs/COMPANION_CONTRACT.md` is unchanged and reused.

## Ownership
| Fork | Files |
|---|---|
| E — orb page | `static/orb.html` (new, single self-contained file) |
| F — desktop + glue | `app.py`, `server.py`, `atelier_brain.py` (add `reply_mode` only), `static/index.html` (small: reply-style option in settings drawer + hash routes), `ATELIER.spec`/README only if needed |

## Page `GET /orb` → `static/orb.html`
- `html, body` background fully transparent; no page chrome, no scrollbars. Works in plain Chromium too (dev) — then window ops just no-op.
- Layout, bottom-up: orb canvas (~200×200 CSS px, centered at bottom above the controls), a control row (`Type`, `Hold mic`, `⋯`),
  and above the orb a bubble column (max width ~340 px). Typed input bar slides in above the controls when `Type` is pressed
  (Enter sends, Esc closes).
- Bubbles: user bubbles right-aligned, A.T.E.L.I.E.R. bubbles left-aligned with a tail toward the orb; tokens stream into the
  bubble; markdown (bold, italics, lists, code, links) + `[Paper #N, p. M]` citations as chips (click → window op `open`
  with `hash "#paper/N/M"`). Pending actions (from meta) render as Confirm/Cancel inside the bubble (POST `/api/jarvis/confirm-action`).
  Bubbles fade ~14 s after the reply finishes unless hovered/pinned; a small "history" toggle shows the last ~20 bubbles of the
  session. When nothing is visible the window collapses back to the orb.
- reply_mode (from `/api/companion/settings`): `"both"` (default) bubbles + speech; `"voice"` speech only (show a transient
  one-line caption, no persistent bubble); `"bubbles"` text only. Voice input and typed input both follow reply_mode.
- Voice: hold the mic button or hold Space while the orb window is focused = push-to-talk; click the orb = toggle talk (stop on
  silence); hands-free wake word "atelier" when `settings.hands_free` (same VAD/fuzzy wake/follow-up window behaviour as the
  `#companion` HUD); Esc stops speech. Capture 16 kHz mono WAV → `POST /api/jarvis/transcribe {audio_base64, suffix:".wav", mime:"audio/wav"}`.
  TTS: `POST /api/companion/tts {text: done.speak}` → play via AudioContext analyser (orb follows it); 204 → `speechSynthesis` (prefer en-GB) unless voice off.
- Orb: port the ferrofluid renderer from `static/index.html` (`/* ---------- ferrofluid orb ---------- */`, uneven glossy spikes,
  violet rim, ink droplets, dashed orbits) onto a transparent canvas — no background panel, a soft violet glow only. States:
  rest / listening / thinking / speaking + tiny state word under/over the orb in Instrument Serif italic. Theme follows
  `localStorage` theme if any else Deep Plum.
- `⋯` menu: Open Atelier (`#archive`), Concept Map (`#graph`), Notes (`#notes`), Today (`#daily`), Website (`#room/website`),
  Settings (`#companion/settings`), Reply style (cycle both/voice/bubbles → POST settings), Hands-free toggle, New conversation, Hide orb.
- ui_actions from meta: `open_room{room}` → window op `open` with hash `#room/<room>`; `open_paper` → `#paper/<id>/<page>`;
  `timer` → timer chip near orb + chime + spoken/bubbled "Your <label> timer is up."; `set_theme`, `sleep`, `mute`/`unmute`,
  `cancel_timer`, `refresh_ambient`; `meta.skill == "wake"` → "Yes?" and listen.
- Session: keep `session_id` from meta in `sessionStorage`; "New conversation" clears it.

## Window ops (server ↔ Qt)
`POST /api/desktop/window` JSON, returns `{"ok": true}` in the desktop app, `{"ok": false}` otherwise (never errors in browser dev):
| body | Qt behaviour |
|---|---|
| `{"action":"size","w":W,"h":H}` | resize the orb window to W×H CSS px, keeping the orb visually fixed (bottom edge and horizontal centre anchored), clamped to the screen work area |
| `{"action":"drag_zone","x":X,"y":Y,"w":W,"h":H}` | page rect (CSS px, relative to window) where a left-press + move >5 px starts `windowHandle().startSystemMove()`; a click without movement passes through to the page |
| `{"action":"open","hash":"#archive"}` | show/raise the main Atelier window at that hash (any of `#archive #graph #notes #daily #companion #atelier #room/<name> #paper/<id>[/<page>] #companion/settings`) |
| `{"action":"hide"}` | hide the orb (tray brings it back) |
| `{"action":"focus"}` | activate the orb window so it receives keyboard input (Type pressed) |
Page sends `size` + `drag_zone` on load and whenever its layout changes. Collapsed ≈ 230×290; expanded up to ≈ 380×640.
`server.py` exposes `DESKTOP_HOOKS: dict[str, callable]` that `app.py` fills; handler calls the hook (Qt side marshals onto the GUI
thread with a queued Signal). Same loopback guard as all other routes.

## Desktop (app.py)
- `OrbWindow(QWidget)`: `Tool | FramelessWindowHint | WindowStaysOnTopHint`, `WA_TranslucentBackground`, `WA_ShowWithoutActivating`;
  `QWebEngineView` with transparent page background (`QColor(0,0,0,0)`), loads `{base}/orb`; mic permission same loopback-only rule;
  no context menu except ours; position persisted (QSettings) and clamped on screen changes; default bottom-right above the taskbar.
- Launch default: the orb (not the docked HUD). `#companion` IPC/tray/shortcut → show orb. Tray menu: Show/Hide Orb, Open Atelier
  (library), Concept Map, Notes, Today, Website, Settings, Pin main window on top, Sync & Updates, Quit. Main window opens only on demand.
- Main window `index.html` routes: `#room/<name>` → companion/console view with that room open; `#paper/<id>[/<page>]` →
  archive + `openReader(id, page)`; `#companion/settings` → companion view with settings drawer open.
- `atelier_brain.DEFAULTS["reply_mode"] = "both"` validated in (`both`,`voice`,`bubbles`); settings drawer gets a "Replies" radio.

## v4 — Atelier HUD (orb.html)
**States.** Base modes `rest · listening · thinking · speaking · sleep` (one at a time, `setMode`). Overlays, layered on any base:
`tool` (cyan data-ring pulse, fx.tool decays over ~1.4 s, re-armed by each `tool` event) and `alert` (amber halo + shock rings,
held ≥ 8 s or until Esc). `setMode("tool")` / `setMode("alert")` map to the overlays. All transitions are smoothed inside the renderer
(state weights + integrated clocks), never cut. Auto-sleep after 8 min idle at rest with no timers/alerts; any hover, key, click or
push event wakes it (`awake` state event too). `Z` / menu → sleep manually (clears queued push speech).
State word: at rest / listening / thinking / speaking / working / reminder / asleep.

**Themes.** `plum` (Deep Plum, stored as `"dark"`), `ivory` (Daylight Ivory), `solarcore` (cyan = light/data, amber = sun/power,
glowing amber reactor core). Persisted in `localStorage["atelier.theme"]` (JSON string `"dark"|"ivory"|"solarcore"`), shared with
index.html and synced across windows by the `storage` event. `?theme=` overrides without persisting. `set_theme{value}` ui_action /
menu Theme item switch it. Python `sk_theme` currently only emits dark/ivory — it should also accept "solarcore".

**HUD.** Glass bubbles (gradient + backdrop blur) with a streaming caret; amber "REMINDER" bubbles; tool-chip row above the orb
(spinner → ✓/✗ + summary, max 4, fade 4.5 s); timer ring (SVG arcs around the orb, one per timer, blink < 10 s) + timer chips
(× cancels); status line (brain label + online dot, reminders count in title).

**Push events.** `EventSource("/api/companion/events?since=<last ts>")`, listens for `event: companion` (ignores `ping`).
Dedupe by `type:id` (last 300). say/brief(+card after `---`)/bubble → bubble; say/brief/reminder speak when `speak` and not muted
and the event is < 15 min old, queued until the orb is idle (rest/sleep). reminder → chime + alert + amber bubble. timer → fire
(chime, alert, "timer done" line) by `timer_id ?? id`; `status:"cancel*"` removes; `due_ts` upserts. state: `timer_set{timer}`,
`timer_cancel{timer_id}`, `arxiv{new}` (chip), `awake`, else a mode (transient modes revert after 15 s). Errors → close, probe the
URL: 404/405/501 → silent retry in 10 min; else backoff `min(60 s, 2^n s)` ± 20 %. The orb posts `{orb: Date.now()}` on
`BroadcastChannel("atelier-companion")` every 2 s so the main window doesn't double-speak.

**Chat tools.** `/api/jarvis/chat` SSE `event: tool {name,args,status:"start"|"done",ok?,summary?}` → chip + fx.tool pulse; unknown
events ignored; if no `tool` events streamed, `meta.tool_events` become chips.

**Timers.** `GET /api/companion/timers` (array or `{timers:[{id,text|label,due_ts(s)}]}`) → server mode; create = POST
`{seconds,label}`; cancel = POST `{id, op:"cancel", action:"cancel"}`; `timer` ui_action with `server:true`/`id` → just resync.
Endpoint missing → client-side timers. Server timers fire locally only if the event stream is down or > 4 s late.

**Keys / a11y.** Space hold = PTT, Enter on focused orb = talk, Esc = clear alert / stop speech + queued speech / cancel capture /
close menu, `/` or `T` type, `M` mute, `Z` sleep, right-click = menu (arrow keys navigate). ARIA roles on canvas (button), menu,
bubbles (`aria-live`). Rendering: 60 fps active, 30 fps idle/reduced-motion, 12 fps asleep, stops while `document.hidden`.

**Demo.** `orb.html?demo=rest|listening|thinking|speaking|tool|alert|sleep|hud[&theme=solarcore]` or
`window.__orbDemo(state, energy)`; debug handle `window.__ATELIER_ORB__`. Demo mode loads no settings/events/timers.
