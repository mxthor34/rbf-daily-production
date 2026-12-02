/*
 * Service worker — caches the app shell so the form opens without a network.
 *
 * After changing app shell files, bump CACHE_VERSION so returning visitors
 * receive the new version. The cache is same-origin only; Supabase POSTs are
 * left untouched (non-GET requests and cross-origin URLs are never handled).
 */

const CACHE_VERSION = 'rbf-daily-v3';
const SHELL = [
  './',
  './index.html',
  './styles.css',
  './app.js',
  './config.js', // may be absent on first install; handled individually below
  './manifest.webmanifest'
];

self.addEventListener('install', event => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE_VERSION);
    // addAll() would fail the whole install if config.js is missing, so add
    // each file independently and ignore the ones that are not available.
    await Promise.allSettled(SHELL.map(url => cache.add(url)));
    await self.skipWaiting();
  })());
});

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    const names = await caches.keys();
    await Promise.all(names
      .filter(name => name !== CACHE_VERSION)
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
