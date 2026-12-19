/*
 * SoulSync — Collection Studio.
 *
 * A full-bleed studio page (Overlay Studio chrome) for SoulSync-managed
 * movie/show collections:
 *   · Gallery — every managed collection with live sync state + quick actions.
 *   · Easy setup — Kometa-style preset packs (Genres/Decades/Franchises/…)
 *     expanded against the user's OWN library with real counts.
 *   · Editor — smart-rule or list/franchise builder with live owned preview,
 *     auto-generated collage posters, and sync controls.
 *
 * ISOLATION: self-contained IIFE under static/video/. Exposes only
 * window.VideoCollectionEditor = { open, close }. Talks to /api/video/collections.
 */
(function () {
    'use strict';

    var API = '/api/video/collections';
    var overlay = null;           // .vce-overlay root (lazily built, on body)
    var fieldCache = {};          // media_type -> {fields, suggestions}
    var presetCache = {};         // media_type -> packs[]
    var ed = null;                // editor state
    var PER_PAGE = 25;            // gallery paginates client-side (a big library shouldn't dump 200 cards at once)
    var gal = { tab: 'all', q: '', collections: null, page: 1,
                sort: _pref('vce:sort', 'smart'), density: _pref('vce:density', 'cozy'),
                selecting: false, selected: {} };
    var view = 'gallery';         // gallery | presets | picker | editor | server

    function _pref(key, fallback) {
        try { return localStorage.getItem(key) || fallback; } catch (e) { return fallback; }
    }
    function _setPref(key, val) {
        try { localStorage.setItem(key, val); } catch (e) { /* private mode */ }
    }

    // ── tiny helpers ─────────────────────────────────────────────────────────
    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }
    function h(tag, cls, html) {
        var e = document.createElement(tag);
        if (cls) e.className = cls;
        if (html != null) e.innerHTML = html;
        return e;
    }
    function api(path, opts) {
        opts = opts || {};
        opts.headers = Object.assign({ 'Content-Type': 'application/json', 'Accept': 'application/json' }, opts.headers || {});
        return fetch(API + path, opts).then(function (r) {
            return r.ok || r.status === 404 ? r.json() : r.json().catch(function () { return { ok: false, error: 'HTTP ' + r.status }; });
        });
    }
    var _t;
    function debounce(fn, ms) {
        return function () { clearTimeout(_t); _t = setTimeout(fn, ms); };
    }
    function memberPosterURL(mediaType, id) {
        return '/api/video/poster/' + (mediaType === 'show' ? 'show' : 'movie') + '/' + id + '?w=140';
    }
    // SoulSync's standard yes/no modal (core.js), promise-based; window.confirm
    // only as a fallback if the shell didn't provide it.
    function ask(opts) {
        if (typeof showConfirmDialog === 'function') return showConfirmDialog(opts);
        return Promise.resolve(window.confirm((opts && (opts.message || opts.title)) || 'Are you sure?'));
    }
    function relTime(sqliteUtc) {
        // collection_sync.synced_at is SQLite datetime('now') = UTC.
        if (!sqliteUtc) return null;
        var d = new Date(String(sqliteUtc).replace(' ', 'T') + 'Z');
        if (isNaN(d)) return null;
        var s = Math.max(0, (Date.now() - d.getTime()) / 1000);
        if (s < 90) return 'just now';
        if (s < 3600) return Math.round(s / 60) + 'm ago';
        if (s < 86400) return Math.round(s / 3600) + 'h ago';
        return Math.round(s / 86400) + 'd ago';
    }
    function mediaWord(mt, cap) {
        var w = mt === 'show' ? 'shows' : 'movies';
        return cap ? w[0].toUpperCase() + w.slice(1) : w;
    }

    // Stroke-based icon set (stroke comes from CSS currentColor).
    var I = {
        brand: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="8" height="8" rx="2"/><rect x="13" y="3" width="8" height="8" rx="2"/><rect x="3" y="13" width="8" height="8" rx="2"/><rect x="13" y="13" width="8" height="8" rx="2"/></svg>',
        plus: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2.2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>',
        spark: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/><path d="M19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9z"/></svg>',
        sync: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-2.6-6.4"/><path d="M21 3v6h-6"/></svg>',
        edit: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 3a2.8 2.8 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5z"/></svg>',
        trash: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/></svg>',
        check: '<svg viewBox="0 0 24 24" fill="none" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6L9 17l-5-5"/></svg>',
        search: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/></svg>',
        image: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="M21 15l-5-5L5 21"/></svg>',
        back: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 18l-6-6 6-6"/></svg>',
        dots: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2.4" stroke-linecap="round"><circle cx="12" cy="5" r="0.6"/><circle cx="12" cy="12" r="0.6"/><circle cx="12" cy="19" r="0.6"/></svg>',
        copy: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>',
        server: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="3" width="20" height="7" rx="2"/><rect x="2" y="14" width="20" height="7" rx="2"/><path d="M6 6.5h.01M6 17.5h.01"/></svg>',
        // preset pack icons
        genres: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M7 7h10M4 12h16M7 17h10"/></svg>',
        decades: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.5 2"/></svg>',
        franchises: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 7l10-4 10 4-10 4z"/><path d="M6 9.2V15l6 2.6L18 15V9.2"/></svg>',
        studios: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 21V8l6-5 6 5v13"/><path d="M20 21V11l-4-3"/><path d="M2 21h20"/></svg>',
        networks: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="7" width="20" height="13" rx="2"/><path d="M8 2l4 5 4-5"/></svg>',
        directors: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="7" cy="16" r="4"/><circle cx="17" cy="16" r="4"/><path d="M11 16h2M3.5 13L9 4l3 2 3-2 5.5 9"/></svg>',
        essentials: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2l2.5 6.5L21 9l-5 4.5L17.5 21 12 17l-5.5 4L8 13.5 3 9l6.5-.5z"/></svg>',
        charts: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M8 21h8M12 17v4M17 4H7v6a5 5 0 0 0 10 0z"/><path d="M17 5h3a1 1 0 0 1 1 1c0 2.5-2 4.5-4 4.5M7 5H4a1 1 0 0 0-1 1c0 2.5 2 4.5 4 4.5"/></svg>',
        seasonal: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="8" width="18" height="4" rx="1"/><path d="M5 12v8a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-8M12 8v13"/><path d="M12 8s-2.5-5-5-3.5S9 8 12 8zM12 8s2.5-5 5-3.5S15 8 12 8z"/></svg>',
        stories: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>',
        universes: '<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3.2"/><ellipse cx="12" cy="12" rx="10" ry="4.4" transform="rotate(-22 12 12)"/><ellipse cx="12" cy="12" rx="10" ry="4.4" transform="rotate(22 12 12)"/></svg>'
    };

    // ── open / close / shell ─────────────────────────────────────────────────
    function ensureOverlay() {
        if (overlay) return overlay;
        overlay = h('div', 'vce-overlay');
        document.body.appendChild(overlay);
        // Delegated once: any click outside the ⋯ cluster closes its menu.
        overlay.addEventListener('click', function (e) {
            if (e.target.closest && e.target.closest('.vce-more')) return;
            var m = overlay.querySelector('[data-menu]');
            if (m && !m.hidden) m.hidden = true;
        });
        return overlay;
    }
    function open(collectionId) {
        ensureOverlay();
        document.body.classList.add('vdh-locked');
        requestAnimationFrame(function () { overlay.classList.add('vce-overlay--on'); });
        if (collectionId != null) loadEditor(collectionId); else showGallery();
    }
    function close() {
        if (!overlay) return;
        overlay.classList.remove('vce-overlay--on');
        document.body.classList.remove('vdh-locked');
        setTimeout(function () { if (overlay) overlay.innerHTML = ''; }, 240);
        ed = null;
        gal.collections = null;
        view = 'gallery';
    }

    // The studio shell: ONE persistent topbar in every view — brand, a section
    // nav (Collections · Easy setup · On server) with an accent underline on
    // the active section, and a right action cluster with real hierarchy
    // (quiet Sync all · overflow menu · primary New collection · close).
    // Drill-in views (editor, pack picker) keep the nav; their back affordance
    // lives in the page as a ← chip.
    function navGuard(fn) {
        return function () {
            if (view === 'editor' && ed && ed.dirty) {
                ask({ title: 'Discard changes?',
                      message: 'This collection has unsaved changes.',
                      confirmText: 'Discard', cancelText: 'Keep editing',
                      destructive: true }).then(function (ok) {
                    if (!ok) return;
                    ed.dirty = false;
                    fn();
                });
                return;
            }
            if (ed) ed.dirty = false;
            fn();
        };
    }

    function shell(navKey) {
        overlay.innerHTML = '';
        var bar = h('div', 'vce-topbar',
            '<div class="vce-brand"><div class="vce-brand-mark">' + I.brand + '</div>' +
            '<div class="vce-brand-name">Collection <span>Studio</span></div></div>' +
            '<nav class="vce-nav" aria-label="Studio sections">' +
                [['gallery', 'Collections', I.brand], ['presets', 'Easy setup', I.spark],
                 ['server', 'On server', I.server]].map(function (n) {
                    return '<button type="button" class="vce-nav-item' + (n[0] === navKey ? ' vce-nav-item--on' : '') +
                        '" data-nav="' + n[0] + '">' + n[2] + esc(n[1]) + '</button>';
                }).join('') +
            '</nav>' +
            '<div class="vce-top-spacer"></div>' +
            '<div class="vce-top-actions">' +
                '<button type="button" class="vce-btn vce-btn--ghost" data-top="sync">' + I.sync + '<span>Sync all</span></button>' +
                '<div class="vce-more">' +
                    '<button type="button" class="vce-kebab" data-top="more" aria-label="More actions" aria-haspopup="true">' + I.dots + '</button>' +
                    '<div class="vce-menu" data-menu hidden>' +
                        '<button type="button" data-top="artwork">' + I.image + 'Refresh artwork</button>' +
                        '<button type="button" data-top="serverart">' + I.server + 'Artwork from server</button>' +
                        '<button type="button" data-top="export">' + I.back.replace('M15 18l-6-6 6-6', 'M12 4v10M8 10l4 4 4-4M4 19h16') + 'Export collections</button>' +
                        '<button type="button" data-top="kometa">' + I.server + 'Review Kometa configuration</button>' +
                        '<button type="button" data-top="import">' + I.back.replace('M15 18l-6-6 6-6', 'M12 14V4M8 8l4-4 4 4M4 19h16') + 'Import collections</button>' +
                    '</div>' +
                '</div>' +
                '<button type="button" class="vce-btn vce-btn--primary" data-top="new">' + I.plus + '<span>New collection</span></button>' +
            '</div>');
        var x = h('button', 'vce-x', '&times;');
        x.type = 'button';
        x.setAttribute('aria-label', 'Close');
        x.addEventListener('click', close);
        bar.appendChild(x);
        overlay.appendChild(bar);

        var routes = { gallery: showGallery, presets: function () { showPresets(); }, server: showServer };
        bar.querySelectorAll('[data-nav]').forEach(function (b) {
            var key = b.getAttribute('data-nav');
            b.addEventListener('click', navGuard(function () {
                if (key !== navKey || view !== navKey) routes[key]();
            }));
        });
        bar.querySelector('[data-top="sync"]').addEventListener('click', function (e) { syncAll(e.currentTarget); });
        bar.querySelector('[data-top="new"]').addEventListener('click', navGuard(function () { newCollection(); }));
        var menu = bar.querySelector('[data-menu]');
        bar.querySelector('[data-top="more"]').addEventListener('click', function (e) {
            e.stopPropagation();
            menu.hidden = !menu.hidden;
        });
        bar.querySelector('[data-top="artwork"]').addEventListener('click', function (e) {
            menu.hidden = true;
            refreshArtwork(e.currentTarget);
        });
        bar.querySelector('[data-top="serverart"]').addEventListener('click', navGuard(function () {
            menu.hidden = true;
            showServerArt();
        }));
        bar.querySelector('[data-top="export"]').addEventListener('click', function () {
            menu.hidden = true;
            exportCollections();
        });
        bar.querySelector('[data-top="kometa"]').addEventListener('click', async function () {
            menu.hidden = true;
            try { await window.openKometaReview(); }
            catch (_) { toast('Could not open the Kometa review. Reload and try again.', true); }
        });
        bar.querySelector('[data-top="import"]').addEventListener('click', function () {
            menu.hidden = true;
            importCollections();
        });

        var scroll = h('div', 'vce-scroll');
        var page = h('div', 'vce-page');
        scroll.appendChild(page);
        overlay.appendChild(scroll);
        return page;
    }

    // In-page back affordance for drill-in views.
    function backChip(label, fn) {
        var b = h('button', 'vce-back', I.back + esc(label));
        b.type = 'button';
        b.addEventListener('click', fn);
        return b;
    }

    // ── gallery ──────────────────────────────────────────────────────────────
    function showGallery() {
        view = 'gallery';
        var page = shell('gallery');
        page.innerHTML = '<div class="vce-loading">Loading…</div>';
        api('', {}).then(function (d) {
            gal.collections = (d && d.collections) || [];
            if (view === 'gallery') renderGallery(page);
        });
    }

    function renderGallery(page) {
        var cols = gal.collections || [];
        page.innerHTML = '';

        if (!cols.length) {
            var hero = h('div', 'vce-hero',
                '<div class="vce-hero-fan" aria-hidden="true"><i></i><i></i><i></i></div>' +
                '<h2>Group your library into collections</h2>' +
                '<p>Build Plex/Jellyfin collections from smart rules or franchises — and start in one click ' +
                'with presets expanded from what you actually own. Franchise collections can even wishlist ' +
                'the entries you\'re missing.</p>');
            var cta = h('button', 'vce-btn vce-btn--primary', I.spark + 'Browse presets');
            cta.type = 'button';
            cta.addEventListener('click', function () { showPresets(); });
            var alt = h('button', 'vce-btn', I.plus + 'Start from scratch');
            alt.type = 'button';
            alt.addEventListener('click', function () { newCollection(); });
            hero.appendChild(cta);
            hero.appendChild(alt);
            page.appendChild(hero);
            return;
        }

        // stats
        var synced = cols.filter(function (c) { return c.synced_at; });
        var items = synced.reduce(function (n, c) { return n + (c.member_count || 0); }, 0);
        var last = synced.map(function (c) { return c.synced_at; }).sort().pop();
        page.appendChild(h('div', 'vce-stats',
            '<div class="vce-stat"><span class="vce-stat-n">' + cols.length + '</span><span class="vce-stat-l">Collections</span></div>' +
            '<div class="vce-stat"><span class="vce-stat-n">' + synced.length + '</span><span class="vce-stat-l">Synced</span></div>' +
            '<div class="vce-stat"><span class="vce-stat-n">' + items + '</span><span class="vce-stat-l">Items grouped</span></div>' +
            '<div class="vce-stat"><span class="vce-stat-n">' + esc(relTime(last) || '—') + '</span><span class="vce-stat-l">Last sync</span></div>'));

        // filters: tabs (with counts) · search · sort · density
        var counts = { all: cols.length, movie: 0, show: 0 };
        cols.forEach(function (c) { counts[(c.media_type || 'movie')]++; });
        var filters = h('div', 'vce-filters');
        var tabs = h('div', 'vce-tabs');
        [['all', 'All'], ['movie', 'Movies'], ['show', 'Shows']].forEach(function (t) {
            var b = h('button', 'vce-tab' + (gal.tab === t[0] ? ' vce-tab--on' : ''),
                esc(t[1]) + '<span class="vce-tab-n">' + counts[t[0]] + '</span>');
            b.type = 'button';
            b.addEventListener('click', function () { gal.tab = t[0]; gal.page = 1; renderGallery(page); });
            tabs.appendChild(b);
        });
        filters.appendChild(tabs);
        var search = h('div', 'vce-search', I.search);
        var si = h('input', 'vce-input');
        si.placeholder = 'Search collections…';
        si.value = gal.q;
        si.addEventListener('input', function () {
            gal.q = si.value;
            gal.page = 1;
            paintCards(grid);
        });
        search.appendChild(si);
        filters.appendChild(search);
        var sortSel = h('select', 'vce-input vce-sort',
            [['smart', 'Pinned & wishlists first'], ['name', 'Name A → Z'],
             ['synced', 'Recently synced'], ['items', 'Most items']].map(function (o) {
                return '<option value="' + o[0] + '"' + (o[0] === gal.sort ? ' selected' : '') + '>' + esc(o[1]) + '</option>';
            }).join(''));
        sortSel.setAttribute('aria-label', 'Sort collections');
        sortSel.addEventListener('change', function () {
            gal.sort = sortSel.value;
            _setPref('vce:sort', gal.sort);
            gal.page = 1;
            paintCards(grid);
        });
        filters.appendChild(sortSel);
        var density = h('button', 'vce-density' + (gal.density === 'compact' ? ' vce-density--on' : ''), I.brand);
        density.type = 'button';
        density.title = 'Toggle compact grid';
        density.setAttribute('aria-label', 'Toggle compact grid');
        density.addEventListener('click', function () {
            gal.density = gal.density === 'compact' ? 'cozy' : 'compact';
            _setPref('vce:density', gal.density);
            density.classList.toggle('vce-density--on', gal.density === 'compact');
            grid.classList.toggle('vce-gallery--compact', gal.density === 'compact');
        });
        filters.appendChild(density);
        var selBtn = h('button', 'vce-btn vce-btn--ghost', gal.selecting ? 'Done' : 'Select');
        selBtn.type = 'button';
        selBtn.addEventListener('click', function () {
            gal.selecting = !gal.selecting;
            gal.selected = {};
            renderGallery(page);
        });
        filters.appendChild(selBtn);
        page.appendChild(filters);

        var grid = h('div', 'vce-gallery' + (gal.density === 'compact' ? ' vce-gallery--compact' : '') +
                          (gal.selecting ? ' vce-gallery--selecting' : ''));
        page.appendChild(grid);
        paintCards(grid);
        if (gal.selecting) page.appendChild(buildSelectFoot(page, grid));
        if (gal.q && !gal.selecting) { si.focus(); si.setSelectionRange(si.value.length, si.value.length); }
    }

    // Bulk-select footer: count · Select all / None · Delete selected.
    function buildSelectFoot(page, grid) {
        var foot = h('div', 'vce-picker-foot');
        var sum = h('span', 'vce-selsum', '');
        foot.appendChild(sum);
        [['All', function (c) { return true; }], ['None', function () { return false; }]]
            .forEach(function (q) {
                var b = h('button', 'vce-link', esc(q[0]));
                b.type = 'button';
                b.addEventListener('click', function () {
                    gal.selected = {};
                    visibleCols().forEach(function (c) { if (q[1](c)) gal.selected[c.id] = true; });
                    paintCards(grid);
                    paintSelectFoot(foot, grid);
                });
                foot.appendChild(b);
            });
        foot.appendChild(h('div', 'vce-foot-spacer'));
        var del = h('button', 'vce-btn vce-btn--danger', I.trash + 'Delete selected');
        del.type = 'button';
        del.addEventListener('click', function () {
            var ids = Object.keys(gal.selected);
            if (!ids.length) return;
            ask({ title: 'Delete ' + ids.length + ' collection' + (ids.length === 1 ? '' : 's') + '?',
                  message: 'Removes the SoulSync definitions. Collections already on your server are left ' +
                           'in place — remove those from the On server view if you want them gone there too.',
                  confirmText: 'Delete', cancelText: 'Cancel', destructive: true }).then(function (ok) {
                if (!ok) return;
                del.disabled = true;
                del.textContent = 'Deleting…';
                // Sequential deletes — the endpoint is per-id and fast.
                var chain = Promise.resolve();
                ids.forEach(function (id) {
                    chain = chain.then(function () { return api('/' + id, { method: 'DELETE' }); });
                });
                chain.then(function () {
                    toast('Deleted ' + ids.length + ' collection' + (ids.length === 1 ? '' : 's'));
                    gal.selecting = false;
                    gal.selected = {};
                    showGallery();
                }).catch(function () {
                    toast('Some deletes failed', true);
                    showGallery();
                });
            });
        });
        foot.appendChild(del);
        paintSelectFoot(foot, grid);
        return foot;
    }

    function paintSelectFoot(foot, grid) {
        var n = Object.keys(gal.selected).length;
        var sum = foot.querySelector('.vce-selsum');
        if (sum) sum.textContent = n ? (n + ' selected') : 'Select collections to act on';
        var del = foot.querySelector('.vce-btn--danger');
        if (del) del.disabled = !n;
    }

    function visibleCols() {
        var q = (gal.q || '').trim().toLowerCase();
        return (gal.collections || []).filter(function (c) {
            if (gal.tab !== 'all' && (c.media_type || 'movie') !== gal.tab) return false;
            if (q && (c.name || '').toLowerCase().indexOf(q) < 0) return false;
            return true;
        });
    }

    // Sort for the gallery. 'smart' = pinned first, then wishlist-feeding, then
    // the API's recently-edited order (JS sort is stable, so ties keep recency).
    function sortCols(list) {
        var arr = list.slice();
        if (gal.sort === 'name') {
            arr.sort(function (a, b) { return (a.name || '').localeCompare(b.name || ''); });
        } else if (gal.sort === 'synced') {
            arr.sort(function (a, b) { return (b.synced_at || '').localeCompare(a.synced_at || ''); });
        } else if (gal.sort === 'items') {
            arr.sort(function (a, b) { return (b.member_count || 0) - (a.member_count || 0); });
        } else {
            arr.sort(function (a, b) {
                var wa = (a.pinned ? 2 : 0) + (a.wishlist_missing ? 1 : 0);
                var wb = (b.pinned ? 2 : 0) + (b.wishlist_missing ? 1 : 0);
                return wb - wa;
            });
        }
        return arr;
    }

    function paintCards(grid) {
        var all = sortCols(visibleCols());
        var pages = Math.max(1, Math.ceil(all.length / PER_PAGE));
        if (gal.page > pages) gal.page = pages;
        if (gal.page < 1) gal.page = 1;
        var cols = all.slice((gal.page - 1) * PER_PAGE, gal.page * PER_PAGE);
        grid.innerHTML = '';

        // The "New collection" card leads the FIRST page only (so it isn't re-shown every page).
        if (!gal.selecting && gal.page === 1) {
            var add = h('button', 'vce-card vce-card--new', I.plus + '<span>New collection</span>');
            add.type = 'button';
            add.addEventListener('click', function () { newCollection(); });
            grid.appendChild(add);
        }

        cols.forEach(function (c) { grid.appendChild(card(c)); });
        renderPager(grid, all.length, pages);
    }

    // Client-side pager under the grid — a big library shouldn't render every card at once.
    // Prev/Next re-slice + repaint instantly; hidden when everything fits one page.
    function renderPager(grid, total, pages) {
        var host = grid.parentNode; if (!host) return;
        var pager = host.querySelector('.vce-pager');
        if (pages <= 1) { if (pager) pager.parentNode.removeChild(pager); return; }
        if (!pager) { pager = h('div', 'vce-pager'); host.insertBefore(pager, grid.nextSibling); }
        var start = (gal.page - 1) * PER_PAGE + 1, end = Math.min(total, gal.page * PER_PAGE);
        pager.innerHTML = '';
        function nav(label, delta, disabled) {
            var b = h('button', 'vce-btn vce-btn--ghost', label);
            b.type = 'button';
            b.disabled = disabled;
            b.addEventListener('click', function () {
                gal.page += delta; paintCards(grid);
                try { grid.scrollIntoView({ block: 'start', behavior: 'smooth' }); } catch (e) { /* ignore */ }
            });
            return b;
        }
        pager.appendChild(nav('← Prev', -1, gal.page <= 1));
        pager.appendChild(h('span', 'vce-pager-info', start + '–' + end + ' of ' + total));
        pager.appendChild(nav('Next →', 1, gal.page >= pages));
    }

    function card(c) {
        var el = h('div', 'vce-card');
        var mono = esc((c.name || '?').slice(0, 2));
        // the art source decides what shows (#2792): an adopted collection's own
        // server poster, SoulSync's collage, or a hand-set url
        var art = c.display_poster !== undefined ? c.display_poster : c.poster_url;
        var thumbStyle = art ? ' style="background-image:url(\'' + esc(art) + '\')"' : '';
        var count = (c.member_count == null) ? null : (c.member_count + ' item' + (c.member_count === 1 ? '' : 's'));
        var syncLine = c.synced_at
            ? '<span class="vce-dot vce-dot--ok"></span>Synced ' + esc(relTime(c.synced_at) || '')
            : '<span class="vce-dot"></span>Never synced';
        if (!c.enabled) syncLine = '<span class="vce-dot vce-dot--warn"></span>Paused';
        // Poster-forward: the art is a zoomable layer under a scrim; name/meta/state
        // sit ON the art like a shelf label, and actions slide up over them on hover.
        if (gal.selecting && gal.selected[c.id]) el.classList.add('vce-card--picked');
        el.innerHTML =
            '<div class="vce-card-thumb">' +
                '<div class="vce-card-art"' + thumbStyle + '></div>' +
                (art ? '' : '<div class="vce-card-mono">' + mono + '</div>') +
                '<div class="vce-card-scrim"></div>' +
                (gal.selecting ? '<span class="vce-card-pick">' + I.check + '</span>' : '') +
                '<div class="vce-card-badges">' +
                    '<span class="vce-chip">' + (c.kind === 'list' ? 'List' : 'Smart') + '</span>' +
                    (c.pinned ? '<span class="vce-chip">Pinned</span>' : '') +
                    (c.home ? '<span class="vce-chip">On home</span>' : '') +
                    (c.guide ? '<span class="vce-chip">Channel</span>' : '') +
                    (c.wishlist_missing ? '<span class="vce-chip vce-chip--warn">' + (c.media_type === 'show' ? 'Watchlists' : 'Wishlists') + '</span>' : '') +
                    (c.in_season === true ? '<span class="vce-chip vce-chip--ok">In season</span>' : '') +
                    (c.in_season === false ? '<span class="vce-chip vce-chip--warn">Off season</span>' : '') +
                '</div>' +
                '<button type="button" class="vce-toggle' + (c.enabled ? ' vce-toggle--on' : '') + '" data-act="toggle" ' +
                    'title="' + (c.enabled ? 'In daily sync — click to pause' : 'Paused — click to include in daily sync') + '"></button>' +
                '<div class="vce-card-body">' +
                    '<div class="vce-card-name">' + esc(c.name) + '</div>' +
                    '<div class="vce-card-meta">' + mediaWord(c.media_type, true) + (count ? ' · ' + esc(count) : '') +
                        '<span class="vce-card-sync">' + syncLine + '</span></div>' +
                '</div>' +
                '<div class="vce-card-acts">' +
                    '<button type="button" class="vce-mini" data-act="edit">' + I.edit + 'Edit</button>' +
                    '<button type="button" class="vce-mini" data-act="sync">' + I.sync + 'Sync</button>' +
                    '<button type="button" class="vce-mini vce-mini--danger" data-act="del" aria-label="Delete">' + I.trash + '</button>' +
                '</div>' +
            '</div>';
        el.addEventListener('click', function () {
            if (gal.selecting) {
                if (gal.selected[c.id]) delete gal.selected[c.id]; else gal.selected[c.id] = true;
                el.classList.toggle('vce-card--picked', !!gal.selected[c.id]);
                var foot = overlay.querySelector('.vce-page > .vce-picker-foot');
                if (foot) paintSelectFoot(foot, el.parentNode);
                return;
            }
            loadEditor(c.id);
        });
        el.querySelector('[data-act="edit"]').addEventListener('click', function (e) {
            e.stopPropagation(); loadEditor(c.id);
        });
        el.querySelector('[data-act="sync"]').addEventListener('click', function (e) {
            e.stopPropagation(); syncOne(c.id, e.currentTarget, function () { refreshGallery(); });
        });
        el.querySelector('[data-act="del"]').addEventListener('click', function (e) {
            e.stopPropagation(); delCollection(c.id, c.name);
        });
        el.querySelector('[data-act="toggle"]').addEventListener('click', function (e) {
            e.stopPropagation();
            var to = !c.enabled;
            api('/' + c.id, { method: 'PUT', body: JSON.stringify({ enabled: to }) }).then(function (d) {
                if (d && d.ok !== false) { c.enabled = to; refreshGallery(); }
                else toast((d && d.error) || 'Update failed', true);
            });
        });
        return el;
    }

    function refreshGallery() {
        if (view !== 'gallery') return;
        api('', {}).then(function (d) {
            if (view !== 'gallery') return;
            gal.collections = (d && d.collections) || [];
            var page = overlay.querySelector('.vce-page');
            if (page) renderGallery(page);
        });
    }

    // Re-render every generated poster with the current art pipeline (real
    // franchise/studio/director art where it exists). Hand-set URLs untouched.
    function refreshArtwork(btn) {
        ask({ title: 'Refresh all artwork?',
              message: 'Re-renders every generated poster with the latest treatment — real ' +
                       'franchise art, studio logos, director portraits. Poster URLs you set ' +
                       'yourself are left alone.',
              confirmText: 'Refresh artwork', cancelText: 'Cancel' }).then(function (ok) {
            if (!ok) return;
            if (btn) btn.disabled = true;
            api('/posters/regenerate', { method: 'POST' }).then(function (d) {
                if (d && d.ok) {
                    toast('Refreshing artwork for ' + d.total + ' collection' + (d.total === 1 ? '' : 's') + ' — progress in the bell');
                    watchArtwork();
                } else if (d && /already running/i.test(d.error || '')) {
                    toast('An artwork refresh is already running — following it');
                    watchArtwork();
                } else { toast((d && d.error) || 'Refresh failed', true); }
            }).catch(function () { toast('Refresh failed', true); })
              .finally(function () { if (btn) btn.disabled = false; });
        });
    }

    // Follow a running artwork refresh (socket-first, polling fallback); repaint
    // the gallery midway and at the end so new art appears as it lands.
    function watchArtwork() {
        var stopped = false;
        var sockFn = null;
        var hasSocket = (typeof socket !== 'undefined' && socket && socket.on);
        var lastPaint = 0;

        function stop() {
            if (stopped) return;
            stopped = true;
            if (sockFn && socket.off) socket.off('collections:artwork', sockFn);
            clearInterval(timer);
        }
        function paint(s) {
            if (stopped || !s) return;
            var now = Date.now();
            if (s.running && now - lastPaint > 8000) {   // progressive art pickup
                lastPaint = now;
                refreshGallery();
            }
            if (!s.running && s.phase !== 'starting' && s.phase !== 'idle') {
                stop();
                if (s.phase === 'error') toast(s.error || 'Artwork refresh failed', true);
                else toast('Artwork refreshed — ' + (s.rendered || 0) + ' rendered' +
                           (s.failed ? ' · ' + s.failed + ' failed' : ''), !!s.failed);
                refreshGallery();
            }
        }
        if (hasSocket) {
            sockFn = function (d) { paint(d); };
            socket.on('collections:artwork', sockFn);
        }
        var timer = setInterval(function () {
            api('/posters/regenerate/status', {}).then(paint);
        }, hasSocket ? 6000 : 2000);
    }

    // ── artwork from the server (#2791) ─────────────────────────────────────
    // One way: reads each linked collection's current poster from the media
    // server into SoulSync. Preview first (one listing, no downloads), then a
    // background job with live progress. Nothing is written to the server.
    var ART_SOURCE_LABEL = { follow: 'Follow server', auto: 'Automatic', generated: 'Generated', custom: 'Custom' };
    var ART_OUTCOME = { update: 'Will update', unchanged: 'Unchanged', skip: 'Skipped', fail: 'Failed',
                        updated: 'Updated', skipped: 'Skipped', failed: 'Failed' };

    function showServerArt(opts) {
        view = 'serverart';
        var page = shell('gallery');
        var picked = Object.keys(gal.selected || {}).map(Number);
        var st = Object.assign({ scope: picked.length ? 'selected' : 'all', ids: picked,
                                 filter: 'all', media_type: '', include_custom: false }, opts || {});
        page.appendChild(backChip('Collections', function () { showGallery(); }));
        page.appendChild(h('div', 'vce-preshead', '<h2>Artwork from server</h2>'));
        page.appendChild(h('p', 'vce-servnote',
            'Reads the current poster of each collection linked to your media server, custom and Kometa ' +
            'art included. One way: nothing is written to the server, and members and rules are never touched. ' +
            'Posters you set by hand are left alone unless you include them. A run with unchanged posters changes nothing.'));

        var opt = h('div', 'vce-panel vce-srvart-opts');
        function seg(name, cur, items) {
            return '<div class="vce-tabs" data-seg="' + name + '">' + items.map(function (it) {
                return '<button type="button" class="vce-tab' + (it[0] === cur ? ' vce-tab--on' : '') +
                       '" data-v="' + esc(it[0]) + '"' + (it[2] ? ' disabled' : '') + '>' + esc(it[1]) + '</button>';
            }).join('') + '</div>';
        }
        opt.innerHTML =
            '<p class="vce-panel-t">What to refresh</p>' +
            '<div class="vce-srvart-row"><label class="vce-flabel">Collections</label>' +
                seg('scope', st.scope, [['all', 'All'], ['selected', 'Selected (' + st.ids.length + ')', !st.ids.length]]) + '</div>' +
            '<div class="vce-srvart-row"><label class="vce-flabel">Kind</label>' +
                seg('media_type', st.media_type, [['', 'Movies and shows'], ['movie', 'Movies'], ['show', 'Shows']]) + '</div>' +
            '<div class="vce-srvart-row"><label class="vce-flabel">Only</label>' +
                seg('filter', st.filter, [['all', 'Any artwork'], ['missing', 'Missing artwork'], ['generated', 'Generated collages']]) + '</div>' +
            '<label class="vce-check"><input type="checkbox" data-incl' + (st.include_custom ? ' checked' : '') +
                '> Also replace posters set by hand (they switch to Follow server)</label>' +
            '<p class="vce-panel-t" style="margin-top:14px">Adopted collections show</p>' +
            '<select class="vce-input vce-srvart-default" data-default aria-label="Default artwork for adopted collections">' +
                '<option value="follow">Follow server: the poster the server shows</option>' +
                '<option value="auto">Automatic: a server poster, else a SoulSync collage</option>' +
                '<option value="generated">Generated: the SoulSync collage</option>' +
            '</select>' +
            '<p class="vce-note">The default for adopted collections without their own choice (set one per collection in its editor). Display only: it never uploads anything to the server.</p>';
        page.appendChild(opt);

        var host = h('div', 'vce-srvart-out');
        page.appendChild(host);
        var foot = h('div', 'vce-picker-foot');
        var sum = h('span', 'vce-selsum', 'Preview first: nothing changes until you run it.');
        foot.appendChild(sum);
        foot.appendChild(h('div', 'vce-foot-spacer'));
        var prevBtn = h('button', 'vce-btn', I.search + 'Preview');
        prevBtn.type = 'button';
        var runBtn = h('button', 'vce-btn vce-btn--primary', I.image + 'Refresh artwork');
        runBtn.type = 'button';
        runBtn.disabled = true;
        foot.appendChild(prevBtn);
        foot.appendChild(runBtn);
        page.appendChild(foot);

        var defSel = opt.querySelector('[data-default]');
        api('/artwork/default', {}).then(function (d) { if (d && d.default) defSel.value = d.default; });
        defSel.addEventListener('change', function () {
            api('/artwork/default', { method: 'PUT', body: JSON.stringify({ default: defSel.value }) }).then(function (d) {
                if (d && d.ok) toast('Adopted collections now default to ' + ART_SOURCE_LABEL[defSel.value]);
                else toast((d && d.error) || 'Could not save the default', true);
            });
        });

        opt.querySelectorAll('[data-seg]').forEach(function (g) {
            var name = g.getAttribute('data-seg');
            g.addEventListener('click', function (e) {
                var b = e.target.closest('button[data-v]');
                if (!b || b.disabled) return;
                st[name] = b.getAttribute('data-v');
                g.querySelectorAll('button').forEach(function (x) { x.classList.toggle('vce-tab--on', x === b); });
                stale();
            });
        });
        opt.querySelector('[data-incl]').addEventListener('change', function (e) {
            st.include_custom = e.target.checked;
            stale();
        });
        function stale() {
            runBtn.disabled = true;
            host.innerHTML = '';
            sum.textContent = 'Preview first: nothing changes until you run it.';
        }
        function body(ids) {
            return JSON.stringify({ ids: ids || (st.scope === 'selected' ? st.ids : null), filter: st.filter,
                                    media_type: st.media_type || null, include_custom: st.include_custom });
        }

        function paintItems(items, key) {
            host.innerHTML = '';
            var groups = {};
            items.forEach(function (it) { (groups[it[key]] = groups[it[key]] || []).push(it); });
            var order = key === 'action' ? ['update', 'fail', 'skip', 'unchanged'] : ['updated', 'failed', 'skipped', 'unchanged'];
            var stats = h('div', 'vce-stats');
            stats.innerHTML = order.map(function (k) {
                return '<div class="vce-stat"><span class="vce-stat-n">' + ((groups[k] || []).length) +
                       '</span><span class="vce-stat-l">' + esc(ART_OUTCOME[k]) + '</span></div>';
            }).join('');
            host.appendChild(stats);
            order.forEach(function (k) {
                var list = groups[k] || [];
                if (!list.length || k === 'unchanged') return;
                host.appendChild(h('p', 'vce-panel-t vce-srvart-head', esc(ART_OUTCOME[k]) + ' · ' + list.length));
                var rows = h('div', 'vce-entries vce-entries--rows');
                list.slice(0, 200).forEach(function (it) {
                    var tone = (k === 'fail' || k === 'failed') ? ' vce-tag--warn' : ((k === 'update' || k === 'updated') ? ' vce-tag--ok' : '');
                    rows.appendChild(h('div', 'vce-entry',
                        '<span class="vce-entry-name">' + esc(it.name || ('#' + it.id)) + '</span>' +
                        '<span class="vce-tag">' + esc(mediaWord(it.media_type, true)) + '</span>' +
                        (it.reason ? '<span class="vce-tag' + tone + '">' + esc(it.reason) + '</span>' : '')));
                });
                if (list.length > 200) rows.appendChild(h('p', 'vce-note', 'and ' + (list.length - 200) + ' more'));
                host.appendChild(rows);
            });
        }

        prevBtn.addEventListener('click', function () {
            prevBtn.disabled = true;
            host.innerHTML = '<div class="vce-loading">Reading the server…</div>';
            api('/artwork/server/preview', { method: 'POST', body: body() }).then(function (d) {
                if (!d || d.ok === false) {
                    host.innerHTML = '<div class="vce-loading">' + esc((d && d.error) || 'Could not reach the server') + '</div>';
                    return;
                }
                paintItems(d.items || [], 'action');
                var n = (d.counts && d.counts.update) || 0;
                sum.textContent = n ? (n + ' poster' + (n === 1 ? '' : 's') + ' to refresh from ' + (d.server || 'the server'))
                                    : 'Nothing to refresh: every poster is current.';
                runBtn.disabled = !n;
            }).catch(function () { host.innerHTML = '<div class="vce-loading">Preview failed</div>'; })
              .finally(function () { prevBtn.disabled = false; });
        });

        function start(ids) {
            api('/artwork/server/refresh', { method: 'POST', body: body(ids) }).then(function (d) {
                if (d && d.ok) watchServerArt(foot, host, sum, paintItems, start);
                else if (d && /already running/i.test(d.error || '')) {
                    toast('A server artwork refresh is already running, following it');
                    watchServerArt(foot, host, sum, paintItems, start);
                } else toast((d && d.error) || 'Refresh failed', true);
            }).catch(function () { toast('Refresh failed', true); });
        }
        runBtn.addEventListener('click', function () {
            ask({ title: 'Refresh artwork from the server?',
                  message: 'SoulSync downloads the posters that changed and shows them on the cards. ' +
                           'Nothing is written to the server, and members and rules stay as they are. ' +
                           'If a download fails, the current artwork is kept.',
                  confirmText: 'Refresh artwork', cancelText: 'Cancel' }).then(function (ok) {
                if (!ok) return;
                runBtn.disabled = prevBtn.disabled = true;
                start(null);
            });
        });

        // re-opened while one runs: follow it
        api('/artwork/server/status', {}).then(function (s) {
            if (s && s.running && foot.isConnected) watchServerArt(foot, host, sum, paintItems, start);
        });
    }

    // Follow the refresh job: socket 'collections:server-art' (~1/s) with status
    // polling as the fallback. At the end, list every item with its reason and
    // offer a retry of the failed ones.
    function watchServerArt(foot, host, sum, paintItems, start) {
        var btns = foot.querySelectorAll('button');
        btns.forEach(function (b) { b.disabled = true; });
        var prog = h('div', 'vce-prog', '<div class="vce-prog-fill"></div>');
        foot.insertBefore(prog, foot.firstChild);
        var fill = prog.firstChild;
        var stopped = false, sockFn = null;
        var hasSocket = (typeof socket !== 'undefined' && socket && socket.on);
        function stop() {
            if (stopped) return;
            stopped = true;
            if (sockFn && socket.off) socket.off('collections:server-art', sockFn);
            clearInterval(timer);
        }
        function finish() {
            api('/artwork/server/status?results=1', {}).then(function (s) {
                if (prog.parentNode) prog.parentNode.removeChild(prog);
                btns.forEach(function (b) { b.disabled = false; });
                var res = (s && s.results) || [];
                paintItems(res, 'outcome');
                var failed = res.filter(function (r) { return r.outcome === 'failed'; });
                sum.textContent = (s.updated || 0) + ' updated · ' + (s.unchanged || 0) + ' unchanged · ' +
                    (s.skipped || 0) + ' skipped' + (failed.length ? ' · ' + failed.length + ' failed' : '');
                foot.querySelectorAll('[data-retry]').forEach(function (b) { b.parentNode.removeChild(b); });
                if (failed.length) {
                    var retry = h('button', 'vce-btn', I.sync + 'Retry failed');
                    retry.type = 'button';
                    retry.setAttribute('data-retry', '');
                    retry.addEventListener('click', function () {
                        retry.parentNode.removeChild(retry);
                        start(failed.map(function (r) { return r.id; }));
                    });
                    foot.appendChild(retry);
                }
                // the run button needs a fresh preview
                var run = foot.querySelector('.vce-btn--primary');
                if (run) run.disabled = true;
                toast('Server artwork refreshed: ' + (s.updated || 0) + ' updated' +
                      (failed.length ? ' · ' + failed.length + ' failed' : ''), !!failed.length);
            });
        }
        function paint(s) {
            if (stopped || !s) return;
            if (!foot.isConnected) { stop(); return; }
            var pct = s.total ? Math.round(100 * (s.done || 0) / s.total) : 0;
            fill.style.width = pct + '%';
            sum.textContent = (s.phase === 'planning' ? 'Reading the server…' :
                'Refreshing… ' + (s.done || 0) + ' / ' + (s.total || 0)) +
                (s.failed ? ' · ' + s.failed + ' failed' : '');
            if (!s.running && s.phase !== 'starting') {
                stop();
                if (s.phase === 'error') { toast(s.error || 'Refresh failed', true); btns.forEach(function (b) { b.disabled = false; }); return; }
                finish();
            }
        }
        if (hasSocket) {
            sockFn = function (d) { paint(d); };
            socket.on('collections:server-art', sockFn);
        }
        var timer = setInterval(function () { api('/artwork/server/status', {}).then(paint); }, hasSocket ? 5000 : 1500);
        api('/artwork/server/status', {}).then(paint);
    }

    // Share configs like Kometa's community YAMLs — minus the YAML.
    function exportCollections() {
        api('/export', {}).then(function (d) {
            if (!d || !d.collections) { toast('Export failed', true); return; }
            var blob = new Blob([JSON.stringify(d, null, 2)], { type: 'application/json' });
            var a = document.createElement('a');
            a.href = URL.createObjectURL(blob);
            a.download = 'soulsync-collections.json';
            a.click();
            setTimeout(function () { URL.revokeObjectURL(a.href); }, 5000);
            toast('Exported ' + d.collections.length + ' collection' + (d.collections.length === 1 ? '' : 's'));
        }).catch(function () { toast('Export failed', true); });
    }

    function importCollections() {
        var inp = document.createElement('input');
        inp.type = 'file';
        inp.accept = '.json,application/json';
        inp.addEventListener('change', function () {
            var f = inp.files && inp.files[0];
            if (!f) return;
            var reader = new FileReader();
            reader.onload = function () {
                var data;
                try { data = JSON.parse(reader.result); } catch (e) { toast('That file isn\'t valid JSON', true); return; }
                var rows = (data && data.collections) || (Array.isArray(data) ? data : null);
                if (!rows || !rows.length) { toast('No collections found in that file', true); return; }
                api('/import', { method: 'POST', body: JSON.stringify({ collections: rows }) }).then(function (r) {
                    if (r && r.ok) {
                        var bits = [(r.imported || []).length + ' imported'];
                        if (r.skipped && r.skipped.length) bits.push(r.skipped.length + ' already existed');
                        toast(bits.join(' · '));
                        if (view === 'gallery') showGallery();
                    } else { toast((r && r.error) || 'Import failed', true); }
                }).catch(function () { toast('Import failed', true); });
            };
            reader.readAsText(f);
        });
        inp.click();
    }

    // Sync-all runs as a background job on the server; follow it live over the
    // 'collections:sync' socket event (the bell shows it too), poll as fallback.
    function syncAll(btn) {
        if (btn) btn.disabled = true;
        api('/sync', { method: 'POST' }).then(function (d) {
            if ((d && d.ok) || /already running/i.test((d && d.error) || '')) {
                if (d && !d.ok) toast('A sync is already running — following it');
                watchSyncAll(btn);
            } else {
                toast((d && d.error) || 'Sync failed', true);
                if (btn) { btn.disabled = false; btn.innerHTML = I.sync + '<span>Sync all</span>'; }
            }
        }).catch(function () {
            toast('Sync failed', true);
            if (btn) { btn.disabled = false; btn.innerHTML = I.sync + '<span>Sync all</span>'; }
        });
    }

    function watchSyncAll(btn) {
        var stopped = false;
        var sockFn = null;
        var hasSocket = (typeof socket !== 'undefined' && socket && socket.on);

        function restore() {
            if (btn && btn.isConnected) { btn.disabled = false; btn.innerHTML = I.sync + '<span>Sync all</span>'; }
        }
        function stop() {
            if (stopped) return;
            stopped = true;
            if (sockFn && socket.off) socket.off('collections:sync', sockFn);
            clearInterval(timer);
        }
        function paint(s) {
            if (stopped || !s) return;
            if (btn && !btn.isConnected) { stop(); return; }   // left the gallery
            if (btn && (s.running || s.phase === 'starting')) {
                btn.textContent = 'Syncing… ' + (s.done || 0) + '/' + (s.total || '…');
            }
            if (!s.running && s.phase !== 'starting' && s.phase !== 'idle') {
                stop();
                if (s.phase === 'error') toast(s.error || 'Sync failed', true);
                else {
                    var bits = [(s.synced || 0) + '/' + (s.total || 0) + ' synced'];
                    if (s.added) bits.push('+' + s.added);
                    if (s.removed) bits.push('−' + s.removed);
                    if (s.wishlisted) bits.push(s.wishlisted + ' wishlisted');
                    if (s.failed) bits.push(s.failed + ' failed');
                    toast('Sync complete — ' + bits.join(' · '), !!s.failed);
                }
                restore();
                refreshGallery();
            }
        }
        if (hasSocket) {
            sockFn = function (d) { paint(d); };
            socket.on('collections:sync', sockFn);
        }
        var timer = setInterval(function () {
            api('/sync/status', {}).then(paint);
        }, hasSocket ? 5000 : 1500);
        api('/sync/status', {}).then(paint);
    }

    // ── preset browser (Easy setup) ──────────────────────────────────────────
    var presetMedia = 'movie';

    function showPresets(mediaType) {
        view = 'presets';
        if (mediaType) presetMedia = mediaType;
        var page = shell('presets');

        var head = h('div', 'vce-preshead', '<h2>Easy setup</h2>');
        var tabs = h('div', 'vce-tabs');
        [['movie', 'Movies'], ['show', 'Shows']].forEach(function (t) {
            var b = h('button', 'vce-tab' + (presetMedia === t[0] ? ' vce-tab--on' : ''), esc(t[1]));
            b.type = 'button';
            b.addEventListener('click', function () { showPresets(t[0]); });
            tabs.appendChild(b);
        });
        head.appendChild(tabs);
        // Refresh studio/network data from TMDB — the media-server scan only stores ONE company
        // per title, so studio/network packs undercount until we re-pull the full list from TMDB.
        var refreshBtn = h('button', 'vce-btn vce-btn--ghost', (I.spark || '') + 'Refresh studio data');
        refreshBtn.type = 'button';
        refreshBtn.title = 'Re-pull full metadata from TMDB so studio & network collections capture EVERY company, not just the first. Runs in the background.';
        refreshBtn.addEventListener('click', function () {
            ask({ title: 'Refresh studio & network data from TMDB?',
                  message: 'Your server only stores one studio/network per title, so those collections undercount. This re-pulls the full company list from TMDB for every matched movie & show, in the background (watch the TMDB worker under Enrichment). Rebuild your collections once it finishes. On a big library it can take a while.',
                  confirmText: 'Refresh from TMDB' }).then(function (ok) {
                if (!ok) return;
                refreshBtn.disabled = true;
                fetch('/api/video/enrichment/resync-details', {
                    method: 'POST', headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
                    body: JSON.stringify({ kind: 'all' })
                }).then(function (r) { return r.json(); }).then(function (d) {
                    refreshBtn.disabled = false;
                    if (d && d.success) toast((d.queued || 0) + ' titles queued — refreshing from TMDB in the background');
                    else toast((d && d.error) || 'Could not start the refresh', true);
                }).catch(function () { refreshBtn.disabled = false; toast('Could not start the refresh', true); });
            });
        });
        head.appendChild(refreshBtn);
        page.appendChild(head);
        page.appendChild(h('p', 'vce-pressub',
            'Ready-made collection packs, built from what you actually own — pick a pack, tick what you want, done.'));

        var hostEl = h('div');
        page.appendChild(hostEl);

        var mt = presetMedia;
        // Instant first paint: the pack cards appear immediately with shimmering
        // counts while the library expansion runs (seconds on a big library).
        if (!presetCache[mt]) {
            hostEl.innerHTML = '<div class="vce-loading">Reading your library…</div>';
            api('/presets/catalog?media_type=' + mt, {}).then(function (d) {
                if (view !== 'presets' || presetMedia !== mt || presetCache[mt]) return;
                hostEl.innerHTML = '';
                var grid = h('div', 'vce-packs');
                ((d && d.packs) || []).forEach(function (p) {
                    grid.appendChild(h('div', 'vce-pack vce-pack--loading',
                        '<div class="vce-pack-icon">' + (I[p.icon] || I.spark) + '</div>' +
                        '<div class="vce-pack-title">' + esc(p.title) + '</div>' +
                        '<div class="vce-pack-blurb">' + esc(p.blurb) + '</div>' +
                        '<div class="vce-pack-count"><span class="vce-shimmer"></span></div>'));
                });
                hostEl.appendChild(grid);
            });
        }
        loadPresets(mt).then(function (packs) {
            if (view !== 'presets' || presetMedia !== mt) return;   // stale response
            hostEl.innerHTML = '';
            var grid = h('div', 'vce-packs');
            packs.forEach(function (p) {
                var b = h('button', 'vce-pack',
                    '<div class="vce-pack-icon">' + (I[p.icon] || I.spark) + '</div>' +
                    '<div class="vce-pack-title">' + esc(p.title) + '</div>' +
                    '<div class="vce-pack-blurb">' + esc(p.blurb) + '</div>' +
                    '<div class="vce-pack-count">' + (p.available
                        ? p.available + ' collection' + (p.available === 1 ? '' : 's') + ' · ' + p.item_total + ' items'
                        : 'Nothing to build yet') + '</div>');
                b.type = 'button';
                b.disabled = !p.available;
                if (p.available) b.addEventListener('click', function () { showPicker(p); });
                grid.appendChild(b);
            });
            hostEl.appendChild(grid);
        });
    }

    function loadPresets(mt) {
        if (presetCache[mt]) return Promise.resolve(presetCache[mt]);
        return api('/presets?media_type=' + mt, {}).then(function (d) {
            presetCache[mt] = (d && d.packs) || [];
            return presetCache[mt];
        });
    }

    function showPicker(pack) {
        view = 'picker';
        var page = shell('presets');
        page.appendChild(backChip('All packs', function () { showPresets(); }));

        var picked = {};
        pack.entries.forEach(function (e) { if (e.suggested && !e.exists) picked[e.key] = true; });

        var top = h('div', 'vce-picker-top',
            '<h2>' + esc(pack.title) + ' — ' + mediaWord(pack.media_type) + '</h2>' +
            '<span class="vce-selsum" data-selsum></span>');
        page.appendChild(top);

        var quick = h('div', 'vce-quick');
        [['Suggested', function (e) { return e.suggested && !e.exists; }],
         ['All', function (e) { return !e.exists; }],
         ['None', function () { return false; }]].forEach(function (q) {
            var b = h('button', 'vce-link', esc(q[0]));
            b.type = 'button';
            b.addEventListener('click', function () {
                picked = {};
                pack.entries.forEach(function (e) { if (q[1](e)) picked[e.key] = true; });
                paintEntries();
            });
            quick.appendChild(b);
        });
        page.appendChild(quick);

        var list = h('div', 'vce-entries');
        page.appendChild(list);

        var foot = h('div', 'vce-picker-foot');
        var wl = null, wlNote = null;
        if (pack.entries.some(function (e) { return e.wishlist_capable; })) {
            // always opt-in. this used to start ticked for franchises/universes and
            // people got 90 movies they never asked for overnight (#1807).
            var wlText = pack.media_type === 'show'
                ? 'Watchlist the shows I\'m missing (follow them)'
                : 'Wishlist the movies I\'m missing';
            foot.innerHTML = '<label class="vce-wl"><input type="checkbox" data-wl> ' +
                wlText + '</label><span class="vce-wl-note" data-wl-note hidden></span>';
            wl = foot.querySelector('[data-wl]');
            wlNote = foot.querySelector('[data-wl-note]');
            wl.addEventListener('change', paintWlNote);
        }

        // what ticking the box actually costs, so nobody finds out from the wishlist.
        function paintWlNote() {
            if (!wl || !wlNote) return;
            if (!wl.checked) { wlNote.hidden = true; return; }
            var known = 0, unknown = false;
            pack.entries.forEach(function (e) {
                if (!picked[e.key] || !e.wishlist_capable) return;
                if (e.of_total != null && e.count != null) known += Math.max(0, e.of_total - e.count);
                else unknown = true;
            });
            var noun = pack.media_type === 'show' ? 'shows' : 'movies';
            var what = known ? (known + (unknown ? '+' : '') + ' ' + noun) : ('every missing ' + noun.slice(0, -1));
            wlNote.textContent = pack.media_type === 'show'
                ? 'Follows ' + what + ' you don\'t have and grabs their new episodes.'
                : 'Downloads ' + what + ' you don\'t own, and keeps adding new ones as these lists grow.';
            wlNote.hidden = false;
        }
        foot.appendChild(h('div', 'vce-foot-spacer'));
        var createBtn = h('button', 'vce-btn vce-btn--primary', 'Create');
        createBtn.type = 'button';
        createBtn.addEventListener('click', function () {
            var keys = Object.keys(picked);
            if (!keys.length) return;
            createBtn.disabled = true;
            createBtn.textContent = 'Creating…';
            api('/presets/apply', { method: 'POST', body: JSON.stringify({
                media_type: pack.media_type, pack: pack.id, keys: keys,
                wishlist_missing: wl ? wl.checked : false
            }) }).then(function (d) {
                if (d && d.ok) {
                    delete presetCache[pack.media_type];   // exists-marks changed
                    var n = (d.created || []).length;
                    toast('Created ' + n + ' collection' + (n === 1 ? '' : 's') + ' — generating posters…');
                    showGallery();
                    // Collage posters render off-request; pick them up shortly.
                    setTimeout(refreshGallery, 6000);
                } else {
                    toast((d && d.error) || 'Could not create collections', true);
                    createBtn.disabled = false;
                    createBtn.textContent = 'Create';
                }
            }).catch(function () {
                toast('Could not create collections', true);
                createBtn.disabled = false;
                createBtn.textContent = 'Create';
            });
        });
        foot.appendChild(createBtn);
        page.appendChild(foot);

        function paintEntries() {
            list.innerHTML = '';
            pack.entries.forEach(function (e) {
                var on = !!picked[e.key];
                // count: owned items; "41 / 250" for chart-backed entries; '—'
                // when the chart couldn't be fetched (still resolves on sync).
                var countTxt = e.count == null ? '—'
                    : (e.of_total ? e.count + ' / ' + e.of_total : String(e.count));
                var row = h('label', 'vce-entry' + (on ? ' vce-entry--on' : '') + (e.exists ? ' vce-entry--exists' : ''),
                    '<span class="vce-cb">' + I.check + '</span>' +
                    '<span class="vce-entry-name">' + esc(e.name) + '</span>' +
                    (e.exists ? '<span class="vce-entry-added">Added</span>'
                              : '<span class="vce-entry-count">' + countTxt + '</span>'));
                if (!e.exists) {
                    row.addEventListener('click', function () {
                        if (picked[e.key]) delete picked[e.key]; else picked[e.key] = true;
                        paintEntries();
                    });
                }
                list.appendChild(row);
            });
            var n = Object.keys(picked).length;
            var total = pack.entries.reduce(function (s, e) { return s + (picked[e.key] ? (e.count || 0) : 0); }, 0);
            var sum = overlay.querySelector('[data-selsum]');
            if (sum) sum.textContent = n ? (n + ' selected · ' + total + ' owned items') : 'Nothing selected';
            createBtn.disabled = !n;
            createBtn.textContent = n ? ('Create ' + n + ' collection' + (n === 1 ? '' : 's')) : 'Create';
            paintWlNote();
        }
        paintEntries();
    }

    // ── server-side collections (cleanup view) ──────────────────────────────
    function showServer() {
        view = 'server';
        var page = shell('server');

        page.appendChild(h('div', 'vce-preshead', '<h2>Collections on your server</h2>'));
        page.appendChild(h('p', 'vce-servnote',
            'Everything that currently exists on the media server — including collections made by other tools ' +
            '(old Kometa runs, hand-made ones). ADOPT the ones you want to keep: SoulSync takes over managing ' +
            'them with their members and artwork intact. Deleting removes the collection from the server only; ' +
            'titles are never touched (a SoulSync-managed one just recreates on the next sync unless you also ' +
            'pause or delete its definition).'));

        var hostEl = h('div');
        hostEl.innerHTML = '<div class="vce-loading">Reading the server…</div>';
        page.appendChild(hostEl);

        api('/server', {}).then(function (d) {
            if (view !== 'server') return;
            if (!d || d.ok === false) {
                hostEl.innerHTML = '<div class="vce-loading">' + esc((d && d.error) || 'Could not reach the server') + '</div>';
                return;
            }
            var cols = d.collections || [];
            if (!cols.length) {
                hostEl.innerHTML = '<div class="vce-loading">No collections on the server.</div>';
                return;
            }
            hostEl.innerHTML = '';
            var picked = {};

            var quick = h('div', 'vce-quick');
            var selects = [['Not SoulSync’s', function (c) { return !c.managed; }]];
            if (cols.some(function (c) { return c.kometa; })) {
                selects.push(['Kometa’s', function (c) { return c.kometa; }]);
            }
            selects.concat([
             ['All', function () { return true; }],
             ['None', function () { return false; }]]).forEach(function (q) {
                var b = h('button', 'vce-link', esc(q[0]));
                b.type = 'button';
                b.addEventListener('click', function () {
                    picked = {};
                    cols.forEach(function (c) { if (q[1](c)) picked[c.server_id] = true; });
                    paintRows();
                });
                quick.appendChild(b);
            });
            hostEl.appendChild(quick);

            var list = h('div', 'vce-entries vce-entries--rows');
            hostEl.appendChild(list);

            var foot = h('div', 'vce-picker-foot');
            foot.appendChild(h('span', 'vce-selsum', ''));
            foot.appendChild(h('div', 'vce-foot-spacer'));
            var adoptBtn = h('button', 'vce-btn', I.brand + 'Adopt selected');
            adoptBtn.type = 'button';
            adoptBtn.title = 'Bring these collections under SoulSync management (keeps their members and artwork)';
            adoptBtn.addEventListener('click', function () {
                var ids = Object.keys(picked);
                if (!ids.length) return;
                var items = cols.filter(function (c) { return picked[c.server_id] && !c.managed; })
                                .map(function (c) { return { server_id: c.server_id, name: c.name }; });
                if (!items.length) { toast('Those are already managed by SoulSync'); return; }
                ask({ title: 'Adopt ' + items.length + ' collection' + (items.length === 1 ? '' : 's') + '?',
                      message: 'SoulSync takes over managing them — members and artwork are kept exactly ' +
                               'as they are, and they join the daily sync. You can edit or delete them from ' +
                               'the gallery afterwards.',
                      confirmText: 'Adopt', cancelText: 'Cancel' }).then(function (ok) {
                    if (!ok) return;
                    adoptBtn.disabled = true;
                    api('/server/adopt', { method: 'POST', body: JSON.stringify({ items: items }) }).then(function (r) {
                        if (r && r.ok) {
                            var n = (r.adopted || []).length;
                            var bits = [n + ' adopted'];
                            if (r.skipped && r.skipped.length) bits.push(r.skipped.length + ' skipped');
                            toast(bits.join(' · '));
                            showServer();                 // fresh read — they now show as SoulSync's
                        } else {
                            toast((r && r.error) || 'Adopt failed', true);
                            adoptBtn.disabled = false;
                        }
                    }).catch(function () { toast('Adopt failed', true); adoptBtn.disabled = false; });
                });
            });
            foot.appendChild(adoptBtn);
            var delBtn = h('button', 'vce-btn vce-btn--danger', I.trash + 'Delete selected');
            delBtn.type = 'button';
            delBtn.addEventListener('click', function () {
                var ids = Object.keys(picked);
                if (!ids.length) return;
                var managedN = cols.filter(function (c) { return picked[c.server_id] && c.managed; }).length;
                var msg = (managedN ? (managedN + ' of these are SoulSync-managed and will be recreated on the next sync. ') : '') +
                    'Titles themselves are never touched.';
                ask({ title: 'Delete ' + ids.length + ' collection' + (ids.length === 1 ? '' : 's') + ' from the server?',
                      message: msg, confirmText: 'Delete', cancelText: 'Cancel',
                      destructive: true }).then(function (ok) {
                    if (!ok) return;
                    delBtn.disabled = true;
                    api('/server/delete', { method: 'POST', body: JSON.stringify({ ids: ids }) }).then(function (r) {
                        if (r && r.ok) {
                            watchCleanup(foot);          // job started — follow it live
                        } else if (r && /already running/i.test(r.error || '')) {
                            toast('A cleanup is already running — showing its progress');
                            watchCleanup(foot);
                        } else {
                            toast((r && r.error) || 'Delete failed', true);
                            delBtn.disabled = false;
                        }
                    }).catch(function () {
                        toast('Delete failed', true);
                        delBtn.disabled = false;
                    });
                });
            });
            foot.appendChild(delBtn);
            hostEl.appendChild(foot);

            // A purge may already be running (view re-opened mid-cleanup).
            api('/server/delete/status', {}).then(function (s) {
                if (s && s.running && foot.isConnected) watchCleanup(foot);
            });

            function paintRows() {
                list.innerHTML = '';
                cols.forEach(function (c) {
                    var on = !!picked[c.server_id];
                    var row = h('label', 'vce-entry' + (on ? ' vce-entry--on' : ''),
                        '<span class="vce-cb">' + I.check + '</span>' +
                        '<span class="vce-entry-name">' + esc(c.name || '(unnamed)') + '</span>' +
                        (c.media_type ? '<span class="vce-tag">' + esc(mediaWord(c.media_type, true)) + '</span>' : '') +
                        (c.smart ? '<span class="vce-tag" title="Filter-based smart collection — not created by SoulSync">Smart</span>' : '') +
                        (c.kometa ? '<span class="vce-tag vce-tag--warn" title="Carries a Kometa/PMM label">Kometa</span>' : '') +
                        (c.managed ? '<span class="vce-tag vce-tag--ok" title="Managed by the definition “' + esc(c.definition_name || '') + '”">SoulSync</span>' : '') +
                        '<span class="vce-entry-count">' + (c.count || 0) + '</span>');
                    row.addEventListener('click', function () {
                        if (picked[c.server_id]) delete picked[c.server_id]; else picked[c.server_id] = true;
                        paintRows();
                    });
                    list.appendChild(row);
                });
                var n = Object.keys(picked).length;
                var sum = foot.querySelector('.vce-selsum');
                if (sum) sum.textContent = n ? (n + ' selected') : 'Nothing selected';
                delBtn.disabled = !n;
                adoptBtn.disabled = !n;
            }
            paintRows();
        });
    }

    // Follow a running cleanup job: live over the 'collections:cleanup' socket
    // event (server emits ~1/s), with status polling as the no-socket fallback.
    // When it finishes, re-read the server list.
    function watchCleanup(foot) {
        foot.innerHTML =
            '<div class="vce-prog"><div class="vce-prog-fill" data-prog-fill></div></div>' +
            '<span class="vce-selsum" data-prog-label>Deleting…</span>';
        var fill = foot.querySelector('[data-prog-fill]');
        var label = foot.querySelector('[data-prog-label]');
        var stopped = false;
        var sockFn = null;
        var hasSocket = (typeof socket !== 'undefined' && socket && socket.on);

        function stop() {
            if (stopped) return;
            stopped = true;
            if (sockFn && socket.off) socket.off('collections:cleanup', sockFn);
            clearInterval(timer);
        }
        function paint(s) {
            if (stopped || !s) return;
            if (!foot.isConnected) { stop(); return; }   // view was left
            var pct = s.total ? Math.round(100 * (s.done || 0) / s.total) : 0;
            fill.style.width = pct + '%';
            label.textContent = 'Deleting… ' + (s.done || 0) + ' / ' + (s.total || 0) +
                (s.failed ? ' · ' + s.failed + ' failed' : '');
            if (!s.running && s.phase !== 'starting') {
                stop();
                if (s.phase === 'error') toast(s.error || 'Cleanup failed', true);
                else toast('Cleanup done — ' + (s.deleted || 0) + ' deleted' +
                           (s.failed ? ' · ' + s.failed + ' failed' : ''), !!s.failed);
                if (view === 'server') showServer();     // fresh read of the server
            }
        }
        if (hasSocket) {
            sockFn = function (d) { paint(d); };
            socket.on('collections:cleanup', sockFn);
        }
        // Poll as fallback (and as insurance even with a socket — cheap).
        var timer = setInterval(function () {
            api('/server/delete/status', {}).then(paint);
        }, hasSocket ? 5000 : 1500);
        api('/server/delete/status', {}).then(paint);    // paint immediately
    }

    // ── editor ───────────────────────────────────────────────────────────────
    // Ranked list/chart sources present in their OWN order (IMDb Top 250 rank, a Trakt list).
    // For these, "Rank (list order)" is the meaningful default — not release date.
    var _RANKED_SRCS = { imdb_chart: 1, imdb_list: 1, tmdb_chart: 1, tmdb_list: 1,
                         trakt_list: 1, mdblist_list: 1 };
    function _isRankedListEd(e) {
        return !!(e && e.kind === 'list' && e.definition && _RANKED_SRCS[e.definition.source]);
    }

    function newCollection() {
        ed = { id: null, name: '', kind: 'smart', media_type: 'movie',
               definition: { match: 'all', rules: [] },
               summary: '', sort_order: 'release', sync_mode: 'sync',
               pinned: false, wishlist_missing: false, enabled: true, poster_url: '', custom_poster_url: '',
               window_start: '', window_end: '', collection_mode: '',
               show_on_home: 'default', show_in_guide: 'default',
               home_default: null, guide_default: null, art_source: 'default',
               art_source_default: 'generated', art_adopted: false, display_poster: null,
               display_kind: 'none', server_art_at: null, server_art_error: null, linked: false,
               dirty: false };
        renderEditor();
    }

    function loadEditor(id) {
        ensureOverlay();
        overlay.classList.add('vce-overlay--on');
        view = 'editor';
        var page = shell('gallery');   // the editor is a drill-in of Collections
        page.innerHTML = '<div class="vce-loading">Loading…</div>';
        api('/' + id, {}).then(function (d) {
            var c = d && d.collection;
            if (!c) { page.innerHTML = '<div class="vce-loading">Not found.</div>'; return; }
            ed = {
                id: c.id, name: c.name || '', kind: c.kind || 'smart',
                media_type: c.media_type || 'movie',
                definition: c.definition && Object.keys(c.definition).length ? c.definition : { match: 'all', rules: [] },
                summary: c.summary || '', sort_order: c.sort_order || 'release',
                sync_mode: c.sync_mode || 'sync', pinned: !!c.pinned,
                wishlist_missing: !!c.wishlist_missing, enabled: c.enabled == null ? true : !!c.enabled,
                poster_url: c.poster_url || '',
                custom_poster_url: c.custom_poster_url || '',
                window_start: c.window_start || '', window_end: c.window_end || '',
                collection_mode: c.collection_mode || '',
                show_on_home: placementPick(c.show_on_home), show_in_guide: placementPick(c.show_in_guide),
                home_default: c.home_default == null ? null : !!c.home_default,
                guide_default: c.guide_default == null ? null : !!c.guide_default,
                dirty: false
            };
            artFrom(c);
            // A ranked list left on the default 'release' actually presents in rank — reflect
            // that in the picker instead of the misleading "Release date".
            if (_isRankedListEd(ed) && (ed.sort_order === 'release' || !ed.sort_order))
                ed.sort_order = 'rank';
            renderEditor();
        });
    }

    // the art fields the server works out (core/video/collections/server_art.py)
    function artFrom(c) {
        ed.art_source = c.art_source || 'default';
        ed.art_source_default = c.art_source_default || 'generated';
        ed.art_adopted = !!c.art_adopted;
        ed.display_poster = c.display_poster !== undefined ? c.display_poster : (c.poster_url || null);
        ed.display_kind = c.display_kind || (c.poster_url ? 'custom' : 'none');
        ed.server_art_at = c.server_art_at || null;
        ed.server_art_error = c.server_art_error || null;
        ed.linked = !!c.linked;
    }
    function artSourceOpts() {
        var d = ART_SOURCE_LABEL[ed.art_source_default] || 'Generated';
        return [['default', 'Default (' + d + ')'],
                ['follow', 'Follow server: the poster the server shows'],
                ['auto', 'Automatic: a server poster, else a collage'],
                ['generated', 'Generated: the SoulSync collage'],
                ['custom', 'Custom: the poster URL below']];
    }
    function artActiveLine() {
        var src = ed.art_source === 'default' ? ed.art_source_default : ed.art_source;
        var what = {
            server: 'the poster from your server',
            composite: 'your server\'s member composite (no poster is chosen there)',
            generated: 'the SoulSync collage',
            custom: 'your poster URL',
            none: 'no artwork yet'
        }[ed.display_kind] || 'no artwork yet';
        var bits = ['<b>' + esc(ART_SOURCE_LABEL[src] || src) + '</b> · showing ' + esc(what)];
        if ((src === 'follow' || src === 'auto') && ed.server_art_at) bits.push('checked ' + esc(relTime(ed.server_art_at) || ''));
        if ((src === 'follow' || src === 'auto') && !ed.server_art_at)
            bits.push(ed.linked ? 'read from the server on the next sync' : 'read from the server once it is synced');
        if (ed.server_art_error) bits.push('last server read failed (' + esc(ed.server_art_error) + '), the last good poster is kept');
        return bits.join(' · ');
    }

    function leaveEditor() {
        if (ed && ed.dirty) {
            ask({ title: 'Discard changes?',
                  message: 'This collection has unsaved changes.',
                  confirmText: 'Discard', cancelText: 'Keep editing',
                  destructive: true }).then(function (ok) {
                if (ok) { ed.dirty = false; showGallery(); }
            });
            return;
        }
        showGallery();
    }

    function renderEditor() {
        view = 'editor';
        var page = shell('gallery');   // the editor is a drill-in of Collections
        page.appendChild(backChip('All collections', leaveEditor));
        var cols = h('div', 'vce-editor');

        // ── left: definition + builder
        var left = h('div');
        var defPanel = h('div', 'vce-panel',
            '<p class="vce-panel-t">' + (ed.id ? 'Edit collection' : 'New collection') + '</p>' +
            '<label class="vce-flabel">Name</label>' +
            '<input class="vce-input" data-f="name" value="' + esc(ed.name) + '" placeholder="e.g. 80s Action">' +
            '<div class="vce-row2" style="margin-top:13px">' +
                '<div><label class="vce-flabel">Library</label>' +
                    sel('media_type', ed.media_type, [['movie', 'Movies'], ['show', 'Shows']]) + '</div>' +
                '<div><label class="vce-flabel">Builder</label>' +
                    sel('kind', ed.kind, [['smart', 'Smart filter'], ['list', 'List / franchise']]) + '</div>' +
            '</div>');
        left.appendChild(defPanel);
        var builderPanel = h('div', 'vce-panel',
            '<p class="vce-panel-t">' + (ed.kind === 'list' ? 'Source' : 'Rules') + '</p>' +
            '<div class="vce-builder" data-builder></div>');
        left.appendChild(builderPanel);
        cols.appendChild(left);

        // ── right: preview + presentation + sync
        var right = h('div');
        right.appendChild(h('div', 'vce-panel',
            '<p class="vce-panel-t">Live preview</p>' +
            '<div class="vce-preview-count"><span class="vce-preview-n" data-pv-n>—</span>' +
            '<span class="vce-preview-l" data-pv-l>owned items</span>' +
            '<button type="button" class="vce-preview-miss" data-pv-miss hidden></button></div>' +
            '<div class="vce-preview-grid" data-preview-grid></div>' +
            '<div class="vce-missing" data-missing hidden></div>' +
            '<p class="vce-note">Hover a poster and hit × to exclude that title from this collection.</p>'));

        right.appendChild(h('div', 'vce-panel',
            '<p class="vce-panel-t">Overrides</p>' +
            '<label class="vce-flabel">Always include</label>' +
            '<div class="vce-ovr-search"><input class="vce-input" data-ovr-q placeholder="Search your library to pin a title…">' +
            '<div class="vce-ovr-results" data-ovr-results hidden></div></div>' +
            '<div class="vce-ovr-chips" data-ovr-include></div>' +
            '<label class="vce-flabel">Excluded</label>' +
            '<div class="vce-ovr-chips" data-ovr-exclude></div>' +
            '<p class="vce-note">Overrides sit on top of the rules or list: pinned titles always belong, excluded titles never do (and are never wishlisted).</p>'));

        var poster = ed.display_poster;
        right.appendChild(h('div', 'vce-panel',
            '<p class="vce-panel-t">Presentation</p>' +
            '<label class="vce-flabel">Artwork source</label>' +
            '<div class="vce-srvart-pick">' + sel('art_source', ed.art_source, artSourceOpts()) +
                (ed.id && ed.linked ? '<button type="button" class="vce-btn vce-btn--ghost" data-act="srvart" title="Read this collection\'s current poster from the server (nothing is written to the server)">' +
                    I.server + 'From server</button>' : '') + '</div>' +
            '<p class="vce-note vce-srvart-active" data-art-active>' + artActiveLine() + '</p>' +
            (ed.art_adopted ? '<p class="vce-note vce-srvart-active">Adopted from your server: SoulSync never changes this collection\'s poster on the server, whatever source you pick here. Sort, summary and pin go to the server only if you change them here.</p>' : '') +
            '<div class="vce-poster-row">' +
                '<div class="vce-poster-thumb" data-poster' + (poster ? ' style="background-image:url(\'' + esc(poster) + '\')"' : '') + '>' +
                    (poster ? '' : '<div class="vce-card-mono">' + esc((ed.name || '?').slice(0, 2)) + '</div>') +
                '</div>' +
                '<div class="vce-poster-side">' +
                    '<div class="vce-poster-btns">' +
                        '<button type="button" class="vce-btn" data-act="genposter"' + (ed.id ? '' : ' disabled title="Save first"') + '>' +
                            I.image + 'Auto artwork</button>' +
                        '<button type="button" class="vce-btn vce-btn--ghost" data-act="genposter-collage"' + (ed.id ? '' : ' disabled title="Save first"') + '>Collage</button>' +
                    '</div>' +
                    '<p class="vce-note" style="margin-top:8px">Auto uses the real TMDB art when this collection has some (franchise title art, a director\'s portrait) and collages your members otherwise. Either one switches the source to Generated.</p>' +
                    '<label class="vce-flabel">Custom poster URL</label>' +
                    '<input class="vce-input" data-f="custom_poster_url" value="' + esc(ed.custom_poster_url) + '" placeholder="https://…">' +
                '</div>' +
            '</div>' +
            '<label class="vce-flabel">Summary</label>' +
            '<textarea class="vce-input" data-f="summary" rows="2" placeholder="Optional description shown on the server">' + esc(ed.summary) + '</textarea>' +
            '<div class="vce-row2" style="margin-top:2px">' +
                '<div><label class="vce-flabel">Sort</label>' +
                    sel('sort_order', ed.sort_order,
                        (_isRankedListEd(ed) ? [['rank', 'Rank (list order)']] : []).concat(
                            [['release', 'Release date'], ['alpha', 'A → Z'], ['rating', 'Rating'], ['added', 'Date added'], ['custom', 'Custom']])) + '</div>' +
                '<div><label class="vce-flabel">Sync mode</label>' +
                    sel('sync_mode', ed.sync_mode, [['sync', 'Sync (add + remove)'], ['append', 'Append (add only)']]) + '</div>' +
            '</div>' +
            '<label class="vce-flabel">Library behavior (Plex)</label>' +
            sel('collection_mode', ed.collection_mode, [
                ['', 'Leave as-is'],
                ['hideItems', 'Hide members — the library shows one collection tile'],
                ['showItems', 'Show the collection and its members'],
                ['hide', 'Hide the collection itself'],
                ['default', 'Library default']]) +
            '<label class="vce-check"><input type="checkbox" data-f="pinned"' + (ed.pinned ? ' checked' : '') + '> Pin to server home</label>' +
            '<label class="vce-check" data-wishlist-row><input type="checkbox" data-f="wishlist_missing"' + (ed.wishlist_missing ? ' checked' : '') + '> <span data-wl-label>Wishlist members I don\'t own</span></label>' +
            '<label class="vce-check" data-acquire-row title="Radarr-style import list: the list feeds your wishlist on every sync, but no collection is created on the server."><input type="checkbox" data-acquire' + (ed.definition && ed.definition.acquire_only ? ' checked' : '') + '> Acquisition list only (no server collection)</label>' +
            '<label class="vce-check"><input type="checkbox" data-f="enabled"' + (ed.enabled ? ' checked' : '') + '> Include in daily sync</label>' +
            '<div class="vce-order" data-order hidden></div>' +
            '<label class="vce-flabel">In the SoulSync player</label>' +
            '<div class="vce-row2" data-placement>' +
                '<div><label class="vce-flabel">Show on Home</label>' +
                    sel('show_on_home', ed.show_on_home, placementOpts(ed.home_default)) + '</div>' +
                '<div><label class="vce-flabel">Show in Guide</label>' +
                    sel('show_in_guide', ed.show_in_guide, placementOpts(ed.guide_default)) + '</div>' +
            '</div>' +
            '<p class="vce-note">Home gives it its own row on the player home. Guide makes it a live TV channel. Default follows the kind: pinned and in-season ones get both, the trending charts get a home row, franchises and studios get a channel.</p>' +
            '<label class="vce-flabel">In season only (optional)</label>' +
            '<div class="vce-window"><input class="vce-input vce-md" data-f="window_start" value="' + esc(ed.window_start) + '" placeholder="MM-DD" maxlength="5"> → ' +
            '<input class="vce-input vce-md" data-f="window_end" value="' + esc(ed.window_end) + '" placeholder="MM-DD" maxlength="5"></div>' +
            '<p class="vce-note">With a window set, the collection appears on the server when the season starts and is removed when it ends (it can wrap the new year, e.g. 12-26 → 01-08). Leave empty for year-round.</p>'));
        cols.appendChild(right);
        page.appendChild(cols);

        // ── sticky actions
        var acts = h('div', 'vce-actions',
            '<button type="button" class="vce-btn vce-btn--primary" data-act="save">Save</button>' +
            '<button type="button" class="vce-btn" data-act="syncnow"' + (ed.id ? '' : ' disabled title="Save first"') + '>' + I.sync + 'Sync now</button>' +
            (ed.id ? '<button type="button" class="vce-btn" data-act="dup">' + I.copy + 'Duplicate</button>' : '') +
            (ed.id ? '<button type="button" class="vce-btn vce-btn--danger" data-act="del">' + I.trash + 'Delete</button>' : ''));
        page.appendChild(acts);

        // field bindings
        var acq = page.querySelector('[data-acquire]');
        if (acq) acq.addEventListener('change', function () {
            ed.definition = ed.definition || {};
            ed.definition.acquire_only = acq.checked;
            if (acq.checked) {   // an import list that doesn't wishlist does nothing
                var wl2 = page.querySelector('[data-f="wishlist_missing"]');
                if (wl2 && !wl2.checked) { wl2.checked = true; ed.wishlist_missing = true; }
            }
            ed.dirty = true;
        });
        page.querySelectorAll('[data-f]').forEach(function (inp) {
            var f = inp.getAttribute('data-f');
            inp.addEventListener(inp.type === 'checkbox' ? 'change' : 'input', function () {
                ed[f] = inp.type === 'checkbox' ? inp.checked : inp.value;
                ed.dirty = true;
                if (f === 'media_type') {
                    var apply = function () {
                        ed.definition = { match: ed.definition.match || 'all', rules: [] };
                        renderBuilder(); schedulePreview();
                    };
                    if ((ed.definition.rules || []).length) {
                        ask({ title: 'Switch library?',
                              message: 'Switching between Movies and Shows clears the current rules.',
                              confirmText: 'Switch & clear', cancelText: 'Cancel',
                              destructive: true }).then(function (ok) {
                            if (!ok) {
                                ed.media_type = inp.value === 'movie' ? 'show' : 'movie';
                                inp.value = ed.media_type;
                                return;
                            }
                            apply();
                        });
                    } else { apply(); }
                }
                if (f === 'kind') { renderBuilder(); schedulePreview(); }
                if (f === 'sort_order') refreshOrderPanel();
                if (f === 'custom_poster_url' && inp.value.trim() && ed.art_source !== 'custom') {
                    ed.art_source = 'custom';            // a url typed by hand is a custom poster
                    var asel = page.querySelector('[data-f="art_source"]');
                    if (asel) asel.value = 'custom';
                }
                if (f === 'art_source' || f === 'custom_poster_url') {
                    var line = page.querySelector('[data-art-active]');
                    if (line) line.innerHTML = artActiveLine() + ' · <i>save to apply</i>';
                }
            });
        });
        page.querySelector('[data-act="save"]').addEventListener('click', function (e) { save(e.currentTarget); });
        var syncBtn = page.querySelector('[data-act="syncnow"]');
        if (syncBtn) syncBtn.addEventListener('click', function (e) { if (ed.id) syncOne(ed.id, e.currentTarget); });
        var dupBtn = page.querySelector('[data-act="dup"]');
        if (dupBtn) dupBtn.addEventListener('click', function () {
            api('/' + ed.id + '/duplicate', { method: 'POST' }).then(function (d) {
                if (d && d.ok) { toast('Duplicated'); loadEditor(d.id); }
                else toast((d && d.error) || 'Duplicate failed', true);
            });
        });
        var delBtn = page.querySelector('[data-act="del"]');
        if (delBtn) delBtn.addEventListener('click', function () { delCollection(ed.id, ed.name, true); });
        function wireGen(btn, mode, idleHTML) {
            if (!btn) return;
            btn.addEventListener('click', function () {
                if (!ed.id) return;
                btn.disabled = true;
                btn.innerHTML = 'Rendering…';
                api('/' + ed.id + '/poster/generate', { method: 'POST', body: JSON.stringify({ mode: mode }) }).then(function (d) {
                    if (d && d.ok) {
                        ed.poster_url = d.poster_url;
                        ed.display_poster = d.poster_url;
                        ed.display_kind = 'generated';
                        if (ed.art_source !== 'generated') {
                            // rendering one is choosing it: the card shows it from now on
                            ed.art_source = 'generated';
                            api('/' + ed.id, { method: 'PUT', body: JSON.stringify({ art_source: 'generated' }) });
                            var asel2 = overlay.querySelector('[data-f="art_source"]');
                            if (asel2) asel2.value = 'generated';
                        }
                        var line2 = overlay.querySelector('[data-art-active]');
                        if (line2) line2.innerHTML = artActiveLine();
                        var thumb = overlay.querySelector('[data-poster]');
                        if (thumb) { thumb.style.backgroundImage = 'url("' + d.poster_url + '")'; thumb.innerHTML = ''; }
                        toast('Poster updated');
                    } else { toast((d && d.error) || 'Poster generation failed', true); }
                }).finally(function () { btn.disabled = false; btn.innerHTML = idleHTML; });
            });
        }
        wireGen(page.querySelector('[data-act="genposter"]'), 'auto', I.image + 'Auto artwork');
        wireGen(page.querySelector('[data-act="genposter-collage"]'), 'collage', 'Collage');
        var srvArt = page.querySelector('[data-act="srvart"]');
        if (srvArt) srvArt.addEventListener('click', function () { refreshOneFromServer(srvArt); });

        wireOverrides(page);
        toggleWishlistRow();
        renderBuilder();
        paintOverrides();
        refreshOrderPanel();
        schedulePreview();
    }

    // ── overrides (pin / exclude specific titles) ─────────────────────────────
    var titleCache = {};   // "mt:tmdb_id" -> "Title (Year)"

    function ovr(key) {
        ed.definition[key] = ed.definition[key] || [];
        return ed.definition[key];
    }
    function addOverride(key, id) {
        id = parseInt(id, 10);
        if (!id) return;
        var other = ovr(key === 'include' ? 'exclude' : 'include');
        var i = other.indexOf(id);
        if (i >= 0) other.splice(i, 1);          // a title can't be both
        if (ovr(key).indexOf(id) < 0) ovr(key).push(id);
        ed.dirty = true;
        paintOverrides();
        schedulePreview();
    }
    function removeOverride(key, id) {
        id = parseInt(id, 10);
        var arr = ovr(key);
        var i = arr.indexOf(id);
        if (i >= 0) arr.splice(i, 1);
        ed.dirty = true;
        paintOverrides();
        schedulePreview();
    }

    function paintOverrides() {
        ['include', 'exclude'].forEach(function (key) {
            var hostEl = overlay.querySelector('[data-ovr-' + key + ']');
            if (!hostEl) return;
            var ids = ed.definition[key] || [];
            hostEl.innerHTML = ids.length ? '' : '<span class="vce-rule-noval">none</span>';
            ids.forEach(function (id) {
                var label = titleCache[ed.media_type + ':' + id] || ('#' + id);
                var chip = h('button', 'vce-sugg-chip vce-ovr-chip', esc(label) + ' <b>&times;</b>');
                chip.type = 'button';
                chip.title = 'Remove override';
                chip.addEventListener('click', function () { removeOverride(key, id); });
                hostEl.appendChild(chip);
            });
        });
        // Resolve missing titles once per batch, then repaint with names.
        var missing = [];
        ['include', 'exclude'].forEach(function (key) {
            (ed.definition[key] || []).forEach(function (id) {
                if (!titleCache[ed.media_type + ':' + id]) missing.push(id);
            });
        });
        if (!missing.length) return;
        api('/titles?media_type=' + ed.media_type + '&tmdb_ids=' + missing.join(','), {})
            .then(function (d) {
                var got = false;
                ((d && d.titles) || []).forEach(function (t) {
                    titleCache[ed.media_type + ':' + t.tmdb_id] =
                        (t.title || '#' + t.tmdb_id) + (t.year ? ' (' + t.year + ')' : '');
                    got = true;
                });
                missing.forEach(function (id) {   // unowned/unknown ids keep a stable label
                    if (!titleCache[ed.media_type + ':' + id]) titleCache[ed.media_type + ':' + id] = '#' + id;
                });
                if (got) paintOverrides();
            });
    }

    function wireOverrides(page) {
        var q = page.querySelector('[data-ovr-q]');
        var results = page.querySelector('[data-ovr-results]');
        if (!q || !results) return;
        var t;
        q.addEventListener('input', function () {
            clearTimeout(t);
            var v = q.value.trim();
            if (v.length < 2) { results.hidden = true; return; }
            t = setTimeout(function () {
                api('/search_owned?media_type=' + ed.media_type + '&q=' + encodeURIComponent(v), {})
                    .then(function (d) {
                        var rows = (d && d.results) || [];
                        results.innerHTML = rows.length ? '' : '<div class="vce-ovr-empty">Nothing owned matches</div>';
                        rows.forEach(function (r) {
                            var b = h('button', 'vce-ovr-row',
                                esc(r.title || '') + (r.year ? ' <span>' + r.year + '</span>' : ''));
                            b.type = 'button';
                            b.addEventListener('click', function () {
                                titleCache[ed.media_type + ':' + r.tmdb_id] =
                                    (r.title || '#' + r.tmdb_id) + (r.year ? ' (' + r.year + ')' : '');
                                addOverride('include', r.tmdb_id);
                                q.value = '';
                                results.hidden = true;
                            });
                            results.appendChild(b);
                        });
                        results.hidden = false;
                    });
            }, 250);
        });
        q.addEventListener('blur', function () { setTimeout(function () { results.hidden = true; }, 200); });
    }

    // show on home / show in guide: null in the db is "the default for its kind",
    // which the server works out and hands back as home_default / guide_default
    function placementPick(v) {
        return v == null ? 'default' : (v ? 'on' : 'off');
    }
    function placementOpts(dflt) {
        var d = dflt == null ? 'Default' : (dflt ? 'Default (on)' : 'Default (off)');
        return [['default', d], ['on', 'On'], ['off', 'Off']];
    }
    function placementOut(v) {
        return v === 'on' ? true : (v === 'off' ? false : null);
    }

    function sel(field, val, opts) {
        return '<select class="vce-input" data-f="' + field + '">' +
            opts.map(function (o) {
                return '<option value="' + o[0] + '"' + (o[0] === val ? ' selected' : '') + '>' + esc(o[1]) + '</option>';
            }).join('') + '</select>';
    }

    function toggleWishlistRow() {
        var row = overlay.querySelector('[data-wishlist-row]');
        if (!row) return;
        row.style.display = ed.kind === 'list' ? '' : 'none';
        var lbl = row.querySelector('[data-wl-label]');
        if (lbl) lbl.textContent = ed.media_type === 'show'
            ? 'Watchlist shows I don\'t own (follow them)'
            : 'Wishlist movies I don\'t own';
    }

    // ── builder (smart rules OR list source) ─────────────────────────────────
    function renderBuilder() {
        toggleWishlistRow();
        var host = overlay.querySelector('[data-builder]');
        if (!host) return;
        var title = host.parentNode.querySelector('.vce-panel-t');
        if (title) title.textContent = ed.kind === 'list' ? 'Source' : 'Rules';
        if (ed.kind === 'list') { renderListBuilder(host); return; }
        ensureFields(ed.media_type).then(function () { renderSmartBuilder(host); });
    }

    function ensureFields(mt) {
        if (fieldCache[mt]) return Promise.resolve(fieldCache[mt]);
        return api('/fields?media_type=' + mt, {}).then(function (d) {
            fieldCache[mt] = d || { fields: [], suggestions: {} };
            return fieldCache[mt];
        });
    }

    function renderSmartBuilder(host) {
        var meta = fieldCache[ed.media_type] || { fields: [], suggestions: {} };
        var def = ed.definition;
        def.rules = def.rules || [];
        host.innerHTML =
            '<div class="vce-match">Match <select class="vce-input vce-match-sel" data-match>' +
            '<option value="all"' + (def.match !== 'any' ? ' selected' : '') + '>all</option>' +
            '<option value="any"' + (def.match === 'any' ? ' selected' : '') + '>any</option>' +
            '</select> of these rules</div><div class="vce-rules" data-rules></div>' +
            '<button type="button" class="vce-addrule" data-addrule>' + I.plus + 'Add rule</button>' +
            '<div class="vce-sugg" data-sugg></div>';
        host.querySelector('[data-match]').addEventListener('change', function (e) {
            def.match = e.target.value; ed.dirty = true; schedulePreview();
        });
        host.querySelector('[data-addrule]').addEventListener('click', function () {
            def.rules.push({ field: meta.fields[0] ? meta.fields[0].field : 'year', op: '', value: '' });
            ed.dirty = true;
            paintRules(); schedulePreview();
        });
        paintRules();
        paintSuggestions();
    }

    // Quick-add genre chips from the library's own top genres.
    function paintSuggestions() {
        var hostEl = overlay.querySelector('[data-sugg]');
        if (!hostEl) return;
        var meta = fieldCache[ed.media_type] || { suggestions: {} };
        var genres = (meta.suggestions && meta.suggestions.genre) || [];
        if (!genres.length) { hostEl.innerHTML = ''; return; }
        var rule = (ed.definition.rules || []).filter(function (r) { return r.field === 'genre' && r.op !== 'not_in'; })[0];
        var active = rule ? (Array.isArray(rule.value) ? rule.value : String(rule.value || '').split(',').map(function (s) { return s.trim(); })) : [];
        hostEl.innerHTML = '<span class="vce-sugg-t">Quick add — your top genres</span>';
        genres.slice(0, 14).forEach(function (g) {
            var on = active.indexOf(g) >= 0;
            var chip = h('button', 'vce-sugg-chip' + (on ? ' vce-sugg-chip--on' : ''), esc(g));
            chip.type = 'button';
            chip.addEventListener('click', function () {
                var r = (ed.definition.rules || []).filter(function (x) { return x.field === 'genre' && x.op !== 'not_in'; })[0];
                if (!r) {
                    r = { field: 'genre', op: 'in', value: [] };
                    ed.definition.rules.push(r);
                }
                var vals = Array.isArray(r.value) ? r.value.slice() : String(r.value || '').split(',').map(function (s) { return s.trim(); }).filter(Boolean);
                var i = vals.indexOf(g);
                if (i >= 0) vals.splice(i, 1); else vals.push(g);
                r.value = vals;
                if (!vals.length) ed.definition.rules.splice(ed.definition.rules.indexOf(r), 1);
                ed.dirty = true;
                paintRules(); paintSuggestions(); schedulePreview();
            });
            hostEl.appendChild(chip);
        });
    }

    function paintRules() {
        var meta = fieldCache[ed.media_type] || { fields: [], suggestions: {} };
        var host = overlay.querySelector('[data-rules]');
        if (!host) return;
        host.innerHTML = '';
        ed.definition.rules.forEach(function (rule, i) {
            var spec = meta.fields.filter(function (f) { return f.field === rule.field; })[0] || meta.fields[0];
            if (!spec) return;
            if (!rule.op || spec.ops.indexOf(rule.op) < 0) rule.op = spec.ops[0];
            var row = h('div', 'vce-rule');
            row.appendChild(mkFieldSelect(meta, rule, i));
            row.appendChild(mkOpSelect(spec, rule, i));
            row.appendChild(mkValueInput(spec, rule, i));
            var rm = h('button', 'vce-rule-x', '&times;');
            rm.type = 'button';
            rm.setAttribute('aria-label', 'Remove rule');
            rm.addEventListener('click', function () {
                ed.definition.rules.splice(i, 1);
                ed.dirty = true;
                paintRules(); paintSuggestions(); schedulePreview();
            });
            row.appendChild(rm);
            host.appendChild(row);
        });
    }

    function mkFieldSelect(meta, rule, i) {
        var s = h('select', 'vce-input vce-rule-field');
        s.innerHTML = meta.fields.map(function (f) {
            return '<option value="' + f.field + '"' + (f.field === rule.field ? ' selected' : '') + '>' + esc(f.label) + '</option>';
        }).join('');
        s.addEventListener('change', function () {
            rule.field = s.value; rule.op = ''; rule.value = '';
            ed.dirty = true;
            paintRules(); paintSuggestions(); schedulePreview();
        });
        return s;
    }
    function mkOpSelect(spec, rule, i) {
        var s = h('select', 'vce-input vce-rule-op');
        s.innerHTML = spec.ops.map(function (o) {
            return '<option value="' + o + '"' + (o === rule.op ? ' selected' : '') + '>' + esc(OP_LABELS[o] || o) + '</option>';
        }).join('');
        s.addEventListener('change', function () { rule.op = s.value; ed.dirty = true; paintRules(); schedulePreview(); });
        return s;
    }
    var OP_LABELS = { is: 'is', is_not: 'is not', in: 'is any of', not_in: 'is none of', contains: 'contains',
        gte: '≥', lte: '≤', between: 'between', before: 'before', after: 'after', in_last_days: 'in last (days)', exists: 'exists' };

    function mkValueInput(spec, rule, i) {
        var wrap = h('span', 'vce-rule-val');
        if (rule.op === 'exists') { wrap.innerHTML = '<span class="vce-rule-noval">(no value)</span>'; return wrap; }
        if (spec.type === 'bool') {
            var bsel = h('select', 'vce-input');
            var bval = String(rule.value) === 'true' || rule.value === true;
            if (rule.value === '' || rule.value == null) { bval = true; rule.value = true; }
            bsel.innerHTML = '<option value="true"' + (bval ? ' selected' : '') + '>yes</option>' +
                             '<option value="false"' + (!bval ? ' selected' : '') + '>no</option>';
            bsel.addEventListener('change', function () {
                rule.value = bsel.value === 'true';
                ed.dirty = true;
                schedulePreview();
            });
            wrap.appendChild(bsel);
            return wrap;
        }
        if (rule.op === 'between') {
            var v = Array.isArray(rule.value) ? rule.value : ['', ''];
            wrap.innerHTML = '<input class="vce-input vce-vnum" placeholder="low" value="' + esc(v[0]) + '"> – <input class="vce-input vce-vnum" placeholder="high" value="' + esc(v[1]) + '">';
            var ins = wrap.querySelectorAll('input');
            function upd() { rule.value = [ins[0].value, ins[1].value]; ed.dirty = true; schedulePreview(); }
            ins[0].addEventListener('input', upd); ins[1].addEventListener('input', upd);
            return wrap;
        }
        var listOp = (rule.op === 'in' || rule.op === 'not_in');
        var ph = listOp ? 'comma separated' : (spec.type === 'number' ? 'number' : (spec.type === 'date' ? 'YYYY-MM-DD' : 'value'));
        var val = Array.isArray(rule.value) ? rule.value.join(', ') : (rule.value == null ? '' : rule.value);
        var inp = h('input', 'vce-input');
        inp.type = (spec.type === 'number' && !listOp) ? 'number' : 'text';
        inp.placeholder = ph;
        inp.value = val;
        var opts = spec.options || ((fieldCache[ed.media_type] || {}).suggestions || {})[rule.field];
        if (opts && opts.length) {
            var dlid = 'vce-dl-' + rule.field + '-' + i;
            inp.setAttribute('list', dlid);
            var dl = h('datalist'); dl.id = dlid;
            dl.innerHTML = opts.map(function (o) { return '<option value="' + esc(o) + '">'; }).join('');
            wrap.appendChild(dl);
        }
        inp.addEventListener('input', function () {
            rule.value = listOp ? inp.value.split(',').map(function (s) { return s.trim(); }).filter(Boolean) : inp.value;
            ed.dirty = true;
            if (rule.field === 'genre') paintSuggestions();
            schedulePreview();
        });
        wrap.appendChild(inp);
        return wrap;
    }

    // Charts per media type: [key, label, default size].
    var CHARTS = {
        movie: [['top_movies', 'Top Rated 250', 250], ['popular_movies', 'Most Popular', 100],
                ['trending_movies', 'Trending This Week', 20], ['now_playing', 'In Theaters', 40]],
        show: [['top_shows', 'Top Rated 250', 250], ['popular_shows', 'Most Popular', 100],
               ['trending_shows', 'Trending This Week', 20], ['on_the_air', 'On The Air', 40]]
    };

    function renderListBuilder(host) {
        var def = ed.definition;
        if (!def.source) def.source = 'tmdb_collection';
        var sources = [
            ['tmdb_collection', 'TMDB franchise (collection id)'],
            ['tmdb_union', 'Universe (several franchises + keywords)'],
            ['tmdb_chart', 'Chart (Top Rated / Popular / Trending)'],
            ['tmdb_keyword', 'Theme / keyword (Christmas, heist…)'],
            ['tmdb_list', 'TMDB list'],
            ['imdb_chart', 'IMDb chart (Top 250, Popular — no key)'],
            ['imdb_list', 'IMDb list URL (no key)'],
            ['trakt_list', 'Trakt list'],
            ['mdblist_list', 'MDBList (community lists, awards…)']
        ];
        var refHTML;
        if (def.source === 'tmdb_union') {
            refHTML =
                '<label class="vce-flabel">TMDB franchise ids</label>' +
                '<input class="vce-input" data-union-cols placeholder="e.g. 119, 121938 (LOTR + The Hobbit)" value="' + esc((def.collections || []).join(', ')) + '">' +
                '<label class="vce-flabel">Keywords</label>' +
                '<input class="vce-input" data-union-kws placeholder="e.g. marvel cinematic universe" value="' + esc((def.keywords || []).join(', ')) + '">' +
                '<p class="vce-note">A universe is the UNION of everything above — franchise ids where TMDB defines a series cleanly, keyword themes where one series isn\'t enough (the MCU). Refreshes on every sync.</p>';
        } else if (def.source === 'tmdb_chart') {
            var charts = CHARTS[ed.media_type === 'show' ? 'show' : 'movie'];
            // Also covers a library switch: a movie chart is invalid for shows.
            if (!charts.some(function (c) { return c[0] === def.chart; })) {
                def.chart = charts[0][0]; def.limit = charts[0][2];
            }
            refHTML =
                '<label class="vce-flabel">Chart</label>' +
                '<select class="vce-input" data-chart-sel>' +
                    charts.map(function (c) { return '<option value="' + c[0] + '"' + (c[0] === def.chart ? ' selected' : '') + '>' + esc(c[1]) + '</option>'; }).join('') +
                '</select>' +
                '<p class="vce-note">A living chart — membership re-resolves from TMDB on every sync, so it always matches the current chart.</p>';
        } else if (def.source === 'tmdb_keyword') {
            refHTML =
                '<label class="vce-flabel">Keyword / theme</label>' +
                '<input class="vce-input" data-listref placeholder="e.g. christmas, halloween, heist, time travel" value="' + esc(def.query || '') + '">' +
                '<p class="vce-note">Matches TMDB\'s keyword tags — great for seasonal and mood collections. Refreshes on every sync.</p>';
        } else if (def.source === 'imdb_chart') {
            var icharts = ed.media_type === 'show'
                ? [['toptv', 'IMDb Top 250 TV'], ['tvmeter', 'Most Popular TV']]
                : [['top', 'IMDb Top 250'], ['popular', 'Most Popular Movies']];
            if (!icharts.some(function (c) { return c[0] === def.chart; })) def.chart = icharts[0][0];
            refHTML =
                '<label class="vce-flabel">IMDb chart</label>' +
                '<select class="vce-input" data-imdb-chart-sel>' +
                    icharts.map(function (c) { return '<option value="' + c[0] + '"' + (c[0] === def.chart ? ' selected' : '') + '>' + esc(c[1]) + '</option>'; }).join('') +
                '</select>' +
                '<p class="vce-note">Read straight from imdb.com — no API key (IMDb has no API; this is the same trick Kometa uses). Re-resolves on every sync.</p>';
        } else {
            var refLabel = def.source === 'tmdb_collection' ? 'TMDB collection id'
                : def.source === 'trakt_list' ? 'Trakt list URL (or user/slug)'
                : def.source === 'mdblist_list' ? 'MDBList URL (or user/slug)'
                : def.source === 'imdb_list' ? 'IMDb list URL (ls…)'
                : 'TMDB list id';
            var refPh = def.source === 'tmdb_collection' ? 'e.g. 10 (Star Wars Collection)'
                : def.source === 'trakt_list' ? 'https://trakt.tv/users/…/lists/…'
                : def.source === 'mdblist_list' ? 'https://mdblist.com/lists/…/…'
                : def.source === 'imdb_list' ? 'https://www.imdb.com/list/ls123456789/'
                : 'reference';
            var keyNote = def.source === 'trakt_list' ? ' Needs your Trakt Client ID (Settings → Connections → API Configuration).'
                : def.source === 'mdblist_list' ? ' Needs your MDBList API key (Settings → Connections → API Configuration).' : '';
            refHTML =
                '<label class="vce-flabel">' + refLabel + '</label>' +
                '<input class="vce-input" data-listref placeholder="' + refPh + '" value="' + esc(def.collection_id || def.list_id || def.url || '') + '">' +
                '<p class="vce-note">Members you own appear in the preview. Wishlisting the ones you don\'t own happens on Sync.' + keyNote + '</p>';
        }
        host.innerHTML =
            '<label class="vce-flabel">List source</label>' +
            '<select class="vce-input" data-source-sel>' +
                sources.map(function (o) { return '<option value="' + o[0] + '"' + (o[0] === def.source ? ' selected' : '') + '>' + esc(o[1]) + '</option>'; }).join('') +
            '</select>' + refHTML;
        host.querySelector('[data-source-sel]').addEventListener('change', function (e) {
            var keep = e.target.value;
            ed.definition = def = { source: keep };   // sources carry different fields — start clean
            ed.dirty = true;
            renderListBuilder(host);
            schedulePreview();
        });
        var unionCols = host.querySelector('[data-union-cols]');
        if (unionCols) {
            var unionKws = host.querySelector('[data-union-kws]');
            function updUnion() {
                def.collections = unionCols.value.split(',').map(function (s) { return parseInt(s.trim(), 10); }).filter(function (n) { return n > 0; });
                def.keywords = unionKws.value.split(',').map(function (s) { return s.trim(); }).filter(Boolean);
                def.limit = 200;
                ed.dirty = true;
                schedulePreview();
            }
            unionCols.addEventListener('input', updUnion);
            unionKws.addEventListener('input', updUnion);
        }
        var iChartSel = host.querySelector('[data-imdb-chart-sel]');
        if (iChartSel) iChartSel.addEventListener('change', function (e) {
            def.chart = e.target.value;
            ed.dirty = true;
            schedulePreview();
        });
        var chartSel = host.querySelector('[data-chart-sel]');
        if (chartSel) chartSel.addEventListener('change', function (e) {
            var charts = CHARTS[ed.media_type === 'show' ? 'show' : 'movie'];
            var pickd = charts.filter(function (c) { return c[0] === e.target.value; })[0];
            def.chart = e.target.value;
            def.limit = pickd ? pickd[2] : 100;
            ed.dirty = true;
            schedulePreview();
        });
        var refInp = host.querySelector('[data-listref]');
        if (refInp) refInp.addEventListener('input', function (e) {
            var v = e.target.value.trim();
            delete def.collection_id; delete def.list_id; delete def.url; delete def.query;
            if (def.source === 'tmdb_collection') def.collection_id = v ? parseInt(v, 10) : null;
            else if (def.source === 'trakt_list' || def.source === 'mdblist_list' || def.source === 'imdb_list') def.url = v;
            else if (def.source === 'tmdb_keyword') { def.query = v; def.limit = 100; }
            else def.list_id = v;
            ed.dirty = true;
            schedulePreview();
        });
    }

    // ── live preview ─────────────────────────────────────────────────────────
    var schedulePreview = debounce(runPreview, 350);
    function runPreview() {
        var grid = overlay.querySelector('[data-preview-grid]');
        var nEl = overlay.querySelector('[data-pv-n]');
        var lEl = overlay.querySelector('[data-pv-l]');
        var missEl = overlay.querySelector('[data-pv-miss]');
        if (!grid || !nEl) return;
        lEl.textContent = 'previewing…';
        api('/preview', { method: 'POST', body: JSON.stringify({ media_type: ed.media_type, kind: ed.kind, definition: ed.definition }) })
            .then(function (d) {
                if (!d || d.ok === false) {
                    nEl.textContent = '—';
                    lEl.textContent = (d && d.error) ? d.error : 'add a rule to preview';
                    missEl.textContent = '';
                    grid.innerHTML = '';
                    return;
                }
                nEl.textContent = d.count;
                lEl.textContent = 'owned ' + mediaWord(ed.media_type) + ' match';
                missEl.hidden = !d.missing_count;
                if (d.missing_count) {
                    missEl.textContent = '+' + d.missing_count + ' missing';
                    missEl.disabled = !ed.id;
                    missEl.title = ed.id ? 'See what you\'re missing' : 'Save first to browse the missing titles';
                    missEl.onclick = function () { toggleMissingPanel(); };
                }
                grid.innerHTML = (d.sample || []).map(function (m) {
                    var img = m.has_poster ? '<img src="' + memberPosterURL(ed.media_type, m.id) + '" alt="" loading="lazy" onerror="this.style.display=\'none\'">' : '';
                    var x = m.tmdb_id ? '<button type="button" class="vce-pv-x" data-x="' + m.tmdb_id + '" data-t="' + esc(m.title || '') + '" title="Exclude from this collection">&times;</button>' : '';
                    return '<div class="vce-pv" title="' + esc(m.title || '') + '">' + img + '<span class="vce-pv-fallback">' + esc((m.title || '?').slice(0, 2)) + '</span>' + x + '</div>';
                }).join('');
                grid.querySelectorAll('[data-x]').forEach(function (b) {
                    b.addEventListener('click', function (e) {
                        e.stopPropagation();
                        var id = b.getAttribute('data-x');
                        titleCache[ed.media_type + ':' + id] = b.getAttribute('data-t') || ('#' + id);
                        addOverride('exclude', id);
                    });
                });
            })
            .catch(function () { lEl.textContent = 'preview failed'; });
    }

    // ── custom member order (sort = Custom; drag to arrange) ─────────────────
    function refreshOrderPanel() {
        var panel = overlay.querySelector('[data-order]');
        if (!panel) return;
        if (ed.sort_order !== 'custom') { panel.hidden = true; return; }
        panel.hidden = false;
        if (!ed.id) {
            panel.innerHTML = '<label class="vce-flabel">Custom order</label>' +
                '<p class="vce-note">Save first, then drag members into the order you want on the server.</p>';
            return;
        }
        panel.innerHTML = '<label class="vce-flabel">Custom order</label>' +
            '<div class="vce-loading" style="padding:14px">Loading members…</div>';
        api('/' + ed.id + '/members', {}).then(function (d) {
            if (!d || d.ok === false) {
                panel.innerHTML = '<label class="vce-flabel">Custom order</label>' +
                    '<p class="vce-note">' + esc((d && d.error) || 'Could not resolve members') + '</p>';
                return;
            }
            panel.innerHTML = '<label class="vce-flabel">Custom order — drag to arrange</label>';
            var list = h('div', 'vce-order-list');
            var dragging = null;
            (d.members || []).forEach(function (m) {
                var row = h('div', 'vce-order-row',
                    '<span class="vce-order-grip">⋮⋮</span>' +
                    '<span class="vce-order-name">' + esc(m.title || '') +
                    (m.year ? ' <i>' + m.year + '</i>' : '') + '</span>');
                row.draggable = true;
                row.dataset.tmdb = m.tmdb_id;
                row.addEventListener('dragstart', function () { dragging = row; row.classList.add('vce-order-row--drag'); });
                row.addEventListener('dragend', function () {
                    row.classList.remove('vce-order-row--drag');
                    dragging = null;
                    ed.definition.order = Array.prototype.map.call(
                        list.querySelectorAll('.vce-order-row'),
                        function (r) { return parseInt(r.dataset.tmdb, 10); }).filter(Boolean);
                    ed.dirty = true;
                });
                row.addEventListener('dragover', function (e) {
                    e.preventDefault();
                    if (!dragging || dragging === row) return;
                    var rect = row.getBoundingClientRect();
                    var before = (e.clientY - rect.top) < rect.height / 2;
                    list.insertBefore(dragging, before ? row : row.nextSibling);
                });
                list.appendChild(row);
            });
            panel.appendChild(list);
            panel.appendChild(h('p', 'vce-note',
                'Pushed to Plex on sync (Jellyfin has no reorder API). New members join at the end.'));
        });
    }

    // ── missing-members browser (the acquisition view) ───────────────────────
    function toggleMissingPanel() {
        var panel = overlay.querySelector('[data-missing]');
        if (!panel || !ed.id) return;
        if (!panel.hidden) { panel.hidden = true; return; }
        panel.hidden = false;
        panel.innerHTML = '<div class="vce-loading" style="padding:20px">Checking the full list…</div>';
        api('/' + ed.id + '/missing', {}).then(function (d) {
            if (!d || d.ok === false) {
                panel.innerHTML = '<p class="vce-note">' + esc((d && d.error) || 'Could not resolve the list') + '</p>';
                return;
            }
            if (!d.count) {
                panel.innerHTML = '<p class="vce-note">Nothing missing — you own the whole list. 🎉</p>';
                return;
            }
            panel.innerHTML = '';
            var head = h('div', 'vce-missing-head',
                '<span class="vce-missing-t">You\'re missing ' + d.count + ' ' + mediaWord(ed.media_type) + '</span>');
            var all = h('button', 'vce-btn vce-btn--primary vce-missing-all',
                ed.media_type === 'show' ? 'Watchlist all' : 'Wishlist all');
            all.type = 'button';
            all.addEventListener('click', function () { wishlistMissing(null, all); });
            head.appendChild(all);
            panel.appendChild(head);
            var grid = h('div', 'vce-preview-grid vce-missing-grid');
            (d.missing || []).forEach(function (m) {
                var img = m.poster_url ? '<img src="' + esc(m.poster_url) + '" alt="" loading="lazy" onerror="this.style.display=\'none\'">' : '';
                var tile = h('div', 'vce-pv vce-pv--miss');
                tile.title = (m.title || '') + (m.year ? ' (' + m.year + ')' : '');
                tile.innerHTML = img + '<span class="vce-pv-fallback">' + esc((m.title || '?').slice(0, 2)) + '</span>' +
                    '<button type="button" class="vce-pv-add" title="Wishlist this title">+</button>';
                tile.querySelector('.vce-pv-add').addEventListener('click', function (e) {
                    e.stopPropagation();
                    wishlistMissing([m.tmdb_id], e.currentTarget);
                });
                grid.appendChild(tile);
            });
            panel.appendChild(grid);
            if (ed.media_type === 'show') {
                panel.appendChild(h('p', 'vce-note',
                    'Shows get FOLLOWED on your watchlist (new episodes auto-wishlist as they air). ' +
                    'Ended shows are skipped — grab those manually from here.'));
            }
        });
    }

    function wishlistMissing(tmdbIds, btn) {
        if (btn) btn.disabled = true;
        api('/' + ed.id + '/wishlist_missing', { method: 'POST',
            body: JSON.stringify(tmdbIds ? { tmdb_ids: tmdbIds } : {}) }).then(function (d) {
            if (d && d.ok) {
                toast('Wishlisted ' + d.added + ' ' + (d.unit || 'titles'));
                if (tmdbIds && btn) { btn.textContent = '✓'; return; }   // leave disabled: it's queued
                var panel = overlay.querySelector('[data-missing]');
                if (panel) panel.hidden = true;
            } else {
                toast((d && d.error) || 'Wishlist failed', true);
                if (btn) btn.disabled = false;
            }
        }).catch(function () { toast('Wishlist failed', true); if (btn) btn.disabled = false; });
    }

    // ── save / sync / delete ─────────────────────────────────────────────────
    function payload() {
        return {
            name: ed.name || 'Untitled collection', kind: ed.kind, media_type: ed.media_type,
            definition: ed.definition, summary: ed.summary, sort_order: ed.sort_order,
            sync_mode: ed.sync_mode, pinned: !!ed.pinned, wishlist_missing: !!ed.wishlist_missing,
            enabled: !!ed.enabled, custom_poster_url: ed.custom_poster_url || '',
            window_start: ed.window_start || '', window_end: ed.window_end || '',
            collection_mode: ed.collection_mode || '',
            show_on_home: placementOut(ed.show_on_home), show_in_guide: placementOut(ed.show_in_guide),
            art_source: ed.art_source || 'default'
        };
    }
    function save(btn) {
        if (btn) { btn.disabled = true; btn.textContent = 'Saving…'; }
        var p = payload();
        var req = ed.id
            ? api('/' + ed.id, { method: 'PUT', body: JSON.stringify(p) }).then(function () { return { id: ed.id }; })
            : api('', { method: 'POST', body: JSON.stringify(p) });
        req.then(function (d) {
            if (d && (d.id || d.ok !== false)) {
                if (!ed.id && d.id) ed.id = d.id;
                ed.dirty = false;
                toast('Saved');
                renderEditor();   // re-render so Sync/Delete/Generate enable
                // pinning or a season window moves the defaults, read them back
                api('/' + ed.id, {}).then(function (r) {
                    var c = r && r.collection;
                    if (!c || !ed || ed.id !== c.id || ed.dirty || view !== 'editor') return;
                    ed.home_default = !!c.home_default;
                    ed.guide_default = !!c.guide_default;
                    artFrom(c);
                    renderEditor();
                }).catch(function () {});
            } else { toast((d && d.error) || 'Save failed', true); }
        }).catch(function () { toast('Save failed', true); })
          .finally(function () { if (btn) { btn.disabled = false; btn.textContent = 'Save'; } });
    }
    // One collection's poster from the server: the same one-way job as the
    // bulk view, scoped to this id. Repaints the editor's art when it lands.
    function refreshOneFromServer(btn) {
        if (!ed || !ed.id) return;
        var id = ed.id;
        var lbl = btn.innerHTML;
        btn.disabled = true;
        btn.textContent = 'Reading…';
        function done(msg, bad) {
            btn.disabled = false;
            btn.innerHTML = lbl;
            if (msg) toast(msg, bad);
        }
        api('/artwork/server/refresh', { method: 'POST',
            body: JSON.stringify({ ids: [id] }) }).then(function (d) {
            if (!d || !d.ok) { done((d && d.error) || 'Could not read the server', true); return; }
            var tries = 0;
            var timer = setInterval(function () {
                api('/artwork/server/status?results=1', {}).then(function (s) {
                    if (s && (s.running || s.phase === 'starting') && ++tries < 40) return;
                    clearInterval(timer);
                    var r = ((s && s.results) || []).filter(function (x) { return x.id === id; })[0];
                    api('/' + id, {}).then(function (g) {
                        var c = g && g.collection;
                        if (c && ed && ed.id === id && view === 'editor') {
                            var dirty = ed.dirty;
                            artFrom(c);
                            var line = overlay.querySelector('[data-art-active]');
                            if (line) line.innerHTML = artActiveLine();
                            var thumb = overlay.querySelector('[data-poster]');
                            if (thumb && ed.display_poster) { thumb.style.backgroundImage = 'url("' + ed.display_poster + '")'; thumb.innerHTML = ''; }
                            ed.dirty = dirty;
                        }
                    });
                    if (!r) done('Done');
                    else if (r.outcome === 'updated') done('Poster updated from the server');
                    else if (r.outcome === 'unchanged') done('The server poster is unchanged');
                    else done(r.reason || 'Nothing to refresh', r.outcome === 'failed');
                });
            }, 700);
        }).catch(function () { done('Could not read the server', true); });
    }
    function syncOne(id, btn, done) {
        var lbl = btn ? btn.innerHTML : null;
        if (btn) { btn.disabled = true; btn.textContent = 'Syncing…'; }
        api('/' + id + '/sync', { method: 'POST' }).then(function (d) {
            if (d && d.ok) {
                var msg = d.skipped ? 'Already up to date'
                    : ('Synced' + (d.added ? ' +' + d.added : '') + (d.removed ? ' −' + d.removed : '') +
                       (d.total != null ? ' · ' + d.total + ' items' : '') +
                       (d.wishlisted ? ' · ' + d.wishlisted + ' wishlisted' : ''));
                toast(msg);
                if (done) done();
            } else { toast((d && d.error) || 'Sync failed', true); }
        }).catch(function () { toast('Sync failed', true); })
          .finally(function () { if (btn) { btn.disabled = false; if (lbl != null) btn.innerHTML = lbl; } });
    }
    function delCollection(id, name, backToGallery) {
        ask({ title: 'Delete "' + (name || 'this collection') + '"?',
              message: 'Removes the SoulSync definition. The collection already on your server is left in place — remove it from the On server view if you want it gone there too.',
              confirmText: 'Delete', cancelText: 'Cancel',
              destructive: true }).then(function (ok) {
            if (!ok) return;
            api('/' + id, { method: 'DELETE' }).then(function () {
                toast('Deleted');
                if (ed) ed.dirty = false;
                if (backToGallery || view === 'gallery') showGallery(); else refreshGallery();
            });
        });
    }

    function toast(msg, isErr) {
        var t = h('div', 'vce-toast' + (isErr ? ' vce-toast--err' : ''), esc(msg));
        overlay.appendChild(t);
        requestAnimationFrame(function () { t.classList.add('vce-toast--on'); });
        setTimeout(function () { t.classList.remove('vce-toast--on'); setTimeout(function () { if (t.parentNode) t.parentNode.removeChild(t); }, 250); }, 2600);
    }

    document.addEventListener('keydown', function (e) {
        if (document.getElementById('kometa-host')) return;
        if (e.key !== 'Escape' || !overlay || !overlay.classList.contains('vce-overlay--on')) return;
        if (view === 'editor') leaveEditor();
        else if (view === 'picker') showPresets();
        else if (view === 'presets' || view === 'server' || view === 'serverart') showGallery();
        else if (gal.selecting) { gal.selecting = false; gal.selected = {}; showGallery(); }
        else close();
    });

    window.VideoCollectionEditor = { open: open, close: close };
})();
