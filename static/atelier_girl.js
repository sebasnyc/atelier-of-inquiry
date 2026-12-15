/* A.T.E.L.I.E.R. Archivist Companion Renderer (v1.6.4)
   Live2D-class WebGL skeletal cutout rig — Starry Nocturne couture default + 7 wardrobe outfits
   (nocturne · kimono · cafe · waistcoat · koi · trench · lounge · solarcore).
   Features:
   - GLSL 3D-feel head parallax turn/nod, decoupled breathing chest lift, shoulder shrug & twist,
     traveling cloth breeze wave, spring-damped secondary hair & skirt physics.
   - 12 expressive anime faces (calm · happy · care · tease · smug · curious · alert · shy ·
     pout · sleepy · focused · delighted), natural micro-saccades, double-blinks, and
     frequency-band vowel lip-sync.
   - 30+ lifelike animations: 16 idle life cycles (including floating teacup, reading grimoire,
     origami familiar swoop, constellation stargazing, humming sway with musical notes, perched
     kicks, curtsy, studio breeze, drowsy yawn, smug glance, playful pout), 5 locomotion moves
     (walk, crouch-leap hop, tiptoe prowl, celebratory twirl, startled hop), 8 speaking acting beats,
     head-pat petting reaction, typing watch, wake wave, and caring wellness check-in sparkles. */
(function () {
  const TAU = Math.PI * 2;
  const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);
  const lerp = (a, b, k) => a + (b - a) * k;

  // Classic locked v1.5.0 head/face offsets for wardrobe variants
  const FACE_OFF_V15 = {
    eyeL: [-12, -34], eyeR: [18, -35], browL: [-12, -45], browR: [18, -46],
    cheekL: [-20, -24], cheekR: [24, -25], mouth: [3, -14], skin: "#fce0cd",
  };
  // Precision-calibrated offsets for the Nano Banana polished Starry Nocturne couture master
  const FACE_OFF_NOCTURNE = {
    eyeL: [-14.5, -40], eyeR: [14.5, -40], browL: [-14.5, -50], browR: [14.5, -50],
    cheekL: [-20, -29], cheekR: [20, -29], mouth: [0, -19], skin: "#fff2e5",
  };

  const OUTFITS = {
    nocturne: {
      label: "starry nocturne",
      src: "/art/atelier_girl_nocturne.png",
      width: 400, height: 600, pad: 80,
      axis: 200, neck: [200, 124], face: [200, 91], shL: [162, 152], shR: [238, 152],
      hipY: 244, sitHip: 345, kneeY: 438, legSplitX: 200, kneeLx: 180, kneeRx: 220, legMinY: 354, legSpanX: 60.0,
      armEnable: 0, armLRect: [195, 315, 142, 240, -0.18, 132], armRRect: [195, 325, 256, 240, 0.45, 276],
      armDirL: [-0.36, 0.93], armDirR: [0.55, 0.83],
      faceOff: FACE_OFF_NOCTURNE,
    },
    kimono: {
      label: "lunar kimono",
      src: "/art/atelier_girl.png",
      width: 400, height: 600, pad: 80,
      axis: 201, neck: [201, 128], face: [201, 95], shL: [164, 152], shR: [236, 154],
      hipY: 256, sitHip: 324, kneeY: 422, legSplitX: 196, kneeLx: 176, kneeRx: 215, legMinY: 356, legSpanX: 40.0,
      armEnable: 0, armLRect: [150, 300, 140, 210, -0.2, 130], armRRect: [150, 320, 250, 220, 0.2, 265],
      armDirL: [-0.68, 0.73], armDirR: [0.30, 0.954],
      faceOff: FACE_OFF_V15,
    },
    cafe: {
      label: "cafe knit",
      src: "/art/atelier_girl_cafe.png",
      width: 400, height: 600, pad: 80,
      axis: 208, neck: [208, 141], face: [208, 108], shL: [162, 172], shR: [246, 178],
      hipY: 266, sitHip: 338, kneeY: 432, legSplitX: 205, kneeLx: 185, kneeRx: 222, legMinY: 368, legSpanX: 85.0,
      armEnable: 0, armLRect: [155, 290, 145, 220, -0.1, 145], armRRect: [155, 290, 265, 220, 0.1, 265],
      armDirL: [-0.45, 0.89], armDirR: [0.45, 0.89],
      faceOff: FACE_OFF_V15,
    },
    waistcoat: {
      label: "waistcoat",
      src: "/art/atelier_girl_scholar.png",
      width: 400, height: 600, pad: 80,
      axis: 200, neck: [200, 134], face: [200, 101], shL: [160, 152], shR: [239, 152],
      hipY: 242, sitHip: 332, kneeY: 414, legSplitX: 200, kneeLx: 162, kneeRx: 236, legMinY: 332, legSpanX: 100.0,
      armEnable: 1, armLRect: [155, 255, 140, 200, -0.10, 134], armRRect: [148, 325, 252, 215, 0.72, 294],
      armDirL: [-0.30, 0.954], armDirR: [0.76, 0.65],
      faceOff: FACE_OFF_V15,
    },
    koi: {
      label: "koi hakama",
      src: "/art/atelier_girl_koi.png",
      width: 400, height: 600, pad: 80,
      axis: 200, neck: [200, 129], face: [200, 96], shL: [158, 152], shR: [242, 152],
      hipY: 248, sitHip: 326, kneeY: 424, legSplitX: 200, kneeLx: 178, kneeRx: 222, legMinY: 356, legSpanX: 46.0,
      armEnable: 0, armLRect: [155, 300, 136, 220, -0.15, 128], armRRect: [155, 300, 264, 220, 0.15, 272],
      armDirL: [-0.35, 0.93], armDirR: [0.35, 0.93],
      faceOff: FACE_OFF_V15,
    },
    trench: {
      label: "archivist trench",
      src: "/art/atelier_girl_trench.png",
      width: 400, height: 600, pad: 80,
      axis: 200, neck: [200, 129], face: [200, 96], shL: [160, 150], shR: [242, 150],
      hipY: 248, sitHip: 326, kneeY: 428, legSplitX: 200, kneeLx: 178, kneeRx: 222, legMinY: 372, legSpanX: 46.0,
      armEnable: 1, armLRect: [160, 310, 134, 220, -0.12, 126], armRRect: [195, 330, 260, 245, 0.42, 278],
      armDirL: [-0.28, 0.96], armDirR: [0.46, 0.88],
      faceOff: FACE_OFF_V15,
    },
    lounge: {
      label: "silk robe",
      src: "/art/atelier_girl_lounge.png",
      width: 400, height: 600, pad: 80,
      axis: 200, neck: [200, 129], face: [200, 96], shL: [156, 152], shR: [244, 152],
      hipY: 248, sitHip: 326, kneeY: 424, legSplitX: 200, kneeLx: 178, kneeRx: 222, legMinY: 348, legSpanX: 52.0,
      armEnable: 0, armLRect: [155, 310, 134, 220, -0.15, 125], armRRect: [155, 310, 266, 220, 0.15, 275],
      armDirL: [-0.35, 0.93], armDirR: [0.35, 0.93],
      faceOff: FACE_OFF_V15,
    },
    solarcore: {
      label: "solarcore coat",
      src: "/art/atelier_girl_solarcore.png",
      width: 400, height: 600, pad: 80,
      axis: 200, neck: [200, 130], face: [200, 97], shL: [162, 150], shR: [238, 150],
      hipY: 248, sitHip: 324, kneeY: 422, legSplitX: 200, kneeLx: 178, kneeRx: 222, legMinY: 345, legSpanX: 46.0,
      armEnable: 0, armLRect: [155, 310, 138, 220, -0.15, 128], armRRect: [155, 310, 262, 220, 0.15, 272],
      armDirL: [-0.35, 0.93], armDirR: [0.35, 0.93],
      faceOff: FACE_OFF_V15,
    },
  };

  const ALIASES = { haori: "kimono", scholar: "waistcoat" };
  function normOutfit(name) {
    const k = ALIASES[name] || name;
    return OUTFITS[k] ? k : "nocturne";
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
uniform float uHeadTurn, uHeadNod, uBreath, uShrug, uBreeze, uTime;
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

  h.y = mix(h.y, min(1.0, h.y * 1.13 + 0.03), isViolet * uGrade);
  h.z = mix(h.z, min(1.0, h.z * 1.12 + 0.02), isViolet * uGrade);
  c.rgb = hsv2rgb(h);

  if (cosmosMask > 0.15 && uSparkle > 0.0) {
    vec2 cell = floor(s / max(0.8, uPx * 1.35));
    float star = step(0.984, hash(cell + 7.1)) * 0.80;
    float tw = step(0.995, hash(cell + uSeed * 1.73));
    c.rgb = mix(c.rgb, uAccent, clamp((star + tw) * cosmosMask * uSparkle, 0.0, 0.92));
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
  // Decoupled Live2D chest breathing lift & subtle shoulder shrug
  vec2 chestC = vec2(uAxis, uNeck.y + 44.0);
  float chestW = smoothstep(82.0, 12.0, length((q - chestC) * vec2(0.85, 1.0)));
  if (abs(uBreath) > 0.0005) {
    q.y += uBreath * 2.4 * chestW;
    q.x = uAxis + (q.x - uAxis) / (1.0 + uBreath * 0.016 * chestW);
  }
  if (abs(uShrug) > 0.0005) {
    float shW = smoothstep(195.0, 138.0, q.y) * smoothstep(22.0, 56.0, abs(q.x - uAxis));
    q.y += uShrug * 5.2 * shW;
  }
  if (abs(uBend) > 0.0005) {
    q = rot(q, vec2(uAxis, uHipY), -uBend * smoothstep(uHipY - 18.0, uHipY + 14.0, q.y));
  }
  if (abs(uCoatSway) > 0.001 && q.y > uHipY + 8.0) {
    float cw = smoothstep(uHipY + 8.0, uKneeY + 42.0, q.y);
    q.x -= uCoatSway * cw;
  }
  if (uBreeze > 0.001 && q.y > uNeck.y + 18.0 && q.y < uKneeY + 10.0) {
    float hemW = smoothstep(uNeck.y + 18.0, uSitHip, q.y) * smoothstep(20.0, 62.0, abs(q.x - uAxis));
    q.x -= uBreeze * hemW * (3.2 + 2.4 * sin(q.y * 0.065 - uTime * 5.2));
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
  float headMask = smoothstep(144.0, 118.0, q.y);
  float tips = smoothstep(24.0, 42.0, abs(q.x - uAxis)) * smoothstep(178.0, 136.0, q.y);
  q = rot(q, uNeck, -uHead * max(headMask, tips));

  // Live2D-style 3D head parallax (face shifts softly vs back hair!)
  if (abs(uHeadTurn) > 0.001 || abs(uHeadNod) > 0.001) {
    float faceCore = smoothstep(42.0, 12.0, length(q - uFace)) * headMask;
    float hairOuter = smoothstep(20.0, 48.0, length(q - uFace)) * headMask;
    q.x -= uHeadTurn * (faceCore * 3.8 - hairOuter * 1.4);
    q.y -= uHeadNod * (faceCore * 3.2 - hairOuter * 0.9);
  }

  if (uMane != 0.0) {
    vec2 maneC = vec2(uFace.x, uFace.y - 20.0);
    vec2 d = q - maneC;
    float spikes = 0.65 + 0.7 * vnoise(vec2(atan(d.y, d.x) * 3.0, 3.0));
    float w = smoothstep(172.0, 46.0, q.y) * smoothstep(22.0, 42.0, distance(q, uFace));
    q = maneC + d / (1.0 + uMane * w * 0.24 * spikes);
  }

  float hw = smoothstep(162.0, 14.0, q.y) * smoothstep(22.0, 39.0, distance(q, uFace));
  float breezeHair = uBreeze * 5.2 * (0.6 + 0.4 * sin(q.y * 0.08 - uTime * 6.4));
  q.x -= (uHair + breezeHair) * hw * (0.65 + 0.35 * sin(q.y * 0.048));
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
    "uHeadTurn", "uHeadNod", "uBreath", "uShrug", "uBreeze", "uTime",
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
      gold: "238,208,148", sage: "139,201,176", rose: "228,145,172",
      paper: "#f1e8f7", paperEdge: "#8d6fc4", craneA: "#a987e8", craneB: "#6e4da8",
      cupBody: "#271b3e", cupRim: "#eed094", bookCover: "#3b2761", iv: false
    },
    ivory: {
      rim: [0.43, 0.29, 0.64], accent: [0.96, 0.88, 0.72], glow: "109,74,163",
      gold: "162,116,42", sage: "37,111,88", rose: "165,68,98",
      paper: "#fbf6ec", paperEdge: "#7a5ea8", craneA: "#8a68cc", craneB: "#543a86",
      cupBody: "#f7efe0", cupRim: "#a2742a", bookCover: "#5b418c", iv: true
    },
    solarcore: {
      rim: [0.35, 0.86, 0.96], accent: [1.0, 0.82, 0.45], glow: "110,232,255",
      gold: "255,190,82", sage: "120,236,255", rose: "255,152,64",
      paper: "#eef9ff", paperEdge: "#44bcd8", craneA: "#68d8f5", craneB: "#3a78b8",
      cupBody: "#162d42", cupRim: "#ffbe52", bookCover: "#1e4466", iv: false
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

  /* ---------- Interactive 2D Studio Props & Micro-Scenes ---------- */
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
    ctx.stroke();
    ctx.restore();
  }

  function drawTeacup(ctx, x, y, sc, t, th, alpha) {
    if (alpha <= 0.03) return;
    ctx.save();
    ctx.translate(x, y + Math.sin(t * 2.1) * 3.5 * sc);
    ctx.rotate(-0.08 + Math.sin(t * 1.3) * 0.05);
    ctx.scale(sc, sc);
    ctx.globalAlpha = alpha;
    ctx.shadowColor = `rgba(${th.gold},0.45)`; ctx.shadowBlur = 8 * sc;
    // Saucer
    ctx.fillStyle = th.cupBody; ctx.strokeStyle = th.cupRim; ctx.lineWidth = 1.1;
    ctx.beginPath(); ctx.ellipse(0, 8, 15, 4.2, 0, 0, TAU); ctx.fill(); ctx.stroke();
    // Cup bowl
    ctx.beginPath();
    ctx.moveTo(-10, -5); ctx.quadraticCurveTo(-10, 7, 0, 7.5);
    ctx.quadraticCurveTo(10, 7, 10, -5); ctx.closePath();
    ctx.fill(); ctx.stroke();
    // Handle
    ctx.beginPath(); ctx.arc(10.5, 0.5, 4.2, -1.2, 1.3); ctx.stroke();
    // Tea surface & gold rim
    ctx.fillStyle = "#c98b52";
    ctx.beginPath(); ctx.ellipse(0, -5, 10, 3.0, 0, 0, TAU); ctx.fill();
    ctx.strokeStyle = th.cupRim; ctx.stroke();
    // Rising delicate steam wisps
    ctx.shadowBlur = 0;
    for (let i = 0; i < 3; i++) {
      const p = ((t * 0.65 + i * 0.33) % 1);
      const sx = (i - 1) * 4.5 + Math.sin(t * 3.0 + i * 2.1) * 2.4;
      const sy = -9 - p * 18;
      ctx.strokeStyle = `rgba(${th.gold},${(1 - p) * 0.72})`;
      ctx.lineWidth = 1.25; ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(sx, sy + 5);
      ctx.quadraticCurveTo(sx + Math.sin(t * 4 + i) * 3, sy + 2, sx - 1, sy - 3);
      ctx.stroke();
    }
    ctx.restore();
  }

  function drawFloatingBook(ctx, x, y, sc, t, th, alpha) {
    if (alpha <= 0.03) return;
    ctx.save();
    ctx.translate(x, y + Math.sin(t * 1.9) * 4.0 * sc);
    ctx.rotate(-0.14 + Math.sin(t * 1.1) * 0.05);
    ctx.scale(sc, sc);
    ctx.globalAlpha = alpha;
    ctx.shadowColor = `rgba(${th.glow},0.55)`; ctx.shadowBlur = 10 * sc;
    // Open leather cover
    ctx.fillStyle = th.bookCover; ctx.strokeStyle = th.cupRim; ctx.lineWidth = 1.0;
    ctx.beginPath();
    ctx.moveTo(-18, -6); ctx.quadraticCurveTo(-9, -10, 0, -5);
    ctx.quadraticCurveTo(9, -10, 18, -6);
    ctx.lineTo(16, 9); ctx.quadraticCurveTo(8, 5, 0, 9);
    ctx.quadraticCurveTo(-8, 5, -16, 9); ctx.closePath();
    ctx.fill(); ctx.stroke();
    // Parchment pages
    ctx.fillStyle = th.paper;
    ctx.beginPath();
    ctx.moveTo(-15.5, -5.5); ctx.quadraticCurveTo(-8, -9, 0, -4.5);
    ctx.quadraticCurveTo(8, -9, 15.5, -5.5);
    ctx.lineTo(14, 6.8); ctx.quadraticCurveTo(7, 3.8, 0, 7.2);
    ctx.quadraticCurveTo(-7, 3.8, -14, 6.8); ctx.closePath();
    ctx.fill();
    // Center spine + animated turning page flap
    const flip = Math.sin(t * 2.4);
    ctx.strokeStyle = `rgba(${th.gold},0.85)`; ctx.lineWidth = 0.85;
    ctx.beginPath(); ctx.moveTo(0, -4.5); ctx.lineTo(0, 7.2); ctx.stroke();
    if (flip > 0.15) {
      const fx = (1 - flip) * 12;
      ctx.fillStyle = `rgba(255,250,240,${0.75 * flip})`;
      ctx.beginPath();
      ctx.moveTo(0, -4.5); ctx.quadraticCurveTo(fx * 0.6, -12, fx, -6);
      ctx.lineTo(fx * 0.9, 6); ctx.lineTo(0, 7.2); ctx.closePath(); ctx.fill();
    }
    // Delicate text lines
    ctx.strokeStyle = "rgba(88,68,128,0.45)"; ctx.lineWidth = 0.7;
    ctx.beginPath();
    ctx.moveTo(-12, -2); ctx.lineTo(-3, -1.5); ctx.moveTo(-12, 1.5); ctx.lineTo(-4, 2);
    ctx.moveTo(3, -1.5); ctx.lineTo(12, -2); ctx.moveTo(4, 2); ctx.lineTo(11, 1.5);
    ctx.stroke();
    ctx.restore();
  }

  function drawConstellation(ctx, cx, cy, sc, t, th, alpha) {
    if (alpha <= 0.03) return;
    const pts = [[-42, -16], [-18, -32], [8, -24], [34, -36], [46, -12], [18, -4]];
    ctx.save();
    ctx.translate(cx, cy);
    ctx.scale(sc, sc);
    ctx.globalAlpha = alpha;
    const prog = (Math.sin(t * 0.9) * 0.5 + 0.5) * pts.length;
    ctx.strokeStyle = `rgba(${th.gold},0.55)`; ctx.lineWidth = 1.0;
    ctx.beginPath();
    for (let i = 0; i < pts.length - 1; i++) {
      const seg = clamp(prog - i, 0, 1);
      if (seg <= 0) break;
      ctx.moveTo(pts[i][0], pts[i][1]);
      ctx.lineTo(lerp(pts[i][0], pts[i + 1][0], seg), lerp(pts[i][1], pts[i + 1][1], seg));
    }
    ctx.stroke();
    for (let i = 0; i < pts.length; i++) {
      const tw = 0.65 + 0.35 * Math.sin(t * 4.2 + i * 1.4);
      drawStarburst(ctx, pts[i][0], pts[i][1], (i % 2 ? 3.2 : 4.4) * tw, `rgba(${th.gold},${0.9 * tw})`);
    }
    ctx.restore();
  }

  function drawMusicNotes(ctx, x, y, sc, t, th, alpha) {
    if (alpha <= 0.03) return;
    ctx.save();
    ctx.font = `600 ${Math.round(14 * sc)}px Georgia, serif`;
    for (let i = 0; i < 3; i++) {
      const p = (t * 0.55 + i * 0.33) % 1;
      const nx = x + (i - 1) * 16 * sc + Math.sin(t * 2.8 + i * 2) * 8 * sc;
      const ny = y - p * 38 * sc;
      ctx.globalAlpha = alpha * Math.sin(p * Math.PI);
      ctx.fillStyle = `rgb(${i % 2 ? th.gold : th.glow})`;
      ctx.fillText(i % 2 ? "♫" : "♪", nx, ny);
    }
    ctx.restore();
  }

  function drawSleepZ(ctx, x, y, sc, t, th, alpha) {
    if (alpha <= 0.03) return;
    ctx.save();
    for (let i = 0; i < 3; i++) {
      const p = (t * 0.32 + i * 0.33) % 1;
      const zx = x + p * 18 * sc + Math.sin(t * 1.4 + i) * 4 * sc;
      const zy = y - p * 44 * sc;
      const sz = Math.round((10 + p * 8) * sc);
      ctx.font = `italic 600 ${sz}px Georgia, serif`;
      ctx.globalAlpha = alpha * Math.sin(p * Math.PI) * 0.85;
      ctx.fillStyle = `rgb(${i === 1 ? th.gold : th.glow})`;
      ctx.fillText("z", zx, zy);
    }
    ctx.restore();
  }

  function drawStarburst(ctx, x, y, r, col) {
    ctx.save();
    ctx.translate(x, y);
    ctx.fillStyle = col;
    ctx.beginPath();
    for (let i = 0; i < 8; i++) {
      const a = (i / 8) * TAU, rad = i % 2 === 0 ? r : r * 0.30;
      if (i === 0) ctx.moveTo(Math.cos(a) * rad, Math.sin(a) * rad);
      else ctx.lineTo(Math.cos(a) * rad, Math.sin(a) * rad);
    }
    ctx.closePath(); ctx.fill();
    ctx.restore();
  }

  function drawTinyHeart(ctx, x, y, r, col) {
    ctx.save();
    ctx.translate(x, y);
    ctx.scale(r / 6, r / 6);
    ctx.fillStyle = col;
    ctx.beginPath();
    ctx.moveTo(0, 3.2);
    ctx.bezierCurveTo(-6, -1.5, -6, -6, -2.6, -6);
    ctx.bezierCurveTo(-0.8, -6, 0, -4.4, 0, -3.2);
    ctx.bezierCurveTo(0, -4.4, 0.8, -6, 2.6, -6);
    ctx.bezierCurveTo(6, -6, 6, -1.5, 0, 3.2);
    ctx.closePath(); ctx.fill();
    ctx.restore();
  }

  function drawWaterDrop(ctx, x, y, r, col) {
    ctx.save();
    ctx.translate(x, y);
    ctx.fillStyle = col;
    ctx.beginPath();
    ctx.moveTo(0, -r * 1.35);
    ctx.bezierCurveTo(r * 1.1, -r * 0.1, r * 1.0, r * 1.1, 0, r * 1.1);
    ctx.bezierCurveTo(-r * 1.0, r * 1.1, -r * 1.1, -r * 0.1, 0, -r * 1.35);
    ctx.closePath(); ctx.fill();
    ctx.restore();
  }

  /* ---------- 12-Expression Anime Face Overlay ---------- */
  function drawFaceOverlay(ctx, s, th, F, t) {
    const expr = s.expr || "calm";
    const skin = F.skin || "#fce0cd";
    const bl = clamp(s.blink, 0, 1);

    // 1. Dynamic rosy cheek blush + shy hatching lines
    const baseBlush =
      expr === "shy" ? 0.95 :
      expr === "delighted" ? 0.72 :
      expr === "happy" || expr === "care" ? 0.56 :
      expr === "pout" ? 0.62 :
      expr === "tease" || expr === "smug" ? 0.36 : 0;
    const blush = Math.max(s.blush || 0, baseBlush);
    if (blush > 0.04) {
      for (const [cx, cy] of [F.cheekL, F.cheekR]) {
        const rg = ctx.createRadialGradient(cx, cy, 1, cx, cy, 11.5);
        rg.addColorStop(0, `rgba(238,118,148,${0.46 * blush})`);
        rg.addColorStop(1, "rgba(238,118,148,0)");
        ctx.fillStyle = rg;
        ctx.beginPath(); ctx.ellipse(cx, cy, 11.5, 6.4, 0, 0, TAU); ctx.fill();
        if (expr === "shy" || blush > 0.78) {
          ctx.strokeStyle = `rgba(225,96,128,${0.45 * blush})`;
          ctx.lineWidth = 0.85; ctx.lineCap = "round";
          ctx.beginPath();
          for (let k = -1; k <= 1; k++) {
            ctx.moveTo(cx + k * 3.4 - 1.0, cy + 1.8);
            ctx.lineTo(cx + k * 3.4 + 1.1, cy - 1.6);
          }
          ctx.stroke();
        }
      }
    }

    // 2. Expressive eyes (12 emotions + smooth eyelid closure + micro-saccades + starlight catchlights)
    if (expr === "happy" || expr === "care") {
      for (const [ex, ey] of [F.eyeL, F.eyeR]) {
        ctx.fillStyle = skin;
        ctx.beginPath(); ctx.ellipse(ex, ey, 10.6, 6.2, 0, 0, TAU); ctx.fill();
        ctx.strokeStyle = "#181224"; ctx.lineWidth = 2.0; ctx.lineCap = "round";
        ctx.beginPath();
        if (expr === "care") {
          ctx.moveTo(ex - 8.2, ey + 1.4);
          ctx.quadraticCurveTo(ex, ey - 4.0, ex + 8.2, ey + 1.4);
        } else {
          ctx.moveTo(ex - 8.6, ey + 2.2);
          ctx.quadraticCurveTo(ex, ey - 5.2, ex + 8.6, ey + 2.2);
        }
        ctx.stroke();
      }
    } else if (expr === "smug" || expr === "tease") {
      for (const [ex, ey, side] of [[F.eyeL[0], F.eyeL[1], -1], [F.eyeR[0], F.eyeR[1], 1]]) {
        if (expr === "tease" && side < 0) {
          // Open playful left eye with twinkling glint
          const gx = clamp(s.lookX, -1, 1) * 1.4, gy = clamp(s.lookY, -1, 1) * 0.9;
          ctx.fillStyle = "rgba(255,254,248,0.85)";
          ctx.beginPath(); ctx.arc(ex - 2.2 + gx, ey - 1.8 + gy, 1.45, 0, TAU); ctx.fill();
          continue;
        }
        if (expr === "smug") {
          // Half-lidded confident upper lid
          ctx.fillStyle = skin;
          ctx.beginPath(); ctx.ellipse(ex, ey - 2.6, 10.4, 3.6, 0, 0, TAU); ctx.fill();
          ctx.strokeStyle = "#181224"; ctx.lineWidth = 1.9; ctx.lineCap = "round";
          ctx.beginPath();
          ctx.moveTo(ex - 8.4, ey - 1.2);
          ctx.quadraticCurveTo(ex, ey - 0.2, ex + 8.4, ey - 1.8);
          ctx.stroke();
        } else {
          // Playful right-eye wink!
          ctx.fillStyle = skin;
          ctx.beginPath(); ctx.ellipse(ex, ey, 10.4, 6.0, 0, 0, TAU); ctx.fill();
          ctx.strokeStyle = "#181224"; ctx.lineWidth = 1.95; ctx.lineCap = "round";
          ctx.beginPath();
          ctx.moveTo(ex - 8.0, ey + 1.6); ctx.quadraticCurveTo(ex, ey - 3.6, ex + 8.0, ey + 1.6);
          ctx.stroke();
        }
      }
    } else if (expr === "sleepy" || bl > 0.14) {
      const amt = expr === "sleepy" ? Math.max(bl, 0.72) : bl;
      for (const [ex, ey] of [F.eyeL, F.eyeR]) {
        ctx.fillStyle = skin;
        ctx.beginPath(); ctx.ellipse(ex, ey - (1 - amt) * 1.5, 10.6, 5.6 * amt, 0, 0, TAU); ctx.fill();
        ctx.strokeStyle = "#181224"; ctx.lineWidth = 1.9; ctx.lineCap = "round";
        ctx.beginPath();
        ctx.moveTo(ex - 8.5, ey - 0.3);
        ctx.quadraticCurveTo(ex, ey + 3.0 * amt, ex + 8.5, ey - 0.3);
        ctx.stroke();
      }
    } else {
      // Awake eyes: smooth cursor + micro-saccade iris highlights & starlight sparkle!
      const gx = clamp(s.lookX, -1, 1) * 1.7 + (expr === "shy" ? 2.1 : 0);
      const gy = clamp(s.lookY, -1, 1) * 1.1;
      const tw = 0.85 + 0.15 * Math.sin(t * 5.0);
      for (const [ex, ey] of [F.eyeL, F.eyeR]) {
        if (expr === "focused" || expr === "pout") {
          ctx.fillStyle = skin;
          ctx.beginPath(); ctx.ellipse(ex, ey - 3.6, 9.8, 2.3, 0, 0, TAU); ctx.fill();
        }
        ctx.fillStyle = "rgba(255,254,248,0.82)";
        ctx.beginPath(); ctx.arc(ex - 2.3 + gx, ey - 1.9 + gy, 1.45 * tw, 0, TAU); ctx.fill();
        ctx.fillStyle = "rgba(255,254,248,0.55)";
        ctx.beginPath(); ctx.arc(ex + 2.0 + gx * 0.7, ey + 1.4 + gy * 0.6, 0.85, 0, TAU); ctx.fill();
        if (expr === "delighted") {
          drawStarburst(ctx, ex + gx * 0.5, ey + gy * 0.4, 3.0 * tw, "rgba(255,244,196,0.92)");
        }
      }
    }

    // 3. Expressive eyebrow accents
    if (expr === "curious" || expr === "smug" || expr === "alert" || expr === "pout" || expr === "shy" || expr === "focused") {
      ctx.strokeStyle = "#221832"; ctx.lineWidth = 1.35; ctx.lineCap = "round";
      ctx.beginPath();
      if (expr === "pout" || expr === "focused") {
        // Soft furrowed inner-dip brows
        ctx.moveTo(F.browL[0] - 5.5, F.browL[1] - 0.8); ctx.lineTo(F.browL[0] + 5.5, F.browL[1] + 1.4);
        ctx.moveTo(F.browR[0] - 5.5, F.browR[1] + 1.4); ctx.lineTo(F.browR[0] + 5.5, F.browR[1] - 0.8);
      } else if (expr === "shy") {
        // Worried/bashful upturned inner brows
        ctx.moveTo(F.browL[0] - 5.5, F.browL[1] + 1.4); ctx.quadraticCurveTo(F.browL[0], F.browL[1] - 0.4, F.browL[0] + 5.5, F.browL[1] - 1.6);
        ctx.moveTo(F.browR[0] - 5.5, F.browR[1] - 1.6); ctx.quadraticCurveTo(F.browR[0], F.browR[1] - 0.4, F.browR[0] + 5.5, F.browR[1] + 1.4);
      } else {
        const lift = expr === "alert" ? -2.8 : -2.0;
        ctx.moveTo(F.browL[0] - 5.8, F.browL[1] + lift); ctx.quadraticCurveTo(F.browL[0], F.browL[1] + lift - 1.6, F.browL[0] + 5.8, F.browL[1] + lift * 0.4);
        if (expr === "alert") {
          ctx.moveTo(F.browR[0] - 5.8, F.browR[1] + lift * 0.4); ctx.quadraticCurveTo(F.browR[0], F.browR[1] + lift - 1.6, F.browR[0] + 5.8, F.browR[1] + lift);
        }
      }
      ctx.stroke();
    }

    // 4. Vowel-shaped lip-sync mouth & nuanced closed expressions
    const mo = clamp(s.mouthOpen, 0, 1);
    const vowel = clamp(s.vowelWide || 0, -1, 1); // -1 = round O/U, +1 = wide E/I
    const [mx, my] = F.mouth;
    if (mo > 0.07) {
      const exprW = (expr === "happy" || expr === "care" || expr === "delighted") ? 1.2 : (expr === "alert" || expr === "sleepy" ? -1.1 : 0.3);
      const mw = clamp(2.8 + (1 - mo * 0.25) * 1.4 + vowel * 1.3 + exprW, 1.9, 6.2);
      const mh = clamp(0.95 + mo * 3.2 - vowel * 0.45, 0.9, 4.4);
      ctx.fillStyle = skin;
      ctx.beginPath(); ctx.ellipse(mx, my, 6.6, 3.2, 0, 0, TAU); ctx.fill();
      ctx.fillStyle = "#481c2f";
      ctx.beginPath(); ctx.ellipse(mx, my + 0.3, mw, mh, 0, 0, TAU); ctx.fill();
      if (mh > 2.0) {
        ctx.fillStyle = "#e08fa6";
        ctx.beginPath(); ctx.ellipse(mx, my + mh * 0.44, mw * 0.62, mh * 0.38, 0, 0, TAU); ctx.fill();
        ctx.fillStyle = "#fdf7f2";
        ctx.fillRect(mx - mw * 0.56, my - mh * 0.58, mw * 1.12, 0.95);
      }
      ctx.strokeStyle = "#22162e"; ctx.lineWidth = 1.0;
      ctx.beginPath(); ctx.ellipse(mx, my + 0.3, mw, mh, 0, 0, TAU); ctx.stroke();
    } else if (expr === "smug" || expr === "tease" || expr === "happy" || expr === "delighted" || expr === "pout" || expr === "shy" || expr === "curious") {
      ctx.fillStyle = skin;
      ctx.beginPath(); ctx.ellipse(mx, my, 6.0, 2.5, 0, 0, TAU); ctx.fill();
      ctx.strokeStyle = "#22162e"; ctx.lineWidth = 1.2; ctx.lineCap = "round";
      ctx.beginPath();
      if (expr === "smug" || expr === "tease") {
        ctx.moveTo(mx - 4.0, my + 0.5); ctx.quadraticCurveTo(mx + 0.5, my + 1.5, mx + 5.0, my - 1.3);
      } else if (expr === "pout") {
        // Adorable tiny cat/pout curve
        ctx.moveTo(mx - 3.6, my + 0.6); ctx.quadraticCurveTo(mx - 1.4, my - 1.2, mx, my + 0.4);
        ctx.quadraticCurveTo(mx + 1.4, my - 1.2, mx + 3.6, my + 0.6);
      } else if (expr === "shy") {
        ctx.moveTo(mx - 3.2, my + 0.4); ctx.quadraticCurveTo(mx, my - 0.8, mx + 3.2, my + 0.4);
      } else if (expr === "curious") {
        ctx.arc(mx, my + 0.2, 1.6, 0, TAU);
      } else {
        ctx.moveTo(mx - 4.8, my - 0.7); ctx.quadraticCurveTo(mx, my + 2.3, mx + 4.8, my - 0.7);
      }
      ctx.stroke();
    }

    // 5. Crisp temple emote pops (starbursts, water drops, tiny hearts)
    if (s.emotePop > 0.05) {
      ctx.save();
      ctx.globalAlpha = clamp(s.emotePop, 0, 1);
      if (expr === "care") {
        drawWaterDrop(ctx, 37, -56, 3.6, `rgb(${th.sage})`);
        drawStarburst(ctx, 45, -45, 3.0, `rgb(${th.gold})`);
      } else if (expr === "alert") {
        drawStarburst(ctx, 37, -58, 5.4, `rgb(${th.gold})`);
      } else if (expr === "shy" || expr === "delighted") {
        drawTinyHeart(ctx, -33, -57, 4.6, `rgb(${th.rose})`);
        drawStarburst(ctx, 37, -52, 3.8, `rgb(${th.gold})`);
      } else if (expr === "happy") {
        drawStarburst(ctx, -33, -57, 4.2, `rgb(${th.gold})`);
        drawStarburst(ctx, 37, -49, 3.4, `rgb(${th.rose})`);
      }
      ctx.restore();
    }
  }

  function render(ctx, W, H, t, image, state) {
    const s = Object.assign({
      theme: "plum", outfit: "nocturne", mode: "rest", energy: 0, lookX: 0, lookY: 0, blink: 0, mouthOpen: 0, vowelWide: 0,
      expr: "calm", blush: 0, emotePop: 0, prop: "", propAlpha: 0, craneSwoop: 0,
      head: 0, headTurn: 0, headNod: 0, breath: 0, shrug: 0, breeze: 0,
      hair: 0, mane: 0, coatSway: 0,
      armL: 0, armR: 0, longL: 1, longR: 1,
      sit: 0, bend: 0, kickL: 0, kickR: 0, walkL: 0, walkR: 0, kneeL: 0, kneeR: 0,
      bob: 0, sx: 1, sy: 1, tilt: 0,
      smear: [0, 0], echo: [0, 0], glitch: 0, glitchSeed: 1, split: 0, collapse: 0, dissolve: 0,
      sparkle: 1.0, grade: 0.72, boil: 0.42, misreg: [2.0, 1.0], alpha: 1.0, dpr: 2, bands: []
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

    // 1b. Orbiting origami cranes & archival note slips (+ playful crane swoop!)
    const fSc = Math.max(0.55, fitScale * 1.32);
    if (s.dissolve < 0.4 && s.collapse < 0.4) {
      const sleepDim = s.mode === "sleep" ? 0.28 : 0.86;
      const speed = s.mode === "thinking" || s.mode === "speaking" ? 1.55 : 0.85;
      const sw = clamp(s.craneSwoop || 0, 0, 1);
      const c1x = ox + (rig.pad + lerp(44 + Math.sin(t * speed) * 8, 128 + Math.sin(t * 3.8) * 10, sw)) * fitScale;
      const c1y = oy + (rig.pad + lerp(195 + Math.cos(t * speed * 1.3) * 10, 118 + Math.cos(t * 4.4) * 8, sw)) * fitScale;
      const c2x = ox + (rig.pad + 78 + Math.cos(t * speed * 0.9 + 1.1) * 7) * fitScale;
      const c2y = oy + (rig.pad + 150 + Math.sin(t * speed * 1.2 + 0.8) * 8) * fitScale;
      const m1x = ox + (rig.pad + 334 + Math.sin(t * speed * 0.7 + 2.0) * 6) * fitScale;
      const m1y = oy + (rig.pad + 204 + Math.cos(t * speed * 1.1) * 9) * fitScale;
      const m2x = ox + (rig.pad + 312 + Math.cos(t * speed * 0.8) * 5) * fitScale;
      const m2y = oy + (rig.pad + 244 + Math.sin(t * speed * 1.0 + 1.7) * 7) * fitScale;
      drawOrigamiCrane(ctx, c1x, c1y, fSc * (1 + sw * 0.16), t * (speed + sw * 1.4), 0.2, th, sleepDim * s.alpha);
      drawOrigamiCrane(ctx, c2x, c2y, fSc * 0.78, t * speed, 2.3, th, sleepDim * 0.82 * s.alpha);
      drawManuscriptSlip(ctx, m1x, m1y, fSc * 0.88, t * speed, 0.5, th, sleepDim * 0.78 * s.alpha);
      drawManuscriptSlip(ctx, m2x, m2y, fSc * 0.72, t * speed, 2.1, th, sleepDim * 0.65 * s.alpha);
    }

    // 1c. Stargaze constellation behind/above her head
    if (s.prop === "constellation" && s.propAlpha > 0.03) {
      drawConstellation(ctx, auraX, oy + (rig.pad + 46) * fitScale, fSc * 1.1, t, th, s.propAlpha * s.alpha);
    }

    // 2. WebGL Live2D skeletal cutout pass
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
      gl.uniform1f(u.uTime, t);
      gl.uniform1f(u.uBoil, s.boil);
      gl.uniform1f(u.uHair, s.hair);
      gl.uniform1f(u.uHead, s.head);
      gl.uniform1f(u.uHeadTurn, s.headTurn);
      gl.uniform1f(u.uHeadNod, s.headNod);
      gl.uniform1f(u.uBreath, s.breath);
      gl.uniform1f(u.uShrug, s.shrug);
      gl.uniform1f(u.uBreeze, s.breeze);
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

      // 3. Head-locked 12-Expression Anime Face Overlay (parallax-matched to uHeadTurn / uHeadNod!)
      if (s.collapse < 0.25 && s.dissolve < 0.25 && s.glitch < 0.35 && Math.abs(s.sx) > 0.25) {
        const nx = ox + (rig.pad + rig.neck[0] + s.headTurn * 3.4) * fitScale;
        const ny = oy + (rig.pad + rig.neck[1] + s.headNod * 2.8) * fitScale;
        ctx.save();
        ctx.translate(nx, ny);
        ctx.rotate(s.head);
        ctx.scale(fitScale, fitScale);
        drawFaceOverlay(ctx, s, th, rig.faceOff || FACE_OFF_V15, t);
        ctx.restore();
      }
      ctx.restore();
    }

    // 4. Foreground Interactive Studio Props & Micro-Scenes
    if (s.dissolve < 0.3 && s.collapse < 0.3) {
      if (s.prop === "tea" && s.propAlpha > 0.03) {
        drawTeacup(ctx, ox + (rig.pad + 292) * fitScale, oy + (rig.pad + 216) * fitScale, fSc * 1.15, t, th, s.propAlpha * s.alpha);
      } else if (s.prop === "book" && s.propAlpha > 0.03) {
        drawFloatingBook(ctx, ox + (rig.pad + 106) * fitScale, oy + (rig.pad + 210) * fitScale, fSc * 1.15, t, th, s.propAlpha * s.alpha);
      } else if (s.prop === "music" && s.propAlpha > 0.03) {
        drawMusicNotes(ctx, ox + (rig.pad + 275) * fitScale, oy + (rig.pad + 92) * fitScale, fSc * 1.1, t, th, s.propAlpha * s.alpha);
      } else if ((s.prop === "sleepz" && s.propAlpha > 0.03) || s.mode === "sleep") {
        const za = s.mode === "sleep" ? 0.85 : s.propAlpha;
        drawSleepZ(ctx, ox + (rig.pad + 258) * fitScale, oy + (rig.pad + 72) * fitScale, fSc * 1.05, t, th, za * s.alpha);
      }
    }

    // 5. Floating sparkles on speaking, thinking, caring check-in, petting, or twirl
    if (s.mode === "speaking" || s.mode === "thinking" || s.emotePop > 0.08) {
      ctx.save();
      if (!th.iv) ctx.globalCompositeOperation = "lighter";
      const hx = ox + (rig.pad + (s.sx < 0 ? 316 : 80)) * fitScale, hy = oy + (rig.pad + 266) * fitScale;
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

  /* ============================================================================
     LIVE2D-CLASS ACTING, SPRING PHYSICS, 16 IDLE LIFE CYCLES & ROAM DIRECTOR
     ============================================================================ */
  function createActor() {
    let blinkTimer = 2.0, blinkDur = 0, blinkQueued = false, winkTimer = 8.5, glitchPulse = 0;
    let sacTimer = 1.6, sacX = 0, sacY = 0; // natural eye micro-saccades!
    let roamTimer = 3.2;
    let moveKind = "idle"; // "idle" | "walk" | "hop" | "prowl"
    let movePhase = 0, moveDur = 0, moveFrom = null, moveTo = null;
    let stridePhase = 0, facingTarget = 1, facingCur = 1;
    let sitMode = 0, sitGoal = 0, kickPhase = 0, crouchBeat = 0, landBeat = 0;

    // Spring-damped secondary physics state (hair & coat inertia!)
    let hairPos = 0, hairVel = 0, coatPos = 0, coatVel = 0, prevHead = 0;

    // 16 distinct idle life cycles!
    let idleAct = "breathe";
    let idleActTimer = 3.2, idleActDur = 0, idlePoolIdx = 0;
    let quietTime = 0;
    const IDLE_ACTS = [
      "tea_sip", "origami_play", "stretch", "reading", "sway_hum", "perch",
      "stargaze", "breeze_flutter", "peek_l", "curtsy", "smug_glance",
      "weight_shift", "peek_r", "drowsy_yawn", "pout_wait"
    ];

    // Event-triggered emotes ("care", "happy", "twirl", "alert", "wave", "giggle", "pet", "startle")
    let emoteName = "", emoteTimer = 0, emoteDur = 0;
    let speakBeat = "open", speakBeatTimer = 0, twirlAngle = 0;
    let propName = "", propAlpha = 0, craneSwoop = 0;

    const pose = {
      head: 0, headTurn: 0, headNod: 0, breath: 0, shrug: 0, breeze: 0,
      hair: 0, mane: 0, coatSway: 0,
      armL: 0, armR: 0, sit: 0, bend: 0,
      kickL: 0, kickR: 0, walkL: 0, walkR: 0, kneeL: 0, kneeR: 0,
      bob: 0, sx: 1, sy: 1, tilt: 0, smear: [0, 0],
      glitch: 0, split: 0, echo: 0, mouthOpen: 0, vowelWide: 0, blink: 0, blush: 0, emotePop: 0
    };

    function triggerGlitch(amount) { glitchPulse = Math.max(glitchPulse, amount || 0.35); }
    function triggerEmote(name, duration) {
      emoteName = name || "happy";
      emoteDur = duration || (emoteName === "care" ? 4.4 : emoteName === "twirl" ? 0.68 : emoteName === "pet" ? 2.6 : 2.2);
      emoteTimer = emoteDur;
      if (emoteName === "twirl") twirlAngle = 0.001;
      if (emoteName === "happy" || emoteName === "wave" || emoteName === "startle") landBeat = 0.28;
      if (emoteName === "startle") glitchPulse = Math.max(glitchPulse, 0.25);
    }
    function pet() {
      if (emoteName === "pet" && emoteTimer > 1.2) return;
      triggerEmote(Math.random() < 0.65 ? "pet" : "giggle", 2.5);
    }
    function isMoving() { return moveKind !== "idle"; }

    function startRoam(sc, winPos) {
      const padX = 28;
      const minX = sc.wx + padX, maxX = Math.max(minX + 40, sc.wx + sc.ww - winPos.w - padX);
      const floorY = sc.wy + sc.wh - winPos.h - 4;
      const roll = Math.random();
      const doHop = roll < 0.26;
      const doProwl = !doHop && roll < 0.46;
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
      } else if (doProwl) {
        moveKind = "prowl";
        moveDur = clamp(dist / 66, 1.5, 5.2);
      } else {
        moveKind = "walk";
        moveDur = clamp(dist / 98, 1.1, 4.6);
      }
    }

    function step(dt, t, opts) {
      const o = Object.assign({
        mode: "rest", energy: 0, bands: null, lookX: 0, lookY: 0, roam: false,
        canRoam: false, hovered: false, dragging: false, busy: false, typing: false,
        screen: null, winPos: null, onMove: null
      }, opts || {});

      // Natural blinking with occasional realistic double-blinks!
      blinkTimer -= dt;
      if (blinkTimer <= 0) {
        blinkDur = 0.155;
        if (!blinkQueued && Math.random() < 0.22) {
          blinkQueued = true;
          blinkTimer = 0.26;
        } else {
          blinkQueued = false;
          blinkTimer = 2.1 + Math.random() * 3.8;
        }
      }
      if (blinkDur > 0) blinkDur = Math.max(0, blinkDur - dt);

      // Realistic eye micro-saccades when not locked onto pointer
      sacTimer -= dt;
      if (sacTimer <= 0) {
        sacTimer = 1.1 + Math.random() * 2.4;
        sacX = (Math.random() - 0.5) * 0.9;
        sacY = (Math.random() - 0.5) * 0.55;
      }

      // Emote timers & speaking beat cycling
      if (emoteTimer > 0) {
        emoteTimer = Math.max(0, emoteTimer - dt);
        if (emoteTimer === 0) emoteName = "";
      }
      if (twirlAngle > 0) {
        twirlAngle += dt * 11.5;
        if (twirlAngle >= TAU) twirlAngle = 0;
      }

      if (o.mode === "speaking") {
        quietTime = 0;
        speakBeatTimer -= dt;
        if (speakBeatTimer <= 0) {
          speakBeatTimer = 0.95 + Math.random() * 1.45;
          const beats = ["open", "nod", "tease", "happy", "curious", "lean", "emphasize", "warm"];
          speakBeat = beats[Math.floor(Math.random() * beats.length)];
        }
      } else {
        speakBeatTimer = 0;
        if (o.mode === "rest" && !o.hovered && !o.typing) quietTime += dt;
        else quietTime = 0;
      }

      // Idle life director (16 distinct organic behaviors!)
      if (moveKind === "idle" && o.mode === "rest" && !o.hovered && !o.dragging && !o.typing && !emoteName) {
        idleActTimer -= dt;
        if (idleActTimer <= 0) {
          if (idleAct !== "breathe") {
            idleAct = "breathe";
            sitGoal = 0;
            idleActTimer = 2.4 + Math.random() * 3.4;
          } else {
            // Cycle smoothly with light shuffle so she feels varied and never repetitive
            const stepBy = 1 + Math.floor(Math.random() * 3);
            idlePoolIdx = (idlePoolIdx + stepBy) % IDLE_ACTS.length;
            let pick = IDLE_ACTS[idlePoolIdx];
            if (pick === "pout_wait" && quietTime < 40) pick = "tea_sip";
            idleAct = pick;
            idleActDur =
              pick === "perch" ? 5.6 + Math.random() * 3.2 :
              pick === "tea_sip" || pick === "reading" || pick === "stargaze" ? 4.8 + Math.random() * 2.6 :
              pick === "sway_hum" || pick === "origami_play" ? 4.0 + Math.random() * 2.2 :
              2.2 + Math.random() * 1.5;
            idleActTimer = idleActDur;
            sitGoal = pick === "perch" ? 1 : 0;
          }
        }
      } else if (o.mode !== "rest" || o.hovered || o.typing) {
        idleAct = "breathe";
        if (o.mode !== "rest") sitGoal = 0;
      }

      // Expressive face resolution (12 expressions!)
      winkTimer -= dt;
      let expr = "calm";
      let tBlush = 0, tEmotePop = 0;

      if (o.mode === "sleep") {
        pose.blink = lerp(pose.blink, 1.0, Math.min(1, dt * 8));
      } else if (emoteName === "care") {
        expr = "care"; tBlush = 0.85; tEmotePop = Math.sin((emoteTimer / emoteDur) * Math.PI); pose.blink = 0;
      } else if (emoteName === "pet") {
        expr = "shy"; tBlush = 0.96; tEmotePop = Math.sin((emoteTimer / emoteDur) * Math.PI); pose.blink = 0;
      } else if (emoteName === "giggle") {
        expr = "delighted"; tBlush = 0.85; tEmotePop = Math.sin((emoteTimer / emoteDur) * Math.PI); pose.blink = 0;
      } else if (emoteName === "happy" || emoteName === "twirl" || emoteName === "wave") {
        expr = "happy"; tBlush = 0.72; tEmotePop = Math.sin((emoteTimer / emoteDur) * Math.PI); pose.blink = 0;
      } else if (emoteName === "alert" || emoteName === "startle") {
        expr = "alert"; tEmotePop = Math.sin((emoteTimer / emoteDur) * Math.PI); pose.blink = 0;
      } else if (o.mode === "speaking") {
        if (o.energy > 0.74) { expr = "delighted"; tBlush = 0.55; }
        else if (speakBeat === "happy" || speakBeat === "emphasize") { expr = "happy"; tBlush = 0.48; }
        else if (speakBeat === "warm") { expr = "care"; tBlush = 0.55; }
        else if (speakBeat === "tease") { expr = "tease"; tBlush = 0.36; }
        else if (speakBeat === "curious") { expr = "curious"; }
        pose.blink = lerp(pose.blink, blinkDur > 0 ? Math.sin((blinkDur / 0.155) * Math.PI) : 0, Math.min(1, dt * 22));
      } else if (o.mode === "thinking") {
        expr = "focused";
        pose.blink = lerp(pose.blink, blinkDur > 0 ? Math.sin((blinkDur / 0.155) * Math.PI) : 0, Math.min(1, dt * 22));
      } else if (o.typing) {
        expr = "curious";
        pose.blink = lerp(pose.blink, blinkDur > 0 ? Math.sin((blinkDur / 0.155) * Math.PI) : 0, Math.min(1, dt * 22));
      } else if (moveKind === "prowl") {
        expr = "curious";
        pose.blink = lerp(pose.blink, blinkDur > 0 ? Math.sin((blinkDur / 0.155) * Math.PI) : 0, Math.min(1, dt * 22));
      } else if (idleAct === "stretch" || idleAct === "tea_sip") {
        expr = idleAct === "tea_sip" ? "care" : "happy"; tBlush = 0.42; pose.blink = 0;
      } else if (idleAct === "sway_hum") {
        expr = "happy"; tBlush = 0.35; pose.blink = 0;
      } else if (idleAct === "origami_play" || idleAct === "stargaze") {
        expr = "delighted"; tBlush = 0.36;
        pose.blink = lerp(pose.blink, blinkDur > 0 ? Math.sin((blinkDur / 0.155) * Math.PI) : 0, Math.min(1, dt * 22));
      } else if (idleAct === "reading") {
        expr = "focused";
        pose.blink = lerp(pose.blink, blinkDur > 0 ? Math.sin((blinkDur / 0.155) * Math.PI) : 0, Math.min(1, dt * 22));
      } else if (idleAct === "smug_glance") {
        expr = "smug"; tBlush = 0.28; pose.blink = 0;
      } else if (idleAct === "pout_wait") {
        expr = "pout"; tBlush = 0.58; pose.blink = 0;
      } else if (idleAct === "drowsy_yawn") {
        expr = "sleepy";
        pose.blink = lerp(pose.blink, 0.82, Math.min(1, dt * 7));
      } else if (winkTimer <= 0 && o.mode === "rest" && !o.hovered && moveKind === "idle") {
        if (winkTimer > -0.9) { expr = "tease"; pose.blink = 0; }
        else { winkTimer = 9 + Math.random() * 13; pose.blink = 0; }
      } else {
        const bWave = blinkDur > 0 ? Math.sin((blinkDur / 0.155) * Math.PI) : 0;
        pose.blink = lerp(pose.blink, bWave, Math.min(1, dt * 22));
      }

      // Locomotion & Desktop Roam
      let moveVx = 0;
      if (o.canRoam && o.roam && o.screen && o.winPos && o.onMove && !o.dragging && !o.busy && (o.mode === "rest" || o.mode === "happy")) {
        if (o.hovered && (moveKind === "walk" || moveKind === "prowl")) {
          moveKind = "idle";
          facingTarget = 1;
          roamTimer = 4.5;
        } else if (moveKind !== "idle" && moveFrom && moveTo) {
          movePhase += dt / moveDur;
          const p = clamp(movePhase, 0, 1);
          if (moveKind === "walk" || moveKind === "prowl") {
            const ramp = p < 0.1 ? (p / 0.1) : p > 0.9 ? ((1 - p) / 0.1) : 1.0;
            const posX = lerp(moveFrom.x, moveTo.x, p);
            const posY = lerp(moveFrom.y, moveTo.y, p);
            moveVx = ((moveTo.x - moveFrom.x) / moveDur) * ramp;
            o.onMove(Math.round(posX), Math.round(posY));
            stridePhase += dt * ((moveKind === "prowl" ? 5.2 : 7.2) * (0.45 + 0.55 * ramp));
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
            idleActTimer = 5.2;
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

      // Interactive props & origami swoop targets
      let wantProp = "", wantCrane = 0;
      if (o.mode === "thinking") wantProp = "book";
      else if (o.mode === "sleep") wantProp = "sleepz";
      else if (o.mode === "rest" && moveKind === "idle" && !emoteName) {
        if (idleAct === "tea_sip") wantProp = "tea";
        else if (idleAct === "reading") wantProp = "book";
        else if (idleAct === "sway_hum") wantProp = "music";
        else if (idleAct === "stargaze") wantProp = "constellation";
        else if (idleAct === "drowsy_yawn") wantProp = "sleepz";
        else if (idleAct === "origami_play") wantCrane = 1;
      }
      if (wantProp) { propName = wantProp; propAlpha = lerp(propAlpha, 1, Math.min(1, dt * 4.5)); }
      else { propAlpha = lerp(propAlpha, 0, Math.min(1, dt * 6.0)); if (propAlpha < 0.02) propName = ""; }
      craneSwoop = lerp(craneSwoop, wantCrane, Math.min(1, dt * 4.0));

      // Decoupled organic breathing cycle (smooth chest lift + subtle body scale)
      const breathWave = Math.sin(t * 1.55) * (o.mode === "sleep" ? 0.65 : 1.0);
      const effLookX = o.hovered ? o.lookX : (idleAct === "reading" || o.mode === "thinking") ? Math.sin(t * 2.6) * 0.72 : idleAct === "origami_play" ? -0.75 : idleAct === "tea_sip" ? 0.55 : sacX;
      const effLookY = o.hovered ? o.lookY : idleAct === "stargaze" ? -0.8 : o.typing ? 0.45 : (idleAct === "reading" ? 0.5 : sacY);

      let tHead = effLookX * 0.075 + Math.sin(t * 0.72) * 0.024;
      let tHeadTurn = clamp(effLookX * 0.85, -1, 1);
      let tHeadNod = clamp(effLookY * 0.75 + breathWave * 0.12, -1, 1);
      let tBreath = breathWave;
      let tShrug = 0, tBreeze = 0.08 + Math.max(0, Math.sin(t * 0.42)) * 0.18;
      let tHair = Math.sin(t * 1.35) * 3.4 + Math.cos(t * 0.65) * 1.2;
      let tMane = Math.max(0, Math.sin(t * 0.55) * 0.18);
      let tCoat = Math.sin(t * 1.05) * 2.5;
      let tArmL = Math.sin(t * 1.1) * 0.045;
      let tArmR = Math.cos(t * 0.9) * 0.035;
      let tBend = Math.sin(t * 0.8) * 0.024;
      let tBob = Math.sin(t * 1.55) * 2.0;
      let tWalkL = 0, tWalkR = 0, tKneeL = 0, tKneeR = 0;
      let tScaleY = 1.0 + breathWave * 0.005, tScaleX = 1.0 - breathWave * 0.003, tTilt = 0;
      let tSmearX = 0, tSmearY = 0;
      let tEcho = 0, tMouth = 0, tVowel = 0;

      if (moveKind === "walk" || moveKind === "prowl") {
        const isProwl = moveKind === "prowl";
        const vxN = clamp(Math.abs(moveVx) / (isProwl ? 75 : 100), 0, 1.2);
        const s = Math.sin(stridePhase), c = Math.cos(stridePhase);
        tWalkL = s * (isProwl ? 0.11 : 0.145) * vxN;
        tWalkR = -s * (isProwl ? 0.11 : 0.145) * vxN;
        tKneeL = Math.max(0, c) * (isProwl ? 0.28 : 0.24) * vxN;
        tKneeR = Math.max(0, -c) * (isProwl ? 0.28 : 0.24) * vxN;
        tArmL = -s * 0.16 * vxN; tArmR = s * 0.16 * vxN;
        tBob = -Math.abs(s) * (isProwl ? 4.2 : 5.8) * vxN;
        tBend = (isProwl ? 0.055 : 0.035) * vxN + c * 0.02;
        tTilt = (isProwl ? 2.8 : 1.8) * vxN;
        tHair = 6.2 * vxN + Math.sin(stridePhase * 2.0) * 2.2;
        tCoat = 8.5 * vxN + c * 4.2;
        tMane = 0.34 * vxN;
        tHead = (isProwl ? -0.06 : 0.04) * vxN + Math.sin(stridePhase) * 0.02;
        tHeadTurn = 0.55;
        tSmearX = isProwl ? 0 : -vxN * 4.2;
      } else if (moveKind === "hop") {
        if (crouchBeat > 0) {
          tScaleY = 1.0 - crouchBeat * 0.10; tScaleX = 1.0 + crouchBeat * 0.07;
          tBob = crouchBeat * 7.5; tKneeL = crouchBeat * 0.22; tKneeR = crouchBeat * 0.22;
          tArmL = -crouchBeat * 0.18; tArmR = -crouchBeat * 0.14; tShrug = -crouchBeat * 0.4;
        } else {
          tArmL = 0.32; tArmR = 0.24; tWalkL = 0.11; tWalkR = -0.09; tKneeL = 0.28; tKneeR = 0.16;
          tHair = 9.0; tCoat = 12.0; tMane = 0.65; tScaleY = 1.04; tScaleX = 0.96; tSmearX = -6.5; tSmearY = 2.0;
        }
      } else if (o.mode === "rest") {
        if (idleAct === "stretch") {
          tScaleY = 1.038; tScaleX = 0.974; tBob = -5.8; tHead = -0.08; tHeadNod = -0.65; tBend = -0.045;
          tArmL = 0.26; tArmR = 0.22; tMane = 0.32; tShrug = 0.85; tBreath = 1.25;
        } else if (idleAct === "tea_sip") {
          tHead = 0.06 + Math.sin(t * 1.4) * 0.02; tHeadTurn = 0.55; tHeadNod = 0.28;
          tTilt = 1.8; tBob = Math.sin(t * 1.3) * 1.6; tShrug = -0.25;
        } else if (idleAct === "reading") {
          tHead = -0.05 + Math.sin(t * 2.2) * 0.02; tHeadTurn = -0.58 + Math.sin(t * 2.6) * 0.28; tHeadNod = 0.45;
          tTilt = -1.6; tBend = -0.025;
        } else if (idleAct === "origami_play") {
          tHead = -0.10 + Math.sin(t * 3.2) * 0.035; tHeadTurn = -0.78; tHeadNod = -0.22;
          tTilt = -2.2; tBob = -Math.abs(Math.sin(t * 4.2)) * 2.8;
        } else if (idleAct === "stargaze") {
          tHead = -0.07; tHeadTurn = Math.sin(t * 0.8) * 0.45; tHeadNod = -0.92;
          tTilt = -1.4; tBreath = Math.sin(t * 1.1) * 1.1; tBreeze = 0.42;
        } else if (idleAct === "breeze_flutter") {
          tBreeze = 1.35; tHair = 8.5 + Math.sin(t * 5.2) * 3.0; tCoat = 9.5; tMane = 0.42;
          tHead = 0.06; tTilt = 1.6;
        } else if (idleAct === "smug_glance") {
          tHead = -0.09; tHeadTurn = 0.72; tHeadNod = -0.18; tTilt = -2.4; tShrug = 0.35;
        } else if (idleAct === "pout_wait") {
          tHead = 0.09; tHeadTurn = -0.68; tHeadNod = 0.22; tTilt = 2.6; tShrug = 0.45; tBend = 0.035;
        } else if (idleAct === "peek_l") {
          tTilt = -3.6; tBend = -0.055; tHead = 0.10; tHeadTurn = -0.75; tHair = -5.0; tCoat = -4.2;
        } else if (idleAct === "peek_r") {
          tTilt = 3.6; tBend = 0.055; tHead = -0.10; tHeadTurn = 0.75; tHair = 5.0; tCoat = 4.2;
        } else if (idleAct === "curtsy") {
          tScaleY = 0.945; tScaleX = 1.04; tBob = 6.0; tHead = 0.08; tHeadNod = 0.55; tArmL = 0.16; tArmR = -0.12;
        } else if (idleAct === "sway_hum") {
          const sw = Math.sin(t * 2.4);
          tTilt = sw * 2.8; tBend = sw * 0.044; tHead = -sw * 0.075; tHeadTurn = sw * 0.42;
          tHair = sw * 6.8; tCoat = sw * 6.5; tBob = -Math.abs(sw) * 3.4;
        } else if (idleAct === "drowsy_yawn") {
          const yp = idleActDur > 0 ? Math.sin((idleActTimer / idleActDur) * Math.PI) : 0;
          tHead = 0.07 * yp; tHeadNod = -0.35 * yp; tScaleY = 1.0 + yp * 0.024;
          tBob = -yp * 2.6; tMouth = yp * 0.38; tVowel = -0.75; tShrug = yp * 0.5;
        } else if (idleAct === "weight_shift") {
          tTilt = 2.4; tBend = -0.042; tHead = 0.05; tHeadTurn = -0.32; tCoat = 4.5; tHair = 3.8;
        }
      }

      if (emoteName === "care") {
        tHead = -0.09 + Math.sin(t * 2.1) * 0.025; tHeadNod = 0.18;
        tTilt = -2.2; tBob = -Math.abs(Math.sin(t * 2.8)) * 3.5; tArmL = 0.22 + Math.sin(t * 4.5) * 0.08;
      } else if (emoteName === "pet") {
        // Gentle head-nuzzle into cursor pet!
        tHead = 0.09 + Math.sin(t * 3.6) * 0.04; tHeadTurn = 0.38; tHeadNod = -0.25;
        tTilt = 2.4 + Math.sin(t * 3.6) * 1.1; tShrug = 0.55; tBob = 1.5;
      } else if (emoteName === "wave") {
        tHead = -0.08 + Math.sin(t * 4.5) * 0.04; tTilt = -2.4 + Math.sin(t * 4.5) * 1.2;
        tBob = -Math.abs(Math.sin(t * 5.2)) * 5.0; tArmL = 0.28 + Math.sin(t * 8.0) * 0.14;
      } else if (emoteName === "giggle") {
        tHead = 0.08 * Math.sin(t * 7.0); tTilt = Math.sin(t * 6.0) * 2.8;
        tBob = -Math.abs(Math.sin(t * 7.5)) * 4.2; tShrug = 0.45;
      } else if (emoteName === "startle") {
        const sp = emoteDur > 0 ? Math.sin((emoteTimer / emoteDur) * Math.PI) : 0;
        tBob = -sp * 11.0; tScaleY = 1.0 + sp * 0.055; tScaleX = 1.0 - sp * 0.035; tShrug = sp * 0.9; tMane = sp * 0.55;
      } else if (twirlAngle > 0) {
        tMane = 0.68; tHair = 9.0; tCoat = 12.0; tArmL = 0.32; tArmR = 0.28; tBob = -7.0; tBreeze = 1.1;
      }

      if (landBeat > 0) { tScaleY -= landBeat * 0.08; tScaleX += landBeat * 0.06; tBob += landBeat * 5.0; }

      if (o.mode === "listening") {
        tHead = -0.075 + o.lookX * 0.12; tHeadTurn = o.lookX * 0.8; tHeadNod = -0.15;
        tTilt = -1.8; tArmL = 0.16 + Math.sin(t * 2.2) * 0.04; tMane = 0.22; sitGoal = 0;
      } else if (o.mode === "thinking") {
        tHead = 0.065 + Math.sin(t * 1.2) * 0.035; tHeadTurn = -0.42 + Math.sin(t * 2.2) * 0.25; tHeadNod = 0.32;
        tTilt = 1.6; tArmL = 0.28 + Math.sin(t * 2.6) * 0.06; tArmR = -0.06;
        tHair = Math.sin(t * 2.6) * 6.8; tMane = 0.45 + 0.2 * Math.sin(t * 2.0);
        tEcho = 4.2 * (0.5 + 0.5 * Math.sin(t * 3.8));
      } else if (o.mode === "speaking") {
        const e = clamp(o.energy, 0, 1);
        // Vowel width driven by live low vs mid/high frequency bands!
        let loB = 0, hiB = 0;
        if (o.bands && o.bands.length >= 24) {
          for (let i = 0; i < 8; i++) loB += o.bands[i] || 0;
          for (let i = 14; i < 28; i++) hiB += o.bands[i] || 0;
          tVowel = clamp((hiB / 14 - loB / 8) * 2.6, -0.9, 0.9);
        } else {
          tVowel = Math.sin(t * 8.4) * 0.65;
        }
        tMouth = clamp(e * 1.18 + 0.12 * Math.abs(Math.sin(t * 14.5)), 0.08, 1);
        const beatTilt = speakBeat === "nod" ? Math.sin(t * 5.8) * 0.055 : speakBeat === "emphasize" ? Math.sin(t * 7.2) * 0.048 : speakBeat === "curious" ? -0.095 : speakBeat === "warm" ? -0.07 : speakBeat === "lean" ? 0.065 : 0;
        tHead = beatTilt + Math.sin(t * 2.4) * (0.04 + e * 0.05) + o.lookX * 0.06;
        tHeadTurn = clamp(o.lookX * 0.55 + Math.sin(t * 1.7) * 0.28, -1, 1);
        tHeadNod = clamp((speakBeat === "nod" ? Math.sin(t * 6.2) * 0.65 : Math.sin(t * 3.1) * 0.25) - e * 0.2, -1, 1);
        tTilt = speakBeat === "lean" ? 2.4 : speakBeat === "curious" || speakBeat === "warm" ? -2.0 : Math.sin(t * 1.8) * 1.4;
        tShrug = speakBeat === "emphasize" ? e * 0.55 : speakBeat === "curious" ? 0.35 : 0;
        tArmL = (speakBeat === "open" || speakBeat === "happy" || speakBeat === "emphasize" ? 0.24 : 0.12) + Math.sin(t * 3.6) * (0.08 + e * 0.16);
        tArmR = 0.06 + Math.cos(t * 2.8) * (0.05 + e * 0.08);
        tHair = Math.sin(t * 2.1) * (4.2 + e * 4.5);
        tMane = 0.28 + e * 0.36;
        tBob = Math.sin(t * 3.4) * (2.5 + e * 3.2) - (speakBeat === "emphasize" ? e * 4.5 : 0);
        sitGoal = 0;
      } else if (o.mode === "sleep") {
        tHead = 0.09; tHeadNod = 0.62; tTilt = 2.0; tHair = Math.sin(t * 0.7) * 1.8; tBob = Math.sin(t * 1.0) * 1.6; tMane = 0; sitGoal = 0;
      } else if (o.typing && moveKind === "idle") {
        tHead = -0.085 + Math.sin(t * 1.4) * 0.025; tHeadTurn = Math.sin(t * 1.6) * 0.22; tHeadNod = 0.42;
        tTilt = -2.1; tBend = -0.032; tBob = -2.2 + Math.sin(t * 2.4) * 1.2; sitGoal = 0;
      } else if (o.hovered && moveKind === "idle") {
        tHead = -0.05 + o.lookX * 0.09; tHeadTurn = o.lookX * 0.85; tHeadNod = o.lookY * 0.65;
        tArmL = 0.11; tBob += Math.sin(t * 4.2) * 1.5;
      }

      // Perched sitting kicks
      sitMode = lerp(sitMode, sitGoal, Math.min(1, dt * 4.5));
      if (sitMode > 0.35) {
        kickPhase += dt * 3.2;
        pose.kickL = Math.max(0, Math.sin(kickPhase)) * 0.26 * sitMode;
        pose.kickR = Math.max(0, -Math.sin(kickPhase)) * 0.26 * sitMode;
      } else {
        pose.kickL = lerp(pose.kickL, 0, Math.min(1, dt * 8));
        pose.kickR = lerp(pose.kickR, 0, Math.min(1, dt * 8));
      }

      // Spring-damped secondary physics for hair & skirt/capelet follow-through!
      const headImpulse = (tHead - prevHead) * 165;
      prevHead = tHead;
      const hairTarget = tHair - headImpulse - clamp(moveVx * 0.06, -8, 8);
      hairVel += ((hairTarget - hairPos) * 58 - hairVel * 8.5) * dt;
      hairPos += hairVel * dt;

      const coatTarget = tCoat - clamp(moveVx * 0.09, -11, 11);
      coatVel += ((coatTarget - coatPos) * 44 - coatVel * 7.2) * dt;
      coatPos += coatVel * dt;

      const sm = Math.min(1, dt * 13);
      pose.head = lerp(pose.head, tHead, sm);
      pose.headTurn = lerp(pose.headTurn, tHeadTurn, Math.min(1, dt * 10));
      pose.headNod = lerp(pose.headNod, tHeadNod, Math.min(1, dt * 10));
      pose.breath = lerp(pose.breath, tBreath, Math.min(1, dt * 8));
      pose.shrug = lerp(pose.shrug, tShrug, Math.min(1, dt * 10));
      pose.breeze = lerp(pose.breeze, tBreeze, Math.min(1, dt * 5));
      pose.hair = clamp(hairPos, -18, 18);
      pose.mane = lerp(pose.mane, tMane, sm);
      pose.coatSway = clamp(coatPos, -20, 20);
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
      pose.vowelWide = lerp(pose.vowelWide, tVowel, Math.min(1, dt * 18));
      pose.blush = lerp(pose.blush, tBlush, Math.min(1, dt * 10));
      pose.emotePop = lerp(pose.emotePop, tEmotePop, Math.min(1, dt * 12));

      return {
        head: pose.head, headTurn: pose.headTurn, headNod: pose.headNod,
        breath: pose.breath, shrug: pose.shrug, breeze: pose.breeze,
        hair: pose.hair, mane: pose.mane, coatSway: pose.coatSway,
        armL: pose.armL, armR: pose.armR, longL: 1, longR: 1,
        sit: pose.sit, bend: pose.bend, kickL: pose.kickL, kickR: pose.kickR,
        walkL: pose.walkL, walkR: pose.walkR, kneeL: pose.kneeL, kneeR: pose.kneeR,
        bob: pose.bob, sx: pose.sx, sy: pose.sy, tilt: pose.tilt, smear: pose.smear,
        blink: pose.blink, mouthOpen: pose.mouthOpen, vowelWide: pose.vowelWide,
        expr, blush: pose.blush, emotePop: pose.emotePop,
        prop: propName, propAlpha, craneSwoop,
        lookX: effLookX, lookY: effLookY,
        echo: pose.echo > 0.3 ? [pose.echo, 0] : [0, 0],
        glitch: pose.glitch, glitchSeed: 1 + ((t * 17) % 97), split: pose.split,
      };
    }

    return { step, triggerGlitch, triggerEmote, pet, isMoving };
  }

  window.AtelierGirl = { render, createActor, OUTFITS, getOutfit, normOutfit };
})();
