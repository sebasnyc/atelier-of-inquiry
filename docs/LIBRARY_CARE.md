# Library care

The library is one SQLite file, `papers_db.sqlite`, in the app data folder
(`%LOCALAPPDATA%\ATELIER` for an installed build, `AtelierData\` next to the exe for a portable one, the repo folder
when run from source). Papers, chunks, embeddings, notes index, memory and chat history all live in it.
Run the scripts below from the repo folder with the app's Python.

## Backups

`atelier_backup.py` takes a snapshot with SQLite's online backup API, so it is safe while Atelier is running.
Each snapshot is written as `.part`, checked with `PRAGMA quick_check`, then renamed to
`papers_db-YYYYmmdd-HHMM.sqlite`. Only the newest 14 automatic snapshots are kept.

Where they go, first match wins:
1. `--dest` on the command line
2. the `ATELIER_BACKUP_DIR` environment variable
3. `backup_dir` in `companion_settings.json` (point it at OneDrive or an external drive)
4. `<data folder>\backups`

```
python scripts/backup_db.py                  # back up now
python scripts/backup_db.py --keep 30        # keep more
python scripts/backup_db.py --list           # newest first
python scripts/backup_db.py --dest "D:\AtelierBackups"
```

The companion can also do it: "back up the library" runs the `backup_library` tool, and "list my backups"
runs `list_backups`. The scheduler runs a daily backup after 03:00 local time; if the PC was off at 03:00 it runs
on the next start. The last run is stored in `app_meta` as `backup.last` (errors in `backup.last_error`).

A snapshot is the size of the database (hundreds of MB once embeddings are in). On OneDrive, keep the backup folder
"always keep on this device" off if space is tight; 14 copies add up.

## Restore

Restore is manual only. Close Atelier completely first (the companion and the server), then:

```
python scripts/backup_db.py --list
python scripts/backup_db.py --restore papers_db-20261215-0300.sqlite
```

You type `RESTORE` to confirm (or pass `--yes`). The backup is checked with `quick_check` before anything is touched,
and the live database is first saved as `papers_db-…-prerestore.sqlite` in the backup folder, so a restore can itself be
undone. Pre-restore and pre-fill snapshots are never pruned; delete them by hand when you no longer need them.
PDFs in `papers\` and notes in `vault\` are plain files and are not inside the database; back those folders up with
your normal file backup.

## Filling textbooks that have no body text

Some textbooks were catalogued without their PDF, so the library only knows their title and abstract.

```
python scripts/fill_textbooks.py --list
```

writes `data/missing_textbooks.csv` (id, title, authors, year, license, domain, url) and prints it. Get the PDFs
yourself (only ones you're allowed to have), put them in one folder, then:

```
python scripts/fill_textbooks.py --from "C:\Users\me\Books"            # dry run: shows matches and scores
python scripts/fill_textbooks.py --from "C:\Users\me\Books" --apply    # ingest them
python scripts/fill_textbooks.py --from "C:\Users\me\Books" --apply --only 386,422
```

Matching compares each missing title with the PDF's filename, its embedded title, and the text of its first two
pages. Scores run 0 to 1; `file`, `meta` or `text` says which one matched. Matches below `--min` (default 0.62) are
listed as guesses and not ingested. A title containing a different volume number than the file is penalised, so
"Calculus Volume 2" won't take the Volume 3 PDF. Short titles ("Deep Learning") need a matching filename or PDF title,
since they appear inside other books' first pages.

`--apply` backs the database up first (`-prefill` snapshot, skip with `--no-backup`), copies each PDF into `papers\`,
and indexes it with the section-aware extractor below. A PDF with no extractable text (a scan)
is rolled back and reported; OCR it first. The run ends with a summary: passages, pages and sections added, which
extractor ran, what was skipped and why. OpenStax books are searchable like any other but stay out of training exports
(`scripts/export_training.py`). If Ollama is running, new chunks get semantic vectors right away;
otherwise run `python scripts/embed_library.py`. Nothing is downloaded.

## PDF extraction and re-indexing

`atelier_extract.py` turns a PDF into passages that stay inside one section, start with their heading trail
("2 Methods › 2.1 Diagnostics") and keep the page they start on for citations. It tries, in order:

1. GROBID, if you run its server and set `ATELIER_GROBID_URL` (or `"grobid_url"` in settings), e.g. `http://127.0.0.1:8070`
2. Marker (`marker-pdf`), if installed: Markdown with LaTeX equations kept as `$$...$$`
3. pymupdf4llm, if installed
4. pypdf (always there), with running headers/footers and page numbers removed, line-break hyphens mended, and
   headings taken from the PDF's bookmarks and from numbered/named heading lines

Set `ATELIER_PDF_BACKENDS=pypdf` (or any comma list) to change the order, or `ATELIER_EXTRACT=legacy` to go back to
the old page-by-page indexer. To re-extract what's already in the library:

```
python scripts/reindex_pdfs.py --ids 12,40 --dry-run
python scripts/reindex_pdfs.py --domain "Plasma Physics"
python scripts/reindex_pdfs.py --type textbook --embed
python scripts/reindex_pdfs.py --all
```

It backs up first (`-reindex` snapshot), prints passages before -> after per resource, and can be stopped and run
again: finished resources are skipped (`--force` redoes them). A PDF whose new extraction finds no text keeps its old
passages. Replacing passages clears their old semantic vectors and concept links, and the keyword index is checked
(and rebuilt if needed) at the end; fill the vectors with `--embed` or `python scripts/embed_library.py`, and refresh
concepts with `--semantic` or `python scripts/build_semantic_layer.py`.

## Regenerating data/papers.csv

```
python scripts/export_papers_csv.py
```

rewrites `data/papers.csv` from the database, newest first, keeping the existing column order. `resource_type` and
`license` are appended at the end. Use `--db` for another database and `--out` for another file.

## Retrieval eval

`data/eval/questions.jsonl` holds questions written from real passages in the library. Each line has `paper_ids`
(the right source), `chunk_ids` (the passage plus close neighbours in the same work) and, for all but the first 28,
a `tag` list: the domain (`plasma`, `rag`, `localai`, `ai`, `coding`, `security`, …), `paper` or `textbook`, and
`paraphrase` for questions worded without the passage's own terms. 42 questions are plasma physics.

```
python scripts/eval_retrieval.py --out runs/ret-before.json
python scripts/eval_retrieval.py --modes hash --tag plasma
python scripts/eval_retrieval.py --compare runs/ret-before.json runs/ret-after.json
```

Reading it:
- **R@5 / R@10**: share of questions where the right paper is in the top 5 / 10 passages.
- **MRR**: mean of 1/rank of the first right passage. 1.0 means always first; 0.5 means usually second.
- **cR@10**: share where one of the gold chunks themselves is in the top 10, the stricter test.
- **misses**: question ids with the right paper nowhere in the top k. Read those questions first.
- The per-tag table is where changes show. `paraphrase` is the hard set: a gap between it and the rest means
  retrieval is leaning on exact words. `semantic` should beat `hash` there; if it doesn't, check the embedder.
- `--compare` prints deltas overall and per tag, and lists questions that were found before and missed now
  (and the reverse). Treat changes of a couple of points on small tags (n < 10) as noise.

Semantic mode needs the embedder online (Ollama with `nomic-embed-text`, or `ATELIER_EMBED_PATH`) and embeddings
built (`scripts/embed_library.py`); otherwise it is reported as skipped.

## Answer eval (comparing chat models)

`scripts/eval_answers.py` sends questions through the same path as the companion chat (retrieval, context,
persona, brain) and scores the answers. It opens the database read-only and never writes your settings: `--model`
points a temporary copy of the settings at another Ollama model. Agent tools are off unless `--agent`.

```
python scripts/eval_answers.py --n 40 --model qwen2.5:7b --out runs/ans-qwen25.json
python scripts/eval_answers.py --n 40 --model qwen3.5:9b --out runs/ans-qwen35.json
python scripts/eval_answers.py --n 40 --model atelier-tuned --out runs/ans-ft.json
python scripts/eval_answers.py --compare runs/ans-qwen25.json runs/ans-qwen35.json runs/ans-ft.json
```

Use the same `--n` and `--seed` (default 13) for every model so they answer the same questions; `--compare` only
scores questions present in every run. `--tag plasma` narrows to one tag, `--show 5` prints answers, `--url` points
at another Ollama. One warm-up question is asked first and not scored, so model load time doesn't skew latency.

Columns:
- **lat50 / lat90**: median and 90th-percentile seconds per answer, end to end.
- **retr**: seconds spent on retrieval before the model is called (same for every model; a check on the machine).
- **ttft**: seconds from the prompt being sent to the first token.
- **tok/s**: streamed chunks per second after the first token. For Ollama a chunk is about one token, so this
  tracks generation speed; for OpenAI-style servers it is rougher.
- **ctxGold**: share of questions where the right paper was among the passages handed to the model.
  It depends only on retrieval, so it should match across models.
- **citeGold**: share of answers that cite the right paper as `[Paper #ID, p. N]`. The main quality number.
- **citeAny**: share of answers with at least one citation.
- **validCtx**: share of citations that point at a passage the model was actually given (paper and page).
  Below 1.0 means invented or misremembered pages.
- **validLib**: share of citations that point at a paper and page that exist in the library at all. A gap between
  validLib and validCtx means the model is citing real papers it wasn't shown.
- **words**: mean answer length.

A model is better for Atelier when citeGold and validCtx go up without lat90 getting painful. Compare citeGold with
ctxGold: the model can only cite the right paper when retrieval handed it over.
