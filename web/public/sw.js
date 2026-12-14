// Keep account data and library metadata out of device caches.
const offline = "/offline.html";
self.addEventListener("install", (event) =>
  event.waitUntil(caches.open("harbor-1").then((cache) => cache.add(offline))),
);
self.addEventListener("fetch", (event) => {
  if (
    event.request.mode === "navigate" &&
    new URL(event.request.url).pathname === "/"
  )
    event.respondWith(fetch(event.request).catch(() => caches.match(offline)));
});
