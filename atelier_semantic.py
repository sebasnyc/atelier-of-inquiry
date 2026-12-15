"""Semantic layer: glossary + mined concepts per chunk/paper, co-occurrence graph, query expansion.

Built offline by scripts/build_semantic_layer.py (no LLM needed). Read side is cached per DB.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import threading
import time
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable, Iterable

import db

GLOSSARY = "data/semantic/glossary.json"
KINDS = ("term", "equation", "quantity", "device", "method")
_TOK = re.compile(r"[^\W_]+", re.UNICODE)
_APOS = re.compile(r"[’']s\b")
_SPLIT = re.compile(r"[-‐‑‒–—/]")
STOP = frozenset(
    """a about above after again against all almost also although always am among an and another any are around as at
    be because been before being below between both but by can cannot could did do does doing done down during each
    either else enough etc even ever every few for from further get gets given gives go had has have having he her here
    hers herself him himself his how however i if in into is it its itself just less let like made make makes many may
    me might more most much must my myself near need neither no nor not now of off often on once one only onto or other
    others otherwise our ours out over own per perhaps rather same see seen several shall she should show shown shows
    since so some such than that the their theirs them themselves then there therefore these they this those though
    three through thus to together too two under until up upon us use used uses using very via was we well were what
    whatever when where whether which while who whom whose why will with within without would yet you your yours
    able across already always another become becomes case cases certain clearly consider considered corresponding
    defined different due eq eqs equal example fig figs figure figures first following found general good high higher
    however important large larger least left low lower main new note number obtained order paper part present
    presented problem proposed provide provides results right respectively second section shown significant similar
    small smaller simple since table thus total true type value values way work works ref refs et al ie eg vs viz cf
    http https www doi org arxiv pp vol journal proc conference preprint copyright license licensed ieee acm springer
    elsevier university press chapter page pages appendix abstract introduction conclusion conclusions""".split()
)
_EPONYM = re.compile(
    r"\b([A-Z][a-zà-ÿ]+(?:[-–][A-Z][a-zà-ÿ]+)*)(?:['’]s)?\s+"
    r"(equations?|law|criterion|theorem|inequality|principle|operator|transform|instability|number|limit|mode|wave|"
    r"effect|radius|length|frequency|drift|damping|scattering|distribution|function|filter|method|model)\b"
)
_EQ_KIND = {"equation": "equation", "equations": "equation", "law": "equation", "theorem": "equation",
            "inequality": "equation", "principle": "equation", "operator": "equation", "transform": "method",
            "number": "quantity", "limit": "quantity", "radius": "quantity", "length": "quantity",
            "frequency": "quantity", "criterion": "quantity", "filter": "method", "method": "method"}
_WORD = re.compile(r"\b[A-Za-z][a-z]+\b")
_ABBR = re.compile(r"((?:[A-Za-z][\w-]*\s+){1,7})\(([A-Z][A-Za-z0-9]{1,7})\)")


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def stem(t: str) -> str:
    if len(t) > 4 and t.endswith("ies"):
        return t[:-3] + "y"
    if len(t) > 3 and t.endswith("s") and not t.endswith(("ss", "us", "is", "ys")):
        return t[:-1]
    return t


def toks(s: str) -> list[str]:
    s = _SPLIT.sub(" ", _APOS.sub("", fold(s)))
    return [stem(t) for t in _TOK.findall(s.lower())]


def key(s: str) -> str:
    return " ".join(toks(s))


def is_cs(a: str) -> bool:
    """Case-sensitive alias: no spaces and an upper-case letter past position 0 (ITER, JET, eV, W7-X)."""
    return " " not in a and any(c.isupper() for c in a[1:]) and len(a) <= 10


def glossary_path() -> Path | None:
    for base in (db.BUNDLE_DIR, db.ROOT_DIR, Path(__file__).resolve().parent):
        p = base / GLOSSARY
        if p.is_file():
            return p
    return None


def load_glossary(path: Path | None = None) -> list[dict[str, Any]]:
    p = path or glossary_path()
    if not p:
        return []
    try:
        d = json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for c in d.get("concepts") or []:
        if c.get("name"):
            out.append({"name": c["name"], "kind": c.get("kind") if c.get("kind") in KINDS else "term",
                        "aliases": [a for a in c.get("aliases") or [] if a], "domain": c.get("domain", "")})
    return out


# ---------------------------------------------------------------------------
# Matcher
# ---------------------------------------------------------------------------
class Matcher:
    """Longest-match phrase lookup over normalized tokens plus case-sensitive abbreviations."""

    def __init__(self):
        self.ph: dict[tuple[str, ...], int] = {}
        self.first: set[str] = set()
        self.maxn = 1
        self.cs: dict[str, int] = {}
        self._re: re.Pattern | None = None

    def add(self, surface: str, cid: int) -> None:
        if is_cs(surface):
            self.cs.setdefault(surface, cid)
            self._re = None
            return
        t = tuple(toks(surface))
        if not t or (len(t) == 1 and (len(t[0]) < 3 or t[0] in STOP)):
            return
        self.ph.setdefault(t, cid)
        self.first.add(t[0])
        self.maxn = max(self.maxn, len(t))

    def cs_re(self) -> re.Pattern | None:
        if self._re is None and self.cs:
            alt = "|".join(re.escape(a) for a in sorted(self.cs, key=len, reverse=True))
            self._re = re.compile(rf"(?<![\w-])({alt})s?(?![\w-])")
        return self._re

    def find(self, text: str, tl: list[str] | None = None) -> list[int]:
        tl = toks(text) if tl is None else tl
        out: list[int] = []
        i, n = 0, len(tl)
        while i < n:
            if tl[i] in self.first:
                for k in range(min(self.maxn, n - i), 0, -1):
                    c = self.ph.get(tuple(tl[i:i + k]))
                    if c is not None:
                        out.append(c)
                        i += k
                        break
                else:
                    i += 1
            else:
                i += 1
        r = self.cs_re()
        if r is not None:
            out += [self.cs[m.group(1)] for m in r.finditer(text)]
        return out


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------
def _runs(tl: list[str]) -> Iterable[list[str]]:
    run: list[str] = []
    for t in tl:
        if t in STOP or len(t) < 2 or t.isdigit() or (len(t) < 3 and not t.isalpha()) or len(t) > 30:
            if run:
                yield run
            run = []
        else:
            run.append(t)
    if run:
        yield run


def _grams(tl: list[str], nmax: int = 3) -> Iterable[tuple[str, ...]]:
    for r in _runs(tl):
        L = len(r)
        for i in range(L):
            for k in range(1, min(nmax, L - i) + 1):
                yield tuple(r[i:i + k])


def paper_hashes(conn: sqlite3.Connection) -> dict[int, str]:
    rows = conn.execute(
        "SELECT c.paper_id, COUNT(*), MIN(c.id), MAX(c.id), SUM(LENGTH(c.text)), "
        "LENGTH(p.title) + LENGTH(p.abstract) + LENGTH(p.key_takeaway) "
        "FROM paper_chunks c JOIN papers p ON p.id = c.paper_id GROUP BY c.paper_id"
    ).fetchall()
    return {int(r[0]): hashlib.sha1("|".join(map(str, r[1:])).encode()).hexdigest()[:16] for r in rows}


def _abbrevs(text: str, acc: Counter, p: int) -> None:
    for m in _ABBR.finditer(text):
        ab = m.group(2)
        letters = [c.lower() for c in ab if c.isalpha() and c.isupper()] or [ab[0].lower()]
        if len(letters) < 2 or ab.lower() in STOP:
            continue
        words = [w for w in _SPLIT.sub(" ", fold(m.group(1))).split() if w]
        n = len(letters)
        if len(words) < n:
            continue
        cand = words[-n:]
        if [w[0].lower() for w in cand] == letters and not any(w.lower() in STOP for w in (cand[0], cand[-1])):
            acc[ab][key(" ".join(cand))].add(p)


def build(
    conn: sqlite3.Connection,
    *,
    full: bool = False,
    per_chunk: int = 8,
    per_paper: int = 40,
    neighbors: int = 8,
    glossary: Path | None = None,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Build or refresh the concept layer. Incremental unless full or the vocabulary is missing."""
    t0 = time.time()
    db.ensure_semantic_schema(conn)
    hashes = paper_hashes(conn)
    old = {int(r[0]): r[1] for r in conn.execute("SELECT paper_id, hash FROM semantic_state")}
    have_vocab = conn.execute("SELECT COUNT(*) FROM concepts").fetchone()[0] > 0
    changed = [p for p, h in hashes.items() if old.get(p) != h]
    gone = [p for p in old if p not in hashes]
    if not full and have_vocab and not changed and not gone:
        log("semantic layer up to date")
        return {"changed": 0, "seconds": round(time.time() - t0, 2)}
    if not have_vocab or len(changed) > 0.25 * max(1, len(hashes)):
        full = True
    papers = {int(r["id"]): r for r in conn.execute("SELECT id, title, abstract, key_takeaway FROM papers")}
    pids = sorted(hashes) if full else sorted(changed)

    if full:
        conn.execute("DELETE FROM chunk_concepts")
        conn.execute("DELETE FROM paper_concepts")
        conn.execute("DELETE FROM concept_edges")
        conn.execute("DELETE FROM concepts WHERE src != 'llm'")
        conn.execute("DELETE FROM semantic_state")
        _build_vocab(conn, sorted(hashes), papers, glossary, log)
    else:
        for p in gone:
            conn.execute("DELETE FROM paper_concepts WHERE paper_id = ?", (p,))
            conn.execute("DELETE FROM semantic_state WHERE paper_id = ?", (p,))
        for p in pids:
            conn.execute("DELETE FROM chunk_concepts WHERE chunk_id IN (SELECT id FROM paper_chunks WHERE paper_id = ?)", (p,))
    log(f"tagging {len(pids)} papers")
    st = _tag(conn, pids, papers, per_chunk, per_paper, log)
    for p, cs in conn.execute("SELECT paper_id, concepts FROM paper_summaries").fetchall():
        if full or p in set(pids):
            _link_llm(conn, p, json.loads(cs or "[]"))
    if full or len(pids) > 5:
        _edges(conn, neighbors)
    conn.executemany("INSERT OR REPLACE INTO semantic_state (paper_id, hash, built_at) VALUES (?, ?, ?)",
                     [(p, hashes[p], db._now_iso()) for p in pids])
    refresh_doc_fts(conn)
    db.set_meta(conn, "semantic_version", f"{time.time():.0f}")
    conn.commit()
    st.update(full=full, papers=len(pids), seconds=round(time.time() - t0, 1))
    return st


def _build_vocab(conn, pids, papers, glossary, log) -> None:
    N = len(pids) or 1
    pdf: Counter = Counter()
    abbr: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    words: Counter = Counter()
    epo: Counter = Counter()
    epo_kind: dict[str, str] = {}
    epo_p: dict[str, set] = defaultdict(set)
    epo_w: dict[str, list[str]] = {}
    for i, p in enumerate(pids):
        tf: Counter = Counter()
        for (txt,) in conn.execute("SELECT text FROM paper_chunks WHERE paper_id = ?", (p,)):
            tf.update(_grams(toks(txt)))
            _abbrevs(txt, abbr, p)
            words.update(_WORD.findall(txt))
            for m in _EPONYM.finditer(txt):
                if m.group(1).lower() in STOP:
                    continue
                k = key(m.group(1) + " " + m.group(2))
                epo[k] += 1
                epo_p[k].add(p)
                epo_w[k] = [w for w in re.split(r"[-–]", m.group(1)) if w]
                epo_kind.setdefault(k, _EQ_KIND.get(m.group(2).lower(), "term"))
        pdf.update(g for g, c in tf.items() if c >= (3 if len(g) == 1 else 2))
        if i % 50 == 0:
            log(f"  vocab pass {i}/{N}")
    rows: dict[str, list] = {}

    def put(name, kind, aliases, src):
        k = key(name)
        if not k:
            return
        if k in rows:
            r = rows[k]
            r[2] = list(dict.fromkeys(r[2] + [a for a in aliases if a != r[0]]))
            return
        rows[k] = [name, kind, list(dict.fromkeys(a for a in aliases if a and a != name)), src]

    for g in load_glossary(glossary):
        put(g["name"], g["kind"], g["aliases"], "glossary")
    akeys = {}
    for a in rows.values():
        for al in a[2]:
            akeys[key(al)] = a
    for k, c in epo.items():
        w0 = epo_w[k]
        if c >= 3 and len(epo_p[k]) >= 2 and k not in rows and k not in akeys and all(
            words[w.lower()] <= 0.25 * words[w] for w in w0
        ):
            put(k, epo_kind[k], [], "eponym")
    for ab, lfs in abbr.items():
        tot = sum(len(v) for v in lfs.values())
        k, ps = max(lfs.items(), key=lambda x: len(x[1]))
        if len(ps) < 2 or len(ps) < 0.6 * tot or ab.lower() in STOP:
            continue
        tgt = rows.get(k) or akeys.get(k)
        if tgt is not None:
            if ab not in tgt[2] and ab != tgt[0]:
                tgt[2].append(ab)
        elif len(k.split()) >= 2:
            put(k, "term", [ab], "abbr")
    for g, c in pdf.items():
        k = " ".join(g)
        if c < 2 or k in rows or k in akeys:
            continue
        if len(g) == 1 and (len(k) < 5 or c > 0.2 * N):
            continue
        if c > 0.5 * N or any(len(t) < 2 for t in g):
            continue
        rows[k] = [k, "term", [], "auto"]
    conn.executemany(
        "INSERT INTO concepts (key, name, kind, aliases, df, src) VALUES (?, ?, ?, ?, 0, ?) "
        "ON CONFLICT(key) DO UPDATE SET aliases = excluded.aliases",
        [(k, r[0], r[1], json.dumps(r[2], ensure_ascii=False), r[3]) for k, r in rows.items()],
    )
    log(f"  vocabulary: {len(rows)} concepts ({sum(r[3] == 'glossary' for r in rows.values())} glossary, "
        f"{sum(r[3] == 'abbr' for r in rows.values())} abbreviations, {sum(r[3] == 'eponym' for r in rows.values())} eponyms)")


def matcher_from(conn: sqlite3.Connection) -> tuple[Matcher, dict[int, str]]:
    m = Matcher()
    src: dict[int, str] = {}
    for r in conn.execute("SELECT id, name, aliases, src FROM concepts"):
        src[r[0]] = r[3]
        m.add(r[1], r[0])
        for a in json.loads(r[2] or "[]"):
            m.add(a, r[0])
    return m, src


def _tag(conn, pids, papers, per_chunk, per_paper, log) -> dict[str, Any]:
    m, src = matcher_from(conn)
    nchunks = conn.execute("SELECT COUNT(*) FROM paper_chunks").fetchone()[0] or 1
    full = len(pids) >= len(papers)
    old = {} if full else {r[0]: r[1] for r in conn.execute("SELECT id, df FROM concepts WHERE df > 0")}
    df: Counter = Counter(old)
    found: list[tuple[int, int, Counter]] = []
    head: dict[int, Counter] = {}
    for i, p in enumerate(pids):
        pr = papers.get(p)
        if pr is not None:
            head[p] = Counter(m.find(f"{pr['title']}. {pr['abstract']} {pr['key_takeaway']}"))
        for cid, txt in conn.execute("SELECT id, text FROM paper_chunks WHERE paper_id = ?", (p,)):
            tf = Counter(m.find(txt))
            if tf:
                found.append((cid, p, tf))
                df.update(c for c in tf if c not in old)
        if i % 50 == 0:
            log(f"  tag pass {i}/{len(pids)}")
    idf = {c: math.log(nchunks / (1 + n)) for c, n in df.items()}
    cc_rows = []
    prof: dict[int, Counter] = defaultdict(Counter)
    for cid, p, tf in found:
        sc = {c: (1 + math.log(n)) * max(0.0, idf.get(c, 0.0)) * (1.5 if src.get(c) != "auto" else 1.0) for c, n in tf.items()}
        top = sorted(sc.items(), key=lambda x: -x[1])[:per_chunk]
        for c, w in top:
            if w > 0:
                cc_rows.append((cid, c, round(w, 3)))
                prof[p][c] += w
    for p, tf in head.items():
        for c, n in tf.items():
            prof[p][c] += 3.0 * (1 + math.log(n)) * max(0.0, idf.get(c, 0.0))
    conn.executemany("INSERT OR REPLACE INTO chunk_concepts (chunk_id, concept_id, w) VALUES (?, ?, ?)", cc_rows)
    pc_rows = []
    for p, pf in prof.items():
        top = pf.most_common(per_paper)
        nrm = math.sqrt(sum(w * w for _, w in top)) or 1.0
        pc_rows += [(p, c, round(w / nrm, 4)) for c, w in top]
    conn.executemany("DELETE FROM paper_concepts WHERE paper_id = ?", [(p,) for p in pids])
    conn.executemany("INSERT OR REPLACE INTO paper_concepts (paper_id, concept_id, w) VALUES (?, ?, ?)", pc_rows)
    if full:
        conn.execute("UPDATE concepts SET df = 0")
    conn.executemany("UPDATE concepts SET df = ? WHERE id = ?", [(n, c) for c, n in df.items() if c not in old])
    return {"chunk_links": len(cc_rows), "paper_links": len(pc_rows), "concepts_seen": len(df)}


def _edges(conn, neighbors: int) -> None:
    conn.execute("DELETE FROM concept_edges")
    pair: Counter = Counter()
    single: Counter = Counter()
    cur, bag = None, []
    total = 0
    for cid, c in conn.execute("SELECT chunk_id, concept_id FROM chunk_concepts ORDER BY chunk_id"):
        if cid != cur:
            if bag:
                total += 1
                single.update(bag)
                bag.sort()
                pair.update((bag[i], bag[j]) for i in range(len(bag)) for j in range(i + 1, len(bag)))
            cur, bag = cid, []
        bag.append(c)
    if bag:
        total += 1
        single.update(bag)
        bag.sort()
        pair.update((bag[i], bag[j]) for i in range(len(bag)) for j in range(i + 1, len(bag)))
    nb: dict[int, list] = defaultdict(list)
    T = max(1, total)
    for (a, b), n in pair.items():
        if n < 3:
            continue
        pab = n / T
        npmi = math.log(pab / ((single[a] / T) * (single[b] / T))) / -math.log(pab)
        if npmi <= 0.1:
            continue
        w = npmi * math.log1p(n)
        nb[a].append((w, b, n))
        nb[b].append((w, a, n))
    rows = []
    for a, lst in nb.items():
        lst.sort(reverse=True)
        rows += [(a, b, round(w, 4), n) for w, b, n in lst[:neighbors]]
    conn.executemany("INSERT OR REPLACE INTO concept_edges (a, b, w, n) VALUES (?, ?, ?, ?)", rows)


def refresh_doc_fts(conn: sqlite3.Connection) -> int:
    """Paper-level text index: title / abstract / takeaway / summary / top concept names."""
    db.ensure_semantic_schema(conn)
    conn.execute("DELETE FROM paper_docs_fts")
    names: dict[int, list[str]] = defaultdict(list)
    for p, n in conn.execute(
        "SELECT pc.paper_id, c.name FROM paper_concepts pc JOIN concepts c ON c.id = pc.concept_id ORDER BY pc.paper_id, pc.w DESC"
    ):
        if len(names[p]) < 25:
            names[p].append(n)
    summ = {r[0]: r[1] for r in conn.execute("SELECT paper_id, summary FROM paper_summaries")}
    rows = [
        (r[0], r[1] or "", " ".join(x for x in (r[2], r[3], r[4], summ.get(r[0], "")) if x), "; ".join(names.get(r[0], [])))
        for r in conn.execute("SELECT id, title, abstract, key_takeaway, subtopic FROM papers")
    ]
    conn.executemany("INSERT INTO paper_docs_fts (rowid, title, body, concepts) VALUES (?, ?, ?, ?)", rows)
    return len(rows)


def _link_llm(conn: sqlite3.Connection, pid: int, cs: list[str]) -> None:
    for c in cs:
        k = key(c)
        if not k:
            continue
        conn.execute("INSERT OR IGNORE INTO concepts (key, name, kind, aliases, df, src) VALUES (?, ?, 'term', '[]', 0, 'llm')", (k, c))
        cid = conn.execute("SELECT id FROM concepts WHERE key = ?", (k,)).fetchone()[0]
        conn.execute("INSERT INTO paper_concepts (paper_id, concept_id, w) VALUES (?, ?, 0.5) "
                     "ON CONFLICT(paper_id, concept_id) DO UPDATE SET w = MAX(w, 0.5)", (pid, cid))


# ---------------------------------------------------------------------------
# Optional LLM summaries
# ---------------------------------------------------------------------------
def summarize(conn: sqlite3.Connection, *, limit: int = 0, force: bool = False, log: Callable[[str], None] = print) -> int:
    try:
        import atelier_brain as ab
    except Exception as e:
        log(f"summaries skipped: brain module unavailable ({e})")
        return 0
    try:
        if not ab.brain_status().get("online"):
            log("summaries skipped: no brain online")
            return 0
    except Exception as e:
        log(f"summaries skipped: {e}")
        return 0
    db.ensure_semantic_schema(conn)
    done = set() if force else {r[0] for r in conn.execute("SELECT paper_id FROM paper_summaries")}
    rows = [r for r in conn.execute("SELECT id, title, abstract FROM papers ORDER BY id") if r[0] not in done]
    n = 0
    for r in rows[: limit or None]:
        body = " ".join(t for (t,) in conn.execute(
            "SELECT text FROM paper_chunks WHERE paper_id = ? ORDER BY chunk_index LIMIT 4", (r[0],)))[:5000]
        msg = [{"role": "system", "content": "You summarize research documents. Reply with JSON only."},
               {"role": "user", "content": f"Title: {r[1]}\nAbstract: {r[2][:1500]}\nOpening text: {body}\n\n"
                'Return {"summary": "<2-3 sentences>", "concepts": ["<5 key technical concepts>"]}'}]
        try:
            out = ab.complete(msg, max_tokens=300)
            j = json.loads(out[out.find("{"): out.rfind("}") + 1])
            s, cs = str(j.get("summary") or "").strip(), [str(c).strip() for c in j.get("concepts") or [] if str(c).strip()][:5]
        except Exception as e:
            log(f"  paper {r[0]}: skipped ({type(e).__name__})")
            if type(e).__name__ == "BrainUnavailable":
                break
            continue
        if not s:
            continue
        conn.execute("INSERT OR REPLACE INTO paper_summaries (paper_id, summary, concepts, model, created_at) VALUES (?, ?, ?, ?, ?)",
                     (r[0], s, json.dumps(cs), ab.brain_status().get("model", ""), db._now_iso()))
        _link_llm(conn, r[0], cs)
        conn.commit()
        n += 1
        log(f"  summarized {n}: {r[1][:60]}")
    if n:
        refresh_doc_fts(conn)
        db.set_meta(conn, "semantic_version", f"{time.time():.0f}")
        conn.commit()
    return n


# ---------------------------------------------------------------------------
# Query side
# ---------------------------------------------------------------------------
class Layer:
    def __init__(self):
        self.m = Matcher()
        self.name: dict[int, str] = {}
        self.alias: dict[int, list[str]] = {}
        self.df: dict[int, int] = {}
        self.src: dict[int, str] = {}
        self.nb: dict[int, list[tuple[int, float]]] = {}
        self.pc: dict[int, dict[int, float]] = {}
        self.n = 1
        self.built = False

    def concepts(self, q: str) -> list[tuple[int, float]]:
        """Concepts mentioned in q with an idf-ish weight; generic auto-mined unigrams are skipped."""
        out: dict[int, float] = {}
        for c in self.m.find(q):
            df = self.df.get(c, 0)
            if self.src.get(c) == "auto" and (" " not in self.name.get(c, "") or df > 0.05 * self.n):
                continue
            out[c] = max(out.get(c, 0.0), math.log((self.n + 1) / (1 + df)) if self.built else 1.0)
        return sorted(out.items(), key=lambda x: -x[1])

    def expand(self, q: str, *, syn: int = 4, nbr: int = 2, cap: int = 12) -> tuple[list[str], list[str]]:
        """(synonym phrases, neighbor phrases) not already in q."""
        qk = " " + key(q) + " "
        seen: set[str] = set()
        syns: list[str] = []
        nbs: list[str] = []

        def ok(s: str) -> bool:
            k = key(s)
            if not k or k in seen or f" {k} " in qk:
                return False
            seen.add(k)
            return True

        cs = self.concepts(q)
        for c, _ in cs:
            if self.src.get(c) == "auto":
                continue
            n = 0
            for s in [self.name[c]] + self.alias.get(c, []):
                if len(syns) >= cap or n >= syn:
                    break
                if ok(s):
                    syns.append(s)
                    n += 1
        for c, _ in cs[:4]:
            for b, _ in self.nb.get(c, [])[:nbr]:
                if len(nbs) < cap and ok(self.name[b]):
                    nbs.append(self.name[b])
        return syns, nbs


_LOCK = threading.RLock()
_CACHE: dict[str, tuple[str, Layer]] = {}


def _dbkey(conn: sqlite3.Connection) -> str:
    try:
        return str(conn.execute("PRAGMA database_list").fetchone()[2])
    except sqlite3.Error:
        return ""


def layer(conn: sqlite3.Connection) -> Layer:
    """Cached layer: built tables when present, else glossary only."""
    try:
        sig = db.get_meta(conn, "semantic_version", "")
    except sqlite3.Error:
        sig = ""
    k = _dbkey(conn)
    hit = _CACHE.get(k)
    if hit and hit[0] == sig:
        return hit[1]
    with _LOCK:
        hit = _CACHE.get(k)
        if hit and hit[0] == sig:
            return hit[1]
        L = Layer()
        rows = []
        if sig:
            try:
                rows = conn.execute("SELECT id, name, aliases, df, src FROM concepts").fetchall()
            except sqlite3.Error:
                rows = []
        if rows:
            L.built = True
            L.n = conn.execute("SELECT COUNT(*) FROM paper_chunks").fetchone()[0] or 1
            for cid, name, al, df, src in rows:
                al = json.loads(al or "[]")
                L.name[cid], L.alias[cid], L.df[cid], L.src[cid] = name, al, df or 0, src
                L.m.add(name, cid)
                for a in al:
                    L.m.add(a, cid)
            for a, b, w in conn.execute("SELECT a, b, w FROM concept_edges ORDER BY a, w DESC"):
                L.nb.setdefault(a, []).append((b, w))
            for p, c, w in conn.execute("SELECT paper_id, concept_id, w FROM paper_concepts"):
                L.pc.setdefault(c, {})[p] = w
        else:
            for i, g in enumerate(load_glossary(), start=1):
                L.name[i], L.alias[i], L.src[i] = g["name"], g["aliases"], "glossary"
                L.m.add(g["name"], i)
                for a in g["aliases"]:
                    L.m.add(a, i)
        _CACHE[k] = (sig, L)
        return L


def status(conn: sqlite3.Connection) -> dict[str, Any]:
    out: dict[str, Any] = {"built": False}
    try:
        db.ensure_semantic_schema(conn)
        q = lambda s: conn.execute(s).fetchone()[0]  # noqa: E731
        out.update(
            built=bool(db.get_meta(conn, "semantic_version", "")),
            concepts=q("SELECT COUNT(*) FROM concepts"),
            chunk_links=q("SELECT COUNT(*) FROM chunk_concepts"),
            paper_links=q("SELECT COUNT(*) FROM paper_concepts"),
            edges=q("SELECT COUNT(*) FROM concept_edges"),
            summaries=q("SELECT COUNT(*) FROM paper_summaries"),
            papers_built=q("SELECT COUNT(*) FROM semantic_state"),
        )
        out["mb"] = round(q(
            "SELECT SUM(pgsize) FROM dbstat WHERE name IN ('concepts', 'sqlite_autoindex_concepts_1', 'chunk_concepts', "
            "'paper_concepts', 'idx_paper_concepts_c', 'concept_edges', 'paper_summaries', 'semantic_state') "
            "OR name LIKE 'paper_docs_fts%'") / 1e6, 1)
    except (sqlite3.Error, TypeError):
        pass
    return out


def paper_concepts(conn: sqlite3.Connection, paper_id: int, n: int = 12) -> list[dict[str, Any]]:
    return [
        {"id": r[0], "name": r[1], "kind": r[2], "w": r[3]}
        for r in conn.execute(
            "SELECT c.id, c.name, c.kind, pc.w FROM paper_concepts pc JOIN concepts c ON c.id = pc.concept_id "
            "WHERE pc.paper_id = ? ORDER BY pc.w DESC LIMIT ?", (paper_id, n))
    ]


def related(conn: sqlite3.Connection, term: str, n: int = 8) -> list[dict[str, Any]]:
    L = layer(conn)
    out = []
    for c, _ in L.concepts(term)[:1]:
        out = [{"id": b, "name": L.name[b], "w": w} for b, w in L.nb.get(c, [])[:n]]
    return out
