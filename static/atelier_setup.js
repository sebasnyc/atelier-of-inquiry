/* Atelier health & you (r2-health): Doctor, "why is she slow?", Copy for Claude, model fit lights,
   privacy page + local-only switch, About me + get-to-know-you, Sunday report card, first-light setup wizard.
   Self-contained: talks only to /api/health, /api/privacy, /api/setup, /api/me, /api/report and the
   existing /api/companion/settings + /api/companion/test + /api/jarvis/wake endpoints. */
(() => {
  const LOCAL = /^(127\.0\.0\.1|localhost|\[::1\])$/.test(location.hostname);
  const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  async function api(path, opts = {}) {
    const init = { method: opts.method || (opts.body ? "POST" : "GET"), headers: {} };
    if (opts.body) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(opts.body); }
    const r = await fetch(path, init);
    let d = {};
    try { d = await r.json(); } catch { d = {}; }
    if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
    return d;
  }
  const saveSettings = patch => api("/api/companion/settings", { body: patch });
  const test = target => api("/api/companion/test", { body: { target } }).catch(e => ({ ok: false, detail: e.message }));

  /* ---------- styles + modal ---------- */
  const css = `
  #r2Modal{position:fixed;inset:0;z-index:220;display:none;background:rgba(5,3,9,.6);align-items:center;justify-content:center}
  #r2Modal.open{display:flex}
  #r2Modal .r2-panel{width:min(720px,94vw);max-height:88vh;overflow:auto;background:var(--surface-solid,#111);color:var(--ink,#eee);
    border:1px solid var(--rule-strong,#555);border-radius:10px;padding:18px 20px;box-shadow:0 20px 60px rgba(0,0,0,.45);font-size:13px}
  #r2Modal h3{margin:0 0 6px;font-family:var(--font-display,serif);font-weight:400;font-size:24px}
  #r2Modal h4{margin:14px 0 6px;font-size:11px;letter-spacing:.12em;text-transform:uppercase;color:var(--ink-dim,#aaa)}
  #r2Modal .r2-head{display:flex;justify-content:space-between;align-items:flex-start;gap:10px}
  #r2Modal .r2-row{display:grid;grid-template-columns:14px 120px 1fr auto;gap:8px;align-items:start;padding:7px 0;border-bottom:1px dashed var(--rule,#333)}
  #r2Modal .r2-dot{width:10px;height:10px;border-radius:50%;margin-top:4px;background:#777}
  #r2Modal .ok,.r2-dot.green{background:var(--sage,#8bc9b0)} #r2Modal .check,.r2-dot.yellow{background:#e0b45c}
  #r2Modal .r2-dot.red{background:var(--rose,#d98ba2)} #r2Modal .off,.r2-dot.unknown{background:#777}
  #r2Modal .r2-fix{color:var(--ink-dim,#aaa);font-size:12px;margin-top:2px}
  #r2Modal .r2-mono{font-family:var(--font-mono,monospace);font-size:11.5px;white-space:pre-wrap;word-break:break-word}
  #r2Modal .r2-chip{display:inline-block;border:1px solid var(--rule-strong,#555);border-radius:10px;padding:0 7px;margin:2px 3px 0 0;font-size:10.5px}
  #r2Modal table{width:100%;border-collapse:collapse} #r2Modal td,#r2Modal th{text-align:left;padding:5px 6px;border-bottom:1px dashed var(--rule,#333);vertical-align:top}
  #r2Modal th{font-size:10.5px;color:var(--ink-dim,#aaa);font-weight:500}
  #r2Modal textarea,#r2Modal input[type=text],#r2Modal input[type=password]{width:100%;box-sizing:border-box;background:var(--bg-elev,#1a1a1a);color:inherit;border:1px solid var(--rule-strong,#555);border-radius:6px;padding:6px 8px;font:inherit}
  #r2Modal textarea{min-height:180px;font-family:var(--font-mono,monospace);font-size:12px}
  #r2Modal .r2-bar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:10px}
  #r2Modal .r2-note{color:var(--ink-dim,#aaa);font-size:12px}
  #r2Modal .r2-bad{color:var(--rose,#d98ba2)} #r2Modal .r2-good{color:var(--sage,#8bc9b0)}
  #r2Modal .r2-steps{display:flex;gap:4px;margin:4px 0 12px} #r2Modal .r2-steps i{flex:1;height:3px;background:var(--rule,#333);border-radius:2px}
  #r2Modal .r2-steps i.on{background:var(--violet,#b08ae6)}
  #r2Modal .r2-meter{flex:1;height:6px;border:1px solid var(--rule,#333);border-radius:3px;overflow:hidden;min-width:120px}
  #r2Modal .r2-meter b{display:block;height:100%;width:0;background:var(--sage,#8bc9b0);transition:width 80ms linear}
  #r2Toast{position:fixed;right:18px;bottom:18px;z-index:210;width:min(360px,90vw);background:var(--surface-solid,#111);color:var(--ink,#eee);
    border:1px solid var(--rule-strong,#555);border-radius:10px;padding:12px 14px;box-shadow:0 12px 40px rgba(0,0,0,.4);font-size:13px}
  #r2Toast input{width:100%;box-sizing:border-box;margin:8px 0;background:var(--bg-elev,#1a1a1a);color:inherit;border:1px solid var(--rule-strong,#555);border-radius:6px;padding:6px 8px}
  `;
  function modal() {
    let m = document.getElementById("r2Modal");
    if (m) return m;
    const st = document.createElement("style"); st.textContent = css; document.head.appendChild(st);
    m = document.createElement("div"); m.id = "r2Modal";
    m.innerHTML = `<div class="r2-panel" role="dialog" aria-modal="true"></div>`;
    m.addEventListener("click", e => { if (e.target === m) close(); });
    document.addEventListener("keydown", e => { if (e.key === "Escape" && m.classList.contains("open")) close(); });
    document.body.appendChild(m);
    return m;
  }
  const panel = () => modal().querySelector(".r2-panel");
  function open(title, sub = "") {
    const p = panel();
    p.innerHTML = `<div class="r2-head"><div><h3>${esc(title)}</h3>${sub ? `<div class="r2-note">${esc(sub)}</div>` : ""}</div>
      <button type="button" class="btn" data-r2="close" aria-label="Close">×</button></div><div class="r2-body"><p class="r2-note">Loading…</p></div>`;
    p.querySelector('[data-r2="close"]').onclick = close;
    modal().classList.add("open");
    return p.querySelector(".r2-body");
  }
  function close() { stopMeter(); modal().classList.remove("open"); }
  const fail = (body, e) => { body.innerHTML = `<p class="r2-bad">${esc(e.message || e)}</p>`; };

  /* ---------- mic meter (shared by Doctor and the wizard) ---------- */
  let meter = null;
  function stopMeter() { if (meter) { try { meter.stream.getTracks().forEach(t => t.stop()); meter.ctx.close(); } catch {} meter = null; } }
  async function startMeter(bar, out) {
    stopMeter();
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const ctx = new AudioContext(), src = ctx.createMediaStreamSource(stream), an = ctx.createAnalyser();
      an.fftSize = 512; src.connect(an);
      const buf = new Uint8Array(an.fftSize); let peak = 0; const t0 = Date.now();
      meter = { stream, ctx };
      const loop = () => {
        if (!meter || meter.ctx !== ctx) return;
        an.getByteTimeDomainData(buf);
        let s = 0; for (const v of buf) s = Math.max(s, Math.abs(v - 128));
        const lvl = Math.min(100, s / 1.28); peak = Math.max(peak, lvl);
        bar.style.width = lvl + "%";
        if (Date.now() - t0 > 6000) { stopMeter(); bar.style.width = "0";
          out.innerHTML = peak > 12 ? `<span class="r2-good">✓ I can hear you.</span>` : `<span class="r2-bad">✗ Very quiet. Check the mic in Settings → Microphone, or Windows sound settings.</span>`; return; }
        requestAnimationFrame(loop);
      };
      out.textContent = "Say something…"; loop();
    } catch (e) { out.innerHTML = `<span class="r2-bad">✗ The mic didn't open (${esc(e.message)}). Allow microphone access, then try again.</span>`; }
  }
  async function wakeTest(out) {
    if (!window.AtelierWake) { out.textContent = "Wake test isn't available in this window."; return; }
    out.textContent = "Say “Atelier” now…";
    let stream = null, ctx = null, src = null, proc = null, mute = null;
    try {
      const chunks = []; let n = 0;
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } });
        ctx = new (window.AudioContext || window.webkitAudioContext)();
        src = ctx.createMediaStreamSource(stream);
        proc = ctx.createScriptProcessor(4096, 1, 1);
        mute = ctx.createGain(); mute.gain.value = 0;
        const ratio = ctx.sampleRate / 16000;
        proc.onaudioprocess = e => {
          const f = e.inputBuffer.getChannelData(0), len = Math.floor(f.length / ratio), c = new Int16Array(len);
          for (let i = 0; i < len; i++) {
            const a = Math.floor(i * ratio), b = Math.min(f.length, Math.floor((i + 1) * ratio));
            let s = 0;
            if (b > a) { for (let j = a; j < b; j++) s += f[j]; s /= (b - a); }
            else s = f[Math.min(f.length - 1, a)];
            c[i] = Math.max(-32768, Math.min(32767, s * 32767));
          }
          chunks.push(c); n += c.length;
        };
        src.connect(proc); proc.connect(mute); mute.connect(ctx.destination);
        await new Promise(r => setTimeout(r, 2300));
      } finally {
        if (proc) { proc.onaudioprocess = null; try { proc.disconnect(); } catch {} }
        if (src) { try { src.disconnect(); } catch {} }
        if (mute) { try { mute.disconnect(); } catch {} }
        if (stream) stream.getTracks().forEach(t => t.stop());
        if (ctx) ctx.close().catch(() => {});
      }
      const blob = window.AtelierWake.wav(chunks, n);
      const audio_base64 = await new Promise((res, rej) => { const fr = new FileReader(); fr.onloadend = () => res(fr.result); fr.onerror = rej; fr.readAsDataURL(blob); });
      const d = await api("/api/jarvis/wake", { body: { audio_base64 } });
      if (d.hit === true) out.innerHTML = `<span class="r2-good">✓ Heard my name${d.text ? ` (“${esc(d.text)}”)` : ""}.</span>`;
      else if (d.hit === false) out.innerHTML = `<span class="r2-bad">✗ Didn't catch my name${d.text ? ` (heard “${esc(d.text)}”)` : ""}. Try again a little closer.</span>`;
      else out.innerHTML = `<span class="r2-bad">✗ ${esc(d.error || "The wake check isn't ready")}.</span>`;
    } catch (e) { out.innerHTML = `<span class="r2-bad">✗ ${esc(e.message)}</span>`; }
  }

  async function copyText(t) {
    try { await navigator.clipboard.writeText(t); return true; } catch {
      const ta = document.createElement("textarea"); ta.value = t; document.body.appendChild(ta); ta.select();
      let ok = false; try { ok = document.execCommand("copy"); } catch {} ta.remove(); return ok;
    }
  }

  /* ---------- Doctor ---------- */
  async function doctor() {
    const body = open("Doctor", "One check of brain, voice, ears, mic, GPU memory and ports.");
    try {
      const d = await api("/api/health/doctor");
      const rows = d.rows.map(r => `<div class="r2-row"><span class="r2-dot ${esc(r.state)}"></span><b>${esc(r.name)}</b>
        <div>${esc(r.detail)}${r.fix && r.state !== "ok" ? `<div class="r2-fix">${esc(r.fix)}</div>` : ""}<div class="r2-out" data-out="${esc(r.id)}"></div></div>
        <div>${actionBtn(r)}</div></div>`).join("");
      const slow = d.slow || {};
      const reasons = (slow.reasons || []).map(x => `<li>${esc(x.problem)} <span class="r2-fix">${esc(x.fix)}</span></li>`).join("");
      const errs = [...(d.errors?.crashes || []).map(c => `Crash ${c.at}: ${c.error}`), ...(d.errors?.errors || [])].slice(0, 6);
      body.innerHTML = `${rows}
        <h4>Why is she slow?</h4>${reasons ? `<ul>${reasons}</ul>` : `<p>${esc(slow.text || "")}</p>`}
        ${errs.length ? `<h4>Recent errors</h4><div class="r2-mono">${errs.map(esc).join("\n")}</div>` : ""}
        <div class="r2-bar"><button type="button" class="btn btn-primary" data-r2="copy">Copy for Claude</button>
        <button type="button" class="btn" data-r2="again">Check again</button><button type="button" class="btn" data-r2="models">Models</button>
        <span class="r2-note" data-r2="copied"></span></div>`;
      body.querySelector('[data-r2="again"]').onclick = doctor;
      body.querySelector('[data-r2="models"]').onclick = models;
      body.querySelector('[data-r2="copy"]').onclick = () => copyForClaude(body.querySelector('[data-r2="copied"]'));
      body.querySelectorAll("[data-act]").forEach(b => b.onclick = () => act(b.dataset.act, body));
    } catch (e) { fail(body, e); }
  }
  function actionBtn(r) {
    const L = { settings: "Settings", test_mic: "Test mic", test_voice: "Test voice", why_slow: "", models: "Models", copy: "", rollback: "Roll back" };
    const l = L[r.action];
    return l ? `<button type="button" class="btn" data-act="${esc(r.action)}">${l}</button>` : "";
  }
  async function act(a, body) {
    const out = id => body.querySelector(`[data-out="${id}"]`);
    if (a === "settings") { close(); document.getElementById("atelierSettingsBackdrop")?.classList.add("open"); return; }
    if (a === "models") return models();
    if (a === "test_mic") { const o = out("mic"); o.innerHTML = `<div class="r2-bar"><span class="r2-meter"><b></b></span></div><div></div>`;
      return startMeter(o.querySelector("b"), o.lastElementChild); }
    if (a === "test_voice") { const o = out("voice"); o.textContent = "testing…"; const d = await test("voice");
      o.innerHTML = `<span class="${d.ok ? "r2-good" : "r2-bad"}">${d.ok ? "✓" : "✗"} ${esc(d.detail || "")}</span>`; return; }
    if (a === "rollback") {
      if (!confirm("Roll back to the last version that worked? Atelier's code files are replaced; your library, notes and settings stay. Updates pause until you turn them back on.")) return;
      try { const d = await api("/api/health/rollback", { body: { confirm: true } }); out("rollback").textContent = d.message || ""; }
      catch (e) { out("rollback").textContent = e.message; }
    }
  }
  async function copyForClaude(note) {
    try {
      const d = await api("/api/health/copy");
      const ok = await copyText(d.text);
      note.innerHTML = (ok ? "Copied. " : "Couldn't reach the clipboard. ") + "Left out: " + (d.left_out || []).map(x => `<span class="r2-chip">${esc(x)}</span>`).join("");
      if (!ok) { const pre = document.createElement("div"); pre.className = "r2-mono"; pre.textContent = d.text; note.after(pre); }
    } catch (e) { note.textContent = e.message; }
  }

  /* ---------- Models (fits-your-GPU lights) ---------- */
  async function models() {
    const body = open("Models", "Green fits your GPU. Yellow spills into system RAM (slower). Red won't fit.");
    try {
      const d = await api("/api/health/models");
      if (!d.ok) { body.innerHTML = `<p class="r2-bad">${esc(d.reason)}</p>`; return; }
      const g = d.gpu ? `${esc(d.gpu.name)}: ${d.gpu.total_gb.toFixed(0)} GB, ${d.gpu.used_gb.toFixed(1)} GB in use` : "No NVIDIA GPU found";
      body.innerHTML = `<p class="r2-note">${g}. Sizes include room for ${esc(d.context)} tokens of context.</p>
        <table><tr><th></th><th>Model</th><th>Size</th><th>Context</th><th>Can</th><th>Fit</th></tr>
        ${d.models.map(m => `<tr><td><span class="r2-dot ${esc(m.light)}"></span></td><td><b>${esc(m.name)}</b><div class="r2-fix">${esc([m.params, m.quant].filter(Boolean).join(" · "))}</div></td>
          <td>${m.size_gb} GB${m.kv_gb ? ` + ${m.kv_gb}` : ""}</td><td>${m.context ? m.context.toLocaleString() : "?"}</td>
          <td>${(m.capabilities || []).map(c => `<span class="r2-chip">${esc(c)}</span>`).join("")}</td>
          <td>${esc(m.why)}${m.loaded_gpu_pct != null ? `<div class="r2-fix">Loaded now: ${m.loaded_gpu_pct}% on the GPU</div>` : ""}</td></tr>`).join("")}</table>
        <p class="r2-note">Pick one in Settings → Brain → Model.</p>`;
    } catch (e) { fail(body, e); }
  }

  /* ---------- Privacy ---------- */
  async function privacy() {
    const body = open("Privacy", "Everything that can leave this PC, and one switch to stop it.");
    const render = d => {
      body.innerHTML = `<label class="atelier-toggle" style="font-size:14px"><input type="checkbox" data-r2="lo" ${d.local_only ? "checked" : ""}/>
        <span><b>Local only</b>: nothing leaves this PC (the brain must be Ollama here; Fish, OpenRouter, weather, arXiv, calendar, mail and updates stop)</span></label>
        <h4>What can leave this PC</h4><table><tr><th></th><th>Service</th><th>What it sends</th><th>When</th><th>This session</th></tr>
        ${d.services.map(s => `<tr><td><span class="r2-dot ${s.on ? (d.local_only && s.id !== "web" ? "red" : "yellow") : "unknown"}" title="${s.on ? "in use" : "not in use"}"></span></td>
          <td><b>${esc(s.name)}</b><div class="r2-fix">${esc(s.host)}</div></td><td>${esc(s.sends)}${s.note ? `<div class="r2-fix">${esc(s.note)}</div>` : ""}</td>
          <td>${esc(s.when)}</td><td>${s.calls} sent${s.blocked ? `, ${s.blocked} blocked` : ""}</td></tr>`).join("")}</table>
        <h4>Stays on this PC</h4><p>${d.stays_here.map(esc).join(" · ")}</p>
        ${d.recent.length ? `<h4>Recent connections</h4><div class="r2-mono">${d.recent.slice(0, 12).map(r => `${new Date(r.at * 1000).toLocaleTimeString()}  ${r.blocked ? "BLOCKED " : ""}${r.host}`).map(esc).join("\n")}</div>` : ""}
        <h4>Your data</h4><div class="r2-bar"><button type="button" class="btn" data-r2="export">Export everything</button>
        <label class="atelier-toggle"><input type="checkbox" data-r2="papers"/><span>include PDFs</span></label><span class="r2-note" data-r2="exp"></span></div>
        <div class="r2-bar"><input type="text" data-r2="phrase" placeholder='Type DELETE MY DATA' style="max-width:200px"/>
        <label class="atelier-toggle"><input type="checkbox" data-r2="notes"/><span>notes too</span></label>
        <label class="atelier-toggle"><input type="checkbox" data-r2="keys"/><span>keys and settings too</span></label>
        <button type="button" class="btn" data-r2="del">Delete my data</button></div>
        <p class="r2-note" data-r2="delout">Deletes chats, memories, reminders and logs. A backup of the database is made first. The library stays.</p>`;
      body.querySelector('[data-r2="lo"]').onchange = async e => { try { render(await api("/api/privacy", { body: { local_only: e.target.checked } })); } catch (x) { alert(x.message); } };
      body.querySelector('[data-r2="export"]').onclick = async () => { const o = body.querySelector('[data-r2="exp"]'); o.textContent = "exporting…";
        try { const r = await api("/api/privacy/export", { body: { include_papers: body.querySelector('[data-r2="papers"]').checked } });
          o.textContent = `Saved ${(r.bytes / 1048576).toFixed(1)} MB to ${r.path}`; } catch (x) { o.textContent = x.message; } };
      body.querySelector('[data-r2="del"]').onclick = async () => {
        const o = body.querySelector('[data-r2="delout"]'), notes = body.querySelector('[data-r2="notes"]').checked, keys = body.querySelector('[data-r2="keys"]').checked;
        if (!confirm(`Delete chats, memories, reminders and logs${notes ? ", your notes" : ""}${keys ? ", keys and settings" : ""}? This can't be undone (a database backup is made first).`)) return;
        try { const r = await api("/api/privacy/delete", { body: { confirm: body.querySelector('[data-r2="phrase"]').value, notes, keys } });
          o.innerHTML = `<span class="r2-good">Deleted.</span> Backup: ${esc(r.backup || "none")}`; } catch (x) { o.innerHTML = `<span class="r2-bad">${esc(x.message)}</span>`; } };
    };
    try { render(await api("/api/privacy")); } catch (e) { fail(body, e); }
  }

  /* ---------- About me ---------- */
  async function aboutMe() {
    const body = open("About me", "I read this note before every reply. Suggestions wait for your OK.");
    const render = d => {
      const q = d.question;
      body.innerHTML = `${q ? `<h4>Getting to know you · ${q.day} of ${q.of}</h4><p>${esc(q.question)}</p>
          <input type="text" data-r2="ans" placeholder="Your answer"/><div class="r2-bar"><button type="button" class="btn btn-primary" data-r2="answer">Answer</button>
          <button type="button" class="btn" data-r2="skip">Skip</button></div>` : ""}
        ${d.pending.length ? `<h4>Suggested for your Me note</h4>${d.pending.map(p => `<div class="r2-bar" data-sid="${p.id}"><input type="text" value="${esc(p.text)}" style="flex:1"/>
          <button type="button" class="btn btn-primary" data-keep>Keep</button><button type="button" class="btn" data-drop>Dismiss</button></div>`).join("")}` : ""}
        <h4>Me note</h4><textarea data-r2="me">${esc(d.text)}</textarea>
        <div class="r2-bar"><button type="button" class="btn btn-primary" data-r2="save">Save</button><span class="r2-note" data-r2="saved"></span></div>
        <h4>What the brain reads</h4><div class="r2-mono">${(d.brain || []).map(esc).join("\n") || "Nothing yet."}</div>`;
      const reload = async () => render(await api("/api/me"));
      const showErr = e => { const n = body.querySelector('[data-r2="saved"]'); if (n) n.textContent = e.message; };
      if (q) {
        body.querySelector('[data-r2="answer"]').onclick = async () => { try { await api("/api/me/answer", { body: { id: q.id, text: body.querySelector('[data-r2="ans"]').value } }); await reload(); } catch (e) { showErr(e); } };
        body.querySelector('[data-r2="skip"]').onclick = async () => { try { await api("/api/me/skip", { body: { id: q.id } }); await reload(); } catch (e) { showErr(e); } };
      }
      body.querySelectorAll("[data-sid]").forEach(row => {
        const id = row.dataset.sid, inp = row.querySelector("input");
        row.querySelector("[data-keep]").onclick = async () => { try { await api(`/api/me/suggestion/${id}`, { body: { approve: true, text: inp.value } }); await reload(); } catch (e) { showErr(e); } };
        row.querySelector("[data-drop]").onclick = async () => { try { await api(`/api/me/suggestion/${id}`, { body: { approve: false } }); await reload(); } catch (e) { showErr(e); } };
      });
      body.querySelector('[data-r2="save"]').onclick = async () => {
        try { await api("/api/me", { body: { text: body.querySelector('[data-r2="me"]').value } }); await reload(); const n = body.querySelector('[data-r2="saved"]'); if (n) n.textContent = "Saved."; } catch (e) { showErr(e); } };
    };
    try { render(await api("/api/me")); } catch (e) { fail(body, e); }
  }

  /* ---------- Report card ---------- */
  async function report() {
    const body = open("Report card", "The last seven days. A new one arrives each Sunday evening.");
    try {
      const d = await api("/api/report");
      body.innerHTML = `<div class="r2-mono">${esc(d.text)}</div><div class="r2-bar"><button type="button" class="btn" data-r2="save">Save to Notes</button><span class="r2-note" data-r2="n"></span></div>`;
      body.querySelector('[data-r2="save"]').onclick = async () => { const n = body.querySelector('[data-r2="n"]');
        try { const r = await api("/api/report?save=1"); if (n) n.textContent = `Saved as ${r.note}`; } catch (e) { if (n) n.textContent = e.message; } };
    } catch (e) { fail(body, e); }
  }

  /* ---------- First-light setup wizard ---------- */
  const STEPS = ["name", "avatar", "gpu", "brain", "mic", "voice", "calendar"];
  async function wizard(i = 0) {
    stopMeter();
    const body = open("First light", "A few steps to get Atelier ready. Skip anything; rerun from Settings.");
    let c;
    try { c = await api("/api/setup"); } catch (e) { return fail(body, e); }
    const step = STEPS[i], s = c.settings || {};
    const bar = `<div class="r2-steps">${STEPS.map((_, k) => `<i class="${k <= i ? "on" : ""}"></i>`).join("")}</div>`;
    const nav = `<div class="r2-bar"><button type="button" class="btn" data-w="back" ${i ? "" : "disabled"}>Back</button>
      <button type="button" class="btn btn-primary" data-w="next">${i === STEPS.length - 1 ? "Finish" : "Next"}</button>
      <button type="button" class="btn" data-w="skip">Skip setup</button><span class="r2-note" data-w="msg"></span></div>`;
    let html = "";
    if (step === "name") html = `<h4>Your name</h4><p>What should I call you?</p><input type="text" data-w="v" value="${esc(s.user_name || "")}" placeholder="Name"/>`;
    if (step === "avatar") html = `<h4>Your companion</h4><div class="r2-bar">
      <label><input type="radio" name="r2av" value="girl" ${s.companion_avatar !== "orb" ? "checked" : ""}/> Archivist (girl)</label>
      <label><input type="radio" name="r2av" value="orb" ${s.companion_avatar === "orb" ? "checked" : ""}/> Ferrofluid orb</label></div>`;
    if (step === "gpu") html = `<h4>Graphics card</h4><p>${c.gpu ? `${esc(c.gpu.name)} with ${c.gpu.total_gb.toFixed(0)} GB of memory.` : "No NVIDIA GPU found. The brain will run on the CPU (slower, still fine)."}</p>
      <p>Suggested brain: <b>${esc(c.recommend.model)}</b>. ${esc(c.recommend.why)}</p>`;
    if (step === "brain") html = `<h4>Ollama and models</h4><p class="${c.brain.ok ? "r2-good" : "r2-bad"}">${c.brain.ok ? "✓" : "✗"} ${esc(c.brain.detail)}</p>
      ${c.brain.fix ? `<p>${esc(c.brain.fix)}</p>` : ""}<div class="r2-bar"><button type="button" class="btn" data-w="recheck">Check again</button>
      <button type="button" class="btn" data-w="models">See which models fit</button></div>`;
    if (step === "mic") html = `<h4>Microphone and wake word</h4><div class="r2-bar"><button type="button" class="btn" data-w="mic">Test mic</button><span class="r2-meter"><b></b></span></div>
      <p class="r2-note" data-w="micout"></p><div class="r2-bar"><button type="button" class="btn" data-w="wake">Say “${esc(s.wake_word || "Atelier")}”</button></div><p class="r2-note" data-w="wakeout"></p>`;
    if (step === "voice") html = `<h4>Voice</h4><p>Fish Audio gives me a natural voice (optional). Your key is kept in the system keychain.</p>
      <div class="r2-bar" style="display:grid;grid-template-columns:90px 1fr"><span>API key</span><input type="password" data-w="key" autocomplete="off" placeholder="${c.has.fish_api_key ? "saved (leave blank to keep)" : "paste Fish Audio API key"}"/>
      <span>Voice ID</span><input type="text" data-w="vid" value="${esc(s.fish_voice || "")}" placeholder="optional reference id"/></div>
      <div class="r2-bar"><button type="button" class="btn" data-w="vtest">Save and test</button><button type="button" class="btn" data-w="sys">Use the system voice</button></div><p class="r2-note" data-w="vout"></p>`;
    if (step === "calendar") html = `<h4>Calendar</h4><p>Paste your calendar's secret iCal link (Google Calendar: Settings → your calendar → Integrate calendar). Read-only.</p>
      <input type="password" data-w="ics" autocomplete="off" placeholder="${c.has.calendar_ics_url ? "saved (leave blank to keep)" : "https://…/basic.ics"}"/>
      <div class="r2-bar"><button type="button" class="btn" data-w="ctest">Save and test</button></div><p class="r2-note" data-w="cout"></p>`;
    body.innerHTML = bar + html + nav;
    const $w = k => body.querySelector(`[data-w="${k}"]`), msg = t => { $w("msg").textContent = t; };
    async function commit() {
      if (step === "name") { const v = $w("v").value.trim(); if (v) await saveSettings({ user_name: v }); }
      if (step === "avatar") { const v = body.querySelector('input[name="r2av"]:checked')?.value; if (v) await saveSettings({ companion_avatar: v }); }
      if (step === "voice") { const k = $w("key").value.trim(), v = $w("vid").value.trim();
        if (k || v !== (s.fish_voice || "")) await saveSettings({ voice_provider: "fish", fish_voice: v, ...(k ? { fish_api_key: k } : {}) }); }
      if (step === "calendar") { const u = $w("ics").value.trim(); if (u) await saveSettings({ calendar_ics_url: u }); }
      await api("/api/setup", { body: { step, result: "done" } });
    }
    $w("back").onclick = () => wizard(Math.max(0, i - 1));
    $w("skip").onclick = async () => { await api("/api/setup", { body: { skipped: true } }).catch(() => {}); close(); };
    $w("next").onclick = async () => {
      try { await commit(); } catch (e) { msg(e.message); return; }
      if (i === STEPS.length - 1) { await api("/api/setup", { body: { done: true } }); close(); maybeQuestion(); } else wizard(i + 1);
    };
    if (step === "brain") { $w("recheck").onclick = () => wizard(i); $w("models").onclick = models; }
    if (step === "mic") { $w("mic").onclick = () => startMeter(body.querySelector(".r2-meter b"), $w("micout")); $w("wake").onclick = () => wakeTest($w("wakeout")); }
    if (step === "voice") {
      $w("vtest").onclick = async () => { try { await commit(); const d = await test("voice"); $w("vout").innerHTML = `<span class="${d.ok ? "r2-good" : "r2-bad"}">${d.ok ? "✓" : "✗"} ${esc(d.detail)}</span>`; } catch (e) { $w("vout").textContent = e.message; } };
      $w("sys").onclick = async () => { try { await saveSettings({ voice_provider: "system" }); $w("vout").textContent = "Using the system voice."; } catch (e) { $w("vout").textContent = e.message; } };
    }
    if (step === "calendar") $w("ctest").onclick = async () => { try { await commit(); const d = await test("calendar"); $w("cout").innerHTML = `<span class="${d.ok ? "r2-good" : "r2-bad"}">${d.ok ? "✓" : "✗"} ${esc(d.detail || "")}</span>`; } catch (e) { $w("cout").textContent = e.message; } };
  }

  /* ---------- Daily get-to-know-you toast ---------- */
  async function maybeQuestion() {
    if (document.getElementById("r2Toast")) return;
    let d; try { d = await api("/api/me"); } catch { return; }
    const q = d.question; if (!q) return;
    modal();
    const t = document.createElement("div"); t.id = "r2Toast";
    t.innerHTML = `<div class="r2-note">Getting to know you · ${q.day} of ${q.of}</div><div>${esc(q.question)}</div>
      <input type="text" placeholder="Your answer (optional)"/><div style="display:flex;gap:8px"><button type="button" class="btn btn-primary">Answer</button><button type="button" class="btn">Not now</button><button type="button" class="btn">Skip</button></div>`;
    const [ans, later, skip] = t.querySelectorAll("button"), inp = t.querySelector("input");
    ans.onclick = async () => { const r = await api("/api/me/answer", { body: { id: q.id, text: inp.value } }).catch(() => null);
      t.innerHTML = r && r.suggestion ? `Thanks. I've suggested “${esc(r.suggestion.text)}” for your Me note; keep it in Settings → About me.` : "Thanks."; setTimeout(() => t.remove(), 6000); };
    later.onclick = () => t.remove();
    skip.onclick = async () => { await api("/api/me/skip", { body: { id: q.id } }).catch(() => {}); t.remove(); };
    document.body.appendChild(t);
  }

  /* ---------- wiring ---------- */
  const actions = { doctor, slow: doctor, models, privacy, me: aboutMe, report, setup: () => wizard(0) };
  function bind() {
    document.querySelectorAll("[data-r2-open]").forEach(b => { if (!b._r2) { b._r2 = 1; b.addEventListener("click", () => actions[b.dataset.r2Open]?.()); } });
  }
  async function boot() {
    bind();
    if (!LOCAL) return;
    try {
      const st = await api("/api/setup?state=1");
      if (st.state && st.state.show) { setTimeout(() => wizard(0), 1200); return; }
    } catch { return; }
    setTimeout(maybeQuestion, 4000);
  }
  window.AtelierHealth = { doctor, models, privacy, aboutMe, report, wizard, copyForClaude };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot); else boot();
})();
