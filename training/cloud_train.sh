#!/usr/bin/env bash
# Fine-tune Atelier's chat model on a rented GPU (fresh RunPod PyTorch pod, or any Linux + CUDA box).
# Safe to re-run: finished steps are skipped and training resumes from its last checkpoint.
#
#   bash training/cloud_train.sh                          # qwen3.5-9b, data from training/data or /workspace/atelier-data.zip
#   bash training/cloud_train.sh --base qwen2.5-7b --name atelier-tuned -- --epochs 3
#
# Options: --base PRESET|HF_ID  --data DIR  --name OLLAMA_NAME  --run RUN_NAME  --save-steps N  --no-unsloth
# Anything after -- goes to training/finetune_llm.py.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(dirname "$HERE")"
WS="${WORKSPACE:-/workspace}"
{ [ -d "$WS" ] && [ -w "$WS" ]; } || WS="$HOME"
BASE="qwen3.5-9b"; DATA=""; NAME="atelier-tuned"; RUN=""; SAVE=50; NO_US=0; EXTRA=()
while [ $# -gt 0 ]; do
  case "$1" in
    --base) BASE="$2"; shift 2 ;;
    --data) DATA="$2"; shift 2 ;;
    --name) NAME="$2"; shift 2 ;;
    --run) RUN="$2"; shift 2 ;;
    --save-steps) SAVE="$2"; shift 2 ;;
    --no-unsloth) NO_US=1; shift ;;
    --) shift; EXTRA=("$@"); break ;;
    -h|--help) sed -n '2,11p' "$0"; exit 0 ;;
    *) echo "unknown option $1 (finetune args go after --)"; exit 2 ;;
  esac
done

ROOT="$WS/atelier"
mkdir -p "$ROOT"
export HF_HOME="${HF_HOME:-$WS/hf}" ATELIER_RUNS_DIR="${ATELIER_RUNS_DIR:-$ROOT/runs}" PIP_DISABLE_PIP_VERSION_CHECK=1
PY="${PYTHON:-python3}"
RUN="${RUN:-$NAME-${BASE//\//_}}"
OUT="$ROOT/out/$RUN"
say() { printf '\n\033[1;36m== %s\033[0m\n' "$*"; }

# 1. data ---------------------------------------------------------------
if [ -z "$DATA" ]; then
  if [ -f "$REPO/training/data/sft.train.jsonl" ]; then DATA="$REPO/training/data"
  else
    DATA="$WS/data"
    if [ ! -f "$DATA/sft.train.jsonl" ] && [ -f "$WS/atelier-data.zip" ]; then
      say "unpacking $WS/atelier-data.zip"
      mkdir -p "$DATA"
      "$PY" - "$WS/atelier-data.zip" "$DATA" <<'EOF'
import sys, zipfile, pathlib
z, out = zipfile.ZipFile(sys.argv[1]), pathlib.Path(sys.argv[2])
for m in z.infolist():
    n = pathlib.PurePosixPath(m.filename).name
    if not m.is_dir() and (n.startswith(("sft.", "embed_pairs.")) and n.endswith((".jsonl", ".json"))):
        (out / n).write_bytes(z.read(m))
EOF
    fi
  fi
fi
[ -f "$DATA/sft.train.jsonl" ] || { echo "No sft.train.jsonl in $DATA. Upload atelier-data.zip to $WS (docs/CLOUD_TRAINING.md) or pass --data."; exit 2; }
say "data: $DATA ($(wc -l < "$DATA/sft.train.jsonl") train examples)"

# 2. python deps (once per requirements change) ------------------------------
STAMP="$(cat "$HERE/requirements-train.txt" | sha256sum | cut -c1-16)-us$NO_US"
if [ "$(cat "$ROOT/.deps" 2>/dev/null || true)" != "$STAMP" ]; then
  say "installing training requirements"
  "$PY" -m pip install -q -r "$HERE/requirements-train.txt"
  if [ "$NO_US" = 0 ]; then "$PY" -m pip install -q unsloth || echo "(Unsloth didn't install; continuing with transformers + peft)"; fi
  echo "$STAMP" > "$ROOT/.deps"
fi
"$PY" -c "import torch, sys; sys.exit(0 if torch.cuda.is_available() else 1)" || { echo "PyTorch sees no CUDA GPU on this machine."; exit 3; }
nvidia-smi --query-gpu=name,memory.total,memory.used --format=csv,noheader || true

# transformers must know the base model's architecture (only config.json is fetched here)
HF_ID="$("$PY" -c "import sys; sys.path.insert(0, sys.argv[1]); import finetune_llm as f; print(f.PRESETS.get(sys.argv[2], (sys.argv[2],))[0])" "$HERE" "$BASE")"
CFG="import sys; from transformers import AutoConfig; AutoConfig.from_pretrained(sys.argv[1])"
if ! "$PY" -c "$CFG" "$HF_ID" >/dev/null 2>&1; then
  say "transformers doesn't know $HF_ID yet; upgrading it"
  "$PY" -m pip install -q -U transformers peft trl
  "$PY" -c "$CFG" "$HF_ID" >/dev/null || { echo "Can't load $HF_ID's config (unknown architecture, typo, or a gated model: huggingface-cli login)."; exit 4; }
fi

# 3. llama.cpp for GGUF export (fallback when Unsloth's export fails) ---------
LC="$ROOT/llama.cpp"; LCA=()
if [ ! -x "$LC/build/bin/llama-quantize" ]; then
  say "building llama.cpp (llama-quantize)"
  (
    set -e
    [ -d "$LC/.git" ] || git clone -q --depth 1 https://github.com/ggml-org/llama.cpp "$LC"
    "$PY" -m pip install -q -r "$LC/requirements/requirements-convert_hf_to_gguf.txt" || "$PY" -m pip install -q gguf sentencepiece
    command -v cmake >/dev/null || "$PY" -m pip install -q cmake
    cmake -S "$LC" -B "$LC/build" -DLLAMA_CURL=OFF -DGGML_CUDA=OFF >/dev/null
    cmake --build "$LC/build" --target llama-quantize -j"$(nproc)" >/dev/null
  ) || echo "(llama.cpp build failed; GGUF export relies on Unsloth)"
fi
[ -f "$LC/convert_hf_to_gguf.py" ] && LCA=(--llama-cpp "$LC")

# 4. train (resumes) ------------------------------------------------------------
gguf_of() { [ -f "$OUT/Modelfile" ] && sed -n 's#^FROM \./##p' "$OUT/Modelfile" | head -1; }
G="$(gguf_of || true)"
if [ -n "$G" ] && [ -f "$OUT/$G" ] && [[ "$G" == *.gguf ]]; then
  say "already trained and exported: $OUT/$G (delete $OUT to start over)"
else
  say "training $BASE -> $OUT"
  set +e
  "$PY" "$HERE/finetune_llm.py" --base "$BASE" --data "$DATA" --name "$NAME" --out "$OUT" --run-name "$RUN" \
    --resume --save-steps "$SAVE" "${LCA[@]}" "${EXTRA[@]}"
  rc=$?
  set -e
  [ $rc -eq 3 ] && { echo "Not enough GPU for $BASE here (see above)."; exit 3; }
  [ $rc -ne 0 ] && { echo "Training failed ($rc). Re-run this script to resume from the last checkpoint."; exit $rc; }
  G="$(gguf_of || true)"
fi

# 5. package for download ---------------------------------------------------
mkdir -p "$ROOT/download"
PKG="$ROOT/download/$RUN.tar"
if [ -n "$G" ] && [ -f "$OUT/$G" ] && [[ "$G" == *.gguf ]]; then
  files=("$G" Modelfile)
  for f in recipe.json atelier_llm.json; do [ -f "$OUT/$f" ] && files+=("$f"); done
  if [ ! -f "$PKG" ] || [ "$OUT/$G" -nt "$PKG" ] || [ "$OUT/Modelfile" -nt "$PKG" ]; then
    say "packing $PKG"
    tar -cf "$PKG.tmp" -C "$OUT" "${files[@]}" && mv "$PKG.tmp" "$PKG"
  fi
  say "download these"
  ls -lh "$PKG"
  for f in "${files[@]}"; do ls -lh "$OUT/$f"; done
  cat <<EOF

On your PC (PowerShell), after downloading $RUN.tar:
  mkdir \$HOME\\atelier-models\\$RUN; tar -xf $RUN.tar -C \$HOME\\atelier-models\\$RUN
  cd \$HOME\\atelier-models\\$RUN
  ollama create $NAME -f Modelfile
Then terminate the pod (RunPod console > Pods > Terminate) so billing stops.
EOF
else
  echo "No GGUF was made. The merged weights are in $OUT/merged (large). See docs/CLOUD_TRAINING.md, 'No GGUF'."
fi
if grep -q '"private_only": true' "$OUT/atelier_llm.json" 2>/dev/null; then
  echo "!! Trained on private/personal-use data (e.g. arXiv default-licence papers): keep these weights private."
fi
echo "recipe: $(cat "$OUT/recipe_run.txt" 2>/dev/null || echo "$OUT/recipe.json")"
