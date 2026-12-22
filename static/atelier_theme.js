/* ============================================================================
   ATELIER OF INQUIRY — Unified Live Theme Sync (Main App, Orb, Palette,
   Presence, Notebook, Qt Native Windows & DWM Titlebar, Static Website)
   ============================================================================ */
(function (root) {
  "use strict";

  const KEY = "atelier.theme";
  const META_COLORS = {
    dark: "#0b0714",
    ivory: "#f2ecdf",
    solarcore: "#1e1022",
  };
  const LABELS = {
    dark: "Starry Impasto",
    ivory: "Gesso Linen",
    solarcore: "Wheatfield Dusk",
  };
  const ORDER = ["dark", "ivory", "solarcore"];

  function normalize(raw) {
    let t = raw;
    if (typeof t === "string") {
      try {
        if (t.startsWith('"')) t = JSON.parse(t);
      } catch (_e) { /* keep raw */ }
      t = String(t).trim().toLowerCase();
    }
    if (t === "ivory" || t === "light" || t === "linen" || t === "gesso") return "ivory";
    if (t === "solarcore" || t === "dusk" || t === "amber" || t === "solar") return "solarcore";
    return "dark";
  }

  function readTheme() {
    try {
      return normalize(localStorage.getItem(KEY) || "dark");
    } catch (_e) {
      return "dark";
    }
  }

  function notifyDesktopHost(theme) {
    if (typeof window === "undefined" || !window.location) return;
    if (window.location.protocol !== "http:" && window.location.protocol !== "https:") return;
    // Only notify local desktop server (never spam public GitHub Pages)
    const h = window.location.hostname;
    if (h !== "127.0.0.1" && h !== "localhost") return;
    try {
      fetch("/api/desktop/window", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "theme", theme }),
        keepalive: true,
      }).catch(() => {});
    } catch (_e) { /* ignore outside desktop host */ }
  }

  function applyClasses(theme) {
    if (typeof document === "undefined" || !document.body) return;
    const t = normalize(theme);
    document.documentElement.setAttribute("data-atelier-theme", t);
    document.body.classList.remove("ivory-theme", "solarcore-theme", "ivory", "solarcore", "dark-theme");
    if (t === "ivory") {
      document.body.classList.add("ivory-theme", "ivory");
    } else if (t === "solarcore") {
      document.body.classList.add("solarcore-theme", "solarcore");
    } else {
      document.body.classList.add("dark-theme");
    }
    let meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", META_COLORS[t] || META_COLORS.dark);
  }

  function setTheme(next, opts) {
    const o = opts || {};
    const t = normalize(next);
    if (o.persist !== false) {
      try {
        localStorage.setItem(KEY, JSON.stringify(t));
      } catch (_e) { /* ignore */ }
    }
    applyClasses(t);
    if (o.notifyHost !== false) notifyDesktopHost(t);
    try {
      window.dispatchEvent(new CustomEvent("atelier:theme", { detail: { theme: t, label: LABELS[t] } }));
    } catch (_e) { /* ignore */ }
    return t;
  }

  function cycleTheme() {
    const cur = readTheme();
    const next = ORDER[(ORDER.indexOf(cur) + 1) % ORDER.length];
    return setTheme(next);
  }

  const API = { KEY, META_COLORS, LABELS, ORDER, normalize, readTheme, setTheme, cycleTheme };
  root.AtelierTheme = API;

  if (typeof document !== "undefined") {
    const boot = () => {
      const t = readTheme();
      applyClasses(t);
      notifyDesktopHost(t);
    };
    if (document.body) boot();
    else document.addEventListener("DOMContentLoaded", boot, { once: true });

    window.addEventListener("storage", (ev) => {
      if (ev.key === KEY) {
        const t = normalize(ev.newValue || "dark");
        applyClasses(t);
        try {
          window.dispatchEvent(new CustomEvent("atelier:theme", { detail: { theme: t, label: LABELS[t] } }));
        } catch (_e) { /* ignore */ }
      }
    });
  }
})(typeof window !== "undefined" ? window : globalThis);
