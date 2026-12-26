/*
 * SoulSync — Video Discover page (isolated, in-app).
 *
 * A browse-everything page for TMDB titles you don't own yet: a cross-fading
 * trending hero, personalized "because you like…" rails, then a deep stack of
 * Netflix-style genre/decade/curated rails — each lazy-loaded on scroll. Every
 * rail has a "See all" that opens it as a paged grid (Load more). A filter bar
 * (kind / genre / decade / sort) opens an arbitrary grid; a "Hide owned" toggle
 * drops titles already in your library. Cards reuse the search card + owned
 * ribbon and open detail via the shared soulsync:video-open-detail event.
 * Self-contained IIFE, no globals.
 */
(function () {
    'use strict';

    var PAGE_ID = 'video-discover';
    var LIST_URL = '/api/video/discover/list';
    var NOW_YEAR = new Date().getFullYear();   // for the 'NEW' (just-released) card flag

    var state = {
        loaded: false, wired: false, mode: 'shelves',
        genres: { movie: [], show: [] }, taste: { movie: [], show: [] },
        myProviders: [],   // saved streaming services -> 'On your streaming services' rail
        io: null,
        hero: { items: [], idx: 0, timer: null },
        catGen: 0,   // bumped per query; a response paints only if it still matches
        cat: { title: '', q: '', page: 1, paginates: true, busy: false, hasMore: false, gen: 0 },
        sel: { kind: 'movie', genre: '', decade: '', providers: '', lang: '', sort: 'popularity.desc' },   // Browse panel
    };
    var AUTO = (typeof IntersectionObserver !== 'undefined');   // infinite-scroll capable
    var sentinelVisible = false;
    var listCache = {};   // session cache of /discover/list responses, keyed by URL

    function $(s, r) { return (r || document).querySelector(s); }
    // the poster's identity for its status badge (#2160, video-title-status.js)
    function statusAttrs(kind, tmdbId, owned) {
        return window.VideoTitleStatus ? VideoTitleStatus.cardAttrs(kind, tmdbId, owned) : '';
    }
    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }
    function hueOf(s) { var h = 0, t = String(s || ''); for (var i = 0; i < t.length; i++) h = (h * 31 + t.charCodeAt(i)) >>> 0; return h % 360; }
    function idMap(list) { var m = {}; (list || []).forEach(function (g) { m[(g.name || '').toLowerCase()] = g.id; }); return m; }
    // Session-memoized GET → JSON for the list endpoint, so revisiting Discover /
    // paging / reopening a category is instant and doesn't re-hit TMDB. (Ownership
    // is re-stamped server-side; caching for a session is fine.)
    // A list call that never answers used to leave its rail on the skeleton for
    // good (#2158), so every call gets a deadline: past it the promise rejects
    // and the caller shows its retry. Resolves null for a non-OK answer.
    var LIST_TIMEOUT_MS = 25000;
    function cachedFetch(url) {
        if (listCache[url]) return Promise.resolve(listCache[url]);
        var ctl = (typeof AbortController !== 'undefined') ? new AbortController() : null;
        var timer = null;
        var call = fetch(url, ctl ? { headers: { Accept: 'application/json' }, signal: ctl.signal }
                                  : { headers: { Accept: 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) { if (d) listCache[url] = d; return d; });
        var deadline = new Promise(function (_, reject) {
            timer = setTimeout(function () {
                if (ctl) { try { ctl.abort(); } catch (e) { /* already settled */ } }
                reject(new Error('timeout'));
            }, LIST_TIMEOUT_MS);
        });
        return Promise.race([call, deadline]).then(
            function (d) { clearTimeout(timer); return d; },
            function (err) { clearTimeout(timer); throw err; });
    }

    // ── the rail stack (personalized + curated + genre + decade) ──────────────
    // The iconic ranked "Top 10 today" rows — split Movies / TV like Netflix, so TV
    // isn't drowned out by the movie-heavy mixed chart. Daily TMDB trending, rank numbers.
    // (Titles are terse because the group header already says "Top 10 today".)
    var TOP10_MOVIES = { title: 'Movies', q: 'key=trending_movies_today&lang=any', ranked: true };
    var TOP10_TV = { title: 'TV Shows', q: 'key=trending_tv_today&lang=any', ranked: true };
    // anime right after TV: what's trending today that is anime, popular anime to
    // fill; the list comes back empty (and the row goes) while no anime library is usable
    var TOP10_ANIME = { title: 'Anime', q: 'key=trending_anime_today&lang=any', ranked: true };
    var CURATED = [
        { title: 'Trending This Week', q: 'key=trending' },
        { title: 'Popular Movies', q: 'key=popular_movies' },
        { title: 'Popular Shows', q: 'key=popular_shows' },
        { title: 'On The Air', q: 'key=on_the_air' },
        { title: 'Top Rated Movies', q: 'key=top_movies' },
        { title: 'Top Rated Shows', q: 'key=top_shows' },
    ];
    // New & noteworthy — date-windowed "new" + the theatrical pipeline.
    var NEW_RAILS = [
        { title: 'New Movies This Month', q: 'kind=movie&release_window=last_30&sort=popularity.desc' },
        { title: 'Fresh on TV', q: 'kind=show&release_window=last_90&sort=popularity.desc' },
        { title: 'In Theaters Now', q: 'key=now_playing' },
        { title: 'Coming Soon', q: 'key=upcoming_movies' },
    ];
    // Mood rails — genre AND-combos + a vote floor so they read as a vibe, not a dump.
    var MOOD_RAILS = [
        { title: 'Feel-Good Favorites', q: 'kind=movie&genre=35,10751&sort=popularity.desc' },      // Comedy + Family
        { title: 'Edge of Your Seat', q: 'kind=movie&genre=53&sort=popularity.desc&vote_count_min=300' }, // Thriller
        { title: 'Mind-Bending', q: 'kind=movie&genre=878,9648&sort=vote_average.desc&vote_count_min=300' }, // Sci-Fi + Mystery
        { title: 'Date Night', q: 'kind=movie&genre=10749,35&sort=popularity.desc' },                // Romance + Comedy
        { title: 'Tearjerkers', q: 'kind=movie&genre=18&sort=vote_average.desc&vote_count_min=500' }, // Drama
        { title: 'Laugh Out Loud', q: 'kind=movie&genre=35&sort=vote_average.desc&vote_count_min=400' }, // Comedy
    ];
    // From the studios — TMDB company ids (stable). A wrong/empty one just drops its rail.
    var STUDIO_RAILS = [
        { title: 'Pixar', q: 'kind=movie&companies=3&sort=primary_release_date.desc' },
        { title: 'Studio Ghibli', q: 'kind=movie&companies=10342&sort=vote_average.desc' },
        { title: 'A24', q: 'kind=movie&companies=41077&sort=primary_release_date.desc' },
        { title: 'Marvel Studios', q: 'kind=movie&companies=420&sort=primary_release_date.desc' },
        { title: 'DreamWorks Animation', q: 'kind=movie&companies=521&sort=popularity.desc' },
    ];
    // Something different — runtime + family slices.
    var DIFFERENT_RAILS = [
        { title: 'Quick Watches (under 90 min)', q: 'kind=movie&max_runtime=90&sort=popularity.desc&vote_count_min=200' },
        { title: 'Epics (3 hrs+)', q: 'kind=movie&min_runtime=180&sort=vote_average.desc&vote_count_min=200' },
        { title: 'Family Movie Night', q: 'kind=movie&genre=10751&sort=popularity.desc' },
    ];
    var GENRE_RAILS = ['Action', 'Adventure', 'Comedy', 'Drama', 'Science Fiction',
        'Thriller', 'Horror', 'Animation', 'Fantasy', 'Romance', 'Documentary', 'Crime'];
    // A thematic colour per genre so the chips read intentional, not random.
    var GENRE_COLORS = {
        'action': '239, 68, 68', 'adventure': '34, 197, 94', 'animation': '168, 85, 247',
        'comedy': '245, 197, 24', 'crime': '120, 113, 108', 'documentary': '20, 184, 166',
        'drama': '96, 165, 250', 'family': '74, 222, 128', 'fantasy': '192, 132, 252',
        'history': '202, 138, 4', 'horror': '220, 38, 38', 'music': '236, 72, 153',
        'mystery': '99, 102, 241', 'romance': '244, 114, 182', 'science fiction': '34, 211, 238',
        'sci-fi & fantasy': '34, 211, 238', 'tv movie': '148, 163, 184', 'thriller': '100, 116, 139',
        'war': '161, 98, 7', 'war & politics': '161, 98, 7', 'western': '180, 130, 80',
        'kids': '74, 222, 128', 'reality': '251, 146, 60', 'soap': '244, 114, 182',
        'talk': '148, 163, 184', 'news': '148, 163, 184',
    };
    var DECADE_RAILS = [
        { title: 'Best of the 2010s', q: 'kind=movie&decade=2010&sort=vote_average.desc' },
        { title: '2000s Favorites', q: 'kind=movie&decade=2000&sort=vote_average.desc' },
        { title: '’90s Classics', q: 'kind=movie&decade=1990&sort=vote_average.desc' },
        { title: 'Retro ’80s', q: 'kind=movie&decade=1980&sort=vote_average.desc' },
    ];
    // Hidden gems — highly-rated titles that aren't blockbusters (vote_average.desc, with the
    // backend's vote_count floor keeping out single-vote noise). Subject to the language filter.
    var GEM_RAILS = [
        { title: 'Hidden Gems', q: 'kind=movie&sort=vote_average.desc' },
        { title: 'Critically Acclaimed Shows', q: 'kind=show&sort=vote_average.desc' },
    ];
    // Dedicated foreign-language rails so non-English titles live HERE rather than
    // leaking into the general genre/decade rails (which respect your language preference).
    var FOREIGN_RAILS = [
        { title: 'Korean Cinema', q: 'kind=movie&sort=popularity.desc&lang=ko' },
        { title: 'Japanese Films', q: 'kind=movie&sort=popularity.desc&lang=ja' },
        { title: 'Spanish-Language', q: 'kind=movie&sort=popularity.desc&lang=es' },
        { title: 'French Cinema', q: 'kind=movie&sort=popularity.desc&lang=fr' },
        { title: 'Hindi Cinema', q: 'kind=movie&sort=popularity.desc&lang=hi' },
    ];

    // One-line descriptions under each group heading (music Discover
    // language: a strong title, one quiet line, then the rows).
    // IIFE scope: renderShelves() reads this when stamping group headers.
    var GROUP_SUBS = {
        foryou: 'Picked for your shelves',
        topten: "What everyone's watching right now",
        'new': 'Fresh releases and recent standouts',
        collection: 'Complete the sets you started',
        taste: 'Based on what you already own',
        popular: 'Trending across the catalog',
        mood: 'Find the right vibe for tonight',
        studios: 'From the studios you follow',
        genre: 'Every genre, one rail at a time',
        different: 'Go off the beaten path',
    };

    // The page is organised into a FIXED, authored sequence of groups (each with a header).
    // Static rails are placed into their group here; the async personalized rows fill their
    // group's body when they arrive — so the on-screen order is stable no matter which fetch
    // returns first. The order of the returned array IS the order on screen.
    function buildSections() {
        var gm = idMap(state.genres.movie), gs = idMap(state.genres.show), used = {};
        var taste = [];
        (state.taste.movie || []).slice(0, 3).forEach(function (name) {
            var id = gm[name.toLowerCase()];
            if (id != null) { taste.push({ title: 'Because you like ' + name, q: 'kind=movie&genre=' + id + '&sort=popularity.desc' }); used['m:' + name.toLowerCase()] = 1; }
        });
        (state.taste.show || []).slice(0, 2).forEach(function (name) {
            var id = gs[name.toLowerCase()];
            if (id != null) taste.push({ title: 'More ' + name + ' shows', q: 'kind=show&genre=' + id + '&sort=popularity.desc' });
        });
        var foryou = [];
        if (state.myProviders && state.myProviders.length) {
            foryou.push({ title: 'On your streaming services',
                q: 'kind=movie&providers=' + state.myProviders.join(',') + '&sort=popularity.desc' });
        }
        var genre = [];
        GENRE_RAILS.forEach(function (name) {
            var id = gm[name.toLowerCase()];
            if (id != null && !used['m:' + name.toLowerCase()])
                genre.push({ title: name, q: 'kind=movie&genre=' + id + '&sort=popularity.desc' });
        });
        // foryou/collection/taste are also fed by async loaders (loadForYou/loadGaps/loadMoreLike) —
        // keep those group ids. Order of this array IS the on-screen order.
        return [
            { id: 'foryou', label: 'For you', rails: foryou },
            { id: 'topten', label: 'Top 10 today', rails: [TOP10_MOVIES, TOP10_TV, TOP10_ANIME] },
            { id: 'new', label: 'New & noteworthy', rails: NEW_RAILS },
            { id: 'collection', label: 'Finish your collection', rails: [] },
            { id: 'taste', label: 'More of what you like', rails: taste },
            { id: 'popular', label: 'Trending & popular', rails: CURATED },
            { id: 'mood', label: 'By mood', rails: MOOD_RAILS },
            { id: 'studios', label: 'From the studios', rails: STUDIO_RAILS },
            { id: 'genre', label: 'Browse by genre', rails: genre },
            { id: 'different', label: 'Something different', rails: DIFFERENT_RAILS.concat(GEM_RAILS).concat(DECADE_RAILS).concat(FOREIGN_RAILS) },
        ];
    }

    // ── card (mirrors the search title card: owned ribbon + get button) ───────
    function card(it) {
        var fallback = it.kind === 'movie' ? '🎬' : '📺';
        var img = it.poster
            ? '<img src="' + esc(it.poster) + '" alt="" loading="lazy" decoding="async" ' +
              'onerror="this.outerHTML=\'<div class=&quot;vsr-poster-ph&quot;>' + fallback + '</div>\'">'
            : '<div class="vsr-poster-ph">' + fallback + '</div>';
        var owned = it.library_id != null;
        var ribbon = owned
            ? '<span class="vsr-ribbon vsr-ribbon--owned">In Library</span>'
            : '<span class="vsr-ribbon vsr-ribbon--preview">Preview</span>';
        var rating = it.rating
            ? '<span class="vsr-rating">★ ' + (Math.round(it.rating * 10) / 10) + '</span>' : '';
        // 'NEW' flag for un-owned current-year releases — a quick "just out" signal.
        var fresh = (!owned && it.year && Number(it.year) >= NOW_YEAR)
            ? '<span class="vsr-new">NEW</span>' : '';
        var source = owned ? 'library' : 'tmdb';
        var id = owned ? it.library_id : it.tmdb_id;
        var href = '/video-detail/' + source + '/' + it.kind + '/' + id;
        var sub = [it.year, kindWord(it)].filter(Boolean).join(' · ');
        var cb = window.VideoGet ? VideoGet.cardButton({ kind: it.kind, tmdbId: it.tmdb_id,
            libraryId: it.library_id, title: it.title, poster: it.poster, status: it.status, source: source,
            anime: !!it.anime }) : '';
        // Play in soulsync's own player (#2525): owned and playable here only
        var play = (owned && window.VideoPlay) ? VideoPlay.cardButton({ kind: it.kind,
            libraryId: it.library_id, title: it.title }) : '';
        // 'Not interested' — un-owned cards only (you can't be uninterested in what you own).
        var notInt = (!owned && it.tmdb_id) ? '<button class="vsr-notint" type="button" title="Not interested" ' +
            'aria-label="Not interested" data-ig-kind="' + it.kind + '" data-ig-id="' + it.tmdb_id + '" ' +
            'data-ig-title="' + esc(it.title || '') + '" data-ig-year="' + (it.year || '') + '" ' +
            'data-ig-poster="' + esc(it.poster || '') + '">✕</button>' : '';
        return '<a class="vsr-card' + (owned ? ' vsr-card--owned' : '') + '" href="' + href + '" ' +
            'data-vsr-open="' + it.kind + '" data-vsr-source="' + source + '" data-vsr-id="' + id +
            '"' + statusAttrs(it.kind, it.tmdb_id, owned) + ' style="--vgm-h:' + hueOf(it.title) + '">' + cb + notInt +
            '<div class="vsr-poster">' + img + ribbon + rating + fresh + play +
            '<span class="vsr-peek" aria-hidden="true"><svg viewBox="0 0 24 24" width="18" height="18">' +
            '<path d="M7 17L17 7M9 7h8v8" stroke="currentColor" stroke-width="2" fill="none" ' +
            'stroke-linecap="round" stroke-linejoin="round"/></svg></span></div>' +
            '<div class="vsr-info"><span class="vsr-name" title="' + esc(it.title) + '">' + esc(it.title) +
            '</span><span class="vsr-sub">' + esc(sub) + '</span></div></a>';
    }
    // what a card calls its title: a show the anime rule puts on the anime side
    // (the server marks it, only while an anime library is usable) says Anime
    function kindWord(it) { return it.kind === 'movie' ? 'Movie' : it.anime ? 'Anime' : 'TV'; }
    // A ranked card (Top 10): a big outlined rank numeral beside the normal poster.
    function rankedCard(it, rank) {
        return '<div class="vsr-ranked"><span class="vsr-rank" aria-hidden="true">' + rank + '</span>' + card(it) + '</div>';
    }
    function hydrateGet(root) {
        if (window.VideoWatchlist) VideoWatchlist.hydrate(root);
        if (window.VideoPlay) VideoPlay.hydrate(root);   // the owned cards' Play (#2525)
    }

    // ── 'Not interested' + ignore-list management ─────────────────────────────
    // Resolves to the payload on a real success, null otherwise. Callers must
    // check it: this used to be fired and forgotten, and the card disappeared
    // whether or not anything was saved.
    function postIgnore(payload) {
        return fetch('/api/video/discover/ignore', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        }).then(function (r) { return r.ok ? r.json() : null; })
          .then(function (d) { return (d && d.success === true) ? d : null; })
          .catch(function () { return null; });
    }
    // Every tile for the same title, wherever it sits. Hiding only the one you
    // clicked left the same movie sitting in three other rails.
    function occurrencesOf(kind, id) {
        var sel = '.vsr-notint[data-ig-kind="' + kind + '"][data-ig-id="' + id + '"]';
        return Array.prototype.map.call(document.querySelectorAll(sel), function (b) {
            var c = b.closest('.vsr-card');
            // A Top-10 tile carries a huge rank numeral in its wrapper; hiding
            // the card alone leaves the number floating on its own.
            return c ? (c.closest('.vsr-ranked') || c) : null;
        }).filter(Boolean);
    }
    function toast(msg, kind) { if (window.showToast) window.showToast(msg, kind || 'info'); }

    // The Undo bar. A toast can't carry a button and this needs one: hiding a
    // title is a taste decision, and "not tonight" must be reversible.
    var _undoPrev = null;   // _undoPrev: expire() of the live Undo bar
    function showUndoBar(title, onUndo) {
        // A second hide inside the first Undo window used to orphan the
        // earlier tiles: the old bar was removed without expire() ever
        // running, so its cards stayed hidden-but-present for the session.
        // Expire the previous undo first — its cards are dropped for real —
        // then the new bar takes over.
        if (_undoPrev) { var prev = _undoPrev; _undoPrev = null; try { prev(); } catch (e) {} }
        var ex = document.getElementById('vdsc-undo'); if (ex) ex.remove();
        var bar = document.createElement('div');
        bar.id = 'vdsc-undo';
        bar.className = 'vdsc-undo';
        bar.setAttribute('role', 'status');
        bar.innerHTML = '<span class="vdsc-undo-txt">Hidden ' + esc(title || 'that title') + '</span>' +
            '<button class="vdsc-undo-btn" type="button">Undo</button>' +
            '<button class="vdsc-undo-x" type="button" aria-label="Dismiss">✕</button>';
        document.body.appendChild(bar);
        var settled = false;        // this bar's fate is decided — late events are no-ops
        var undoing = false;        // an Undo request is in flight
        var pendingExpire = false;  // expire() arrived mid-undo; honoured when the undo lands
        var timer = null;           // this bar's own 9s clock (never the shared one)
        var done = function () { if (timer) { clearTimeout(timer); timer = null; } if (bar.parentNode) bar.remove(); };
        var expire = function () {   // keep the server state, drop the bar
            if (settled) return;
            // An Undo is in flight: dropping the cards now would strand them
            // if the server restores the title a moment later. Wait for it.
            if (undoing) { pendingExpire = true; return; }
            settled = true;
            if (_undoPrev === expire) _undoPrev = null;
            done(); onUndo.expire();
        };
        bar.querySelector('.vdsc-undo-btn').addEventListener('click', function () {
            var button = this;
            if (button.disabled) return;
            if (timer) { clearTimeout(timer); timer = null; }
            button.disabled = true; button.textContent = 'Restoring…';
            undoing = true;
            Promise.resolve(onUndo()).then(function (saved) {
                undoing = false;
                // Note: expire() defers while undoing, so settled is always
                // false here — the only question is whether an expire was
                // deferred mid-flight (pendingExpire).
                if (saved) {
                    // Server restored the title; undo() already put the cards
                    // back. A deferred expire must NOT drop them now.
                    settled = true; pendingExpire = false;
                    if (_undoPrev === expire) _undoPrev = null;
                    done();
                    return;
                }
                if (pendingExpire) {
                    // The bar was superseded (or dismissed) mid-flight and the
                    // Undo failed: honour the deferred expire — the hide
                    // stands, so the cards are dropped for real.
                    pendingExpire = false; expire();
                    return;
                }
                button.disabled = false; button.textContent = 'Retry Undo';
                // Keep failed Undo available instead of expiring its recovery path.
                button.focus();
            });
        });
        // A failed undo used to leave a permanent "Retry Undo" bar with no
        // way off screen — the ✕ expires it like the timer would.
        bar.querySelector('.vdsc-undo-x').addEventListener('click', expire);
        timer = setTimeout(expire, 9000);
        _undoPrev = expire;
        return done;
    }

    function wireNotInterested() {
        if (state._notIntWired) return; state._notIntWired = true;
        document.addEventListener('click', function (e) {
            var b = e.target.closest('.vsr-notint'); if (!b) return;
            e.preventDefault(); e.stopPropagation();
            if (b.disabled) return;
            var kind = b.getAttribute('data-ig-kind');
            var id = parseInt(b.getAttribute('data-ig-id'), 10);
            var title = b.getAttribute('data-ig-title') || 'that title';
            var cards = occurrencesOf(kind, id);
            // Optimistic, but the cards stay in the DOM hidden until the save
            // is acknowledged, so putting them back is exact rather than a
            // guess at where they were.
            b.disabled = true;
            cards.forEach(function (c) { c.classList.add('vdsc-card-hiding'); });
            postIgnore({ action: 'add', kind: kind, tmdb_id: id, title: title,
                year: parseInt(b.getAttribute('data-ig-year'), 10) || null,
                poster: b.getAttribute('data-ig-poster') || null })
                .then(function (d) {
                    if (!d) {
                        // Put it back exactly where it was and say so. It used
                        // to vanish whatever the server answered.
                        cards.forEach(function (c) { c.classList.remove('vdsc-card-hiding'); });
                        b.disabled = false;
                        try { b.focus(); } catch (err) { /* not focusable, fine */ }
                        toast('Couldn\'t hide ' + title + '. Try again.', 'error');
                        return;
                    }
                    var undo = function () {
                        return postIgnore({ action: 'remove', kind: kind, tmdb_id: id })
                            .then(function (r) {
                                if (!r) throw new Error('Undo not saved');
                                cards.forEach(function (c) { c.classList.remove('vdsc-card-hiding'); });
                                b.disabled = false;
                                return true;
                            })
                            .catch(function () {
                                toast('Couldn\'t un-hide ' + title + '. Try Undo again.', 'error');
                                return false;
                            });
                    };
                    // Nothing left to undo: drop the tiles for real.
                    undo.expire = function () { cards.forEach(function (c) { c.remove(); }); };
                    showUndoBar(title, undo);
                })
                .catch(function () {
                    cards.forEach(function (c) { c.classList.remove('vdsc-card-hiding'); });
                    b.disabled = false;
                    try { b.focus(); } catch (err) { /* not focusable, fine */ }
                    toast('Couldn\'t hide ' + title + '. Try again.', 'error');
                });
        }, true);
    }
    function igRowHtml(it, btnLabel) {
        return '<button class="vdsc-ig-res" type="button" data-ig-kind="' + it.kind + '" data-ig-id="' + it.tmdb_id +
            '" data-ig-title="' + esc(it.title || '') + '" data-ig-year="' + (it.year || '') + '" data-ig-poster="' + esc(it.poster || '') + '">' +
            (it.poster ? '<img src="' + esc(it.poster) + '" alt="">' : '<span class="vdsc-ig-ph">' + (it.kind === 'movie' ? '🎬' : '📺') + '</span>') +
            '<span class="vdsc-ig-rn">' + esc(it.title || 'Untitled') + (it.year ? ' (' + it.year + ')' : '') + '</span>' +
            '<span class="vdsc-ig-add">' + btnLabel + '</span></button>';
    }
    function renderIgnoreList(ov) {
        var box = ov.querySelector('[data-ig-list]');
        fetch('/api/video/discover/ignore', { headers: { Accept: 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) {
                var items = (d && d.items) || [];
                if (!items.length) {
                    box.innerHTML = '<div class="vdsc-ig-empty"><div class="vdsc-ig-empty-ic">🙈</div>' +
                        '<div>Nothing hidden yet.</div><div class="vdsc-ig-empty-sub">Hover any Discover card and hit ✕, or search above to hide a title.</div></div>';
                    return;
                }
                box.innerHTML = '<div class="vdsc-ig-count">' + items.length + ' hidden</div><div class="vdsc-ig-grid">' +
                    items.map(function (it) {
                        return '<div class="vdsc-ig-card" data-ig-kind="' + it.kind + '" data-ig-id="' + it.tmdb_id + '">' +
                            (it.poster ? '<img class="vdsc-ig-poster" src="' + esc(it.poster) + '" alt="">'
                                       : '<div class="vdsc-ig-poster vdsc-ig-ph">' + (it.kind === 'movie' ? '🎬' : '📺') + '</div>') +
                            '<div class="vdsc-ig-meta"><span class="vdsc-ig-name">' + esc(it.title || 'Untitled') + '</span>' +
                            (it.year ? '<span class="vdsc-ig-yr">' + it.year + '</span>' : '') + '</div>' +
                            '<button class="vdsc-ig-remove" type="button">Un-hide</button></div>';
                    }).join('') + '</div>';
            }).catch(function () { box.innerHTML = '<div class="vdsc-ig-empty">Could not load the list.</div>'; });
    }
    function openIgnoreModal() {
        var ex = document.getElementById('vdsc-ignore-modal'); if (ex) ex.remove();
        var ov = document.createElement('div');
        ov.id = 'vdsc-ignore-modal';
        ov.className = 'vdsc-ig-overlay';
        ov.innerHTML =
            '<div class="vdsc-ig-modal" role="dialog" aria-label="Not interested list">' +
                '<div class="vdsc-ig-head"><div><div class="vdsc-ig-title">Not Interested</div>' +
                    '<div class="vdsc-ig-sub">Titles hidden from Discover — they won\'t show in any rail or recommendation.</div></div>' +
                    '<button class="vdsc-ig-close" type="button" aria-label="Close">✕</button></div>' +
                '<div class="vdsc-ig-search"><input type="text" class="vdsc-ig-input" placeholder="Search a movie or show to hide…">' +
                    '<div class="vdsc-ig-results" data-ig-results></div></div>' +
                '<div class="vdsc-ig-list" data-ig-list><div class="vdsc-ig-empty">Loading…</div></div>' +
            '</div>';
        document.body.appendChild(ov);
        requestAnimationFrame(function () { ov.classList.add('vdsc-ig-in'); });
        var close = function () { ov.classList.remove('vdsc-ig-in'); setTimeout(function () { ov.remove(); }, 180); };
        ov.addEventListener('click', function (e) { if (e.target === ov || e.target.closest('.vdsc-ig-close')) close(); });
        document.addEventListener('keydown', function esc(e) { if (e.key === 'Escape') { close(); document.removeEventListener('keydown', esc); } });

        renderIgnoreList(ov);

        var input = ov.querySelector('.vdsc-ig-input');
        var resBox = ov.querySelector('[data-ig-results]');
        var t = null;
        input.addEventListener('input', function () {
            clearTimeout(t);
            var q = input.value.trim();
            if (q.length < 2) { resBox.innerHTML = ''; return; }
            t = setTimeout(function () {
                fetch('/api/video/search?q=' + encodeURIComponent(q), { headers: { Accept: 'application/json' } })
                    .then(function (r) { return r.ok ? r.json() : null; })
                    .then(function (d) {
                        var items = ((d && d.results) || []).filter(function (x) {
                            return x.tmdb_id && (x.kind === 'movie' || x.kind === 'show');
                        }).slice(0, 8);
                        resBox.innerHTML = items.length ? items.map(function (x) { return igRowHtml(x, '+ Hide'); }).join('')
                            : '<div class="vdsc-ig-nores">No matches</div>';
                    }).catch(function () { resBox.innerHTML = ''; });
            }, 300);
        });
        resBox.addEventListener('click', function (e) {
            var b = e.target.closest('.vdsc-ig-res'); if (!b) return;
            postIgnore({ action: 'add', kind: b.getAttribute('data-ig-kind'),
                tmdb_id: parseInt(b.getAttribute('data-ig-id'), 10), title: b.getAttribute('data-ig-title'),
                year: parseInt(b.getAttribute('data-ig-year'), 10) || null, poster: b.getAttribute('data-ig-poster') || null })
                .then(function (d) {
                    if (!d) { toast('Couldn\'t hide that title. Try again.', 'error'); return; }
                    input.value = ''; resBox.innerHTML = ''; renderIgnoreList(ov);
                });
        });
        ov.querySelector('[data-ig-list]').addEventListener('click', function (e) {
            var b = e.target.closest('.vdsc-ig-remove'); if (!b) return;
            var c = b.closest('.vdsc-ig-card');
            postIgnore({ action: 'remove', kind: c.getAttribute('data-ig-kind'),
                tmdb_id: parseInt(c.getAttribute('data-ig-id'), 10) })
                .then(function (d) {
                    if (!d) { toast('Couldn\'t un-hide that title. Try again.', 'error'); return; }
                    c.style.opacity = '0'; c.style.transform = 'scale(.9)';
                    setTimeout(function () { renderIgnoreList(ov); }, 160);
                });
        });
    }

    // ── hero slideshow ────────────────────────────────────────────────────────
    function loadHero() {
        fetch('/api/video/discover/hero', { headers: { Accept: 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) { state.hero.items = (d && d.items) || []; _poolAdd(state.hero.items); renderHero(); maybeRenderStories(); })
            .catch(function () { /* hero is optional chrome */ });
    }
    function renderHero() {
        var host = $('[data-vdsc-hero]'); if (!host) return;
        var items = state.hero.items;
        if (!items.length) { host.classList.add('hidden'); return; }
        host.classList.remove('hidden');
        host.innerHTML =
            '<div class="vdsc-slides">' + items.map(function (it, i) {
                return '<div class="vdsc-slide' + (i === 0 ? ' vdsc-slide--on' : '') + '" data-vdsc-slide="' + i + '" ' +
                    'style="--vgm-h:' + hueOf(it.title) + ';' + (it.backdrop ? "background-image:url('" + esc(it.backdrop) + "')" : '') + '">' +
                    '<div class="vdsc-slide-scrim"></div></div>';
            }).join('') + '</div>' +
            '<div class="vdsc-hero-body" data-vdsc-hero-body></div>' +
            '<div class="vdsc-dots">' + items.map(function (it, i) {
                // Music-Discover parity: the dots are poster thumbs (like the
                // music side's artist avatar dots), plain dots when no poster.
                var thumb = it.poster ? ' vdsc-dot--thumb" style="background-image:url(\'' + esc(it.poster) + '\')' : '';
                return '<button class="vdsc-dot' + (i === 0 ? ' vdsc-dot--on' : '') + thumb + '" type="button" data-vdsc-go="' + i + '" aria-label="Pick ' + esc(it.title || ('slide ' + (i + 1))) + '"></button>';
            }).join('') + '</div>' +
            '<button class="vdsc-hero-picks" type="button" data-vdsc-picks>See all picks <span aria-hidden="true">→</span></button>' +
            '<button class="vdsc-hero-nav vdsc-hero-nav--prev" type="button" data-vdsc-prev aria-label="Previous title">‹</button>' +
            '<button class="vdsc-hero-nav vdsc-hero-nav--next" type="button" data-vdsc-next aria-label="Next title">›</button>';
        state.hero.idx = 0;
        paintHeroBody();
        startHeroTimer();
    }
    // Ambient wash crossfade: two hue layers (::before/::after) alternate so the
    // background melts from one hero title's color into the next. The incoming
    // layer fades in over 1.6s; the outgoing one is hidden only after it is
    // fully covered, so there is never a snap.
    var _ambFlip = false;
    function paintAmbient(hue) {
        var pageEl = $('[data-vdsc-page]'); if (!pageEl) return;
        _ambFlip = !_ambFlip;
        pageEl.style.setProperty(_ambFlip ? '--vdsc-amb-a' : '--vdsc-amb-b', hue);
        var amb = $('[data-vdsc-amb]'); if (!amb) return;
        amb.classList.add('vdsc-amb--on');
        amb.classList.remove('vdsc-amb--a', 'vdsc-amb--b');
        void amb.offsetWidth;   // reflow so the opacity transition always runs
        amb.classList.add(_ambFlip ? 'vdsc-amb--a' : 'vdsc-amb--b');
    }
    function paintHeroBody() {
        var body = $('[data-vdsc-hero-body]'); if (!body) return;
        var it = state.hero.items[state.hero.idx]; if (!it) return;
        var owned = it.library_id != null;
        var source = owned ? 'library' : 'tmdb';
        var id = owned ? it.library_id : it.tmdb_id;
        var meta = [it.kind === 'movie' ? 'Movie' : it.anime ? 'Anime series' : 'TV Series', it.year,
            it.rating ? '★ ' + (Math.round(it.rating * 10) / 10) : null,
            owned ? 'In your library' : null].filter(Boolean);
        var hue = hueOf(it.title);
        // Set on the hero host (not just the body) so the dots, scrims and
        // eyebrow — all children of the host — inherit the per-title hue.
        var heroEl = $('[data-vdsc-hero]'); if (heroEl) heroEl.style.setProperty('--vgm-h', hue);
        body.style.setProperty('--vgm-h', hue);
        paintAmbient(hue);   // crossfading background wash
        // Netflix-style billboard: the TMDB wordmark logo when the title has
        // one (backend enriches hero items), text falls back. Alt carries the
        // title so a broken logo image still reads.
        var titleHtml = it.logo
            ? '<img class="vdsc-hero-logo" src="' + esc(it.logo) + '" alt="' + esc(it.title) + '" ' +
              'onerror="this.outerHTML=\'<h2 class=&quot;vdsc-hero-title&quot;>' + esc(it.title) + '</h2>\'">'
            : '<h2 class="vdsc-hero-title">' + esc(it.title) + '</h2>';
        body.innerHTML =
            (owned ? '' :
            '<div class="vdsc-hero-eyebrow"><span class="vdsc-hero-eyebrow-dot" aria-hidden="true"></span>' +
            '#' + (state.hero.idx + 1) + ' Trending now</div>') +
            titleHtml +
            '<div class="vdsc-hero-meta">' + meta.map(function (m) {
                return '<span class="vdsc-hero-meta-item">' + esc(m) + '</span>'; }).join('') + '</div>' +
            (it.overview ? '<p class="vdsc-hero-ov">' + esc(it.overview) + '</p>' : '') +
            '<div class="vdsc-hero-actions">' +
            '<button class="discog-submit-btn vdsc-hero-cta" type="button" ' +
            'data-vsr-open="' + it.kind + '" data-vsr-source="' + source + '" data-vsr-id="' + id + '">' +
            '<span class="discog-submit-text">More info</span></button>' +
            '<button class="vdsc-hero-trailer" type="button" data-vdsc-trailer ' +
            'data-kind="' + it.kind + '" data-tmdb="' + it.tmdb_id + '" data-title="' + esc(it.title) + '">' +
            '<span class="vdsc-tr-ic" aria-hidden="true">▶</span> Trailer</button>' +
            (!owned && window.VideoGet
                ? '<button class="vdsc-hero-trailer vdsc-hero-add" type="button" data-vdsc-hero-add ' +
                  'data-kind="' + it.kind + '" data-tmdb="' + it.tmdb_id + '" data-title="' + esc(it.title) + '">' +
                  '<span aria-hidden="true">＋</span> Wishlist</button>'
                : '') +
            '</div>';
        // The CTA needs to know if this title is ALREADY wishlisted ("✓ In
        // Wishlist" instead of offering an add that would no-op).
        if (window.VideoTitleStatus) VideoTitleStatus.hydrate(body);
        preloadNextHero();
    }
    // Decode the NEXT slide's backdrop while the current one shows, so the
    // crossfade never lands on an un-loaded image.
    function preloadNextHero() {
        var items = state.hero.items;
        if (items.length < 2) return;
        var next = items[(state.hero.idx + 1) % items.length];
        if (next && next.backdrop && !next._pre) {
            next._pre = 1;
            var img = new Image();
            img.src = next.backdrop;
        }
    }
    function goHero(i) {
        var items = state.hero.items; if (!items.length) return;
        state.hero.idx = (i + items.length) % items.length;
        var slides = document.querySelectorAll('[data-vdsc-slide]');
        for (var s = 0; s < slides.length; s++) slides[s].classList.toggle('vdsc-slide--on', s === state.hero.idx);
        var dots = document.querySelectorAll('[data-vdsc-go]');
        for (var d = 0; d < dots.length; d++) dots[d].classList.toggle('vdsc-dot--on', d === state.hero.idx);
        paintHeroBody();
    }
    function startHeroTimer() {
        stopHeroTimer();
        if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
        if (state.hero.items.length < 2) return;
        state.hero.timer = setInterval(function () { goHero(state.hero.idx + 1); }, 6500);
    }
    function stopHeroTimer() { if (state.hero.timer) { clearInterval(state.hero.timer); state.hero.timer = null; } }

    // ── trailer lightbox (in-app YouTube embed) ───────────────────────────────
    var trailerEl = null, trKey = null;
    function closeTrailer() {
        if (!trailerEl) return;
        var el = trailerEl; trailerEl = null;
        el.classList.remove('vdsc-tr-open');
        document.body.style.removeProperty('overflow');
        if (trKey) { document.removeEventListener('keydown', trKey); trKey = null; }
        setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, 200);
        startHeroTimer();
    }
    function openTrailer(kind, tmdbId, title) {
        closeTrailer();
        stopHeroTimer();
        var ov = document.createElement('div');
        ov.className = 'vdsc-tr-overlay';
        ov.innerHTML =
            '<div class="vdsc-tr-box" role="dialog" aria-modal="true">' +
                '<button class="vdsc-tr-close" type="button" data-vdsc-tr-close aria-label="Close">&times;</button>' +
                '<div class="vdsc-tr-frame" data-vdsc-tr-frame><div class="loading-spinner"></div></div>' +
                '<div class="vdsc-tr-title">' + esc(title || '') + '</div>' +
            '</div>';
        document.body.appendChild(ov);
        document.body.style.overflow = 'hidden';
        trailerEl = ov;
        requestAnimationFrame(function () { ov.classList.add('vdsc-tr-open'); });
        ov.addEventListener('click', function (e) {
            if (e.target === ov || e.target.closest('[data-vdsc-tr-close]')) closeTrailer();
        });
        trKey = function (e) { if (e.key === 'Escape') closeTrailer(); };
        document.addEventListener('keydown', trKey);
        fetch('/api/video/discover/trailer?kind=' + encodeURIComponent(kind) + '&tmdb_id=' + encodeURIComponent(tmdbId),
              { headers: { Accept: 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) {
                if (!trailerEl) return;
                var frame = trailerEl.querySelector('[data-vdsc-tr-frame]');
                var key = d && d.trailer && d.trailer.key;
                if (!key) { if (frame) frame.innerHTML = '<div class="vdsc-tr-none">No trailer available</div>'; return; }
                if (frame) frame.innerHTML = '<iframe src="https://www.youtube.com/embed/' + encodeURIComponent(key) +
                    '?autoplay=1&rel=0" title="Trailer" frameborder="0" ' +
                    'allow="autoplay; encrypted-media; picture-in-picture" allowfullscreen></iframe>';
            })
            .catch(function () {
                var frame = trailerEl && trailerEl.querySelector('[data-vdsc-tr-frame]');
                if (frame) frame.innerHTML = '<div class="vdsc-tr-none">Couldn’t load trailer</div>';
            });
    }

    // ── "More like <owned title>" rails → the "More of what you like" group (after taste rails) ─
    function loadMoreLike() {
        var gen = state.railGen || 0;
        fetch('/api/video/discover/morelike', { headers: { Accept: 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) {
                if (gen !== (state.railGen || 0)) return;   // a newer rebuild superseded this
                var rails = (d && d.rails) || [];
                var body = $('[data-group-body="taste"]');
                if (!rails.length || !body) return;
                rails.forEach(function (rl) { _poolAdd(rl.items); });
                var html = rails.map(function (rl) {
                    return filledShelfHtml(rl.title, (rl.items || []).map(card).join(''), 'vdsc-shelf--ml');
                }).join('');
                body.insertAdjacentHTML('beforeend', html);
                revealGroup('taste');
                staggerWithin(body);
                hydrateGet(body);
                maybeRenderStories();   // throwback card may now have pool items
            })
            .catch(function () { /* personalization is best-effort */ });
    }

    // ── "What am I missing?" gaps — unfinished franchises + more from directors you own most.
    //    Fills the "Finish your collection" group (async-only; hidden until these arrive). ──
    function loadGaps() {
        var gen = state.railGen || 0;
        fetch('/api/video/discover/gaps', { headers: { Accept: 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) {
                if (gen !== (state.railGen || 0)) return;   // a newer rebuild superseded this
                var rails = (d && d.rails) || [];
                state._gapRails = rails;
                state._gapsArrived = true;
                var body = $('[data-group-body="collection"]');
                if (!rails.length || !body) { maybeRenderStories(); return; }
                rails.forEach(function (rl) { _poolAdd(rl.items); });
                var html = rails.map(function (rl) {
                    return filledShelfHtml(rl.title, (rl.items || []).map(card).join(''), 'vdsc-shelf--gap');
                }).join('');
                body.insertAdjacentHTML('beforeend', html);
                revealGroup('collection');
                staggerWithin(body);
                hydrateGet(body);
                maybeRenderStories();
            })
            .catch(function () { /* gaps are best-effort */ });
    }

    // ── "Recommended for you" — one blended wall at the top of the "For you" group ─
    function loadForYou() {
        var gen = state.railGen || 0;
        fetch('/api/video/discover/foryou', { headers: { Accept: 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) {
                if (gen !== (state.railGen || 0)) return;   // a newer rebuild superseded this
                var items = (d && d.items) || [];
                var body = $('[data-group-body="foryou"]');
                if (items.length < 6 || !body) return;
                state._foryouItems = items;
                _poolAdd(items);
                // afterbegin: sits above the (static) "On your streaming services" rail in the group.
                body.insertAdjacentHTML('afterbegin',
                    filledShelfHtml('Recommended for you', items.map(card).join(''), 'vdsc-shelf--foryou'));
                revealGroup('foryou');
                staggerWithin(body);
                hydrateGet(body);
                renderTrailerRail();
                maybeRenderStories();
            })
            .catch(function () { /* best-effort */ });
    }

    // ── story blocks (music-Discover parity) ────────────────────────────────
    // Editorial cards + a vertical trailer rail, composed from data the page
    // already fetches — no new endpoints. Each personalized loader stashes its
    // items in state._pool; maybeRenderStories fires once hero + foryou + gaps
    // have all landed (morelike/taste may join late — the throwback card is
    // optional chrome and renders only if pool items exist by then).
    function _poolAdd(items) {
        if (!items || !items.length) return;
        var pool = state._pool || (state._pool = []);
        var seen = {};
        pool.forEach(function (it) { if (it && it.tmdb_id != null) seen[it.kind + ':' + it.tmdb_id] = 1; });
        items.forEach(function (it) {
            if (!it || it.tmdb_id == null || seen[it.kind + ':' + it.tmdb_id]) return;
            seen[it.kind + ':' + it.tmdb_id] = 1;
            pool.push(it);
        });
    }
    function _storyCard(o) {
        // o: {eyebrow, eyebrowHue, title, sub, art, kind, tmdb_id, library_id, year, extraAction}
        var owned = o.library_id != null;
        var source = owned ? 'library' : 'tmdb';
        var id = owned ? o.library_id : o.tmdb_id;
        return '<article class="vdsc-story" style="--vgm-h:' + (o.eyebrowHue || hueOf(o.title)) + ';' +
            (o.art ? "background-image:url('" + esc(o.art) + "')" : '') + '">' +
            '<div class="vdsc-story-scrim" aria-hidden="true"></div>' +
            '<div class="vdsc-story-body">' +
            '<span class="vdsc-story-eyebrow"><span class="vdsc-story-eyebrow-dot" aria-hidden="true"></span>' +
            esc(o.eyebrow) + '</span>' +
            '<h3 class="vdsc-story-title">' + esc(o.title) + '</h3>' +
            (o.sub ? '<p class="vdsc-story-sub">' + esc(o.sub) + '</p>' : '') +
            '<div class="vdsc-story-actions">' +
            (o.tmdb_id != null
                ? '<button class="vdsc-hero-trailer" type="button" data-vdsc-trailer ' +
                  'data-kind="' + o.kind + '" data-tmdb="' + o.tmdb_id + '" data-title="' + esc(o.title) + '">' +
                  '<span class="vdsc-tr-ic" aria-hidden="true">▶</span> Trailer</button>'
                : '') +
            (id != null
                ? '<button class="discog-submit-btn vdsc-hero-cta" type="button" ' +
                  'data-vsr-open="' + o.kind + '" data-vsr-source="' + source + '" data-vsr-id="' + id + '">' +
                  '<span class="discog-submit-text">More info</span></button>'
                : '') +
            (o.extraAction || '') +
            '</div></div></article>';
    }
    function maybeRenderStories() {
        maybeRenderBanners();   // banners share the data trio; own done-flag
        if (state._storiesDone) return;
        var heroItems = state.hero.items || [];
        var foryou = state._foryouItems || [];
        var gapRails = state._gapRails || [];
        if (!heroItems.length || !foryou.length || !state._gapsArrived) return;   // wait for the trio
        state._storiesDone = true;
        var pool = (state._pool || []).slice();
        var cards = [];
        // 1 · New this week — the newest title across hero + for-you.
        var newest = null;
        heroItems.concat(foryou).forEach(function (it) {
            if (it && it.year && (!newest || it.year > newest.year)) newest = it;
        });
        if (newest) cards.push(_storyCard({
            eyebrow: 'NEW • ' + newest.year, eyebrowHue: hueOf(newest.title),
            title: newest.title,
            sub: (newest.kind === 'movie' ? 'New movie' : 'New series') +
                 (newest.overview ? ' — ' + newest.overview.slice(0, 90) + '…' : ''),
            art: newest.backdrop || newest.poster,
            kind: newest.kind, tmdb_id: newest.tmdb_id, library_id: newest.library_id
        }));
        // 2 · Your collection is missing — first franchise gap rail.
        var coll = null;
        gapRails.forEach(function (rl) { if (!coll && rl && rl.kind === 'collection') coll = rl; });
        if (coll) {
            var fname = String(coll.title || '').replace(/^Complete the\s+/i, '') || 'this collection';
            var n = (coll.items || []).length;
            cards.push(_storyCard({
                eyebrow: 'YOUR COLLECTION IS MISSING', eyebrowHue: 268,
                title: fname,
                sub: 'You own part of it — ' + n + (n === 1 ? ' title' : ' titles') + " you're missing.",
                art: (coll.items[0] && (coll.items[0].backdrop || coll.items[0].poster)) || null,
                kind: 'movie', tmdb_id: null, library_id: null,
                extraAction: '<button class="vdsc-btn vdsc-btn--ghost" type="button" data-vdsc-goto-collection>' +
                             'See what\u2019s missing</button>'
            }));
        }
        // 3 · Throwback — the oldest title in the pool (prefers pre-2000).
        var old = null, oldestAny = null;
        pool.forEach(function (it) {
            if (!it || !it.year) return;
            if (!oldestAny || it.year < oldestAny.year) oldestAny = it;
            if (it.year < 2000 && (!old || it.year < old.year)) old = it;
        });
        var tb = old || oldestAny;
        if (tb && (!newest || tb.tmdb_id !== newest.tmdb_id || tb.kind !== newest.kind)) cards.push(_storyCard({
            eyebrow: 'THROWBACK', eyebrowHue: 36,
            title: tb.title,
            sub: 'From ' + tb.year + ' — still holds up.',
            art: tb.backdrop || tb.poster,
            kind: tb.kind, tmdb_id: tb.tmdb_id, library_id: tb.library_id
        }));
        if (!cards.length) return;
        var row = $('[data-vdsc-stories-row]'); if (!row) return;
        row.innerHTML = cards.join('');
        var sec = $('[data-vdsc-stories]'); if (sec) sec.classList.remove('hidden');
        if (window.VideoTitleStatus) VideoTitleStatus.hydrate(row);
    }
    // ── full-width poster banners (music-Discover parity) ──────────────────
    // Same data trio as the stories; each banner is a cinematic moment between
    // rail groups. Rendered once per rail-stack build (own done-flag).
    function maybeRenderBanners() {
        if (state._bannersDone) return;
        var heroItems = state.hero.items || [];
        var foryou = state._foryouItems || [];
        var gapRails = state._gapRails || [];
        if (!heroItems.length || !foryou.length || !state._gapsArrived) return;
        state._bannersDone = true;
        renderSagaBanner(gapRails);
        renderFreshBanner(heroItems.concat(foryou));
        observeBanners();
    }
    function _bannerShell(label, art, marquee, eyebrow, title, sub, cta) {
        var mq = esc((marquee + ' \u2022 ').repeat(3));
        return '<section class="vdsc-banner" aria-label="' + esc(label) + '">' +
            (art ? '<div class="vdsc-banner-art" style="background-image:url(\'' + esc(art) + '\')" aria-hidden="true"></div>' : '') +
            '<div class="vdsc-banner-scrim" aria-hidden="true"></div>' +
            '<div class="vdsc-banner-marquee" aria-hidden="true"><span>' + mq + '</span><span>' + mq + '</span></div>' +
            '<div class="vdsc-banner-body">' +
            '<span class="vdsc-banner-eyebrow">' + esc(eyebrow) + '</span>' +
            '<h3 class="vdsc-banner-title">' + title + '</h3>' +
            (sub ? '<p class="vdsc-banner-sub">' + sub + '</p>' : '') +
            cta +
            '</div></section>';
    }
    // "Complete the saga" — first franchise gap, after the collection group.
    function renderSagaBanner(gapRails) {
        var slot = document.querySelector('[data-vdsc-banner-slot="saga"]'); if (!slot) return;
        var coll = null;
        gapRails.forEach(function (rl) { if (!coll && rl && rl.kind === 'collection') coll = rl; });
        if (!coll || !(coll.items || []).length) return;
        var fname = String(coll.title || '').replace(/^Complete the\s+/i, '') || 'this collection';
        var n = coll.items.length;
        var art = null;
        for (var i = 0; i < coll.items.length; i++) {
            var a = coll.items[i].backdrop || coll.items[i].poster;
            if (a) { art = a; break; }
        }
        slot.innerHTML = _bannerShell(
            'Complete the saga', art, 'Complete the saga',
            'Your collection is incomplete', esc(fname),
            'You own part of it \u2014 <strong>' + n + (n === 1 ? ' title' : ' titles') +
                '</strong> you don\u2019t own yet.',
            '<button class="vdsc-btn" type="button" data-vdsc-goto-collection>See what\u2019s missing</button>'
        );
    }
    // "Fresh this week" — newest titles across hero + for-you, after the new group.
    function renderFreshBanner(items) {
        var slot = document.querySelector('[data-vdsc-banner-slot="fresh"]'); if (!slot) return;
        var fresh = items.filter(function (it) { return it && it.year; })
            .sort(function (a, b) { return b.year - a.year; }).slice(0, 4);
        if (fresh.length < 2) return;
        var art = fresh[0].backdrop || fresh[0].poster;
        var names = fresh.map(function (it) { return it.title; }).filter(Boolean);
        var shown = names.slice(0, 3).map(esc).join(', ');
        slot.innerHTML = _bannerShell(
            'Fresh this week', art, names.join(' '),
            'New & noteworthy', 'Fresh<br>this week',
            '<strong>' + shown + '</strong>' + (names.length > 3 ? ' and more' : '') + ' just landed.',
            '<button class="vdsc-btn" type="button" data-vdsc-goto-group="new">Browse new arrivals</button>'
        );
    }
    // Reveal banners as they scroll into view (entrance + drift start together).
    function observeBanners() {
        var banners = document.querySelectorAll('.vdsc-banner:not([data-vdsc-obs])');
        if (!banners.length) return;
        var reveal = function (el) { el.classList.add('vdsc-banner--in'); };
        var i;
        if (!('IntersectionObserver' in window)) {
            for (i = 0; i < banners.length; i++) reveal(banners[i]);
            return;
        }
        var io = new IntersectionObserver(function (entries) {
            entries.forEach(function (en) {
                if (en.isIntersecting) { io.unobserve(en.target); reveal(en.target); }
            });
        }, { threshold: 0.15 });
        for (i = 0; i < banners.length; i++) {
            banners[i].setAttribute('data-vdsc-obs', '1');
            io.observe(banners[i]);
        }
    }
    // ── trailer section ("Trailers" — a cinematic breather before the feed) ───
    // Each card is a link to the title's detail page; the glass play button
    // nested inside opens the trailer lightbox instead. Backdrop art (falling
    // back to the poster) gives the 16:9 cards a proper cinematic frame.
    function renderTrailerRail() {
        var items = (state._foryouItems || []).slice(0, 10);
        if (items.length < 4) return;
        var rail = $('[data-vdsc-trail-rail]'); if (!rail) return;
        rail.innerHTML = items.map(function (it, i) {
            var owned = it.library_id != null;
            var source = owned ? 'library' : 'tmdb';
            var id = owned ? it.library_id : it.tmdb_id;
            var href = '/video-detail/' + source + '/' + it.kind + '/' + id;
            var art = it.backdrop || it.poster;
            return '<a class="vdsc-trailer-card" href="' + href + '" ' +
                'data-vsr-open="' + it.kind + '" data-vsr-source="' + source + '" data-vsr-id="' + id + '" ' +
                'style="--i:' + (i < 10 ? i : 10) + '" aria-label="' + esc(it.title || '') + ' — open details">' +
                '<span class="vdsc-trailer-art"' +
                (art ? ' style="background-image:url(\'' + esc(art) + '\')"' : '') + ' aria-hidden="true">' +
                '<button class="vdsc-trailer-play" type="button" data-vdsc-trailer ' +
                'data-kind="' + it.kind + '" data-tmdb="' + it.tmdb_id + '" data-title="' + esc(it.title || '') + '" ' +
                'aria-label="Play trailer for ' + esc(it.title || '') + '">' +
                '<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true">' +
                '<path d="M8 5.5v13l11-6.5z" fill="currentColor"/></svg></button>' +
                '</span>' +
                '<span class="vdsc-trailer-body">' +
                '<span class="vdsc-trailer-eyebrow">Picked for you</span>' +
                '<span class="vdsc-trailer-title">' + esc(it.title || '') + '</span>' +
                '<span class="vdsc-trailer-meta">' + kindWord(it) +
                (it.year ? ' · ' + it.year : '') + '</span>' +
                '</span></a>';
        }).join('');
        var sec = $('[data-vdsc-trailers]'); if (sec) sec.classList.remove('hidden');
    }

    // Rebuild the whole rail stack (genre/curated shelves + the prepended personalized rows).
    // Each rebuild bumps railGen; in-flight personalized loaders from a superseded rebuild check
    // it before prepending, so rapid re-toggles can't stack duplicate "Recommended for you" rows.
    function reloadRails() {
        state.railGen = (state.railGen || 0) + 1;
        // Story blocks + trailer rail + banners are editorial — clear and rebuild with the rails.
        state._storiesDone = false; state._bannersDone = false;
        state._pool = []; state._foryouItems = [];
        state._gapRails = []; state._gapsArrived = false;
        var srow = $('[data-vdsc-stories-row]'); if (srow) srow.innerHTML = '';
        var ssec = $('[data-vdsc-stories]'); if (ssec) ssec.classList.add('hidden');
        var trl = $('[data-vdsc-trail-rail]'); if (trl) trl.innerHTML = '';
        var tsec = $('[data-vdsc-trailers]'); if (tsec) tsec.classList.add('hidden');
        renderShelves();
        loadMoreLike();
        loadGaps();
        loadForYou();
        resetExplore();   // the endless feed honours the same prefs — rebuild it too
    }
    // Coalesce rapid chip toggles (e.g. picking 3 services) into a single rebuild.
    var _reloadTimer;
    function reloadRailsSoon() {
        clearTimeout(_reloadTimer);
        _reloadTimer = setTimeout(reloadRails, 350);
    }

    // ── shelves (lazy rails) ──────────────────────────────────────────────────
    function shelfNav(seeAll) {
        return '<div class="vdsc-shelf-nav">' +
            (seeAll ? '<button class="vdsc-seeall" type="button" data-vdsc-seeall>See all</button>' : '') +
            '<button class="vdsc-arrow" type="button" data-vdsc-scroll="-1" aria-label="Scroll left">‹</button>' +
            '<button class="vdsc-arrow" type="button" data-vdsc-scroll="1" aria-label="Scroll right">›</button>' +
        '</div>';
    }
    // The skeleton has the card's shape (poster + two text lines) so the row
    // doesn't jump when the posters land.
    function skeletonHtml() {
        return '<div class="vdsc-skel" aria-hidden="true">' + Array(9).join(
            '<div class="vdsc-skel-card"><div class="vdsc-skel-poster"></div>' +
            '<div class="vdsc-skel-line"></div><div class="vdsc-skel-line vdsc-skel-line--short"></div></div>') +
            '</div>';
    }
    // A lazy rail (skeleton until scrolled into view, then filled by fillShelf).
    function lazyShelfHtml(sh) {
        var rankCls = sh.ranked ? ' vdsc-shelf--ranked' : '';
        var rankAttr = sh.ranked ? ' data-vdsc-ranked="1"' : '';
        return '<section class="vdsc-shelf' + rankCls + '"' + rankAttr + ' data-vdsc-q="' + esc(sh.q) + '" data-vdsc-title="' + esc(sh.title) + '">' +
            '<div class="vdsc-shelf-head"><h3 class="vdsc-shelf-title">' + esc(sh.title) + '</h3>' + shelfNav(true) + '</div>' +
            '<div class="vdsc-rail" data-vdsc-rail aria-busy="true">' + skeletonHtml() + '</div>' +
        '</section>';
    }
    // A pre-filled rail (async personalized rows already carry their items — no skeleton).
    function filledShelfHtml(title, itemsHtml, cls) {
        return '<section class="vdsc-shelf vdsc-shelf--in ' + cls + '" data-vdsc-loaded="1">' +
            '<div class="vdsc-shelf-head"><h3 class="vdsc-shelf-title">' + esc(title) + '</h3>' + shelfNav(false) + '</div>' +
            '<div class="vdsc-rail" data-vdsc-rail>' + itemsHtml + '</div>' +
        '</section>';
    }
    function renderShelves() {
        var host = $('[data-vdsc-shelves]'); if (!host) return;
        var sections = buildSections();
        // A sticky "jump to section" bar (Netflix/Disney pattern) — the page is a deep
        // stack of rails, so quick navigation makes it far easier to browse. Chips for
        // async-only groups (foryou/collection/taste) start hidden, revealed when filled;
        // chips for groups that prune away hide in lockstep (see reveal/pruneGroup).
        var nav = '<nav class="vdsc-jumpnav" data-vdsc-jumpnav aria-label="Jump to section">' +
            sections.map(function (sec) {
                var hideCls = sec.rails.length ? '' : ' hidden';
                return '<button class="vdsc-jump' + hideCls + '" type="button" data-jump="' +
                    sec.id + '">' + esc(sec.label) + '</button>';
            }).join('') + '</nav>';
        host.innerHTML = nav + sections.map(function (sec) {
            var rails = sec.rails.map(lazyShelfHtml).join('');
            // Groups with no static rails (async-only, e.g. gaps) start hidden — revealed when filled.
            var emptyCls = sec.rails.length ? '' : ' vdsc-group--empty';
            var html = '<section class="vdsc-group' + emptyCls + '" data-group="' + sec.id + '">' +
                '<div class="vdsc-group-head"><h2>' + esc(sec.label) + '</h2>' +
                (GROUP_SUBS[sec.id] ? '<p>' + esc(GROUP_SUBS[sec.id]) + '</p>' : '') + '</div>' +
                '<div class="vdsc-group-body" data-group-body="' + sec.id + '">' + rails + '</div>' +
            '</section>';
            // Full-width poster banners between groups (music-Discover parity) —
            // filled by maybeRenderBanners once the data trio lands.
            if (sec.id === 'new') html += '<div data-vdsc-banner-slot="fresh"></div>';
            if (sec.id === 'collection') html += '<div data-vdsc-banner-slot="saga"></div>';
            return html;
        }).join('');
        wireJumpNav(host);
        spyJumpNav(host);
        observeShelves();
    }
    // The chip for the group you're reading lights up, so the nav says where
    // you are instead of floating above the page.
    function spyJumpNav(host) {
        if (state.spy) { state.spy.disconnect(); state.spy = null; }
        var nav = $('[data-vdsc-jumpnav]', host);
        if (!nav || !('IntersectionObserver' in window)) return;
        var mark = function (id) {
            var chips = nav.querySelectorAll('[data-jump]');
            for (var i = 0; i < chips.length; i++) {
                var on = chips[i].getAttribute('data-jump') === id;
                chips[i].classList.toggle('vdsc-jump--on', on);
                if (on) {
                    chips[i].setAttribute('aria-current', 'true');
                    var c = chips[i];
                    if (c.offsetLeft < nav.scrollLeft || c.offsetLeft + c.offsetWidth > nav.scrollLeft + nav.clientWidth) {
                        try { nav.scrollTo({ left: c.offsetLeft - 16, behavior: 'smooth' }); } catch (e) { nav.scrollLeft = c.offsetLeft - 16; }
                    }
                } else chips[i].removeAttribute('aria-current');
            }
        };
        // a thin band a third of the way down the screen: whichever group crosses it is "here"
        state.spy = new IntersectionObserver(function (entries) {
            entries.forEach(function (en) { if (en.isIntersecting) mark(en.target.getAttribute('data-group')); });
        }, { rootMargin: '-30% 0px -65% 0px' });
        var groups = host.querySelectorAll('.vdsc-group');
        for (var i = 0; i < groups.length; i++) state.spy.observe(groups[i]);
    }
    // Smooth-scroll to a group when its jump chip is clicked (delegated, wired once).
    function wireJumpNav(host) {
        var nav = $('[data-vdsc-jumpnav]', host);
        if (!nav || nav.getAttribute('data-wired')) return;
        nav.setAttribute('data-wired', '1');
        nav.addEventListener('click', function (e) {
            var btn = e.target.closest('[data-jump]'); if (!btn) return;
            var g = $('[data-group="' + btn.getAttribute('data-jump') + '"]');
            if (g) { try { g.scrollIntoView({ behavior: 'smooth', block: 'start' }); } catch (x) { g.scrollIntoView(); } }
        });
    }
    // Reveal a group's header once an async loader has put rails in it (+ its jump chip).
    function revealGroup(id) {
        var g = $('[data-group="' + id + '"]');
        if (g) g.classList.remove('vdsc-group--empty');
        var chip = $('[data-jump="' + id + '"]');
        if (chip) chip.classList.remove('hidden');
    }
    // Hide a group whose body has no shelves left (every rail failed / returned nothing) + its chip.
    function pruneGroup(g) {
        if (g && !g.querySelector('.vdsc-shelf')) {
            g.classList.add('vdsc-group--empty');
            var id = g.getAttribute('data-group');
            var chip = id && $('[data-jump="' + id + '"]');
            if (chip) chip.classList.add('hidden');
        }
    }
    function observeShelves() {
        if (state.io) state.io.disconnect();
        var shelves = document.querySelectorAll('.vdsc-shelf');
        if (!('IntersectionObserver' in window)) {
            for (var i = 0; i < shelves.length; i++) fillShelf(shelves[i]);
            return;
        }
        state.io = new IntersectionObserver(function (entries) {
            entries.forEach(function (en) {
                if (en.isIntersecting) { state.io.unobserve(en.target); fillShelf(en.target); }
            });
        }, { rootMargin: '400px 0px' });
        for (var j = 0; j < shelves.length; j++) state.io.observe(shelves[j]);
    }
    function isHideOwned() {
        var h = $('[data-vdsc-hideowned]');
        return !!(h && h.checked);
    }
    // Tag each card with its index so the CSS cascade reveals them one-by-one (not all at once).
    // Capped so a long rail's tail doesn't lag too far behind the head.
    function stagger(rail) {
        if (!rail) return;
        var c = rail.children;
        for (var i = 0; i < c.length; i++) c[i].style.setProperty('--i', i < 14 ? i : 14);
    }
    // Stagger every not-yet-tagged filled rail under a host (used by the prepended
    // personalized rows, which render their cards inline rather than via fillShelf).
    function staggerWithin(host) {
        if (!host) return;
        var rails = host.querySelectorAll('.vdsc-shelf--in .vdsc-rail');
        for (var i = 0; i < rails.length; i++) {
            if (!rails[i].getAttribute('data-stg')) { rails[i].setAttribute('data-stg', '1'); stagger(rails[i]); }
        }
    }
    function fillShelf(shelf) {
        if (!shelf || shelf.getAttribute('data-vdsc-loaded')) return;
        shelf.setAttribute('data-vdsc-loaded', '1');
        var rail = $('[data-vdsc-rail]', shelf);
        var grp = shelf.closest('.vdsc-group');
        var ranked = shelf.getAttribute('data-vdsc-ranked') === '1';
        var hideOwned = isHideOwned();
        // Normal: 2 pages (~40 items). Hiding owned: let the backend page DEEPER and drop
        // owned server-side, so a huge library's rail still fills instead of CSS-hiding to ~nothing.
        // Ranked (Top 10): a single fixed chart — never paged, capped at 10. It must ALSO honour
        // hide-owned at fetch time: the global `.vdsc-hide-owned .vsr-card--owned{display:none}`
        // rule would otherwise hide an owned card while its rank numeral stayed, leaving a gap.
        var q = shelf.getAttribute('data-vdsc-q') +
            (ranked ? (hideOwned ? '&hide_owned=1' : '')
                    : (hideOwned ? '&hide_owned=1' : '&pages=2'));
        var tries = 0;
        // Every outcome replaces the skeleton (#2158): cards, gone (an honest
        // empty row hides, its group too once nothing is left), or a short
        // "couldn't load" line with Try again. A failure gets one quiet retry
        // first, so a blip doesn't show an error at all.
        var settle = function (d) {
            if (!shelf.isConnected) return;   // a rebuild replaced this shelf
            var failed = !d || !Array.isArray(d.items);
            if (failed) {
                if (tries++ < 1) { setTimeout(attempt, SHELF_RETRY_MS); return; }
                shelfFailed(shelf);
                return;
            }
            var items = d.items;
            if (ranked) items = items.slice(0, 10);
            if (!items.length) { shelf.remove(); pruneGroup(grp); return; }   // drop empty shelves
            if (rail) {
                rail.innerHTML = ranked
                    ? items.map(function (it, i) { return rankedCard(it, i + 1); }).join('')
                    : items.map(card).join('');
                rail.removeAttribute('aria-busy');
                stagger(rail); hydrateGet(rail);
            }
            shelf.classList.add('vdsc-shelf--in');            // reveal (cards cascade via --i)
        };
        var attempt = function () {
            cachedFetch(LIST_URL + '?' + q).then(settle, function () { settle(null); });
        };
        attempt();
    }
    var SHELF_RETRY_MS = 1500;
    // A rail that couldn't load: one quiet line in place of the skeleton, so
    // the page doesn't keep a poster-tall hole, and a way to try again.
    function shelfFailed(shelf) {
        var rail = $('[data-vdsc-rail]', shelf);
        shelf.classList.add('vdsc-shelf--failed');
        if (!rail) return;
        rail.removeAttribute('aria-busy');
        rail.innerHTML = '<div class="vdsc-rail-msg" role="status"><span>Couldn\u2019t load this row.</span>' +
            '<button class="vdsc-rail-retry" type="button" data-vdsc-retry>Try again</button></div>';
    }
    function retryShelf(shelf) {
        var rail = $('[data-vdsc-rail]', shelf);
        shelf.classList.remove('vdsc-shelf--failed');
        shelf.removeAttribute('data-vdsc-loaded');
        if (rail) { rail.setAttribute('aria-busy', 'true'); rail.innerHTML = skeletonHtml(); }
        fillShelf(shelf);
    }

    // Eager tile art: the browse strip sits ABOVE the genre rails, so painting
    // on rail-load left every tile imageless. Fetch one poster per genre when
    // the strip is first seen — cachedFetch means the rail load later is free.
    // Posters are deduped across tiles: the top-popularity title often spans
    // genres (Spider-Man is Action AND Adventure AND Sci-Fi), so each tile
    // takes the first poster no earlier tile claimed.
    function paintStripTiles() {
        var tiles = Array.prototype.slice.call(
            document.querySelectorAll('[data-vdsc-tile-genre]:not([data-vdsc-painted])'));
        if (!tiles.length) return;
        var used = {};
        var jobs = tiles.map(function (tile) {
            var id = tile.getAttribute('data-vdsc-tile-genre');
            return cachedFetch(LIST_URL + '?kind=movie&genre=' + id + '&sort=popularity.desc')
                .then(function (d) { return { tile: tile, items: (d && d.items) || [] }; })
                .catch(function () { return { tile: tile, items: [] }; });
        });
        Promise.all(jobs).then(function (results) {
            results.forEach(function (r) {
                for (var j = 0; j < r.items.length; j++) {
                    var it = r.items[j];
                    var key = it && (it.tmdb_id || it.poster);
                    if (it && it.poster && key && !used[key]) {
                        used[key] = 1;
                        r.tile.setAttribute('data-vdsc-painted', '1');
                        r.tile.style.setProperty('--tile-art',
                            'url("' + String(it.poster).replace(/"/g, '%22') + '")');
                        r.tile.classList.add('vdsc-tile--art');
                        break;
                    }
                }
                // A tile whose whole list was claimed keeps its gradient.
            });
        });
    }
    // ── category / filter grid (paged) ────────────────────────────────────────
    // `browse` = opened from the tiles / Browse-all (shows the live filter bar);
    // a rail's See-all keeps its fixed query and hides the bar. Every grid
    // honours the page-wide Hide-owned preference (rails already do).
    function openCategory(title, q, browse) {
        state.mode = 'grid';
        if (isHideOwned() && q.indexOf('hide_owned=') === -1) q += '&hide_owned=1';
        // Every query gets its own generation. A response only paints if its
        // generation is still the current one, so a slow first filter can no
        // longer append its rows into the grid of the filter after it.
        state.catGen = (state.catGen || 0) + 1;
        state.cat = { title: title, q: q, page: 1, nextPage: 2, browse: !!browse,
                      gen: state.catGen,
                      paginates: !/key=trending/.test(q), busy: false, hasMore: false };
        $('[data-vdsc-shelves]').classList.add('hidden');
        var hero = $('[data-vdsc-hero]'); if (hero) hero.classList.add('hidden');
        var strip = $('[data-vdsc-browse-strip]'); if (strip) strip.classList.add('hidden');
        var bar = $('.vdsc-bar'); if (bar) bar.classList.add('hidden');
        var prefs = $('[data-vdsc-prefs]'); if (prefs) prefs.classList.add('hidden');
        var pbtn = $('[data-vdsc-prefs-open]');
        if (pbtn) { pbtn.setAttribute('aria-expanded', 'false'); pbtn.classList.remove('vdsc-btn--active'); }
        var ex = $('[data-vdsc-explore]'); if (ex) ex.hidden = true;
        var fb = $('[data-vdsc-filterbar]'); if (fb) fb.classList.toggle('hidden', !browse);
        // The collapse toggle only makes sense in Browse (where the filter bar
        // shows). Reset it to expanded each time Browse opens.
        var ftog = $('[data-vdsc-filter-toggle]');
        if (ftog) {
            ftog.classList.toggle('hidden', !browse);
            if (browse) {
                var saved = '0';
                try { saved = localStorage.getItem('vdsc-filters-collapsed') || '0'; } catch (e) { /* ignore */ }
                _setFilterCollapsed(saved === '1');
            }
        }
        var wrap = $('[data-vdsc-grid-wrap]'); wrap.classList.remove('hidden');
        var ttl = $('[data-vdsc-grid-title]'); if (ttl) ttl.textContent = title;
        $('[data-vdsc-grid]').innerHTML = '';
        var gerr = $('[data-vdsc-grid-error]'); if (gerr) gerr.classList.add('hidden');
        try { wrap.scrollIntoView({ behavior: 'smooth', block: 'start' }); } catch (e) { /* ignore */ }
        loadGrid(true);
    }
    // Collapse/expand the Browse filter bar (QT3496 #1040): more grid room on
    // demand. Preference persists so it stays how you left it.
    function _setFilterCollapsed(collapsed) {
        var fb = $('[data-vdsc-filterbar]');
        var tog = $('[data-vdsc-filter-toggle]');
        var lbl = $('[data-vdsc-filter-toggle-label]');
        if (fb) fb.classList.toggle('vdsc-filterbar--collapsed', collapsed);
        if (tog) tog.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
        if (lbl) lbl.textContent = collapsed ? 'Show filters' : 'Hide filters';
        try { localStorage.setItem('vdsc-filters-collapsed', collapsed ? '1' : '0'); } catch (e) { /* ignore */ }
    }
    function _toggleFilterCollapsed() {
        var fb = $('[data-vdsc-filterbar]');
        _setFilterCollapsed(!(fb && fb.classList.contains('vdsc-filterbar--collapsed')));
    }

    function closeCategory() {
        state.mode = 'shelves';
        // Anything still in flight belongs to a grid nobody is looking at.
        state.catGen = (state.catGen || 0) + 1;
        $('[data-vdsc-grid-wrap]').classList.add('hidden');
        $('[data-vdsc-shelves]').classList.remove('hidden');
        var strip = $('[data-vdsc-browse-strip]'); if (strip) strip.classList.remove('hidden');
        var bar = $('.vdsc-bar'); if (bar) bar.classList.remove('hidden');
        var ex = $('[data-vdsc-explore]');
        if (ex && ex.getAttribute('data-started')) ex.hidden = false;
        if (state.hero.items.length) { var h = $('[data-vdsc-hero]'); if (h) h.classList.remove('hidden'); }
    }
    function loadGrid(reset) {
        var c = state.cat;
        if (c.busy) return;
        c.busy = true;
        var pageToLoad = reset ? 1 : (c.failedPage || c.nextPage);
        c.failedPage = pageToLoad; // Retry this exact page until an accepted response succeeds.
        var more = $('[data-vdsc-more]'); if (more && !reset) { more.disabled = true; more.textContent = 'Loading…'; }
        var ld = reset ? $('[data-vdsc-grid-loading]') : $('[data-vdsc-more-loading]');
        if (ld) ld.classList.remove('hidden');
        // This response belongs to THIS query. If the user changed a filter
        // while it was out, everything below is discarded.
        var mine = function () { return state.cat === c && c.gen === state.catGen; };
        cachedFetch(LIST_URL + '?' + c.q + '&page=' + pageToLoad)
            .then(function (d) {
                c.busy = false;
                if (!mine()) return;
                if (ld) ld.classList.add('hidden');
                // cachedFetch answers null for a non-OK response, so a 500 and
                // an honestly empty page look identical here. Only an array of
                // items is a real result; anything else is a failure to retry,
                // not "Nothing found".
                var failed = !d || !Array.isArray(d.items);
                var items = failed ? [] : d.items;
                if (!failed) {
                    var grid = $('[data-vdsc-grid]');
                    if (grid) { grid.insertAdjacentHTML('beforeend', items.map(card).join('')); hydrateGet(grid); }
                }
                var empty = $('[data-vdsc-grid-empty]');
                if (empty) empty.classList.toggle('hidden', failed || !(pageToLoad === 1 && !items.length));
                var err = $('[data-vdsc-grid-error]');
                if (err) err.classList.toggle('hidden', !failed);
                if (failed) {
                    // Keep whatever is already on screen and let them retry
                    // this page; do not advance the cursor past it.
                    if (more) { more.textContent = 'Try again'; more.disabled = false; more.classList.remove('hidden'); }
                    return;
                }
                // Honest pagination: the SERVER says whether more exists and which
                // page it consumed up to (filtered fetches burn several TMDB pages
                // per response). No more ≥18-items guessing — that stopped paging
                // the moment filtering shrank a page.
                c.failedPage = null;
                c.hasMore = c.paginates && !!d.has_more;
                c.nextPage = d.next_page || (pageToLoad + 1);
                // Button is always the reliable control; the sentinel auto-loads on top.
                if (more) { more.textContent = 'Load more'; more.disabled = false; more.classList.toggle('hidden', !c.hasMore); }
                maybeAutoLoad();                                // keep filling while the sentinel stays in view
            })
            .catch(function () {
                c.busy = false;
                if (!mine()) return;
                if (ld) ld.classList.add('hidden');
                var errEl = $('[data-vdsc-grid-error]'); if (errEl) errEl.classList.remove('hidden');
                if (more) { more.textContent = 'Try again'; more.disabled = false; more.classList.remove('hidden'); }
            });
    }
    // Self-correcting infinite scroll: if the sentinel is still on-screen after a
    // load (short page), pull the next one. rAF lets the observer update first so
    // a fully-cached category doesn't load every page at once.
    function maybeAutoLoad() {
        if (!(state.mode === 'grid' && sentinelVisible && state.cat.hasMore && !state.cat.busy)) return;
        requestAnimationFrame(function () {
            if (state.mode === 'grid' && sentinelVisible && state.cat.hasMore && !state.cat.busy) loadGrid(false);
        });
    }
    function activeChipText(chipset) {
        var c = $('[data-vdsc-chipset="' + chipset + '"] .vdsc-chip--on');
        return (c && c.getAttribute('data-val')) ? c.textContent : '';
    }
    function applyFilter() {
        var s = state.sel;
        var q = ['kind=' + s.kind, 'sort=' + encodeURIComponent(s.sort)];
        var bits = [s.kind === 'show' ? 'Shows' : 'Movies'];
        if (s.genre) { q.push('genre=' + s.genre); var gn = genreName(s.kind, s.genre); if (gn) bits.push(gn); }
        if (s.providers) { q.push('providers=' + s.providers); var pn = activeChipText('providers'); if (pn) bits.push('on ' + pn); }
        if (s.decade) { q.push('decade=' + s.decade); bits.push(s.decade + 's'); }
        // Browse-all is a self-contained search: always send a language so it never silently
        // inherits the rail language preference. 'any' = show every language; a code filters.
        q.push('lang=' + (s.lang || 'any'));
        if (s.lang) { var ln = activeChipText('lang'); if (ln) bits.push(ln); }
        openCategory(bits.join(' · '), q.join('&'), true);
    }
    // Live filters: in Browse grid mode a chip/seg change re-queries immediately
    // (debounced so rapid taps coalesce) — the grid IS the result, no Apply step.
    var _filterTimer;
    function applyFilterSoon() {
        if (!(state.mode === 'grid' && state.cat.browse)) return;
        clearTimeout(_filterTimer);
        _filterTimer = setTimeout(applyFilter, 250);
    }

    // ── browse strip: gradient genre tiles + Browse all ───────────────────────
    function renderBrowseStrip() {
        var strip = $('[data-vdsc-browse-strip]'); if (!strip) return;
        var tiles = GENRE_RAILS.map(function (name) {
            var gm = idMap(state.genres.movie);
            var id = gm[name.toLowerCase()];
            if (id == null) return '';
            var c = GENRE_COLORS[name.toLowerCase()] || '99, 102, 241';
            return '<button class="vdsc-tile" type="button" data-vdsc-tile-genre="' + id + '" ' +
                'data-vdsc-tile-name="' + esc(name) + '" style="--c:' + c + '">' +
                '<span class="vdsc-tile-name">' + esc(name) + '</span></button>';
        }).join('');
        strip.innerHTML =
            '<div class="vdsc-strip-head"><div class="vdsc-group-head"><h2>Browse</h2>' +
            '<p>Jump into a genre, or open the full filter grid</p></div></div>' +
            '<div class="vdsc-tiles">' + tiles +
            '<button class="vdsc-tile vdsc-tile--all" type="button" data-vdsc-apply>' +
            '<span class="vdsc-tile-name">Browse all →</span></button></div>';
        // Tile art loads when the strip is first approached — not at boot, so
        // the hero and first rails win the network race.
        if ('IntersectionObserver' in window) {
            var _tio = new IntersectionObserver(function (en) {
                if (en[0].isIntersecting) { _tio.disconnect(); paintStripTiles(); }
            }, { rootMargin: '600px 0px' });
            _tio.observe(strip);
        } else paintStripTiles();
    }
    // Reflect state.sel onto the grid filter bar (used when a tile pre-selects a
    // genre, so the bar shows what the grid is actually filtered to).
    function syncFilterBar() {
        ['genre', 'providers', 'lang', 'decade'].forEach(function (cs) {
            var box = $('[data-vdsc-chipset="' + cs + '"]'); if (!box) return;
            var val = String(state.sel[cs] || '');
            box.querySelectorAll('.vdsc-chip').forEach(function (ch) {
                ch.classList.toggle('vdsc-chip--on', String(ch.getAttribute('data-val') || '') === val);
            });
        });
        ['kind', 'sort'].forEach(function (sg) {
            var box = $('[data-vdsc-seg="' + sg + '"]'); if (!box) return;
            var val = String(state.sel[sg] || '');
            box.querySelectorAll('.vdsc-seg-btn').forEach(function (b) {
                b.classList.toggle('vdsc-seg-btn--on', b.getAttribute('data-val') === val);
            });
        });
    }

    // ── endless "Keep exploring" feed (below the last rail group) ─────────────
    // Interleaved movie/show popularity pages, deduped across loads, honouring
    // the page-wide language + hide-owned preferences server-side. Driven by the
    // honest has_more/next_page contract, so it genuinely never stops until TMDB
    // does. IO sentinel with a big margin = it fills before you reach it.
    var explore = { mNext: 1, sNext: 1, mMore: true, sMore: true, busy: false, seen: {}, gen: 0 };
    function resetExplore() {
        explore = { mNext: 1, sNext: 1, mMore: true, sMore: true, busy: false,
                    seen: {}, gen: explore.gen + 1 };
        var grid = $('[data-vdsc-explore-grid]'); if (grid) grid.innerHTML = '';
        var ld = $('[data-vdsc-explore-loading]'); if (ld) ld.classList.add('hidden');
        // A prefs rebuild empties the feed while it may already be on screen —
        // the sentinel won't refire (no intersection *change* happens), so
        // resume explicitly instead of leaving "Keep exploring" empty.
        var sec = $('[data-vdsc-explore]');
        if (sec && sec.getAttribute('data-started')) loadExplore();
    }
    function startExplore() {
        var sec = $('[data-vdsc-explore]'); if (!sec) return;
        sec.hidden = false;
        sec.setAttribute('data-started', '1');
        if (!sec._io && AUTO) {
            sec._io = new IntersectionObserver(function (entries) {
                sec._vis = entries[0].isIntersecting;
                if (sec._vis) loadExplore();
            }, { rootMargin: '800px 0px' });
            sec._io.observe($('[data-vdsc-explore-sentinel]'));
        }
    }
    function loadExplore() {
        var ex = explore;
        if (ex.busy || (!ex.mMore && !ex.sMore) || state.mode !== 'shelves') return;
        ex.busy = true;
        var gen = ex.gen;
        var hide = isHideOwned() ? '&hide_owned=1' : '';
        var ld = $('[data-vdsc-explore-loading]'); if (ld) ld.classList.remove('hidden');
        var jobs = [];
        if (ex.mMore) jobs.push(cachedFetch(LIST_URL + '?kind=movie&sort=popularity.desc&page=' + ex.mNext + hide)
            .then(function (d) { return { k: 'm', d: d }; }));
        if (ex.sMore) jobs.push(cachedFetch(LIST_URL + '?kind=show&sort=popularity.desc&page=' + ex.sNext + hide)
            .then(function (d) { return { k: 's', d: d }; }));
        Promise.all(jobs).then(function (res) {
            if (gen !== explore.gen) return;   // a prefs rebuild superseded this load
            ex.busy = false;
            if (ld) ld.classList.add('hidden');
            var mItems = [], sItems = [];
            res.forEach(function (r) {
                var d = r.d || {}; var items = d.items || [];
                if (r.k === 'm') { ex.mMore = !!d.has_more; ex.mNext = d.next_page || (ex.mNext + 1); mItems = items; }
                else { ex.sMore = !!d.has_more; ex.sNext = d.next_page || (ex.sNext + 1); sItems = items; }
            });
            var out = [];
            var n = Math.max(mItems.length, sItems.length);
            for (var i = 0; i < n; i++) {
                [mItems[i], sItems[i]].forEach(function (it) {
                    if (!it) return;
                    var k = it.kind + ':' + it.tmdb_id;
                    if (explore.seen[k]) return;
                    explore.seen[k] = 1;
                    out.push(it);
                });
            }
            var grid = $('[data-vdsc-explore-grid]');
            if (grid && out.length) { grid.insertAdjacentHTML('beforeend', out.map(card).join('')); hydrateGet(grid); }
            var sec = $('[data-vdsc-explore]');
            if (sec && sec._vis && (ex.mMore || ex.sMore)) requestAnimationFrame(loadExplore);   // keep filling
        }).catch(function () { ex.busy = false; if (ld) ld.classList.add('hidden'); });
    }

    function genreName(kind, id) {
        var list = state.genres[kind] || [];
        for (var i = 0; i < list.length; i++) if (String(list[i].id) === String(id)) return list[i].name;
        return '';
    }
    function renderGenreChips() {
        var box = $('[data-vdsc-chipset="genre"]'); if (!box) return;
        box.innerHTML = '<button class="vdsc-chip vdsc-chip--reset vdsc-chip--on" type="button" data-val="">All genres</button>' +
            (state.genres[state.sel.kind] || []).map(function (g) {
                return '<button class="vdsc-chip" type="button" data-val="' + g.id + '">' + esc(g.name) + '</button>';
            }).join('');
        state.sel.genre = '';
    }
    function setActive(box, el, selector, onClass) {
        var all = box.querySelectorAll(selector);
        for (var i = 0; i < all.length; i++) all[i].classList.toggle(onClass, all[i] === el);
    }

    // ── wiring ────────────────────────────────────────────────────────────────
    function wire() {
        if (state.wired) return;
        state.wired = true;
        var page = $('[data-video-subpage="' + PAGE_ID + '"]'); if (!page) return;

        page.addEventListener('click', function (e) {
            // Trailer play buttons nest INSIDE the trailer cards' detail links —
            // check them first or the link wins and the trailer never plays.
            var trbtn = e.target.closest('[data-vdsc-trailer]');
            if (trbtn) {
                e.preventDefault();
                openTrailer(trbtn.getAttribute('data-kind'), trbtn.getAttribute('data-tmdb'), trbtn.getAttribute('data-title'));
                return;
            }
            var open = e.target.closest('[data-vsr-open]');
            if (open) {
                if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
                e.preventDefault();
                var id = parseInt(open.getAttribute('data-vsr-id'), 10);
                if (isNaN(id)) return;
                document.dispatchEvent(new CustomEvent('soulsync:video-open-detail', {
                    detail: { kind: open.getAttribute('data-vsr-open'), id: id,
                              source: open.getAttribute('data-vsr-source') || 'tmdb' },
                }));
                return;
            }
            var picks = e.target.closest('[data-vdsc-picks]');
            if (picks) {
                var fy = document.querySelector('[data-group="foryou"]');
                if (fy) fy.scrollIntoView({ block: 'start', behavior: 'smooth' });
                return;
            }
            var gotoColl = e.target.closest('[data-vdsc-goto-collection]');
            if (gotoColl) {
                var cg = document.querySelector('[data-group="collection"]');
                if (cg) cg.scrollIntoView({ block: 'start', behavior: 'smooth' });
                return;
            }
            var gotoGroup = e.target.closest('[data-vdsc-goto-group]');
            if (gotoGroup) {
                var gg = document.querySelector('[data-group="' + gotoGroup.getAttribute('data-vdsc-goto-group') + '"]');
                if (gg) gg.scrollIntoView({ block: 'start', behavior: 'smooth' });
                return;
            }
            var heroAdd = e.target.closest('[data-vdsc-hero-add]');
            if (heroAdd) {
                if (window.VideoGet) VideoGet.open({
                    kind: heroAdd.getAttribute('data-kind'), source: 'tmdb',
                    id: parseInt(heroAdd.getAttribute('data-tmdb'), 10),
                    title: heroAdd.getAttribute('data-title') || '' });
                return;
            }
            var prefsBtn = e.target.closest('[data-vdsc-prefs-open]');
            if (prefsBtn) {
                var pp = $('[data-vdsc-prefs]');
                if (pp) {
                    var open = pp.classList.toggle('hidden');
                    prefsBtn.setAttribute('aria-expanded', open ? 'false' : 'true');
                    prefsBtn.classList.toggle('vdsc-btn--active', !open);
                }
                return;
            }
            var tile = e.target.closest('[data-vdsc-tile-genre]');
            if (tile) {
                // A genre tile = Browse pre-filtered to that genre (movies by default).
                state.sel.genre = tile.getAttribute('data-vdsc-tile-genre');
                applyFilter();
                syncFilterBar();
                return;
            }
            var applyBtn = e.target.closest('[data-vdsc-apply]');
            if (applyBtn) { applyFilter(); syncFilterBar(); return; }
            var retry = e.target.closest('[data-vdsc-retry]');
            if (retry) {
                var rshelf = retry.closest('.vdsc-shelf');
                if (rshelf) retryShelf(rshelf);
                return;
            }
            var seeall = e.target.closest('[data-vdsc-seeall]');
            if (seeall) {
                var shelf = seeall.closest('.vdsc-shelf');
                if (shelf) openCategory(shelf.getAttribute('data-vdsc-title'), shelf.getAttribute('data-vdsc-q'));
                return;
            }
            var seg = e.target.closest('.vdsc-seg-btn');
            if (seg) {
                var sbox = seg.closest('[data-vdsc-seg]');
                var which = sbox.getAttribute('data-vdsc-seg');
                setActive(sbox, seg, '.vdsc-seg-btn', 'vdsc-seg-btn--on');
                state.sel[which] = seg.getAttribute('data-val');
                if (which === 'kind') renderGenreChips();   // genres differ by kind
                applyFilterSoon();                          // live in Browse grid mode
                return;
            }
            var chip = e.target.closest('.vdsc-chip');
            if (chip) {
                var cbox = chip.closest('[data-vdsc-chipset]');
                setActive(cbox, chip, '.vdsc-chip', 'vdsc-chip--on');
                state.sel[cbox.getAttribute('data-vdsc-chipset')] = chip.getAttribute('data-val');
                applyFilterSoon();                          // live in Browse grid mode
                return;
            }
            var arrow = e.target.closest('[data-vdsc-scroll]');
            if (arrow) {
                var rail = $('[data-vdsc-rail]', arrow.closest('.vdsc-shelf'));
                if (rail) rail.scrollBy({ left: parseInt(arrow.getAttribute('data-vdsc-scroll'), 10) * rail.clientWidth * 0.85, behavior: 'smooth' });
                return;
            }
            var dot = e.target.closest('[data-vdsc-go]');
            if (dot) { goHero(parseInt(dot.getAttribute('data-vdsc-go'), 10)); startHeroTimer(); return; }
            if (e.target.closest('[data-vdsc-prev]')) { goHero(state.hero.idx - 1); startHeroTimer(); return; }
            if (e.target.closest('[data-vdsc-next]')) { goHero(state.hero.idx + 1); startHeroTimer(); return; }
        });

        var hero = $('[data-vdsc-hero]');
        if (hero) { hero.addEventListener('mouseenter', stopHeroTimer); hero.addEventListener('mouseleave', startHeroTimer); }

        var igBtn = $('[data-vdsc-ignore-open]'); if (igBtn && !igBtn._wired) { igBtn._wired = 1; igBtn.addEventListener('click', openIgnoreModal); }
        wireNotInterested();
        var clear = $('[data-vdsc-clear]'); if (clear) clear.addEventListener('click', closeCategory);
        var ftog = $('[data-vdsc-filter-toggle]'); if (ftog) ftog.addEventListener('click', _toggleFilterCollapsed);
        var more = $('[data-vdsc-more]'); if (more) more.addEventListener('click', function () { loadGrid(false); });

        var hide = $('[data-vdsc-hideowned]');
        if (hide) {
            try { if (localStorage.getItem('vdsc_hideowned') === '1') hide.checked = true; } catch (e) { /* ignore */ }
            page.classList.toggle('vdsc-hide-owned', hide.checked);
            hide.addEventListener('change', function () {
                page.classList.toggle('vdsc-hide-owned', hide.checked);
                try { localStorage.setItem('vdsc_hideowned', hide.checked ? '1' : '0'); } catch (e) { /* ignore */ }
                reloadRails();   // rails are server-filtered now (owned + paged deeper) — rebuild
            });
        }
        // Rail language preference — multi-select chips, persisted server-side; rebuilds the rails.
        var langWrap = $('[data-vdsc-langs]');
        if (langWrap) {
            fetch('/api/video/discover/languages', { headers: { Accept: 'application/json' } })
                .then(function (r) { return r.ok ? r.json() : null; })
                .then(function (d) {
                    var set = {}; ((d && d.languages) || ['en']).forEach(function (c) { set[c] = 1; });
                    langWrap.querySelectorAll('.vdsc-lang').forEach(function (b) {
                        b.classList.toggle('vdsc-lang--on', !!set[b.getAttribute('data-lang')]);
                    });
                }).catch(function () { /* default chip state stands */ });
            langWrap.addEventListener('click', function (e) {
                var btn = e.target.closest('.vdsc-lang'); if (!btn) return;
                if (!householdPrefsEditable()) return;
                btn.classList.toggle('vdsc-lang--on');
                var langs = Array.prototype.map.call(langWrap.querySelectorAll('.vdsc-lang--on'),
                    function (b) { return b.getAttribute('data-lang'); });
                if (!langs.length) { btn.classList.add('vdsc-lang--on'); return; }   // never allow empty
                fetch('/api/video/discover/languages', {
                    method: 'POST', headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ languages: langs }),
                }).then(function () { reloadRailsSoon(); }).catch(function () { /* ignore */ });
            });
        }
        // 'My streaming services' preference — multi-select; drives the 'On your services' rail.
        var provWrap = $('[data-vdsc-myprov]');
        if (provWrap && !provWrap._wired) {
            provWrap._wired = 1;
            fetch('/api/video/discover/providers-pref', { headers: { Accept: 'application/json' } })
                .then(function (r) { return r.ok ? r.json() : null; })
                .then(function (d) {
                    var on = {}; ((d && d.providers) || []).forEach(function (c) { on[String(c)] = 1; });
                    state.myProviders = (d && d.providers) || [];
                    provWrap.querySelectorAll('.vdsc-lang').forEach(function (b) {
                        b.classList.toggle('vdsc-lang--on', !!on[b.getAttribute('data-prov')]);
                    });
                }).catch(function () { /* chips stay off */ });
            provWrap.addEventListener('click', function (e) {
                var btn = e.target.closest('.vdsc-lang'); if (!btn) return;
                if (!householdPrefsEditable()) return;
                btn.classList.toggle('vdsc-lang--on');
                var provs = Array.prototype.map.call(provWrap.querySelectorAll('.vdsc-lang--on'),
                    function (b) { return b.getAttribute('data-prov'); });
                state.myProviders = provs;
                fetch('/api/video/discover/providers-pref', {
                    method: 'POST', headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ providers: provs }),
                }).then(function () { reloadRailsSoon(); }).catch(function () { /* ignore */ });
            });
        }
        // Infinite scroll: a sentinel near the grid bottom pulls the next page.
        var sentinel = $('[data-vdsc-sentinel]');
        if (sentinel && AUTO) {
            new IntersectionObserver(function (entries) {
                sentinelVisible = entries[0].isIntersecting;
                maybeAutoLoad();
            }, { rootMargin: '600px 0px' }).observe(sentinel);
        }

        // Hero keyboard nav (←/→), but only while focus is INSIDE the hero.
        // It used to be a document handler that swallowed every arrow key on
        // the page: a rail, a chip group, a slider, all of them moved the
        // billboard instead of doing their own job.
        var heroEl = $('[data-vdsc-hero]');
        if (heroEl) {
            heroEl.addEventListener('keydown', function (e) {
                if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
                if (trailerEl || state.mode !== 'shelves' || !state.hero.items.length) return;
                var t = e.target;
                var tag = t && t.tagName;
                if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
                if (t && t.isContentEditable) return;
                e.preventDefault();
                goHero(state.hero.idx + (e.key === 'ArrowRight' ? 1 : -1));
                startHeroTimer();
            });
            // Keyboard focus pauses the rotation, same as hover. Otherwise the
            // slide under a focused button changes out from under it.
            heroEl.addEventListener('focusin', stopHeroTimer);
            heroEl.addEventListener('focusout', function (e) {
                if (!heroEl.contains(e.relatedTarget)) startHeroTimer();
            });
        }
    }

    // the rail languages and streaming services are one setting for the
    // whole household, so only an admin changes them (the server refuses
    // anyone else). everyone else is told why the chip didn't move
    function householdPrefsEditable() {
        // currentProfile is a top-level let in init.js, read by bare name
        var cp = (typeof currentProfile !== 'undefined') ? currentProfile : null;
        if (!cp || cp.is_admin || cp.id === 1) return true;
        if (typeof showToast === 'function') {
            showToast('Only an admin can change these, they apply to everyone.', 'info');
        }
        return false;
    }

    function loadMeta() {
        var jget = function (u) { return fetch(u, { headers: { Accept: 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; }).catch(function () { return null; }); };
        Promise.all([jget('/api/video/discover/genres'), jget('/api/video/discover/taste'),
                     jget('/api/video/discover/providers-pref')])
            .then(function (res) {
                var g = res[0] || {}, t = res[1] || {};
                state.genres = { movie: g.movie || [], show: g.show || [] };
                state.taste = { movie: t.movie || [], show: t.show || [] };
                state.myProviders = (res[2] && res[2].providers) || [];
                // Genres are a static TMDB endpoint — empty means TMDB isn't set up.
                if (!state.genres.movie.length && !state.genres.show.length) { showEmpty(); return; }
                renderGenreChips();
                renderBrowseStrip();   // gradient genre tiles + Browse all
                _applyPendingBrowse();  // a detail-page genre click that arrived before genres loaded (#1042)
                renderShelves();
                loadMoreLike();   // prepend personalized 'More like…' rails when ready
                loadGaps();       // prepend 'what am I missing' (franchise + person) gap rails
                loadForYou();     // prepend the blended 'Recommended for you' wall (sits on top)
                startExplore();   // the endless feed below the last group
            });
    }
    function showEmpty() {
        var e = $('[data-vdsc-empty]'); if (e) e.classList.remove('hidden');
        // the key is an admin's to add: its own card in Settings, open
        var key = $('[data-vdsc-add-key]');
        if (key) {
            var cp = (typeof currentProfile !== 'undefined') ? currentProfile : null;
            key.classList.toggle('hidden', !!cp && !cp.is_admin && cp.id !== 1);
            key.onclick = function () {
                document.dispatchEvent(new CustomEvent('soulsync:video-navigate',
                    { detail: { page: 'video-settings', at: { tab: 'connections', view: 'services', open: 'tmdb' } } }));
            };
        }
        var b = $('[data-vdsc-browse-strip]'); if (b) b.classList.add('hidden');
        var bar = $('[data-video-subpage="' + PAGE_ID + '"] .vdsc-bar'); if (bar) bar.classList.add('hidden');
        var sh = $('[data-vdsc-shelves]'); if (sh) sh.classList.add('hidden');
        var h = $('[data-vdsc-hero]'); if (h) h.classList.add('hidden');
        var ex = $('[data-vdsc-explore]'); if (ex) ex.hidden = true;
    }
    function load() {
        if (state.loaded) return;
        state.loaded = true;
        loadHero();
        loadMeta();
    }

    function onShown(e) {
        if (!e) return;
        if (e.detail === PAGE_ID) { wire(); load(); startHeroTimer(); _applyPendingBrowse(); }
        else stopHeroTimer();   // left the page → stop the slideshow
    }

    // Cross-page browse-by-genre (#1042): a genre chip on a detail page navigates
    // here and asks to browse it. Genres may still be loading when we arrive, so
    // stash the intent and apply it once the genre list is in.
    var _pendingBrowse = null;
    function _applyPendingBrowse() {
        if (!_pendingBrowse) return;
        var kind = _pendingBrowse.kind === 'show' ? 'show' : 'movie';
        var list = state.genres[kind] || [];
        if (!list.length) return;   // genres not loaded yet; loadMeta's .then retries
        var id = idMap(list)[String(_pendingBrowse.genre || '').toLowerCase()];
        _pendingBrowse = null;
        state.sel.kind = kind;
        state.sel.genre = (id != null) ? String(id) : '';
        state.sel.decade = ''; state.sel.providers = ''; state.sel.lang = '';
        applyFilter();
        try { syncFilterBar(); } catch (e) { /* bar may not be built yet */ }
    }
    document.addEventListener('soulsync:video-discover-browse', function (e) {
        if (!e || !e.detail) return;
        _pendingBrowse = { genre: e.detail.genre, kind: e.detail.kind };
        _applyPendingBrowse();   // apply now if genres are already loaded
    });

    function init() { document.addEventListener('soulsync:video-page-shown', onShown); }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();
