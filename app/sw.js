// App shell cached for offline start; scan data (latest.json, dashboard.html) always fetched fresh from the network.
const CACHE = "forex-screener-v2";
const SHELL = ["./", "index.html", "manifest.webmanifest", "icon-192.png", "icon-512.png"];
self.addEventListener("install", e => { e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL))); self.skipWaiting(); });
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))));
  self.clients.claim();
});
self.addEventListener("fetch", e => {
  const url = new URL(e.request.url);
  if (url.origin !== location.origin) return;                       // GitHub API, TradingView: not cached
  if (url.pathname.endsWith("latest.json") || url.pathname.endsWith("dashboard.html")) return;   // always network
  e.respondWith(fetch(e.request).then(r => {                        // network first, cache fallback
    const copy = r.clone(); caches.open(CACHE).then(c => c.put(e.request, copy)); return r;
  }).catch(() => caches.match(e.request)));
});
