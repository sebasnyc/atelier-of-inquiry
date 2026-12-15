"""Training recipes: everything a fine-tune was made from, so it can be re-run on a newer base model.

Every finetune_llm.py / finetune_embedder.py run writes training/runs/<name>-<timestamp>/recipe.json.

  python training/recipe.py list
  python training/recipe.py show RUN_DIR
  python training/recipe.py replay RUN_DIR --base qwen3.5-9b [--data DIR] [--out DIR] [--strict] [--dry-run] [-- extra finetune args]
  python training/recipe.py eval RUN_DIR results.json      (attach eval results after the fact)
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
RUNS = Path(os.environ.get("ATELIER_RUNS_DIR") or HERE / "runs")
VERSION = 1
SCRIPTS = {"llm": HERE / "finetune_llm.py", "embedder": HERE / "finetune_embedder.py"}
STEMS = {"llm": "sft", "embedder": "embed_pairs"}
# CLI options that describe this machine or this run, not the recipe
NOT_RECIPE = {"base", "family", "params", "out", "check", "force", "eval_json", "resume", "run_name", "data", "replay_of", "llama_cpp", "save_steps"}


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _lines(p: Path) -> int:
    with open(p, "rb") as f:
        return sum(1 for x in f if x.strip())


def data_snapshot(data: Path, kind: str) -> dict:
    stem = STEMS[kind]
    files = {}
    for p in sorted(data.glob(f"{stem}.*")):
        if p.is_file():
            files[p.name] = {"sha256": sha256(p), "bytes": p.stat().st_size, **({"records": _lines(p)} if p.suffix == ".jsonl" else {})}
    return {"dir": str(data.resolve()), "files": files}


def manifest(data: Path, kind: str) -> dict:
    p = data / f"{STEMS[kind]}.manifest.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def export_settings(man: dict) -> dict:
    keep = ("mode", "created", "filter", "cite_style", "llm", "records", "papers", "chunks_skipped", "license_column_present",
            "private_only", "warning", "system_prompt")
    return {k: man[k] for k in keep if k in man}


def library(db_path: str | Path | None = None) -> dict:
    cands = [Path(db_path), ROOT / db_path] if db_path else []
    cands.append(ROOT / "papers_db.sqlite")
    for p in cands:
        if not p.is_file():
            continue
        out = {"db": str(p)}
        try:
            con = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=5)
            for key, table in (("papers", "papers"), ("chunks", "paper_chunks"), ("vault_chunks", "vault_chunks")):
                try:
                    out[key] = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                except sqlite3.Error:
                    pass
            con.close()
        except sqlite3.Error as e:
            out["error"] = str(e)
        return out
    return {"db": None}


def git() -> dict:
    def run(*a):
        try:
            return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, timeout=10).stdout.strip()
        except Exception:
            return ""
    c = run("rev-parse", "HEAD")
    return {"commit": c or None, "branch": run("rev-parse", "--abbrev-ref", "HEAD") or None,
            "dirty": bool(run("status", "--porcelain", "--untracked-files=no")) if c else None}


def hardware(d: dict) -> dict:
    keys = ("os", "py", "torch", "tcuda", "cuda", "gpu", "vram", "vram_use", "display", "cc", "bf16", "ram", "cpus", "unsloth", "bnb")
    return {k: d.get(k) for k in keys if k in d}


def cli_args(ns) -> dict:
    return {k: v for k, v in vars(ns).items() if k not in NOT_RECIPE}


def new_dir(name: str) -> Path:
    safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in name)[:80] or "run"
    p = RUNS / f"{safe}-{dt.datetime.now():%Y%m%d-%H%M%S}"
    p.mkdir(parents=True, exist_ok=False)
    return p


def _write(run: Path, r: dict) -> None:
    tmp = run / "recipe.json.tmp"
    tmp.write_text(json.dumps(r, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    tmp.replace(run / "recipe.json")


def load(run: str | Path) -> dict:
    p = Path(run)
    p = p if p.name == "recipe.json" else p / "recipe.json"
    return json.loads(p.read_text(encoding="utf-8"))


def start(*, kind: str, name: str, base: str, preset: str | None, hparams: dict, cli: dict, data: Path, out: Path,
          hw_info: dict, eval_json: str = "", run: Path | None = None, extra: dict | None = None) -> Path:
    """Write recipe.json with status 'running'; reuses `run` (resume) when given."""
    run = run or new_dir(name)
    man = manifest(data, kind)
    r = {
        "recipe_version": VERSION, "kind": kind, "name": name, "status": "running",
        "created": dt.datetime.now().isoformat(timespec="seconds"),
        "base_model": base, "preset": preset, "hyperparameters": hparams, "cli": cli,
        "data": data_snapshot(data, kind), "license_filter": man.get("filter", {}), "private_only": man.get("private_only", True),
        "export": export_settings(man), "library": library(man.get("db")), "git": git(), "hardware": hardware(hw_info),
        "output": {"dir": str(out.resolve())}, "results": {}, "eval": _eval(eval_json),
        "replayed_from": None,
    }
    if extra:
        r.update(extra)
    _write(run, r)
    (out / "recipe_run.txt").write_text(str(run.resolve()), encoding="utf-8")
    return run


def finish(run: Path, *, status: str = "done", results: dict | None = None, output: dict | None = None, eval_json: str = "") -> dict:
    r = load(run)
    r["status"] = status
    r["finished"] = dt.datetime.now().isoformat(timespec="seconds")
    r["results"].update(results or {})
    r["output"].update(output or {})
    ev = _eval(eval_json)
    if ev:
        r["eval"] = ev
    _write(run, r)
    out = Path(r["output"]["dir"])
    if out.is_dir():
        shutil.copy2(run / "recipe.json", out / "recipe.json")
    return r


def _eval(path: str) -> dict | None:
    if not path:
        return None
    p = Path(path)
    try:
        return {"file": str(p.resolve()), "sha256": sha256(p), "results": json.loads(p.read_text(encoding="utf-8"))}
    except (OSError, ValueError) as e:
        print(f"(couldn't read eval results {p}: {e})", file=sys.stderr)
        return None


def resume_dir(out: Path) -> Path | None:
    f = out / "recipe_run.txt"
    if f.is_file():
        p = Path(f.read_text(encoding="utf-8").strip())
        if (p / "recipe.json").is_file():
            return p
    return None


def export_cmd(r: dict) -> str:
    f = r.get("license_filter") or {}
    ex = r.get("export") or {}
    cmd = ["python", "scripts/export_training.py", "--mode", "sft" if r["kind"] == "llm" else "embed-pairs",
           "--licenses", str(f.get("licenses") or "permissive")]
    if f.get("domains"):
        cmd += ["--domains", ",".join(f["domains"]) if isinstance(f["domains"], list) else str(f["domains"])]
    if f.get("include_vault"):
        cmd.append("--include-vault")
    if f.get("include_chats") and r["kind"] == "llm":
        cmd.append("--include-chats")
    if ex.get("cite_style"):
        cmd += ["--cite-style", ex["cite_style"]]
    m = (ex.get("llm") or {}).get("model")
    if m and m != "fake":
        cmd += ["--model", m]
    return " ".join(cmd)


def to_argv(cli: dict) -> list[str]:
    out = []
    for k, v in cli.items():
        flag = "--" + k.replace("_", "-")
        if isinstance(v, bool):
            if v:
                out.append(flag)
        elif v is not None and v != "":
            out += [flag, str(v)]
    return out


def check_data(r: dict, data: Path) -> list[str]:
    now = data_snapshot(data, r["kind"])["files"]
    probs = []
    for name, f in (r.get("data") or {}).get("files", {}).items():
        g = now.get(name)
        if not g:
            probs.append(f"missing {name}")
        elif g["sha256"] != f["sha256"]:
            probs.append(f"{name} differs ({f.get('records', '?')} -> {g.get('records', '?')} records)")
    return probs


def replay(run: Path, base: str, data: str = "", extra: list[str] | None = None, dry: bool = False, strict: bool = False,
           out: str = "") -> int:
    r = load(run)
    kind = r["kind"]
    d = Path(data) if data else Path((r.get("data") or {}).get("dir") or HERE / "data")
    if not d.is_dir():
        d = HERE / "data"
    probs = check_data(r, d)
    if probs:
        print("Data is not the same as the recipe's:\n  - " + "\n  - ".join(probs))
        print(f"To rebuild it with the recipe's export settings:\n  {export_cmd(r)}")
        print("(exports use an LLM to write Q&A, so a rebuild is similar, not byte-identical)")
        if strict:
            return 4
    cmd = [sys.executable, str(SCRIPTS[kind]), "--base", base, "--data", str(d)] + to_argv(r.get("cli") or {})
    cmd += ["--replay-of", str(Path(run).resolve())]
    if out:
        cmd += ["--out", out]
    cmd += extra or []
    print("replay:", " ".join(cmd))
    if dry:
        return 0
    return subprocess.call(cmd)


def show(r: dict) -> None:
    h = r.get("hyperparameters") or {}
    lib = r.get("library") or {}
    print(f"{r['name']} [{r['kind']}] {r.get('status')}  created {r.get('created')}")
    print(f"  base   {r.get('base_model')} (preset {r.get('preset')})")
    print("  hparams " + ", ".join(f"{k}={v}" for k, v in h.items() if not isinstance(v, (list, dict))))
    for n, f in (r.get("data") or {}).get("files", {}).items():
        print(f"  data   {n}: {f.get('records', '-')} records, sha256 {f['sha256'][:12]}")
    print(f"  filter {json.dumps(r.get('license_filter'))}  private_only={r.get('private_only')}")
    print(f"  library {lib.get('papers', '?')} papers / {lib.get('chunks', '?')} chunks")
    g = r.get("git") or {}
    print(f"  git    {(g.get('commit') or '-')[:10]} {'(dirty)' if g.get('dirty') else ''}")
    hwi = r.get("hardware") or {}
    print(f"  hw     {hwi.get('gpu') or 'cpu'} {hwi.get('vram', '')} GB, torch {hwi.get('torch')}")
    if r.get("results"):
        print(f"  results {json.dumps(r['results'])[:300]}")
    if r.get("eval"):
        print(f"  eval   {json.dumps(r['eval'].get('results'))[:300]}")
    if r.get("replayed_from"):
        print(f"  replay of {r['replayed_from']}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    s = sub.add_parser("show")
    s.add_argument("run")
    s = sub.add_parser("replay")
    s.add_argument("run")
    s.add_argument("--base", required=True, help="new base: a preset name or any HF id")
    s.add_argument("--data", default="", help="data folder (default: the recipe's, else training/data)")
    s.add_argument("--out", default="")
    s.add_argument("--strict", action="store_true", help="refuse if the data differs from the recipe")
    s.add_argument("--dry-run", action="store_true")
    s = sub.add_parser("eval")
    s.add_argument("run")
    s.add_argument("results")
    argv = sys.argv[1:]
    extra = argv[argv.index("--") + 1:] if "--" in argv else []
    a = ap.parse_args(argv[: argv.index("--")] if "--" in argv else argv)

    if a.cmd == "list":
        for p in sorted(RUNS.glob("*/recipe.json")):
            r = json.loads(p.read_text(encoding="utf-8"))
            print(f"{p.parent.name:50s} {r.get('kind'):8s} {r.get('status'):8s} {r.get('base_model')}")
        return 0
    if a.cmd == "show":
        show(load(a.run))
        return 0
    if a.cmd == "eval":
        r = load(a.run)
        ev = _eval(a.results)
        if not ev:
            return 2
        r["eval"] = ev
        _write(Path(a.run) if Path(a.run).is_dir() else Path(a.run).parent, r)
        print("eval attached")
        return 0
    return replay(Path(a.run), a.base, a.data, extra, a.dry_run, a.strict, a.out)


if __name__ == "__main__":
    sys.exit(main())
