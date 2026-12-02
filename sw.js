// FPU時間割：オフラインでも開けるようにする仕組み（Service Worker）
// アプリ本体を更新したら VERSION の数字を1つ上げる
const VERSION = "fpu-timetable-v0.2";
const SHELL = ["./", "index.html", "manifest.webmanifest", "icons/icon-192.png", "icons/icon-512.png", "icons/icon-180.png"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(VERSION).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== VERSION).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", e => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin) return;
  if (url.pathname.includes("/data/")) {
    // 時間割データ：まずネットから最新を取り、つながらないときは前回の保存分を使う
    e.respondWith(fetch(e.request).then(r => { const copy = r.clone(); caches.open(VERSION).then(c => c.put(e.request, copy)); return r; }).catch(() => caches.match(e.request)));
  } else {
    // アプリ本体：保存分をすぐ出す
    e.respondWith(caches.match(e.request).then(r => r || fetch(e.request)));
  }
});
