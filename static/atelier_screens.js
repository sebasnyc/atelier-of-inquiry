/* Atelier screens (df-screens): approval cards, the plan view, the trust settings page and reminder snooze buttons.
   Shared by the companion window (orb.html, compact) and the studio (index.html). Talks only to existing endpoints:
   /api/jarvis/confirm-action, /api/agent/{describe,approve,stop,job,trust,trust-screen,timeline,undo},
   /api/companion/reminder-action, /api/companion/settings, /api/voice/{trust,heard}.
   Styles: one named CSS block per screen below (CSS_DOCK, CSS_APPROVAL, CSS_PLAN, CSS_REMINDER, CSS_TRUST), built only
   from the page's own CSS variables, so the unified restyle can replace them in one place. */
(() => {
  "use strict";
  if (window.AtelierScreens) return;
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const J = { "Content-Type": "application/json" };
  const EMBED = (() => { try { return window.top !== window || new URLSearchParams(location.search).has("room"); } catch { return true; } })();
  const X = { host: "", relayout: () => {}, dock: null, jobs: new Map(), aps: new Map(), pollT: 0, titles: {}, bc: null, started: false };
  const PRI = () => (X.host === "orb" ? "btn pri" : "btn btn-primary");

  async function call(url, body, method) {
    const init = { method: method || (body !== undefined ? "POST" : "GET"), headers: body !== undefined ? J : {} };
    if (body !== undefined) init.body = JSON.stringify(body);
    const r = await fetch(url, init);
    let d = {};
    try { d = await r.json(); } catch {}
    return { ok: r.ok, status: r.status, d };
  }
  const mmss = s => { s = Math.max(0, Math.round(s)); return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"); };

  /* ======================= styles (one block per screen) ======================= */
  const MONO = "var(--font-mono, var(--mono, ui-monospace, monospace))";
  const SURF = "var(--surface-lift, var(--paper-lift, rgba(27, 21, 40, .96)))";
  const AMBER = "var(--amber, #f0b45c)";
  const CSS_DOCK = `
    #asDock { width: 100%; max-width: 352px; display: flex; flex-direction: column; gap: 6px; max-height: 42vh; overflow-y: auto; scrollbar-width: none; }
    #asDock:empty { display: none; }
    #asDock.studio { position: fixed; right: 18px; bottom: 18px; z-index: 210; width: 340px; max-height: 70vh; }
    #asDock > * { box-shadow: var(--shadow, 0 10px 28px rgba(4, 2, 10, .42)); }
  `;
  const CSS_APPROVAL = `
    .as-ap { display: grid; gap: 6px; padding: 9px 11px; margin-top: 8px; border: 1px solid var(--violet); border-radius: 10px;
      background: ${SURF}; color: var(--ink); font-size: 13px; line-height: 1.4; user-select: text; }
    .as-ap.jarvis-confirm-card { display: grid; justify-content: stretch; border-radius: 0; background: rgba(176, 138, 230, .08); }
    .as-ap-head { display: flex; justify-content: space-between; gap: 8px; font-family: ${MONO}; font-size: 9.5px; letter-spacing: .14em;
      text-transform: uppercase; color: var(--violet); }
    .as-ap-left { color: var(--ink-dim); letter-spacing: .04em; font-variant-numeric: tabular-nums; }
    .as-ap-title { font-size: 14.5px; color: var(--ink); }
    .as-ap-detail { font-family: ${MONO}; font-size: 10.5px; color: var(--ink-dim); word-break: break-word; }
    .as-ap-why { font-size: 11.5px; color: ${AMBER}; }
    .as-ap-btns { display: flex; flex-wrap: wrap; gap: 6px; }
    .as-ap-out { font-size: 12.5px; color: var(--ink-soft); }
    .as-ap-out.good { color: var(--sage); } .as-ap-out.bad { color: var(--rose); }
    .as-ap[data-state="done"], .as-ap[data-state="denied"], .as-ap[data-state="expired"], .as-ap[data-state="answered"] { border-color: var(--rule-strong); }
  `;
  const CSS_PLAN = `
    .as-plan { display: grid; gap: 6px; padding: 9px 11px; margin-top: 8px; border: 1px solid var(--rule-strong); border-radius: 10px;
      background: ${SURF}; color: var(--ink); font-size: 13px; }
    .as-plan-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; font-family: ${MONO}; font-size: 9.5px;
      letter-spacing: .14em; text-transform: uppercase; color: var(--violet); }
    .as-plan-head .btn { padding: 1px 9px; font-size: 10px; letter-spacing: .04em; text-transform: none; }
    .as-plan-bar { height: 3px; border-radius: 2px; background: var(--rule); overflow: hidden; }
    .as-plan-bar i { display: block; height: 100%; width: 0; background: var(--violet); transition: width .3s ease; }
    .as-plan ol { margin: 0; padding: 0; list-style: none; display: grid; gap: 3px; }
    .as-plan li { display: grid; grid-template-columns: 14px 1fr auto; gap: 7px; align-items: baseline; }
    .as-plan li i { width: 8px; height: 8px; border-radius: 50%; border: 1px solid var(--ink-dim); align-self: center; }
    .as-plan li em { font-style: normal; font-family: ${MONO}; font-size: 9.5px; color: var(--ink-dim); white-space: nowrap; }
    .as-plan li[data-st="done"] i { background: var(--sage); border-color: var(--sage); }
    .as-plan li[data-st="done"] span { color: var(--ink-soft); }
    .as-plan li[data-st="doing"] i { background: var(--violet); border-color: var(--violet); animation: as-pulse 1.1s ease-in-out infinite; }
    .as-plan li[data-st="doing"] em { color: var(--violet); }
    .as-plan li[data-st="waiting"] i { border-color: ${AMBER}; background: ${AMBER}; }
    .as-plan li[data-st="waiting"] em { color: ${AMBER}; }
    .as-plan li[data-st="failed"] i { border-color: var(--rose); background: var(--rose); }
    .as-plan li[data-st="failed"] em { color: var(--rose); }
    .as-plan li[data-st="skipped"] span { text-decoration: line-through; color: var(--ink-dim); }
    .as-plan-foot { font-size: 11.5px; color: var(--ink-dim); }
    .as-plan.compact { font-size: 12px; padding: 7px 10px; }
    @keyframes as-pulse { 50% { opacity: .35; } }
  `;
  const CSS_REMINDER = `
    .as-rem { display: grid; gap: 7px; padding: 9px 11px; border: 1px solid ${AMBER}; border-radius: 10px; background: ${SURF}; color: var(--ink); font-size: 13px; }
    .as-rem-head { display: flex; justify-content: space-between; font-family: ${MONO}; font-size: 9.5px; letter-spacing: .14em; color: ${AMBER}; }
    .as-rem-head button { all: unset; cursor: pointer; color: var(--ink-dim); font-size: 12px; letter-spacing: 0; }
    .as-rem-text { font-size: 14px; user-select: text; }
    .as-rem-btns { display: flex; flex-wrap: wrap; gap: 6px; }
    .as-rem-out { font-size: 12.5px; color: var(--ink-soft); display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  `;
  const CSS_TRUST = `
    #asTrust { position: fixed; inset: 0; z-index: 230; display: none; align-items: center; justify-content: center; background: rgba(5, 3, 9, .6); }
    #asTrust.open { display: flex; }
    #asTrust .as-tr-panel { width: min(760px, 94vw); max-height: 88vh; overflow: auto; background: var(--surface-solid, var(--menu, #110e19));
      color: var(--ink); border: 1px solid var(--rule-strong); padding: 16px 20px 18px; font-size: 13px; box-shadow: 0 20px 60px rgba(0, 0, 0, .45); }
    #asTrust .as-tr-top { display: flex; justify-content: space-between; align-items: baseline; gap: 10px; }
    #asTrust h3 { margin: 0; font-family: var(--font-display, serif); font-weight: 400; font-size: 24px; }
    #asTrust h4 { margin: 16px 0 6px; font-family: ${MONO}; font-size: 10px; letter-spacing: .14em; text-transform: uppercase; color: var(--violet);
      font-weight: 500; display: flex; justify-content: space-between; align-items: baseline; gap: 8px; }
    #asTrust h4 span { color: var(--ink-dim); text-transform: none; letter-spacing: .04em; }
    #asTrust .as-tr-note { color: var(--ink-dim); font-size: 12px; margin: 4px 0; }
    #asTrust .as-tr-row { display: grid; grid-template-columns: 1fr auto; gap: 10px; align-items: center; padding: 5px 0; border-bottom: 1px dashed var(--rule); }
    #asTrust .as-tr-row small { display: block; font-family: ${MONO}; font-size: 10px; color: var(--ink-dim); }
    #asTrust .as-tr-row select { font-size: 12px; padding: 3px 6px; }
    #asTrust .as-tr-tag { font-family: ${MONO}; font-size: 9.5px; padding: 0 6px; border: 1px solid var(--rule-strong); border-radius: 9px; color: var(--ink-dim); margin-left: 6px; }
    #asTrust .as-tr-tag.ask { border-color: ${AMBER}; color: ${AMBER}; }
    #asTrust .as-tr-tag.allow { border-color: var(--sage); color: var(--sage); }
    #asTrust .as-tr-tag.never { border-color: var(--rose); color: var(--rose); }
    #asTrust .as-tr-tl { display: grid; grid-template-columns: 52px 1fr auto auto; gap: 8px; align-items: baseline; padding: 4px 0; border-bottom: 1px dashed var(--rule); }
    #asTrust .as-tr-tl time { font-family: ${MONO}; font-size: 10px; color: var(--ink-dim); }
    #asTrust .as-tr-tl .undone { text-decoration: line-through; color: var(--ink-dim); }
    #asTrust .as-tr-filter { width: 100%; font-size: 12.5px; padding: 5px 8px; margin: 2px 0 4px; }
    #asTrust .as-tr-light { display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: var(--rule-strong); margin-right: 6px; }
    #asTrust .as-tr-light.on { background: ${AMBER}; box-shadow: 0 0 6px ${AMBER}; }
    #asTrust details > summary { cursor: pointer; color: var(--ink-soft); font-size: 12px; margin: 6px 0; }
    #asTrust .as-tr-msg { font-size: 12px; color: var(--sage); min-height: 1em; }
  `;
  function styles() {
    if (document.getElementById("asCss")) return;
    const st = document.createElement("style");
    st.id = "asCss";
    st.textContent = [CSS_DOCK, CSS_APPROVAL, CSS_PLAN, CSS_REMINDER, CSS_TRUST].join("\n");
    document.head.appendChild(st);
  }

  /* ======================= dock (where cards live when there is no chat message to attach to) ======================= */
  function dock() {
    if (X.dock && X.dock.isConnected) return X.dock;
    const d = document.createElement("div");
    d.id = "asDock"; d.setAttribute("aria-live", "polite");
    if (X.host === "orb") {
      const col = document.getElementById("col"), cap = document.getElementById("caption");
      if (col && cap) col.insertBefore(d, cap); else document.body.appendChild(d);
    } else { d.className = "studio"; document.body.appendChild(d); }
    X.dock = d;
    return d;
  }
  const changed = () => { try { X.relayout(); } catch {} };

  /* ======================= 1. approval cards ======================= */
  // Staged actions (pending_actions after a reply): Allow once / Always allow / Deny, answerable for the spoken-yes window.
  // Returns rows with the same shape orb.html's spoken yes uses: { settled, label, run() -> {ok, error}, cancel() }.
  function approvalRows(container, list, opts = {}) {
    styles();
    const rows = [];
    const acts = (list || []).filter(a => a && a.action);
    acts.forEach(pa => rows.push(stagedCard(container, pa, opts)));
    if (acts.length) {
      call("/api/agent/describe", { actions: acts.map(a => ({ action: a.action, params: a.params || {}, label: a.label || "" })) })
        .then(({ ok, d }) => { if (ok && d.cards) d.cards.forEach((c, i) => rows[i] && rows[i].describe(c)); })
        .catch(() => {});
    }
    changed();
    return rows;
  }

  function cardShell(title, detail) {
    const el = document.createElement("div");
    el.className = "as-ap" + (X.host === "studio" ? " jarvis-confirm-card" : "");
    el.dataset.state = "open";
    el.innerHTML = `<div class="as-ap-head"><span>Needs your OK</span><span class="as-ap-left"></span></div>
      <div class="as-ap-title">${esc(title)}</div><div class="as-ap-detail"${detail ? "" : " hidden"}>${esc(detail || "")}</div>
      <div class="as-ap-why" hidden></div>
      <div class="as-ap-btns"><button type="button" class="${PRI()}" data-a="once">Allow once</button><button type="button" class="btn" data-a="always" hidden>Always allow</button><button type="button" class="btn" data-a="deny">Deny</button></div>
      <div class="as-ap-out" hidden></div>`;
    return el;
  }
  function settle(el, state, msg, tone) {
    el.dataset.state = state;
    const b = el.querySelector(".as-ap-btns"); if (b) b.remove();
    const l = el.querySelector(".as-ap-left"); if (l) l.textContent = "";
    const head = el.querySelector(".as-ap-head span"); if (head) head.textContent = { done: "Done", denied: "Denied", expired: "No answer", failed: "Didn't work", answered: "Answered" }[state] || state;
    const o = el.querySelector(".as-ap-out");
    if (o) { o.hidden = false; o.className = "as-ap-out" + (tone ? " " + tone : ""); o.textContent = msg; }
    changed();
  }
  function countdown(el, secs, onEnd) {
    const end = Date.now() + secs * 1000, left = el.querySelector(".as-ap-left");
    const tick = () => {
      const s = (end - Date.now()) / 1000;
      const primary = el.querySelector('[data-a="once"]');
      if (el.dataset.state !== "open" || !primary || !primary.isConnected) { clearInterval(iv); return; }
      if (s <= 0) { clearInterval(iv); onEnd(); return; }
      if (left) left.textContent = mmss(s);
    };
    const iv = setInterval(tick, 1000); tick();
    return () => clearInterval(iv);
  }

  function stagedCard(container, pa, opts) {
    const label = pa.label || pa.action;
    const el = cardShell(label, "");
    (container || dock()).appendChild(el);
    const btn = a => el.querySelector(`[data-a="${a}"]`);
    const item = { settled: false, label, el };
    let card = null, stop = () => {};
    const busy = on => el.querySelectorAll(".as-ap-btns button").forEach(b => { b.disabled = on; });
    const go = async always => {
      if (item.settled) return { ok: true, skipped: true };
      item.settled = true; stop(); busy(true);
      const once = btn("once"); if (once) once.textContent = "Running…";
      try {
        const { d } = await call("/api/jarvis/confirm-action", { action: pa.action, params: pa.params || {}, always: !!always });
        const what = (card && card.title) || label;
        if (d.ok) {
          settle(el, "done", always && d.always ? `${what}. I won't ask again for this (change it in Trust settings).` : `Done: ${what}.`, "good");
          if (opts.onDone) opts.onDone(pa, d);
          return { ok: true };
        }
        settle(el, "failed", d.error || "That didn't work.", "bad");
        return { ok: false, error: d.error || "failed" };
      } catch (e) { settle(el, "failed", e.message, "bad"); return { ok: false, error: e.message }; }
    };
    item.run = () => go(false);
    item.cancel = () => { if (item.settled) return; item.settled = true; stop(); settle(el, "denied", "OK, I didn't do it."); };
    item.describe = c => {
      card = c;
      if (el.dataset.state !== "open") return;
      el.querySelector(".as-ap-title").textContent = c.title || label;
      const det = el.querySelector(".as-ap-detail");
      if (c.detail && c.detail !== c.title) { det.textContent = c.detail; det.hidden = false; }
      const why = el.querySelector(".as-ap-why"); if (c.why) { why.textContent = c.why; why.hidden = false; }
      const al = btn("always"); if (al && c.can_always) { al.hidden = false; al.title = c.always_label || ""; }
      changed();
    };
    btn("once").onclick = () => item.run();
    btn("always").onclick = () => go(true);
    btn("deny").onclick = () => item.cancel();
    if (/^memory_(approve|dismiss)$/.test(pa.action)) { el.querySelector(".as-ap-head span").textContent = "Your call"; return item; } // a memory proposal waits, it isn't a risky action
    stop = countdown(el, Number(opts.timeout_s) || 60, () => { if (item.settled) return; item.settled = true; settle(el, "expired", "No answer in time, so I didn't do it. Ask again when you're ready."); });
    return item;
  }

  // A running task waiting for an OK (chat `approval` event, or seen while polling /api/agent/job).
  function liveApproval(ap, container) {
    if (!ap || !ap.id || X.aps.has(ap.id)) return X.aps.get(ap && ap.id);
    styles();
    const c = ap.card || {};
    const el = cardShell(c.title || ap.label || "Go ahead?", c.detail && c.detail !== c.title ? c.detail : "");
    (container || dock()).appendChild(el);
    X.aps.set(ap.id, el); el._at = Date.now();
    if (c.why) { const w = el.querySelector(".as-ap-why"); w.textContent = c.why; w.hidden = false; }
    const al = el.querySelector('[data-a="always"]');
    if (ap.offer && c.can_always !== false) { al.hidden = false; al.title = ap.offer.label || ""; }
    let stop = () => {};
    const answer = async (ok, always) => {
      if (el.dataset.state !== "open") return;
      stop(); el.querySelectorAll(".as-ap-btns button").forEach(b => { b.disabled = true; });
      const r = await call("/api/agent/approve", { job: ap.job, id: ap.id, ok, always }).catch(() => ({ ok: false, status: 0 }));
      if (!r.ok) settle(el, "expired", "This one already ended.");
      else if (!ok) settle(el, "denied", "OK, I'll skip that.");
      else settle(el, "done", always ? "Going ahead. I won't ask again for this." : "Going ahead.", "good");
    };
    el.querySelector('[data-a="once"]').onclick = () => answer(true, false);
    al.onclick = () => answer(true, true);
    el.querySelector('[data-a="deny"]').onclick = () => answer(false, false);
    const secs = Number(ap.seconds_left ?? ap.timeout_s) || 60;
    stop = countdown(el, secs, () => settle(el, "expired", "No answer in time. It's still listed in the task, not done."));
    changed();
    return el;
  }

  /* ======================= 2. plan view ======================= */
  const ST = { todo: "waiting", doing: "running", done: "done", failed: "didn't work", waiting: "needs your OK", skipped: "skipped", staged: "needs your OK" };
  function jobOf(id, running) {
    let j = X.jobs.get(id);
    if (!j || (running && j.status !== "running")) { // job ids restart with the studio: a new run gets a fresh card
      j = { id, plan: [], status: "running", els: [], at: Date.now() }; X.jobs.set(id, j); }
    return j;
  }
  function planEl(j, container, compact) {
    styles();
    const el = document.createElement("div");
    el.className = "as-plan" + (compact ? " compact" : "");
    el.dataset.job = j.id;
    el.innerHTML = `<div class="as-plan-head"><span class="as-plan-t">Plan</span><button type="button" class="btn" data-a="cancel">Cancel</button></div>
      <div class="as-plan-bar"><i></i></div><ol></ol><div class="as-plan-foot" hidden></div>`;
    el.querySelector('[data-a="cancel"]').onclick = async e => {
      const b = e.currentTarget; b.disabled = true; b.textContent = "Stopping…";
      const r = await call("/api/agent/stop", {}).catch(() => ({ d: {} }));
      const f = el.querySelector(".as-plan-foot"); f.hidden = false; f.textContent = (r.d && r.d.say) || "Stopping.";
      changed();
    };
    container.appendChild(el);
    j.els.push(el);
    return el;
  }
  function paintPlan(j) {
    const total = j.plan.length, done = j.plan.filter(p => p.status === "done").length;
    const over = j.status !== "running";
    for (const el of j.els) {
      if (!el.isConnected) continue;
      el.querySelector(".as-plan-t").textContent = `Plan · ${done} of ${total} done`;
      el.querySelector(".as-plan-bar i").style.width = total ? (100 * j.plan.filter(p => !["todo", "doing"].includes(p.status)).length / total) + "%" : "0";
      const max = el.classList.contains("compact") ? 6 : 12;
      el.querySelector("ol").innerHTML = j.plan.slice(0, max).map(p => {
        const st = over && (p.status === "todo" || p.status === "doing") ? "skipped" : p.status === "staged" ? "waiting" : p.status;
        return `<li data-st="${esc(st)}"><i></i><span>${esc(p.text)}</span><em>${esc(ST[st] || st)}</em></li>`;
      }).join("") + (j.plan.length > max ? `<li data-st="todo"><i></i><span>+${j.plan.length - max} more</span><em></em></li>` : "");
      const cancel = el.querySelector('[data-a="cancel"]');
      if (over && cancel) cancel.remove();
      if (over) {
        const f = el.querySelector(".as-plan-foot"); f.hidden = false;
        f.textContent = j.status === "stopped" ? "Cancelled." : done === total ? "All done." : "Finished.";
      }
    }
    changed();
  }
  function showPlan(j, container) {
    if (!j.plan.length) return;
    const studio = X.host === "studio";
    if (container && !j.els.some(e => e.isConnected && container.contains(e))) planEl(j, container, !studio);
    if (!j.els.some(e => e.isConnected)) {
      const feed = studio ? document.getElementById("jarvisFeed") : null;
      planEl(j, feed || dock(), !studio);
      if (feed) feed.scrollTop = feed.scrollHeight;
    }
    paintPlan(j);
  }
  function endJob(j) {
    paintPlan(j);
    if (X.host === "orb") setTimeout(() => { j.els.forEach(e => { if (X.dock && X.dock.contains(e)) e.remove(); }); changed(); }, 8000);
  }

  // Chat stream events from /api/jarvis/chat: plan / step / job / approval. Returns true when handled.
  function onChatEvent(ev, p, ctx = {}) {
    if (!p || !["plan", "step", "job", "approval"].includes(ev)) return false;
    styles();
    const anchor = ctx.anchor || null;
    let box = null;
    if (anchor) {
      box = anchor.querySelector(":scope > .as-mount");
      if (!box) {
        box = document.createElement("div"); box.className = "as-mount";
        const meta = anchor.querySelector(".jarvis-meta-mount");
        if (meta && meta.parentNode === anchor) anchor.insertBefore(box, meta); else anchor.appendChild(box);
      }
    }
    if (ev === "job") {
      const j = jobOf(p.id, p.status === "running"); j.status = p.status || j.status;
      if (p.report && Array.isArray(p.report.plan) && p.report.plan.length) j.plan = p.report.plan;
      if (j.status !== "running") endJob(j); else poll(1000);
    } else if (ev === "plan") {
      const j = jobOf(p.job); j.plan = p.steps || []; showPlan(j, box);
    } else if (ev === "step") {
      const j = jobOf(p.job);
      if (p.status === "waiting" && j.plan.length) { const cur = j.plan.find(x => x.status === "doing"); if (cur) { cur.status = "waiting"; paintPlan(j); } }
    } else if (ev === "approval") {
      liveApproval(p, box);
    }
    return true;
  }

  // Polling: tasks started elsewhere (voice, the other window) and approvals a task is waiting on.
  async function pollOnce() {
    let fast = false;
    try {
      const { ok, d } = await call("/api/agent/job");
      if (ok && d.running && d.job) {
        fast = true;
        const r = d.job, j = jobOf(r.id, r.status === "running");
        j.status = r.status;
        if (Array.isArray(r.plan) && r.plan.length) {
          j.plan = r.plan;
          if (r.waiting) { const cur = j.plan.find(x => x.status === "doing"); if (cur) cur.status = "waiting"; }
          showPlan(j, null);
        }
        if (r.approval) liveApproval({ ...r.approval, job: r.approval.job || r.id }, j.els.find(e => e.isConnected && !(X.dock && X.dock.contains(e)))?.parentNode || null);
      }
      const cur = ok && d.job && d.job.approval ? d.job.approval.id : "";
      for (const [id, el] of X.aps) if (el.dataset.state === "open" && id !== cur && Date.now() - (el._at || 0) > 2500) settle(el, "answered", "Answered.");
      for (const j of X.jobs.values()) if (j.status === "running" && (!d.job || d.job.id !== j.id) && Date.now() - j.at > 3000) { j.status = "done"; endJob(j); }
    } catch {}
    return fast;
  }
  function poll(ms) {
    if (EMBED) return;
    clearTimeout(X.pollT);
    X.pollT = setTimeout(async () => {
      const fast = document.hidden ? false : await pollOnce();
      poll(fast ? 1000 : document.hidden ? 15000 : 4000);
    }, ms);
  }

  /* ======================= 4. reminder snooze buttons ======================= */
  const REM_OPS = [["Snooze 10 min", { op: "snooze", minutes: 10 }], ["1 hour", { op: "snooze", minutes: 60 }],
    ["Tomorrow", { op: "snooze", minutes: 1440 }], ["Done", { op: "done" }]];
  function reminder(d) {
    if (EMBED || !d || d.schedule_id == null) return null;
    if (d.ts && Date.now() / 1000 - d.ts > 6 * 3600) return null; // an old replay: no buttons
    styles();
    const sid = String(d.schedule_id), box = dock();
    if (box.querySelector(`.as-rem[data-sid="${CSS.escape(sid)}"]`)) return null;
    const el = document.createElement("div");
    el.className = "as-rem"; el.dataset.sid = sid; el.setAttribute("role", "alert");
    const text = String(d.text || "Reminder").replace(/^Reminder:\s*/i, "");
    el.innerHTML = `<div class="as-rem-head"><span>REMINDER</span><button type="button" aria-label="Dismiss" title="Dismiss">×</button></div>
      <div class="as-rem-text">${esc(text)}</div>
      <div class="as-rem-btns">${REM_OPS.map(([l], i) => `<button type="button" class="${i === REM_OPS.length - 1 ? PRI() : "btn"}" data-i="${i}">${esc(l)}</button>`).join("")}</div>
      <div class="as-rem-out" hidden></div>`;
    box.appendChild(el);
    const out = el.querySelector(".as-rem-out");
    const finish = (msg, undo) => {
      el.querySelector(".as-rem-btns").remove(); out.hidden = false;
      out.innerHTML = `<span>${esc(msg)}</span>` + (undo ? `<button type="button" class="btn" data-undo>Undo</button>` : "");
      const u = out.querySelector("[data-undo]");
      if (u) u.onclick = async () => {
        u.disabled = true;
        const r = await call("/api/companion/reminder-action", { op: "undo" }).catch(() => ({ d: {} }));
        out.innerHTML = `<span>${esc((r.d && (r.d.text || r.d.error)) || "Couldn't undo.")}</span>`;
        changed(); setTimeout(() => { el.remove(); changed(); }, 6000);
      };
      changed();
      setTimeout(() => { el.remove(); changed(); }, 12000);
    };
    el.querySelector(".as-rem-head button").onclick = () => { el.remove(); changed(); };
    el.querySelector(".as-rem-btns").onclick = async e => {
      const b = e.target.closest("[data-i]"); if (!b) return;
      el.querySelectorAll(".as-rem-btns button").forEach(x => { x.disabled = true; });
      const body = { ...REM_OPS[+b.dataset.i][1], schedule_id: d.schedule_id };
      const r = await call("/api/companion/reminder-action", body).catch(e2 => ({ ok: false, d: { error: e2.message } }));
      if (r.ok && r.d.ok) {
        const msg = body.minutes === 1440 ? "Snoozed until this time tomorrow." : r.d.text || "Done.";
        finish(msg, true);
        if (X.bc) X.bc.postMessage({ remDone: sid });
      } else {
        el.querySelectorAll(".as-rem-btns button").forEach(x => { x.disabled = false; });
        out.hidden = false; out.textContent = (r.d && r.d.error) || "That didn't work."; changed();
      }
    };
    changed();
    return el;
  }

  /* ======================= 3. trust settings page (studio) ======================= */
  const HOW = { ran: "done", auto: "allowed ahead", approved: "you allowed", staged: "waited for OK", declined: "you said no", blocked: "turned off", undo: "undone", failed: "didn't work" };
  const EFF = { allow: "runs without asking", ask: "asks first", never: "turned off" };
  const nice = t => X.titles[t] || String(t || "action").replace(/_/g, " ").replace(/^./, c => c.toUpperCase());
  function trustModal() {
    let m = document.getElementById("asTrust");
    if (m) return m;
    styles();
    m = document.createElement("div");
    m.id = "asTrust"; m.setAttribute("role", "dialog"); m.setAttribute("aria-label", "Trust settings");
    m.innerHTML = `<div class="as-tr-panel"><div class="as-tr-top"><h3>Trust</h3><button type="button" class="btn" data-a="close" aria-label="Close">×</button></div>
      <p class="as-tr-note">What I may do on this PC without asking, what I did, and what I heard. Locking the PC, closing apps, deleting and installing always ask.</p>
      <div class="as-tr-msg" role="status"></div><div class="as-tr-body"></div></div>`;
    document.body.appendChild(m);
    m.addEventListener("click", e => { if (e.target === m || e.target.closest('[data-a="close"]')) closeTrust(); });
    document.addEventListener("keydown", e => { if (e.key === "Escape" && m.classList.contains("open")) closeTrust(); });
    return m;
  }
  function closeTrust() { const m = document.getElementById("asTrust"); if (m) m.classList.remove("open"); if (location.hash === "#trust") history.replaceState(null, "", location.pathname + location.search); refreshSection(); }
  const say = msg => { const m = document.querySelector("#asTrust .as-tr-msg"); if (m) { m.textContent = msg || ""; clearTimeout(say.t); say.t = setTimeout(() => { m.textContent = ""; }, 5000); } };

  async function openTrust() {
    const m = trustModal();
    m.classList.add("open");
    await renderTrust();
  }
  function levelSelect(t) {
    const def = t.level ? "" : " selected";
    const o = (v, l, dis) => `<option value="${v}"${t.level === v ? " selected" : ""}${dis ? " disabled" : ""}>${l}</option>`;
    return `<select data-tool="${esc(t.name)}" aria-label="${esc(t.title)}"><option value="default"${def}>Default</option>${o("always", "Always allow", t.always_asks)}${o("ask", "Ask first")}${o("never", "Never")}</select>`;
  }
  function toolRow(t) {
    return `<div class="as-tr-row" data-name="${esc((t.title + " " + t.name).toLowerCase())}"><div>${esc(t.title)}<span class="as-tr-tag ${esc(t.effective)}">${esc(EFF[t.effective] || t.effective)}</span>${t.always_asks ? '<span class="as-tr-tag">always asks</span>' : ""}<small>${esc(t.name)}</small></div>${levelSelect(t)}</div>`;
  }
  async function renderTrust() {
    const body = document.querySelector("#asTrust .as-tr-body"); if (!body) return;
    const [tr, tl, vt, heard] = await Promise.all([call("/api/agent/trust-screen"), call("/api/agent/timeline?limit=40"), call("/api/voice/trust"), call("/api/voice/heard")].map(p => p.catch(() => ({ ok: false, d: {} }))));
    if (!tr.ok) { body.innerHTML = `<p class="as-tr-note">Trust settings aren't available: ${esc(tr.d.error || "the studio didn't answer")}.</p>`; return; }
    const s = tr.d;
    (s.tools || []).forEach(t => { X.titles[t.name] = t.title; });
    const acts = (s.tools || []).filter(t => !t.reads), reads = (s.tools || []).filter(t => t.reads);
    const modes = [["auto", "Act", "Run actions I'm allowed to; ask for the rest"], ["ask", "Ask first", "Ask before every action"], ["chat", "Chat only", "Never act, just talk"]];
    const items = (tl.ok && tl.d.items) || [];
    const when = t => { const d = new Date(t); return isNaN(d) ? "" : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); };
    const v = vt.ok ? vt.d : null, h = heard.ok ? heard.d : null;
    const cloud = v ? [v.cloud && v.cloud.ears && `transcription → ${v.cloud.ears}`, v.cloud && v.cloud.voice && `voice → ${v.cloud.voice}`, v.cloud && v.cloud.brain && `brain → ${v.cloud.brain} (text)`].filter(Boolean) : [];
    body.innerHTML = `
      <h4>Mode</h4>
      <div class="seg as-tr-mode">${modes.map(([k, l, tip]) => `<label title="${esc(tip)}"><input type="radio" name="asTrustMode" value="${k}"${s.mode === k ? " checked" : ""} />${esc(l)}</label>`).join("")}</div>
      <p class="as-tr-note">${esc((modes.find(x => x[0] === s.mode) || modes[1])[2])}. An approval card waits ${esc(s.approval_timeout_s || 60)} seconds, the same as a spoken yes.</p>
      <h4>Actions <span>Default follows the mode</span></h4>
      <input type="text" class="as-tr-filter" placeholder="Filter actions" aria-label="Filter actions" />
      <div class="as-tr-list">${acts.map(toolRow).join("") || '<p class="as-tr-note">No actions are loaded.</p>'}</div>
      <details><summary>Reading and looking things up (${reads.length})</summary><div class="as-tr-list">${reads.map(toolRow).join("")}</div></details>
      <h4>Always allowed</h4>
      ${(s.scope_list || []).length ? s.scope_list.map(x => `<div class="as-tr-row"><div>${esc(x.label)}<small>${esc(x.title)}</small></div><button type="button" class="btn" data-forget="${esc(x.tool)}" data-scope="${esc(x.scope)}">Remove</button></div>`).join("") : '<p class="as-tr-note">Nothing yet. Pick “Always allow” on an approval card to add one.</p>'}
      <h4>What I did <span><button type="button" class="btn" data-a="reload">Refresh</button></span></h4>
      ${items.length ? items.map(e => `<div class="as-tr-tl" data-id="${e.id}"><time>${esc(when(e.t))}</time><div class="${e.undone ? "undone" : ""}">${esc(nice(e.tool))}<small style="display:block;color:var(--ink-dim);font-size:11px">${esc(String(e.summary || "").slice(0, 120))}</small></div><span class="as-tr-tag ${e.ok ? "" : "never"}">${esc(e.undone ? "undone" : HOW[e.how] || e.how)}</span>${e.can_undo ? `<button type="button" class="btn" data-undo="${e.id}">Undo</button>` : "<span></span>"}</div>`).join("") : '<p class="as-tr-note">No actions yet.</p>'}
      <div class="as-tr-undo-cards"></div>
      ${v || h ? `<h4>Hearing</h4>
      <div class="as-tr-row"><div><span class="as-tr-light${v && v.active ? " on" : ""}"></span>${v ? (v.active ? `Audio is going to ${esc(v.dest)} right now` : "No audio is leaving this PC right now") : "Trust light unavailable"}<small>${cloud.length ? esc(cloud.join(" · ")) : "voice and ears stay on this PC"}</small></div>
        <label class="atelier-toggle"><input type="checkbox" data-set="trust_light"${v && v.enabled ? " checked" : ""} /><span>show the light</span></label></div>
      <div class="as-tr-row"><div>Hearing log<small>the last 20 things I transcribed, kept on this PC</small></div>
        <label class="atelier-toggle"><input type="checkbox" data-set="hearing_log"${h && h.enabled ? " checked" : ""} /><span>keep it</span></label></div>
      ${h && (h.items || []).length ? `<ol style="margin:4px 0;padding-left:18px;max-height:160px;overflow:auto">${h.items.map(i => `<li>${esc(i.text)} <small style="color:var(--ink-dim)">${esc(i.cloud ? "(cloud)" : "")}</small> <button type="button" class="btn" data-heard="${esc(i.id)}" aria-label="Delete">×</button></li>`).join("")}</ol><button type="button" class="btn" data-heard="all">Delete all</button>` : '<p class="as-tr-note">Nothing in the hearing log.</p>'}` : ""}`;
    wireTrust(body);
  }
  function wireTrust(body) {
    body.querySelectorAll('input[name="asTrustMode"]').forEach(r => r.onchange = async () => { await call("/api/agent/trust", { mode: r.value }); say("Mode saved."); renderTrust(); });
    body.querySelectorAll("select[data-tool]").forEach(sel => sel.onchange = async () => {
      const r = await call("/api/agent/trust", { levels: { [sel.dataset.tool]: sel.value } });
      say(r.ok ? `${nice(sel.dataset.tool)}: saved.` : (r.d.error || "Couldn't save.")); renderTrust();
    });
    const f = body.querySelector(".as-tr-filter");
    if (f) f.oninput = () => { const q = f.value.trim().toLowerCase(); body.querySelectorAll(".as-tr-list .as-tr-row").forEach(r => { r.hidden = !!q && !r.dataset.name.includes(q); }); };
    body.onclick = async e => {
      const t = e.target;
      if (t.closest('[data-a="reload"]')) { renderTrust(); return; }
      const fg = t.closest("[data-forget]");
      if (fg) { fg.disabled = true; await call("/api/agent/trust", { forget: { tool: fg.dataset.forget, scope: fg.dataset.scope } }); say("Removed. I'll ask again next time."); renderTrust(); return; }
      const u = t.closest("[data-undo]");
      if (u) {
        u.disabled = true;
        const r = await call("/api/agent/undo", { id: Number(u.dataset.undo) }).catch(() => ({ d: {} }));
        say((r.d && (r.d.say || r.d.error)) || "Couldn't undo.");
        const pend = (r.d && r.d.pending_actions) || [];
        if (pend.length) approvalRows(body.querySelector(".as-tr-undo-cards"), pend, { onDone: () => renderTrust() });
        else renderTrust();
        return;
      }
      const hd = t.closest("[data-heard]");
      if (hd) { hd.disabled = true; await call(hd.dataset.heard === "all" ? "/api/voice/heard" : "/api/voice/heard/" + encodeURIComponent(hd.dataset.heard), undefined, "DELETE"); renderTrust(); }
    };
    body.querySelectorAll("input[data-set]").forEach(cb => cb.onchange = async () => {
      const k = cb.dataset.set;
      const r = await call("/api/companion/settings", { [k]: cb.checked });
      // keep the settings drawer's own checkbox in step, so its Save doesn't put the old value back
      document.querySelectorAll(`#atelierSettingsForm input[data-k="${k}"]`).forEach(x => { x.checked = cb.checked; });
      if (window.AtelierHearing && AtelierHearing.refresh) AtelierHearing.refresh();
      say(r.ok ? "Saved." : (r.d.error || "Couldn't save."));
    });
  }
  // compact line in the studio settings drawer: mode + a button to the full page
  async function refreshSection() {
    const el = X.section; if (!el || !el.isConnected) return;
    const { ok, d } = await call("/api/agent/trust-screen").catch(() => ({ ok: false, d: {} }));
    const mode = { auto: "Act", ask: "Ask first", chat: "Chat only" }[d.mode] || "Ask first";
    const n = ok ? (d.scope_list || []).length : 0;
    el.querySelector(".as-tr-sum").textContent = ok ? `Mode: ${mode} · ${n} always allowed` : "Unavailable right now.";
  }
  function mountTrustSection(el) {
    if (!el) return;
    X.section = el;
    el.innerHTML = `<div class="set-row"><span>Actions</span><div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;"><span class="as-tr-sum set-hint" style="margin:0">…</span><button type="button" class="btn" data-a="open">Trust settings</button></div></div>`;
    el.querySelector('[data-a="open"]').onclick = openTrust;
    refreshSection();
  }

  /* ======================= init ======================= */
  function init(opts = {}) {
    if (opts.host) X.host = opts.host;
    if (opts.relayout) X.relayout = opts.relayout;
    if (X.started) return api;
    X.started = true;
    styles();
    if (window.BroadcastChannel) {
      X.bc = new BroadcastChannel("atelier-screens");
      X.bc.onmessage = e => { const s = e.data && e.data.remDone; if (s && X.dock) X.dock.querySelectorAll(`.as-rem[data-sid="${CSS.escape(String(s))}"]`).forEach(x => { x.remove(); changed(); }); };
    }
    if (X.host === "studio" && !EMBED) {
      const go = () => { if (location.hash === "#trust") openTrust(); };
      window.addEventListener("hashchange", go); go();
    }
    poll(1500);
    return api;
  }
  function autoInit() {
    if (X.started) return;
    const host = document.getElementById("jarvisFeed") ? "studio" : document.getElementById("bubbles") && document.getElementById("col") ? "orb" : "";
    if (host === "studio") init({ host });
  }
  const api = { init, approvalRows, onChatEvent, reminder, openTrust, mountTrustSection, liveApproval, _x: X };
  window.AtelierScreens = api;
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", autoInit); else autoInit();
})();
