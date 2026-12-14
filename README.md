# A.T.E.L.I.E.R. — Atelier of Inquiry (`洄游`)

**A**utonomous **T**ool-augmented **E**ngine for **L**iterature, **I**nference & **E**xperimental **R**esearch.

This repository hosts **both**:
1. **The Public Research Website (`site/`)** — deployed automatically to GitHub Pages via `.github/workflows/pages.yml` (`101`-monograph library across Local AI, Retrieval-Augmented Generation, and Plasma Physics, client-side semantic chunk search + cited extractive Q&A, cross-domain knowledge graph, Reading Room previews, and RSS feed, with private notes/vault stripped).
   - Live Site: **https://sebasnyc.github.io/atelier-of-inquiry/**
2. **The A.T.E.L.I.E.R. Desktop Companion & Obsidian Vault Studio (`app.py`, `server.py`, `jarvis_engine.py`, `rag_engine.py`, `updater.py`)** — a local-first Windows desktop companion + Obsidian-style Markdown workstation powered by SQLite `FTS5` + signed feature-hashed vectors + optional local Ollama & Whisper voice.

---

## Key Capabilities

- **Desktop Companion HUD (`#companion` via `app.py`)**:
  - Frameless `470×840` right-docked app window (`Edge --app`) paired with a Windows notification tray icon (`Atelier.bat` / `Atelier.vbs` / `python app.py`).
  - Right-click the tray icon to switch between **Companion HUD (`#companion`)**, **Obsidian Notes Studio (`#notes`)**, **Today's Daily Note (`#daily`)**, **101-Paper Archive (`#archive`)**, **Knowledge Graph (`#graph`)**, **Browser Website**, **Local `vault/` Folder**, and **Check for Updates**.
  - **Quick Capture (`+ Daily`)**: Append timestamped bullets directly into today's Obsidian note (`Daily/YYYY-MM-DD.md`).
  - **Voice Orb & Memory**: Ferrofluid orb, push-to-talk mic (Web Speech / Whisper), auto-speak toggle, persistent facts/reminders, and streaming RAG/workspace tool execution (`Ctrl+J`).
- **Obsidian-Mode Notes Studio (`#notes`)**:
  - Left icon ribbon, collapsible folder tree, multi-tab workspace, Live Preview / Source / Split reading modes, `Ctrl+O` quick switcher, `Ctrl+P` command palette, `[[` wikilink & `[[Paper #N]]` autocomplete, YAML frontmatter properties, Obsidian callouts, interactive task checkboxes, incoming backlinks, and file renaming (`POST /api/vault/rename`).
- **Hybrid Full-PDF RAG (`rag_engine.py` + `db.py`)**:
  - Indexes `101` local PDFs into **11,869** page-anchored chunks inside `papers_db.sqlite` (FTS5 BM25 + 256-dim signed feature-hashed vectors fused with RRF).
  - Supports Figure/Table/Equation indexing, soft night PDF viewing, click-to-clip quotes with `(p. N)` citations, and `+ arXiv` ingestion.
- **Cross-Domain Concept Map (`#graph`)**:
  - Interactive force-directed constellation (`270` tag-overlap & cross-domain bridge edges, plus live Markdown `vault/` note links in local Studio mode).
- **Auto-Updater & Equivocal Knowledge Sync (`updater.py`, `installer.py`)**:
  - Website (`site/knowledge_bundle.json.gz` + `site/knowledge_manifest.json`) and desktop SQLite database share the exact **101 monographs × 11,869 RAG chunks**, portfolio, and graph topology.
  - Both on install and via background/tray **Sync Website & Updates**, the desktop app pulls new source updates (`origin/main`) and hydrates any new website papers/chunks into `papers_db.sqlite`.

---

## Windows Installer

Download `ATELIER-Setup.exe` from [GitHub Releases](https://github.com/sebasnyc/atelier-of-inquiry/releases/latest) or run from PowerShell:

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
