// Minimal service worker: no fetch interception (an empty pass-through only added latency).
self.addEventListener("install", function () { self.skipWaiting(); });
self.addEventListener("activate", function (e) { e.waitUntil(self.clients.claim()); });
