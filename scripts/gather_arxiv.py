"""Gather verified paper metadata from arXiv using the skill's search_arxiv.py."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

PYTHON_EXE = sys.executable
SEARCH_SCRIPT = str(
    Path.home()
    / ".gemini"
    / "config"
    / "plugins"
    / "scientific-literature"
    / "skills"
    / "literature_search_arxiv"
    / "scripts"
    / "search_arxiv.py"
)
OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "raw_arxiv"

# Foundational / landmark IDs across RAG & Local AI
LANDMARK_IDS = [
    # Foundational & Key RAG
    "2005.11401",  # Lewis et al. RAG
    "2004.04906",  # DPR
    "2002.08909",  # REALM
    "2112.04426",  # RETRO
    "2208.03299",  # Atlas
    "2312.10997",  # RAG Survey (Gao et al.)
    "2310.11511",  # Self-RAG
    "2401.15884",  # CRAG
    "2305.06983",  # FLARE
    "2404.16130",  # GraphRAG (Microsoft)
    "2309.15217",  # RAGAS
    "2401.18059",  # RAPTOR
    "2307.03172",  # Lost in the Middle
    "2405.14831",  # HippoRAG
    "2407.01219",  # Let's verify what this is / RankRAG etc.
    "2004.12832",  # ColBERT
    "2112.01488",  # ColBERTv2
    # Foundational & Key Local AI / Quantization / Inference / SLMs
    "2210.17323",  # GPTQ
    "2306.00978",  # AWQ
    "2305.14314",  # QLoRA
    "2208.07339",  # LLM.int8()
    "2309.06180",  # vLLM / PagedAttention
    "2211.17192",  # Speculative Decoding
    "2402.17764",  # BitNet b1.58
    "2306.14048",  # H2O KV Cache
    "2404.14219",  # Phi-3
    "2407.21783",  # Llama 3 Herd of Models
    "2501.12948",  # DeepSeek-R1
]

QUERIES = [
    ("rag_recent_2025_2026", 'ti:"Retrieval-Augmented Generation" AND submittedDate:[202501010000 TO 202612062359]', "submittedDate", "descending", 15),
    ("rag_agentic_graph", '(ti:GraphRAG OR ti:"Agentic RAG" OR ti:"Agentic Retrieval") AND (cat:cs.CL OR cat:cs.AI OR cat:cs.IR)', "submittedDate", "descending", 15),
    ("rag_eval_hybrid", '(ti:"Retrieval-Augmented" AND (ti:Benchmark OR ti:Evaluation OR ti:Reranking OR ti:Hybrid)) AND (cat:cs.CL OR cat:cs.IR)', "submittedDate", "descending", 12),
    ("local_ai_ondevice", '(ti:"On-Device" OR ti:"Edge" OR ti:"Local") AND (ti:"Language Model" OR ti:LLM OR ti:SLM) AND (cat:cs.CL OR cat:cs.LG OR cat:cs.DC)', "submittedDate", "descending", 15),
    ("local_ai_quant", '(ti:Quantization OR ti:GGUF OR ti:"1-bit" OR ti:"KV Cache" OR ti:"Speculative Decoding") AND (ti:LLM OR ti:"Language Model") AND submittedDate:[202401010000 TO 202612062359]', "submittedDate", "descending", 15),
    ("local_rag_bridge", '(abs:"on-device" OR abs:"local LLM" OR abs:"edge device" OR abs:"privacy-preserving") AND (ti:RAG OR ti:"Retrieval-Augmented")', "submittedDate", "descending", 12),
]


def run_search(args: list[str], out_file: Path) -> dict:
    cmd = [PYTHON_EXE, SEARCH_SCRIPT, *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        print(f"ERROR running {' '.join(args)}: {proc.stderr or proc.stdout}", file=sys.stderr)
        return {"status": "error", "papers": []}
    data = json.loads(proc.stdout)
    out_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return data


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Fetch landmark IDs in chunks of 14
    for idx in range(0, len(LANDMARK_IDS), 14):
        chunk = LANDMARK_IDS[idx : idx + 14]
        out_file = OUT_DIR / f"landmarks_{idx // 14 + 1}.json"
        print(f"Fetching landmark batch {idx // 14 + 1} ({len(chunk)} IDs)...")
        data = run_search(["--id_list", ",".join(chunk), "--max_results", str(len(chunk))], out_file)
        print(f"  -> got {data.get('results_count', 0)} papers")
        time.sleep(3.5)

    # 2. Fetch topic queries
    for name, query, sort_by, sort_order, max_res in QUERIES:
        out_file = OUT_DIR / f"{name}.json"
        print(f"Searching {name}...")
        data = run_search(
            [
                "--query", query,
                "--max_results", str(max_res),
                "--sort_by", sort_by,
                "--sort_order", sort_order,
            ],
            out_file,
        )
        print(f"  -> got {data.get('results_count', 0)} papers")
        time.sleep(3.5)


if __name__ == "__main__":
    main()
