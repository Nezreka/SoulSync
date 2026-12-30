/**
 * which sidebar pages a profile sees, and where it lands (#2154, #2156).
 *
 * the profile used to arrive over fetch after the sidebar had painted, so a
 * member saw the whole admin nav for a beat and then watched it shrink. the
 * server now renders the signed-in profile into the page
 * (window.SOULSYNC_BOOT_PROFILE), and this file loads right under the
 * sidebar so the nav is cut down before first paint. with no profile known
 * yet (picker, sign-in) html.nav-pending keeps the items hidden until
 * init.js applies the real one.
 *
 * the landing page lives here too, so the music shell and the video side
 * pick it the same way: their home page, else a sensible first page they can
 * open. a member never lands on a page they were refused.
 */
(function () {
    'use strict';

    // old rows still carry retired page ids
    var ALIASES = { downloads: 'search', artists: 'search', 'library-v2': 'library' };

    // where a member with no home page lands, in order. discover first: it is
    // what a request profile is for. then the sidebar's own order.
    var MUSIC_LANDING = ['discover', 'dashboard', 'sync', 'podcasts', 'audiobooks', 'search', 'watchlist',
        'wishlist', 'automations', 'active-downloads', 'library', 'stats', 'playlist-explorer', 'import'];
    var VIDEO_LANDING = ['video-discover', 'video-dashboard', 'video-search', 'video-library',
        'video-watchlist', 'video-wishlist', 'video-downloads', 'video-calendar', 'video-tools'];
    var VIDEO_ADMIN_ONLY = ['video-import', 'video-settings', 'video-automations'];
    var GAMES_ADMIN_ONLY = ['games-import', 'games-settings', 'games-automations'];
    var GAMES_PAGE_PERMS = {
        'games-dashboard': 'games.dashboard',
        'games-search': 'games.search',
        'games-library': 'games.library',
        'games-wishlist': 'games.wishlist',
        'games-watchlist': 'games.watchlist',
        'games-downloads': 'games.downloads',
        'games-tools': 'admin.games_tools',
    };

    function normalizePageId(pageId) {
        return ALIASES[pageId] || pageId;
    }

    function normalizePageList(pageIds) {
        return Array.isArray(pageIds) ? pageIds.map(normalizePageId) : pageIds;
    }

    function isRoot(profile) {
        return !!profile && (profile.id === 1 || profile.id === '1');
    }

    function canDownload(profile) {
        if (!profile || isRoot(profile)) return true;
        return profile.can_download !== false && profile.can_download !== 0;
    }

    // the server's permission map (#2166, src/shell/my-permissions.ts), once
    // it's in for this profile. null before that: the columns answer
    function livePerms(profile) {
        var p = window.SoulSyncPerms;
        if (!p || !p.live()) return null;
        var got = p.get();
        return got && String(got.profileId) === String(profile.id) ? p : null;
    }

    /** the Requests pages: admins and moderators answer them, see-everyone's
     *  reads them, and a profile that asks first makes them. a profile that
     *  can't ask for anything there has nothing to open. */
    function requestsVisible(profile, side) {
        if (!profile || profile.is_admin || isRoot(profile)) return true;
        var p = livePerms(profile);
        if (!p) return !canDownload(profile);
        if (p.on('requests.moderate') || p.on('requests.see_all')) return true;
        if (side === 'video') {
            // anime asks land on the video page too, once the anime rows count
            var anime = p.get() && p.get().anime && p.mode('anime') === 'ask';
            return p.mode('movies') === 'ask' || p.mode('tv') === 'ask' || !!anime;
        }
        // a profile whose game Gets need approval asks on the games side's page
        if (side === 'games') return p.mode('games') === 'ask';
        // audiobook and episode asks land on the music side's page too (#2188)
        return p.mode('music') === 'ask' || p.mode('books') === 'ask' || p.mode('podcasts') === 'ask';
    }

    function allowedSides(profile) {
        if (!profile || profile.is_admin || isRoot(profile)) return 'both';
        var s = profile.allowed_sides;
        return (s === 'video' || s === 'both') ? s : 'music';
    }

    /** friends, the catalog and your links are about music, whichever side
     *  they're opened from: they go with it, and each part of the page asks
     *  for its own right */
    function socialVisible(profile) {
        if (!profile || profile.is_admin || isRoot(profile)) return true;
        var p = livePerms(profile);
        return p ? p.on('music.access') : allowedSides(profile) !== 'video';
    }

    function gamesAllowed(profile) {
        if (!profile || profile.is_admin || isRoot(profile)) return true;
        var p = livePerms(profile);
        if (p) return p.on('games.access');
        return true;
    }

    /** whether a sidebar button shows for this profile. pageId is data-page
     *  (music), data-video-page (video) or data-games-page (games). the server
     *  is the real gate, this only keeps the nav honest. */
    function navButtonVisible(profile, pageId, video) {
        if (!profile) return true;
        if (/^(video-|games-)?social$/.test(pageId)) return socialVisible(profile);
        if (video === 'games') {
            if (GAMES_ADMIN_ONLY.indexOf(pageId) > -1) return !!profile.is_admin;
            if (isRoot(profile) || profile.is_admin) return true;
            if (!gamesAllowed(profile)) return false;
            // reporting a problem is always there; requests for whoever asks
            if (pageId === 'games-issues') return true;
            if (pageId === 'games-requests') return requestsVisible(profile, 'games');
            var gp = livePerms(profile);
            var permId = GAMES_PAGE_PERMS[pageId];
            if (gp && permId) return gp.on(permId);
            var gap = profile.allowed_pages;
            if (Array.isArray(gap)) {
                var hasAnyGames = gap.some(function (id) { return String(id).indexOf('games-') === 0; });
                if (hasAnyGames) return gap.indexOf(pageId) > -1;
            }
            return true;
        }
        if (video) {
            if (pageId === 'video-help' || pageId === 'video-issues') return true;
            if (VIDEO_ADMIN_ONLY.indexOf(pageId) > -1) return !!profile.is_admin;
            // admins answer requests, profiles without download rights make them
            if (pageId === 'video-requests') return requestsVisible(profile, 'video');
            if (isRoot(profile)) return true;
            var vap = profile.allowed_pages;
            return !vap || vap.indexOf(pageId) > -1;
        }
        if (pageId === 'settings') return !!profile.is_admin;
        if (pageId === 'requests') return requestsVisible(profile, 'music');
        if (pageId === 'help' || pageId === 'issues') return true;
        if (isRoot(profile)) return true;
        var ap = normalizePageList(profile.allowed_pages);
        return !ap || ap.indexOf(pageId) > -1;
    }

    function itemShown(el) {
        return el.classList.contains('nav-button') && !el.classList.contains('nav-hub')
            && !el.classList.contains('nav-feature-hidden')
            && el.style.display !== 'none';
    }

    /** a section title with nothing left under it goes too */
    function refreshSectionLabels(root) {
        var labels = root.querySelectorAll('.sidebar-nav .nav-section-label');
        for (var i = 0; i < labels.length; i++) {
            var el = labels[i].nextElementSibling;
            var any = false;
            while (el && !el.classList.contains('nav-section-label')) {
                if (itemShown(el)) { any = true; break; }
                el = el.nextElementSibling;
            }
            labels[i].classList.toggle('nav-feature-hidden', !any);
        }
    }

    /** cut the sidebar down to what this profile may open. safe to run again. */
    function apply(profile, root) {
        root = root || document;
        var html = root.documentElement;
        if (!profile) return;
        var buttons = root.querySelectorAll('.sidebar-nav .nav-button');
        for (var i = 0; i < buttons.length; i++) {
            var btn = buttons[i];
            var music = btn.getAttribute('data-page');
            var video = btn.getAttribute('data-video-page');
            var games = btn.getAttribute('data-games-page');
            if (music === 'hydrabase') continue; // the dev mode toggle owns it
            if (!music && !video && !games) continue;
            var kind = games ? 'games' : !music;
            btn.style.display = navButtonVisible(profile, music || video || games, kind) ? '' : 'none';
        }
        // the label hide rule only bites under data-features-off
        if (html && !html.hasAttribute('data-features-off')) html.setAttribute('data-features-off', '');
        refreshSectionLabels(root);
        var sides = allowedSides(profile);
        var allowGames = gamesAllowed(profile);
        var toggle = root.querySelector('.side-toggle');
        if (toggle) {
            var gBtn = toggle.querySelector('[data-side-target="games"]');
            if (gBtn) gBtn.style.display = allowGames ? '' : 'none';
            var tBtns = toggle.querySelectorAll('.side-toggle-btn');
            if (tBtns.length) {
                var shown = 0;
                for (var j = 0; j < tBtns.length; j++) {
                    if (!tBtns[j].classList.contains('nav-feature-hidden') && tBtns[j].style.display !== 'none') {
                        shown++;
                    }
                }
                toggle.setAttribute('data-visible-sides', String(shown));
            }
        }
        if (html) {
            html.classList.toggle('side-locked', sides !== 'both');
            html.classList.remove('nav-pending');
        }
        // a one-side profile is on that side from the first frame
        if (sides !== 'both' && root.body) root.body.setAttribute('data-side', sides);
        if (!allowGames && root.body && root.body.getAttribute('data-side') === 'games') {
            root.body.setAttribute('data-side', sides === 'video' ? 'video' : 'music');
        }
    }

    /** pages the profile chose to hide (#1909): a preference, so it only
     *  steers the fallback, never an explicit home page */
    function featureHiddenPages() {
        try {
            var f = window.SoulSyncFeatures && window.SoulSyncFeatures.get && window.SoulSyncFeatures.get();
            if (f && Array.isArray(f.hiddenPages)) return f.hiddenPages;
        } catch (e) { /* fall back to the cache */ }
        try {
            var c = JSON.parse(localStorage.getItem('ss_features') || 'null');
            if (c && Array.isArray(c.pages)) return c.pages;
        } catch (e2) { /* no storage */ }
        return [];
    }

    /** music is off for the server and podcasts and audiobooks aren't there
     *  either (#3051): the audio menu has nothing in it */
    function audioMenuGone() {
        try {
            var f = window.SoulSyncFeatures && window.SoulSyncFeatures.get && window.SoulSyncFeatures.get();
            if (f && Array.isArray(f.off)) return f.off.indexOf('audio_menu') > -1;
        } catch (e) { /* fall back to the cache */ }
        try {
            var c = JSON.parse(localStorage.getItem('ss_features') || 'null');
            return !!c && Array.isArray(c.off) && c.off.indexOf('audio_menu') > -1;
        } catch (e2) { return false; }
    }

    // music's own pages, gone while it's off for the server. the same list as
    // MUSIC_PAGES in core/ui_features.py
    var MUSIC_PAGES = ['dashboard', 'search', 'discover', 'charts', 'news', 'shows', 'releases', 'sync',
        'playlist-explorer', 'library', 'artist-detail', 'label-detail', 'import', 'stats',
        'sample-studio', 'hydrabase', 'social', 'video-social', 'games-social'];

    /** not a preference like the rest of the hidden pages: nothing lands here */
    function pageGone(pageId) {
        if (MUSIC_PAGES.indexOf(pageId) === -1) return false;
        var off = null;
        try {
            var f = window.SoulSyncFeatures && window.SoulSyncFeatures.get && window.SoulSyncFeatures.get();
            off = f && f.payload && f.payload.sides_off;
        } catch (e) { /* not loaded yet */ }
        return (off || window.SOULSYNC_SIDES_OFF || []).indexOf('music') > -1;
    }

    /**
     * the page a profile lands on.
     *   home      their own home page, wins whenever they can open it
     *   isAdmin   admins keep landing on adminPage, as they always have
     *   order     the fallback order, first page they can open and haven't hidden
     *   allowed   (pageId) => bool, the side's permission rule
     *   hidden    page ids the profile hid
     *   fallback  the page every profile can open (help)
     */
    function landingPage(opts) {
        var mayOpen = opts.allowed || function () { return true; };
        var allowed = function (pageId) { return !pageGone(pageId) && mayOpen(pageId); };
        var hidden = opts.hidden || [];
        if (opts.home && allowed(opts.home)) return opts.home;
        if (opts.isAdmin && !pageGone(opts.adminPage)) return opts.adminPage;
        var order = opts.order || [];
        var i;
        for (i = 0; i < order.length; i++) {
            if (hidden.indexOf(order[i]) === -1 && allowed(order[i])) return order[i];
        }
        // everything they can open is hidden: still better than nothing
        for (i = 0; i < order.length; i++) {
            if (allowed(order[i])) return order[i];
        }
        return opts.fallback;
    }

    window.SoulSyncProfileNav = {
        MUSIC_LANDING: MUSIC_LANDING,
        VIDEO_LANDING: VIDEO_LANDING,
        normalizePageId: normalizePageId,
        normalizePageList: normalizePageList,
        allowedSides: allowedSides,
        navButtonVisible: navButtonVisible,
        requestsVisible: requestsVisible,
        refreshSectionLabels: refreshSectionLabels,
        apply: apply,
        featureHiddenPages: featureHiddenPages,
        audioMenuGone: audioMenuGone,
        landingPage: landingPage,
    };

    // first paint: the profile the server rendered in, if it knows one
    if (window.SOULSYNC_BOOT_PROFILE) apply(window.SOULSYNC_BOOT_PROFILE);
})();
