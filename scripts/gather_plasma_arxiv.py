"""Gather Plasma Physics paper metadata from arXiv using the skill's search_arxiv.py."""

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
OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "raw_plasma"

QUERIES = [
    # 1. Magnetic Confinement & Tokamaks (foundational + recent)
    (
        "plasma_tokamak_foundational",
        'cat:physics.plasm-ph AND (ti:tokamak OR ti:ITER OR ti:stellarator OR ti:"magnetic confinement")',
        "relevance",
        "descending",
        15,
    ),
    (
        "plasma_tokamak_recent",
        'cat:physics.plasm-ph AND (ti:tokamak OR ti:stellarator OR ti:divertor OR ti:disruption) AND submittedDate:[202401010000 TO 202612062359]',
        "submittedDate",
        "descending",
        15,
    ),
    # 2. Inertial Confinement & Laser-Plasma
    (
        "plasma_icf_laser",
        'cat:physics.plasm-ph AND (ti:"inertial confinement" OR ti:"laser-plasma" OR ti:wakefield OR ti:ignition)',
        "relevance",
        "descending",
        15,
    ),
    (
        "plasma_icf_recent",
        'cat:physics.plasm-ph AND (ti:"inertial confinement" OR ti:"laser plasma" OR ti:wakefield OR ti:"high-energy-density") AND submittedDate:[202401010000 TO 202612062359]',
        "submittedDate",
        "descending",
        12,
    ),
    # 3. Space & Astrophysical Plasmas
    (
        "plasma_astro_space",
        '(cat:physics.plasm-ph OR cat:astro-ph.SR OR cat:astro-ph.HE) AND (ti:"magnetic reconnection" OR ti:"solar wind" OR ti:"collisionless shock" OR ti:"astrophysical plasma")',
        "relevance",
        "descending",
        15,
    ),
    # 4. Plasma Theory, Turbulence & Gyrokinetics (incl. AI/ML surrogates)
    (
        "plasma_theory_gyrokinetics",
        'cat:physics.plasm-ph AND (ti:gyrokinetic OR ti:Vlasov OR ti:turbulence OR ti:magnetohydrodynamic OR ti:MHD)',
        "relevance",
        "descending",
        15,
    ),
    (
        "plasma_ml_surrogate",
        'cat:physics.plasm-ph AND (ti:"machine learning" OR ti:"neural" OR ti:"PINN" OR ti:"surrogate" OR ti:"reinforcement learning")',
        "submittedDate",
        "descending",
        12,
    ),
    # 5. Low-Temperature & Propulsion Plasmas
    (
        "plasma_lowtemp_propulsion",
        'cat:physics.plasm-ph AND (ti:"low-temperature plasma" OR ti:"Hall thruster" OR ti:"plasma propulsion" OR ti:"atmospheric pressure plasma" OR ti:"dusty plasma")',
        "relevance",
        "descending",
        15,
    ),
]


def run_search(args: list[str], out_file: Path) -> dict:
    cmd = [PYTHON_EXE, SEARCH_SCRIPT, *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        err = proc.stderr or proc.stdout
        print(f"ERROR running {' '.join(args)}: {err}", file=sys.stderr)
        if "403" in err or "not allowed by policy" in err:
            sys.exit(1)
        return {"status": "error", "papers": []}
    data = json.loads(proc.stdout)
    out_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return data


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, query, sort_by, sort_order, max_res in QUERIES:
        out_file = OUT_DIR / f"{name}.json"
        print(f"Searching {name}...", flush=True)
        data = run_search(
            [
                "--query", query,
                "--max_results", str(max_res),
                "--sort_by", sort_by,
                "--sort_order", sort_order,
            ],
            out_file,
        )
        print(f"  -> got {data.get('results_count', 0)} papers", flush=True)
        time.sleep(3.5)


if __name__ == "__main__":
    main()
