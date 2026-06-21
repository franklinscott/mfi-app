const CACHE_NAME = 'mfi-static-v1';
const STATIC_ASSETS = [
  '/static/offline.html',
  '/static/manifest.webmanifest',
  '/static/img/app-icon.svg',
  '/static/css/bootstrap.min.css',
  '/static/css/bootstrap-icons.min.css',
  '/static/css/fonts/bootstrap-icons.woff',
  '/static/css/fonts/bootstrap-icons.woff2',
  '/static/js/bootstrap.bundle.min.js'
];

self.addEventListener('install', event => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then(cache => cache.addAll(STATIC_ASSETS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys().then(keys => Promise.all(
      keys.filter(key => key !== CACHE_NAME).map(key => caches.delete(key))
    )).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', event => {
  const req = event.request;
  const url = new URL(req.url);

  if (req.method !== 'GET' || url.origin !== location.origin) return;

  if (url.pathname.startsWith('/static/')) {
    event.respondWith(
      caches.match(req).then(cached => cached || fetch(req))
    );
    return;
  }

  event.respondWith(
    fetch(req).catch(() => {
      if (req.mode === 'navigate') {
        return caches.match('/static/offline.html');
      }
      return caches.match(req);
    })
  );
});
