/* cheapchop service worker — app shell + network-first API cache for offline reading. */
"use strict";

const CACHE_VERSION = "cheapchop-shell-v10";
const API_CACHE = "cheapchop-api-v1";
const SCOPE = self.registration.scope;
const urlFor = (path) => new URL(path, SCOPE).href;

const APP_SHELL = [
  "./",
  "./index.html",
  "./styles.css",
  "./config.js",
  "./app.js",
  "./manifest.webmanifest",
  "./favicon.svg",
  "./icons/icon-192.png",
  "./icons/icon-512.png",
  "./icons/icon-maskable-512.png",
  "./icons/apple-touch-icon.png"
].map(urlFor);

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE_VERSION)
      .then((cache) => cache.addAll(APP_SHELL))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  const keep = new Set([CACHE_VERSION, API_CACHE]);
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((key) => !keep.has(key)).map((key) => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

function withCacheFlag(response, flag) {
  const headers = new Headers(response.headers);
  headers.set("X-Cheapchop-Cache", flag);
  return new Response(response.body, {
    status: response.status,
    statusText: response.statusText,
    headers
  });
}

async function networkFirst(request, cacheName) {
  const cache = await caches.open(cacheName);
  try {
    const fresh = await fetch(request);
    if (fresh.ok) {
      await cache.put(request, fresh.clone());
      return withCacheFlag(fresh, "miss");
    }
    return fresh;
  } catch (error) {
    const cached = await cache.match(request);
    if (cached) return withCacheFlag(cached, "hit");
    throw error;
  }
}

async function navigationResponse(request) {
  const cache = await caches.open(CACHE_VERSION);
  try {
    const fresh = await fetch(request);
    if (fresh.ok) {
      // Keep the offline shell in step with the latest deploy.
      await cache.put(urlFor("./index.html"), fresh.clone()).catch(() => {});
    }
    return fresh;
  } catch (error) {
    const cached =
      (await cache.match(urlFor("./index.html"))) || (await cache.match(urlFor("./")));
    if (cached) return cached;
    throw error;
  }
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;

  const url = new URL(request.url);

  if (request.mode === "navigate") {
    event.respondWith(navigationResponse(request));
    return;
  }

  if (url.pathname.startsWith("/v1/")) {
    event.respondWith(
      networkFirst(request, API_CACHE).catch(
        () =>
          new Response(
            JSON.stringify({
              error: {
                code: "offline",
                message: "No saved copy of this data is available offline."
              }
            }),
            { status: 503, headers: { "Content-Type": "application/json" } }
          )
      )
    );
    return;
  }

  // Static assets are network-first with a cache fallback, so deploys are picked up
  // as soon as the device is online and the app still opens offline.
  if (url.origin === self.location.origin) {
    event.respondWith(
      networkFirst(request, CACHE_VERSION).catch(
        () => new Response("Offline", { status: 503, statusText: "Offline" })
      )
    );
  }
});
