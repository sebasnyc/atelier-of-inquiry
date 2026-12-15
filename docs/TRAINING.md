# Training local models on the Atelier library

Atelier can turn its own database into training data and fine-tune two local models:

1. **Embedder** (the search model). Learns your library's vocabulary so the right passages come back. Biggest win, cheapest to train.
2. **Chat LLM** (small QLoRA fine-tune). Learns Atelier's habits: answer only from retrieved passages, cite `[Paper #ID, p. N]`, and say "not in the passages" instead of guessing.

## Sebastian's laptop (RTX 5060, 8 GB VRAM, Ryzen 7 260, 16 GB RAM)

- **Run every day:** `qwen2.5:7b` (about 4.7 GB, fits fully on the GPU, supports tool calls) plus `nomic-embed-text`. `scripts\setup_local_ai.ps1` sets both up and embeds the library.
- **Embedder fine-tune:** yes, comfortably on the GPU.
- **LLM fine-tune:** `qwen3-4b` QLoRA is the default and fits; batch size drops to 1 with 8x accumulation automatically on 8 GB. `qwen2.5-7b` fits too when nothing else is on the GPU.
- **Two GPUs:** the laptop also has a Radeon 780M. Ollama and torch only use the NVIDIA card through CUDA; keep the laptop plugged in so the RTX runs at full power, and check `nvidia-smi` shows `ollama` while it answers.
- **Torch:** RTX 50-series needs the cu128 build (below). `hw.py` warns if the wrong one is installed.
- **RAM is the tight part.** 16 GB in a single stick, and Windows already uses most of it. Before export or training: `ollama stop qwen2.5:7b` (frees VRAM), close browsers and games. A second 16 GB SODIMM would also switch the RAM to dual channel, which speeds up anything that spills off the GPU.

## Sebastian's desktop (RTX 4060 Ti, 8 GB VRAM, 32 GB RAM)

- **LLM fine-tune:** `--base qwen2.5-7b` fits. The 4060 Ti also drives the monitor, which costs about 0.5 GB of VRAM; `hw.py` detects that with `nvidia-smi` (or set `ATELIER_DISPLAY_GPU=1`) and counts 7.5 GB usable. Close games, video and GPU-accelerated browser tabs while it trains.
- **qwen3.5-9b:** doesn't fit for training on 8 GB. Rent an RTX 4090 for an hour or two: [docs/CLOUD_TRAINING.md](CLOUD_TRAINING.md).
- **Ollama on the desktop can serve the laptop** over the LAN: [docs/MODELS.md](MODELS.md).

## Why RAG first

RAG (what Atelier already does) is how facts get in: it reads the actual passages at question time, stays current when you add papers, and can cite pages. Fine-tuning does **not** reliably teach facts. It teaches style, format and what good retrieval looks like. So: keep RAG, fine-tune the embedder to retrieve better, and optionally fine-tune the LLM to use retrieval better.

## The three commands

```
python scripts/export_training.py --mode embed-pairs   # then --mode sft
python training/finetune_embedder.py
python training/finetune_llm.py
```

Or all at once on Windows: `powershell -ExecutionPolicy Bypass -File training\run_all.ps1 -Limit 2000`

Check what your machine can do first: `python training/hw.py` (both fine-tune scripts also take `--check`).

## Windows PowerShell quick start

```powershell
cd $HOME\atelier-of-inquiry
py -3.12 -m venv .venv-train
.\.venv-train\Scripts\Activate.ps1
# NVIDIA GPU: CUDA build of torch. RTX 50-series (Blackwell) needs cu128 or newer
pip install torch --index-url https://download.pytorch.org/whl/cu128
# no NVIDIA GPU: pip install torch
pip install -r training\requirements-train.txt
python training\hw.py

ollama pull qwen2.5:7b                      # writes the questions/answers
python scripts\export_training.py --mode embed-pairs --limit 2000
python scripts\export_training.py --mode sft --limit 2000
python training\finetune_embedder.py         # prints the ATELIER_EMBED_PATH line to paste
python training\finetune_llm.py              # prints the `ollama create atelier-tuned -f Modelfile` line
```

Optional, NVIDIA only: install [Unsloth](https://docs.unsloth.ai) for ~2x speed, less VRAM and one-step GGUF export. WSL2 is the smoothest route on Windows; native Windows needs its listed prerequisites. Without Unsloth, `finetune_llm.py` falls back to transformers + peft + trl.

## Step 1: export (`scripts/export_training.py`)

Reads `papers_db.sqlite`, cleans pypdf junk (spaced letters, ligatures, hyphen breaks), drops tiny, reference-list and metadata-only chunks, dedupes, caps chunks per paper, then asks a local LLM to write questions/answers.

| flag | meaning |
|---|---|
| `--mode embed-pairs` | `{"query","positive","paper_id","chunk_id","title","license"}` |
| `--mode sft` | `{"messages":[system,user,assistant],"meta":{...}}`: user = question + 3 retrieved passages, assistant = cited answer. ~12% are "the passages don't answer this" examples (`--neg-frac`) |
| `--licenses permissive\|personal` | see Licensing |
| `--limit N`, `--domains Plasma`, `--per-paper 40` | scope |
| `--include-vault` | add your vault notes (private) |
| `--include-chats` | sft: add past Atelier chat exchanges that look good (private) |
| `--cite-style title\|id` | `(Title, p. N)` or Atelier's in-app `[Paper #ID, p. N]` |
| `--model`, `--llm-url`, `--api-key` | Ollama by default; any OpenAI-compatible server via a `/v1` URL or a key (env `ATELIER_TRAIN_LLM_MODEL/URL/KEY`) |
| `--fresh` | start over (otherwise it resumes and skips finished chunks) |

Output goes to `training/data/` (gitignored): `*.train.jsonl`, `*.eval.jsonl` (~5% held out by chunk) and `*.manifest.json` (filter used, papers kept/excluded per license and why, chunks skipped, record counts per license).

## Step 2: embedder (`training/finetune_embedder.py`)

MultipleNegativesRankingLoss on the pairs. `--base nomic` (default, `nomic-ai/nomic-embed-text-v1.5`), `gemma` (`google/embeddinggemma-300m`, gated: accept its licence on Hugging Face and `huggingface-cli login`), `bge-small`, `minilm`, or any model path. Prints recall@10 / MRR@10 on held-out queries before and after; if "after" isn't better, keep the base model. Saves to `training/out/embedder-<base>-<date>/` and prints:

```powershell
$env:ATELIER_EMBED_PATH = "...\training\out\embedder-nomic-..."; $env:ATELIER_EMBED_PREFIX = "nomic"
```

Use `setx` (also printed) to make it permanent, then re-embed the library once: `python scripts/embed_library.py --path <that folder> --save`. Small GPU? `--cached` gives big-batch quality at low VRAM.

## Step 3: chat LLM (`training/finetune_llm.py`)

4-bit QLoRA. `--base qwen3-4b` (default), `qwen2.5-7b`, `qwen3.5-9b` (24 GB GPU, see [CLOUD_TRAINING.md](CLOUD_TRAINING.md)), `llama3.2-3b`, `llama3.2-1b`, `qwen2.5-1.5b`, `llama3.1-8b`, or any HF id (`--family chatml|qwen3|llama3 --params 4`, plus `--multimodal` for an image+text checkpoint). Llama models are gated on Hugging Face (accept the licence, log in). It refuses when the model won't fit (`--force` to try anyway), then writes `lora/`, a `q4_k_m` GGUF, a `Modelfile` with the right chat template (tool-aware, so Atelier's agent tools keep working), stop tokens and Atelier's system prompt, and prints:

```
cd training\out\llm-...
ollama create atelier-tuned -f Modelfile
```

Then set Atelier's local model to `atelier-tuned` (or leave the field empty: Atelier prefers `atelier-tuned` when it's pulled).

- **Qwen3 / Qwen3.5 train with thinking off**: every answer is rendered as Qwen's non-thinking format (an empty `<think></think>` block, then the answer), and the Modelfile prompts the same way, so the tuned model answers straight away.
- **Image+text bases** (`qwen3.5-9b`): only the language model is trained; vision layers stay frozen and the exported GGUF is text-only. Several Qwen3.5 details are unverified, listed in [CLOUD_TRAINING.md](CLOUD_TRAINING.md#whats-unverified-for-qwen35).
- **LoRA settings** are the same on both trainers now: `--rank 16 --alpha 16 --dropout 0` by default (the plain transformers path used alpha 32 / dropout 0.05 before).
- **Checkpoints**: one per epoch by default, every N steps with `--save-steps N`. Re-run with the same `--out` and `--resume` to continue after a crash. If GGUF export fails (Unsloth needs to build llama.cpp, which needs CMake and C++ build tools on Windows) it saves `merged/` instead: Ollama can import Llama-family safetensors directly (`ollama create ... --quantize q4_K_M`); for Qwen pass `--llama-cpp <llama.cpp folder>` to convert.

## Recipes: fine-tunes that survive model upgrades

A LoRA only works on the base it was trained on, so when a better base model comes out the fine-tune has to be redone. Every run of `finetune_llm.py` or `finetune_embedder.py` writes `training/runs/<name>-<timestamp>/recipe.json` (and a copy next to the weights) with:

- base model and preset, every hyperparameter (LoRA rank/alpha/dropout, lr, epochs, batch x accumulation, sequence length, seed, thinking off, trainer)
- the data files' sha256 and record counts, the licence filter and export settings (from `sft.manifest.json` / `embed_pairs.manifest.json`)
- a library snapshot (paper and chunk counts), the git commit (and whether the tree was dirty), the hardware
- results (training loss, or the embedder's recall before/after) and eval results if you pass `--eval-json results.json`

```powershell
python training\recipe.py list
python training\recipe.py show training\runs\atelier-tuned-qwen2.5-7b-20261215-101500
python training\recipe.py replay training\runs\atelier-tuned-qwen2.5-7b-20261215-101500 --base qwen3.5-9b
python training\recipe.py eval training\runs\atelier-tuned-qwen2.5-7b-20261215-101500 runs\tuned.json
```

`replay` reruns the same hyperparameters on the new base and records `replayed_from`. It checks the data against the recipe's hashes first; if the data changed it says so and prints the export command that matches the recipe (`--strict` refuses instead). Hardware-dependent settings (batch size auto-pick, llama.cpp path) are re-decided on the new machine; the effective batch stays 8. Eval results come from `scripts\eval_answers.py --out` (docs/MODELS.md). Recipes hold no secrets; they include your system prompt and file paths. `ATELIER_RUNS_DIR` moves the runs folder (the cloud script uses `/workspace/atelier/runs`).

## Hardware tiers

| VRAM (NVIDIA) | Embedder | LLM QLoRA |
|---|---|---|
| none / AMD / CPU | yes, slow | no: use Colab (free T4) |
| under 4 GB | yes | no: use Colab |
| 4-6 GB | yes | 1-1.5B, 3B is tight; or Colab |
| 6.5-7 GB usable | yes | up to 4B |
| 7.2-8 GB usable | yes | up to 8B (7B is the comfortable top) |
| 12-16 GB | yes | up to 14B |
| 24 GB+ (rented RTX 4090) | yes | up to ~32B, including qwen3.5-9b |

"Usable" is VRAM minus ~0.5 GB when the card also drives a monitor. These assume Unsloth; plain transformers needs about 1.6x the VRAM. `hw.py` prints the real limit for your card.

## Time (estimates, they vary a lot)

- Export: about 2-6 s per chunk with `qwen2.5:7b` on a mid GPU, so 2,000 chunks takes 1-3 h. CPU-only Ollama is much slower; use `--limit` or a 3B writer model. It resumes, so stop and continue any time.
- Embedder: 5-20 min per 10k pairs on a GPU, 1-4 h on CPU.
- LLM: 3k examples x 2 epochs on a 4B model, about 30-90 min on an 8 GB RTX card; 1-2 h on a Colab T4. A 7B on the desktop takes roughly twice the 4B time; a 9B on a rented 4090 is in the same range as a 4B at home.

## Raspberry Pi 5 (16 GB)

Can: run the tuned GGUF with Ollama (1-4B at Q4 is realistic, a few tokens/s), run the fine-tuned embedder on CPU for search, run Atelier against them. Copy the GGUF + Modelfile over and `ollama create` there.
Can't: train. No CUDA, and CPU training is far too slow. Train on the PC, a rented GPU or Colab, deploy to the Pi.

## Licensing (read this)

Not legal advice, just the rules these scripts enforce and why.

- **Default `--licenses permissive`**: only CC0, public domain, CC-BY, CC-BY-SA (and MIT/Apache/BSD, if any text carries them). CC-BY needs attribution (the manifest lists what was used); CC-BY-SA may require sharing derived datasets under the same licence.
- **arXiv default licence** (`arXiv-nonexclusive`) grants rights to arXiv only, not to you. Fine to read and to train on for yourself; **never publish weights or datasets trained on it.**
- **OpenStax** books are CC-BY, but OpenStax's current terms say they may not be used to train LLMs. They are **always excluded**, in every mode (matched by title, venue, URL or a `no-ai-training` mark).
- **NC** (non-commercial): personal use only, never sell or ship. **ND** (no derivatives): generated Q&A is arguably a derivative, so personal use only.
- **unknown**: treat as all rights reserved, so personal use only.
- **`--licenses personal`** includes everything except no-AI-training/OpenStax and prints a warning: the data and any model trained on it are **for private use only**. Same for `--include-vault` / `--include-chats` (your private notes). The manifest records `private_only`, and the fine-tune outputs carry it forward in `atelier_embed.json` / `atelier_llm.json` and `recipe.json`. This holds for weights trained on a rented GPU too: download them, don't publish them.
- Base model licences apply too (Llama community licence, Gemma terms, Qwen Apache-2.0).
