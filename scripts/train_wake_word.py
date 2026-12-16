"""Train a custom "Atelier" wake word with openWakeWord (optional, run on the desktop or a Jetson).

Atelier's studio can record ~20 clips of you saying the wake word (Settings -> Presence -> Teach your wake word).
They are saved under <Atelier data>/wake_samples/<word>/pos (and /neg for other words).

What this script does
  1. Checks the optional training dependencies and your clips.
  2. Writes an openWakeWord training config (<out>/<word>.yml).
  3. With --run: runs openWakeWord's own training phases (synthetic clips -> augmentation -> model),
     then scores the new model on YOUR clips so you can see how often it hears you,
     and (when openWakeWord provides it) fits a small "custom verifier" on your clips so other voices pass less often.
  4. Prints the .onnx path to put in Settings -> Wake model.

Nothing runs by default; without --run it only checks and prints the plan.

Setup (once, in a separate virtual environment; a CUDA GPU makes this hours instead of days):
    pip install openwakeword torch torchaudio onnx onnxruntime pyyaml
    git clone https://github.com/dscripka/piper-sample-generator   (plus its en_US voice model, see its README)
    Download the negative feature data, room impulse responses and background audio that openWakeWord's
    training notebook (notebooks/automatic_model_training.ipynb) lists, and pass their paths below.
openWakeWord's code is Apache-2.0; its pretrained feature models are CC BY-NC-SA 4.0 (fine for personal use).
A model you train here is your own.

Example:
    python scripts/train_wake_word.py --piper ~/piper-sample-generator --negatives ~/oww/negative_features.npy \\
        --validation ~/oww/validation_set_features.npy --rir ~/oww/mit_rirs --background ~/oww/audioset_16k --run
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

NEEDED = ("openwakeword", "torch", "onnxruntime", "yaml")


def default_samples(word: str) -> Path:
    try:
        import db

        return db.ROOT_DIR / "wake_samples" / word
    except Exception:
        return ROOT / "wake_samples" / word


def find_samples(d: Path) -> dict[str, list[Path]]:
    return {k: sorted((d / k).glob("*.wav")) if (d / k).is_dir() else [] for k in ("pos", "neg")}


def missing_deps() -> list[str]:
    return [m for m in NEEDED if importlib.util.find_spec(m) is None]


def make_config(word: str, out: Path, args: argparse.Namespace) -> dict[str, Any]:
    """openWakeWord training config (keys follow openwakeword/examples/custom_model.yml)."""
    phrase = word.replace("_", " ")
    return {
        "model_name": word,
        "target_phrase": [phrase],
        # sound-alike words the model must learn to ignore
        "custom_negative_phrases": ["hotel", "a tell", "atlas", "italian", "a teller", "tell ya", "a daily", "stellar", "battery"],
        "n_samples": args.samples_n,
        "n_samples_val": max(1000, args.samples_n // 10),
        "tts_batch_size": 50,
        "augmentation_batch_size": 16,
        "piper_sample_generator_path": str(args.piper or ""),
        "output_dir": str(out),
        "rir_paths": [str(p) for p in (args.rir or [])],
        "background_paths": [str(p) for p in (args.background or [])],
        "background_paths_duplication_rate": [1 for _ in (args.background or [])],
        "false_positive_validation_data_path": str(args.validation or ""),
        "augmentation_rounds": 1,
        "feature_data_files": {"negatives": str(args.negatives)} if args.negatives else {},
        "batch_n_per_class": {"negatives": 50, "adversarial_negative": 50, "positive": 50},
        "model_type": "dnn",
        "layer_size": 32,
        "steps": args.steps,
        "max_negative_weight": 1500,
        "target_false_positives_per_hour": 0.2,
    }


def to_yaml(d: Any, indent: int = 0) -> str:
    """Tiny YAML writer for the config above (no PyYAML needed to write it)."""
    pad = "  " * indent
    lines: list[str] = []
    for k, v in d.items():
        if isinstance(v, dict):
            lines.append(f"{pad}{k}:" + ("" if v else " {}"))
            if v:
                lines.append(to_yaml(v, indent + 1))
        elif isinstance(v, list):
            lines.append(f"{pad}{k}:" + ("" if v else " []"))
            lines += [f"{pad}  - {json.dumps(x)}" for x in v]
        else:
            lines.append(f"{pad}{k}: {json.dumps(v)}")
    return "\n".join(lines)


def plan(cfg_path: Path) -> list[list[str]]:
    base = [sys.executable, "-m", "openwakeword.train", "--training_config", str(cfg_path)]
    return [base + ["--generate_clips"], base + ["--augment_clips"], base + ["--train_model"]]


def problems(args: argparse.Namespace, samples: dict[str, list[Path]]) -> list[str]:
    out = []
    if len(samples["pos"]) < 20:
        out.append(f"only {len(samples['pos'])} wake-word clips (record about 20 in the studio first)")
    for name in ("piper", "negatives", "validation"):
        p = getattr(args, name)
        if not p or not Path(p).expanduser().exists():
            out.append(f"--{name} path is missing")
    miss = missing_deps()
    if miss:
        out.append("not installed: " + ", ".join(miss))
    return out


def score_clips(model_path: Path, clips: list[Path]) -> list[float]:
    """Highest openWakeWord score per clip (uses Atelier's own clip reader)."""
    import numpy as np
    from openwakeword.model import Model

    import atelier_wake

    m = Model(wakeword_models=[str(model_path)], inference_framework="onnx")
    out = []
    for c in clips:
        pcm = np.frombuffer(atelier_wake.read_wav(c.read_bytes()).tobytes(), dtype=np.int16)
        m.reset()
        best = 0.0
        for i in range(0, len(pcm) - 1280 + 1, 1280):
            s = m.predict(pcm[i:i + 1280]) or {}
            best = max([best] + [float(v) for v in s.values()])
        out.append(best)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--word", default="atelier")
    ap.add_argument("--samples-dir", type=Path, default=None, help="folder with pos/ and neg/ clips (default: Atelier's data folder)")
    ap.add_argument("--out", type=Path, default=ROOT / "training" / "wake_word")
    ap.add_argument("--piper", type=Path, help="piper-sample-generator checkout")
    ap.add_argument("--negatives", type=Path, help="openWakeWord negative feature .npy")
    ap.add_argument("--validation", type=Path, help="false-positive validation feature .npy")
    ap.add_argument("--rir", type=Path, nargs="*", help="room impulse response folders")
    ap.add_argument("--background", type=Path, nargs="*", help="background audio folders (16 kHz)")
    ap.add_argument("--samples-n", type=int, default=20000, help="synthetic clips to generate")
    ap.add_argument("--steps", type=int, default=50000)
    ap.add_argument("--run", action="store_true", help="actually train (long; GPU recommended)")
    args = ap.parse_args(argv)

    word = "".join(ch for ch in args.word.lower() if ch.isalpha() or ch == "_") or "atelier"
    sdir = args.samples_dir or default_samples(word)
    samples = find_samples(sdir)
    out = args.out.expanduser()
    out.mkdir(parents=True, exist_ok=True)
    cfg = out / f"{word}.yml"
    cfg.write_text(to_yaml(make_config(word, out, args)) + "\n", encoding="utf-8")
    print(f"clips: {len(samples['pos'])} of '{word}', {len(samples['neg'])} other words  ({sdir})")
    print(f"config: {cfg}")
    for c in plan(cfg):
        print("  " + " ".join(c))
    bad = problems(args, samples)
    if bad:
        print("Not ready to train:\n  - " + "\n  - ".join(bad))
    if not args.run:
        print("Dry run. Add --run to train.")
        return 0 if not bad else 1
    if bad:
        return 1
    for c in plan(cfg):
        print("running:", " ".join(c[3:]), flush=True)
        if subprocess.run(c).returncode != 0:
            print("Training step failed; see openWakeWord's output above.")
            return 1
    model = out / f"{word}.onnx"
    if not model.is_file():
        found = sorted(out.rglob(f"{word}*.onnx"))
        model = found[0] if found else model
    if not model.is_file():
        print("Training finished but no .onnx model was found in", out)
        return 1
    pos = score_clips(model, samples["pos"])
    hit = sum(1 for s in pos if s >= 0.5)
    print(f"your clips: {hit}/{len(pos)} heard at 0.5 (median {sorted(pos)[len(pos) // 2]:.2f})")
    if samples["neg"]:
        neg = score_clips(model, samples["neg"])
        print(f"other words: {sum(1 for s in neg if s >= 0.5)}/{len(neg)} false wakes at 0.5")
        try:
            import openwakeword

            fn = getattr(openwakeword, "train_custom_verifier", None)
            if fn and len(samples["pos"]) >= 3:
                ver = out / f"{word}_verifier.pkl"
                fn(positive_reference_clips=[str(p) for p in samples["pos"]], negative_reference_clips=[str(p) for p in samples["neg"]],
                   output_path=str(ver), model_name=str(model))
                print("custom verifier:", ver, "(optional; Atelier doesn't load it yet)")
        except Exception as e:
            print("custom verifier skipped:", e)
    print(f"\nDone. In Atelier: Settings -> Presence -> Wake model = {model}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
