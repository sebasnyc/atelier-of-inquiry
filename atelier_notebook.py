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
            meta.append(html.escape((e.get("authors") or "")[:120]))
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
<meta name="theme-color" content="#0b0714">
<link rel="manifest" href="./manifest.json">
<link rel="icon" type="image/png" href="./art/icon-192.png">
<link rel="apple-touch-icon" href="./art/icon-192.png">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Azeret+Mono:wght@400;500&family=Fraunces:ital,opsz,SOFT,WONK,wght@0,9..144,30..100,0..1,400..700;1,9..144,30..100,0..1,400..600&family=Hanken+Grotesk:wght@400;500;600&family=Kaisei+Tokumin:wght@400;500;700&family=Literata:ital,opsz,wght@0,7..72,400;0,7..72,500;1,7..72,400&display=swap" rel="stylesheet">
<link rel="stylesheet" href="./atelier_theme.css">
<title>{html.escape(title)} · Atelier of Inquiry</title>
<style>
body{{margin:0;background:var(--ground);color:var(--ink);font:16.5px/1.72 var(--font-body);-webkit-font-smoothing:antialiased}}
.nb-wrap{{position:relative;z-index:1;max-width:820px;margin:34px auto 64px;padding:0 20px}}
.nb-folio{{background:var(--surface);border:1px solid var(--gold-line);border-radius:var(--r-folio);overflow:hidden;box-shadow:var(--shadow)}}
.nb-hero{{position:relative;height:156px;background:url("./art/ferro_vangogh_ukiyoe.jpg") center 46%/cover no-repeat;border-bottom:1.5px solid var(--gold);display:flex;align-items:flex-end;padding:20px 28px}}
.nb-hero::after{{content:"";position:absolute;inset:0;background:linear-gradient(180deg,rgba(11,7,20,.14) 0%,rgba(21,15,36,.88) 100%)}}
body.ivory-theme .nb-hero::after{{background:linear-gradient(180deg,rgba(242,236,223,.12) 0%,rgba(250,246,238,.90) 100%)}}
.nb-hero-in{{position:relative;z-index:2;display:flex;align-items:center;gap:14px;width:100%}}
.nb-crest{{width:44px;height:44px;border-radius:10px 3px 10px 3px;border:1px solid var(--gold);object-fit:cover}}
.nb-hero h1{{margin:0;font-family:var(--font-display);font-weight:400;font-style:italic;font-size:38px;line-height:1.02;color:var(--ink)}}
.nb-hero-k{{position:absolute;right:20px;top:16px;z-index:2}}
.nb-nav{{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:12px 28px;border-bottom:1px solid var(--rule);font-family:var(--font-ui);font-size:13px;background:var(--surface-solid)}}
.nb-nav a{{color:var(--ink-soft);text-decoration:none;border-bottom:1px solid transparent;padding-bottom:2px}}
.nb-nav a:hover{{color:var(--gold);border-color:var(--gold)}}
.nb-nav button{{all:unset;cursor:pointer;font-family:var(--font-mono);font-size:11px;color:var(--gold);border:1px solid var(--gold-line);padding:4px 10px;border-radius:var(--r-btn)}}
.nb-body{{padding:18px 30px 28px}}
.nb-intro{{color:var(--ink-dim);font-family:var(--font-ui);font-size:13px;margin:4px 0 18px}}
article{{border-top:1px solid var(--rule);padding:24px 0}}
article:first-of-type{{border-top:1px solid var(--gold-line)}}
article h2{{font-family:var(--font-display);font-size:26px;font-weight:400;margin:0 0 6px;line-height:1.15;color:var(--ink)}}
article h2 a{{color:var(--ink);text-decoration:none;border-bottom:1px solid var(--gold-line)}}
article h2 a:hover{{color:var(--gold)}}
.meta{{color:var(--gold);font-family:var(--font-mono);font-size:11px;letter-spacing:.04em;margin-bottom:12px}}
blockquote{{border-left:2.5px solid var(--gold);margin:12px 0;padding:4px 16px;color:var(--ink-soft);font-style:italic;background:var(--gold-soft);border-radius:0 6px 6px 0}}
code{{font-family:var(--font-mono);font-size:.86em;background:var(--surface-lift);padding:2px 6px;border-radius:4px;border:1px solid var(--rule)}}
.annotation h2::before{{content:"✦ Annotation · ";color:var(--violet);font-family:var(--font-mono);font-size:12px;vertical-align:middle}}
.empty{{color:var(--ink-dim);font-style:italic;padding:24px 0}}
footer{{color:var(--ink-dim);font-family:var(--font-mono);font-size:11px;padding:16px 30px;border-top:1px solid var(--rule);display:flex;justify-content:space-between;align-items:center}}
</style></head>
<body class="atelier-textured">
<div class="nb-wrap"><div class="nb-folio">
  <header class="nb-hero">
    <div class="nb-hero-in">
      <img class="nb-crest" src="./art/icon-192.png" alt="Atelier Owl">
      <h1>{html.escape(title)}</h1>
    </div>
    <span class="atelier-tanzaku nb-hero-k">手帖</span>
  </header>
  <nav class="nb-nav">
    <div style="display:flex;gap:18px;align-items:center">
      <a href="./index.html#portfolio">Portfolio</a>
      <a href="./index.html#archive">Archive</a>
      <a href="./index.html#graph">3D Nebula</a>
      <a href="./notebook.html" style="color:var(--gold);font-weight:600">Notebook ✦</a>
    </div>
    <button type="button" id="nbThemeBtn" title="Cycle Starry Impasto · Gesso Linen · Wheatfield Dusk">Theme</button>
  </nav>
  <div class="nb-body">
    <p class="nb-intro">Selected notes and annotations from the research library, published by choice. Built {html.escape(built)}.</p>
    {body}
  </div>
  <footer><span>{len(entries)} entr{'y' if len(entries) == 1 else 'ies'} · Atelier of Inquiry</span><span>Starry Impasto Monograph</span></footer>
</div></div>
<script src="./atelier_theme.js"></script>
<script>
  const b = document.getElementById("nbThemeBtn");
  const sync = () => {{ if (b && window.AtelierTheme) b.textContent = "✦ " + window.AtelierTheme.LABELS[window.AtelierTheme.readTheme()]; }};
  if (b) b.onclick = () => {{ window.AtelierTheme && window.AtelierTheme.cycleTheme(); sync(); }};
  window.addEventListener("atelier:theme", sync);
  sync();
</script>
</body></html>
"""


def write_site(conn: sqlite3.Connection, site_dir: Path) -> int:
    entries = collect(conn)
    Path(site_dir).mkdir(parents=True, exist_ok=True)
    (Path(site_dir) / "notebook.html").write_text(render(entries), encoding="utf-8")
    return len(entries)
