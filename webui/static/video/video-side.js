/*
 * SoulSync — Video side shell controller.
 *
 * ISOLATION CONTRACT: the music side never imports or references anything here.
 * This file is a self-contained IIFE (no globals) wired entirely via
 * addEventListener (no inline onclick), so it cannot affect the music side and
 * a merge can't touch it. It only drives shared SHELL behaviour:
 *   - the Music ↔ Video header toggle (+ remembers the side in localStorage)
 *   - showing/hiding the video sidebar nav vs the music nav (CSS does the work
 *     off body[data-side]; this just flips the attribute)
 *   - a placeholder content host for the video pages (real pages land later)
 *
 * The actual video domain (data model, services, pages, DB) lives elsewhere and
 * is built on top of this shell.
 */
(function () {
    'use strict';

    // Captured at SCRIPT-EVAL time — before music's router boots (on
    // DOMContentLoaded) and may rewrite an unknown /video-detail/... URL to
    // /dashboard. This is the real path the user reloaded/deep-linked.
    var BOOT_PATH = (window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname);
    // the player app (/player) is its own full-screen app over the shell: the
    // side the manager was last on must never navigate it away.
    function onPlayerPath(path) {
        var p = (path || '').replace(/\/+$/, '');
        return p === '/player' || p.indexOf('/player/') === 0;
    }
    function onPlayerNow() {
        return onPlayerPath(window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname);
    }
    var BOOT_SEARCH = window.location.search;

    var SIDE_KEY = 'soulsync_side';
    var MUSIC_SUBTITLE = 'Music Sync & Manager';
    var AUDIO_SUBTITLE = 'Podcasts & Audiobooks';
    var VIDEO_SUBTITLE = 'Movies, TV & YouTube';
    var GAMES_SUBTITLE = 'Retro Games & Emulation';
    function sideSubtitle(side) {
        if (side === 'video') return __t('nav.side.taglineVideo', VIDEO_SUBTITLE);
        if (side === 'games') return __t('nav.side.taglineGames', GAMES_SUBTITLE);
        // music off for the server (#3051): what's left in its menu
        if (sideOffForServer('music')) return __t('nav.side.taglineAudio', AUDIO_SUBTITLE);
        return __t('common.app.tagline', MUSIC_SUBTITLE);
    }
    function drawSubtitle() {
        var subtitle = document.querySelector('.sidebar-header .app-subtitle');
        if (subtitle) subtitle.textContent = sideSubtitle(currentSide());
    }
    var DEFAULT_VIDEO_PAGE = 'video-dashboard';

    // ── URL routing — REAL links, mirroring music's /artist-detail/<source>/<id>.
    // A drill-in is a genuine <a href="/video-detail/<source>/<kind>/<id>"> so
    // reload / Back / Forward / open-in-new-tab all work. ``source`` is 'library'
    // (a video.db id) today; 'tmdb' (a search result not yet in the library) later.
    var DETAIL_BASE = '/video-detail/';
    var DETAIL_PAGES = { 'video-show-detail': 1, 'video-movie-detail': 1, 'video-person-detail': 1,
        'video-studio-detail': 1 };

    function buildDetailPath(source, kind, id) {
        return DETAIL_BASE + encodeURIComponent(source || 'library') + '/' + kind + '/' + encodeURIComponent(id);
    }
    function parseDetailPath(pathname) {
        if (!pathname || pathname.indexOf(DETAIL_BASE) !== 0) return null;
        var p = pathname.slice(DETAIL_BASE.length).split('/').filter(Boolean);
        if (p.length < 3) return null;
        var kind = p[1];
        if (kind === 'channel' || kind === 'playlist') {   // YouTube ids are strings (UC… / PL…), not numeric
            return { source: decodeURIComponent(p[0]), kind: kind, id: decodeURIComponent(p[2]) };
        }
        var id = parseInt(p[2], 10);
        if ((kind !== 'movie' && kind !== 'show' && kind !== 'person' && kind !== 'studio') || isNaN(id)) return null;
        return { source: decodeURIComponent(p[0]), kind: kind, id: id };
    }
    // Restore a detail from the URL (popstate / initial load) WITHOUT re-pushing.
    function restoreDetail(r) {
        ensureSide('video');
        document.dispatchEvent(new CustomEvent('soulsync:video-open-detail',
            { detail: { kind: r.kind, id: r.id, source: r.source, _restore: true } }));
    }

    // ── Top-level pages get a real URL too: '/' + pageId (e.g. /video-search) ──
    // Mirrors music's '/<page>' and our /video-detail/ scheme so every sidebar
    // option is deep-linkable (reload / Back / Forward / new-tab). Only a single
    // segment whose id is a real (non-detail) video page counts; detail URLs are
    // matched by parseDetailPath above and never collide.
    function isPageId(pageId) {
        if (!pageId || DETAIL_PAGES[pageId]) return false;
        for (var i = 0; i < VIDEO_PAGES.length; i++) {
            if (VIDEO_PAGES[i].id === pageId) return true;
        }
        return false;
    }
    function buildPagePath(pageId) { return '/' + pageId; }
    function parsePagePath(pathname) {
        if (!pathname) return null;
        var seg = pathname.replace(/^\/+|\/+$/g, '');
        if (!seg || seg.indexOf('/') >= 0) return null;   // single segment only
        return isPageId(seg) ? seg : null;
    }

    // ── Smart back button (mirrors music's artist-detail) ─────────────────────
    // Browser history does the real (multi-layer) navigation; this stack only
    // tracks WHERE EACH detail layer was opened FROM, so the button can label
    // itself ("← Back to Search" / "← Back to The Bear") and so backing out of
    // the first layer returns to the right page — not always the library. Each
    // entry: {type:'page', pageId} or {type:'detail', label}. The pushed history
    // state carries its layer depth so browser Back stays in sync too.
    var _backStack = [];

    function detailTitleOf(pageId) {
        if (pageId === 'video-person-detail') {
            var n = document.querySelector('[data-video-person] [data-vp-name]');
            return n ? (n.textContent || '').trim() : '';
        }
        if (pageId === 'video-studio-detail') {
            var s = document.querySelector('[data-video-studio] [data-vst-name]');
            return s ? (s.textContent || '').trim() : '';
        }
        var host = pageId === 'video-movie-detail' ? '[data-video-detail="movie"]' : '[data-video-detail="show"]';
        // a page that failed to load isn't somewhere to go back to by name
        var hostEl = document.querySelector(host);
        if (hostEl && hostEl.classList.contains('vd-page--error')) return '';
        var t = document.querySelector(host + ' [data-vd-title]');
        return t ? (t.textContent || '').trim() : '';
    }
    function currentOrigin() {
        var page = document.body.getAttribute('data-video-page');
        if (DETAIL_PAGES[page]) return { type: 'detail', label: detailTitleOf(page) };
        return { type: 'page', pageId: page };
    }
    function backLabelText() {
        var top = _backStack[_backStack.length - 1];
        if (!top) return 'Back';
        if (top.type === 'detail') return top.label ? ('Back to ' + top.label) : 'Back';
        return 'Back to ' + pageMeta(top.pageId).label;
    }
    function updateBackLabels() {
        var text = backLabelText();
        var labels = document.querySelectorAll('[data-vd-back-label]');
        for (var i = 0; i < labels.length; i++) labels[i].textContent = text;
    }
    function backFallback() {
        // No browser history to pop (deep link) — go to the recorded first origin.
        var dest = (_backStack[0] && _backStack[0].type === 'page') ? _backStack[0].pageId : 'video-library';
        _backStack = [];
        navigate(dest);
        updateBackLabels();
    }

    function onPopState() {
        var path = (window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname);
        var r = parseDetailPath(path);
        if (r) {
            // Synced to the layer depth stamped on the history entry (handles both
            // our back button and the browser's Back).
            var st = window.history.state;
            var layer = (st && st.videoDetail && st.videoDetail.layer) || _backStack.length;
            if (_backStack.length > layer) _backStack.length = layer;
            restoreDetail(r);
            updateBackLabels();
            return;
        }
        var pg = parsePagePath(path);
        if (pg) {
            // Back/Forward landed on a video page URL → ensure the video side, show
            // the page; the URL is already correct so don't re-push it.
            ensureSide('video');
            navigate(pg, 'restore');
            _backStack = [];
            updateBackLabels();
            return;
        }
        // Back/Forward onto a shared React page's video view (/wishlist?media=tv):
        // stay on the video side and mark the page. The React router already
        // shows it for this URL, so nothing is navigated or re-pushed.
        var shared = parseSharedPath(path, window.location.search);
        if (shared) {
            ensureSide('video');
            setActiveNav(shared);
            document.body.setAttribute('data-video-page', shared);
            _backStack = [];
            updateBackLabels();
            return;
        }
        // Back/Forward onto a games path (/games/* or /active-downloads?media=games):
        // stay on the games side and highlight the matching sidebar nav button.
        if (isGamesUrl(path, window.location.search)) {
            ensureSide('games');
            syncGamesNavActive();
            return;
        }
        // The URL is no longer a video or games path (Back crossed back into music). Hand the
        // side back so music's own router can show the page for this URL.
        if (document.body.getAttribute('data-side') === 'video' || document.body.getAttribute('data-side') === 'games') {
            persistSide('music');
            applySide('music');
            _backStack = [];
        }
    }

    // The video sidebar pages. Pages flagged shared: true are "same as music":
    // Help reuses the music docs page (SHARED_PAGES below); Issues has its own
    // video subpage. Import is not yet built and renders the placeholder.
    var VIDEO_PAGES = [
        { id: 'video-dashboard', label: 'Dashboard' },
        { id: 'video-search', label: 'Search' },
        { id: 'video-discover', label: 'Discover' },
        { id: 'video-library', label: 'Library' },
        { id: 'video-watchlist', label: 'Watchlist' },
        { id: 'video-wishlist', label: 'Wishlist' },
        { id: 'video-downloads', label: 'Downloads' },
        { id: 'video-requests', label: 'Requests' },
        { id: 'video-calendar', label: 'Calendar' },
        { id: 'video-automations', label: 'Automations' },
        { id: 'video-chat', label: 'Chat', shared: true },
        { id: 'video-social', label: 'Social', shared: true },
        { id: 'video-tools', label: 'Tools' },
        { id: 'video-import', label: 'Import' },
        { id: 'video-settings', label: 'Settings' },
        { id: 'video-issues', label: 'Issues', shared: true },
        { id: 'video-help', label: 'Help & Docs', shared: true },
        // Drill-in detail pages — reachable from cards, not the sidebar nav.
        { id: 'video-show-detail', label: 'Show' },
        { id: 'video-movie-detail', label: 'Movie' },
        { id: 'video-person-detail', label: 'Person' },
        { id: 'video-studio-detail', label: 'Studio' },
    ];

    // "Shared" video pages reuse the REAL music page (shown identically on the
    // video side) instead of a video subpage: video page id -> music page id. CSS
    // reveals the music page; we trigger its loader once shown. Help & Docs is the
    // same docs page as the music side (it'll host video + music docs together);
    // Settings is the shared, per-side-filtered settings page.
    // (Settings is the React /settings page on ?media=video since
    // SETTINGS_PORT.md step V4c: handed off by gotoUnifiedSettings below;
    // Chat is the React /chat page on ?media=video since its handover, handed
    // off by gotoUnifiedChat)
    var SHARED_PAGES = { 'video-help': 'help' };

    function readSide() {
        try {
            var stored = localStorage.getItem(SIDE_KEY);
            return stored === 'video' ? 'video' : stored === 'games' ? 'games' : 'music';
        } catch (e) {
            return 'music';
        }
    }

    function persistSide(side) {
        try { localStorage.setItem(SIDE_KEY, side); } catch (e) { /* ignore */ }
    }

    // the side this tab is on. the stored one is only where some tab was last,
    // so it answers for this tab before the start and never after
    function currentSide() {
        var side = document.body.getAttribute('data-side');
        return side === 'music' || side === 'video' || side === 'games' ? side : readSide();
    }
    function ensureSide(side) {
        persistSide(side);
        if (document.body.getAttribute('data-side') !== side) applySide(side);
    }

    // which side an address opens on: its own. a music address used to open on
    // whichever side was used last, so with video used last a bookmark, a
    // reload or a new tab on /library showed the video dashboard. only an
    // address that names no page is left to the last side: the bare one, and
    // the player, which covers the whole screen.
    function sideOfAddress(path, search) {
        if (isGamesUrl(path, search)) return 'games';
        var clean = (path || '').replace(/\/+$/, '');
        if (clean === '/video' || parseDetailPath(clean) || parsePagePath(clean) ||
            parseSharedPath(clean, search)) return 'video';
        // music off for the server and nothing else in its menu (#3051)
        var instead = !audioGone() ? 'music'
            : sideOffForServer('video') || !sideAllowed('video') ? 'games' : 'video';
        if (clean && !onPlayerPath(clean)) return instead;
        var last = readSide();
        // a side switched off for the server can't be where you start
        return last === 'music' || sideOffForServer(last) ? instead : last;
    }

    // the address without the folder a proxy serves us under
    function bareAddress() {
        return window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname;
    }

    function openAddress(href) {
        var router = window.SoulSyncWebRouter;
        if (router && typeof router.navigateToHref === 'function') {
            router.navigateToHref(href, { replace: true });
            return;
        }
        window.location.replace(window.SoulSyncURL ? window.SoulSyncURL.resolve(href) : href);
    }

    function audioGone() {
        var nav = window.SoulSyncProfileNav;
        return !!nav && typeof nav.audioMenuGone === 'function' && nav.audioMenuGone();
    }

    // the page of another side's menu that is this address there: /settings is
    // /video-settings, and /settings?media=games. '' when that side has none
    function twinOf(side, path) {
        var seg = (path || '').replace(/^\/+|\/+$/g, '');
        if (!seg || seg.indexOf('/') >= 0) return '';
        if (side === 'video') return isPageId('video-' + seg) ? 'video-' + seg : '';
        var link = document.querySelector('.nav-button[data-games-path^="/' + seg + '?"], '
            + '.nav-button[data-games-path="/games/' + seg + '"]');
        return link ? link.getAttribute('data-games-path') : '';
    }

    // a settings link keeps the place it names when it opens over there
    function openTwin(side, twin, search) {
        var at = {};
        if (/settings/.test(twin)) {
            new URLSearchParams(search || '').forEach(function (v, k) {
                if (k === 'tab' || k === 'view' || k === 'open') at[k] = v;
            });
        }
        if (side === 'video') { navigate(twin, 'replace', at.tab ? at : undefined); return; }
        var more = new URLSearchParams(at).toString();
        openAddress(twin + (more ? '&' + more : ''));
    }

    function pageMeta(pageId) {
        for (var i = 0; i < VIDEO_PAGES.length; i++) {
            if (VIDEO_PAGES[i].id === pageId) return VIDEO_PAGES[i];
        }
        return VIDEO_PAGES[0];
    }

    function setActiveNav(pageId) {
        var navButtons = document.querySelectorAll('.video-nav .nav-button[data-video-page]');
        for (var i = 0; i < navButtons.length; i++) {
            navButtons[i].classList.toggle(
                'active', navButtons[i].getAttribute('data-video-page') === pageId);
        }
    }

    function renderPlaceholder(slot, meta) {
        // Built from our own static constants only — no user input.
        var h2 = document.createElement('h2');
        h2.className = 'header-title';
        var span = document.createElement('span');
        span.textContent = 'Video · ' + meta.label;
        h2.appendChild(span);
        var note = document.createElement('p');
        note.className = 'video-placeholder-note';
        note.textContent = 'The ' + meta.label + ' page for the video side is coming soon.';
        slot.textContent = '';
        slot.appendChild(h2);
        slot.appendChild(note);
    }

    // the video side off for the whole server (#2783): the live answer once
    // the features load, else what the page was served with
    function sideOffForServer(side) {
        var list = null;
        try {
            var f = window.SoulSyncFeatures && window.SoulSyncFeatures.get && window.SoulSyncFeatures.get();
            list = f && f.payload && f.payload.sides_off;
        } catch (e) { /* not loaded yet */ }
        if (!list) list = window.SOULSYNC_SIDES_OFF || [];
        return list.indexOf(side) > -1;
    }
    function videoSideOff() { return sideOffForServer('video'); }

    // a link or bookmark into the video side while it's off lands here, never
    // on a blank page or an error. built from static text only.
    function showSideOff() {
        document.body.setAttribute('data-video-page', 'video-off');
        var host = document.getElementById('video-page-host');
        if (!host) return;
        var subpages = host.querySelectorAll('.video-subpage');
        for (var i = 0; i < subpages.length; i++) subpages[i].hidden = true;
        var slot = document.getElementById('video-placeholder-slot');
        if (!slot) return;
        slot.hidden = false;
        slot.textContent = '';
        var box = document.createElement('div');
        box.className = 'video-side-off';
        box.setAttribute('role', 'status');
        box.setAttribute('data-testid', 'side-turned-off');
        var h2 = document.createElement('h2');
        h2.className = 'header-title';
        var span = document.createElement('span');
        span.textContent = 'Movies & TV is turned off on this server';
        h2.appendChild(span);
        var cp = knownProfile();
        var admin = !!(cp && (cp.is_admin || cp.id === 1));
        var note = document.createElement('p');
        note.className = 'video-placeholder-note';
        note.textContent = admin
            ? 'It was turned off for everyone. Turn it back on and everything comes back as it was.'
            : 'An admin turned it off for everyone. Everything comes back as it was when it\u2019s turned on again.';
        box.appendChild(h2);
        box.appendChild(note);
        if (admin && typeof window.openFeaturePicker === 'function') {
            var btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'btn btn--primary';
            btn.textContent = 'Turn it back on';
            btn.addEventListener('click', function () { window.openFeaturePicker(); });
            box.appendChild(btn);
        }
        slot.appendChild(box);
    }

    // Per-page scroll memory: leaving a page remembers where you were, coming
    // back restores it (browse deep into the library grid → open a movie → Back
    // lands on the same row). Detail pages always REopen at the top — the same
    // subpage element is reused for every title, so a remembered offset would
    // open the NEXT movie mid-scroll. .main-content is the app's one scroller.
    var _scrollMemo = {};

    // Show one video page: reveal its built .video-subpage if one exists, else
    // fall back to the placeholder slot. Then announce it so per-page data
    // modules (e.g. video-dashboard.js) can populate themselves — they listen
    // for this event instead of being called directly, keeping each isolated.
    function showPage(pageId) {
        var meta = pageMeta(pageId);
        var scroller = document.querySelector('.main-content');
        var prevPage = document.body.getAttribute('data-video-page');
        // (only while ON the video side — after a music detour the scroller holds
        // the music page's offset, which must not overwrite the video memo)
        if (scroller && prevPage && prevPage !== meta.id &&
                document.body.getAttribute('data-side') === 'video') {
            _scrollMemo[prevPage] = scroller.scrollTop;
        }
        // Drives the CSS that reveals shared music pages (e.g. Settings) and
        // hides the video host for them.
        document.body.setAttribute('data-video-page', meta.id);

        var sharedMusicId = SHARED_PAGES[meta.id];
        if (sharedMusicId) {
            // The real music page is shown by CSS; load its data the same way a
            // music-side navigation would. (loadPageData is a shared global.)
            if (typeof loadPageData === 'function') loadPageData(sharedMusicId);
            document.dispatchEvent(new CustomEvent('soulsync:video-page-shown', { detail: meta.id }));
            return;
        }

        var host = document.getElementById('video-page-host');
        if (!host) return;
        var matched = null;
        var subpages = host.querySelectorAll('.video-subpage');
        for (var i = 0; i < subpages.length; i++) {
            var isMatch = subpages[i].getAttribute('data-video-subpage') === meta.id;
            subpages[i].hidden = !isMatch;
            if (isMatch) matched = subpages[i];
        }
        var slot = document.getElementById('video-placeholder-slot');
        if (slot) {
            slot.hidden = !!matched;
            if (!matched) renderPlaceholder(slot, meta);
        }
        if (scroller && prevPage !== meta.id) {
            scroller.scrollTop = DETAIL_PAGES[meta.id] ? 0 : (_scrollMemo[meta.id] || 0);
        }
        document.dispatchEvent(new CustomEvent('soulsync:video-page-shown', { detail: meta.id }));
    }

    // Show a page + keep the URL in sync. Detail pages own their /video-detail/
    // URL (pushed by the open-detail handler); every other page deep-links to
    // '/' + pageId. mode: undefined = push a new history entry (user nav),
    // 'replace' = swap the current entry, 'restore' = URL already correct (popstate
    // / boot) so don't touch history.
    // Same permission model as the sidebar gating (init.js): admin-only control
    // pages + per-profile allowed_pages. Guards direct-URL access, not just the nav.
    // Per-profile side access — mirrors init.js's profileAllowedSides(), local
    // so this module keeps working if load order ever changes.
    // the profile init.js loaded, else the one the server rendered into the
    // page (#2156), else null: nobody known yet
    function knownProfile() {
        var cp = (typeof currentProfile !== 'undefined') ? currentProfile : null;
        return cp || window.SOULSYNC_BOOT_PROFILE || null;
    }
    function sideAllowed(side) {
        var cp = knownProfile();
        if (!cp || cp.is_admin || cp.id === 1) return true;
        var s = (cp.allowed_sides === 'video' || cp.allowed_sides === 'both') ? cp.allowed_sides : 'music';
        return s === 'both' || s === side;
    }
    function videoPageAllowed(pageId) {
        if (!sideAllowed('video')) return false;   // whole side is off for this profile
        var cp = knownProfile();
        if (!cp || cp.is_admin || cp.id === 1) return true;
        if (pageId === 'video-help' || pageId === 'video-issues' || DETAIL_PAGES[pageId]) return true;
        if (['video-import', 'video-settings', 'video-automations'].indexOf(pageId) > -1) return false;
        // requests: profiles without download rights make them (admins passed
        // above). same rule as the sidebar, not a page toggle
        if (pageId === 'video-requests') return cp.can_download === false || cp.can_download === 0;
        var ap = cp.allowed_pages;
        return !ap || ap.indexOf(pageId) > -1;
    }
    // where a refused or unpicked video page goes (#2154): their video home,
    // else the first video page they can open. the dashboard used to be the
    // answer for everyone, and a member without it got a blank page.
    function landingPage() {
        var cp = knownProfile();
        var nav = window.SoulSyncProfileNav;
        if (!cp || !nav) return DEFAULT_VIDEO_PAGE;
        var home = String(cp.home_page || '');
        return nav.landingPage({
            home: home.indexOf('video-') === 0 ? home : '',
            isAdmin: !!cp.is_admin || cp.id === 1,
            adminPage: DEFAULT_VIDEO_PAGE,
            order: nav.VIDEO_LANDING,
            allowed: videoPageAllowed,
            hidden: nav.featureHiddenPages(),
            fallback: 'video-help',
        });
    }
    // Hand off to the unified React downloads page with its video view
    // preselected. Downloads is a shared page: the shell stays on the
    // video side and only the page's media tab is set — no side flip.
    // Routes in-app, no full reload. mode 'replace' (boot / deep link)
    // must not leave /video-downloads in history, or Back would bounce
    // straight back into this redirect.
    function gotoUnifiedDownloads(mode, extra) {
        _backStack = [];
        setActiveNav('video-downloads');
        // Reveal wiring, same mechanism showPage() drives for the legacy
        // shared pages: the attribute keys the video-side.css rules that
        // show #webui-react-root and hide the video host. Without it the
        // blanket video-side rule keeps the React root display:none and
        // the routed page renders invisibly under the stale video page.
        document.body.setAttribute('data-video-page', 'video-downloads');
        var replace = mode === 'replace' || mode === 'restore';
        // a reload or Back already on /active-downloads: the React route has the
        // url, with its view. re-navigating would drop it.
        var here = (window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname).replace(/\/+$/, '');
        if (mode === 'restore' && here === '/active-downloads') return;
        try {
            var wsr = window.SoulSyncWebRouter;
            if (wsr && typeof wsr.navigateToPage === 'function') {
                var query = { media: 'video' };
                // #2128: the Library's recycle bin button lands on the bin
                if (extra && extra.open) query.open = extra.open;
                wsr.navigateToPage('active-downloads', { query: query, replace: replace });
                // No side flip here (there was one, in #1651): flipping is
                // what stranded the side toggle — the toggle resumes the
                // active-marked page, which is this hand-off, so every
                // Video click re-ran it and bounced straight back to music
                // with no way out.
                return;
            }
        } catch (e) { /* fall through to a real redirect */ }
        var href = '/active-downloads?media=video' + (extra && extra.open ? '&open=' + extra.open : '');
        try { window.location.assign(href); }
        catch (e2) { window.location.href = href; }
    }

    // The video wishlist is the React /wishlist page on its video tabs (movies,
    // tv, youtube): the same shared-page hand-off as Downloads. The shell stays
    // on the video side, data-video-page keys the reveal css, no side flip. It
    // reopens on the tab you last had (the page remembers it for the session).
    // anime is a tab while an anime library is usable; with none the page
    // itself falls back to TV
    var VIDEO_WISHLIST_TABS = { movies: 1, tv: 1, anime: 1, youtube: 1 };
    // video pages that are really a React route on a video tab: navigate()
    // hands them off, so their /video-<page> url never stays in the bar.
    var HANDED_OFF = { 'video-wishlist': 1, 'video-downloads': 1, 'video-tools': 1, 'video-calendar': 1, 'video-dashboard': 1, 'video-automations': 1, 'video-settings': 1, 'video-chat': 1, 'video-social': 1 };
    function lastVideoWishlistTab() {
        try {
            var t = sessionStorage.getItem('soulsync.videoWishlistTab');
            return VIDEO_WISHLIST_TABS[t] ? t : 'movies';
        } catch (e) { return 'movies'; }
    }
    // A reload or deep link onto a shared React page's video view (the
    // wishlist's /wishlist?media=tv) belongs on the video side, on that page.
    // Not a bootPage: those re-assert their /video-<page> URL for 700ms, which
    // would overwrite the React URL the page lives at.
    function parseSharedPath(pathname, search) {
        var path = String(pathname || '').replace(/\/+$/, '');
        var media = null;
        try { media = new URLSearchParams(search || '').get('media'); } catch (e) { media = null; }
        // /tools?media=video is the video tools page (the music tools page on
        // its video media)
        if (path === '/tools') return media === 'video' ? 'video-tools' : null;
        // the calendar only exists on the video side
        if (path === '/calendar') return 'video-calendar';
        // /dashboard?media=video is the video dashboard (the music dashboard's
        // layout on video's data)
        if (path === '/dashboard') return media === 'video' ? 'video-dashboard' : null;
        // /automations?media=video is the video side's automations (the music
        // automations page on the rows the engine tags owned_by 'video')
        if (path === '/automations') return media === 'video' ? 'video-automations' : null;
        // /settings?media=video is the video side's settings (the one page,
        // its video sections loading on the video side)
        if (path === '/settings') return media === 'video' ? 'video-settings' : null;
        // /chat?media=video is the one chat page, opened from the video side
        if (path === '/chat') return media === 'video' ? 'video-chat' : null;
        // and friends and shared playlists, a friend's page too
        if (path === '/social' || path.indexOf('/social/') === 0) return media === 'video' ? 'video-social' : null;
        // /active-downloads?media=video is the video side's Downloads. the music
        // side's page has the same Video tab, and there it stays on music
        if (path === '/active-downloads') {
            return media === 'video' && currentSide() !== 'music' ? 'video-downloads' : null;
        }
        if (path !== '/wishlist') return null;
        if (!VIDEO_WISHLIST_TABS[media]) return null;
        try { sessionStorage.setItem('soulsync.videoWishlistTab', media); } catch (e2) { /* ignore */ }
        return 'video-wishlist';
    }

    function gotoUnifiedWishlist(mode) {
        _backStack = [];
        setActiveNav('video-wishlist');
        document.body.setAttribute('data-video-page', 'video-wishlist');
        var replace = mode === 'replace' || mode === 'restore';
        var media = lastVideoWishlistTab();
        try {
            var wsr = window.SoulSyncWebRouter;
            if (wsr && typeof wsr.navigateToPage === 'function') {
                wsr.navigateToPage('wishlist', { query: { media: media }, replace: replace });
                return;
            }
        } catch (e) { /* fall through to a real redirect */ }
        try { window.location.assign('/wishlist?media=' + media); }
        catch (e2) { window.location.href = '/wishlist?media=' + media; }
    }

    // the video tools page is the React /tools page on ?media=video: same
    // hand-off as the wishlist. the side stays video, data-video-page keys the
    // reveal css, and nothing re-asserts /video-tools over the react url.
    // job (optional) lands on that job's card: /tools?media=video&job=<id>
    function gotoUnifiedTools(mode, job) {
        _backStack = [];
        setActiveNav('video-tools');
        document.body.setAttribute('data-video-page', 'video-tools');
        var replace = mode === 'replace' || mode === 'restore';
        try {
            var wsr = window.SoulSyncWebRouter;
            if (wsr && typeof wsr.navigateToPage === 'function') {
                var query = { media: 'video' };
                if (job) query.job = job;
                wsr.navigateToPage('tools', { query: query, replace: replace });
                return;
            }
        } catch (e) { /* fall through to a real redirect */ }
        var href = '/tools?media=video' + (job ? '&job=' + encodeURIComponent(job) : '');
        try { window.location.assign(href); }
        catch (e2) { window.location.href = href; }
    }

    // the video calendar is the React /calendar page: the same hand-off as tools.
    // opts.date lands on that week, opts.ep opens that episode on arrival.
    function gotoUnifiedCalendar(mode, opts) {
        _backStack = [];
        setActiveNav('video-calendar');
        document.body.setAttribute('data-video-page', 'video-calendar');
        var replace = mode === 'replace' || mode === 'restore';
        // a reload or Back already on /calendar: the React route has the url,
        // with its view/date/ep. re-navigating would drop them.
        var here = (window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname).replace(/\/+$/, '');
        if (mode === 'restore' && here === '/calendar') return;
        var query = { media: 'video' };
        if (opts && opts.date) query.date = opts.date;
        if (opts && opts.ep != null) query.ep = String(opts.ep);
        try {
            var wsr = window.SoulSyncWebRouter;
            if (wsr && typeof wsr.navigateToPage === 'function') {
                wsr.navigateToPage('calendar', { query: query, replace: replace });
                return;
            }
        } catch (e) { /* fall through to a real redirect */ }
        var href = '/calendar?' + new URLSearchParams(query).toString();
        try { window.location.assign(href); }
        catch (e2) { window.location.href = href; }
    }
    window.videoOpenCalendar = function (opts) { gotoUnifiedCalendar('push', opts); };
    // #2128: the video Library's recycle bin button
    window.videoOpenRecycleBin = function () { gotoUnifiedDownloads('push', { open: 'recycle' }); };

    // the video dashboard is the React /dashboard page on ?media=video: the
    // same hand-off as tools and the calendar.
    function gotoUnifiedDashboard(mode) {
        _backStack = [];
        setActiveNav('video-dashboard');
        document.body.setAttribute('data-video-page', 'video-dashboard');
        var replace = mode === 'replace' || mode === 'restore';
        try {
            var wsr = window.SoulSyncWebRouter;
            if (wsr && typeof wsr.navigateToPage === 'function') {
                wsr.navigateToPage('dashboard', { query: { media: 'video' }, replace: replace });
                return;
            }
        } catch (e) { /* fall through to a real redirect */ }
        try { window.location.assign('/dashboard?media=video'); }
        catch (e2) { window.location.href = '/dashboard?media=video'; }
    }

    // the video automations are the React /automations page on ?media=video:
    // the same hand-off as the dashboard. the builder is still the shared
    // vanilla one, in this shell's own automations subpage: the React page
    // puts vauto-building on the body while it is open (see video-side.css).
    // the video side's settings are the React /settings page on ?media=video
    // (SETTINGS_PORT.md step V4c): the same hand-off as automations. The page
    // tells the video sections it was shown, as showPage did for the shared
    // vanilla page.
    // at: a place in Settings ({ tab, view, open }), without it the page itself
    function gotoUnifiedSettings(mode, at) {
        _backStack = [];
        setActiveNav('video-settings');
        document.body.setAttribute('data-video-page', 'video-settings');
        var replace = mode === 'replace' || mode === 'restore';
        var here = (window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname).replace(/\/+$/, '');
        if (mode === 'restore' && here === '/settings') return;
        var query = { media: 'video' };
        if (at && typeof at === 'object') {
            query.tab = at.tab; query.view = at.view; query.open = at.open;
        }
        try {
            var wsr = window.SoulSyncWebRouter;
            if (wsr && typeof wsr.navigateToPage === 'function') {
                wsr.navigateToPage('settings', { query: query, replace: replace });
                return;
            }
        } catch (e) { /* fall through to a real redirect */ }
        try { window.location.assign('/settings?media=video'); }
        catch (e2) { window.location.href = '/settings?media=video'; }
    }

    // chat is one page for the whole app: the React /chat page, on
    // ?media=video so the shell stays on the video side (the same hand-off as
    // settings). It used to be the music #chat-page revealed by css.
    function gotoUnifiedChat(mode) {
        _backStack = [];
        setActiveNav('video-chat');
        document.body.setAttribute('data-video-page', 'video-chat');
        var replace = mode === 'replace' || mode === 'restore';
        var here = (window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname).replace(/\/+$/, '');
        if (mode === 'restore' && here === '/chat') return;
        try {
            var wsr = window.SoulSyncWebRouter;
            if (wsr && typeof wsr.navigateToPage === 'function') {
                wsr.navigateToPage('chat', { query: { media: 'video' }, replace: replace });
                return;
            }
        } catch (e) { /* fall through to a real redirect */ }
        try { window.location.assign('/chat?media=video'); }
        catch (e2) { window.location.href = '/chat?media=video'; }
    }

    // friends, the catalog and shared links: one page for the whole app too
    function isSocialPath(path) {
        return path === '/social' || path.indexOf('/social/') === 0;
    }

    function gotoUnifiedSocial(mode) {
        _backStack = [];
        setActiveNav('video-social');
        document.body.setAttribute('data-video-page', 'video-social');
        var replace = mode === 'replace' || mode === 'restore';
        var here = (window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname).replace(/\/+$/, '');
        // a reload on a friend's page stays on it
        if (mode === 'restore' && isSocialPath(here)) return;
        try {
            var wsr = window.SoulSyncWebRouter;
            if (wsr && typeof wsr.navigateToPage === 'function') {
                wsr.navigateToPage('social', { query: { media: 'video' }, replace: replace });
                return;
            }
        } catch (e) { /* fall through to a real redirect */ }
        try { window.location.assign('/social?media=video'); }
        catch (e2) { window.location.href = '/social?media=video'; }
    }

    function gotoUnifiedAutomations(mode) {
        _backStack = [];
        setActiveNav('video-automations');
        document.body.setAttribute('data-video-page', 'video-automations');
        // a builder left open by leaving the page mid-edit must not greet the
        // next visit in place of the list
        document.body.classList.remove('vauto-building');
        var replace = mode === 'replace' || mode === 'restore';
        // a reload or Back already on /automations: the React route has the
        // url, with its view and filters. re-navigating would drop them.
        var here = (window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname).replace(/\/+$/, '');
        if (mode === 'restore' && here === '/automations') return;
        try {
            var wsr = window.SoulSyncWebRouter;
            if (wsr && typeof wsr.navigateToPage === 'function') {
                wsr.navigateToPage('automations', { query: { media: 'video' }, replace: replace });
                return;
            }
        } catch (e) { /* fall through to a real redirect */ }
        try { window.location.assign('/automations?media=video'); }
        catch (e2) { window.location.href = '/automations?media=video'; }
    }

    // a React page on its video view (/tools?media=video, /active-downloads?media=video...)
    function isGamesUrl(path, search) {
        var clean = (path || '').replace(/\/+$/, '') || '/';
        if (clean === '/games' || clean.indexOf('/games/') === 0) return true;
        var media = null;
        try { media = new URLSearchParams(search || '').get('media'); } catch (e) { media = null; }
        return (clean === '/active-downloads' || clean === '/settings' || clean === '/automations' || isSocialPath(clean)) && media === 'games';
    }

    // /video or a video page, detail or shared link (#2783)
    function isVideoSidePath() {
        var path = (window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname).replace(/\/+$/, '');
        return path === '/video' || !!parseDetailPath(path) || !!parsePagePath(path);
    }
    function isGamesPath() {
        var path = (window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname);
        return isGamesUrl(path, window.location.search);
    }

    function syncGamesNavActive(explicitHref) {
        var buttons = document.querySelectorAll('.games-nav .nav-button[data-games-path]');
        if (!buttons.length) return;
        var curPath = (window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname).replace(/\/+$/, '') || '/';
        var curSearch = window.location.search || '';
        if (explicitHref) {
            var q = explicitHref.indexOf('?');
            curPath = (q >= 0 ? explicitHref.slice(0, q) : explicitHref).replace(/\/+$/, '') || '/';
            curSearch = q >= 0 ? explicitHref.slice(q) : '';
        }
        var media = null;
        try { media = new URLSearchParams(curSearch).get('media'); } catch (e) { media = null; }
        var matched = '/games';
        if (curPath === '/active-downloads' && media === 'games') {
            matched = '/active-downloads?media=games';
        } else if (curPath === '/automations' && media === 'games') {
            matched = '/automations?media=games';
        } else if (isSocialPath(curPath) && media === 'games') {
            matched = '/social?media=games';
        } else if ((curPath === '/settings' && media === 'games') || curPath.indexOf('/games/settings') === 0) {
            matched = '/settings?media=games';
        } else if (curPath.indexOf('/games/search') === 0) {
            matched = '/games/search';
        } else if (curPath.indexOf('/games/import') === 0) {
            matched = '/games/import';
        } else if (curPath.indexOf('/games/library') === 0) {
            matched = '/games/library';
        } else if (curPath.indexOf('/games/wishlist') === 0) {
            matched = '/games/wishlist';
        } else if (curPath.indexOf('/games/watchlist') === 0) {
            matched = '/games/watchlist';
        } else if (curPath.indexOf('/games/tools') === 0 || curPath.indexOf('/games/metadata') === 0) {
            matched = '/games/tools';
        } else if (curPath.indexOf('/games/requests') === 0) {
            matched = '/games/requests';
        } else if (curPath.indexOf('/games/issues') === 0) {
            matched = '/games/issues';
        } else if (curPath.indexOf('/games/company') === 0) {
            // a studio's games, like a console's
            matched = '/games/library';
        } else if (/^\/games\/[a-z0-9_-]+(\/[^/]+)?$/i.test(curPath) && curPath.indexOf('/games/play') !== 0 && curPath.indexOf('/games/watch') !== 0) {
            // a console's page or a game's page lives in the library
            matched = '/games/library';
        }
        for (var i = 0; i < buttons.length; i++) {
            buttons[i].classList.toggle('active', buttons[i].getAttribute('data-games-path') === matched);
        }
        if (Date.now() - gamesBadgeAt > 5000) {
            gamesBadgeAt = Date.now();
            startGamesBadges();
            refreshGamesBadges();
        }
    }
    var gamesBadgeAt = 0;
    window._syncGamesNav = syncGamesNavActive;

    // the games sidebar's little numbers (wishlist, watchlist, downloads
    // moving), like the music and video sides show. polled while the games
    // sidebar is the one on screen
    var gamesBadgeTimer = null;
    // the games sidebar is on screen. asked of the nav, never of a badge: a
    // badge with nothing to count is display:none, so asking it kept every
    // games badge at 0 for good (none had a count, so none was ever fetched)
    function gamesNavShown() {
        var nav = document.querySelector('.games-nav');
        return !!(nav && nav.offsetParent && nav.querySelector('[data-games-badge]'));
    }
    function refreshGamesBadges() {
        if (!gamesNavShown() || document.hidden || window.managerCovered?.()) return;
        fetch('/api/games/nav-counts', { credentials: 'same-origin' })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) {
                if (!d) return;
                document.querySelectorAll('[data-games-badge]').forEach(function (b) {
                    var n = Number(d[b.getAttribute('data-games-badge')] || 0);
                    b.textContent = String(n);
                    b.classList.toggle('hidden', n <= 0);
                });
                // an admin's games Requests count is asks waiting on them (#2821)
                var admin = typeof currentProfile !== 'undefined' && currentProfile
                    && (currentProfile.is_admin || currentProfile.id === 1);
                if (window.reportRequestsPending) window.reportRequestsPending('games', admin ? Number(d.requests || 0) : 0);
            })
            .catch(function () { /* the badges just keep their last numbers */ });
    }
    // the repeat starts the first time the games sidebar is on screen (the
    // games nav syncing), never at load for someone on the music side
    function startGamesBadges() {
        if (gamesBadgeTimer) return;
        if (!gamesNavShown()) return;
        gamesBadgeTimer = setInterval(refreshGamesBadges, 30000);
        document.addEventListener('visibilitychange', refreshGamesBadges);
        window.addEventListener('ss:manager-covered', refreshGamesBadges);
    }
    window._refreshGamesBadges = refreshGamesBadges;

    function onSharedVideoUrl() {
        var path = (window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname).replace(/\/+$/, '');
        if (parseSharedPath(path, window.location.search)) return true;
        var media = null;
        try { media = new URLSearchParams(window.location.search).get('media'); } catch (e) { media = null; }
        return path === '/active-downloads' && media === 'video';
    }

    function navigate(pageId, mode, job) {
        // Music-only profile: there is no video page to fall back to — punt the
        // whole navigation back to the music side instead.
        if (!sideAllowed('video')) { switchSide('music', { force: true }); return; }
        if (videoSideOff()) { setActiveNav(pageId); showSideOff(); return; }
        needsScripts();
        if (!videoPageAllowed(pageId)) { pageId = landingPage(); mode = 'replace'; }
        // The music + video downloads pages are unified into the React
        // /active-downloads page — the old video shell subpage is gone, so
        // every in-shell navigation (sidebar, goto links) and every
        // /video-downloads deep link lands on the unified page's video view.
        if (pageId === 'video-downloads') { gotoUnifiedDownloads(mode); return; }
        if (pageId === 'video-wishlist') { gotoUnifiedWishlist(mode); return; }
        if (pageId === 'video-tools') { gotoUnifiedTools(mode, job); return; }
        if (pageId === 'video-calendar') { gotoUnifiedCalendar(mode); return; }
        if (pageId === 'video-dashboard') { gotoUnifiedDashboard(mode); return; }
        if (pageId === 'video-automations') { gotoUnifiedAutomations(mode); return; }
        if (pageId === 'video-settings') { gotoUnifiedSettings(mode, job); return; }
        if (pageId === 'video-chat') { gotoUnifiedChat(mode); return; }
        if (pageId === 'video-social') { gotoUnifiedSocial(mode); return; }
        setActiveNav(pageId);
        showPage(pageId);
        if (DETAIL_PAGES[pageId] || mode === 'restore') return;
        var path = buildPagePath(pageId);
        try {
            if (mode === 'replace' || (window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname) === path) {
                history.replaceState({ videoPage: pageId }, '', path);
            } else {
                history.pushState({ videoPage: pageId }, '', path);
            }
        } catch (e) { /* ignore */ }
    }

    // Flip the shell chrome to a side (data-side drives the CSS). Does NOT navigate
    // — callers decide which page to show and whether to push a URL.
    function applySide(side) {
        document.body.setAttribute('data-side', side);
        drawSubtitle();
        var toggleButtons = document.querySelectorAll('.side-toggle-btn');
        for (var i = 0; i < toggleButtons.length; i++) {
            toggleButtons[i].classList.toggle(
                'active', toggleButtons[i].getAttribute('data-side-target') === side);
        }
        // Global (music) search is hidden on the video side — recompute its
        // visibility/active state the moment the side flips.
        if (typeof _gsUpdateVisibility === 'function') _gsUpdateVisibility();
        if (side === 'games' && typeof syncGamesNavActive === 'function') syncGamesNavActive();
    }

    function switchSide(side, opts) {
        if (side === 'games') {
            // Games is its own React section, not a music/video side: it is
            // not part of the per-profile side system (sideAllowed knows only
            // music/video), so it skips that gate — the games page itself is
            // guarded by the shell bridge like every other React page.
            persistSide('games');
            applySide('games');
            if (onPlayerNow()) return;
            // its own menu went away under this page: the same page here
            var there = opts && opts.sameMenu ? twinOf('games', bareAddress()) : '';
            try {
                var gamesRouter = window.SoulSyncWebRouter;
                if (there) { openTwin('games', there, window.location.search); return; }
                if (gamesRouter && typeof gamesRouter.navigateToPage === 'function') {
                    gamesRouter.navigateToPage('games');
                    return;
                }
            } catch (e) { /* fall through to a real redirect */ }
            var gamesPath = window.SoulSyncURL && typeof window.SoulSyncURL.resolve === 'function'
                ? window.SoulSyncURL.resolve('/games') : '/games';
            try { window.location.assign(gamesPath); } catch (e2) { window.location.href = gamesPath; }
            return;
        }
        if (side !== 'music' && side !== 'video') return;
        // Per-profile side access: a profile locked to one side can't switch
        // away from it. `force` is the profile-apply path (init.js) moving the
        // user ONTO their allowed side — that's the one caller that must win.
        if (!(opts && opts.force) && !sideAllowed(side)) return;
        persistSide(side);
        applySide(side);
        // the profile-apply force switch runs on /player too: flip the chrome, stay put
        if (onPlayerNow()) return;
        // a link into a side that's off for the server stays put under the
        // music sidebar: the page there says it's turned off (#2783)
        if (side === 'music' && isGamesPath() && sideOffForServer('games')) return;
        if (side === 'music' && videoSideOff() && isVideoSidePath()) return;
        if (side === 'music' && isGamesPath()) {
            // Leaving the games section for music: games pages are React, so
            // route home through the shell router — a bare replaceState would
            // leave the games page mounted under the music chrome.
            goMusicHome();
            return;
        }
        var twin = side === 'video' && opts && opts.sameMenu ? twinOf('video', bareAddress()) : '';
        if (twin) {
            openTwin('video', twin, window.location.search);
        } else if (side === 'video') {
            // Land on the last-active video page and give it a real URL.
            var active = document.querySelector('.video-nav .nav-button[data-video-page].active');
            navigate(active ? active.getAttribute('data-video-page') : DEFAULT_VIDEO_PAGE);
        } else if (onSharedVideoUrl()) {
            // a React page on its video view stays mounted when the side flips,
            // so music would show the video page under its own sidebar. take
            // music home instead.
            goMusicHome();
        } else if (parseDetailPath((window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname)) || parsePagePath((window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname))) {
            // the shell opened straight onto a video page (a video landing, a
            // reload), so the router holds no music page to go back to: take
            // music home, as from a React video page
            var wsr = window.SoulSyncWebRouter;
            var under = wsr && typeof wsr.getRouterPath === 'function' ? wsr.getRouterPath() : '';
            if (under === '/' || parseDetailPath(under) || parsePagePath(under)) { goMusicHome(); return; }
            // Back to music from a video URL → drop it so a reload stays on music.
            try { history.replaceState(null, '', '/'); } catch (e) { /* ignore */ }
        }
    }
    // the music side's own landing, never a video page (init.js)
    function goMusicHome() {
        var home = typeof profileMusicHomePage === 'function' ? profileMusicHomePage() || 'help' : 'dashboard';
        try {
            var wsr = window.SoulSyncWebRouter;
            if (wsr && typeof wsr.navigateToPage === 'function') { wsr.navigateToPage(home); return; }
        } catch (e) { /* fall through to a real redirect */ }
        try { window.location.assign('/'); } catch (e2) { window.location.href = '/'; }
    }
    // init.js's profile-apply uses this to land single-side profiles on their side.
    window._switchAppSide = switchSide;

    // run fn once the profile is known: the server rendered it into the page,
    // or init.js has loaded it and started the app. a macrotask either way, so
    // every page module's listeners are registered first.
    function whenProfileKnown(fn) {
        if (knownProfile() || window._soulsyncAppStarted) { setTimeout(fn, 0); return; }
        window.addEventListener('ss:app-started', function () { setTimeout(fn, 0); }, { once: true });
    }

    function init() {
        // Deep-linked detail OR page path captured at eval time (music may already
        // have rewritten window.location to /dashboard by now).
        var bootDetail = parseDetailPath(BOOT_PATH);
        var bootPage = bootDetail ? null : parsePagePath(BOOT_PATH);
        var bootShared = (bootDetail || bootPage) ? null : parseSharedPath(BOOT_PATH, BOOT_SEARCH);

        var toggleButtons = document.querySelectorAll('.side-toggle-btn');
        for (var i = 0; i < toggleButtons.length; i++) {
            (function (btn) {
                btn.addEventListener('click', function () {
                    switchSide(btn.getAttribute('data-side-target'));
                });
            })(toggleButtons[i]);
        }

        var navButtons = document.querySelectorAll('.video-nav .nav-button[data-video-page]');
        for (var j = 0; j < navButtons.length; j++) {
            (function (btn) {
                btn.addEventListener('click', function (e) {
                    // Let ⌘/Ctrl/middle-click open the real href (/video-<page>) in a
                    // new tab, exactly like the music nav + the video cards.
                    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button === 1) return;
                    e.preventDefault();
                    _backStack = [];                 // sidebar nav is a fresh entry point
                    navigate(btn.getAttribute('data-video-page'));
                });
            })(navButtons[j]);
        }

        var gamesButtons = document.querySelectorAll('.games-nav .nav-button[data-games-path]');
        for (var g = 0; g < gamesButtons.length; g++) {
            (function (btn) {
                btn.addEventListener('click', function (e) {
                    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button === 1) return;
                    // the shell's own link handler (shell-bridge.js) has opened it
                    // already: opening it again was a second history entry
                    var opened = e.defaultPrevented;
                    e.preventDefault();
                    var href = btn.getAttribute('data-games-path') || '/games';
                    persistSide('games');
                    applySide('games');
                    syncGamesNavActive(href);
                    if (opened) return;
                    try {
                        var router = window.SoulSyncWebRouter;
                        if (router && typeof router.navigateToHref === 'function') {
                            router.navigateToHref(href);
                            return;
                        }
                    } catch (err) { /* fall through to location.assign */ }
                    var full = window.SoulSyncURL && typeof window.SoulSyncURL.resolve === 'function'
                        ? window.SoulSyncURL.resolve(href) : href;
                    try { window.location.assign(full); } catch (e2) { window.location.href = full; }
                });
            })(gamesButtons[g]);
        }

        // In-page jumps (e.g. dashboard Quick Action tiles) navigate the same
        // way as the sidebar nav, via data-video-goto. No inline onclick.
        var gotos = document.querySelectorAll('[data-video-goto]');
        for (var k = 0; k < gotos.length; k++) {
            (function (el) {
                el.addEventListener('click', function (e) {
                    e.preventDefault();
                    _backStack = [];                 // in-page jump is a fresh entry point
                    navigate(el.getAttribute('data-video-goto'));
                });
            })(gotos[k]);
        }

        // Jump to a top-level video page from anywhere (e.g. a "Track on Downloads"
        // button in the download modal / a detail page's live-progress chip).
        document.addEventListener('soulsync:video-navigate', function (e) {
            var pageId = e && e.detail && (e.detail.page || e.detail);
            var d = e && e.detail && typeof e.detail === 'object' ? e.detail : {};
            // a job on Tools, or a place in Settings
            if (typeof pageId === 'string') navigate(pageId, undefined, d.job || d.at || undefined);
        });

        // the studio launchers: any [data-video-overlay-studio] /
        // [data-video-collection-studio] / [data-video-poster-manager] opens its
        // editor (the tools page's studio cards carry them). the editors are
        // admin-only, so a non-admin click does nothing even if one shows.
        document.addEventListener('click', function (e) {
            var t = e.target && e.target.closest ? e.target : null;
            if (!t) return;
            var admin = !(typeof currentProfile !== 'undefined' && currentProfile && !currentProfile.is_admin);
            if (t.closest('[data-video-poster-manager]')) {
                e.preventDefault();
                var openPosters = function () { if (window.VideoPoster) window.VideoPoster.openSearch(); };
                if (!sides || sides.here('video')) openPosters();
                else sides.ready('video').then(openPosters, function () { /* said there */ });
            } else if (t.closest('[data-video-overlay-studio]')) {
                e.preventDefault();
                if (admin && window.VideoOverlayEditor) window.VideoOverlayEditor.open();
            } else if (t.closest('[data-video-collection-studio]')) {
                e.preventDefault();
                if (admin && window.VideoCollectionEditor) window.VideoCollectionEditor.open();
            }
        });

        // Drill-in: a card fires soulsync:video-open-detail {kind, id, source}. We
        // navigate to the matching detail subpage (video-detail.js loads the data)
        // and push a real URL — unless we're restoring from the URL (_restore).
        document.addEventListener('soulsync:video-open-detail', function (e) {
            var d = e && e.detail; if (!d) return;
            // Capture the origin BEFORE navigating away from the current page.
            var origin = (d._restore || d._replace) ? null : currentOrigin();
            if (d.kind === 'movie') navigate('video-movie-detail');
            else if (d.kind === 'show') navigate('video-show-detail');
            else if (d.kind === 'person') navigate('video-person-detail');
            else if (d.kind === 'studio') navigate('video-studio-detail');
            else if (d.kind === 'channel') navigate('video-show-detail');   // channels reuse the show detail page
            else if (d.kind === 'playlist') navigate('video-show-detail');   // playlists too (flat list)
            else return;
            if (d._replace) {
                // A redirect (e.g. a tmdb link that's actually owned) → replace the
                // entry being redirected FROM, keeping its layer + origin, so Back
                // doesn't bounce back onto the redirecting URL.
                var rstate = { videoDetail: { kind: d.kind, id: d.id, source: d.source || 'library',
                                              layer: _backStack.length } };
                // the season the redirected link asked for goes along
                try { history.replaceState(rstate, '', buildDetailPath(d.source, d.kind, d.id) + (window.location.search || '')); } catch (e2) { /* ignore */ }
            } else if (!d._restore) {
                _backStack.push(origin);
                var state = { videoDetail: { kind: d.kind, id: d.id, source: d.source || 'library',
                                             layer: _backStack.length } };
                // a season it was opened for stays in the address (#2716): a reload or Back lands on it
                var path = buildDetailPath(d.source, d.kind, d.id) +
                    (d.season != null && !isNaN(+d.season) ? '?season=' + (+d.season) : '');
                if ((window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname) + window.location.search !== path) history.pushState(state, '', path);
                else history.replaceState(state, '', path);
            }
            updateBackLabels();
        });

        // The detail back button is real browser Back (so it unwinds the whole
        // drill-in chain, layer by layer); only when there's no in-app history to
        // pop does it fall back to the recorded first origin.
        document.addEventListener('click', function (e) {
            var back = e.target.closest('[data-video-detail-back]');
            if (!back) return;
            e.preventDefault();
            if (window.history.length > 1 && window.history.state && window.history.state.videoDetail) {
                window.history.back();
            } else {
                backFallback();
            }
        });

        window.addEventListener('popstate', onPopState);

        var defaultNav = document.querySelector(
            '.video-nav .nav-button[data-video-page="' + DEFAULT_VIDEO_PAGE + '"]');
        if (defaultNav) defaultNav.classList.add('active');

        window.addEventListener('ss:features-changed', drawSubtitle);
        var bootSide = sideOfAddress(BOOT_PATH, BOOT_SEARCH);
        // Side access: if the profile is already known at boot (fast path),
        // land straight on the allowed side. When the profile loads later, the
        // profile-apply in init.js force-switches — this just avoids the flash.
        // (games skips the flip: sideAllowed only knows music/video.)
        if (bootSide !== 'games' && !sideAllowed(bootSide)) bootSide = bootSide === 'video' ? 'music' : 'video';
        // the player only covers the side that was used last, it is none itself
        if (!onPlayerPath(BOOT_PATH)) persistSide(bootSide);
        applySide(bootSide);

        // the bare address with games used last: its dashboard, not the music
        // one under the games menu. (video's is opened below)
        if (bootSide === 'games' && !isGamesUrl(BOOT_PATH, BOOT_SEARCH) && !onPlayerPath(BOOT_PATH)) {
            // games is all that's on (#3051): its own page for this address
            var gamesTwin = twinOf('games', BOOT_PATH);
            whenProfileKnown(function () {
                // hidden in the meantime, or somebody clicked on: leave it
                if (currentSide() !== 'games' || onPlayerNow() || isGamesPath()) return;
                try {
                    var wsr = window.SoulSyncWebRouter;
                    if (gamesTwin) { openTwin('games', gamesTwin, BOOT_SEARCH); return; }
                    if (wsr && typeof wsr.navigateToPage === 'function') wsr.navigateToPage('games', { replace: true });
                } catch (e) { /* the page under it still works */ }
            });
        }

        // On the video side without a detail deep link, show the initial page (the
        // page-path deep link if any, else the last-active/default nav). Deferred to
        // a macrotask so every page module's listeners are registered first. Only a
        // genuine page deep link re-asserts its URL against music's boot clobber;
        // the plain last-side-was-video case leaves the URL untouched (as before).
        if (bootSide === 'video' && !bootDetail && !onPlayerPath(BOOT_PATH)) {
            // no deep link: their video landing, picked once the profile is
            // known (#2154), the same page the bare address opens for them
            var bootTwin = bootPage || bootShared ? '' : twinOf('video', BOOT_PATH);
            var initialPage = bootPage || bootShared || bootTwin;
            if (initialPage) setActiveNav(initialPage);
            var pagePath = buildPagePath(initialPage);
            // A page handed off to a React route (the wishlist) lives at the
            // React url once it lands; re-asserting /video-wishlist over it sent
            // the router to an unknown path and the shell bounced the profile home.
            // a refused deep link goes to the landing page instead (#2154), so
            // only a page the profile can open gets its url re-asserted
            var reassertPage = function () {
                if (bootPage && !HANDED_OFF[initialPage] && document.body.getAttribute('data-side') === 'video' &&
                    !DETAIL_PAGES[document.body.getAttribute('data-video-page')] &&
                    videoPageAllowed(initialPage) &&
                    (window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname) !== pagePath) {
                    try { history.replaceState({ videoPage: initialPage }, '', pagePath); } catch (e) { /* ignore */ }
                }
            };
            // which page a member may open isn't known until their profile is
            // (#2154): navigating first sent them to the dashboard they don't
            // have, and the bounce left the screen blank
            whenProfileKnown(function () {
                if (!initialPage) {
                    initialPage = landingPage();
                    pagePath = buildPagePath(initialPage);
                    setActiveNav(initialPage);
                }
                reassertPage();
                if (bootTwin) openTwin('video', bootTwin, BOOT_SEARCH);
                else navigate(initialPage, 'restore');
                if (bootPage) [120, 350, 700].forEach(function (ms) { setTimeout(reassertPage, ms); });
            });
        }

        // Deep link / reload straight to a detail URL → restore it. Deferred to a
        // macrotask so EVERY script's DOMContentLoaded handler has registered
        // first (video-detail.js loads after us and must be listening for the
        // open-detail event), and so it lands AFTER music's initial routing — then
        // we re-assert the real URL it clobbered.
        if (bootDetail) {
            var bootPath = buildDetailPath(bootDetail.source, bootDetail.kind, bootDetail.id);
            var reassert = function () {
                // Re-assert the URL only while we're still showing this detail (so a
                // late async music redirect can't strand us on /dashboard) — never
                // fights real navigation away.
                if (DETAIL_PAGES[document.body.getAttribute('data-video-page')] &&
                    (window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname) !== bootPath) {
                    try { history.replaceState({ videoDetail: bootDetail }, '', bootPath); } catch (e) { /* ignore */ }
                }
            };
            setTimeout(function () {
                reassert();
                restoreDetail(bootDetail);
                [120, 350, 700].forEach(function (ms) { setTimeout(reassert, ms); });
            }, 0);
        }
    }

    // Public: open a video detail page from ANYWHERE (music or video side) —
    // e.g. the app-wide Server Activity drawer clicking through to what's playing.
    // Ensures the video side is active first (the open-detail handler only
    // navigates; it doesn't flip data-side), then drills in.
    window.SoulSyncVideo = window.SoulSyncVideo || {};
    // the sidebar's rule, for a react page linking to another video page
    // (the dashboard's Browse library, #2207)
    window.SoulSyncVideo.pageAllowed = videoPageAllowed;
    // the video page a top-level url (/video-search) opens, or null
    window.SoulSyncVideo.pageOfPath = parsePagePath;
    // open a video page from the shell (the landing, a denied page bounce):
    // onto the video side, then the page the way the sidebar opens it. the
    // boot and the root route can both ask for the same page: once is enough
    window.SoulSyncVideo.openPage = function (pageId, mode) {
        var wasVideo = document.body.getAttribute('data-side') === 'video';
        if (!wasVideo) { persistSide('video'); applySide('video'); }
        // a page handed off to a React url is handed off again, so it ends
        // up at that url whichever asked first
        if (wasVideo && !HANDED_OFF[pageId] && document.body.getAttribute('data-video-page') === pageId) {
            setActiveNav(pageId);
            return;
        }
        navigate(pageId, mode);
    };
    window.SoulSyncVideo.openDetail = function (detail) {
        if (!detail || !detail.kind) return;
        if (document.body.getAttribute('data-side') !== 'video') {
            persistSide('video'); applySide('video');
        }
        document.dispatchEvent(new CustomEvent('soulsync:video-open-detail', { detail: detail }));
    };

    // this side's own scripts (on-demand.js). opened on this side they go in
    // right here. under the player nobody sees the side: they wait until it's gone
    var sides = window.SoulSyncSides;
    if (sides) sides.off = function (side) { return sideOffForServer(side) || !sideAllowed(side); };
    function needsScripts() {
        if (sides && !sides.here('video')) sides.ready('video').catch(function () { /* said there */ });
    }
    function covered() { return onPlayerNow() || !!(window.managerCovered && window.managerCovered()); }
    // everywhere else they come once the page has been quiet for a moment, so the
    // way over here is short. never while the side is off, for everybody or for them
    function bringScripts() {
        if (!sides || sides.here('video') || videoSideOff() || !sideAllowed('video')) return;
        if (navigator.connection && navigator.connection.saveData) return;
        // the page's own covers first
        setTimeout(function () {
            (window.requestIdleCallback || setTimeout)(function () {
                if (!videoSideOff() && !covered()) sides.ready('video', true).catch(function () { /* asked for again later */ });
            }, { timeout: 5000 });
        }, 1200);
    }
    function onceQuiet() {
        whenProfileKnown(function () {
            if (document.readyState === 'complete') { bringScripts(); return; }
            window.addEventListener('load', bringScripts, { once: true });
        });
    }
    if (sides && !videoSideOff() && !onPlayerPath(BOOT_PATH) && sideOfAddress(BOOT_PATH, BOOT_SEARCH) === 'video') sides.now('video');
    else onceQuiet();
    // switched on just now, or the player went away
    window.addEventListener('ss:features-changed', onceQuiet);
    window.addEventListener('ss:manager-covered', function (e) { if (!e.detail) onceQuiet(); });

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
