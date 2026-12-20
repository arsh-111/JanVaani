// JanVaani service worker: lets the installed app open without signal. Caches the app itself (page, scripts,
// styles, fonts, icons) only. Interview data (/api, /ws) is never cached here; offline answers already go to
// IndexedDB and sync when the network is back.
const CACHE = "JanVaani-shell-v2";
const SHELL = ["/", "/index.html", "/logo.svg", "/manifest.webmanifest", "/pcm-worklet.js", "/theme-init.js", "/icon-192.png"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)));
  self.skipWaiting();
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))));
  self.clients.claim();
});

self.addEventListener("fetch", (e) => {
  const req = e.request;
  const url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/ws/")) return; // never cache interview data
  if (req.mode === "navigate") { // network first, so a new version is picked up; cached page when offline
    e.respondWith(fetch(req).then((r) => {
      if (r.ok) { const copy = r.clone(); void caches.open(CACHE).then((c) => c.put("/index.html", copy)); }
      return r;
    }).catch(() => caches.match("/index.html")));
    return;
  }
  if (url.pathname.startsWith("/assets/")) { // content-hashed files never change: cache first
    e.respondWith(caches.match(req).then((hit) => hit || fetch(req).then((r) => {
      if (r.ok) { const copy = r.clone(); void caches.open(CACHE).then((c) => c.put(req, copy)); }
      return r;
    })));
    return;
  }
  e.respondWith(fetch(req).catch(() => caches.match(req)));
});
