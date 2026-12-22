/* A.T.E.L.I.E.R. orb v4 — living ferrofluid inside a quiet circuit shell.
   AtelierOrb.render(ctx, W, H, t, { mode, energy, bands[48], td, theme, ivory, dpr, cy, scale, fx: { tool, alert } })
   mode rest|listening|thinking|speaking|sleep · theme plum|ivory|solarcore · fx 0..1 overlays (cyan data ring / amber alert) */
(function () {
  const TAU = Math.PI * 2;
  function rng(seed) {
    return () => { seed |= 0; seed = (seed + 0x6d2b79f5) | 0; let x = Math.imul(seed ^ (seed >>> 15), 1 | seed); x = (x + Math.imul(x ^ (x >>> 7), 61 | x)) ^ x; return ((x ^ (x >>> 14)) >>> 0) / 4294967296; };
  }
  const sph = (lat, lon, r) => { const c = Math.cos(lat); return [r * c * Math.cos(lon), r * Math.sin(lat), r * c * Math.sin(lon)]; };
  const bandOf = lon => (((Math.floor((((lon % TAU) + TAU) % TAU) / TAU * 48)) % 48) + 48) % 48;
  const norm = v => { const l = Math.hypot(v[0], v[1], v[2]) || 1; return [v[0] / l, v[1] / l, v[2] / l]; };
  const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];

  function traces(R, n, r, strata, seed) {
    const out = [], st = 0.034;
    let guard = 0;
    while (out.length < n && guard++ < n * 20) {
      const s = strata[Math.floor(R() * strata.length)];
      let lat = s + (R() - 0.5) * 0.22, lon = R() * TAU;
      const m = Math.sin(lon * 3 + seed) * Math.cos(lat * 4 + seed * 0.7) + Math.sin(lon * 7 + lat * 5 + seed) * 0.5;
      if (m < -0.35) continue;
      const pts = [], bands = [], L = 6 + Math.floor(R() * 26);
      let dir = R() < 0.5 ? 1 : -1, jog = 0;
      for (let i = 0; i < L; i++) {
        const p = sph(lat, lon, r); pts.push(p[0], p[1], p[2]); bands.push(bandOf(lon));
        const q = R();
        lat += Math.sin(i * 2.3 + seed + lon * 9) * st * 0.18;
        if (jog > 0) { lat += st * (jog % 2 ? 1 : -1) * 0.9; jog--; }
        else if (q < 0.12) jog = 1 + Math.floor(R() * 2) * 2;
        else if (q < 0.2) { lat += st * (R() < 0.5 ? 1 : -1) * 0.7; lon += dir * st; }
        else lon += dir * st * (0.8 + R() * 0.5) / Math.max(0.35, Math.cos(lat));
        lat = Math.max(-1.38, Math.min(1.38, lat));
      }
      out.push({ p: new Float32Array(pts), b: Uint8Array.from(bands), a: 0.55 + R() * 0.45, pad: R() < 0.6 });
    }
    return out;
  }
  function arcs(R, n, r) {
    const out = [];
    for (let k = 0; k < n; k++) {
      const lat = (R() - 0.5) * 2.4, l0 = R() * TAU, span = 0.4 + R() * 2.2;
      let lon = l0;
      while (lon < l0 + span) {
        const seg = 0.12 + R() * 0.6, pts = [], bands = [];
        for (let x = lon; x <= Math.min(lon + seg, l0 + span); x += 0.06) { const p = sph(lat, x, r); pts.push(p[0], p[1], p[2]); bands.push(bandOf(x)); }
        if (pts.length >= 6) out.push({ p: new Float32Array(pts), b: Uint8Array.from(bands), a: 0.4 + R() * 0.4 });
        lon += seg + 0.06 + R() * 0.3;
      }
    }
    return out;
  }
  function band(R) {
    const out = [];
    for (let k = 0; k < 3; k++) {
      const r = 1.05 + k * 0.035; let a = R() * TAU; const end = a + TAU;
      while (a < end) {
        const seg = 0.2 + R() * 1.1, pts = [], bands = [];
        for (let x = a; x <= Math.min(a + seg, end); x += 0.05) { pts.push(r * Math.cos(x), 0, r * Math.sin(x)); bands.push(bandOf(x)); }
        if (pts.length >= 5) out.push({ p: new Float32Array(pts), b: Uint8Array.from(bands), a: 0.4 + R() * 0.4 });
        a += seg + 0.12 + R() * 0.7;
      }
    }
    return out;
  }

  const R = rng(1607);
  const G = {
    outer: traces(R, 360, 1, [-1.12, -0.78, -0.42, -0.08, 0.3, 0.66, 1.0, 1.25], 1.3),
    crust: traces(R, 90, 1.08, [-1.18, -1.02, 0.98, 1.16], 6.2),
    shell: traces(R, 110, 0.86, [-0.9, -0.5, 0.0, 0.5, 0.92], 4.1),
    arcs: arcs(R, 6, 0.94),
    band: band(R),
    packets: Array.from({ length: 40 }, () => ({ tr: Math.floor(R() * 360), u: R(), v: 0.4 + R() * 0.9, rose: R() < 0.15 })),
    dust: Array.from({ length: 70 }, () => { const lat = Math.asin(R() * 2 - 1), lon = R() * TAU; return { p: sph(lat, lon, 0.62 + R() * 0.7), ph: R() * TAU, s: 0.6 + R() * 1.4 }; }),
    spk: Array.from({ length: 30 }, (_, i) => 0.55 + 0.45 * Math.abs(Math.sin(i * 2.399 + 0.7) * Math.cos(i * 1.13))),
    drops: Array.from({ length: 14 }, (_, i) => {
      const ax = norm([R() - 0.5, R() - 0.5, R() - 0.5]), s0 = norm(cross(ax, norm([R() - 0.5, R() - 0.5, R() - 0.5])));
      return { ax, s0, w: (0.05 + R() * 0.09) * (R() < 0.5 ? -1 : 1), ph: R() * TAU, r: 0.042 + R() * 0.03, b: i * 3 % 48, n: 5 + Math.floor(R() * 3) };
    }),
    blobs: Array.from({ length: 6 }, (_, i) => ({ ax: norm([R() - 0.5, 1.2, R() - 0.5]), d: 0.5 + R() * 0.24, w: (0.25 + R() * 0.3) * (i % 2 ? -1 : 1), ph: (i / 6) * TAU + R(), r: 0.07 + R() * 0.05, wob: R() * TAU })),
  };

  function mat(yaw, pitch, roll) {
    const cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch), cr = Math.cos(roll), sr = Math.sin(roll);
    const a = [cy, 0, sy, sp * sy, cp, -sp * cy, -cp * sy, sp, cp * cy];
    return [cr * a[0] - sr * a[3], cr * a[1] - sr * a[4], cr * a[2] - sr * a[5], sr * a[0] + cr * a[3], sr * a[1] + cr * a[4], sr * a[2] + cr * a[5], a[6], a[7], a[8]];
  }
  function rotAxis(v, a, ang) {
    const c = Math.cos(ang), s = Math.sin(ang), d = a[0] * v[0] + a[1] * v[1] + a[2] * v[2], x = cross(a, v);
    return [v[0] * c + x[0] * s + a[0] * d * (1 - c), v[1] * c + x[1] * s + a[1] * d * (1 - c), v[2] * c + x[2] * s + a[2] * d * (1 - c)];
  }

  let cB = null, cF = null, cG = null, xB, xF, xG, ferro = null, fq = 0.75, fSlow = 0, fFast = 0, fAvg = 0, revives = 0;
  // Reusable stroke buckets & pad coords (zero Path2D / Float32Array allocations per frame)
  const _backB = [[], [], []], _frB = [[], [], []], _hotB = [], _padXY = [];
  function layers(w, h) {
    if (!cB) {
      cB = document.createElement("canvas"); cF = document.createElement("canvas"); cG = document.createElement("canvas");
      xB = cB.getContext("2d"); xF = cF.getContext("2d"); xG = cG.getContext("2d");
    }
    const gw = Math.max(1, Math.round(w / 4)), gh = Math.max(1, Math.round(h / 4));
    if (cB.width !== w || cB.height !== h) { cB.width = cF.width = w; cB.height = cF.height = h; }
    if (cG.width !== gw || cG.height !== gh) { cG.width = gw; cG.height = gh; }
    for (const x of [xB, xF]) { x.setTransform(1, 0, 0, 1, 0, 0); x.globalCompositeOperation = "source-over"; x.clearRect(0, 0, w, h); }
  }
  function getFerro() {
    if (ferro === null && window.AtelierFerro) { try { ferro = window.AtelierFerro.create(); } catch { ferro = { ok: false }; } }
    // a lost GL context (GPU reset, window move/resize on some drivers) comes back instead of leaving the flat fallback for good
    if (ferro && ferro.lost && !ferro.reviving && revives < 4) { const dead = ferro; dead.reviving = true; revives++; setTimeout(() => { if (ferro === dead) ferro = null; }, 1200); }
    return ferro && ferro.ok ? ferro : null;
  }

  function dropPositions(t, E, B, mode) {
    const sp = mode === "thinking" ? 2.6 : mode === "rest" ? 1 : 1.6;
    return G.drops.map(d => {
      const p = rotAxis(d.s0, d.ax, d.ph + t * d.w * sp), lean = 1 + (mode === "rest" ? 0.005 : 0.03 * E) * (0.5 + (B[d.b] || 0));
      return { x: p[0] * lean, y: p[1] * lean, z: p[2] * lean, r: d.r * (1 + 0.25 * E * (B[d.b] || 0)), n: d.n, b: d.b };
    });
  }
  function blobPositions(t, E, mode) {
    const sp = mode === "thinking" ? 2.4 : mode === "rest" ? 0.7 : 1.2;
    return G.blobs.map(b => {
      const v0 = norm(cross(b.ax, [1, 0, 0])), d = b.d + Math.sin(t * 0.7 + b.wob) * 0.06 + (mode === "thinking" ? 0.06 : 0), p = rotAxis(v0, b.ax, b.ph + t * b.w * sp);
      return { x: p[0] * d, y: p[1] * d, z: p[2] * d, r: b.r * (1 + Math.sin(t * 1.3 + b.wob) * 0.12 + E * 0.15) };
    });
  }

  const THEMES = {
    plum: {
      C: { front: "247,240,223", back: "168,154,184", lit: "246,217,138", hot: "253,245,222", rose: "227,130,122", halo: "138,100,188", rim: "201,164,245", pl: "234,192,91", pl2: "201,164,245", data: "155,183,240", amber: "234,192,91" },
      F: null,
    },
    ivory: {
      C: { front: "51,29,89", back: "111,82,160", lit: "74,46,120", hot: "27,21,40", rose: "154,56,70", halo: "140,100,20", rim: "74,46,120", pl: "140,100,20", pl2: "74,46,120", data: "39,88,117", amber: "140,100,20" },
      F: null, light: true,
    },
    solarcore: {
      C: { front: "253,242,220", back: "156,110,196", lit: "255,224,148", hot: "255,244,214", rose: "232,124,100", halo: "215,174,247", rim: "244,193,82", pl: "244,193,82", pl2: "215,174,247", data: "244,193,82", amber: "244,193,82", sun: "244,193,82" },
      F: { rim: [0.68, 0.44, 0.16], sky: [0.16, 0.08, 0.18], hor: [0.28, 0.14, 0.28], strip: [1.35, 1.02, 0.45], strip2: [0.95, 0.62, 1.05], kick: [1.25, 0.62, 0.34], core: [1.45, 0.88, 0.26], coreE: 0.62 },
    },
  };
  const themeOf = s => THEMES[s.theme] ? s.theme : s.ivory ? "ivory" : "plum";
  // smoothed state weights + integrated clocks: modes blend, nothing snaps
  const MX = { think: 0, listen: 0, speak: 0, sleep: 0 }, CL = { o: 0, s: 1.3, a: 0.6, b: 0, sp: 0, p: 0 };
  const lastTMap = new WeakMap();
  const PL = Array.from({ length: 84 }, (_, k) => ({ k, o: (k * 0.618) % 1, sz: 0.7 + ((k * 37) % 10) / 14 }));

  function render(ctx, W, H, t, s) {
    const dpr = s.dpr || 1, th = themeOf(s), T = THEMES[th], iv = !!T.light, E = Math.max(0, Math.min(1, s.energy || 0)), mode = s.mode || "rest", B = s.bands || [];
    const fx = s.fx || {}, fTool = Math.max(0, Math.min(1, fx.tool || 0)), fAlert = Math.max(0, Math.min(1, fx.alert || 0));
    const pw = Math.max(1, Math.round(W * dpr)), ph = Math.max(1, Math.round(H * dpr));
    layers(pw, ph);
    const cvKey = ctx.canvas || ctx;
    const prevT = lastTMap.has(cvKey) ? lastTMap.get(cvKey) : null;
    const dt = typeof s.dt === "number" ? Math.max(0, Math.min(0.1, s.dt)) : (prevT == null ? 0.016 : Math.max(0, Math.min(0.1, t - prevT)));
    lastTMap.set(cvKey, t);
    const k = Math.min(1, dt * 3);
    MX.think += ((mode === "thinking" ? 1 : 0) - MX.think) * k;
    MX.listen += ((mode === "listening" ? 1 : 0) - MX.listen) * k;
    MX.speak += ((mode === "speaking" ? 1 : 0) - MX.speak) * k;
    MX.sleep += ((mode === "sleep" ? 1 : 0) - MX.sleep) * Math.min(1, dt * 1.4);
    // r2-presence: mood (from the reply's mood tag) nudges spin speed and flare: excited quickens, sad and calm slow down
    const md = s.mood, mSpin = md === "excited" ? 1.45 : md === "happy" ? 1.15 : md === "sad" ? 0.6 : md === "thinking" ? 1.2 : 1;
    const awake = (1 - 0.75 * MX.sleep) * (s.sleepy ? 0.7 : 1) * mSpin, act = Math.min(1, MX.listen + MX.speak);
    CL.o += dt * (0.09 + 0.27 * MX.think) * awake; CL.s += dt * (0.06 + 0.2 * MX.think) * awake;
    CL.a += dt * (0.04 + 0.16 * MX.think) * awake; CL.b += dt * (0.12 + 0.38 * MX.think) * awake;
    CL.sp += dt * 0.4 * MX.think; CL.p += dt * (0.7 + 0.9 * MX.think + E * 0.6);
    const cx = pw / 2, cy = ph * (s.cy || 0.5), Rs = Math.min(pw, ph) * (s.scale || 0.38);
    const C = T.C;
    const flare = (0.008 + 0.012 * MX.think + act * (0.012 + E * 0.07)) * (md === "excited" ? 1.6 : md === "sad" ? 0.7 : 1);
    const Mo = mat(CL.o, 0.36 + Math.sin(t * 0.13) * 0.05, -0.12);
    const Ms = mat(-CL.s, 0.3, 0.05);
    const Ma = mat(-CL.a, 0.42, -0.2);
    const Mb = mat(CL.b, 0.54, -0.34);
    const P = (M, x, y, z, k) => [cx + (M[0] * x + M[1] * y + M[2] * z) * k * Rs, cy - (M[3] * x + M[4] * y + M[5] * z) * k * Rs, (M[6] * x + M[7] * y + M[8] * z) * k];

    function strokeSet(set, front, M, flareAmp, mul, width, padR) {
      for (let l = 0; l < 3; l++) { _backB[l].length = 0; _frB[l].length = 0; }
      _hotB.length = 0; _padXY.length = 0;
      const m0 = M[0], m1 = M[1], m2 = M[2], m3 = M[3], m4 = M[4], m5 = M[5], m6 = M[6], m7 = M[7], m8 = M[8];
      for (let ti = 0; ti < set.length; ti++) {
        const tr = set[ti], p = tr.p, n = p.length / 3, k = 1 + flareAmp * (B[tr.b[n >> 1]] || 0);
        let zs = 0;
        for (let i = 0; i < n; i++) {
          const o = i * 3;
          zs += m6 * p[o] + m7 * p[o + 1] + m8 * p[o + 2];
        }
        const z = (zs / n) * k, isF = z > front, lvl = isF ? (z > 0.75 ? 2 : z > 0.45 ? 1 : 0) : (z > -0.2 ? 2 : z > -0.6 ? 1 : 0);
        const bucket = isF && lvl > 0 && tr.a > 0.93 ? _hotB : (isF ? _frB : _backB)[lvl];
        bucket.push(tr, k);
        if (padR && tr.pad && isF) {
          const o = (n - 1) * 3, kRs = k * Rs;
          _padXY.push(cx + (m0 * p[o] + m1 * p[o + 1] + m2 * p[o + 2]) * kRs, cy - (m3 * p[o] + m4 * p[o + 1] + m5 * p[o + 2]) * kRs);
        }
      }
      const strokeBucket = (target, bucket) => {
        if (!bucket.length) return;
        target.beginPath();
        for (let j = 0; j < bucket.length; j += 2) {
          const tr = bucket[j], kRs = bucket[j + 1] * Rs, p = tr.p, n = p.length / 3;
          target.moveTo(cx + (m0 * p[0] + m1 * p[1] + m2 * p[2]) * kRs, cy - (m3 * p[0] + m4 * p[1] + m5 * p[2]) * kRs);
          for (let i = 1; i < n; i++) {
            const o = i * 3, x = p[o], y = p[o + 1], zz = p[o + 2];
            target.lineTo(cx + (m0 * x + m1 * y + m2 * zz) * kRs, cy - (m3 * x + m4 * y + m5 * zz) * kRs);
          }
        }
        target.stroke();
      };
      const aB = [0.06, 0.1, 0.16], aF = [0.26, 0.42, 0.62];
      xB.lineWidth = width * dpr * 0.8;
      xF.lineWidth = width * dpr;
      for (let l = 0; l < 3; l++) {
        xB.strokeStyle = `rgba(${C.back},${aB[l] * mul})`; strokeBucket(xB, _backB[l]);
        xF.strokeStyle = `rgba(${C.front},${Math.min(1, aF[l] * mul)})`; strokeBucket(xF, _frB[l]);
      }
      xF.strokeStyle = `rgba(${C.hot},${Math.min(1, 0.8 * mul)})`; xF.lineWidth = width * dpr * 1.05; strokeBucket(xF, _hotB);
      if (padR && _padXY.length) {
        xF.fillStyle = `rgba(${C.front},${0.6 * mul})`;
        xF.beginPath();
        for (let j = 0; j < _padXY.length; j += 2) {
          const px = _padXY[j], py = _padXY[j + 1];
          xF.moveTo(px + padR, py);
          xF.arc(px, py, padR, 0, TAU);
        }
        xF.fill();
      }
    }

    const glow = (iv ? 1 : 0.62 + E * 0.33) * (1 - 0.6 * MX.sleep);
    for (const x of [xB, xF]) { x.globalCompositeOperation = iv ? "source-over" : "lighter"; x.lineCap = "round"; x.lineJoin = "round"; }
    strokeSet(G.shell, 0.15, Ms, flare * 0.5, glow * 0.6, 0.5, 0);
    strokeSet(G.arcs, 0.15, Ma, flare * 0.3, glow * 0.5, 0.55, 0);
    strokeSet(G.outer, 0.15, Mo, flare, glow, 0.65, 0.75 * dpr);
    strokeSet(G.crust, 0.15, Mo, flare * 1.4, glow * 0.8, 0.55, 0.6 * dpr);
    strokeSet(G.band, 0.0, Mb, flare * 0.3, glow * (0.45 + 0.4 * fTool), 0.5, 0);

    const pv = (0.18 + 0.92 * MX.think + 0.42 * act + 1.4 * fTool) * awake;
    for (const pk of G.packets) {
      pk.u = (pk.u + pk.v * pv * dt) % 1;
      const tr = G.outer[pk.tr % G.outer.length], n = tr.p.length / 3, f = pk.u * (n - 1), i = Math.floor(f), j = Math.min(n - 1, i + 1), w = f - i;
      const r = P(Mo, tr.p[i * 3] * (1 - w) + tr.p[j * 3] * w, tr.p[i * 3 + 1] * (1 - w) + tr.p[j * 3 + 1] * w, tr.p[i * 3 + 2] * (1 - w) + tr.p[j * 3 + 2] * w, 1 + flare * (B[tr.b[i]] || 0));
      const L = r[2] > 0.15 ? xF : xB;
      L.fillStyle = `rgba(${fTool > 0.05 && !pk.rose ? C.data : pk.rose ? C.rose : C.hot},${(r[2] > 0.15 ? 0.9 : 0.3) * awake})`;
      L.beginPath(); L.arc(r[0], r[1], 0.95 * dpr, 0, TAU); L.fill();
    }
    for (const d of G.dust) {
      const r = P(Mo, d.p[0], d.p[1], d.p[2], 1), tw = 0.5 + 0.5 * Math.sin(t * d.s * 2 + d.ph), L = r[2] > 0 ? xF : xB;
      L.fillStyle = `rgba(${C.front},${(r[2] > 0 ? 0.4 : 0.15) * tw * awake})`; L.fillRect(r[0], r[1], dpr, dpr);
    }
    const sa = -1.02 + Math.sin(t * 0.21) * 0.16 + CL.sp, sl = Rs * 1.15, ca = Math.cos(sa), sn = Math.sin(sa);
    for (let k = -1; k <= 1; k++) {
      const off = k * 0.9 * dpr, g = xF.createLinearGradient(cx - ca * sl, cy - sn * sl, cx + ca * sl, cy + sn * sl), a = (0.22 - Math.abs(k) * 0.08) * (0.6 + E * 0.6) * awake;
      g.addColorStop(0, `rgba(${C.front},0)`); g.addColorStop(0.4, `rgba(${C.hot},${a})`); g.addColorStop(0.6, `rgba(${C.front},${a * 0.7})`); g.addColorStop(1, `rgba(${C.front},0)`);
      xF.strokeStyle = g; xF.lineWidth = 0.6 * dpr;
      xF.beginPath(); xF.moveTo(cx - ca * sl - sn * off, cy - sn * sl + ca * off); xF.lineTo(cx + ca * sl - sn * off, cy + sn * sl + ca * off); xF.stroke();
    }

    const F = getFerro(), Rc = Rs * 0.37;
    const p3 = { cx, cy, Rs, rot: Mo, mode, energy: E, bands: B, ivory: iv, pal: T.F, swirl: MX.think, dim: MX.sleep, heat: fAlert, quality: window.__ORB_HQ__ ? 1 : fq, fixed: !!window.__ORB_HQ__ };
    const drops = F && F.droplets ? F.droplets(t, p3) : dropPositions(t, E, B, mode === "sleep" ? "rest" : mode);
    for (const d of drops) {
      const r = P(Mo, d.x, d.y, d.z, 1); if (r[2] < 0) continue;
      const pr = (d.r || 0.05) * Rs * 2.4, pg = xF.createRadialGradient(r[0], r[1], 0, r[0], r[1], pr);
      pg.addColorStop(0, `rgba(${C.front},${((iv ? 0.16 : 0.15) + E * 0.12) * awake})`); pg.addColorStop(1, `rgba(${C.front},0)`);
      xF.fillStyle = pg; xF.beginPath(); xF.arc(r[0], r[1], pr, 0, TAU); xF.fill();
    }
    xF.globalCompositeOperation = "destination-out";
    const cut = xF.createRadialGradient(cx, cy, 0, cx, cy, Rc * 1.25);
    cut.addColorStop(0, "rgba(0,0,0,0.85)"); cut.addColorStop(0.75, "rgba(0,0,0,0.6)"); cut.addColorStop(1, "rgba(0,0,0,0)");
    xF.fillStyle = cut; xF.beginPath(); xF.arc(cx, cy, Rc * 1.25, 0, TAU); xF.fill();

    // composite
    ctx.save(); ctx.setTransform(1, 0, 0, 1, 0, 0);
    const add = !iv;
    const pulse = 0.6 + 0.4 * Math.sin(t * 5.2);
    const halo = ctx.createRadialGradient(cx, cy, Rs * 0.25, cx, cy, Rs * 1.22), hA = (0.12 + E * 0.12) * (1 - 0.65 * MX.sleep);
    halo.addColorStop(0, `rgba(${C.halo},${hA})`); halo.addColorStop(0.6, `rgba(${C.halo},${(0.035 + E * 0.05) * (1 - 0.65 * MX.sleep)})`); halo.addColorStop(1, `rgba(${C.halo},0)`);
    ctx.fillStyle = halo; ctx.beginPath(); ctx.arc(cx, cy, Rs * 1.22, 0, TAU); ctx.fill();
    if (C.sun) { // solarcore: a small sun burning behind the liquid
      const sg = ctx.createRadialGradient(cx, cy, 0, cx, cy, Rs * 0.62);
      sg.addColorStop(0, `rgba(${C.sun},${(0.34 + E * 0.2) * awake})`); sg.addColorStop(0.55, `rgba(${C.sun},${0.1 * awake})`); sg.addColorStop(1, `rgba(${C.sun},0)`);
      ctx.save(); ctx.globalCompositeOperation = "lighter"; ctx.fillStyle = sg; ctx.beginPath(); ctx.arc(cx, cy, Rs * 0.62, 0, TAU); ctx.fill(); ctx.restore();
    }
    if (fAlert > 0.01) {
      const ag = ctx.createRadialGradient(cx, cy, Rs * 0.3, cx, cy, Rs * 1.3);
      ag.addColorStop(0, `rgba(${C.amber},${0.26 * fAlert * pulse})`); ag.addColorStop(1, `rgba(${C.amber},0)`);
      ctx.save(); if (add) ctx.globalCompositeOperation = "lighter"; ctx.fillStyle = ag; ctx.beginPath(); ctx.arc(cx, cy, Rs * 1.3, 0, TAU); ctx.fill(); ctx.restore();
    }
    const lay = (c, glowPx, a) => {
      ctx.save();
      if (add) ctx.globalCompositeOperation = "lighter";
      if (!glowPx) {
        ctx.globalAlpha = a;
        ctx.drawImage(c, 0, 0);
      } else {
        // Soft bloom via 1/4-res downsampled bilinear passes — zero software ctx.filter blur stalls
        const gw = cG.width, gh = cG.height, off = glowPx * 0.35;
        xG.clearRect(0, 0, gw, gh);
        xG.imageSmoothingEnabled = true;
        xG.drawImage(c, 0, 0, gw, gh);
        ctx.imageSmoothingEnabled = true;
        ctx.globalAlpha = a * 0.44;
        ctx.drawImage(cG, 0, 0, pw, ph);
        ctx.globalAlpha = a * 0.14;
        ctx.drawImage(cG, -off, 0, pw, ph);
        ctx.drawImage(cG, off, 0, pw, ph);
        ctx.drawImage(cG, 0, -off, pw, ph);
        ctx.drawImage(cG, 0, off, pw, ph);
      }
      ctx.restore();
    };
    if (add) lay(cB, 3 * dpr, 0.6);
    lay(cB, 0, 1);
    if (MX.think > 0.02) plasma(ctx, t, -1);

    if (F) {
      const t0 = performance.now();
      let img = null;
      try { img = F.render(pw, ph, t, p3); } catch { img = null; }
      const dt2 = performance.now() - t0;
      fAvg = fAvg ? fAvg * 0.9 + Math.min(dt2, 60) * 0.1 : dt2;
      fSlow = fAvg > 22 ? fSlow + 1 : 0; fFast = fAvg < 9 ? fFast + 1 : 0;
      if (fSlow > 45) { fq = Math.max(0.5, fq - 0.05); fSlow = 0; fAvg = 16; } else if (fFast > 90) { fq = Math.min(1, fq + 0.02); fFast = 0; }
      if (img) ctx.drawImage(img, 0, 0, pw, ph);
    } else {
      fallbackLiquid(ctx, t, { cx, cy, Rs, Rc, E, B, mode: mode === "sleep" ? "rest" : mode, iv, C, dpr, P, Mo, drops, front: false });
    }

    if (add) lay(cF, 2.5 * dpr, 0.7);
    lay(cF, 0, 1);
    if (!F) fallbackLiquid(ctx, t, { cx, cy, Rs, Rc, E, B, mode: mode === "sleep" ? "rest" : mode, iv, C, dpr, P, Mo, drops, front: true });
    if (MX.think > 0.02) plasma(ctx, t, 1);

    if (add) ctx.globalCompositeOperation = "lighter";
    // listening: a live ring of mic bands just outside the shell
    if (MX.listen > 0.02) {
      ctx.beginPath();
      for (let i = 0; i <= 96; i++) {
        const a = (i / 96) * TAU - Math.PI / 2, v = B[i % 48] || 0, r = Rs * (1.13 + v * 0.1 * (0.4 + E));
        i ? ctx.lineTo(cx + Math.cos(a) * r, cy + Math.sin(a) * r) : ctx.moveTo(cx + Math.cos(a) * r, cy + Math.sin(a) * r);
      }
      ctx.closePath(); ctx.strokeStyle = `rgba(${C.rim},${(0.18 + E * 0.4) * MX.listen})`; ctx.lineWidth = 1.1 * dpr; ctx.stroke();
    }
    // tool use: a cyan data ring that blooms outward and fades
    if (fTool > 0.01) {
      const r = Rs * (1.08 + 0.26 * (1 - fTool)), rot = t * 1.3;
      ctx.strokeStyle = `rgba(${C.data},${0.55 * fTool})`; ctx.lineWidth = 1.2 * dpr;
      ctx.beginPath(); ctx.arc(cx, cy, r, 0, TAU); ctx.stroke();
      ctx.lineWidth = 2.4 * dpr; ctx.strokeStyle = `rgba(${C.data},${0.8 * fTool})`;
      for (let i = 0; i < 3; i++) { const a0 = rot + i * TAU / 3; ctx.beginPath(); ctx.arc(cx, cy, r + 4 * dpr, a0, a0 + 0.55); ctx.stroke(); }
      ctx.lineWidth = 1 * dpr; ctx.strokeStyle = `rgba(${C.data},${0.5 * fTool})`;
      ctx.beginPath();
      for (let i = 0; i < 36; i++) { const a = -rot * 0.6 + i * TAU / 36, l = i % 3 ? 3 : 6; ctx.moveTo(cx + Math.cos(a) * (r - l * dpr), cy + Math.sin(a) * (r - l * dpr)); ctx.lineTo(cx + Math.cos(a) * (r - 1 * dpr), cy + Math.sin(a) * (r - 1 * dpr)); }
      ctx.stroke();
    }
    // alert: amber shock rings
    if (fAlert > 0.01) {
      for (let j = 0; j < 2; j++) {
        const ph2 = (t * 0.8 + j * 0.5) % 1;
        ctx.strokeStyle = `rgba(${C.amber},${0.7 * fAlert * (1 - ph2)})`; ctx.lineWidth = (1.6 - ph2) * dpr;
        ctx.beginPath(); ctx.arc(cx, cy, Rs * (1.02 + 0.3 * ph2), 0, TAU); ctx.stroke();
      }
    }
    ctx.globalCompositeOperation = "source-over";

    if (s.td || act > 0.05) {
      const wy = Math.min(ph - 6 * dpr, cy + Rs * 1.16), ww = Rs * 0.75;
      ctx.beginPath();
      for (let i = 0; i <= 64; i++) {
        const u = i / 64, x = cx - ww + u * ww * 2, env = Math.sin(u * Math.PI);
        let dy = Math.sin(u * 9 + t * 1.6) * 0.8 + Math.sin(u * 23 - t * 2.1) * 0.4;
        if (s.td) dy += ((s.td[Math.floor(u * (s.td.length - 1))] - 128) / 128) * 16 * Math.min(1, 0.4 + E); else dy += Math.sin(u * 31 + t * 7) * E * 6;
        i ? ctx.lineTo(x, wy + dy * env * dpr) : ctx.moveTo(x, wy + dy * env * dpr);
      }
      ctx.strokeStyle = `rgba(${MX.speak > 0.5 && C.sun ? C.sun : C.front},${(0.3 + E * 0.45) * Math.max(act, s.td ? 1 : 0)})`; ctx.lineWidth = dpr; ctx.stroke();
    }
    ctx.restore();

    // thinking: particles stream around a torus (helical field lines, q≈2.5) — back half before the liquid, front half after
    function plasma(c, t, side) {
      const a0 = MX.think, R0 = 0.62, r0 = 0.15, lit = add ? "lighter" : "source-over";
      c.save(); c.globalCompositeOperation = lit;
      if (side < 0) {
        c.strokeStyle = `rgba(${C.pl},${0.12 * a0})`; c.lineWidth = 0.8 * dpr; c.setLineDash([3 * dpr, 4 * dpr]);
        c.beginPath();
        for (let i = 0; i <= 64; i++) { const q = (i / 64) * TAU, r = P(Mo, R0 * Math.cos(q), 0, R0 * Math.sin(q), 1); i ? c.lineTo(r[0], r[1]) : c.moveTo(r[0], r[1]); }
        c.stroke(); c.setLineDash([]);
      }
      for (const p of PL) {
        for (let tr = 0; tr < 3; tr++) {
          const q = (p.o + CL.p * 0.16 - tr * 0.012) * TAU, w = q * 2.5 + CL.p * 0.9 + p.k * 0.21, rr = R0 + r0 * Math.cos(w);
          const r = P(Mo, rr * Math.cos(q), r0 * Math.sin(w), rr * Math.sin(q), 1);
          if ((r[2] >= 0 ? 1 : -1) !== side) continue;
          const hotP = p.k % 7 === 0, al = a0 * (side > 0 ? 0.85 : 0.35) * (1 - tr * 0.32);
          c.fillStyle = `rgba(${hotP ? C.pl2 : C.pl},${al})`;
          c.beginPath(); c.arc(r[0], r[1], p.sz * dpr * (1 - tr * 0.22), 0, TAU); c.fill();
        }
      }
      c.restore();
    }
  }

  // 2D ferrofluid fallback: metaball union of core + inner blobs, crawling spiked beads on the shell.
  function metaPath(items, x0, y0, size, N) {
    const st = size / N, W1 = N + 1, f = new Float32Array(W1 * W1), path = new Path2D();
    for (let j = 0; j <= N; j++) for (let i = 0; i <= N; i++) {
      const x = x0 + i * st, y = y0 + j * st; let v = 0;
      for (const it of items) { const dx = x - it.x, dy = y - it.y, q = it.r2 / (dx * dx + dy * dy + 1e-3); v += q * q; }
      f[j * W1 + i] = v - 1;
    }
    const cx = [0, 1, 1, 0], cy = [0, 0, 1, 1];
    for (let j = 0; j < N; j++) for (let i = 0; i < N; i++) {
      const v = [f[j * W1 + i], f[j * W1 + i + 1], f[(j + 1) * W1 + i + 1], f[(j + 1) * W1 + i]];
      if (v[0] <= 0 && v[1] <= 0 && v[2] <= 0 && v[3] <= 0) continue;
      const pts = [];
      for (let k = 0; k < 4; k++) {
        const k2 = (k + 1) & 3;
        if (v[k] > 0) pts.push(x0 + (i + cx[k]) * st, y0 + (j + cy[k]) * st);
        if ((v[k] > 0) !== (v[k2] > 0)) { const u = v[k] / (v[k] - v[k2]); pts.push(x0 + (i + cx[k] + (cx[k2] - cx[k]) * u) * st, y0 + (j + cy[k] + (cy[k2] - cy[k]) * u) * st); }
      }
      path.moveTo(pts[0], pts[1]); for (let q = 2; q < pts.length; q += 2) path.lineTo(pts[q], pts[q + 1]); path.closePath();
    }
    return path;
  }
  function liquidFill(ctx, x, y, r, iv) {
    const g = ctx.createRadialGradient(x - r * 0.35, y - r * 0.45, r * 0.05, x, y, r * 1.7);
    if (iv) { g.addColorStop(0, "#3c3052"); g.addColorStop(0.35, "#15101d"); g.addColorStop(1, "#040307"); }
    else { g.addColorStop(0, "#2a2140"); g.addColorStop(0.3, "#0b0813"); g.addColorStop(1, "#010103"); }
    return g;
  }
  function bead(ctx, d, cx, cy, E, B, mode, C, iv, dpr, t, dim) {
    const nx0 = d.x - cx, ny0 = d.y - cy, l = Math.hypot(nx0, ny0) || 1, nx = nx0 / l, ny = ny0 / l, fore = Math.sqrt(Math.max(0.08, 1 - d.z * d.z));
    const ang = Math.atan2(ny, nx), rt = d.r, rn = d.r * (0.55 + 0.25 * fore);
    const lvl = mode === "rest" ? 0.35 + 0.15 * Math.sin(t * 1.1 + d.b) : 0.5 + 1.6 * E * (0.35 + (B[d.b] || 0));
    const h = d.r * Math.min(1.5, lvl) * fore, n = d.n;
    ctx.save(); ctx.globalAlpha = dim;
    ctx.fillStyle = liquidFill(ctx, d.x, d.y, d.r, iv);
    if (!iv) { ctx.shadowColor = `rgba(${C.rim},0.55)`; ctx.shadowBlur = 5 * dpr; }
    const p = new Path2D();
    p.ellipse(d.x, d.y, rn, rt, ang, 0, TAU);
    for (let i = 0; i < n; i++) {
      const a = ang + (i - (n - 1) / 2) * (2.0 / n) + Math.sin(t * 0.9 + i + d.b) * 0.06, len = h * (0.65 + 0.35 * Math.abs(Math.cos(i * 1.7 + d.b)));
      const w = d.r * 0.42, bx = d.x + Math.cos(a) * rn * 0.7, by = d.y + Math.sin(a) * rn * 0.7, tx = d.x + Math.cos(a) * (rn + len), ty = d.y + Math.sin(a) * (rn + len);
      const px = -Math.sin(a) * w, py = Math.cos(a) * w, mx = d.x + Math.cos(a) * (rn + len * 0.3), my = d.y + Math.sin(a) * (rn + len * 0.3);
      p.moveTo(bx + px, by + py); p.quadraticCurveTo(mx + px * 0.15, my + py * 0.15, tx, ty); p.quadraticCurveTo(mx - px * 0.15, my - py * 0.15, bx - px, by - py); p.closePath();
    }
    ctx.fill(p); ctx.shadowBlur = 0;
    ctx.fillStyle = `rgba(${C.lit},${0.55})`; ctx.beginPath(); ctx.ellipse(d.x - rt * 0.3, d.y - rt * 0.35, rt * 0.26, rt * 0.12, -0.7, 0, TAU); ctx.fill();
    ctx.strokeStyle = `rgba(${C.lit},0.4)`; ctx.lineWidth = Math.max(0.5, 0.6 * dpr);
    for (let i = 0; i < n; i++) {
      const a = ang + (i - (n - 1) / 2) * (2.0 / n) + Math.sin(t * 0.9 + i + d.b) * 0.06; if (Math.cos(a - Math.PI * 1.25) < 0.1) continue;
      const len = h * (0.65 + 0.35 * Math.abs(Math.cos(i * 1.7 + d.b)));
      ctx.beginPath(); ctx.moveTo(d.x + Math.cos(a - 0.12) * (rn + len * 0.25), d.y + Math.sin(a - 0.12) * (rn + len * 0.25)); ctx.lineTo(d.x + Math.cos(a - 0.02) * (rn + len * 0.85), d.y + Math.sin(a - 0.02) * (rn + len * 0.85)); ctx.stroke();
    }
    ctx.restore();
  }
  function fallbackLiquid(ctx, t, o) {
    const { cx, cy, Rs, Rc, E, B, mode, iv, C, dpr, P, Mo, drops, front } = o;
    const dps = drops.map(d => { const r = P(Mo, d.x, d.y, d.z, 1); return { x: r[0], y: r[1], z: r[2], r: (d.r || 0.05) * Rs, n: d.n || 5, b: d.b || 0 }; });
    if (front) {
      for (const d of dps) if (d.z >= 0) bead(ctx, d, cx, cy, E, B, mode, C, iv, dpr, t, 1);
      return;
    }
    if (!iv) for (const d of dps) if (d.z < 0) bead(ctx, d, cx, cy, E, B, mode, C, iv, dpr, t, 0.35);
    const blobs = blobPositions(t, E, mode).map(b => { const r = P(Mo, b.x, b.y, b.z, 1); return { x: r[0], y: r[1], z: r[2], r: b.r * Rs }; });
    const inner = ctx.createRadialGradient(cx, cy, Rc * 0.8, cx, cy, Rc * 2.1);
    inner.addColorStop(0, `rgba(${C.rim},${iv ? 0.16 : 0.26 + E * 0.25})`); inner.addColorStop(1, `rgba(${C.rim},0)`);
    ctx.save(); if (!iv) ctx.globalCompositeOperation = "lighter"; ctx.fillStyle = inner; ctx.beginPath(); ctx.arc(cx, cy, Rc * 2.1, 0, TAU); ctx.fill(); ctx.restore();
    const items = [{ x: cx, y: cy, r2: (Rc * 0.98) ** 2 }];
    for (const b of blobs) items.push({ x: b.x, y: b.y, r2: (b.r * 1.08) ** 2 });
    const size = Rs * 2.2, N = Math.max(40, Math.min(72, Math.round(size / (3.2 * dpr)))), goo = metaPath(items, cx - size / 2, cy - size / 2, size, N);
    const body = corePath(t, o);
    goo.addPath(body);
    ctx.save();
    ctx.fillStyle = liquidFill(ctx, cx, cy, Rc, iv);
    ctx.shadowColor = `rgba(${C.rim},${0.45 + E * 0.3})`; ctx.shadowBlur = (8 + E * 12) * dpr;
    ctx.fill(goo);
    ctx.restore();
    ctx.save(); ctx.clip(goo);
    // studio soft-box reflections sliding across the liquid
    const sx = cx - Rs * 0.2 + Math.sin(t * 0.25) * Rs * 0.05, sy = cy - Rs * 0.36;
    const sb = ctx.createRadialGradient(sx, sy, 0, sx, sy, Rs * 0.42);
    sb.addColorStop(0, `rgba(${C.lit},${iv ? 0.22 : 0.16})`); sb.addColorStop(1, `rgba(${C.lit},0)`);
    ctx.fillStyle = sb; ctx.fillRect(cx - Rs * 1.2, cy - Rs * 1.2, Rs * 2.4, Rs * 2.4);
    const rb = ctx.createRadialGradient(cx + Rs * 0.25, cy + Rs * 0.35, 0, cx + Rs * 0.25, cy + Rs * 0.35, Rs * 0.5);
    rb.addColorStop(0, `rgba(${C.rim},${0.18 + E * 0.15})`); rb.addColorStop(1, `rgba(${C.rim},0)`);
    ctx.fillStyle = rb; ctx.fillRect(cx - Rs * 1.2, cy - Rs * 1.2, Rs * 2.4, Rs * 2.4);
    ctx.lineCap = "round";
    for (const b of blobs) {
      if (Math.hypot(b.x - cx, b.y - cy) < Rc * 0.9) continue;
      ctx.fillStyle = `rgba(${C.lit},0.5)`; ctx.beginPath(); ctx.ellipse(b.x - b.r * 0.35, b.y - b.r * 0.4, b.r * 0.24, b.r * 0.11, -0.7, 0, TAU); ctx.fill();
    }
    coreLights(ctx, t, o, body);
    ctx.restore();
    // liquid threads from front beads toward the nearest inner blob when energised
    if (E > 0.35 && mode !== "rest") {
      ctx.save(); ctx.fillStyle = iv ? "#120d1a" : "#05030a";
      for (const d of dps) {
        if (d.z < 0.2) continue;
        let best = null, bd = 1e9; for (const b of blobs) { const q = Math.hypot(b.x - d.x, b.y - d.y); if (q < bd) { bd = q; best = b; } }
        if (!best || bd > Rs * 0.7) continue;
        const k = (E - 0.35) / 0.65, dx = best.x - d.x, dy = best.y - d.y, l = Math.hypot(dx, dy) || 1, nx = -dy / l, ny = dx / l, w0 = d.r * 0.32 * k, w1 = best.r * 0.3 * k;
        const mx = (d.x + best.x) / 2 + nx * l * 0.08, my = (d.y + best.y) / 2 + ny * l * 0.08;
        ctx.beginPath(); ctx.moveTo(d.x + nx * w0, d.y + ny * w0); ctx.quadraticCurveTo(mx + nx * w0 * 0.2, my + ny * w0 * 0.2, best.x + nx * w1, best.y + ny * w1);
        ctx.lineTo(best.x - nx * w1, best.y - ny * w1); ctx.quadraticCurveTo(mx - nx * w0 * 0.2, my - ny * w0 * 0.2, d.x - nx * w0, d.y - ny * w0); ctx.fill();
      }
      ctx.restore();
    }
  }
  function corePath(t, o) {
    const { cx, cy, Rc, E, B, mode } = o;
    const rest = mode === "rest", crown = t * 0.05, N = 30, M = 300, tips = [], body = new Path2D();
    for (let i = 0; i < M; i++) {
      const th = (i / M) * TAU;
      let r = Rc * (1 + 0.03 * Math.sin(3 * th + t * 0.6) + 0.02 * Math.sin(5 * th - t * 0.85) + 0.012 * Math.sin(t * 1.3));
      const pp = ((th + crown) / TAU) * N, k = Math.round(pp), fr = Math.abs(pp - k), idx = ((k % N) + N) % N, v = G.spk[idx];
      const amp = Rc * (rest ? 0.08 + E * 0.25 : 0.05 + E * 0.85) * v * (0.3 + 0.7 * (B[(idx * 3) % 48] || 0));
      r += amp * Math.pow(Math.max(0, 1 - fr * (2.3 + (1 - v) * 0.9)), 2.6);
      const x = cx + Math.cos(th) * r, y = cy + Math.sin(th) * r * 0.97;
      i ? body.lineTo(x, y) : body.moveTo(x, y);
      if (fr < 0.5 / (M / N) && amp > Rc * 0.07) tips.push([th, r, amp]);
    }
    body.closePath(); body.tips = tips;
    return body;
  }
  function coreLights(ctx, t, o, body) {
    const { cx, cy, Rc, E, C, dpr } = o;
    ctx.lineCap = "round";
    ctx.strokeStyle = `rgba(${C.lit},0.55)`; ctx.lineWidth = 1.3 * dpr;
    ctx.beginPath(); ctx.arc(cx - Rc * 0.08, cy - Rc * 0.06, Rc * 0.72, Math.PI * 1.05, Math.PI * 1.42); ctx.stroke();
    ctx.strokeStyle = `rgba(${C.rim},${0.28 + E * 0.25})`; ctx.lineWidth = 2 * dpr;
    ctx.beginPath(); ctx.arc(cx, cy + Rc * 0.04, Rc * 0.92, Math.PI * 0.18, Math.PI * 0.82); ctx.stroke();
    ctx.lineWidth = 0.9 * dpr;
    for (const [th, r, amp] of body.tips || []) {
      const lit = 0.5 + 0.5 * Math.cos(th - Math.PI * 1.25); if (lit < 0.25) continue;
      const b = r - amp * 0.92;
      ctx.strokeStyle = `rgba(${C.lit},${0.2 + lit * 0.5})`; ctx.beginPath();
      ctx.moveTo(cx + Math.cos(th - 0.025) * b, cy + Math.sin(th - 0.025) * b * 0.97);
      ctx.lineTo(cx + Math.cos(th - 0.004) * (r - 1.2 * dpr), cy + Math.sin(th - 0.004) * (r - 1.2 * dpr) * 0.97); ctx.stroke();
    }
  }

  window.AtelierOrb = { render, themes: Object.keys(THEMES), _G: G, _mat: mat };
})();
