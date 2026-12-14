"""Optimize Library of Alexandria catalog subtopics, consolidate domains, and verify URLs."""

from __future__ import annotations

import argparse
import json
import sqlite3
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

import db  # noqa: E402

TEXTBOOKS_PATH = ROOT_DIR / "data" / "alexandria" / "textbooks.json"
TEXTBOOKS_EXTRA_PATH = ROOT_DIR / "data" / "alexandria" / "textbooks_extra.json"

SUBTOPIC_SLUG_MAP: dict[str, str] = {
    # Engineering Fundamentals
    "algebra-and-precalculus": "Algebra & Precalculus",
    "precalculus": "Precalculus",
    "calculus-1": "Calculus 1",
    "calculus-2": "Calculus 2",
    "calculus-3": "Calculus 3",
    "linear-algebra": "Linear Algebra",
    "diff-equations": "Differential Equations",
    "differential-equations": "Differential Equations",
    "general-chemistry": "General Chemistry",
    "physics-1": "Physics 1",
    "physics-2": "Physics 2",
    "modern-physics": "Modern Physics",
    # Coding Languages
    "html": "HTML",
    "python": "Python",
    "c": "C",
    "c-plusplus": "C++",
    "cpp": "C++",
    "c-sharp": "C#",
    "csharp": "C#",
    "java": "Java",
    "ruby": "Ruby",
    "rust": "Rust",
    "software-testing": "Software Testing",
    "voice-and-input-configuration": "Voice & Input Configuration",
    # Materials, Electrical & Applied Engineering
    "electrical-engineering": "Electrical Engineering",
    "linux": "Linux",
    "matlab": "MATLAB",
    "autocad": "AutoCAD",
    "fusion": "Fusion",
    "blender": "Blender",
    "3d-printing": "3D Printing",
    "materials": "Materials",
    "appliances": "Appliances",
    "drones": "Drones",
    "turbine": "Turbine",
    "cosplay": "Cosplay",
    # Microcontrollers & Embedded Systems
    "arduino": "Arduino",
    "raspberry-pi": "Raspberry Pi",
    "esp32": "ESP32",
    "nvidia-jetson": "NVIDIA Jetson",
    # Sensors & Perception
    "ultrasonic-and-proximity-sensors": "Ultrasonic & Proximity Sensors",
    "position-and-rotation-encoders": "Position & Rotation Encoders",
    "imu": "IMU",
    "rfid-sensors": "RFID Sensors",
    "tactile-and-force": "Tactile & Force",
    "vision-and-cameras": "Vision & Cameras",
    "lidar-sensors": "LiDAR Sensors",
    # Motors & Actuators
    "dc-motors": "DC Motors",
    "servo-motors": "Servo Motors",
    "linear-actuators": "Linear Actuators",
    "rotary-actuators": "Rotary Actuators",
    # Robotics & Mechatronics
    "circuits": "Circuits",
    "kicad": "KiCad",
    "ki-cad": "KiCad",
    "general-robotics": "General Robotics",
    "kinematics": "Kinematics",
    "ros-2": "ROS 2",
    "isaac-sim": "Isaac Sim",
    "swarm-robotics": "Swarm Robotics",
    "robotics": "Robotics",
    # Cybersecurity
    "fundamentals": "Fundamentals",
    "network-and-systems": "Network & Systems",
    "cryptography": "Cryptography",
    "identity-and-access-management": "Identity & Access Management",
    "threats-and-attack-vectors": "Threats & Attack Vectors",
    "cloud-and-application-security": "Cloud & Application Security",
    "ethical-hacking-and-pen-testing": "Ethical Hacking & Pen Testing",
    "incident-response": "Incident Response",
    "grc": "GRC",
    # AI & Machine Learning
    "artificial-intelligence": "Artificial Intelligence",
    "machine-learning": "Machine Learning",
    "generative-ai": "Generative AI",
    "local-ai": "Local AI",
    # RAG
    "foundational-rag": "Foundational RAG",
    "hybrid-retrieval-and-reranking": "Hybrid Retrieval & Reranking",
    "rag-evaluation-and-security": "RAG Evaluation & Security",
    "agentic-and-active-rag": "Agentic & Active RAG",
    "graphrag": "GraphRAG",
    "on-device-and-private-rag": "On-Device & Private RAG",
    # Local AI
    "quantization-and-compression": "Quantization & Compression",
    "inference-and-kv-cache": "Inference & KV Cache",
    "small-models-and-edge-agents": "Small Models & Edge Agents",
}

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def classify_plasma_subtopic(title: str, abstract: str = "") -> str:
    """Map generic plasma-physics subtopic to a specific Title Case plasma pillar subtopic."""
    text = f"{title} {abstract}".lower()
    if any(k in text for k in ("surrogate", "neural", "machine learning", "pinn", "ai ")):
        return "AI & Surrogates for Plasma"
    if any(k in text for k in ("laser-plasma", "laser plasma", "inertial confinement", "wakefield", "cern accelerator")):
        return "Inertial Confinement & Laser-Plasma"
    if any(k in text for k in ("tokamak", "magnetic confinement", "fusion", "toroidal", "mirrors and tori")):
        return "Magnetic Confinement & Tokamaks"
    if any(k in text for k in ("propulsion", "thruster", "hall thruster", "ion thruster", "low-temperature")):
        return "Low-Temperature & Propulsion Plasmas"
    if any(k in text for k in ("astrophys", "space plasma", "solar", "magnetosphere", "corona")):
        return "Space & Astrophysical Plasmas"
    return "Plasma Theory & Gyrokinetics"


def normalize_subtopic(domain: str, subtopic: str, title: str = "", abstract: str = "") -> str:
    raw = (subtopic or "").strip()
    low = raw.lower()
    if low == "plasma-physics" or (domain == "Plasma Physics" and low in ("", "plasma physics")):
        return classify_plasma_subtopic(title, abstract)
    if low in SUBTOPIC_SLUG_MAP:
        return SUBTOPIC_SLUG_MAP[low]
    # Also match case-insensitively against db.SUBTOPIC_ROADMAP_ORDER
    for canonical in db.SUBTOPIC_ROADMAP_ORDER.get(domain, []):
        if canonical.lower() == low:
            return canonical
    return raw


def clean_tags(tags: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for t in tags:
        norm = str(t).lstrip("#").strip().lower()
        if norm and norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def optimize_textbooks_json(path: Path) -> tuple[int, int]:
    """Normalize subtopics and tags in data/alexandria/textbooks.json."""
    items = json.loads(path.read_text(encoding="utf-8"))
    changed_sub = 0
    for item in items:
        dom = item.get("domain", "")
        old_sub = item.get("subtopic", "")
        new_sub = normalize_subtopic(dom, old_sub, item.get("title", ""), item.get("abstract", ""))
        if new_sub != old_sub:
            item["subtopic"] = new_sub
            changed_sub += 1
        if "tags" in item:
            item["tags"] = clean_tags(item["tags"])
    path.write_text(json.dumps(items, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return len(items), changed_sub


def ensure_tag(conn: sqlite3.Connection, paper_id: int, tag_name: str) -> None:
    tag_norm = tag_name.lstrip("#").strip().lower()
    if not tag_norm:
        return
    conn.execute("INSERT OR IGNORE INTO tags(name) VALUES (?)", (tag_norm,))
    row = conn.execute("SELECT id FROM tags WHERE name = ?", (tag_norm,)).fetchone()
    if row:
        conn.execute(
            "INSERT OR IGNORE INTO paper_tags(paper_id, tag_id) VALUES (?, ?)",
            (paper_id, row[0]),
        )


def optimize_sqlite(db_path: Path) -> dict[str, int]:
    """Normalize subtopics and consolidate 'Local AI & RAG' into 'RAG' in SQLite."""
    stats = {"subtopics_updated": 0, "consolidated_local_rag": 0}
    with db.get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT id, title, domain, subtopic, abstract FROM papers"
        ).fetchall()

        for row in rows:
            pid = row["id"]
            dom = row["domain"]
            sub = row["subtopic"]
            title = row["title"]
            abstract = row["abstract"] or ""

            if dom == "Local AI & RAG":
                conn.execute(
                    "UPDATE papers SET domain = 'RAG', subtopic = 'On-Device & Private RAG' WHERE id = ?",
                    (pid,),
                )
                ensure_tag(conn, pid, "local-ai")
                ensure_tag(conn, pid, "rag")
                stats["consolidated_local_rag"] += 1
                continue

            new_sub = normalize_subtopic(dom, sub, title, abstract)
            if new_sub != sub:
                conn.execute(
                    "UPDATE papers SET subtopic = ? WHERE id = ?",
                    (new_sub, pid),
                )
                stats["subtopics_updated"] += 1

        conn.commit()
    return stats


def _check_single_url(task: tuple[str, str, str], timeout: int) -> tuple[bool, str]:
    title, field, url = task
    ctx = ssl.create_default_context()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA})
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            status = resp.status
            head = resp.read(16)
            if status != 200:
                return False, f"{title} [{field}] -> HTTP {status}: {url}"
            if field == "pdf_url" and not head.startswith(b"%PDF-"):
                return False, f"{title} [{field}] -> missing %PDF- header: {url}"
        return True, ""
    except Exception as exc:
        return False, f"{title} [{field}] -> {exc}: {url}"


def verify_extra_urls(path: Path, timeout: int = 20) -> tuple[int, list[str]]:
    """Verify every abs_url and pdf_url in textbooks_extra.json returns HTTP 200 (and %PDF- for pdf_url)."""
    if not path.is_file():
        return 0, [f"Missing file: {path}"]
    items = json.loads(path.read_text(encoding="utf-8"))
    tasks: list[tuple[str, str, str]] = []
    for item in items:
        title = item.get("title", "<untitled>")
        for field in ("abs_url", "pdf_url"):
            url = (item.get(field) or "").strip()
            if url:
                tasks.append((title, field, url))

    failures: list[str] = []
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=10) as pool:
        for ok, err in pool.map(lambda t: _check_single_url(t, timeout), tasks):
            if not ok:
                failures.append(err)
    return len(tasks), failures


def print_db_summary(db_path: Path) -> None:
    with db.get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT domain,
                   SUM(CASE WHEN resource_type = 'textbook' THEN 1 ELSE 0 END) AS textbooks,
                   SUM(CASE WHEN resource_type != 'textbook' THEN 1 ELSE 0 END) AS papers,
                   COUNT(DISTINCT subtopic) AS subtopics
            FROM papers
            GROUP BY domain
            ORDER BY domain
            """
        ).fetchall()
        print("\nSQLite Catalog Summary:")
        for r in rows:
            print(
                f"  {r['domain']}: textbooks={r['textbooks']}, "
                f"papers={r['papers']}, subtopics={r['subtopics']}"
            )


def main() -> int:
    parser = argparse.ArgumentParser(description="Optimize Alexandria subtopics, consolidate domains, and verify URLs.")
    parser.add_argument("--verify-urls", action="store_true", help="Live HTTP-verify all URLs in textbooks_extra.json")
    parser.add_argument("--skip-db", action="store_true", help="Skip SQLite updates")
    args = parser.parse_args()

    if TEXTBOOKS_PATH.is_file():
        total_tb, changed_tb = optimize_textbooks_json(TEXTBOOKS_PATH)
        print(f"Normalized {TEXTBOOKS_PATH.name}: {changed_tb}/{total_tb} subtopics updated.")

    if not args.skip_db and db.DB_PATH.is_file():
        db_stats = optimize_sqlite(db.DB_PATH)
        print(
            f"Optimized {db.DB_PATH.name}: subtopics_updated={db_stats['subtopics_updated']}, "
            f"consolidated_local_ai_rag={db_stats['consolidated_local_rag']}."
        )
        print_db_summary(db.DB_PATH)

    if args.verify_urls:
        checked, failures = verify_extra_urls(TEXTBOOKS_EXTRA_PATH)
        print(f"\nURL verification: {checked} URLs checked, {len(failures)} failures.")
        for err in failures:
            print(f"  FAIL: {err}")
        if failures:
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
