/* Atelier library round 2: read anything (fetch OA PDF, open at page), reading trail, course shelves, pinned answers,
   explain it back, math checker, study session buddy, XP missions + unlocks, new on arXiv, handout OCR, answer feedback. */
(() => {
  if (window.__STATIC_PAPERS__ || location.protocol === "file:") return;
  const $ = id => document.getElementById(id);
  const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const toast = m => (typeof showToast === "function" ? showToast(m) : console.log(m));
  async function api(path, body) {
    const r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || j.why || `HTTP ${r.status}`);
    return j;
  }
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const L = { course: "", courses: [], session: null, tickT: null, readT: null };

  /* ---------- Read anything: fetch the OA PDF in the background, open at the cited page, log the trail ---------- */
  function wrapReader() {
    const orig = window.openReader;
    if (typeof orig !== "function" || orig.__lib2) return false;
    const wrapped = async function (id, page = null, mode = null) {
      let st = null;
      try { st = await api("/api/lib2/read", { paper_id: id, page }); } catch {}
      if (!page && st && st.resume_page) page = Number(st.resume_page);  // reopen where you left off
      L.readPid = id; L.readPage = page || null;
      if (st && ["queued", "downloading", "indexing"].includes(st.state)) {
        toast("Fetching the open-access PDF…");
        for (let i = 0; i < 80; i++) {
          await sleep(1500);
          try { st = await api(`/api/lib2/read/status?id=${id}`); } catch { break; }
          if (!["queued", "downloading", "indexing"].includes(st.state)) break;
        }
        if (st.state === "ready") toast("PDF ready");
        else if (st.state === "failed") toast(st.why || "Couldn't fetch that PDF");
      } else if (st && st.state === "failed" && st.why && !/no open-access/.test(st.why)) toast(st.why);
      await orig(id, page, mode);
      const fr = document.querySelector("#readerStage iframe.pdf-frame, .reader-stage iframe.pdf-frame");
      if (fr && page) fr.src = fr.src.replace(/#.*$/, "") + `#page=${Number(page)}&view=FitH`;
    };
    wrapped.__lib2 = true;
    window.openReader = wrapped;
    return true;
  }
  function currentReaderPage() {
    const stage = document.querySelector(".reader-backdrop.open #readerStage") || document.querySelector(".reader-backdrop.open .reader-stage");
    if (!stage) return null;
    const top = stage.getBoundingClientRect().top;
    const blocks = [...stage.querySelectorAll(".text-page-block[data-page]")];
    const vis = blocks.find(b => b.getBoundingClientRect().bottom > top + 40);
    return vis ? Number(vis.dataset.page) : null;
  }
  function trackReading() {
    clearInterval(L.readT);
    L.readT = setInterval(() => {
      const open = document.querySelector(".reader-backdrop.open");
      const p = (typeof state !== "undefined" && state.readerPaper) || null;
      if (!open || !p || document.hidden || p._isCaseStudy) return;
      // Text view tells us the page on screen; the PDF view can't, so keep the page it was opened at.
      let pg = currentReaderPage();
      if (pg) { L.readPid = p.id; L.readPage = pg; } else if (L.readPid === p.id) pg = L.readPage;
      api("/api/lib2/trail", { paper_id: p.id, page: pg, seconds: 30 }).catch(() => {});
    }, 30000);
  }
  function openFromUrl() {
    const u = new URL(location.href), id = Number(u.searchParams.get("read"));
    if (!id) return;
    const pg = Number(u.searchParams.get("page")) || null;
    history.replaceState(null, "", location.pathname);
    setTimeout(() => window.openReader && window.openReader(id, pg, pg ? "text" : null), 600);
  }

  /* ---------- Answer feedback on chat replies (Learn from me) ---------- */
  function addFeedback(msg) {
    if (msg.__fb || !msg.classList.contains("assistant")) return;
    const role = msg.querySelector(".jarvis-msg-role");
    if (!role) return;
    msg.__fb = true;
    const box = document.createElement("span");
    box.className = "lib2-fb";
    box.style.cssText = "margin-left:6px;display:inline-flex;gap:4px;";
    box.innerHTML = `<button type="button" class="btn" data-v="up" title="Good answer" style="padding:0 6px;font-size:10px;">Good</button>`
      + `<button type="button" class="btn" data-v="down" title="Not what I meant" style="padding:0 6px;font-size:10px;">Not quite</button>`;
    role.appendChild(box);
    box.addEventListener("click", async e => {
      const b = e.target.closest("[data-v]"); if (!b) return;
      let prev = msg.previousElementSibling;
      while (prev && !prev.classList.contains("user")) prev = prev.previousElementSibling;
      const question = prev?.querySelector(".jarvis-msg-body")?.textContent || "";
      const answer = msg.querySelector(".jarvis-msg-body")?.textContent || "";
      let correction = "";
      if (b.dataset.v === "down") {
        correction = prompt("No, I meant… (optional, helps Atelier learn)") || "";
      }
      try {
        await api("/api/lib2/feedback", { verdict: b.dataset.v, question, answer, correction });
        box.innerHTML = `<span class="hl-sub" style="font-size:10px;">${b.dataset.v === "up" ? "Noted" : "Noted, thanks"}</span>`;
      } catch (err) { toast(err.message); }
    });
  }
  function watchChat() {
    const feed = $("jarvisFeed"); if (!feed) return;
    feed.querySelectorAll(".jarvis-msg.assistant").forEach(addFeedback);
    new MutationObserver(ms => ms.forEach(m => m.addedNodes.forEach(n => n.nodeType === 1 && n.classList?.contains("jarvis-msg") && setTimeout(() => addFeedback(n), 50))))
      .observe(feed, { childList: true });
  }

  /* ---------- Study panel ---------- */
  const cite = (pid, page, title) => `<span class="study-cite lib2-cite" data-paper="${pid}" data-page="${page || ""}">${esc(title)} · p. ${esc(page || "?")}</span>`;
  function section(id, title, sub, body) {
    return `<section id="${id}"><div class="chapter-heading"><h2>${title}</h2><span>${sub}</span></div><div style="margin-top:12px;">${body}</div></section>`;
  }
  function buildPanel() {
    const m = $("lib2Mount"); if (!m || m.dataset.ready) return;
    m.dataset.ready = "1";
    m.innerHTML = [
      section("lib2Courses", "Course <em>Shelves</em>", `<span id="lib2CourseSub"></span>`, `
        <div class="mode-switch" id="lib2CourseChips" style="flex-wrap:wrap;"></div>
        <div id="lib2Shelf" class="hl-sub" style="margin-top:8px;"></div>
        <div class="study-row">
          <input id="lib2CourseQ" type="text" placeholder="Search this course (or the whole library)" aria-label="Search course" />
          <button type="button" class="btn" id="lib2CourseSearch">Search</button>
        </div>
        <div id="lib2SearchOut"></div>
        <div class="study-row">
          <button type="button" class="btn btn-primary" id="lib2QuizCourse">Quiz this course</button>
          <button type="button" class="btn" id="lib2DeckCourse" title="Cards from definitions, theorems and worked examples">Definition &amp; theorem deck</button>
          <label class="hl-sub"><input type="checkbox" id="lib2ReviewCourse" /> review only this course</label>
        </div>
        <details><summary class="hl-sub">Add a course</summary>
          <div class="study-row"><input id="lib2NewCourse" type="text" placeholder="Course name" /><input id="lib2NewCode" type="text" placeholder="Code" style="width:90px;" />
          <input id="lib2NewSub" type="text" placeholder="Library subtopic (optional)" /><button type="button" class="btn" id="lib2AddCourse">Add</button></div>
          <div class="study-row"><input id="lib2AddWorkId" type="number" placeholder="Work id" style="width:100px;" /><input id="lib2AddWorkCh" type="text" placeholder="Chapters, e.g. Ch. 1-4" />
          <button type="button" class="btn" id="lib2AddWork">Shelve work</button></div>
        </details>`),
      section("lib2Ask", "Ask the <em>Library</em>", "Every claim cites a page", `
        <div class="study-row"><input id="lib2AskQ" type="text" placeholder="What does my library say about…" aria-label="Question" />
        <button type="button" class="btn btn-primary" id="lib2AskBtn">Ask</button></div><div id="lib2AskOut"></div>`),
      section("lib2Explain", "Explain it <em>Back</em>", "Gaps become cards", `
        <input id="lib2ExTopic" type="text" placeholder="What are you explaining? e.g. Green's theorem" aria-label="Topic" />
        <textarea id="lib2ExText" rows="4" placeholder="Explain it in your own words, like you're teaching it." style="width:100%;margin-top:6px;"></textarea>
        <div class="study-row"><button type="button" class="btn btn-primary" id="lib2ExBtn">Check my explanation</button></div><div id="lib2ExOut"></div>`),
      section("lib2Math", "Step <em>Checker</em>", `<span id="lib2MathAvail"></span>`, `
        <textarea id="lib2Steps" rows="4" placeholder="One step per line, e.g.&#10;(x+1)^2&#10;x^2 + 2x + 1" style="width:100%;font-family:var(--font-mono);"></textarea>
        <div class="study-row"><button type="button" class="btn btn-primary" id="lib2CheckBtn">Check steps</button>
          <select id="lib2Task" style="width:auto;"></select><input id="lib2Expr" type="text" placeholder="y'' + y = 0   or   [[1,2],[3,4]]" />
          <button type="button" class="btn" id="lib2SolveBtn">Run</button></div><div id="lib2MathOut"></div>`),
      section("lib2Trail", "Reading <em>Trail</em>", `<span id="lib2WeekMin"></span>`, `
        <div id="lib2Resume"></div><div class="study-row"><button type="button" class="btn" id="lib2Digest">Write weekly digest to today's note</button></div>`),
      section("lib2Arxiv", "New on <em>arXiv</em>", "Ranked against your library", `<div id="lib2ArxivOut" class="hl-sub">Loading…</div>
        <div class="study-row"><button type="button" class="btn" id="lib2ArxivRefresh">Check now</button></div>`),
      section("lib2Handout", "Scanned <em>Handouts</em>", `<span id="lib2OcrState"></span>`, `
        <div class="study-row"><input type="file" id="lib2File" accept="image/*,.pdf" /><input id="lib2HTitle" type="text" placeholder="Title" />
        <button type="button" class="btn" id="lib2OcrBtn">OCR into course notes</button></div><div id="lib2OcrOut" class="hl-sub"></div>`),
    ].join("");
    const a = $("lib2AsideMount");
    if (a) a.innerHTML = `
      <div class="notes-label">Study Session</div>
      <div class="ledger-block" id="lib2Sess"></div>
      <div class="study-row"><select id="lib2SessMin" style="width:auto;"><option>25</option><option>45</option><option>60</option><option>90</option></select>
        <button type="button" class="btn btn-primary" id="lib2SessBtn">Start</button></div>
      <div class="notes-label">Daily Missions</div><div class="ledger-block" id="lib2Missions"></div>
      <div class="notes-label">Unlocks</div><div class="ledger-block" id="lib2Unlocks"></div>
      <div class="notes-label">Learning from you</div><div class="ledger-block hl-sub" id="lib2Fb"></div>`;
    wirePanel();
  }

  function renderHits(r, el) {
    const hits = r.hits || [];
    el.innerHTML = (r.in_library ? "" : `<p class="hl-sub" style="color:var(--violet);">${esc(r.message || "Not in your library.")}</p>`)
      + hits.slice(0, 6).map(h => `<div class="hl-item"><span class="hl-badge">MATCH ${h.match_pct ?? Math.round((h.relevance || 0) * 100)}%</span>${cite(h.paper_id, h.page_number, h.title)}
        <div class="hl-sub" style="margin-top:4px;">${esc((h.text || "").slice(0, 240))}…</div></div>`).join("");
  }
  async function loadCourses() {
    try {
      const r = await api("/api/lib2/courses");
      L.courses = r.courses || [];
      $("lib2CourseChips").innerHTML = `<button type="button" class="mode-btn ${L.course ? "" : "active"}" data-c="">Whole library</button>`
        + L.courses.map(c => `<button type="button" class="mode-btn ${L.course === c.slug ? "active" : ""}" data-c="${esc(c.slug)}" style="${c.color ? `border-color:${esc(c.color)};` : ""}">${esc(c.name)}${c.due ? ` · ${c.due}` : ""}</button>`).join("");
      renderShelf();
    } catch (e) { $("lib2Shelf").textContent = e.message; }
  }
  function renderShelf() {
    const c = L.courses.find(x => x.slug === L.course);
    $("lib2CourseSub").textContent = c ? `${c.code || ""} ${c.term || ""}`.trim() : `${L.courses.length} shelves`;
    $("lib2Shelf").innerHTML = !c ? "Pick a shelf to scope search, quizzes, decks and review."
      : (c.works.length ? c.works.map(w => `<div>${w.role === "textbook" ? "📘" : "·"} <a href="#" class="lib2-open" data-id="${w.id}">${esc(w.title)}</a>${w.chapters ? ` <span class="hl-sub">— ${esc(w.chapters)}</span>` : ""}${w.chunks ? "" : ` <em>(not indexed: open it to fetch)</em>`}</div>`).join("")
        : "No works on this shelf yet. Shelve your textbook below by its work id.") + (c.due ? `<div style="margin-top:4px;">${c.due} cards due in this course</div>` : "");
  }

  async function refreshAside() {
    try {
      const x = await api("/api/lib2/xp");
      L.session = x.session;
      renderSession();
      $("lib2Missions").innerHTML = (x.missions || []).map(m => `<div class="ledger-item"><span>${m.done ? "✓" : "○"} ${esc(m.text)}</span><span>${m.done ? `+${m.xp} XP` : `${m.progress}/${m.target}`}</span></div>`).join("");
      $("lib2Unlocks").innerHTML = (x.items || []).map(u => `<div class="ledger-item"><span>${u.kind === "colour" ? `<span style="display:inline-block;width:10px;height:10px;border-radius:50%;background:${esc(u.value)};margin-right:5px;"></span>` : ""}${esc(u.name)}</span>
        <span>${u.unlocked ? (u.equipped ? "worn" : `<a href="#" class="lib2-equip" data-id="${u.id}">use</a>`) : `${u.progress}/${u.target} ${esc(u.stat.replace("_", " "))}`}</span></div>`).join("");
      if (x.colour) { document.documentElement.style.setProperty("--study-accent", x.colour); $("studyLevel") && ($("studyLevel").style.color = x.colour); }
      if (x.title && $("studyLevel") && !$("studyLevel").innerHTML.includes(x.title)) $("studyLevel").innerHTML += ` <span class="hl-sub">· ${esc(x.title)}</span>`;
      window.dispatchEvent(new CustomEvent("atelier:study-accent", { detail: { colour: x.colour, title: x.title } }));
      const fb = await api("/api/lib2/feedback");
      const ev = fb.eval && fb.eval.ok ? ` · last eval cited-gold ${fb.eval.after.cited_gold}${fb.eval.delta.cited_gold != null ? ` (${fb.eval.delta.cited_gold >= 0 ? "+" : ""}${fb.eval.delta.cited_gold})` : ""}` : "";
      $("lib2Fb").innerHTML = `${fb.counts.up} good · ${fb.counts.down} not quite · ${fb.counts.corrected} corrected${ev}
        <div class="study-row"><button type="button" class="btn" id="lib2FbExport" style="font-size:11px;">Export training examples</button></div>`;
    } catch {}
  }
  function fmtLeft(s) { return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; }
  function renderSession(t) {
    const s = L.session, el = $("lib2Sess"); if (!el) return;
    $("lib2SessBtn").textContent = s ? "End" : "Start";
    el.innerHTML = s ? `<div class="ledger-item"><span>${esc(s.course || s.goal || "Focus")}</span><span id="lib2Left">${t ? fmtLeft(t.remaining) : "…"}</span></div>`
      : `<div class="hl-sub">Timer with a nudge if a game takes focus, and a recap at the end.</div>`;
  }
  async function tick() {
    if (!L.session) return;
    try {
      const t = await api("/api/lib2/session/tick", {});
      if (!t.active) { L.session = null; renderSession(); return; }
      renderSession(t);
      if (t.nudge) { toast(t.nudge); window.dispatchEvent(new CustomEvent("atelier:say", { detail: { text: t.nudge } })); }
      if (t.done) endSession();
    } catch {}
  }
  async function endSession() {
    try {
      const r = await api("/api/lib2/session/end", {});
      L.session = null; clearInterval(L.tickT);
      if (r.recap) { toast(`Session done: ${r.recap}`); $("lib2Sess").innerHTML = `<div class="hl-sub">${esc(r.recap)} +${r.xp} XP</div>`; }
      (r.missions_completed || []).forEach(m => toast(`Mission complete: ${m}`));
      refreshAside(); window.__STUDY_REFRESH__ && window.__STUDY_REFRESH__();
    } catch (e) { toast(e.message); }
  }
  async function loadTrail() {
    try {
      const t = await api("/api/lib2/trail");
      $("lib2WeekMin").textContent = `${t.week.minutes} min this week`;
      $("lib2Resume").innerHTML = (t.resume || []).map(r => `<div class="hl-item">Resume ${cite(r.paper_id, r.page || 1, r.title)}</div>`).join("")
        + ((t.week.works || []).length ? `<div class="hl-sub" style="margin-top:6px;">This week: ${t.week.works.slice(0, 5).map(w => `${esc(w.title)} (${w.minutes} min)`).join(" · ")}</div>` : `<p class="hl-sub">Nothing read yet. Open any work and Atelier keeps your place.</p>`);
    } catch {}
  }
  async function loadArxiv() {
    try {
      const r = await api("/api/lib2/arxiv");
      $("lib2ArxivOut").innerHTML = (r.items || []).length ? r.items.map(x => `<div class="hl-item"><a href="${esc(x.abs_url)}" target="_blank" rel="noopener">${esc(x.title)}</a>
          <div class="hl-sub">${esc(x.why || "")}${x.near_title ? ` · close to ${esc(x.near_title)}` : ""} · <a href="#" class="lib2-dismiss" data-id="${esc(x.arxiv_id)}">dismiss</a></div></div>`).join("")
        : `Nothing cached yet (${esc((r.categories || []).join(", "))}). It checks once a day when online.`;
    } catch (e) { $("lib2ArxivOut").textContent = e.message; }
  }

  function wirePanel() {
    const root = $("studyView");
    root.addEventListener("click", async e => {
      const c = e.target.closest(".lib2-cite, .lib2-open");
      if (c) { e.preventDefault(); e.stopPropagation(); window.openReader(Number(c.dataset.paper || c.dataset.id), c.dataset.page ? Number(c.dataset.page) : null, c.dataset.page ? "text" : null); return; }
      const ch = e.target.closest("#lib2CourseChips [data-c]");
      if (ch) { L.course = ch.dataset.c; if ($("lib2ReviewCourse").checked) { window.__STUDY_COURSE__ = L.course; window.__STUDY_REFRESH__?.(); } loadCourses(); return; }
      const eq = e.target.closest(".lib2-equip");
      if (eq) { e.preventDefault(); try { await api("/api/lib2/xp/equip", { id: eq.dataset.id }); refreshAside(); } catch (err) { toast(err.message); } return; }
      const dm = e.target.closest(".lib2-dismiss");
      if (dm) { e.preventDefault(); await api("/api/lib2/arxiv/dismiss", { arxiv_id: dm.dataset.id }).catch(() => {}); loadArxiv(); return; }
      if (e.target.id === "lib2FbExport") { try { const r = await api("/api/lib2/feedback/export", {}); toast(`${r.sft} examples + ${r.pairs} pairs written`); } catch (err) { toast(err.message); } }
    });
    $("lib2ReviewCourse").addEventListener("change", e => { window.__STUDY_COURSE__ = e.target.checked ? L.course : ""; window.__STUDY_REFRESH__?.(); });
    const search = async () => {
      const q = $("lib2CourseQ").value.trim(); if (!q) return;
      $("lib2SearchOut").innerHTML = `<p class="hl-sub">Searching…</p>`;
      try { renderHits(await api(`/api/lib2/search?q=${encodeURIComponent(q)}${L.course ? `&course=${encodeURIComponent(L.course)}` : ""}`), $("lib2SearchOut")); }
      catch (err) { $("lib2SearchOut").innerHTML = `<p class="hl-sub">${esc(err.message)}</p>`; }
    };
    $("lib2CourseSearch").addEventListener("click", search);
    $("lib2CourseQ").addEventListener("keydown", e => { if (e.key === "Enter") search(); });
    $("lib2QuizCourse").addEventListener("click", async () => {
      if (!L.course) { toast("Pick a course shelf first"); return; }
      $("studyQuiz").innerHTML = `<p class="hl-sub">Drafting questions from this course's texts…</p>`;
      try { await api("/api/study/quiz", { course: L.course, topic: $("lib2CourseQ").value.trim(), n: Number($("studyCountSel").value) || 4 }); await window.__INIT_STUDY__(); $("studyQuiz").scrollIntoView({ behavior: "smooth" }); }
      catch (err) { $("studyQuiz").innerHTML = `<p class="hl-sub">${esc(err.message)}</p>`; }
    });
    $("lib2DeckCourse").addEventListener("click", async () => {
      if (!L.course) { toast("Pick a course shelf first"); return; }
      try { const r = await api("/api/lib2/deck", { course: L.course }); toast(r.made ? `${r.made} new cards (${Object.entries(r.by_kind).map(([k, v]) => `${v} ${k}`).join(", ")})` : (r.why || "No new definitions or theorems found")); window.__STUDY_REFRESH__?.(); refreshAside(); }
      catch (err) { toast(err.message); }
    });
    $("lib2AddCourse").addEventListener("click", async () => {
      const name = $("lib2NewCourse").value.trim(); if (!name) return;
      try { const c = await api("/api/lib2/courses", { name, code: $("lib2NewCode").value.trim(), subtopics: $("lib2NewSub").value.trim() ? [$("lib2NewSub").value.trim()] : [] }); L.course = c.slug; loadCourses(); }
      catch (err) { toast(err.message); }
    });
    $("lib2AddWork").addEventListener("click", async () => {
      if (!L.course) { toast("Pick a course shelf first"); return; }
      try { await api("/api/lib2/course/work", { course: L.course, paper_id: Number($("lib2AddWorkId").value), chapters: $("lib2AddWorkCh").value.trim() }); loadCourses(); }
      catch (err) { toast(err.message); }
    });
    const ask = async () => {
      const q = $("lib2AskQ").value.trim(); if (!q) return;
      $("lib2AskOut").innerHTML = `<p class="hl-sub">Reading the pages…</p>`;
      try {
        const r = await api("/api/lib2/ask", { question: q, course: L.course });
        $("lib2AskOut").innerHTML = r.can_answer
          ? r.claims.map(c => `<p style="margin:6px 0;">${esc(c.text)} ${c.cites.length ? c.cites.map(x => cite(x.paper_id, x.page, x.title)).join(" ") : `<span class="hl-badge">no page found</span>`}</p>`).join("")
          : `<p class="hl-sub" style="color:var(--violet);">${esc(r.answer)}</p>` + (r.closest || []).map(x => `<div class="hl-sub">Closest: ${cite(x.paper_id, x.page, x.title)} (${Math.round((x.relevance || 0) * 100)}%)</div>`).join("");
      } catch (err) { $("lib2AskOut").innerHTML = `<p class="hl-sub">${esc(err.message)}</p>`; }
    };
    $("lib2AskBtn").addEventListener("click", ask);
    $("lib2AskQ").addEventListener("keydown", e => { if (e.key === "Enter") ask(); });
    $("lib2ExBtn").addEventListener("click", async () => {
      const text = $("lib2ExText").value.trim(); if (!text) return;
      $("lib2ExOut").innerHTML = `<p class="hl-sub">Comparing with the textbook…</p>`;
      try {
        const r = await api("/api/lib2/explain", { text, topic: $("lib2ExTopic").value.trim(), course: L.course });
        const li = xs => xs.map(x => `<li>${esc(x.point)}${x.quote ? `<div class="hl-sub">“${esc(x.quote)}”</div>` : ""}</li>`).join("");
        $("lib2ExOut").innerHTML = `<p><strong>${Math.round(r.score * 100)}% covered</strong> against ${cite(r.source.paper_id, r.source.page, r.source.title)}</p>`
          + (r.missing.length ? `<div class="notes-label">Missing</div><ul>${li(r.missing)}</ul>` : "")
          + (r.wrong.length ? `<div class="notes-label">Check these</div><ul>${li(r.wrong)}</ul>` : "")
          + `<p class="hl-sub">${r.cards_made ? `${r.cards_made} card${r.cards_made === 1 ? "" : "s"} added for the gaps.` : "No new cards."}${r.mode === "local" ? " (Checked by key terms; start the brain for a fuller check.)" : ""}</p>`;
        window.__STUDY_REFRESH__?.(); refreshAside();
      } catch (err) { $("lib2ExOut").innerHTML = `<p class="hl-sub">${esc(err.message)}</p>`; }
    });
    $("lib2CheckBtn").addEventListener("click", async () => {
      const steps = $("lib2Steps").value.split("\n").map(s => s.trim()).filter(Boolean);
      if (steps.length < 2) { toast("Give at least two steps, one per line"); return; }
      try {
        const r = await api("/api/lib2/math/check", { steps });
        $("lib2MathOut").innerHTML = r.results.map(x => `<div class="ledger-item"><span>Step ${x.step} → ${x.step + 1}</span><span>${x.ok === true ? "✓ equal" : x.ok === false ? "✗ " + esc(x.why || "not equal") : "? " + esc(x.why || "")}</span></div>`).join("");
      } catch (err) { $("lib2MathOut").textContent = err.message; }
    });
    $("lib2SolveBtn").addEventListener("click", async () => {
      try {
        const r = await api("/api/lib2/math/solve", { task: $("lib2Task").value, expr: $("lib2Expr").value });
        $("lib2MathOut").innerHTML = r.ok ? `<pre style="white-space:pre-wrap;">${esc(typeof r.result === "string" ? r.result : JSON.stringify(r.result, null, 1))}</pre>` : `<p class="hl-sub">${esc(r.why)}</p>`;
      } catch (err) { $("lib2MathOut").textContent = err.message; }
    });
    $("lib2Digest").addEventListener("click", async () => { try { const r = await api("/api/lib2/trail/digest", {}); toast(r.written ? "Weekly reading digest added to today's note" : "Couldn't write the daily note"); } catch (err) { toast(err.message); } });
    $("lib2ArxivRefresh").addEventListener("click", async () => { $("lib2ArxivOut").textContent = "Checking arXiv…"; try { const r = await api("/api/lib2/arxiv/refresh", {}); if (r.why) toast(r.why); } catch (err) { toast(err.message); } loadArxiv(); });
    $("lib2OcrBtn").addEventListener("click", async () => {
      const f = $("lib2File").files[0]; if (!f) { toast("Pick an image or scanned PDF"); return; }
      $("lib2OcrOut").textContent = "Reading the scan…";
      const data = await new Promise(res => { const rd = new FileReader(); rd.onload = () => res(rd.result); rd.readAsDataURL(f); });
      try {
        const r = await api("/api/lib2/handout", { data, name: f.name, title: $("lib2HTitle").value.trim(), course: L.course });
        $("lib2OcrOut").textContent = r.ok ? `Saved to ${r.rel_path} (${r.pages} page${r.pages === 1 ? "" : "s"}, ${r.engine} OCR). Check numbers and symbols.` : (r.why || "OCR failed");
      } catch (err) { $("lib2OcrOut").textContent = err.message; }
    });
    $("lib2SessBtn").addEventListener("click", async () => {
      if (L.session) { endSession(); return; }
      try {
        const cname = (L.courses.find(c => c.slug === L.course) || {}).name || "";
        L.session = await api("/api/lib2/session/start", { minutes: Number($("lib2SessMin").value) || 25, course: cname });
        renderSession({ remaining: L.session.remaining }); clearInterval(L.tickT); L.tickT = setInterval(tick, 20000);
      } catch (err) { toast(err.message); }
    });
    api("/api/lib2/math").then(r => {
      $("lib2MathAvail").textContent = r.available ? "SymPy, exact" : "needs SymPy";
      $("lib2Task").innerHTML = r.tasks.map(t => `<option>${t}</option>`).join("");
    }).catch(() => {});
    api("/api/lib2/handouts").then(r => { $("lib2OcrState").textContent = r.ready ? `OCR: ${r.engines.join(", ")}` : "no OCR engine"; if (!r.ready) $("lib2OcrOut").textContent = r.hint; }).catch(() => {});
  }

  function refreshAll() { buildPanel(); loadCourses(); loadTrail(); loadArxiv(); refreshAside(); }
  function boot() {
    if (!wrapReader()) { setTimeout(boot, 400); return; }
    trackReading(); watchChat(); openFromUrl();
    const sv = $("studyView");
    if (sv) {
      new MutationObserver(() => { if (sv.style.display !== "none") refreshAll(); }).observe(sv, { attributes: true, attributeFilter: ["style"] });
      if (sv.style.display !== "none") refreshAll();
    }
    api("/api/lib2/session").then(r => { if (r.session) { L.session = r.session; clearInterval(L.tickT); L.tickT = setInterval(tick, 20000); } }).catch(() => {});
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot); else boot();
})();
