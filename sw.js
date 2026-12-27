// Photos a guest has already downloaded stay on their device.
// GitHub Pages gives every file a new ETag each time the site is published, and one booking
// is enough for that. Without this a guest who comes back downloads every photo again.
// Only photos: the page, the calendars and the video never come from here.
const PHOTOS = 'photos';

self.addEventListener('install', (event) => {
  self.skipWaiting();
  // Where the browser can do it, opening the page does not wait for this worker to start.
  if (event.addRoutes)
    event.waitUntil(
      event.addRoutes({ condition: { requestMode: 'navigate' }, source: 'network' }).catch(() => {})
    );
});

self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()));

self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== 'GET' || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/images/')) event.respondWith(photo(event));
});

async function photo(event) {
  const { request } = event;
  // No storage (private window, full disk): the photo comes from the network as before.
  const photos = await caches.open(PHOTOS).catch(() => null);
  const saved = await photos?.match(request.url, { ignoreVary: true }).catch(() => null);
  if (saved) {
    event.waitUntil(dropIfReplaced(photos, saved, request.url));
    return saved;
  }
  const response = await fetch(request);
  if (photos && response.status === 200)
    event.waitUntil(photos.put(request.url, response.clone()).catch(() => {}));
  return response;
}

// A photo replaced under the same name has another size: the next view downloads it.
async function dropIfReplaced(photos, saved, url) {
  try {
    const now = await fetch(url, { method: 'HEAD' });
    const size = (response) => response.headers.get('content-length');
    if (now.status === 404 || (now.ok && size(now) !== size(saved))) await photos.delete(url);
  } catch {
    // Offline: the saved photo is the best there is.
  }
}
