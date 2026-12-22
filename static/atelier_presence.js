/* Atelier presence: how the companion lives on the desktop.
   - game / full-screen awareness (park, stop roaming, pause hands-free mic, hold nudges until the game ends)
   - perching on real windows and the taskbar, walking instead of teleporting, avoiding the cursor, crossing monitors
   - mood tags -> face, audio -> mouth shapes (visemes), next timer / reminder in her aura
   - welcome back with a "fewer check-ins" wave-off, sleepy late at night, Peek mode, Claude Code captions
   Pure helpers are exported for tests (node). Runtime starts with AtelierPresence.attach(api) from orb.html. */
(function (root) {
  const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);
  const lerp = (a, b, k) => a + (b - a) * k;

  /* ---------- mood tags ---------- */
  const MOODS = ["happy", "thinking", "sad", "excited", "calm"];
  const MOOD_ALIASES = {
    happy: "happy", glad: "happy", playful: "happy", amused: "happy", proud: "happy", warm: "happy", smug: "happy",
    thinking: "thinking", curious: "thinking", thoughtful: "thinking", pondering: "thinking", focused: "thinking",
    sad: "sad", sorry: "sad", concerned: "sad", worried: "sad", apologetic: "sad", gentle: "sad",
    excited: "excited", surprised: "excited", eager: "excited", thrilled: "excited", delighted: "excited",
    calm: "calm", neutral: "calm", serious: "calm", relaxed: "calm", sleepy: "calm",
  };
  function parseMood(text) {
    let mood = null;
    const out = String(text || "").replace(/\[\s*(?:mood\s*:\s*)?([a-z]{3,12})\s*\]|\(\s*mood\s*:\s*([a-z]{3,12})\s*\)/gi, (m, a, b) => {
      const w = MOOD_ALIASES[String(a || b).toLowerCase()];
      if (!w) return m;
      mood = w; return "";
    });
    return { mood, text: mood ? out.replace(/[ \t]{2,}/g, " ").replace(/^[ \t]+/gm, "") : out };
  }

  /* ---------- visemes: vowel-ish mouth shapes from the speech spectrum ----------
     bytes: AnalyserNode.getByteFrequencyData output (or pre-read bins array).
     F1 (300-900 Hz) opens the jaw; strong F2 (1.6-3 kHz) over F1 spreads the lips (E/I);
     energy piled low with little F2 rounds them (O/U); hiss (4-8 kHz) shows teeth (S). */
  function readSpectrum(analyser, buf) {
    if (!analyser || !analyser.frequencyBinCount) return buf || null;
    const out = (buf && buf.length === analyser.frequencyBinCount) ? buf : new Uint8Array(analyser.frequencyBinCount);
    analyser.getByteFrequencyData(out);
    return out;
  }
  function visemeFromSpectrum(bytes, sampleRate, fftSize, preReadBins) {
    const src = preReadBins || bytes;
    const n = src ? src.length : 0;
    if (!n) return { open: 0, wide: 0, round: 0, shape: "M" };
    const hz = (sampleRate || 48000) / (fftSize || n * 2);
    const band = (a, b) => {
      const i0 = Math.max(1, Math.floor(a / hz)), i1 = Math.min(n - 1, Math.max(i0, Math.ceil(b / hz)));
      let s = 0; for (let i = i0; i <= i1; i++) s += src[i]; return s / ((i1 - i0 + 1) * 255);
    };
    const low = band(250, 900), mid = band(900, 1600), high = band(1600, 3200), hiss = band(4000, 8000);
    const energy = low * 0.5 + mid * 0.3 + high * 0.2;
    const open = clamp((energy - 0.06) / 0.38, 0, 1);
    if (open < 0.08) return { open: 0, wide: 0, round: 0, shape: "M" };
    const voiced = low + mid + high + 1e-6;
    const wide = clamp((high / voiced - 0.22) * 3.2, 0, 1);
    const round = clamp((low / voiced - 0.55) * 3.0 - wide * 0.5, 0, 1);
    let shape = "A";
    if (hiss > Math.max(low, 0.12) * 1.1) shape = "S";
    else if (wide > 0.5) shape = open > 0.5 ? "E" : "I";
    else if (round > 0.45) shape = open > 0.45 ? "O" : "U";
    return { open, wide, round, shape };
  }

  /* ---------- roaming geometry (logical screen px) ---------- */
  // window left edge for a seat on a ledge: avoid the caption buttons (right ~170 px) and the very left edge
  function seatX(ledge, winW, rnd, bodyW) {
    const r = rnd == null ? Math.random() : rnd, half = winW / 2, body = bodyW || 160;
    const lo = ledge.x0 + body * 0.4, hi = ledge.x1 - (ledge.kind === "window" ? 170 : body * 0.4);
    const cx = hi > lo ? lo + r * (hi - lo) : (ledge.x0 + ledge.x1) / 2;
    return Math.round(cx - half);
  }
  function monitorOf(x, y, monitors) {
    for (let i = 0; i < (monitors || []).length; i++) {
      const r = monitors[i].rect; if (x >= r[0] && x < r[2] && y >= r[1] && y < r[3]) return i;
    }
    return 0;
  }
  // the cursor is "in her way" near her seat strip, outside her own body box (hover over her is a look, not a threat)
  function cursorThreat(cursor, box, pad) {
    if (!cursor || !box) return false;
    const [x, y] = cursor, p = pad == null ? 70 : pad;
    const inBody = x >= box.x0 && x <= box.x1 && y >= box.y0 && y <= box.y1;
    const near = x >= box.x0 - p && x <= box.x1 + p && y >= box.y1 - 40 && y <= box.y1 + 70;
    return near && !inBody;
  }
  // where to wait out a game: another monitor if there is one, else the bottom-right edge of this one
  function parkSpot(monitors, gameMon, winW, winH, curMon) {
    const ms = monitors || [];
    let i = gameMon == null ? (curMon || 0) : gameMon;
    if (ms.length > 1 && gameMon != null) { const other = ms.findIndex((_, k) => k !== gameMon); if (other >= 0) i = other; }
    const m = ms[i]; if (!m) return null;
    const w = m.work;
    return { x: Math.round(w[2] - winW), y: Math.round(w[3] - winH - 4), mon: i };  // inside the work area: the app clamps there anyway
  }
  function pickWeighted(items, rnd) {
    const tot = items.reduce((a, b) => a + b.w, 0); if (!tot) return null;
    let r = (rnd == null ? Math.random() : rnd) * tot;
    for (const it of items) { r -= it.w; if (r <= 0) return it; }
    return items[items.length - 1];
  }
  function isLate(d, start, end) {
    const hm = s => { const [h, m] = String(s).split(":").map(Number); return h * 60 + m; };
    const cur = d.getHours() * 60 + d.getMinutes(), a = hm(start || "23:30"), b = hm(end || "06:00");
    return a > b ? (cur >= a || cur < b) : (cur >= a && cur < b);
  }
  function fmtLeft(sec) {
    sec = Math.max(0, Math.round(sec));
    const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60;
    return h ? `${h}:${String(m).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
  }

  /* Roamer: window-aware desktop movement (runtime uses ferrofluid nanotech teleportation: zero sliding, zero flipping;
     default opts.teleport=false preserves legacy walk/hop stepping for unit tests).
     ctx per step: {winPos:{x,y,w,h}, screen, monitors, ledges, cursor, busy, hovered, mode, roam, canRoam,
                    park:{x,y}|null, avoid, cross, sitDrop, onMove}
     returns {walk: 0|1, face: ±1, hop: 0..1, sit: 0|1, glitch: 0..1, parked,
              warp: 0..1, warpDir: -1|0|1, warpPhase: string, warpSeed: number} */
  function createRoamer(rand, opts) {
    const R = rand || Math.random;
    const teleport = !!(opts && opts.teleport);
    const WARP_OUT_DUR = 0.46, WARP_IN_DUR = 0.48, RELOCATE_MIN_HOLD = 0.06, RELOCATE_MAX_HOLD = 0.14, WARP_MAX_AGE = 3.0;
    let cur = null, plan = [], move = null, idle = 6 + R() * 6, face = 1, sitting = false, lastSent = null, settle = 0, cool = 0;
    let warp = null, warpSeq = 1, avoidCool = 0;
    let G = -4;  // feet gap: px between her feet and the window's bottom edge
    const standY = (ledgeY, h) => Math.round(ledgeY - h + G);
    const yFor = (ledge, h, sit, drop) => standY(ledge.y, h) + (sit && ledge.kind === "window" ? Math.round(drop || 0) : 0);
    const floorOf = (ctx, mi) => (ctx.ledges || []).find(l => l.kind === "floor" && l.mon === mi) || floorFromScreen(ctx);
    function floorFromScreen(ctx) {
      const s = ctx.screen || { wx: 0, wy: 0, ww: 1920, wh: 1080 };
      return { kind: "floor", x0: s.wx, x1: s.wx + s.ww, y: s.wy + s.wh, mon: 0, hwnd: 0 };
    }
    function send(ctx, x, y, force) { lastSent = { x: Math.round(x), y: Math.round(y) }; ctx.onMove(lastSent.x, lastSent.y, !!force); }
    function startWalk(ctx, tx, speed) {
      const p = ctx.winPos; if (Math.abs(tx - p.x) < 6) return false;
      move = { type: "walk", x: p.x, y: p.y, tx, speed: speed || 105 }; face = tx > p.x ? 1 : -1; sitting = false; return true;
    }
    function startHop(ctx, to, ledge, glitch) {
      const p = ctx.winPos, d = Math.hypot(to.x - p.x, to.y - p.y);
      move = { type: "hop", from: { x: p.x, y: p.y }, to, ledge, ph: 0, dur: clamp(d / 520, 0.45, 1.2), glitch: !!glitch, arc: clamp(d * 0.12, 18, 70) };
      face = to.x >= p.x ? 1 : -1; sitting = false;
    }
    // --- Ferrofluid / nanotech teleportation FSM (zero sliding, zero horizontal flipping) ---
    function startWarp(ctx, to, ledge, sit, reason, fast) {
      const p = ctx.winPos;
      warp = {
        phase: "out", p: 0, holdT: 0, age: 0, fast: fast || 1,
        origin: { x: p.x, y: p.y },
        to: { x: Math.round(to.x), y: Math.round(to.y) },
        landPos: null, ledge: ledge || null, sit: !!sit,
        reason: reason || "roam",
        seed: ((warpSeq++ * 1.6180339) % 97) + 1,
        sent: false, aborted: false,
      };
      face = 1;
    }
    function cancelWarp(fast) {
      if (!warp) return;
      warp.aborted = true;
      warp.fast = Math.max(warp.fast || 1, fast || 2.4);
      if (warp.phase === "out") warp.phase = "cancel";
      else if (warp.phase === "hold") { warp.phase = "in"; warp.p = 1; }
    }
    function chooseTeleport(ctx) {
      const p = ctx.winPos, w = p.w, h = p.h, mons = ctx.monitors || [];
      const here = monitorOf(p.x + w / 2, p.y + h - 10, mons);
      const optsL = [];
      for (const l of ctx.ledges || []) {
        if (l.kind === "window") optsL.push({ w: 3, l });
        else if (l.mon === here) optsL.push({ w: 3, l });
        else if (ctx.cross) optsL.push({ w: 1, l });
      }
      if (!optsL.length) optsL.push({ w: 1, l: floorFromScreen(ctx) });
      const pick = pickWeighted(optsL, R()); if (!pick) return;
      const L = pick.l;
      let sx = seatX(L, w, R());
      const sit = L.kind === "window" || R() < 0.3;
      const ty = yFor(L, h, sit, ctx.sitDrop);
      if (Math.hypot(sx - p.x, ty - p.y) < 70) {
        const alt = seatX(L, w, sx > (L.x0 + L.x1 - w) * 0.5 ? 0.15 : 0.85);
        if (Math.hypot(alt - p.x, ty - p.y) >= 60) sx = alt;
        else return;
      }
      startWarp(ctx, { x: sx, y: ty }, L, sit, "roam", 1.0);
    }
    function advanceWarp(dt, ctx, out, p, engaged, roamOff) {
      warp.age += dt;
      if (warp.age > WARP_MAX_AGE) {
        warp = null;
        out.sit = sitting ? 1 : 0;
        return out;
      }
      if (warp.phase === "out") {
        const dragged = !!(ctx.dragging || Math.hypot(p.x - warp.origin.x, p.y - warp.origin.y) > 16);
        if (dragged) {
          warp.phase = "cancel"; warp.aborted = true; warp.fast = 2.6;
          cur = null; sitting = false; lastSent = null; idle = 25;
        } else if (warp.reason !== "park" && (roamOff || ctx.hovered || (engaged && warp.p < 0.5))) {
          warp.phase = "cancel"; warp.aborted = true; warp.fast = Math.max(warp.fast, 2.2);
          idle = Math.max(idle, 8 + R() * 6);
        } else {
          const rate = (engaged && warp.reason !== "park") ? Math.max(warp.fast, 2.2) : warp.fast;
          warp.p = Math.min(1, warp.p + (dt * rate) / WARP_OUT_DUR);
          if (warp.p >= 1) {
            if (warp.ledge && warp.ledge.kind === "window") {
              const live = (ctx.ledges || []).find(l => l.kind === "window" && l.hwnd === warp.ledge.hwnd);
              if (!live) {
                const fl = floorOf(ctx, warp.ledge.mon);
                warp.to = { x: Math.round(clamp(warp.to.x, fl.x0, fl.x1 - p.w)), y: standY(fl.y, p.h) };
                warp.ledge = fl; warp.sit = false;
              } else if (live.x0 !== warp.ledge.x0 || live.y !== warp.ledge.y) {
                warp.to.x = Math.round(warp.to.x + (live.x0 - warp.ledge.x0));
                warp.to.y = yFor(live, p.h, warp.sit, ctx.sitDrop);
                warp.ledge = live;
              }
            }
            warp.phase = "hold"; warp.holdT = 0; warp.sent = true;
            cur = warp.ledge || null; sitting = !!warp.sit;
            send(ctx, warp.to.x, warp.to.y, true);
            if (warp.reason === "park") cool = 0.6;
          }
        }
      } else if (warp.phase === "hold") {
        warp.holdT += dt;
        const movedFromOrigin = Math.hypot(p.x - warp.origin.x, p.y - warp.origin.y) > 12;
        const nearTarget = Math.hypot(p.x - warp.to.x, p.y - warp.to.y) <= 20;
        const maxHold = (engaged || roamOff) ? 0.08 : RELOCATE_MAX_HOLD;
        const minHold = (engaged || roamOff) ? 0.03 : RELOCATE_MIN_HOLD;
        if (ctx.dragging) {
          warp.phase = "in"; warp.p = 1; warp.fast = 2.6; warp.aborted = true;
          warp.landPos = { x: p.x, y: p.y }; cur = null; sitting = false; lastSent = null; idle = 25;
        } else if (((movedFromOrigin || nearTarget) && warp.holdT >= minHold) || warp.holdT >= maxHold) {
          warp.phase = "in"; warp.p = 1; warp.landPos = { x: p.x, y: p.y };
          if (engaged || roamOff) warp.fast = Math.max(warp.fast, 2.2);
        }
      } else if (warp.phase === "in") {
        const dragged = !!(ctx.dragging || (warp.landPos && Math.hypot(p.x - warp.landPos.x, p.y - warp.landPos.y) > 24));
        if (dragged) {
          warp.aborted = true; warp.fast = 2.6; cur = null; sitting = false; lastSent = null; idle = 25;
        } else if (engaged || roamOff) {
          warp.fast = Math.max(warp.fast, 2.2);
        }
        warp.p = Math.max(0, warp.p - (dt * warp.fast) / WARP_IN_DUR);
        if (warp.p <= 0) {
          if (!warp.aborted) {
            settle = 0.6; lastSent = { x: p.x, y: p.y };
            if (warp.reason === "roam") idle = 14 + R() * 16;
          }
          warp = null;
          out.sit = sitting ? 1 : 0;
          return out;
        }
      } else if (warp.phase === "cancel") {
        if (ctx.dragging) warp.fast = 2.6;
        warp.p = Math.max(0, warp.p - (dt * warp.fast) / WARP_OUT_DUR);
        if (warp.p <= 0) {
          warp = null;
          out.sit = sitting ? 1 : 0;
          return out;
        }
      }
      if (warp) {
        out.warp = clamp(warp.p, 0, 1);
        out.warpDir = warp.phase === "out" ? -1 : warp.phase === "hold" ? 0 : 1;
        out.warpPhase = warp.phase === "cancel" ? "in" : warp.phase;
        out.warpSeed = warp.seed;
        out.sit = sitting ? 1 : 0;
      }
      return out;
    }
    function stepTeleport(rawDt, ctx) {
      const dt = (typeof rawDt === "number" && isFinite(rawDt) && rawDt > 0) ? Math.min(rawDt, 0.1) : 0;
      const out = { walk: 0, face: 1, hop: 0, sit: sitting ? 1 : 0, glitch: 0, parked: false, warp: 0, warpDir: 0, warpPhase: "idle", warpSeed: 0 };
      const p = ctx.winPos; if (!p || !ctx.onMove) return out;
      G = ctx.feetGap != null ? ctx.feetGap : -4;
      cool = Math.max(0, cool - dt);
      settle = Math.max(0, settle - dt);
      avoidCool = Math.max(0, avoidCool - dt);
      const engaged = !!(ctx.busy || ctx.hovered || ctx.typing || ctx.mode !== "rest");
      const roamAllowed = !!(ctx.canRoam && ctx.roam);

      if (ctx.park) {
        const atPark = Math.abs(p.x - ctx.park.x) <= 8 && Math.abs(p.y - ctx.park.y) <= 8;
        out.parked = true;
        if (atPark) {
          cur = null; sitting = false;
          if (warp) {
            if (warp.phase === "out") { warp.phase = "cancel"; warp.aborted = true; warp.fast = Math.max(warp.fast, 2.4); }
            else if (warp.phase === "hold") { warp.phase = "in"; warp.landPos = { x: p.x, y: p.y }; warp.fast = Math.max(warp.fast, 2.4); }
            else warp.fast = Math.max(warp.fast, 2.4);
          }
        } else if (cool <= 0) {
          if (!warp) startWarp(ctx, ctx.park, null, false, "park", 1.6);
          else if (warp.reason !== "park") {
            if (warp.phase === "out" || warp.phase === "cancel") {
              warp.phase = "out"; warp.to = { x: Math.round(ctx.park.x), y: Math.round(ctx.park.y) };
              warp.ledge = null; warp.sit = false; warp.reason = "park"; warp.aborted = false; warp.fast = 1.6;
            } else if (warp.phase === "hold") {
              warp.to = { x: Math.round(ctx.park.x), y: Math.round(ctx.park.y) };
              warp.ledge = null; warp.sit = false; warp.reason = "park";
              send(ctx, warp.to.x, warp.to.y, true); warp.sent = true; warp.holdT = 0;
            } else if (warp.phase === "in" && warp.p > 0.45) {
              warp.phase = "out"; warp.origin = { x: p.x, y: p.y };
              warp.to = { x: Math.round(ctx.park.x), y: Math.round(ctx.park.y) };
              warp.ledge = null; warp.sit = false; warp.reason = "park"; warp.aborted = false; warp.fast = 1.8;
            }
          }
        }
        if (warp) return advanceWarp(dt, ctx, out, p, false, false);
        out.sit = 0; return out;
      } else if (warp && warp.reason === "park") {
        if (warp.phase === "out") { warp.phase = "cancel"; warp.aborted = true; warp.fast = Math.max(warp.fast, 2.2); }
      }

      if (warp) return advanceWarp(dt, ctx, out, p, engaged, !roamAllowed);
      if (!roamAllowed) return out;

      if (ctx.dragging || (lastSent && settle <= 0 && (Math.abs(p.x - lastSent.x) > 48 || Math.abs(p.y - lastSent.y) > 48))) {
        cur = null; sitting = false; idle = 25; lastSent = null; out.sit = 0; return out;
      }
      if (cur && cur.kind === "window") {
        const nowL = (ctx.ledges || []).find(l => l.kind === "window" && l.hwnd === cur.hwnd);
        if (!nowL) {
          const fl = floorOf(ctx, cur.mon); cur = null;
          startWarp(ctx, { x: clamp(p.x, fl.x0, fl.x1 - p.w), y: standY(fl.y, p.h) }, fl, false, "fall", 1.35);
          return advanceWarp(0, ctx, out, p, false, false);
        } else if (nowL.y !== cur.y || nowL.x0 !== cur.x0) {
          const dx = nowL.x0 - cur.x0, dy = nowL.y - cur.y; cur = nowL;
          send(ctx, p.x + dx, p.y + dy, false); settle = 0.5;
        }
      }
      if (ctx.avoid && !engaged && avoidCool <= 0 && cur && ctx.cursor) {
        const top = p.y + (ctx.bodyTop || p.h * 0.45), box = { x0: p.x + p.w * 0.25, x1: p.x + p.w * 0.75, y0: top, y1: p.y + p.h };
        if (cursorThreat(ctx.cursor, box)) {
          const away = ctx.cursor[0] < p.x + p.w / 2 ? 1 : -1;
          const tx = clamp(p.x + away * 240, cur.x0 - p.w * 0.25, cur.x1 - p.w * 0.75);
          if (Math.abs(tx - p.x) >= 60) {
            avoidCool = 2.6;
            startWarp(ctx, { x: tx, y: yFor(cur, p.h, sitting, ctx.sitDrop) }, cur, sitting, "avoid", 1.35);
            return advanceWarp(0, ctx, out, p, false, false);
          }
        }
      }
      if (!cur) cur = floorOf(ctx, monitorOf(p.x + p.w / 2, p.y + p.h - 10, ctx.monitors));
      if (!engaged) {
        idle -= dt;
        if (idle <= 0) { idle = 14 + R() * 16; chooseTeleport(ctx); if (warp) return advanceWarp(0, ctx, out, p, false, false); }
      }
      out.sit = sitting ? 1 : 0;
      return out;
    }
    function choose(ctx) {
      const p = ctx.winPos, w = p.w, h = p.h, mons = ctx.monitors || [];
      const here = monitorOf(p.x + w / 2, p.y + h - 10, mons);
      const opts = [];
      for (const l of ctx.ledges || []) {
        if (l.kind === "window") opts.push({ w: 3, l });
        else if (l.mon === here) opts.push({ w: 3, l });
        else if (ctx.cross) opts.push({ w: 1, l });
      }
      if (!opts.length) opts.push({ w: 1, l: floorFromScreen(ctx) });
      const pick = pickWeighted(opts, R()); if (!pick) return;
      const L = pick.l, sx = seatX(L, w, R()), sit = L.kind === "window" || R() < 0.3;
      const cl = cur || floorOf(ctx, here);
      plan = [];
      if (sameLedge(cl, L)) plan.push({ type: "walk", x: sx }, { type: "rest", sit });
      else if (L.mon !== here && mons.length > 1) {
        const tm = mons[L.mon], goingRight = tm.rect[0] >= mons[here].rect[2] - 2;
        const edge = goingRight ? mons[here].work[2] - w + 20 : mons[here].work[0] - 20;
        const enter = goingRight ? tm.work[0] - 20 : tm.work[2] - w + 20;
        plan.push({ type: "walk", x: edge }, { type: "hop", to: { x: enter, y: standY(L.y, h) }, ledge: L, glitch: true },
                  { type: "walk", x: sx }, { type: "rest", sit });
      } else {
        const under = clamp(sx, Math.min(cl.x0, cl.x1 - w), Math.max(cl.x0, cl.x1 - w));
        if (Math.abs(under - p.x) > 140) plan.push({ type: "walk", x: under });
        plan.push({ type: "hop", to: { x: sx, y: yFor(L, h, sit, ctx.sitDrop) }, ledge: L, sit }, { type: "rest", sit });
      }
    }
    function sameLedge(a, b) { return a && b && a.kind === b.kind && a.mon === b.mon && (a.kind === "floor" || a.hwnd === b.hwnd); }
    function nextStep(ctx) {
      const s = plan.shift(); if (!s) return;
      if (s.type === "walk") { if (!startWalk(ctx, s.x)) nextStep(ctx); }
      else if (s.type === "hop") startHop(ctx, s.to, s.ledge, s.glitch);
      else if (s.type === "rest") {
        sitting = !!s.sit; idle = 12 + R() * 16;
        if (sitting && cur && cur.kind === "window") send(ctx, ctx.winPos.x, yFor(cur, ctx.winPos.h, true, ctx.sitDrop), true);
      }
    }
    function step(dt, ctx) {
      if (teleport) return stepTeleport(dt, ctx);
      const out = { walk: 0, face, hop: 0, sit: sitting ? 1 : 0, glitch: 0, parked: false, warp: 0, warpDir: 0, warpPhase: "idle", warpSeed: 0 };
      const p = ctx.winPos; if (!p || !ctx.onMove) return out;
      G = ctx.feetGap != null ? ctx.feetGap : -4;
      cool = Math.max(0, cool - dt);
      // parked for a game: go straight there, no walking over the game
      if (ctx.park) {
        move = null; plan = []; sitting = false; cur = null;
        if (Math.abs(p.x - ctx.park.x) > 8 || Math.abs(p.y - ctx.park.y) > 8) { if (cool <= 0) { send(ctx, ctx.park.x, ctx.park.y); cool = 0.6; } }
        out.parked = true; out.sit = 0; return out;
      }
      if (!(ctx.canRoam && ctx.roam)) { move = null; plan = []; return out; }
      // she was dragged somewhere: forget the ledge, rest a while
      if (!move && lastSent && settle <= 0 && (Math.abs(p.x - lastSent.x) > 48 || Math.abs(p.y - lastSent.y) > 48)) {
        cur = null; plan = []; sitting = false; idle = 25; lastSent = null;
      }
      settle = Math.max(0, settle - dt);
      // ride along with (or fall off) the window she's sitting on
      if (cur && cur.kind === "window" && !move) {
        const now = (ctx.ledges || []).find(l => l.kind === "window" && l.hwnd === cur.hwnd);
        if (!now) {
          const fl = floorOf(ctx, cur.mon); cur = null;
          startHop(ctx, { x: clamp(p.x, fl.x0, fl.x1 - p.w), y: standY(fl.y, p.h) }, fl); plan = [{ type: "rest", sit: false }];
        } else if (now.y !== cur.y || now.x0 !== cur.x0) {
          const dx = now.x0 - cur.x0, dy = now.y - cur.y; cur = now;
          send(ctx, p.x + dx, p.y + dy); settle = 0.5;
        }
      }
      // step out of the cursor's way
      if (ctx.avoid && !move && !ctx.hovered && cur && ctx.cursor) {
        const top = p.y + (ctx.bodyTop || p.h * 0.45), box = { x0: p.x + p.w * 0.25, x1: p.x + p.w * 0.75, y0: top, y1: p.y + p.h };
        if (cursorThreat(ctx.cursor, box)) {
          const away = ctx.cursor[0] < p.x + p.w / 2 ? 1 : -1;
          const tx = clamp(p.x + away * 230, cur.x0 - p.w * 0.25, cur.x1 - p.w * 0.75);
          if (startWalk(ctx, tx, 230)) plan = [{ type: "rest", sit: sitting }];
        }
      }
      if (move && move.type === "walk") {
        const d = move.tx - move.x, stepPx = Math.sign(d) * Math.min(Math.abs(d), move.speed * dt);
        move.x += stepPx;
        const L = cur || floorOf(ctx, monitorOf(p.x + p.w / 2, p.y + p.h - 10, ctx.monitors));
        const ty = standY(L.y, p.h);  // standing up from a seat eases up instead of jumping
        move.y += clamp(ty - move.y, -420 * dt, 420 * dt);
        send(ctx, move.x, move.y); out.walk = 1; out.face = face;
        if (Math.abs(move.tx - move.x) < 1) { move = null; settle = 0.6; nextStep(ctx); }
        return out;
      }
      if (move && move.type === "hop") {
        move.ph = Math.min(1, move.ph + dt / move.dur);
        const e = move.ph < 0.5 ? 2 * move.ph * move.ph : 1 - Math.pow(-2 * move.ph + 2, 2) / 2;
        const arc = Math.sin(move.ph * Math.PI) * -move.arc;
        send(ctx, lerp(move.from.x, move.to.x, e), lerp(move.from.y, move.to.y, e) + arc);
        out.hop = move.ph; out.face = face; out.glitch = move.glitch ? Math.sin(move.ph * Math.PI) * 0.5 : 0;
        if (move.ph >= 1) { cur = move.ledge || cur; move = null; settle = 0.6; nextStep(ctx); }
        return out;
      }
      if (plan.length) { nextStep(ctx); return out; }
      if (!cur) cur = floorOf(ctx, monitorOf(p.x + p.w / 2, p.y + p.h - 10, ctx.monitors));
      if (!ctx.busy && !ctx.hovered && ctx.mode === "rest") {
        idle -= dt;
        if (idle <= 0) { idle = 14 + R() * 16; choose(ctx); }
      }
      out.sit = sitting ? 1 : 0;
      return out;
    }
    return { step, cancelWarp, get ledge() { return cur; }, get sitting() { return sitting; } };
  }

  /* ---------- peripheral global cursor gaze (soft, clamped ±0.75, attenuated by distance) ---------- */
  function computeGaze(cursor, winPos, opts) {
    if (!cursor || !winPos || !winPos.w || !winPos.h) return { peerLookX: 0, peerLookY: 0 };
    if (opts && (opts.gameOn || opts.fullscreen || opts.sleep || opts.locked)) return { peerLookX: 0, peerLookY: 0 };
    const cx = winPos.x + winPos.w * 0.5, cy = winPos.y + winPos.h * 0.24;
    const dx = cursor[0] - cx, dy = cursor[1] - cy;
    const dist = Math.hypot(dx, dy);
    if (dist < 18) return { peerLookX: 0, peerLookY: 0 };
    // Smooth near-body ramp & far-distance falloff so she quietly notices where you work without staring
    const near = clamp((dist - 18) / 140, 0, 1);
    const far = dist <= 1200 ? 1 : clamp(1200 / dist, 0.28, 1);
    const mag = Math.min(0.75, (dist / 620) * 0.75) * near * far;
    return {
      peerLookX: clamp((dx / dist) * mag, -0.75, 0.75),
      peerLookY: clamp((dy / dist) * mag * 0.85, -0.75, 0.75),
    };
  }

  /* ---------- patient, quiet Companion Presence Engine (Engagement Tier FSM) ---------- */
  const WHISPER_LINES = {
    quiet: [
      { text: "Still here whenever you're ready." },
      { text: "I've been keeping watch — how's it going?" },
      { text: "No rush at all. Just enjoying the quiet." },
    ],
    bored: [
      { text: "The cranes got restless while you worked." },
      { text: "Just tracing constellations over here if you need a break." },
      { text: "Quiet stretch in the stacks. I'm around if you want to wander." },
    ],
    suggest: [
      { text: "Want to jot a quick note before you forget the thread?", action: "note", label: "Open note" },
      { text: "Good moment for a sip of water and a shoulder roll." },
      { text: "If you're stuck, we could peek at your 3D Nebula together.", action: "nebula", label: "3D Nebula" },
      { text: "Want me to open today's note so we can wrap this thought?", action: "note", label: "Open note" },
    ],
  };
  const COMPANION_STORE_KEY = "atelier.companion.v1";
  const MAX_WHISPERS_PER_DAY = 6;

  function todayKey(nowMs) {
    const d = new Date(nowMs == null ? Date.now() : nowMs);
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  }

  function createCompanionEngine(opts) {
    const o = opts || {};
    const store = o.storage !== undefined ? o.storage : (typeof localStorage !== "undefined" ? localStorage : null);
    const rnd = o.rand || Math.random;
    const nowFn = o.now || (() => Date.now());
    const startMs = nowFn();

    let mem = {
      day: todayKey(startMs),
      countToday: 0,
      backoffMult: 1.0,
      lastWhisperAt: 0,
      lastEngagedAt: startMs,
    };
    try {
      const raw = store && store.getItem && store.getItem(COMPANION_STORE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object") {
          mem.day = typeof parsed.day === "string" ? parsed.day : mem.day;
          mem.countToday = Number(parsed.countToday) || 0;
          mem.backoffMult = clamp(Number(parsed.backoffMult) || 1.0, 1.0, 2.5);
          mem.lastWhisperAt = Number(parsed.lastWhisperAt) || 0;
          mem.lastEngagedAt = Number(parsed.lastEngagedAt) || startMs;
        }
      }
    } catch {}
    // Keep idle timer reasonable across reloads
    if (!mem.lastEngagedAt || mem.lastEngagedAt > startMs || startMs - mem.lastEngagedAt > 12 * 3600e3) {
      mem.lastEngagedAt = startMs;
    }

    let tier = "quiet_company";
    let boredom = 0;
    let valence = 0.58;
    let energy = 0.55;
    let lastWhisperKind = "";
    let lastWhisperText = "";
    let pendingWhisper = false;
    let wasAwayOrGame = false;

    function save() {
      try { if (store && store.setItem) store.setItem(COMPANION_STORE_KEY, JSON.stringify(mem)); } catch {}
    }
    function syncDay(ms) {
      const dk = todayKey(ms);
      if (mem.day !== dk) { mem.day = dk; mem.countToday = 0; save(); }
    }
    function nextBackoff(cur) {
      if (cur < 1.3) return 1.6;
      return 2.5;
    }
    function engage(reason, ms) {
      const t = ms == null ? nowFn() : ms;
      syncDay(t);
      mem.lastEngagedAt = t;
      boredom = Math.max(0, boredom - (reason === "pet" ? 0.55 : 0.75));
      valence = clamp(valence + (reason === "pet" || reason === "thanks" ? 0.14 : 0.08), 0.25, 0.95);
      energy = clamp(energy + 0.12, 0.25, 0.92);
      if (reason === "thanks" || reason === "pet" || reason === "reply") {
        mem.backoffMult = Math.max(1.0, Math.round((mem.backoffMult / 1.35) * 100) / 100);
        pendingWhisper = false;
      }
      tier = "engaged";
      save();
      return getState();
    }
    function onWhisperIgnored(ms) {
      if (!pendingWhisper) return;
      pendingWhisper = false;
      mem.backoffMult = nextBackoff(mem.backoffMult);
      valence = clamp(valence - 0.04, 0.25, 0.95);
      if (ms != null) mem.lastWhisperAt = Math.max(mem.lastWhisperAt, ms);
      save();
    }
    function onWhisperDismissed(quietReq, ms) {
      pendingWhisper = false;
      mem.backoffMult = 2.5;
      if (quietReq && ms != null) mem.lastWhisperAt = ms;
      save();
    }
    function pickLine(kind) {
      const pool = WHISPER_LINES[kind] || WHISPER_LINES.quiet;
      const choices = pool.length > 1 ? pool.filter(x => x.text !== lastWhisperText) : pool;
      const item = choices[Math.floor(rnd() * choices.length)] || pool[0];
      lastWhisperText = item.text;
      lastWhisperKind = kind;
      return item;
    }
    function tick(ctx, ms) {
      const t = ms == null ? nowFn() : ms;
      syncDay(t);
      const c = ctx || {};
      const activeDirect = !!(c.engaged || c.hovered || c.typing || c.speaking || c.listening);
      const gameOn = !!c.gameOn, quiet = !!c.quiet, late = !!c.late, asleep = !!c.sleep, userAway = !!c.away;
      const pcIdleS = Number(c.pcIdleS) || 0;
      const returned = wasAwayOrGame && !gameOn && !userAway;
      wasAwayOrGame = gameOn || userAway;

      if (activeDirect) {
        mem.lastEngagedAt = t;
        boredom = Math.max(0, boredom - 0.06);
        valence = clamp(lerp(valence, 0.72, 0.08), 0.25, 0.95);
        energy = clamp(lerp(energy, 0.72, 0.10), 0.25, 0.95);
        tier = "engaged";
        return { state: getState(), whisper: null };
      }

      const idleMin = Math.max(0, (t - mem.lastEngagedAt) / 60000);
      if (asleep || pcIdleS >= 35 * 60) {
        tier = "sleep";
        boredom = lerp(boredom, 0.0, 0.05);
        energy = lerp(energy, 0.18, 0.05);
        return { state: getState(), whisper: null };
      }
      if (late) {
        tier = "drowsy";
        boredom = lerp(boredom, 0.05, 0.05);
        energy = lerp(energy, 0.28, 0.05);
        return { state: getState(), whisper: null };
      }

      if (idleMin < 8) {
        tier = "quiet_company";
        boredom = lerp(boredom, 0.0, 0.06);
        valence = lerp(valence, 0.58, 0.01);
        energy = lerp(energy, 0.55, 0.02);
      } else if (idleMin < 18) {
        tier = "drifting";
        boredom = lerp(boredom, 0.12, 0.04);
        valence = lerp(valence, 0.54, 0.01);
        energy = lerp(energy, 0.45, 0.02);
      } else if (idleMin < 35 && !gameOn && !quiet) {
        tier = "mild_bored";
        const targetBored = clamp(((idleMin - 18) / 17) * 0.85, 0, 0.85);
        boredom = lerp(boredom, targetBored, 0.08);
        valence = lerp(valence, 0.48, 0.01);
        energy = lerp(energy, 0.42, 0.02);
      } else if (idleMin >= 18 && (gameOn || quiet)) {
        tier = "quiet_company";
        boredom = lerp(boredom, 0.15, 0.04);
      }

      // Check-in ready: patient, at most one gentle whisper, strict quiet/game/late/sleep guards & backoff memory
      const checkinEnabled = c.checkinEnabled !== false;
      const baseIntervalMin = Number(c.checkinIntervalMin) || 35;
      const thresholdMin = Math.max(28, baseIntervalMin * 0.85);
      const cooldownMs = thresholdMin * mem.backoffMult * 60000;
      const sinceWhisperMs = mem.lastWhisperAt ? (t - mem.lastWhisperAt) : Infinity;
      const eligible = checkinEnabled && !quiet && !gameOn && !late && !asleep && !userAway
        && mem.countToday < MAX_WHISPERS_PER_DAY
        && (idleMin >= thresholdMin || (returned && idleMin >= 20))
        && sinceWhisperMs >= cooldownMs;

      if (eligible) {
        tier = "check_in_ready";
        // Mix of quiet check-in, mild boredom cue, and gentle contextual suggestion
        const kind = lastWhisperKind === "suggest" ? "quiet"
          : (boredom >= 0.45 && rnd() < 0.38) ? "bored"
          : rnd() < 0.50 ? "suggest"
          : "quiet";
        const line = pickLine(kind);
        mem.countToday += 1;
        mem.lastWhisperAt = t;
        pendingWhisper = true;
        save();
        return { state: getState(), whisper: { kind, text: line.text, action: line.action || "", label: line.label || "", whisper: true } };
      }

      return { state: getState(), whisper: null };
    }
    function getState() {
      return {
        tier,
        boredom: Math.round(boredom * 1000) / 1000,
        valence: Math.round(valence * 1000) / 1000,
        energy: Math.round(energy * 1000) / 1000,
        countToday: mem.countToday,
        backoffMult: mem.backoffMult,
      };
    }
    return { tick, engage, onWhisperIgnored, onWhisperDismissed, getState, _mem: mem };
  }

  const P = {
    MOODS, MOOD_ALIASES, parseMood, visemeFromSpectrum, readSpectrum, computeGaze,
    seatX, monitorOf, cursorThreat, parkSpot, pickWeighted, isLate, fmtLeft,
    createRoamer, createCompanionEngine,
  };

  /* =====================================================================================================
     Runtime (browser only)
     ===================================================================================================== */
  if (typeof document === "undefined") { if (typeof module !== "undefined") module.exports = P; root.AtelierPresence = P; return; }

  const JSON_H = { "Content-Type": "application/json" };
  const R = {
    api: null, st: null, settings: {}, mood: "calm", moodAt: 0, held: [], heldIds: new Set(), peek: false, peekCall: null,
    quiet: false, game: { on: false }, roamer: createRoamer(Math.random, { teleport: true }), vis: { open: 0, wide: 0, round: 0 }, fbuf: null,
    capT: 0, capActive: false, capIsWhisper: false, capQueue: null, pollT: 0, seen: new Set(), lastGame: false,
    sitDrop: 100, bodyTop: 300, feetGap: -4, ignoreHotkey: 0, pack: null,
    gaze: { peerLookX: 0, peerLookY: 0 }, lastGazeCb: null,
    companion: createCompanionEngine(),
  };
  const now = () => performance.now();
  const $ = id => document.getElementById(id);
  const post = (url, body) => fetch(url, { method: "POST", headers: JSON_H, body: JSON.stringify(body || {}) }).then(r => r.json()).catch(() => null);

  function css() {
    const st = document.createElement("style");
    st.textContent = `
      #presCap { position:absolute; left:50%; top:-6px; transform:translate(-50%,-100%); max-width:244px; padding:7px 12px; font-family:var(--font-body,"Literata",Georgia,serif); font-size:12px;
        line-height:1.4; border-radius:12px 3px 12px 3px; opacity:0; pointer-events:none; transition:opacity .35s ease; z-index:5; text-align:center; border:1px solid var(--gold-line,rgba(234,192,91,.4)); }
      #presCap.on { opacity:1; pointer-events:auto; }
      #presCap.whisper.on { opacity:0.80; border-color:var(--gold-line,rgba(234,192,91,.24)); font-size:11.5px; }
      #presCap.whisper.on:hover { opacity:0.98; }
      #presCap.alert { border-color:var(--gold,#eac05b); box-shadow:0 0 0 1px var(--gold-soft,rgba(234,192,91,.22)), var(--shadow,0 10px 26px rgba(0,0,0,.45)); }
      #presCap .row { display:flex; gap:6px; justify-content:center; margin-top:6px; flex-wrap:wrap; }
      #presCap button { all:unset; cursor:pointer; font-family:var(--font-mono,monospace); font-size:10.5px; padding:2px 9px; border-radius:7px 2px 7px 2px; border:1px solid var(--gold-line,rgba(234,192,91,.36)); background:var(--gold-soft,rgba(234,192,91,.13)); color:var(--ink,#f7f0df); }
      #presCap button:hover, #presCap button:focus-visible { background:var(--gold,#eac05b); color:var(--on-accent,#140e05); }`;
    document.head.appendChild(st);
  }
  function capEl() {
    let el = $("presCap");
    if (!el) { el = document.createElement("div"); el.id = "presCap"; el.className = "glass"; el.setAttribute("aria-live", "polite"); ($("stage") || document.body).appendChild(el); }
    return el;
  }
  function showCap(text, opts = {}) {
    const isWhisper = !!opts.whisper;
    // 1-slot queue: whispers NEVER overwrite an active status / welcome / claude caption!
    if (isWhisper && R.capActive && !R.capIsWhisper) {
      R.capQueue = { text, opts, at: Date.now() };
      return;
    }
    const el = capEl();
    el.innerHTML = "";
    const t = document.createElement("div"); t.textContent = text; el.appendChild(t);
    let interacted = false;
    if (opts.buttons) {
      const row = document.createElement("div"); row.className = "row";
      for (const [label, fn] of opts.buttons) {
        const b = document.createElement("button"); b.type = "button"; b.textContent = label;
        b.onclick = e => { e.stopPropagation(); interacted = true; fn(); hideCap(true); };
        row.appendChild(b);
      }
      el.appendChild(row);
    }
    el.classList.toggle("alert", !!opts.alert && !isWhisper);
    el.classList.toggle("whisper", isWhisper);
    el.classList.add("on");
    R.capActive = true;
    R.capIsWhisper = isWhisper;
    clearTimeout(R.capT);
    const ms = opts.ms || (isWhisper ? 9000 : 5000);
    R.capT = setTimeout(() => {
      if (isWhisper && !interacted) R.companion.onWhisperIgnored(Date.now());
      hideCap(false);
    }, ms);
    if (R.api && R.api.relayout) R.api.relayout();
  }
  function hideCap(fromButton) {
    clearTimeout(R.capT);
    const wasWhisper = R.capIsWhisper;
    R.capActive = false;
    R.capIsWhisper = false;
    const el = $("presCap");
    if (el) { el.classList.remove("on"); el.classList.remove("whisper"); }
    if (!fromButton && wasWhisper) {
      // ignore tracking already handled by timer
    }
    if (R.capQueue) {
      const q = R.capQueue;
      R.capQueue = null;
      const fresh = Date.now() - q.at < 90000;
      if (fresh && !R.game.on && !R.quiet) {
        setTimeout(() => showCap(q.text, q.opts), 400);
        return;
      }
    }
    if (R.api && R.api.relayout) R.api.relayout();
  }

  function setMood(m, hold) { if (MOODS.includes(m)) { R.mood = m; R.moodAt = now() + (hold || 0); } }
  function moodNow() {
    const S = R.api && R.api.S;
    if (S && (S.mode === "speaking" || S.busy)) return R.mood;
    return now() - R.moodAt < 25000 ? R.mood : "calm";
  }

  /* ---------- push events ---------- */
  function onPush(d) {
    if (!d || !d.type || d._pres) return false;
    if (d.type === "presence") {
      if (d.id != null) { if (R.seen.has(d.id)) return true; R.seen.add(d.id); if (R.seen.size > 300) R.seen.clear(); }
      presence(d); return true;
    }
    const nudge = ["say", "brief", "bubble"].includes(d.type);
    if (nudge && R.game.on && R.settings.hold_nudges_in_games !== false) {
      if (d.id == null || !R.heldIds.has(d.id)) { R.held.push(d); if (d.id != null) R.heldIds.add(d.id); }
      return true;
    }
    if (nudge && R.quiet && d.speak) { R.api.push({ ...d, speak: false, _pres: true }); return true; }
    return false;
  }
  function presence(d) {
    const api = R.api, k = d.kind, stale = d.ts && Date.now() / 1000 - d.ts > 120;
    if (stale && ["welcome", "claude", "battery", "mood"].includes(k)) return;  // replayed after a reload: old news
    if (k === "mood") setMood(d.mood);
    else if (k === "game") { R.game.on = !!d.on; if (!d.on) releaseHeld(); poll(); }
    else if (k === "quiet") R.quiet = !!d.on;
    else if (k === "peek") { R.peek = !!d.on; R.settings.peek = R.peek; syncMenu(); if (R.peek) peekHide(true); }
    else if (k === "settings") loadSettings();
    else if (k === "battery") api.push({ type: "bubble", text: d.text, id: d.id, _pres: true });
    else if (k === "welcome") {
      if (R.game.on) return;
      api.push({ type: "say", text: d.text, speak: !!d.speak && !R.quiet, id: d.id, _pres: true });
      showCap("Check-ins like this OK?", { ms: 60000, buttons: [["Thanks", () => post("/api/presence/checkin", { op: "thanks" })],
        ["Fewer check-ins", () => post("/api/presence/checkin", { op: "wave_off" }).then(r => r && r.message && api.toast(r.message))]] });
    } else if (k === "claude") {
      if (d.mood) setMood(d.mood, -15000);
      if (d.glitch && api.glitch) api.glitch(0.35);
      showCap(d.text, { alert: !!d.alert, ms: d.alert ? 12000 : 4500 });
      if (d.speak && !R.game.on && !R.quiet) api.push({ type: "say", text: d.text, speak: true, id: d.id, _pres: true });
      else if (d.speak && d.alert) R.held.push({ type: "bubble", text: d.text, id: d.id });
    }
  }
  function releaseHeld() {
    const list = R.held.splice(0); R.heldIds.clear();
    if (!list.length) return;
    for (const d of list) R.api.push({ ...d, speak: false, _pres: true });
    if (!R.quiet) R.api.push({ type: "say", text: `GG. I saved ${list.length === 1 ? "a note" : list.length + " notes"} while you played.`, speak: true, _pres: true, id: "gg-" + Date.now() });
  }

  /* ---------- state polling ---------- */
  async function loadSettings() {
    try { const s = await (await fetch("/api/presence/settings")).json(); R.settings = s; R.peek = !!s.peek; syncMenu(); loadPack(s.avatar_pack || ""); } catch {}
  }
  async function poll() {
    clearTimeout(R.pollT);
    if (document.hidden) return; // paused while hidden; resumed on visibilitychange
    const S = R.api.S, wantLedges = S.avatar === "girl" && S.roam && S.desktop === true && R.settings.perch !== false;
    try {
      const r = await fetch("/api/presence/state" + (wantLedges ? "?ledges=1" : ""));
      if (r.ok) {
        const st = await r.json(); R.st = st;
        const was = R.game.on; R.game = st.game || { on: false };
        if (was && !R.game.on) releaseHeld();
        R.quiet = !!st.quiet; R.settings = st.settings || R.settings; R.peek = !!R.settings.peek;
      }
    } catch {}
    if (document.hidden) return;
    // Slow polling gently: 2200ms while roaming, 4500ms when stationary
    R.pollT = setTimeout(poll, wantLedges ? 2200 : 4500);
  }

  /* ---------- mic pause in games (hands-free listening only; push-to-talk and live mic still work) ---------- */
  const MUTED = new WeakSet();
  let mutedCount = 0;
  function micGate() {
    if (!R.game.on && !mutedCount) return;
    const S = R.api.S, m = S.mic;
    if (!m || !m.stream) return;
    const pause = R.game.on && R.settings.pause_mic_in_games !== false && !S.live && !(S.capture && S.capture.ptt);
    for (const tr of m.stream.getAudioTracks()) {
      if (pause && tr.enabled) { tr.enabled = false; MUTED.add(tr); mutedCount++; }
      else if (!pause && MUTED.has(tr)) { tr.enabled = true; MUTED.delete(tr); mutedCount = Math.max(0, mutedCount - 1); }
    }
  }
  // only ever re-enable tracks this module muted, so other code's mute stays untouched
  function micOpen() { const m = R.api.S.mic; if (m && m.stream) for (const tr of m.stream.getAudioTracks()) if (MUTED.has(tr)) { tr.enabled = true; MUTED.delete(tr); mutedCount = Math.max(0, mutedCount - 1); } }

  /* ---------- Peek: hidden until the talk key, hides again after answering ---------- */
  function peekHide(now_) {
    const S = R.api.S;
    if (!now_ && (S.busy || S.capture || S.transcribing || S.playing)) return;
    R.peekCall = null; hideCap();
    R.api.winOp({ action: "hide" });
  }
  function peekTick() {
    const S = R.api.S, c = R.peekCall; if (!R.peek || !c) return;
    const working = S.busy || S.capture || S.transcribing || S.playing || S.mode === "thinking" || S.mode === "speaking";
    const t = now();
    if (working) { c.work = true; c.last = t; return; }
    if ((c.work && t - c.last > 2500) || (!c.work && t - c.at > 12000)) {
      if (S.live && S.micMode !== "push") { R.ignoreHotkey = t; window.dispatchEvent(new CustomEvent("atelier:hotkey", { detail: { action: "toggle" } })); }
      peekHide(false);
    }
  }

  /* ---------- per-frame: actor + render options ---------- */
  function layout() {
    // seat drop (window moves down this much to sit on a ledge) and where her body starts, from the live stage size
    const cv = $("orb"); if (!cv || !root.AtelierGirl || !root.AtelierGirl.layout) return;
    const r = cv.getBoundingClientRect(); if (!r.width) return;
    const L = root.AtelierGirl.layout(r.width, r.height);
    R.sitDrop = Math.round(L.sitDrop); R.bodyTop = Math.round(r.top + L.headTop);
    R.feetGap = clamp(Math.round(window.innerHeight - (r.top + L.feet)), -4, 40);
  }
  function parkTarget(winPos) {
    const st = R.st, S = R.api.S;
    if (!st || !R.settings.park_in_games || !(R.game.on || st.fullscreen) || S.forced) return null;
    const mons = st.monitors || [];
    const cur = monitorOf(winPos.x + winPos.w / 2, winPos.y + winPos.h - 10, mons);
    const gameMon = st.fg_center ? monitorOf(st.fg_center[0], st.fg_center[1], mons) : cur;
    return parkSpot(mons, gameMon, winPos.w, winPos.h, cur);
  }
  function getGaze() { return { peerLookX: R.gaze.peerLookX, peerLookY: R.gaze.peerLookY }; }
  function getCompanionState() { return Object.assign({}, R.companion.getState(), getGaze()); }
  function engage(reason) { return R.companion.engage(reason || "reply"); }

  function showWhisper(w) {
    if (!w || !w.text || R.game.on || R.quiet) return;
    const buttons = [];
    if (w.action === "note") buttons.push([w.label || "Open note", () => { engage("reply"); if (R.api && R.api.openMain) R.api.openMain("#notes"); }]);
    else if (w.action === "nebula") buttons.push([w.label || "3D Nebula", () => { engage("reply"); if (R.api && R.api.openMain) R.api.openMain("#graph"); }]);
    buttons.push(["Thanks", () => engage("thanks")]);
    buttons.push(["Give me quiet", () => R.companion.onWhisperDismissed(true, Date.now())]);
    // Quiet whisper tier: NO audio chime, NO alert ring, low opacity, auto-fades after ~9s
    showCap(w.text, { whisper: true, ms: 9000, buttons });
  }

  function companionTick() {
    const st = R.st || {}, S = R.api ? R.api.S : {}, s = R.settings || {};
    const late = st.late === true || (st.late == null && isLate(new Date(), s.late_start, s.late_end));
    const res = R.companion.tick({
      engaged: !!(S.busy || S.mode === "speaking" || S.mode === "listening" || S.mode === "thinking"),
      hovered: !!S.hover,
      typing: !!S.typing,
      speaking: S.mode === "speaking",
      listening: S.mode === "listening",
      gameOn: !!R.game.on,
      quiet: !!R.quiet,
      late,
      sleep: S.mode === "sleep",
      away: !!st.away,
      pcIdleS: Number(st.idle_s || st.pc_idle_s || 0),
      checkinEnabled: s.checkin_enabled !== false,
      checkinIntervalMin: Number(s.checkin_interval_min) || 35,
    });
    if (res && res.whisper) showWhisper(res.whisper);
  }

  function actorOpts(base) {
    const st = R.st || {}, S = R.api.S, s = R.settings || {};
    const bat = st.battery || {}, onBattery = s.battery_aware !== false && (bat.state === "battery" || bat.state === "low" || bat.state === "critical");
    const late = st.late === true || (st.late == null && isLate(new Date(), s.late_start, s.late_end));
    const park = base.winPos ? parkTarget(base.winPos) : null;
    const g = computeGaze(st.cursor, base.winPos, {
      gameOn: !!R.game.on, fullscreen: !!st.fullscreen, sleep: base.mode === "sleep", locked: !!st.locked,
    });
    R.gaze = g;
    if (base.onGaze) base.onGaze(g.peerLookX, g.peerLookY);
    else if (R.lastGazeCb) R.lastGazeCb(g.peerLookX, g.peerLookY);
    const cs = R.companion.getState();
    return {
      mood: moodNow(), sleepy: late && base.mode === "rest" && !base.hovered, parked: !!park,
      peerLookX: g.peerLookX, peerLookY: g.peerLookY,
      companionState: cs,
      roamer: {
        step: (dt, ctx) => R.roamer.step(dt, {
          ...ctx, monitors: st.monitors || [], ledges: st.ledges || [], cursor: st.cursor, park,
          roam: ctx.roam && !onBattery, avoid: s.avoid_cursor !== false, cross: s.cross_monitors !== false,
          sitDrop: R.sitDrop, bodyTop: R.bodyTop, feetGap: R.feetGap,
        }),
        cancelWarp: fast => R.roamer.cancelWarp && R.roamer.cancelWarp(fast),
      },
    };
  }
  function viseme(preReadBins) {
    const S = R.api.S;
    if (R.settings.visemes === false || !(S.mode === "speaking" && S.playing && S.playing.src && S.out && S.ac)) {
      R.vis.open *= 0.6; return R.vis.open > 0.02 ? R.vis : null;
    }
    const an = S.out;
    const bins = preReadBins || (R.fbuf = readSpectrum(an, R.fbuf));
    const v = visemeFromSpectrum(bins, S.ac.sampleRate, an.fftSize);
    R.vis.open = lerp(R.vis.open, v.open, 0.55); R.vis.wide = lerp(R.vis.wide, v.wide, 0.4); R.vis.round = lerp(R.vis.round, v.round, 0.4);
    R.vis.shape = v.shape;
    return R.vis;
  }
  function renderOpts(preReadBins) {
    const st = R.st || {}, s = R.settings || {}, S = R.api.S;
    const late = st.late === true || (st.late == null && isLate(new Date(), s.late_start, s.late_end));
    const cs = R.companion.getState();
    return {
      mood: moodNow(), viseme: viseme(preReadBins),
      sleepy: late && S.mode === "rest" && !S.hover,
      valence: cs.valence, boredom: cs.boredom,
    };
  }

  /* ---------- aura: next timer / reminder ---------- */
  function overlay(ctx, W, H, t, o) {
    const TM = R.api.TM, nowMs = Date.now();
    const timer = (TM && TM.list || []).slice().sort((a, b) => a.end - b.end)[0] || null;
    const rem = R.st && R.st.next_reminder;
    const remLeft = rem ? rem.due_ts * 1000 - nowMs : Infinity;
    if (!timer && !(remLeft < 12 * 3600e3)) return;
    const gold = o.theme === "solarcore" ? "244,193,82" : o.theme === "ivory" ? "140,100,20" : "234,192,91";
    const sage = o.theme === "solarcore" ? "140,199,189" : o.theme === "ivory" ? "37,100,80" : "139,201,176";
    const ink = o.theme === "ivory" ? "27,21,40" : o.theme === "solarcore" ? "253,242,220" : "247,240,223";
    const pillBg = o.theme === "ivory" ? "rgba(250,246,238,0.88)" : o.theme === "solarcore" ? "rgba(38,19,43,0.80)" : "rgba(19,13,33,0.78)";
    ctx.save(); ctx.setTransform(o.dpr, 0, 0, o.dpr, 0, 0);
    ctx.font = '500 10px "Azeret Mono", "IBM Plex Mono", Consolas, monospace'; ctx.textBaseline = "middle";
    if (o.avatar === "orb") {
      const cx = W / 2, cy = H / 2, r = Math.min(W, H) * 0.47;
      if (remLeft < 3 * 3600e3) {
        const f = clamp(1 - remLeft / (3 * 3600e3), 0, 1);
        ctx.lineCap = "round"; ctx.lineWidth = 1.6;
        ctx.strokeStyle = `rgba(${sage},0.16)`; ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2); ctx.stroke();
        ctx.strokeStyle = `rgba(${sage},${0.5 + 0.3 * Math.sin(t * 2) * (remLeft < 600e3 ? 1 : 0)})`;
        ctx.beginPath(); ctx.arc(cx, cy, r, -Math.PI / 2, -Math.PI / 2 + f * Math.PI * 2); ctx.stroke();
        const a = -Math.PI / 2 + f * Math.PI * 2;
        ctx.fillStyle = `rgba(${sage},0.95)`; ctx.beginPath(); ctx.arc(cx + Math.cos(a) * r, cy + Math.sin(a) * r, 2.6, 0, Math.PI * 2); ctx.fill();
      }
      if (rem && remLeft < 12 * 3600e3) {
        const txt = clip(`${rem.when || ""}`, 26);
        ctx.fillStyle = `rgba(${ink},0.7)`; ctx.textAlign = "center"; ctx.fillText(txt, cx, H - 8);
      }
    } else {
      // small badge at her upper left: a timer ring and/or the next reminder
      let x = 10, y = 14;
      if (timer) {
        const left = (timer.end - nowMs) / 1000, f = clamp(left / Math.max(1, (timer.end - timer.start) / 1000), 0, 1);
        ctx.lineWidth = 2; ctx.lineCap = "round";
        ctx.strokeStyle = `rgba(${gold},0.22)`; ctx.beginPath(); ctx.arc(x + 9, y, 8, 0, Math.PI * 2); ctx.stroke();
        ctx.strokeStyle = `rgba(${gold},${left < 10 ? 0.6 + 0.4 * Math.sin(t * 9) : 0.9})`;
        ctx.beginPath(); ctx.arc(x + 9, y, 8, -Math.PI / 2, -Math.PI / 2 + f * Math.PI * 2); ctx.stroke();
        ctx.fillStyle = `rgba(${ink},0.9)`; ctx.textAlign = "left"; ctx.fillText(fmtLeft(left), x + 22, y);
        y += 20;
      }
      if (rem && remLeft < 12 * 3600e3) {
        const txt = clip(`${rem.when ? rem.when + " · " : ""}${rem.text}`, 30);
        const w = ctx.measureText(txt).width + 16;
        ctx.fillStyle = pillBg;
        roundRect(ctx, x, y - 8, w, 16, 6); ctx.fill();
        ctx.strokeStyle = `rgba(${gold},0.42)`; ctx.lineWidth = 0.8; ctx.stroke();
        ctx.fillStyle = `rgba(${sage},0.95)`; ctx.beginPath(); ctx.arc(x + 7, y, 2.4, 0, Math.PI * 2); ctx.fill();
        ctx.fillStyle = `rgba(${ink},0.88)`; ctx.textAlign = "left"; ctx.fillText(txt, x + 12, y + 0.5);
      }
    }
    ctx.restore();
  }
  const clip = (s, n) => (s = String(s || ""), s.length > n ? s.slice(0, n - 1) + "…" : s);
  function roundRect(c, x, y, w, h, r) { c.beginPath(); c.moveTo(x + r, y); c.arcTo(x + w, y, x + w, y + h, r); c.arcTo(x + w, y + h, x, y + h, r); c.arcTo(x, y + h, x, y, r); c.arcTo(x, y, x + w, y, r); c.closePath(); }

  /* ---------- avatar packs ---------- */
  async function loadPack(id) {
    if (!root.AtelierGirl || !root.AtelierGirl.setSprite || !R.api.girlImg) return;
    if ((R.pack || "") === id) return;
    R.pack = id;
    if (!id) {
      if (!root.AtelierGirl.SPRITE.id) return;
      root.AtelierGirl.setSprite(null);
      layout();
      if (R.api.loop) R.api.loop();
      return;
    }
    try {
      const d = await (await fetch("/api/presence/avatars")).json();
      const p = (d.packs || []).find(x => x.id === id && x.ok);
      if (!p || !p.calibrated) { R.pack = ""; return; }
      const staged = new Image();
      staged.onload = () => {
        if (R.pack !== id) return;
        const g = R.api.girlImg;
        g.addEventListener("load", () => {
          if (R.pack !== id) return;
          root.AtelierGirl.setSprite(root.AtelierGirl.spriteFromPack(p, g));
          layout();
          if (R.api.loop) R.api.loop();
        }, { once: true });
        g.src = p.url;
      };
      staged.onerror = () => { if (R.pack === id) R.pack = ""; };
      staged.src = p.url;
    } catch { R.pack = ""; }
  }

  /* ---------- menu ---------- */
  function syncMenu() { const v = $("mPeekV"); if (v) v.textContent = R.peek ? "on · talk key" : "off"; }
  function wireMenu() {
    const m = $("menu"); if (!m) return;
    m.addEventListener("click", e => {
      const b = e.target.closest && e.target.closest("button"); if (!b) return;
      if (b.id === "mPeek") post("/api/presence/peek", { on: !R.peek }).then(r => { if (r) { R.peek = !!r.peek; syncMenu(); if (R.peek) { R.api.toast("Peek on. Your talk key brings me back."); setTimeout(() => peekHide(false), 1200); } } });
    });
  }

  function attach(api) {
    R.api = api;
    R.lastGazeCb = (api && typeof api.onGaze === "function") ? api.onGaze : null;
    P.state = R;
    css(); wireMenu();
    window.addEventListener("atelier:hotkey", () => {
      micOpen();
      engage("reply");
      if (R.peek && now() - R.ignoreHotkey > 500) R.peekCall = { at: now(), work: false, last: now() };
    });
    window.addEventListener("atelier:presence", e => { const d = e.detail || {}; if (d.type) onPush(d); });
    const mb = $("micBtn"); if (mb) mb.addEventListener("pointerdown", () => { micOpen(); engage("reply"); }, true);
    const orbEl = $("orb"); if (orbEl) orbEl.addEventListener("pointerdown", () => engage("pet"), { passive: true });
    document.addEventListener("keydown", e => { if (e.code === "Space") micOpen(); }, true);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
    window.addEventListener("resize", () => setTimeout(layout, 50));
    setTimeout(layout, 300);
    loadSettings().then(() => { if (R.peek) setTimeout(() => peekHide(false), 1500); });
    poll();
    // Gentle 400ms housekeeping (skips heavy work when not gaming or peeking)
    setInterval(() => {
      try {
        if (R.game.on || mutedCount) micGate();
        if (R.peek) peekTick();
      } catch {}
    }, 400);
    // Quiet companion presence FSM tick (every 15s)
    setInterval(() => { try { if (!document.hidden) companionTick(); } catch {} }, 15000);
  }

  Object.assign(P, { attach, onPush, actorOpts, renderOpts, overlay, showCap, setMood, moodNow, getGaze, getCompanionState, engage, _R: R });
  root.AtelierPresence = P;
})(typeof window !== "undefined" ? window : globalThis);
