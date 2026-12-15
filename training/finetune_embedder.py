"""Fine-tune a sentence-transformers embedder on Atelier embed-pairs (MultipleNegativesRankingLoss), record the recipe."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import hw  # noqa: E402
import recipe  # noqa: E402

# name: (hf id, trust_remote_code). Prefixes mirror rag_engine: nomic-named models get search_query/search_document.
PRESETS = {
    "nomic": ("nomic-ai/nomic-embed-text-v1.5", True),
    "gemma": ("google/embeddinggemma-300m", False),
    "bge-small": ("BAAI/bge-small-en-v1.5", False),
    "minilm": ("sentence-transformers/all-MiniLM-L6-v2", False),
}


def doc(r: dict, dp: str, title: bool) -> str:
    return dp + (f"{r.get('title') or ''}. " if title else "") + r["positive"]


def load(p: Path) -> list[dict]:
    if not p.is_file():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def evaluate(model, ev: list[dict], tr: list[dict], qp: str, dp: str, k: int, n_dis: int, bs: int, title: bool) -> dict:
    import numpy as np
    docs, seen = [], set()
    for r in ev + random.Random(0).sample(tr, min(n_dis, len(tr))):
        if r["chunk_id"] not in seen:
            seen.add(r["chunk_id"])
            docs.append(r)
    idx = {r["chunk_id"]: i for i, r in enumerate(docs)}
    D = model.encode([doc(r, dp, title) for r in docs], batch_size=bs, normalize_embeddings=True, show_progress_bar=False)
    Q = model.encode([qp + r["query"] for r in ev], batch_size=bs, normalize_embeddings=True, show_progress_bar=False)
    S = np.asarray(Q) @ np.asarray(D).T
    hit, rr = 0, 0.0
    for i, r in enumerate(ev):
        rank = int((S[i] > S[i, idx[r["chunk_id"]]]).sum()) + 1
        hit += rank <= k
        rr += 1 / rank if rank <= k else 0
    n = max(len(ev), 1)
    return {f"recall@{k}": round(hit / n, 4), f"mrr@{k}": round(rr / n, 4), "queries": len(ev), "corpus": len(docs)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", default=str(HERE / "data"))
    ap.add_argument("--base", default="nomic", help="preset (" + ", ".join(PRESETS) + ") or any HF / local model path")
    ap.add_argument("--qp", default=None, help="query prefix override (Atelier only applies nomic/e5 prefixes)")
    ap.add_argument("--dp", default=None, help="document prefix override")
    ap.add_argument("--no-title", action="store_true", help="don't prepend the paper title (Atelier embeds 'Title. text')")
    ap.add_argument("--epochs", type=float, default=1)
    ap.add_argument("--bs", type=int, default=0, help="batch size (0 = auto); bigger = better negatives")
    ap.add_argument("--cached", action="store_true", help="CachedMNRL: big effective batch on small VRAM")
    ap.add_argument("--lr", type=float, default=2e-5)
    ap.add_argument("--max-seq", type=int, default=384)
    ap.add_argument("--max-pairs", type=int, default=0)
    ap.add_argument("--k", type=int, default=10)
    ap.add_argument("--distractors", type=int, default=3000, help="extra train passages added to the eval corpus")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="")
    ap.add_argument("--run-name", default="", help="recipe folder name (default embedder-<base>)")
    ap.add_argument("--eval-json", default="", help="extra eval results to store in the recipe")
    ap.add_argument("--replay-of", default="", help=argparse.SUPPRESS)
    ap.add_argument("--check", action="store_true", help="show hardware and exit")
    a = ap.parse_args()

    d = hw.show()
    if a.check:
        return 0
    if not d["st"]:
        print("sentence-transformers missing: pip install -r training/requirements-train.txt", file=sys.stderr)
        return 2

    data = Path(a.data)
    tr, ev = load(data / "embed_pairs.train.jsonl"), load(data / "embed_pairs.eval.jsonl")
    if not tr:
        print(f"No pairs in {data}. Run: python scripts/export_training.py --mode embed-pairs", file=sys.stderr)
        return 2
    man = recipe.manifest(data, "embedder")
    if a.max_pairs:
        random.Random(1).shuffle(tr)
        tr = tr[: a.max_pairs]

    hf, trust = PRESETS.get(a.base, (a.base, True))
    nomic = "nomic" in hf.lower()
    qp = a.qp if a.qp is not None else ("search_query: " if nomic else "")
    dp = a.dp if a.dp is not None else ("search_document: " if nomic else "")
    ttl = not a.no_title
    tag = a.base if a.base in PRESETS else Path(hf).name.lower().replace("_", "-")[:40]
    dev = "cuda" if d["cuda"] else "mps" if d["mps"] else "cpu"
    bs = a.bs or (64 if d["vram"] >= 12 else 32 if d["cuda"] else 16)
    half = dict(fp16=False, bf16=False)
    if d["cuda"]:
        half = dict(bf16=True, fp16=False) if d["bf16"] else dict(fp16="gemma" not in hf.lower(), bf16=False)
    if dev == "cpu":
        print(f"Training on CPU: expect it to be slow ({len(tr)} pairs).")

    out = Path(a.out or HERE / "out" / f"embedder-{tag}-{dt.datetime.now():%Y%m%d-%H%M}")
    out.mkdir(parents=True, exist_ok=True)
    hp = {"loss": "CachedMNRL" if a.cached else "MNRL", "epochs": a.epochs, "batch": bs, "lr": a.lr, "warmup_ratio": 0.1,
          "max_seq": a.max_seq, "pairs": len(tr), "max_pairs": a.max_pairs, "query_prefix": qp, "doc_prefix": dp, "title": ttl,
          "k": a.k, "distractors": a.distractors, "seed": a.seed, "precision": "bf16" if half["bf16"] else "fp16" if half["fp16"] else "fp32",
          "trust_remote_code": trust, "device": dev}
    run = recipe.start(kind="embedder", name=a.run_name or f"embedder-{tag}", base=hf, preset=a.base if a.base in PRESETS else None,
                       hparams=hp, cli=recipe.cli_args(a), data=data, out=out, hw_info=d, eval_json=a.eval_json,
                       extra={"replayed_from": a.replay_of or None})
    print(f"recipe: {run / 'recipe.json'}")
    try:
        return _train(a, d, hf, trust, tr, ev, qp, dp, ttl, dev, bs, half, out, man, run, nomic)
    except BaseException as e:
        recipe.finish(run, status="failed", results={"error": f"{type(e).__name__}: {e}"[:500]})
        raise


def _train(a, d, hf, trust, tr, ev, qp, dp, ttl, dev, bs, half, out, man, run, nomic) -> int:
    from sentence_transformers import SentenceTransformer, losses
    random.seed(a.seed)
    try:
        import torch
        torch.manual_seed(a.seed)
    except Exception:
        pass
    model = SentenceTransformer(hf, device=dev, trust_remote_code=trust)
    model.max_seq_length = min(a.max_seq, model.max_seq_length or a.max_seq)

    before = evaluate(model, ev, tr, qp, dp, a.k, a.distractors, bs, ttl) if ev else {}
    if before:
        print("before:", before)

    loss = (losses.CachedMultipleNegativesRankingLoss(model, mini_batch_size=8) if a.cached
            else losses.MultipleNegativesRankingLoss(model))
    anchors, poss = [qp + r["query"] for r in tr], [doc(r, dp, ttl) for r in tr]

    try:
        from datasets import Dataset
        from sentence_transformers import SentenceTransformerTrainer, SentenceTransformerTrainingArguments
        from sentence_transformers.training_args import BatchSamplers
        args = SentenceTransformerTrainingArguments(
            output_dir=str(out / "ckpt"), num_train_epochs=a.epochs, per_device_train_batch_size=bs,
            learning_rate=a.lr, warmup_ratio=0.1, batch_sampler=BatchSamplers.NO_DUPLICATES,
            logging_steps=25, save_strategy="no", report_to="none", seed=a.seed, **half)
        SentenceTransformerTrainer(model=model, args=args, loss=loss,
                                   train_dataset=Dataset.from_dict({"anchor": anchors, "positive": poss})).train()
    except ImportError as e:
        print(f"(new trainer API unavailable: {e}; using model.fit)")
        from sentence_transformers import InputExample
        from torch.utils.data import DataLoader
        try:
            from sentence_transformers.datasets import NoDuplicatesDataLoader as DL
            dl = DL([InputExample(texts=[q, p]) for q, p in zip(anchors, poss)], batch_size=bs)
        except ImportError:
            dl = DataLoader([InputExample(texts=[q, p]) for q, p in zip(anchors, poss)], batch_size=bs, shuffle=True)
        steps = int(len(dl) * a.epochs)
        model.fit(train_objectives=[(dl, loss)], epochs=max(1, round(a.epochs)), warmup_steps=steps // 10,
                  optimizer_params={"lr": a.lr}, use_amp=bool(half["fp16"] or half["bf16"]))

    after = evaluate(model, ev, tr, qp, dp, a.k, a.distractors, bs, ttl) if ev else {}
    if after:
        print("after: ", after)
    try:
        model.prompts = {"query": qp, "document": dp}
    except Exception:
        pass
    model.save(str(out))
    meta = {"base": hf, "query_prefix": qp, "doc_prefix": dp, "dim": model.get_sentence_embedding_dimension(),
            "trust_remote_code": trust, "pairs": len(tr), "epochs": a.epochs, "batch": bs, "before": before, "after": after,
            "data_filter": man.get("filter", {}), "private_only": man.get("private_only", True),
            "created": dt.datetime.now().isoformat(timespec="seconds")}
    (out / "atelier_embed.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    recipe.finish(run, results={"before": before, "after": after, "dim": meta["dim"]}, eval_json=a.eval_json)

    if before and after:
        k = f"recall@{a.k}"
        verdict = "better" if after[k] > before[k] else "not better - keep the base model"
        print(f"\n{k}: {before[k]:.3f} -> {after[k]:.3f}  ({verdict})")
    print(f"\nsaved: {out}\nrecipe: {run}")
    if meta["private_only"]:
        print("!! Trained on private/personal-use data: do not publish these weights.")
    print("Point Atelier at it (PowerShell, this session / permanently):")
    pre = "nomic" if nomic and qp == "search_query: " else "none" if not (qp or dp) else ""
    print(f'  $env:ATELIER_EMBED_PATH = "{out}"' + (f'; $env:ATELIER_EMBED_PREFIX = "{pre}"' if pre else ""))
    print(f'  setx ATELIER_EMBED_PATH "{out}"' + (f'; setx ATELIER_EMBED_PREFIX "{pre}"' if pre else ""))
    if not pre:
        print("  (custom prefixes: Atelier only applies nomic/e5 prefixes, so queries won't match training)")
    print("Atelier stores vectors per model, so re-embed once (from the repo folder; --save makes it the app default):")
    print(f'  python scripts/embed_library.py --path "{out}" --save')
    return 0


if __name__ == "__main__":
    sys.exit(main())
