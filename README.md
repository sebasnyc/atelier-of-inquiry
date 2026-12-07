# Atelier of Inquiry (`洄游`)

Offline-first personal research portfolio, curated **101-monograph library** (`285.0 MB` local PDFs across Local AI, Retrieval-Augmented Generation, and Plasma Physics), hybrid full-PDF RAG engine, interactive concept map, and in-browser Reading Room.

## Key Capabilities

- **Personal Portfolio & Case Studies (`portfolio.json`)**: Editorial broadsheet with inline Markdown case studies, Reading Room paper highlights & personal marginalia, and live studio configuration (`Edit Portfolio` in local server mode).
- **Hybrid PDF RAG (`rag_engine.py` + `db.py`)**: Indexes all 101 PDFs into **11,869** page-anchored chunks inside a single `28.5 MB` SQLite file (`papers_db.sqlite`), fusing SQLite `FTS5` BM25 scores with L2-normalized 256-dim signed feature-hashed vectors via Reciprocal Rank Fusion (`RRF`). Supports optional local Ollama synthesis or cited extractive answers.
- **In-Browser Reading Room**: Streams local PDFs with a Soft Night PDF filter, extracted page-by-page text reader, automated Figure/Table/Equation indexing (`/api/papers/<id>/highlights`), click-to-clip quotes with `(p. N)` citations into SQLite Margin Notes, and `+ arXiv` ingestion.
- **Cross-Domain Concept Map**: Force-directed constellation computing tag-overlap & cross-domain bridge edges (`270` edges) across Local AI, RAG, and Plasma Physics.
- **Generative Sky & Eye-Comfort Ergonomics**: Coupled curl vorticity Van Gogh oil sky (`#oilCanvas`), fluid `#venom-goo` ferrofluid streams, drifting sakura petals, Daylight Ivory theme toggle, Calm Sky dimming, and `document.hidden` battery pause.

## Quick Start

```powershell
# Run local server (API + PDF streaming + RAG + live editing)
python server.py --host 127.0.0.1 --port 8765

# Re-index local PDFs into page chunks
python scripts/index_library.py

# Build standalone static site in site/ (strips private notes/ratings when --public is set)
python scripts/build_static_site.py --public

# Verify full HTTP API, static bundle, exports, PDFs, RAG, and graph endpoints
python scripts/verify_app.py
```

The standalone `site/index.html` snapshot bundles static JSON datasets, artworks (`site/art/`), an RSS feed (`site/reading_list.xml`), and representative PDF excerpts (`window.__STATIC_CHUNKS__`) so client-side semantic chunk search and extractive cited Q&A work even without a backend process.
