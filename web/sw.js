/*
 * Service worker — caches the app shell so the form opens without a network.
 *
 * After changing app shell files, bump CACHE_VERSION so returning visitors
 * receive the new version. The cache is same-origin only; Supabase POSTs are
 * left untouched (non-GET requests and cross-origin URLs are never handled).
 */

const CACHE_VERSION = 'rbf-daily-v9';
const CACHE_PREFIX = 'rbf-daily-';
const SHELL = [
  './',
  './index.html',
  './styles.css',
  './app.js',
  // config.js is deliberately NOT cached: its keys can be rotated at any time,
  // so the fetch handler always goes to the network for it (see below).
  './manifest.webmanifest'
];

self.addEventListener('install', event => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE_VERSION);
    // Add each file independently so one missing shell file cannot fail the
    // whole install.
    await Promise.allSettled(SHELL.map(url => cache.add(url)));
    await self.skipWaiting();
  })());
});

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    const names = await caches.keys();
    // Only clean up our own stale caches. Other apps sharing this origin keep
    // theirs; the current version is kept so the fresh shell stays available.
    await Promise.all(names
      .filter(name => name.indexOf(CACHE_PREFIX) === 0 && name !== CACHE_VERSION)
      .map(name => caches.delete(name)));
    await self.clients.claim();
  })());
});

self.addEventListener('fetch', event => {
  const request = event.request;
  if (request.method !== 'GET') return; // never intercept POST / REST calls

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return; // let the browser handle it
  // Ignore Supabase REST paths if the backend is ever hosted on the same origin.
  if (url.pathname.indexOf('/rest/v1/') !== -1) return;

  // config.js holds the (rotatable) Supabase URL/anon key. Serving a cached
  // copy would keep old keys alive after a rotation, so bypass the cache and
  // always revalidate from the network with no-store. When offline the load
  // simply fails; app.js already handles a missing/empty config.js and keeps
  // entries queued until it is available again.
  if (/(^|\/)config\.js$/.test(url.pathname)) {
    event.respondWith((async () => {
      try {
        const response = await fetch(request, { cache: 'no-store' });
        if (response && response.ok) {
          const cache = await caches.open(CACHE_VERSION);
          cache.put('config.js', response.clone()).catch(() => {});
        }
        return response;
      } catch (error) {
        // Offline: fall back to the last successfully fetched config.
        const cache = await caches.open(CACHE_VERSION);
        return (await cache.match('config.js')) || Response.error();
      }
    })());
    return;
  }

  event.respondWith((async () => {
    const cache = await caches.open(CACHE_VERSION);
    const cached = await cache.match(request);

    // Stale-while-revalidate: serve from cache immediately (works offline),
    // then refresh the cached copy in the background when online.
    const network = fetch(request).then(response => {
      if (response && response.ok) {
        cache.put(request, response.clone()).catch(() => { /* quota, etc. */ });
      }
      return response;
    }).catch(() => null);

    return cached || (await network) || Response.error();
  })());
});
