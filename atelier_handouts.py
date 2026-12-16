"""Scanned handouts: OCR a photo or scanned PDF into a course note in the vault (indexed like any note).

OCR engines, first that works wins: Windows OCR (winrt, via atelier_screen.ocr), RapidOCR (optional), Tesseract
(optional pytesseract + the tesseract program). Nothing is installed; without an engine the call says so plainly.
Scanned PDFs are read through the images embedded in each page (pypdf), which is how scanners save them.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import io
import re
import sqlite3
from pathlib import Path
from typing import Any, Callable

Engine = Callable[[bytes], str]
IMG_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".gif", ".webp"}
MAX_PAGES = 60


def _winrt(data: bytes) -> str:
    import atelier_screen

    return atelier_screen.ocr(data, timeout=30.0)


def _rapid(data: bytes) -> str:
    from rapidocr_onnxruntime import RapidOCR  # type: ignore

    res, _ = RapidOCR()(data)
    return "\n".join(r[1] for r in (res or []))


def _tess(data: bytes) -> str:
    import pytesseract  # type: ignore
    from PIL import Image

    return pytesseract.image_to_string(Image.open(io.BytesIO(data)))


def engines() -> list[tuple[str, Engine]]:
    out: list[tuple[str, Engine]] = []
    try:
        import atelier_screen

        if atelier_screen._winrt():
            out.append(("windows", _winrt))
    except Exception:
        pass
    if importlib.util.find_spec("rapidocr_onnxruntime"):
        out.append(("rapidocr", _rapid))
    if importlib.util.find_spec("pytesseract") and importlib.util.find_spec("PIL"):
        out.append(("tesseract", _tess))
    return out


def status() -> dict[str, Any]:
    e = [n for n, _ in engines()]
    return {"engines": e, "ready": bool(e),
            "hint": "" if e else "No OCR engine here. On Windows, install the 'winrt' Python bindings (winrt-Windows.Media.Ocr), or pip install rapidocr_onnxruntime."}


def pdf_images(data: bytes) -> list[bytes]:
    """The largest embedded image on each page of a scanned PDF."""
    from pypdf import PdfReader

    out = []
    for page in PdfReader(io.BytesIO(data)).pages[:MAX_PAGES]:
        try:
            imgs = list(page.images)
        except Exception:
            imgs = []
        if imgs:
            out.append(max(imgs, key=lambda im: len(im.data)).data)
    return out


def ocr_bytes(data: bytes, name: str = "", engine: Engine | None = None) -> dict[str, Any]:
    """OCR an image or scanned PDF. Returns {text, pages, engine} or {text: '', why}."""
    pages = pdf_images(data) if data[:5] == b"%PDF-" or name.lower().endswith(".pdf") else [data]
    if not pages:
        return {"text": "", "pages": 0, "why": "No scanned page images in that PDF (it may already have text: index it instead)."}
    cands = [("custom", engine)] if engine else engines()
    if not cands:
        return {"text": "", "pages": len(pages), "why": status()["hint"]}
    for ename, fn in cands:
        texts = []
        try:
            for img in pages:
                texts.append((fn(img) or "").strip())
        except Exception:
            continue
        if any(texts):
            return {"text": "\n\n".join(f"<!-- page {i} -->\n{t}" if len(texts) > 1 else t for i, t in enumerate(texts, 1)),
                    "pages": len(pages), "engine": ename}
    return {"text": "", "pages": len(pages), "why": "OCR found no readable text (try a sharper scan)."}


def tidy(text: str) -> str:
    """Join hard-wrapped lines into paragraphs; keep bullets, numbered items and blank lines."""
    out: list[str] = []
    for ln in text.splitlines():
        s = ln.rstrip()
        if not s.strip():
            out.append("")
        elif out and out[-1] and not re.match(r"^\s*([-*•]|\d+[.)]|[a-z][.)]|<!--)", s) and not out[-1].endswith((".", ":", "?", "!")) \
                and not out[-1].startswith("<!--"):
            out[-1] = (out[-1][:-1] if out[-1].endswith("-") else out[-1] + " ") + s.strip()
        else:
            out.append(s.replace("•", "-"))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def _taken(conn: sqlite3.Connection, rel: str) -> bool:
    import jarvis_engine as je

    if (je.VAULT_DIR / rel).exists():
        return True
    try:
        return conn.execute("SELECT 1 FROM vault_docs WHERE lower(rel_path) = lower(?) LIMIT 1", (rel,)).fetchone() is not None
    except sqlite3.Error:
        return False


def _free_name(conn: sqlite3.Connection, folder: str, name: str) -> str:
    """name, or "name (2)", "name (3)" ... whichever isn't a note in folder yet."""
    cand, n = name, 1
    while _taken(conn, f"{folder}/{cand}.md") and n < 500:
        n += 1
        cand = f"{name} ({n})"
    return cand


def save_note(conn: sqlite3.Connection, text: str, *, title: str, course: str = "", source: str = "", engine: str = "") -> dict[str, Any]:
    import jarvis_engine as je

    folder = "Handouts"
    cname = ""
    if course:
        try:
            import atelier_courses

            c = atelier_courses.get(conn, course)
            cname = c["name"] if c else course
        except Exception:
            cname = course
        folder = f"Courses/{re.sub(r'[^A-Za-z0-9 ._-]', '', cname).strip() or 'Course'}/Handouts"
    safe = re.sub(r"[^A-Za-z0-9 ._-]", "", title).strip()[:60] or f"Handout {dt.date.today().isoformat()}"
    safe = _free_name(conn, folder, safe)  # df-study: a second handout with the same title gets "(2)", never overwrites
    head = [f"# {safe}", "", f"- Course: {cname}" if cname else "", f"- Scanned from: {source}" if source else "",
            f"- OCR: {engine}, {dt.date.today().isoformat()} (check numbers and symbols against the paper)", "", ""]
    note = je.save_vault_note(conn, f"{folder}/{safe}.md", "\n".join(x for x in head if x is not None) + tidy(text) + "\n")
    conn.commit()
    return {"rel_path": note.get("rel_path"), "title": safe, "chars": len(text)}


def import_handout(conn: sqlite3.Connection, data: bytes, *, name: str = "", title: str = "", course: str = "",
                   engine: Engine | None = None) -> dict[str, Any]:
    res = ocr_bytes(data, name, engine)
    if not res.get("text"):
        return {"ok": False, **res}
    saved = save_note(conn, res["text"], title=title or Path(name).stem or "Handout", course=course, source=name, engine=res.get("engine", ""))
    return {"ok": True, "pages": res["pages"], "engine": res.get("engine"), **saved}


def import_path(conn: sqlite3.Connection, path: str | Path, **kw: Any) -> dict[str, Any]:
    p = Path(path)
    if not p.is_file() or (p.suffix.lower() not in IMG_EXT and p.suffix.lower() != ".pdf"):
        return {"ok": False, "why": "Give an image (png/jpg) or a scanned PDF."}
    return import_handout(conn, p.read_bytes(), name=p.name, **kw)
