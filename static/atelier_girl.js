/* A.T.E.L.I.E.R. Archivist Companion Renderer (WebGL GLSL Skeletal Sprite + Origami Familiars + Reze Lip-Sync + Desktop Roam)
   Real-time WebGL cutout rig (articulated arms, sitting thigh foreshortening & knee kicks, head tilt,
   hair flare around locked face, cel line-boil, cosmos sparkles, sage/rose echo, scanline wave-glitch),
   paired with animated origami birds/notes, astrolabe aura, acting state machine, and screen-edge roaming. */
(function () {
  const TAU = Math.PI * 2;
  const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);
  const lerp = (a, b, k) => a + (b - a) * k;

  const SPRITE = {
    width: 400,
    height: 600,
    pad: 80,
    axis: 198,
    neck: { x: 198, y: 128 },
    face: { x: 199, y: 95 },
    eyeL: { x: 184, y: 86 },
    eyeR: { x: 215, y: 86 },
    mouth: { x: 202, y: 114 },
    hip: 240,
    knee: 408,
    shoulderL: { x: 150, y: 152 },
    shoulderR: { x: 246, y: 158 },
  };

  const VERT = `
attribute vec2 aPos;
uniform vec2 uView;
uniform float uPad;
varying vec2 vPx;
void main() {
  vec2 uv = aPos * 0.5 + 0.5;
  vPx = vec2(uv.x, 1.0 - uv.y) * uView - uPad;
  gl_Position = vec4(aPos, 0.0, 1.0);
}`;

  const FRAG = `
precision highp float;
varying vec2 vPx;

uniform sampler2D uTex;
uniform vec2 uSize;
uniform float uSeed, uBoil, uHair, uHead, uMane;
uniform float uArmL, uArmR, uLongL, uLongR;
uniform float uSit, uBend, uKickL, uKickR;
uniform vec2 uSmear, uEcho, uMisreg;
uniform float uGlitch, uGlitchSeed, uSplit, uCollapse, uDissolve;
uniform float uSparkle, uGrade, uAlpha, uPx;
uniform vec4 uSil;
uniform vec3 uRim, uAccent;

const vec2 NECK = vec2(198.0, 128.0);
const vec2 SHOULDER_L = vec2(150.0, 152.0);
const vec2 SHOULDER_R = vec2(246.0, 158.0);
const vec2 MANE = vec2(199.0, 74.0);
const vec2 FACE = vec2(199.0, 95.0);
const float AXIS = 198.0;
const float HIP = 240.0;
const float SIT_HIP = 316.0;
const float KNEE = 408.0;
const float KNEE_LX = 166.0;
const float KNEE_RX = 234.0;
const vec2 ARM_DIR_L = vec2(-0.76, 0.65);
const vec2 ARM_DIR_R = vec2(0.32, 0.947);

float hash(vec2 p) {
  p = fract(p * vec2(123.34, 456.21));
  p += dot(p, p + 45.32);
  return fract(p.x * p.y);
}

float vnoise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), f.x),
             mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), f.x), f.y);
}

vec2 rot(vec2 p, vec2 c, float a) {
  float s = sin(a), k = cos(a);
  p -= c;
  return c + vec2(k * p.x - s * p.y, s * p.x + k * p.y);
}

vec4 tex(vec2 p) {
  if (p.x < 0.0 || p.y < 0.0 || p.x > uSize.x || p.y > uSize.y) return vec4(0.0);
  return texture2D(uTex, p / uSize);
}

vec3 rgb2hsv(vec3 c) {
  vec4 K = vec4(0.0, -1.0 / 3.0, 2.0 / 3.0, -1.0);
  vec4 p = mix(vec4(c.bg, K.wz), vec4(c.gb, K.xy), step(c.b, c.g));
  vec4 q = mix(vec4(p.xyw, c.r), vec4(c.r, p.yzx), step(p.x, c.r));
  float d = q.x - min(q.w, q.y);
  return vec3(abs(q.z + (q.w - q.y) / (6.0 * d + 1e-10)), d / (q.x + 1e-10), q.x);
}

vec3 hsv2rgb(vec3 c) {
  vec4 K = vec4(1.0, 2.0 / 3.0, 1.0 / 3.0, 3.0);
  vec3 p = abs(fract(c.xxx + K.xyz) * 6.0 - K.www);
  return c.z * mix(K.xxx, clamp(p - K.xxx, 0.0, 1.0), c.y);
}

vec4 cel(vec2 s) {
  vec4 c = tex(s);
  if (c.a <= 0.0) return vec4(0.0);
  vec3 h = rgb2hsv(c.rgb);
  float isViolet = smoothstep(0.60, 0.68, h.x) * (1.0 - smoothstep(0.84, 0.90, h.x)) * smoothstep(0.14, 0.35, h.y);
  float isDarkHair = step(s.y, 148.0) * (1.0 - smoothstep(0.0, 28.0, length(s - FACE))) * (1.0 - smoothstep(0.18, 0.38, h.z));
  float cosmosMask = max(isViolet, isDarkHair * 0.85);

  h.y = mix(h.y, min(1.0, h.y * 1.15 + 0.05), isViolet * uGrade);
  h.z = mix(h.z, min(1.0, h.z * 1.18 + 0.03), isViolet * uGrade);
  c.rgb = hsv2rgb(h);

  if (cosmosMask > 0.15 && uSparkle > 0.0) {
    vec2 cell = floor(s / max(0.8, uPx * 1.35));
    float star = step(0.980, hash(cell + 7.1)) * 0.85;
    float tw = step(0.994, hash(cell + uSeed * 1.73));
    c.rgb = mix(c.rgb, uAccent, clamp((star + tw) * cosmosMask * uSparkle, 0.0, 0.95));
  }
  return vec4(c.rgb * c.a, c.a);
}

float thighScale() { return mix(1.0, 0.34, uSit); }

float legL(vec2 s) { return step(KNEE - 8.0, s.y) * (1.0 - step(200.0, s.x)); }
float legR(vec2 s) { return step(KNEE - 8.0, s.y) * step(200.0, s.x); }

vec2 unsit(vec2 q) {
  if (uSit <= 0.0 || q.y <= SIT_HIP) return q;
  float c = thighScale();
  if (q.y <= SIT_HIP + (KNEE - SIT_HIP) * c) q.y = SIT_HIP + (q.y - SIT_HIP) / c;
  else q.y += (KNEE - SIT_HIP) * (1.0 - c);
  return q;
}

float armL(vec2 s) {
  if (s.y < 136.0 || s.y > 328.0) return 0.0;
  float cutX = s.y < 205.0 ? 156.0 - (s.y - 136.0) * 0.20
             : s.y < 245.0 ? 142.0 - (s.y - 205.0) * 0.32
             : 120.0;
  return step(s.x, cutX);
}

float armR(vec2 s) {
  if (s.y < 146.0 || s.y > 358.0) return 0.0;
  float cutX = s.y < 232.0 ? 243.0 + (s.y - 146.0) * 0.14
             : s.y < 285.0 ? 260.0
             : 266.0;
  return step(cutX, s.x);
}

vec2 stretchArm(vec2 s, vec2 sh, vec2 dir, float k) {
  if (k == 1.0) return s;
  vec2 v = s - sh;
  float along = dot(v, dir);
  return sh + dir * (along / k) + (v - dir * along);
}

vec2 armLeft(vec2 q)  { return stretchArm(rot(q, SHOULDER_L, -uArmL), SHOULDER_L, ARM_DIR_L, uLongL); }
vec2 armRight(vec2 q) { return stretchArm(rot(q, SHOULDER_R, uArmR),  SHOULDER_R, ARM_DIR_R, uLongR); }

bool legsRigged() { return uSit > 0.0 || uKickL != 0.0 || uKickR != 0.0; }

vec2 hips(vec2 q) {
  if (uBend == 0.0) return q;
  return rot(q, vec2(AXIS, HIP), -uBend * smoothstep(HIP - 18.0, HIP + 10.0, q.y));
}

vec4 torso(vec2 q) {
  q = hips(q);
  if (!legsRigged()) return (armL(q) + armR(q)) > 0.0 ? vec4(0.0) : cel(q);
  float kneeY = SIT_HIP + (KNEE - SIT_HIP) * thighScale();
  vec2 qB = unsit(q);
  vec2 qL = unsit(rot(q, vec2(KNEE_LX, kneeY), -uKickL));
  vec2 qR = unsit(rot(q, vec2(KNEE_RX, kneeY), uKickR));
  vec4 b = (legL(qB) + legR(qB) + armL(qB) + armR(qB)) > 0.0 ? vec4(0.0) : cel(qB);
  vec4 l = legL(qL) > 0.0 ? cel(qL) : vec4(0.0);
  vec4 r = legR(qR) > 0.0 ? cel(qR) : vec4(0.0);
  vec4 c = l + b * (1.0 - l.a);
  return r + c * (1.0 - r.a);
}

vec2 bend(vec2 q) {
  float tips = smoothstep(26.0, 42.0, abs(q.x - AXIS)) * smoothstep(180.0, 140.0, q.y);
  q = rot(q, NECK, -uHead * max(smoothstep(145.0, 120.0, q.y), tips));

  if (uMane != 0.0) {
    vec2 d = q - MANE;
    float spikes = 0.65 + 0.7 * vnoise(vec2(atan(d.y, d.x) * 3.0, 3.0));
    float w = smoothstep(168.0, 50.0, q.y) * smoothstep(22.0, 42.0, distance(q, FACE));
    q = MANE + d / (1.0 + uMane * w * 0.24 * spikes);
  }

  float hw = smoothstep(155.0, 12.0, q.y) * smoothstep(22.0, 40.0, distance(q, FACE));
  q.x -= uHair * hw * (0.65 + 0.35 * sin(q.y * 0.048));
  q.y -= uHair * 0.18 * hw * sin(q.x * 0.045);
  return q;
}

float armAlpha(vec2 q) {
  vec2 qL = armLeft(q), qR = armRight(q);
  return max(armL(qL) * tex(qL).a, armR(qR) * tex(qR).a);
}

vec4 rig(vec2 q) {
  vec2 qL = armLeft(q), qR = armRight(q);
  vec4 l = armL(qL) > 0.0 ? cel(qL) : vec4(0.0);
  vec4 r = armR(qR) > 0.0 ? cel(qR) : vec4(0.0);
  vec4 arms = l + r * (1.0 - l.a);
  vec4 b = torso(bend(q));
  bool joint = distance(q, SHOULDER_L) < 20.0 || distance(q, SHOULDER_R) < 20.0;
  if (joint) return b + arms * (1.0 - b.a);
  if (arms.a < 0.5 && b.a > 0.5 && (uArmL != 0.0 || uArmR != 0.0)) {
    float edge = max(max(armAlpha(q + vec2(2.0, 0.0)), armAlpha(q - vec2(2.0, 0.0))),
                     max(armAlpha(q + vec2(0.0, 2.0)), armAlpha(q - vec2(0.0, 2.0))));
    if (edge > 0.5) return vec4(uRim, 1.0);
  }
  return arms + b * (1.0 - arms.a);
}

float rigAlpha(vec2 q) { return rig(q).a; }

vec2 settle(vec2 p) {
  vec2 q = p;
  q.x = AXIS + (q.x - AXIS) / max(1.0 - uCollapse, 0.025);
  q.y = 300.0 + (q.y - 300.0) / (1.0 + uCollapse * 0.4);
  if (uGlitch > 0.0) {
    float bh = mix(6.0, 28.0, hash(vec2(uGlitchSeed, 7.0)));
    float band = floor(q.y / bh);
    float on = step(1.0 - uGlitch * 0.6, hash(vec2(band, uGlitchSeed)));
    q.x += on * (hash(vec2(band + 3.0, uGlitchSeed)) - 0.5) * 68.0 * uGlitch;
  }
  q += (vec2(vnoise(q * 0.065 + uSeed * 13.7), vnoise(q * 0.065 + uSeed * 7.3 + 31.0)) - 0.5) * 1.6 * uBoil;
  return q;
}

void main() {
  vec2 p = vPx;
  if (uDissolve > 0.0) {
    vec2 g = rot(p, vec2(198.0, 300.0), 0.55);
    vec2 cell = floor(g / vec2(18.0, 11.0));
    if (hash(cell + floor(uGlitchSeed)) < uDissolve) discard;
  }
  vec2 q = settle(p);
  vec4 c = rig(q);
  vec3 col = c.rgb;
  float a = c.a;

  if (uSplit > 0.0) {
    vec4 cr = rig(q + vec2(uSplit, 0.0));
    vec4 cb = rig(q - vec2(uSplit, uSplit * 0.35));
    col = vec3(cr.r, col.g, cb.b);
    a = max(a, max(cr.a, cb.a));
  }
  if (uSmear != vec2(0.0)) {
    float hw = smoothstep(170.0, 115.0, q.y);
    for (int i = 1; i <= 2; i++) {
      vec4 m = rig(q - uSmear * hw * float(i) * 0.5);
      col += m.rgb * (1.0 - a);
      a += m.a * (1.0 - a);
    }
  }
  col = mix(col, uSil.rgb * a, uSil.a);
  if (uEcho != vec2(0.0)) {
    float e1 = rigAlpha(q - uEcho) * (1.0 - a);
    col += vec3(0.545, 0.788, 0.690) * e1 * 0.85;
    a = max(a, e1 * 0.85);
    float e2 = rigAlpha(q + uEcho) * (1.0 - a);
    col += vec3(0.851, 0.545, 0.635) * e2 * 0.85;
    a = max(a, e2 * 0.85);
  }
  float rim = rigAlpha(q - uMisreg) * (1.0 - a);
  col += uRim * rim * 0.78;
  a += rim * 0.78;
  gl_FragColor = vec4(col, a) * uAlpha;
}`;

  const UNIFORMS = [
    "uView", "uPad", "uTex", "uSize", "uSeed", "uBoil", "uHair", "uHead", "uMane",
    "uArmL", "uArmR", "uLongL", "uLongR", "uSit", "uBend", "uKickL", "uKickR",
    "uSmear", "uEcho", "uGlitch", "uGlitchSeed", "uSplit", "uCollapse", "uDissolve",
    "uSparkle", "uGrade", "uSil", "uMisreg", "uRim", "uAccent", "uAlpha", "uPx"
  ];

  const THEMES = {
    plum: {
      rim: [0.69, 0.54, 0.90], accent: [0.92, 0.86, 1.0], glow: "176,138,230",
      gold: "238,208,148", sage: "139,201,176", rose: "217,139,162",
      paper: "#f1e8f7", paperEdge: "#8d6fc4", craneA: "#a987e8", craneB: "#6e4da8", iv: false
    },
    ivory: {
      rim: [0.43, 0.29, 0.64], accent: [0.96, 0.88, 0.72], glow: "109,74,163",
      gold: "162,116,42", sage: "37,111,88", rose: "155,61,92",
      paper: "#fbf6ec", paperEdge: "#7a5ea8", craneA: "#8a68cc", craneB: "#543a86", iv: true
    },
    solarcore: {
      rim: [0.35, 0.86, 0.96], accent: [1.0, 0.82, 0.45], glow: "110,232,255",
      gold: "255,190,82", sage: "120,236,255", rose: "255,152,64",
      paper: "#eef9ff", paperEdge: "#44bcd8", craneA: "#68d8f5", craneB: "#3a78b8", iv: false
    },
  };

  function setupGL(image) {
    const glc = document.createElement("canvas");
    const gl = glc.getContext("webgl", { premultipliedAlpha: true, alpha: true, antialias: true });
    if (!gl) return null;
    const prog = gl.createProgram();
    for (const [type, src] of [[gl.VERTEX_SHADER, VERT], [gl.FRAGMENT_SHADER, FRAG]]) {
      const sh = gl.createShader(type); gl.shaderSource(sh, src); gl.compileShader(sh);
      if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) { console.warn(gl.getShaderInfoLog(sh)); return null; }
      gl.attachShader(prog, sh);
    }
    gl.linkProgram(prog); gl.useProgram(prog);
    const buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(prog, "aPos"); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    const u = {}; UNIFORMS.forEach(k => u[k] = gl.getUniformLocation(prog, k));
    const tex = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.uniform1i(u.uTex, 0);
    gl.uniform2f(u.uSize, SPRITE.width, SPRITE.height);
    gl.uniform1f(u.uPad, SPRITE.pad);
    gl.uniform2f(u.uView, SPRITE.width + SPRITE.pad * 2, SPRITE.height + SPRITE.pad * 2);
    return { glc, gl, u };
  }

  let glState = null;

  function drawOrigamiCrane(ctx, x, y, sc, t, phase, th, alpha) {
    if (alpha <= 0.03) return;
    const flap = Math.sin(t * 4.4 + phase) * 5.2;
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(-0.18 + Math.sin(t * 1.4 + phase) * 0.12);
    ctx.scale(sc, sc);
    ctx.globalAlpha = alpha;
    // Glow halo around paper fold (#2 Lunar Ink Spirit motif)
    ctx.shadowColor = `rgba(${th.glow},0.65)`;
    ctx.shadowBlur = 9 * sc;
    // Far wing
    ctx.fillStyle = th.craneB;
    ctx.beginPath(); ctx.moveTo(-2, -1); ctx.lineTo(-14, -12 + flap * 0.7); ctx.lineTo(5, -2); ctx.closePath(); ctx.fill();
    // Tail & neck
    ctx.fillStyle = th.craneA;
    ctx.beginPath(); ctx.moveTo(-12, 4); ctx.lineTo(-2, 0); ctx.lineTo(13, -6); ctx.lineTo(18, -3); ctx.lineTo(6, 4); ctx.lineTo(-4, 5); ctx.closePath(); ctx.fill();
    // Near folded wing facet
    ctx.fillStyle = th.paper;
    ctx.beginPath(); ctx.moveTo(-4, 1); ctx.lineTo(-9, -14 - flap); ctx.lineTo(8, 0); ctx.closePath(); ctx.fill();
    ctx.strokeStyle = "rgba(24,16,38,0.55)"; ctx.lineWidth = 0.8;
    ctx.stroke();
    ctx.restore();
  }

  function drawManuscriptSlip(ctx, x, y, sc, t, phase, th, alpha) {
    if (alpha <= 0.03) return;
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(-0.22 + Math.sin(t * 1.3 + phase) * 0.14);
    ctx.scale(sc, sc);
    ctx.globalAlpha = alpha;
    ctx.shadowColor = `rgba(${th.glow},0.35)`; ctx.shadowBlur = 5 * sc;
    ctx.fillStyle = th.paper;
    ctx.strokeStyle = th.paperEdge; ctx.lineWidth = 0.85;
    ctx.beginPath();
    ctx.moveTo(-10, -6); ctx.quadraticCurveTo(0, -8, 10, -5);
    ctx.lineTo(9, 6); ctx.quadraticCurveTo(-1, 4, -11, 7);
    ctx.closePath(); ctx.fill(); ctx.stroke();
    ctx.strokeStyle = "rgba(88,68,128,0.55)"; ctx.lineWidth = 0.75;
    ctx.beginPath();
    ctx.moveTo(-7, -2); ctx.lineTo(6, -1.5);
    ctx.moveTo(-7, 1.5); ctx.lineTo(4, 1.8);
    ctx.restore();
  }

  function render(ctx, W, H, t, image, state) {
    const s = Object.assign({
      theme: "plum", mode: "rest", energy: 0, lookX: 0, lookY: 0, blink: 0, mouthOpen: 0,
      expr: "calm", head: 0, hair: 0, mane: 0, armL: 0, armR: 0, longL: 1, longR: 1,
      sit: 0, bend: 0, kickL: 0, kickR: 0, bob: 0, sx: 1, sy: 1, tilt: 0,
      smear: [0, 0], echo: [0, 0], glitch: 0, glitchSeed: 1, split: 0, collapse: 0, dissolve: 0,
      sparkle: 1.0, grade: 0.75, boil: 0.6, misreg: [2.2, 1.1], alpha: 1.0, dpr: 2, bands: []
    }, state || {});

    const th = THEMES[s.theme] || THEMES.plum;
    const pw = Math.round(W * s.dpr), ph = Math.round(H * s.dpr);
    ctx.save(); ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, pw, ph);

    const viewW = SPRITE.width + SPRITE.pad * 2, viewH = SPRITE.height + SPRITE.pad * 2;
    const fitScale = Math.min(pw / viewW, ph / viewH) * 0.96;
    const drawW = viewW * fitScale, drawH = viewH * fitScale;
    const ox = (pw - drawW) * 0.5, oy = (ph - drawH) * 0.5 + s.bob * fitScale;

    // 1. Subtle holographic ATELIER astrolabe aura behind her shoulders
    const auraX = pw * 0.5, auraY = oy + (SPRITE.pad + 128) * fitScale;
    const auraR = 135 * fitScale * (1 + s.energy * 0.14);
    const hg = ctx.createRadialGradient(auraX, auraY, auraR * 0.15, auraX, auraY, auraR * 1.45);
    hg.addColorStop(0, `rgba(${th.glow},${(th.iv ? 0.10 : 0.22 + s.energy * 0.14) * s.alpha})`);
    hg.addColorStop(0.65, `rgba(${th.sage},${(th.iv ? 0.04 : 0.07) * s.alpha})`);
    hg.addColorStop(1, `rgba(${th.glow},0)`);
    ctx.fillStyle = hg; ctx.beginPath(); ctx.arc(auraX, auraY, auraR * 1.45, 0, TAU); ctx.fill();

    const ringAlpha = (s.mode === "rest" ? 0.24 : s.mode === "sleep" ? 0.10 : 0.54 + s.energy * 0.28) * s.alpha;
    ctx.save();
    if (!th.iv) ctx.globalCompositeOperation = "lighter";
    ctx.translate(auraX, auraY);
    ctx.rotate(t * (s.mode === "thinking" ? 0.45 : 0.12));
    ctx.strokeStyle = `rgba(${th.glow},${ringAlpha * 0.72})`;
    ctx.lineWidth = 1.0 * s.dpr;
    ctx.beginPath(); ctx.arc(0, 0, auraR * 0.92, 0, TAU); ctx.stroke();
    ctx.setLineDash([4 * s.dpr, 5 * s.dpr]);
    ctx.strokeStyle = `rgba(${th.gold},${ringAlpha * 0.65})`;
    ctx.beginPath(); ctx.arc(0, 0, auraR * 1.02, 0, TAU); ctx.stroke();
    ctx.setLineDash([]);
    ctx.beginPath();
    for (let i = 0; i < 48; i++) {
      const a = (i / 48) * TAU, maj = i % 6 === 0;
      const bVal = s.bands && s.bands.length ? (s.bands[i % 48] || 0) * s.energy * 12 * s.dpr : 0;
      const r0 = auraR * 0.92, r1 = auraR * (maj ? 1.06 : 0.98) + bVal;
      ctx.moveTo(Math.cos(a) * r0, Math.sin(a) * r0);
      ctx.lineTo(Math.cos(a) * r1, Math.sin(a) * r1);
    }
    ctx.strokeStyle = `rgba(${th.gold},${ringAlpha * 0.68})`; ctx.lineWidth = 0.85 * s.dpr; ctx.stroke();
    ctx.restore();

    // 1b. Floating Option #2 origami birds & archival manuscript slips orbiting softly around her
    if (s.dissolve < 0.4 && s.collapse < 0.4) {
      const sleepDim = s.mode === "sleep" ? 0.28 : 0.86;
      const fSc = Math.max(0.55, fitScale * 1.35);
      const speed = s.mode === "thinking" || s.mode === "speaking" ? 1.55 : 0.8;
      const c1x = ox + (SPRITE.pad + 44 + Math.sin(t * speed) * 8) * fitScale;
      const c1y = oy + (SPRITE.pad + 195 + Math.cos(t * speed * 1.3) * 10) * fitScale;
      const c2x = ox + (SPRITE.pad + 78 + Math.cos(t * speed * 0.9 + 1.1) * 7) * fitScale;
      const c2y = oy + (SPRITE.pad + 150 + Math.sin(t * speed * 1.2 + 0.8) * 8) * fitScale;
      const m1x = ox + (SPRITE.pad + 332 + Math.sin(t * speed * 0.7 + 2.0) * 6) * fitScale;
      const m1y = oy + (SPRITE.pad + 204 + Math.cos(t * speed * 1.1) * 9) * fitScale;
      const m2x = ox + (SPRITE.pad + 310 + Math.cos(t * speed * 0.8) * 5) * fitScale;
      const m2y = oy + (SPRITE.pad + 244 + Math.sin(t * speed * 1.0 + 1.7) * 7) * fitScale;
      drawOrigamiCrane(ctx, c1x, c1y, fSc, t * speed, 0.2, th, sleepDim * s.alpha);
      drawOrigamiCrane(ctx, c2x, c2y, fSc * 0.78, t * speed, 2.3, th, sleepDim * 0.82 * s.alpha);
      drawManuscriptSlip(ctx, m1x, m1y, fSc * 0.88, t * speed, 0.5, th, sleepDim * 0.78 * s.alpha);
      drawManuscriptSlip(ctx, m2x, m2y, fSc * 0.72, t * speed, 2.1, th, sleepDim * 0.65 * s.alpha);
    }

    // 2. WebGL cutout skeletal render
    if (!glState && image) glState = setupGL(image);
    if (glState) {
      const { glc, gl, u } = glState;
      const gw = Math.max(64, Math.ceil(drawW)), gh = Math.max(64, Math.ceil(drawH));
      if (glc.width !== gw || glc.height !== gh) { glc.width = gw; glc.height = gh; }
      gl.viewport(0, 0, gw, gh);
      gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
      gl.uniform1f(u.uPx, 1 / fitScale);
      gl.uniform1f(u.uSeed, Math.floor(t * 12) % 100);
      gl.uniform1f(u.uBoil, s.boil);
      gl.uniform1f(u.uHair, s.hair);
      gl.uniform1f(u.uHead, s.head);
      gl.uniform1f(u.uMane, s.mane);
      gl.uniform1f(u.uArmL, s.armL);
      gl.uniform1f(u.uArmR, s.armR);
      gl.uniform1f(u.uLongL, s.longL);
      gl.uniform1f(u.uLongR, s.longR);
      gl.uniform1f(u.uSit, s.sit);
      gl.uniform1f(u.uBend, s.bend);
      gl.uniform1f(u.uKickL, s.kickL);
      gl.uniform1f(u.uKickR, s.kickR);
      gl.uniform2f(u.uSmear, s.smear[0], s.smear[1]);
      gl.uniform2f(u.uEcho, s.echo[0], s.echo[1]);
      gl.uniform1f(u.uGlitch, s.glitch);
      gl.uniform1f(u.uGlitchSeed, s.glitchSeed);
      gl.uniform1f(u.uSplit, s.split);
      gl.uniform1f(u.uCollapse, s.collapse);
      gl.uniform1f(u.uDissolve, s.dissolve);
      gl.uniform1f(u.uSparkle, s.sparkle);
      gl.uniform1f(u.uGrade, s.grade);
      gl.uniform4f(u.uSil, 0, 0, 0, 0);
      gl.uniform2f(u.uMisreg, s.misreg[0], s.misreg[1]);
      gl.uniform3fv(u.uRim, th.rim);
      gl.uniform3fv(u.uAccent, th.accent);
      gl.uniform1f(u.uAlpha, s.alpha);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);

      ctx.save();
      const pivX = pw * 0.5, pivY = oy + (SPRITE.pad + SPRITE.hip) * fitScale;
      ctx.translate(pivX, pivY);
      ctx.rotate(s.tilt * Math.PI / 180);
      ctx.scale(s.sx, s.sy);
      ctx.translate(-pivX, -pivY);
      ctx.drawImage(glc, ox, oy, drawW, drawH);

      // 3. Head-locked Blink / Smug Wink / Reze Lip-Sync overlay anchored around NECK
      if (s.collapse < 0.25 && s.dissolve < 0.25 && s.glitch < 0.35) {
        const nx = ox + (SPRITE.pad + SPRITE.neck.x) * fitScale;
        const ny = oy + (SPRITE.pad + SPRITE.neck.y) * fitScale;
        ctx.save();
        ctx.translate(nx, ny);
        ctx.rotate(s.head);
        ctx.scale(fitScale, fitScale);

        const bl = clamp(s.blink, 0, 1);
        if (bl > 0.15) {
          for (const [ex, ey, side] of [[-12, -34, -1], [18, -35, 1]]) {
            if (s.expr === "smug" && side < 0) continue;
            const w = 10.5, h = 5.5 * bl;
            ctx.fillStyle = "#fce0cd";
            ctx.beginPath(); ctx.ellipse(ex, ey, w, h, 0, 0, TAU); ctx.fill();
            ctx.strokeStyle = "#181224"; ctx.lineWidth = 1.9; ctx.lineCap = "round";
            ctx.beginPath();
            if (s.expr === "smug" && side > 0) {
              ctx.moveTo(ex - 8, ey + 1.5); ctx.quadraticCurveTo(ex, ey - 3.5, ex + 8, ey + 1.5);
            } else {
              ctx.moveTo(ex - 8.5, ey - 0.5); ctx.quadraticCurveTo(ex, ey + 3.0 * bl, ex + 8.5, ey - 0.5);
            }
            ctx.stroke();
          }
        }

        const mo = clamp(s.mouthOpen, 0, 1);
        if (mo > 0.08) {
          const mx = 3, my = -14;
          const mw = 3.2 + (1 - mo * 0.35) * 1.6;
          const mh = 1.0 + mo * 3.1;
          ctx.fillStyle = "#fce0cd";
          ctx.beginPath(); ctx.ellipse(mx, my, 6.2, 3.0, 0, 0, TAU); ctx.fill();
          ctx.fillStyle = "#3c1728";
          ctx.beginPath(); ctx.ellipse(mx, my + 0.3, mw, mh, 0, 0, TAU); ctx.fill();
          if (mh > 2.2) {
            ctx.fillStyle = "#d98ba2";
            ctx.beginPath(); ctx.ellipse(mx, my + mh * 0.42, mw * 0.62, mh * 0.40, 0, 0, TAU); ctx.fill();
            ctx.fillStyle = "#faf3eb";
            ctx.fillRect(mx - mw * 0.58, my - mh * 0.56, mw * 1.16, 1.05);
          }
          ctx.strokeStyle = "#1a1326"; ctx.lineWidth = 1.05;
          ctx.beginPath(); ctx.ellipse(mx, my + 0.3, mw, mh, 0, 0, TAU); ctx.stroke();
        }
        ctx.restore();
      }
      ctx.restore();
    }

    // 4. Floating sage & brass sparkles near active hand when thinking or speaking
    if (s.mode === "speaking" || s.mode === "thinking") {
      ctx.save();
      if (!th.iv) ctx.globalCompositeOperation = "lighter";
      const hx = ox + (SPRITE.pad + 68) * fitScale, hy = oy + (SPRITE.pad + 275) * fitScale;
      for (let i = 0; i < 6; i++) {
        const ang = t * 1.8 + (i / 6) * TAU, rad = (14 + 10 * s.energy) * fitScale;
        const px = hx + Math.cos(ang) * rad, py = hy + Math.sin(ang * 1.4) * rad * 0.6;
        ctx.fillStyle = `rgba(${i % 2 ? th.gold : th.sage},${(0.55 + 0.35 * Math.sin(t * 4 + i)) * s.alpha})`;
        ctx.beginPath(); ctx.arc(px, py, 2.2 * s.dpr, 0, TAU); ctx.fill();
      }
      ctx.restore();
    }
    ctx.restore();
  }

  /* Exposure-sheet Acting + Desktop Roam controller so she behaves naturally everywhere (/orb & studio) */
  function createActor() {
    let blinkTimer = 2.6, blinkDur = 0, winkTimer = 7.5, glitchPulse = 0;
    let roamTimer = 9.0, hopPhase = 0, hopDuration = 0, hopFrom = null, hopTo = null;
    let sitMode = 0, sitGoal = 0, kickPhase = 0;
    const pose = {
      head: 0, hair: 0, mane: 0, armL: 0, armR: 0, sit: 0, bend: 0, kickL: 0, kickR: 0,
      bob: 0, glitch: 0, split: 0, echo: 0, mouthOpen: 0, blink: 0
    };

    function triggerGlitch(amount) {
      glitchPulse = Math.max(glitchPulse, amount || 0.35);
    }

    function step(dt, t, opts) {
      const o = Object.assign({
        mode: "rest", energy: 0, lookX: 0, lookY: 0, roam: false,
        canRoam: false, hovered: false, dragging: false, busy: false,
        screen: null, winPos: null, onMove: null
      }, opts || {});

      // Natural blinking cadence + occasional dry Reze half-wink when playful/idle
      blinkTimer -= dt;
      if (blinkTimer <= 0) {
        blinkDur = 0.16;
        blinkTimer = 2.4 + Math.random() * 3.8;
      }
      if (blinkDur > 0) blinkDur = Math.max(0, blinkDur - dt);
      winkTimer -= dt;
      let expr = "calm";
      let winkAmt = 0;
      if (o.mode === "sleep") {
        pose.blink = lerp(pose.blink, 1.0, Math.min(1, dt * 8));
      } else if (winkTimer <= 0 && o.mode === "rest" && !o.hovered) {
        if (winkTimer > -0.85) { expr = "smug"; winkAmt = 1.0; }
        else { winkTimer = 11 + Math.random() * 14; }
        pose.blink = Math.max(blinkDur > 0 ? Math.sin((blinkDur / 0.16) * Math.PI) : 0, winkAmt);
      } else {
        const bWave = blinkDur > 0 ? Math.sin((blinkDur / 0.16) * Math.PI) : 0;
        pose.blink = lerp(pose.blink, bWave, Math.min(1, dt * 22));
      }

      // Desktop Roaming & Perched Sitting state machine (mirrors Capri's lively desktop wandering)
      if (o.canRoam && o.roam && o.screen && o.winPos && o.onMove && !o.dragging) {
        if (hopDuration > 0 && hopFrom && hopTo) {
          hopPhase += dt / hopDuration;
          const p = clamp(hopPhase, 0, 1);
          const ease = p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;
          const arcY = Math.sin(p * Math.PI) * -22;
          o.onMove(Math.round(lerp(hopFrom.x, hopTo.x, ease)), Math.round(lerp(hopFrom.y, hopTo.y, ease) + arcY));
          if (Math.abs(hopTo.x - hopFrom.x) > 340) {
            // Long hop: brief teleport glitch + split
            glitchPulse = Math.max(glitchPulse, Math.sin(p * Math.PI) * 0.45);
          }
          if (p >= 1) {
            hopDuration = 0;
            sitGoal = Math.random() < 0.35 ? 1 : 0;
          }
        } else if (!o.hovered && !o.busy && (o.mode === "rest" || o.mode === "happy")) {
          roamTimer -= dt;
          if (roamTimer <= 0) {
            roamTimer = 12 + Math.random() * 16;
            const sc = o.screen;
            const padX = 28;
            const minX = sc.wx + padX, maxX = Math.max(minX + 20, sc.wx + sc.ww - o.winPos.w - padX);
            const floorY = sc.wy + sc.wh - o.winPos.h - 4;
            const perchY = Math.random() < 0.32 ? floorY - Math.round(60 + Math.random() * 140) : floorY;
            const nx = Math.round(minX + Math.random() * (maxX - minX));
            hopFrom = { x: o.winPos.x, y: o.winPos.y };
            hopTo = { x: nx, y: Math.max(sc.wy + 20, perchY) };
            const dist = Math.hypot(hopTo.x - hopFrom.x, hopTo.y - hopFrom.y);
            if (dist > 45) {
              hopPhase = 0;
              hopDuration = clamp(dist / 360, 0.55, 1.55);
              sitGoal = 0;
            }
          }
        }
      } else {
        hopDuration = 0;
        sitGoal = 0;
      }

      if (glitchPulse > 0) glitchPulse = Math.max(0, glitchPulse - dt * 1.9);

      // Pose targets per acting mode
      let tHead = o.lookX * 0.08 + Math.sin(t * 0.7) * 0.02;
      let tHair = Math.sin(t * 1.35) * 3.8;
      let tMane = Math.max(0, Math.sin(t * 0.55) * 0.25);
      let tArmL = Math.sin(t * 1.1) * 0.04;
      let tArmR = Math.cos(t * 0.9) * 0.03;
      let tBend = Math.sin(t * 0.8) * 0.025;
      let tBob = Math.sin(t * 1.7) * 2.2;
      let tEcho = 0;
      let tMouth = 0;

      if (o.mode === "listening") {
        tHead = -0.065 + o.lookX * 0.11;
        tArmL = 0.14 + Math.sin(t * 2.2) * 0.04;
        tMane = 0.22;
        sitGoal = 0;
      } else if (o.mode === "thinking") {
        tHead = 0.055 + Math.sin(t * 1.2) * 0.03;
        tArmL = 0.26 + Math.sin(t * 2.6) * 0.06;
        tArmR = -0.06;
        tHair = Math.sin(t * 2.6) * 7.2;
        tMane = 0.45 + 0.2 * Math.sin(t * 2.0);
        tEcho = 4.2 * (0.5 + 0.5 * Math.sin(t * 3.8));
      } else if (o.mode === "speaking") {
        const e = clamp(o.energy, 0, 1);
        tMouth = clamp(e * 1.15 + 0.12 * Math.abs(Math.sin(t * 14.5)), 0.08, 1);
        tHead = Math.sin(t * 2.4) * (0.04 + e * 0.05) + o.lookX * 0.06;
        tArmL = 0.18 + Math.sin(t * 3.1) * (0.08 + e * 0.14);
        tArmR = 0.05 + Math.cos(t * 2.5) * (0.04 + e * 0.06);
        tHair = Math.sin(t * 2.1) * (4.5 + e * 4.5);
        tMane = 0.30 + e * 0.35;
        tBob = Math.sin(t * 3.2) * (2.5 + e * 3.0);
        sitGoal = 0;
      } else if (o.mode === "sleep") {
        tHead = 0.085;
        tHair = Math.sin(t * 0.7) * 1.8;
        tBob = Math.sin(t * 1.0) * 1.5;
        tMane = 0;
        sitGoal = 0;
      } else if (o.hovered) {
        tHead = -0.05 + o.lookX * 0.09;
        tArmL = 0.10;
      }

      if (hopDuration > 0) {
        tArmL += 0.22 * Math.sin(hopPhase * Math.PI);
        tArmR += 0.16 * Math.sin(hopPhase * Math.PI);
        tHair += Math.sin(t * 9.0) * 7.0;
        tMane = 0.65;
      }

      sitMode = lerp(sitMode, sitGoal, Math.min(1, dt * 4.5));
      if (sitMode > 0.35) {
        kickPhase += dt * 3.2;
        pose.kickL = Math.max(0, Math.sin(kickPhase)) * 0.28 * sitMode;
        pose.kickR = Math.max(0, -Math.sin(kickPhase)) * 0.28 * sitMode;
      } else {
        pose.kickL = lerp(pose.kickL, 0, Math.min(1, dt * 8));
        pose.kickR = lerp(pose.kickR, 0, Math.min(1, dt * 8));
      }

      const sm = Math.min(1, dt * 11);
      pose.head = lerp(pose.head, tHead, sm);
      pose.hair = lerp(pose.hair, tHair, sm);
      pose.mane = lerp(pose.mane, tMane, sm);
      pose.armL = lerp(pose.armL, tArmL, sm);
      pose.armR = lerp(pose.armR, tArmR, sm);
      pose.sit = sitMode;
      pose.bend = lerp(pose.bend, tBend, sm);
      pose.bob = lerp(pose.bob, tBob, sm);
      pose.glitch = glitchPulse;
      pose.split = glitchPulse * 7.5;
      pose.echo = lerp(pose.echo, tEcho, sm);
      pose.mouthOpen = lerp(pose.mouthOpen, tMouth, Math.min(1, dt * 24));

      return {
        head: pose.head,
        hair: pose.hair,
        mane: pose.mane,
        armL: pose.armL,
        armR: pose.armR,
        longL: 1,
        longR: 1,
        sit: pose.sit,
        bend: pose.bend,
        kickL: pose.kickL,
        kickR: pose.kickR,
        bob: pose.bob,
        blink: pose.blink,
        mouthOpen: pose.mouthOpen,
        expr,
        echo: pose.echo > 0.3 ? [pose.echo, 0] : [0, 0],
        glitch: pose.glitch,
        glitchSeed: 1 + ((t * 17) % 97),
        split: pose.split,
      };
    }

    return { step, triggerGlitch };
  }

  window.AtelierGirl = { render, createActor, SPRITE };
})();
