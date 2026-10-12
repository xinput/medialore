const CACHE_NAME = 'medialore-v1';
const OFFLINE_URL = '/offline';
const urlsToCache = [
  OFFLINE_URL,
  '/static/favicon/android-chrome-192x192.png',
  '/static/favicon/android-chrome-512x512.png',
  '/static/fonts/manrope-latin-wght-normal.woff2',
  '/static/fonts/inter-latin-wght-normal.woff2'
];

// Install event. Precaching is best-effort — a single asset failing to
// fetch (network blip, timeout, etc.) must never block activation, since
// that leaves navigator.serviceWorker.ready hanging forever for every
// page on the site (push subscribe/unsubscribe included) until the
// browser happens to retry.
//
// The new worker does not call skipWaiting() on its own: the page shows
// an "update ready" toast and sends SKIP_WAITING when the user reloads,
// so a page never runs against a worker from a different release.
self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(urlsToCache))
      .catch((err) => console.error('Service worker precache failed (non-fatal):', err))
  );
});

self.addEventListener('message', (event) => {
  if (event.data && event.data.type === 'SKIP_WAITING') {
    self.skipWaiting();
  }
});

// Navigations are network-first: pages are per-user and change all the
// time, so a cached copy is only a fallback. Without a network the
// cached offline page is shown instead of the browser's error page.
function handleNavigation(request) {
  return fetch(request).catch(() =>
    caches.match(OFFLINE_URL).then((response) => response || Response.error())
  );
}

// Static files carry a version query (mtime) or a fixed name, so they are
// served from the cache when present and refreshed in the background.
function handleStatic(request) {
  return caches.open(CACHE_NAME).then((cache) =>
    cache.match(request).then((cached) => {
      const network = fetch(request)
        .then((response) => {
          if (response.ok) {
            cache.put(request, response.clone());
          }
          return response;
        })
        .catch(() => cached);
      return cached || network;
    })
  );
}

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') {
    return;
  }
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) {
    return;
  }
  if (request.mode === 'navigate') {
    event.respondWith(handleNavigation(request));
  } else if (url.pathname.startsWith('/static/')) {
    event.respondWith(handleStatic(request));
  }
});

// Activate event
self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((cacheNames) => {
      return Promise.all(
        cacheNames.map((cacheName) => {
          if (cacheName !== CACHE_NAME) {
            return caches.delete(cacheName);
          }
        })
      );
    })
  );
});

self.addEventListener('push', (event) => {
  const data = event.data.json();
  event.waitUntil(
    self.registration.showNotification(data.title, {
      body: data.body,
      icon: '/static/favicon/android-chrome-192x192.png',
      data: { url: data.url },
    })
  );
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  event.waitUntil(clients.openWindow(event.notification.data.url));
});
