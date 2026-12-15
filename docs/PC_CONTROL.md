# PC control and screen context

`atelier_pc.py` and `atelier_screen.py` are agent-tool plugins, loaded by `atelier_tools.load_plugins()`.
They need Windows 10/11. On any other OS every PC tool returns `error: unsupported on this OS` (`system_info` still
works where `psutil` is installed). Everything is stdlib + `ctypes`; nothing types into other apps.

## Risk tiers

| Tier | Behaviour | Tools |
|---|---|---|
| **free** | runs immediately | `media_control`, `set_volume`, `volume_step`, `list_windows`, `focus_window`, `get_clipboard`, `active_app`, `system_info`, `end_focus_mode`, `screen_context` |
| **confirm** | the tool only stages a `pending_actions` card; the action runs when the user confirms (`POST /api/jarvis/confirm-action`, action `pc_<tool>`), and the handler re-validates everything | `open_app`, `open_url`, `open_path`, `set_clipboard`, `close_window`, `lock_screen`, `focus_mode` |
| **never** | no tool exists, and the allow-lists refuse anything that would amount to one | run shell commands, scripts or command lines · type keystrokes or text into other apps · delete, move or overwrite files · kill or terminate processes |

The tiers live in `atelier_pc.POLICY` (`FREE`, `CONFIRM`, `NEVER`). Every confirm tool's description tells the model it
only stages the step, so it must say "staged", never "done".

The only synthetic keys sent are the system media/volume virtual keys (play/pause, next, previous, stop, volume
up/down/mute), which Windows handles itself.

## Tools

| Tool | Args | Effect |
|---|---|---|
| media_control | action: play_pause · next · previous · stop | media key |
| set_volume | percent 0–100 | Core Audio master volume (falls back to volume keys in 2% steps) |
| volume_step | direction: up · down · mute, amount? (default 10) | nudge or toggle mute |
| list_windows | – | visible top-level windows: title, process, minimized |
| focus_window | title (substring) | restore and bring to front |
| get_clipboard | – | clipboard text (first 3000 chars) |
| active_app | – | foreground window title + process name |
| system_info | – | CPU %, cores, RAM, uptime, battery, GPU name(s) |
| end_focus_mode | – | restore windows minimized by focus mode and cancel its timer |
| open_app | name | **confirm.** Launch an allow-listed app (below) |
| open_url | url | **confirm.** `https://` only; no `user@`, localhost, private or bare-name hosts |
| open_path | path | **confirm.** A document or folder inside `pc_folders`; programs, scripts and shortcuts refused |
| set_clipboard | text | **confirm.** Replace clipboard text |
| close_window | title (substring) | **confirm.** Sends `WM_CLOSE` (like clicking X, the app may ask to save); never kills |
| lock_screen | – | **confirm.** `LockWorkStation` |
| focus_mode | minutes 1–240 | **confirm.** Minimize every window except the foreground one (and Atelier's own), start a server timer "focus mode"; when it fires the windows are restored |
| screen_context | question?, region: active · screen | one-time look at the screen (see below) |

## Allow-lists

**Apps (`open_app`)** resolve a *name* (no paths, switches or command lines) against, in order:

1. Built-ins: Calculator, Settings, File Explorer, Notepad.
2. Start Menu shortcuts (`*.lnk`) in `%ProgramData%\Microsoft\Windows\Start Menu\Programs` and
   `%APPDATA%\Microsoft\Windows\Start Menu\Programs`, recursively.
3. `pc_apps` in `companion_settings.json` (Atelier data folder), e.g.
   ```json
   "pc_apps": [
     {"name": "Obsidian", "path": "C:\\Users\\me\\AppData\\Local\\Programs\\Obsidian\\Obsidian.exe"},
     {"name": "Spotify", "path": "shell:AppsFolder\\SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"},
     "D:\\Games\\Tool\\tool.exe"
   ]
   ```
   A path must be an existing absolute `.exe` or `.lnk` (so it cannot carry arguments), or a Store app ID
   (`shell:AppsFolder\<AUMID>`). A tie goes to `pc_apps`.

Matching: exact name, then whole-word, then substring, then fuzzy. If two different apps match equally the tool asks
which. Whatever matches, it is refused when:

- the target is a shell, script host or interpreter (`cmd`, `powershell`, `pwsh`, `wt`, `wsl`, `bash`, `wscript`,
  `cscript`, `mshta`, `rundll32`, `regsvr32`, `msiexec`, `python`, `node`, `reg`, `schtasks`, `taskkill`, … see `SHELLS`);
- the target is a script (`.bat .cmd .ps1 .vbs .js .hta .reg .py .msi` …, see `SCRIPT_EXT`);
- a shortcut's arguments name a script or a shell `.exe`, or the shortcut's raw data points at a shell
  (catches shortcuts that only hold an item-ID list);
- the name looks like a shell, interpreter or uninstaller ("Command Prompt", "PowerShell", "Terminal", "Python 3.x",
  "Uninstall …").

The confirm handler resolves the name again and ignores any path sent back with the confirmation.

**Folders (`open_path`)**: `pc_folders` (list of paths) or, by default, Documents, Downloads and Desktop (their real
locations via `SHGetKnownFolderPath`, so OneDrive redirection is handled) plus the Atelier data folder. Paths are
resolved (symlinks, `..`) before the check. UNC paths, alternate data streams and executable types
(`EXEC_EXT`: programs, scripts, `.lnk`, `.url`, `.msc`, disk images, …) are refused.

## Audit log

Every executed action, and every refusal, is appended to `pc_actions_log.json` in the Atelier data folder
(`{"t", "tool", "args", "ok", "note"?}`, last 500 kept). Clipboard text is never logged, only its length.
`atelier_pc.read_log(n)` returns the newest entries.

## Settings (`companion_settings.json`)

| Key | Default | Meaning |
|---|---|---|
| `pc_apps` | `[]` | extra allow-listed apps (above) |
| `pc_folders` | Documents, Downloads, Desktop, Atelier data | folders `open_path` may open from |
| `screen_context_enabled` | `true` | `false` disables every capture |
| `screen_sensitive_keywords` | `[]` | extra keywords added to the built-in sensitive list |
| `screen_hotkey` | `Win+Alt+S` | hotkey for a screen question |

## Screen context (privacy)

- **On demand only.** A capture happens when the user asks (the `screen_context` tool or Win+Alt+S), never in the
  background, and it is one image.
- **Nothing is stored.** The PNG stays in memory, goes only to the brain's vision model with the question, and is
  dropped once the answer is back. It is never written to disk, logged or kept in chat history. Only the text answer
  is kept, like any reply. The audit log records that a capture happened, not what it showed.
- **Sensitive windows are refused before capture.** If the foreground window's title or process matches a
  password-manager or banking keyword (`atelier_screen.SENSITIVE`: 1Password, Bitwarden, KeePass, LastPass, "password",
  "sign in", "bank", "banking", Chase, PayPal, Coinbase, …, plus `screen_sensitive_keywords`), nothing is captured.
  With `region: "screen"` every visible window is checked.
- **Off switch:** `screen_context_enabled: false`.
- **Downscaled:** the long side is at most 1600 px.
- Capture: Windows GDI (exact physical pixels of the foreground window, or its monitor; works from any thread). The
  fallback is `QScreen.grabWindow` (whole primary screen) when called on the desktop app's UI thread.
- Vision: `atelier_brain.vision_supported()` / `describe_images(prompt, [png])`. Without a vision model the answer is
  the window title (plus OCR text if a Windows Runtime binding, `winrt-Windows.Media.Ocr` or `winsdk`, is installed)
  and a note that a vision model such as `qwen3.5:9b` or `gemma4` is needed. Without OCR either, nothing is captured.
- The model is told not to read out passwords, keys, codes or account numbers if any are visible.

### Win+Alt+S

`atelier_screen.hotkey_screen_question()` grabs the foreground window first (before the orb takes focus), then answers
in a background thread and pushes the answer to the orb as a `say` event (`kind: "screen"`), after a `state: thinking`
push. Refusals are pushed as a `say` too.
