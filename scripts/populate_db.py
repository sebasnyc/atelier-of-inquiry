"""Curate 60 verified Local AI & RAG papers from arXiv + OpenAlex into papers_db.sqlite."""

from __future__ import annotations

import glob
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

import db  # noqa: E402

PYTHON_EXE = sys.executable
OPENALEX_SCRIPT = str(
    Path.home()
    / ".gemini"
    / "config"
    / "plugins"
    / "scientific-literature"
    / "skills"
    / "literature_search_openalex"
    / "scripts"
    / "openalex_cli.py"
)

# Curated catalog: base arXiv ID -> (domain, subtopic, tags, optional curated key_takeaway)
CURATED_CATALOG: dict[str, tuple[str, str, list[str], str]] = {
    # --- RAG: Foundational ---
    "2005.11401": (
        "RAG",
        "Foundational RAG",
        ["rag", "foundational", "seq2seq", "dense-retrieval"],
        "Original RAG formulation combining parametric seq2seq memory with a non-parametric dense Wikipedia index.",
    ),
    "2004.04906": (
        "RAG",
        "Foundational RAG",
        ["dpr", "dense-retrieval", "bi-encoder", "foundational"],
        "Showed dual-encoder dense passage retrieval outperforms BM25 on open-domain QA.",
    ),
    "2002.08909": (
        "RAG",
        "Foundational RAG",
        ["realm", "pretraining", "retrieval", "foundational"],
        "Pre-trained masked language models end-to-end with a differentiable latent knowledge retriever.",
    ),
    "2112.04426": (
        "RAG",
        "Foundational RAG",
        ["retro", "chunked-cross-attention", "scaling", "foundational"],
        "Retrieved nearest neighbors from a 2-trillion-token database via chunked cross-attention.",
    ),
    "2208.03299": (
        "RAG",
        "Foundational RAG",
        ["atlas", "few-shot", "fusion-in-decoder", "foundational"],
        "Jointly pre-trained retriever and generator for strong few-shot knowledge-intensive tasks.",
    ),
    "2312.10997": (
        "RAG",
        "Foundational RAG",
        ["survey", "naive-rag", "advanced-rag", "modular-rag"],
        "Comprehensive survey categorizing RAG paradigms into Naive, Advanced, and Modular RAG.",
    ),
    "2307.03172": (
        "RAG",
        "Foundational RAG",
        ["long-context", "lost-in-the-middle", "context-window", "attention"],
        "Demonstrated U-shaped performance degradation when relevant retrieved evidence sits in the middle of long contexts.",
    ),
    "2407.01219": (
        "RAG",
        "Foundational RAG",
        ["best-practices", "pipeline", "reranking", "chunking"],
        "Systematic empirical study of RAG module choices across query rewriting, chunking, retrieval, and reranking.",
    ),
    # --- RAG: Hybrid Retrieval, Late Interaction & Reranking ---
    "2004.12832": (
        "RAG",
        "Hybrid Retrieval & Reranking",
        ["colbert", "late-interaction", "retrieval", "efficiency"],
        "Introduced late-interaction MaxSim scoring over token embeddings for fast and accurate neural retrieval.",
    ),
    "2112.01488": (
        "RAG",
        "Hybrid Retrieval & Reranking",
        ["colbertv2", "residual-compression", "late-interaction", "retrieval"],
        "Combined denoised supervision and centroid residual compression to shrink ColBERT index footprints by 6-10x.",
    ),
    "2401.18059": (
        "RAG",
        "Hybrid Retrieval & Reranking",
        ["raptor", "hierarchical", "tree-retrieval", "summarization"],
        "Built recursive abstractive summary trees over document chunks to answer both local and global queries.",
    ),
    "2611.40413": (
        "RAG",
        "Hybrid Retrieval & Reranking",
        ["reranker", "multimodal-rag", "evidence-localization", "sub-billion"],
        "",
    ),
    "2611.41367": (
        "RAG",
        "Hybrid Retrieval & Reranking",
        ["knowledge-conflict", "reranking", "context-selection"],
        "",
    ),
    "2612.01132": (
        "RAG",
        "Hybrid Retrieval & Reranking",
        ["knowledge-conflict", "representation-editing", "faithfulness"],
        "",
    ),
    # --- RAG: Agentic, Active & Corrective ---
    "2305.06983": (
        "RAG",
        "Agentic & Active RAG",
        ["flare", "active-rag", "iterative-retrieval", "confidence"],
        "Iteratively triggered retrieval during generation whenever upcoming token probabilities dropped below a threshold.",
    ),
    "2310.11511": (
        "RAG",
        "Agentic & Active RAG",
        ["self-rag", "reflection-tokens", "adaptive-retrieval", "critique"],
        "Trained an LM to emit reflection tokens deciding when to retrieve and critiquing support and utility.",
    ),
    "2401.15884": (
        "RAG",
        "Agentic & Active RAG",
        ["crag", "corrective-rag", "evaluator", "web-fallback"],
        "Added a lightweight retrieval evaluator to filter, decompose, or fall back to web search on bad retrievals.",
    ),
    "2610.34872": (
        "RAG",
        "Agentic & Active RAG",
        ["agentic-rag", "conformal-prediction", "factuality", "adaptive-retrieval"],
        "",
    ),
    "2610.35056": (
        "RAG",
        "Agentic & Active RAG",
        ["multi-agent-rag", "hallucination", "attention-rewards"],
        "",
    ),
    "2610.36335": (
        "RAG",
        "Agentic & Active RAG",
        ["agentic-rag", "ontology", "faithful-reasoning"],
        "",
    ),
    # --- RAG: GraphRAG ---
    "2404.16130": (
        "RAG",
        "GraphRAG",
        ["graphrag", "knowledge-graph", "community-detection", "summarization"],
        "Built entity knowledge graphs and hierarchical community summaries to answer global sensemaking queries.",
    ),
    "2405.14831": (
        "RAG",
        "GraphRAG",
        ["hipporag", "knowledge-graph", "personalized-pagerank", "multi-hop"],
        "Paired LLM-extracted knowledge graphs with Personalized PageRank for single-step multi-hop associative retrieval.",
    ),
    "2611.27350": (
        "RAG",
        "GraphRAG",
        ["graphrag", "evidence-intervention", "diagnostics"],
        "",
    ),
    "2610.37237": (
        "RAG",
        "GraphRAG",
        ["graphrag", "provenance", "explainability"],
        "",
    ),
    "2611.09658": (
        "RAG",
        "GraphRAG",
        ["graphrag", "differential-privacy", "privacy"],
        "",
    ),
    "2612.01979": (
        "RAG",
        "GraphRAG",
        ["graphrag", "relation-free-graphs", "coverage"],
        "",
    ),
    # --- RAG: Evaluation & Security ---
    "2309.15217": (
        "RAG",
        "RAG Evaluation & Security",
        ["ragas", "evaluation", "faithfulness", "reference-free"],
        "Introduced reference-free metrics (faithfulness, answer relevance, context relevance) for RAG pipelines.",
    ),
    "2609.05760": (
        "RAG",
        "RAG Evaluation & Security",
        ["benchmarking", "evaluation", "ragmark"],
        "",
    ),
    "2609.11758": (
        "RAG",
        "RAG Evaluation & Security",
        ["safety", "benchmark", "evaluation"],
        "",
    ),
    "2611.41116": (
        "RAG",
        "RAG Evaluation & Security",
        ["security", "poisoning-attack", "reranker"],
        "",
    ),
    # --- Local AI: Quantization & Compression ---
    "2208.07339": (
        "Local AI",
        "Quantization & Compression",
        ["llm-int8", "quantization", "8-bit", "outliers"],
        "Isolated emergent outlier feature dimensions in FP16 while quantizing remaining matrix multiplications to INT8.",
    ),
    "2210.17323": (
        "Local AI",
        "Quantization & Compression",
        ["gptq", "quantization", "4-bit", "ptq"],
        "One-shot layer-wise post-training quantization compressing 175B models to 3-4 bits with minimal perplexity loss.",
    ),
    "2306.00978": (
        "Local AI",
        "Quantization & Compression",
        ["awq", "quantization", "4-bit", "activation-aware"],
        "Protected the ~1% salient weight channels identified via activation magnitudes for hardware-friendly 4-bit quantization.",
    ),
    "2305.14314": (
        "Local AI",
        "Quantization & Compression",
        ["qlora", "nf4", "lora", "fine-tuning"],
        "Backpropagated LoRA gradients through frozen 4-bit NormalFloat weights to fine-tune 65B models on a single 48GB GPU.",
    ),
    "2402.17764": (
        "Local AI",
        "Quantization & Compression",
        ["bitnet", "1-bit", "ternary", "quantization"],
        "Showed ternary {-1, 0, +1} (1.58-bit) LLMs trained from scratch match FP16 Transformers at dramatically lower memory and energy.",
    ),
    "2612.04985": (
        "Local AI",
        "Quantization & Compression",
        ["quantization", "survey", "ptq", "qat"],
        "",
    ),
    "2612.01389": (
        "Local AI",
        "Quantization & Compression",
        ["quantization", "hadamard", "incoherence"],
        "",
    ),
    "2611.40586": (
        "Local AI",
        "Quantization & Compression",
        ["quantization", "memory-budget", "self-quantization"],
        "",
    ),
    # --- Local AI: Inference Serving, KV Cache & Speculative Decoding ---
    "2211.17192": (
        "Local AI",
        "Inference & KV Cache",
        ["speculative-decoding", "draft-model", "lossless-speedup"],
        "Used a small draft model plus parallel target verification to achieve 2-3x lossless decoding speedups.",
    ),
    "2306.14048": (
        "Local AI",
        "Inference & KV Cache",
        ["h2o", "kv-cache", "eviction", "long-context"],
        "Evicted non-heavy-hitter KV-cache tokens using cumulative attention scores to cut inference memory.",
    ),
    "2309.06180": (
        "Local AI",
        "Inference & KV Cache",
        ["vllm", "pagedattention", "serving", "kv-cache"],
        "Applied OS virtual-memory paging to KV caches (PagedAttention), eliminating fragmentation and boosting throughput.",
    ),
    "2611.40469": (
        "Local AI",
        "Inference & KV Cache",
        ["kv-cache", "lossless-compression", "long-context"],
        "",
    ),
    "2612.04377": (
        "Local AI",
        "Inference & KV Cache",
        ["kv-cache", "fp4", "fp8", "serving"],
        "",
    ),
    "2612.00909": (
        "Local AI",
        "Inference & KV Cache",
        ["kv-cache", "eviction", "agents", "system-prompt"],
        "",
    ),
    "2612.05572": (
        "Local AI",
        "Inference & KV Cache",
        ["speculative-decoding", "mobile-npu", "on-device"],
        "",
    ),
    # --- Local AI: Small Language Models & On-Device Agents ---
    "2404.14219": (
        "Local AI",
        "Small Models & Edge Agents",
        ["phi-3", "slm", "on-device", "mobile"],
        "Demonstrated a 3.8B parameter SLM running locally on phones while matching much larger models via curated training data.",
    ),
    "2407.21783": (
        "Local AI",
        "Small Models & Edge Agents",
        ["llama-3", "open-weights", "slm", "foundation-model"],
        "Open-weights Llama 3 family (8B to 405B) widely quantized and deployed for local inference.",
    ),
    "2501.12948": (
        "Local AI",
        "Small Models & Edge Agents",
        ["deepseek-r1", "reasoning", "distillation", "open-weights"],
        "Released open-weight reasoning models and distilled 1.5B-70B dense checkpoints suited for local hardware.",
    ),
    "2611.40944": (
        "Local AI",
        "Small Models & Edge Agents",
        ["apple-silicon", "local-first", "agents", "self-improvement"],
        "",
    ),
    "2611.39870": (
        "Local AI",
        "Small Models & Edge Agents",
        ["mobilellm", "on-device", "reasoning", "agents"],
        "",
    ),
    "2611.32881": (
        "Local AI",
        "Small Models & Edge Agents",
        ["edge-serving", "disaggregated", "scheduling"],
        "",
    ),
    "2611.26975": (
        "Local AI",
        "Small Models & Edge Agents",
        ["local-llm", "safety", "streaming"],
        "",
    ),
    "2611.24085": (
        "Local AI",
        "Small Models & Edge Agents",
        ["edge-serving", "simulator", "distributed"],
        "",
    ),
    "2611.23695": (
        "Local AI",
        "Small Models & Edge Agents",
        ["on-device", "vlm", "compression"],
        "",
    ),
    # --- Local AI & RAG Intersection ---
    "2610.22579": (
        "Local AI & RAG",
        "On-Device & Private RAG",
        ["on-device-rag", "kv-cache", "in-storage", "acceleration"],
        "",
    ),
    "2612.01130": (
        "Local AI & RAG",
        "On-Device & Private RAG",
        ["slm", "rag", "benchmark", "efficiency"],
        "",
    ),
    "2611.07928": (
        "Local AI & RAG",
        "On-Device & Private RAG",
        ["decentralized-rag", "p2p", "local-ai"],
        "",
    ),
    "2611.06498": (
        "Local AI & RAG",
        "On-Device & Private RAG",
        ["offline-rag", "security", "vector-integrity"],
        "",
    ),
    "2610.22297": (
        "Local AI & RAG",
        "On-Device & Private RAG",
        ["private-rag", "privacy", "random-projection"],
        "",
    ),
    "2609.02760": (
        "Local AI & RAG",
        "On-Device & Private RAG",
        ["on-premise", "rag", "agents", "edge"],
        "",
    ),
}


def first_sentences(text: str, max_chars: int = 240) -> str:
    clean = " ".join(text.split())
    if len(clean) <= max_chars:
        return clean
    sents = re.split(r"(?<=[.!?])\s+", clean)
    out = ""
    for s in sents:
        if len(out) + len(s) + 1 <= max_chars:
            out = f"{out} {s}".strip()
        else:
            break
    return out if out else clean[: max_chars - 3].rstrip() + "..."


def load_raw_arxiv_papers() -> dict[str, dict]:
    by_base_id: dict[str, dict] = {}
    for path in sorted(glob.glob(str(ROOT_DIR / "data" / "raw_arxiv" / "*.json"))):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        for p in data.get("papers", []):
            base = re.sub(r"v\d+$", "", p["id"])
            if base not in by_base_id:
                by_base_id[base] = p
    return by_base_id


def fetch_openalex_citations(arxiv_ids: list[str]) -> dict[str, dict]:
    """Batch-fetch citation counts and OpenAlex IDs via openalex_cli.py."""
    mapping: dict[str, dict] = {}
    for i in range(0, len(arxiv_ids), 30):
        chunk = arxiv_ids[i : i + 30]
        doi_expr = "|".join(f"10.48550/arXiv.{aid}" for aid in chunk)
        cmd = [
            PYTHON_EXE,
            OPENALEX_SCRIPT,
            "filter",
            "works",
            "--filter",
            f"doi:{doi_expr}",
            "--select",
            "id,doi,title,cited_by_count,ids",
            "--per-page",
            "50",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            print(f"OpenAlex batch warning: {proc.stderr}", file=sys.stderr)
            continue
        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError:
            continue
        for w in payload.get("results", []):
            doi_url = (w.get("doi") or "").lower()
            m = re.search(r"arxiv\.(\d+\.\d+)", doi_url)
            matched_aid = m.group(1) if m else None
            if not matched_aid:
                # Fallback: match by exact normalized title
                w_title = re.sub(r"\W+", "", (w.get("title") or "").lower())
                for aid in chunk:
                    if aid not in mapping:
                        pass
            if matched_aid:
                mapping[matched_aid] = {
                    "openalex_id": w.get("id"),
                    "cited_by_count": w.get("cited_by_count"),
                    "doi": w.get("doi"),
                }
        # Also match by title for works whose primary DOI is a conference DOI (e.g. ACL/EMNLP)
        raw = load_raw_arxiv_papers()
        title_to_aid = {
            re.sub(r"\W+", "", raw[aid]["title"].lower()): aid
            for aid in chunk
            if aid in raw
        }
        for w in payload.get("results", []):
            wt = re.sub(r"\W+", "", (w.get("title") or "").lower())
            if wt in title_to_aid:
                aid = title_to_aid[wt]
                if aid not in mapping:
                    mapping[aid] = {
                        "openalex_id": w.get("id"),
                        "cited_by_count": w.get("cited_by_count"),
                        "doi": w.get("doi"),
                    }
    return mapping


def main() -> None:
    db.init_db()
    raw_papers = load_raw_arxiv_papers()
    missing = [aid for aid in CURATED_CATALOG if aid not in raw_papers]
    if missing:
        raise RuntimeError(f"Missing expected arXiv IDs in raw_arxiv: {missing}")

    # Enrich citations for 2020-2025 papers (and any indexed 2026 ones)
    all_ids = list(CURATED_CATALOG.keys())
    print(f"Enriching OpenAlex metadata for {len(all_ids)} papers...")
    oa_info = fetch_openalex_citations(all_ids)
    print(f"Matched {len(oa_info)} papers in OpenAlex.")

    with db.get_connection() as conn:
        for base_id, (domain, subtopic, tags, curated_takeaway) in CURATED_CATALOG.items():
            p = raw_papers[base_id]
            oa = oa_info.get(base_id, {})
            summary = (p.get("summary") or "").strip()
            takeaway = curated_takeaway or first_sentences(summary, max_chars=230)
            pdf_url = p.get("pdf_url") or f"https://arxiv.org/pdf/{base_id}.pdf"
            if not pdf_url.endswith(".pdf"):
                pdf_url = f"https://arxiv.org/pdf/{base_id}.pdf"

            record = {
                "arxiv_id": base_id,
                "doi": p.get("doi") or oa.get("doi"),
                "openalex_id": oa.get("openalex_id"),
                "title": p["title"],
                "authors": p.get("authors", []),
                "published_date": (p.get("published") or "")[:10],
                "primary_category": p.get("primary_category", ""),
                "domain": domain,
                "subtopic": subtopic,
                "abstract": summary,
                "key_takeaway": takeaway,
                "venue_or_comment": p.get("comment") or p.get("journal_ref") or "",
                "cited_by_count": oa.get("cited_by_count"),
                "abs_url": f"https://arxiv.org/abs/{base_id}",
                "pdf_url": pdf_url,
                "tags": tags,
            }
            db.upsert_paper(conn, record)
        conn.commit()

    with db.get_connection() as conn:
        stats = db.get_stats(conn)
    print(f"Populated SQLite DB at {db.DB_PATH}")
    print(f"Total papers: {stats['total_papers']}")
    for d in stats["by_domain"]:
        print(f"  {d['domain']}: {d['count']}")


if __name__ == "__main__":
    main()
