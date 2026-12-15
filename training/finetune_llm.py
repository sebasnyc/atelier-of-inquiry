"""QLoRA fine-tune a chat model on Atelier sft data, export GGUF + Ollama Modelfile, record the recipe."""
from __future__ import annotations

import argparse
import datetime as dt
import inspect
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import hw  # noqa: E402
import recipe  # noqa: E402

# name: (hf id, unsloth id, template family, params in B)
PRESETS = {
    "qwen3.5-9b": ("Qwen/Qwen3.5-9B", "unsloth/Qwen3.5-9B", "qwen3", 9),
    "qwen3-4b": ("Qwen/Qwen3-4B-Instruct-2507", "unsloth/Qwen3-4B-Instruct-2507", "chatml", 4),
    "llama3.2-3b": ("meta-llama/Llama-3.2-3B-Instruct", "unsloth/Llama-3.2-3B-Instruct", "llama3", 3),
    "llama3.2-1b": ("meta-llama/Llama-3.2-1B-Instruct", "unsloth/Llama-3.2-1B-Instruct", "llama3", 1),
    "qwen2.5-1.5b": ("Qwen/Qwen2.5-1.5B-Instruct", "unsloth/Qwen2.5-1.5B-Instruct", "chatml", 1.5),
    "qwen2.5-7b": ("Qwen/Qwen2.5-7B-Instruct", "unsloth/Qwen2.5-7B-Instruct", "chatml", 7),
    "llama3.1-8b": ("meta-llama/Llama-3.1-8B-Instruct", "unsloth/Meta-Llama-3.1-8B-Instruct", "llama3", 8),
}
# image+text checkpoints: train only the language-model part
MULTIMODAL = {"qwen3.5-9b"}
TARGETS = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]
NO_THINK = "<think>\n\n</think>\n\n"

_CHATML_TOOLS = '''{{- if or .System .Tools }}<|im_start|>system
{{- if .System }}
{{ .System }}
{{- end }}
{{- if .Tools }}

# Tools

You may call one or more functions to assist with the user query.

You are provided with function signatures within <tools></tools> XML tags:
<tools>
{{- range .Tools }}
{"type": "function", "function": {{ .Function }}}
{{- end }}
</tools>

For each function call, return a json object with function name and arguments within <tool_call></tool_call> XML tags:
<tool_call>
{"name": <function-name>, "arguments": <args-json-object>}
</tool_call>
{{- end }}<|im_end|>
{{ end }}
{{- range $i, $_ := .Messages }}
{{- $last := eq (len (slice $.Messages $i)) 1 -}}
{{- if eq .Role "user" }}<|im_start|>user
{{ .Content }}<|im_end|>
{{ else if eq .Role "assistant" }}<|im_start|>assistant
{{ if .Content }}{{ .Content }}
{{- else if .ToolCalls }}<tool_call>
{{ range .ToolCalls }}{"name": "{{ .Function.Name }}", "arguments": {{ .Function.Arguments }}}
{{ end }}</tool_call>
{{- end }}{{ if not $last }}<|im_end|>
{{ end }}
{{- else if eq .Role "tool" }}<|im_start|>user
<tool_response>
{{ .Content }}
</tool_response><|im_end|>
{{ end }}
{{- if and (ne .Role "assistant") $last }}<|im_start|>assistant
__PREFILL__{{ end }}
{{- end }}'''

TEMPLATES = {
    "chatml": (_CHATML_TOOLS.replace("__PREFILL__", ""), ["<|im_end|>", "<|im_start|>"],
               ("<|im_start|>user\n", "<|im_start|>assistant\n")),
    # Qwen3 / Qwen3.5 with thinking off: the empty think block is part of the prompt, exactly as in training
    "qwen3": (_CHATML_TOOLS.replace("__PREFILL__", NO_THINK), ["<|im_end|>", "<|im_start|>"],
              ("<|im_start|>user\n", "<|im_start|>assistant\n" + NO_THINK)),
    "llama3": ('''{{- if .System }}<|start_header_id|>system<|end_header_id|>

{{ .System }}<|eot_id|>
{{- end }}
{{- range .Messages }}<|start_header_id|>{{ .Role }}<|end_header_id|>

{{ .Content }}<|eot_id|>
{{- end }}<|start_header_id|>assistant<|end_header_id|>

''', ["<|eot_id|>", "<|start_header_id|>", "<|end_header_id|>"],
        ("<|start_header_id|>user<|end_header_id|>\n\n", "<|start_header_id|>assistant<|end_header_id|>\n\n")),
}

SYSTEM = ("You are A.T.E.L.I.E.R., Sebastian's research archivist. Answer only from the retrieved passages, "
          "cite every claim as (Title, p. N), and if the passages don't contain the answer, say so plainly instead of guessing.")


def load(p: Path) -> list[dict]:
    if not p.is_file():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def family(tok, hint: str) -> str:
    t = getattr(tok, "chat_template", "") or ""
    if "<|im_start|>" in t:
        return hint if hint in ("chatml", "qwen3") else "qwen3" if "enable_thinking" in t else "chatml"
    if "<|start_header_id|>" in t:
        return "llama3"
    return hint or "chatml"


def no_think(text: str) -> str:
    """Make the last assistant turn start with an empty think block (Qwen3.x non-thinking format)."""
    i = text.rfind("<|im_start|>assistant\n")
    if i < 0:
        return text
    j = i + len("<|im_start|>assistant\n")
    body = text[j:]
    if body.startswith("<think>"):
        k = body.find("</think>")
        body = body[k + len("</think>"):].lstrip("\n") if k >= 0 else body
    return text[:j] + NO_THINK + body


def modelfile(src: str, fam: str, system: str, ctx: int) -> str:
    tpl, stops, _ = TEMPLATES[fam]
    sysq = system.replace('"""', "'''")
    lines = [f"FROM {src}", f'TEMPLATE """{tpl}"""', f'SYSTEM """{sysq}"""',
             "PARAMETER temperature 0.3", f"PARAMETER num_ctx {ctx}"]
    lines += [f'PARAMETER stop "{s}"' for s in stops]
    return "\n".join(lines) + "\n"


def kw(cls, **k) -> dict:
    ps = inspect.signature(cls.__init__).parameters
    out = {}
    for name, v in k.items():
        alts = {"max_seq_length": ("max_seq_length", "max_length"), "processing_class": ("processing_class", "tokenizer"),
                "eval_strategy": ("eval_strategy", "evaluation_strategy")}.get(name, (name,))
        for n in alts:
            if n in ps:
                out[n] = v
                break
    return out


def last_ckpt(d: Path) -> str | None:
    cs = [p for p in d.glob("checkpoint-*") if p.name.split("-")[-1].isdigit()]
    return str(max(cs, key=lambda p: int(p.name.split("-")[-1]))) if cs else None


def load_unsloth(uid: str, a, mm: bool):
    import unsloth
    common = dict(r=a.rank, lora_alpha=a.alpha, lora_dropout=a.dropout, bias="none", use_gradient_checkpointing="unsloth")
    if mm and hasattr(unsloth, "FastModel"):
        # Unsloth's loader for image+text checkpoints; vision layers stay frozen (unverified for Qwen3.5)
        model, tok = unsloth.FastModel.from_pretrained(uid, max_seq_length=a.seq, load_in_4bit=True)
        model = unsloth.FastModel.get_peft_model(model, finetune_vision_layers=False, finetune_language_layers=True,
                                                 finetune_attention_modules=True, finetune_mlp_modules=True, **common)
        return model, tok
    model, tok = unsloth.FastLanguageModel.from_pretrained(uid, max_seq_length=a.seq, load_in_4bit=True)
    model = unsloth.FastLanguageModel.get_peft_model(model, target_modules=TARGETS, **common)
    return model, tok


def load_hf(hf: str, a, d: dict, mm: bool):
    import torch
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer
    bf16 = d["bf16"]
    tok = AutoTokenizer.from_pretrained(hf)
    q = {}
    if d["cuda"] and d["bnb"]:
        from transformers import BitsAndBytesConfig
        q["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=torch.bfloat16 if bf16 else torch.float16)
    kws = dict(device_map="auto" if d["cuda"] else None,
               torch_dtype=torch.bfloat16 if bf16 else (torch.float16 if d["cuda"] else torch.float32), **q)
    targets: list[str] | str = TARGETS
    try:
        model = AutoModelForCausalLM.from_pretrained(hf, **kws)
    except (ValueError, KeyError) as e:
        if not mm:
            raise
        # image+text checkpoint: load it whole, put LoRA on the language model only (unverified for Qwen3.5)
        from transformers import AutoModelForImageTextToText
        print(f"(causal-LM load failed: {e}; loading as image-text model, training the language model only)")
        model = AutoModelForImageTextToText.from_pretrained(hf, **kws)
        targets = r".*language_model.*\.(" + "|".join(TARGETS) + r")$"
    if q:
        model = prepare_model_for_kbit_training(model)
    model = get_peft_model(model, LoraConfig(r=a.rank, lora_alpha=a.alpha, lora_dropout=a.dropout, task_type="CAUSAL_LM",
                                             target_modules=targets))
    return model, tok


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", default=str(HERE / "data"))
    ap.add_argument("--base", default="qwen3-4b", help="preset (" + ", ".join(PRESETS) + ") or any HF id")
    ap.add_argument("--family", default="", choices=["", "chatml", "qwen3", "llama3"], help="chat template for custom --base")
    ap.add_argument("--params", type=float, default=0, help="model size in B for custom --base (VRAM check)")
    ap.add_argument("--multimodal", action="store_true", help="custom --base is an image+text checkpoint")
    ap.add_argument("--epochs", type=float, default=2)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--alpha", type=int, default=0, help="LoRA alpha (0 = rank)")
    ap.add_argument("--dropout", type=float, default=0.0)
    ap.add_argument("--seq", type=int, default=2048)
    ap.add_argument("--bs", type=int, default=0, help="0 = auto (1 on <=8 GB, else 2)")
    ap.add_argument("--accum", type=int, default=0, help="0 = auto (8 on <=8 GB, else 4)")
    ap.add_argument("--warmup", type=float, default=0.05)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--quant", default="q4_k_m")
    ap.add_argument("--ctx", type=int, default=8192, help="num_ctx written to the Modelfile")
    ap.add_argument("--name", default="atelier-tuned", help="Ollama model name")
    ap.add_argument("--out", default="", help="output folder; reuse it with --resume to continue")
    ap.add_argument("--run-name", default="", help="recipe folder name (default <name>-<base>)")
    ap.add_argument("--eval-json", default="", help="eval results (e.g. from scripts/eval_answers.py) to store in the recipe")
    ap.add_argument("--save-steps", type=int, default=0, help="checkpoint every N steps (0 = once per epoch)")
    ap.add_argument("--resume", action="store_true", help="continue from the last checkpoint in --out")
    ap.add_argument("--replay-of", default="", help=argparse.SUPPRESS)
    ap.add_argument("--llama-cpp", default="", help="llama.cpp folder (GGUF export without Unsloth)")
    ap.add_argument("--no-unsloth", action="store_true")
    ap.add_argument("--force", action="store_true", help="train even if VRAM looks too small")
    ap.add_argument("--check", action="store_true", help="show hardware and what fits, then exit")
    a = ap.parse_args()

    d = hw.show()
    vram = d.get("vram_use", d["vram"])
    small = vram and vram < 9
    bs, accum = a.bs or (1 if small else 2), a.accum or (8 if small else 4)
    hf, uid, fam0, pb = PRESETS.get(a.base, (a.base, a.base, a.family, a.params))
    fam0 = a.family or fam0
    mm = a.base in MULTIMODAL or a.multimodal
    a.alpha = a.alpha or a.rank
    cap = hw.max_llm_b(vram, d["unsloth"] and not a.no_unsloth)
    fits = d["cuda"] and (not pb or pb <= cap)
    print(f"\nbase {hf} (~{pb or '?'}B{', image+text: training the language model only' if mm else ''}) | "
          f"fits here: {'yes' if fits else 'no'} (limit ~{cap}B)")
    if a.check:
        return 0
    if not d["cuda"] and not a.force:
        print("No CUDA GPU. Rent one (docs/CLOUD_TRAINING.md) or use Colab, or --force on a tiny model.")
        return 3
    if not fits and not a.force:
        print(f"Too big for {vram} GB usable. Try a smaller --base, or rent a GPU (docs/CLOUD_TRAINING.md). --force to try anyway.")
        return 3

    data = Path(a.data)
    tr, ev = load(data / "sft.train.jsonl"), load(data / "sft.eval.jsonl")
    if not tr:
        print(f"No sft data in {data}. Run: python scripts/export_training.py --mode sft", file=sys.stderr)
        return 2
    man = recipe.manifest(data, "llm")
    system = man.get("system_prompt") or SYSTEM
    private = man.get("private_only", True)

    tag = a.base.replace("/", "_")
    out = Path(a.out or HERE / "out" / f"llm-{tag}-{dt.datetime.now():%Y%m%d-%H%M}")
    out.mkdir(parents=True, exist_ok=True)
    use_us = d["unsloth"] and not a.no_unsloth
    hp = {"method": "qlora-4bit", "rank": a.rank, "alpha": a.alpha, "dropout": a.dropout, "targets": TARGETS, "epochs": a.epochs,
          "lr": a.lr, "scheduler": "cosine", "warmup_ratio": a.warmup, "seq": a.seq, "batch": bs, "accum": accum,
          "effective_batch": bs * accum, "optim": "adamw_8bit" if d["bnb"] and d["cuda"] else "adamw_torch", "seed": a.seed,
          "packing": False, "responses_only": use_us, "thinking": "off" if fam0 == "qwen3" else "n/a", "lm_only": mm,
          "trainer": "unsloth" if use_us else "transformers+peft", "quant": a.quant, "num_ctx": a.ctx}
    run = recipe.resume_dir(out) if a.resume else None
    run = recipe.start(kind="llm", name=a.run_name or f"{a.name}-{tag}", base=hf, preset=a.base if a.base in PRESETS else None,
                       hparams=hp, cli=recipe.cli_args(a), data=data, out=out, hw_info=d, eval_json=a.eval_json, run=run,
                       extra={"replayed_from": a.replay_of or None, "ollama_name": a.name})
    print(f"recipe: {run / 'recipe.json'}")

    try:
        model, tok, fam, stats = train(a, d, hf, uid, fam0, mm, use_us, out, tr, ev, bs, accum)
        lora = out / "lora"
        model.save_pretrained(str(lora))
        tok.save_pretrained(str(lora))
        gguf = export(model, tok, out, a, use_us, hf, lora)
    except BaseException as e:
        recipe.finish(run, status="failed", results={"error": f"{type(e).__name__}: {e}"[:500]})
        raise
    src = f"./{gguf.relative_to(out).as_posix()}" if gguf else "./merged"
    (out / "Modelfile").write_text(modelfile(src, fam, system, a.ctx), encoding="utf-8")
    meta = {"base": hf, "family": fam, "examples": len(tr), "epochs": a.epochs, "rank": a.rank, "unsloth": use_us,
            "loss": getattr(stats, "training_loss", None), "gguf": str(gguf or ""), "data_filter": man.get("filter", {}),
            "private_only": private, "recipe": str(run), "created": dt.datetime.now().isoformat(timespec="seconds")}
    (out / "atelier_llm.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    recipe.finish(run, results={"train_loss": meta["loss"], "examples": len(tr), "eval_examples": len(ev), "family": fam},
                  output={"lora": str(lora), "gguf": str(gguf or ""), "modelfile": str(out / "Modelfile")}, eval_json=a.eval_json)

    print(f"\nsaved: {out}")
    if private:
        print("!! Trained on private/personal-use data: do not publish these weights or the GGUF.")
    print("Load it into Ollama:")
    print(f'  cd "{out}"')
    qz = "" if gguf and "f16" not in gguf.name else f" --quantize {a.quant[:2]}{a.quant[2:].upper()}"
    print(f"  ollama create {a.name} -f Modelfile{qz}")
    print(f"  ollama run {a.name}")
    print(f"Then pick '{a.name}' as Atelier's local model.")
    print(f"recipe: {run}  (after evaluating: python training/recipe.py eval \"{run}\" results.json)")
    return 0


def train(a, d, hf, uid, fam0, mm, use_us, out, tr, ev, bs, accum):
    model, tok = load_unsloth(uid, a, mm) if use_us else load_hf(hf, a, d, mm)
    tt = getattr(tok, "tokenizer", tok)  # image+text loaders return a processor
    if tt.pad_token is None:
        tt.pad_token = tt.eos_token
    fam = family(tt, fam0)

    from datasets import Dataset
    from trl import SFTConfig, SFTTrainer

    bos = tt.bos_token or ""

    def render(m):
        try:
            x = tt.apply_chat_template(m, tokenize=False, enable_thinking=False)
        except TypeError:
            x = tt.apply_chat_template(m, tokenize=False)
        x = no_think(x) if fam == "qwen3" else x
        return x[len(bos):] if bos and x.startswith(bos) else x

    def txt(rows):
        return Dataset.from_dict({"text": [render(r["messages"]) for r in rows]})

    dtr, dev = txt(tr), (txt(ev) if ev else None)
    cfg = SFTConfig(**kw(SFTConfig, output_dir=str(out / "ckpt"), dataset_text_field="text", max_seq_length=a.seq,
                         per_device_train_batch_size=bs, gradient_accumulation_steps=accum, num_train_epochs=a.epochs,
                         learning_rate=a.lr, lr_scheduler_type="cosine", warmup_ratio=a.warmup, logging_steps=10,
                         save_strategy="steps" if a.save_steps else "epoch", save_steps=a.save_steps or 500, save_total_limit=2,
                         eval_strategy="epoch" if dev is not None else "no", report_to="none",
                         bf16=bool(d["cuda"] and d["bf16"]), fp16=bool(d["cuda"] and not d["bf16"]),
                         optim="adamw_8bit" if d["bnb"] and d["cuda"] else "adamw_torch", packing=False, seed=a.seed))
    trainer = SFTTrainer(model=model, train_dataset=dtr, eval_dataset=dev, args=cfg, **kw(SFTTrainer, processing_class=tt))
    if use_us:
        try:
            from unsloth.chat_templates import train_on_responses_only
            ins, res = TEMPLATES[fam][2]
            trainer = train_on_responses_only(trainer, instruction_part=ins, response_part=res)
        except Exception as e:
            print(f"(training on full text: {e})")

    ck = last_ckpt(out / "ckpt") if a.resume else None
    print(f"training on {len(tr)} examples ({'Unsloth' if use_us else 'transformers+peft'})" + (f", resuming {ck}" if ck else "") + " ...")
    stats = trainer.train(resume_from_checkpoint=ck) if ck else trainer.train()
    return model, (tok if use_us else tt), fam, stats


def export(model, tok, out: Path, a, use_us: bool, hf: str, lora: Path) -> Path | None:
    if use_us:
        try:
            model.save_pretrained_gguf(str(out / "gguf"), tok, quantization_method=a.quant)
            ggs = [p for p in list(out.glob("gguf*/*.gguf")) + list(out.glob("*.gguf")) if "mmproj" not in p.name.lower()]
            for p in sorted(ggs, key=lambda p: (a.quant.lower() not in p.name.lower(), p.name)):
                return p
        except Exception as e:
            print(f"Unsloth GGUF export failed ({e}); falling back to merged weights.")
    merged = out / "merged"
    try:
        if use_us:
            model.save_pretrained_merged(str(merged), tok, save_method="merged_16bit")
        else:
            import torch
            from peft import PeftModel
            from transformers import AutoModelForCausalLM
            try:
                base = AutoModelForCausalLM.from_pretrained(hf, torch_dtype=torch.float16)
            except (ValueError, KeyError):
                from transformers import AutoModelForImageTextToText
                base = AutoModelForImageTextToText.from_pretrained(hf, torch_dtype=torch.float16)
            PeftModel.from_pretrained(base, str(lora)).merge_and_unload().save_pretrained(str(merged), safe_serialization=True)
            tok.save_pretrained(str(merged))
    except Exception as e:
        print(f"Merge failed ({e}). The LoRA adapter is in {lora}.")
        return None
    lc = Path(a.llama_cpp) if a.llama_cpp else None
    if lc and (lc / "convert_hf_to_gguf.py").is_file():
        f16, q = out / "model-f16.gguf", out / f"model-{a.quant}.gguf"
        qbin = next((p for p in [lc / "build" / "bin" / "llama-quantize", lc / "build" / "bin" / "Release" / "llama-quantize.exe",
                                 lc / "llama-quantize", lc / "llama-quantize.exe"] if p.is_file()), None) or shutil.which("llama-quantize")
        try:
            if not f16.is_file():
                subprocess.run([sys.executable, str(lc / "convert_hf_to_gguf.py"), str(merged), "--outfile", str(f16), "--outtype", "f16"], check=True)
            if qbin:
                subprocess.run([str(qbin), str(f16), str(q), a.quant.upper()], check=True)
                return q
            return f16
        except Exception as e:
            print(f"llama.cpp conversion failed ({e}).")
    print("No GGUF made; Ollama will import ./merged (safetensors) and quantize it itself.")
    return None


if __name__ == "__main__":
    sys.exit(main())
