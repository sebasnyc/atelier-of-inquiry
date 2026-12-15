# Library search: semantic layer + dual hybrid retrieval

## In plain words
Every question you ask the library goes through `rag_engine.hybrid_search`. It used to do one thing: find the
best-matching passages (chunks) by mixing keyword search (SQLite FTS5) with vector similarity, then fuse the two
rankings (RRF).

Two upgrades sit on top of that now:

- **Semantic layer** (`atelier_semantic.py`). An offline pass that reads every chunk and works out which *concepts*
  it talks about: terms from a hand-written physics/plasma/fusion/math/EE glossary (`data/semantic/glossary.json`,
  295 concepts with synonyms and abbreviations such as Debye length / Debye radius / λD, ICF / inertial confinement
  fusion, Larmor radius / gyroradius), abbreviations the papers define themselves ("resonant magnetic perturbation
  (RMP)"), named laws and equations ("Grad-Shafranov equation", "Lyapunov function"), and frequent multi-word
  phrases scored by TF-IDF. Each paper gets a concept profile, and concepts that keep showing up together are linked
  in a co-occurrence graph. No LLM is needed.
- **Dual hybrid search** (`rag_engine.dual_search`). Two levels instead of one. Level 1 ranks whole *papers*
  (title, abstract, key takeaway, summary and top concepts in their own FTS index, plus overlap between the
  question's concepts and each paper's concept profile). Level 2 is the old chunk search, and chunks from the
  top-ranked papers get a boost (a nudge, not a filter). Think "find the right book, then the right page".
- **Query expansion** (optional). When your question names a glossary concept, its synonyms and abbreviations are
  searched as an extra keyword list (abbreviations of rare concepts get more weight).

## Build it
```
python scripts/build_semantic_layer.py               # incremental: only papers whose chunks changed
python scripts/build_semantic_layer.py --full        # rebuild vocabulary + everything
python scripts/build_semantic_layer.py --summaries   # + 2-3 sentence summary and 5 key concepts per paper via the brain
python scripts/build_semantic_layer.py --summaries --limit 20
python scripts/build_semantic_layer.py --status
```
`--summaries` uses `atelier_brain.complete` with whatever brain is configured, skips papers already summarized, and
does nothing (with a message) when no brain is online. Summaries feed the paper-level index and concept profiles.
Re-run the plain build after indexing new PDFs; a paper is re-tagged when its chunk count/ids/length or its
title/abstract change. If more than a quarter of the library changed, it does a full rebuild.

Dual search works without the build too (it falls back to `papers_fts` and glossary-only concepts), just a bit worse.

## Choosing the strategy
`hybrid_search(conn, q, top_k=, domain=, mode=, strategy=None)`, same return shape as before.

| strategy | what it does |
|---|---|
| `classic` | the old single-level hybrid |
| `expand` | classic + glossary synonym list |
| `dual` | **default** — paper level + chunk level |
| `dual+expand` | both |

Precedence: `strategy=` arg > `ATELIER_SEARCH` env var > `app_meta.search_strategy` (`db.set_meta(conn, "search_strategy", "classic")`)
> default. `mode=` still picks the vector backend (`auto|semantic|hash`); `mode="dual"` etc. also works as a shortcut.
Fine-tuning knobs live in `rag_engine.DUAL_DEFAULTS` and can be overridden without code via JSON in
`ATELIER_DUAL_OPTS` or `app_meta.dual_opts`, e.g. the "paper-first" preset `{"w_doc": 1.0, "w_doc2": 0}`.

## Measured (hash vectors, 163-question eval, 433 resources / 77,828 chunks)
R@k / MRR = rank of the first chunk from the right paper; cR@k = a gold chunk in the top k.

| strategy | R@5 | R@10 | MRR | cR@5 | cR@10 | p50 ms |
|---|---|---|---|---|---|---|
| classic | 0.908 | 0.945 | 0.788 | 0.755 | 0.822 | 27 |
| expand | 0.902 | 0.939 | 0.780 | 0.748 | 0.816 | 28 |
| **dual** | **0.939** | 0.945 | **0.813** | 0.748 | **0.828** | 30 |
| dual+expand | 0.939 | 0.939 | 0.802 | 0.748 | 0.816 | 30 |
| dual, paper-first preset | 0.933 | 0.957 | 0.842 | 0.663 | 0.804 | 30 |

- Held up on both halves of the set: even questions MRR 0.747 → 0.781, odd 0.830 → 0.844. On the original 28:
  R@5 0.893 → 0.964, MRR 0.777 → 0.808.
- Default is the balanced setting. The paper-first preset ranks the right paper higher (MRR +0.054) but pushes
  gold passages out of the top 5 (cR@5 −0.09), which hurts answers, so it is opt-in.
- What the semantic layer itself adds inside dual: concept profiles +0.015 MRR; without any build dual still scores
  0.926 / 0.945 / 0.797.
- Things that were tried and are **off** because they did not help here: query expansion (−0.008 MRR overall;
  +0.022 MRR on a 28-query hand-written abbreviation probe, so it is there for `dual+expand`), concept-graph
  neighbour expansion (−0.010 MRR), a chunk list from concept tags (no MRR gain, cR@5 −0.024, +20 ms), paper vectors from the
  mean of hash chunk vectors (−0.013 MRR), a per-paper diversity cap of 3 (cR@10 −0.09), feeding chunk evidence into
  the paper ranking (`w_pchunk`; −0.010 MRR overall, but plasma questions +0.03 MRR).
- Plasma questions (42): classic 0.929 / 0.952 / 0.821 → dual 0.929 / 0.929 / 0.831.

Cost: full build 68 s (single thread), incremental re-tag of one paper < 0.1 s; +21 MB in the DB (46k concepts,
615k chunk links, 17k paper links, 73k graph edges); first query loads the layer in ~0.3 s (+28 MB RAM), then
+3–5 ms per query.

## With real embeddings
Once you run `python scripts/embed_library.py` (Ollama `nomic-embed-text`), `mode="auto"` uses those vectors on the
chunk level and dual search sits on top unchanged. No real Ollama was available while building this, so it was
measured with a stand-in: 384-dim LSA vectors served through a fake Ollama endpoint. Treat these as directional only.

| (LSA stand-in) | R@5 | R@10 | MRR | cR@5 | cR@10 |
|---|---|---|---|---|---|
| classic | 0.834 | 0.902 | 0.770 | 0.638 | 0.724 |
| dual | 0.926 | 0.939 | 0.840 | 0.718 | 0.761 |
| dual+expand | 0.920 | 0.939 | 0.852 | 0.724 | 0.761 |

Paper vectors (mean of a paper's chunk embeddings, `w_pvec`) did not help with LSA (MRR 0.840 → 0.836), so they are
off; real nomic vectors may differ. After embedding, check it yourself:
```
ATELIER_SEARCH=classic python scripts/eval_retrieval.py --modes semantic --out runs/classic.json
python scripts/eval_retrieval.py --modes semantic --out runs/dual.json
ATELIER_DUAL_OPTS='{"w_pvec": 0.5}' python scripts/eval_retrieval.py --modes semantic --out runs/pvec.json
python scripts/eval_retrieval.py --compare runs/classic.json runs/dual.json
```

## Tables
`concepts(id, key, name, kind, aliases, df, src)`, `chunk_concepts(chunk_id, concept_id, w)`,
`paper_concepts(paper_id, concept_id, w)`, `concept_edges(a, b, w, n)`, `paper_summaries`, `semantic_state`
(per-paper hash for incremental builds), `paper_docs_fts`. All created by `db.init_db`; deleting chunks or papers
cleans up their links. `atelier_semantic.paper_concepts(conn, pid)` and `related(conn, term)` are there for the UI.
