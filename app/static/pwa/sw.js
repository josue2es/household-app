/*
 * Service worker: makes the app installable, shows a friendly page when
 * there's no connection, and shows push notifications (see
 * app/services/push_service.py). It doesn't cache the app itself: NiceGUI
 * pages need a live connection to the server for everything anyway.
 *
 * Served at /sw.js (see app/pwa.py) so it covers every page of the site.
 * Bump CACHE when offline.html changes, so phones fetch the new one.
 */
const CACHE = 'hogar-offline-v2';
const OFFLINE_URL = '/pwa/offline.html';

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.add(OFFLINE_URL)));
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

// Page loads go to the network as usual; only when that fails (offline) do
// we answer with the offline page. Everything else (scripts, the websocket,
// photo uploads) is left to the browser.
self.addEventListener('fetch', (event) => {
  if (event.request.mode !== 'navigate') return;
  event.respondWith(fetch(event.request).catch(() => caches.match(OFFLINE_URL)));
});

// A push notification arrived: show it. The server sends {title, body, url, tag}.
self.addEventListener('push', (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch (e) {
    data = {body: event.data ? event.data.text() : ''};
  }
  event.waitUntil(self.registration.showNotification(data.title || 'Hogar', {
    body: data.body || '',
    icon: '/pwa/icon-192.png',
    badge: '/pwa/badge-96.png',  // the small white house in Android's status bar
    tag: data.tag || undefined,  // a newer one of the same kind replaces the old
    data: {url: data.url || '/'},
  }));
});

// Tapping it opens the page it's about, in the app if it's already open.
self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || '/';
  event.waitUntil(
    self.clients.matchAll({type: 'window', includeUncontrolled: true}).then((windows) => {
      for (const client of windows) {
        if ('focus' in client) {
          return client.navigate(url).then((c) => (c || client).focus());
        }
      }
      return self.clients.openWindow(url);
    })
  );
});
