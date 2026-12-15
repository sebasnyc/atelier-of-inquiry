/* Voice effects for server-spoken audio (Fish Audio, System). Original = untouched. */
(function () {
  const IR = new Map();
  const clamp = (v, lo, hi, d) => { v = Number(v); return Number.isFinite(v) ? Math.max(lo, Math.min(hi, v)) : d; };

  function impulse(ac, sec, decay) {
    const k = ac.sampleRate + ":" + sec.toFixed(2) + ":" + decay;
    if (IR.has(k)) return IR.get(k);
    const n = Math.max(1, Math.floor(ac.sampleRate * sec)), b = ac.createBuffer(2, n, ac.sampleRate);
    for (let c = 0; c < 2; c++) {
      const d = b.getChannelData(c); let e = 0;
      for (let i = 0; i < n; i++) { d[i] = (Math.random() * 2 - 1) * Math.pow(1 - i / n, decay); e += d[i] * d[i]; }
      const g = 1 / Math.sqrt(e || 1); for (let i = 0; i < n; i++) d[i] *= g;
    }
    IR.set(k, b);
    return b;
  }
  function shaper(ac, k) {
    const w = ac.createWaveShaper(), n = 1024, c = new Float32Array(n);
    for (let i = 0; i < n; i++) { const x = i * 2 / n - 1; c[i] = (3 + k) * x * 20 * (Math.PI / 180) / (Math.PI + k * Math.abs(x)); }
    w.curve = c; w.oversample = "2x";
    return w;
  }

  function build(ac, kind, inp, out) {
    const osc = [];
    const bq = (type, f, q, g) => { const b = ac.createBiquadFilter(); b.type = type; b.frequency.value = f; if (q != null) b.Q.value = q; if (g != null) b.gain.value = g; return b; };
    const gain = v => { const g = ac.createGain(); g.gain.value = v; return g; };
    const comp = (th, r) => { const c = ac.createDynamicsCompressor(); c.threshold.value = th; c.ratio.value = r; c.attack.value = 0.004; c.release.value = 0.2; return c; };
    const line = (...xs) => { for (let i = 0; i < xs.length - 1; i++) xs[i].connect(xs[i + 1]); };
    const comb = (src, ms, fb) => { const sum = gain(1), d = ac.createDelay(0.1), f = gain(fb); d.delayTime.value = ms / 1000; src.connect(sum); line(sum, d, f, sum); return sum; };
    const lfo = (hz, depth, param) => { const o = ac.createOscillator(), g = gain(depth); o.frequency.value = hz; line(o, g, param); o.start(); osc.push(o); };
    const verb = (sec, decay, lvl) => { const cv = ac.createConvolver(); cv.buffer = impulse(ac, sec, decay); const g = gain(lvl); line(cv, g); return [cv, g]; };

    switch (kind) {
      case "studio":
        line(inp, bq("lowshelf", 160, null, 2.5), bq("peaking", 3200, 0.9, 3), bq("highshelf", 9500, null, 2), comp(-24, 3), out); break;
      case "helmet": {
        const hp = bq("highpass", 170, 0.7); inp.connect(hp);
        line(comb(hp, 7.5, 0.55), bq("peaking", 900, 2, 4), bq("lowpass", 3800, 0.8), gain(0.6), out); break;
      }
      case "radio":
        line(inp, bq("highpass", 420, 0.7), bq("lowpass", 3000, 0.9), shaper(ac, 8), bq("peaking", 1700, 1.2, 5), comp(-28, 6), gain(0.8), out); break;
      case "android": {
        const am = gain(0.6); lfo(70, 0.4, am.gain);
        const hp = bq("highpass", 140, 0.7); inp.connect(hp);
        line(comb(hp, 12, 0.35), am, bq("peaking", 2400, 1.4, 3), gain(0.8), out); break;
      }
      case "deep":
        line(inp, bq("lowshelf", 200, null, 5), bq("highshelf", 6000, null, -2), comp(-22, 3), out); break;
      case "hall": {
        const [cv, g] = verb(3, 2.4, 0.9); inp.connect(cv); g.connect(out);
        line(inp, gain(0.55), out); break;
      }
      case "ethereal": {
        const hs = bq("highshelf", 7000, null, 4); inp.connect(hs); hs.connect(out);
        [[0.018, 0.25], [0.026, 0.33]].forEach(([t, hz]) => { const d = ac.createDelay(0.1); d.delayTime.value = t; lfo(hz, 0.004, d.delayTime); line(inp, d, gain(0.45), out); });
        const [cv, g] = verb(2.2, 3, 0.6); hs.connect(cv); g.connect(out); break;
      }
      default: inp.connect(out);
    }
    return osc;
  }

  window.AtelierFX = {
    /* Wire src -> effects -> dest. Returns a cleanup function. */
    connect(ac, src, dest, s) {
      s = s || {};
      const kind = s.voice_fx || "original";
      const amt = clamp(s.voice_fx_amount, 0, 10, 6) / 10, room = clamp(s.voice_room, 0, 10, 0) / 10;
      const semi = clamp(s.voice_pitch, -6, 6, 0) + (kind === "deep" ? -3 : 0);
      if (semi && src.detune) src.detune.value = semi * 100;
      if ((kind === "original" || !amt) && !room) { src.connect(dest); return () => {}; }
      const inp = ac.createGain(); src.connect(inp);
      let osc = [];
      if (kind !== "original" && amt > 0) {
        const dry = ac.createGain(), wet = ac.createGain();
        dry.gain.value = 1 - amt; wet.gain.value = amt;
        inp.connect(dry); dry.connect(dest);
        osc = build(ac, kind, inp, wet); wet.connect(dest);
      } else inp.connect(dest);
      if (room > 0) {
        const cv = ac.createConvolver(), g = ac.createGain();
        cv.buffer = impulse(ac, 0.4 + 2.2 * room, 3); g.gain.value = 0.55 * room;
        inp.connect(cv); cv.connect(g); g.connect(dest);
      }
      return () => setTimeout(() => { osc.forEach(o => { try { o.stop(); } catch {} }); try { inp.disconnect(); } catch {} }, 3500);
    },
  };
})();
