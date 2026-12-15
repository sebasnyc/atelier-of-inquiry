/* A.T.E.L.I.E.R. Archivist Companion Renderer (v1.6.3)
   WebGL skeletal cutout rig supporting 8 v1.5.0-face-locked outfits
   (kimono · cafe · waistcoat · nocturne · koi · trench · lounge · solarcore),
   real walking gait, crouch-leap-squash hops, perched sitting kicks, stretches,
   peeks, celebratory twirls, rich anime facial emotives, Reze lip-sync acting beats,
   caring wellness check-in sparkles, origami familiars & desktop roaming. */
(function () {
  const TAU = Math.PI * 2;
  const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);
  const lerp = (a, b, k) => a + (b - a) * k;

  // All 8 outfits share the locked v1.5.0 head/face/bob offsets relative to neck!
  const FACE_OFF = { eyeL: [-12, -34], eyeR: [18, -35], browL: [-12, -45], browR: [18, -46], cheekL: [-20, -24], cheekR: [24, -25], mouth: [3, -14] };

  const OUTFITS = {
    kimono: {
      label: "lunar kimono",
      src: "/art/atelier_girl.png",
      width: 400, height: 600, pad: 80,
      axis: 201, neck: [201, 128], face: [201, 95], shL: [164, 152], shR: [236, 154],
      hipY: 256, sitHip: 324, kneeY: 422, legSplitX: 196, kneeLx: 176, kneeRx: 215, legMinY: 356, legSpanX: 40.0,
      armEnable: 0, armLRect: [150, 300, 140, 210, -0.2, 130], armRRect: [150, 320, 250, 220, 0.2, 265],
      armDirL: [-0.68, 0.73], armDirR: [0.30, 0.954],
    },
    cafe: {
      label: "cafe knit",
      src: "/art/atelier_girl_cafe.png",
      width: 400, height: 600, pad: 80,
      axis: 208, neck: [208, 141], face: [208, 108], shL: [162, 172], shR: [246, 178],
      hipY: 266, sitHip: 338, kneeY: 432, legSplitX: 205, kneeLx: 185, kneeRx: 222, legMinY: 368, legSpanX: 85.0,
      armEnable: 0, armLRect: [155, 290, 145, 220, -0.1, 145], armRRect: [155, 290, 265, 220, 0.1, 265],
      armDirL: [-0.45, 0.89], armDirR: [0.45, 0.89],
    },
    waistcoat: {
      label: "waistcoat",
      src: "/art/atelier_girl_scholar.png",
      width: 400, height: 600, pad: 80,
      axis: 200, neck: [200, 134], face: [200, 101], shL: [160, 152], shR: [239, 152],
      hipY: 242, sitHip: 332, kneeY: 414, legSplitX: 200, kneeLx: 162, kneeRx: 236, legMinY: 332, legSpanX: 100.0,
      armEnable: 1, armLRect: [155, 255, 140, 200, -0.10, 134], armRRect: [148, 325, 252, 215, 0.72, 294],
      armDirL: [-0.30, 0.954], armDirR: [0.76, 0.65],
    },
    nocturne: {
      label: "starry nocturne",
      src: "/art/atelier_girl_nocturne.png",
      width: 400, height: 600, pad: 80,
      axis: 200, neck: [200, 134], face: [200, 101], shL: [158, 154], shR: [242, 154],
      hipY: 248, sitHip: 326, kneeY: 422, legSplitX: 200, kneeLx: 178, kneeRx: 222, legMinY: 352, legSpanX: 70.0,
      armEnable: 0, armLRect: [195, 315, 142, 240, -0.18, 132], armRRect: [195, 325, 256, 240, 0.45, 276],
      armDirL: [-0.36, 0.93], armDirR: [0.55, 0.83],
    },
    koi: {
      label: "koi hakama",
      src: "/art/atelier_girl_koi.png",
      width: 400, height: 600, pad: 80,
      axis: 200, neck: [200, 129], face: [200, 96], shL: [158, 152], shR: [242, 152],
      hipY: 248, sitHip: 326, kneeY: 424, legSplitX: 200, kneeLx: 178, kneeRx: 222, legMinY: 356, legSpanX: 46.0,
      armEnable: 0, armLRect: [155, 300, 136, 220, -0.15, 128], armRRect: [155, 300, 264, 220, 0.15, 272],
      armDirL: [-0.35, 0.93], armDirR: [0.35, 0.93],
    },
    trench: {
      label: "archivist trench",
      src: "/art/atelier_girl_trench.png",
      width: 400, height: 600, pad: 80,
      axis: 200, neck: [200, 129], face: [200, 96], shL: [160, 150], shR: [242, 150],
      hipY: 248, sitHip: 326, kneeY: 428, legSplitX: 200, kneeLx: 178, kneeRx: 222, legMinY: 372, legSpanX: 46.0,
      armEnable: 1, armLRect: [160, 310, 134, 220, -0.12, 126], armRRect: [195, 330, 260, 245, 0.42, 278],
      armDirL: [-0.28, 0.96], armDirR: [0.46, 0.88],
    },
    lounge: {
      label: "silk robe",
      src: "/art/atelier_girl_lounge.png",
      width: 400, height: 600, pad: 80,
      axis: 200, neck: [200, 129], face: [200, 96], shL: [156, 152], shR: [244, 152],
      hipY: 248, sitHip: 326, kneeY: 424, legSplitX: 200, kneeLx: 178, kneeRx: 222, legMinY: 348, legSpanX: 52.0,
      armEnable: 0, armLRect: [155, 310, 134, 220, -0.15, 125], armRRect: [155, 310, 266, 220, 0.15, 275],
      armDirL: [-0.35, 0.93], armDirR: [0.35, 0.93],
    },
    solarcore: {
      label: "solarcore coat",
      src: "/art/atelier_girl_solarcore.png",
      width: 400, height: 600, pad: 80,
      axis: 200, neck: [200, 130], face: [200, 97], shL: [162, 150], shR: [238, 150],
      hipY: 248, sitHip: 324, kneeY: 422, legSplitX: 200, kneeLx: 178, kneeRx: 222, legMinY: 345, legSpanX: 46.0,
      armEnable: 0, armLRect: [155, 310, 138, 220, -0.15, 128], armRRect: [155, 310, 262, 220, 0.15, 272],
      armDirL: [-0.35, 0.93], armDirR: [0.35, 0.93],
    },
  };

  const ALIASES = { haori: "kimono", scholar: "waistcoat" };
  function normOutfit(name) {
    const k = ALIASES[name] || name;
    return OUTFITS[k] ? k : "kimono";
  }
  function getOutfit(name) { return OUTFITS[normOutfit(name)]; }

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
uniform float uSeed, uBoil, uHair, uHead, uMane, uCoatSway;
uniform float uArmL, uArmR, uLongL, uLongR, uArmEnable;
uniform float uSit, uBend, uKickL, uKickR, uWalkL, uWalkR, uKneeL, uKneeR;
uniform vec2 uSmear, uEcho, uMisreg;
uniform float uGlitch, uGlitchSeed, uSplit, uCollapse, uDissolve;
uniform float uSparkle, uGrade, uAlpha, uPx;
uniform vec4 uSil;
uniform vec3 uRim, uAccent;

uniform vec2 uNeck, uFace, uShL, uShR, uArmDirL, uArmDirR;
uniform float uAxis, uHipY, uSitHip, uKneeY, uLegSplit, uKneeLx, uKneeRx, uLegMinY, uLegSpanX;
uniform vec4 uArmLBox1, uArmRBox1;
uniform vec2 uArmBox2, uArmBox3;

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
  float isDarkHair = step(s.y, 152.0) * (1.0 - smoothstep(0.0, 28.0, length(s - uFace))) * (1.0 - smoothstep(0.18, 0.38, h.z));
  float cosmosMask = max(isViolet, isDarkHair * 0.85);

  h.y = mix(h.y, min(1.0, h.y * 1.15 + 0.04), isViolet * uGrade);
  h.z = mix(h.z, min(1.0, h.z * 1.16 + 0.03), isViolet * uGrade);
  c.rgb = hsv2rgb(h);

  if (cosmosMask > 0.15 && uSparkle > 0.0) {
    vec2 cell = floor(s / max(0.8, uPx * 1.35));
    float star = step(0.982, hash(cell + 7.1)) * 0.85;
    float tw = step(0.994, hash(cell + uSeed * 1.73));
    c.rgb = mix(c.rgb, uAccent, clamp((star + tw) * cosmosMask * uSparkle, 0.0, 0.95));
  }
  return vec4(c.rgb * c.a, c.a);
}

float thighScale() { return mix(1.0, 0.34, uSit); }

float legL(vec2 s) { return step(uLegMinY, s.y) * step(uLegSplit - uLegSpanX, s.x) * (1.0 - step(uLegSplit, s.x)); }
float legR(vec2 s) { return step(uLegMinY, s.y) * step(uLegSplit, s.x) * (1.0 - step(uLegSplit + uLegSpanX, s.x)); }

vec2 unsit(vec2 q) {
  if (uSit <= 0.001 || q.y <= uSitHip) return q;
  float c = thighScale();
  if (q.y <= uSitHip + (uKneeY - uSitHip) * c) q.y = uSitHip + (q.y - uSitHip) / c;
  else q.y += (uKneeY - uSitHip) * (1.0 - c);
  return q;
}

float armL(vec2 s) {
  if (uArmEnable < 0.5 || s.y < uArmLBox1.x || s.y > uArmLBox1.y) return 0.0;
  float cutX = s.y < uArmLBox1.w ? uArmLBox1.z + (s.y - uArmLBox1.x) * uArmBox2.x : uArmBox2.y;
  return step(s.x, cutX);
}

float armR(vec2 s) {
  if (uArmEnable < 0.5 || s.y < uArmRBox1.x || s.y > uArmRBox1.y) return 0.0;
  float cutX = s.y < uArmRBox1.w ? uArmRBox1.z + (s.y - uArmRBox1.x) * uArmBox3.x : uArmBox3.y;
  return step(cutX, s.x);
}

vec2 stretchArm(vec2 s, vec2 sh, vec2 dir, float k) {
  if (k == 1.0) return s;
  vec2 v = s - sh;
  float along = dot(v, dir);
  return sh + dir * (along / k) + (v - dir * along);
}

vec2 armLeft(vec2 q)  { return stretchArm(rot(q, uShL, -uArmL), uShL, uArmDirL, uLongL); }
vec2 armRight(vec2 q) { return stretchArm(rot(q, uShR, uArmR),  uShR, uArmDirR, uLongR); }

bool legsRigged() {
  return uSit > 0.001 || abs(uKickL) > 0.001 || abs(uKickR) > 0.001 || abs(uWalkL) > 0.001 || abs(uWalkR) > 0.001 || abs(uKneeL) > 0.001 || abs(uKneeR) > 0.001;
}

vec2 hips(vec2 q) {
  if (abs(uBend) > 0.0005) {
    q = rot(q, vec2(uAxis, uHipY), -uBend * smoothstep(uHipY - 18.0, uHipY + 14.0, q.y));
  }
  if (abs(uCoatSway) > 0.001 && q.y > uHipY + 12.0) {
    float cw = smoothstep(uHipY + 12.0, uKneeY + 40.0, q.y);
    q.x -= uCoatSway * cw;
  }
  return q;
}

vec2 swingLeg(vec2 q, float hipX, float kneeX, float hipY, float kneeY, float strideAng, float kneeAng, float dirSign) {
  vec2 p = rot(q, vec2(hipX, hipY), strideAng * dirSign);
  float calfW = smoothstep(kneeY - 10.0, kneeY + 12.0, p.y);
  if (abs(kneeAng) > 0.001 && calfW > 0.0) {
    p = rot(p, vec2(kneeX, kneeY), kneeAng * calfW * dirSign);
  }
  return unsit(p);
}

vec4 torso(vec2 q) {
  q = hips(q);
  if (!legsRigged()) return (armL(q) + armR(q)) > 0.0 ? vec4(0.0) : cel(q);
  float kneeY = uSitHip + (uKneeY - uSitHip) * thighScale();
  vec2 qB = unsit(q);
  vec2 qL = swingLeg(q, uKneeLx, uKneeLx, uSitHip, kneeY, uWalkL, uKickL + uKneeL, -1.0);
  vec2 qR = swingLeg(q, uKneeRx, uKneeRx, uSitHip, kneeY, uWalkR, uKickR + uKneeR, 1.0);
  vec4 b = (legL(qB) + legR(qB) + armL(qB) + armR(qB)) > 0.0 ? vec4(0.0) : cel(qB);
  vec4 l = legL(qL) > 0.0 ? cel(qL) : vec4(0.0);
  vec4 r = legR(qR) > 0.0 ? cel(qR) : vec4(0.0);
  vec4 c = l + b * (1.0 - l.a);
  return r + c * (1.0 - r.a);
}

vec2 bend(vec2 q) {
  float tips = smoothstep(26.0, 42.0, abs(q.x - uAxis)) * smoothstep(180.0, 140.0, q.y);
  q = rot(q, uNeck, -uHead * max(smoothstep(145.0, 120.0, q.y), tips));

  if (uMane != 0.0) {
    vec2 maneC = vec2(uFace.x, uFace.y - 20.0);
    vec2 d = q - maneC;
    float spikes = 0.65 + 0.7 * vnoise(vec2(atan(d.y, d.x) * 3.0, 3.0));
    float w = smoothstep(172.0, 46.0, q.y) * smoothstep(22.0, 42.0, distance(q, uFace));
    q = maneC + d / (1.0 + uMane * w * 0.24 * spikes);
  }

  float hw = smoothstep(160.0, 12.0, q.y) * smoothstep(22.0, 40.0, distance(q, uFace));
  q.x -= uHair * hw * (0.65 + 0.35 * sin(q.y * 0.048));
  q.y -= uHair * 0.18 * hw * sin(q.x * 0.045);
  return q;
}

vec4 rig(vec2 q) {
  vec2 qL = armLeft(q), qR = armRight(q);
  vec4 l = armL(qL) > 0.0 ? cel(qL) : vec4(0.0);
  vec4 r = armR(qR) > 0.0 ? cel(qR) : vec4(0.0);
  vec4 arms = l + r * (1.0 - l.a);
  vec4 b = torso(bend(q));
  bool joint = distance(q, uShL) < 20.0 || distance(q, uShR) < 20.0;
  if (joint || uArmEnable < 0.5) return b + arms * (1.0 - b.a);
  return arms + b * (1.0 - arms.a);
}

float rigAlpha(vec2 q) { return rig(q).a; }

vec2 settle(vec2 p) {
  vec2 q = p;
  q.x = uAxis + (q.x - uAxis) / max(1.0 - uCollapse, 0.025);
  q.y = 300.0 + (q.y - 300.0) / (1.0 + uCollapse * 0.4);
  if (uGlitch > 0.0) {
    float bh = mix(6.0, 28.0, hash(vec2(uGlitchSeed, 7.0)));
    float band = floor(q.y / bh);
    float on = step(1.0 - uGlitch * 0.6, hash(vec2(band, uGlitchSeed)));
    q.x += on * (hash(vec2(band + 3.0, uGlitchSeed)) - 0.5) * 68.0 * uGlitch;
  }
  q += (vec2(vnoise(q * 0.065 + uSeed * 13.7), vnoise(q * 0.065 + uSeed * 7.3 + 31.0)) - 0.5) * 1.4 * uBoil;
  return q;
}

void main() {
  vec2 p = vPx;
  if (uDissolve > 0.0) {
    vec2 g = rot(p, vec2(uAxis, 300.0), 0.55);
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
    float hw = smoothstep(280.0, 110.0, q.y);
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
    "uView", "uPad", "uTex", "uSize", "uSeed", "uBoil", "uHair", "uHead", "uMane", "uCoatSway",
    "uArmL", "uArmR", "uLongL", "uLongR", "uArmEnable",
    "uSit", "uBend", "uKickL", "uKickR", "uWalkL", "uWalkR", "uKneeL", "uKneeR",
    "uSmear", "uEcho", "uGlitch", "uGlitchSeed", "uSplit", "uCollapse", "uDissolve",
    "uSparkle", "uGrade", "uSil", "uMisreg", "uRim", "uAccent", "uAlpha", "uPx",
    "uNeck", "uFace", "uShL", "uShR", "uArmDirL", "uArmDirR",
    "uAxis", "uHipY", "uSitHip", "uKneeY", "uLegSplit", "uKneeLx", "uKneeRx", "uLegMinY", "uLegSpanX",
    "uArmLBox1", "uArmRBox1", "uArmBox2", "uArmBox3"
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

  function setupGL() {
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
    return { glc, gl, u, textures: new WeakMap() };
  }

  let glState = null;

  function ensureTexture(state, image) {
    let tex = state.textures.get(image);
    if (!tex) {
      const { gl } = state;
      tex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      state.textures.set(image, tex);
    }
    return tex;
  }

  function drawOrigamiCrane(ctx, x, y, sc, t, phase, th, alpha) {
    if (alpha <= 0.03) return;
    const flap = Math.sin(t * 4.4 + phase) * 5.2;
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(-0.18 + Math.sin(t * 1.4 + phase) * 0.12);
    ctx.scale(sc, sc);
    ctx.globalAlpha = alpha;
    ctx.shadowColor = `rgba(${th.glow},0.65)`;
    ctx.shadowBlur = 9 * sc;
    ctx.fillStyle = th.craneB;
    ctx.beginPath(); ctx.moveTo(-2, -1); ctx.lineTo(-14, -12 + flap * 0.7); ctx.lineTo(5, -2); ctx.closePath(); ctx.fill();
    ctx.fillStyle = th.craneA;
    ctx.beginPath(); ctx.moveTo(-12, 4); ctx.lineTo(-2, 0); ctx.lineTo(13, -6); ctx.lineTo(18, -3); ctx.lineTo(6, 4); ctx.lineTo(-4, 5); ctx.closePath(); ctx.fill();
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

  function drawStarburst(ctx, x, y, r, col) {
    ctx.save();
    ctx.translate(x, y);
    ctx.fillStyle = col;
    ctx.beginPath();
    for (let i = 0; i < 8; i++) {
      const a = (i / 8) * TAU, rad = i % 2 === 0 ? r : r * 0.32;
      if (i === 0) ctx.moveTo(Math.cos(a) * rad, Math.sin(a) * rad);
      else ctx.lineTo(Math.cos(a) * rad, Math.sin(a) * rad);
    }
    ctx.closePath(); ctx.fill();
    ctx.restore();
  }

  function drawFaceOverlay(ctx, s, th) {
    const F = FACE_OFF;
    const expr = s.expr || "calm";
    const bl = clamp(s.blink, 0, 1);

    // 1. Subtle expressive blush bloom on happy / care / tease emotives
    const blush = s.blush || (expr === "happy" || expr === "care" ? 0.55 : expr === "tease" || expr === "smug" ? 0.35 : 0);
    if (blush > 0.04) {
      for (const [cx, cy] of [F.cheekL, F.cheekR]) {
        const rg = ctx.createRadialGradient(cx, cy, 1, cx, cy, 10.5);
        rg.addColorStop(0, `rgba(232,118,144,${0.42 * blush})`);
        rg.addColorStop(1, "rgba(232,118,144,0)");
        ctx.fillStyle = rg;
        ctx.beginPath(); ctx.ellipse(cx, cy, 10.5, 6.0, 0, 0, TAU); ctx.fill();
      }
    }

    // 2. Expressive eyes & brow accents (happy curves, affectionate care, playful wink, blinking, sleepy shut)
    if (expr === "happy" || expr === "care") {
      for (const [ex, ey] of [F.eyeL, F.eyeR]) {
        ctx.fillStyle = "#fce0cd";
        ctx.beginPath(); ctx.ellipse(ex, ey, 11, 6.2, 0, 0, TAU); ctx.fill();
        ctx.strokeStyle = "#181224"; ctx.lineWidth = 2.05; ctx.lineCap = "round";
        ctx.beginPath();
        ctx.moveTo(ex - 8.5, ey + 2.0);
        ctx.quadraticCurveTo(ex, ey - 5.2, ex + 8.5, ey + 2.0);
        ctx.stroke();
      }
    } else if (bl > 0.14 || expr === "smug" || expr === "tease") {
      for (const [ex, ey, side] of [[F.eyeL[0], F.eyeL[1], -1], [F.eyeR[0], F.eyeR[1], 1]]) {
        if ((expr === "smug" || expr === "tease") && side < 0) continue;
        const w = 10.5, h = (expr === "smug" || expr === "tease") ? 6.0 : 5.5 * bl;
        ctx.fillStyle = "#fce0cd";
        ctx.beginPath(); ctx.ellipse(ex, ey, w, h, 0, 0, TAU); ctx.fill();
        ctx.strokeStyle = "#181224"; ctx.lineWidth = 1.95; ctx.lineCap = "round";
        ctx.beginPath();
        if (expr === "smug" || expr === "tease") {
          ctx.moveTo(ex - 8, ey + 1.6); ctx.quadraticCurveTo(ex, ey - 3.6, ex + 8, ey + 1.6);
        } else {
          ctx.moveTo(ex - 8.5, ey - 0.5); ctx.quadraticCurveTo(ex, ey + 3.2 * bl, ex + 8.5, ey - 0.5);
        }
        ctx.stroke();
      }
    } else {
      // Awake iris gaze-tracking highlight glint!
      const gx = clamp(s.lookX, -1, 1) * 1.6, gy = clamp(s.lookY, -1, 1) * 1.1;
      ctx.fillStyle = "rgba(255,252,244,0.72)";
      for (const [ex, ey] of [F.eyeL, F.eyeR]) {
        ctx.beginPath(); ctx.arc(ex - 2.4 + gx, ey - 1.8 + gy, 1.35, 0, TAU); ctx.fill();
      }
    }

    // Subtle brow tilt / arch accents when curious, smug, or surprised
    if (expr === "curious" || expr === "smug" || expr === "alert") {
      ctx.strokeStyle = "#1c1428"; ctx.lineWidth = 1.4; ctx.lineCap = "round";
      const lift = expr === "alert" ? -2.8 : -2.0;
      ctx.beginPath();
      ctx.moveTo(F.browL[0] - 6, F.browL[1] + lift); ctx.quadraticCurveTo(F.browL[0], F.browL[1] + lift - 1.6, F.browL[0] + 6, F.browL[1] + lift * 0.4);
      if (expr === "alert") {
        ctx.moveTo(F.browR[0] - 6, F.browR[1] + lift * 0.4); ctx.quadraticCurveTo(F.browR[0], F.browR[1] + lift - 1.6, F.browR[0] + 6, F.browR[1] + lift);
      }
      ctx.stroke();
    }

    // 3. Reze-style mouth + emotive grin / surprised O / gentle smile
    const mo = clamp(s.mouthOpen, 0, 1);
    const [mx, my] = F.mouth;
    if (mo > 0.08) {
      const smileW = (expr === "happy" || expr === "care") ? 1.4 : (expr === "alert" ? -0.6 : 0.4);
      const mw = 3.1 + (1 - mo * 0.35) * 1.5 + smileW;
      const mh = 1.0 + mo * 3.1;
      ctx.fillStyle = "#fce0cd";
      ctx.beginPath(); ctx.ellipse(mx, my, 6.8, 3.2, 0, 0, TAU); ctx.fill();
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
    } else if (expr === "smug" || expr === "tease" || expr === "happy") {
      ctx.fillStyle = "#fce0cd";
      ctx.beginPath(); ctx.ellipse(mx, my, 6.2, 2.5, 0, 0, TAU); ctx.fill();
      ctx.strokeStyle = "#1a1326"; ctx.lineWidth = 1.25; ctx.lineCap = "round";
      ctx.beginPath();
      if (expr === "smug" || expr === "tease") {
        ctx.moveTo(mx - 4.2, my + 0.6); ctx.quadraticCurveTo(mx + 0.6, my + 1.6, mx + 5.2, my - 1.3);
      } else {
        ctx.moveTo(mx - 5.2, my - 0.8); ctx.quadraticCurveTo(mx, my + 2.4, mx + 5.2, my - 0.8);
      }
      ctx.stroke();
    }

    // 4. Tiny manga emote pop near temple on alert / curious / care!
    if (s.emotePop > 0.05) {
      ctx.save();
      ctx.globalAlpha = clamp(s.emotePop, 0, 1);
      if (expr === "care") {
        drawStarburst(ctx, 36, -54, 4.6, `rgb(${th.sage})`);
        drawStarburst(ctx, 43, -44, 2.8, `rgb(${th.gold})`);
      } else if (expr === "alert") {
        drawStarburst(ctx, 36, -56, 5.2, `rgb(${th.gold})`);
      } else if (expr === "happy") {
        drawStarburst(ctx, -32, -55, 4.2, `rgb(${th.gold})`);
        drawStarburst(ctx, 36, -48, 3.4, `rgb(${th.rose})`);
      }
      ctx.restore();
    }
  }

  function render(ctx, W, H, t, image, state) {
    const s = Object.assign({
      theme: "plum", outfit: "kimono", mode: "rest", energy: 0, lookX: 0, lookY: 0, blink: 0, mouthOpen: 0,
      expr: "calm", blush: 0, emotePop: 0, head: 0, hair: 0, mane: 0, coatSway: 0,
      armL: 0, armR: 0, longL: 1, longR: 1,
      sit: 0, bend: 0, kickL: 0, kickR: 0, walkL: 0, walkR: 0, kneeL: 0, kneeR: 0,
      bob: 0, sx: 1, sy: 1, tilt: 0,
      smear: [0, 0], echo: [0, 0], glitch: 0, glitchSeed: 1, split: 0, collapse: 0, dissolve: 0,
      sparkle: 1.0, grade: 0.75, boil: 0.55, misreg: [2.2, 1.1], alpha: 1.0, dpr: 2, bands: []
    }, state || {});

    const rig = getOutfit(s.outfit);
    const th = THEMES[s.theme] || THEMES.plum;
    const pw = Math.round(W * s.dpr), ph = Math.round(H * s.dpr);
    ctx.save(); ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, pw, ph);

    const viewW = rig.width + rig.pad * 2, viewH = rig.height + rig.pad * 2;
    const fitScale = Math.min(pw / viewW, ph / viewH) * 0.96;
    const drawW = viewW * fitScale, drawH = viewH * fitScale;
    const ox = (pw - drawW) * 0.5, oy = (ph - drawH) * 0.5 + s.bob * fitScale;

    // 1. Subtle holographic ATELIER astrolabe wheel behind upper shoulders
    const auraX = pw * 0.5, auraY = oy + (rig.pad + rig.neck[1]) * fitScale;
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

    // 1b. Orbiting origami cranes & archival note slips
    if (s.dissolve < 0.4 && s.collapse < 0.4) {
      const sleepDim = s.mode === "sleep" ? 0.28 : 0.86;
      const fSc = Math.max(0.55, fitScale * 1.32);
      const speed = s.mode === "thinking" || s.mode === "speaking" ? 1.55 : 0.85;
      const c1x = ox + (rig.pad + 44 + Math.sin(t * speed) * 8) * fitScale;
      const c1y = oy + (rig.pad + 195 + Math.cos(t * speed * 1.3) * 10) * fitScale;
      const c2x = ox + (rig.pad + 78 + Math.cos(t * speed * 0.9 + 1.1) * 7) * fitScale;
      const c2y = oy + (rig.pad + 150 + Math.sin(t * speed * 1.2 + 0.8) * 8) * fitScale;
      const m1x = ox + (rig.pad + 334 + Math.sin(t * speed * 0.7 + 2.0) * 6) * fitScale;
      const m1y = oy + (rig.pad + 204 + Math.cos(t * speed * 1.1) * 9) * fitScale;
      const m2x = ox + (rig.pad + 312 + Math.cos(t * speed * 0.8) * 5) * fitScale;
      const m2y = oy + (rig.pad + 244 + Math.sin(t * speed * 1.0 + 1.7) * 7) * fitScale;
      drawOrigamiCrane(ctx, c1x, c1y, fSc, t * speed, 0.2, th, sleepDim * s.alpha);
      drawOrigamiCrane(ctx, c2x, c2y, fSc * 0.78, t * speed, 2.3, th, sleepDim * 0.82 * s.alpha);
      drawManuscriptSlip(ctx, m1x, m1y, fSc * 0.88, t * speed, 0.5, th, sleepDim * 0.78 * s.alpha);
      drawManuscriptSlip(ctx, m2x, m2y, fSc * 0.72, t * speed, 2.1, th, sleepDim * 0.65 * s.alpha);
    }

    // 2. WebGL skeletal cutout pass
    if (!glState) glState = setupGL();
    if (glState && image) {
      const { glc, gl, u } = glState;
      const tex = ensureTexture(glState, image);
      const gw = Math.max(64, Math.ceil(drawW)), gh = Math.max(64, Math.ceil(drawH));
      if (glc.width !== gw || glc.height !== gh) { glc.width = gw; glc.height = gh; }
      gl.viewport(0, 0, gw, gh);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.uniform1i(u.uTex, 0);
      gl.uniform2f(u.uSize, rig.width, rig.height);
      gl.uniform1f(u.uPad, rig.pad);
      gl.uniform2f(u.uView, viewW, viewH);

      gl.uniform2fv(u.uNeck, rig.neck);
      gl.uniform2fv(u.uFace, rig.face);
      gl.uniform2fv(u.uShL, rig.shL);
      gl.uniform2fv(u.uShR, rig.shR);
      gl.uniform2fv(u.uArmDirL, rig.armDirL);
      gl.uniform2fv(u.uArmDirR, rig.armDirR);
      gl.uniform1f(u.uAxis, rig.axis);
      gl.uniform1f(u.uHipY, rig.hipY);
      gl.uniform1f(u.uSitHip, rig.sitHip);
      gl.uniform1f(u.uKneeY, rig.kneeY);
      gl.uniform1f(u.uLegSplit, rig.legSplitX);
      gl.uniform1f(u.uKneeLx, rig.kneeLx);
      gl.uniform1f(u.uKneeRx, rig.kneeRx);
      gl.uniform1f(u.uLegMinY, rig.legMinY);
      gl.uniform1f(u.uLegSpanX, rig.legSpanX || 100);
      gl.uniform4f(u.uArmLBox1, rig.armLRect[0], rig.armLRect[1], rig.armLRect[2], rig.armLRect[3]);
      gl.uniform4f(u.uArmRBox1, rig.armRRect[0], rig.armRRect[1], rig.armRRect[2], rig.armRRect[3]);
      gl.uniform2f(u.uArmBox2, rig.armLRect[4], rig.armLRect[5]);
      gl.uniform2f(u.uArmBox3, rig.armRRect[4], rig.armRRect[5]);
      gl.uniform1f(u.uArmEnable, rig.armEnable);

      gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
      gl.uniform1f(u.uPx, 1 / fitScale);
      gl.uniform1f(u.uSeed, Math.floor(t * 12) % 100);
      gl.uniform1f(u.uBoil, s.boil);
      gl.uniform1f(u.uHair, s.hair);
      gl.uniform1f(u.uHead, s.head);
      gl.uniform1f(u.uMane, s.mane);
      gl.uniform1f(u.uCoatSway, s.coatSway);
      gl.uniform1f(u.uArmL, s.armL);
      gl.uniform1f(u.uArmR, s.armR);
      gl.uniform1f(u.uLongL, s.longL);
      gl.uniform1f(u.uLongR, s.longR);
      gl.uniform1f(u.uSit, s.sit);
      gl.uniform1f(u.uBend, s.bend);
      gl.uniform1f(u.uKickL, s.kickL);
      gl.uniform1f(u.uKickR, s.kickR);
      gl.uniform1f(u.uWalkL, s.walkL);
      gl.uniform1f(u.uWalkR, s.walkR);
      gl.uniform1f(u.uKneeL, s.kneeL);
      gl.uniform1f(u.uKneeR, s.kneeR);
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
      const pivX = pw * 0.5, pivY = oy + (rig.pad + rig.hipY) * fitScale;
      ctx.translate(pivX, pivY);
      ctx.rotate(s.tilt * Math.PI / 180);
      ctx.scale(s.sx, s.sy);
      ctx.translate(-pivX, -pivY);
      ctx.drawImage(glc, ox, oy, drawW, drawH);

      // 3. Head-locked Blink / Emotive Eyes / Brow / Mouth overlay (aligned identically on all 8 outfits!)
      if (s.collapse < 0.25 && s.dissolve < 0.25 && s.glitch < 0.35 && Math.abs(s.sx) > 0.25) {
        const nx = ox + (rig.pad + rig.neck[0]) * fitScale;
        const ny = oy + (rig.pad + rig.neck[1]) * fitScale;
        ctx.save();
        ctx.translate(nx, ny);
        ctx.rotate(s.head);
        ctx.scale(fitScale, fitScale);
        drawFaceOverlay(ctx, s, th);
        ctx.restore();
      }
      ctx.restore();
    }

    // 4. Floating sparkles on speaking, thinking, caring check-in, or twirl
    if (s.mode === "speaking" || s.mode === "thinking" || s.emotePop > 0.1) {
      ctx.save();
      if (!th.iv) ctx.globalCompositeOperation = "lighter";
      const hx = ox + (rig.pad + (s.sx < 0 ? 320 : 75)) * fitScale, hy = oy + (rig.pad + 275) * fitScale;
      for (let i = 0; i < 6; i++) {
        const ang = t * 1.9 + (i / 6) * TAU, rad = (14 + 10 * s.energy) * fitScale;
        const px = hx + Math.cos(ang) * rad, py = hy + Math.sin(ang * 1.4) * rad * 0.6;
        ctx.fillStyle = `rgba(${i % 2 ? th.gold : th.sage},${(0.55 + 0.35 * Math.sin(t * 4 + i)) * s.alpha})`;
        ctx.beginPath(); ctx.arc(px, py, 2.2 * s.dpr, 0, TAU); ctx.fill();
      }
      ctx.restore();
    }
    ctx.restore();
  }

  /* Exposure-sheet Acting + Idle Life Director + Conversational Emotes + Roam */
  function createActor() {
    let blinkTimer = 2.2, blinkDur = 0, winkTimer = 7.5, glitchPulse = 0;
    let roamTimer = 3.0;
    let moveKind = "idle"; // "idle" | "walk" | "hop"
    let movePhase = 0, moveDur = 0, moveFrom = null, moveTo = null;
    let stridePhase = 0, facingTarget = 1, facingCur = 1;
    let sitMode = 0, sitGoal = 0, kickPhase = 0, crouchBeat = 0, landBeat = 0;

    // Idle life micro-choreography (beyond walking)
    let idleAct = "breathe"; // "breathe" | "stretch" | "peek_l" | "peek_r" | "perch" | "curtsy" | "sway_hum" | "origami_watch" | "drowsy_yawn" | "weight_shift"
    let idleActTimer = 3.6, idleActDur = 0;

    // Event-triggered emotes ("care", "happy", "twirl", "alert", "wave", "giggle") & speaking beat cycle
    let emoteName = "", emoteTimer = 0, emoteDur = 0;
    let speakBeat = "open", speakBeatTimer = 0, twirlAngle = 0;

    const pose = {
      head: 0, hair: 0, mane: 0, coatSway: 0,
      armL: 0, armR: 0, sit: 0, bend: 0,
      kickL: 0, kickR: 0, walkL: 0, walkR: 0, kneeL: 0, kneeR: 0,
      bob: 0, sx: 1, sy: 1, tilt: 0, smear: [0, 0],
      glitch: 0, split: 0, echo: 0, mouthOpen: 0, blink: 0, blush: 0, emotePop: 0
    };

    function triggerGlitch(amount) { glitchPulse = Math.max(glitchPulse, amount || 0.35); }
    function triggerEmote(name, duration) {
      emoteName = name || "happy";
      emoteDur = duration || (emoteName === "care" ? 4.2 : emoteName === "twirl" ? 0.65 : 2.2);
      emoteTimer = emoteDur;
      if (emoteName === "twirl") twirlAngle = 0.001;
      if (emoteName === "happy" || emoteName === "wave") landBeat = 0.25;
    }
    function isMoving() { return moveKind !== "idle"; }

    function startRoam(sc, winPos) {
      const padX = 28;
      const minX = sc.wx + padX, maxX = Math.max(minX + 40, sc.wx + sc.ww - winPos.w - padX);
      const floorY = sc.wy + sc.wh - winPos.h - 4;
      const doHop = Math.random() < 0.28;
      let nx = Math.round(minX + Math.random() * (maxX - minX));
      if (Math.abs(nx - winPos.x) < 110) {
        nx = winPos.x > (minX + maxX) * 0.5 ? Math.round(minX + 30) : Math.round(maxX - 30);
      }
      const perchY = Math.random() < 0.30 ? Math.max(sc.wy + 20, floorY - Math.round(50 + Math.random() * 130)) : floorY;
      moveFrom = { x: winPos.x, y: winPos.y };
      moveTo = { x: nx, y: doHop ? perchY : floorY };
      const dx = moveTo.x - moveFrom.x;
      const dist = Math.hypot(dx, moveTo.y - moveFrom.y);
      if (dist < 40) return;

      facingTarget = dx > 12 ? -1 : 1;
      movePhase = 0;
      sitGoal = 0;
      idleAct = "breathe";
      if (doHop || Math.abs(moveTo.y - moveFrom.y) > 45) {
        moveKind = "hop";
        moveDur = clamp(dist / 360, 0.72, 1.35);
      } else {
        moveKind = "walk";
        moveDur = clamp(dist / 98, 1.1, 4.6);
      }
    }

    function step(dt, t, opts) {
      const o = Object.assign({
        mode: "rest", energy: 0, lookX: 0, lookY: 0, roam: false,
        canRoam: false, hovered: false, dragging: false, busy: false, typing: false,
        screen: null, winPos: null, onMove: null
      }, opts || {});

      // Blinking
      blinkTimer -= dt;
      if (blinkTimer <= 0) { blinkDur = 0.16; blinkTimer = 2.2 + Math.random() * 3.6; }
      if (blinkDur > 0) blinkDur = Math.max(0, blinkDur - dt);

      // Emote timers & conversational speaking beat cycling
      if (emoteTimer > 0) {
        emoteTimer = Math.max(0, emoteTimer - dt);
        if (emoteTimer === 0) emoteName = "";
      }
      if (twirlAngle > 0) {
        twirlAngle += dt * 11.5;
        if (twirlAngle >= TAU) twirlAngle = 0;
      }

      if (o.mode === "speaking") {
        speakBeatTimer -= dt;
        if (speakBeatTimer <= 0) {
          speakBeatTimer = 1.05 + Math.random() * 1.45;
          const beats = ["open", "nod", "tease", "happy", "curious", "lean", "emphasize", "warm"];
          speakBeat = beats[Math.floor(Math.random() * beats.length)];
        }
      } else {
        speakBeatTimer = 0;
      }

      // Expressive face resolution (event emote > mode/speak beat > natural blink/wink)
      winkTimer -= dt;
      let expr = "calm";
      let tBlush = 0, tEmotePop = 0;

      if (o.mode === "sleep") {
        pose.blink = lerp(pose.blink, 1.0, Math.min(1, dt * 8));
      } else if (emoteName === "care") {
        expr = "care"; tBlush = 0.85; tEmotePop = Math.sin((emoteTimer / emoteDur) * Math.PI);
        pose.blink = 0;
      } else if (emoteName === "happy" || emoteName === "twirl" || emoteName === "wave" || emoteName === "giggle") {
        expr = "happy"; tBlush = emoteName === "giggle" ? 0.92 : 0.7; tEmotePop = Math.sin((emoteTimer / emoteDur) * Math.PI);
        pose.blink = 0;
      } else if (emoteName === "alert") {
        expr = "alert"; tEmotePop = Math.sin((emoteTimer / emoteDur) * Math.PI);
        pose.blink = 0;
      } else if (o.mode === "speaking") {
        if (o.energy > 0.72 || speakBeat === "happy" || speakBeat === "emphasize") { expr = "happy"; tBlush = 0.45; }
        else if (speakBeat === "warm") { expr = "care"; tBlush = 0.55; }
        else if (speakBeat === "tease") { expr = "tease"; tBlush = 0.35; }
        else if (speakBeat === "curious") { expr = "curious"; }
        pose.blink = lerp(pose.blink, blinkDur > 0 ? Math.sin((blinkDur / 0.16) * Math.PI) : 0, Math.min(1, dt * 22));
      } else if (o.mode === "thinking" || o.typing) {
        expr = "curious";
        pose.blink = lerp(pose.blink, blinkDur > 0 ? Math.sin((blinkDur / 0.16) * Math.PI) : 0, Math.min(1, dt * 22));
      } else if (idleAct === "stretch" || idleAct === "sway_hum") {
        expr = idleAct === "stretch" ? "happy" : "tease"; tBlush = 0.35;
      } else if (idleAct === "origami_watch") {
        expr = "curious";
        pose.blink = lerp(pose.blink, blinkDur > 0 ? Math.sin((blinkDur / 0.16) * Math.PI) : 0, Math.min(1, dt * 22));
      } else if (idleAct === "drowsy_yawn") {
        pose.blink = lerp(pose.blink, 0.92, Math.min(1, dt * 7));
      } else if (winkTimer <= 0 && o.mode === "rest" && !o.hovered && moveKind === "idle") {
        if (winkTimer > -0.9) { expr = "smug"; pose.blink = 1.0; }
        else { winkTimer = 9 + Math.random() * 13; pose.blink = 0; }
      } else {
        const bWave = blinkDur > 0 ? Math.sin((blinkDur / 0.16) * Math.PI) : 0;
        pose.blink = lerp(pose.blink, bWave, Math.min(1, dt * 22));
      }

      // Idle life director (keeps her alive between screen walks!)
      if (moveKind === "idle" && o.mode === "rest" && !o.hovered && !o.dragging && !o.typing && !emoteName) {
        idleActTimer -= dt;
        if (idleActTimer <= 0) {
          if (idleAct !== "breathe") {
            idleAct = "breathe";
            sitGoal = 0;
            idleActTimer = 2.8 + Math.random() * 4.0;
          } else {
            const acts = ["stretch", "peek_l", "peek_r", "perch", "curtsy", "sway_hum", "origami_watch", "drowsy_yawn", "weight_shift"];
            idleAct = acts[Math.floor(Math.random() * acts.length)];
            idleActDur = idleAct === "perch" ? 5.5 + Math.random() * 3.5 : idleAct === "sway_hum" ? 3.8 + Math.random() * 2.2 : 2.0 + Math.random() * 1.5;
            idleActTimer = idleActDur;
            sitGoal = idleAct === "perch" ? 1 : 0;
          }
        }
      } else if (o.mode !== "rest" || o.hovered || o.typing) {
        idleAct = "breathe";
        if (o.mode !== "rest") sitGoal = 0;
      }

      // Locomotion & Desktop Roam
      let moveVx = 0;
      if (o.canRoam && o.roam && o.screen && o.winPos && o.onMove && !o.dragging && !o.busy && (o.mode === "rest" || o.mode === "happy")) {
        if (o.hovered && moveKind === "walk") {
          moveKind = "idle";
          facingTarget = 1;
          roamTimer = 4.5;
        } else if (moveKind !== "idle" && moveFrom && moveTo) {
          movePhase += dt / moveDur;
          const p = clamp(movePhase, 0, 1);
          if (moveKind === "walk") {
            const ramp = p < 0.1 ? (p / 0.1) : p > 0.9 ? ((1 - p) / 0.1) : 1.0;
            const posX = lerp(moveFrom.x, moveTo.x, p);
            const posY = lerp(moveFrom.y, moveTo.y, p);
            moveVx = ((moveTo.x - moveFrom.x) / moveDur) * ramp;
            o.onMove(Math.round(posX), Math.round(posY));
            stridePhase += dt * (7.2 * (0.45 + 0.55 * ramp));
          } else if (moveKind === "hop") {
            if (p < 0.16) crouchBeat = p / 0.16;
            else if (p < 0.84) {
              crouchBeat = 0;
              const fp = (p - 0.16) / 0.68;
              const ease = fp < 0.5 ? 2 * fp * fp : 1 - Math.pow(-2 * fp + 2, 2) / 2;
              const arcY = Math.sin(fp * Math.PI) * -46;
              moveVx = (moveTo.x - moveFrom.x) / (moveDur * 0.68);
              o.onMove(Math.round(lerp(moveFrom.x, moveTo.x, ease)), Math.round(lerp(moveFrom.y, moveTo.y, ease) + arcY));
              if (Math.abs(moveTo.x - moveFrom.x) > 350) glitchPulse = Math.max(glitchPulse, Math.sin(fp * Math.PI) * 0.42);
            } else {
              landBeat = 1 - (p - 0.84) / 0.16;
              o.onMove(Math.round(moveTo.x), Math.round(moveTo.y));
            }
          }
          if (p >= 1) {
            moveKind = "idle";
            crouchBeat = 0;
            sitGoal = Math.random() < 0.35 ? 1 : 0;
            idleAct = sitGoal ? "perch" : "breathe";
            idleActTimer = 5.5;
            facingTarget = 1;
            roamTimer = 6.5 + Math.random() * 8.5;
          }
        } else if (!o.hovered) {
          roamTimer -= dt;
          if (roamTimer <= 0) {
            roamTimer = 7.0 + Math.random() * 8.0;
            startRoam(o.screen, o.winPos);
          }
        }
      } else {
        moveKind = "idle";
        facingTarget = 1;
        crouchBeat = 0;
      }

      if (glitchPulse > 0) glitchPulse = Math.max(0, glitchPulse - dt * 1.9);
      if (landBeat > 0) landBeat = Math.max(0, landBeat - dt * 4.5);

      facingCur = lerp(facingCur, facingTarget, Math.min(1, dt * 12));
      const twirlCos = twirlAngle > 0 ? Math.cos(twirlAngle) : 1.0;
      const sxSign = (Math.abs(facingCur) < 0.08 ? 0.08 * Math.sign(facingTarget) : facingCur) * (Math.abs(twirlCos) < 0.12 ? 0.12 * (twirlCos >= 0 ? 1 : -1) : twirlCos);

      // Pose targets (living breath chest micro-scale + fluid drift)
      const breath = Math.sin(t * 1.45);
      let tHead = o.lookX * 0.08 + Math.sin(t * 0.7) * 0.025;
      let tHair = Math.sin(t * 1.35) * 3.8 + Math.cos(t * 0.65) * 1.2;
      let tMane = Math.max(0, Math.sin(t * 0.55) * 0.22);
      let tCoat = Math.sin(t * 1.05) * 2.8;
      let tArmL = Math.sin(t * 1.1) * 0.045;
      let tArmR = Math.cos(t * 0.9) * 0.035;
      let tBend = Math.sin(t * 0.8) * 0.026;
      let tBob = Math.sin(t * 1.7) * 2.4;
      let tWalkL = 0, tWalkR = 0, tKneeL = 0, tKneeR = 0;
      let tScaleY = 1.0 + breath * 0.006, tScaleX = 1.0 - breath * 0.004, tTilt = 0;
      let tSmearX = 0, tSmearY = 0;
      let tEcho = 0, tMouth = 0;

      if (moveKind === "walk") {
        const vxN = clamp(Math.abs(moveVx) / 100, 0, 1.2);
        const s = Math.sin(stridePhase), c = Math.cos(stridePhase);
        tWalkL = s * 0.145 * vxN;
        tWalkR = -s * 0.145 * vxN;
        tKneeL = Math.max(0, c) * 0.24 * vxN;
        tKneeR = Math.max(0, -c) * 0.24 * vxN;
        tArmL = -s * 0.17 * vxN;
        tArmR = s * 0.17 * vxN;
        tBob = -Math.abs(s) * 5.8 * vxN;
        tBend = 0.035 * vxN + c * 0.022;
        tTilt = 1.8 * vxN;
        tHair = 6.2 * vxN + Math.sin(stridePhase * 2.0) * 2.2;
        tCoat = 8.5 * vxN + c * 4.0;
        tMane = 0.35 * vxN;
        tHead = 0.04 * vxN + Math.sin(stridePhase) * 0.02;
        tSmearX = -vxN * 4.5;
      } else if (moveKind === "hop") {
        if (crouchBeat > 0) {
          tScaleY = 1.0 - crouchBeat * 0.10; tScaleX = 1.0 + crouchBeat * 0.07;
          tBob = crouchBeat * 7.5; tKneeL = crouchBeat * 0.22; tKneeR = crouchBeat * 0.22;
          tArmL = -crouchBeat * 0.18; tArmR = -crouchBeat * 0.14;
        } else {
          tArmL = 0.32; tArmR = 0.24; tWalkL = 0.11; tWalkR = -0.09; tKneeL = 0.28; tKneeR = 0.16;
          tHair = 9.0; tCoat = 12.0; tMane = 0.65; tScaleY = 1.04; tScaleX = 0.96; tSmearX = -6.5; tSmearY = 2.0;
        }
      } else if (o.mode === "rest") {
        if (idleAct === "stretch") {
          tScaleY = 1.036; tScaleX = 0.975; tBob = -5.5; tHead = -0.08; tBend = -0.045;
          tArmL = 0.26; tArmR = 0.22; tMane = 0.32;
        } else if (idleAct === "peek_l") {
          tTilt = -3.4; tBend = -0.055; tHead = 0.10; tHair = -5.0; tCoat = -4.0;
        } else if (idleAct === "peek_r") {
          tTilt = 3.4; tBend = 0.055; tHead = -0.10; tHair = 5.0; tCoat = 4.0;
        } else if (idleAct === "curtsy") {
          tScaleY = 0.945; tScaleX = 1.04; tBob = 6.0; tHead = 0.08; tArmL = 0.16; tArmR = -0.12;
        } else if (idleAct === "sway_hum") {
          const sw = Math.sin(t * 2.3);
          tTilt = sw * 2.6; tBend = sw * 0.042; tHead = -sw * 0.07;
          tHair = sw * 6.5; tCoat = sw * 6.0; tBob = -Math.abs(sw) * 3.2;
        } else if (idleAct === "origami_watch") {
          tHead = -0.11 + Math.sin(t * 1.6) * 0.03; tTilt = -2.0; tBend = -0.03; tHair = -3.2;
        } else if (idleAct === "drowsy_yawn") {
          const yp = idleActDur > 0 ? Math.sin((idleActTimer / idleActDur) * Math.PI) : 0;
          tHead = 0.07 * yp; tScaleY = 1.0 + yp * 0.022; tBob = -yp * 2.5; tMouth = yp * 0.34;
        } else if (idleAct === "weight_shift") {
          tTilt = 2.2; tBend = -0.04; tHead = 0.05; tCoat = 4.5; tHair = 3.8;
        }
      }

      if (emoteName === "care") {
        tHead = -0.09 + Math.sin(t * 2.1) * 0.025;
        tTilt = -2.2;
        tBob = -Math.abs(Math.sin(t * 2.8)) * 3.5;
        tArmL = 0.22 + Math.sin(t * 4.5) * 0.08;
      } else if (emoteName === "wave") {
        tHead = -0.08 + Math.sin(t * 4.5) * 0.04;
        tTilt = -2.4 + Math.sin(t * 4.5) * 1.2;
        tBob = -Math.abs(Math.sin(t * 5.2)) * 5.0;
        tArmL = 0.28 + Math.sin(t * 8.0) * 0.14;
      } else if (emoteName === "giggle") {
        tHead = 0.08 * Math.sin(t * 7.0);
        tTilt = Math.sin(t * 6.0) * 2.8;
        tBob = -Math.abs(Math.sin(t * 7.5)) * 4.2;
      } else if (twirlAngle > 0) {
        tMane = 0.68; tHair = 9.0; tArmL = 0.32; tArmR = 0.28; tBob = -7.0;
      }

      if (landBeat > 0) { tScaleY -= landBeat * 0.08; tScaleX += landBeat * 0.06; tBob += landBeat * 5.0; }

      if (o.mode === "listening") {
        tHead = -0.075 + o.lookX * 0.12; tTilt = -1.8; tArmL = 0.16 + Math.sin(t * 2.2) * 0.04; tMane = 0.22; sitGoal = 0;
      } else if (o.mode === "thinking") {
        tHead = 0.065 + Math.sin(t * 1.2) * 0.035; tTilt = 1.6;
        tArmL = 0.28 + Math.sin(t * 2.6) * 0.06; tArmR = -0.06;
        tHair = Math.sin(t * 2.6) * 7.2; tMane = 0.45 + 0.2 * Math.sin(t * 2.0);
        tEcho = 4.2 * (0.5 + 0.5 * Math.sin(t * 3.8));
      } else if (o.mode === "speaking") {
        const e = clamp(o.energy, 0, 1);
        tMouth = clamp(e * 1.15 + 0.12 * Math.abs(Math.sin(t * 14.5)), 0.08, 1);
        const beatTilt = speakBeat === "nod" ? Math.sin(t * 5.8) * 0.055 : speakBeat === "emphasize" ? Math.sin(t * 7.2) * 0.045 : speakBeat === "curious" ? -0.095 : speakBeat === "warm" ? -0.07 : speakBeat === "lean" ? 0.065 : 0;
        tHead = beatTilt + Math.sin(t * 2.4) * (0.04 + e * 0.05) + o.lookX * 0.06;
        tTilt = speakBeat === "lean" ? 2.4 : speakBeat === "curious" || speakBeat === "warm" ? -2.0 : Math.sin(t * 1.8) * 1.4;
        tArmL = (speakBeat === "open" || speakBeat === "happy" || speakBeat === "emphasize" ? 0.24 : 0.12) + Math.sin(t * 3.6) * (0.08 + e * 0.16);
        tArmR = 0.06 + Math.cos(t * 2.8) * (0.05 + e * 0.08);
        tHair = Math.sin(t * 2.1) * (4.5 + e * 4.8);
        tMane = 0.30 + e * 0.38;
        tBob = Math.sin(t * 3.4) * (2.6 + e * 3.4) - (speakBeat === "emphasize" ? e * 4.5 : 0);
        sitGoal = 0;
      } else if (o.mode === "sleep") {
        tHead = 0.09; tTilt = 2.0; tHair = Math.sin(t * 0.7) * 1.8; tBob = Math.sin(t * 1.0) * 1.6; tMane = 0; sitGoal = 0;
      } else if (o.typing && moveKind === "idle") {
        tHead = -0.085 + Math.sin(t * 1.4) * 0.025; tTilt = -2.1; tBend = -0.032; tBob = -2.2 + Math.sin(t * 2.4) * 1.2; sitGoal = 0;
      } else if (o.hovered && moveKind === "idle") {
        tHead = -0.05 + o.lookX * 0.09; tArmL = 0.11; tBob += Math.sin(t * 4.2) * 1.5;
      }

      sitMode = lerp(sitMode, sitGoal, Math.min(1, dt * 4.5));
      if (sitMode > 0.35) {
        kickPhase += dt * 3.2;
        pose.kickL = Math.max(0, Math.sin(kickPhase)) * 0.26 * sitMode;
        pose.kickR = Math.max(0, -Math.sin(kickPhase)) * 0.26 * sitMode;
      } else {
        pose.kickL = lerp(pose.kickL, 0, Math.min(1, dt * 8));
        pose.kickR = lerp(pose.kickR, 0, Math.min(1, dt * 8));
      }

      const sm = Math.min(1, dt * 13);
      pose.head = lerp(pose.head, tHead, sm);
      pose.hair = lerp(pose.hair, tHair, sm);
      pose.mane = lerp(pose.mane, tMane, sm);
      pose.coatSway = lerp(pose.coatSway, tCoat, sm);
      pose.armL = lerp(pose.armL, tArmL, sm);
      pose.armR = lerp(pose.armR, tArmR, sm);
      pose.sit = sitMode;
      pose.bend = lerp(pose.bend, tBend, sm);
      pose.walkL = lerp(pose.walkL, tWalkL, sm);
      pose.walkR = lerp(pose.walkR, tWalkR, sm);
      pose.kneeL = lerp(pose.kneeL, tKneeL, sm);
      pose.kneeR = lerp(pose.kneeR, tKneeR, sm);
      pose.bob = lerp(pose.bob, tBob, sm);
      pose.sy = lerp(pose.sy, tScaleY, Math.min(1, dt * 16));
      pose.sx = sxSign * lerp(Math.abs(pose.sx), tScaleX, Math.min(1, dt * 16));
      pose.tilt = lerp(pose.tilt, tTilt, sm);
      pose.smear = [lerp(pose.smear[0], tSmearX, sm), lerp(pose.smear[1], tSmearY, sm)];
      pose.glitch = glitchPulse;
      pose.split = glitchPulse * 7.5;
      pose.echo = lerp(pose.echo, tEcho, sm);
      pose.mouthOpen = lerp(pose.mouthOpen, tMouth, Math.min(1, dt * 24));
      pose.blush = lerp(pose.blush, tBlush, Math.min(1, dt * 10));
      pose.emotePop = lerp(pose.emotePop, tEmotePop, Math.min(1, dt * 12));

      return {
        head: pose.head, hair: pose.hair, mane: pose.mane, coatSway: pose.coatSway,
        armL: pose.armL, armR: pose.armR, longL: 1, longR: 1,
        sit: pose.sit, bend: pose.bend, kickL: pose.kickL, kickR: pose.kickR,
        walkL: pose.walkL, walkR: pose.walkR, kneeL: pose.kneeL, kneeR: pose.kneeR,
        bob: pose.bob, sx: pose.sx, sy: pose.sy, tilt: pose.tilt, smear: pose.smear,
        blink: pose.blink, mouthOpen: pose.mouthOpen, expr, blush: pose.blush, emotePop: pose.emotePop,
        lookX: o.lookX, lookY: o.lookY,
        echo: pose.echo > 0.3 ? [pose.echo, 0] : [0, 0],
        glitch: pose.glitch, glitchSeed: 1 + ((t * 17) % 97), split: pose.split,
      };
    }

    return { step, triggerGlitch, triggerEmote, isMoving };
  }

  window.AtelierGirl = { render, createActor, OUTFITS, getOutfit, normOutfit };
})();
