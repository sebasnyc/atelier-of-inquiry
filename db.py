"""SQLite + FTS5 database layer for the Local AI & RAG research paper database."""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import os
import re
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Any

IS_FROZEN = bool(getattr(sys, "frozen", False))
if IS_FROZEN:
    _EXE_DIR = Path(sys.executable).resolve().parent
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", _EXE_DIR))
    if (
        (_EXE_DIR / "portable.flag").is_file()
        or os.environ.get("ATELIER_PORTABLE") == "1"
    ):
        ROOT_DIR = _EXE_DIR / "AtelierData"
    else:
        ROOT_DIR = (
            Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
            / "ATELIER"
        )
else:
    ROOT_DIR = Path(__file__).resolve().parent
    BUNDLE_DIR = ROOT_DIR

STATIC_DIR = BUNDLE_DIR / "static"
PORTFOLIO_PATH = ROOT_DIR / "portfolio.json"
VAULT_DIR = ROOT_DIR / "vault"
DB_PATH = ROOT_DIR / "papers_db.sqlite"
PAPERS_DIR = ROOT_DIR / "papers"

DOMAIN_ROADMAP_ORDER: list[str] = [
    "Engineering Fundamentals",
    "Coding Languages",
    "Materials, Electrical & Applied Engineering",
    "Microcontrollers & Embedded Systems",
    "Sensors & Perception",
    "Motors & Actuators",
    "Robotics & Mechatronics",
    "Cybersecurity",
    "AI & Machine Learning",
    "RAG",
    "Local AI",
    "Plasma Physics",
]

SUBTOPIC_ROADMAP_ORDER: dict[str, list[str]] = {
    "Engineering Fundamentals": [
        "Algebra & Precalculus",
        "Precalculus",
        "Calculus 1",
        "Calculus 2",
        "Calculus 3",
        "Linear Algebra",
        "Differential Equations",
        "General Chemistry",
        "Physics 1",
        "Physics 2",
        "Modern Physics",
    ],
    "Coding Languages": [
        "HTML",
        "Python",
        "C",
        "C++",
        "C#",
        "Java",
        "Ruby",
        "Rust",
        "Software Testing",
        "Voice & Input Configuration",
    ],
    "Materials, Electrical & Applied Engineering": [
        "Electrical Engineering",
        "Linux",
        "MATLAB",
        "AutoCAD",
        "Fusion",
        "Blender",
        "3D Printing",
        "Materials",
        "Appliances",
        "Drones",
        "Turbine",
        "Cosplay",
    ],
    "Microcontrollers & Embedded Systems": [
        "Arduino",
        "Raspberry Pi",
        "ESP32",
        "NVIDIA Jetson",
    ],
    "Sensors & Perception": [
        "Ultrasonic & Proximity Sensors",
        "Position & Rotation Encoders",
        "IMU",
        "RFID Sensors",
        "Tactile & Force",
        "Vision & Cameras",
        "LiDAR Sensors",
    ],
    "Motors & Actuators": [
        "DC Motors",
        "Servo Motors",
        "Linear Actuators",
        "Rotary Actuators",
    ],
    "Robotics & Mechatronics": [
        "Circuits",
        "KiCad",
        "General Robotics",
        "Kinematics",
        "ROS 2",
        "Isaac Sim",
        "Swarm Robotics",
        "Robotics",
    ],
    "Cybersecurity": [
        "Fundamentals",
        "Network & Systems",
        "Cryptography",
        "Identity & Access Management",
        "Threats & Attack Vectors",
        "Cloud & Application Security",
        "Ethical Hacking & Pen Testing",
        "Incident Response",
        "GRC",
    ],
    "AI & Machine Learning": [
        "Artificial Intelligence",
        "Machine Learning",
        "Generative AI",
        "Local AI",
    ],
    "RAG": [
        "Foundational RAG",
        "Hybrid Retrieval & Reranking",
        "RAG Evaluation & Security",
        "Agentic & Active RAG",
        "GraphRAG",
        "On-Device & Private RAG",
    ],
    "Local AI": [
        "Quantization & Compression",
        "Inference & KV Cache",
        "Small Models & Edge Agents",
    ],
    "Plasma Physics": [
        "Plasma Theory & Gyrokinetics",
        "Space & Astrophysical Plasmas",
        "Low-Temperature & Propulsion Plasmas",
        "Magnetic Confinement & Tokamaks",
        "Inertial Confinement & Laser-Plasma",
        "AI & Surrogates for Plasma",
    ],
}

LEARNING_STAGE_LABELS: dict[int, str] = {
    1: "Foundation",
    2: "Core",
    3: "Applied",
    4: "Frontier",
}


SUBTOPIC_ALIASES: dict[str, str] = {
    "diff equations": "differential equations",
    "differential eq": "differential equations",
    "calculus i": "calculus 1",
    "calculus ii": "calculus 2",
    "calculus iii": "calculus 3",
    "physics i": "physics 1",
    "physics ii": "physics 2",
    "pre calculus": "precalculus",
    "ros2": "ros 2",
    "kv cache": "inference and kv cache",
    "quantization": "quantization and compression",
    "gyrokinetics": "plasma theory and gyrokinetics",
    "tokamaks": "magnetic confinement and tokamaks",
    "laser plasma": "inertial confinement and laser plasma",
    "astrophysical plasmas": "space and astrophysical plasmas",
    "propulsion plasmas": "low temperature and propulsion plasmas",
    "plasma physics": "plasma theory and gyrokinetics",
    "pen testing": "ethical hacking and pen testing",
    "iam": "identity and access management",
    "applied engineering": "electrical engineering",
    "on device rag": "on device and private rag",
    "private rag": "on device and private rag",
}


def _norm_topic(s: str) -> str:
    txt = (s or "").lower().strip()
    txt = txt.replace("c++", "cpp").replace("c#", "csharp").replace("&", " and ")
    norm = re.sub(r"[^a-z0-9]+", " ", txt).strip()
    return SUBTOPIC_ALIASES.get(norm, norm)


def domain_sort_key(domain: str) -> tuple[int, str]:
    if domain == "Local AI & RAG":
        return (DOMAIN_ROADMAP_ORDER.index("RAG"), "rag_bridge")
    try:
        return (DOMAIN_ROADMAP_ORDER.index(domain), domain.lower())
    except ValueError:
        return (len(DOMAIN_ROADMAP_ORDER), domain.lower())


def subtopic_sort_key(domain: str, subtopic: str) -> tuple[int, int, str]:
    norm_sub = _norm_topic(subtopic)
    eff_domain = "RAG" if domain == "Local AI & RAG" else domain
    ordered = SUBTOPIC_ROADMAP_ORDER.get(eff_domain, [])
    for idx, cand in enumerate(ordered):
        nc = _norm_topic(cand)
        if norm_sub == nc:
            return (0, idx, norm_sub)
    for idx, cand in enumerate(ordered):
        nc = _norm_topic(cand)
        if len(nc) >= 3 and len(norm_sub) >= 3 and (nc in norm_sub or norm_sub in nc):
            return (1, idx, norm_sub)

    # Keyword difficulty fallback for custom subtopics
    if any(k in norm_sub for k in ("fundamental", "intro", "precalculus", "algebra", "calculus 1", "physics 1", "basic", "html", "python", "dc motor", "circuit")):
        return (2, 0, norm_sub)
    if any(k in norm_sub for k in ("calculus 2", "physics 2", "linear algebra", "crypto", "network", "encoder", "imu", "core", "theory", "arduino")) or norm_sub == "c":
        return (2, 1, norm_sub)
    if any(k in norm_sub for k in ("calculus 3", "diff", "kinematics", "ros", "lidar", "vision", "servo", "hybrid", "quantization", "evaluation", "applied")):
        return (2, 2, norm_sub)
    if any(k in norm_sub for k in ("modern", "swarm", "agent", "graphrag", "surrogate", "generative", "jetson", "isaac", "frontier", "incident", "grc", "on device")):
        return (2, 3, norm_sub)
    return (2, 2, norm_sub)


def classify_learning_stage(item: dict[str, Any]) -> tuple[int, str]:
    """Classify an archive item into 1: Foundation, 2: Core, 3: Applied, 4: Frontier."""
    title = (item.get("title") or "").lower()
    subtopic = (item.get("subtopic") or "").lower()
    subtopic_norm = _norm_topic(subtopic)
    abstract = (item.get("abstract") or "").lower()
    takeaway = (item.get("key_takeaway") or "").lower()
    tags = {str(t).lower() for t in (item.get("tags") or [])}
    rtype = (item.get("resource_type") or "paper").lower()
    year = item.get("year") or 0
    cites = item.get("cited_by_count") or 0
    text_head = f"{title} {subtopic} {subtopic_norm}"
    text_all = f"{text_head} {takeaway} {abstract}"

    if rtype == "textbook":
        if any(k in text_head for k in ("volume 1", "vol. 1", "vol 1", "vol i", "precalculus", "algebra", "calculus 1", "physics 1", "general chemistry", "fundamentals", "introduction to", "for beginners", "think python", "think java", "beej", "linux command line", "lessons in electric circuits")):
            return 1, LEARNING_STAGE_LABELS[1]
        if any(k in text_head for k in ("cookbook", "hands-on", "hands on", "practical", "kicad", "blender", "autocad", "fusion", "3d printing", "arduino", "esp32", "raspberry pi", "ros 2", "ros2", "owasp", "testing guide", "penetration", "mlsys", "tinyml", "machine learning systems")):
            return 3, LEARNING_STAGE_LABELS[3]
        if any(k in text_head for k in ("graduate", "advanced", "underactuated", "probabilistic", "understanding deep learning", "applied cryptography", "modern robotics", "planning algorithms", "state estimation", "gyrokinetic", "magnetohydrodynamic", "mhd", "security engineering", "computer networks", "information retrieval", "speech and language processing", "thermodynamics", "engineering dynamics", "volume 2", "vol. 2", "vol 2", "vol ii", "volume 3", "vol. 3", "vol 3", "vol iii", "calculus 2", "calculus 3", "physics 2", "physics 3", "linear algebra", "differential equations", "modern physics")):
            return 2, LEARNING_STAGE_LABELS[2]
        return 1, LEARNING_STAGE_LABELS[1]

    # Papers: surveys/tutorials/foundational classics -> Foundation (1)
    if any(k in text_head for k in ("survey", "tutorial", "primer", "overview", "introduction to", "comprehensive review", "foundational", "best practices")) or "survey" in tags or "foundational" in tags:
        return 1, LEARNING_STAGE_LABELS[1]
    if 0 < year <= 2020 and (cites >= 400 or "foundational" in subtopic_norm):
        return 1, LEARNING_STAGE_LABELS[1]

    # Frontier (4): cutting-edge paradigms or 2025+ non-survey frontier research
    if any(k in text_all for k in ("swarm", "agentic", "graphrag", "sim-to-real", "isaac sim", "physics-informed", "pinn", "surrogate", "post-quantum", "zero-trust", "speculative decoding", "diffusion", "on-device", "multimodal rag", "autonomous")):
        return 4, LEARNING_STAGE_LABELS[4]
    if year >= 2025:
        return 4, LEARNING_STAGE_LABELS[4]

    # Applied (3): implementation, deployment, hardware, evaluation, optimization
    if any(k in text_all for k in ("implementation", "benchmark", "evaluation", "deployment", "embedded", "firmware", "hardware", "slam", "ros 2", "ros2", "foc", "pid", "control", "jetson", "esp32", "arduino", "raspberry pi", "quantization", "kv-cache", "kv cache", "rerank", "fuzzing", "penetration", "intrusion", "detection", "3d printing", "additive manufacturing", "turbine", "uav", "drone")):
        return 3, LEARNING_STAGE_LABELS[3]
    if 2022 <= year <= 2024:
        return 3, LEARNING_STAGE_LABELS[3]

    return 2, LEARNING_STAGE_LABELS[2]


def _textbook_volume_rank(item: dict[str, Any]) -> tuple[int, str]:
    title = (item.get("title") or "").lower()
    sub = (item.get("subtopic") or "").lower()
    hay = f"{title} {sub}"
    if any(k in hay for k in ("precalculus", "algebra", "fundamentals", "command line", "beej", "think python", "think java", "for beginners")):
        return (0, title)
    m = re.search(r"(?:volume|vol\.?|part|calculus|physics)\s+([1-9]|i{1,3}|iv)\b", hay)
    if m:
        tok = m.group(1)
        roman_map = {"i": 1, "ii": 2, "iii": 3, "iv": 4}
        num = int(tok) if tok.isdigit() else roman_map.get(tok, 5)
        return (num, title)
    if any(k in hay for k in ("advanced", "graduate", "modern", "underactuated", "probabilistic", "applied")):
        return (8, title)
    return (3, title)


def roadmap_sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
    is_paper = 0 if (item.get("resource_type") or "paper") == "textbook" else 1
    tb_rank = _textbook_volume_rank(item) if is_paper == 0 else (0, "")
    stage = int(item.get("learning_stage") or 2)
    year = int(item.get("year") or 9999)
    pub = str(item.get("published_date") or "9999")
    cites = int(item.get("cited_by_count") or 0)
    return (
        domain_sort_key(item.get("domain") or ""),
        subtopic_sort_key(item.get("domain") or "", item.get("subtopic") or ""),
        is_paper,
        tb_rank,
        stage,
        year,
        pub,
        -cites,
        (item.get("title") or "").lower(),
    )


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS papers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    arxiv_id TEXT UNIQUE,
    doi TEXT,
    openalex_id TEXT,
    title TEXT NOT NULL,
    authors_json TEXT NOT NULL DEFAULT '[]',
    authors_display TEXT NOT NULL DEFAULT '',
    published_date TEXT,
    year INTEGER,
    primary_category TEXT,
    domain TEXT NOT NULL DEFAULT 'RAG',
    subtopic TEXT NOT NULL DEFAULT '',
    resource_type TEXT NOT NULL DEFAULT 'paper',
    abstract TEXT NOT NULL DEFAULT '',
    key_takeaway TEXT NOT NULL DEFAULT '',
    venue_or_comment TEXT DEFAULT '',
    cited_by_count INTEGER,
    abs_url TEXT DEFAULT '',
    pdf_url TEXT DEFAULT '',
    local_pdf_path TEXT DEFAULT '',
    pdf_downloaded INTEGER NOT NULL DEFAULT 0,
    pdf_size_bytes INTEGER,
    reading_status TEXT NOT NULL DEFAULT 'unread'
        CHECK (reading_status IN ('unread', 'reading', 'read', 'favorite')),
    rating INTEGER CHECK (rating IS NULL OR (rating >= 1 AND rating <= 5)),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_tags (
    paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (paper_id, tag_id)
);

CREATE INDEX IF NOT EXISTS idx_papers_year ON papers(year);
CREATE INDEX IF NOT EXISTS idx_papers_domain ON papers(domain);
CREATE INDEX IF NOT EXISTS idx_papers_subtopic ON papers(subtopic);
CREATE INDEX IF NOT EXISTS idx_papers_status ON papers(reading_status);
CREATE INDEX IF NOT EXISTS idx_papers_arxiv_id ON papers(arxiv_id);

CREATE VIRTUAL TABLE IF NOT EXISTS papers_fts USING fts5(
    title,
    authors_display,
    abstract,
    key_takeaway,
    subtopic,
    notes,
    content='papers',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS papers_ai AFTER INSERT ON papers BEGIN
    INSERT INTO papers_fts(
        rowid, title, authors_display, abstract, key_takeaway, subtopic, notes
    ) VALUES (
        new.id, new.title, new.authors_display, new.abstract, new.key_takeaway, new.subtopic, new.notes
    );
END;

CREATE TRIGGER IF NOT EXISTS papers_ad AFTER DELETE ON papers BEGIN
    INSERT INTO papers_fts(
        papers_fts, rowid, title, authors_display, abstract, key_takeaway, subtopic, notes
    ) VALUES (
        'delete', old.id, old.title, old.authors_display, old.abstract, old.key_takeaway, old.subtopic, old.notes
    );
END;

CREATE TRIGGER IF NOT EXISTS papers_au AFTER UPDATE ON papers BEGIN
    INSERT INTO papers_fts(
        papers_fts, rowid, title, authors_display, abstract, key_takeaway, subtopic, notes
    ) VALUES (
        'delete', old.id, old.title, old.authors_display, old.abstract, old.key_takeaway, old.subtopic, old.notes
    );
    INSERT INTO papers_fts(
        rowid, title, authors_display, abstract, key_takeaway, subtopic, notes
    ) VALUES (
        new.id, new.title, new.authors_display, new.abstract, new.key_takeaway, new.subtopic, new.notes
    );
END;

CREATE TABLE IF NOT EXISTS paper_chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL,
    chunk_index INTEGER NOT NULL,
    text TEXT NOT NULL,
    vec BLOB NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chunks_paper_id ON paper_chunks(paper_id);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text,
    content='paper_chunks',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON paper_chunks BEGIN
    INSERT INTO chunks_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON paper_chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;

CREATE TABLE IF NOT EXISTS jarvis_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL DEFAULT 'New Briefing',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jarvis_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES jarvis_sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'tool')),
    content TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jarvis_msg_session ON jarvis_messages(session_id);

CREATE TABLE IF NOT EXISTS jarvis_memory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL DEFAULT 'fact' CHECK (category IN ('fact', 'preference', 'reminder', 'project')),
    key TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'done')),
    due_at TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vault_docs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_path TEXT UNIQUE NOT NULL,
    rel_path TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    folder_label TEXT NOT NULL DEFAULT 'vault',
    sha256 TEXT NOT NULL DEFAULT '',
    char_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vault_chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL REFERENCES vault_docs(id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL,
    heading TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    vec BLOB NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_vault_chunks_doc ON vault_chunks(doc_id);

CREATE VIRTUAL TABLE IF NOT EXISTS vault_chunks_fts USING fts5(
    heading,
    text,
    content='vault_chunks',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS vault_chunks_ai AFTER INSERT ON vault_chunks BEGIN
    INSERT INTO vault_chunks_fts(rowid, heading, text) VALUES (new.id, new.heading, new.text);
END;

CREATE TRIGGER IF NOT EXISTS vault_chunks_ad AFTER DELETE ON vault_chunks BEGIN
    INSERT INTO vault_chunks_fts(vault_chunks_fts, rowid, heading, text)
    VALUES ('delete', old.id, old.heading, old.text);
END;

CREATE TABLE IF NOT EXISTS vault_folders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    folder_path TEXT UNIQUE NOT NULL,
    folder_label TEXT NOT NULL DEFAULT 'vault',
    last_synced_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chunk_embeddings (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('paper', 'vault')),
    chunk_id INTEGER NOT NULL,
    model TEXT NOT NULL,
    dim INTEGER NOT NULL,
    vec BLOB NOT NULL,
    UNIQUE (kind, model, chunk_id)
);

CREATE TRIGGER IF NOT EXISTS chunks_emb_ad AFTER DELETE ON paper_chunks BEGIN
    DELETE FROM chunk_embeddings WHERE kind = 'paper' AND chunk_id = old.id;
END;

CREATE TRIGGER IF NOT EXISTS vault_chunks_emb_ad AFTER DELETE ON vault_chunks BEGIN
    DELETE FROM chunk_embeddings WHERE kind = 'vault' AND chunk_id = old.id;
END;
"""

SEMANTIC_SQL = """
CREATE TABLE IF NOT EXISTS concepts (
    id INTEGER PRIMARY KEY,
    key TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'term',
    aliases TEXT NOT NULL DEFAULT '[]',
    df INTEGER NOT NULL DEFAULT 0,
    src TEXT NOT NULL DEFAULT 'auto'
);

CREATE TABLE IF NOT EXISTS chunk_concepts (
    chunk_id INTEGER NOT NULL,
    concept_id INTEGER NOT NULL,
    w REAL NOT NULL,
    PRIMARY KEY (chunk_id, concept_id)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS paper_concepts (
    paper_id INTEGER NOT NULL,
    concept_id INTEGER NOT NULL,
    w REAL NOT NULL,
    PRIMARY KEY (paper_id, concept_id)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS idx_paper_concepts_c ON paper_concepts(concept_id);

CREATE TABLE IF NOT EXISTS concept_edges (
    a INTEGER NOT NULL,
    b INTEGER NOT NULL,
    w REAL NOT NULL,
    n INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (a, b)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS paper_summaries (
    paper_id INTEGER PRIMARY KEY,
    summary TEXT NOT NULL DEFAULT '',
    concepts TEXT NOT NULL DEFAULT '[]',
    model TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS semantic_state (
    paper_id INTEGER PRIMARY KEY,
    hash TEXT NOT NULL,
    built_at TEXT NOT NULL DEFAULT ''
);

CREATE VIRTUAL TABLE IF NOT EXISTS paper_docs_fts USING fts5(title, body, concepts);

CREATE TRIGGER IF NOT EXISTS chunks_sem_ad AFTER DELETE ON paper_chunks BEGIN
    DELETE FROM chunk_concepts WHERE chunk_id = old.id;
END;

CREATE TRIGGER IF NOT EXISTS papers_sem_ad AFTER DELETE ON papers BEGIN
    DELETE FROM paper_concepts WHERE paper_id = old.id;
    DELETE FROM paper_summaries WHERE paper_id = old.id;
    DELETE FROM semantic_state WHERE paper_id = old.id;
    DELETE FROM paper_docs_fts WHERE rowid = old.id;
END;
"""

_SEM_DONE: set[str] = set()


def ensure_semantic_schema(conn: sqlite3.Connection) -> None:
    """Create the semantic-layer tables if missing (idempotent, no-op once seen)."""
    try:
        k = str(conn.execute("PRAGMA database_list").fetchone()[2])
    except sqlite3.Error:
        k = ""
    if k and k in _SEM_DONE:
        return
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'papers_sem_ad'").fetchone() is None:
        conn.executescript(SEMANTIC_SQL)
    if k:
        _SEM_DONE.add(k)


LICENSE_LABELS = (
    "CC-BY-4.0", "CC-BY-SA-4.0", "CC-BY-NC-4.0", "CC-BY-NC-SA-4.0", "CC-BY-ND-4.0", "CC-BY-NC-ND-4.0",
    "CC0-1.0", "MIT", "Apache-2.0", "BSD-3-Clause", "GFDL", "public-domain", "arXiv-nonexclusive", "unknown",
)
NO_TRAIN_MARK = "no-ai-training"
_OPEN_LICENSES = ("CC-BY", "CC0", "MIT", "Apache", "BSD", "GFDL", "DSL", "public-domain")


def license_allows_training(lic: str, *, allow_nc: bool = True, allow_arxiv: bool = False) -> bool:
    """True when a papers.license value permits local fine-tuning. ND, unknown and no-ai-training are excluded."""
    parts = [p.strip() for p in (lic or "").split(";")]
    label = parts[0] if parts else ""
    if NO_TRAIN_MARK in parts[1:] or not label or label == "unknown":
        return False
    if label == "arXiv-nonexclusive":
        return allow_arxiv
    segs = label.upper().split("-")
    if "ND" in segs or ("NC" in segs and not allow_nc):
        return False
    return any(label.startswith(x) or f" {x}" in label for x in _OPEN_LICENSES)


class Conn(sqlite3.Connection):
    def __exit__(self, et, ev, tb):
        try:
            return super().__exit__(et, ev, tb)
        finally:
            self.close()


_WAL_DONE: set[str] = set()


def get_connection(db_path: Path = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=5.0, factory=Conn)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    key = str(db_path)
    if key not in _WAL_DONE:
        try:
            conn.execute("PRAGMA journal_mode = WAL;")
            _WAL_DONE.add(key)
        except sqlite3.DatabaseError:
            pass
    conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


def init_db(db_path: Path = DB_PATH) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if ROOT_DIR != BUNDLE_DIR and not PORTFOLIO_PATH.is_file():
        bundled_pf = BUNDLE_DIR / "portfolio.json"
        if bundled_pf.is_file():
            shutil.copy2(bundled_pf, PORTFOLIO_PATH)
    with get_connection(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
        conn.executescript(SEMANTIC_SQL)
        conn.executescript(CITATIONS_SQL)
        cols = {
            row[1]
            for row in conn.execute("PRAGMA table_info(papers)").fetchall()
        }
        if "resource_type" not in cols:
            conn.execute(
                "ALTER TABLE papers ADD COLUMN resource_type TEXT NOT NULL DEFAULT 'paper'"
            )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_papers_resource_type ON papers(resource_type)"
        )
        for col, dflt in (("license", "unknown"), ("license_url", "")):
            if col not in cols:
                conn.execute(f"ALTER TABLE papers ADD COLUMN {col} TEXT NOT NULL DEFAULT '{dflt}'")
        conn.commit()


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def _format_authors(authors: list[str] | str) -> tuple[str, str]:
    if isinstance(authors, str):
        try:
            parsed = json.loads(authors)
            if isinstance(parsed, list):
                authors_list = [str(a).strip() for a in parsed if str(a).strip()]
            else:
                authors_list = [a.strip() for a in authors.split(",") if a.strip()]
        except json.JSONDecodeError:
            authors_list = [a.strip() for a in authors.split(",") if a.strip()]
    else:
        authors_list = [str(a).strip() for a in authors if str(a).strip()]
    return json.dumps(authors_list, ensure_ascii=False), ", ".join(authors_list)


def _extract_year(published_date: str | None, fallback_year: int | None = None) -> int | None:
    if fallback_year:
        return int(fallback_year)
    if not published_date:
        return None
    m = re.match(r"(\d{4})", str(published_date))
    return int(m.group(1)) if m else None


def upsert_paper(conn: sqlite3.Connection, data: dict[str, Any]) -> int:
    """Insert or update a paper record by arxiv_id (or title if arxiv_id missing)."""
    now = _now_iso()
    authors_json, authors_display = _format_authors(data.get("authors", []))
    published_date = data.get("published_date") or ""
    year = _extract_year(published_date, data.get("year"))
    arxiv_id = (data.get("arxiv_id") or "").strip() or None

    existing = None
    if arxiv_id:
        existing = conn.execute(
            "SELECT id, reading_status, rating, notes FROM papers WHERE arxiv_id = ?",
            (arxiv_id,),
        ).fetchone()
    if not existing and data.get("title"):
        existing = conn.execute(
            "SELECT id, reading_status, rating, notes FROM papers WHERE lower(title) = lower(?)",
            (data["title"].strip(),),
        ).fetchone()

    local_pdf_path = data.get("local_pdf_path") or ""
    pdf_downloaded = int(bool(data.get("pdf_downloaded", False)))
    pdf_size_bytes = data.get("pdf_size_bytes")
    raw_rtype = (data.get("resource_type") or "").strip().lower()
    resource_type_update = (
        "textbook" if raw_rtype == "textbook" else ("paper" if raw_rtype else "")
    )
    resource_type_insert = resource_type_update or "paper"

    if existing:
        paper_id = existing["id"]
        conn.execute(
            """
            UPDATE papers SET
                doi = COALESCE(?, doi),
                openalex_id = COALESCE(?, openalex_id),
                title = ?,
                authors_json = ?,
                authors_display = ?,
                published_date = COALESCE(NULLIF(?, ''), published_date),
                year = COALESCE(?, year),
                primary_category = COALESCE(NULLIF(?, ''), primary_category),
                domain = ?,
                subtopic = ?,
                resource_type = COALESCE(NULLIF(?, ''), resource_type),
                abstract = ?,
                key_takeaway = CASE WHEN ? != '' THEN ? ELSE key_takeaway END,
                venue_or_comment = COALESCE(NULLIF(?, ''), venue_or_comment),
                cited_by_count = COALESCE(?, cited_by_count),
                abs_url = COALESCE(NULLIF(?, ''), abs_url),
                pdf_url = COALESCE(NULLIF(?, ''), pdf_url),
                local_pdf_path = CASE WHEN ? != '' THEN ? ELSE local_pdf_path END,
                pdf_downloaded = CASE WHEN ? = 1 THEN 1 ELSE pdf_downloaded END,
                pdf_size_bytes = COALESCE(?, pdf_size_bytes),
                updated_at = ?
            WHERE id = ?
            """,
            (
                data.get("doi"),
                data.get("openalex_id"),
                data["title"].strip(),
                authors_json,
                authors_display,
                published_date,
                year,
                data.get("primary_category") or "",
                data.get("domain", "RAG"),
                data.get("subtopic", ""),
                resource_type_update,
                (data.get("abstract") or "").strip(),
                data.get("key_takeaway", ""),
                data.get("key_takeaway", ""),
                data.get("venue_or_comment") or "",
                data.get("cited_by_count"),
                data.get("abs_url") or "",
                data.get("pdf_url") or "",
                local_pdf_path,
                local_pdf_path,
                pdf_downloaded,
                pdf_size_bytes,
                now,
                paper_id,
            ),
        )
    else:
        cur = conn.execute(
            """
            INSERT INTO papers (
                arxiv_id, doi, openalex_id, title, authors_json, authors_display,
                published_date, year, primary_category, domain, subtopic, resource_type,
                abstract, key_takeaway, venue_or_comment, cited_by_count,
                abs_url, pdf_url, local_pdf_path, pdf_downloaded, pdf_size_bytes,
                reading_status, rating, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                arxiv_id,
                data.get("doi"),
                data.get("openalex_id"),
                data["title"].strip(),
                authors_json,
                authors_display,
                published_date,
                year,
                data.get("primary_category") or "",
                data.get("domain", "RAG"),
                data.get("subtopic", ""),
                resource_type_insert,
                (data.get("abstract") or "").strip(),
                data.get("key_takeaway", ""),
                data.get("venue_or_comment") or "",
                data.get("cited_by_count"),
                data.get("abs_url") or "",
                data.get("pdf_url") or "",
                local_pdf_path,
                pdf_downloaded,
                pdf_size_bytes,
                data.get("reading_status", "unread"),
                data.get("rating"),
                data.get("notes", ""),
                now,
                now,
            ),
        )
        paper_id = cur.lastrowid

    if data.get("license"):
        set_license(conn, int(paper_id), data["license"], data.get("license_url") or "")

    tags = data.get("tags")
    if tags is not None:
        set_paper_tags(conn, paper_id, tags)

    return int(paper_id)


def set_license(conn: sqlite3.Connection, paper_id: int, label: str, url: str = "") -> None:
    try:
        conn.execute("UPDATE papers SET license = ?, license_url = ? WHERE id = ?", (label or "unknown", url or "", paper_id))
    except sqlite3.OperationalError:
        pass


def set_paper_tags(conn: sqlite3.Connection, paper_id: int, tags: list[str]) -> None:
    clean_tags = sorted({t.strip().lower() for t in tags if t and t.strip()})
    conn.execute("DELETE FROM paper_tags WHERE paper_id = ?", (paper_id,))
    for tag in clean_tags:
        conn.execute("INSERT OR IGNORE INTO tags(name) VALUES (?)", (tag,))
        row = conn.execute("SELECT id FROM tags WHERE name = ?", (tag,)).fetchone()
        if row:
            conn.execute(
                "INSERT OR IGNORE INTO paper_tags(paper_id, tag_id) VALUES (?, ?)",
                (paper_id, row["id"]),
            )


def _row_to_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    try:
        d["authors"] = json.loads(d.pop("authors_json", "[]"))
    except json.JSONDecodeError:
        d["authors"] = []
    tag_rows = conn.execute(
        """
        SELECT t.name FROM tags t
        JOIN paper_tags pt ON pt.tag_id = t.id
        WHERE pt.paper_id = ?
        ORDER BY t.name
        """,
        (d["id"],),
    ).fetchall()
    d["tags"] = [r["name"] for r in tag_rows]
    d["pdf_downloaded"] = bool(d.get("pdf_downloaded"))
    stage, label = classify_learning_stage(d)
    d["learning_stage"] = stage
    d["learning_label"] = label
    return d


def _safe_fts_query(q: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_.-]+", q)
    if not tokens:
        return ""
    return " AND ".join(f'"{t}"*' for t in tokens)


def query_papers(
    conn: sqlite3.Connection,
    *,
    q: str = "",
    domain: str = "",
    subtopic: str = "",
    resource_type: str = "",
    year: int | None = None,
    status: str = "",
    tag: str = "",
    has_pdf: bool | None = None,
    stage: int = 0,
    sort: str = "roadmap",
) -> list[dict[str, Any]]:
    where: list[str] = []
    params: list[Any] = []
    joins: list[str] = []

    fts_expr = _safe_fts_query(q) if q.strip() else ""
    if fts_expr:
        joins.append("JOIN papers_fts ON papers_fts.rowid = p.id")
        where.append("papers_fts MATCH ?")
        params.append(fts_expr)

    if domain:
        where.append("p.domain = ?")
        params.append(domain)
    if subtopic:
        where.append("p.subtopic = ?")
        params.append(subtopic)
    if resource_type:
        where.append("p.resource_type = ?")
        params.append(resource_type.strip().lower())
    if year is not None:
        where.append("p.year = ?")
        params.append(year)
    if status:
        where.append("p.reading_status = ?")
        params.append(status)
    if has_pdf is not None:
        where.append("p.pdf_downloaded = ?")
        params.append(1 if has_pdf else 0)
    if tag:
        joins.append("JOIN paper_tags pt ON pt.paper_id = p.id")
        joins.append("JOIN tags t ON t.id = pt.tag_id")
        where.append("lower(t.name) = lower(?)")
        params.append(tag.strip())

    order_map = {
        "year_desc": "COALESCE(p.year, 0) DESC, p.published_date DESC, p.id DESC",
        "year_asc": "COALESCE(p.year, 0) ASC, p.published_date ASC, p.id ASC",
        "citations_desc": "COALESCE(p.cited_by_count, -1) DESC, COALESCE(p.year, 0) DESC",
        "title_asc": "lower(p.title) ASC",
        "relevance": "bm25(papers_fts)" if fts_expr else "COALESCE(p.year, 0) DESC",
    }
    order_sql = order_map.get(sort, order_map["year_desc"])

    sql = f"SELECT DISTINCT p.* FROM papers p {' '.join(joins)}"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += f" ORDER BY {order_sql}"

    rows = conn.execute(sql, params).fetchall()
    items = [_row_to_dict(conn, r) for r in rows]
    if stage in (1, 2, 3, 4):
        items = [it for it in items if int(it.get("learning_stage") or 0) == stage]
    if sort == "roadmap" or sort not in order_map:
        items.sort(key=roadmap_sort_key)
    for idx, item in enumerate(items, start=1):
        item["roadmap_step"] = idx
    return items


def get_paper(conn: sqlite3.Connection, paper_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    return _row_to_dict(conn, row) if row else None


def update_paper_user_fields(
    conn: sqlite3.Connection,
    paper_id: int,
    *,
    reading_status: str | None = None,
    rating: int | None = ...,
    notes: str | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any] | None:
    existing = conn.execute("SELECT id FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if not existing:
        return None
    updates: list[str] = []
    params: list[Any] = []
    if reading_status is not None:
        updates.append("reading_status = ?")
        params.append(reading_status)
    if rating is not ...:
        updates.append("rating = ?")
        params.append(rating)
    if notes is not None:
        updates.append("notes = ?")
        params.append(notes)
    if updates:
        updates.append("updated_at = ?")
        params.append(_now_iso())
        params.append(paper_id)
        conn.execute(f"UPDATE papers SET {', '.join(updates)} WHERE id = ?", params)
    if tags is not None:
        set_paper_tags(conn, paper_id, tags)
    conn.commit()
    return get_paper(conn, paper_id)


def get_stats(conn: sqlite3.Connection) -> dict[str, Any]:
    total = conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0]
    pdfs = conn.execute("SELECT COUNT(*) FROM papers WHERE pdf_downloaded = 1").fetchone()[0]
    by_domain = sorted(
        (
            dict(r)
            for r in conn.execute(
                "SELECT domain, COUNT(*) AS count FROM papers GROUP BY domain"
            ).fetchall()
        ),
        key=lambda r: domain_sort_key(r["domain"]),
    )
    by_type_rows = conn.execute(
        "SELECT resource_type, COUNT(*) AS count FROM papers GROUP BY resource_type"
    ).fetchall()
    by_type = {"paper": 0, "textbook": 0}
    for r in by_type_rows:
        rt = (r["resource_type"] or "paper").strip().lower()
        by_type[rt] = int(r["count"])
    by_subtopic = [
        dict(r)
        for r in conn.execute(
            "SELECT subtopic, COUNT(*) AS count FROM papers GROUP BY subtopic ORDER BY count DESC"
        ).fetchall()
    ]
    by_year = [
        dict(r)
        for r in conn.execute(
            "SELECT year, COUNT(*) AS count FROM papers WHERE year IS NOT NULL GROUP BY year ORDER BY year DESC"
        ).fetchall()
    ]
    by_status = [
        dict(r)
        for r in conn.execute(
            "SELECT reading_status, COUNT(*) AS count FROM papers GROUP BY reading_status"
        ).fetchall()
    ]
    tags = [
        dict(r)
        for r in conn.execute(
            """
            SELECT t.name, COUNT(pt.paper_id) AS count
            FROM tags t
            JOIN paper_tags pt ON pt.tag_id = t.id
            GROUP BY t.id
            ORDER BY count DESC, t.name ASC
            """
        ).fetchall()
    ]
    return {
        "total_papers": total,
        "pdfs_downloaded": pdfs,
        "by_type": by_type,
        "domains": by_domain,
        "by_domain": by_domain,
        "by_subtopic": by_subtopic,
        "by_year": by_year,
        "by_status": by_status,
        "tags": tags,
    }


def to_bibtex(papers: list[dict[str, Any]]) -> str:
    entries: list[str] = []
    for p in papers:
        first_author = "unknown"
        if p.get("authors"):
            first_author = re.sub(r"[^a-zA-Z0-9]", "", p["authors"][0].split()[-1].lower()) or "author"
        year = p.get("year") or "nd"
        arxiv_clean = re.sub(r"[^a-zA-Z0-9]", "", (p.get("arxiv_id") or str(p["id"])))
        key = f"{first_author}{year}_{arxiv_clean}"
        authors_bib = " and ".join(p.get("authors") or ["Unknown"])
        lines = [
            f"@article{{{key},",
            f"  title = {{{p['title']}}},",
            f"  author = {{{authors_bib}}},",
            f"  year = {{{year}}},",
        ]
        if p.get("arxiv_id"):
            lines.append(f"  eprint = {{{p['arxiv_id']}}},")
            lines.append("  archivePrefix = {arXiv},")
        if p.get("primary_category"):
            lines.append(f"  primaryClass = {{{p['primary_category']}}},")
        if p.get("doi"):
            lines.append(f"  doi = {{{p['doi']}}},")
        if p.get("abs_url"):
            lines.append(f"  url = {{{p['abs_url']}}},")
        lines.append("}")
        entries.append("\n".join(lines))
    return "\n\n".join(entries) + ("\n" if entries else "")


def to_csv(papers: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    fields = [
        "id",
        "arxiv_id",
        "doi",
        "title",
        "authors_display",
        "year",
        "published_date",
        "domain",
        "subtopic",
        "resource_type",
        "cited_by_count",
        "reading_status",
        "rating",
        "tags",
        "abs_url",
        "pdf_url",
        "local_pdf_path",
        "pdf_downloaded",
        "key_takeaway",
        "abstract",
        "notes",
    ]
    writer = csv.DictWriter(buf, fieldnames=fields)
    writer.writeheader()
    for p in papers:
        row = {k: p.get(k, "") for k in fields}
        row["tags"] = ", ".join(p.get("tags") or [])
        writer.writerow(row)
    return buf.getvalue()


def get_concept_graph(conn: sqlite3.Connection) -> dict[str, Any]:
    """Build concept graph nodes and tag/bridge edges across all papers."""
    papers = query_papers(conn, sort="citations_desc")
    nodes = [
        {
            "id": p["id"],
            "title": p["title"],
            "domain": p["domain"],
            "subtopic": p["subtopic"],
            "resource_type": p.get("resource_type") or "paper",
            "year": p.get("year"),
            "cited_by_count": p.get("cited_by_count") or 0,
            "tags": p.get("tags") or [],
        }
        for p in papers
    ]
    tag_sets = {n["id"]: set(n["tags"]) for n in nodes}
    domain_of = {n["id"]: n["domain"] for n in nodes}
    subtopic_of = {n["id"]: n["subtopic"] for n in nodes}

    # Build top weighted edges per node (shared tags + cross-domain bridges)
    edges_map: dict[tuple[int, int], dict[str, Any]] = {}
    for i, a in enumerate(nodes):
        candidates: list[tuple[float, int, list[str], bool]] = []
        ta = tag_sets[a["id"]]
        for b in nodes[i + 1 :]:
            shared = sorted(ta & tag_sets[b["id"]])
            cross_domain = domain_of[a["id"]] != domain_of[b["id"]]
            same_sub = subtopic_of[a["id"]] == subtopic_of[b["id"]]
            if not shared and not same_sub:
                continue
            weight = len(shared) * 2.0 + (1.5 if cross_domain and shared else 0.0) + (0.6 if same_sub else 0.0)
            if len(shared) >= 1 or same_sub:
                candidates.append((weight, b["id"], shared, cross_domain))
        candidates.sort(key=lambda x: x[0], reverse=True)
        for weight, bid, shared, cross_domain in candidates[:4]:
            u, v = (a["id"], bid) if a["id"] < bid else (bid, a["id"])
            if (u, v) not in edges_map or weight > edges_map[(u, v)]["weight"]:
                edges_map[(u, v)] = {
                    "source": u,
                    "target": v,
                    "weight": round(weight, 2),
                    "shared_tags": shared,
                    "cross_domain": cross_domain,
                }
    return {"nodes": nodes, "edges": list(edges_map.values())}


def to_rss(papers: list[dict[str, Any]], title: str = "Atelier of Inquiry — Reading List", link: str = "") -> str:
    """Export papers as an RSS 2.0 XML feed."""
    import html

    items = []
    for p in papers[:50]:
        desc = html.escape(p.get("key_takeaway") or p.get("abstract") or "")
        ptitle = html.escape(p.get("title") or "")
        purl = html.escape(p.get("abs_url") or link)
        cat = html.escape(f"{p.get('domain', '')} / {p.get('subtopic', '')}")
        pub = html.escape(p.get("published_date") or str(p.get("year") or ""))
        items.append(
            f"  <item>\n"
            f"    <title>{ptitle}</title>\n"
            f"    <link>{purl}</link>\n"
            f"    <guid isPermaLink=\"false\">paper-{p['id']}</guid>\n"
            f"    <category>{cat}</category>\n"
            f"    <pubDate>{pub}</pubDate>\n"
            f"    <description>{desc}</description>\n"
            f"  </item>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0">\n<channel>\n'
        f"  <title>{html.escape(title)}</title>\n"
        f"  <link>{html.escape(link)}</link>\n"
        "  <description>Curated research papers on Local AI, RAG, and Plasma Physics.</description>\n"
        + "\n".join(items)
        + "\n</channel>\n</rss>\n"
    )


def get_meta(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM app_meta WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        """
        INSERT INTO app_meta (key, value, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
        """,
        (key, str(value), _now_iso()),
    )


# ---------------------------------------------------------------------------
# Citation graph (filled by scripts/fetch_citations.py from OpenAlex)
# ---------------------------------------------------------------------------
CITATIONS_SQL = """
CREATE TABLE IF NOT EXISTS citations (
    paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    direction TEXT NOT NULL CHECK (direction IN ('cites', 'cited_by')),
    other_openalex TEXT NOT NULL,
    other_paper_id INTEGER REFERENCES papers(id) ON DELETE SET NULL,
    title TEXT NOT NULL DEFAULT '',
    year INTEGER,
    doi TEXT NOT NULL DEFAULT '',
    fetched_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (paper_id, direction, other_openalex)
);
CREATE INDEX IF NOT EXISTS idx_citations_other ON citations(other_paper_id);

CREATE TABLE IF NOT EXISTS citation_fetch_state (
    paper_id INTEGER PRIMARY KEY REFERENCES papers(id) ON DELETE CASCADE,
    openalex_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT '',
    cites_n INTEGER NOT NULL DEFAULT 0,
    cited_by_n INTEGER NOT NULL DEFAULT 0,
    fetched_at TEXT NOT NULL DEFAULT ''
);
"""

_CIT_DONE: set[str] = set()


def ensure_citations_schema(conn: sqlite3.Connection) -> None:
    """Create the citation tables if missing (idempotent)."""
    try:
        k = str(conn.execute("PRAGMA database_list").fetchone()[2])
    except sqlite3.Error:
        k = ""
    if k and k in _CIT_DONE:
        return
    conn.executescript(CITATIONS_SQL)
    if k:
        _CIT_DONE.add(k)


def get_citations(conn: sqlite3.Connection, paper_id: int, limit: int = 200) -> dict[str, Any]:
    """Both directions for one paper, merged from its own edges and edges stored on other library papers."""
    ensure_citations_schema(conn)
    out: dict[str, list[dict[str, Any]]] = {"cites": [], "cited_by": []}
    for d, back in (("cites", "cited_by"), ("cited_by", "cites")):
        seen: set[str] = set()
        rows = conn.execute(
            "SELECT c.other_openalex AS oa, c.other_paper_id AS pid, c.title, c.year, c.doi FROM citations c "
            "WHERE c.paper_id = ? AND c.direction = ?",
            (paper_id, d),
        ).fetchall()
        rev = conn.execute(
            "SELECT COALESCE(p.openalex_id, '') AS oa, p.id AS pid, p.title, p.year, COALESCE(p.doi, '') AS doi "
            "FROM citations c JOIN papers p ON p.id = c.paper_id WHERE c.other_paper_id = ? AND c.direction = ?",
            (paper_id, back),
        ).fetchall()
        items: list[dict[str, Any]] = []
        for r in list(rows) + list(rev):
            key = f"p{r['pid']}" if r["pid"] else (r["oa"] or "")
            if not key or key in seen:
                continue
            seen.add(key)
            items.append({"title": r["title"] or "", "year": r["year"], "doi": r["doi"] or "",
                          "openalex_id": r["oa"] or "", "paper_id": r["pid"]})
        items.sort(key=lambda x: (x["paper_id"] is None, -(x["year"] or 0), x["title"].lower()))
        out[d] = items[: max(1, limit)]
    st = conn.execute("SELECT status, fetched_at FROM citation_fetch_state WHERE paper_id = ?", (paper_id,)).fetchone()
    return {"paper_id": paper_id, **out, "fetched": bool(st and st["status"] == "ok"),
            "fetched_at": st["fetched_at"] if st else ""}


def citations_export(conn: sqlite3.Connection, per_side: int = 40) -> dict[str, Any]:
    """Compact per-paper citation lists for the static site: {pid: {"c": [...], "b": [...]}} of [title, year, doi, pid]."""
    ensure_citations_schema(conn)
    ids = [r[0] for r in conn.execute(
        "SELECT paper_id FROM citations UNION SELECT other_paper_id FROM citations WHERE other_paper_id IS NOT NULL"
    ).fetchall()]
    out: dict[str, Any] = {}
    for pid in ids:
        c = get_citations(conn, int(pid), limit=per_side)
        if c["cites"] or c["cited_by"]:
            out[str(pid)] = {s: [[x["title"], x["year"], x["doi"], x["paper_id"]] for x in c[k]]
                             for s, k in (("c", "cites"), ("b", "cited_by"))}
    return out
