/* ============================================================================
   ATELIER OF INQUIRY — 3D Volumetric Nebula Second Brain (v1.9.0)
   Pure WebGL1 LUT-accelerated volumetric FBM nebula + batched 3D parallax
   starfield + pre-baked glow sprites + 3D-arched synaptic filaments,
   traveling light pulses & spread-out cluster-repelled constellation layout.
   Zero external CDN dependencies — runs offline in ATELIER.exe & GitHub Pages.
   ============================================================================ */
(function (root) {
  "use strict";

  const TAU = Math.PI * 2;
  const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);
  const lerp = (a, b, t) => a + (b - a) * t;

  /* Deterministic hash so constellations stay in memorable star positions */
  function hashStr(s) {
    let h = 2166136261 >>> 0;
    const str = String(s || "");
    for (let i = 0; i < str.length; i++) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return h >>> 0;
  }
  function mulberry32(seed) {
    let a = seed >>> 0;
    return function () {
      a = (a + 0x6d2b79f5) >>> 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  /* Color parsing & alpha-bucketed RGBA string memoization (zero GC churn) */
  function parseHexRgb(hex) {
    const h = String(hex || "#eac05b").replace("#", "");
    const n = h.length === 3 ? h[0] + h[0] + h[1] + h[1] + h[2] + h[2] : h;
    const v = parseInt(n, 16) || 0;
    return [(v >> 16) & 255, (v >> 8) & 255, v & 255];
  }
  function rgbInt(rgb) {
    return (rgb[0] << 16) | (rgb[1] << 8) | rgb[2];
  }
  const _rgbaBuckets = new Map();
  function rgbaOf(rgb, a) {
    const bi = clamp(Math.round(a * 20), 0, 20);
    const key = (rgb[0] << 16) | (rgb[1] << 8) | rgb[2];
    let arr = _rgbaBuckets.get(key);
    if (!arr) {
      arr = new Array(21);
      _rgbaBuckets.set(key, arr);
    }
    let s = arr[bi];
    if (!s) {
      const av = bi === 0 ? "0" : bi === 20 ? "1" : (bi * 0.05).toFixed(2);
      s = `rgba(${rgb[0]},${rgb[1]},${rgb[2]},${av})`;
      arr[bi] = s;
    }
    return s;
  }
  function hexToRgba(hex, a) {
    return rgbaOf(parseHexRgb(hex), a);
  }

  /* Painterly Van Gogh / Starry Impasto domain color palette */
  const DOMAIN_COLORS = [
    "#eac05b", // cadmium gold
    "#c9a4f5", // royal amethyst
    "#9bb7f0", // cobalt star
    "#8bc9b0", // verdigris sage
    "#e3827a", // burnt sienna rose
    "#7ec4d4", // celeste phosphor
    "#f0a868", // amber ochre
    "#b892e8", // iris violet
    "#d8b878", // antique brass
    "#8fa8ec", // ultramarine mist
    "#cf8fb6", // plum blossom
    "#9ec9a2", // laurel mineral
  ];

  const STAR_COLORS = ["#f6d98a", "#c9a4f5", "#9bb7f0", "#f7f0df"];
  const STAR_LIGHT_COLOR = "#5d4f72";
  const STAR_LIGHT_RGB = parseHexRgb(STAR_LIGHT_COLOR);
  const STAR_RGBS = STAR_COLORS.map(parseHexRgb);
  const GOLD_RGB = parseHexRgb("#eac05b");

  const PALETTES = {
    dark: {
      bg: [0.032, 0.020, 0.056],
      nebA: [0.46, 0.24, 0.72], // royal amethyst
      nebB: [0.16, 0.26, 0.56], // Prussian cobalt
      nebC: [0.88, 0.68, 0.28], // cadmium gold
      ink: "#f7f0df",
      muted: "#c7b8d6",
      subtle: "#9685ab",
      gold: "#eac05b",
      bridge: "#f6d98a",
      isLight: false,
      canvasBg: "#080510",
      haloRgba: "rgba(7,4,14,0.92)",
    },
    ivory: {
      bg: [0.953, 0.929, 0.878],
      nebA: [0.34, 0.22, 0.56], // iris ink wash
      nebB: [0.18, 0.30, 0.52], // indigo wash
      nebC: [0.68, 0.48, 0.14], // ochre wash
      ink: "#1b1528",
      muted: "#433754",
      subtle: "#6b5d80",
      gold: "#7f5c14",
      bridge: "#8c6414",
      isLight: true,
      canvasBg: "#f2ecdf",
      haloRgba: "rgba(242,236,223,0.94)",
    },
    solarcore: {
      bg: [0.095, 0.045, 0.115],
      nebA: [0.62, 0.24, 0.52], // dusk plum
      nebB: [0.85, 0.36, 0.24], // terracotta
      nebC: [0.95, 0.74, 0.28], // wheatfield gold
      ink: "#fdf2dc",
      muted: "#dec3b8",
      subtle: "#b8968e",
      gold: "#f4c152",
      bridge: "#ffe094",
      isLight: false,
      canvasBg: "#180b1d",
      haloRgba: "rgba(18,8,24,0.92)",
    },
  };
  for (const key in PALETTES) {
    const p = PALETTES[key];
    p._goldRgb = parseHexRgb(p.gold);
    p._bridgeRgb = parseHexRgb(p.bridge);
    p._bridgeKey = rgbInt(p._bridgeRgb);
  }

  function currentThemeKey() {
    if (root.AtelierTheme && root.AtelierTheme.readTheme) return root.AtelierTheme.readTheme();
    if (typeof document !== "undefined" && document.body) {
      if (document.body.classList.contains("ivory-theme") || document.body.classList.contains("ivory")) return "ivory";
      if (document.body.classList.contains("solarcore-theme") || document.body.classList.contains("solarcore")) return "solarcore";
    }
    return "dark";
  }

  /* Pure WebGL1 LUT-accelerated volumetric FBM nebula shader */
  const VS_NEB = `
    attribute vec2 aPos;
    void main() {
      gl_Position = vec4(aPos, 0.0, 1.0);
    }
  `;

  const FS_NEB = `
    precision highp float;
    uniform sampler2D uNoise;
    uniform vec2 uRes;
    uniform float uTime;
    uniform mat3 uCamRot;
    uniform float uZoom;
    uniform vec3 uBg;
    uniform vec3 uNebA;
    uniform vec3 uNebB;
    uniform vec3 uNebC;
    uniform float uLight;
    uniform float uShowNeb;

    // Seamless 3D value noise using 2 texture fetches into 256x256 RGBA LUT
    // RG and BA store independent 2D layers paired with their z+1 offset slice.
    float noise(vec3 p) {
      vec3 i = floor(p);
      vec3 f = fract(p);
      f = f * f * (3.0 - 2.0 * f);
      vec2 uv0 = (i.xy + vec2(37.0, 17.0) * i.z + f.xy + 0.5) * 0.00390625;
      vec2 uv1 = (i.xy + vec2(59.0, 113.0) * i.z + f.xy + 0.5) * 0.00390625;
      vec2 rg = texture2D(uNoise, uv0).rg;
      vec2 ba = texture2D(uNoise, uv1).ba;
      float v = mix(rg.x, rg.y, f.z) * 0.5 + mix(ba.x, ba.y, f.z) * 0.5;
      return clamp((v - 0.5) * 1.24 + 0.5, 0.0, 1.0);
    }

    const mat3 FBM_ROT = mat3(0.80, -0.60, 0.0, 0.60, 0.80, 0.0, 0.0, 0.0, 1.0);

    float fbm4(vec3 p) {
      float v = 0.0;
      float a = 0.533;
      for (int i = 0; i < 4; i++) {
        v += a * noise(p);
        p = FBM_ROT * p * 2.04 + vec3(1.7, 9.2, 3.1);
        a *= 0.50;
      }
      return v;
    }

    float fbm3(vec3 p) {
      float v = 0.0;
      float a = 0.571;
      for (int i = 0; i < 3; i++) {
        v += a * noise(p);
        p = FBM_ROT * p * 2.04 + vec3(1.7, 9.2, 3.1);
        a *= 0.50;
      }
      return v;
    }

    void main() {
      vec2 sp = (gl_FragCoord.xy - 0.5 * uRes) / min(uRes.x, uRes.y);
      vec3 dir = uCamRot * normalize(vec3(sp * 1.15, 1.25));

      float t = uTime * 0.045;
      // Sculptural tilted galactic band
      float band = exp(-pow(abs(dir.y * 0.82 - dir.x * 0.34 + 0.12 * sin(dir.z * 3.0 + t)), 1.55) * 3.4);

      vec3 col = uBg;
      if (uShowNeb > 0.01) {
        // Domain-warped Van Gogh / Starry Impasto swirling volumetric clouds
        vec3 p = dir * (2.35 + uZoom * 0.32) + vec3(t, -t * 0.6, t * 0.35);
        float w1 = fbm4(p);
        float w2 = fbm4(p * 1.6 + vec3(w1 * 1.45, -w1 * 0.9, 2.4));
        float w3 = fbm3(p * 2.8 - vec3(w2 * 1.2, t * 0.8, -w1));

        float gasA = smoothstep(0.28, 0.82, w2) * (0.42 + 0.88 * band);
        float gasB = smoothstep(0.32, 0.85, w1) * (0.35 + 0.65 * band);
        float filament = pow(smoothstep(0.48, 0.88, w3), 1.8) * (0.3 + 0.95 * band);
        float dustCore = smoothstep(0.55, 0.90, w2 * w1 * 1.75) * band;

        vec3 neb = uNebA * gasA * 0.56 + uNebB * gasB * 0.46 + uNebC * filament * 0.62;
        neb += mix(uNebA, uNebC, 0.55) * dustCore * 0.34;

        // Subtle dark molecular dust lane for dramatic chiaroscuro depth
        float lane = smoothstep(0.44, 0.72, fbm3(dir * 3.8 + vec3(3.2, -1.5, t * 0.25)));
        neb *= (1.0 - lane * 0.42 * band);

        if (uLight > 0.5) {
          // Daylight watercolor pigment on Gesso Linen cotton paper
          col = mix(uBg, mix(uBg, uNebB, 0.24), clamp(gasB * 0.75, 0.0, 0.65));
          col = mix(col, mix(uBg, uNebA, 0.26), clamp(gasA * 0.65, 0.0, 0.55));
          col = mix(col, mix(uBg, uNebC, 0.30), clamp(filament * 0.7, 0.0, 0.45));
        } else {
          col += neb * uShowNeb;
          // Faint deep-space radial heart glow
          float heart = exp(-length(sp) * 2.1);
          col += mix(uNebA, uNebC, 0.38) * heart * 0.14 * uShowNeb;
        }
      }

      // Gentle vignette so constellations pop crisply
      float vig = clamp(1.0 - dot(sp, sp) * (uLight > 0.5 ? 0.22 : 0.48), 0.48, 1.0);
      col = mix(uBg * (uLight > 0.5 ? 0.94 : 0.75), col, vig);

      gl_FragColor = vec4(clamp(col, 0.0, 1.0), 1.0);
    }
  `;

  /* Deterministic seamless 256x256 RGBA value-noise texture LUT */
  let _noiseLutData = null;
  function getNoiseLutData() {
    if (_noiseLutData) return _noiseLutData;
    const size = 256;
    const count = size * size;
    const layerA = new Uint8Array(count);
    const layerB = new Uint8Array(count);
    const rng = mulberry32(18890619);
    for (let i = 0; i < count; i++) {
      layerA[i] = (rng() * 256) | 0;
      layerB[i] = (rng() * 256) | 0;
    }
    const out = new Uint8Array(count * 4);
    for (let y = 0; y < size; y++) {
      const yRow = y << 8;
      const yaRow = ((y + 17) & 255) << 8;
      const ybRow = ((y + 113) & 255) << 8;
      for (let x = 0; x < size; x++) {
        const idx = yRow + x;
        const o = idx << 2;
        out[o] = layerA[idx];
        out[o + 1] = layerA[yaRow + ((x + 37) & 255)];
        out[o + 2] = layerB[idx];
        out[o + 3] = layerB[ybRow + ((x + 59) & 255)];
      }
    }
    _noiseLutData = out;
    return out;
  }

  function createGLNebula(canvas) {
    let gl = null;
    try {
      const glOpts = {
        alpha: false,
        antialias: false,
        depth: false,
        stencil: false,
        powerPreference: "high-performance",
        preserveDrawingBuffer: true,
      };
      gl = canvas.getContext("webgl", glOpts) || canvas.getContext("experimental-webgl", glOpts);
    } catch (_e) { gl = null; }
    if (!gl) return null;

    let prog = null, vs = null, fs = null, buf = null, noiseTex = null;
    let u = {};
    let lost = false;
    const camRot = new Float32Array(9);

    function compile(type, src) {
      const sh = gl.createShader(type);
      gl.shaderSource(sh, src);
      gl.compileShader(sh);
      if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
        gl.deleteShader(sh);
        return null;
      }
      return sh;
    }

    function initResources() {
      vs = compile(gl.VERTEX_SHADER, VS_NEB);
      fs = compile(gl.FRAGMENT_SHADER, FS_NEB);
      if (!vs || !fs) return false;
      prog = gl.createProgram();
      gl.attachShader(prog, vs);
      gl.attachShader(prog, fs);
      gl.linkProgram(prog);
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
        gl.deleteProgram(prog);
        prog = null;
        return false;
      }
      gl.useProgram(prog);

      buf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
      const aPos = gl.getAttribLocation(prog, "aPos");
      gl.enableVertexAttribArray(aPos);
      gl.vertexAttribPointer(aPos, 2, gl.FLOAT, false, 0, 0);

      noiseTex = gl.createTexture();
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, noiseTex);
      gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.REPEAT);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 256, 256, 0, gl.RGBA, gl.UNSIGNED_BYTE, getNoiseLutData());

      u = {};
      ["uNoise", "uRes", "uTime", "uCamRot", "uZoom", "uBg", "uNebA", "uNebB", "uNebC", "uLight", "uShowNeb"].forEach(k => {
        u[k] = gl.getUniformLocation(prog, k);
      });
      gl.uniform1i(u.uNoise, 0);
      return true;
    }

    if (!initResources()) return null;

    let onRestored = null;
    function handleContextLost(ev) {
      ev.preventDefault();
      lost = true;
    }
    function handleContextRestored() {
      lost = false;
      initResources();
      if (onRestored) onRestored();
    }
    canvas.addEventListener("webglcontextlost", handleContextLost, false);
    canvas.addEventListener("webglcontextrestored", handleContextRestored, false);

    return {
      gl,
      setOnRestored(fn) { onRestored = fn; },
      clearOnly(w, h, pal) {
        if (lost) return;
        if (canvas.width !== w || canvas.height !== h) {
          canvas.width = w;
          canvas.height = h;
        }
        gl.viewport(0, 0, w, h);
        gl.clearColor(pal.bg[0], pal.bg[1], pal.bg[2], 1.0);
        gl.clear(gl.COLOR_BUFFER_BIT);
      },
      render(w, h, t, yaw, pitch, zoom, pal, showNeb) {
        if (lost || !prog) return;
        if (canvas.width !== w || canvas.height !== h) {
          canvas.width = w;
          canvas.height = h;
        }
        gl.viewport(0, 0, w, h);
        if (!showNeb) {
          gl.clearColor(pal.bg[0], pal.bg[1], pal.bg[2], 1.0);
          gl.clear(gl.COLOR_BUFFER_BIT);
          return;
        }
        // Build column-major mat3 matching rotY(rotX(v, pitch*0.65), yaw*0.65)
        const px = pitch * 0.65, py = yaw * 0.65;
        const cp = Math.cos(px), sp = Math.sin(px);
        const cy = Math.cos(py), sy = Math.sin(py);
        camRot[0] = cy;       camRot[1] = 0;   camRot[2] = -sy;
        camRot[3] = sy * sp;  camRot[4] = cp;  camRot[5] = cy * sp;
        camRot[6] = sy * cp;  camRot[7] = -sp; camRot[8] = cy * cp;

        gl.useProgram(prog);
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, noiseTex);
        gl.uniform2f(u.uRes, w, h);
        gl.uniform1f(u.uTime, t);
        gl.uniformMatrix3fv(u.uCamRot, false, camRot);
        gl.uniform1f(u.uZoom, zoom);
        gl.uniform3f(u.uBg, pal.bg[0], pal.bg[1], pal.bg[2]);
        gl.uniform3f(u.uNebA, pal.nebA[0], pal.nebA[1], pal.nebA[2]);
        gl.uniform3f(u.uNebB, pal.nebB[0], pal.nebB[1], pal.nebB[2]);
        gl.uniform3f(u.uNebC, pal.nebC[0], pal.nebC[1], pal.nebC[2]);
        gl.uniform1f(u.uLight, pal.isLight ? 1.0 : 0.0);
        gl.uniform1f(u.uShowNeb, 1.0);
        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      },
      destroy() {
        canvas.removeEventListener("webglcontextlost", handleContextLost, false);
        canvas.removeEventListener("webglcontextrestored", handleContextRestored, false);
        try {
          if (noiseTex) gl.deleteTexture(noiseTex);
          if (buf) gl.deleteBuffer(buf);
          if (prog) gl.deleteProgram(prog);
          if (vs) gl.deleteShader(vs);
          if (fs) gl.deleteShader(fs);
        } catch (_e) {}
      },
    };
  }

  /* Pre-baked offscreen glow sprites (eliminates all per-frame radial gradients) */
  function createSpriteCache() {
    const cache = new Map();
    let lastLight = null;

    function clearIfNeeded(isLight) {
      if (lastLight !== isLight) {
        cache.clear();
        lastLight = isLight;
      }
    }

    function getSprite(kind, hex, isLight) {
      clearIfNeeded(isLight);
      const key = `${kind}|${hex}`;
      let spr = cache.get(key);
      if (spr) return spr;

      const rgb = parseHexRgb(hex);
      const c = document.createElement("canvas");
      const sc = c.getContext("2d");

      if (kind === "halo") {
        // 64x64 soft star halo + bright core (drawn at size = r * 5.0)
        const S = 64, H = 32, R = 30;
        c.width = S; c.height = S;
        const g = sc.createRadialGradient(H, H, 0, H, H, R);
        g.addColorStop(0, rgbaOf(rgb, 0.95));
        g.addColorStop(0.42, rgbaOf(rgb, 0.32));
        g.addColorStop(1, "rgba(0,0,0,0)");
        sc.fillStyle = g;
        sc.beginPath(); sc.arc(H, H, R, 0, TAU); sc.fill();
        sc.fillStyle = "#fff9ec";
        sc.beginPath(); sc.arc(H, H, R * 0.25, 0, TAU); sc.fill();
      } else if (kind === "spike") {
        // 128x128 spiked hub star (drawn at size = len * 2.08)
        const S = 128, H = 64, L = 61;
        c.width = S; c.height = S;
        const g = sc.createRadialGradient(H, H, 0, H, H, L * 0.85);
        g.addColorStop(0, rgbaOf(rgb, 0.92));
        g.addColorStop(0.28, rgbaOf(rgb, 0.34));
        g.addColorStop(1, "rgba(0,0,0,0)");
        sc.fillStyle = g;
        sc.beginPath(); sc.arc(H, H, L * 0.85, 0, TAU); sc.fill();
        sc.strokeStyle = isLight ? rgbaOf(rgb, 0.55) : "rgba(255,247,226,0.58)";
        sc.lineWidth = 3.2;
        sc.beginPath();
        sc.moveTo(H - L, H); sc.lineTo(H + L, H);
        sc.moveTo(H, H - L * 0.88); sc.lineTo(H, H + L * 0.88);
        sc.stroke();
        sc.fillStyle = "#fff9ec";
        sc.beginPath(); sc.arc(H, H, 9.2, 0, TAU); sc.fill();
      } else if (kind === "diamond") {
        // 64x64 gold vault diamond (trimmed 2.1x halo, drawn at size = r * 4.2)
        const S = 64, H = 32, R = 30;
        c.width = S; c.height = S;
        const g = sc.createRadialGradient(H, H, 0, H, H, R);
        g.addColorStop(0, rgbaOf(rgb, 0.90));
        g.addColorStop(0.45, rgbaOf(rgb, 0.26));
        g.addColorStop(1, "rgba(0,0,0,0)");
        sc.fillStyle = g;
        sc.beginPath(); sc.arc(H, H, R, 0, TAU); sc.fill();
        sc.save();
        sc.translate(H, H);
        sc.rotate(Math.PI / 4);
        const sOuter = R * (0.72 / 2.1);
        const sInner = R * (0.32 / 2.1);
        sc.fillStyle = hex;
        sc.fillRect(-sOuter, -sOuter, sOuter * 2, sOuter * 2);
        sc.fillStyle = "#fff8e8";
        sc.fillRect(-sInner, -sInner, sInner * 2, sInner * 2);
        sc.restore();
      } else {
        // 128x128 domain nebula emission glow (drawn with caller globalAlpha)
        const S = 128, H = 64, R = 62;
        c.width = S; c.height = S;
        const g = sc.createRadialGradient(H, H, 0, H, H, R);
        g.addColorStop(0, rgbaOf(rgb, 1.0));
        g.addColorStop(0.45, rgbaOf(rgb, 0.42));
        g.addColorStop(1, "rgba(0,0,0,0)");
        sc.fillStyle = g;
        sc.beginPath(); sc.arc(H, H, R, 0, TAU); sc.fill();
      }

      cache.set(key, c);
      return c;
    }

    return {
      get: getSprite,
      clear() { cache.clear(); lastLight = null; },
    };
  }

  /* 3D spherical spiral nebula layout with cluster-sphere & pairwise relaxation */
  function buildUniverse(rawGraph, includeVault) {
    const rawNodes = Array.isArray(rawGraph?.nodes) ? rawGraph.nodes : [];
    const rawEdges = Array.isArray(rawGraph?.edges) ? rawGraph.edges : [];

    const nodes = [];
    const byId = new Map();
    const grouped = new Map();

    for (const rn of rawNodes) {
      const kind = rn.type || rn.kind || "paper";
      if (!includeVault && (kind === "note" || kind === "vault")) continue;
      const dom = rn.domain || rn.pillar || (kind === "note" || kind === "vault" ? "Vault Notes" : "Research");
      const label = String(rn.label || rn.title || rn.id || "Untitled");
      const n = Object.assign({}, rn, {
        id: String(rn.id || rn.title || Math.random()),
        label,
        _shortLabel: label.length > 34 ? label.slice(0, 32) + "…" : label,
        kind,
        domain: dom,
        deg: 0,
        x: 0, y: 0, z: 0,
        color: "",
        _rgb: GOLD_RGB,
        _rgbKey: rgbInt(GOLD_RGB),
        _px: 0, _py: 0, _pz: 0, _sc: 0, _r: 3, _stamp: -1,
        _hay: `${rn.title || ""} ${rn.label || ""} ${dom} ${rn.authors || ""} ${(rn.tags || []).join(" ")}`.toLowerCase(),
      });
      nodes.push(n);
      byId.set(n.id, n);
      let grp = grouped.get(dom);
      if (!grp) { grp = []; grouped.set(dom, grp); }
      grp.push(n);
    }

    const edges = [];
    const adj = new Map();
    for (const re of rawEdges) {
      const s = String(re.source ?? re.from ?? "");
      const t = String(re.target ?? re.to ?? "");
      if (!byId.has(s) || !byId.has(t) || s === t) continue;
      const sn = byId.get(s), tn = byId.get(t);
      const bridge = sn.domain !== tn.domain || re.type === "bridge" || re.kind === "bridge";
      edges.push({
        s: sn, t: tn, bridge,
        w: Number(re.weight || 1),
        phase: ((hashStr(s + t) % 1000) / 1000),
        cx: 0, cy: 0, cz: 0,
      });
      sn.deg++; tn.deg++;
      if (!adj.has(s)) adj.set(s, new Set());
      if (!adj.has(t)) adj.set(t, new Set());
      adj.get(s).add(t); adj.get(t).add(s);
    }

    // Sort domains by size, then interleave small & large so huge clusters never crowd poles
    const bySizeDesc = Array.from(grouped.keys()).sort((a, b) => {
      const diff = grouped.get(b).length - grouped.get(a).length;
      return diff !== 0 ? diff : a.localeCompare(b);
    });
    const domains = [];
    let lo = 0, hi = bySizeDesc.length - 1;
    let pickSmall = true;
    while (lo <= hi) {
      if (pickSmall) { domains.push(bySizeDesc[hi--]); }
      else { domains.push(bySizeDesc[lo++]); }
      pickSmall = !pickSmall;
    }

    const domainMeta = new Map();
    const domainsList = [];
    const golden = Math.PI * (3 - Math.sqrt(5));
    const G = Math.max(1, domains.length);
    const baseShell = G === 1 ? 0 : Math.max(440, 300 + G * 32);

    domains.forEach((dom, i) => {
      const y = G === 1 ? 0 : 1 - (i / (G - 1)) * 2;
      const radAtY = Math.sqrt(Math.max(0, 1 - y * y));
      const theta = golden * i;
      const stagger = ((i % 3) - 1) * 55;
      const dist = G === 1 ? 0 : baseShell + stagger;
      const col = DOMAIN_COLORS[i % DOMAIN_COLORS.length];
      const rgb = parseHexRgb(col);
      const meta = {
        name: dom,
        color: col,
        _rgb: rgb,
        _rgbKey: rgbInt(rgb),
        cx: Math.cos(theta) * radAtY * dist,
        cy: y * dist * 0.80,
        cz: Math.sin(theta) * radAtY * dist,
        count: 0,
        radius: 38,
        uVec: [1, 0, 0],
        vVec: [0, 0, 1],
        nVec: [0, 1, 0],
        _spin: (dom.length % 5) * 0.3,
      };
      domainMeta.set(dom, meta);
      domainsList.push(meta);
    });

    // Place stars inside spread-out 3D mini-constellations / spiral arms around each domain hub
    for (let di = 0; di < domainsList.length; di++) {
      const meta = domainsList[di];
      const list = grouped.get(meta.name) || [];
      const N = list.length;
      meta.count = N;
      list.sort((a, b) => b.deg - a.deg);

      const rng = mulberry32(hashStr(meta.name));
      const armTiltX = (rng() - 0.5) * 0.84; // ±0.42 rad
      const armTiltZ = (rng() - 0.5) * 0.84; // ±0.42 rad
      const cxT = Math.cos(armTiltX), sxT = Math.sin(armTiltX);
      const czT = Math.cos(armTiltZ), szT = Math.sin(armTiltZ);

      const tiltVec = (lx, ly, lz) => {
        const y1 = ly * cxT - lz * sxT;
        const z1 = ly * sxT + lz * cxT;
        const x2 = lx * czT - y1 * szT;
        const y2 = lx * szT + y1 * czT;
        return [x2, y2, z1];
      };
      meta.uVec = tiltVec(1, 0, 0);
      meta.vVec = tiltVec(0, 0, 1);
      meta.nVec = tiltVec(0, 1, 0);

      const initMinR = N <= 1 ? 26 : 38;
      let maxR = initMinR;
      const smallCluster = N <= 12;

      for (let idx = 0; idx < N; idx++) {
        const n = list[idx];
        const isVault = n.kind === "note" || n.kind === "vault";
        n.color = isVault ? "#eac05b" : meta.color;
        n._rgb = isVault ? GOLD_RGB : meta._rgb;
        n._rgbKey = isVault ? rgbInt(GOLD_RGB) : meta._rgbKey;

        if (idx === 0) {
          n.x = meta.cx; n.y = meta.cy; n.z = meta.cz;
          continue;
        }
        const frac = Math.sqrt(idx / Math.max(1, N));
        let r = smallCluster
          ? 52 + frac * (76 + N * 10)
          : 50 + frac * (115 + Math.sqrt(N) * 16);
        if (isVault) r *= 1.12;

        const arm = smallCluster
          ? (idx % 2) * Math.PI
          : (idx % 3) * (TAU / 3);
        const angle = arm + r * 0.030 + (rng() - 0.5) * 0.42;
        const spreadY = (rng() - 0.5) * (54 + (1 - frac) * 48) + (isVault ? 20 : 0);
        const lx = Math.cos(angle) * r;
        const lz = Math.sin(angle) * r;
        const p = tiltVec(lx, spreadY, lz);
        n.x = meta.cx + p[0];
        n.y = meta.cy + p[1];
        n.z = meta.cz + p[2];
      }

      // 5 deterministic 3D pairwise min-distance relaxation passes (hub idx=0 stays anchored)
      const minNodeDist = 34;
      const minHubDist = 54;
      if (N > 1) {
        for (let pass = 0; pass < 5; pass++) {
          for (let a = 0; a < N; a++) {
            const na = list[a];
            for (let b = a + 1; b < N; b++) {
              const nb = list[b];
              let dx = nb.x - na.x;
              let dy = nb.y - na.y;
              let dz = nb.z - na.z;
              let d = Math.hypot(dx, dy, dz);
              const target = a === 0 ? minHubDist : minNodeDist;
              if (d < target) {
                if (d < 1e-4) {
                  const ang = a * 2.13 + b * 1.47 + pass * 0.37;
                  dx = Math.cos(ang); dy = 0.22; dz = Math.sin(ang);
                  d = Math.hypot(dx, dy, dz);
                }
                const diff = target - d;
                const nx = dx / d, ny = dy / d, nz = dz / d;
                if (a === 0) {
                  nb.x += nx * diff; nb.y += ny * diff; nb.z += nz * diff;
                } else {
                  const half = diff * 0.5;
                  na.x -= nx * half; na.y -= ny * half; na.z -= nz * half;
                  nb.x += nx * half; nb.y += ny * half; nb.z += nz * half;
                }
              }
            }
          }
        }
      }

      // Recompute cluster radius after relaxation
      for (let idx = 0; idx < N; idx++) {
        const n = list[idx];
        const distFromHub = Math.hypot(n.x - meta.cx, n.y - meta.cy, n.z - meta.cz);
        if (distFromHub > maxR) maxR = distFromHub;
      }
      meta.radius = maxR;
    }

    // 10 iterations of 3D cluster-sphere repulsion so halos never collide
    if (domainsList.length > 1) {
      for (let iter = 0; iter < 10; iter++) {
        let moved = false;
        for (let i = 0; i < domainsList.length; i++) {
          const a = domainsList[i];
          for (let j = i + 1; j < domainsList.length; j++) {
            const b = domainsList[j];
            let dx = b.cx - a.cx;
            let dy = b.cy - a.cy;
            let dz = b.cz - a.cz;
            let d = Math.hypot(dx, dy, dz);
            const dMin = a.radius + b.radius + 125;
            if (d < dMin) {
              moved = true;
              if (d < 1e-4) {
                const ang = i * 2.39996 + j * 1.13;
                dx = Math.cos(ang); dy = 0.25; dz = Math.sin(ang);
                d = Math.hypot(dx, dy, dz);
              }
              const push = (dMin - d) * 0.5;
              const px = (dx / d) * push;
              const py = (dy / d) * push;
              const pz = (dz / d) * push;
              a.cx -= px; a.cy -= py; a.cz -= pz;
              b.cx += px; b.cy += py; b.cz += pz;
              const la = grouped.get(a.name);
              if (la) for (let k = 0; k < la.length; k++) { la[k].x -= px; la[k].y -= py; la[k].z -= pz; }
              const lb = grouped.get(b.name);
              if (lb) for (let k = 0; k < lb.length; k++) { lb[k].x += px; lb[k].y += py; lb[k].z += pz; }
            }
          }
        }
        if (!moved) break;
      }

      // Re-center universe cleanly at origin (bounding-box midpoint)
      let minX = Infinity, maxX = -Infinity;
      let minY = Infinity, maxY = -Infinity;
      let minZ = Infinity, maxZ = -Infinity;
      for (let i = 0; i < domainsList.length; i++) {
        const m = domainsList[i];
        if (m.cx - m.radius < minX) minX = m.cx - m.radius;
        if (m.cx + m.radius > maxX) maxX = m.cx + m.radius;
        if (m.cy - m.radius < minY) minY = m.cy - m.radius;
        if (m.cy + m.radius > maxY) maxY = m.cy + m.radius;
        if (m.cz - m.radius < minZ) minZ = m.cz - m.radius;
        if (m.cz + m.radius > maxZ) maxZ = m.cz + m.radius;
      }
      const ox = (minX + maxX) * 0.5;
      const oy = (minY + maxY) * 0.5;
      const oz = (minZ + maxZ) * 0.5;
      for (let i = 0; i < domainsList.length; i++) {
        const m = domainsList[i];
        m.cx -= ox; m.cy -= oy; m.cz -= oz;
      }
      for (let i = 0; i < nodes.length; i++) {
        const n = nodes[i];
        n.x -= ox; n.y -= oy; n.z -= oz;
      }
    }

    // Compute universe bounding sphere radius
    let universeR = 0;
    for (let i = 0; i < domainsList.length; i++) {
      const m = domainsList[i];
      const r = Math.hypot(m.cx, m.cy, m.cz) + m.radius;
      if (r > universeR) universeR = r;
    }
    universeR = Math.max(220, universeR);

    // Precompute true 3D normal-offset control points for quadratic Bezier filaments
    for (let i = 0; i < edges.length; i++) {
      const e = edges[i];
      const mx = (e.s.x + e.t.x) * 0.5;
      const my = (e.s.y + e.t.y) * 0.5;
      const mz = (e.s.z + e.t.z) * 0.5;
      const dx = e.t.x - e.s.x;
      const dy = e.t.y - e.s.y;
      const dz = e.t.z - e.s.z;
      const len = Math.hypot(dx, dy, dz) || 1;
      const arch = e.bridge ? Math.min(72, len * 0.14) : Math.min(24, len * 0.09);

      let nx = 0, ny = 1, nz = 0;
      if (e.bridge) {
        const ml = Math.hypot(mx, my, mz);
        if (ml > 1) { nx = mx / ml; ny = my / ml; nz = mz / ml; }
        // Orthogonalize outward direction against edge tangent so arches swell naturally
        const dot = (nx * dx + ny * dy + nz * dz) / (len * len);
        nx -= dx * dot; ny -= dy * dot; nz -= dz * dot;
        const nl = Math.hypot(nx, ny, nz);
        if (nl > 1e-4) { nx /= nl; ny /= nl; nz /= nl; }
        else { nx = 0; ny = 1; nz = 0; }
      } else {
        const meta = domainMeta.get(e.s.domain);
        const nv = meta ? meta.nVec : [0, 1, 0];
        const sign = e.phase < 0.5 ? 1 : -1;
        nx = nv[0] * sign; ny = nv[1] * sign; nz = nv[2] * sign;
      }
      e.cx = mx + nx * arch;
      e.cy = my + ny * arch;
      e.cz = mz + nz * arch;
    }

    // Background deep-space 3D parallax dust stars (1,600 stars, color-bucketed)
    const starRng = mulberry32(18890601); // Starry Night homage
    const bgStars = [];
    const starScale = Math.max(1.0, universeR / 560);
    for (let i = 0; i < 1600; i++) {
      const u = starRng(), v = starRng();
      const th = u * TAU;
      const ph = Math.acos(2 * v - 1);
      const R = (620 + starRng() * 980) * starScale;
      const tintPick = starRng();
      const cIdx = tintPick < 0.24 ? 0 : tintPick < 0.52 ? 1 : tintPick < 0.78 ? 2 : 3;
      bgStars.push({
        x: R * Math.sin(ph) * Math.cos(th),
        y: R * Math.cos(ph) * 0.85,
        z: R * Math.sin(ph) * Math.sin(th),
        s: 0.65 + Math.pow(starRng(), 3) * 2.2,
        ph: starRng() * TAU,
        cIdx,
        col: STAR_COLORS[cIdx],
        _px: 0, _py: 0, _sz: 1, _vis: false,
      });
    }

    return { nodes, edges, byId, adj, domains, domainMeta, domainsList, bgStars, universeR };
  }

  /* Mount interactive 3D Nebula Second Brain inside container */
  function createNebulaViewer(container, opts) {
    const o = Object.assign({
      onSelect: null,
      onOpen: null,
      onStats: null,
      onDomain: null,
    }, opts || {});

    container.style.position = container.style.position || "relative";
    const wrap = document.createElement("div");
    wrap.className = "atelier-nebula-stage";
    wrap.style.cssText = "position:absolute;inset:0;overflow:hidden;border-radius:inherit;cursor:grab;user-select:none;touch-action:none;";

    const glCanvas = document.createElement("canvas");
    glCanvas.style.cssText = "position:absolute;inset:0;width:100%;height:100%;display:block;";
    const hudCanvas = document.createElement("canvas");
    hudCanvas.style.cssText = "position:absolute;inset:0;width:100%;height:100%;display:block;pointer-events:none;";
    wrap.appendChild(glCanvas);
    wrap.appendChild(hudCanvas);
    container.appendChild(wrap);

    const glNeb = createGLNebula(glCanvas);
    const ctx = hudCanvas.getContext("2d");
    const sprites = createSpriteCache();

    let univ = buildUniverse({ nodes: [], edges: [] }, true);
    let defaultDist = clamp(univ.universeR * 1.62, 880, 1650);
    let minDist = 90;
    let maxDist = Math.max(2400, univ.universeR * 3.0);

    let showNeb = true;
    let bridgesOnly = false;
    let autoDrift = true;
    let searchQuery = "";
    let matchSet = new Set();
    let matchList = [];
    let matchCursor = -1;
    let focusedDomain = "";
    let hovered = null;
    let selected = null;
    let active = true;
    let rafId = 0;
    let idleTimer = 0;
    let lastT = performance.now();
    let startT = lastT;
    let fpsSm = 60;

    // Reusable buffers / caches (zero per-frame allocations)
    const projected = [];
    const focusSet = new Set();
    const domScreen = [];
    const labelBoxes = [];
    const textWidthCache = new Map();
    const starBuckets = new Array(12);
    for (let i = 0; i < 12; i++) starBuckets[i] = [];
    const edgeBucketMap = new Map();
    const edgeBucketPool = [];
    const pulseX = [], pulseY = [], pulseKind = [];
    const ringPtsX = new Float32Array(56);
    const ringPtsY = new Float32Array(56);

    // Cached layout geometry via ResizeObserver
    let cw = Math.max(200, wrap.clientWidth || 800);
    let ch = Math.max(200, wrap.clientHeight || 600);
    let rectLeft = 0, rectTop = 0;
    let sizeDirty = true;
    function syncRect() {
      const r = wrap.getBoundingClientRect();
      rectLeft = r.left;
      rectTop = r.top;
      const nw = Math.max(200, Math.round(r.width) || wrap.clientWidth || cw);
      const nh = Math.max(200, Math.round(r.height) || wrap.clientHeight || ch);
      if (nw !== cw || nh !== ch) { cw = nw; ch = nh; sizeDirty = true; }
    }
    syncRect();

    let ro = null;
    if (typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(entries => {
        for (let i = 0; i < entries.length; i++) {
          const cr = entries[i].contentRect;
          const nw = Math.max(200, Math.round(cr.width));
          const nh = Math.max(200, Math.round(cr.height));
          if (nw !== cw || nh !== ch) { cw = nw; ch = nh; sizeDirty = true; }
        }
        const r = wrap.getBoundingClientRect();
        rectLeft = r.left;
        rectTop = r.top;
        wakeUp();
      });
      ro.observe(wrap);
    }

    // 3D Spherical Orbit Camera with inertial damping & warp lerp
    const cam = {
      yaw: 0.42, pitch: 0.24, dist: defaultDist,
      tyaw: 0.42, tpitch: 0.24, tdist: defaultDist,
      fx: 0, fy: 0, fz: 0,
      tfx: 0, tfy: 0, tfz: 0,
      dragging: false, panning: false, moved: 0, lx: 0, ly: 0,
    };

    // Dirty tracking & adaptive WebGL shader scaling
    let graphDirty = true;
    let frameStamp = 0;
    let lastCamYaw = NaN, lastCamPitch = NaN, lastCamDist = NaN;
    let lastCamFx = NaN, lastCamFy = NaN, lastCamFz = NaN;
    let nebScale = 0.52;
    let lastScaleCheckMs = lastT;
    let lastNebMs = -1000;
    let lastNebYaw = NaN, lastNebPitch = NaN, lastNebZoom = NaN;
    let lastNebTheme = "", lastNebShow = null, lastNebW = 0, lastNebH = 0;
    let nebForceDirty = true;
    let lastStatsMs = -1000;
    let lastStatsKey = "";
    let lastDrawMs = -1000;

    if (glNeb) {
      glNeb.setOnRestored(() => { nebForceDirty = true; wakeUp(); });
    }

    function computeCameraBounds() {
      defaultDist = clamp(univ.universeR * 1.62, 880, 1650);
      minDist = 90;
      maxDist = Math.max(2400, univ.universeR * 3.0);
    }

    function measureCached(font, text) {
      const k = `${font}|${text}`;
      let w = textWidthCache.get(k);
      if (w === undefined) {
        if (textWidthCache.size > 2000) textWidthCache.clear();
        ctx.font = font;
        w = ctx.measureText(text).width;
        textWidthCache.set(k, w);
      }
      return w;
    }

    function refreshSearch() {
      matchSet.clear();
      matchList = [];
      matchCursor = -1;
      const q = searchQuery.trim().toLowerCase().replace(/^#/, "");
      if (!q) return;
      for (let i = 0; i < univ.nodes.length; i++) {
        const n = univ.nodes[i];
        if (n._hay.includes(q)) { matchSet.add(n.id); matchList.push(n); }
      }
      matchList.sort((a, b) => b.deg - a.deg);
    }

    function getEdgeBucket(bucketKey, rgb, alpha, width, isBridge) {
      let b = edgeBucketMap.get(bucketKey);
      if (!b) {
        const idx = edgeBucketMap.size;
        b = edgeBucketPool[idx];
        if (!b) {
          b = { color: "", width: 0.65, isBridge: false, indices: [] };
          edgeBucketPool[idx] = b;
        }
        b.color = rgbaOf(rgb, alpha);
        b.width = width;
        b.isBridge = isBridge;
        b.indices.length = 0;
        edgeBucketMap.set(bucketKey, b);
      }
      return b;
    }

    function scheduleNext(isIdle) {
      if (!active || document.hidden) return;
      if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
      if (idleTimer) { clearTimeout(idleTimer); idleTimer = 0; }
      if (isIdle) {
        idleTimer = setTimeout(() => {
          idleTimer = 0;
          if (active && !document.hidden) rafId = requestAnimationFrame(frame);
        }, 62);
      } else {
        rafId = requestAnimationFrame(frame);
      }
    }

    function wakeUp() {
      if (!active || document.hidden) return;
      if (idleTimer) {
        clearTimeout(idleTimer);
        idleTimer = 0;
        if (!rafId) rafId = requestAnimationFrame(frame);
      } else if (!rafId) {
        rafId = requestAnimationFrame(frame);
      }
    }

    function drawHaloLabel(text, x, y, font, fillColor, haloColor, strokeW, align) {
      ctx.font = font;
      if (align) ctx.textAlign = align;
      ctx.lineJoin = "round";
      ctx.lineWidth = strokeW;
      ctx.strokeStyle = haloColor;
      ctx.strokeText(text, x, y);
      ctx.fillStyle = fillColor;
      ctx.fillText(text, x, y);
    }

    function frame(now) {
      rafId = 0;
      if (!active || document.hidden) return;

      const dt = Math.min(0.05, Math.max(0.001, (now - lastT) / 1000));
      lastT = now;
      const t = (now - startT) / 1000;
      const rawDt = Math.max(0.001, (now - lastDrawMs) / 1000);
      lastDrawMs = now;
      fpsSm = lerp(fpsSm, Math.min(120, 1 / rawDt), 0.08);

      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const pw = Math.round(cw * dpr);
      const ph = Math.round(ch * dpr);

      if (autoDrift && !cam.dragging && !hovered && !selected) {
        cam.tyaw += dt * 0.055;
      }

      const sm = Math.min(1, dt * 6.5);
      const tpClamped = clamp(cam.tpitch, -1.32, 1.32);
      const tdClamped = clamp(cam.tdist, minDist, maxDist);
      cam.yaw = lerp(cam.yaw, cam.tyaw, sm);
      cam.pitch = lerp(cam.pitch, tpClamped, sm);
      cam.dist = lerp(cam.dist, tdClamped, sm);
      cam.fx = lerp(cam.fx, cam.tfx, sm);
      cam.fy = lerp(cam.fy, cam.tfy, sm);
      cam.fz = lerp(cam.fz, cam.tfz, sm);

      const camErr = Math.abs(cam.tyaw - cam.yaw)
        + Math.abs(tpClamped - cam.pitch)
        + Math.abs(tdClamped - cam.dist) * 0.01
        + (Math.abs(cam.tfx - cam.fx) + Math.abs(cam.tfy - cam.fy) + Math.abs(cam.tfz - cam.fz)) * 0.01;
      const isConverged = camErr < 1e-4;

      const camDirty = sizeDirty || graphDirty
        || Math.abs(cam.yaw - lastCamYaw) > 1e-4
        || Math.abs(cam.pitch - lastCamPitch) > 1e-4
        || Math.abs(cam.dist - lastCamDist) > 1e-2
        || Math.abs(cam.fx - lastCamFx) > 1e-2
        || Math.abs(cam.fy - lastCamFy) > 1e-2
        || Math.abs(cam.fz - lastCamFz) > 1e-2;

      if (camDirty) {
        lastCamYaw = cam.yaw; lastCamPitch = cam.pitch; lastCamDist = cam.dist;
        lastCamFx = cam.fx; lastCamFy = cam.fy; lastCamFz = cam.fz;
      }

      const themeKey = currentThemeKey();
      const pal = PALETTES[themeKey] || PALETTES.dark;
      const zoomNorm = clamp((defaultDist * 1.15 - cam.dist) / Math.max(200, defaultDist * 0.95), 0, 1);

      // Adaptive half-resolution WebGL nebula scale (only when actively animating)
      if (!isConverged || autoDrift || cam.dragging) {
        if (now - lastScaleCheckMs >= 450) {
          lastScaleCheckMs = now;
          if (fpsSm < 42 && nebScale > 0.34) {
            nebScale = Math.max(0.34, nebScale - 0.04);
            nebForceDirty = true;
          } else if (fpsSm > 56 && nebScale < 0.52) {
            nebScale = Math.min(0.52, nebScale + 0.02);
            nebForceDirty = true;
          }
        }
      }

      // Render WebGL1 nebula (skip shader when !showNeb; throttle to ~18 Hz when stationary)
      if (glNeb) {
        const gw = Math.max(180, Math.round(cw * nebScale));
        const gh = Math.max(120, Math.round(ch * nebScale));
        const nebCamMoved = Math.abs(cam.yaw - lastNebYaw) > 1e-4
          || Math.abs(cam.pitch - lastNebPitch) > 1e-4
          || Math.abs(zoomNorm - lastNebZoom) > 1e-4;
        const nebMetaDirty = nebForceDirty || sizeDirty || themeKey !== lastNebTheme
          || showNeb !== lastNebShow || gw !== lastNebW || gh !== lastNebH;

        if (!showNeb) {
          if (nebMetaDirty) {
            glNeb.clearOnly(gw, gh, pal);
            lastNebTheme = themeKey; lastNebShow = showNeb;
            lastNebW = gw; lastNebH = gh; nebForceDirty = false;
          }
        } else if (nebMetaDirty || nebCamMoved || now - lastNebMs >= 55) {
          glNeb.render(gw, gh, t, cam.yaw, cam.pitch, zoomNorm, pal, true);
          lastNebMs = now;
          lastNebYaw = cam.yaw; lastNebPitch = cam.pitch; lastNebZoom = zoomNorm;
          lastNebTheme = themeKey; lastNebShow = showNeb;
          lastNebW = gw; lastNebH = gh; nebForceDirty = false;
        }
      }

      if (hudCanvas.width !== pw || hudCanvas.height !== ph) {
        hudCanvas.width = pw;
        hudCanvas.height = ph;
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      if (glNeb) ctx.clearRect(0, 0, cw, ch);
      else {
        ctx.fillStyle = pal.canvasBg;
        ctx.fillRect(0, 0, cw, ch);
      }

      const cy = Math.cos(cam.yaw), sy = Math.sin(cam.yaw);
      const cp = Math.cos(cam.pitch), sp = Math.sin(cam.pitch);
      const fov = Math.min(cw, ch) * 0.92;
      const halfW = cw * 0.5, halfH = ch * 0.5;
      const fx = cam.fx, fy = cam.fy, fz = cam.fz, cDist = cam.dist;

      // 1. Deep 3D parallax starfield (re-project on camDirty, batch into color/alpha fillRects)
      const bgStars = univ.bgStars;
      if (camDirty) {
        for (let i = 0; i < bgStars.length; i++) {
          const s = bgStars[i];
          const x = s.x - fx, y = s.y - fy, z = s.z - fz;
          const x1 = x * cy - z * sy;
          const z1 = x * sy + z * cy;
          const y2 = y * cp - z1 * sp;
          const cz = y * sp + z1 * cp + cDist;
          if (cz < 20) { s._vis = false; continue; }
          const sc = fov / cz;
          const sx = halfW + x1 * sc;
          const sy2 = halfH - y2 * sc;
          if (sx < -4 || sx > cw + 4 || sy2 < -4 || sy2 > ch + 4) { s._vis = false; continue; }
          s._px = sx; s._py = sy2;
          s._sz = Math.max(0.85, s.s * sc * 1.45);
          s._vis = true;
        }
      }
      for (let b = 0; b < 12; b++) starBuckets[b].length = 0;
      const isLight = pal.isLight;
      for (let i = 0; i < bgStars.length; i++) {
        const s = bgStars[i];
        if (!s._vis) continue;
        const tw = 0.5 + 0.5 * Math.sin(t * 1.4 + s.ph);
        const tier = tw < 0.34 ? 0 : tw < 0.67 ? 1 : 2;
        const bi = isLight ? tier : (s.cIdx * 3 + tier);
        const arr = starBuckets[bi];
        arr.push(s._px, s._py, s._sz);
      }
      const lightAlphas = [0.14, 0.25, 0.36];
      const darkAlphas = [0.32, 0.56, 0.80];
      const nCols = isLight ? 1 : 4;
      for (let ci = 0; ci < nCols; ci++) {
        const rgb = isLight ? STAR_LIGHT_RGB : STAR_RGBS[ci];
        for (let ti = 0; ti < 3; ti++) {
          const arr = starBuckets[ci * 3 + ti];
          if (!arr.length) continue;
          ctx.fillStyle = rgbaOf(rgb, isLight ? lightAlphas[ti] : darkAlphas[ti]);
          for (let k = 0; k < arr.length; k += 3) {
            const sz = arr[k + 2];
            ctx.fillRect(arr[k], arr[k + 1], sz, sz);
          }
        }
      }

      // 2. Domain volumetric emission glows (pre-baked sprites) + true 3D tilted orbital rings
      if (camDirty) {
        domScreen.length = 0;
        const domainsList = univ.domainsList;
        for (let i = 0; i < domainsList.length; i++) {
          const meta = domainsList[i];
          const x = meta.cx - fx, y = meta.cy - fy, z = meta.cz - fz;
          const x1 = x * cy - z * sy;
          const z1 = x * sy + z * cy;
          const y2 = y * cp - z1 * sp;
          const cz = y * sp + z1 * cp + cDist;
          if (cz < 20) continue;
          const sc = fov / cz;
          domScreen.push({ meta, sx: halfW + x1 * sc, sy: halfH - y2 * sc, sc, sr: meta.radius * sc });
        }
      }
      if (showNeb) {
        ctx.setLineDash([4, 7]);
        ctx.lineWidth = 0.85;
        for (let i = 0; i < domScreen.length; i++) {
          const ds = domScreen[i];
          const meta = ds.meta;
          const dim = focusedDomain && focusedDomain !== meta.name ? 0.25 : 1.0;
          const rad = Math.max(20, ds.sr * 1.55);
          if (ds.sx + rad >= 0 && ds.sx - rad <= cw && ds.sy + rad >= 0 && ds.sy - rad <= ch) {
            const spr = sprites.get("nebula", meta.color, isLight);
            ctx.globalAlpha = (isLight ? 0.14 : 0.24) * dim;
            ctx.drawImage(spr, ds.sx - rad, ds.sy - rad, rad * 2, rad * 2);
          }

          // True 3D tilted orbital ring in the cluster's own orthonormal basis (uVec, vVec)
          if ((!focusedDomain || focusedDomain === meta.name) && (focusedDomain === meta.name || ds.sr > 68)) {
            const ringR = meta.radius * 1.04;
            const uVec = meta.uVec, vVec = meta.vVec;
            const spin = t * 0.035 + meta._spin;
            const segs = 56;
            let anyBehind = false;
            for (let k = 0; k < segs; k++) {
              const ang = spin + (k / segs) * TAU;
              const ca = Math.cos(ang) * ringR, sa = Math.sin(ang) * ringR;
              const wx = meta.cx + uVec[0] * ca + vVec[0] * sa - fx;
              const wy = meta.cy + uVec[1] * ca + vVec[1] * sa - fy;
              const wz = meta.cz + uVec[2] * ca + vVec[2] * sa - fz;
              const rx1 = wx * cy - wz * sy;
              const rz1 = wx * sy + wz * cy;
              const ry2 = wy * cp - rz1 * sp;
              const rcz = wy * sp + rz1 * cp + cDist;
              if (rcz < 20) { anyBehind = true; break; }
              const rsc = fov / rcz;
              ringPtsX[k] = halfW + rx1 * rsc;
              ringPtsY[k] = halfH - ry2 * rsc;
            }
            if (!anyBehind) {
              ctx.globalAlpha = 1.0;
              ctx.strokeStyle = rgbaOf(meta._rgb, isLight ? 0.24 : 0.22);
              ctx.beginPath();
              ctx.moveTo(ringPtsX[0], ringPtsY[0]);
              for (let k = 1; k < segs; k++) ctx.lineTo(ringPtsX[k], ringPtsY[k]);
              ctx.closePath();
              ctx.stroke();
            }
          }
        }
        ctx.setLineDash([]);
        ctx.globalAlpha = 1.0;
      }

      // 3. Project & depth-sort nodes directly on node objects (only when camDirty || graphDirty)
      if (camDirty || graphDirty) {
        frameStamp++;
        projected.length = 0;
        const nodes = univ.nodes;
        for (let i = 0; i < nodes.length; i++) {
          const n = nodes[i];
          const x = n.x - fx, y = n.y - fy, z = n.z - fz;
          const x1 = x * cy - z * sy;
          const z1 = x * sy + z * cy;
          const y2 = y * cp - z1 * sp;
          const cz = y * sp + z1 * cp + cDist;
          if (cz < 20) continue;
          const sc = fov / cz;
          n._px = halfW + x1 * sc;
          n._py = halfH - y2 * sc;
          n._pz = cz;
          n._sc = sc;
          n._stamp = frameStamp;
          projected.push(n);
        }
        projected.sort((a, b) => b._pz - a._pz);
        sizeDirty = false;
        graphDirty = false;
      }

      // Determine illuminated neighborhood (reusable Set)
      const focusNode = hovered || selected;
      focusSet.clear();
      if (focusNode) {
        focusSet.add(focusNode.id);
        const nb = univ.adj.get(focusNode.id);
        if (nb) nb.forEach(id => focusSet.add(id));
      }

      // 4. True 3D-arched synaptic filaments (batched unfocused edges + crisp focused + gold pulses)
      const hasSearch = matchSet.size > 0;
      const edges = univ.edges;
      edgeBucketMap.clear();
      pulseX.length = 0; pulseY.length = 0; pulseKind.length = 0;
      const focusEdgeIndices = [];

      for (let i = 0; i < edges.length; i++) {
        const e = edges[i];
        if (bridgesOnly && !e.bridge) continue;
        const a = e.s, b = e.t;
        if (a._stamp !== frameStamp || b._stamp !== frameStamp) continue;
        if ((a._px < -80 && b._px < -80) || (a._px > cw + 80 && b._px > cw + 80)
          || (a._py < -80 && b._py < -80) || (a._py > ch + 80 && b._py > ch + 80)) continue;

        const inFocus = focusNode && (a.id === focusNode.id || b.id === focusNode.id);
        if (inFocus) {
          focusEdgeIndices.push(i);
          continue;
        }
        const inDom = !focusedDomain || a.domain === focusedDomain || b.domain === focusedDomain;
        let alpha = e.bridge ? 0.24 : 0.11;
        if (focusNode) alpha = 0.03;
        else if (focusedDomain && !inDom) alpha *= 0.22;
        else if (hasSearch && !matchSet.has(a.id) && !matchSet.has(b.id)) alpha *= 0.18;
        if (isLight) alpha *= 0.9;

        const rgb = e.bridge ? pal._bridgeRgb : a._rgb;
        const rgbK = e.bridge ? pal._bridgeKey : a._rgbKey;
        const bi = clamp(Math.round(alpha * 20), 0, 20);
        if (bi === 0) continue;
        const bKey = (rgbK * 64) + (bi * 2) + (e.bridge ? 1 : 0);
        const bucket = getEdgeBucket(bKey, rgb, bi * 0.05, e.bridge ? 1.05 : 0.65, e.bridge);
        bucket.indices.push(i);

        // Traveling synaptic gold pulse on a subset of bridges
        if (e.bridge && !focusNode && (i % 3 === 0)) {
          const wx = e.cx - fx, wy = e.cy - fy, wz = e.cz - fz;
          const x1 = wx * cy - wz * sy;
          const z1 = wx * sy + wz * cy;
          const y2 = wy * cp - z1 * sp;
          const cz = wy * sp + z1 * cp + cDist;
          if (cz >= 20) {
            const sc = fov / cz;
            const mx = halfW + x1 * sc, my = halfH - y2 * sc;
            const u = (t * 0.22 + e.phase) % 1;
            const mu = 1 - u;
            pulseX.push(mu * mu * a._px + 2 * mu * u * mx + u * u * b._px);
            pulseY.push(mu * mu * a._py + 2 * mu * u * my + u * u * b._py);
            pulseKind.push(0);
          }
        }
      }

      // Draw batched unfocused edges in source-over (fast, clean)
      ctx.globalCompositeOperation = "source-over";
      edgeBucketMap.forEach(bucket => {
        const idxs = bucket.indices;
        if (!idxs.length) return;
        ctx.strokeStyle = bucket.color;
        ctx.lineWidth = bucket.width;
        ctx.beginPath();
        for (let k = 0; k < idxs.length; k++) {
          const e = edges[idxs[k]];
          const wx = e.cx - fx, wy = e.cy - fy, wz = e.cz - fz;
          const x1 = wx * cy - wz * sy;
          const z1 = wx * sy + wz * cy;
          const y2 = wy * cp - z1 * sp;
          const cz = wy * sp + z1 * cp + cDist;
          const a = e.s, b = e.t;
          ctx.moveTo(a._px, a._py);
          if (cz >= 20) {
            const sc = fov / cz;
            ctx.quadraticCurveTo(halfW + x1 * sc, halfH - y2 * sc, b._px, b._py);
          } else {
            ctx.lineTo(b._px, b._py);
          }
        }
        ctx.stroke();
      });

      // Draw focused filaments with additive glow (on dark) + fast pulses
      if (focusEdgeIndices.length) {
        if (!isLight) ctx.globalCompositeOperation = "lighter";
        ctx.lineWidth = 1.55;
        for (let k = 0; k < focusEdgeIndices.length; k++) {
          const e = edges[focusEdgeIndices[k]];
          const a = e.s, b = e.t;
          const rgb = e.bridge ? pal._bridgeRgb : a._rgb;
          ctx.strokeStyle = rgbaOf(rgb, isLight ? 0.78 : 0.85);
          const wx = e.cx - fx, wy = e.cy - fy, wz = e.cz - fz;
          const x1 = wx * cy - wz * sy;
          const z1 = wx * sy + wz * cy;
          const y2 = wy * cp - z1 * sp;
          const cz = wy * sp + z1 * cp + cDist;
          let mx = (a._px + b._px) * 0.5, my = (a._py + b._py) * 0.5;
          if (cz >= 20) {
            const sc = fov / cz;
            mx = halfW + x1 * sc; my = halfH - y2 * sc;
          }
          ctx.beginPath();
          ctx.moveTo(a._px, a._py);
          ctx.quadraticCurveTo(mx, my, b._px, b._py);
          ctx.stroke();

          const u = (t * 0.55 + e.phase) % 1;
          const mu = 1 - u;
          pulseX.push(mu * mu * a._px + 2 * mu * u * mx + u * u * b._px);
          pulseY.push(mu * mu * a._py + 2 * mu * u * my + u * u * b._py);
          pulseKind.push(1);
        }
      }

      // Draw batched traveling gold pulses
      if (pulseX.length) {
        ctx.fillStyle = rgbaOf(pal._goldRgb, 0.72);
        ctx.beginPath();
        for (let k = 0; k < pulseX.length; k++) {
          if (pulseKind[k] !== 0) continue;
          const px = pulseX[k], py = pulseY[k];
          ctx.moveTo(px + 1.7, py);
          ctx.arc(px, py, 1.7, 0, TAU);
        }
        ctx.fill();

        ctx.fillStyle = rgbaOf(pal._goldRgb, 0.95);
        ctx.beginPath();
        for (let k = 0; k < pulseX.length; k++) {
          if (pulseKind[k] !== 1) continue;
          const px = pulseX[k], py = pulseY[k];
          ctx.moveTo(px + 2.4, py);
          ctx.arc(px, py, 2.4, 0, TAU);
        }
        ctx.fill();
      }
      ctx.globalCompositeOperation = "source-over";

      // 5. Depth-sorted 3D nodes (pre-baked glow sprites + zero-blur halo legibility)
      labelBoxes.length = 0;
      let labelCount = 0;
      const MAX_LABELS = 20;
      const haloColor = pal.haloRgba;
      const focusFont = '500 12.5px "Fraunces", "Palatino Linotype", Georgia, serif';
      const subFont = '400 10.5px "Hanken Grotesk", "Segoe UI", sans-serif';
      const domFont = 'italic 500 15.5px "Fraunces", "Palatino Linotype", Georgia, serif';
      const domSubFont = '400 9.5px "Azeret Mono", Consolas, monospace';

      const tryLabel = (text, x, y, font, color, pad, force) => {
        if (!force && labelCount >= MAX_LABELS) return false;
        const tw = measureCached(font, text);
        const th = 14;
        const x0 = x - pad, x1 = x + tw + pad, y0 = y - th + 1 - pad, y1 = y + 4 + pad;
        if (!force) {
          for (let j = 0; j < labelBoxes.length; j++) {
            const b = labelBoxes[j];
            if (x0 < b[2] && x1 > b[0] && y0 < b[3] && y1 > b[1]) return false;
          }
        }
        labelBoxes.push([x0, y0, x1, y1]);
        labelCount++;
        drawHaloLabel(text, x, y, font, color, haloColor, force ? 3.6 : 3.1, "left");
        return true;
      };

      const pendingLabels = [];
      for (let i = 0; i < projected.length; i++) {
        const n = projected[i];
        const sx = n._px, sy2 = n._py, sc = n._sc;
        const isHit = hasSearch && matchSet.has(n.id);
        const isFoc = focusNode && focusNode.id === n.id;
        const inNb = !focusNode || focusSet.has(n.id);
        const inDom = !focusedDomain || n.domain === focusedDomain;

        const baseR = n.kind === "textbook" ? 4.4
          : (n.kind === "note" || n.kind === "vault") ? 3.8
          : 2.3 + Math.min(3.5, Math.sqrt(n.deg) * 0.85);
        const r = clamp(baseR * sc * 1.15, 1.3, 12);
        n._r = r;

        if (sx < -40 || sx > cw + 40 || sy2 < -40 || sy2 > ch + 40) continue;

        let alpha = inNb ? 1.0 : 0.16;
        if (!focusNode && focusedDomain && !inDom) alpha = 0.18;
        if (!focusNode && hasSearch && !isHit) alpha = 0.14;

        ctx.globalAlpha = alpha;
        if (n.kind === "note" || n.kind === "vault") {
          const spr = sprites.get("diamond", pal.gold, isLight);
          const half = r * 2.1;
          ctx.drawImage(spr, sx - half, sy2 - half, half * 2, half * 2);
        } else {
          const spike = (isFoc || isHit || n.kind === "textbook" || n.deg >= 7) ? Math.max(1, n.deg * 0.45) : 0;
          const colHex = isHit ? pal.gold : n.color;
          if (spike) {
            const len = Math.min(34, r * (2.6 + Math.min(1.8, spike * 0.16)));
            const spr = sprites.get("spike", colHex, isLight);
            const half = len * 1.04;
            ctx.drawImage(spr, sx - half, sy2 - half, half * 2, half * 2);
          } else {
            const spr = sprites.get("halo", colHex, isLight);
            const half = r * 2.5;
            ctx.drawImage(spr, sx - half, sy2 - half, half * 2, half * 2);
          }
        }
        if (isFoc) {
          ctx.strokeStyle = rgbaOf(pal._goldRgb, 0.9);
          ctx.lineWidth = 1.25;
          ctx.beginPath();
          ctx.arc(sx, sy2, r * 2.1 + Math.sin(t * 4) * 1.5, 0, TAU);
          ctx.stroke();
        }

        // Smart label eligibility for clean inspection of individual nodes & small clusters
        const showLbl = isFoc
          || (isHit && matchSet.size <= 12)
          || (inNb && focusNode && sc > 1.15)
          || (focusedDomain === n.domain && sc > 1.45)
          || (!focusedDomain && sc > 2.0 && n.deg >= 6 && inNb);
        if (showLbl) {
          if (isFoc) {
            tryLabel(n._shortLabel, sx + r + 8, sy2 + 4, focusFont, pal.gold, 4, true);
          } else {
            pendingLabels.push(n);
          }
        }
      }
      ctx.globalAlpha = 1.0;

      // Render non-focus labels (prioritize closer / higher-degree nodes first)
      if (pendingLabels.length) {
        pendingLabels.sort((a, b) => (b._sc - a._sc) + (b.deg - a.deg) * 0.04);
        for (let i = 0; i < pendingLabels.length && labelCount < MAX_LABELS; i++) {
          const n = pendingLabels[i];
          tryLabel(n._shortLabel, n._px + n._r + 8, n._py + 4, subFont, pal.ink, 4, false);
        }
      }

      // 6. Floating 3D-projected constellation names (zero-blur halo stroke)
      for (let i = 0; i < domScreen.length; i++) {
        const ds = domScreen[i];
        const meta = ds.meta;
        if (focusedDomain && focusedDomain !== meta.name && !hovered) continue;
        if (ds.sr < 20 && !focusedDomain) continue;
        const op = focusedDomain === meta.name ? 0.96 : clamp((ds.sr - 18) / 130, 0.50, 0.92);
        const ly = ds.sy - Math.min(82, ds.sr * 0.44);
        ctx.globalAlpha = op;
        drawHaloLabel(meta.name, ds.sx, ly, domFont, isLight ? meta.color : "#f7f0df", haloColor, 3.4, "center");
        drawHaloLabel(`${meta.count} stars`, ds.sx, ly + 15, domSubFont, pal.gold, haloColor, 2.5, "center");
      }
      ctx.globalAlpha = 1.0;
      ctx.textAlign = "left";

      // Throttled stats callback (<= 5 Hz or on change)
      if (o.onStats) {
        const zoomPct = Math.round((defaultDist / cam.dist) * 100);
        const fpsInt = Math.round(fpsSm);
        const statsKey = `${fpsInt}|${univ.nodes.length}|${univ.edges.length}|${univ.domains.length}|${zoomPct}|${focusedDomain}`;
        if (now - lastStatsMs >= 200 || (statsKey !== lastStatsKey && now - lastStatsMs >= 120)) {
          lastStatsMs = now;
          lastStatsKey = statsKey;
          o.onStats({
            fps: fpsInt,
            stars: univ.nodes.length,
            links: univ.edges.length,
            domains: univ.domains.length,
            zoomPct,
            focusedDomain,
          });
        }
      }

      const isIdle = !autoDrift && isConverged && !hovered && !cam.dragging && !selected;
      scheduleNext(isIdle);
    }

    function pickNode(clientX, clientY) {
      const x = clientX - rectLeft;
      const y = clientY - rectTop;
      let best = null, bestD2 = Infinity;
      for (let i = projected.length - 1; i >= 0; i--) {
        const it = projected[i];
        if (it._px < -24 || it._px > cw + 24 || it._py < -24 || it._py > ch + 24) continue;
        const hitR = Math.max(14, (it._r || 4) + 6);
        const dx = it._px - x;
        const dy = it._py - y;
        const d2 = dx * dx + dy * dy;
        if (d2 < hitR * hitR && d2 < bestD2) {
          bestD2 = d2;
          best = it;
        }
      }
      return best;
    }

    function onDown(ev) {
      syncRect();
      cam.dragging = true;
      cam.panning = ev.button === 2 || ev.shiftKey;
      cam.moved = 0;
      cam.lx = ev.clientX;
      cam.ly = ev.clientY;
      wrap.style.cursor = "grabbing";
      wakeUp();
    }
    function onMove(ev) {
      const dx = ev.clientX - cam.lx;
      const dy = ev.clientY - cam.ly;
      cam.lx = ev.clientX;
      cam.ly = ev.clientY;
      if (cam.dragging) {
        cam.moved += Math.hypot(dx, dy);
        if (cam.panning) {
          const cy = Math.cos(cam.yaw), sy = Math.sin(cam.yaw);
          const cp = Math.cos(cam.pitch), sp = Math.sin(cam.pitch);
          const sc = cam.dist * 0.0014;
          cam.tfx -= (dx * cy + dy * sy * sp) * sc;
          cam.tfy += (dy * cp) * sc;
          cam.tfz += (dx * sy - dy * cy * sp) * sc;
        } else {
          cam.tyaw -= dx * 0.0065;
          cam.tpitch = clamp(cam.tpitch + dy * 0.0055, -1.28, 1.28);
        }
        wakeUp();
      } else {
        const hit = pickNode(ev.clientX, ev.clientY);
        if (hit !== hovered) {
          hovered = hit;
          wrap.style.cursor = hit ? "pointer" : "grab";
          wakeUp();
        }
      }
    }
    function onUp(ev) {
      if (cam.dragging && cam.moved < 5) {
        const hit = pickNode(ev.clientX, ev.clientY);
        selected = hit;
        if (hit) {
          focusedDomain = hit.domain;
          cam.tfx = hit.x; cam.tfy = hit.y; cam.tfz = hit.z;
          cam.tdist = clamp(Math.min(cam.tdist, 280), minDist, maxDist);
        }
        if (o.onSelect) o.onSelect(hit);
        wakeUp();
      }
      cam.dragging = false;
      cam.panning = false;
      wrap.style.cursor = hovered ? "pointer" : "grab";
    }
    function onDbl(ev) {
      const hit = pickNode(ev.clientX, ev.clientY);
      if (hit && o.onOpen) o.onOpen(hit);
    }
    function onWheel(ev) {
      ev.preventDefault();
      cam.tdist = clamp(cam.tdist * (1 + Math.sign(ev.deltaY) * 0.12), minDist, maxDist);
      wakeUp();
    }
    function onCtx(ev) { ev.preventDefault(); }
    function onWinResizeScroll() { syncRect(); wakeUp(); }
    function onVisibility() {
      if (document.hidden) {
        if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
        if (idleTimer) { clearTimeout(idleTimer); idleTimer = 0; }
      } else if (active) {
        lastT = performance.now();
        nebForceDirty = true;
        wakeUp();
      }
    }

    wrap.addEventListener("pointerdown", onDown);
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    wrap.addEventListener("dblclick", onDbl);
    wrap.addEventListener("wheel", onWheel, { passive: false });
    wrap.addEventListener("contextmenu", onCtx);
    window.addEventListener("resize", onWinResizeScroll, { passive: true });
    window.addEventListener("scroll", onWinResizeScroll, { passive: true });
    document.addEventListener("visibilitychange", onVisibility);

    rafId = requestAnimationFrame(frame);

    return {
      setGraph(rawGraph, includeVault = true) {
        univ = buildUniverse(rawGraph, includeVault);
        computeCameraBounds();
        if (!selected && !focusedDomain) {
          cam.dist = cam.tdist = defaultDist;
          cam.fx = cam.tfx = 0; cam.fy = cam.tfy = 0; cam.fz = cam.tfz = 0;
        } else {
          cam.tdist = clamp(cam.tdist, minDist, maxDist);
        }
        graphDirty = true;
        nebForceDirty = true;
        refreshSearch();
        wakeUp();
        return univ;
      },
      getDomains() { return univ.domainsList.slice(); },
      flyToDomain(dom) {
        focusedDomain = dom || "";
        if (!dom) {
          cam.tfx = 0; cam.tfy = 0; cam.tfz = 0; cam.tdist = defaultDist;
          if (o.onDomain) o.onDomain(null);
          wakeUp();
          return;
        }
        const m = univ.domainMeta.get(dom);
        if (!m) return;
        selected = null;
        cam.tfx = m.cx; cam.tfy = m.cy; cam.tfz = m.cz;
        cam.tdist = clamp(m.radius * 2.85, 220, 960);
        if (Math.abs(cam.tpitch) < 0.18) {
          cam.tpitch = cam.tpitch < 0 ? -0.30 : 0.30;
        }
        if (o.onDomain) o.onDomain(m);
        wakeUp();
      },
      flyToNode(id) {
        const n = univ.byId.get(String(id));
        if (!n) return;
        selected = n; focusedDomain = n.domain;
        cam.tfx = n.x; cam.tfy = n.y; cam.tfz = n.z;
        cam.tdist = clamp(185, 165, 260);
        if (o.onSelect) o.onSelect(n);
        wakeUp();
      },
      setSearch(q) { searchQuery = String(q || ""); refreshSearch(); wakeUp(); return matchList.length; },
      nextMatch() {
        if (!matchList.length) return null;
        matchCursor = (matchCursor + 1) % matchList.length;
        const n = matchList[matchCursor];
        this.flyToNode(n.id);
        return { node: n, idx: matchCursor + 1, total: matchList.length };
      },
      setShowNebulae(v) { showNeb = !!v; nebForceDirty = true; wakeUp(); },
      setBridgesOnly(v) { bridgesOnly = !!v; wakeUp(); },
      setAutoDrift(v) { autoDrift = !!v; wakeUp(); },
      zoomBy(factor) { cam.tdist = clamp(cam.tdist / factor, minDist, maxDist); wakeUp(); },
      reset() {
        focusedDomain = ""; selected = null;
        cam.tfx = 0; cam.tfy = 0; cam.tfz = 0;
        cam.tyaw = 0.42; cam.tpitch = 0.24; cam.tdist = defaultDist;
        wakeUp();
      },
      setVisible(v) {
        wrap.style.display = v ? "block" : "none";
        if (v && !active) {
          active = true;
          syncRect();
          lastT = performance.now();
          nebForceDirty = true;
          wakeUp();
        } else if (!v && active) {
          active = false;
          if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
          if (idleTimer) { clearTimeout(idleTimer); idleTimer = 0; }
        }
      },
      destroy() {
        active = false;
        if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
        if (idleTimer) { clearTimeout(idleTimer); idleTimer = 0; }
        if (ro) { ro.disconnect(); ro = null; }
        wrap.removeEventListener("pointerdown", onDown);
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
        wrap.removeEventListener("dblclick", onDbl);
        wrap.removeEventListener("wheel", onWheel);
        wrap.removeEventListener("contextmenu", onCtx);
        window.removeEventListener("resize", onWinResizeScroll);
        window.removeEventListener("scroll", onWinResizeScroll);
        document.removeEventListener("visibilitychange", onVisibility);
        sprites.clear();
        if (glNeb) glNeb.destroy();
        wrap.remove();
      },
    };
  }

  root.AtelierNebula = { createNebulaViewer, buildUniverse, PALETTES, DOMAIN_COLORS };
})(typeof window !== "undefined" ? window : globalThis);
