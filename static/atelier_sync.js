/* df-sync: "Laptop and desktop" settings block. Talks to /api/sync/* on this PC only. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const sec = $("dfSyncSec");
  if (!sec) return;
  let st = null, codeTimer = null;

  async function call(path, body) {
    const opt = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
    const r = await fetch(path, opt);
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || ("HTTP " + r.status));
    return j;
  }
  function msg(t) { $("dfSyncMsg").textContent = t || ""; }
  function ago(ts) {
    if (!ts) return "never";
    const s = Math.max(0, Date.now() / 1000 - ts);
    if (s < 60) return "just now";
    if (s < 3600) return Math.round(s / 60) + " min ago";
    if (s < 86400) return Math.round(s / 3600) + " h ago";
    return Math.round(s / 86400) + " d ago";
  }
  function esc(t) { return String(t == null ? "" : t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }

  function render(s) {
    st = s;
    $("dfSyncOn").checked = !!s.enabled;
    if (document.activeElement !== $("dfSyncName")) $("dfSyncName").value = s.device.name || "";
    sec.querySelectorAll('input[name="dfSyncRole"]').forEach((r) => { r.checked = r.value === s.role; });
    $("dfSyncHubRow").style.display = s.role === "hub" ? "" : "none";
    $("dfSyncClientRow").style.display = s.role === "client" ? "" : "none";
    const hub = (s.peers || []).find((p) => p.role === "hub");
    if (hub && hub.url && document.activeElement !== $("dfSyncHub") && !$("dfSyncHub").value) $("dfSyncHub").value = hub.url.replace(/^http:\/\//, "");
    const box = $("dfSyncKinds");
    if (!box.childElementCount) {
      Object.entries(s.kind_labels || {}).forEach(([k, label]) => {
        const l = document.createElement("label");
        l.className = "atelier-toggle";
        l.innerHTML = '<input type="checkbox" data-sync-kind="' + esc(k) + '" /><span>' + esc(label) + "</span>";
        box.appendChild(l);
      });
    }
    box.querySelectorAll("[data-sync-kind]").forEach((c) => { c.checked = !!(s.kinds || {})[c.dataset.syncKind]; });
    if (s.pairing) showCode(s.pairing.code, s.pairing.expires_in);
    const last = s.last;
    $("dfSyncLast").textContent = !s.enabled ? "Off" : last ? (ago(last.at) + (last.msg ? " · " + last.msg : "")) : "Not synced yet";
    const rows = [s.device].concat(s.peers || []).map((p, i) => {
      const me = i === 0;
      const seen = me ? "this PC" : (p.last_seen ? "seen " + ago(p.last_seen) : "not seen yet");
      return esc(p.name || "?") + " · " + esc(p.role === "hub" ? "hub" : "laptop") + " · v" + esc(p.version || "?") +
        " · " + esc(p.model || "model ?") + " · " + esc(seen);
    });
    let html = rows.join("<br>");
    if (s.enabled && (s.peers || []).length) html += "<br>Reminders ring on " + esc(s.reminders_fire_on) + ".";
    if ((s.version_drift || []).length) html += '<br><span style="color:var(--rose);">Different Atelier versions: update both PCs.</span>';
    $("dfSyncPeers").innerHTML = html;
  }

  function showCode(code, secs) {
    clearInterval(codeTimer);
    let left = secs;
    const tick = () => {
      if (left <= 0) { $("dfSyncCode").textContent = ""; clearInterval(codeTimer); return; }
      $("dfSyncCode").textContent = code.slice(0, 3) + " " + code.slice(3) + "  (" + Math.floor(left / 60) + ":" + String(left % 60).padStart(2, "0") + ")";
      left -= 1;
    };
    tick();
    codeTimer = setInterval(tick, 1000);
  }

  async function load() {
    try { render(await call("/api/sync/status")); } catch (e) { msg("Sync status: " + e.message); }
  }
  async function saveCfg(patch) {
    msg("");
    try { const s = await call("/api/sync/settings", patch); render(s); if (s.error) msg(s.error); } catch (e) { msg(e.message); }
  }

  $("dfSyncOn").addEventListener("change", (e) => saveCfg({ enabled: e.target.checked }));
  $("dfSyncName").addEventListener("change", (e) => saveCfg({ device_name: e.target.value }));
  sec.querySelectorAll('input[name="dfSyncRole"]').forEach((r) => r.addEventListener("change", () => saveCfg({ role: r.value })));
  $("dfSyncKinds").addEventListener("change", (e) => {
    const k = e.target.dataset && e.target.dataset.syncKind;
    if (k) saveCfg({ kinds: { [k]: e.target.checked } });
  });
  $("dfSyncOpen").addEventListener("click", async () => {
    msg("");
    try { const r = await call("/api/sync/pair/open", {}); showCode(r.code, r.expires_in); load(); } catch (e) { msg(e.message); }
  });
  $("dfSyncFind").addEventListener("click", async () => {
    msg("Looking for the hub…");
    try {
      const r = await call("/api/sync/discover");
      if (r.hubs && r.hubs.length) { $("dfSyncHub").value = r.hubs[0].url.replace(/^http:\/\//, ""); msg("Found " + (r.hubs[0].name || "a hub") + "."); }
      else msg("No hub answered. Type the desktop's address instead.");
    } catch (e) { msg(e.message); }
  });
  $("dfSyncPair").addEventListener("click", async () => {
    msg("Pairing…");
    try { const r = await call("/api/sync/pair", { hub: $("dfSyncHub").value, code: $("dfSyncPin").value }); $("dfSyncPin").value = ""; msg("Paired with " + (r.hub.name || "the hub") + "."); load(); }
    catch (e) { msg(e.message); }
  });
  $("dfSyncNow").addEventListener("click", async () => {
    msg("");
    $("dfSyncLast").textContent = "Syncing…";
    try { const r = await call("/api/sync/now", {}); if (!r.ok) msg(r.msg); } catch (e) { msg(e.message); }
    load();
  });

  load();
  setInterval(() => { if (sec.offsetParent !== null) load(); }, 20000);
})();
