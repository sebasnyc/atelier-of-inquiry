/* Atelier speech helpers, shared by the orb and the studio.
   - feeder: cuts a reply that is still streaming into speakable sentences
   - queue:  fetches voice audio ahead and plays the sentences in order
   - barge:  notices the user talking over Atelier (with echo learning)
   - answer: reads a short spoken "yes" / "no" for staged actions */
(function () {
  "use strict";
  const DIVIDER = /\n\s*-{3,}\s*(?:\n|$)/;
  const END = /([.!?…]+["'”’)\]]*)(\s+)|\n\s*\n|```/g;

  // next speakable piece of body starting at `from`, or null when more text is needed
  function nextChunk(body, from, final, clean, min) {
    let i = from, pre = "";
    for (;;) {
      const seg = body.slice(i);
      END.lastIndex = 0;
      let m;
      while ((m = END.exec(seg))) {
        if (m[0] === "```") {
          const before = seg.slice(0, m.index);
          if (clean(pre + before).length >= min) return { text: pre + before, end: i + m.index };
          const close = seg.indexOf("```", m.index + 3);
          if (close < 0) return final && clean(pre + before) ? { text: pre + before, end: body.length } : null; // wait for the fence to close
          pre += before + " "; // a short lead-in is kept and joined to what follows the code
          i += close + 3; // skip the code block, keep looking after it
          break;
        }
        const end = m.index + m[0].length;
        const text = pre + seg.slice(0, end);
        if (clean(text).length >= min) return { text, end: i + end };
      }
      if (m && m[0] === "```") continue;
      if (final) { const text = pre + body.slice(i); return clean(text) ? { text, end: body.length } : null; }
      return null;
    }
  }

  // first clause of a reply, cut at a comma once it is long enough (or after 30 words), so the voice starts sooner (#65)
  function firstClause(seg, clean) {
    END.lastIndex = 0;
    const e = END.exec(seg), stop = e ? e.index : seg.length;
    const head = seg.slice(0, stop);
    if (head.includes("```") || head.includes("|")) return null;
    const rx = /[,;:\u2014\u2013](\s+)/g; let m;
    while ((m = rx.exec(head))) {
      const end = m.index + m[0].length;
      if (clean(seg.slice(0, end)).length >= 10 && seg.length - end >= 1) return end;
    }
    if (!e) { const w = /\S+\s+/g; let n = 0, x; while ((x = w.exec(seg))) if (++n >= 30) return x.index + x[0].length; }
    return null;
  }

  function feeder(clean, min = 14, opts = {}) {
    let fed = 0, count = 0, chars = 0;
    return {
      get count() { return count; },
      get chars() { return chars; },
      // returns the cleaned sentences that are ready; limits: { count, chars }
      take(full, final, lim = {}) {
        let body = String(full || "");
        const dv = body.search(DIVIDER);
        if (dv >= 0) { body = body.slice(0, dv); final = true; }
        const at = afterAt(body);
        if (at >= 0) { body = body.slice(0, at); final = true; }
        const out = [];
        if (opts.fast && count === 0 && !final) {
          const end = firstClause(body.slice(fed), clean);
          if (end != null) { const t = clean(body.slice(fed, fed + end)); fed += end; if (t) { out.push(t); count++; chars += t.length + 1; } }
        }
        while ((lim.count == null || count < lim.count) && (lim.chars == null || chars < lim.chars - 8)) {
          const c = nextChunk(body, fed, final, clean, min);
          if (!c) break;
          fed = c.end;
          const t = clean(c.text);
          if (!t) continue;
          out.push(t); count++; chars += t.length + 1;
        }
        return out;
      },
    };
  }

  // h: { fetch(text) -> Promise<audio|null>, play(audio) -> Promise<bool|null>, fallback(text) -> Promise<bool>,
  //      useServer() -> bool, onStart(text), onIdle() }
  function queue(h) {
    let gen = 0, items = [], running = false, waiters = [], down = false, saying = "";
    const settle = () => { const w = waiters; waiters = []; w.forEach(f => { try { f(); } catch {} }); };
    async function run(g) {
      running = true;
      while (g === gen && items.length) {
        const it = items.shift();
        const a = await it.audio;
        if (g !== gen) return;
        saying = it.text;
        if (h.onStart) h.onStart(it.text);
        let ok = a ? await h.play(a) : null;
        if (g !== gen) return;
        if (ok === null) {
          if (!a) down = true; // the voice service failed: use the fallback voice for the rest of this reply
          ok = await h.fallback(it.text);
          if (g !== gen) return;
        }
      }
      running = false; saying = "";
      if (h.onIdle) h.onIdle();
      settle();
    }
    return {
      push(text) {
        if (!text) return;
        const g = gen;
        const audio = down || !h.useServer() ? Promise.resolve(null) : Promise.resolve().then(() => h.fetch(text)).catch(() => null);
        items.push({ text, audio });
        if (!running) run(g);
      },
      reset() { gen++; items = []; running = false; down = false; saying = ""; settle(); },
      busy() { return running || items.length > 0; },
      saying() { return saying; },
      remaining() { return (saying ? [saying] : []).concat(items.map(it => it.text)); },
      idle() { return running || items.length ? new Promise(r => waiters.push(r)) : Promise.resolve(); },
    };
  }

  // talking over Atelier: sustained mic level well above the learned echo of what is playing.
  // The echo ratio (how much of her own voice leaks into the mic) is learned while she talks and can be
  // seeded from a saved value, so talk-over works on laptop speakers from the first word (#11).
  function barge(opts = {}) {
    const okR = r => Number.isFinite(r) && r > 0.02 && r < 5;
    let ratio = okR(opts.ratio) ? opts.ratio : 0.8, hot = 0, t = 0, peaks = [], learned = 0;
    return {
      get ratio() { return ratio; },
      get learned() { return learned; },
      seed(r) { if (okR(r)) ratio = r; },
      reset() { hot = 0; t = 0; peaks = []; },
      echo(out) { return ratio * Math.max(out || 0, peaks.length ? Math.max(...peaks) * 0.15 : 0); },
      frame(rms, out, ms, floor) {
        t += ms; out = out || 0;
        peaks.push(out); const n = Math.max(4, Math.round(1000 / Math.max(1, ms))); while (peaks.length > n) peaks.shift();
        const ref = Math.max(out, Math.max(...peaks) * 0.15); // in word gaps the room still rings with her last syllable
        const thr = Math.max(out > 0.004 ? 0.03 : 0.06, (floor || 0) * 5, ratio * ref * 2.5);
        if (t > 450 && rms > thr) { hot += ms; return hot >= 280; }
        hot = Math.max(0, hot - ms * 0.5);
        if (out > 0.008) { ratio = Math.min(4, Math.max(0.05, ratio * 0.97 + (rms / out) * 0.03)); learned++; }
        return false;
      },
    };
  }

  const words = s => String(s || "").toLowerCase().replace(/[^a-z0-9' ]+/g, " ").split(/\s+/).filter(Boolean);
  // the mic heard Atelier's own voice: most of the words are in what it is saying
  function selfEcho(heard, saying) {
    const h = words(heard), say = new Set(words(saying));
    if (!h.length || !say.size) return false;
    return h.filter(w => say.has(w)).length / h.length >= 0.6;
  }
  const STOP = /^(?:(?:ok(?:ay)?|hey|atelier)[\s,]+)?(?:stop|wait|hold on|hang on|quiet|shh+|enough|that'?s enough|pause|never ?mind|be quiet|shut up)(?:[\s,]+(?:please|atelier|now|talking))*[.!]*$/i;
  const isStop = t => STOP.test(String(t || "").trim());

  const FILL = "(?:[\\s,]+(?:please|thanks|thank you|atelier|now|go ahead|do it|sure|yes|yeah))*[.!]*$";
  const YES = new RegExp("^(?:yes|yeah|yep|yup|ya|sure|ok(?:ay)?|do it|go ahead|go for it|confirm(?:ed)?|please do|run it|affirmative|absolutely|correct|that'?s right)" + FILL, "i");
  const NO = new RegExp("^(?:no|nope|nah|cancel(?: it| that)?|don'?t|do not|never ?mind|negative|hold off|abort|stop|forget it)" + FILL.replace("|yes|yeah", ""), "i");
  function answer(text) {
    const t = String(text || "").trim().replace(/^(?:uh+|um+|oh|well|hey|atelier)[\s,]+/i, "").trim();
    if (YES.test(t)) return "yes";
    if (NO.test(t)) return "no";
    return null;
  }

  // end-of-speech detection. The noise floor is the quietest level of the last 2 s, learned on every
  // frame, so a noisy or auto-gained mic can't lock it low; an utterance ends when the level stays
  // near that floor, or well under the utterance's own loudness, for the quiet limit.
  function ears() {
    let floor = 0.006, hist = [], peak = 0;
    return {
      get floor() { return floor; },
      learn(rms, ms) {
        hist.push(rms); const n = Math.max(8, Math.round(2000 / ms)); while (hist.length > n) hist.shift();
        const lo = Math.min(...hist);
        floor = Math.min(0.3, Math.max(0.0008, lo < floor ? floor * 0.6 + lo * 0.4 : floor * 0.9 + lo * 0.1));
        return floor;
      },
      startThr: () => hist.length < 12 ? Infinity : Math.max(0.014, floor * 3.4),
      begin() { peak = 0; },
      voiced(rms, extra = 0) {
        peak = Math.max(peak * 0.998, rms);
        return rms > Math.max(0.012, floor * 2.6, peak * 0.2, extra);
      },
      reset() { floor = 0.006; hist = []; peak = 0; }
    };
  }

  /* ---------- r2-voice: natural conversation helpers ---------- */
  // afterthought (#47): a second line after "|||" (outside code), held and said ~2 s after she finishes
  function afterAt(text) {
    const t = String(text || ""); let i = -1, from = 0;
    while ((i = t.indexOf("|||", from)) >= 0) { if (((t.slice(0, i).match(/```/g) || []).length % 2) === 0) return i; from = i + 3; }
    return -1;
  }
  function splitAfter(text) {
    const t = String(text || ""), i = afterAt(t);
    if (i < 0) return { main: t, after: "" };
    const after = t.slice(i + 3).replace(/\|{3,}/g, " ").replace(/\s+/g, " ").trim();
    return { main: t.slice(0, i).replace(/\s+$/, ""), after: after.length > 240 ? "" : after };
  }
  // h: { mark() -> any (changes whenever the user types, clicks or speaks), deliver(text), delay }
  function afterthought(h) {
    let ticket = 0, timer = 0;
    return {
      hold(text) {
        clearTimeout(timer); const t = ++ticket; if (!text) return false;
        const m = h.mark();
        timer = setTimeout(() => { if (t === ticket && h.mark() === m) h.deliver(text); }, h.delay == null ? 2000 : h.delay);
        return true;
      },
      drop() { ticket++; clearTimeout(timer); },
    };
  }

  // a woken one-word reply: "Atelier, yes" confirms what is waiting instead of asking "Yes?"
  function afterWake(cmd, pending) {
    const n = words(cmd).length;
    if (n >= 2) return "send";
    if (n && pending && answer(cmd)) return "send";
    return "ask";
  }

  // phonetic wake matching (#45), same rules as atelier_wake.sounds_like
  const CLS = { t: "t", d: "d", k: "k", g: "k", c: "k", q: "k", p: "p", b: "p", f: "f", v: "f", s: "s", z: "s", m: "n", n: "n" };
  function sound(text) {
    const t = String(text || "").toLowerCase().replace(/[^a-z]/g, "").replace(/ph/g, "f").replace(/ck/g, "k").replace(/sh/g, "j")
      .replace(/ch/g, "j").replace(/th/g, "T").replace(/qu/g, "kw");
    let out = "";
    for (let i = 0; i < t.length; i++) {
      const ch = t[i]; if (ch === "h") continue;
      const c = "aeiou".includes(ch) || (ch === "y" && i > 0) ? "V" : CLS[ch] || ch;
      if (out[out.length - 1] !== c) out += c;
    }
    return out;
  }
  const firstV = t => ({ a: "ae", e: "ae", i: "i", o: "ou", u: "ou" })[(String(t).match(/[aeiou]/) || [""])[0]] || "";
  function soundsLike(cand, word = "atelier") {
    cand = String(cand || "").toLowerCase().replace(/[^a-z]/g, ""); word = String(word || "").toLowerCase().replace(/[^a-z]/g, "");
    for (const lead of ["okay", "hey", "ok", "hi", "yo", "oh"]) if (cand.startsWith(lead) && cand.length - lead.length >= 4 && !word.startsWith(lead)) { cand = cand.slice(lead.length); break; }
    if (cand.length < 4 || word.length < 3) return false;
    const a = sound(cand), w = sound(word);
    if (!(a === w || (w.endsWith("Vr") && a === w.slice(0, -1)) || a === w + "s")) return false;
    return "aeiou".includes(word[0]) ? firstV(cand) === firstV(word) : true;
  }
  const FILLER = new Set(["hey", "hi", "okay", "ok", "yo", "so", "oh"]);
  function wakeMatch(text, word = "atelier") {
    const toks = String(text || "").toLowerCase().match(/[a-z']+/g) || [], w = String(word || "atelier").toLowerCase().replace(/[^a-z]/g, "");
    for (let i = 0; i < toks.length; i++) for (let j = i + 1; j <= Math.min(toks.length, i + 3); j++) {
      const cand = toks.slice(i, j).join("").replace(/'/g, "");
      if (cand === w || soundsLike(cand, w)) {
        const head = toks.slice(0, i); while (head.length && FILLER.has(head[head.length - 1])) head.pop();
        return { hit: true, rest: head.concat(toks.slice(j)).join(" ").trim() };
      }
    }
    return { hit: false, rest: String(text || "").trim() };
  }

  // conversation words (#11, #64)
  const CLOSER = /^(?:(?:ok(?:ay)?|no|nope|cool|great|perfect|alright|all right|nah)[\s,]+)?(?:thanks?(?: a lot| so much)?|thank you(?: so much)?|cheers|that'?s (?:all|it|everything)(?: for now)?|that(?:'ll| will) be all|nothing else|i'?m (?:good|done|all set)|we'?re (?:good|done)|(?:good)?bye|good ?night|see you|later)(?:[\s,]+(?:atelier|thanks|thank you|for now))*[.!]*$/i;
  const isCloser = t => CLOSER.test(String(t || "").trim());
  const BACK = /^(?:(?:mm+[- ]?hm+|m+hm+|uh[- ]?huh|yeah|yep|yup|ok(?:ay)?|right|sure|cool|nice|wow|oh|ah|huh|hmm+|got it|i see|true|exactly|totally|alright|ha(?:ha)+|lol|mhm)[\s,.!?]*){1,3}$/i;
  const isBackchannel = t => BACK.test(String(t || "").trim());
  const RESUME = /^(?:(?:yes|yeah|yep|sure|ok(?:ay)?|please)[\s,]+)*(?:go on|go ahead|continue|keep going|carry on|resume|pick (?:it |that )?(?:back )?up|finish(?: (?:it|that|up))?|where were (?:we|you))\b/i;
  const isResume = t => RESUME.test(String(t || "").trim()) || answer(t) === "yes";
  const WAIT = /\b(?:wait|hold on|hang on|pause|one (?:sec|second|moment)|just a (?:sec|second|moment))\b/i;
  const isWait = t => isStop(t) && WAIT.test(String(t || ""));

  // learned pause length (#64): an average of the user's own mid-turn pauses sets how long a silence ends a turn
  function pauses(init) {
    let ema = Number.isFinite(init) && init > 0 ? init : 0, n = ema ? 3 : 0, gap = 0, spoke = false;
    return {
      get ema() { return ema; },
      begin() { gap = 0; spoke = false; },
      frame(voiced, ms, limit = 2400) {
        if (!voiced) { gap += ms; return; }
        if (spoke && gap >= 120 && gap < limit) { ema = ema ? ema * 0.9 + gap * 0.1 : gap; n++; }
        gap = 0; spoke = true;
      },
      limit(base) {
        if (n < 3 || !ema) return base;
        return Math.round(Math.min(2400, Math.max(600, base * 0.8, ema * 1.6 + 250)));
      },
    };
  }

  // late-night mode (#13): "on", "off", or "auto" = between late_night_start and late_night_end
  function night(s, d = new Date()) {
    s = s || {};
    const mode = s.late_night || "auto";
    if (mode === "on") return true;
    if (mode === "off") return false;
    const p = v => { const m = /^(\d{1,2}):(\d{2})$/.exec(String(v || "").trim()); return m && +m[1] < 24 && +m[2] < 60 ? +m[1] * 60 + +m[2] : null; };
    const a = p(s.late_night_start) ?? 23 * 60, b = p(s.late_night_end) ?? 7 * 60, now = d.getHours() * 60 + d.getMinutes();
    return a === b ? false : a < b ? now >= a && now < b : now >= a || now < b;
  }

  window.AtelierSpeech = { feeder, queue, barge, ears, selfEcho, isStop, answer, nextChunk, firstClause,
    afterAt, splitAfter, afterthought, afterWake, sound, soundsLike, wakeMatch, isCloser, isBackchannel, isResume, isWait, pauses, night };
})();
