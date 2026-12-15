"""QLoRA fine-tune a small chat model on Atelier sft data, export GGUF + Ollama Modelfile."""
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

# name: (hf id, unsloth id, template family, params in B)
PRESETS = {
    "qwen3-4b": ("Qwen/Qwen3-4B-Instruct-2507", "unsloth/Qwen3-4B-Instruct-2507", "chatml", 4),
    "llama3.2-3b": ("meta-llama/Llama-3.2-3B-Instruct", "unsloth/Llama-3.2-3B-Instruct", "llama3", 3),
    "llama3.2-1b": ("meta-llama/Llama-3.2-1B-Instruct", "unsloth/Llama-3.2-1B-Instruct", "llama3", 1),
    "qwen2.5-1.5b": ("Qwen/Qwen2.5-1.5B-Instruct", "unsloth/Qwen2.5-1.5B-Instruct", "chatml", 1.5),
    "qwen2.5-7b": ("Qwen/Qwen2.5-7B-Instruct", "unsloth/Qwen2.5-7B-Instruct", "chatml", 7),
    "llama3.1-8b": ("meta-llama/Llama-3.1-8B-Instruct", "unsloth/Meta-Llama-3.1-8B-Instruct", "llama3", 8),
}

TEMPLATES = {
    "chatml": ('''{{- if .System }}<|im_start|>system
{{ .System }}<|im_end|>
{{ end }}
{{- range .Messages }}<|im_start|>{{ .Role }}
{{ .Content }}<|im_end|>
{{ end }}<|im_start|>assistant
''', ["<|im_end|>", "<|im_start|>"],
        ("<|im_start|>user\n", "<|im_start|>assistant\n")),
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
        return "chatml"
    if "<|start_header_id|>" in t:
        return "llama3"
    return hint or "chatml"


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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", default=str(HERE / "data"))
    ap.add_argument("--base", default="qwen3-4b", help="preset (" + ", ".join(PRESETS) + ") or any HF id")
    ap.add_argument("--family", default="", choices=["", "chatml", "llama3"], help="chat template for custom --base")
    ap.add_argument("--params", type=float, default=0, help="model size in B for custom --base (VRAM check)")
    ap.add_argument("--epochs", type=float, default=2)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--seq", type=int, default=2048)
    ap.add_argument("--bs", type=int, default=0, help="0 = auto (1 on <=8 GB, else 2)")
    ap.add_argument("--accum", type=int, default=0, help="0 = auto (8 on <=8 GB, else 4)")
    ap.add_argument("--quant", default="q4_k_m")
    ap.add_argument("--ctx", type=int, default=8192, help="num_ctx written to the Modelfile")
    ap.add_argument("--name", default="atelier-tuned", help="Ollama model name")
    ap.add_argument("--out", default="")
    ap.add_argument("--llama-cpp", default="", help="llama.cpp folder (GGUF export without Unsloth)")
    ap.add_argument("--no-unsloth", action="store_true")
    ap.add_argument("--force", action="store_true", help="train even if VRAM looks too small")
    ap.add_argument("--check", action="store_true", help="show hardware and what fits, then exit")
    a = ap.parse_args()

    d = hw.show()
    small = d["vram"] and d["vram"] < 9
    a.bs = a.bs or (1 if small else 2)
    a.accum = a.accum or (8 if small else 4)
    hf, uid, fam0, pb = PRESETS.get(a.base, (a.base, a.base, a.family, a.params))
    fam0 = a.family or fam0
    cap = hw.max_llm_b(d["vram"], d["unsloth"] and not a.no_unsloth)
    fits = d["cuda"] and (not pb or pb <= cap)
    print(f"\nbase {hf} (~{pb or '?'}B) | fits here: {'yes' if fits else 'no'} (limit ~{cap}B)")
    if a.check:
        return 0
    if not d["cuda"] and not a.force:
        print("No CUDA GPU. Use Colab (upload training/ + your sft JSONL, run this script there) or --force on a tiny model.")
        return 3
    if not fits and not a.force:
        print(f"Too big for {d['vram']} GB. Try --base llama3.2-1b / qwen2.5-1.5b, or Colab. --force to try anyway.")
        return 3

    data = Path(a.data)
    tr, ev = load(data / "sft.train.jsonl"), load(data / "sft.eval.jsonl")
    if not tr:
        print(f"No sft data in {data}. Run: python scripts/export_training.py --mode sft", file=sys.stderr)
        return 2
    man = json.loads((data / "sft.manifest.json").read_text(encoding="utf-8")) if (data / "sft.manifest.json").is_file() else {}
    system = man.get("system_prompt") or SYSTEM
    private = man.get("private_only", True)

    out = Path(a.out or HERE / "out" / f"llm-{a.base.replace('/', '_')}-{dt.datetime.now():%Y%m%d-%H%M}")
    out.mkdir(parents=True, exist_ok=True)
    use_us = d["unsloth"] and not a.no_unsloth
    import torch
    bf16 = d["bf16"]

    if use_us:
        from unsloth import FastLanguageModel
        model, tok = FastLanguageModel.from_pretrained(uid, max_seq_length=a.seq, load_in_4bit=True)
        model = FastLanguageModel.get_peft_model(
            model, r=a.rank, lora_alpha=a.rank, lora_dropout=0, bias="none", use_gradient_checkpointing="unsloth",
            target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"])
    else:
        from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
        from transformers import AutoModelForCausalLM, AutoTokenizer
        tok = AutoTokenizer.from_pretrained(hf)
        q = {}
        if d["cuda"] and d["bnb"]:
            from transformers import BitsAndBytesConfig
            q["quantization_config"] = BitsAndBytesConfig(
                load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
                bnb_4bit_compute_dtype=torch.bfloat16 if bf16 else torch.float16)
        model = AutoModelForCausalLM.from_pretrained(hf, device_map="auto" if d["cuda"] else None,
                                                     torch_dtype=torch.bfloat16 if bf16 else (torch.float16 if d["cuda"] else torch.float32), **q)
        if q:
            model = prepare_model_for_kbit_training(model)
        model = get_peft_model(model, LoraConfig(r=a.rank, lora_alpha=a.rank * 2, lora_dropout=0.05, task_type="CAUSAL_LM",
                                                 target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]))
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    fam = family(tok, fam0)

    from datasets import Dataset
    from trl import SFTConfig, SFTTrainer

    bos = tok.bos_token or ""

    def txt(rows):
        xs = [tok.apply_chat_template(r["messages"], tokenize=False) for r in rows]
        return Dataset.from_dict({"text": [x[len(bos):] if bos and x.startswith(bos) else x for x in xs]})

    dtr, dev = txt(tr), (txt(ev) if ev else None)
    cfg = SFTConfig(**kw(SFTConfig, output_dir=str(out / "ckpt"), dataset_text_field="text", max_seq_length=a.seq,
                         per_device_train_batch_size=a.bs, gradient_accumulation_steps=a.accum, num_train_epochs=a.epochs,
                         learning_rate=a.lr, lr_scheduler_type="cosine", warmup_ratio=0.05, logging_steps=10,
                         save_strategy="no", eval_strategy="epoch" if dev is not None else "no", report_to="none",
                         bf16=bool(d["cuda"] and bf16), fp16=bool(d["cuda"] and not bf16),
                         optim="adamw_8bit" if d["bnb"] and d["cuda"] else "adamw_torch", packing=False, seed=7))
    trainer = SFTTrainer(model=model, train_dataset=dtr, eval_dataset=dev, args=cfg, **kw(SFTTrainer, processing_class=tok))
    if use_us:
        try:
            from unsloth.chat_templates import train_on_responses_only
            ins, res = TEMPLATES[fam][2]
            trainer = train_on_responses_only(trainer, instruction_part=ins, response_part=res)
        except Exception as e:
            print(f"(training on full text: {e})")

    print(f"training on {len(tr)} examples ({'Unsloth' if use_us else 'transformers+peft'}) ...")
    stats = trainer.train()
    lora = out / "lora"
    model.save_pretrained(str(lora))
    tok.save_pretrained(str(lora))

    gguf = export(model, tok, out, a, use_us, hf, lora)
    src = f"./{gguf.relative_to(out).as_posix()}" if gguf else "./merged"
    (out / "Modelfile").write_text(modelfile(src, fam, system, a.ctx), encoding="utf-8")
    meta = {"base": hf, "family": fam, "examples": len(tr), "epochs": a.epochs, "rank": a.rank, "unsloth": use_us,
            "loss": getattr(stats, "training_loss", None), "gguf": str(gguf or ""), "data_filter": man.get("filter", {}),
            "private_only": private, "created": dt.datetime.now().isoformat(timespec="seconds")}
    (out / "atelier_llm.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

    print(f"\nsaved: {out}")
    if private:
        print("!! Trained on private/personal-use data: do not publish these weights or the GGUF.")
    print("Load it into Ollama:")
    print(f'  cd "{out}"')
    qz = "" if gguf and "f16" not in gguf.name else f" --quantize {a.quant[:2]}{a.quant[2:].upper()}"
    print(f"  ollama create {a.name} -f Modelfile{qz}")
    print(f"  ollama run {a.name}")
    print(f"Then pick '{a.name}' as Atelier's local model.")
    return 0


def export(model, tok, out: Path, a, use_us: bool, hf: str, lora: Path) -> Path | None:
    if use_us:
        try:
            model.save_pretrained_gguf(str(out / "gguf"), tok, quantization_method=a.quant)
            for p in sorted(list(out.glob("gguf*/*.gguf")) + list(out.glob("*.gguf")), key=lambda p: (a.quant.lower() not in p.name.lower(), p.name)):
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
            base = AutoModelForCausalLM.from_pretrained(hf, torch_dtype=torch.float16)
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
