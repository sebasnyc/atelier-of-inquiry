"""Hardware probe for Atelier training. Run directly to see what this machine can do."""
from __future__ import annotations

import importlib.util as iu
import os
import platform
import sys
import json
import urllib.request

# (min VRAM GB, largest model in billions for 4-bit QLoRA with Unsloth)
TIERS = [(0, 0), (4, 1.5), (5.5, 3), (7, 4), (8, 8), (11, 14), (20, 32)]


def has(m: str) -> bool:
    try:
        return iu.find_spec(m) is not None
    except Exception:
        return False


def probe() -> dict:
    d = {"os": platform.system(), "py": sys.version.split()[0], "torch": None, "cuda": False, "gpu": "", "vram": 0.0,
         "bf16": False, "mps": False, "cpus": os.cpu_count() or 1, "unsloth": has("unsloth"),
         "bnb": has("bitsandbytes"), "st": has("sentence_transformers"), "trl": has("trl"), "peft": has("peft"),
         "cc": 0, "tcuda": "", "ram": 0.0, "ram_free": 0.0, "ollama": []}
    try:
        import psutil
        vm = psutil.virtual_memory()
        d["ram"], d["ram_free"] = round(vm.total / 1024**3, 1), round(vm.available / 1024**3, 1)
    except Exception:
        pass
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/ps", timeout=1.5) as r:
            d["ollama"] = [m.get("name", "") for m in json.load(r).get("models", []) if m.get("size_vram")]
    except Exception:
        pass
    try:
        import torch
        d["torch"] = torch.__version__
        if torch.cuda.is_available():
            p = torch.cuda.get_device_properties(0)
            d.update(cuda=True, gpu=p.name, vram=round(p.total_memory / 1024**3, 1), bf16=torch.cuda.is_bf16_supported(), cc=p.major)
        d["tcuda"] = torch.version.cuda or ""
        d["mps"] = bool(getattr(torch.backends, "mps", None) and torch.backends.mps.is_available())
    except Exception:
        pass
    return d


def max_llm_b(vram: float, unsloth: bool = True) -> float:
    v = vram if unsloth else vram / 1.6
    best = 0
    for need, b in TIERS:
        if v >= need:
            best = b
    return best


def advice(d: dict) -> list[str]:
    out = []
    if d["torch"] is None:
        return ["PyTorch is not installed. See docs/TRAINING.md step 0 (install the CUDA build if you have an NVIDIA GPU)."]
    if not d["cuda"]:
        out.append("No CUDA GPU visible to PyTorch.")
        out.append("Embedder fine-tune: works on CPU, slow (estimate: 1-4 h per 10k pairs). Use a small base (bge-small / minilm) to go faster.")
        out.append("LLM fine-tune: not practical on CPU. Use Google Colab (free T4, 15 GB) with training/finetune_llm.py, or skip it - RAG already works.")
        if d["torch"] and "+cpu" in d["torch"]:
            out.append("Note: your torch is a CPU build. If you do have an NVIDIA GPU, reinstall torch from the CUDA index.")
        return out
    b = max_llm_b(d["vram"], d["unsloth"])
    out.append(f"GPU: {d['gpu']} with {d['vram']} GB VRAM.")
    if d["cc"] >= 12 and d["tcuda"] and tuple(int(x) for x in d["tcuda"].split(".")[:2]) < (12, 8):
        out.append(f"RTX 50-series needs a CUDA 12.8+ torch build (you have {d['tcuda']}): pip install --force-reinstall torch --index-url https://download.pytorch.org/whl/cu128")
    if d["ollama"]:
        out.append("Ollama is holding VRAM (" + ", ".join(d["ollama"]) + "). Free it before training: " + "; ".join(f"ollama stop {m}" for m in d["ollama"]))
    if d["ram"] and d["ram"] <= 16:
        out.append(f"RAM {d['ram']} GB ({d['ram_free']} GB free): close browsers and games before training; under ~6 GB free, loading the model can stall.")
    out.append("Embedder fine-tune: yes (estimate: 5-20 min per 10k pairs).")
    if b == 0:
        out.append("LLM fine-tune: under 4 GB VRAM is too little. Use Colab.")
    elif b <= 3:
        out.append(f"LLM fine-tune: up to ~{b}B with 4-bit QLoRA (try --base llama3.2-1b or qwen2.5-1.5b; 3B is tight). Colab for bigger.")
    else:
        out.append(f"LLM fine-tune: up to ~{b}B with 4-bit QLoRA" + ("" if d["unsloth"] else " (estimate without Unsloth; install it for ~1.6x headroom)") + ".")
    if not d["bnb"]:
        out.append("bitsandbytes missing: 4-bit loading unavailable (pip install bitsandbytes).")
    return out


def show(d: dict | None = None) -> dict:
    d = d or probe()
    print(f"OS {d['os']} | Python {d['py']} | torch {d['torch'] or '-'} | CPUs {d['cpus']}")
    print(f"CUDA {d['cuda']}  GPU {d['gpu'] or '-'}  VRAM {d['vram']} GB  bf16 {d['bf16']}  MPS {d['mps']}")
    print("libs: " + "  ".join(f"{k} {'ok' if d[k] else '-'}" for k in ("st", "trl", "peft", "bnb", "unsloth")))
    for line in advice(d):
        print(" - " + line)
    return d


if __name__ == "__main__":
    show()
