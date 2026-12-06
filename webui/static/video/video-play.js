/*
 * Play in SoulSync's own player from the manager (#2525).
 *
 * owned movies and shows get a Play (or Resume) button on their cards and
 * detail pages; it opens /player on the title with ?play=1 and the player
 * starts it (routes/player/-lib/play-on-arrival.ts). a show plays what's up
 * next, a season its first unwatched episode, an episode itself.
 *
 * a button is drawn hidden and only shows once the server says this profile
 * can play the title (/api/player/playable: a file on disk, the kind on, the
 * rating cap and hidden libraries): no Play that lands on "not available".
 */
(function () {
    'use strict';

    var CACHE_MS = 15000;   // short: a play in the player turns Play into Resume
    var known = {};          // 'movie:12' -> { play, resume, at }
    var knownFor = null;     // the profile those answers are for
    var pending = null;      // the batch being gathered this tick

    function profileId() {
        try {
            var ctx = typeof window.getCurrentProfileContext === 'function'
                ? window.getCurrentProfileContext() : null;
            return ctx && ctx.profileId != null ? String(ctx.profileId) : '';
        } catch (e) { return ''; }
    }

    /** the answers, emptied when the profile changed since they were given:
     *  another profile has its own kids rules, libraries and places */
    function answers() {
        var who = profileId();
        if (who !== knownFor) { known = {}; knownFor = who; }
        return known;
    }

    function href(kind, id, opts) {
        opts = opts || {};
        if (kind === 'movie') return '/player/movies/' + encodeURIComponent(id) + '?play=1';
        if (kind === 'episode') {
            return '/player/tv/' + encodeURIComponent(opts.showId) + '/episode/' +
                encodeURIComponent(id) + '?play=1';
        }
        return '/player/tv/' + encodeURIComponent(id) + '?play=1' +
            (opts.season != null ? '&season=' + encodeURIComponent(opts.season) : '');
    }

    /** open the player in the app; a full load if the router can't take it */
    function go(to) {
        var router = window.SoulSyncWebRouter;
        try {
            if (router && typeof router.navigateToHref === 'function') {
                var r = router.navigateToHref(to);
                if (r && typeof r.then === 'function') {
                    r.then(function (ok) { if (ok === false) window.location.assign(to); },
                        function () { window.location.assign(to); });
                    return;
                }
                if (r !== false) return;
            }
        } catch (e) { /* fall through to a real load */ }
        window.location.assign(to);
    }

    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }

    var ICON = '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">' +
        '<path d="M8 5.5v13l11-6.5z" fill="currentColor"/></svg>';

    function mayWatch(kind) {
        var perms = window.SoulSyncPerms;
        if (!perms || typeof perms.on !== 'function') return true;   // the server decides
        // a show: tv or anime opens it; the server's check holds each title to its own kind
        try { return kind === 'movie' ? !!perms.on('movies.access') : !!(perms.on('tv.access') || perms.on('anime.access')); } catch (e) { return true; }
    }

    /** a card's Play: owned movies and shows only, hidden until checked */
    function cardButton(o) {
        if (!o || o.libraryId == null || (o.kind !== 'movie' && o.kind !== 'show')) return '';
        if (!mayWatch(o.kind)) return '';
        return '<button class="vplay-card" type="button" hidden data-vplay="' + o.kind +
            '" data-vplay-id="' + esc(o.libraryId) + '" data-vplay-title="' + esc(o.title || '') +
            '" aria-label="Play ' + esc(o.title || '') + '" title="Play">' + ICON + '</button>';
    }

    /** the detail page's primary Play / Resume, hidden until checked */
    function detailButton(o) {
        if (!o || o.libraryId == null || (o.kind !== 'movie' && o.kind !== 'show')) return '';
        if (!mayWatch(o.kind)) return '';
        return '<button class="vd-play-btn vplay-main vd-action-main" type="button" hidden data-vplay="' + o.kind +
            '" data-vplay-id="' + esc(o.libraryId) + '" data-vplay-title="' + esc(o.title || '') +
            '" data-vplay-main><span class="vd-play-ic" aria-hidden="true">▶</span>' +
            '<span class="vplay-label">Play</span></button>';
    }

    function apply(btn, info) {
        if (!info || !info.play) { btn.hidden = true; return; }
        var title = btn.getAttribute('data-vplay-title') || '';
        var verb = info.resume ? 'Resume' : 'Play';
        btn.hidden = false;
        btn.classList.toggle('is-resume', !!info.resume);
        btn.setAttribute('aria-label', verb + (title ? ' ' + title : '') + ' in the player');
        btn.title = verb + ' in the SoulSync player';
        var label = btn.querySelector('.vplay-label');
        if (label) label.textContent = verb;
    }

    function ask(batch) {
        var movies = Object.keys(batch.movie), shows = Object.keys(batch.show);
        return fetch('/api/player/playable', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ movies: movies.map(Number), shows: shows.map(Number) }),
        }).then(function (r) { return r.ok ? r.json() : null; })
          .then(function (d) {
              var now = Date.now();
              var ok = d && d.success === true;
              var play = { movie: {}, show: {} }, resume = { movie: {}, show: {} };
              if (ok) {
                  (d.movies || []).forEach(function (i) { play.movie[i] = 1; });
                  (d.shows || []).forEach(function (i) { play.show[i] = 1; });
                  ((d.resume || {}).movies || []).forEach(function (i) { resume.movie[i] = 1; });
                  ((d.resume || {}).shows || []).forEach(function (i) { resume.show[i] = 1; });
              }
              ['movie', 'show'].forEach(function (kind) {
                  Object.keys(batch[kind]).forEach(function (id) {
                      // a failed check isn't remembered: the next render asks again
                      if (ok) answers()[kind + ':' + id] = { play: !!play[kind][id], resume: !!resume[kind][id], at: now };
                  });
              });
          })
          .catch(function () { /* no buttons, never a broken page */ });
    }

    /** check the hidden Play buttons under ``root`` and show the playable ones */
    function hydrate(root) {
        var scope = root && root.querySelectorAll ? root : document;
        var btns = Array.prototype.slice.call(scope.querySelectorAll('[data-vplay][data-vplay-id]'));
        if (!btns.length) return Promise.resolve();
        var now = Date.now();
        var batch = pending || (pending = { movie: {}, show: {}, btns: [] });
        btns.forEach(function (b) {
            var kind = b.getAttribute('data-vplay'), id = b.getAttribute('data-vplay-id');
            if (kind !== 'movie' && kind !== 'show') return;
            var hit = answers()[kind + ':' + id];
            if (hit && now - hit.at < CACHE_MS) { apply(b, hit); return; }
            batch[kind][id] = 1;
            batch.btns.push(b);
        });
        if (!batch.btns.length) { if (pending === batch) pending = null; return Promise.resolve(); }
        if (batch.promise) return batch.promise;
        // one request for every card a render drew (at most 200 of each kind a call)
        batch.promise = Promise.resolve().then(function () {
            pending = null;
            var chunks = [];
            var ms = Object.keys(batch.movie), ss = Object.keys(batch.show);
            for (var i = 0; i < Math.max(ms.length, ss.length); i += 200) {
                var part = { movie: {}, show: {} };
                ms.slice(i, i + 200).forEach(function (x) { part.movie[x] = 1; });
                ss.slice(i, i + 200).forEach(function (x) { part.show[x] = 1; });
                chunks.push(ask(part));
            }
            return Promise.all(chunks);
        }).then(function () {
            batch.btns.forEach(function (b) {
                apply(b, answers()[b.getAttribute('data-vplay') + ':' + b.getAttribute('data-vplay-id')]);
            });
        });
        return batch.promise;
    }

    /** forget what was checked (a watch, a delete): the next render asks again */
    function forget() {
        known = {};
        // the React pages (Library grid, episode list) keep their own answers
        try { window.dispatchEvent(new Event('soulsync:video-play-forget')); } catch (e) { /* old browser */ }
    }

    // one listener for every Play: the cards are links, the button must not open them
    document.addEventListener('click', function (event) {
        var btn = event.target && event.target.closest ? event.target.closest('[data-vplay]') : null;
        if (!btn) return;
        event.preventDefault();
        event.stopPropagation();
        var kind = btn.getAttribute('data-vplay');
        go(href(kind, btn.getAttribute('data-vplay-id'), {
            season: btn.getAttribute('data-vplay-season'),
            showId: btn.getAttribute('data-vplay-show'),
        }));
    }, true);

    window.VideoPlay = {
        href: href, go: go, cardButton: cardButton, detailButton: detailButton,
        hydrate: hydrate, forget: forget,
    };
})();
