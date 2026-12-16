# A.T.E.L.I.E.R. — Atelier of Inquiry (`洄游`)

**A**utonomous **T**ool-augmented **E**ngine for **L**iterature, **I**nference & **E**xperimental **R**esearch.

This repository hosts **both**:
1. **The Public Research Website (`site/`)** — deployed automatically to GitHub Pages via `.github/workflows/pages.yml` (`433`-resource library — 349 papers + 84 open textbooks across 12 disciplines, client-side semantic chunk search + cited extractive Q&A, cross-domain knowledge graph, Reading Room previews, and RSS feed, with private notes/vault stripped).
   - Live Site: **https://sebasnyc.github.io/atelier-of-inquiry/**
2. **The A.T.E.L.I.E.R. Desktop Companion & Obsidian Vault Studio (`app.py`, `server.py`, `jarvis_engine.py`, `rag_engine.py`, `updater.py`)** — a local-first Windows desktop companion + Obsidian-style Markdown workstation powered by SQLite `FTS5` + signed feature-hashed vectors + optional local Ollama & Whisper voice.

---

## Key Capabilities

- **Floating Orb Companion (`app.py`, `/orb`)**:
  - A frameless, transparent, always-on-top ferrofluid orb that lives on your desktop (like Project Seneca's avatar). Drag it anywhere; it remembers where you left it.
  - **Type** or **Hold mic** (or click the orb) — replies come back as speech, chat bubbles, or both (Settings → Presence → Replies).
  - The full Atelier app opens on demand: library, concept map, notes, today's note, website and settings, from the orb's menu, a voice command or the tray. Click the tray icon to show/hide the orb; double-click to open the library.
- **Docked Companion Panel (`#companion` in the main window)**:
  - **Quick Capture (`+ Daily`)**: Append timestamped bullets directly into today's Obsidian note (`Daily/YYYY-MM-DD.md`).
  - **Voice Orb & Memory**: Ferrofluid orb, push-to-talk mic (Web Speech / Whisper), auto-speak toggle, persistent facts/reminders, and streaming RAG/workspace tool execution (`Ctrl+J`).
- **Obsidian-Mode Notes Studio (`#notes`)**:
  - Left icon ribbon, collapsible folder tree, multi-tab workspace, Live Preview / Source / Split reading modes, `Ctrl+O` quick switcher, `Ctrl+P` command palette, `[[` wikilink & `[[Paper #N]]` autocomplete, YAML frontmatter properties, Obsidian callouts, interactive task checkboxes, incoming backlinks, and file renaming (`POST /api/vault/rename`).
- **Hybrid Full-PDF RAG (`rag_engine.py` + `db.py`)**:
  - Indexes `433` resources into **77,830** page-anchored chunks inside `papers_db.sqlite` (FTS5 BM25 + 256-dim signed feature-hashed vectors fused with RRF).
  - Supports Figure/Table/Equation indexing, soft night PDF viewing, click-to-clip quotes with `(p. N)` citations, and `+ arXiv` ingestion.
- **Cross-Domain Concept Map (`#graph`)**:
  - Interactive force-directed constellation (`1,486` tag-overlap & cross-domain bridge edges, plus live Markdown `vault/` note links in local Studio mode).
- **Auto-Updater & Equivocal Knowledge Sync (`updater.py`, `installer.py`)**:
  - Website (`site/knowledge_bundle.json.gz` + `site/knowledge_manifest.json`) and desktop SQLite database share the exact **433 resources × 77,830 RAG chunks**, portfolio, and graph topology.
  - Both on install and via background/tray **Sync Website & Updates**, the desktop app pulls new source updates (`origin/main`) and hydrates any new website papers/chunks into `papers_db.sqlite`.

---

## A.T.E.L.I.E.R. Companion

The floating ferrofluid-orb companion (launches by default; tray → **Show / Hide Orb**) is a voice-first assistant whose memory is the Atelier database: the library, your notes and daily notes, margin notes, and saved facts/reminders. Open **Brain · Ears · Voice** in the companion to choose providers (same options as Project Seneca):

| | Options |
|---|---|
| **Brain** | **Local** — Ollama (`http://127.0.0.1:11434/v1`, auto-picks an installed chat model) or any loopback OpenAI-compatible server such as LM Studio · **OpenRouter** — `openrouter/free` or any `:free` model with a zero-price cap, or any model with free-only off · **Cloud** — any HTTPS OpenAI-compatible endpoint |
| **Ears** (speech-to-text) | Built-in Whisper (`pip install faster-whisper`) · local OpenAI-compatible server (`http://127.0.0.1:8000/v1`) · Groq (`whisper-large-v3-turbo`) · OpenAI (`whisper-1`) · OpenRouter |
| **Voice** (text-to-speech) | System voice (Windows SAPI; prefers an en-GB voice) · Fish Audio (`s2.1-pro-free`, optional voice ID) · browser speech · off |

Quick start, fully local:
```powershell
ollama pull qwen2.5:7b      # or llama3.1
pip install faster-whisper  # optional, for Built-in Whisper
```
For OpenRouter, Groq or Fish Audio, paste the key in the companion settings. Keys are stored in the Windows Credential Manager via `keyring` (fallback: a local file in your data folder), never in the repository.

Talking to it: click the orb or hold **Space** to talk, **Esc** stops speech. **Hands-free** keeps the microphone open and listens for the wake word "Atelier"; it is off by default, and with a cloud Ears provider every utterance it hears is sent to that provider. The desktop app grants microphone access only to the local companion page. Say things like "brief me", "plan today: …", "remind me to …", "set a timer for 10 minutes", "open the library", "find papers on gyrokinetics", or "wrap up". The library, concept map, notes, daily note and the public website open inside the companion as an optional in-app browser.

---

## Windows Installer

Download `ATELIER-<version>-Windows-x64-Setup.exe` (or the Portable zip) from [GitHub Releases](https://github.com/sebasnyc/atelier-of-inquiry/releases/latest) or run from PowerShell:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Install-ATELIER.ps1
```

Or run directly via Python:

```powershell
# Full Windows install to %LOCALAPPDATA%\ATELIER (hydrates website DB + creates Desktop/Start Menu shortcuts + autostart)
python installer.py

# Build standalone dist/ATELIER-Setup.exe via Windows IExpress
python scripts/build_installer.py
```

Releasing: the version lives only in `version.py`. Bump it, run `python scripts/stamp_version.py` (copies it into the installer files), commit, then push a matching tag `vX.Y.Z`. The release workflow fails a tag that doesn't match `version.py`. The in-app updater installs a new Setup.exe only if its SHA-256 matches the release's `SHA256SUMS.txt`.

## Quick Start

```powershell
# Launch the A.T.E.L.I.E.R. Desktop Companion + Windows System Tray + Local Server
python app.py

# Or double-click Atelier.bat / Atelier.vbs on Windows

# Run backend + static web UI directly without launching tray window
python server.py --host 127.0.0.1 --port 8765

# Re-index local PDFs and Markdown vault
python scripts/index_library.py
python scripts/index_vault.py

# Rebuild standalone public static website in site/ (strips private notes & studio UI)
python scripts/build_static_site.py --public

# Verify full HTTP API, vault endpoints, exports, PDFs, RAG, and graph
python scripts/verify_app.py
```

> **Privacy Note**: Personal Markdown files (`vault/`), local PDF binaries (`papers/*.pdf`), and your private SQLite workspace (`papers_db.sqlite`) are excluded by `.gitignore` and never committed or published to `site/`.
