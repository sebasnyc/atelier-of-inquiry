/* Atelier: trust light, hearing log, wake-word teaching, voice extras (settings).
   - light(): a small amber light while a request that may send audio off this PC is running
     (Fish Audio voice, cloud transcription). Which paths are cloud comes from /api/voice/trust.
   - mountSettings(panel, teach): hearing log (last 20, deletable), where audio went, Whisper status,
     stock phrases, and the "teach your wake word" recorder. */
(() => {
  "use strict";
  const T = { cloud: {}, enabled: true, n: 0, el: null, hideT: 0, booted: false };
  const rawFetch = window.fetch ? window.fetch.bind(window) : null;
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const J = { "Content-Type": "application/json" };

  async function refresh() {
    if (!rawFetch) return T;
    try { const d = await (await rawFetch("/api/voice/trust")).json(); T.cloud = d.cloud || {}; T.enabled = d.enabled !== false; } catch {}
    return T;
  }
  // which cloud service a request may send audio to ("" = stays on this PC)
  function dest(url, init) {
    const req = url && typeof url === "object";
    const u = String(req ? (url.url || "") : (url || ""));
    const method = (init && init.method) || (req && url.method) || "";
    const post = String(method).toUpperCase() === "POST";
    if (u.includes("/api/companion/tts")) return T.cloud.voice || "";
    if (post && (u.includes("/api/jarvis/transcribe") || u.includes("/api/jarvis/wake"))) return T.cloud.ears || "";
    return "";
  }
  function show(d) {
    if (!T.el || !T.enabled) return;
    clearTimeout(T.hideT);
    T.el.querySelector("span").textContent = "→ " + d;
    T.el.title = `Audio is going to ${d}`;
    T.el.style.display = "flex";
  }
  function hide() { if (T.el) T.el.style.display = "none"; }
  if (rawFetch && !window.__atelierTrust) {
    window.__atelierTrust = true;
    window.fetch = function (input, init) {
      const url = typeof input === "string" ? input : (input && input.url) || "";
      const method = (init && init.method) || (input && typeof input === "object" && input.method) || "";
      const d = dest(input, init);
      const p = rawFetch(input, init);
      if (String(url).includes("/api/companion/settings") && String(method).toUpperCase() === "POST") p.then(() => refresh(), () => {});
      if (!d) return p;
      T.n++; show(d);
      const done = () => { T.n = Math.max(0, T.n - 1); if (!T.n) { clearTimeout(T.hideT); T.hideT = setTimeout(() => { if (!T.n) hide(); }, 700); } };
      p.then(done, done);
      return p;
    };
  }
  function light(opts = {}) {
    if (T.el || T.booted) return T.el;
    T.booted = true;
    const pos = opts.corner === "bl" ? "left:8px;bottom:8px" : "left:6px;top:6px";
    const mk = () => {
      if (T.el) return;
      const el = document.createElement("div");
      el.id = "atelierTrust"; el.setAttribute("role", "status");
      el.style.cssText = `position:fixed;${pos};z-index:2147483000;display:none;align-items:center;gap:6px;padding:3px 9px 3px 7px;` +
        'border-radius:8px 2px 8px 2px;background:var(--paper,rgba(19,13,33,.86));border:1px solid var(--gold-line,rgba(234,192,91,.42));' +
        'color:var(--gold,#eac05b);font:500 10px/1.35 var(--font-mono,"Azeret Mono",Consolas,monospace);pointer-events:none;letter-spacing:.04em;';
      el.innerHTML = '<i style="width:6px;height:6px;border-radius:50%;background:var(--gold,#eac05b);display:inline-block"></i><span></span>';
      document.body.appendChild(el); T.el = el;
    };
    if (document.body) mk(); else document.addEventListener("DOMContentLoaded", mk, { once: true });
    refresh(); setInterval(refresh, 60000);
    return T.el;
  }

  /* ---------- settings panel ---------- */
  const when = ts => { try { return new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); } catch { return ""; } };
  async function getJ(u, o) { try { const r = await rawFetch(u, o); return await r.json(); } catch { return null; } }

  async function renderPanel(el) {
    const [ears, stock, heard, trust] = await Promise.all([getJ("/api/voice/ears"), getJ("/api/voice/stock"), getJ("/api/voice/heard"), getJ("/api/voice/trust")]);
    const e = ears || {};
    const earsLine = e.provider === "builtin"
      ? (e.installed ? `Whisper ${esc(e.model)} on ${e.device === "cuda" ? "the GPU" : "the CPU"} (${esc(e.compute)})${e.loaded ? ", loaded" : ""}${e.note ? " — " + esc(e.note) : ""}` : "Built-in Whisper isn't installed.")
      : "Built-in Whisper isn't the chosen Ears option.";
    const st = stock || {}, nStock = (st.cached || []).length, nAll = (st.phrases || []).length;
    const items = (heard && heard.items) || [];
    const went = ((trust && trust.recent) || []).slice(0, 5);
    const cloud = (trust && trust.cloud) || {};
    const paths = [cloud.ears && `transcription → ${esc(cloud.ears)}`, cloud.voice && `voice → ${esc(cloud.voice)}`, cloud.brain && `brain → ${esc(cloud.brain)} (text)`].filter(Boolean);
    el.innerHTML = `
      <div class="set-row"><span>Ears now</span><div>${earsLine}</div></div>
      <div class="set-row"><span>Leaves this PC</span><div>${paths.length ? paths.join(" · ") : "nothing: voice and ears stay local"}${went.length ? `<br><small>last: ${went.map(w => `${esc(w.dest)} ${when(w.ts)}`).join(", ")}</small>` : ""}</div></div>
      <div class="set-row"><span>Short phrases</span><div>${nStock}/${nAll} saved in the Fish voice ${st.running ? "(recording…)" : ""} <button type="button" class="btn" data-hv="stock">Save them now</button>${st.error ? `<br><small>${esc(st.error)}</small>` : ""}</div></div>
      <div class="set-row"><span>Hearing log</span><div>
        ${items.length ? `<ol style="margin:0;padding-left:18px;max-height:180px;overflow:auto">${items.map(i => `<li>${esc(i.text)} <small>${when(i.ts)} · ${esc(i.provider || "")}${i.cloud ? " (cloud)" : ""}${i.purpose === "wake" ? " · wake check" : ""}</small> <button type="button" class="btn" data-hv="del" data-id="${esc(i.id)}" aria-label="Delete">×</button></li>`).join("")}</ol>
          <button type="button" class="btn" data-hv="clear">Delete all</button>` : "<small>Nothing heard yet.</small>"}
      </div></div>`;
    el.onclick = async ev => {
      const b = ev.target.closest("[data-hv]"); if (!b) return;
      b.disabled = true;
      if (b.dataset.hv === "stock") await getJ("/api/voice/stock", { method: "POST", headers: J, body: "{}" });
      else if (b.dataset.hv === "del") await getJ("/api/voice/heard/" + encodeURIComponent(b.dataset.id), { method: "DELETE" });
      else if (b.dataset.hv === "clear") await getJ("/api/voice/heard", { method: "DELETE" });
      renderPanel(el);
    };
  }

  /* ---------- teach your wake word (#14) ---------- */
  const SR = 16000;
  async function recordClip(secs = 1.8) {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    const AC = window.AudioContext || window.webkitAudioContext, ac = new AC();
    try {
      const src = ac.createMediaStreamSource(stream), proc = ac.createScriptProcessor(2048, 1, 1), mute = ac.createGain(); mute.gain.value = 0;
      const chunks = []; let len = 0; const ratio = ac.sampleRate / SR, want = Math.round(secs * SR);
      await new Promise(res => {
        proc.onaudioprocess = e => {
          const d = e.inputBuffer.getChannelData(0), n = Math.floor(d.length / ratio), o = new Int16Array(n);
          for (let i = 0; i < n; i++) { const a = Math.floor(i * ratio), b = Math.min(d.length, Math.floor((i + 1) * ratio)); let s = 0; for (let j = a; j < b; j++) s += d[j]; o[i] = Math.max(-1, Math.min(1, s / Math.max(1, b - a))) * 0x7fff; }
          chunks.push(o); len += n; if (len >= want) res();
        };
        src.connect(proc); proc.connect(mute); mute.connect(ac.destination);
      });
      proc.onaudioprocess = null; proc.disconnect(); src.disconnect();
      return window.AtelierWake.wav(chunks, len);
    } finally { stream.getTracks().forEach(t => t.stop()); ac.close().catch(() => {}); }
  }
  const b64 = blob => new Promise((res, rej) => { const r = new FileReader(); r.onloadend = () => res(r.result); r.onerror = rej; r.readAsDataURL(blob); });

  async function renderTeach(el, msg) {
    const st = (await getJ("/api/voice/wake-samples")) || { counts: { pos: 0, neg: 0 }, target: 20, word: "atelier" };
    const c = st.counts || {}, word = st.word || "atelier";
    el.innerHTML = `<div>${c.pos || 0}/${st.target || 20} clips of “${esc(word)}” · ${c.neg || 0} of other words
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:4px">
        <button type="button" class="btn" data-tw="pos">Record “${esc(word)}”</button>
        <button type="button" class="btn" data-tw="neg">Record other words</button>
        <button type="button" class="btn" data-tw="clear">Delete clips</button></div>
      <small>${esc(msg || (st.ready ? "Enough clips. Train on your desktop: python scripts/train_wake_word.py" : "Say the word once per clip, in a normal voice, from where you usually sit."))}</small></div>`;
    el.onclick = async ev => {
      const b = ev.target.closest("[data-tw]"); if (!b) return;
      const kind = b.dataset.tw;
      if (kind === "clear") { await getJ("/api/voice/wake-samples", { method: "DELETE" }); renderTeach(el, "Clips deleted."); return; }
      if (!navigator.mediaDevices || !window.AtelierWake) { renderTeach(el, "The microphone isn't available here."); return; }
      el.querySelectorAll("button").forEach(x => { x.disabled = true; });
      el.querySelector("small").textContent = kind === "pos" ? `Say “${word}” now…` : "Say a few other words now…";
      let note = "";
      try {
        const clip = await recordClip(1.8);
        const d = await getJ("/api/voice/wake-samples", { method: "POST", headers: J, body: JSON.stringify({ audio_base64: await b64(clip), kind }) });
        note = d && d.error ? d.error : "Saved.";
      } catch (e) { note = "Couldn't record: " + (e && e.message ? e.message : "microphone error"); }
      renderTeach(el, note);
    };
  }

  function mountSettings(panel, teach) {
    if (panel) renderPanel(panel);
    if (teach) renderTeach(teach);
  }

  window.AtelierHearing = { light, refresh, dest, mountSettings, state: T };
})();
