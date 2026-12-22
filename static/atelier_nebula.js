/* ============================================================================
   ATELIER OF INQUIRY — 3D Volumetric Nebula Second Brain (v1.8.0)
   Pure WebGL1 volumetric FBM nebula + 3D parallax starfield + high-DPI
   projected synaptic filaments, traveling light pulses & Celestial Dossier.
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
    },
  };

  function currentThemeKey() {
    if (root.AtelierTheme && root.AtelierTheme.readTheme) return root.AtelierTheme.readTheme();
    if (typeof document !== "undefined" && document.body) {
      if (document.body.classList.contains("ivory-theme") || document.body.classList.contains("ivory")) return "ivory";
      if (document.body.classList.contains("solarcore-theme") || document.body.classList.contains("solarcore")) return "solarcore";
    }
    return "dark";
  }

  /* Pure WebGL1 volumetric FBM nebula fragment shader */
  const VS_NEB = `
    attribute vec2 aPos;
    varying vec2 vUv;
    void main() {
      vUv = aPos * 0.5 + 0.5;
      gl_Position = vec4(aPos, 0.0, 1.0);
    }
  `;

  const FS_NEB = `
    precision highp float;
    varying vec2 vUv;
    uniform vec2 uRes;
    uniform float uTime;
    uniform float uYaw;
    uniform float uPitch;
    uniform float uZoom;
    uniform vec3 uBg;
    uniform vec3 uNebA;
    uniform vec3 uNebB;
    uniform vec3 uNebC;
    uniform float uLight;
    uniform float uShowNeb;

    float hash31(vec3 p) {
      p = fract(p * 0.1031);
      p += dot(p, p.yzx + 33.33);
      return fract((p.x + p.y) * p.z);
    }
    float noise(vec3 p) {
      vec3 i = floor(p);
      vec3 f = fract(p);
      f = f * f * (3.0 - 2.0 * f);
      return mix(
        mix(mix(hash31(i + vec3(0,0,0)), hash31(i + vec3(1,0,0)), f.x),
            mix(hash31(i + vec3(0,1,0)), hash31(i + vec3(1,1,0)), f.x), f.y),
        mix(mix(hash31(i + vec3(0,0,1)), hash31(i + vec3(1,0,1)), f.x),
            mix(hash31(i + vec3(0,1,1)), hash31(i + vec3(1,1,1)), f.x), f.y),
        f.z
      );
    }
    float fbm(vec3 p) {
      float v = 0.0;
      float a = 0.52;
      mat3 rot = mat3(0.80, -0.60, 0.0, 0.60, 0.80, 0.0, 0.0, 0.0, 1.0);
      for (int i = 0; i < 5; i++) {
        v += a * noise(p);
        p = rot * p * 2.04 + vec3(1.7, 9.2, 3.1);
        a *= 0.50;
      }
      return v;
    }

    vec3 rotY(vec3 v, float a) {
      float c = cos(a), s = sin(a);
      return vec3(c * v.x + s * v.z, v.y, -s * v.x + c * v.z);
    }
    vec3 rotX(vec3 v, float a) {
      float c = cos(a), s = sin(a);
      return vec3(v.x, c * v.y - s * v.z, s * v.y + c * v.z);
    }

    void main() {
      vec2 sp = (gl_FragCoord.xy - 0.5 * uRes) / min(uRes.x, uRes.y);
      vec3 dir = normalize(vec3(sp * 1.15, 1.25));
      dir = rotX(dir, uPitch * 0.65);
      dir = rotY(dir, uYaw * 0.65);

      float t = uTime * 0.045;
      // Sculptural tilted galactic band
      float band = exp(-pow(abs(dir.y * 0.82 - dir.x * 0.34 + 0.12 * sin(dir.z * 3.0 + t)), 1.55) * 3.4);

      vec3 col = uBg;
      if (uShowNeb > 0.01) {
        // Domain-warped Van Gogh / JWST swirling volumetric clouds
        vec3 p = dir * (2.35 + uZoom * 0.32) + vec3(t, -t * 0.6, t * 0.35);
        float w1 = fbm(p);
        float w2 = fbm(p * 1.6 + vec3(w1 * 1.45, -w1 * 0.9, 2.4));
        float w3 = fbm(p * 2.8 - vec3(w2 * 1.2, t * 0.8, -w1));

        float gasA = smoothstep(0.28, 0.82, w2) * (0.42 + 0.88 * band);
        float gasB = smoothstep(0.32, 0.85, w1) * (0.35 + 0.65 * band);
        float filament = pow(smoothstep(0.48, 0.88, w3), 1.8) * (0.3 + 0.95 * band);
        float dustCore = smoothstep(0.55, 0.90, w2 * w1 * 1.75) * band;

        vec3 neb = uNebA * gasA * 0.56 + uNebB * gasB * 0.46 + uNebC * filament * 0.62;
        neb += mix(uNebA, uNebC, 0.55) * dustCore * 0.34;

        // Subtle dark molecular dust lane for dramatic chiaroscuro depth
        float lane = smoothstep(0.44, 0.72, fbm(dir * 3.8 + vec3(3.2, -1.5, t * 0.25)));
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

  function createGLNebula(canvas) {
    let gl = null;
    try {
      gl = canvas.getContext("webgl", { alpha: false, antialias: false, powerPreference: "high-performance" })
        || canvas.getContext("experimental-webgl", { alpha: false, antialias: false });
    } catch (_e) { gl = null; }
    if (!gl) return null;

    const compile = (type, src) => {
      const sh = gl.createShader(type);
      gl.shaderSource(sh, src);
      gl.compileShader(sh);
      if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
        gl.deleteShader(sh);
        return null;
      }
      return sh;
    };
    const vs = compile(gl.VERTEX_SHADER, VS_NEB);
    const fs = compile(gl.FRAGMENT_SHADER, FS_NEB);
    if (!vs || !fs) return null;
    const prog = gl.createProgram();
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) return null;

    gl.useProgram(prog);
    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    const aPos = gl.getAttribLocation(prog, "aPos");
    gl.enableVertexAttribArray(aPos);
    gl.vertexAttribPointer(aPos, 2, gl.FLOAT, false, 0, 0);

    const u = {};
    ["uRes", "uTime", "uYaw", "uPitch", "uZoom", "uBg", "uNebA", "uNebB", "uNebC", "uLight", "uShowNeb"].forEach(k => {
      u[k] = gl.getUniformLocation(prog, k);
    });

    return {
      gl,
      render(w, h, t, yaw, pitch, zoom, pal, showNeb) {
        if (canvas.width !== w || canvas.height !== h) {
          canvas.width = w;
          canvas.height = h;
        }
        gl.viewport(0, 0, w, h);
        gl.useProgram(prog);
        gl.uniform2f(u.uRes, w, h);
        gl.uniform1f(u.uTime, t);
        gl.uniform1f(u.uYaw, yaw);
        gl.uniform1f(u.uPitch, pitch);
        gl.uniform1f(u.uZoom, zoom);
        gl.uniform3f(u.uBg, pal.bg[0], pal.bg[1], pal.bg[2]);
        gl.uniform3f(u.uNebA, pal.nebA[0], pal.nebA[1], pal.nebA[2]);
        gl.uniform3f(u.uNebB, pal.nebB[0], pal.nebB[1], pal.nebB[2]);
        gl.uniform3f(u.uNebC, pal.nebC[0], pal.nebC[1], pal.nebC[2]);
        gl.uniform1f(u.uLight, pal.isLight ? 1.0 : 0.0);
        gl.uniform1f(u.uShowNeb, showNeb ? 1.0 : 0.0);
        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      },
      destroy() {
        try {
          gl.deleteBuffer(buf);
          gl.deleteProgram(prog);
          gl.deleteShader(vs);
          gl.deleteShader(fs);
        } catch (_e) {}
      },
    };
  }

  function hexToRgba(hex, a) {
    const h = String(hex || "#eac05b").replace("#", "");
    const n = h.length === 3 ? h.split("").map(c => c + c).join("") : h;
    const v = parseInt(n, 16);
    const r = (v >> 16) & 255, g = (v >> 8) & 255, b = v & 255;
    return `rgba(${r},${g},${b},${a})`;
  }

  /* 3D spherical spiral nebula layout for any graph data */
  function buildUniverse(rawGraph, includeVault) {
    const rawNodes = Array.isArray(rawGraph?.nodes) ? rawGraph.nodes : [];
    const rawEdges = Array.isArray(rawGraph?.edges) ? rawGraph.edges : [];

    const nodes = [];
    const byId = new Map();
    const domSet = new Set();

    for (const rn of rawNodes) {
      const kind = rn.type || rn.kind || "paper";
      if (!includeVault && (kind === "note" || kind === "vault")) continue;
      const dom = rn.domain || rn.pillar || (kind === "note" || kind === "vault" ? "Vault Notes" : "Research");
      domSet.add(dom);
      const n = Object.assign({}, rn, {
        id: String(rn.id || rn.title || Math.random()),
        label: String(rn.label || rn.title || rn.id || "Untitled"),
        kind,
        domain: dom,
        deg: 0,
        x: 0, y: 0, z: 0,
        color: "",
        _hay: `${rn.title || ""} ${rn.label || ""} ${dom} ${rn.authors || ""} ${(rn.tags || []).join(" ")}`.toLowerCase(),
      });
      nodes.push(n);
      byId.set(n.id, n);
    }

    const edges = [];
    const adj = new Map();
    for (const re of rawEdges) {
      const s = String(re.source ?? re.from ?? "");
      const t = String(re.target ?? re.to ?? "");
      if (!byId.has(s) || !byId.has(t) || s === t) continue;
      const sn = byId.get(s), tn = byId.get(t);
      const bridge = sn.domain !== tn.domain || re.type === "bridge" || re.kind === "bridge";
      edges.push({ s: sn, t: tn, bridge, w: Number(re.weight || 1), phase: ((hashStr(s + t) % 1000) / 1000) });
      sn.deg++; tn.deg++;
      if (!adj.has(s)) adj.set(s, new Set());
      if (!adj.has(t)) adj.set(t, new Set());
      adj.get(s).add(t); adj.get(t).add(s);
    }

    // Place domains in a lush 3D Fibonacci galaxy shell
    const domains = Array.from(domSet).sort();
    const domainMeta = new Map();
    const golden = Math.PI * (3 - Math.sqrt(5));
    const G = Math.max(1, domains.length);

    domains.forEach((dom, i) => {
      const y = G === 1 ? 0 : 1 - (i / (G - 1)) * 2;
      const radAtY = Math.sqrt(Math.max(0, 1 - y * y));
      const theta = golden * i;
      const dist = G === 1 ? 0 : 285 + (i % 3) * 48;
      const col = DOMAIN_COLORS[i % DOMAIN_COLORS.length];
      domainMeta.set(dom, {
        name: dom,
        color: col,
        cx: Math.cos(theta) * radAtY * dist,
        cy: y * dist * 0.62,
        cz: Math.sin(theta) * radAtY * dist,
        count: 0,
        radius: 110,
      });
    });

    // Place stars inside swirling 3D mini-spiral arms around their domain sun
    const grouped = new Map();
    for (const n of nodes) {
      if (!grouped.has(n.domain)) grouped.set(n.domain, []);
      grouped.get(n.domain).push(n);
    }

    for (const [dom, list] of grouped.entries()) {
      const meta = domainMeta.get(dom);
      meta.count = list.length;
      list.sort((a, b) => b.deg - a.deg);
      const rng = mulberry32(hashStr(dom));
      const armTiltX = (rng() - 0.5) * 1.1;
      const armTiltZ = (rng() - 0.5) * 1.1;
      const cxT = Math.cos(armTiltX), sxT = Math.sin(armTiltX);
      const czT = Math.cos(armTiltZ), szT = Math.sin(armTiltZ);
      let maxR = 75;

      list.forEach((n, idx) => {
        n.color = n.kind === "note" || n.kind === "vault" ? "#eac05b" : meta.color;
        if (idx === 0) {
          // Domain anchor hub right near galaxy heart
          n.x = meta.cx; n.y = meta.cy; n.z = meta.cz;
          return;
        }
        const frac = Math.sqrt(idx / Math.max(1, list.length));
        const r = 28 + frac * (82 + Math.min(86, list.length * 1.3));
        maxR = Math.max(maxR, r);
        const arm = (idx % 3) * (TAU / 3);
        const angle = arm + r * 0.026 + (rng() - 0.5) * 0.72;
        const spreadY = (rng() - 0.5) * (36 + (1 - frac) * 44);
        let lx = Math.cos(angle) * r;
        let ly = spreadY;
        let lz = Math.sin(angle) * r;
        // Tilt the galaxy disk organically in 3D
        const y1 = ly * cxT - lz * sxT;
        const z1 = ly * sxT + lz * cxT;
        const x2 = lx * czT - y1 * szT;
        const y2 = lx * szT + y1 * czT;
        n.x = meta.cx + x2;
        n.y = meta.cy + y2;
        n.z = meta.cz + z1;
      });
      meta.radius = maxR;
    }

    // Background deep-space 3D parallax dust stars (1,600 stars)
    const starRng = mulberry32(18890601); // Starry Night homage
    const bgStars = [];
    for (let i = 0; i < 1600; i++) {
      const u = starRng(), v = starRng();
      const th = u * TAU;
      const ph = Math.acos(2 * v - 1);
      const R = 620 + starRng() * 980;
      const tintPick = starRng();
      bgStars.push({
        x: R * Math.sin(ph) * Math.cos(th),
        y: R * Math.cos(ph) * 0.85,
        z: R * Math.sin(ph) * Math.sin(th),
        s: 0.55 + Math.pow(starRng(), 3) * 2.1,
        ph: starRng() * TAU,
        col: tintPick < 0.24 ? "#f6d98a" : tintPick < 0.52 ? "#c9a4f5" : tintPick < 0.78 ? "#9bb7f0" : "#f7f0df",
      });
    }

    return { nodes, edges, byId, adj, domains, domainMeta, bgStars };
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

    let univ = buildUniverse({ nodes: [], edges: [] }, true);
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
    let projected = [];
    let active = true;
    let rafId = 0;
    let lastT = performance.now();
    let startT = lastT;
    let fpsSm = 60;

    // 3D Spherical Orbit Camera with inertial damping & warp lerp
    const cam = {
      yaw: 0.42, pitch: 0.24, dist: 760,
      tyaw: 0.42, tpitch: 0.24, tdist: 760,
      fx: 0, fy: 0, fz: 0,
      tfx: 0, tfy: 0, tfz: 0,
      dragging: false, panning: false, moved: 0, lx: 0, ly: 0,
    };

    function projectPoint(px, py, pz, w, h, cy, sy, cp, sp) {
      let x = px - cam.fx;
      let y = py - cam.fy;
      let z = pz - cam.fz;
      // Rotate Y (yaw)
      const x1 = x * cy - z * sy;
      const z1 = x * sy + z * cy;
      // Rotate X (pitch)
      const y2 = y * cp - z1 * sp;
      const z2 = y * sp + z1 * cp;
      const cz = z2 + cam.dist;
      if (cz < 20) return null;
      const fov = Math.min(w, h) * 0.92;
      const sc = fov / cz;
      return { sx: w * 0.5 + x1 * sc, sy: h * 0.5 - y2 * sc, depth: cz, sc };
    }

    function refreshSearch() {
      matchSet.clear();
      matchList = [];
      matchCursor = -1;
      const q = searchQuery.trim().toLowerCase().replace(/^#/, "");
      if (!q) return;
      for (const n of univ.nodes) {
        if (n._hay.includes(q)) { matchSet.add(n.id); matchList.push(n); }
      }
      matchList.sort((a, b) => b.deg - a.deg);
    }

    function drawStar(c, x, y, r, color, spike) {
      c.save();
      if (spike) {
        const len = r * (3.2 + Math.min(2.4, spike * 0.2));
        const g = c.createRadialGradient(x, y, 0, x, y, len * 0.85);
        g.addColorStop(0, hexToRgba(color, 0.92));
        g.addColorStop(0.28, hexToRgba(color, 0.34));
        g.addColorStop(1, "rgba(0,0,0,0)");
        c.fillStyle = g;
        c.beginPath(); c.arc(x, y, len * 0.85, 0, TAU); c.fill();

        c.strokeStyle = hexToRgba("#fff7e2", 0.55);
        c.lineWidth = Math.max(0.7, r * 0.22);
        c.beginPath();
        c.moveTo(x - len, y); c.lineTo(x + len, y);
        c.moveTo(x, y - len * 0.88); c.lineTo(x, y + len * 0.88);
        c.stroke();
      } else {
        const g = c.createRadialGradient(x, y, 0, x, y, r * 2.5);
        g.addColorStop(0, hexToRgba(color, 0.95));
        g.addColorStop(0.42, hexToRgba(color, 0.32));
        g.addColorStop(1, "rgba(0,0,0,0)");
        c.fillStyle = g;
        c.beginPath(); c.arc(x, y, r * 2.5, 0, TAU); c.fill();
      }
      c.fillStyle = "#fff9ec";
      c.beginPath(); c.arc(x, y, Math.max(1.0, r * 0.62), 0, TAU); c.fill();
      c.restore();
    }

    function drawDiamond(c, x, y, r, color) {
      c.save();
      const g = c.createRadialGradient(x, y, 0, x, y, r * 2.8);
      g.addColorStop(0, hexToRgba(color, 0.92));
      g.addColorStop(0.45, hexToRgba(color, 0.28));
      g.addColorStop(1, "rgba(0,0,0,0)");
      c.fillStyle = g;
      c.beginPath(); c.arc(x, y, r * 2.8, 0, TAU); c.fill();
      c.translate(x, y);
      c.rotate(Math.PI / 4);
      c.fillStyle = color;
      c.fillRect(-r * 0.72, -r * 0.72, r * 1.44, r * 1.44);
      c.fillStyle = "#fff8e8";
      c.fillRect(-r * 0.32, -r * 0.32, r * 0.64, r * 0.64);
      c.restore();
    }

    function frame(now) {
      if (!active) return;
      const dt = Math.min(0.05, Math.max(0.001, (now - lastT) / 1000));
      lastT = now;
      const t = (now - startT) / 1000;
      fpsSm = lerp(fpsSm, 1 / dt, 0.08);

      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const cw = Math.max(200, wrap.clientWidth);
      const ch = Math.max(200, wrap.clientHeight);
      const pw = Math.round(cw * dpr);
      const ph = Math.round(ch * dpr);

      if (autoDrift && !cam.dragging && !hovered) {
        cam.tyaw += dt * 0.055;
      }

      const sm = Math.min(1, dt * 6.5);
      cam.yaw = lerp(cam.yaw, cam.tyaw, sm);
      cam.pitch = lerp(cam.pitch, clamp(cam.tpitch, -1.32, 1.32), sm);
      cam.dist = lerp(cam.dist, clamp(cam.tdist, 160, 1480), sm);
      cam.fx = lerp(cam.fx, cam.tfx, sm);
      cam.fy = lerp(cam.fy, cam.tfy, sm);
      cam.fz = lerp(cam.fz, cam.tfz, sm);

      const pal = PALETTES[currentThemeKey()] || PALETTES.dark;
      const zoomNorm = clamp((900 - cam.dist) / 700, 0, 1);

      if (glNeb) {
        // Render shader at crisp 0.72× DPR for ultra-smooth 60fps everywhere
        const gw = Math.max(320, Math.round(cw * Math.min(1.15, dpr * 0.75)));
        const gh = Math.max(220, Math.round(ch * Math.min(1.15, dpr * 0.75)));
        glNeb.render(gw, gh, t, cam.yaw, cam.pitch, zoomNorm, pal, showNeb);
      }

      if (hudCanvas.width !== pw || hudCanvas.height !== ph) {
        hudCanvas.width = pw; hudCanvas.height = ph;
      }
      ctx.save();
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      if (glNeb) ctx.clearRect(0, 0, cw, ch);
      else {
        ctx.fillStyle = pal.canvasBg;
        ctx.fillRect(0, 0, cw, ch);
      }

      const cy = Math.cos(cam.yaw), sy = Math.sin(cam.yaw);
      const cp = Math.cos(cam.pitch), sp = Math.sin(cam.pitch);

      // 1. Deep 3D parallax starfield
      for (let i = 0; i < univ.bgStars.length; i++) {
        const s = univ.bgStars[i];
        const p = projectPoint(s.x, s.y, s.z, cw, ch, cy, sy, cp, sp);
        if (!p || p.sx < -4 || p.sx > cw + 4 || p.sy < -4 || p.sy > ch + 4) continue;
        const tw = 0.45 + 0.55 * (0.5 + 0.5 * Math.sin(t * 1.4 + s.ph));
        const a = clamp(tw * (pal.isLight ? 0.35 : 0.72), 0.1, 0.85);
        ctx.fillStyle = hexToRgba(pal.isLight ? "#5d4f72" : s.col, a);
        ctx.beginPath(); ctx.arc(p.sx, p.sy, Math.max(0.5, s.s * p.sc * 0.85), 0, TAU); ctx.fill();
      }

      // 2. Domain volumetric nebula emission glows + delicate astrolabe rings
      const domScreen = [];
      for (const meta of univ.domainMeta.values()) {
        const p = projectPoint(meta.cx, meta.cy, meta.cz, cw, ch, cy, sy, cp, sp);
        if (!p) continue;
        const sr = meta.radius * p.sc;
        domScreen.push({ meta, p, sr });
        if (showNeb) {
          const dim = focusedDomain && focusedDomain !== meta.name ? 0.25 : 1.0;
          const rg = ctx.createRadialGradient(p.sx, p.sy, 0, p.sx, p.sy, Math.max(20, sr * 1.55));
          rg.addColorStop(0, hexToRgba(meta.color, (pal.isLight ? 0.14 : 0.24) * dim));
          rg.addColorStop(0.45, hexToRgba(meta.color, (pal.isLight ? 0.06 : 0.10) * dim));
          rg.addColorStop(1, "rgba(0,0,0,0)");
          ctx.fillStyle = rg;
          ctx.beginPath(); ctx.arc(p.sx, p.sy, Math.max(20, sr * 1.55), 0, TAU); ctx.fill();

          // Delicate tilted orbital ring around active/focused galaxies
          if (sr > 26 && (!focusedDomain || focusedDomain === meta.name)) {
            ctx.save();
            ctx.translate(p.sx, p.sy);
            ctx.rotate(t * 0.04 + (meta.name.length % 5) * 0.3);
            ctx.strokeStyle = hexToRgba(meta.color, pal.isLight ? 0.22 : 0.20);
            ctx.lineWidth = 0.8;
            ctx.setLineDash([4, 7]);
            ctx.beginPath();
            ctx.ellipse(0, 0, sr * 1.04, sr * 0.42, 0, 0, TAU);
            ctx.stroke();
            ctx.restore();
          }
        }
      }

      // 3. Project all nodes
      const projMap = new Map();
      projected = [];
      for (const n of univ.nodes) {
        const p = projectPoint(n.x, n.y, n.z, cw, ch, cy, sy, cp, sp);
        if (!p) continue;
        const item = { n, sx: p.sx, sy: p.sy, depth: p.depth, sc: p.sc };
        projMap.set(n.id, item);
        projected.push(item);
      }

      // Determine illuminated neighborhood
      const focusNode = hovered || selected;
      const focusSet = new Set();
      if (focusNode) {
        focusSet.add(focusNode.id);
        const nb = univ.adj.get(focusNode.id);
        if (nb) nb.forEach(id => focusSet.add(id));
      }

      // 4. Curved 3D Bezier synaptic filaments + traveling light pulses
      if (!pal.isLight) ctx.globalCompositeOperation = "lighter";
      const hasSearch = matchSet.size > 0;
      for (let i = 0; i < univ.edges.length; i++) {
        const e = univ.edges[i];
        if (bridgesOnly && !e.bridge) continue;
        const a = projMap.get(e.s.id), b = projMap.get(e.t.id);
        if (!a || !b) continue;
        if ((a.sx < -80 && b.sx < -80) || (a.sx > cw + 80 && b.sx > cw + 80)) continue;

        const inFocus = focusNode && (e.s.id === focusNode.id || e.t.id === focusNode.id);
        const inDom = !focusedDomain || e.s.domain === focusedDomain || e.t.domain === focusedDomain;
        let alpha = e.bridge ? 0.24 : 0.10;
        if (focusNode) alpha = inFocus ? 0.85 : 0.03;
        else if (focusedDomain && !inDom) alpha *= 0.2;
        else if (hasSearch && !matchSet.has(e.s.id) && !matchSet.has(e.t.id)) alpha *= 0.18;

        const mx = (a.sx + b.sx) * 0.5;
        const my = (a.sy + b.sy) * 0.5 - (e.bridge ? 26 : 10) * Math.min(1.4, (a.sc + b.sc) * 0.5);
        const col = e.bridge ? pal.bridge : e.s.color;

        ctx.strokeStyle = hexToRgba(col, pal.isLight ? alpha * 0.9 : alpha);
        ctx.lineWidth = inFocus ? 1.55 : e.bridge ? 1.05 : 0.65;
        ctx.beginPath();
        ctx.moveTo(a.sx, a.sy);
        ctx.quadraticCurveTo(mx, my, b.sx, b.sy);
        ctx.stroke();

        // Traveling synaptic gold pulse on focused filaments or bridges
        if (inFocus || (e.bridge && !focusNode && (i % 3 === 0))) {
          const u = (t * (inFocus ? 0.55 : 0.22) + e.phase) % 1;
          const mu = 1 - u;
          const px = mu * mu * a.sx + 2 * mu * u * mx + u * u * b.sx;
          const py = mu * mu * a.sy + 2 * mu * u * my + u * u * b.sy;
          ctx.fillStyle = hexToRgba(pal.gold, inFocus ? 0.95 : 0.72);
          ctx.beginPath(); ctx.arc(px, py, inFocus ? 2.4 : 1.7, 0, TAU); ctx.fill();
        }
      }
      ctx.globalCompositeOperation = "source-over";

      // 5. Depth-sorted 3D nodes (back to front)
      projected.sort((a, b) => b.depth - a.depth);
      const labelBoxes = [];
      const tryLabel = (text, x, y, font, color, pad = 3) => {
        ctx.save();
        ctx.font = font;
        const tw = ctx.measureText(text).width;
        const th = 14;
        const x0 = x - pad, x1 = x + tw + pad, y0 = y - th + 1 - pad, y1 = y + 4 + pad;
        for (let j = 0; j < labelBoxes.length; j++) {
          const b = labelBoxes[j];
          if (x0 < b[2] && x1 > b[0] && y0 < b[3] && y1 > b[1]) { ctx.restore(); return false; }
        }
        labelBoxes.push([x0, y0, x1, y1]);
        ctx.fillStyle = color;
        ctx.shadowColor = pal.isLight ? "rgba(242,236,223,0.92)" : "rgba(7,4,14,0.94)";
        ctx.shadowBlur = 7;
        ctx.fillText(text, x, y);
        ctx.restore();
        return true;
      };

      for (const item of projected) {
        const n = item.n;
        if (item.sx < -40 || item.sx > cw + 40 || item.sy < -40 || item.sy > ch + 40) continue;
        const isHit = matchSet.has(n.id);
        const isFoc = focusNode && focusNode.id === n.id;
        const inNb = !focusNode || focusSet.has(n.id);
        const inDom = !focusedDomain || n.domain === focusedDomain;

        let alpha = inNb ? 1.0 : 0.16;
        if (!focusNode && focusedDomain && !inDom) alpha = 0.18;
        if (!focusNode && hasSearch && !isHit) alpha = 0.14;

        const baseR = (n.kind === "textbook" ? 4.4 : n.kind === "note" || n.kind === "vault" ? 3.8 : 2.3 + Math.min(3.5, Math.sqrt(n.deg) * 0.85));
        const r = clamp(baseR * item.sc * 1.15, 1.3, 12);

        ctx.save();
        ctx.globalAlpha = alpha;
        if (n.kind === "note" || n.kind === "vault") {
          drawDiamond(ctx, item.sx, item.sy, r, pal.gold);
        } else {
          const spike = (isFoc || isHit || n.kind === "textbook" || n.deg >= 7) ? Math.max(1, n.deg * 0.45) : 0;
          drawStar(ctx, item.sx, item.sy, r, isHit ? pal.gold : n.color, spike);
        }
        if (isFoc) {
          ctx.strokeStyle = hexToRgba(pal.gold, 0.9);
          ctx.lineWidth = 1.25;
          ctx.beginPath(); ctx.arc(item.sx, item.sy, r * 2.1 + Math.sin(t * 4) * 1.5, 0, TAU); ctx.stroke();
        }
        ctx.restore();

        // Clean collision-culled labels: never clutter the nebula overview
        const showLbl = isFoc
          || (isHit && matchSet.size <= 10)
          || (focusedDomain && focusedDomain === n.domain && n.deg >= 8 && item.sc > 1.35)
          || (!focusedDomain && item.sc > 2.25 && n.deg >= 7 && inNb);
        if (showLbl) {
          const txt = n.label.length > 34 ? n.label.slice(0, 32) + "…" : n.label;
          const font = isFoc ? '500 12.5px "Fraunces", "Palatino Linotype", Georgia, serif' : '400 10.5px "Hanken Grotesk", "Segoe UI", sans-serif';
          tryLabel(txt, item.sx + r + 8, item.sy + 4, font, isFoc ? pal.gold : pal.ink, 4);
        }
      }

      // 6. Floating 3D-projected constellation names (always clean, collision-free)
      for (const { meta, p, sr } of domScreen) {
        if (focusedDomain && focusedDomain !== meta.name && !hovered) continue;
        if (sr < 20 && !focusedDomain) continue;
        ctx.save();
        const op = focusedDomain === meta.name ? 0.96 : clamp((sr - 18) / 130, 0.50, 0.92);
        ctx.globalAlpha = op;
        ctx.font = 'italic 500 15.5px "Fraunces", "Palatino Linotype", Georgia, serif';
        ctx.textAlign = "center";
        const ly = p.sy - Math.min(76, sr * 0.44);
        ctx.shadowColor = pal.isLight ? "rgba(242,236,223,0.95)" : "rgba(6,4,12,0.96)";
        ctx.shadowBlur = 12;
        ctx.fillStyle = pal.isLight ? meta.color : "#f7f0df";
        ctx.fillText(meta.name, p.sx, ly);
        ctx.font = '400 9.5px "Azeret Mono", Consolas, monospace';
        ctx.fillStyle = pal.gold;
        ctx.fillText(`${meta.count} stars`, p.sx, ly + 15);
        ctx.restore();
      }

      ctx.restore();

      if (o.onStats) {
        o.onStats({
          fps: Math.round(fpsSm),
          stars: univ.nodes.length,
          links: univ.edges.length,
          domains: univ.domains.length,
          zoomPct: Math.round((760 / cam.dist) * 100),
          focusedDomain,
        });
      }

      rafId = requestAnimationFrame(frame);
    }

    function pickNode(clientX, clientY) {
      const rect = wrap.getBoundingClientRect();
      const x = clientX - rect.left;
      const y = clientY - rect.top;
      let best = null, bestD = 18;
      for (let i = projected.length - 1; i >= 0; i--) {
        const it = projected[i];
        const d = Math.hypot(it.sx - x, it.sy - y);
        if (d < bestD) { bestD = d; best = it.n; }
      }
      return best;
    }

    function onDown(ev) {
      cam.dragging = true;
      cam.panning = ev.button === 2 || ev.shiftKey;
      cam.moved = 0;
      cam.lx = ev.clientX;
      cam.ly = ev.clientY;
      wrap.style.cursor = "grabbing";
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
          const sc = cam.dist * 0.0014;
          cam.tfx -= dx * cy * sc;
          cam.tfz += dx * sy * sc;
          cam.tfy += dy * sc;
        } else {
          cam.tyaw -= dx * 0.0065;
          cam.tpitch = clamp(cam.tpitch + dy * 0.0055, -1.28, 1.28);
        }
      } else {
        const hit = pickNode(ev.clientX, ev.clientY);
        if (hit !== hovered) {
          hovered = hit;
          wrap.style.cursor = hit ? "pointer" : "grab";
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
          cam.tdist = Math.min(cam.tdist, 360);
        }
        if (o.onSelect) o.onSelect(hit);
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
      cam.tdist = clamp(cam.tdist * (1 + Math.sign(ev.deltaY) * 0.12), 160, 1480);
    }
    function onCtx(ev) { ev.preventDefault(); }

    wrap.addEventListener("pointerdown", onDown);
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    wrap.addEventListener("dblclick", onDbl);
    wrap.addEventListener("wheel", onWheel, { passive: false });
    wrap.addEventListener("contextmenu", onCtx);

    rafId = requestAnimationFrame(frame);

    return {
      setGraph(rawGraph, includeVault = true) {
        univ = buildUniverse(rawGraph, includeVault);
        refreshSearch();
        return univ;
      },
      getDomains() { return Array.from(univ.domainMeta.values()); },
      flyToDomain(dom) {
        focusedDomain = dom || "";
        if (!dom) {
          cam.tfx = 0; cam.tfy = 0; cam.tfz = 0; cam.tdist = 760;
          if (o.onDomain) o.onDomain(null);
          return;
        }
        const m = univ.domainMeta.get(dom);
        if (!m) return;
        selected = null;
        cam.tfx = m.cx; cam.tfy = m.cy; cam.tfz = m.cz;
        cam.tdist = Math.max(240, m.radius * 2.5);
        if (o.onDomain) o.onDomain(m);
      },
      flyToNode(id) {
        const n = univ.byId.get(String(id));
        if (!n) return;
        selected = n; focusedDomain = n.domain;
        cam.tfx = n.x; cam.tfy = n.y; cam.tfz = n.z; cam.tdist = 310;
        if (o.onSelect) o.onSelect(n);
      },
      setSearch(q) { searchQuery = String(q || ""); refreshSearch(); return matchList.length; },
      nextMatch() {
        if (!matchList.length) return null;
        matchCursor = (matchCursor + 1) % matchList.length;
        const n = matchList[matchCursor];
        this.flyToNode(n.id);
        return { node: n, idx: matchCursor + 1, total: matchList.length };
      },
      setShowNebulae(v) { showNeb = !!v; },
      setBridgesOnly(v) { bridgesOnly = !!v; },
      setAutoDrift(v) { autoDrift = !!v; },
      zoomBy(factor) { cam.tdist = clamp(cam.tdist / factor, 160, 1480); },
      reset() {
        focusedDomain = ""; selected = null;
        cam.tfx = 0; cam.tfy = 0; cam.tfz = 0;
        cam.tyaw = 0.42; cam.tpitch = 0.24; cam.tdist = 760;
      },
      setVisible(v) {
        wrap.style.display = v ? "block" : "none";
        if (v && !active) { active = true; lastT = performance.now(); rafId = requestAnimationFrame(frame); }
        else if (!v && active) { active = false; cancelAnimationFrame(rafId); }
      },
      destroy() {
        active = false;
        cancelAnimationFrame(rafId);
        wrap.removeEventListener("pointerdown", onDown);
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
        wrap.removeEventListener("dblclick", onDbl);
        wrap.removeEventListener("wheel", onWheel);
        wrap.removeEventListener("contextmenu", onCtx);
        if (glNeb) glNeb.destroy();
        wrap.remove();
      },
    };
  }

  root.AtelierNebula = { createNebulaViewer, buildUniverse, PALETTES, DOMAIN_COLORS };
})(typeof window !== "undefined" ? window : globalThis);
