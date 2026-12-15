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

  function feeder(clean, min = 14) {
    let fed = 0, count = 0, chars = 0;
    return {
      get count() { return count; },
      get chars() { return chars; },
      // returns the cleaned sentences that are ready; limits: { count, chars }
      take(full, final, lim = {}) {
        let body = String(full || "");
        const dv = body.search(DIVIDER);
        if (dv >= 0) { body = body.slice(0, dv); final = true; }
        const out = [];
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
      idle() { return running || items.length ? new Promise(r => waiters.push(r)) : Promise.resolve(); },
    };
  }

  // talking over Atelier: sustained mic level well above the learned echo of what is playing
  function barge() {
    let ratio = 0.8, hot = 0, t = 0;
    return {
      reset() { hot = 0; t = 0; },
      echo(out) { return ratio * (out || 0); },
      frame(rms, out, ms, floor) {
        t += ms;
        const thr = Math.max(out > 0.004 ? 0.03 : 0.06, (floor || 0) * 5, ratio * (out || 0) * 2.5);
        if (t > 450 && rms > thr) { hot += ms; return hot >= 280; }
        hot = Math.max(0, hot - ms * 0.5);
        if (out > 0.008) ratio = Math.min(4, Math.max(0.05, ratio * 0.97 + (rms / out) * 0.03));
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

  window.AtelierSpeech = { feeder, queue, barge, ears, selfEcho, isStop, answer, nextChunk };
})();
