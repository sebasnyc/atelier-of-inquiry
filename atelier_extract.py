"""Section-aware PDF extraction for the Atelier library index.

Backends, tried in order (override with ATELIER_PDF_BACKENDS, e.g. "pypdf" or "grobid,pypdf"):
  grobid       a GROBID server you run yourself: ATELIER_GROBID_URL or the "grobid_url" setting. TEI XML -> sections.
  marker       Marker (marker-pdf), if installed. Markdown with headings and LaTeX equations.
  pymupdf4llm  if installed. Markdown per page.
  pypdf        always available. Drops running headers/footers and page numbers, de-hyphenates,
               finds headings from the PDF outline and numbered/named heading lines.

Every chunk stays inside one section, starts with its heading trail and keeps the page it starts on.
"""

from __future__ import annotations

import os
import re
import sqlite3
import statistics
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

EXTRACT_VER = 2
DEFAULT_ORDER = ("grobid", "marker", "pymupdf4llm", "pypdf")
SIZE, OVERLAP, MIN_LEN = 900, 160, 40

SCHEMA = ["""
CREATE TABLE IF NOT EXISTS chunk_sections (
    chunk_id INTEGER PRIMARY KEY,
    section TEXT NOT NULL DEFAULT '',
    page_end INTEGER NOT NULL DEFAULT 0,
    backend TEXT NOT NULL DEFAULT ''
)""", """
CREATE TABLE IF NOT EXISTS extract_state (
    paper_id INTEGER PRIMARY KEY,
    backend TEXT NOT NULL,
    ver INTEGER NOT NULL,
    chunks INTEGER NOT NULL DEFAULT 0,
    pages INTEGER NOT NULL DEFAULT 0,
    sections INTEGER NOT NULL DEFAULT 0,
    extracted_at TEXT NOT NULL DEFAULT ''
)""", """
CREATE TRIGGER IF NOT EXISTS chunks_sections_ad AFTER DELETE ON paper_chunks BEGIN
    DELETE FROM chunk_sections WHERE chunk_id = old.id;
END"""]


@dataclass
class Para:
    text: str
    page: int
    kind: str = "text"  # text | math


@dataclass
class Section:
    path: list[str]
    page: int
    paras: list[Para] = field(default_factory=list)


@dataclass
class Extraction:
    backend: str
    pages: int
    sections: list[Section]
    notes: list[str] = field(default_factory=list)

    def chars(self) -> int:
        return sum(len(p.text) for s in self.sections for p in s.paras)


@dataclass
class Chunk:
    text: str
    page: int
    page_end: int
    section: str


class ExtractError(Exception):
    pass


# ---------- text cleanup ----------

_LIG = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "ft", "ﬆ": "st",
                      "­": "", " ": " ", "‐": "-", "‑": "-"})
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_PAGENUM = re.compile(r"^[\s\-–—|•]*(?:page\s+)?(?:\d{1,4}|[ivxlc]{1,7})(?:\s*(?:/|of)\s*\d{1,4})?[\s\-–—|•]*$", re.I)
_STAMP = re.compile(r"^arXiv:\d{4}\.\d{4,5}(v\d+)?\b.*$")
_NAMED = re.compile(
    r"^(?:(\d{1,2}(?:\.\d{1,2})*)\.?\s+)?(abstract|introduction|background|related work|preliminaries|methods?|methodology|"
    r"experiments?|results|discussion|conclusions?|summary|references|bibliography|acknowledge?ments?|appendix(?:\s+[a-z0-9]+)?|"
    r"key (?:terms|concepts|equations)|exercises|problems|review questions|further reading)\s*:?$", re.I)
_NUMBERED = re.compile(r"^(?:(chapter|part|section|appendix)\s+)?(\d{1,2}(?:\.\d{1,2}){0,3}|[A-Z](?=[.\s]))\.?\s+(\S.{0,88})$", re.I)
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\[\\$])")


def clean_text(s: str) -> str:
    s = unicodedata.normalize("NFC", (s or "").translate(_LIG))
    return _CTRL.sub(" ", s)


def dehyphenate(lines: list[str]) -> str:
    """Join wrapped lines into one paragraph, mending words split by a line-break hyphen."""
    out = ""
    for ln in (x.strip() for x in lines):
        if not ln:
            continue
        if out.endswith("-") and len(out) > 1 and out[-2].isalpha() and out[-2].islower() and ln[:1].islower():
            out = out[:-1] + ln
        else:
            out = f"{out} {ln}" if out else ln
    return " ".join(out.split())


def _ws(s: str) -> str:
    return " ".join(s.split())


def _alpha(s: str) -> float:
    return sum(c.isalpha() for c in s) / max(1, len(s.replace(" ", "")))


def _hkey(s: str) -> str:
    s = re.sub(r"^\s*(?:chapter|section|part)?\s*\d{1,2}(?:\.\d{1,2})*\.?\s+", "", s.lower())
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


_TOC_TAIL = re.compile(r"(?:\.\s?){3,}|(?<!example)(?<!problem)(?<!exercise)(?<!part)(?<!case)(?<!step)(?<!lecture)(?<!figure)"
                       r"(?<!table)(?<!theorem)(?<!lemma)(?<!method)(?<!model)(?<!type)(?<!phase)(?<!stage)(?<!level)"
                       r"\s(?:\d{1,4}|[xivl]{1,5})$", re.I)


def guess_heading(line: str, typical: float) -> tuple[int, str] | None:
    """(level, title) when a bare text line looks like a heading. Conservative: no font information here."""
    s = _ws(line)
    if not s or len(s) > 90 or s[-1] in ",;=" or "=" in s:
        return None
    m = _NAMED.match(s)
    if m:
        lvl = (m.group(1) or "").count(".") + 1
        return lvl, s.rstrip(":")
    m = _NUMBERED.match(s)
    if m:
        kw, num, title = m.group(1), m.group(2), m.group(3)
        if num.isalpha() and (kw or "").lower() != "appendix":
            return None
        if not title[:1].isupper() or title[-1] in ".:" or len(title.split()) > 12 or _alpha(title) < 0.7:
            return None
        if typical and len(s) > 0.75 * typical and not kw:
            return None
        if _TOC_TAIL.search(title):  # df-study: a contents line ("2.1 The Electric Field 59"), not a heading
            return None
        lvl = 1 if kw and kw.lower() in ("chapter", "part") else num.count(".") + 1
        return lvl, s
    words = s.split()
    if 2 <= len(words) <= 8 and 4 <= len(s) <= 60 and s.upper() == s and _alpha(s) > 0.85:
        return 1, s.title()
    return None


class _Builder:
    def __init__(self) -> None:
        self.stack: list[tuple[int, str]] = []
        self.secs: list[Section] = []
        self.cur: Section | None = None

    def heading(self, title: str, level: int, page: int) -> None:
        title = _ws(clean_text(title)).strip("#*_ ")
        if not title:
            return
        while self.stack and self.stack[-1][0] >= level:
            self.stack.pop()
        self.stack.append((level, title))
        self.cur = None

    def para(self, text: str, page: int, kind: str = "text") -> None:
        text = text.strip()
        if not text:
            return
        if self.cur is None:
            self.cur = Section([t for _, t in self.stack], page)
            self.secs.append(self.cur)
        self.cur.paras.append(Para(text, page, kind))


# ---------- pypdf (always available) ----------

def _edge_key(s: str) -> str:
    s = re.sub(r"^\s*\d{1,4}\s+|\s+\d{1,4}\s*$", "", s.lower())
    return " ".join(s.split())


def strip_running(pages: list[list[str]]) -> list[list[str]]:
    """Drop page numbers and lines that repeat at the top or bottom of many pages (running headers/footers)."""
    n = len(pages)
    rep: set[str] = set()
    if n >= 3:
        cnt: Counter[str] = Counter()
        for lines in pages:
            cnt.update({_edge_key(x) for x in lines[:2] + lines[-2:]} - {""})
        for k, c in cnt.items():
            if len(k) <= 100 and (c >= max(3, 0.3 * n) or (c >= 3 and len(k.split()) >= 3)):
                rep.add(k)

    def edge(x: str) -> bool:
        return bool(_PAGENUM.match(x) or _STAMP.match(x.strip()) or _edge_key(x) in rep)

    out = []
    for lines in pages:
        if len(lines) <= 6:
            out.append([x for x in lines if not edge(x)])
            continue
        out.append([x for x in lines[:3] if not edge(x)] + lines[3:-3] + [x for x in lines[-3:] if not edge(x)])
    return out


def _outline(reader: Any) -> dict[int, list[tuple[int, str]]]:
    out: dict[int, list[tuple[int, str]]] = {}

    def walk(items: Any, depth: int) -> None:
        for it in items:
            if isinstance(it, list):
                walk(it, depth + 1)
                continue
            try:
                pg = reader.get_destination_page_number(it) + 1
                title = _ws(str(it.title or ""))
            except Exception:
                continue
            if title and pg > 0:
                out.setdefault(pg, []).append((depth + 1, title))

    try:
        walk(reader.outline or [], 0)
    except Exception:
        return {}
    return out


def _pypdf_pages(path: Path) -> tuple[list[str], dict[int, list[tuple[int, str]]]]:
    from pypdf import PdfReader

    r = PdfReader(str(path))
    texts = []
    for pg in r.pages:
        try:
            texts.append(pg.extract_text() or "")
        except Exception:
            texts.append("")
    return texts, _outline(r)


def from_page_texts(texts: list[str], outline: dict[int, list[tuple[int, str]]] | None = None,
                    backend: str = "pypdf") -> Extraction:
    """Turn raw per-page text (as pypdf gives it) into cleaned sections."""
    outline = outline or {}
    pages = [[ln.rstrip() for ln in clean_text(t).splitlines() if ln.strip()] for t in texts]
    pages = strip_running(pages)
    lens = [len(_ws(x)) for p in pages for x in p if len(_ws(x)) > 20]
    typical = statistics.median(lens) if lens else 0.0
    b = _Builder()
    for pno, lines in enumerate(pages, 1):
        heads = outline.get(pno, [])
        hk = {_hkey(t): (lvl, t) for lvl, t in heads}
        seen = {k for k in hk if any(_hkey(x) == k for x in lines)}
        for lvl, t in heads:
            if _hkey(t) not in seen:
                b.heading(t, lvl, pno)
        buf: list[str] = []

        def flush() -> None:
            if buf:
                b.para(dehyphenate(buf), pno)
                buf.clear()

        for ln in lines:
            k = _hkey(ln)
            if k in hk:
                flush()
                b.heading(ln, hk[k][0], pno)
                continue
            h = guess_heading(ln, typical)
            if h:
                flush()
                b.heading(h[1], h[0], pno)
                continue
            buf.append(ln)
            s = ln.strip()
            if typical and len(s) < 0.6 * typical and s[-1:] in ".!?:" and not s.endswith("-"):
                flush()
        flush()
    return Extraction(backend, len(texts), b.secs)


def extract_pypdf(path: Path) -> Extraction:
    texts, outline = _pypdf_pages(path)
    return from_page_texts(texts, outline)


# ---------- Markdown (Marker, pymupdf4llm) ----------

_TAGS = re.compile(r"</?(?:span|a|b|i|em|strong|br|p|div)\b[^>]*>", re.I)
_IMG = re.compile(r"^!\[[^\]]*\]\([^)]*\)$")
_MD_HEAD = re.compile(r"^(#{1,6})\s+(.*?)\s*#*$")


def _md_inline(s: str) -> str:
    s = _TAGS.sub("", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
    s = re.sub(r"(?<![\w$])_(.+?)_(?![\w$])", r"\1", s)
    return s


def from_markdown(pages: list[tuple[int, str]], backend: str) -> Extraction:
    """Parse Markdown pages; $$...$$ blocks are kept verbatim as LaTeX."""
    b = _Builder()
    for pno, md in pages:
        buf: list[str] = []
        math: list[str] | None = None

        def flush() -> None:
            if buf:
                b.para(dehyphenate([_md_inline(x) for x in buf]), pno)
                buf.clear()

        for raw in clean_text(md).splitlines():
            s = raw.strip()
            if math is not None:
                math.append(s)
                if s.endswith("$$") or s.endswith("\\]"):
                    b.para("\n".join(math), pno, "math")
                    math = None
                continue
            if s.startswith("$$") or s.startswith("\\["):
                flush()
                closed = (s.startswith("$$") and len(s) > 4 and s.endswith("$$")) or (s.startswith("\\[") and s.endswith("\\]"))
                if closed:
                    b.para(s, pno, "math")
                else:
                    math = [s]
                continue
            m = _MD_HEAD.match(s)
            if m:
                flush()
                b.heading(_md_inline(m.group(2)), len(m.group(1)), pno)
                continue
            if not s or _IMG.match(s) or _PAGENUM.match(s):
                flush()
                continue
            buf.append(s)
        if math:
            b.para("\n".join(math), pno, "math")
        flush()
    return Extraction(backend, max((p for p, _ in pages), default=0), b.secs)


_MARKER: list[Any] = []
_PAGE_SEP = re.compile(r"^\{(\d+)\}-{20,}\s*$", re.M)


def split_marker_pages(md: str) -> list[tuple[int, str]]:
    parts = _PAGE_SEP.split(md)
    if len(parts) == 1:
        return [(1, md)]
    out = [(1, parts[0])] if parts[0].strip() else []
    for i in range(1, len(parts) - 1, 2):
        out.append((int(parts[i]) + 1, parts[i + 1]))
    return out


def extract_marker(path: Path) -> Extraction | None:
    try:
        from marker.converters.pdf import PdfConverter
        from marker.models import create_model_dict
        from marker.output import text_from_rendered
    except Exception:
        return None
    if not _MARKER:
        _MARKER.append(PdfConverter(artifact_dict=create_model_dict(), config={"paginate_output": True}))
    md = text_from_rendered(_MARKER[0](str(path)))[0]
    pages = split_marker_pages(md)
    return from_markdown(pages, "marker")


def extract_pymupdf4llm(path: Path) -> Extraction | None:
    try:
        import pymupdf4llm
    except Exception:
        return None
    res = pymupdf4llm.to_markdown(str(path), page_chunks=True)
    pages = [(int((d.get("metadata") or {}).get("page") or i + 1), d.get("text") or "") for i, d in enumerate(res)]
    return from_markdown(pages, "pymupdf4llm")


# ---------- GROBID ----------

_TEI = "{http://www.tei-c.org/ns/1.0}"


def _setting(key: str) -> str:
    try:
        import atelier_brain as brain

        return str(brain._read_json(brain.SETTINGS_PATH).get(key) or "")
    except Exception:
        return ""


def grobid_url() -> str:
    return (os.environ.get("ATELIER_GROBID_URL") or _setting("grobid_url")).strip()


def _open(req: urllib.request.Request, timeout: float):
    host = (urllib.parse.urlsplit(req.full_url).hostname or "").lower()
    local = host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({})) if local else urllib.request.build_opener()
    return opener.open(req, timeout=timeout)


def _multipart(path: Path, fields: list[tuple[str, str]]) -> tuple[bytes, str]:
    bd = uuid.uuid4().hex
    parts = [f'--{bd}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields]
    parts.append(f'--{bd}\r\nContent-Disposition: form-data; name="input"; filename="doc.pdf"\r\n'
                 f"Content-Type: application/pdf\r\n\r\n".encode() + path.read_bytes() + b"\r\n")
    parts.append(f"--{bd}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={bd}"


def extract_grobid(path: Path, url: str = "", timeout: float = 300.0) -> Extraction | None:
    url = url or grobid_url()
    if not url:
        return None
    body, ctype = _multipart(path, [("teiCoordinates", t) for t in ("head", "p", "formula", "figure")] +
                             [("consolidateHeader", "0"), ("consolidateCitations", "0")])
    req = urllib.request.Request(url.rstrip("/") + "/api/processFulltextDocument", data=body,
                                 headers={"Content-Type": ctype, "Accept": "application/xml"}, method="POST")
    for attempt in range(3):
        try:
            with _open(req, timeout) as r:
                return from_tei(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 503 and attempt < 2:
                time.sleep(2 + 3 * attempt)
                continue
            raise ExtractError(f"GROBID answered {e.code}") from e
        except (urllib.error.URLError, OSError) as e:
            raise ExtractError(f"GROBID not reachable at {url}: {e}") from e
    return None


def _page(el: ET.Element, last: int) -> int:
    c = el.get("coords") or ""
    m = re.match(r"\s*(\d+),", c)
    return int(m.group(1)) if m else last


def _itext(el: ET.Element) -> str:
    return _ws("".join(el.itertext()))


def from_tei(xml: bytes | str) -> Extraction:
    root = ET.fromstring(xml)
    b = _Builder()
    last = 1
    pages = len(root.findall(f".//{_TEI}facsimile/{_TEI}surface"))
    abstract = root.find(f".//{_TEI}profileDesc/{_TEI}abstract")
    if abstract is not None:
        ps = [p for p in abstract.iter(f"{_TEI}p")]
        if ps:
            b.heading("Abstract", 1, 1)
            for p in ps:
                b.para(_itext(p), _page(p, last))

    def walk(div: ET.Element, depth: int) -> None:
        nonlocal last
        if div.get("type") == "references":
            return
        for el in div:
            tag = el.tag.replace(_TEI, "")
            if tag == "head":
                last = _page(el, last)
                n = el.get("n") or ""
                lvl = n.rstrip(".").count(".") + 1 if n else depth
                b.heading(f"{n} {_itext(el)}".strip(), lvl, last)
            elif tag == "p":
                last = _page(el, last)
                b.para(_itext(el), last)
            elif tag == "formula":
                last = _page(el, last)
                lab = el.find(f"{_TEI}label")
                txt = _ws((el.text or "") + "".join(ET.tostring(x, encoding="unicode", method="text")
                                                    for x in el if x.tag != f"{_TEI}label"))
                b.para(f"{txt} {lab.text if lab is not None and lab.text else ''}".strip(), last, "math")
            elif tag == "figure":
                last = _page(el, last)
                cap = " ".join(_itext(x) for x in el if x.tag in (f"{_TEI}head", f"{_TEI}figDesc"))
                if cap:
                    b.para(f"Figure: {cap}", last)
            elif tag == "div":
                walk(el, depth + 1)

    for part in ("body", "back"):
        node = root.find(f".//{_TEI}text/{_TEI}{part}")
        if node is None:
            continue
        for div in node.findall(f"{_TEI}div"):
            walk(div, 1)
    return Extraction("grobid", pages or last, b.secs)


# ---------- choosing a backend ----------

BACKENDS: dict[str, Callable[[Path], Extraction | None]] = {
    "grobid": extract_grobid,
    "marker": extract_marker,
    "pymupdf4llm": extract_pymupdf4llm,
    "pypdf": extract_pypdf,
}


def backend_order(override: str | list[str] | None = None) -> list[str]:
    raw = override if override is not None else os.environ.get("ATELIER_PDF_BACKENDS") or _setting("pdf_backends")
    names = [x.strip().lower() for x in (raw.split(",") if isinstance(raw, str) else raw) if x and x.strip()]
    names = [n for n in names if n in BACKENDS] or list(DEFAULT_ORDER)
    if "pypdf" not in names:
        names.append("pypdf")
    return names


def available() -> dict[str, str]:
    """Which backends would run right now, with a short reason for the ones that won't."""
    import importlib.util as iu

    out = {"pypdf": "ready"}
    out["grobid"] = f"ready ({grobid_url()})" if grobid_url() else "off (set ATELIER_GROBID_URL or grobid_url)"
    out["marker"] = "ready" if iu.find_spec("marker") else "not installed"
    out["pymupdf4llm"] = "ready" if iu.find_spec("pymupdf4llm") else "not installed"
    return out


def extract(path: Path, backends: str | list[str] | None = None, *, min_chars: int = 200,
            fns: dict[str, Callable[[Path], Extraction | None]] | None = None) -> Extraction:
    """First backend that returns real text wins; the reasons others were skipped go in .notes."""
    fns = fns or BACKENDS
    notes: list[str] = []
    best: Extraction | None = None
    for name in backend_order(backends):
        fn = fns.get(name)
        if fn is None:
            continue
        try:
            ex = fn(Path(path))
        except Exception as e:  # noqa: BLE001 - any backend failure falls through to the next one
            notes.append(f"{name}: {str(e)[:160] or type(e).__name__}")
            continue
        if ex is None:
            continue
        if ex.chars() >= min_chars:
            ex.notes = notes + ex.notes
            return ex
        notes.append(f"{name}: only {ex.chars()} characters")
        if best is None or ex.chars() > best.chars():
            best = ex
    best = best or Extraction("none", 0, [])
    best.notes = notes + best.notes
    return best


# ---------- chunking ----------

def _units(sec: Section, size: int) -> list[tuple[int, str, bool]]:
    """(page, text, joins_previous) pieces no longer than size; math blocks stay whole."""
    out: list[tuple[int, str, bool]] = []
    for p in sec.paras:
        t = p.text.strip() if p.kind == "math" else _ws(p.text)
        if p.kind == "math" or len(t) <= size:
            out.append((p.page, t, False))
            continue
        first = True
        for s in _SENT.split(t):
            while len(s) > size:
                cut = s.rfind(" ", size // 2, size)
                cut = cut if cut > 0 else size
                out.append((p.page, s[:cut].strip(), not first))
                s, first = s[cut:].strip(), False
            if s:
                out.append((p.page, s, not first))
                first = False
    return out


def section_label(path: list[str], cap: int = 160) -> str:
    lab = " › ".join(path[-3:])
    return lab if len(lab) <= cap else "…" + lab[-cap:]


def chunk(ex: Extraction, size: int = SIZE, overlap: int = OVERLAP, min_len: int = MIN_LEN) -> list[Chunk]:
    out: list[Chunk] = []
    carry: list[tuple[int, str, bool]] = []
    secs = ex.sections
    for si, sec in enumerate(secs):
        units = carry + _units(sec, size)
        carry = []
        body = sum(len(u[1]) for u in units)
        if body < 120 and si + 1 < len(secs):
            lab = section_label(sec.path)
            carry = [(u[0], (f"{lab}: {u[1]}" if i == 0 and lab else u[1]), u[2]) for i, u in enumerate(units)]
            continue
        lab = section_label(sec.path)
        i, n = 0, len(units)
        while i < n:
            j, ln = i, 0
            while j < n and (j == i or ln + len(units[j][1]) + 1 <= size):
                ln += len(units[j][1]) + 1
                j += 1
            txt = ""
            for k in range(i, j):
                u = units[k]
                txt = u[1] if not txt else txt + (" " if u[2] else "\n") + u[1]
            if len(txt) >= min_len or (not out and j >= n):
                out.append(Chunk(f"{lab}\n{txt}" if lab else txt, units[i][0], units[j - 1][0], lab))
            if j >= n:
                break
            k, back = j, 0
            while k - 1 > i and back + len(units[k - 1][1]) <= overlap:
                k -= 1
                back += len(units[k][1])
            i = k
    return out


# ---------- writing to the library ----------

def ensure_schema(conn: sqlite3.Connection) -> None:
    """Side tables for section labels and extraction state (no executescript: it would commit the caller's work)."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'chunks_sections_ad'").fetchone() is None:
        for stmt in SCHEMA:
            conn.execute(stmt)


def _has(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone() is not None


def write_chunks(conn: sqlite3.Connection, paper_id: int, chunks: list[Chunk], backend: str, pages: int = 0,
                 sections: int = 0) -> int:
    """Replace a paper's chunks. Delete triggers clear FTS, embeddings and concept links; insert triggers refill FTS."""
    import rag_engine

    ensure_schema(conn)
    conn.execute("DELETE FROM paper_chunks WHERE paper_id = ?", (paper_id,))
    for i, c in enumerate(chunks):
        cur = conn.execute(
            "INSERT INTO paper_chunks (paper_id, page_number, chunk_index, text, vec) VALUES (?, ?, ?, ?, ?)",
            (paper_id, max(1, c.page), i, c.text, rag_engine.embed_text(c.text).tobytes()),
        )
        conn.execute("INSERT OR REPLACE INTO chunk_sections (chunk_id, section, page_end, backend) VALUES (?, ?, ?, ?)",
                     (cur.lastrowid, c.section, max(1, c.page_end), backend))
    if _has(conn, "semantic_state"):
        conn.execute("DELETE FROM semantic_state WHERE paper_id = ?", (paper_id,))
    conn.execute(
        "INSERT OR REPLACE INTO extract_state (paper_id, backend, ver, chunks, pages, sections, extracted_at) "
        "VALUES (?, ?, ?, ?, ?, ?, datetime('now'))",
        (paper_id, backend, EXTRACT_VER, len(chunks), pages, sections),
    )
    return len(chunks)


def index_paper(conn: sqlite3.Connection, paper_id: int, *, backends: str | list[str] | None = None,
                keep_on_empty: bool = False, embed: bool = True,
                fns: dict[str, Callable[[Path], Extraction | None]] | None = None) -> dict[str, Any]:
    """Extract a paper's local PDF into section-aware chunks.

    Returns {chunks, body, backend, pages, sections, before, notes, why}. When the PDF has no text the old
    chunks stay if keep_on_empty, otherwise title + abstract are indexed like the original indexer did.
    """
    import db
    import rag_engine

    paper = db.get_paper(conn, paper_id)
    before = conn.execute("SELECT COUNT(*) FROM paper_chunks WHERE paper_id = ?", (paper_id,)).fetchone()[0]
    res: dict[str, Any] = {"id": paper_id, "chunks": 0, "body": False, "backend": "", "pages": 0, "sections": 0,
                           "before": before, "notes": [], "why": ""}
    if not paper or not paper.get("pdf_downloaded") or not paper.get("local_pdf_path"):
        res["why"] = "no local PDF"
        return res
    pdf = db.ROOT_DIR / paper["local_pdf_path"]
    if not pdf.is_file():
        res["why"] = f"file missing: {paper['local_pdf_path']}"
        return res
    ex = extract(pdf, backends, fns=fns)
    chunks = chunk(ex)
    try:  # r2-library: drop contents, front matter, author lists, references and index pages
        import atelier_honest

        chunks = atelier_honest.keep_chunks(chunks)
    except Exception:
        pass
    res.update(backend=ex.backend, pages=ex.pages, sections=len(ex.sections), notes=ex.notes)
    if chunks:
        res["chunks"] = write_chunks(conn, paper_id, chunks, ex.backend, ex.pages, len(ex.sections))
        res["body"] = True
    elif keep_on_empty and before:
        res.update(chunks=before, why="no extractable text; kept the old passages")
        return res
    else:
        res["why"] = "no extractable text (scanned? OCR it first)"
        conn.execute("DELETE FROM paper_chunks WHERE paper_id = ?", (paper_id,))
        if paper.get("abstract"):
            fb = f"{paper['title']}. {paper['abstract']}"
            res["chunks"] = write_chunks(conn, paper_id, [Chunk(fb, 1, 1, "")], "metadata", ex.pages, 0)
    if embed and res["chunks"]:
        rag_engine._auto_embed(conn, "paper", paper_id)
    return res


def fts_check(conn: sqlite3.Connection, repair: bool = True) -> bool:
    """True when chunks_fts matches paper_chunks; rebuilds it when it doesn't and repair is set."""
    try:
        conn.execute("INSERT INTO chunks_fts(chunks_fts, rank) VALUES ('integrity-check', 1)")
        return True
    except sqlite3.DatabaseError:
        if repair:
            conn.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('rebuild')")
            conn.commit()
        return False


def stale_vectors(conn: sqlite3.Connection, model: str) -> int:
    """Paper chunks without a vector for this embedding model (what scripts/embed_library.py would fill)."""
    return conn.execute(
        "SELECT COUNT(*) FROM paper_chunks c WHERE NOT EXISTS (SELECT 1 FROM chunk_embeddings e "
        "WHERE e.kind = 'paper' AND e.model = ? AND e.chunk_id = c.id)", (model,)).fetchone()[0]
