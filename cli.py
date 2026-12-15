"""Command-line interface for the Local AI & RAG research paper database."""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import db


def cmd_list(args: argparse.Namespace) -> int:
    with db.get_connection() as conn:
        papers = db.query_papers(
            conn,
            q=args.q or "",
            domain=args.domain or "",
            subtopic=args.subtopic or "",
            year=args.year,
            status=args.status or "",
            tag=args.tag or "",
            has_pdf=True if args.pdf_only else None,
            sort=args.sort,
        )
    if not papers:
        print("No matching papers found.")
        return 0
    for p in papers:
        pdf_flag = "[PDF]" if p["pdf_downloaded"] else "[   ]"
        cites = f"cites:{p['cited_by_count']}" if p.get("cited_by_count") is not None else ""
        print(
            f"#{p['id']:>2} {pdf_flag} ({p.get('year') or '----'}) "
            f"[{p['domain']} | {p['subtopic']}] {p['title']}"
        )
        meta_parts = [p["arxiv_id"] or p.get("doi") or "no-id", p["reading_status"]]
        if cites:
            meta_parts.append(cites)
        if p["tags"]:
            meta_parts.append("tags:" + ",".join(p["tags"]))
        print(f"     {' · '.join(meta_parts)}")
    print(f"\nTotal: {len(papers)} paper(s)")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    with db.get_connection() as conn:
        p = db.get_paper(conn, args.id)
    if not p:
        print(f"Paper #{args.id} not found.", file=sys.stderr)
        return 1
    print(f"Title:      {p['title']}")
    print(f"ID:         #{p['id']}  |  arXiv: {p['arxiv_id'] or '-'}  |  DOI: {p['doi'] or '-'}")
    print(f"Authors:    {p['authors_display']}")
    print(f"Published:  {p['published_date']} ({p['year']})")
    print(f"Domain:     {p['domain']} / {p['subtopic']}")
    print(f"Citations:  {p['cited_by_count'] if p.get('cited_by_count') is not None else 'N/A'}")
    print(f"Status:     {p['reading_status']}  |  Rating: {p['rating'] or '-'}")
    print(f"Tags:       {', '.join(p['tags']) if p['tags'] else '-'}")
    print(f"arXiv URL:  {p['abs_url']}")
    print(f"PDF URL:    {p['pdf_url']}")
    print(f"Local PDF:  {p['local_pdf_path'] or 'Not downloaded'}")
    if p["key_takeaway"]:
        print(f"\nKey Takeaway:\n  {p['key_takeaway']}")
    print(f"\nAbstract:\n  {p['abstract']}")
    if p["notes"]:
        print(f"\nNotes:\n  {p['notes']}")
    return 0


def cmd_update(args: argparse.Namespace) -> int:
    with db.get_connection() as conn:
        updated = db.update_paper_user_fields(
            conn,
            args.id,
            reading_status=getattr(args, "status", None),
            rating=getattr(args, "rating", ...),
            notes=getattr(args, "notes", None),
            tags=getattr(args, "tags", None),
        )
    if not updated:
        print(f"Paper #{args.id} not found.", file=sys.stderr)
        return 1
    print(f"Updated paper #{updated['id']}: {updated['title']}")
    return 0


def cmd_stats(_args: argparse.Namespace) -> int:
    with db.get_connection() as conn:
        s = db.get_stats(conn)
    print(f"Total papers:    {s['total_papers']}")
    print(f"PDFs downloaded: {s['pdfs_downloaded']}")
    print("\nBy Domain:")
    for row in s["by_domain"]:
        print(f"  {row['domain']}: {row['count']}")
    print("\nBy Subtopic:")
    for row in s["by_subtopic"]:
        print(f"  {row['subtopic'] or '(none)'}: {row['count']}")
    print("\nBy Year:")
    for row in s["by_year"]:
        print(f"  {row['year']}: {row['count']}")
    print("\nBy Reading Status:")
    for row in s["by_status"]:
        print(f"  {row['reading_status']}: {row['count']}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    with db.get_connection() as conn:
        papers = db.query_papers(
            conn,
            q=args.q or "",
            domain=args.domain or "",
            subtopic=args.subtopic or "",
            year=args.year,
            status=args.status or "",
            tag=args.tag or "",
        )
    if args.format == "bibtex":
        out = db.to_bibtex(papers)
    elif args.format == "csv":
        out = db.to_csv(papers)
    else:
        out = json.dumps(papers, indent=2, ensure_ascii=False)

    if args.output:
        Path(args.output).write_text(out, encoding="utf-8")
        print(f"Exported {len(papers)} paper(s) to {args.output}")
    else:
        print(out)
    return 0


def cmd_add_arxiv(args: argparse.Namespace) -> int:
    arxiv_id = re.sub(r"v\d+$", "", args.arxiv_id.strip())
    api_url = f"https://export.arxiv.org/api/query?id_list={arxiv_id}"
    req = urllib.request.Request(api_url, headers={"User-Agent": "LocalAIRAGPaperDB/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        root = ET.fromstring(resp.read())

    ns = {"atom": "http://www.w3.org/2005/Atom"}
    entry = root.find("atom:entry", ns)
    if entry is None:
        print(f"No arXiv entry found for {arxiv_id}", file=sys.stderr)
        return 1

    title = " ".join((entry.findtext("atom:title", "", ns) or "").split())
    summary = " ".join((entry.findtext("atom:summary", "", ns) or "").split())
    published = (entry.findtext("atom:published", "", ns) or "")[:10]
    authors = [
        a.findtext("atom:name", "", ns)
        for a in entry.findall("atom:author", ns)
        if a.findtext("atom:name", "", ns)
    ]
    cat_el = entry.find("{http://arxiv.org/schemas/atom}primary_category")
    primary_cat = cat_el.attrib.get("term", "") if cat_el is not None else ""
    pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"
    local_pdf_path = ""
    pdf_downloaded = False
    pdf_size = None

    if not args.no_pdf:
        db.PAPERS_DIR.mkdir(parents=True, exist_ok=True)
        safe_name = arxiv_id.replace("/", "_") + ".pdf"
        out_pdf = db.PAPERS_DIR / safe_name
        pdf_req = urllib.request.Request(pdf_url, headers={"User-Agent": "LocalAIRAGPaperDB/1.0"})
        with urllib.request.urlopen(pdf_req, timeout=60) as pdf_resp:
            data = pdf_resp.read()
        if data[:5] == b"%PDF-":
            out_pdf.write_bytes(data)
            local_pdf_path = f"papers/{safe_name}"
            pdf_downloaded = True
            pdf_size = len(data)

    record = {
        "arxiv_id": arxiv_id,
        "title": title,
        "authors": authors,
        "published_date": published,
        "primary_category": primary_cat,
        "domain": args.domain or _infer(primary_cat, title, summary)[0],
        "subtopic": args.subtopic,
        "abstract": summary,
        "key_takeaway": args.takeaway or "",
        "abs_url": f"https://arxiv.org/abs/{arxiv_id}",
        "pdf_url": pdf_url,
        "local_pdf_path": local_pdf_path,
        "pdf_downloaded": pdf_downloaded,
        "pdf_size_bytes": pdf_size,
        "tags": args.tags or [],
    }
    with db.get_connection() as conn:
        pid = db.upsert_paper(conn, record)
        conn.commit()
    print(f"Added/updated paper #{pid}: {title} (PDF downloaded: {pdf_downloaded})")
    return 0


def _infer(cat: str, title: str, summary: str) -> tuple[str, str]:
    import atelier_scheduler

    return atelier_scheduler.infer_domain(cat, title, summary)


def cmd_ask(args: argparse.Namespace) -> int:
    import atelier_companion

    with db.get_connection() as conn:
        for kind, val in atelier_companion.stream_turn(conn, args.session, " ".join(args.message)):
            if kind == "token":
                print(val.get("delta", ""), end="", flush=True)
            elif kind == "tool" and val.get("status") == "done":
                print(f"\n  [{val.get('name')}: {val.get('summary')}]", file=sys.stderr)
            elif kind == "done":
                print()
                for pa in val.get("pending_actions") or []:
                    print(f"  (awaiting confirmation: {pa.get('label')})", file=sys.stderr)
    return 0


def cmd_calc(args: argparse.Namespace) -> int:
    import atelier_tools

    try:
        print(atelier_tools.calc(" ".join(args.expr)))
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_remind(args: argparse.Namespace) -> int:
    import atelier_scheduler as sc

    p = sc.parse_when(" ".join(args.text))
    with db.get_connection() as conn:
        r = sc.add_reminder(conn, p["text"], p["due"], p["repeat"])
    print(f"#{r['mem_id']} {r['text']}" + (f" — {r['when']}" if r["when"] else " (no time; kept on the list)"))
    return 0


def cmd_schedule(_args: argparse.Namespace) -> int:
    import atelier_scheduler as sc

    with db.get_connection() as conn:
        snap = sc.snapshot(conn)
    print(json.dumps(snap, indent=2, ensure_ascii=False, default=str))
    return 0


def cmd_arxiv_check(args: argparse.Namespace) -> int:
    import atelier_scheduler as sc

    with db.get_connection() as conn:
        if args.add:
            print("watching:", sc.add_watch(conn, args.add)["query"])
        res = sc.run_watches(conn)
        for h in sc.hits(conn, "new", 25):
            print(f"arXiv:{h['arxiv_id']}  [{h['category']}] {h['published']}  {h['title']}")
    print(f"{res['new']} new" + (f"; errors: {res['errors']}" if res["errors"] else ""))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local AI & RAG Paper Database CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("list", "search"):
        p = sub.add_parser(name, help="List or search papers")
        p.add_argument("q", nargs="?", default="", help="Full-text search query")
        p.add_argument("--domain", help="Filter by domain (Local AI, RAG, Local AI & RAG)")
        p.add_argument("--subtopic", help="Filter by subtopic")
        p.add_argument("--year", type=int, help="Filter by publication year")
        p.add_argument("--status", choices=["unread", "reading", "read", "favorite"])
        p.add_argument("--tag", help="Filter by tag")
        p.add_argument("--pdf-only", action="store_true", help="Only papers with local PDF")
        p.add_argument(
            "--sort",
            default="year_desc",
            choices=["year_desc", "year_asc", "citations_desc", "title_asc", "relevance"],
        )
        p.set_defaults(func=cmd_list)

    p_show = sub.add_parser("show", help="Show full paper details")
    p_show.add_argument("id", type=int, help="Paper ID")
    p_show.set_defaults(func=cmd_show)

    p_status = sub.add_parser("status", help="Set reading status")
    p_status.add_argument("id", type=int)
    p_status.add_argument("status", choices=["unread", "reading", "read", "favorite"])
    p_status.set_defaults(func=cmd_update)

    p_rate = sub.add_parser("rate", help="Rate a paper 1-5")
    p_rate.add_argument("id", type=int)
    p_rate.add_argument("rating", type=int, choices=[1, 2, 3, 4, 5])
    p_rate.set_defaults(func=cmd_update)

    p_note = sub.add_parser("note", help="Set personal notes on a paper")
    p_note.add_argument("id", type=int)
    p_note.add_argument("notes")
    p_note.set_defaults(func=cmd_update)

    p_tags = sub.add_parser("tags", help="Replace tags on a paper")
    p_tags.add_argument("id", type=int)
    p_tags.add_argument("tags", nargs="+")
    p_tags.set_defaults(func=cmd_update)

    p_stats = sub.add_parser("stats", help="Show database statistics")
    p_stats.set_defaults(func=cmd_stats)

    p_exp = sub.add_parser("export", help="Export papers to bibtex, csv, or json")
    p_exp.add_argument("--format", choices=["bibtex", "csv", "json"], default="bibtex")
    p_exp.add_argument("--output", help="Output file path")
    p_exp.add_argument("--q", default="")
    p_exp.add_argument("--domain", default="")
    p_exp.add_argument("--subtopic", default="")
    p_exp.add_argument("--year", type=int)
    p_exp.add_argument("--status", default="")
    p_exp.add_argument("--tag", default="")
    p_exp.set_defaults(func=cmd_export)

    p_add = sub.add_parser("add-arxiv", help="Fetch and add a paper from arXiv by ID")
    p_add.add_argument("arxiv_id", help="arXiv ID (e.g. 2404.16130)")
    p_add.add_argument("--domain", default="", help="Library domain (default: inferred from the arXiv category)")
    p_add.add_argument("--subtopic", default="")
    p_add.add_argument("--takeaway", default="")
    p_add.add_argument("--tags", nargs="*", default=[])
    p_add.add_argument("--no-pdf", action="store_true", help="Skip downloading PDF")
    p_add.set_defaults(func=cmd_add_arxiv)

    p_ask = sub.add_parser("ask", help="Talk to A.T.E.L.I.E.R. (skills + tool-calling brain)")
    p_ask.add_argument("message", nargs="+")
    p_ask.add_argument("--session", type=int, default=None)
    p_ask.set_defaults(func=cmd_ask)

    p_calc = sub.add_parser("calc", help="Safe calculator with plasma helpers, e.g. 'debye_length(1e19, 10)'")
    p_calc.add_argument("expr", nargs="+")
    p_calc.set_defaults(func=cmd_calc)

    p_rem = sub.add_parser("remind", help="Add a reminder, e.g. 'call lab at 5pm' or 'standup every monday 9am'")
    p_rem.add_argument("text", nargs="+")
    p_rem.set_defaults(func=cmd_remind)

    p_sched = sub.add_parser("schedule", help="Show timers, scheduled reminders and daily jobs")
    p_sched.set_defaults(func=cmd_schedule)

    p_ax = sub.add_parser("arxiv-check", help="Run the arXiv watch queries now and list new papers")
    p_ax.add_argument("--add", default="", help="Add a watch query first")
    p_ax.set_defaults(func=cmd_arxiv_check)

    return parser


def main() -> int:
    db.init_db()
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
