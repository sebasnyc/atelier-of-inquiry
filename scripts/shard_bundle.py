"""Split site/knowledge_bundle.json.gz into a small search index + per-paper shards the website fetches on demand.

Runs at deploy time (.github/workflows/pages.yml) and at the end of scripts/build_static_site.py. Needs only the
bundle, not the SQLite database. Papers whose license isn't CC-BY / CC-BY-SA / CC0 (or public domain) get their
abstract instead of full-text passages in the shards (pass --no-license-filter to keep full text everywhere).
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SHARD_TARGET_CHARS = 1_500_000
_OPEN_RE = re.compile(r"^(CC-BY(-SA)?(-\d(\.\d)?)?|CC0(-\d(\.\d)?)?|public-domain)$", re.I)


def _dump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def full_text_allowed(lic: Any) -> bool:
    """CC-BY, CC-BY-SA, CC0 (any version) and public domain; extra marks after ';' (e.g. no-ai-training) don't matter."""
    label = str(lic or "").split(";")[0].strip()
    return bool(_OPEN_RE.match(label))


def license_label(p: dict[str, Any]) -> str:
    return str(p.get("license") or "unknown").split(";")[0].strip() or "unknown"


def public_chunks(papers: list[dict[str, Any]], chunks: list[dict[str, Any]], license_filter: bool = True) -> tuple[list[dict[str, Any]], set[int]]:
    """Chunks the public site may show: full text for open licenses, one abstract passage for everything else."""
    if not license_filter:
        return list(chunks), set()
    by_id = {int(p["id"]): p for p in papers if p.get("id") is not None}
    restricted = {pid for pid, p in by_id.items() if not full_text_allowed(p.get("license"))}
    out = [c for c in chunks if int(c["paper_id"]) not in restricted]
    have = {int(c["paper_id"]) for c in chunks}
    for pid in sorted(restricted & have):
        p = by_id[pid]
        abstract = (p.get("abstract") or "").strip()
        if not abstract:
            continue
        out.append({
            "chunk_id": -pid, "paper_id": pid, "page_number": 1, "chunk_index": 0, "text": abstract,
            "title": p.get("title") or "", "domain": p.get("domain") or "", "subtopic": p.get("subtopic") or "",
            "resource_type": p.get("resource_type") or "paper", "year": p.get("year"), "arxiv_id": p.get("arxiv_id"),
        })
    return out, restricted


def build_shards(bundle: dict[str, Any], *, target_chars: int = SHARD_TARGET_CHARS,
                 license_filter: bool = True) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return (index, shards). Shards hold whole papers, grouped by domain, ~target_chars of text each."""
    papers = bundle.get("papers") or []
    chunks, restricted = public_chunks(papers, bundle.get("chunks") or [], license_filter)
    lic = {int(p["id"]): license_label(p) for p in papers if p.get("id") is not None}
    per_paper: dict[int, list[dict[str, Any]]] = {}
    for c in chunks:
        per_paper.setdefault(int(c["paper_id"]), []).append(c)
    order = sorted(per_paper, key=lambda pid: (str(per_paper[pid][0].get("domain") or ""), pid))

    shards: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    size = 0
    for pid in order:
        rows = sorted(per_paper[pid], key=lambda c: (c.get("chunk_index") or 0, c.get("page_number") or 0))
        dom = str(rows[0].get("domain") or "")
        psize = sum(len(c.get("text") or "") for c in rows)
        if cur is None or (size and size + psize > target_chars) or cur["domain"] != dom:
            cur = {"domain": dom, "papers": {}, "chunks": []}
            shards.append(cur)
            size = 0
        r0 = rows[0]
        cur["papers"][str(pid)] = [r0.get("title") or "", dom, r0.get("subtopic") or "", r0.get("resource_type") or "paper",
                                   r0.get("year"), r0.get("arxiv_id") or "", lic.get(pid, "unknown") if pid in restricted else ""]
        cur["chunks"].extend([c.get("chunk_id"), pid, c.get("page_number"), c.get("chunk_index"), c.get("text") or ""] for c in rows)
        size += psize

    out_shards = [{"papers": s["papers"], "chunks": s["chunks"]} for s in shards]
    index = {
        "schema_version": 1,
        "knowledge_hash": bundle.get("knowledge_hash") or "",
        "built_at": bundle.get("built_at") or "",
        "chunk_count": sum(len(s["chunks"]) for s in out_shards),
        "source_chunk_count": len(bundle.get("chunks") or []),
        "abstract_only_papers": len(restricted & set(per_paper)),
        "license_filter": bool(license_filter),
        "shards": [
            {"f": f"shard-{i:03d}.json", "n": len(s["chunks"]), "d": [shards[i]["domain"]], "p": [int(k) for k in s["papers"]]}
            for i, s in enumerate(out_shards)
        ],
    }
    return index, out_shards


def manifest_from_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    papers = bundle.get("papers") or []
    textbooks = sum(1 for p in papers if (p.get("resource_type") or "paper") == "textbook")
    return {
        "schema_version": 1,
        "knowledge_hash": bundle.get("knowledge_hash") or "",
        "paper_count": len(papers),
        "textbook_count": textbooks,
        "domain_count": len({p.get("domain") for p in papers if p.get("domain")}),
        "chunk_count": len(bundle.get("chunks") or []),
        "edge_count": len((bundle.get("graph") or {}).get("edges") or []),
        "built_at": bundle.get("built_at") or "",
    }


def write_shards(bundle: dict[str, Any], out_dir: Path, *, target_chars: int = SHARD_TARGET_CHARS,
                 license_filter: bool = True) -> dict[str, Any]:
    index, shards = build_shards(bundle, target_chars=target_chars, license_filter=license_filter)
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("shard-*.json"):
        stale.unlink()
    total = 0
    for meta, s in zip(index["shards"], shards):
        data = _dump(s).encode("utf-8")
        meta["bytes"] = len(data)
        total += len(data)
        (out_dir / meta["f"]).write_bytes(data)
    (out_dir / "citations.json").write_text(_dump(bundle.get("citations") or {}), encoding="utf-8")
    idx = _dump(index)
    (out_dir / "index.json").write_text(idx, encoding="utf-8")
    return {"shards": len(shards), "bytes": total, "index_bytes": len(idx.encode("utf-8")), "chunks": index["chunk_count"],
            "abstract_only_papers": index["abstract_only_papers"]}


def load_bundle(path: Path) -> dict[str, Any]:
    return json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bundle", default=str(ROOT / "site" / "knowledge_bundle.json.gz"))
    ap.add_argument("--out", default=str(ROOT / "site" / "search"))
    ap.add_argument("--manifest", default=str(ROOT / "site" / "knowledge_manifest.json"),
                    help="rewrite this manifest from the bundle so the deployed pair always agrees ('' to skip)")
    ap.add_argument("--target-chars", type=int, default=SHARD_TARGET_CHARS)
    ap.add_argument("--no-license-filter", action="store_true", help="publish full text for every license")
    a = ap.parse_args()

    bundle = load_bundle(Path(a.bundle))
    if a.manifest:
        mp = Path(a.manifest)
        old = json.loads(mp.read_text(encoding="utf-8")).get("knowledge_hash") if mp.is_file() else ""
        new = manifest_from_bundle(bundle)
        if old and old != new["knowledge_hash"]:
            print(f"::warning::bundle hash {new['knowledge_hash']} differs from committed manifest {old}; using the bundle's")
        mp.write_text(json.dumps(new, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    r = write_shards(bundle, Path(a.out), target_chars=a.target_chars, license_filter=not a.no_license_filter)
    print(f"{r['shards']} shards, {r['bytes'] / 1e6:.1f} MB raw, index {r['index_bytes'] / 1e3:.1f} kB, "
          f"{r['chunks']} passages, {r['abstract_only_papers']} papers abstract-only")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
