# Fine-tuning on a rented GPU (RunPod)

`qwen3.5-9b` doesn't fit for QLoRA training on an 8 GB card, so it trains on a rented RTX 4090 (24 GB). One script does the whole job on the pod: `training/cloud_train.sh`. It's safe to re-run: it skips what's finished and resumes training from the last checkpoint.

**Cost:** about $0.34–0.89/hr for an RTX 4090 per a 2026 pricing roundup; check RunPod's current price. Add storage for the volume while it exists. A run is roughly 1–2 hours including downloads (an estimate; it depends on how many examples you export).

**Licensing:** if your data includes arXiv papers under arXiv's default licence (`--licenses personal`), or your vault notes or chats, the weights you get are **for private use only**. Never upload them to Hugging Face or share the GGUF. The data also leaves your PC for RunPod's machine, so only send what you're comfortable storing there, and delete the pod's volume when you're done.

## 1. Export the data at home

```powershell
cd $HOME\atelier-of-inquiry
ollama pull qwen2.5:7b
python scripts\export_training.py --mode sft --limit 3000
Compress-Archive -Force training\data\sft.* $HOME\Desktop\atelier-data.zip
```

The zip holds `sft.train.jsonl`, `sft.eval.jsonl` and `sft.manifest.json` (the manifest records the licence filter, which the recipe copies).

## 2. Create the pod

1. runpod.io > sign in > Billing: add a little credit (\$10 is plenty for one run).
2. Pods > Deploy. GPU: **RTX 4090** (24 GB). Template: **RunPod PyTorch** (any 2.x).
3. Container disk 30 GB, **Volume 80 GB** mounted at `/workspace` (the base model download is ~19 GB, plus checkpoints and the GGUF; the merged-weights fallback needs another ~18 GB).
4. On-Demand is simplest. Spot/interruptible is cheaper and also works, because the script resumes, but you may have to restart it.
5. Deploy, wait until it's running, then Connect > **Jupyter Lab**.

## 3. Upload and run

In Jupyter, open the file browser at `/workspace` and drag `atelier-data.zip` in (the upload button works too). Then File > New > Terminal:

```bash
cd /workspace
git clone https://github.com/sebasnyc/atelier-of-inquiry.git    # or upload a zip of the repo
cd atelier-of-inquiry
git checkout jarvis-upgrades                                    # until it's merged
tmux new -s train                                               # keeps running if the browser tab closes
bash training/cloud_train.sh --base qwen3.5-9b
```

`Ctrl+B` then `D` detaches; `tmux attach -t train` comes back. If the pod or the connection drops, run the same `cloud_train.sh` command again: it resumes from the last checkpoint (saved every 50 steps).

What it does: unpacks the zip to `/workspace/data`, installs `training/requirements-train.txt` and Unsloth (once), upgrades transformers if it doesn't know the base model yet, builds llama.cpp's quantizer as an export fallback, trains with `finetune_llm.py`, exports a `q4_k_m` GGUF, writes the recipe, and packs everything you need into one file. Extra trainer options go after `--`, e.g. `bash training/cloud_train.sh -- --epochs 3`.

Other bases work the same way: `--base qwen2.5-7b` (also fits at home on the desktop), or any Hugging Face id.

## 4. Download

When it finishes it prints the files. In Jupyter, browse to `/workspace/atelier/download/`, right-click `atelier-tuned-qwen3.5-9b.tar` > Download (about 5–6 GB). If the browser download is slow or breaks, use RunPod's CLI instead: in the pod terminal `runpodctl send /workspace/atelier/download/atelier-tuned-qwen3.5-9b.tar`, then on your PC `runpodctl receive <the code it prints>`.

The tar contains the GGUF, the `Modelfile`, `recipe.json` and `atelier_llm.json`.

## 5. Load it into Ollama

```powershell
mkdir $HOME\atelier-models\atelier-tuned-qwen3.5-9b
tar -xf atelier-tuned-qwen3.5-9b.tar -C $HOME\atelier-models\atelier-tuned-qwen3.5-9b
cd $HOME\atelier-models\atelier-tuned-qwen3.5-9b
ollama create atelier-tuned -f Modelfile
ollama run atelier-tuned "What does the library say about tokamak disruptions?"
```

Atelier prefers `atelier-tuned` when its model field is empty; otherwise type `atelier-tuned` under Settings > Brain. Keep the recipe: copy `recipe.json` to `training\runs\atelier-tuned-qwen3.5-9b\recipe.json` in the repo, then compare it with the stock model (docs/MODELS.md, "Comparing models") and attach the result: `python training\recipe.py eval training\runs\atelier-tuned-qwen3.5-9b runs\tuned.json`.

## 6. Terminate the pod

RunPod console > Pods > your pod > **Terminate**. "Stop" keeps the volume, and the volume keeps billing. Download first: terminating deletes `/workspace`.

## What's unverified for Qwen3.5

Written before anyone ran it end to end, so expect to adjust:

- The Hugging Face id `Qwen/Qwen3.5-9B` and Unsloth's `unsloth/Qwen3.5-9B` are assumed. If either name differs, pass the right one: `--base <hf id> --family qwen3 --params 9 --multimodal`.
- Qwen3.5 checkpoints are image+text. The script trains only the language model (Unsloth `FastModel` with vision layers frozen, or the transformers image-text class with LoRA limited to `language_model` modules). Neither path has been run on Qwen3.5. Qwen3.5 also mixes attention types; LoRA targets the standard projection names and may skip layers that use other names.
- The tuned GGUF is expected to be **text-only** (no vision projector in the Modelfile). Keep `vision_model` set to `qwen3.5:9b` for images.
- Whether Ollama imports a llama.cpp-converted Qwen3.5 GGUF depends on your Ollama version. If `ollama create` fails, run it with llama.cpp instead: `llama-server -m <the .gguf> --jinja -c 8192 --port 8080`, and set Atelier's local base URL to `http://127.0.0.1:8080/v1`.
- Training uses Qwen's non-thinking format (an empty `<think></think>` block before every answer), and the Modelfile prompts the same way, so `atelier-tuned` never thinks. Tool calls aren't in the training data; the Modelfile still advertises tools, and Atelier parses JSON or XML-style calls if the model drifts.

## No GGUF?

If both Unsloth's export and the llama.cpp fallback failed, the merged weights are in `/workspace/atelier/out/<run>/merged`. Converting them is a llama.cpp job (`python llama.cpp/convert_hf_to_gguf.py merged --outfile model-f16.gguf`, then `llama-quantize model-f16.gguf model-q4_k_m.gguf Q4_K_M`); point the Modelfile's `FROM` at the result. Do this on the pod, not at home: the merged folder is ~18 GB.
