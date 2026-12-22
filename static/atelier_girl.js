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

  // Presence & custom avatar pack geometry (r2-presence)
  const SPRITE = {
    width: 400, height: 600, pad: 80, axis: 198,
    neck: { x: 198, y: 128 }, face: { x: 199, y: 95 },
    eyeL: { x: 184, y: 86 }, eyeR: { x: 215, y: 86 }, mouth: { x: 201, y: 114 },
    hip: 240, knee: 408,
    shoulderL: { x: 150, y: 152 }, shoulderR: { x: 246, y: 158 },
    mane: { x: 199, y: 74 }, sitHip: 316, kneeLX: 166, kneeRX: 234, feet: 584,
    rk: 1, eyeK: 1, rig: { arms: 1, legs: 1, hair: 1 }, skin: "#fce0cd",
    lids: [[-12, -34], [18, -35]], mouthOff: [3, -14], id: "", version: 0,
  };
  const BUILTIN = JSON.parse(JSON.stringify(SPRITE));

  // Skin colour for lids / mouth covers, sampled from a custom pack image at its "skin" point (cached per image)
  const _skinCache = new WeakMap();
  function skinAt(img, p) {
    if (!img || !p || !img.complete || !img.naturalWidth) return null;
    const rx = Math.round(p.x), ry = Math.round(p.y);
    const ck = rx + "," + ry;
    let map = _skinCache.get(img);
    if (map && ck in map) return map[ck];
    try {
      const c = document.createElement("canvas"); c.width = c.height = 1;
      const g = c.getContext("2d"); g.drawImage(img, rx, ry, 1, 1, 0, 0, 1, 1);
      const d = g.getImageData(0, 0, 1, 1).data;
      const res = d[3] > 200 ? "#" + [d[0], d[1], d[2]].map(n => n.toString(16).padStart(2, "0")).join("") : null;
      if (!map) { map = {}; _skinCache.set(img, map); }
      map[ck] = res;
      return res;
    } catch { return null; }
  }

  // Bring-your-own avatar pack -> sprite geometry. Points are in the pack image's pixels.
  function spriteFromPack(p, img) {
    const P = p.points || {}, W = p.width || (img && img.naturalWidth) || 400, H = p.height || (img && img.naturalHeight) || 600;
    const pt = (k, d) => {
      const v = P[k]; if (!v) return d;
      const x = Array.isArray(v) ? v[0] : v.x, y = Array.isArray(v) ? v[1] : v.y;
      return isFinite(x) && isFinite(y) ? { x: +x, y: +y } : d;
    };
    const neck = pt("neck", { x: W / 2, y: H * 0.21 }), hipP = pt("hip", { x: neck.x, y: neck.y + H * 0.19 });
    const rk = Math.max(0.2, (hipP.y - neck.y) / (BUILTIN.hip - BUILTIN.neck.y));
    const eyeL = pt("eyeL", { x: neck.x - 14 * rk, y: neck.y - 42 * rk }), eyeR = pt("eyeR", { x: neck.x + 17 * rk, y: neck.y - 42 * rk });
    const mouth = pt("mouth", { x: neck.x + 3 * rk, y: neck.y - 14 * rk });
    const face = pt("face", { x: (eyeL.x + eyeR.x) / 2, y: (eyeL.y + eyeR.y) / 2 + 9 * rk });
    const knee = pt("knee", { x: neck.x, y: hipP.y + 168 * rk });
    const axis = neck.x, rig = Object.assign({ arms: 0, legs: 1, hair: 1 }, p.rig || {});
    const eyeK = Math.max(0.3, Math.hypot(eyeR.x - eyeL.x, eyeR.y - eyeL.y) / 31);
    return {
      width: W, height: H, pad: Math.round(Math.max(W, H * 2 / 3) * 0.2), axis,
      neck, face, eyeL, eyeR, mouth, hip: hipP.y, knee: knee.y,
      shoulderL: pt("shoulderL", { x: neck.x - 48 * rk, y: neck.y + 24 * rk }),
      shoulderR: pt("shoulderR", { x: neck.x + 48 * rk, y: neck.y + 30 * rk }),
      mane: { x: face.x, y: face.y - 21 * rk }, sitHip: hipP.y + 76 * rk,
      kneeLX: axis - 32 * rk, kneeRX: axis + 36 * rk, feet: H - 4,
      rk, eyeK, rig: { arms: rig.arms ? 1 : 0, legs: rig.legs ? 1 : 0, hair: rig.hair ? 1 : 0 },
      skin: skinAt(img, pt("skin", null)) || BUILTIN.skin,
      lids: [[eyeL.x - neck.x, eyeL.y - neck.y + 8 * rk], [eyeR.x - neck.x, eyeR.y - neck.y + 8 * rk]],
      mouthOff: [mouth.x - neck.x, mouth.y - neck.y], id: p.id || "pack",
    };
  }

  function setSprite(sp) {
    const v = SPRITE.version + 1;
    Object.assign(SPRITE, JSON.parse(JSON.stringify(sp || BUILTIN)));
    SPRITE.version = v;
    return SPRITE;
  }

  // Build an outfit-compatible rig object when a custom avatar pack is active
  function rigFromSprite(sp) {
    const rk = sp.rk || 1, K = sp.eyeK || 1;
    const eL = sp.lids[0], eR = sp.lids[1];
    return {
      label: sp.id || "custom",
      width: sp.width, height: sp.height, pad: sp.pad,
      axis: sp.axis, neck: [sp.neck.x, sp.neck.y], face: [sp.face.x, sp.face.y],
      shL: [sp.shoulderL.x, sp.shoulderL.y], shR: [sp.shoulderR.x, sp.shoulderR.y],
      hipY: sp.hip, sitHip: sp.sitHip, kneeY: sp.knee,
      legSplitX: sp.axis + 2 * rk, kneeLx: sp.kneeLX, kneeRx: sp.kneeRX,
      legMinY: sp.knee - 8 * rk, legSpanX: sp.width,
      armEnable: sp.rig && sp.rig.arms ? 1 : 0,
      armLRect: [sp.shoulderL.y - 16 * rk, sp.shoulderL.y + 176 * rk, sp.shoulderL.x + 6 * rk, sp.shoulderL.y + 53 * rk, -0.20, sp.shoulderL.x - 30 * rk],
      armRRect: [sp.shoulderR.y - 12 * rk, sp.shoulderR.y + 200 * rk, sp.shoulderR.x - 3 * rk, sp.shoulderR.y + 74 * rk, 0.14, sp.shoulderR.x + 20 * rk],
      armDirL: [-0.76, 0.65], armDirR: [0.32, 0.947],
      rk, rigFlags: [sp.rig.arms ? 1 : 0, sp.rig.legs ? 1 : 0, sp.rig.hair ? 1 : 0],
      faceOff: {
        eyeL: eL, eyeR: eR,
        browL: [eL[0], eL[1] - 11 * K], browR: [eR[0], eR[1] - 11 * K],
        cheekL: [eL[0] - 2 * rk, eL[1] + 11 * K], cheekR: [eR[0] + 2 * rk, eR[1] + 11 * K],
        mouth: sp.mouthOff, skin: sp.skin || "#fce0cd", eyeK: K, rk,
      },
    };
  }

  // Where things land on a stage of W x H css px (same fit as render): for seating her on window ledges
  function layout(W, H) {
    const viewW = SPRITE.width + SPRITE.pad * 2, viewH = SPRITE.height + SPRITE.pad * 2;
    const fit = Math.min(W / viewW, H / viewH) * 0.96, oy = (H - viewH * fit) * 0.5;
    const y = v => oy + (SPRITE.pad + v) * fit;
    return {
      fit, headTop: y(SPRITE.mane.y - 40 * SPRITE.rk), feet: y(SPRITE.feet),
      seat: y(SPRITE.sitHip + 8 * SPRITE.rk),
      sitDrop: (SPRITE.feet - SPRITE.sitHip - 8 * SPRITE.rk) * fit,
    };
  }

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
uniform float uPelvisX, uRibTilt, uShoulderRoll, uTorsoTwist;
uniform float uArmL, uArmR, uLongL, uLongR, uArmEnable;
uniform float uSit, uBend, uKickL, uKickR, uWalkL, uWalkR, uKneeL, uKneeR;
uniform vec2 uSmear, uEcho, uMisreg;
uniform float uMisregLen;
uniform float uGlitch, uGlitchSeed, uSplit, uCollapse, uDissolve;
uniform float uFerroWarp, uWarpDir;
uniform float uSparkle, uGrade, uAlpha, uPx;
uniform vec4 uSil;
uniform vec3 uRim, uAccent;

uniform vec2 uNeck, uFace, uShL, uShR, uArmDirL, uArmDirR;
uniform float uAxis, uHipY, uSitHip, uKneeY, uLegSplit, uKneeLx, uKneeRx, uLegMinY, uLegSpanX, uRk;
uniform vec3 uRig;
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

// Flat-top hexagonal nanite grid: returns vec4(centerDist, edgeDist[0..0.5], id.x, id.y)
vec4 hexCell(vec2 p) {
  const vec2 s = vec2(1.0, 1.7320508);
  vec2 h = s * 0.5;
  vec2 a = mod(p, s) - h;
  vec2 b = mod(p - h, s) - h;
  vec2 gv = dot(a, a) < dot(b, b) ? a : b;
  vec2 id = p - gv;
  vec2 av = abs(gv);
  float ed = max(av.x, av.x * 0.5 + av.y * 0.8660254);
  return vec4(length(gv), ed, id.x, id.y);
}

// Rosensweig-style ferrofluid wave + organic spike field (centered near 0)
float ferroField(vec2 p, float t, float dir) {
  float invRk = 1.0 / max(uRk, 0.25);
  vec2 sp = p * invRk;
  float flowY = sp.y * 0.022 + t * 2.6 * dir;
  float n1 = vnoise(vec2(sp.x * 0.055, flowY));
  float n2 = vnoise(vec2(sp.x * 0.115 - t * 0.9, flowY * 1.7 + 4.3));
  float spikeRaw = sin(sp.x * 0.17 + n1 * 4.2 + t * 1.8) * 0.5 + 0.5;
  float spikes = pow(max(spikeRaw, 0.0001), 2.4) * (0.55 + 0.45 * n2);
  return (n1 * 0.52 + n2 * 0.26 + spikes * 0.48) - 0.52;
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
  return uRig.y > 0.5 && (uSit > 0.001 || abs(uKickL) > 0.001 || abs(uKickR) > 0.001 || abs(uWalkL) > 0.001 || abs(uWalkR) > 0.001 || abs(uKneeL) > 0.001 || abs(uKneeR) > 0.001);
}

vec2 hips(vec2 q) {
  // Decoupled Live2D chest breathing lift & subtle shoulder shrug
  vec2 chestC = vec2(uAxis, uNeck.y + 44.0 * uRk);
  float chestW = smoothstep(82.0 * uRk, 12.0 * uRk, length((q - chestC) * vec2(0.85, 1.0)));
  if (abs(uBreath) > 0.0005) {
    q.y += uBreath * 2.5 * uRk * chestW;
    q.x = uAxis + (q.x - uAxis) / (1.0 + uBreath * 0.017 * chestW);
  }
  if (abs(uShrug) > 0.0005) {
    float shW = smoothstep(uNeck.y + 67.0 * uRk, uNeck.y + 10.0 * uRk, q.y) * smoothstep(22.0 * uRk, 56.0 * uRk, abs(q.x - uAxis));
    q.y += uShrug * 5.2 * uRk * shW;
  }
  // Organic contrapposto: decoupled pelvis shift, ribcage counter-tilt, shoulder roll & torso twist
  if (abs(uPelvisX) > 0.001) {
    float pelvW = smoothstep(uKneeY + 18.0 * uRk, uHipY + 8.0 * uRk, q.y) * smoothstep(uNeck.y + 14.0 * uRk, uHipY - 12.0 * uRk, q.y);
    q.x -= uPelvisX * uRk * pelvW;
  }
  if (abs(uRibTilt) > 0.0005) {
    float ribW = smoothstep(uHipY + 26.0 * uRk, uNeck.y + 40.0 * uRk, q.y) * smoothstep(uNeck.y - 24.0 * uRk, uNeck.y + 22.0 * uRk, q.y);
    q = rot(q, vec2(uAxis, mix(uHipY, uNeck.y, 0.35)), -uRibTilt * ribW);
  }
  if (abs(uShoulderRoll) > 0.0005) {
    float srY = smoothstep(uNeck.y + 82.0 * uRk, uNeck.y + 20.0 * uRk, q.y) * smoothstep(uNeck.y - 12.0 * uRk, uNeck.y + 20.0 * uRk, q.y);
    float side = clamp((q.x - uAxis) / (46.0 * uRk), -1.2, 1.2);
    q.y += uShoulderRoll * 5.4 * uRk * side * srY;
  }
  if (abs(uTorsoTwist) > 0.0005) {
    float twW = smoothstep(uHipY + 28.0 * uRk, uNeck.y + 18.0 * uRk, q.y) * smoothstep(uNeck.y - 16.0 * uRk, uNeck.y + 24.0 * uRk, q.y);
    q.x -= uTorsoTwist * 5.0 * uRk * twW;
  }
  // Soft seamless Gaussian sleeve-drift weights for armEnable: 0 outfits (zero cutout seams!)
  if (uArmEnable < 0.5 && (abs(uArmL) > 0.001 || abs(uArmR) > 0.001 || abs(uBreath) > 0.001)) {
    vec2 slC = vec2(uShL.x - 10.0 * uRk, uShL.y + 68.0 * uRk);
    vec2 srC = vec2(uShR.x + 10.0 * uRk, uShR.y + 68.0 * uRk);
    vec2 dl = (q - slC) / vec2(34.0 * uRk, 78.0 * uRk);
    vec2 dr = (q - srC) / vec2(34.0 * uRk, 78.0 * uRk);
    float wL = exp(-dot(dl, dl)) * smoothstep(uAxis - 8.0 * uRk, uShL.x - 2.0 * uRk, q.x);
    float wR = exp(-dot(dr, dr)) * smoothstep(uAxis + 8.0 * uRk, uShR.x + 2.0 * uRk, q.x);
    float armSwayL = uArmL * 14.0 + uBreath * 2.2;
    float armSwayR = uArmR * 14.0 + uBreath * 2.2;
    q.y += (wL * armSwayL + wR * armSwayR) * uRk * 0.65;
    q.x += (wL * (uArmL * 9.0 + uBreath * 1.4) - wR * (uArmR * 9.0 + uBreath * 1.4)) * uRk * 0.55;
  }
  if (abs(uBend) > 0.0005) {
    q = rot(q, vec2(uAxis, uHipY), -uBend * smoothstep(uHipY - 18.0 * uRk, uHipY + 14.0 * uRk, q.y));
  }
  if (abs(uCoatSway) > 0.001 && q.y > uHipY + 8.0 * uRk) {
    float cw = smoothstep(uHipY + 8.0 * uRk, uKneeY + 42.0 * uRk, q.y);
    q.x -= uCoatSway * uRk * cw;
  }
  if (uBreeze > 0.001 && q.y > uNeck.y + 18.0 * uRk && q.y < uKneeY + 10.0 * uRk) {
    float hemW = smoothstep(uNeck.y + 18.0 * uRk, uSitHip, q.y) * smoothstep(20.0 * uRk, 62.0 * uRk, abs(q.x - uAxis));
    q.x -= uBreeze * uRk * hemW * (3.2 + 2.4 * sin(q.y * 0.065 / uRk - uTime * 5.2));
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
  float headMask = smoothstep(uNeck.y + 16.0 * uRk, uNeck.y - 10.0 * uRk, q.y);
  float tips = smoothstep(24.0 * uRk, 42.0 * uRk, abs(q.x - uAxis)) * smoothstep(uNeck.y + 50.0 * uRk, uNeck.y + 8.0 * uRk, q.y);
  q = rot(q, uNeck, -uHead * max(headMask, tips));

  // Live2D-style 3D head parallax (face shifts softly vs back hair!)
  if (abs(uHeadTurn) > 0.001 || abs(uHeadNod) > 0.001) {
    float faceCore = smoothstep(42.0 * uRk, 12.0 * uRk, length(q - uFace)) * headMask;
    float hairOuter = smoothstep(20.0 * uRk, 48.0 * uRk, length(q - uFace)) * headMask;
    q.x -= uHeadTurn * uRk * (faceCore * 3.8 - hairOuter * 1.4);
    q.y -= uHeadNod * uRk * (faceCore * 3.2 - hairOuter * 0.9);
  }
  if (uRig.z < 0.5) return q;

  if (uMane != 0.0) {
    vec2 maneC = vec2(uFace.x, uFace.y - 20.0 * uRk);
    vec2 d = q - maneC;
    float spikes = 0.65 + 0.7 * vnoise(vec2(atan(d.y, d.x) * 3.0, 3.0));
    float w = smoothstep(uNeck.y + 44.0 * uRk, uNeck.y - 82.0 * uRk, q.y) * smoothstep(22.0 * uRk, 42.0 * uRk, distance(q, uFace));
    q = maneC + d / (1.0 + uMane * w * 0.24 * spikes);
  }

  float hw = smoothstep(uNeck.y + 34.0 * uRk, uNeck.y - 114.0 * uRk, q.y) * smoothstep(22.0 * uRk, 39.0 * uRk, distance(q, uFace));
  float breezeHair = uBreeze * 5.2 * (0.6 + 0.4 * sin(q.y * 0.08 / uRk - uTime * 6.4));
  q.x -= (uHair + breezeHair) * uRk * hw * (0.65 + 0.35 * sin(q.y * 0.048 / uRk));
  q.y -= uHair * uRk * 0.18 * hw * sin(q.x * 0.045 / uRk);
  return q;
}

vec4 rig(vec2 q) {
  vec2 qL = armLeft(q), qR = armRight(q);
  vec4 l = armL(qL) > 0.0 ? cel(qL) : vec4(0.0);
  vec4 r = armR(qR) > 0.0 ? cel(qR) : vec4(0.0);
  vec4 arms = l + r * (1.0 - l.a);
  vec4 b = torso(bend(q));
  bool joint = uRig.x > 0.5 && (distance(q, uShL) < 20.0 * uRk || distance(q, uShR) < 20.0 * uRk);
  if (joint || uArmEnable < 0.5) return b + arms * (1.0 - b.a);
  return arms + b * (1.0 - arms.a);
}

float rigAlpha(vec2 q) { return rig(q).a; }

vec2 settle(vec2 p) {
  vec2 q = p;
  q.x = uAxis + (q.x - uAxis) / max(1.0 - uCollapse, 0.025);
  q.y = uSize.y * 0.5 + (q.y - uSize.y * 0.5) / (1.0 + uCollapse * 0.4);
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
  if (uFerroWarp >= 0.995) discard;
  vec2 p = vPx;
  if (uDissolve > 0.0) {
    vec2 g = rot(p, vec2(uAxis, uSize.y * 0.5), 0.55);
    vec2 cell = floor(g / vec2(18.0, 11.0));
    if (hash(cell + floor(uGlitchSeed)) < uDissolve) discard;
  }
  if (uFerroWarp > 0.60) {
    float pinch = smoothstep(0.60, 0.98, uFerroWarp);
    float p2 = pinch * pinch;
    float safeRk = max(uRk, 0.25);
    vec2 core = vec2(uAxis, uHipY);
    vec2 d = p - core;
    float dir = uWarpDir < 0.0 ? -1.0 : 1.0;
    float xScale = max(1.0 - p2 * 0.72, 0.24);
    float yScale = mix(1.0 + pinch * 0.16, 0.68, smoothstep(0.80, 1.0, uFerroWarp));
    float ripple = sin(d.y * 0.055 / safeRk - uTime * 9.0 * dir) * 3.5 * safeRk * pinch;
    p.x = core.x + (d.x + ripple) / xScale;
    p.y = core.y + d.y / max(yScale, 0.25);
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
  if (uMisregLen > 0.01) {
    float rim = rigAlpha(q - uMisreg) * (1.0 - a);
    col += uRim * rim * 0.78;
    a += rim * 0.78;
  }
  if (uFerroWarp > 0.001 && a > 0.001) {
    float w = clamp(uFerroWarp, 0.0, 1.0);
    float dir = uWarpDir < 0.0 ? -1.0 : 1.0;
    float safeRk = max(uRk, 0.25);
    float invRk = 1.0 / safeRk;

    // Screen-space crisp hex nanites + organic ferrofluid wave
    vec4 hx = hexCell(vPx * (0.068 * invRk));
    float cellRnd = hash(floor(hx.zw * vec2(2.0, 1.1547005) + 0.5));
    float hexLine = smoothstep(0.40, 0.485, hx.y);

    float f0 = ferroField(vPx, uTime, dir);
    float distort = (f0 * 0.14 + (cellRnd - 0.5) * 0.075) * smoothstep(0.0, 0.06, w);

    // Bottom-to-top sweep in both directions (yUp = 0 at feet, 1 at head)
    float yUp = 1.0 - clamp(p.y / max(uSize.y, 1.0), 0.0, 1.0);
    float front = mix(-0.26, 1.26, dir < 0.0 ? w : (1.0 - w));
    float sd = (dir < 0.0 ? (yUp - front) : (front - yUp)) + distort;

    float keepMask = smoothstep(-0.012, 0.014, sd) * (1.0 - smoothstep(0.90, 0.985, w));
    if (keepMask <= 0.001) {
      col = vec3(0.0);
      a = 0.0;
    } else {
      // Finite-difference liquid-metal normal + 3D body curvature (matches atelier_ferro.js)
      float eps = 2.6 * safeRk;
      float fx = ferroField(vPx + vec2(eps, 0.0), uTime, dir);
      float fy = ferroField(vPx + vec2(0.0, eps), uTime, dir);
      float bodyCurveX = clamp((vPx.x - uAxis) / max(uSize.x * 0.32, 1.0), -0.85, 0.85);
      vec3 nrm = normalize(vec3((f0 - fx) * 3.8 + bodyCurveX * 0.55, (f0 - fy) * 3.8, 0.72));
      vec3 viewDir = vec3(0.0, 0.0, 1.0);
      float ndv = clamp(dot(nrm, viewDir), 0.0, 1.0);
      vec3 refDir = reflect(-viewDir, nrm);

      // Glossy obsidian-mercury reflection with studio softboxes & tight specular
      float up = smoothstep(-0.7, 0.85, refDir.y);
      vec3 obsidianBase = mix(vec3(0.025, 0.020, 0.042), vec3(0.14, 0.12, 0.20), up);
      float keySpec = pow(max(dot(refDir, normalize(vec3(-0.45, 0.55, 0.70))), 0.0001), 48.0);
      float sharpSpec = pow(max(dot(refDir, normalize(vec3(-0.42, 0.58, 0.69))), 0.0001), 180.0);
      float stripSpec = smoothstep(0.55, 0.92, abs(refDir.x)) * (1.0 - smoothstep(0.35, 0.85, abs(refDir.y)));
      float fresnel = 0.06 + 0.94 * pow(max(1.0 - ndv, 0.0001), 3.6);

      vec3 ferroRgb = obsidianBase * (0.45 + 0.55 * fresnel);
      ferroRgb += uRim * (fresnel * 0.82 + stripSpec * 0.55);
      ferroRgb += uAccent * (keySpec * 0.75 + stripSpec * 0.25);
      ferroRgb += vec3(1.0, 0.97, 1.05) * sharpSpec * 1.45;
      float hexEtch = hexLine * smoothstep(0.01, 0.14, sd) * (1.0 - smoothstep(0.11, 0.21, sd));
      ferroRgb += mix(uRim, uAccent, 0.55) * hexEtch * 0.95;
      ferroRgb = 1.0 - exp(-ferroRgb * 1.35);

      // Unpremultiply safely, blend outfit -> ferrofluid -> plasma meniscus, re-premultiply
      vec3 baseRgb = col / max(a, 0.0001);
      float metalMix = 1.0 - smoothstep(0.038, 0.155, sd);
      metalMix = max(metalMix, smoothstep(0.68, 0.88, w) * 0.92);
      float ed = (sd - 0.012) * 28.0;
      float edgeBand = exp(-ed * ed);
      float preHexGlow = hexLine * (1.0 - smoothstep(0.09, 0.22, sd)) * smoothstep(0.02, 0.09, sd);

      vec3 finalRgb = mix(baseRgb, ferroRgb, clamp(metalMix, 0.0, 1.0));
      finalRgb += mix(uRim, uAccent, 0.48) * (edgeBand * 1.15 + preHexGlow * 0.65);

      float outA = a * keepMask;
      col = finalRgb * outA;
      a = outA;
    }
  }
  gl_FragColor = vec4(col, a) * uAlpha;
}`;

  const UNIFORMS = [
    "uView", "uPad", "uTex", "uSize", "uSeed", "uBoil", "uHair", "uHead", "uMane", "uCoatSway",
    "uHeadTurn", "uHeadNod", "uBreath", "uShrug", "uBreeze", "uTime",
    "uPelvisX", "uRibTilt", "uShoulderRoll", "uTorsoTwist",
    "uArmL", "uArmR", "uLongL", "uLongR", "uArmEnable",
    "uSit", "uBend", "uKickL", "uKickR", "uWalkL", "uWalkR", "uKneeL", "uKneeR",
    "uSmear", "uEcho", "uGlitch", "uGlitchSeed", "uSplit", "uCollapse", "uDissolve",
    "uFerroWarp", "uWarpDir",
    "uSparkle", "uGrade", "uSil", "uMisreg", "uMisregLen", "uRim", "uAccent", "uAlpha", "uPx",
    "uNeck", "uFace", "uShL", "uShR", "uArmDirL", "uArmDirR",
    "uAxis", "uHipY", "uSitHip", "uKneeY", "uLegSplit", "uKneeLx", "uKneeRx", "uLegMinY", "uLegSpanX", "uRk", "uRig",
    "uArmLBox1", "uArmRBox1", "uArmBox2", "uArmBox3"
  ];

  const THEMES = {
    plum: {
      rim: [0.79, 0.64, 0.96], accent: [0.95, 0.85, 0.56], glow: "201,164,245",
      gold: "234,192,91", sage: "139,201,176", rose: "227,130,122",
      paper: "#f7f0df", paperEdge: "#8a64bc", craneA: "#c9a4f5", craneB: "#6f4ca0",
      cupBody: "#211638", cupRim: "#eac05b", bookCover: "#36205c", iv: false
    },
    ivory: {
      rim: [0.29, 0.18, 0.47], accent: [0.96, 0.88, 0.72], glow: "74,46,120",
      gold: "140,100,20", sage: "37,100,80", rose: "154,56,70",
      paper: "#faf6ee", paperEdge: "#6f52a0", craneA: "#6f52a0", craneB: "#331d59",
      cupBody: "#f2ecdf", cupRim: "#8c6414", bookCover: "#4a2e78", iv: true
    },
    solarcore: {
      rim: [0.84, 0.68, 0.97], accent: [0.96, 0.76, 0.32], glow: "244,193,82",
      gold: "244,193,82", sage: "140,199,189", rose: "232,124,100",
      paper: "#fdf2dc", paperEdge: "#c28e2b", craneA: "#f4c152", craneB: "#9c6ec4",
      cupBody: "#2b1630", cupRim: "#f4c152", bookCover: "#3a1e40", iv: false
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
    return { glc, gl, u, textures: new WeakMap(), texKeys: new WeakMap(), lastRigKey: "", lastTex: null };
  }

  let glState = null;

  function ensureTexture(state, image) {
    const key = (image.src || "") + "#" + SPRITE.version;
    let tex = state.textures.get(image);
    const prevKey = state.texKeys.get(image);
    const { gl } = state;
    if (!tex) {
      tex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      state.textures.set(image, tex);
    }
    if (prevKey !== key && image.complete && image.naturalWidth) {
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image);
      state.texKeys.set(image, key);
    }
    return tex;
  }

  /* ---------- Pre-baked zero-blur glow sprites (replaces expensive CPU shadowBlur) ---------- */
  const _glowSprites = new Map();
  function getGlowSprite(rgb) {
    let sp = _glowSprites.get(rgb);
    if (sp) return sp;
    if (typeof document === "undefined") return null;
    const c = document.createElement("canvas");
    c.width = c.height = 64;
    const g = c.getContext && c.getContext("2d");
    if (!g) return null;
    const rg = g.createRadialGradient(32, 32, 0, 32, 32, 32);
    rg.addColorStop(0, `rgba(${rgb},0.85)`);
    rg.addColorStop(0.45, `rgba(${rgb},0.35)`);
    rg.addColorStop(1, `rgba(${rgb},0)`);
    g.fillStyle = rg;
    g.fillRect(0, 0, 64, 64);
    _glowSprites.set(rgb, c);
    return c;
  }
  function drawGlowHalo(ctx, x, y, r, rgb, alpha) {
    if (alpha <= 0.01 || r <= 0.5) return;
    const sp = getGlowSprite(rgb);
    if (!sp) return;
    const prev = ctx.globalAlpha;
    ctx.globalAlpha = prev * alpha;
    ctx.drawImage(sp, x - r, y - r, r * 2, r * 2);
    ctx.globalAlpha = prev;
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
    drawGlowHalo(ctx, 1, -2, 22, th.glow, 0.52);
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
    drawGlowHalo(ctx, 0, 0, 17, th.glow, 0.30);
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
    drawGlowHalo(ctx, 0, 1, 24, th.gold, 0.38);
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
    drawGlowHalo(ctx, 0, 1, 29, th.glow, 0.44);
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

  /* ---------- Ferrofluid / Nanotech Teleport VFX (Deterministic 2D Canvas Layers) ---------- */
  const smoothstepJS = (e0, e1, x) => {
    const u = clamp((x - e0) / (e1 - e0), 0, 1);
    return u * u * (3 - 2 * u);
  };

  function makeFerroRng(seed) {
    return () => {
      seed |= 0;
      seed = (seed + 0x6d2b79f5) | 0;
      let x = Math.imul(seed ^ (seed >>> 15), 1 | seed);
      x = (x + Math.imul(x ^ (x >>> 7), 61 | x)) ^ x;
      return ((x ^ (x >>> 14)) >>> 0) / 4294967296;
    };
  }

  const FERRO_VFX = (() => {
    const R = makeFerroRng(42071);
    const drops = Array.from({ length: 22 }, (_, i) => {
      const yFrac = 0.08 + (i / 21) * 0.84 + (R() - 0.5) * 0.04;
      const bodyW = yFrac < 0.24 ? 54 : yFrac < 0.52 ? 78 : yFrac < 0.82 ? 96 : 58;
      const side = i % 2 === 0 ? -1 : 1;
      return {
        yFrac: clamp(yFrac, 0.06, 0.94),
        xOff: side * (16 + R() * bodyW),
        r: 2.6 + R() * 3.8,
        phase: R() * TAU,
        swirl: (0.9 + R() * 1.1) * (R() < 0.5 ? 1 : -1),
        arcAmp: 18 + R() * 34,
        jitter: (R() - 0.5) * 0.10,
        gold: i % 3 === 0,
      };
    });
    const hexes = Array.from({ length: 16 }, (_, i) => {
      const yFrac = 0.09 + (i / 15) * 0.82;
      const side = i % 2 === 0 ? 1 : -1;
      return {
        yFrac,
        xOff: side * (22 + R() * 88),
        r: 4.5 + R() * 5.2,
        phase: R() * TAU,
        rotSpd: (0.8 + R() * 1.4) * (R() < 0.5 ? 1 : -1),
        jitter: (R() - 0.5) * 0.09,
        gold: i % 2 === 0,
      };
    });
    const spikes = Array.from({ length: 18 }, (_, i) => ({
      ang: (i / 18) * TAU,
      ph: R() * TAU,
      freq: 5.5 + R() * 4.5,
      amp: 0.72 + R() * 0.52,
    }));
    const sats = Array.from({ length: 5 }, (_, i) => ({
      ang: (i / 5) * TAU + R() * 0.4,
      spd: (1.5 + R() * 1.1) * (i % 2 ? -1 : 1),
      dist: 1.52 + R() * 0.42,
      r: 0.14 + R() * 0.09,
      ph: R() * TAU,
    }));
    return { drops, hexes, spikes, sats };
  })();

  function ferroPalette(th) {
    if (th.iv) {
      return {
        orbStops: ["#887aa3", "#362b4f", "#181226", "#0d0a16"],
        poolStops: ["rgba(34,25,56,0.82)", "rgba(22,16,38,0.70)", "rgba(22,16,38,0)"],
        dropHi: "#5a4d78", dropLo: "#120d1e",
        spec: "rgba(255,250,242,0.96)",
        add: false,
      };
    }
    if (th.rim[0] < 0.5) {
      return {
        orbStops: ["#76d4eb", "#183b54", "#091a2b", "#030b14"],
        poolStops: ["rgba(10,34,50,0.92)", "rgba(4,16,26,0.86)", "rgba(4,16,26,0)"],
        dropHi: "#397a99", dropLo: "#05121d",
        spec: "rgba(234,252,255,0.97)",
        add: true,
      };
    }
    return {
      orbStops: ["#7762a3", "#251a40", "#0d0818", "#05030b"],
      poolStops: ["rgba(24,15,42,0.92)", "rgba(10,6,18,0.88)", "rgba(10,6,18,0)"],
      dropHi: "#4c3b73", dropLo: "#090612",
      spec: "rgba(248,242,255,0.97)",
      add: true,
    };
  }

  function drawHexWire(ctx, x, y, r, rot) {
    ctx.beginPath();
    for (let i = 0; i < 6; i++) {
      const a = rot + (i / 6) * TAU;
      const px = x + Math.cos(a) * r, py = y + Math.sin(a) * r;
      if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
    }
    ctx.closePath();
  }

  function drawFerroWarpBack(ctx, rig, ox, oy, fitScale, t, s, th) {
    const fw = clamp(s.ferroWarp || 0, 0, 1);
    if (fw <= 0.001 || fw >= 0.999 || s.alpha <= 0.005) return;
    const dir = (s.warpDir != null && s.warpDir > 0) ? 1 : -1;
    const rk = rig.rk || 1;
    const pal = ferroPalette(th);

    const coreX = ox + (rig.pad + rig.axis) * fitScale;
    const coreY = oy + (rig.pad + rig.hipY) * fitScale;
    const feetY = lerp(rig.height - 18 * rk, rig.sitHip + 24 * rk, clamp(s.sit || 0, 0, 1));
    const poolY = oy + (rig.pad + feetY) * fitScale;

    const poolEnv = Math.pow(Math.sin(fw * Math.PI), 0.72);
    const rx = (84 + 34 * poolEnv) * rk * fitScale * (0.35 + 0.65 * poolEnv);
    const ry = rx * 0.25;

    ctx.save();
    ctx.globalAlpha = clamp(s.alpha, 0, 1);

    const mg = ctx.createRadialGradient(coreX, poolY, rx * 0.1, coreX, poolY, rx * 1.55);
    mg.addColorStop(0, `rgba(${th.glow},${(pal.add ? 0.36 : 0.22) * poolEnv})`);
    mg.addColorStop(0.55, `rgba(${th.gold},${(pal.add ? 0.14 : 0.10) * poolEnv})`);
    mg.addColorStop(1, `rgba(${th.glow},0)`);
    ctx.fillStyle = mg;
    ctx.beginPath();
    ctx.ellipse(coreX, poolY, rx * 1.55, ry * 2.1, 0, 0, TAU);
    ctx.fill();

    const N = 28;
    ctx.beginPath();
    for (let i = 0; i <= N; i++) {
      const a = (i / N) * TAU;
      const lobe = 1 + 0.075 * Math.sin(a * 7 + t * 4.2 * dir) + 0.045 * Math.cos(a * 11 - t * 6.0);
      const px = coreX + Math.cos(a) * rx * lobe;
      const py = poolY + Math.sin(a) * ry * lobe;
      if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
    }
    ctx.closePath();
    const pg = ctx.createRadialGradient(coreX - rx * 0.18, poolY - ry * 0.22, rx * 0.05, coreX, poolY, rx * 1.08);
    pg.addColorStop(0, pal.poolStops[0]);
    pg.addColorStop(0.72, pal.poolStops[1]);
    pg.addColorStop(1, pal.poolStops[2]);
    ctx.fillStyle = pg;
    ctx.fill();

    ctx.strokeStyle = pal.spec;
    ctx.globalAlpha = clamp(s.alpha, 0, 1) * 0.42 * poolEnv;
    ctx.lineWidth = Math.max(1.0, 1.5 * s.dpr);
    ctx.beginPath();
    ctx.ellipse(coreX - rx * 0.12, poolY - ry * 0.12, rx * 0.62, ry * 0.48, -0.05, Math.PI * 1.08, Math.PI * 1.72);
    ctx.stroke();

    ctx.save();
    if (pal.add) ctx.globalCompositeOperation = "lighter";
    ctx.globalAlpha = clamp(s.alpha, 0, 1) * (0.85 * poolEnv);
    ctx.strokeStyle = `rgba(${th.glow},0.82)`;
    ctx.lineWidth = Math.max(1.0, 1.4 * s.dpr);
    ctx.beginPath();
    ctx.ellipse(coreX, poolY, rx * 1.06, ry * 1.12, 0, 0, TAU);
    ctx.stroke();

    ctx.strokeStyle = `rgba(${th.gold},0.78)`;
    ctx.lineWidth = Math.max(0.85, 1.1 * s.dpr);
    ctx.setLineDash([5 * s.dpr, 5 * s.dpr]);
    ctx.lineDashOffset = -t * 28 * dir * s.dpr;
    ctx.beginPath();
    ctx.ellipse(coreX, poolY, rx * 1.24, ry * 1.32, 0, 0, TAU);
    ctx.stroke();
    ctx.setLineDash([]);

    for (let i = 0; i < 6; i++) {
      const a = (i / 6) * TAU + t * 1.15 * dir;
      const nx = coreX + Math.cos(a) * rx * 1.24;
      const ny = poolY + Math.sin(a) * ry * 1.32;
      ctx.fillStyle = `rgba(${i % 2 ? th.gold : th.glow},0.92)`;
      ctx.beginPath();
      ctx.arc(nx, ny, 2.0 * s.dpr, 0, TAU);
      ctx.fill();
    }

    if (dir > 0 && fw > 0.42 && fw < 0.96) {
      const sp = clamp((0.96 - fw) / 0.54, 0, 1);
      const swRx = rx * (0.7 + sp * 1.45);
      const swRy = ry * (0.7 + sp * 1.55);
      ctx.strokeStyle = `rgba(${th.gold},${(1 - sp) * 0.72})`;
      ctx.lineWidth = Math.max(1.0, (2.2 - sp * 1.4) * s.dpr);
      ctx.beginPath();
      ctx.ellipse(coreX, poolY, swRx, swRy, 0, 0, TAU);
      ctx.stroke();
    }

    const colEnv = smoothstepJS(0.30, 0.65, fw) * (1 - smoothstepJS(0.88, 0.985, fw));
    if (colEnv > 0.01) {
      const colW = (34 - 16 * smoothstepJS(0.65, 0.95, fw)) * rk * fitScale;
      const cg = ctx.createLinearGradient(coreX, poolY, coreX, coreY - 120 * rk * fitScale);
      cg.addColorStop(0, `rgba(${th.glow},${0.28 * colEnv})`);
      cg.addColorStop(0.55, `rgba(${th.gold},${0.20 * colEnv})`);
      cg.addColorStop(1, `rgba(${th.glow},0)`);
      ctx.fillStyle = cg;
      ctx.beginPath();
      ctx.moveTo(coreX - colW * 1.15, poolY);
      ctx.quadraticCurveTo(coreX - colW * 0.42, coreY, coreX, coreY - 118 * rk * fitScale);
      ctx.quadraticCurveTo(coreX + colW * 0.42, coreY, coreX + colW * 1.15, poolY);
      ctx.closePath();
      ctx.fill();
    }
    ctx.restore();
    ctx.restore();
  }

  function drawFerroWarpFront(ctx, rig, ox, oy, fitScale, t, s, th) {
    const fw = clamp(s.ferroWarp || 0, 0, 1);
    if (fw <= 0.001 || fw >= 0.999 || s.alpha <= 0.005) return;
    const dir = (s.warpDir != null && s.warpDir > 0) ? 1 : -1;
    const rk = rig.rk || 1;
    const pal = ferroPalette(th);

    const coreX = ox + (rig.pad + rig.axis) * fitScale;
    const coreY = oy + (rig.pad + rig.hipY - 8 * rk * smoothstepJS(0.55, 0.92, fw)) * fitScale;
    const baseAlpha = clamp(s.alpha, 0, 1);
    const prog = dir < 0 ? fw : (1 - fw);

    ctx.save();

    for (let i = 0; i < FERRO_VFX.drops.length; i++) {
      const d = FERRO_VFX.drops[i];
      const yUp = 1 - d.yFrac;
      const startP = clamp(yUp * 0.56 + d.jitter, 0.02, 0.62);
      const u = clamp((prog - startP) / 0.36, 0, 1);
      if (u <= 0.005 || u >= 0.995) continue;

      const bodyX = coreX + d.xOff * rk * fitScale;
      const bodyY = oy + (rig.pad + d.yFrac * rig.height) * fitScale;
      const k = dir < 0 ? (u * u * (3 - 2 * u)) : Math.pow(1 - u, 2.2);
      const spiralEnv = Math.sin(u * Math.PI);
      const spiralAng = d.phase + u * 4.2 * d.swirl + t * 2.2 * dir;
      const sx = lerp(bodyX, coreX, k) + Math.cos(spiralAng) * d.arcAmp * rk * fitScale * spiralEnv * 0.45;
      const sy = lerp(bodyY, coreY, k) + Math.sin(spiralAng) * d.arcAmp * rk * fitScale * spiralEnv * 0.25;

      const rad = d.r * rk * fitScale * (0.45 + 0.72 * spiralEnv) * (1 - 0.35 * k);
      if (rad < 0.6) continue;

      const vx = (dir < 0 ? (coreX - bodyX) : (bodyX - coreX));
      const vy = (dir < 0 ? (coreY - bodyY) : (bodyY - coreY));
      const ang = Math.atan2(vy, vx);

      ctx.save();
      ctx.globalAlpha = baseAlpha * Math.min(1, spiralEnv * 1.65);
      ctx.translate(sx, sy);
      ctx.rotate(ang);
      ctx.scale(1 + 0.42 * spiralEnv, 1 - 0.16 * spiralEnv);

      const dg = ctx.createRadialGradient(-rad * 0.32, -rad * 0.32, rad * 0.1, 0, 0, rad);
      dg.addColorStop(0, pal.dropHi);
      dg.addColorStop(0.55, pal.dropLo);
      dg.addColorStop(1, "#030208");
      ctx.fillStyle = dg;
      ctx.beginPath();
      ctx.arc(0, 0, rad, 0, TAU);
      ctx.fill();

      ctx.strokeStyle = `rgba(${d.gold ? th.gold : th.glow},0.88)`;
      ctx.lineWidth = Math.max(0.75, 0.95 * s.dpr);
      ctx.stroke();

      ctx.fillStyle = pal.spec;
      ctx.beginPath();
      ctx.arc(-rad * 0.30, -rad * 0.30, Math.max(0.7, rad * 0.26), 0, TAU);
      ctx.fill();
      ctx.restore();
    }

    ctx.save();
    if (pal.add) ctx.globalCompositeOperation = "lighter";
    for (let i = 0; i < FERRO_VFX.hexes.length; i++) {
      const h = FERRO_VFX.hexes[i];
      const yUp = 1 - h.yFrac;
      const startP = clamp(yUp * 0.58 + h.jitter, 0.01, 0.64);
      const u = clamp((prog - startP) / 0.32, 0, 1);
      if (u <= 0.01 || u >= 0.99) continue;

      const bodyX = coreX + h.xOff * rk * fitScale;
      const bodyY = oy + (rig.pad + h.yFrac * rig.height) * fitScale;
      const k = dir < 0 ? (u * u * 0.78) : ((1 - u) * (1 - u) * 0.78);
      const env = Math.sin(u * Math.PI);
      const hx = lerp(bodyX, coreX, k) + Math.sin(t * 3.4 + h.phase) * 10 * rk * fitScale * env;
      const hy = lerp(bodyY, coreY, k) - (dir < 0 ? u : (1 - u)) * 18 * rk * fitScale;
      const hr = h.r * rk * fitScale * (0.55 + 0.65 * env);

      ctx.globalAlpha = baseAlpha * env * 0.88;
      drawHexWire(ctx, hx, hy, hr, h.phase + t * h.rotSpd);
      ctx.fillStyle = `rgba(${h.gold ? th.gold : th.glow},0.14)`;
      ctx.fill();
      ctx.strokeStyle = `rgba(${h.gold ? th.gold : th.glow},0.92)`;
      ctx.lineWidth = Math.max(0.8, 1.05 * s.dpr);
      ctx.stroke();
    }
    ctx.restore();

    const coreEnv = smoothstepJS(0.42, 0.72, fw) * (1 - smoothstepJS(0.84, 0.975, fw));
    if (coreEnv > 0.005) {
      const baseR = (10 + 30 * coreEnv) * rk * fitScale;
      const rot = t * 1.15 * dir;

      ctx.save();
      if (pal.add) ctx.globalCompositeOperation = "lighter";
      ctx.globalAlpha = baseAlpha * coreEnv * 0.85;
      const hg = ctx.createRadialGradient(coreX, coreY, baseR * 0.35, coreX, coreY, baseR * 2.55);
      hg.addColorStop(0, `rgba(${th.glow},${pal.add ? 0.55 : 0.34})`);
      hg.addColorStop(0.48, `rgba(${th.gold},${pal.add ? 0.22 : 0.14})`);
      hg.addColorStop(1, `rgba(${th.glow},0)`);
      ctx.fillStyle = hg;
      ctx.beginPath();
      ctx.arc(coreX, coreY, baseR * 2.55, 0, TAU);
      ctx.fill();

      if (dir > 0 && fw > 0.54 && fw < 0.94) {
        const bp = clamp((0.94 - fw) / 0.40, 0, 1);
        ctx.strokeStyle = `rgba(${th.gold},${(1 - bp) * 0.85})`;
        ctx.lineWidth = Math.max(1.0, (2.4 - bp * 1.6) * s.dpr);
        ctx.beginPath();
        ctx.arc(coreX, coreY, baseR * (1.05 + bp * 2.2), 0, TAU);
        ctx.stroke();
      }
      ctx.restore();

      ctx.save();
      ctx.globalAlpha = baseAlpha * coreEnv;
      for (let i = 0; i < FERRO_VFX.sats.length; i++) {
        const st = FERRO_VFX.sats[i];
        const a = st.ang + t * st.spd * dir;
        const dist = baseR * (st.dist + 0.18 * Math.sin(t * 3.8 + st.ph));
        const sx = coreX + Math.cos(a) * dist;
        const sy = coreY + Math.sin(a) * dist;
        const sr = Math.max(1.6, baseR * st.r);

        if (dist < baseR * 1.82) {
          const mx = (coreX + sx) * 0.5, my = (coreY + sy) * 0.5;
          const nx = -Math.sin(a), ny = Math.cos(a);
          const w0 = sr * 0.72, wMid = sr * 0.22;
          ctx.fillStyle = pal.dropLo;
          ctx.beginPath();
          ctx.moveTo(coreX + Math.cos(a) * baseR * 0.78 + nx * w0, coreY + Math.sin(a) * baseR * 0.78 + ny * w0);
          ctx.quadraticCurveTo(mx + nx * wMid, my + ny * wMid, sx + nx * sr * 0.55, sy + ny * sr * 0.55);
          ctx.lineTo(sx - nx * sr * 0.55, sy - ny * sr * 0.55);
          ctx.quadraticCurveTo(mx - nx * wMid, my - ny * wMid, coreX + Math.cos(a) * baseR * 0.78 - nx * w0, coreY + Math.sin(a) * baseR * 0.78 - ny * w0);
          ctx.closePath();
          ctx.fill();
        }

        const sg = ctx.createRadialGradient(sx - sr * 0.3, sy - sr * 0.3, sr * 0.1, sx, sy, sr);
        sg.addColorStop(0, pal.dropHi);
        sg.addColorStop(0.6, pal.dropLo);
        sg.addColorStop(1, "#030208");
        ctx.fillStyle = sg;
        ctx.beginPath();
        ctx.arc(sx, sy, sr, 0, TAU);
        ctx.fill();
        ctx.fillStyle = pal.spec;
        ctx.beginPath();
        ctx.arc(sx - sr * 0.28, sy - sr * 0.28, Math.max(0.7, sr * 0.28), 0, TAU);
        ctx.fill();
      }

      const spk = FERRO_VFX.spikes;
      const nSpk = spk.length;
      const pts = [];
      for (let i = 0; i < nSpk; i++) {
        const aTip = spk[i].ang + rot;
        const aVal = aTip + (TAU / nSpk) * 0.5;
        const osc = 0.5 + 0.5 * Math.sin(t * spk[i].freq + spk[i].ph);
        const rTip = baseR * (1.14 + (0.24 + 0.26 * osc) * spk[i].amp * (0.55 + 0.45 * coreEnv));
        const rVal = baseR * (0.83 + 0.05 * Math.cos(t * 3.2 + spk[i].ph));
        pts.push([coreX + Math.cos(aTip) * rTip, coreY + Math.sin(aTip) * rTip]);
        pts.push([coreX + Math.cos(aVal) * rVal, coreY + Math.sin(aVal) * rVal]);
      }

      ctx.beginPath();
      const total = pts.length;
      const last = pts[total - 1], first = pts[0];
      ctx.moveTo((last[0] + first[0]) * 0.5, (last[1] + first[1]) * 0.5);
      for (let i = 0; i < total; i++) {
        const curP = pts[i], nxtP = pts[(i + 1) % total];
        ctx.quadraticCurveTo(curP[0], curP[1], (curP[0] + nxtP[0]) * 0.5, (curP[1] + nxtP[1]) * 0.5);
      }
      ctx.closePath();

      // Soft concentric translucent glow layers behind the orb (zero CPU shadowBlur!)
      drawGlowHalo(ctx, coreX, coreY, baseR * 1.95, th.glow, 0.42 * coreEnv);
      const og = ctx.createRadialGradient(coreX - baseR * 0.34, coreY - baseR * 0.36, baseR * 0.08, coreX, coreY, baseR * 1.48);
      og.addColorStop(0.0, pal.orbStops[0]);
      og.addColorStop(0.32, pal.orbStops[1]);
      og.addColorStop(0.72, pal.orbStops[2]);
      og.addColorStop(1.0, pal.orbStops[3]);
      ctx.fillStyle = og;
      ctx.fill();

      ctx.strokeStyle = `rgba(${th.glow},${0.88 * coreEnv})`;
      ctx.lineWidth = Math.max(1.0, 1.35 * s.dpr);
      ctx.stroke();

      const ig = ctx.createRadialGradient(coreX, coreY, 0, coreX, coreY, baseR * 0.65);
      ig.addColorStop(0, `rgba(${th.gold},${0.32 * coreEnv})`);
      ig.addColorStop(0.55, `rgba(${th.glow},${0.18 * coreEnv})`);
      ig.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = ig;
      ctx.beginPath();
      ctx.arc(coreX, coreY, baseR * 0.65, 0, TAU);
      ctx.fill();

      ctx.fillStyle = pal.spec;
      ctx.globalAlpha = baseAlpha * coreEnv * 0.92;
      ctx.beginPath();
      ctx.ellipse(coreX - baseR * 0.34, coreY - baseR * 0.36, baseR * 0.23, baseR * 0.11, -0.58, 0, TAU);
      ctx.fill();

      ctx.strokeStyle = `rgba(${th.gold},${0.68 * coreEnv})`;
      ctx.lineWidth = Math.max(1.0, 1.5 * s.dpr);
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.arc(coreX, coreY, baseR * 0.72, -0.35, 0.45);
      ctx.stroke();
      ctx.restore();
    }

    if (fw > 0.86 && fw < 0.998) {
      const sp = Math.sin(clamp((fw - 0.86) / 0.138, 0, 1) * Math.PI);
      const sr = (6 + 22 * sp) * rk * fitScale;
      ctx.save();
      if (pal.add) ctx.globalCompositeOperation = "lighter";
      ctx.globalAlpha = baseAlpha * sp;
      const sg = ctx.createRadialGradient(coreX, coreY, 0, coreX, coreY, sr * 1.9);
      sg.addColorStop(0, pal.spec);
      sg.addColorStop(0.35, `rgba(${th.gold},0.85)`);
      sg.addColorStop(0.7, `rgba(${th.glow},0.35)`);
      sg.addColorStop(1, `rgba(${th.glow},0)`);
      ctx.fillStyle = sg;
      ctx.beginPath();
      ctx.arc(coreX, coreY, sr * 1.9, 0, TAU);
      ctx.fill();
      drawStarburst(ctx, coreX, coreY, sr * 0.95, pal.spec);
      ctx.restore();
    }

    ctx.restore();
  }

  /* ---------- 12-Expression Anime Face Overlay + Presence Moods & Visemes ---------- */
  function drawFaceOverlay(ctx, s, th, F, t) {
    const mood = s.sleepy && s.mode === "rest" ? "sleepy" : (s.mood || "calm");
    const expr = (s.expr && s.expr !== "calm") ? s.expr : (mood === "excited" ? "delighted" : mood);
    const skin = F.skin || "#fce0cd";
    const K = F.eyeK || 1;
    const bl = clamp(s.blink, 0, 1);

    // 1. Dynamic rosy cheek blush + shy hatching lines
    const baseBlush =
      expr === "shy" ? 0.95 :
      expr === "delighted" || mood === "excited" ? 0.72 :
      expr === "happy" || expr === "care" || mood === "happy" ? 0.56 :
      expr === "pout" ? 0.62 :
      expr === "tease" || expr === "smug" ? 0.36 : 0;
    const blush = Math.max(s.blush || 0, baseBlush);
    if (blush > 0.04) {
      for (const [cx, cy] of [F.cheekL, F.cheekR]) {
        const rg = ctx.createRadialGradient(cx, cy, 1, cx, cy, 11.5 * K);
        rg.addColorStop(0, `rgba(238,118,148,${0.46 * blush})`);
        rg.addColorStop(1, "rgba(238,118,148,0)");
        ctx.fillStyle = rg;
        ctx.beginPath(); ctx.ellipse(cx, cy, 11.5 * K, 6.4 * K, 0, 0, TAU); ctx.fill();
        if (expr === "shy" || blush > 0.78) {
          ctx.strokeStyle = `rgba(225,96,128,${0.45 * blush})`;
          ctx.lineWidth = 0.85 * K; ctx.lineCap = "round";
          ctx.beginPath();
          for (let k = -1; k <= 1; k++) {
            ctx.moveTo(cx + (k * 3.4 - 1.0) * K, cy + 1.8 * K);
            ctx.lineTo(cx + (k * 3.4 + 1.1) * K, cy - 1.6 * K);
          }
          ctx.stroke();
        }
      }
    }

    // 2. Expressive eyes (12 emotions + presence sad/thinking/sleepy + smooth eyelid closure + micro-saccades + starlight catchlights)
    if (expr === "happy" || expr === "care") {
      for (const [ex, ey] of [F.eyeL, F.eyeR]) {
        ctx.fillStyle = skin;
        ctx.beginPath(); ctx.ellipse(ex, ey, 10.6 * K, 6.2 * K, 0, 0, TAU); ctx.fill();
        ctx.strokeStyle = "#181224"; ctx.lineWidth = 2.0 * K; ctx.lineCap = "round";
        ctx.beginPath();
        if (expr === "care") {
          ctx.moveTo(ex - 8.2 * K, ey + 1.4 * K);
          ctx.quadraticCurveTo(ex, ey - 4.0 * K, ex + 8.2 * K, ey + 1.4 * K);
        } else {
          ctx.moveTo(ex - 8.6 * K, ey + 2.2 * K);
          ctx.quadraticCurveTo(ex, ey - 5.2 * K, ex + 8.6 * K, ey + 2.2 * K);
        }
        ctx.stroke();
      }
    } else if (expr === "smug" || expr === "tease") {
      for (const [ex, ey, side] of [[F.eyeL[0], F.eyeL[1], -1], [F.eyeR[0], F.eyeR[1], 1]]) {
        if (expr === "tease" && side < 0) {
          const gx = clamp(s.lookX, -1, 1) * 1.4 * K, gy = clamp(s.lookY, -1, 1) * 0.9 * K;
          ctx.fillStyle = "rgba(255,254,248,0.85)";
          ctx.beginPath(); ctx.arc(ex - 2.2 * K + gx, ey - 1.8 * K + gy, 1.45 * K, 0, TAU); ctx.fill();
          continue;
        }
        if (expr === "smug") {
          ctx.fillStyle = skin;
          ctx.beginPath(); ctx.ellipse(ex, ey - 2.6 * K, 10.4 * K, 3.6 * K, 0, 0, TAU); ctx.fill();
          ctx.strokeStyle = "#181224"; ctx.lineWidth = 1.9 * K; ctx.lineCap = "round";
          ctx.beginPath();
          ctx.moveTo(ex - 8.4 * K, ey - 1.2 * K);
          ctx.quadraticCurveTo(ex, ey - 0.2 * K, ex + 8.4 * K, ey - 1.8 * K);
          ctx.stroke();
        } else {
          ctx.fillStyle = skin;
          ctx.beginPath(); ctx.ellipse(ex, ey, 10.4 * K, 6.0 * K, 0, 0, TAU); ctx.fill();
          ctx.strokeStyle = "#181224"; ctx.lineWidth = 1.95 * K; ctx.lineCap = "round";
          ctx.beginPath();
          ctx.moveTo(ex - 8.0 * K, ey + 1.6 * K); ctx.quadraticCurveTo(ex, ey - 3.6 * K, ex + 8.0 * K, ey + 1.6 * K);
          ctx.stroke();
        }
      }
    } else if (expr === "sad" && bl <= 0.14) {
      for (const [ex, ey, side] of [[F.eyeL[0], F.eyeL[1], -1], [F.eyeR[0], F.eyeR[1], 1]]) {
        const h = 5.5 * 0.38 * K;
        ctx.save(); ctx.translate(ex, ey); ctx.rotate(-side * 0.22);
        ctx.fillStyle = skin;
        ctx.beginPath(); ctx.ellipse(0, -h * 0.9, 10.5 * K, h * 1.1, 0, 0, TAU); ctx.fill();
        ctx.strokeStyle = "#181224"; ctx.lineWidth = 1.7 * K; ctx.lineCap = "round";
        ctx.beginPath(); ctx.moveTo(-8.5 * K, h * 0.1); ctx.quadraticCurveTo(0, h * 0.35, 8.5 * K, h * 0.1); ctx.stroke();
        ctx.restore();
      }
    } else if (expr === "sleepy" || bl > 0.14) {
      const amt = expr === "sleepy" ? Math.max(bl, 0.72) : bl;
      for (const [ex, ey] of [F.eyeL, F.eyeR]) {
        ctx.fillStyle = skin;
        ctx.beginPath(); ctx.ellipse(ex, ey - (1 - amt) * 1.5 * K, 10.6 * K, 5.6 * amt * K, 0, 0, TAU); ctx.fill();
        ctx.strokeStyle = "#181224"; ctx.lineWidth = 1.9 * K; ctx.lineCap = "round";
        ctx.beginPath();
        ctx.moveTo(ex - 8.5 * K, ey - 0.3 * K);
        ctx.quadraticCurveTo(ex, ey + 3.0 * amt * K, ex + 8.5 * K, ey - 0.3 * K);
        ctx.stroke();
      }
    } else {
      // Awake eyes: smooth cursor + micro-saccade iris highlights & starlight sparkle!
      const gx = clamp(s.lookX, -1, 1) * 1.7 * K + (expr === "shy" ? 2.1 * K : 0);
      const gy = clamp(s.lookY, -1, 1) * 1.1 * K;
      const tw = 0.85 + 0.15 * Math.sin(t * 5.0);
      for (const [ex, ey, side] of [[F.eyeL[0], F.eyeL[1], -1], [F.eyeR[0], F.eyeR[1], 1]]) {
        if (expr === "focused" || expr === "pout" || (expr === "thinking" && side > 0)) {
          ctx.fillStyle = skin;
          ctx.beginPath(); ctx.ellipse(ex, ey - 3.6 * K, 9.8 * K, 2.3 * K, 0, 0, TAU); ctx.fill();
        }
        ctx.fillStyle = "rgba(255,254,248,0.82)";
        ctx.beginPath(); ctx.arc(ex - 2.3 * K + gx, ey - 1.9 * K + gy, 1.45 * tw * K, 0, TAU); ctx.fill();
        ctx.fillStyle = "rgba(255,254,248,0.55)";
        ctx.beginPath(); ctx.arc(ex + 2.0 * K + gx * 0.7, ey + 1.4 * K + gy * 0.6, 0.85 * K, 0, TAU); ctx.fill();
        if (expr === "delighted") {
          drawStarburst(ctx, ex + gx * 0.5, ey + gy * 0.4, 3.0 * tw * K, "rgba(255,244,196,0.92)");
        }
      }
    }

    // 3. Expressive eyebrow accents + calm-face living micro-life
    if (expr === "curious" || expr === "smug" || expr === "alert" || expr === "pout" || expr === "shy" || expr === "focused") {
      ctx.strokeStyle = "#221832"; ctx.lineWidth = 1.35 * K; ctx.lineCap = "round";
      ctx.beginPath();
      if (expr === "pout" || expr === "focused") {
        ctx.moveTo(F.browL[0] - 5.5 * K, F.browL[1] - 0.8 * K); ctx.lineTo(F.browL[0] + 5.5 * K, F.browL[1] + 1.4 * K);
        ctx.moveTo(F.browR[0] - 5.5 * K, F.browR[1] + 1.4 * K); ctx.lineTo(F.browR[0] + 5.5 * K, F.browR[1] - 0.8 * K);
      } else if (expr === "shy") {
        ctx.moveTo(F.browL[0] - 5.5 * K, F.browL[1] + 1.4 * K); ctx.quadraticCurveTo(F.browL[0], F.browL[1] - 0.4 * K, F.browL[0] + 5.5 * K, F.browL[1] - 1.6 * K);
        ctx.moveTo(F.browR[0] - 5.5 * K, F.browR[1] - 1.6 * K); ctx.quadraticCurveTo(F.browR[0], F.browR[1] - 0.4 * K, F.browR[0] + 5.5 * K, F.browR[1] + 1.4 * K);
      } else {
        const lift = (expr === "alert" ? -2.8 : -2.0) * K;
        ctx.moveTo(F.browL[0] - 5.8 * K, F.browL[1] + lift); ctx.quadraticCurveTo(F.browL[0], F.browL[1] + lift - 1.6 * K, F.browL[0] + 5.8 * K, F.browL[1] + lift * 0.4);
        if (expr === "alert") {
          ctx.moveTo(F.browR[0] - 5.8 * K, F.browR[1] + lift * 0.4); ctx.quadraticCurveTo(F.browR[0], F.browR[1] + lift - 1.6 * K, F.browR[0] + 5.8 * K, F.browR[1] + lift);
        }
      }
      ctx.stroke();
    } else if (expr === "calm" && Math.abs(s.microBrow || 0) > 0.04) {
      const mLift = clamp(s.microBrow || 0, -0.5, 1.0) * -1.4 * K;
      ctx.save();
      ctx.globalAlpha *= clamp(0.18 + Math.abs(s.microBrow) * 0.34, 0, 0.52);
      ctx.strokeStyle = "#221832"; ctx.lineWidth = 1.05 * K; ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(F.browL[0] - 5.0 * K, F.browL[1] + mLift * 0.6);
      ctx.quadraticCurveTo(F.browL[0], F.browL[1] + mLift - 0.7 * K, F.browL[0] + 5.0 * K, F.browL[1] + mLift * 0.4);
      ctx.moveTo(F.browR[0] - 5.0 * K, F.browR[1] + mLift * 0.4);
      ctx.quadraticCurveTo(F.browR[0], F.browR[1] + mLift - 0.7 * K, F.browR[0] + 5.0 * K, F.browR[1] + mLift * 0.6);
      ctx.stroke();
      ctx.restore();
    }

    // 4. Viseme & vowel-shaped lip-sync mouth + nuanced closed expressions
    const v = s.viseme;
    const mo = clamp(v ? Math.max(v.open, s.mouthOpen * 0.35) : s.mouthOpen, 0, 1);
    const vowel = clamp(s.vowelWide || 0, -1, 1); // -1 = round O/U, +1 = wide E/I
    const [mx, my] = F.mouth;
    if (mo > 0.07) {
      let mw, mh;
      if (v) {
        const wide = v.wide || 0, round = v.round || 0;
        mw = (3.2 + (1 - mo * 0.35) * 1.6) * (1 + wide * 0.55 - round * 0.38) * K;
        mh = (1.0 + mo * 3.1) * (1 + round * 0.25 - wide * 0.3) * K;
      } else {
        const exprW = (expr === "happy" || expr === "care" || expr === "delighted") ? 1.2 : (expr === "alert" || expr === "sleepy" ? -1.1 : 0.3);
        mw = clamp(2.8 + (1 - mo * 0.25) * 1.4 + vowel * 1.3 + exprW, 1.9, 6.2) * K;
        mh = clamp(0.95 + mo * 3.2 - vowel * 0.45, 0.9, 4.4) * K;
      }
      ctx.fillStyle = skin;
      ctx.beginPath(); ctx.ellipse(mx, my, 6.6 * K, 3.2 * K, 0, 0, TAU); ctx.fill();
      ctx.fillStyle = "#481c2f";
      ctx.beginPath(); ctx.ellipse(mx, my + 0.3, mw, mh, 0, 0, TAU); ctx.fill();
      if (mh > 2.0 * K) {
        ctx.fillStyle = "#e08fa6";
        ctx.beginPath(); ctx.ellipse(mx, my + mh * 0.44, mw * 0.62, mh * 0.38, 0, 0, TAU); ctx.fill();
        ctx.fillStyle = "#fdf7f2";
        ctx.fillRect(mx - mw * 0.56, my - mh * 0.58, mw * 1.12, 0.95);
      } else if (v && v.shape === "S") {
        ctx.fillStyle = "#fdf7f2";
        ctx.fillRect(mx - mw * 0.6, my - 0.4, mw * 1.2, 1.2);
      }
      ctx.strokeStyle = "#22162e"; ctx.lineWidth = 1.0 * K;
      ctx.beginPath(); ctx.ellipse(mx, my + 0.3, mw, mh, 0, 0, TAU); ctx.stroke();
    } else if (expr === "sleepy" && s.sleepy && s.mode === "rest") {
      const yawn = Math.max(0, Math.sin(t * 0.21) - 0.92) / 0.08;
      if (yawn > 0.05) {
        ctx.fillStyle = skin; ctx.beginPath(); ctx.ellipse(mx, my, 6.2 * K, 3.0 * K, 0, 0, TAU); ctx.fill();
        ctx.fillStyle = "#3c1728"; ctx.beginPath(); ctx.ellipse(mx, my + 0.5, 2.6 * K, (1 + yawn * 3.4) * K, 0, 0, TAU); ctx.fill();
      }
    } else if (expr === "smug" || expr === "tease" || expr === "happy" || expr === "delighted" || expr === "pout" || expr === "shy" || expr === "curious" || expr === "sad" || expr === "thinking") {
      ctx.fillStyle = skin;
      ctx.beginPath(); ctx.ellipse(mx, my, 6.0 * K, 2.5 * K, 0, 0, TAU); ctx.fill();
      ctx.strokeStyle = "#22162e"; ctx.lineWidth = 1.2 * K; ctx.lineCap = "round";
      ctx.beginPath();
      if (expr === "smug" || expr === "tease") {
        ctx.moveTo(mx - 4.0 * K, my + 0.5 * K); ctx.quadraticCurveTo(mx + 0.5 * K, my + 1.5 * K, mx + 5.0 * K, my - 1.3 * K);
      } else if (expr === "pout") {
        ctx.moveTo(mx - 3.6 * K, my + 0.6 * K); ctx.quadraticCurveTo(mx - 1.4 * K, my - 1.2 * K, mx, my + 0.4 * K);
        ctx.quadraticCurveTo(mx + 1.4 * K, my - 1.2 * K, mx + 3.6 * K, my + 0.6 * K);
      } else if (expr === "shy") {
        ctx.moveTo(mx - 3.2 * K, my + 0.4 * K); ctx.quadraticCurveTo(mx, my - 0.8 * K, mx + 3.2 * K, my + 0.4 * K);
      } else if (expr === "sad") {
        ctx.moveTo(mx - 3.6 * K, my + 1.4 * K); ctx.quadraticCurveTo(mx, my - 1.6 * K, mx + 3.6 * K, my + 1.4 * K);
      } else if (expr === "thinking") {
        ctx.moveTo(mx - 2.6 * K, my + 0.8 * K); ctx.lineTo(mx + 3.2 * K, my - 0.6 * K);
      } else if (expr === "curious") {
        ctx.arc(mx, my + 0.2, 1.6 * K, 0, TAU);
      } else {
        ctx.moveTo(mx - 4.8 * K, my - 0.7 * K); ctx.quadraticCurveTo(mx, my + 2.3 * K, mx + 4.8 * K, my - 0.7 * K);
      }
      ctx.stroke();
    } else if (expr === "calm" && s.sleepy !== true) {
      // Barely-there living calm micro-expression driven softly by valence & boredom
      const val = s.valence != null ? clamp(s.valence, 0, 1) : 0.55;
      const bor = clamp(s.boredom || 0, 0, 1);
      const smile = (val - 0.48) * 1.9 - bor * 0.9; // faint warm serene smile vs neutral thoughtful curve
      if (Math.abs(smile) > 0.14) {
        const curveA = clamp(Math.abs(smile) * 0.52, 0, 0.56);
        ctx.save();
        ctx.globalAlpha *= curveA;
        ctx.fillStyle = skin;
        ctx.beginPath(); ctx.ellipse(mx, my, 5.2 * K, 2.0 * K, 0, 0, TAU); ctx.fill();
        ctx.strokeStyle = "#22162e"; ctx.lineWidth = 1.05 * K; ctx.lineCap = "round";
        ctx.beginPath();
        const bendY = smile * 1.5 * K;
        ctx.moveTo(mx - 3.6 * K, my - bendY * 0.25);
        ctx.quadraticCurveTo(mx, my + bendY, mx + 3.6 * K, my - bendY * 0.25);
        ctx.stroke();
        ctx.restore();
      }
    }

    // 5. Crisp temple emote pops (starbursts, water drops, tiny hearts)
    if (s.emotePop > 0.05) {
      ctx.save();
      ctx.globalAlpha = clamp(s.emotePop, 0, 1);
      if (expr === "care") {
        drawWaterDrop(ctx, 37 * K, -56 * K, 3.6 * K, `rgb(${th.sage})`);
        drawStarburst(ctx, 45 * K, -45 * K, 3.0 * K, `rgb(${th.gold})`);
      } else if (expr === "alert") {
        drawStarburst(ctx, 37 * K, -58 * K, 5.4 * K, `rgb(${th.gold})`);
      } else if (expr === "shy" || expr === "delighted") {
        drawTinyHeart(ctx, -33 * K, -57 * K, 4.6 * K, `rgb(${th.rose})`);
        drawStarburst(ctx, 37 * K, -52 * K, 3.8 * K, `rgb(${th.gold})`);
      } else if (expr === "happy") {
        drawStarburst(ctx, -33 * K, -57 * K, 4.2 * K, `rgb(${th.gold})`);
        drawStarburst(ctx, 37 * K, -49 * K, 3.4 * K, `rgb(${th.rose})`);
      }
      ctx.restore();
    }
  }

  function render(ctx, W, H, t, image, state) {
    const s = Object.assign({
      theme: "plum", outfit: "nocturne", mode: "rest", energy: 0, lookX: 0, lookY: 0, blink: 0, mouthOpen: 0, vowelWide: 0,
      expr: "calm", blush: 0, emotePop: 0, prop: "", propAlpha: 0, craneSwoop: 0,
      head: 0, headTurn: 0, headNod: 0, breath: 0, shrug: 0, breeze: 0,
      pelvisX: 0, ribTilt: 0, shoulderRoll: 0, torsoTwist: 0, microBrow: 0, valence: 0.55, boredom: 0,
      hair: 0, mane: 0, coatSway: 0,
      armL: 0, armR: 0, longL: 1, longR: 1,
      sit: 0, bend: 0, kickL: 0, kickR: 0, walkL: 0, walkR: 0, kneeL: 0, kneeR: 0,
      bob: 0, sx: 1, sy: 1, tilt: 0,
      smear: [0, 0], echo: [0, 0], glitch: 0, glitchSeed: 1, split: 0, collapse: 0, dissolve: 0,
      sparkle: 1.0, grade: 0.72, boil: 0.22, misreg: null, alpha: 1.0, dpr: 2, bands: [],
      mood: "calm", viseme: null, sleepy: false,
      ferroWarp: 0, warpDir: -1, warpPhase: "idle", warpSeed: 1
    }, state || {});

    const rig = SPRITE.id ? rigFromSprite(SPRITE) : getOutfit(s.outfit);
    const rk = rig.rk || 1;
    const th = THEMES[s.theme] || THEMES.plum;
    const pw = Math.round(W * s.dpr), ph = Math.round(H * s.dpr);
    ctx.save(); ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, pw, ph);

    const viewW = rig.width + rig.pad * 2, viewH = rig.height + rig.pad * 2;
    const fitScale = Math.min(pw / viewW, ph / viewH) * 0.96;
    const drawW = viewW * fitScale, drawH = viewH * fitScale;
    const ox = (pw - drawW) * 0.5, oy = (ph - drawH) * 0.5 + s.bob * rk * fitScale;
    const fw = clamp(s.ferroWarp || 0, 0, 1);
    const wd = (s.warpDir != null && s.warpDir > 0) ? 1 : -1;
    const warpVis = 1 - clamp(fw * 1.8, 0, 1);

    // 1. Subtle holographic ATELIER astrolabe wheel behind upper shoulders
    const auraX = pw * 0.5, auraY = oy + (rig.pad + rig.neck[1]) * fitScale;
    const auraR = 135 * rk * fitScale * (1 + s.energy * 0.14) * (1 - fw * 0.42);
    const hg = ctx.createRadialGradient(auraX, auraY, auraR * 0.15, auraX, auraY, auraR * 1.45);
    hg.addColorStop(0, `rgba(${th.glow},${(th.iv ? 0.10 : 0.22 + s.energy * 0.14) * s.alpha * (1 - fw * 0.85)})`);
    hg.addColorStop(0.65, `rgba(${th.sage},${(th.iv ? 0.04 : 0.07) * s.alpha * (1 - fw * 0.85)})`);
    hg.addColorStop(1, `rgba(${th.glow},0)`);
    ctx.fillStyle = hg; ctx.beginPath(); ctx.arc(auraX, auraY, auraR * 1.45, 0, TAU); ctx.fill();

    const ringAlpha = (s.mode === "rest" ? 0.24 : s.mode === "sleep" ? 0.10 : 0.54 + s.energy * 0.28) * s.alpha * Math.max(0, 1 - fw * 0.9);
    if (ringAlpha > 0.005) {
      ctx.save();
      if (!th.iv) ctx.globalCompositeOperation = "lighter";
      ctx.translate(auraX, auraY);
      ctx.rotate(t * (s.mode === "thinking" ? 0.45 : 0.12) + fw * (wd < 0 ? 1.4 : -1.4));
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
    }

    // 1b. Orbiting origami cranes & archival note slips (+ playful crane swoop!)
    const fSc = Math.max(0.55, fitScale * rk * 1.32);
    if (fw < 0.45 && s.dissolve < 0.4 && s.collapse < 0.4) {
      const sleepDim = (s.mode === "sleep" ? 0.28 : 0.86) * warpVis;
      const speed = s.mode === "thinking" || s.mode === "speaking" ? 1.55 : 0.85;
      const sw = clamp(s.craneSwoop || 0, 0, 1);
      const c1x = ox + (rig.pad + lerp(44 + Math.sin(t * speed) * 8, 128 + Math.sin(t * 3.8) * 10, sw) * rk) * fitScale;
      const c1y = oy + (rig.pad + lerp(195 + Math.cos(t * speed * 1.3) * 10, 118 + Math.cos(t * 4.4) * 8, sw) * rk) * fitScale;
      const c2x = ox + (rig.pad + (78 + Math.cos(t * speed * 0.9 + 1.1) * 7) * rk) * fitScale;
      const c2y = oy + (rig.pad + (150 + Math.sin(t * speed * 1.2 + 0.8) * 8) * rk) * fitScale;
      const m1x = ox + (rig.pad + (334 + Math.sin(t * speed * 0.7 + 2.0) * 6) * rk) * fitScale;
      const m1y = oy + (rig.pad + (204 + Math.cos(t * speed * 1.1) * 9) * rk) * fitScale;
      const m2x = ox + (rig.pad + (312 + Math.cos(t * speed * 0.8) * 5) * rk) * fitScale;
      const m2y = oy + (rig.pad + (244 + Math.sin(t * speed * 1.0 + 1.7) * 7) * rk) * fitScale;
      drawOrigamiCrane(ctx, c1x, c1y, fSc * (1 + sw * 0.16), t * (speed + sw * 1.4), 0.2, th, sleepDim * s.alpha);
      drawOrigamiCrane(ctx, c2x, c2y, fSc * 0.78, t * speed, 2.3, th, sleepDim * 0.82 * s.alpha);
      drawManuscriptSlip(ctx, m1x, m1y, fSc * 0.88, t * speed, 0.5, th, sleepDim * 0.78 * s.alpha);
      drawManuscriptSlip(ctx, m2x, m2y, fSc * 0.72, t * speed, 2.1, th, sleepDim * 0.65 * s.alpha);
    }

    // 1c. Stargaze constellation behind/above her head
    if (fw < 0.35 && s.prop === "constellation" && s.propAlpha > 0.03) {
      drawConstellation(ctx, auraX, oy + (rig.pad + 46 * rk) * fitScale, fSc * 1.1, t, th, s.propAlpha * warpVis * s.alpha);
    }

    // 1d. Background ferrofluid ground pool, magnetic field rings & plasma column
    if (fw > 0.001) {
      drawFerroWarpBack(ctx, rig, ox, oy, fitScale, t, s, th);
    }

    // 2. WebGL Live2D skeletal cutout pass
    if (!glState) glState = setupGL();
    if (glState && image && fw < 0.992) {
      const { glc, gl, u } = glState;
      const tex = ensureTexture(glState, image);
      const gw = Math.max(64, Math.ceil(drawW)), gh = Math.max(64, Math.ceil(drawH));
      if (glc.width !== gw || glc.height !== gh) { glc.width = gw; glc.height = gh; }
      gl.viewport(0, 0, gw, gh);
      if (glState.lastTex !== tex) {
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, tex);
        gl.uniform1i(u.uTex, 0);
        glState.lastTex = tex;
      }

      // Cache static rig geometry uniforms per outfit / sprite version
      const rigKey = (rig.label || "") + "|" + SPRITE.version + "|" + rig.width + "x" + rig.height + "|" + rig.pad + "|" + rig.axis + "|" + rig.armEnable;
      if (glState.lastRigKey !== rigKey) {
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
        gl.uniform1f(u.uRk, rig.rk || 1.0);
        const rf = rig.rigFlags || [rig.armEnable, 1, 1];
        gl.uniform3f(u.uRig, rf[0], rf[1], rf[2]);
        gl.uniform4f(u.uArmLBox1, rig.armLRect[0], rig.armLRect[1], rig.armLRect[2], rig.armLRect[3]);
        gl.uniform4f(u.uArmRBox1, rig.armRRect[0], rig.armRRect[1], rig.armRRect[2], rig.armRRect[3]);
        gl.uniform2f(u.uArmBox2, rig.armLRect[4], rig.armLRect[5]);
        gl.uniform2f(u.uArmBox3, rig.armRRect[4], rig.armRRect[5]);
        gl.uniform1f(u.uArmEnable, rig.armEnable);
        glState.lastRigKey = rigKey;
      }

      gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
      gl.uniform1f(u.uPx, 1 / fitScale);
      gl.uniform1f(u.uSeed, Math.floor(t * 4) % 100);
      gl.uniform1f(u.uTime, t);
      gl.uniform1f(u.uBoil, s.boil);
      gl.uniform1f(u.uHair, s.hair);
      gl.uniform1f(u.uHead, s.head);
      gl.uniform1f(u.uHeadTurn, s.headTurn);
      gl.uniform1f(u.uHeadNod, s.headNod);
      gl.uniform1f(u.uBreath, s.breath);
      gl.uniform1f(u.uShrug, s.shrug);
      gl.uniform1f(u.uBreeze, s.breeze);
      gl.uniform1f(u.uPelvisX, s.pelvisX);
      gl.uniform1f(u.uRibTilt, s.ribTilt);
      gl.uniform1f(u.uShoulderRoll, s.shoulderRoll);
      gl.uniform1f(u.uTorsoTwist, s.torsoTwist);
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
      gl.uniform1f(u.uFerroWarp, fw);
      gl.uniform1f(u.uWarpDir, wd);
      gl.uniform1f(u.uSparkle, s.sparkle);
      gl.uniform1f(u.uGrade, s.grade);
      gl.uniform4f(u.uSil, 0, 0, 0, 0);
      // Gate misregistration rim pass: zero at rest (~50% shader cost saved!), active on speaking/emote/glitch/warp
      let mrx = 0, mry = 0;
      if (Array.isArray(s.misreg)) {
        mrx = s.misreg[0]; mry = s.misreg[1];
      } else if (s.glitch > 0.01) {
        const k = Math.min(1, s.glitch * 2); mrx = 2.2 * k; mry = 1.0 * k;
      } else if (fw > 0.01) {
        const k = Math.sin(fw * Math.PI); mrx = 1.8 * k; mry = 0.8 * k;
      } else if (s.emotePop > 0.05) {
        mrx = 1.5 * s.emotePop; mry = 0.7 * s.emotePop;
      } else if (s.mode === "speaking") {
        const k = Math.min(1, s.energy + 0.3); mrx = 1.0 * k; mry = 0.45 * k;
      }
      gl.uniform2f(u.uMisreg, mrx, mry);
      gl.uniform1f(u.uMisregLen, Math.hypot(mrx, mry));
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

      // 3. Head-locked 12-Expression Anime Face Overlay (parallax-matched to uHeadTurn / uHeadNod, gated cleanly on warp)
      if (fw <= 0.18 && s.collapse < 0.25 && s.dissolve < 0.25 && s.glitch < 0.35 && Math.abs(s.sx) > 0.25) {
        const faceFade = fw > 0.08 ? 1 - (fw - 0.08) / 0.10 : 1;
        const nx = ox + (rig.pad + rig.neck[0] + s.headTurn * 3.4 * rk) * fitScale;
        const ny = oy + (rig.pad + rig.neck[1] + s.headNod * 2.8 * rk) * fitScale;
        ctx.save();
        ctx.globalAlpha *= faceFade;
        ctx.translate(nx, ny);
        ctx.rotate(s.head);
        ctx.scale(fitScale, fitScale);
        drawFaceOverlay(ctx, s, th, rig.faceOff || FACE_OFF_V15, t);
        ctx.restore();
      }
      ctx.restore();
    }

    // 3b. Foreground ferrofluid singularity orb, mercury droplets, hex nanites & starflare
    if (fw > 0.001) {
      drawFerroWarpFront(ctx, rig, ox, oy, fitScale, t, s, th);
    }

    // 4. Foreground Interactive Studio Props & Micro-Scenes
    if (fw < 0.35 && s.dissolve < 0.3 && s.collapse < 0.3) {
      if (s.prop === "tea" && s.propAlpha > 0.03) {
        drawTeacup(ctx, ox + (rig.pad + 292 * rk) * fitScale, oy + (rig.pad + 216 * rk) * fitScale, fSc * 1.15, t, th, s.propAlpha * warpVis * s.alpha);
      } else if (s.prop === "book" && s.propAlpha > 0.03) {
        drawFloatingBook(ctx, ox + (rig.pad + 106 * rk) * fitScale, oy + (rig.pad + 210 * rk) * fitScale, fSc * 1.15, t, th, s.propAlpha * warpVis * s.alpha);
      } else if (s.prop === "music" && s.propAlpha > 0.03) {
        drawMusicNotes(ctx, ox + (rig.pad + 275 * rk) * fitScale, oy + (rig.pad + 92 * rk) * fitScale, fSc * 1.1, t, th, s.propAlpha * warpVis * s.alpha);
      } else if ((s.prop === "sleepz" && s.propAlpha > 0.03) || s.mode === "sleep") {
        const za = s.mode === "sleep" ? 0.85 : s.propAlpha;
        drawSleepZ(ctx, ox + (rig.pad + 258 * rk) * fitScale, oy + (rig.pad + 72 * rk) * fitScale, fSc * 1.05, t, th, za * warpVis * s.alpha);
      }
    }

    // 5. Floating sparkles on speaking, thinking, caring check-in, petting, or twirl
    if (fw < 0.35 && (s.mode === "speaking" || s.mode === "thinking" || s.emotePop > 0.08)) {
      ctx.save();
      if (!th.iv) ctx.globalCompositeOperation = "lighter";
      const hx = ox + (rig.pad + (s.sx < 0 ? 316 : 80) * rk) * fitScale, hy = oy + (rig.pad + 266 * rk) * fitScale;
      for (let i = 0; i < 6; i++) {
        const ang = t * 1.9 + (i / 6) * TAU, rad = (14 + 10 * s.energy) * rk * fitScale;
        const px = hx + Math.cos(ang) * rad, py = hy + Math.sin(ang * 1.4) * rad * 0.6;
        ctx.fillStyle = `rgba(${i % 2 ? th.gold : th.sage},${(0.55 + 0.35 * Math.sin(t * 4 + i)) * warpVis * s.alpha})`;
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
    let blinkTimer = 2.0, blinkDur = 0, blinkMax = 0.155, blinkPeak = 1.0, blinkQueued = false, winkTimer = 8.5, glitchPulse = 0;
    let sacTimer = 1.6, sacX = 0, sacY = 0; // natural eye micro-saccades!
    let eyeLookX = 0, eyeLookY = 0, headLookX = 0, headLookY = 0, shLookX = 0, shLookY = 0; // layered gaze lag
    let hoverHold = 0; // hysteresis so brief fly-bys (< 0.45s) don't abort active idle acts
    let sighTimer = 35 + Math.random() * 25, sighT = -1; // occasional subtle deep sigh every 35-60s
    const companion = { tier: "quiet_company", boredom: 0, valence: 0.55, energy: 0.5, peerLookX: 0, peerLookY: 0 };
    let prevPelvisX = 0;
    let roamTimer = 3.2;
    let moveKind = "idle"; // "idle" | "walk" | "hop" | "prowl"
    let movePhase = 0, moveDur = 0, moveFrom = null, moveTo = null;
    let stridePhase = 0, facingTarget = 1, facingCur = 1;
    let sitMode = 0, sitGoal = 0, kickPhase = 0, crouchBeat = 0, landBeat = 0;
    let rWalkAmt = 0, rWalkPhase = 0, rHop = 0;
    let rWarpActive = false, prevWarpPhase = "idle";
    let soloWarp = null; // standalone ferrofluid teleport FSM: { phase, p, holdT, sent, to, origin, seed, sitAfter, fast, age }

    // Spring-damped secondary physics state (hair & coat inertia!)
    let hairPos = 0, hairVel = 0, coatPos = 0, coatVel = 0, prevHead = 0;

    // 20+ distinct organic idle life cycles!
    let idleAct = "breathe";
    let idleActTimer = 3.2, idleActDur = 0, idlePoolIdx = 0;
    let quietTime = 0;
    const IDLE_ACTS = [
      "tea_sip", "origami_play", "stretch", "reading", "sway_hum", "perch",
      "stargaze", "breeze_flutter", "peek_l", "curtsy", "smug_glance",
      "weight_shift", "peek_r", "drowsy_yawn", "pout_wait",
      "soft_sigh", "daydream_chin", "clock_glance", "hair_tuck_sway", "stretch_gentle"
    ];
    const BORED_ACTS = ["pout_wait", "peek_l", "peek_r", "origami_play", "clock_glance", "daydream_chin", "soft_sigh"];

    // Event-triggered emotes ("care", "happy", "twirl", "alert", "wave", "giggle", "pet", "startle")
    let emoteName = "", emoteTimer = 0, emoteDur = 0;
    let speakBeat = "open", speakBeatTimer = 0, twirlAngle = 0;
    let propName = "", propAlpha = 0, craneSwoop = 0;

    // Asymmetric organic breath curve: 38% inhale, 10% crest hold, 44% relaxed slow exhale, 8% rest
    function organicBreath(ph) {
      const p = ((ph % 1) + 1) % 1;
      if (p < 0.38) return Math.sin((p / 0.38) * Math.PI * 0.5);
      if (p < 0.48) return 1.0 - 0.04 * ((p - 0.38) / 0.10);
      if (p < 0.92) {
        const u = (p - 0.48) / 0.44;
        return 0.96 * (0.5 + 0.5 * Math.cos(u * Math.PI));
      }
      return 0.0;
    }

    function setCompanionState(st) {
      if (!st || typeof st !== "object") return companion;
      if (typeof st.tier === "string") companion.tier = st.tier;
      if (typeof st.boredom === "number" && isFinite(st.boredom)) companion.boredom = clamp(st.boredom, 0, 1);
      if (typeof st.valence === "number" && isFinite(st.valence)) companion.valence = clamp(st.valence, 0, 1);
      if (typeof st.energy === "number" && isFinite(st.energy)) companion.energy = clamp(st.energy, 0, 1);
      if (typeof st.peerLookX === "number" && isFinite(st.peerLookX)) companion.peerLookX = clamp(st.peerLookX, -1, 1);
      if (typeof st.peerLookY === "number" && isFinite(st.peerLookY)) companion.peerLookY = clamp(st.peerLookY, -1, 1);
      return companion;
    }

    const pose = {
      head: 0, headTurn: 0, headNod: 0, breath: 0, shrug: 0, breeze: 0,
      pelvisX: 0, ribTilt: 0, shoulderRoll: 0, torsoTwist: 0, microBrow: 0,
      hair: 0, mane: 0, coatSway: 0,
      armL: 0, armR: 0, sit: 0, bend: 0,
      kickL: 0, kickR: 0, walkL: 0, walkR: 0, kneeL: 0, kneeR: 0,
      bob: 0, sx: 1, sy: 1, tilt: 0, smear: [0, 0],
      glitch: 0, split: 0, echo: 0, mouthOpen: 0, vowelWide: 0, blink: 0, blush: 0, emotePop: 0,
      ferroWarp: 0, warpDir: 0, warpPhase: "idle", warpSeed: 1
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
    function isWarping() { return pose.ferroWarp > 0.001 || rWarpActive || !!soloWarp; }
    function pet() {
      if (pose.ferroWarp > 0.35 || rWarpActive || soloWarp) return;
      if (emoteName === "pet" && emoteTimer > 1.2) return;
      triggerEmote(Math.random() < 0.65 ? "pet" : "giggle", 2.5);
    }
    function isMoving() { return moveKind !== "idle" || isWarping(); }

    function startSoloWarp(sc, winPos) {
      const padX = 28;
      const minX = sc.wx + padX, maxX = Math.max(minX + 40, sc.wx + sc.ww - winPos.w - padX);
      const floorY = sc.wy + sc.wh - winPos.h - 4;
      let nx = Math.round(minX + Math.random() * (maxX - minX));
      if (Math.abs(nx - winPos.x) < 110) {
        nx = winPos.x > (minX + maxX) * 0.5 ? Math.round(minX + 30) : Math.round(maxX - 30);
      }
      const perchY = Math.random() < 0.30 ? Math.max(sc.wy + 20, floorY - Math.round(50 + Math.random() * 130)) : floorY;
      const dist = Math.hypot(nx - winPos.x, perchY - winPos.y);
      if (dist < 40) return;

      facingTarget = 1;
      idleAct = "breathe";
      soloWarp = {
        phase: "out", p: 0, holdT: 0, sent: false,
        to: { x: nx, y: perchY }, origin: { x: winPos.x, y: winPos.y },
        seed: 1 + Math.floor(Math.random() * 999),
        sitAfter: Math.random() < 0.35, fast: 1, age: 0
      };
    }

    function step(dt, t, opts) {
      const o = Object.assign({
        mode: "rest", energy: 0, bands: null, lookX: 0, lookY: 0, roam: false,
        canRoam: false, hovered: false, dragging: false, busy: false, typing: false,
        screen: null, winPos: null, onMove: null,
        mood: "calm", sleepy: false, parked: false, roamer: null
      }, opts || {});
      const wdt = (typeof dt === "number" && isFinite(dt) && dt > 0) ? Math.min(dt, 0.1) : 0;
      let rWalking = 0;
      if (o.companionState) setCompanionState(o.companionState);
      const effPeerX = typeof o.peerLookX === "number" && isFinite(o.peerLookX) ? clamp(o.peerLookX, -1, 1) : companion.peerLookX;
      const effPeerY = typeof o.peerLookY === "number" && isFinite(o.peerLookY) ? clamp(o.peerLookY, -1, 1) : companion.peerLookY;
      const tier = companion.tier || "quiet_company";
      const boredom = companion.boredom || 0;
      const valence = companion.valence != null ? companion.valence : 0.55;

      // Hover hysteresis: brief fly-bys (< 0.45s) shouldn't interrupt active idle life cycles
      if (o.hovered) hoverHold += wdt;
      else hoverHold = Math.max(0, hoverHold - wdt * 2.5);
      const hoverSustained = o.hovered && hoverHold >= 0.45;

      // Natural blinking with occasional double-blinks & slow relaxed half-blinks!
      blinkTimer -= dt;
      if (blinkTimer <= 0) {
        const relaxedHalf = o.mode === "rest" && !o.hovered && Math.random() < 0.24;
        blinkMax = relaxedHalf ? 0.34 : 0.155;
        blinkPeak = relaxedHalf ? 0.72 : 1.0;
        blinkDur = blinkMax;
        if (!relaxedHalf && !blinkQueued && Math.random() < 0.20) {
          blinkQueued = true;
          blinkTimer = 0.26;
        } else {
          blinkQueued = false;
          blinkTimer = 2.2 + Math.random() * 4.2;
        }
      }
      if (blinkDur > 0) blinkDur = Math.max(0, blinkDur - dt);
      const blinkWave = blinkDur > 0 ? Math.sin((blinkDur / Math.max(0.05, blinkMax)) * Math.PI) * blinkPeak : 0;

      // Occasional subtle deep sigh every 35–60s when calm/drifting/mildly bored
      let sighLift = 0, sighDrop = 0, sighBlink = 0;
      if (o.mode === "rest" && !o.hovered && !emoteName) {
        if (sighT >= 0) {
          sighT += wdt;
          if (sighT < 1.1) { sighLift = Math.sin((sighT / 1.1) * Math.PI * 0.5); }
          else if (sighT < 1.4) { sighLift = 1.0; }
          else if (sighT < 3.2) {
            const u = (sighT - 1.4) / 1.8;
            sighLift = 1.0 - u * 1.15;
            sighDrop = Math.sin(u * Math.PI);
            sighBlink = Math.sin(u * Math.PI) * 0.78;
          } else { sighT = -1; sighTimer = 35 + Math.random() * 25; }
        } else {
          sighTimer -= wdt;
          if (sighTimer <= 0) sighT = 0;
        }
      } else { sighT = -1; }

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

      // Idle life director (20 distinct organic behaviors, paused while warping; respects hover hysteresis!)
      if (moveKind === "idle" && !isWarping() && o.mode === "rest" && !hoverSustained && !o.dragging && !o.typing && !emoteName) {
        idleActTimer -= dt;
        if (idleActTimer <= 0) {
          if (idleAct !== "breathe") {
            idleAct = "breathe";
            sitGoal = 0;
            idleActTimer = 2.6 + Math.random() * 3.6;
          } else {
            let pick;
            if (tier === "mild_bored" && Math.random() < 0.72) {
              pick = BORED_ACTS[Math.floor(Math.random() * BORED_ACTS.length)];
            } else {
              const stepBy = 1 + Math.floor(Math.random() * 3);
              idlePoolIdx = (idlePoolIdx + stepBy) % IDLE_ACTS.length;
              pick = IDLE_ACTS[idlePoolIdx];
              if (pick === "pout_wait" && quietTime < 40 && boredom < 0.25) pick = "tea_sip";
            }
            idleAct = pick;
            if (pick === "soft_sigh" && sighT < 0) sighT = 0;
            idleActDur =
              pick === "perch" ? 5.6 + Math.random() * 3.2 :
              pick === "tea_sip" || pick === "reading" || pick === "stargaze" || pick === "daydream_chin" ? 4.8 + Math.random() * 2.6 :
              pick === "sway_hum" || pick === "origami_play" || pick === "stretch_gentle" ? 4.0 + Math.random() * 2.2 :
              pick === "soft_sigh" ? 3.2 :
              2.4 + Math.random() * 1.6;
            idleActTimer = idleActDur;
            sitGoal = pick === "perch" ? 1 : 0;
          }
        }
      } else if (o.mode !== "rest" || hoverSustained || o.typing || isWarping()) {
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
        pose.blink = lerp(pose.blink, blinkWave, Math.min(1, dt * 22));
      } else if (o.mode === "thinking") {
        expr = "focused";
        pose.blink = lerp(pose.blink, blinkWave, Math.min(1, dt * 22));
      } else if (o.typing) {
        expr = "curious";
        pose.blink = lerp(pose.blink, blinkWave, Math.min(1, dt * 22));
      } else if (moveKind === "prowl") {
        expr = "curious";
        pose.blink = lerp(pose.blink, blinkWave, Math.min(1, dt * 22));
      } else if (idleAct === "stretch" || idleAct === "tea_sip" || idleAct === "stretch_gentle") {
        expr = idleAct === "tea_sip" ? "care" : "happy"; tBlush = 0.42; pose.blink = 0;
      } else if (idleAct === "sway_hum") {
        expr = "happy"; tBlush = 0.35; pose.blink = 0;
      } else if (idleAct === "origami_play" || idleAct === "stargaze") {
        expr = "delighted"; tBlush = 0.36;
        pose.blink = lerp(pose.blink, blinkWave, Math.min(1, dt * 22));
      } else if (idleAct === "reading") {
        expr = "focused";
        pose.blink = lerp(pose.blink, blinkWave, Math.min(1, dt * 22));
      } else if (idleAct === "smug_glance") {
        expr = "smug"; tBlush = 0.28; pose.blink = 0;
      } else if (idleAct === "pout_wait") {
        expr = "pout"; tBlush = 0.58; pose.blink = 0;
      } else if (idleAct === "soft_sigh") {
        expr = "calm";
        pose.blink = lerp(pose.blink, Math.max(blinkWave, sighBlink), Math.min(1, dt * 10));
      } else if (idleAct === "daydream_chin") {
        expr = "calm"; tBlush = 0.16;
        pose.blink = lerp(pose.blink, blinkWave, Math.min(1, dt * 18));
      } else if (idleAct === "clock_glance") {
        expr = "curious";
        pose.blink = lerp(pose.blink, blinkWave, Math.min(1, dt * 22));
      } else if (idleAct === "hair_tuck_sway") {
        expr = "calm"; tBlush = 0.26;
        pose.blink = lerp(pose.blink, blinkWave, Math.min(1, dt * 18));
      } else if (idleAct === "drowsy_yawn") {
        expr = "sleepy";
        pose.blink = lerp(pose.blink, 0.82, Math.min(1, dt * 7));
      } else if (winkTimer <= 0 && o.mode === "rest" && !o.hovered && moveKind === "idle") {
        if (winkTimer > -0.9) { expr = "tease"; pose.blink = 0; }
        else { winkTimer = 9 + Math.random() * 13; pose.blink = 0; }
      } else {
        pose.blink = lerp(pose.blink, Math.max(blinkWave, sighBlink), Math.min(1, dt * 22));
      }

      // Locomotion & Ferrofluid Desktop Teleportation (window-aware presence roamer takes precedence when attached)
      let moveVx = 0;
      rHop = 0;
      let warpActive = false, warpVal = 0, warpDir = 0, warpPhase = "idle", warpSeed = pose.warpSeed || 1;

      if (o.roamer && o.canRoam && o.winPos && o.onMove) {
        soloWarp = null;
        moveKind = "idle";
        crouchBeat = 0;
        if (o.dragging) {
          if (o.roamer.cancelWarp) o.roamer.cancelWarp(2.6);
          facingTarget = 1;
        } else {
          const r = o.roamer.step(dt, o) || {};
          rWalking = r.walk ? 1 : 0;
          if (r.walk || r.hop) facingTarget = r.face < 0 ? -1 : 1;
          else facingTarget = 1;
          rHop = r.hop || 0;
          if (r.glitch) glitchPulse = Math.max(glitchPulse, r.glitch);
          if (r.parked) sitGoal = 0.6;
          else if (r.sit) sitGoal = 1;
          else if (o.roam && idleAct !== "perch") sitGoal = 0;
          if ((r.warp && r.warp > 0) || (r.warpPhase && r.warpPhase !== "idle")) {
            warpActive = true;
            warpVal = clamp(r.warp || 0, 0, 1);
            warpDir = r.warpDir != null ? r.warpDir : 0;
            warpPhase = r.warpPhase || "idle";
            if (r.warpSeed) warpSeed = r.warpSeed;
          }
        }
      } else if (o.canRoam && o.screen && o.winPos && o.onMove && !o.dragging && (o.roam || soloWarp)) {
        const engaged = !!(o.busy || o.hovered || o.typing || (o.mode !== "rest" && o.mode !== "happy"));
        moveKind = "idle";
        crouchBeat = 0;
        facingTarget = 1;
        if (soloWarp) {
          soloWarp.age += wdt;
          if (soloWarp.age > 3.0) {
            soloWarp = null;
          } else {
            const draggedNative = soloWarp.phase === "out" && Math.hypot(o.winPos.x - soloWarp.origin.x, o.winPos.y - soloWarp.origin.y) > 16;
            if ((engaged || !o.roam || draggedNative) && soloWarp.phase === "out") {
              soloWarp.phase = "cancel";
              soloWarp.fast = Math.max(soloWarp.fast, 2.2);
            } else if ((engaged || !o.roam) && soloWarp.phase === "in") {
              soloWarp.fast = Math.max(soloWarp.fast, 2.0);
            }
            if (soloWarp.phase === "out") {
              soloWarp.p = Math.min(1, soloWarp.p + (wdt / 0.46) * soloWarp.fast);
              if (soloWarp.p >= 1) { soloWarp.phase = "hold"; soloWarp.holdT = 0; soloWarp.sent = false; }
            } else if (soloWarp.phase === "cancel") {
              soloWarp.p = Math.max(0, soloWarp.p - (wdt / 0.48) * soloWarp.fast);
              if (soloWarp.p <= 0) { soloWarp = null; roamTimer = 5.0; }
            } else if (soloWarp.phase === "hold") {
              soloWarp.p = 1;
              if (!soloWarp.sent) {
                o.onMove(soloWarp.to.x, soloWarp.to.y, true);
                soloWarp.sent = true;
              }
              soloWarp.holdT += wdt;
              const arrived = Math.abs(o.winPos.x - soloWarp.to.x) <= 20 && Math.abs(o.winPos.y - soloWarp.to.y) <= 20;
              if ((arrived && soloWarp.holdT >= 0.06) || soloWarp.holdT >= 0.14) {
                soloWarp.phase = "in";
                soloWarp.p = 1;
              }
            } else if (soloWarp.phase === "in") {
              soloWarp.p = Math.max(0, soloWarp.p - (wdt / 0.48) * soloWarp.fast);
              if (soloWarp.p <= 0) {
                sitGoal = soloWarp.sitAfter ? 1 : 0;
                idleAct = sitGoal ? "perch" : "breathe";
                idleActTimer = 5.2;
                roamTimer = 6.5 + Math.random() * 8.5;
                soloWarp = null;
              }
            }
          }
          if (soloWarp) {
            warpActive = true;
            warpVal = clamp(soloWarp.p, 0, 1);
            warpDir = soloWarp.phase === "out" ? -1 : soloWarp.phase === "hold" ? 0 : 1;
            warpPhase = soloWarp.phase === "cancel" ? "in" : soloWarp.phase;
            warpSeed = soloWarp.seed;
          }
        } else if (o.roam && !engaged) {
          roamTimer -= dt;
          if (roamTimer <= 0) {
            roamTimer = 7.0 + Math.random() * 8.0;
            startSoloWarp(o.screen, o.winPos);
          }
        }
      } else {
        soloWarp = null;
        moveKind = "idle";
        facingTarget = 1;
        crouchBeat = 0;
      }

      // Unconditional ferroWarp decay safety net (she can NEVER get stuck invisible!)
      rWarpActive = warpActive;
      if (warpActive) {
        pose.ferroWarp = warpVal;
        pose.warpDir = warpDir;
        pose.warpPhase = warpPhase;
        pose.warpSeed = warpSeed;
      } else if (pose.ferroWarp > 0) {
        pose.ferroWarp = Math.max(0, pose.ferroWarp - wdt * 4.5);
        pose.warpDir = 1;
        pose.warpPhase = pose.ferroWarp > 0.001 ? "in" : "idle";
      } else {
        pose.warpDir = 0;
        pose.warpPhase = "idle";
      }
      if (prevWarpPhase === "in" && pose.warpPhase === "idle") {
        landBeat = Math.max(landBeat, 0.22);
      }
      prevWarpPhase = pose.warpPhase;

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

      // Asymmetric organic breathing cycle (38% inhale, 10% crest hold, 44% relaxed exhale, 8% rest) + subtle sigh
      const breathPeriod = o.mode === "sleep" ? 5.4 : o.mode === "speaking" ? 3.4 : tier === "drifting" ? 4.8 : 4.2;
      const breathRaw = organicBreath(t / breathPeriod); // 0..1
      const breathWave = (breathRaw * 1.8 - 0.8) * (o.mode === "sleep" ? 0.68 : 1.0) + sighLift * 0.55;

      // Dual-octave drifting organic sway noise (never locked single sine waves!)
      const swayOctA = Math.sin(t * 0.53) + 0.5 * Math.sin(t * 1.19 + 1.3);
      const swayOctB = Math.sin(t * 0.47 + 0.8) + 0.5 * Math.sin(t * 1.07 + 2.4);

      // Layered Eye → Head → Shoulder gaze lag + peripheral global cursor tracking
      const hasPeer = Math.abs(effPeerX) > 0.02 || Math.abs(effPeerY) > 0.02;
      const rawLookX = o.hovered ? o.lookX
        : (idleAct === "reading" || o.mode === "thinking") ? Math.sin(t * 2.6) * 0.72
        : idleAct === "origami_play" ? -0.75
        : idleAct === "tea_sip" ? 0.55
        : idleAct === "clock_glance" ? 0.82
        : idleAct === "daydream_chin" ? -0.45
        : hasPeer ? effPeerX + sacX * 0.25
        : sacX;
      const rawLookY = o.hovered ? o.lookY
        : idleAct === "stargaze" ? -0.8
        : idleAct === "clock_glance" ? -0.58
        : idleAct === "daydream_chin" ? -0.36
        : o.typing ? 0.45
        : idleAct === "reading" ? 0.5
        : hasPeer ? effPeerY + sacY * 0.25
        : sacY;
      const gxT = clamp(rawLookX, -1, 1), gyT = clamp(rawLookY, -1, 1);
      eyeLookX = lerp(eyeLookX, gxT, Math.min(1, wdt / 0.14));
      eyeLookY = lerp(eyeLookY, gyT, Math.min(1, wdt / 0.14));
      headLookX = lerp(headLookX, gxT, Math.min(1, wdt / 0.22));
      headLookY = lerp(headLookY, gyT, Math.min(1, wdt / 0.22));
      shLookX = lerp(shLookX, gxT, Math.min(1, wdt / 0.42));
      shLookY = lerp(shLookY, gyT, Math.min(1, wdt / 0.42));
      const effLookX = eyeLookX, effLookY = eyeLookY;

      // Decoupled contrapposto base motion (continuous living weight shift even at quiet rest!)
      let tPelvisX = swayOctB * 2.8 + shLookX * 2.2;
      let tRibTilt = -swayOctB * 0.018 + shLookX * 0.022;
      let tShoulderRoll = swayOctB * 0.18 + breathRaw * 0.08 + shLookX * 0.16;
      let tTorsoTwist = shLookX * 0.42 + swayOctA * 0.14;
      let tMicroBrow = breathRaw * 0.32 + (hasPeer ? 0.18 : 0) + (valence - 0.5) * 0.35 - boredom * 0.28;

      let tHead = headLookX * 0.068 + swayOctB * 0.018;
      let tHeadTurn = clamp(headLookX * 0.85, -1, 1);
      let tHeadNod = clamp(headLookY * 0.72 + breathWave * 0.11 + sighDrop * 0.26, -1, 1);
      let tBreath = breathWave;
      let tShrug = sighLift * 0.42 - sighDrop * 0.28;
      let tBreeze = 0.08 + Math.max(0, swayOctA * 0.14);
      let tHair = swayOctA * 2.8 + Math.sin(t * 1.41 + 0.4) * 1.1;
      let tMane = Math.max(0, swayOctB * 0.12);
      let tCoat = swayOctB * 2.2 + Math.sin(t * 0.91 + 1.1) * 0.9;
      let tArmL = swayOctA * 0.048 + breathRaw * 0.022;
      let tArmR = swayOctB * 0.042 + breathRaw * 0.022;
      let tBend = swayOctB * 0.020;
      let tBob = breathRaw * -1.8 + sighDrop * 2.2;
      let tWalkL = 0, tWalkR = 0, tKneeL = 0, tKneeR = 0;
      let tScaleY = 1.0 + breathWave * 0.0045, tScaleX = 1.0, tTilt = 0;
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
          tPelvisX = 6.2; tRibTilt = -0.045; tShoulderRoll = 0.48; tTorsoTwist = -0.32;
          tTilt = 2.0; tBend = -0.038; tHead = 0.05; tHeadTurn = -0.32; tCoat = 4.5; tHair = 3.8;
        } else if (idleAct === "soft_sigh") {
          tHead = 0.04; tHeadNod = 0.16 + sighDrop * 0.25; tShoulderRoll = sighLift * 0.18 - sighDrop * 0.22;
          tRibTilt = sighDrop * 0.018; tBob += sighDrop * 2.8;
        } else if (idleAct === "daydream_chin") {
          tHead = -0.07 + Math.sin(t * 0.7) * 0.02; tHeadTurn = -0.45; tHeadNod = -0.32;
          tPelvisX = -4.2; tRibTilt = 0.032; tShoulderRoll = -0.28; tArmL = 0.18;
          tTilt = -1.6; tBreeze = 0.24;
        } else if (idleAct === "clock_glance") {
          tHead = -0.06; tHeadTurn = 0.78; tHeadNod = -0.46; tTorsoTwist = 0.55;
          tShoulderRoll = 0.22; tTilt = 1.4;
        } else if (idleAct === "hair_tuck_sway") {
          const sw = Math.sin(t * 1.6);
          tHead = 0.07 + sw * 0.03; tHeadTurn = 0.36; tHeadNod = 0.14;
          tShoulderRoll = -0.38; tRibTilt = 0.026; tHair = 7.4 + sw * 2.8; tBreeze = 0.62;
          tArmR = 0.18;
        } else if (idleAct === "stretch_gentle") {
          const sp = idleActDur > 0 ? Math.sin((idleActTimer / idleActDur) * Math.PI) : 0;
          tScaleY = 1.0 + sp * 0.028; tScaleX = 1.0 - sp * 0.018; tBob = -sp * 4.2;
          tHead = -0.05 * sp; tHeadNod = -0.42 * sp; tShrug = sp * 0.72;
          tBreath = Math.max(tBreath, sp * 1.15); tArmL = sp * 0.20; tArmR = sp * 0.18;
          tShoulderRoll = Math.sin(t * 1.9) * 0.28 * sp;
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

      // Presence mood colouring (rest & speaking) + window-ledge roamer walk/hop kinematics
      if (o.mode === "rest" || o.mode === "speaking") {
        const m = o.mood;
        if (m === "happy") { tBob *= 1.25; tArmR += 0.05; tMane += 0.08; }
        else if (m === "excited") { tBob = tBob * 1.5 + Math.abs(Math.sin(t * 4.2)) * -2.0; tArmL += 0.14; tArmR += 0.10; tMane += 0.25; tHair *= 1.3; }
        else if (m === "sad") { tHead += 0.07; tBob *= 0.6; tArmL *= 0.5; tArmR *= 0.5; tMane = 0; tBend -= 0.02; }
        else if (m === "thinking") { tHead += 0.045; tArmL = Math.max(tArmL, 0.24); tEcho = Math.max(tEcho, 1.4); }
        if (o.sleepy && o.mode === "rest" && !o.hovered) { tHead = 0.075 + Math.sin(t * 0.4) * 0.02; tBob = Math.sin(t * 0.9) * 1.4; tMane = 0; tHair *= 0.5; }
      }

      rWalkAmt = lerp(rWalkAmt, rWalking, Math.min(1, dt * 8));
      if (rWalkAmt > 0.02) {
        rWalkPhase += dt * 9.0;
        const s = Math.sin(rWalkPhase), c = Math.cos(rWalkPhase);
        tWalkL = s * 0.13 * rWalkAmt;
        tWalkR = -s * 0.13 * rWalkAmt;
        tKneeL = Math.max(0, c) * 0.22 * rWalkAmt;
        tKneeR = Math.max(0, -c) * 0.22 * rWalkAmt;
        tBob += -Math.abs(s) * 4.0 * rWalkAmt;
        tArmL += s * 0.10 * rWalkAmt;
        tArmR -= s * 0.08 * rWalkAmt;
        tHair += Math.sin(rWalkPhase * 0.5) * 3.0 * rWalkAmt;
        tCoat += 5.5 * rWalkAmt;
        sitGoal = 0;
      }
      if (rHop > 0) {
        tArmL += 0.22 * Math.sin(rHop * Math.PI);
        tArmR += 0.16 * Math.sin(rHop * Math.PI);
        tHair += Math.sin(t * 9.0) * 7.0;
        tMane = 0.65;
      }

      // Subtle ferrofluid levitation & magnetic hair/coat lift during teleportation
      if (pose.ferroWarp > 0.001) {
        const fw = pose.ferroWarp;
        const arc = Math.sin(fw * Math.PI);
        tBob -= arc * 7.0;
        tMane = Math.max(tMane, fw * 0.55);
        tHair += Math.sin(t * 7.2) * 5.2 * fw;
        tCoat += Math.cos(t * 6.0) * 6.4 * fw;
        tBreeze = Math.max(tBreeze, fw * 1.15);
      }

      // Perched sitting kicks (snap sit posture invisibly at peak ferroWarp so she arrives ready!)
      if (pose.ferroWarp >= 0.92) sitMode = sitGoal;
      else sitMode = lerp(sitMode, sitGoal, Math.min(1, dt * 4.5));
      if (sitMode > 0.35) {
        kickPhase += dt * 3.2;
        pose.kickL = Math.max(0, Math.sin(kickPhase)) * 0.26 * sitMode;
        pose.kickR = Math.max(0, -Math.sin(kickPhase)) * 0.26 * sitMode;
      } else {
        pose.kickL = lerp(pose.kickL, 0, Math.min(1, dt * 8));
        pose.kickR = lerp(pose.kickR, 0, Math.min(1, dt * 8));
      }

      // Keep flat-card ctx.rotate gentler (~45%) because decoupled shader contrapposto carries the life!
      tTilt *= 0.45;

      // Spring-damped secondary physics for hair & skirt/capelet follow-through (+ pelvis-shift impulse!)
      const headImpulse = (tHead - prevHead) * 165;
      prevHead = tHead;
      const pelvisImpulse = (tPelvisX - prevPelvisX) * 4.5;
      prevPelvisX = tPelvisX;
      const hairTarget = tHair - headImpulse - pelvisImpulse * 0.5 - clamp(moveVx * 0.06, -8, 8);
      hairVel += ((hairTarget - hairPos) * 58 - hairVel * 8.5) * dt;
      hairPos += hairVel * dt;

      const coatTarget = tCoat - pelvisImpulse - clamp(moveVx * 0.09, -11, 11);
      coatVel += ((coatTarget - coatPos) * 44 - coatVel * 7.2) * dt;
      coatPos += coatVel * dt;

      const sm = Math.min(1, dt * 13);
      pose.head = lerp(pose.head, tHead, sm);
      pose.headTurn = lerp(pose.headTurn, tHeadTurn, Math.min(1, dt * 10));
      pose.headNod = lerp(pose.headNod, tHeadNod, Math.min(1, dt * 10));
      pose.breath = lerp(pose.breath, tBreath, Math.min(1, dt * 8));
      pose.shrug = lerp(pose.shrug, tShrug, Math.min(1, dt * 10));
      pose.breeze = lerp(pose.breeze, tBreeze, Math.min(1, dt * 5));
      pose.pelvisX = lerp(pose.pelvisX, tPelvisX, Math.min(1, dt * 4.5));
      pose.ribTilt = lerp(pose.ribTilt, tRibTilt, Math.min(1, dt * 5.2));
      pose.shoulderRoll = lerp(pose.shoulderRoll, tShoulderRoll, Math.min(1, dt * 5.5));
      pose.torsoTwist = lerp(pose.torsoTwist, tTorsoTwist, Math.min(1, dt * 4.2));
      pose.microBrow = lerp(pose.microBrow, tMicroBrow, Math.min(1, dt * 3.8));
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
        pelvisX: pose.pelvisX, ribTilt: pose.ribTilt, shoulderRoll: pose.shoulderRoll, torsoTwist: pose.torsoTwist,
        microBrow: pose.microBrow, valence, boredom, engagementTier: tier,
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
        mood: o.mood, sleepy: !!o.sleepy,
        ferroWarp: pose.ferroWarp, warpDir: pose.warpDir, warpPhase: pose.warpPhase, warpSeed: pose.warpSeed,
      };
    }

    return { step, triggerGlitch, triggerEmote, pet, isMoving, isWarping, setCompanionState };
  }

  window.AtelierGirl = { render, createActor, SPRITE, OUTFITS, getOutfit, normOutfit, setSprite, spriteFromPack, layout, BUILTIN };
})();
