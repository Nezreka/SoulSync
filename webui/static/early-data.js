/**
 * early data: ask for the page's first api calls while the scripts load.
 *
 * a cold load used to wait for every classic script and the react bundle
 * (DOMContentLoaded), then /api/setup/status, then /api/profiles/current,
 * and only then asked for the page's own data: three round trips plus the
 * download, before the server even started on the slow ones (discover's
 * hero, the library list, the player catalog).
 *
 * this runs inline in <head>, before the stylesheets. it knows the path and
 * the signed-in profile the server rendered (SOULSYNC_BOOT_PROFILE), so it
 * starts a short, fixed list of GETs right away and keeps each response for
 * the first caller that asks for the same url (react query, ky or a plain
 * fetch). one answer, one caller: a second caller goes to the network as
 * before. nothing is sent for a profile the server doesn't know yet, and
 * nothing the gate (profile-api-gate.js) would refuse this profile.
 *
 * this file is inlined by index.html with jinja's include, so it must never
 * contain a jinja expression or statement opener.
 */
(function () {
    'use strict';
    if (typeof window === 'undefined' || !window.fetch || window.SoulSyncEarlyData) return;

    // an answer nobody asked for in this long is dropped: the page went
    // somewhere else, and a later caller should see fresh data
    var TTL_MS = 15000;

    var BOOT = ['/api/setup/status', '/api/profiles/current', '/status'];
    // asked by several callers at boot (the router's root waits on it, the
    // sidebar polls it): every caller in the first seconds gets a copy
    var SHARED = { '/status': 5000 };

    // the first calls of each page, exactly as the page asks for them. keep
    // the list short: these share the browser's six connections with the
    // scripts and stylesheets. tests/perf checks every one is used, and
    // early-data.test.ts that each page still asks for these urls.
    var PAGES = {
        dashboard: function (ctx) {
            if (ctx.params.get('media') === 'video') return [];
            // the listen band, the first data on the page and the slowest
            return ['/api/discover/personalized/popular-picks', '/api/discover/personalized/hidden-gems'];
        },
        discover: function () {
            return ['/api/discover/hero', '/api/discover/similar-artists'];
        },
        library: function (ctx) {
            var urls = ['/api/library/v2/enabled'];
            // a bare visit reopens the list the way it was left (#2107):
            // only the plain first page is known before the page runs
            if (!ctx.search && !hasRememberedIndex(ctx.profile.id)) {
                urls.push('/api/library/v2/artists?sort=name&monitored=all&page=1');
            }
            return urls;
        },
        player: function () {
            var urls = ['/api/player/video-catalog', '/api/player/continue?limit=30'];
            var device = savedPlayerDevice();
            if (device) urls.push('/api/player/home-layout?device=' + encodeURIComponent(device));
            return urls;
        },
        settings: function () {
            return ['/api/settings/config-status'];
        },
    };

    // what the shell itself asks for on every page in its first second:
    // sidebar badges, auth probes, worker status. thirty-odd small GETs went
    // out in waves of six (the browser's limit per host) and the page's own
    // data queued behind them. for an admin they now go as one request,
    // /api/batch (api/early_batch.py), each answer streamed back as it's
    // ready. a member's shell asks for a different set, so it's admins only.
    // the server runs only these paths (SHELL_PATHS there): keep both lists
    // in step (tests/test_early_batch.py checks).
    var SHELL = [
        '/api/auth/plex/available', '/api/auth/oidc/available', '/api/auth/guest/available',
        '/api/auth/proxy', '/api/profiles/me/permissions', '/api/profiles/me/features',
        '/api/weather', '/api/update-check', '/api/help/status', '/api/server-activity',
        '/api/security/oidc-only', '/api/repair/status', '/api/watchlist/count',
        '/api/requests/music/counts', '/api/issues/counts', '/api/library/v2/scopes',
        '/api/library/v2/enabled', '/api/library/v2/import/status',
        '/api/artist_bubbles/hydrate', '/api/search_bubbles/hydrate', '/api/discover_downloads/hydrate',
        '/api/notifications/history?limit=50',
        '/api/video/scan/status', '/api/video/issues/counts', '/api/video/watchlist/counts',
        '/api/video/wishlist/counts', '/api/video/youtube/channels', '/api/video/requests/options',
        '/api/video/overlays/apply/status', '/api/video/collections/sync/status',
        '/api/video/collections/posters/regenerate/status', '/api/video/bulk/status',
    ];

    function hasRememberedIndex(profileId) {
        try {
            var raw = localStorage.getItem('soulsync:library-index:' + (profileId || 0));
            if (!raw) return false;
            var parsed = JSON.parse(raw);
            return !!(parsed && typeof parsed === 'object' && Object.keys(parsed).length);
        } catch (e) {
            // can't tell: don't guess at the list
            return true;
        }
    }

    // the player's per-screen id (routes/player/-lib/device.ts). a first
    // visit has none yet, and the page makes one
    function savedPlayerDevice() {
        try {
            var saved = localStorage.getItem('ss-player-device');
            return saved && /^[A-Za-z0-9_-]{8,64}$/.test(saved) ? saved : '';
        } catch (e) {
            return '';
        }
    }

    // ---- the gate's rules (profile-api-gate.js), for the boot profile ----

    var VIDEO_ADMIN_PREFIXES = [
        '/api/video/overlays', '/api/video/import', '/api/video/collections',
        '/api/video/repair', '/api/video/server-config', '/api/video/jellyfin',
        '/api/video/libraries', '/api/video/organization', '/api/video/downloads/slskd',
        '/api/video/enrichment',
        '/api/video/notifications', '/api/video/backups',
    ];

    function under(path, prefix) {
        return path === prefix || path.indexOf(prefix + '/') === 0;
    }

    function isAdmin(profile) {
        return !!(profile.is_admin || profile.id === 1);
    }

    function pageAllowed(pageId, profile) {
        return isAdmin(profile) || !Array.isArray(profile.allowed_pages)
            || profile.allowed_pages.indexOf(pageId) !== -1;
    }

    // true when profile-api-gate.js would refuse this GET for this profile
    function refused(path, profile, rules) {
        var admin = isAdmin(profile);
        if (under(path, '/api/video')) {
            var s = profile.allowed_sides;
            var sides = admin ? 'both' : (s === 'video' || s === 'both') ? s : 'music';
            if (sides === 'music') return true;
            return !admin && VIDEO_ADMIN_PREFIXES.some(function (p) { return under(path, p); });
        }
        if (!admin && under(path, '/api/settings')) return true;
        if (!admin && Array.isArray(profile.allowed_pages) && rules) {
            var pairs = rules.page_apis || [];
            for (var i = 0; i < pairs.length; i++) {
                if (under(path, pairs[i][0])) return profile.allowed_pages.indexOf(pairs[i][1]) === -1;
            }
        }
        return false;
    }

    // a GET the server answers 401 until a profile is picked (the gate's
    // blockedWithoutProfile, for the few urls asked here)
    function heldWithoutProfile(url, rules) {
        if (!rules) return false;
        var path = url.split('?')[0];
        var data = (rules.data_prefixes || []).some(function (p) { return path.indexOf(p) === 0; });
        return data && (rules.open_get || []).indexOf(path) === -1;
    }

    // the page a path opens, or '' when it can't be known before the app runs
    function pageOf(path, profile) {
        if (path === '/') {
            // routes/index.tsx sends / to the profile's home (init.js
            // getProfileHomePage): their home when they can open it, else
            // the dashboard for an admin. a member's fallback depends on
            // pages they hid, so guess nothing
            var home = profile.home_page ? String(profile.home_page) : '';
            if (home === 'library-v2') home = 'library';
            if (home.indexOf('video-') === 0) return '';
            if (home && pageAllowed(home, profile)) return home;
            return isAdmin(profile) ? 'dashboard' : '';
        }
        var m = /^\/([a-z-]+)\/?$/.exec(path);
        return m && PAGES[m[1]] ? m[1] : '';
    }

    /**
     * the urls to start for this load. pure, for the tests:
     *   path     app path (url base stripped), search: location.search
     *   profile  SOULSYNC_BOOT_PROFILE (null: signed out, locked, nobody picked)
     *   rules    SOULSYNC_PROFILE_GATE
     * returns { each: urls asked one by one, batch: urls asked as one }
     */
    function plan(path, search, profile, rules) {
        var each = planEach(path, search, profile, rules);
        var batch = [];
        // the batch is one request: it must not hold up the boot chain or
        // the page's slow ones, which go on their own
        if (profile && isAdmin(profile) && each.length && path.indexOf('/invite/') !== 0) {
            SHELL.forEach(function (url) {
                if (each.indexOf(url) === -1 && !refused(url.split('?')[0], profile, rules)) batch.push(url);
            });
        }
        return { each: each, batch: batch };
    }

    function planEach(path, search, profile, rules) {
        var params = new URLSearchParams(search || '');
        if (path.indexOf('/invite/') === 0) return [];
        var out = [];
        BOOT.forEach(function (url) {
            // init.js skips the setup check when ?setup=1 forces the wizard
            if (url === '/api/setup/status' && params.get('setup') === '1') return;
            if (profile || !heldWithoutProfile(url, rules)) out.push(url);
        });
        if (!profile) return out;
        // setCurrentProfile's appearance bootstrap (init.js), admins only
        if (isAdmin(profile)) out.push('/api/settings');
        var pageId = pageOf(path, profile);
        if (!pageId || !pageAllowed(pageId, profile)) return out;
        // / redirects to the home page with no query
        var query = path === '/' ? '' : String(search || '').replace(/^\?/, '');
        var page = PAGES[pageId]({ params: params, search: query, profile: profile });
        page.forEach(function (url) {
            if (!refused(url.split('?')[0], profile, rules) && out.indexOf(url) === -1) out.push(url);
        });
        return out;
    }

    // ---- the store ----

    var strip = function (p) { return window.SoulSyncURL ? window.SoulSyncURL.strip(p) : p; };

    // app path + sorted query, so ky's searchParams order doesn't matter
    function keyOf(input) {
        try {
            var text = typeof input === 'string' ? input
                : input instanceof URL ? input.href : (input && input.url) || '';
            var url = new URL(text, location.href);
            if (url.origin !== location.origin) return null;
            url.searchParams.sort();
            var query = url.searchParams.toString();
            return strip(url.pathname) + (query ? '?' + query : '');
        } catch (e) {
            return null;
        }
    }

    // '/api/settings', '/api/library/v2', '/api/player/presence'
    function familyOf(key) {
        if (!key) return '';
        var segs = key.split('?')[0].split('/').filter(Boolean);
        return segs[0] === 'api' ? '/' + segs.slice(0, 3).join('/') : '';
    }

    function methodOf(input, init) {
        return String((init && init.method) || (input && typeof input === 'object' && input.method) || 'GET').toUpperCase();
    }

    var inner = window.fetch;
    var entries = new Map();
    var stats = { started: [], used: [], unused: [] };

    function drop(key, why) {
        if (!entries.has(key)) return;
        entries.delete(key);
        stats.unused.push({ url: key, why: why });
    }

    function take(key) {
        var entry = entries.get(key);
        if (!entry) return null;
        var age = Date.now() - entry.t;
        if (SHARED[key]) {
            if (age > SHARED[key]) {
                entries.delete(key);
                if (!entry.served) stats.unused.push({ url: key, why: 'expired' });
                return null;
            }
            if (!entry.served) stats.used.push(key);
            entry.served = true;
            // the kept response is never read: every caller reads a copy
            return entry.promise.then(function (res) { return res.clone(); });
        }
        entries.delete(key);
        if (age > TTL_MS) {
            stats.unused.push({ url: key, why: 'expired' });
            return null;
        }
        stats.used.push(key);
        return entry.promise;
    }

    window.fetch = function (input, init) {
        var self = this;
        var args = arguments;
        var method = methodOf(input, init);
        if (method !== 'GET') {
            // a write can change what the kept answers say: drop the ones
            // under the same /api/<a>/<b> (a settings save drops /api/settings,
            // a library edit the library list). the player's presence beat and
            // the error reporter don't touch the page's data
            var family = entries.size && method !== 'HEAD' && method !== 'OPTIONS' ? familyOf(keyOf(input)) : '';
            if (family) {
                entries.forEach(function (_, k) {
                    if (k === family || k.indexOf(family + '/') === 0 || k.indexOf(family + '?') === 0) drop(k, 'write');
                });
            }
            return inner.apply(self, args);
        }
        var key = entries.size ? keyOf(input) : null;
        var kept = key ? take(key) : null;
        if (!kept) return inner.apply(self, args);
        var signal = (init && init.signal) || (input && typeof input === 'object' && input.signal) || null;
        var network = function () { return inner.apply(self, args); };
        var served = kept.then(function (res) {
            // a refusal or an error is asked again, the way the page always did
            return res && res.ok ? res : network();
        }, network);
        if (!signal) return served;
        if (signal.aborted) return network();
        return new Promise(function (resolve, reject) {
            var onAbort = function () {
                reject(signal.reason !== undefined ? signal.reason : new DOMException('Aborted', 'AbortError'));
            };
            signal.addEventListener('abort', onAbort, { once: true });
            served.then(function (res) {
                signal.removeEventListener('abort', onAbort);
                resolve(res);
            }, function (err) {
                signal.removeEventListener('abort', onAbort);
                reject(err);
            });
        });
    };

    function start(urls) {
        urls.forEach(function (url) {
            var key = keyOf(url);
            if (!key || entries.has(key)) return;
            var promise = inner.call(window, url, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
            // never an unhandled rejection: a failed one just isn't served
            promise.catch(function () { });
            entries.set(key, { promise: promise, t: Date.now() });
            stats.started.push(key);
        });
        setTimeout(function () {
            entries.forEach(function (entry, k) {
                if (entry.served) entries.delete(k);
                else drop(k, 'expired');
            });
        }, TTL_MS + 1000);
    }

    // one /api/batch request; each url's entry settles when its line lands
    // (or with nothing, and its caller asks for itself, when the stream ends
    // without it)
    function startBatch(urls) {
        var waiting = new Map();
        urls.forEach(function (url) {
            var key = keyOf(url);
            if (!key || entries.has(key) || waiting.has(key)) return;
            var settle;
            var promise = new Promise(function (resolve) { settle = resolve; });
            waiting.set(key, settle);
            entries.set(key, { promise: promise, t: Date.now() });
            stats.started.push(key);
        });
        if (!waiting.size) return;
        var settleRest = function () {
            waiting.forEach(function (settle) { settle(null); });
            waiting.clear();
        };
        var onLine = function (line) {
            if (!line) return;
            var row;
            try { row = JSON.parse(line); } catch (e) { return; }
            var key = keyOf(row.url);
            var settle = key && waiting.get(key);
            if (!settle) return;
            waiting.delete(key);
            settle(responseOf(row));
        };
        var query = Array.from(waiting.keys()).map(function (k) { return 'u=' + encodeURIComponent(k); }).join('&');
        inner.call(window, '/api/batch?' + query, { credentials: 'same-origin' }).then(function (res) {
            if (!res.ok) return settleRest();
            if (!res.body || !res.body.getReader || typeof TextDecoder === 'undefined') {
                return res.text().then(function (text) { text.split('\n').forEach(onLine); settleRest(); });
            }
            var reader = res.body.getReader();
            var decoder = new TextDecoder();
            var buffered = '';
            var pump = function () {
                return reader.read().then(function (chunk) {
                    if (chunk.done) {
                        onLine(buffered + decoder.decode());
                        return settleRest();
                    }
                    buffered += decoder.decode(chunk.value, { stream: true });
                    var lines = buffered.split('\n');
                    buffered = lines.pop();
                    lines.forEach(onLine);
                    return pump();
                });
            };
            return pump();
        }).catch(settleRest);
    }

    function responseOf(row) {
        var status = Number(row && row.status) || 0;
        if (status < 200 || status > 599) return null;
        try {
            var empty = status === 204 || status === 205 || status === 304;
            return new Response(empty ? null : String(row.body || ''), {
                status: status,
                headers: { 'Content-Type': row.type || 'application/json' },
            });
        } catch (e) {
            return null;
        }
    }

    window.SoulSyncEarlyData = { plan: plan, keyOf: keyOf, stats: stats, start: start, startBatch: startBatch };

    try {
        var path = strip(location.pathname);
        var todo = plan(path, location.search, window.SOULSYNC_BOOT_PROFILE || null, window.SOULSYNC_PROFILE_GATE || null);
        start(todo.each);
        startBatch(todo.batch);
    } catch (e) {
        // the page asks for everything itself, as before
    }
})();
