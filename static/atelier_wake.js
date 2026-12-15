/* Atelier local wake word gate — shared by the studio and the orb.
   In hands-free mode a VAD-started phrase is first sent (its first ~1.5 s) to /api/jarvis/wake.
   Only a hit lets the phrase (or the next one) reach the transcriber. Any failure returns hit:null,
   and the page falls back to its old transcribe-and-match path. */
(() => {
  const SR = 16000, PREROLL = 0.45;
  function wav(chunks, len) {
    const buf = new ArrayBuffer(44 + len * 2), v = new DataView(buf);
    const w = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
    w(0, "RIFF"); v.setUint32(4, 36 + len * 2, true); w(8, "WAVE"); w(12, "fmt ");
    v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
    v.setUint32(24, SR, true); v.setUint32(28, SR * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
    w(36, "data"); v.setUint32(40, len * 2, true);
    let off = 44; for (const c of chunks) for (let i = 0; i < c.length; i++, off += 2) v.setInt16(off, c[i], true);
    return new Blob([buf], { type: "audio/wav" });
  }
  const b64 = b => new Promise((res, rej) => { const r = new FileReader(); r.onloadend = () => res(r.result); r.onerror = rej; r.readAsDataURL(b); });
  const words = t => String(t || "").split(/\s+/).filter(Boolean).length;

  function create() {
    const st = { enabled: false, ready: false, engine: "off", detail: "", window: 1.5, failAt: 0 };
    async function refresh() {
      try {
        const r = await fetch("/api/jarvis/wake");
        if (!r.ok) throw 0;
        const d = await r.json();
        Object.assign(st, { enabled: !!d.enabled, ready: !!d.ready, engine: d.engine || "off", detail: d.detail || "",
                            window: Number(d.window_s) || 1.5, failAt: 0 });
      } catch { st.ready = false; }
      return st;
    }
    // gate is skipped for a minute after a failure so speech still gets through the old path
    const active = () => st.enabled && st.ready && Date.now() - st.failAt > 60000;
    const samples = () => Math.round((st.window + PREROLL) * SR);
    function probe(cap) {
      if (cap.wakeP) return cap.wakeP;
      const lim = samples(), parts = []; let n = 0;
      for (const c of cap.chunks) { if (n >= lim) break; const t = c.length <= lim - n ? c : c.subarray(0, lim - n); parts.push(t); n += t.length; }
      cap.wakeP = (async () => {
        try {
          const audio_base64 = await b64(wav(parts, n));
          const r = await fetch("/api/jarvis/wake", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ audio_base64 }) });
          const d = r.ok ? await r.json() : { hit: null, error: `HTTP ${r.status}` };
          if (d.hit !== true && d.hit !== false) st.failAt = Date.now();
          return d;
        } catch (e) { st.failAt = Date.now(); return { hit: null, error: e.message }; }
      })();
      return cap.wakeP;
    }
    // true when the whole phrase fits in the probe window (a bare "Atelier", maybe with a short command)
    const short = cap => cap.len <= samples() + SR * 0.2;
    return { state: st, refresh, active, probe, samples, short, words };
  }
  window.AtelierWake = { create, wav, words };
})();
