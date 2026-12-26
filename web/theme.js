// Light / dark theme. Loaded in <head> (not deferred) so the page never flashes the wrong colors.
// The choice is "system", "light" or "dark", stored per device (shared by the owner and the demo).
(function () {
  "use strict";
  const KEY = "theme";
  const root = document.documentElement;
  const media = matchMedia("(prefers-color-scheme: dark)");

  function read() {
    try { return localStorage.getItem(KEY) || "system"; } catch { return "system"; }
  }
  function isDark(choice) {
    return choice === "dark" || (choice === "system" && media.matches);
  }
  function apply(choice) {
    if (choice === "system") root.removeAttribute("data-theme");
    else root.setAttribute("data-theme", choice);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", isDark(choice) ? "#000000" : "#f7f7fb");
    syncControls(choice);
    // Charts read their colors from CSS variables, so they redraw on this event.
    document.dispatchEvent(new CustomEvent("app:theme", { detail: { choice, dark: isDark(choice) } }));
  }
  function set(choice) {
    try { localStorage.setItem(KEY, choice); } catch { /* private mode: keep it for this visit */ }
    apply(choice);
  }
  function syncControls(choice) {
    document.querySelectorAll(".theme-picker button").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.theme === choice));
    });
    const btn = document.getElementById("theme-btn");
    if (btn) {
      const dark = isDark(choice);
      btn.textContent = dark ? "☀️" : "🌙";
      btn.title = btn.ariaLabel = dark ? "Switch to light mode" : "Switch to dark mode";
    }
  }

  apply(read());
  media.addEventListener("change", () => { if (read() === "system") apply("system"); });

  document.addEventListener("DOMContentLoaded", () => {
    syncControls(read());
    document.getElementById("theme-btn")?.addEventListener("click", () => set(isDark(read()) ? "light" : "dark"));
    document.querySelectorAll(".theme-picker button").forEach((b) => b.addEventListener("click", () => set(b.dataset.theme)));
  });

  window.appTheme = { get: read, set, isDark: () => isDark(read()) };
})();
