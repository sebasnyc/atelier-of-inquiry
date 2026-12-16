/* Atelier math view: typeset $…$ / $$…$$ / \(…\) / \[…\] with the vendored KaTeX, read LaTeX aloud as words,
   draw the steps card for solved problems, and draw plots (2D canvas, rotatable 3D surface, contours, fields).
   Public: AtelierMath.render(el), .md(fn, src), .find(text), .speakable(text), .texWords(tex),
           .mathCard(host, m, opts), .plotCard(host, data, opts), .chatDone(bodyEl, done, meta, opts), .openLast() */
(function (root) {
  "use strict";
  const W = typeof window !== "undefined" ? window : null;
  const D = typeof document !== "undefined" ? document : null;
  const BASE = "/vendor/katex/";

  /* ---------- finding math in text ---------- */
  // $ opens only when the next char is not a space or digit-led money ("$5"), closes when the char before is not a space
  // and the char after is not a digit. \$ is a literal dollar. Code spans and fences are skipped.
  function find(text) {
    const s = String(text == null ? "" : text), out = [];
    let i = 0, last = 0;
    const push = (end, seg) => { if (end > last) out.push({ type: "text", s: s.slice(last, end) }); out.push(seg); };
    while (i < s.length) {
      const c = s[i];
      if (c === "`") {
        const fence = s.startsWith("```", i) ? "```" : "`";
        const close = s.indexOf(fence, i + fence.length);
        if (close < 0) { i += fence.length; continue; }
        i = close + fence.length; continue;
      }
      if (c === "\\") {
        const n = s[i + 1];
        if (n === "$") { i += 2; continue; }
        if (n === "(" || n === "[") {
          const endTok = n === "(" ? "\\)" : "\\]";
          const close = s.indexOf(endTok, i + 2);
          if (close > i + 2 && close - i < 4000) {
            const tex = s.slice(i + 2, close);
            if (tex.trim()) { push(i, { type: "math", tex: tex.trim(), display: n === "[", s: s.slice(i, close + 2) }); i = last = close + 2; continue; }
          }
        }
        i += 2; continue;
      }
      if (c === "$") {
        if (s[i + 1] === "$") {
          const close = s.indexOf("$$", i + 2);
          if (close > i + 2 && close - i < 4000 && s.slice(i + 2, close).trim()) {
            push(i, { type: "math", tex: s.slice(i + 2, close).trim(), display: true, s: s.slice(i, close + 2) });
            i = last = close + 2; continue;
          }
          i += 2; continue;
        }
        const nx = s[i + 1];
        if (nx && !/\s/.test(nx) && !(i > 0 && /[\w$]/.test(s[i - 1]) && /\d/.test(nx))) {
          let j = i + 1, found = -1;
          while (j < s.length && j - i < 600) {
            const cj = s[j];
            if (cj === "\n") break;
            if (cj === "\\") { j += 2; continue; }
            if (cj === "$") {
              if (!/\s/.test(s[j - 1]) && !/\d/.test(s[j + 1] || "") && s[j + 1] !== "$") { found = j; break; }
              if (/\s/.test(s[j - 1])) break; // "$5 and $10": the second $ opens nothing here
            }
            j++;
          }
          if (found > 0) {
            const tex = s.slice(i + 1, found);
            if (!/^\d[\d.,]*$/.test(tex)) { push(i, { type: "math", tex, display: false, s: s.slice(i, found + 1) }); i = last = found + 1; continue; }
          }
        }
      }
      i++;
    }
    if (last < s.length) out.push({ type: "text", s: s.slice(last) });
    return out;
  }
  const hasMath = t => find(t).some(x => x.type === "math");

  /* ---------- KaTeX loading and typesetting ---------- */
  let loading = null;
  function katexReady() { return !!(W && W.katex && W.katex.render); }
  function load() {
    if (katexReady()) return Promise.resolve(W.katex);
    if (!D) return Promise.reject(new Error("no document"));
    if (loading) return loading;
    loading = new Promise((ok, bad) => {
      if (!D.querySelector('link[data-am-katex]')) {
        const l = D.createElement("link"); l.rel = "stylesheet"; l.href = BASE + "katex.min.css"; l.dataset.amKatex = "1"; D.head.appendChild(l);
      }
      const sc = D.createElement("script"); sc.src = BASE + "katex.min.js"; sc.async = true;
      sc.onload = () => katexReady() ? ok(W.katex) : bad(new Error("katex missing"));
      sc.onerror = () => { loading = null; bad(new Error("katex failed to load")); };
      D.head.appendChild(sc);
    }).then(k => { setTimeout(() => D.querySelectorAll(".am-tex:not(.am-done)").forEach(typesetOne), 0); return k; });
    return loading;
  }
  const MACROS = { "\\R": "\\mathbb{R}", "\\C": "\\mathbb{C}", "\\N": "\\mathbb{N}", "\\Z": "\\mathbb{Z}", "\\Q": "\\mathbb{Q}",
    "\\grad": "\\nabla", "\\curl": "\\nabla\\times", "\\dd": "\\,\\mathrm{d}", "\\abs": "\\left|#1\\right|" };
  const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  function texHtml(tex, display) {
    if (katexReady()) {
      try {
        return `<span class="am-tex am-done${display ? " am-disp" : ""}" data-tex="${esc(tex)}" title="Double-click to copy the LaTeX">`
          + W.katex.renderToString(tex, { displayMode: !!display, throwOnError: false, strict: "ignore", trust: false, maxSize: 40, maxExpand: 500, macros: { ...MACROS } }) + "</span>";
      } catch { /* fall through to the raw source */ }
    }
    return `<span class="am-tex${display ? " am-disp" : ""}" data-tex="${esc(tex)}" data-d="${display ? 1 : 0}">${esc(display ? `$$${tex}$$` : `$${tex}$`)}</span>`;
  }
  function typesetOne(span) {
    if (!span || span.classList.contains("am-done") || !katexReady()) return;
    const tex = span.dataset.tex || "", display = span.dataset.d === "1";
    try {
      W.katex.render(tex, span, { displayMode: display, throwOnError: false, strict: "ignore", trust: false, maxSize: 40, maxExpand: 500, macros: { ...MACROS } });
      span.classList.add("am-done"); span.title = "Double-click to copy the LaTeX";
    } catch { span.classList.add("am-done"); }
  }
  // md(fn, src): run a markdown renderer with the math kept out of its way, then put typeset math back
  function md(fn, src) {
    const segs = find(src), keep = [];
    if (!segs.some(x => x.type === "math")) return fn(src);
    const joined = segs.map(x => x.type === "text" ? x.s : (keep.push(x), `\u0001${keep.length - 1}\u0001`)).join("");
    const html = fn(joined);
    if (!katexReady()) load().catch(() => {});
    return String(html).replace(/\u0001(\d+)\u0001/g, (m, k) => keep[+k] ? texHtml(keep[+k].tex, keep[+k].display) : "");
  }
  const SKIP = /^(CODE|PRE|TEXTAREA|INPUT|SCRIPT|STYLE|SELECT|BUTTON|OPTION|CANVAS|SVG)$/;
  // render(el): typeset placeholders and any raw delimiters in el's text. Returns a promise.
  function render(el) {
    if (!el || !D) return Promise.resolve(false);
    ensureCss();
    const txt = el.textContent || "";
    const pending = el.querySelector ? el.querySelectorAll(".am-tex:not(.am-done)").length : 0;
    if (!pending && !/\$|\\\(|\\\[/.test(txt)) return Promise.resolve(false);
    const nodes = [];
    const walker = D.createTreeWalker(el, 4 /* SHOW_TEXT */, {
      acceptNode(n) {
        for (let p = n.parentNode; p && p !== el.parentNode; p = p.parentNode) {
          if (p.nodeType === 1 && (SKIP.test(p.nodeName.toUpperCase()) || p.classList.contains("katex") || p.classList.contains("am-tex") || p.classList.contains("am-nomath"))) return 2;
        }
        return /\$|\\\(|\\\[/.test(n.nodeValue) ? 1 : 2;
      },
    });
    while (walker.nextNode()) nodes.push(walker.currentNode);
    let made = 0;
    for (const n of nodes) {
      const segs = find(n.nodeValue);
      if (!segs.some(x => x.type === "math")) continue;
      const frag = D.createDocumentFragment();
      for (const x of segs) {
        if (x.type === "text") { frag.appendChild(D.createTextNode(x.s)); continue; }
        const sp = D.createElement("span");
        sp.className = "am-tex" + (x.display ? " am-disp" : ""); sp.dataset.tex = x.tex; sp.dataset.d = x.display ? "1" : "0"; sp.textContent = x.s;
        frag.appendChild(sp); made++;
      }
      n.parentNode.replaceChild(frag, n);
    }
    if (!made && !pending) return Promise.resolve(false);
    const go = () => { el.querySelectorAll(".am-tex:not(.am-done)").forEach(typesetOne); return true; };
    return katexReady() ? Promise.resolve(go()) : load().then(go).catch(() => false);
  }
  if (D) D.addEventListener("dblclick", e => {
    const t = e.target && e.target.closest && e.target.closest(".am-tex.am-done");
    if (!t || !t.dataset.tex) return;
    const tex = t.dataset.tex;
    const done = () => { t.classList.add("am-copied"); setTimeout(() => t.classList.remove("am-copied"), 900); };
    try { navigator.clipboard.writeText(tex).then(done, () => {}); } catch { /* clipboard blocked */ }
  });

  /* ---------- LaTeX read aloud ---------- */
  const GREEK = "alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu nu xi omicron pi varpi rho sigma tau upsilon phi varphi chi psi omega".split(" ");
  const WORDS = {
    infty: "infinity", partial: "partial", nabla: "del", cdot: "times", times: "times", div: "divided by", pm: "plus or minus", mp: "minus or plus",
    le: "is less than or equal to", leq: "is less than or equal to", ge: "is greater than or equal to", geq: "is greater than or equal to",
    neq: "is not equal to", ne: "is not equal to", approx: "is approximately", sim: "is about", equiv: "is equivalent to", propto: "is proportional to",
    to: "to", rightarrow: "goes to", Rightarrow: "implies", implies: "implies", iff: "if and only if", mapsto: "maps to", in: "in", notin: "not in",
    subset: "subset of", cup: "union", cap: "intersect", forall: "for all", exists: "there exists", degree: "degrees", circ: "degrees",
    sin: "sine", cos: "cosine", tan: "tangent", sec: "secant", csc: "cosecant", cot: "cotangent", arcsin: "arc sine", arccos: "arc cosine", arctan: "arc tangent",
    sinh: "hyperbolic sine", cosh: "hyperbolic cosine", tanh: "hyperbolic tangent", ln: "the natural log of", log: "log", exp: "e to the",
    det: "the determinant of", max: "max", min: "min", cdots: "and so on", ldots: "and so on", dots: "and so on", hbar: "h bar", ell: "ell",
    perp: "perpendicular to", parallel: "parallel to", angle: "angle", deg: "degrees", lambda: "lambda", Delta: "delta", Omega: "omega", Sigma: "sigma",
    Phi: "phi", Psi: "psi", Gamma: "gamma", Theta: "theta", Lambda: "lambda", Pi: "pi", R: "the reals", mathbb: "",
  };
  function brace(s, i) { // s[i] === "{": returns [inner, indexAfter]
    let d = 0;
    for (let j = i; j < s.length; j++) {
      if (s[j] === "{") d++;
      else if (s[j] === "}" && --d === 0) return [s.slice(i + 1, j), j + 1];
    }
    return [s.slice(i + 1), s.length];
  }
  function arg(s, i) { // one argument: {…}, \cmd or a single char
    while (s[i] === " ") i++;
    if (s[i] === "{") return brace(s, i);
    if (s[i] === "\\") { const m = /^\\[A-Za-z]+/.exec(s.slice(i)); if (m) return [m[0], i + m[0].length]; return [s.slice(i, i + 2), i + 2]; }
    return [s[i] || "", i + 1];
  }
  const power = p => {
    const t = p.trim();
    if (t === "2") return " squared";
    if (t === "3") return " cubed";
    if (t === "T" || t === "\\top") return " transpose";
    if (t === "\\circ") return " degrees";
    if (t === "-1") return " inverse";
    if (t === "\\prime" || t === "'") return " prime";
    return " to the " + words(t);
  };
  // the words for one piece of LaTeX
  function words(tex) {
    let s = String(tex || "");
    s = s.replace(/\\(?:left|right|big|Big|bigg|Bigg)(?![A-Za-z])\s*([()[\]|.]|\\[{}|])?/g, (m, d) => d && d !== "." ? d.replace("\\", "") : " ")
      .replace(/\\[,;:! ]|\\quad|\\qquad|\\displaystyle|\\limits|&|\\\\/g, " ")
      .replace(/\\(?:mathrm|text|mathbf|mathit|operatorname|boldsymbol|mathcal|textbf|textit)\s*\{([^{}]*)\}/g, " $1 ")
      .replace(/\\mathbb\s*\{R\}/g, " the reals ").replace(/\\mathbb\s*\{([A-Z])\}/g, " $1 ");
    let out = "", i = 0;
    while (i < s.length) {
      const c = s[i];
      if (c === "\\") {
        const m = /^\\([A-Za-z]+)/.exec(s.slice(i));
        if (!m) { i += 2; out += " "; continue; }
        const name = m[1]; i += m[0].length;
        if (/^[dt]?frac$/.test(name)) {
          const [a, j] = arg(s, i), [b, k] = arg(s, j); i = k;
          const A = a.trim(), B = b.trim();
          const dm = /^d\s*([A-Za-z]?)$/.exec(A), dv = /^d\s*([A-Za-z])$/.exec(B);
          if (dm && dv) out += dm[1] ? ` d ${dm[1]} by d ${dv[1]} ` : ` the derivative with respect to ${dv[1]} of `;
          else if (/^\\partial\s*([A-Za-z]?)$/.test(A) && /^\\partial\s*([A-Za-z])$/.test(B)) {
            const f = /^\\partial\s*([A-Za-z]?)$/.exec(A)[1], v = /^\\partial\s*([A-Za-z])$/.exec(B)[1];
            out += f ? ` partial ${f} by partial ${v} ` : ` the partial derivative with respect to ${v} of `;
          } else out += ` ${words(A)} over ${words(B)} `;
          continue;
        }
        if (name === "sqrt") {
          let n = "";
          if (s[i] === "[") { const e = s.indexOf("]", i); n = s.slice(i + 1, e).trim(); i = e + 1; }
          const [a, j] = arg(s, i); i = j;
          out += n === "3" ? ` the cube root of ${words(a)} ` : n ? ` the ${words(n)}th root of ${words(a)} ` : ` the square root of ${words(a)} `;
          continue;
        }
        if (/^(?:vec|hat|bar|dot|ddot|tilde|overline|overrightarrow)$/.test(name)) {
          const [a, j] = arg(s, i); i = j;
          const w = words(a);
          out += { vec: ` vector ${w} `, overrightarrow: ` vector ${w} `, hat: ` ${w} hat `, bar: ` ${w} bar `, overline: ` ${w} bar `, dot: ` ${w} dot `, ddot: ` ${w} double dot `, tilde: ` ${w} tilde ` }[name];
          continue;
        }
        if (/^(?:i{1,3}nt|oint|sum|prod|lim)$/.test(name)) {
          let lo = "", hi = "";
          for (let r = 0; r < 2; r++) {
            while (s[i] === " ") i++;
            if (s[i] === "_") { const [a, j] = arg(s, i + 1); lo = a; i = j; }
            else if (s[i] === "^") { const [a, j] = arg(s, i + 1); hi = a; i = j; }
          }
          const head = { int: "the integral", iint: "the double integral", iiint: "the triple integral", oint: "the closed integral", sum: "the sum", prod: "the product", lim: "the limit" }[name];
          if (name === "lim") out += lo ? ` the limit as ${words(lo).replace(/\bto\b|goes to/, "approaches")} of ` : " the limit of ";
          else out += ` ${head}${lo ? " from " + words(lo) : ""}${hi ? " to " + words(hi) : ""} of `;
          continue;
        }
        if (GREEK.includes(name)) { out += ` ${name.replace(/^var/, "")} `; continue; }
        if (name in WORDS) { out += ` ${WORDS[name]} `; continue; }
        out += ` ${name} `;
        continue;
      }
      if (c === "^") { const [a, j] = arg(s, i + 1); i = j; out += power(a) + " "; continue; }
      if (c === "_") { const [a, j] = arg(s, i + 1); i = j; out += ` sub ${words(a)} `; continue; }
      if (c === "{" || c === "}") { out += " "; i++; continue; }
      if (c === "'") { let n = 0; while (s[i] === "'") { n++; i++; } out += n === 1 ? " prime " : n === 2 ? " double prime " : " triple prime "; continue; }
      if (c === "=") { out += " equals "; i++; continue; }
      if (c === "+") { out += " plus "; i++; continue; }
      if (c === "-") { out += " minus "; i++; continue; }
      if (c === "/") { out += " over "; i++; continue; }
      if (c === "<") { out += " is less than "; i++; continue; }
      if (c === ">") { out += " is greater than "; i++; continue; }
      if (c === "*") { out += " times "; i++; continue; }
      if (c === "!") { out += " factorial "; i++; continue; }
      if (c === "|") { out += " absolute value "; i++; continue; }
      out += c; i++;
    }
    out = out.replace(/\bd([a-z])\b(?=\s*$|\s+(?:plus|minus|equals|over|\)|$))/g, "d $1");
    return out.replace(/\s+/g, " ").trim();
  }
  // whole message -> text a voice can read: math spans become words, money stays money
  function speakable(text) {
    const segs = find(text);
    let out = segs.map(x => x.type === "math" ? " " + words(x.tex) + " " : loose(x.s)).join("");
    return out.replace(/[ \t]{2,}/g, " ").replace(/ +([.,;:!?])/g, "$1").trim();
  }
  // plain text that may still hold LaTeX (a chunk cut mid-formula, or bare \frac without $): only the obvious bits
  function loose(t) {
    if (!/\\[A-Za-z]|\\[()[\]]|\$(?!\d)|\^|_\{/.test(t)) return t;
    return t.replace(/\\[()[\]]|\$\$/g, " ").replace(/\$(?!\d)/g, " ")
      .replace(/(?:\\[A-Za-z]+(?:\s*\{[^{}]*\})*|[A-Za-z0-9)\]}]+\s*[\^_]\s*(?:\{[^{}]*\}|[A-Za-z0-9]))+/g, m => " " + words(m) + " ");
  }

  /* ---------- styles (one block; the app restyles later by editing this) ---------- */
  const CSS = `
  /* --- atelier-mathview --- */
  .am-tex.am-disp { display: block; overflow-x: auto; overflow-y: hidden; margin: 6px 0; }
  .am-tex .katex { font-size: 1.08em; }
  .am-tex.am-copied { outline: 1px dashed var(--violet, #b08ae6); outline-offset: 2px; }
  .am-card { --am-ink: var(--ink, #e4ddf2); --am-soft: var(--ink-soft, #c5badc); --am-dim: var(--ink-dim, #a89cc4);
    --am-accent: var(--violet, #b08ae6); --am-accent2: var(--violet-light, #d8c3f7); --am-good: var(--sage, #8bc9b0); --am-bad: var(--rose, #d98ba2);
    --am-warm: var(--amber, #f0b45c); --am-cool: var(--data, var(--violet-dim, #7b62a6)); --am-rule: var(--rule, rgba(176,138,230,.22));
    --am-rule2: var(--rule-strong, rgba(176,138,230,.42)); --am-bg: var(--surface, var(--paper-2, rgba(27,21,40,.78)));
    --am-mono: var(--font-mono, var(--mono, ui-monospace, Consolas, monospace));
    margin: 10px 0 4px; padding: 10px 12px; border: 1px solid var(--am-rule2); background: var(--am-bg); color: var(--am-ink); border-radius: 6px; font-size: 13.5px; }
  .am-card.am-compact { padding: 6px 8px; margin: 6px 0 2px; font-size: 12px; }
  .am-card .am-head { display: flex; align-items: center; gap: 8px; justify-content: space-between; font-family: var(--am-mono); font-size: 11px;
    letter-spacing: .06em; text-transform: uppercase; color: var(--am-dim); margin-bottom: 4px; }
  .am-card .am-tag { font-family: var(--am-mono); font-size: 10.5px; padding: 1px 6px; border: 1px solid var(--am-good); color: var(--am-good); border-radius: 9px; text-transform: none; letter-spacing: 0; }
  .am-card .am-answer { font-size: 1.12em; color: var(--am-accent2); padding: 2px 0 6px; overflow-x: auto; }
  .am-card ol.am-steps { margin: 4px 0; padding-left: 0; list-style: none; counter-reset: amstep; }
  .am-card ol.am-steps > li { border-top: 1px solid var(--am-rule); padding: 3px 0; }
  .am-card .am-step-h { all: unset; cursor: pointer; display: flex; gap: 8px; width: 100%; color: var(--am-soft); }
  .am-card .am-step-h::before { content: attr(data-n) "."; color: var(--am-accent); font-family: var(--am-mono); min-width: 1.6em; }
  .am-card .am-step-h:focus-visible { outline: 1px solid var(--am-accent); }
  .am-card .am-step-b { padding: 2px 0 4px 2.2em; }
  .am-card .am-why { color: var(--am-dim); font-size: .92em; }
  .am-card .am-row { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 6px; align-items: center; }
  .am-card .am-btn { all: unset; cursor: pointer; font-family: var(--am-mono); font-size: 11px; padding: 3px 9px; border: 1px solid var(--am-rule2); border-radius: 4px; color: var(--am-ink); }
  .am-card .am-btn:hover, .am-card .am-btn:focus-visible { border-color: var(--am-accent); color: var(--am-accent2); }
  .am-card .am-btn.am-on { border-color: var(--am-accent); color: var(--am-accent2); }
  .am-card .am-hint { margin-top: 6px; padding: 4px 8px; border-left: 2px solid var(--am-accent); color: var(--am-soft); }
  .am-card .am-note { color: var(--am-dim); font-size: .9em; }
  .am-card .am-err { color: var(--am-bad); font-size: .92em; }
  .am-plot canvas { display: block; width: 100%; height: 300px; touch-action: none; cursor: crosshair; border: 1px solid var(--am-rule); border-radius: 4px; }
  .am-plot.am-3d canvas { cursor: grab; }
  .am-plot.am-compact canvas { height: 150px; cursor: zoom-in; }
  .am-plot .am-title { color: var(--am-accent2); font-size: 12.5px; overflow-x: auto; white-space: nowrap; }
  .am-plot .am-read { font-family: var(--am-mono); font-size: 10.5px; color: var(--am-dim); min-height: 1.2em; }
  .am-modal { position: fixed; inset: 0; z-index: 9999; background: rgba(0,0,0,.55); display: flex; align-items: center; justify-content: center; }
  .am-modal > .am-card { width: min(920px, 94vw); max-height: 92vh; overflow: auto; }
  .am-modal .am-plot canvas { height: min(68vh, 620px); }
  /* --- end atelier-mathview --- */`;
  function ensureCss() {
    if (!D || D.getElementById("atelier-mathview-css")) return;
    const st = D.createElement("style"); st.id = "atelier-mathview-css"; st.textContent = CSS; (D.head || D.documentElement).appendChild(st);
  }

  /* ---------- small DOM helpers ---------- */
  function h(tag, cls, html) { const e = D.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; }
  async function post(url, body) {
    const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    let d = null; try { d = await r.json(); } catch { d = null; }
    if (!r.ok) { const e = new Error((d && d.error) || "HTTP " + r.status); e.status = r.status; throw e; }
    return d || {};
  }
  const mathOr = (tex, plain, display) => tex ? texHtml(tex, display) : esc(plain || "");

  /* ---------- steps card ---------- */
  function plottable(m, text) {
    if (!m || m.plottable === false) return false;
    if (m.plot || m.plottable === true) return true;
    const blob = `${text || ""} ${m.answer_text || ""}`;
    if (/\[\s*\[|\bmatrix\b|\beigen|\bdeterminant\b|\brref\b/i.test(blob)) return false;
    return /\bx\b|y\s*'|dy\s*\/\s*dx|\bsin|\bcos|\bexp|\bln\b|\^/.test(blob);
  }
  function mathCard(host, m, opts = {}) {
    if (!host || !m || typeof m !== "object") return null;
    ensureCss();
    const card = h("div", "am-card am-math" + (opts.compact ? " am-compact" : ""));
    const check = m.check;
    const verified = check && check !== "unverified" && (check === true || typeof check === "string" || (typeof check === "object" && check.ok !== false && check.verified !== false));
    const why = typeof check === "string" ? check : check && typeof check === "object" ? (check.note || check.method || check.how || "") : "";
    card.innerHTML = `<div class="am-head"><span>${esc(m.kind ? String(m.kind).replace(/_/g, " ") : "Answer")}</span>${verified ? `<span class="am-tag" title="${esc(why || "Checked")}">verified</span>` : ""}</div>
      <div class="am-answer">${mathOr(m.answer_latex, m.answer_text, true)}</div>`;
    const steps = Array.isArray(m.steps) ? m.steps.slice(0, 40) : [];
    if (steps.length) {
      const ol = h("ol", "am-steps");
      steps.forEach((st, k) => {
        const li = h("li");
        const btn = h("button", "am-step-h"); btn.type = "button"; btn.dataset.n = String(k + 1); btn.setAttribute("aria-expanded", "false");
        btn.textContent = (st && st.title) || `Step ${k + 1}`;
        const body = h("div", "am-step-b"); body.hidden = true;
        body.innerHTML = (st && st.latex ? texHtml(st.latex, true) : "") + (st && st.why ? `<div class="am-why">${esc(st.why)}</div>` : "");
        btn.addEventListener("click", () => { body.hidden = !body.hidden; btn.setAttribute("aria-expanded", String(!body.hidden)); if (!body.hidden) render(body); });
        li.append(btn, body); ol.appendChild(li);
      });
      card.appendChild(ol);
    }
    const problem = String(opts.text || m.problem || m.text || "").trim();
    const row = h("div", "am-row"), out = h("div");
    if (steps.length > 1) {
      const all = h("button", "am-btn", "Show all steps"); all.type = "button";
      all.addEventListener("click", () => {
        const open = all.classList.toggle("am-on"); all.textContent = open ? "Hide steps" : "Show all steps";
        card.querySelectorAll(".am-step-b").forEach(b => { b.hidden = !open; b.previousElementSibling.setAttribute("aria-expanded", String(open)); });
        if (open) render(card);
      });
      row.appendChild(all);
    }
    if (problem) {
      let level = 0;
      const hint = h("button", "am-btn", "Next hint"); hint.type = "button";
      hint.addEventListener("click", async () => {
        hint.disabled = true;
        try {
          const d = await post("/api/math/hint", { text: problem, level: ++level });
          const t = d.hint || d.text || d.reply || d.message || "";
          const tex = d.latex || d.hint_latex || "";
          if (!t && !tex) throw new Error("no hint");
          const box = h("div", "am-hint");
          box.innerHTML = (t ? esc(t) : "") + (tex ? texHtml(tex, true) : "");
          out.appendChild(box); render(box);
          if (d.last || d.done) { hint.textContent = "No more hints"; return; }
        } catch (e) {
          out.querySelector(".am-note") || out.appendChild(h("div", "am-note", e.status === 404 ? "Hints aren't available here yet." : "No hint just now."));
        }
        hint.disabled = false;
      });
      row.appendChild(hint);
    }
    if (plottable(m, problem)) {
      const g = h("button", "am-btn", "Graph it"); g.type = "button";
      g.addEventListener("click", async () => {
        g.disabled = true;
        const old = card.querySelector(".am-plot"); if (old) old.remove();
        try {
          const d = m.plot && m.plot.ok ? m.plot : await post("/api/math/plot", { text: problem, math: m });
          if (!d.ok) throw new Error(d.error || "Nothing to graph.");
          plotCard(out, d, { compact: opts.compact, onOpen: opts.onOpen, embedded: true });
        } catch (e) { out.appendChild(h("div", "am-err", esc(e.message || "Couldn't graph that."))); }
        g.disabled = false;
      });
      row.appendChild(g);
    }
    if (row.childElementCount) card.appendChild(row);
    card.appendChild(out);
    host.appendChild(card);
    render(card);
    return card;
  }

  /* ---------- plotting ---------- */
  function niceStep(span, target) {
    const raw = span / Math.max(1, target), p = Math.pow(10, Math.floor(Math.log10(raw))), f = raw / p;
    return (f < 1.5 ? 1 : f < 3.5 ? 2 : f < 7.5 ? 5 : 10) * p;
  }
  const fmt = v => { const a = Math.abs(v); if (a === 0) return "0"; if (a >= 1e4 || a < 1e-3) return v.toExponential(1); return String(+v.toFixed(a < 1 ? 3 : a < 10 ? 2 : 1)); };
  function colors(el) {
    const cs = getComputedStyle(el), g = n => (cs.getPropertyValue(n) || "").trim();
    return { ink: g("--am-ink") || "#e4ddf2", dim: g("--am-dim") || "#a89cc4", soft: g("--am-soft") || "#c5badc", accent: g("--am-accent") || "#b08ae6",
      accent2: g("--am-accent2") || "#d8c3f7", good: g("--am-good") || "#8bc9b0", bad: g("--am-bad") || "#d98ba2", warm: g("--am-warm") || "#f0b45c",
      cool: g("--am-cool") || "#7b62a6", rule: g("--am-rule") || "rgba(176,138,230,.22)", rule2: g("--am-rule2") || "rgba(176,138,230,.42)",
      mono: g("--am-mono") || "monospace" };
  }
  function rgb(c) { // css color -> [r,g,b] via a 1px canvas
    const cv = rgb.cv || (rgb.cv = D.createElement("canvas")); cv.width = cv.height = 1;
    const x = cv.getContext("2d"); x.clearRect(0, 0, 1, 1); x.fillStyle = "#000"; x.fillStyle = c; x.fillRect(0, 0, 1, 1);
    const d = x.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2]];
  }
  const mix = (a, b, t) => [0, 1, 2].map(i => Math.round(a[i] + (b[i] - a[i]) * t));
  const css = (c, a = 1) => `rgba(${c[0]},${c[1]},${c[2]},${a})`;

  function sizeCanvas(cv) {
    const r = cv.getBoundingClientRect(), dpr = Math.min(3, (W && W.devicePixelRatio) || 1);
    const w = Math.max(120, Math.round(r.width || 480)), hh = Math.max(90, Math.round(r.height || 300));
    if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(hh * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(hh * dpr); }
    const ctx = cv.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { ctx, w, h: hh };
  }

  // 2D frame: maps data to pixels, draws grid / axes / tick labels
  function frame2d(ctx, w, hh, xr, yr, C, opts) {
    const m = opts.compact ? { l: 26, r: 6, t: 6, b: 16 } : { l: 44, r: 12, t: 10, b: 26 };
    let [x0, x1] = xr, [y0, y1] = yr;
    const pw = w - m.l - m.r, ph = hh - m.t - m.b;
    if (opts.equal) { // same scale both ways
      const sx = (x1 - x0) / pw, sy = (y1 - y0) / ph, s = Math.max(sx, sy), cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
      x0 = cx - s * pw / 2; x1 = cx + s * pw / 2; y0 = cy - s * ph / 2; y1 = cy + s * ph / 2;
    }
    const X = x => m.l + (x - x0) / (x1 - x0) * pw, Y = y => m.t + (1 - (y - y0) / (y1 - y0)) * ph;
    const inv = (px, py) => [x0 + (px - m.l) / pw * (x1 - x0), y0 + (1 - (py - m.t) / ph) * (y1 - y0)];
    ctx.clearRect(0, 0, w, hh);
    ctx.font = `${opts.compact ? 9 : 10.5}px ${C.mono}`; ctx.lineWidth = 1;
    const sx = niceStep(x1 - x0, opts.compact ? 4 : 8), sy = niceStep(y1 - y0, opts.compact ? 3 : 6);
    ctx.strokeStyle = C.rule; ctx.fillStyle = C.dim; ctx.textAlign = "center"; ctx.textBaseline = "top";
    for (let v = Math.ceil(x0 / sx) * sx; v <= x1 + 1e-9; v += sx) {
      const px = Math.round(X(v)) + 0.5; ctx.beginPath(); ctx.moveTo(px, m.t); ctx.lineTo(px, m.t + ph); ctx.stroke();
      ctx.fillText(fmt(Math.abs(v) < sx * 1e-6 ? 0 : v), px, m.t + ph + 3);
    }
    ctx.textAlign = "right"; ctx.textBaseline = "middle";
    for (let v = Math.ceil(y0 / sy) * sy; v <= y1 + 1e-9; v += sy) {
      const py = Math.round(Y(v)) + 0.5; ctx.beginPath(); ctx.moveTo(m.l, py); ctx.lineTo(m.l + pw, py); ctx.stroke();
      ctx.fillText(fmt(Math.abs(v) < sy * 1e-6 ? 0 : v), m.l - 4, py);
    }
    ctx.strokeStyle = C.rule2; ctx.lineWidth = 1.2;
    if (x0 <= 0 && x1 >= 0) { ctx.beginPath(); ctx.moveTo(X(0), m.t); ctx.lineTo(X(0), m.t + ph); ctx.stroke(); }
    if (y0 <= 0 && y1 >= 0) { ctx.beginPath(); ctx.moveTo(m.l, Y(0)); ctx.lineTo(m.l + pw, Y(0)); ctx.stroke(); }
    ctx.strokeRect(m.l + 0.5, m.t + 0.5, pw, ph);
    if (!opts.compact && opts.labels) {
      ctx.fillStyle = C.dim; ctx.textAlign = "right"; ctx.textBaseline = "bottom"; ctx.fillText(opts.labels[0] || "x", m.l + pw - 2, m.t + ph - 2);
      ctx.textAlign = "left"; ctx.textBaseline = "top"; ctx.fillText(opts.labels[1] || "y", m.l + 3, m.t + 2);
    }
    ctx.save(); ctx.beginPath(); ctx.rect(m.l, m.t, pw, ph); ctx.clip();
    return { X, Y, inv, box: [m.l, m.t, pw, ph], x0, x1, y0, y1 };
  }
  function polyline(ctx, F, pts) {
    let pen = false; ctx.beginPath();
    for (const p of pts) {
      if (!p || p[0] == null || p[1] == null) { pen = false; continue; }
      const px = F.X(p[0]), py = F.Y(p[1]);
      if (pen) ctx.lineTo(px, py); else { ctx.moveTo(px, py); pen = true; }
    }
    ctx.stroke();
  }
  function arrow(ctx, x1, y1, x2, y2, head) {
    ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
    const a = Math.atan2(y2 - y1, x2 - x1), L = Math.min(head, Math.hypot(x2 - x1, y2 - y1) * 0.5);
    if (L < 1.2) return;
    ctx.beginPath(); ctx.moveTo(x2, y2); ctx.lineTo(x2 - L * Math.cos(a - 0.45), y2 - L * Math.sin(a - 0.45));
    ctx.lineTo(x2 - L * Math.cos(a + 0.45), y2 - L * Math.sin(a + 0.45)); ctx.closePath(); ctx.fill();
  }
  const SERIES = C => [C.accent, C.good, C.warm, C.bad, C.accent2, C.cool];

  function draw2d(cv, d, st, opts) {
    const { ctx, w, h: hh } = sizeCanvas(cv), C = colors(cv);
    const F = frame2d(ctx, w, hh, d.x || [-1, 1], d.y || [-1, 1], C, { compact: opts.compact, equal: d.equal || d.kind === "phase" || d.kind === "vector", labels: [d.xlabel, d.ylabel] });
    st.F = F;
    const lw = opts.compact ? 1.4 : 2;
    if (d.segments) {
      ctx.strokeStyle = C.soft; ctx.globalAlpha = 0.7; ctx.lineWidth = 1.1;
      ctx.beginPath();
      for (const s of d.segments) { ctx.moveTo(F.X(s[0]), F.Y(s[1])); ctx.lineTo(F.X(s[2]), F.Y(s[3])); }
      ctx.stroke(); ctx.globalAlpha = 1;
    }
    if (d.arrows) {
      const lo = rgb(C.cool), hi = rgb(C.warm);
      ctx.lineWidth = 1.1;
      for (const a of d.arrows) {
        const c = css(mix(lo, hi, Math.max(0, Math.min(1, a[4] || 0))), d.kind === "phase" ? 0.55 : 0.9);
        ctx.strokeStyle = c; ctx.fillStyle = c;
        arrow(ctx, F.X(a[0] - a[2] / 2), F.Y(a[1] - a[3] / 2), F.X(a[0] + a[2] / 2), F.Y(a[1] + a[3] / 2), opts.compact ? 3 : 5);
      }
    }
    const trajs = (d.trajectories || []).concat(st.extra || []);
    if (trajs.length) {
      ctx.strokeStyle = C.accent2; ctx.lineWidth = lw * 0.8;
      for (const t of trajs) polyline(ctx, F, t);
      ctx.fillStyle = C.accent2;
      for (const t of st.extra || []) if (t.seed) { ctx.beginPath(); ctx.arc(F.X(t.seed[0]), F.Y(t.seed[1]), 3, 0, 7); ctx.fill(); }
    }
    const pal = SERIES(C);
    (d.series || []).forEach((s, k) => { ctx.strokeStyle = pal[k % pal.length]; ctx.lineWidth = lw; ctx.lineJoin = "round"; polyline(ctx, F, s.points || []); });
    ctx.restore();
    if (!opts.compact && (d.series || []).length > 1) {
      ctx.font = `10.5px ${C.mono}`; ctx.textAlign = "left"; ctx.textBaseline = "top";
      (d.series || []).forEach((s, k) => { ctx.fillStyle = pal[k % pal.length]; ctx.fillText("— " + String(s.label).slice(0, 40), F.box[0] + 6, F.box[1] + 4 + k * 13); });
    }
  }

  // contour map: shaded cells + marching-squares level lines
  function drawContour(cv, d, st, opts) {
    const { ctx, w, h: hh } = sizeCanvas(cv), C = colors(cv), g = d.grid;
    const F = frame2d(ctx, w, hh, d.x, d.y, C, { compact: opts.compact, labels: ["x", "y"] });
    st.F = F;
    const [z0, z1] = d.z || [0, 1], lo = rgb(C.cool), hi = rgb(C.warm), xs = g.xs, ys = g.ys, Z = g.z;
    const nx = xs.length, ny = ys.length, span = (z1 - z0) || 1;
    for (let j = 0; j < ny - 1; j++) for (let i = 0; i < nx - 1; i++) {
      const v = [Z[j][i], Z[j][i + 1], Z[j + 1][i], Z[j + 1][i + 1]].filter(q => q != null);
      if (!v.length) continue;
      const t = Math.max(0, Math.min(1, (v.reduce((a, b) => a + b, 0) / v.length - z0) / span));
      ctx.fillStyle = css(mix(lo, hi, t), 0.55);
      const xa = F.X(xs[i]), xb = F.X(xs[i + 1]), ya = F.Y(ys[j]), yb = F.Y(ys[j + 1]);
      ctx.fillRect(Math.min(xa, xb), Math.min(ya, yb), Math.abs(xb - xa) + 0.6, Math.abs(yb - ya) + 0.6);
    }
    const levels = opts.compact ? 7 : 12;
    ctx.strokeStyle = C.ink; ctx.globalAlpha = 0.75; ctx.lineWidth = 1;
    for (let L = 1; L < levels; L++) {
      const c = z0 + span * L / levels;
      ctx.beginPath();
      for (let j = 0; j < ny - 1; j++) for (let i = 0; i < nx - 1; i++) {
        const a = Z[j][i], b = Z[j][i + 1], cc = Z[j + 1][i + 1], dd = Z[j + 1][i];
        if (a == null || b == null || cc == null || dd == null) continue;
        const pts = [];
        const edge = (va, vb, xa, ya, xb, yb) => { if ((va < c) !== (vb < c)) { const t = (c - va) / (vb - va); pts.push([xa + (xb - xa) * t, ya + (yb - ya) * t]); } };
        edge(a, b, xs[i], ys[j], xs[i + 1], ys[j]); edge(b, cc, xs[i + 1], ys[j], xs[i + 1], ys[j + 1]);
        edge(cc, dd, xs[i + 1], ys[j + 1], xs[i], ys[j + 1]); edge(dd, a, xs[i], ys[j + 1], xs[i], ys[j]);
        for (let k = 0; k + 1 < pts.length; k += 2) { ctx.moveTo(F.X(pts[k][0]), F.Y(pts[k][1])); ctx.lineTo(F.X(pts[k + 1][0]), F.Y(pts[k + 1][1])); }
      }
      ctx.stroke();
    }
    ctx.globalAlpha = 1; ctx.restore();
  }

  // 3D surface: painter's algorithm over grid cells, shaded by height and light, wire on top
  function draw3d(cv, d, st, opts) {
    const { ctx, w, h: hh } = sizeCanvas(cv), C = colors(cv), g = d.grid;
    ctx.clearRect(0, 0, w, hh);
    const xs = g.xs, ys = g.ys, Z = g.z, nx = xs.length, ny = ys.length;
    const [x0, x1] = d.x, [y0, y1] = d.y, [z0, z1] = d.z || [-1, 1];
    const zs = (z1 - z0) || 1;
    const nxp = i => (xs[i] - x0) / (x1 - x0) * 2 - 1, nyp = j => (ys[j] - y0) / (y1 - y0) * 2 - 1;
    const nzp = z => ((z - z0) / zs * 2 - 1) * 0.75;
    const cy = Math.cos(st.yaw), sy = Math.sin(st.yaw), cp = Math.cos(st.pitch), sp = Math.sin(st.pitch);
    const scale = Math.min(w, hh) * 0.34 * st.zoom, ox = w / 2, oy = hh / 2 + (opts.compact ? 4 : 8);
    const proj = (x, y, z) => { // world (x right, y back, z up) -> screen + depth
      const rx = x * cy - y * sy, ry = x * sy + y * cy;
      const sy2 = ry * sp + z * cp, depth = ry * cp - z * sp;
      return [ox + rx * scale, oy - sy2 * scale, depth];
    };
    const P = [];
    for (let j = 0; j < ny; j++) { P.push([]); for (let i = 0; i < nx; i++) P[j].push(Z[j][i] == null ? null : proj(nxp(i), nyp(j), nzp(Z[j][i]))); }
    // box + axes
    ctx.lineWidth = 1; ctx.strokeStyle = C.rule;
    const corners = [[-1, -1], [1, -1], [1, 1], [-1, 1]];
    ctx.beginPath();
    corners.forEach(([a, b], k) => { const p = proj(a, b, -0.75); if (k) ctx.lineTo(p[0], p[1]); else ctx.moveTo(p[0], p[1]); });
    ctx.closePath(); ctx.stroke();
    for (const [a, b] of corners) { const p = proj(a, b, -0.75), q = proj(a, b, 0.75); ctx.beginPath(); ctx.moveTo(p[0], p[1]); ctx.lineTo(q[0], q[1]); ctx.stroke(); }
    const cells = [], light = [0.35, -0.45, 0.82], lo = rgb(C.cool), hi = rgb(C.warm);
    for (let j = 0; j < ny - 1; j++) for (let i = 0; i < nx - 1; i++) {
      const a = P[j][i], b = P[j][i + 1], c = P[j + 1][i + 1], e = P[j + 1][i];
      if (!a || !b || !c || !e) continue;
      const za = Z[j][i], zb = Z[j][i + 1], zc = Z[j + 1][i + 1], ze = Z[j + 1][i];
      const dx = 2 / (nx - 1), dy = 2 / (ny - 1);
      const gx = (nzp(zb) - nzp(za) + nzp(zc) - nzp(ze)) / (2 * dx), gy = (nzp(ze) - nzp(za) + nzp(zc) - nzp(zb)) / (2 * dy);
      const nl = Math.hypot(gx, gy, 1), dot = Math.abs((-gx * light[0] - gy * light[1] + light[2]) / nl);
      const t = Math.max(0, Math.min(1, ((za + zb + zc + ze) / 4 - z0) / zs));
      cells.push([(a[2] + b[2] + c[2] + e[2]) / 4, a, b, c, e, t, 0.45 + 0.55 * dot]);
    }
    cells.sort((p, q) => q[0] - p[0]);
    const wire = css(rgb(C.ink), opts.compact ? 0.12 : 0.18);
    for (const [, a, b, c, e, t, sh] of cells) {
      const col = mix(lo, hi, t).map(v => Math.round(v * sh));
      ctx.fillStyle = css(col, 0.94); ctx.strokeStyle = wire;
      ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.lineTo(c[0], c[1]); ctx.lineTo(e[0], e[1]); ctx.closePath();
      ctx.fill(); ctx.stroke();
    }
    if (!opts.compact) {
      ctx.fillStyle = C.dim; ctx.font = `10.5px ${C.mono}`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      const lx = proj(1.18, -1, -0.75), ly = proj(1, 1.18, -0.75), lz = proj(-1, -1, 0.9);
      ctx.fillText(`x ${fmt(x0)}..${fmt(x1)}`, lx[0], lx[1]); ctx.fillText(`y ${fmt(y0)}..${fmt(y1)}`, ly[0], ly[1]);
      ctx.fillText(`z ${fmt(z0)}..${fmt(z1)}`, lz[0], lz[1]);
    }
  }

  function plotCard(host, d, opts = {}) {
    if (!host || !d || !d.ok) return null;
    ensureCss();
    const isSurf = d.kind === "surface";
    const card = h("div", "am-card am-plot" + (opts.compact ? " am-compact" : "") + (isSurf && d.view !== "contour" ? " am-3d" : ""));
    if (opts.embedded) card.style.margin = "8px 0 0";
    const title = h("div", "am-title");
    title.innerHTML = d.latex ? texHtml(d.latex, false) : esc(d.title || "");
    const cv = h("canvas"); cv.setAttribute("role", "img"); cv.setAttribute("aria-label", d.text || d.title || "plot");
    const read = h("div", "am-read");
    card.append(title, cv);
    const st = { yaw: -0.7, pitch: 0.55, zoom: 1, view: isSurf ? (d.view || "3d") : "2d", extra: [] };
    const paint = () => {
      if (!cv.isConnected) return;
      if (st.view === "3d") draw3d(cv, d, st, opts); else if (st.view === "contour") drawContour(cv, d, st, opts); else draw2d(cv, d, st, opts);
    };
    if (!opts.compact) {
      card.appendChild(read);
      const row = h("div", "am-row");
      if (isSurf) {
        const b3 = h("button", "am-btn", "3D"), bc = h("button", "am-btn", "Contour");
        const sync = () => { b3.classList.toggle("am-on", st.view === "3d"); bc.classList.toggle("am-on", st.view === "contour"); card.classList.toggle("am-3d", st.view === "3d"); };
        b3.type = bc.type = "button";
        b3.onclick = () => { st.view = "3d"; sync(); paint(); }; bc.onclick = () => { st.view = "contour"; sync(); paint(); };
        const rs = h("button", "am-btn", "Reset view"); rs.type = "button"; rs.onclick = () => { st.yaw = -0.7; st.pitch = 0.55; st.zoom = 1; paint(); };
        row.append(b3, bc, rs); sync();
      }
      if (d.kind === "slope" || d.kind === "phase") {
        const clr = h("button", "am-btn", "Clear solutions"); clr.type = "button"; clr.onclick = () => { st.extra = []; paint(); };
        row.appendChild(clr);
        read.textContent = "Click to draw the solution through a point.";
      }
      if (row.childElementCount) card.appendChild(row);
    }
    host.appendChild(card);
    render(title);
    // interaction
    if (opts.compact) {
      cv.title = "Open in the studio";
      cv.addEventListener("click", e => { e.stopPropagation(); if (opts.onOpen) opts.onOpen(d); });
    } else {
      let drag = null;
      cv.addEventListener("pointerdown", e => { if (st.view !== "3d") return; drag = [e.clientX, e.clientY]; cv.setPointerCapture(e.pointerId); cv.style.cursor = "grabbing"; });
      cv.addEventListener("pointermove", e => {
        if (drag && st.view === "3d") {
          st.yaw += (e.clientX - drag[0]) * 0.01; st.pitch = Math.max(-1.45, Math.min(1.45, st.pitch + (e.clientY - drag[1]) * 0.01));
          drag = [e.clientX, e.clientY]; paint(); return;
        }
        if (st.view !== "3d" && st.F) {
          const r = cv.getBoundingClientRect(), [x, y] = st.F.inv(e.clientX - r.left, e.clientY - r.top);
          read.textContent = `x ${fmt(x)}   y ${fmt(y)}`;
        }
      });
      const end = e => { if (drag) { drag = null; cv.style.cursor = ""; try { cv.releasePointerCapture(e.pointerId); } catch { /* gone */ } } };
      cv.addEventListener("pointerup", end); cv.addEventListener("pointercancel", end);
      cv.addEventListener("wheel", e => { if (st.view !== "3d") return; e.preventDefault(); st.zoom = Math.max(0.4, Math.min(3, st.zoom * (e.deltaY < 0 ? 1.1 : 0.9))); paint(); }, { passive: false });
      if (d.kind === "slope" || d.kind === "phase") {
        cv.addEventListener("click", async e => {
          if (!st.F || !d.ask) return;
          const r = cv.getBoundingClientRect(), seed = st.F.inv(e.clientX - r.left, e.clientY - r.top);
          try {
            const res = await post("/api/math/plot", { text: d.ask, seeds: [seed] });
            for (const t of res.trajectories || []) { t.seed = seed; st.extra.push(t); }
            paint();
          } catch (err) { read.textContent = "Couldn't draw that solution."; }
        });
      }
    }
    requestAnimationFrame(paint);
    if (W && W.ResizeObserver) { const ro = new ResizeObserver(() => { if (!cv.isConnected) { ro.disconnect(); return; } paint(); }); ro.observe(cv); }
    return card;
  }

  /* ---------- chat glue ---------- */
  function pick(done, meta) {
    const all = [done || {}, meta || {}];
    let plot = null, math = null;
    for (const p of all) {
      if (!plot && p.plot && p.plot.ok) plot = p.plot;
      if (!plot) for (const ua of p.ui_actions || []) if (ua && ua.type === "plot" && ua.plot && ua.plot.ok) { plot = ua.plot; break; }
      if (!math && p.math && typeof p.math === "object" && (p.math.answer_text || p.math.answer_latex || (p.math.steps || []).length)) math = p.math;
    }
    return { plot, math };
  }
  // after a chat reply is written: typeset it and add the steps / plot cards under it
  function chatDone(bodyEl, done, meta, opts = {}) {
    if (!bodyEl) return null;
    render(bodyEl);
    const { plot, math } = pick(done, meta);
    if (!plot && !math) return null;
    const host = h("div", "am-host");
    bodyEl.insertAdjacentElement("afterend", host);
    if (math) mathCard(host, math, opts);
    if (plot) plotCard(host, plot, opts);
    return host;
  }
  function modal(build) {
    ensureCss();
    const old = D.querySelector(".am-modal"); if (old) old.remove();
    const m = h("div", "am-modal"); m.tabIndex = -1;
    const close = () => { m.remove(); D.removeEventListener("keydown", key); };
    const key = e => { if (e.key === "Escape") close(); };
    m.addEventListener("click", e => { if (e.target === m) close(); });
    D.addEventListener("keydown", key);
    const shell = h("div", "am-card");
    const head = h("div", "am-head", "<span>Graph</span>");
    const x = h("button", "am-btn", "Close"); x.type = "button"; x.onclick = close; head.appendChild(x);
    shell.appendChild(head); m.appendChild(shell); D.body.appendChild(m);
    build(shell); m.focus();
    return m;
  }
  async function openLast() {
    try { if (location.hash === "#plot") history.replaceState(null, "", location.pathname + location.search); } catch { /* fine */ }
    let d = null;
    try { d = await (await fetch("/api/math/plot/last")).json(); } catch { d = null; }
    modal(shell => {
      if (d && d.ok) { const pc = plotCard(shell, d, {}); if (pc) { pc.style.border = "0"; pc.style.padding = "0"; } }
      else shell.appendChild(h("div", "am-note", "Nothing to show yet. Ask me to plot something first."));
    });
  }
  // a small live preview under a textarea (reader notes) whenever it holds math
  function notesPreview(ta) {
    if (!ta || ta._amPrev) return;
    const box = h("div", "am-notes-preview"); box.style.cssText = "margin-top:6px;font-size:14px;line-height:1.5;white-space:pre-wrap;";
    ta._amPrev = box; ta.insertAdjacentElement("afterend", box);
    let t = 0;
    const upd = () => { const v = ta.value || ""; if (!hasMath(v)) { box.hidden = true; return; } box.hidden = false; box.textContent = v; render(box); };
    ta.addEventListener("input", () => { clearTimeout(t); t = setTimeout(upd, 250); });
    upd();
  }

  const API = { find, hasMath, md, render, load, texHtml, words, texWords: words, speakable, mathCard, plotCard, chatDone, pick, openLast, notesPreview, CSS,
    _draw: { draw2d, draw3d, drawContour } };
  if (W) W.AtelierMath = API;
  if (typeof module !== "undefined" && module.exports) module.exports = API;
})(this);
