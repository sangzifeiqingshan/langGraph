const CACHE = "smartsvc-static-v1";
const STATIC_ASSETS = [
  "index.html", "assets/styles.css", "assets/api.js",
  "assets/ui.js", "assets/charts.js", "assets/app.js",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE)
    .then((c) => c.addAll(STATIC_ASSETS.map(u => new Request(u, { cache: "reload" }))))
    .catch(() => {}));
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys().then(keys =>
    Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k)))));
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET") return;
  // API 一律走网络（数据实时性优先），失败时才回退缓存
  if (url.pathname.includes("/api/")) {
    event.respondWith(fetch(event.request).catch(() =>
      caches.match(event.request)));
    return;
  }
  // 静态资源：缓存优先 + 后台更新（stale-while-revalidate）
  event.respondWith(
    caches.match(event.request).then((cached) => {
      const fresh = fetch(event.request).then((res) => {
        if (res.ok) caches.open(CACHE).then((c) => c.put(event.request, res.clone()));
        return res.clone();
      });
      return cached || fresh;
    }).catch(() => cached || Response.error())
  );
});
