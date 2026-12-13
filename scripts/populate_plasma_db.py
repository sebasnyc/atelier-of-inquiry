"""Populate curated Plasma Physics papers from arXiv + OpenAlex into papers_db.sqlite."""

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

# Curated Plasma Physics catalog: base arXiv ID -> (domain, subtopic, tags)
PLASMA_CATALOG: dict[str, tuple[str, str, list[str]]] = {
    # 1. Magnetic Confinement & Tokamaks
    "physics/0701185": (
        "Plasma Physics",
        "Magnetic Confinement & Tokamaks",
        ["iter", "tokamak", "scaling", "confinement"],
    ),
    "2101.10138": (
        "Plasma Physics",
        "Magnetic Confinement & Tokamaks",
        ["iter", "tokamak", "disruption-avoidance", "control"],
    ),
    "2112.05049": (
        "Plasma Physics",
        "Magnetic Confinement & Tokamaks",
        ["stellarator", "optimization", "magnetic-confinement"],
    ),
    "2406.02353": (
        "Plasma Physics",
        "Magnetic Confinement & Tokamaks",
        ["stellarator", "tokamak", "hybrid-design"],
    ),
    "2607.20861": (
        "Plasma Physics",
        "Magnetic Confinement & Tokamaks",
        ["neoclassical-transport", "gpu-solver", "differentiable"],
    ),
    "2611.31616": (
        "Plasma Physics",
        "Magnetic Confinement & Tokamaks",
        ["divertor", "detachment", "d-t-plasma", "h-mode"],
    ),
    "2611.40936": (
        "Plasma Physics",
        "Magnetic Confinement & Tokamaks",
        ["stellarator", "single-stage", "admm", "optimization"],
    ),
    "2612.02481": (
        "Plasma Physics",
        "Magnetic Confinement & Tokamaks",
        ["hts-coils", "high-field-tokamak", "magnet-design"],
    ),
    # 2. Inertial Confinement & Laser-Plasma
    "1207.0532": (
        "Plasma Physics",
        "Inertial Confinement & Laser-Plasma",
        ["icf", "nif", "bayesian-analysis", "ignition"],
    ),
    "1308.2628": (
        "Plasma Physics",
        "Inertial Confinement & Laser-Plasma",
        ["fast-ignition", "laser-plasma", "icf"],
    ),
    "1606.00934": (
        "Plasma Physics",
        "Inertial Confinement & Laser-Plasma",
        ["hohlraum", "indirect-drive", "icf"],
    ),
    "2208.08126": (
        "Plasma Physics",
        "Inertial Confinement & Laser-Plasma",
        ["lwfa", "wakefield-acceleration", "laser-plasma"],
    ),
    "2512.04982": (
        "Plasma Physics",
        "Inertial Confinement & Laser-Plasma",
        ["wakefield-acceleration", "operator-formalism", "theory"],
    ),
    "2611.27760": (
        "Plasma Physics",
        "Inertial Confinement & Laser-Plasma",
        ["icf", "high-gain", "hot-layer-ignition"],
    ),
    "2612.00400": (
        "Plasma Physics",
        "Inertial Confinement & Laser-Plasma",
        ["icf", "indirect-drive", "high-yield"],
    ),
    # 3. Space & Astrophysical Plasmas
    "1202.4013": (
        "Plasma Physics",
        "Space & Astrophysical Plasmas",
        ["magnetic-reconnection", "solar-plasma", "astrophysics"],
    ),
    "1611.03386": (
        "Plasma Physics",
        "Space & Astrophysical Plasmas",
        ["solar-wind", "turbulence", "space-plasma"],
    ),
    "1803.09744": (
        "Plasma Physics",
        "Space & Astrophysical Plasmas",
        ["collisionless-shocks", "astrophysics", "shocks"],
    ),
    "2104.05174": (
        "Plasma Physics",
        "Space & Astrophysical Plasmas",
        ["magnetic-reconnection", "3d-reconnection", "astrophysics"],
    ),
    "2301.00903": (
        "Plasma Physics",
        "Space & Astrophysical Plasmas",
        ["solar-wind", "magnetic-reconnection", "heliophysics"],
    ),
    "2506.02101": (
        "Plasma Physics",
        "Space & Astrophysical Plasmas",
        ["relativistic-reconnection", "nonthermal-emission", "astrophysics"],
    ),
    "2611.32287": (
        "Plasma Physics",
        "Space & Astrophysical Plasmas",
        ["alfven-waves", "collisionless-shocks", "plasma-heating"],
    ),
    # 4. Plasma Theory, Turbulence & Gyrokinetics
    "1008.3974": (
        "Plasma Physics",
        "Plasma Theory & Gyrokinetics",
        ["gyrokinetics", "free-energy", "turbulence"],
    ),
    "1411.1790": (
        "Plasma Physics",
        "Plasma Theory & Gyrokinetics",
        ["hamiltonian", "gyrokinetics", "vlasov-maxwell"],
    ),
    "1907.11204": (
        "Plasma Physics",
        "Plasma Theory & Gyrokinetics",
        ["symplectic", "gyrokinetics", "vlasov-maxwell"],
    ),
    "1910.03585": (
        "Plasma Physics",
        "Plasma Theory & Gyrokinetics",
        ["mhd", "turbulence", "theory"],
    ),
    "2203.08464": (
        "Plasma Physics",
        "Plasma Theory & Gyrokinetics",
        ["metriplectic", "gyrokinetics", "landau-collision"],
    ),
    "2611.25571": (
        "Plasma Physics",
        "Plasma Theory & Gyrokinetics",
        ["zonal-flows", "alfven-eigenmodes", "micro-turbulence"],
    ),
    "2612.01243": (
        "Plasma Physics",
        "Plasma Theory & Gyrokinetics",
        ["pic-simulation", "maxwell-solver", "charge-conserving"],
    ),
    # 5. AI & Surrogate Modeling in Plasma Physics
    "2611.01356": (
        "Plasma Physics",
        "AI & Surrogates for Plasma",
        ["mhd-turbulence", "neural-surrogate", "ml-physics"],
    ),
    "2611.06597": (
        "Plasma Physics",
        "AI & Surrogates for Plasma",
        ["pedestal-stability", "uncertainty", "surrogate"],
    ),
    "2611.35663": (
        "Plasma Physics",
        "AI & Surrogates for Plasma",
        ["tokamak-control", "reinforcement-learning", "feedback"],
    ),
    "2611.36156": (
        "Plasma Physics",
        "AI & Surrogates for Plasma",
        ["edge-turbulence", "forecasting", "surrogate"],
    ),
    "2611.39335": (
        "Plasma Physics",
        "AI & Surrogates for Plasma",
        ["tokamak-control", "offline-rl", "real-time"],
    ),
    "2612.00815": (
        "Plasma Physics",
        "AI & Surrogates for Plasma",
        ["landau-damping", "neural-closure", "kinetic-plasma"],
    ),
    # 6. Low-Temperature & Propulsion Plasmas
    "0811.0130": (
        "Plasma Physics",
        "Low-Temperature & Propulsion Plasmas",
        ["atmospheric-plasma", "plasma-jet", "low-temperature"],
    ),
    "2106.14793": (
        "Plasma Physics",
        "Low-Temperature & Propulsion Plasmas",
        ["hall-thruster", "ionization-oscillations", "propulsion"],
    ),
    "2201.01291": (
        "Plasma Physics",
        "Low-Temperature & Propulsion Plasmas",
        ["low-temperature-plasma", "simulation", "avip"],
    ),
    "2212.01486": (
        "Plasma Physics",
        "Low-Temperature & Propulsion Plasmas",
        ["hall-thruster", "thrust-density", "propulsion"],
    ),
    "2304.05103": (
        "Plasma Physics",
        "Low-Temperature & Propulsion Plasmas",
        ["plasma-propulsion", "pic-simulation", "electric-propulsion"],
    ),
    "2611.04194": (
        "Plasma Physics",
        "Low-Temperature & Propulsion Plasmas",
        ["hall-thruster", "pinn", "electrostatics"],
    ),
}


def first_sentences(text: str, max_chars: int = 230) -> str:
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


def load_raw_plasma_papers() -> dict[str, dict]:
    by_base_id: dict[str, dict] = {}
    for path in sorted(glob.glob(str(ROOT_DIR / "data" / "raw_plasma" / "*.json"))):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        for p in data.get("papers", []):
            base = re.sub(r"v\d+$", "", p["id"])
            if base not in by_base_id:
                by_base_id[base] = p
    return by_base_id


def fetch_openalex_citations(arxiv_ids: list[str], raw_papers: dict[str, dict]) -> dict[str, dict]:
    mapping: dict[str, dict] = {}
    title_to_aid = {
        re.sub(r"\W+", "", raw_papers[aid]["title"].lower()): aid
        for aid in arxiv_ids
        if aid in raw_papers
    }
    for i in range(0, len(arxiv_ids), 25):
        chunk = arxiv_ids[i : i + 25]
        doi_expr = "|".join(f"10.48550/arXiv.{aid}" for aid in chunk)
        cmd = [
            PYTHON_EXE,
            OPENALEX_SCRIPT,
            "filter",
            "works",
            "--filter",
            f"doi:{doi_expr}",
            "--select",
            "id,doi,title,cited_by_count",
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
            m = re.search(r"arxiv\.([a-z-]+/\d+|\d+\.\d+)", doi_url)
            matched_aid = m.group(1) if m else None
            if not matched_aid:
                wt = re.sub(r"\W+", "", (w.get("title") or "").lower())
                matched_aid = title_to_aid.get(wt)
            if matched_aid:
                mapping[matched_aid] = {
                    "openalex_id": w.get("id"),
                    "cited_by_count": w.get("cited_by_count"),
                    "doi": w.get("doi"),
                }
    return mapping


def main() -> None:
    db.init_db()
    raw_papers = load_raw_plasma_papers()
    missing = [aid for aid in PLASMA_CATALOG if aid not in raw_papers]
    if missing:
        raise RuntimeError(f"Missing expected arXiv IDs in raw_plasma: {missing}")

    all_ids = list(PLASMA_CATALOG.keys())
    print(f"Enriching OpenAlex metadata for {len(all_ids)} Plasma Physics papers...")
    oa_info = fetch_openalex_citations(all_ids, raw_papers)
    print(f"Matched {len(oa_info)} papers in OpenAlex.")

    with db.get_connection() as conn:
        for base_id, (domain, subtopic, tags) in PLASMA_CATALOG.items():
            p = raw_papers[base_id]
            oa = oa_info.get(base_id, {})
            summary = (p.get("summary") or "").strip()
            takeaway = first_sentences(summary, max_chars=230)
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
    print(f"Total papers in DB: {stats['total_papers']}")
    for d in stats["by_domain"]:
        print(f"  {d['domain']}: {d['count']}")


if __name__ == "__main__":
    main()
