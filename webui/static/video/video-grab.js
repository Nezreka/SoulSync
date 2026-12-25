/*
 * SoulSync — headless video acquisition helper (VideoGrab).
 *
 * Powers the TV detail page's inline per-episode / per-season buttons. Runs the
 * SAME backend contract the download modal uses — search/start → poll →
 * pick the best accepted release → /downloads/grab — but with NO results UI:
 * it auto-grabs the best hit and resolves, leaving the caller to render its own
 * row status.
 *
 * The modal keeps its own interactive, results-streaming grab; both hit the same
 * endpoints. Kept separate for now so wiring the detail page can't regress the
 * working modal — a later cleanup could fold the modal onto this core.
 *
 *   VideoGrab.episode({ title, source, season, episode, mediaId, mediaSource, tmdbId, year, poster })
 *       → Promise<{ ok:boolean, id?:string, error?:string }>
 *   VideoGrab.season({ title, source, season, episodes:[num...], mediaId, mediaSource, tmdbId, year, poster }, onEp)
 *       // onEp(episodeNumber, 'searching' | 'grabbing' | 'none') fired per episode
 *       → Promise<{ grabbed:number, total:number, missed:[num...], pack:boolean }>
 *       // missed = the episodes no source had; the caller wishlists them (#2369)
 *   VideoGrab.wishlistEpisodes(show, episodes) → Promise<boolean>
 *   VideoGrab.pickSource() → Promise<string>
 */
(function () {
    'use strict';

    function postJSON(url, body) {
        return fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body) }).then(function (r) { return r.ok ? r.json() : null; })
            .catch(function () { return null; });
    }
    function getJSON(url) {
        return fetch(url).then(function (r) { return r.ok ? r.json() : null; }).catch(function () { return null; });
    }

    // Every configured download source, in order — mirrors the modal's
    // sourcesFromConfig. pickSource() keeps returning just the first for callers
    // that genuinely want one, but a season should ask them all: a show Soulseek
    // has and Prowlarr doesn't was previously reported as unavailable without
    // Soulseek ever being asked.
    var _srcListCache;
    function allSources() {
        if (_srcListCache !== undefined) return Promise.resolve(_srcListCache);
        return getJSON('/api/video/downloads/config').then(function (c) {
            c = c || {};
            var list;
            if (c.download_mode === 'hybrid' && Array.isArray(c.hybrid_order) && c.hybrid_order.length) list = c.hybrid_order;
            else if (c.download_mode) list = [c.download_mode];
            else list = ['soulseek'];
            _srcListCache = list.length ? list : ['soulseek'];
            return _srcListCache;
        });
    }
    function pickSource() {
        return allSources().then(function (l) { return l[0] || 'soulseek'; });
    }

    // the show this search is for, so the server judges every release by ITS
    // year and names. these searches sent the title alone, so the year gate
    // never ran and 'The.Office.2024.S01E01' was grabbed for The Office (2005)
    // (#2027)
    function identityParams(opts) {
        var out = {};
        if (opts.mediaId != null && opts.mediaSource && opts.mediaSource !== 'tmdb') {
            out.media_id = opts.mediaId; out.media_source = opts.mediaSource;
        }
        if (opts.tmdbId != null) out.tmdb_id = opts.tmdbId;
        if (opts.year) out.year = opts.year;
        return out;
    }
    function identityQS(params) {
        return (params.media_id != null ? '&media_id=' + encodeURIComponent(params.media_id) +
                '&media_source=' + encodeURIComponent(params.media_source || '') : '') +
            (params.tmdb_id != null ? '&tmdb_id=' + encodeURIComponent(params.tmdb_id) : '') +
            (params.year ? '&year=' + encodeURIComponent(params.year) : '');
    }

    // search/start → poll (until the results plateau) → return the accepted rows.
    // Mirrors the modal's _pollSearch heuristic, minus the DOM streaming.
    function runSearch(params) {
        return postJSON('/api/video/downloads/search/start', params).then(function (d) {
            if (!d || d.error) {
                // an errored search (Prowlarr past its timeout) is not "nothing
                // found": the season loop tries it again
                var none = [];
                none.error = (d && d.error) || 'search failed';
                return none;
            }
            if (!d.id) return d.results || [];   // immediate / mock
            return pollSearch(d.id, params, d.poll_ms);
        });
    }
    function pollSearch(id, params, pollMs) {
        return new Promise(function (resolve) {
            var started = Date.now(), lastN = -1, stable = 0;
            var MAX_MS = Math.min(80000, pollMs || 60000);
            function tick() {
                var qs = '?id=' + encodeURIComponent(id) + '&scope=' + encodeURIComponent(params.scope || 'episode') +
                    '&title=' + encodeURIComponent(params.title || '') +
                    (params.season != null ? '&season=' + params.season : '') +
                    (params.episode != null ? '&episode=' + params.episode : '') + identityQS(params);
                getJSON('/api/video/downloads/search/poll' + qs).then(function (d) {
                    var rows = (d && d.results) || [];
                    if (rows.length === lastN) { stable++; } else { stable = 0; lastN = rows.length; }
                    var elapsed = Date.now() - started;
                    var done = elapsed >= MAX_MS || rows.length >= 25 || (rows.length > 0 && elapsed > 20000 && stable >= 6);
                    if (done) resolve(rows);
                    else setTimeout(tick, 1500);
                });
            }
            tick();
        });
    }

    // packOnly: a season search lists the season's single episodes beside its
    // packs; the pack fallback wants a pack
    function bestRow(rows, packOnly) {
        for (var i = 0; i < rows.length; i++) {
            if (!rows[i] || !rows[i].accepted || !rows[i].username) continue;
            if (packOnly && !rows[i].is_season_pack) continue;
            return rows[i];
        }
        return null;
    }

    // Auto-grab one episode: search → pick the best accepted release → grab it.
    function episode(opts) { return grabBest(opts, 'episode'); }

    // the same for a season pack (scope 'season')
    function grabBest(opts, scope) {
        opts = opts || {};
        var src = opts.source || 'soulseek';
        var isPack = scope === 'season';
        var params = Object.assign({ scope: scope, title: opts.title, season: opts.season,
            episode: isPack ? null : opts.episode, source: src }, identityParams(opts));
        return runSearch(params).then(function (rows) {
            var best = bestRow(rows, isPack);
            if (!best) return { ok: false, error: rows.error || 'no release found', errored: !!rows.error };
            var payload = {
                kind: isPack ? 'season' : 'show', title: opts.title, release_title: best.title,
                source: src, size_bytes: best.size_bytes, quality_label: best.quality_label,
                media_id: opts.mediaId, media_source: opts.mediaSource, year: opts.year, poster_url: opts.poster,
                search_ctx: { scope: scope, title: opts.title, year: opts.year,
                    season: opts.season, episode: isPack ? null : opts.episode,
                    // the show's tmdb id: media_id is a library id here, and the
                    // downloads card needs the tmdb one for its detail (#2176)
                    tmdb_id: opts.tmdbId != null ? opts.tmdbId : null }
            };
            if (src === 'soulseek') {
                // The other accepted hits become the auto-retry pool (same as the modal).
                payload.username = best.username; payload.filename = best.filename;
                payload.candidates = rows.filter(function (x) { return x.accepted && x.username && x.filename !== best.filename; })
                    .map(function (x) { return { username: x.username, filename: x.filename, size_bytes: x.size_bytes,
                        quality_label: x.quality_label, title: x.title }; });
            } else {
                // torrent / usenet — the magnet/NZB carriers the backend hands to the client
                payload.download_url = best.download_url; payload.protocol = best.protocol;
            payload.magnet_uri = best.magnet_uri;   // #1139 fallback if the .torrent fetch fails
                payload.indexer_id = best.indexer_id; payload.guid = best.guid;
                payload.username = best.username; payload.filename = best.filename || best.title;
                payload.candidates = [];
            }
            return postJSON('/api/video/downloads/grab', payload).then(function (res) {
                if (res && res.ok) {
                    document.dispatchEvent(new CustomEvent('soulsync:video-download-started'));
                    return { ok: true, id: res.id };
                }
                return { ok: false, error: (res && res.error) || 'grab failed' };
            });
        });
    }

    // what to ask for first, ['pack', 'episodes'] or the other way round: the
    // season pack preference of the show or its quality profile, by the
    // wishlist's rule (#3005). no answer: the episodes, then a pack
    function seasonPlan(opts) {
        return getJSON('/api/video/downloads/season-plan?title=' + encodeURIComponent(opts.title || '') +
            '&missing=' + (opts.missing || 0) +
            (opts.lastAir ? '&last_air=' + encodeURIComponent(opts.lastAir) : '') +
            identityQS(identityParams(opts))).then(function (d) {
            return d && Array.isArray(d.plan) && d.plan.length ? d.plan : ['episodes', 'pack'];
        });
    }

    // packs live on usenet and torrent indexers, asked in the user's order
    function packSources(sources) {
        return sources.filter(function (s) { return s === 'usenet' || s === 'torrent' || s === 'extto'; });
    }
    function grabPack(opts, sources) {
        var left = packSources(sources);
        function next() {
            var src = left.shift();
            if (!src) return Promise.resolve(false);
            return grabBest(Object.assign({}, opts, { source: src }), 'season')
                .then(function (r) { return r.ok || next(); });
        }
        return next();
    }

    // Auto-grab a season: as one pack or every missing episode on its own, the
    // way the season pack preference says
    function season(opts, onEp) {
        opts = opts || {};
        var eps = (opts.episodes || []).slice().sort(function (a, b) { return a - b; });
        var total = eps.length;
        if (!total) return Promise.resolve({ grabbed: 0, total: 0, missed: [], pack: false });
        return allSources().then(function (sources) {
            if (opts.source && sources.indexOf(opts.source) === -1) sources = [opts.source].concat(sources);
            function all(state) { if (onEp) eps.forEach(function (en) { onEp(en, state); }); }
            var none = { grabbed: 0, total: total, missed: eps, pack: false };
            // the whole season as one pack, else what the step before came to
            function pack(orElse) {
                all('searching');
                return grabPack(opts, sources).then(function (ok) {
                    all(ok ? 'grabbing' : 'none');
                    return ok ? { grabbed: total, total: total, missed: [], pack: true } : orElse;
                });
            }
            all('searching');
            return seasonPlan(Object.assign({}, opts, { missing: total })).then(function (plan) {
                var packFirst = plan[0] === 'pack';
                return (packFirst ? pack(none) : Promise.resolve(none)).then(function (res) {
                    if (res.pack || plan.indexOf('episodes') < 0) return res;
                    return perEpisode(opts, eps, total, sources, onEp);
                }).then(function (res) {
                    // nothing at all for a season that is wholly missing: the
                    // episodes may only exist as one pack, named the way its
                    // language names a season ("Saison 1"). one pack search
                    // before giving up (#2368)
                    if (packFirst || plan.indexOf('pack') < 0) return res;
                    if (res.grabbed || res.missed.length !== total || !opts.wholeSeason) return res;
                    return pack(res);
                });
            });
        });
    }

    // queue entries are [episode, tries]. an episode whose search errored goes to
    // the back for one more try and the loop drops to one search at a time: three
    // at once backs Prowlarr up past its timeout on a slow indexer (SeadogsBooty)
    function perEpisode(opts, eps, total, sources, onEp) {
        var queue = eps.map(function (en) { return [en, 0]; });
        var n = 0, active = 0, grabbed = 0, MAX = 3, missed = [];
        return new Promise(function (resolve) {
            function launch(en, tries) {
                active++;
                if (onEp) onEp(en, 'searching');
                // Round-robin the sources so one dead indexer can't sink a season.
                episode({ title: opts.title, source: sources[n++ % sources.length],
                    season: opts.season, episode: en,
                    mediaId: opts.mediaId, mediaSource: opts.mediaSource, year: opts.year,
                    tmdbId: opts.tmdbId, poster: opts.poster })
                    .then(function (r) {
                        active--;
                        if (r.ok) { grabbed++; if (onEp) onEp(en, 'grabbing'); }
                        else if (r.errored && tries === 0) { MAX = 1; queue.push([en, 1]); }
                        else { missed.push(en); if (onEp) onEp(en, 'none'); }
                        if (!queue.length && active === 0) {
                            missed.sort(function (a, b) { return a - b; });
                            resolve({ grabbed: grabbed, total: total, missed: missed, pack: false });
                        }
                        else pump();
                    });
            }
            function pump() {
                while (active < MAX && queue.length) { var item = queue.shift(); launch(item[0], item[1]); }
            }
            pump();
        });
    }

    // Wishlist a set of episodes (episode = 1 item, season = N items).
    function wishlistEpisodes(show, episodes) {
        if (!show || !show.tmdb_id || !episodes || !episodes.length) return Promise.resolve(false);
        return postJSON('/api/video/wishlist/add', { show: show, episodes: episodes }).then(function (d) {
            var ok = !!(d && d.success);
            if (ok) document.dispatchEvent(new CustomEvent('soulsync:video-wishlist-changed'));
            return ok;
        });
    }

    window.VideoGrab = { episode: episode, season: season, seasonPlan: seasonPlan,
        wishlistEpisodes: wishlistEpisodes, pickSource: pickSource };
})();
