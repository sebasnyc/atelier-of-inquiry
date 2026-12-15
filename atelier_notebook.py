"""Public research notebook: only notes you mark public go into site/notebook.html (a reading log) at static build.

Mark a vault note public with front matter `public: true` or a line containing `#public`.
Mark a margin-note block on a work public by putting `#public` anywhere in that block.
Lines containing `#private` are always dropped. Nothing else (ratings, reading status, other notes) is exported.
"""

from __future__ import annotations

import datetime as dt
import html
import re
import sqlite3
from pathlib import Path
from typing import Any

PUBLIC = re.compile(r"(?:^|\s)#public\b", re.I)
_FM = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.S)


def is_public(content: str) -> bool:
    m = _FM.match(content or "")
    if m and re.search(r"^\s*public\s*:\s*(true|yes|1)\s*$", m.group(1), re.I | re.M):
        return True
    return bool(PUBLIC.search(content or ""))


def scrub(text: str) -> str:
    t = _FM.sub("", text or "", count=1)
    t = "\n".join(ln for ln in t.splitlines() if not re.search(r"#private\b", ln, re.I))
    t = re.sub(r"(?:^|\s)#public\b", "", t, flags=re.I)
    return t.strip()


def _vault_entries(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    out = []
    try:
        rows = conn.execute("SELECT source_path, rel_path, title, updated_at FROM vault_docs ORDER BY updated_at DESC").fetchall()
    except sqlite3.Error:
        return out
    for r in rows:
        p = Path(r["source_path"])
        try:
            content = p.read_text(encoding="utf-8")
        except OSError:
            continue
        if not is_public(content):
            continue
        body = scrub(content)
        body = re.sub(r"^#\s+.+\n?", "", body, count=1).strip()
        out.append({"kind": "note", "title": r["title"], "date": (r["updated_at"] or "")[:10], "body": body})
    return out


def _paper_entries(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    out = []
    for r in conn.execute("SELECT id, title, authors_display, year, abs_url, notes, updated_at FROM papers WHERE notes LIKE '%#public%'"):
        for blk in re.split(r"\n\s*\n", r["notes"] or ""):
            if not PUBLIC.search(blk):
                continue
            pg = re.search(r"\(p\.?\s*(\d+)\)", blk)
            out.append({"kind": "annotation", "title": r["title"], "work": r["title"], "authors": r["authors_display"] or "",
                        "year": r["year"], "url": r["abs_url"] or "", "page": int(pg.group(1)) if pg else None,
                        "date": (r["updated_at"] or "")[:10], "body": scrub(blk)})
    return out


def collect(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    items = [e for e in _vault_entries(conn) + _paper_entries(conn) if e["body"]]
    return sorted(items, key=lambda e: e.get("date") or "", reverse=True)


def md_html(md: str) -> str:
    """Tiny markdown: headings, bullets, quotes, bold/italic, inline code, links (http/https only). Everything escaped."""
    out, para, inlist = [], [], False

    def inline(s: str) -> str:
        s = html.escape(s)
        s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
        s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
        s = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", s)
        s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2" rel="noopener">\1</a>', s)
        return s

    def flush() -> None:
        nonlocal para
        if para:
            out.append("<p>" + inline(" ".join(para)) + "</p>")
            para = []

    for ln in (md or "").splitlines():
        s = ln.strip()
        if not s:
            flush()
            if inlist:
                out.append("</ul>")
                inlist = False
            continue
        h = re.match(r"^(#{1,4})\s+(.*)$", s)
        if h:
            flush()
            lvl = min(6, len(h.group(1)) + 2)
            out.append(f"<h{lvl}>{inline(h.group(2))}</h{lvl}>")
        elif re.match(r"^[-*]\s+", s):
            flush()
            if not inlist:
                out.append("<ul>")
                inlist = True
            out.append("<li>" + inline(re.sub(r"^[-*]\s+(\[[ x]\]\s*)?", "", s)) + "</li>")
        elif s.startswith(">"):
            flush()
            out.append("<blockquote>" + inline(s.lstrip("> ")) + "</blockquote>")
        else:
            para.append(s)
    flush()
    if inlist:
        out.append("</ul>")
    return "\n".join(out)


def render(entries: list[dict[str, Any]], title: str = "Reading log", built: str = "") -> str:
    built = built or dt.date.today().isoformat()
    cards = []
    for e in entries:
        meta = []
        if e["kind"] == "annotation":
            meta.append(html.escape(e.get("authors") or "")[:120])
            if e.get("year"):
                meta.append(str(e["year"]))
            if e.get("page"):
                meta.append(f"p. {e['page']}")
        if e.get("date"):
            meta.append(html.escape(e["date"]))
        head = html.escape(e["title"])
        if e.get("url", "").startswith(("http://", "https://")):
            head = f'<a href="{html.escape(e["url"])}" rel="noopener">{head}</a>'
        cards.append(f'<article class="{e["kind"]}"><h2>{head}</h2><div class="meta">{" · ".join(m for m in meta if m)}</div>'
                     f'{md_html(e["body"])}</article>')
    body = "\n".join(cards) or "<p class='empty'>Nothing published yet.</p>"
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)} · Atelier of Inquiry</title>
<style>
body{{margin:0;background:#14111a;color:#e9e3d6;font:16px/1.6 Georgia,'Iowan Old Style',serif}}
main{{max-width:760px;margin:0 auto;padding:40px 20px}} h1{{color:#c9a45c;font-weight:400;letter-spacing:.04em}}
article{{border-top:1px solid #3a3145;padding:22px 0}} article h2{{font-size:20px;margin:0 0 4px;font-weight:500}}
a{{color:#e8cf8f}} .meta{{color:#9b92a8;font-size:13px;margin-bottom:10px}} blockquote{{border-left:3px solid #c9a45c;margin:8px 0;padding:2px 12px;color:#d8cfbf}}
code{{background:#241e2c;padding:1px 4px;border-radius:3px}} .annotation h2::before{{content:"Annotation · ";color:#9b92a8;font-size:14px}}
footer{{color:#776f84;font-size:12px;margin-top:30px}}
</style></head><body><main>
<h1>{html.escape(title)}</h1>
<p class="meta">Notes and annotations from my research library, published by choice. Built {html.escape(built)}. <a href="./index.html">Back to the library</a></p>
{body}
<footer>{len(entries)} entr{'y' if len(entries) == 1 else 'ies'}.</footer>
</main></body></html>
"""


def write_site(conn: sqlite3.Connection, site_dir: Path) -> int:
    entries = collect(conn)
    Path(site_dir).mkdir(parents=True, exist_ok=True)
    (Path(site_dir) / "notebook.html").write_text(render(entries), encoding="utf-8")
    return len(entries)
