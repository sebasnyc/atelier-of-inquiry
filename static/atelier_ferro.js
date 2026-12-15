/* A.T.E.L.I.E.R. ferrofluid — raymarched liquid metal for the orb.
   AtelierFerro.create() -> { ok, canvas, render(pw, ph, t, p), droplets(t, p), clock }
   p adds (all optional): pal {rim, sky, hor, strip, strip2, kick, core} rgb 0..~3, swirl 0..1 (toroidal plasma flow),
   heat 0..1 (amber core glow), dim 0..1 (sleep). Motion runs on an internal clock so mode changes never jump. */
(function () {
  const NS = 96, NB = 7, ND = 14, TAU = Math.PI * 2;

  const FS = `
precision highp float;
#define NS ${NS}
#define NB ${NB}
#define ND ${ND}
uniform vec2 uRes;
uniform vec2 uC;
uniform float uRs;
uniform mat3 uM;
uniform float uT, uE, uIv, uR0, uHmax, uW, uCull, uCoreE, uDim;
uniform vec3 uRimC, uSky, uHor, uStripC, uStrip2C, uKickC, uCoreC;
uniform vec4 uSpk[NS];
uniform vec4 uBlob[NB];
uniform vec4 uDrop[ND];
uniform float uDh[ND];
uniform vec4 uTgt[ND];

float smin(float a, float b, float k) { float h = clamp(0.5 + 0.5 * (b - a) / k, 0.0, 1.0); return mix(b, a, h) - k * h * (1.0 - h); }

float core(vec3 p, float r) {
  vec3 n = p / r;
  float w = 0.024 * sin(5.0 * n.x + uT * 0.9) * sin(4.0 * n.y - uT * 0.7) * sin(3.0 * n.z + uT * 0.5);
  float base = uR0 * (1.0 + w);
  if (r > base + uHmax + 0.04) return r - base - uHmax;
  float s = 0.0;
  for (int i = 0; i < NS; i++) {
    vec4 k = uSpk[i];
    float dt = dot(n, k.xyz);
    if (dt < uCull) continue;
    float a = sqrt(max(0.0, 2.0 - 2.0 * dt));
    s = max(s, k.w * pow(max(0.0, 1.0 - a / uW), 2.3));
  }
  return (r - base - s) * 0.42;
}

float drop(vec3 p, vec4 D, float h) {
  vec3 q = p - D.xyz;
  float l = length(q);
  float r = D.w;
  if (l > r * 4.5 + h) return l - r * 1.1 - h;
  vec3 nc = normalize(D.xyz);
  vec3 m = q / max(l, 1e-4);
  float c = dot(m, nc);
  float re = r * 0.78 / sqrt(c * c + 0.608 * (1.0 - c * c));
  vec3 t1 = normalize(cross(nc, vec3(0.31, 0.93, 0.17)));
  vec3 t2 = cross(nc, t1);
  float s = 0.0;
  for (int j = 0; j < 5; j++) {
    float fj = float(j);
    vec3 ax = j == 0 ? nc : normalize(nc * 0.62 + (cos(fj * 1.571 + 0.4) * t1 + sin(fj * 1.571 + 0.4) * t2) * 0.78);
    float hj = j == 0 ? h : h * 0.55;
    float a = sqrt(max(0.0, 2.0 - 2.0 * dot(m, ax)));
    s = max(s, hj * pow(max(0.0, 1.0 - a / 0.55), 2.2));
  }
  return (l - re - s) * 0.5;
}

float map(vec3 p) {
  float r = length(p);
  float d = core(p, r);
  for (int i = 0; i < NB; i++) d = smin(d, length(p - uBlob[i].xyz) - uBlob[i].w, 0.1);
  float dd = 1e3;
  for (int i = 0; i < ND; i++) {
    dd = smin(dd, drop(p, uDrop[i], uDh[i]), 0.05);
    vec4 T = uTgt[i];
    if (T.w > 0.0) {
      vec3 a = uDrop[i].xyz * 0.985, b = T.xyz;
      vec3 pa = p - a, ba = b - a;
      float hh = clamp(dot(pa, ba) / dot(ba, ba), 0.0, 1.0);
      float rr = T.w * (1.0 - 0.62 * sin(hh * 3.14159));
      dd = smin(dd, length(pa - ba * hh) - rr, 0.035);
    }
  }
  return smin(d, dd, 0.03);
}

vec3 nrm(vec3 p) {
  const vec2 k = vec2(1.0, -1.0);
  float e = 0.0016;
  return normalize(k.xyy * map(p + k.xyy * e) + k.yyx * map(p + k.yyx * e) + k.yxy * map(p + k.yxy * e) + k.xxx * map(p + k.xxx * e));
}

float box(vec2 q, vec2 c, vec2 h, float soft) {
  vec2 d = abs(q - c) - h + soft;
  float k = length(max(d, 0.0)) + min(max(d.x, d.y), 0.0) - soft;
  return 1.0 - smoothstep(-soft * 0.4, soft * 0.6, k);
}

vec3 env(vec3 r) {
  vec3 c;
  float up = smoothstep(-0.8, 0.9, r.y);
  if (uIv > 0.5) {
    c = mix(vec3(0.42, 0.38, 0.4), vec3(0.98, 0.95, 0.9), up);
    c *= mix(0.6, 1.0, smoothstep(-0.3, 0.5, r.z));
  } else {
    c = mix(vec3(0.02, 0.018, 0.028), uSky, up);
    c += uHor * pow(max(0.0, 1.0 - abs(r.y - 0.05) * 1.6), 5.0);
  }
  vec2 q = r.xy / (0.55 + abs(r.z));
  float fz = smoothstep(-0.35, 0.1, r.z);
  float key = box(q, vec2(-0.38, 0.46), vec2(0.34, 0.15), 0.1) * fz;
  float fill = box(q, vec2(0.48, 0.4), vec2(0.16, 0.1), 0.09) * fz;
  float strip = box(q, vec2(0.66, -0.05), vec2(0.05, 0.5), 0.04);
  float strip2 = box(q, vec2(-0.74, -0.1), vec2(0.035, 0.42), 0.04);
  float top = smoothstep(0.05, 0.0, abs(r.y - 0.82));
  float kick = box(q, vec2(0.0, -0.66), vec2(0.5, 0.07), 0.1) * fz;
  float cam = box(q, vec2(0.05, 0.12), vec2(0.5, 0.3), 0.25) * smoothstep(0.2, 0.8, r.z);
  c += cam * (uIv > 0.5 ? vec3(0.35, 0.33, 0.32) : uSky * 1.1);
  vec3 kc = uIv > 0.5 ? vec3(1.5, 1.45, 1.4) : vec3(2.9, 2.85, 3.1);
  c += key * kc + fill * kc * 0.45;
  c += strip * uStripC + strip2 * uStrip2C;
  c += top * vec3(1.2, 1.15, 1.3) * 0.85;
  c += kick * uKickC * 0.7;
  return c;
}

void main() {
  vec2 f = gl_FragCoord.xy;
  vec2 uv = (f - uC) / uRs;
  vec3 ro = vec3(uv, 2.0), rd = vec3(0.0, 0.0, -1.0);
  mat3 Mt = mat3(uM[0][0], uM[1][0], uM[2][0], uM[0][1], uM[1][1], uM[2][1], uM[0][2], uM[1][2], uM[2][2]);
  float RB = 1.24;
  float b2 = dot(uv, uv);
  if (b2 > RB * RB) { gl_FragColor = vec4(0.0); return; }
  float zb = sqrt(RB * RB - b2);
  vec3 o = uM * vec3(uv, zb), dir = uM * rd;
  float t = 0.0, tf = 2.0 * zb, md = 1e3, mt = 0.0;
  float pix = 1.0 / uRs;
  bool hit = false;
  for (int i = 0; i < 110; i++) {
    float d = map(o + dir * t);
    if (d < md) { md = d; mt = t; }
    if (d < pix * 0.25) { hit = true; break; }
    t += max(d, pix * 0.15);
    if (t > tf) break;
  }
  float a = hit ? 1.0 : 1.0 - smoothstep(0.0, pix * 1.3, md);
  if (a <= 0.001) { gl_FragColor = vec4(0.0); return; }
  vec3 p = o + dir * (hit ? t : mt);
  vec3 n = nrm(p);
  vec3 nv = normalize(Mt * n);
  float ndv = max(dot(nv, vec3(0.0, 0.0, 1.0)), 0.0);
  vec3 rf = reflect(rd, nv);
  float fr = 0.045 + (hit ? 0.955 : 0.45) * pow(1.0 - ndv, 5.0);
  float ao = clamp(0.35 + 0.65 * map(p + n * 0.05) / 0.05, 0.0, 1.0);
  float lift = uIv > 0.5 ? 0.1 : 0.26;
  vec3 col = env(rf) * mix(lift, 1.0, fr) * mix(0.45, 1.0, ao);
  float rim = pow(1.0 - ndv, 3.0);
  col += uRimC * rim * (0.45 + uE * 0.6) * ao;
  float cr = length(p);
  col += uCoreC * uCoreE * (1.0 - smoothstep(0.2, 0.6, cr)) * (1.0 - 0.65 * ao) * (0.55 + 0.45 * rim);
  float spec = pow(max(dot(rf, normalize(vec3(-0.45, 0.55, 0.7))), 0.0), 220.0);
  col += vec3(1.0, 0.97, 1.05) * spec * 1.6;
  if (!hit) col *= 0.55;
  col *= 1.0 - 0.55 * uDim;
  col = 1.0 - exp(-col * 1.35);
  col = pow(col, vec3(0.92));
  gl_FragColor = vec4(col * a, a);
}`;

  const VS = `attribute vec2 aP; void main() { gl_Position = vec4(aP, 0.0, 1.0); }`;

  function rng(seed) {
    return () => { seed |= 0; seed = (seed + 0x6d2b79f5) | 0; let x = Math.imul(seed ^ (seed >>> 15), 1 | seed); x = (x + Math.imul(x ^ (x >>> 7), 61 | x)) ^ x; return ((x ^ (x >>> 14)) >>> 0) / 4294967296; };
  }
  const R = rng(9041);
  const spk = [];
  for (let i = 0; i < NS; i++) spk.push({ d: [0, 0, 0], v: 0.82 + 0.18 * R(), ph: R() * TAU, b: 0, h: 0.04 });
  let spkN = 0;
  function layout(n) {
    if (n === spkN) return;
    spkN = n;
    spk.forEach((s, i) => {
      if (i >= n) { s.d = [0, 0, 0]; return; }
      const y = 1 - (i + 0.5) * 2 / n, r = Math.sqrt(1 - y * y), ph = i * 2.399963;
      s.d = [Math.cos(ph) * r, y, Math.sin(ph) * r]; s.b = Math.floor(i * 48 / n) % 48;
    });
  }
  const blobs = Array.from({ length: NB }, (_, i) => {
    const ax = norm([R() - 0.5, R() - 0.5, R() - 0.5]);
    return { ax, u: norm(cross(ax, [0.2, 1, 0.1])), r0: 0.5 + R() * 0.1, amp: 0.1 + R() * 0.1, w: 0.35 + R() * 0.4, ph: R() * TAU, wr: 0.3 + R() * 0.5, sz: 0.055 + R() * 0.04, dir: R() < 0.5 ? 1 : -1 };
  });
  const drops = [];
  for (let k = 0; k < ND / 2; k++) {
    const ax = norm([R() - 0.5, R() - 0.5, R() - 0.5]), u = norm(cross(ax, [0.4, 0.2, 1])), base = R() * TAU, sp = (0.05 + R() * 0.08) * (R() < 0.5 ? 1 : -1);
    for (let j = 0; j < 2; j++) drops.push({ ax, u, th: base + j * (0.5 + R() * 1.2), sp: sp * (j ? 1.13 : 0.93), sz: 0.034 + R() * 0.026, ph: R() * TAU, h: 0.01 });
  }
  function norm(v) { const l = Math.hypot(v[0], v[1], v[2]) || 1; return [v[0] / l, v[1] / l, v[2] / l]; }
  function cross(a, b) { return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]; }

  // c = integrated clock (time × smoothed speed), so a mode change only bends the motion
  function blobPos(b, c) {
    const th = b.ph + c * b.w * b.dir, rr = b.r0 + b.amp * Math.sin(c * b.wr + b.ph * 2);
    const v = cross(b.ax, b.u), co = Math.cos(th), s = Math.sin(th);
    return [(b.u[0] * co + v[0] * s) * rr, (b.u[1] * co + v[1] * s) * rr, (b.u[2] * co + v[2] * s) * rr];
  }
  // tokamak-ish flow: blobs ride a torus around the core with a helical (q≈2.5) poloidal winding
  function torusPos(i, c) {
    const ph = i * TAU / NB + c * 0.55, th = ph * 2.5 + c * 1.9 + i * 0.7, rr = 0.6 + 0.13 * Math.cos(th);
    return [rr * Math.cos(ph), 0.13 * Math.sin(th), rr * Math.sin(ph)];
  }
  function dropPos(d, c, lean) {
    const th = d.th + c * d.sp, v = cross(d.ax, d.u), co = Math.cos(th), s = Math.sin(th), rr = 1.0 + lean;
    return [(d.u[0] * co + v[0] * s) * rr, (d.u[1] * co + v[1] * s) * rr, (d.u[2] * co + v[2] * s) * rr];
  }
  const speedOf = m => (m === "thinking" ? 2.6 : m === "speaking" ? 1.3 : m === "listening" ? 1.1 : m === "sleep" ? 0.3 : 1);
  const PAL = {
    dark: { rim: [0.34, 0.22, 0.62], sky: [0.15, 0.13, 0.19], hor: [0.2, 0.17, 0.26], strip: [1.25, 1.18, 1.5], strip2: [0.85, 0.75, 1.2], kick: [0.9, 0.48, 0.72], core: [0.5, 0.28, 0.9], coreE: 0.12 },
    ivory: { rim: [0.16, 0.1, 0.26], sky: [0.15, 0.13, 0.19], hor: [0.2, 0.17, 0.26], strip: [1.25, 1.18, 1.5], strip2: [0.85, 0.75, 1.2], kick: [0.95, 0.65, 0.75], core: [0.5, 0.25, 0.7], coreE: 0 },
  };
  const AMBER = [1.5, 0.78, 0.16], AMBER_RIM = [0.78, 0.44, 0.1];
  const mix3 = (a, b, k) => [a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k, a[2] + (b[2] - a[2]) * k];

  function create() {
    const out = document.createElement("canvas"), ox = out.getContext("2d");
    const glc = document.createElement("canvas");
    let clk = 0, spS = 1, swS = 0, dmS = 0, last = null;
    const F = { ok: false, canvas: out, render: (pw, ph) => { size(pw, ph); ox.clearRect(0, 0, out.width, out.height); return out; }, droplets, clock: () => clk };
    function size(pw, ph) { if (out.width !== pw || out.height !== ph) { out.width = pw; out.height = ph; } }
    function tick(t, p) {
      const dt = last == null ? 0 : Math.max(0, Math.min(0.1, t - last)); last = t;
      const mode = (p && p.mode) || "rest", k = Math.min(1, dt * 2.5);
      spS += (speedOf(mode) - spS) * k; clk += dt * spS;
      swS += ((p && p.swirl != null ? p.swirl : mode === "thinking" ? 1 : 0) - swS) * k;
      dmS += ((p && p.dim != null ? p.dim : mode === "sleep" ? 1 : 0) - dmS) * k;
    }
    function droplets(t, p) {
      const lean = p && (p.mode === "listening" || p.mode === "speaking") ? (p.energy || 0) * 0.035 : 0;
      return drops.map(d => { const q = dropPos(d, clk, lean); return { x: q[0], y: q[1], z: q[2], r: d.sz }; });
    }
    let gl = null;
    const opts = { alpha: true, premultipliedAlpha: true, antialias: false, depth: false, stencil: false, preserveDrawingBuffer: false, powerPreference: "high-performance" };
    try { gl = glc.getContext("webgl2", opts) || glc.getContext("webgl", opts) || glc.getContext("experimental-webgl", opts); } catch (e) { gl = null; }
    if (!gl) return F;
    const sh = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) { console.warn("ferro shader:", gl.getShaderInfoLog(s)); return null; } return s; };
    const vs = sh(gl.VERTEX_SHADER, VS), fs = sh(gl.FRAGMENT_SHADER, FS);
    if (!vs || !fs) return F;
    const pr = gl.createProgram(); gl.attachShader(pr, vs); gl.attachShader(pr, fs); gl.linkProgram(pr);
    if (!gl.getProgramParameter(pr, gl.LINK_STATUS)) { console.warn("ferro link:", gl.getProgramInfoLog(pr)); return F; }
    gl.useProgram(pr);
    const buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(pr, "aP"); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    const U = {}; ["uRes", "uC", "uRs", "uM", "uT", "uE", "uIv", "uR0", "uHmax", "uW", "uCull", "uSpk", "uBlob", "uDrop", "uDh", "uTgt", "uCoreE", "uDim", "uRimC", "uSky", "uHor", "uStripC", "uStrip2C", "uKickC", "uCoreC"].forEach(k => U[k] = gl.getUniformLocation(pr, k));
    const aS = new Float32Array(NS * 4), aB = new Float32Array(NB * 4), aD = new Float32Array(ND * 4), aH = new Float32Array(ND), aT = new Float32Array(ND * 4);
    let q = 0.85, avg = 0, lost = false, slow = 0, fast = 0;
    glc.addEventListener("webglcontextlost", e => { e.preventDefault(); lost = true; F.ok = false; F.lost = true; });

    F.ok = true;
    F.render = function (pw, ph, t, p) {
      size(pw, ph); ox.clearRect(0, 0, pw, ph);
      tick(t, p);
      if (lost) return out;
      const t0 = performance.now();
      const E = Math.max(0, Math.min(1, p.energy || 0)), mode = p.mode || "rest", B = p.bands || [];
      const active = mode === "listening" || mode === "speaking", c = clk;
      const qmax = Math.max(0.4, Math.min(1, p.quality == null ? 1 : p.quality));
      q = Math.min(q, qmax);
      // render size snaps to 32 px steps so small quality moves never reallocate the GL buffer
      const half = p.Rs * 1.26, S = Math.max(32, Math.min(1408, Math.ceil(half * 2 * q / 32) * 32));
      if (glc.width !== S || glc.height !== S) { glc.width = S; glc.height = S; }
      gl.viewport(0, 0, S, S);
      const R0 = 0.34, hmax = R0 * 0.85;
      // spike count follows the orb's size only — tying it to adaptive quality re-laid every spike on one slow frame (the click "glitch")
      const n = Math.max(30, Math.min(NS, Math.round(R0 * p.Rs * 0.9 / 2) * 2));
      layout(n);
      const sw = 0.25 * Math.sqrt(NS / n);
      for (let i = 0; i < NS; i++) {
        const s = spk[i], band = B[s.b] || 0;
        const tgt = mode === "sleep" ? R0 * (0.06 + 0.03 * Math.sin(t * 0.5 + s.ph)) * s.v
          : mode === "rest" ? R0 * (0.17 + 0.07 * Math.sin(t * 0.9 + s.ph)) * s.v
          : mode === "thinking" ? R0 * (0.2 + 0.12 * Math.sin(t * 2.2 + s.ph * 3) + E * 0.2) * s.v
          : R0 * (0.16 + E * 0.5 + band * 0.28) * s.v;
        s.h += (Math.min(hmax, tgt) - s.h) * (tgt > s.h ? 0.35 : 0.12);
        aS.set([s.d[0], s.d[1], s.d[2], s.h], i * 4);
      }
      blobs.forEach((b, i) => {
        const o = blobPos(b, c), q = swS > 0.01 ? mix3(o, torusPos(i, c), swS * swS * (3 - 2 * swS)) : o;
        aB.set([q[0], q[1], q[2], b.sz * (1 + swS * 0.25 + 0.12 * Math.sin(t * 1.7 + b.ph))], i * 4);
      });
      const lean = active ? E * 0.035 : 0;
      drops.forEach((d, i) => {
        const q = dropPos(d, c, lean);
        aD.set([q[0], q[1], q[2], d.sz * (1 + 0.1 * Math.sin(t * 1.3 + d.ph))], i * 4);
        const band = B[(i * 7) % 48] || 0;
        const tgt = d.sz * (active ? 0.35 + E * 1.6 + band * 1.4 : mode === "thinking" ? 0.6 : mode === "sleep" ? 0.08 : 0.22 + 0.12 * Math.sin(t + d.ph));
        d.h += (tgt - d.h) * 0.25; aH[i] = d.h;
      });
      const thr = active ? 0.007 + 0.013 * Math.min(1, E) : 0;
      for (let i = 0; i < ND; i++) {
        let best = -1, bd = 1e9;
        for (let j = 0; j < NB; j++) { const dx = aD[i * 4] - aB[j * 4], dy = aD[i * 4 + 1] - aB[j * 4 + 1], dz = aD[i * 4 + 2] - aB[j * 4 + 2], d = Math.hypot(dx, dy, dz); if (d < bd) { bd = d; best = j; } }
        const k = thr > 0 && bd < 0.46 ? Math.min(1, (0.46 - bd) / 0.16) : 0;
        aT.set([aB[best * 4], aB[best * 4 + 1], aB[best * 4 + 2], thr * k], i * 4);
      }
      const M = p.rot || [1, 0, 0, 0, 1, 0, 0, 0, 1];
      gl.uniform2f(U.uRes, S, S);
      gl.uniform2f(U.uC, S / 2, S / 2);
      gl.uniform1f(U.uRs, p.Rs * (S / (half * 2)));
      // M is row-major (view = M·object); shader needs object = M^T·view, GLSL mat3 is column-major so pass M as-is
      gl.uniformMatrix3fv(U.uM, false, new Float32Array(M));
      gl.uniform1f(U.uT, t); gl.uniform1f(U.uE, E); gl.uniform1f(U.uIv, p.ivory ? 1 : 0);
      gl.uniform1f(U.uR0, R0); gl.uniform1f(U.uHmax, hmax);
      const base = p.pal || (p.ivory ? PAL.ivory : PAL.dark), H = Math.max(0, Math.min(1, p.heat || 0));
      gl.uniform3fv(U.uRimC, mix3(base.rim, AMBER_RIM, H * 0.7)); gl.uniform3fv(U.uSky, base.sky); gl.uniform3fv(U.uHor, base.hor);
      gl.uniform3fv(U.uStripC, base.strip); gl.uniform3fv(U.uStrip2C, base.strip2); gl.uniform3fv(U.uKickC, mix3(base.kick, AMBER, H * 0.5));
      gl.uniform3fv(U.uCoreC, mix3(base.core, AMBER, H)); gl.uniform1f(U.uCoreE, (base.coreE || 0) * (1 - dmS * 0.6) + H * 1.3 + (base.coreE ? E * 0.25 : 0)); gl.uniform1f(U.uDim, dmS);
      gl.uniform1f(U.uW, sw); gl.uniform1f(U.uCull, 1 - sw * sw / 2); gl.uniform4fv(U.uSpk, aS); gl.uniform4fv(U.uBlob, aB); gl.uniform4fv(U.uDrop, aD); gl.uniform1fv(U.uDh, aH); gl.uniform4fv(U.uTgt, aT);
      gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      ox.imageSmoothingEnabled = true; ox.imageSmoothingQuality = "high";
      ox.drawImage(glc, p.cx - half, p.cy - half, half * 2, half * 2);
      const dt = performance.now() - t0;
      // only sustained slowness lowers quality; a one-off hitch (click, focus, window move) changes nothing
      avg = avg ? avg * 0.9 + Math.min(dt, 60) * 0.1 : dt;
      slow = avg > 22 ? slow + 1 : 0; fast = avg < 9 ? fast + 1 : 0;
      if (slow > 45 && q > 0.5) { q = Math.max(0.5, q - 0.08); avg = 16; slow = 0; }
      else if (fast > 90 && q < qmax) { q = Math.min(qmax, q + 0.04); fast = 0; }
      if (p.fixed) q = qmax;
      F.quality = q; F.ms = avg;
      return out;
    };
    return F;
  }
  window.AtelierFerro = { create };
})();
