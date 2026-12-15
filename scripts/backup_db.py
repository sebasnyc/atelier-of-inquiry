"""Back up, list or restore the Atelier library database (papers_db.sqlite)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import atelier_backup as ab  # noqa: E402
import db  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dest", default="", help="backup folder (default: settings backup_dir, else <data>/backups)")
    ap.add_argument("--keep", type=int, default=ab.KEEP, help="automatic backups to keep (default 14)")
    ap.add_argument("--db", default="", help="database to back up / restore into (default: the app's)")
    ap.add_argument("--list", action="store_true", help="list backups, newest first")
    ap.add_argument("--restore", metavar="PATH", default="", help="restore this backup over the live database")
    ap.add_argument("--yes", action="store_true", help="skip the restore confirmation prompt")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    dest = a.dest or None
    target = Path(a.db) if a.db else db.DB_PATH

    if a.list:
        bs = ab.list_backups(dest)
        if a.json:
            print(json.dumps({"dir": str(ab.backup_dir(dest)), "backups": bs}, indent=2))
            return 0
        print(f"{ab.backup_dir(dest)}  ({len(bs)} backups)")
        for b in bs:
            print(f"  {b['name']:44} {b['bytes'] / 1048576:8.1f} MB  {b['created']}  {b['kind']}")
        return 0

    if a.restore:
        p = Path(a.restore)
        if not p.is_file():
            cand = ab.backup_dir(dest) / a.restore
            p = cand if cand.is_file() else p
        if not p.is_file():
            print(f"no such backup: {a.restore}", file=sys.stderr)
            return 2
        print(f"Restore {p}\n   over {target}\nClose Atelier first. A safety backup of the current database is taken before anything is overwritten.")
        if not a.yes:
            try:
                ans = input("Type RESTORE to continue: ").strip()
            except EOFError:
                ans = ""
            if ans != "RESTORE":
                print("cancelled")
                return 1
        r = ab.restore(p, target=target, safety_dir=dest)
        print(json.dumps(r, indent=2) if a.json else
              f"restored {r['papers']} papers / {r['paper_chunks']} chunks · quick_check {r['quick_check']}\nsafety backup: {r['safety_backup']}")
        return 0 if r["ok"] else 1

    r = ab.backup(dest, keep=a.keep, src=target)
    if a.json:
        print(json.dumps(r, indent=2))
    else:
        print(f"{r['path']}\n{r['bytes'] / 1048576:.1f} MB · {r.get('papers', '?')} papers · {r.get('paper_chunks', '?')} chunks · "
              f"quick_check {r['quick_check']} · {r['seconds']}s · kept {r['kept']}" + (f" · pruned {len(r['pruned'])}" if r["pruned"] else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
