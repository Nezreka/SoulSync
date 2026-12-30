/* SoulSync Service Worker — image cache + lightweight shell cache.
 *
 * Strategy:
 *
 *   - **Images** (cover art / artist photos from CDNs + the local
 *     /api/image-proxy endpoint): cache-first. Once an album cover is
 *     fetched, every future page load serves it instantly from
 *     CacheStorage with no network round-trip. Cover art is the
 *     heaviest asset on Library and Discover; this is the single
 *     biggest perceived-performance win.
 *
 *   - **Built files** (/static/dist/assets/*): cache-first and never asked
 *     for again. their name has a hash of what's in them, so the same name
 *     is always the same file.
 *
 *   - **Static assets** (/static/*.js, /static/*.css): stale-while-
 *     revalidate. Serve from cache instantly, refresh in the background.
 *     a deploy still ships live: it has a new ?v=, and the copy with the
 *     old one goes when the new one comes in.
 *
 *   - **Pages**: always from the server. they have who is signed in and
 *     what they may see in them, so none is ever kept. only when nobody
 *     answers does static/offline.html show, which waits for the server and
 *     then opens the page that was asked for.
 *
 *   - **Everything else** (/api/*, downloads, etc.): not touched.
 *
 * nothing in CacheStorage goes away by itself, so every cache here has a
 * most it may hold and drops its oldest past that.
 *
 * Cache versioning: bump CACHE_VERSION when changing strategies or
 * cache shapes. The activate handler clears any cache whose name
 * doesn't match the current version, so old entries don't accumulate.
 */

const CACHE_VERSION = 'v3';
const URL_BASE = new URL(self.registration.scope).pathname.replace(/\/$/, '');
const CACHE_NAMESPACE = `soulsync-${encodeURIComponent(URL_BASE || 'root')}-`;
const IMAGE_CACHE = `${CACHE_NAMESPACE}images-${CACHE_VERSION}`;
const STATIC_CACHE = `${CACHE_NAMESPACE}static-${CACHE_VERSION}`;
const BUILT_CACHE = `${CACHE_NAMESPACE}built-${CACHE_VERSION}`;
const OFFLINE_CACHE = `${CACHE_NAMESPACE}offline-${CACHE_VERSION}`;
const VALID_CACHES = new Set([IMAGE_CACHE, STATIC_CACHE, BUILT_CACHE, OFFLINE_CACHE]);

// the most each may hold. a whole build is ~200 files
const MOST = { [IMAGE_CACHE]: 1500, [STATIC_CACHE]: 300, [BUILT_CACHE]: 500 };

// what the page for "nobody answers" is made of
const OFFLINE_PAGE = `${URL_BASE}/static/offline.html`;
const OFFLINE_FILES = [OFFLINE_PAGE, `${URL_BASE}/static/tokens.css`, `${URL_BASE}/static/pwa-icon-192.png`];

// addresses that are not pages: a download or a sign-in opened in a tab is
// none of our business (core/webui/spa.py has the same list)
const NOT_PAGES = ['/api/', '/auth', '/callback', '/deezer/', '/rest/', '/socket.io', '/static/', '/status', '/stream', '/tidal/'];

// a proxy or tunnel in front answers these when the server behind it is gone.
// soulsync itself never does
const NOBODY_HOME = new Set([502, 504, 521, 522, 523, 530]);

// Image hosts we cache. Local /api/image-proxy is treated as an image
// (see _isImageRequest below) so the proxy endpoint piggybacks on the
// same strategy without needing to be listed here.
const IMAGE_HOSTS = [
    'i.scdn.co',           // Spotify
    'lastfm.freetls.fastly.net', 'lastfm-img2.akamaized.net',
    'mosaic.scdn.co',
    'is1-ssl.mzstatic.com', 'is2-ssl.mzstatic.com',
    'is3-ssl.mzstatic.com', 'is4-ssl.mzstatic.com',
    'is5-ssl.mzstatic.com',  // Apple
    'cdns-images.dzcdn.net', 'e-cdns-images.dzcdn.net',  // Deezer
    'i.discogs.com', 'st.discogs.com',  // Discogs
    'coverartarchive.org',  // MusicBrainz Cover Art Archive
    'i.ytimg.com',  // YouTube thumbnails
];

function _isImageRequest(request) {
    if (request.method !== 'GET') return false;
    const url = new URL(request.url);
    // Local image proxy
    if (url.origin === self.location.origin && url.pathname.startsWith(URL_BASE + '/api/image-proxy')) return true;
    // Known CDN hosts
    if (IMAGE_HOSTS.includes(url.hostname)) return true;
    // Last-resort: file extension hint (covers misc CDNs we missed)
    if (/\.(png|jpe?g|webp|gif|svg)(\?|$)/i.test(url.pathname)) {
        // Only if same-origin or known image host; refuse arbitrary
        // third-party domains so we don't accidentally cache trackers.
        if (url.origin === self.location.origin) return true;
    }
    return false;
}

function _ownPath(request) {
    if (request.method !== 'GET') return null;
    const url = new URL(request.url);
    if (url.origin !== self.location.origin || !url.pathname.startsWith(URL_BASE + '/')) return null;
    return url.pathname.slice(URL_BASE.length);
}

function _isStaticAsset(request) {
    return _ownPath(request)?.startsWith('/static/') ?? false;
}

function _isBuiltFile(request) {
    return _ownPath(request)?.startsWith('/static/dist/assets/') ?? false;
}

function _isPage(request) {
    if (request.mode !== 'navigate') return false;
    const path = _ownPath(request);
    return path !== null && !NOT_PAGES.some((start) => path.startsWith(start));
}

self.addEventListener('install', (event) => {
    // Skip waiting so a freshly-installed SW takes control on the next
    // navigation instead of needing all tabs to close first. Combined
    // with clients.claim() in activate, deploys propagate quickly.
    self.skipWaiting();
    event.waitUntil(_keepOfflinePage());
});

self.addEventListener('activate', (event) => {
    // Wipe any caches whose name doesn't match the current version, then
    // claim all open clients so this SW starts handling their fetches
    // immediately (otherwise they'd keep using the previous SW until
    // navigation).
    event.waitUntil(
        caches.keys().then((names) => Promise.all(
            names.map((name) => name.startsWith(CACHE_NAMESPACE) && !VALID_CACHES.has(name) ? caches.delete(name) : null)
        ))
            // the browser asks for the page while this worker is still
            // starting, so having one costs a page no time
            .then(() => self.registration.navigationPreload?.enable().catch(() => {}))
            .then(() => self.clients.claim())
    );
});

self.addEventListener('fetch', (event) => {
    const request = event.request;

    if (_isImageRequest(request)) {
        event.respondWith(_cacheFirst(request, IMAGE_CACHE));
        return;
    }

    if (_isBuiltFile(request)) {
        event.respondWith(_keptForGood(request));
        return;
    }

    // the interface's words: a big script with a hash in its name. the browser
    // keeps the one in use by itself, and here every older one would stay too
    if (_ownPath(request)?.startsWith('/static/i18n/')) return;

    if (_isStaticAsset(request)) {
        event.respondWith(_staleWhileRevalidate(request, STATIC_CACHE));
        return;
    }

    if (_isPage(request)) {
        event.respondWith(_page(event));
        return;
    }

    // API / downloads / everything else: pass through, no caching.
    // Do NOT call event.respondWith() — let the browser handle it
    // normally. This is intentional: API responses are user-specific
    // or change too often for SW caching to help.
});


// ── keeping ────────────────────────────────────────────────────────────

/** worth keeping? a proxy's sign-in page answers 200 for a script too, and
 *  kept under the script's name it would break the app until someone clears
 *  the browser */
function _goodFile(response) {
    return !!response && response.ok && !response.redirected
        && !(response.headers.get('Content-Type') || '').includes('text/html');
}

const _sinceTrim = {};

/** put it in, and every so often drop the oldest past the most this cache may
 *  hold. a file still in use that goes this way just comes in again */
async function _keep(cache, cacheName, request, response) {
    try {
        await cache.put(request, response);
        _sinceTrim[cacheName] = (_sinceTrim[cacheName] ?? 24) + 1;
        if (_sinceTrim[cacheName] < 25) return;
        _sinceTrim[cacheName] = 0;
        const held = await cache.keys();
        await Promise.all(held.slice(0, Math.max(0, held.length - MOST[cacheName])).map((old) => cache.delete(old)));
    } catch (err) { /* quota / disk full */ }
}


// ── image fetch throttle ───────────────────────────────────────────────
// A discography page fires 70+ cover-art requests at once. Routed through the
// SW one-for-one, that burst overruns the browser's per-host connection pool
// (~6); the overflow fetches reject, and a cache-first strategy that maps a
// rejection to Response.error() turns each into a hard NS_ERROR_INTERCEPTION_
// FAILED — a permanently broken, *uncached* image for that load. (It only
// "fixes itself" on reload because the images that did win the race are then
// served from cache, shrinking the burst.) We cap how many image fetches the
// SW runs at once so the rest queue instead of failing.
const MAX_CONCURRENT_IMAGE_FETCHES = 6;
let _activeImageFetches = 0;
const _imageFetchQueue = [];

function _acquireImageSlot() {
    if (_activeImageFetches < MAX_CONCURRENT_IMAGE_FETCHES) {
        _activeImageFetches++;
        return Promise.resolve();
    }
    return new Promise((resolve) => _imageFetchQueue.push(resolve));
}

function _releaseImageSlot() {
    const next = _imageFetchQueue.shift();
    // Hand the slot straight to the next waiter (count stays put); only
    // decrement when nobody is queued.
    if (next) next();
    else _activeImageFetches--;
}

async function _fetchWithRetry(request, retries = 1, backoffMs = 200) {
    try {
        return await fetch(request);
    } catch (err) {
        if (retries <= 0) throw err;
        // Most failures here are transient connection-cap rejections that
        // clear as the burst drains — one short retry recovers the bulk.
        await new Promise((resolve) => setTimeout(resolve, backoffMs));
        return _fetchWithRetry(request, retries - 1, backoffMs);
    }
}


// ── strategies ───────────────────────────────────────────────────────

async function _cacheFirst(request, cacheName) {
    // Cache lookup first — a hit must never consume a fetch slot. If the cache
    // layer itself is unavailable, fall through to a throttled network fetch.
    let cache = null;
    try {
        cache = await caches.open(cacheName);
        const hit = await cache.match(request);
        if (hit) return hit;
    } catch (err) {
        cache = null;
    }

    await _acquireImageSlot();
    try {
        const response = await _fetchWithRetry(request);
        // Only cache successful, opaque-OK responses. Don't cache 404s
        // / 500s — would pin a bad placeholder for the lifetime of the
        // cache version.
        if (cache && response && (response.ok || response.type === 'opaque')) {
            // Clone before .put — body is consumed otherwise.
            void _keep(cache, cacheName, request, response.clone());
        }
        return response;
    } catch (err) {
        // Both attempts failed (offline / connection cap / CDN error). Return a
        // benign 504 rather than Response.error(): a network-error response
        // from a SW surfaces as NS_ERROR_INTERCEPTION_FAILED in Firefox, which
        // hard-fails the <img>. A plain 504 just yields a broken image that
        // recovers on the next navigation once the cache is warm.
        const kept = await _fromOfflineFiles(request);
        if (kept) return kept;
        return new Response('', { status: 504, statusText: 'Image fetch failed' });
    } finally {
        _releaseImageSlot();
    }
}

async function _staleWhileRevalidate(request, cacheName) {
    try {
        const cache = await caches.open(cacheName);
        const hit = await cache.match(request);

        // Kick off a background refresh regardless of cache hit so the
        // next load picks up any deploy. Failure here is silent — we
        // already have a cached copy to serve (or are about to fetch).
        const networkPromise = fetch(request).then(async (response) => {
            if (_goodFile(response)) {
                const copy = response.clone();
                // the same file with an older ?v= is of no use to anybody
                if (!hit) await cache.delete(request, { ignoreSearch: true }).catch(() => {});
                void _keep(cache, cacheName, request, copy);
            }
            return response;
        }).catch(() => null);

        // Serve cached immediately if we have it; otherwise wait on the
        // network and fall back to Response.error() if THAT also failed.
        // Important: must await networkPromise here — returning the
        // Promise directly would let respondWith resolve to null when
        // the fetch rejects, which throws TypeError in the browser.
        if (hit) return hit;
        const networkResponse = await networkPromise;
        return networkResponse || (await _fromOfflineFiles(request)) || Response.error();
    } catch (err) {
        return Response.error();
    }
}

/** a file whose name says what's in it: kept once, never asked for again */
async function _keptForGood(request) {
    let cache = null;
    try {
        cache = await caches.open(BUILT_CACHE);
        const hit = await cache.match(request);
        if (hit) return hit;
    } catch (err) {
        cache = null;
    }
    try {
        const response = await fetch(request);
        if (cache && _goodFile(response)) void _keep(cache, BUILT_CACHE, request, response.clone());
        return response;
    } catch (err) {
        return Response.error();
    }
}


// ── pages ──────────────────────────────────────────────────────────────

let _offlineAsked = false;

/** the page for when nobody answers, and what it's drawn with */
async function _keepOfflinePage() {
    _offlineAsked = true;
    try {
        const cache = await caches.open(OFFLINE_CACHE);
        await Promise.all(OFFLINE_FILES.map(async (path) => {
            const response = await fetch(path, { cache: 'no-cache' });
            if (response.ok && !response.redirected) await cache.put(path, response);
        }));
    } catch (err) { /* no server, or no room: the browser's own page then */ }
}

async function _fromOfflineFiles(request) {
    try {
        const cache = await caches.open(OFFLINE_CACHE);
        return (await cache.match(request, { ignoreSearch: true })) || null;
    } catch (err) {
        return null;
    }
}

async function _offlinePage() {
    const kept = await _fromOfflineFiles(OFFLINE_PAGE);
    if (!kept) return null;
    // it shows at any address, so its own files need the whole path
    const html = (await kept.text()).replaceAll('%BASE%', URL_BASE);
    return new Response(html, {
        status: 503,
        headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' },
    });
}

async function _page(event) {
    let answer = null;
    try {
        answer = (await event.preloadResponse) || await fetch(event.request);
    } catch (err) { /* nobody there */ }
    if (answer && !NOBODY_HOME.has(answer.status)) {
        // once per start of this worker, so the kept copy follows updates
        if (!_offlineAsked) event.waitUntil(_keepOfflinePage());
        return answer;
    }
    return (await _offlinePage()) || answer || Response.error();
}
