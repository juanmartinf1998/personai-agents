// Service worker: caches the app shell so it opens fast and installs as an app.
// /api calls are never cached.
const CACHE = "ai-agents-v10";
const SHELL = [
  "./", "index.html", "styles.css", "app.js", "manifest.webmanifest",
  "finance.js", "minis.js", "voice.js", "docs.js", "panel.js", "extras.js", "presets.js", "theme.js", "local.js", "vendor/marked.js", "vendor/purify.js", "vendor/chart.js", "icons/icon-192.png", "icons/favicon.png",
];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api/")) return;
  // Network first (to get updates), cache when offline.
  e.respondWith(
    fetch(e.request)
      .then((res) => {
        const copy = res.clone();
        caches.open(CACHE).then((c) => c.put(e.request, copy));
        return res;
      })
      .catch(() => caches.match(e.request))
  );
});
