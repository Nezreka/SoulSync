/*
 * SoulSync — Video Requests page (arr-parity P4): the in-app Overseerr.
 *
 * members ask for titles from preview detail pages, this page is where the
 * asks live. rows for the same title are one row ("Thomas and Kim asked"),
 * so an admin approves or declines it once and everyone who asked hears
 * about it. admins get one Approve button on waiting rows, everything else
 * (decline with a reason, pick seasons, open the title) sits in the ⋯ menu.
 * members see their own asks, with Withdraw in the menu.
 *
 * approval IS acquisition: the backend adds the title to the wishlist or
 * watchlist and the drain/RSS take over. the row keeps telling the story
 * from the backend's progress + state: On the way, 3 of 10 episodes (with a
 * thin bar), Partly here, Couldn't find it (admins get Search again), then
 * In your library.
 *
 * also owns window.VideoRequestSheet, the small season picker + reason
 * modals the detail page's Request button reuses, and window.VideoRequests:
 * the one request flow (quota check, seasons + quality sheet, post) plus the
 * Requested / Available ribbons on video cards for profiles that can't
 * download. styled by .vreq-* in video-side.css.
 */
(function () {
    'use strict';

    var PAGE_ID = 'video-requests';
    var state = {
        loaded: false, rows: [], tab: 'pending', quota: null, quotas: null,
        moderator: false, seeAll: false,
        sort: 'requested_desc',
        filters: { requester: '', kind: '', library: '', quality: '' },
        expanded: {}
    };

    function $(s) { return document.querySelector(s); }
    function esc(s) {
        return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }
    function toast(m, t) { if (typeof showToast === 'function') showToast(m, t); }
    function isAdmin() {
        // currentProfile is a top-level `let` in init.js — it is NOT a window
        // property, so it must be read by bare name; reading it off window is
        // always undefined and rendered everyone, admins included, as a member.
        var cp = (typeof currentProfile !== 'undefined') ? currentProfile : null;
        return !!(cp && (cp.is_admin || cp.id === 1));
    }

    // ── seasons + reason sheets (shared with the detail page) ───────────────
    var MONITOR_CHOICES = [
        { id: 'all', label: 'All seasons', hint: 'Everything that has aired' },
        { id: 'first_season', label: 'First season', hint: 'Try it out before committing' },
        { id: 'latest_season', label: 'Latest season', hint: 'Catch up on the newest one' },
        { id: 'future', label: 'Only new episodes', hint: 'Nothing old, just what airs from now' }
    ];
    var MONITOR_LABELS = { all: 'All seasons', first_season: 'First season',
        latest_season: 'Latest season', future: 'Only new episodes', pilot: 'Pilot only' };

    // new episodes too, or just what's picked (#3082). trying out a first
    // season starts without them; "only new episodes" is nothing without them,
    // so it has no row
    function followRowHtml(monitor, follow) {
        return '<label class="vreq-follow" data-vreq-follow-row' + (monitor === 'future' ? ' hidden' : '') + '>' +
            '<input type="checkbox" data-vreq-follow' + (follow ? ' checked' : '') + '>' +
            '<span><b>New episodes too</b><i>As they come out, later seasons included</i></span></label>';
    }
    function followStart(monitor, saved) {
        return saved === null || saved === undefined ? monitor !== 'first_season' : !!saved;
    }
    // the row follows the seasons picked until someone sets it themselves
    function followRow(sheet, touched) {
        var row = sheet.querySelector('[data-vreq-follow-row]'), box = sheet.querySelector('[data-vreq-follow]');
        if (box) box.addEventListener('change', function () { touched = true; });
        return {
            picked: function (monitor) {
                if (!row) return;
                row.hidden = monitor === 'future';
                if (!touched) box.checked = followStart(monitor);
            },
            value: function (monitor) { return !box || monitor === 'future' ? null : box.checked; }
        };
    }

    function openSheet(inner, onReady, mod, label) {
        return new Promise(function (resolve) {
            var overlay = document.createElement('div');
            overlay.className = 'vreq-sheet-overlay';
            overlay.innerHTML = '<div class="vreq-sheet' + (mod ? ' ' + mod : '') + '" role="dialog" aria-modal="true"' +
                (label ? ' aria-label="' + esc(label) + '"' : '') + '>' + inner + '</div>';
            var done = false;
            function close(value) {
                if (done) return;
                done = true;
                document.removeEventListener('keydown', onKey, true);
                overlay.classList.remove('vreq-sheet-overlay--in');
                setTimeout(function () { if (overlay.parentNode) overlay.parentNode.removeChild(overlay); }, 160);
                resolve(value);
            }
            function onKey(e) {
                if (e.key === 'Escape') { e.stopPropagation(); close(null); }
            }
            overlay.addEventListener('click', function (e) {
                if (e.target === overlay || e.target.closest('[data-vreq-sheet-cancel]')) close(null);
            });
            document.addEventListener('keydown', onKey, true);
            document.body.appendChild(overlay);
            requestAnimationFrame(function () { overlay.classList.add('vreq-sheet-overlay--in'); });
            onReady(overlay.querySelector('.vreq-sheet'), close);
        });
    }

    // the quality select, only when there's more than the default to pick from
    function qualitySelectHtml(profiles, current) {
        if (!profiles || profiles.length < 2) return '';
        var cur = Number(current) || 0;
        return '<label class="vreq-sheet-label vreq-sheet-label--gap" for="vreq-quality-in">Quality</label>' +
            '<select id="vreq-quality-in" class="vreq-sheet-select" data-vreq-quality>' +
            profiles.map(function (p) {
                var id = Number(p.id) || 0;
                return '<option value="' + id + '"' + (id === cur ? ' selected' : '') + '>' +
                    esc(id === 0 ? 'Default' : p.name) + '</option>';
            }).join('') + '</select>';
    }

    // one sheet for both asks: which seasons (shows) and which quality (when
    // named profiles exist). resolves {monitor, quality_profile_id}, or null
    // when cancelled. monitor is null for movies, quality 0 means default.
    function pickRequest(opts) {
        opts = opts || {};
        var show = opts.kind === 'show';
        var current = opts.current || 'all';
        var choices = show ? MONITOR_CHOICES.map(function (c) {
            return '<button type="button" class="vreq-choice' + (c.id === current ? ' is-on' : '') +
                '" data-vreq-choice="' + c.id + '">' +
                '<span class="vreq-choice-label">' + esc(c.label) + '</span>' +
                '<span class="vreq-choice-hint">' + esc(c.hint) + '</span></button>';
        }).join('') : '';
        var heading = opts.heading || (show ? 'Which seasons?' : 'Request this movie');
        var inner =
            '<div class="vreq-sheet-head"><div class="vreq-sheet-title">' + esc(heading) + '</div>' +
            (opts.title ? '<div class="vreq-sheet-sub">' + esc(opts.title) + '</div>' : '') + '</div>' +
            (show ? '<div class="vreq-choices">' + choices + '</div>' +
                followRowHtml(current, followStart(current, opts.follow)) : '') +
            qualitySelectHtml(opts.profiles, opts.quality) +
            (show && opts.typeFor ? '<div data-vreq-type-row hidden></div>' : '') +
            '<div class="vreq-sheet-foot">' +
                '<button type="button" class="vreq-btn vreq-btn--ghost" data-vreq-sheet-cancel>Cancel</button>' +
                '<button type="button" class="vreq-btn vreq-btn--primary" data-vreq-sheet-go>' + esc(opts.confirm || 'Request') + '</button>' +
            '</div>';
        return openSheet(inner, function (sheet, close) {
            var picked = show ? current : null;
            var follow = followRow(sheet, typeof opts.follow === 'boolean');
            sheet.addEventListener('click', function (e) {
                var c = e.target.closest('[data-vreq-choice]');
                if (c) {
                    picked = c.getAttribute('data-vreq-choice');
                    follow.picked(picked);
                    sheet.querySelectorAll('[data-vreq-choice]').forEach(function (b) {
                        b.classList.toggle('is-on', b === c);
                    });
                    return;
                }
                if (e.target.closest('[data-vreq-sheet-go]')) {
                    var sel = sheet.querySelector('[data-vreq-quality]');
                    var typ = sheet.querySelector('[data-vreq-type]');
                    var out = { monitor: picked, quality_profile_id: sel ? (Number(sel.value) || 0) : 0 };
                    if (typ) out.series_type = typ.value;   // only when the File-as row showed
                    if (follow.value(picked) !== null) out.follow = follow.value(picked);
                    close(out);
                }
            });
            if (show && opts.typeFor) fillTypeRow(sheet, opts.typeFor);
            var on = sheet.querySelector('.vreq-choice.is-on') || sheet.querySelector('[data-vreq-choice]') ||
                sheet.querySelector('[data-vreq-quality]') || sheet.querySelector('[data-vreq-sheet-go]');
            if (on) on.focus();
        });
    }

    // ── the member's ask (#2168): one dialog for asking and getting ──────────
    // only the qualities this profile may pick for this kind of title (the
    // server's /requests/options, the same rules every path is held to). one
    // allowed: no menu, just "Comes in X". two or more: a short list, the
    // usual one picked, "Asks first" on the ones that need an OK; the button
    // says Get it or Ask for it to match, and the quota line follows.
    var ICONS = {
        quality: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2.5"/>' +
            '<path d="M7 10v4M7 12h3M10 10v4M14 10h2a2 2 0 0 1 0 4h-2z"/></svg>',
        clock: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/></svg>',
        down: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v11M7 10.5l5 5 5-5M5 20h14"/></svg>'
    };
    var KIND_WORDS = { movie: 'Movie', show: 'Series', episode: 'Episode' };
    // an anime show's words (the server placed it, or the card / page marked it)
    var ANIME_WORDS = { show: 'Anime', episode: 'Anime episode' };

    function askLineHtml(asks, who) {
        return asks
            ? ICONS.clock + '<div><b>' + esc(who ? who + ' gets' : 'An admin gets') + ' asked first.</b> ' +
                '<span class="vreq-ask-soft">You’ll see it in Requests the moment it’s approved.</span></div>'
            : ICONS.down + '<div>Starts downloading right away.</div>';
    }
    // movies and TV each have their own request limit; the server says
    // which one a quota is (kind: movies | tv)
    function kindWord(q) {
        return q && q.kind === 'movies' ? 'movie ' : q && q.kind === 'tv' ? 'TV '
            : q && q.kind === 'anime' ? 'anime ' : '';
    }
    function quotaHtml(quota, asks) {
        if (!asks) return '<span>No limit on what you get right away</span>';
        if (!quota || !(Number(quota.limit) > 0)) return '';
        var left = Math.max(0, Number(quota.remaining) || 0), lim = Number(quota.limit);
        var span = Number(quota.days) === 1 ? 'today' : Number(quota.days) === 7 ? 'this week'
            : 'in ' + quota.days + ' days';
        return '<span>' + left + ' of ' + lim + ' ' + kindWord(quota) + 'ask' + (lim === 1 ? '' : 's') +
            ' left ' + span + '</span>' +
            '<span class="vreq-ask-meter" aria-hidden="true"><i style="width:' +
            Math.round(100 * left / Math.max(1, lim)) + '%"></i></span>';
    }
    function qualityPickHtml(list, chosen) {
        if (list.length === 1) {
            return '<div class="vreq-ask-fact" data-vreq-ask-quality>' + ICONS.quality +
                '<div>Comes in <b>' + esc(list[0].name) + '</b></div></div>';
        }
        return '<div class="vreq-ask-fact" data-vreq-ask-quality>' + ICONS.quality +
            '<div class="vreq-ask-grow"><span id="vreq-ask-q">Quality</span>' +
            '<div class="vreq-qpick" role="radiogroup" aria-labelledby="vreq-ask-q">' +
            list.map(function (q) {
                var on = q.id === chosen;
                var tag = q.asks ? '<span class="vreq-qtag vreq-qtag--ask">Asks first</span>'
                    : q['default'] ? '<span class="vreq-qtag">Usual</span>' : '';
                return '<button type="button" class="vreq-qopt" role="radio" aria-checked="' + on + '"' +
                    ' tabindex="' + (on ? '0' : '-1') + '" data-vreq-q="' + q.id + '">' +
                    '<span class="vreq-qrad" aria-hidden="true"></span><span class="vreq-qname">' + esc(q.name) +
                    '</span>' + tag + '</button>';
            }).join('') + '</div></div></div>';
    }

    // opts: {kind, title, year, poster, opts: /requests/options?kind=, quota}.
    // resolves {monitor, quality_profile_id, get} or null when cancelled.
    function askSheet(o) {
        var info = o.opts || {};
        var list = (info.qualities || []).map(function (q) {
            return { id: Number(q.id) || 0, name: String(q.name || ''), asks: !!q.asks, 'default': !!q['default'] };
        });
        var downloader = info.mode === 'download';
        var chosen = list.length ? (list.filter(function (q) { return q['default']; })[0] || list[0]).id : null;
        function asksFor(id) {
            if (!downloader) return true;
            var q = list.filter(function (x) { return x.id === id; })[0];
            return !!(q && q.asks);
        }
        var show = o.kind === 'show';
        var choices = show ? MONITOR_CHOICES.map(function (c) {
            return '<button type="button" class="vreq-choice' + (c.id === 'all' ? ' is-on' : '') +
                '" data-vreq-choice="' + c.id + '">' +
                '<span class="vreq-choice-label">' + esc(c.label) + '</span>' +
                '<span class="vreq-choice-hint">' + esc(c.hint) + '</span></button>';
        }).join('') : '';
        var meta = [o.year, (o.anime && ANIME_WORDS[o.kind]) || KIND_WORDS[o.kind] || ''].filter(Boolean).join(' · ');
        var art = o.poster ? ' style="--vreq-art:url(&quot;' + esc(o.poster) + '&quot;)"' : '';
        var asks = asksFor(chosen);
        var inner =
            '<div class="vreq-ask-art' + (o.poster ? ' has-art' : '') + '"' + art + '>' +
                '<div class="vreq-ask-art-in"><div class="vreq-ask-title">' + esc(o.title || '') + '</div>' +
                (meta ? '<div class="vreq-ask-meta">' + esc(meta) + '</div>' : '') + '</div></div>' +
            '<div class="vreq-ask-body">' +
                (show ? '<div class="vreq-sheet-label">Which seasons?</div><div class="vreq-choices">' + choices + '</div>' +
                    followRowHtml('all', true) : '') +
                (list.length ? qualityPickHtml(list, chosen) : '') +
                '<div class="vreq-ask-fact" data-vreq-askline>' + askLineHtml(asks, info.asks_who) + '</div>' +
                '<div class="vreq-ask-quota" data-vreq-quota>' + quotaHtml(info.quota, asks) + '</div>' +
                '<div class="vreq-sheet-foot">' +
                    '<button type="button" class="vreq-btn vreq-btn--ghost" data-vreq-sheet-cancel>Cancel</button>' +
                    '<button type="button" class="vreq-btn vreq-btn--primary" data-vreq-sheet-go>' +
                        (asks ? 'Ask for it' : 'Get it') + '</button>' +
                '</div>' +
            '</div>';
        return openSheet(inner, function (sheet, close) {
            var picked = show ? 'all' : null;
            var follow = followRow(sheet);
            function paint() {
                var a = asksFor(chosen);
                sheet.querySelector('[data-vreq-askline]').innerHTML = askLineHtml(a, info.asks_who);
                sheet.querySelector('[data-vreq-quota]').innerHTML = quotaHtml(info.quota, a);
                sheet.querySelector('[data-vreq-sheet-go]').textContent = a ? 'Ask for it' : 'Get it';
                sheet.querySelectorAll('[data-vreq-q]').forEach(function (b) {
                    var on = Number(b.getAttribute('data-vreq-q')) === chosen;
                    b.setAttribute('aria-checked', String(on));
                    b.tabIndex = on ? 0 : -1;
                });
            }
            sheet.addEventListener('click', function (e) {
                var c = e.target.closest('[data-vreq-choice]');
                if (c) {
                    picked = c.getAttribute('data-vreq-choice');
                    follow.picked(picked);
                    sheet.querySelectorAll('[data-vreq-choice]').forEach(function (b) {
                        b.classList.toggle('is-on', b === c);
                    });
                    return;
                }
                var q = e.target.closest('[data-vreq-q]');
                if (q) { chosen = Number(q.getAttribute('data-vreq-q')); paint(); return; }
                if (e.target.closest('[data-vreq-sheet-go]')) {
                    var out = { monitor: picked, quality_profile_id: chosen, get: !asksFor(chosen) };
                    if (follow.value(picked) !== null) out.follow = follow.value(picked);
                    close(out);
                }
            });
            // a radio group moves with the arrow keys
            sheet.addEventListener('keydown', function (e) {
                var q = e.target.closest && e.target.closest('[data-vreq-q]');
                if (!q || ['ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight'].indexOf(e.key) < 0) return;
                e.preventDefault();
                var all = Array.prototype.slice.call(sheet.querySelectorAll('[data-vreq-q]'));
                var i = all.indexOf(q) + (e.key === 'ArrowDown' || e.key === 'ArrowRight' ? 1 : -1);
                var next = all[(i + all.length) % all.length];
                chosen = Number(next.getAttribute('data-vreq-q'));
                paint();
                next.focus();
            });
            var first = sheet.querySelector('.vreq-choice.is-on') || sheet.querySelector('[data-vreq-q][aria-checked="true"]') ||
                sheet.querySelector('[data-vreq-sheet-go]');
            if (first) first.focus();
        }, 'vreq-sheet--ask', o.title || 'Request');
    }

    // Approve sheet (admin): for a show not in the library yet, which folder
    // its episodes are filed in. Pre-set to the stored type (TMDB's suggestion,
    // fetched now if there is none). Shown only when an Anime folder is set; a
    // show in the library follows its library instead.
    var TYPE_LABELS = { standard: 'TV', anime: 'Anime', daily: 'Daily' };
    function fillTypeRow(sheet, tmdbId) {
        fetch('/api/video/detail/tmdb/show/' + encodeURIComponent(tmdbId) + '/series-type?suggest=1',
            { headers: { 'Accept': 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (t) {
                var row = sheet.querySelector('[data-vreq-type-row]');
                if (!row || !t || t.owned || !t.anime_folder) return;
                row.innerHTML =
                    '<label class="vreq-sheet-label vreq-sheet-label--gap" for="vreq-type-in">File as' +
                    (t.source === 'hint-tmdb' ? ' <span class="vreq-sheet-note">(TMDB\u2019s suggestion)</span>' : '') +
                    '</label>' +
                    '<select id="vreq-type-in" class="vreq-sheet-select" data-vreq-type>' +
                    ['standard', 'anime', 'daily'].map(function (v) {
                        return '<option value="' + v + '"' + (v === t.series_type ? ' selected' : '') + '>' +
                            esc(TYPE_LABELS[v]) + '</option>';
                    }).join('') + '</select>';
                row.hidden = false;
            })
            .catch(function () { /* the server stores TMDB's suggestion on approve anyway */ });
    }

    // resolves the chosen monitor id, or null when cancelled
    function pickSeasons(opts) {
        var o = {};
        for (var k in (opts || {})) o[k] = opts[k];
        o.kind = 'show';
        return pickRequest(o).then(function (res) { return res ? res.monitor : null; });
    }

    // resolves the reason ('' when left blank), or null when cancelled
    function askReason(opts) {
        opts = opts || {};
        var inner =
            '<div class="vreq-sheet-head"><div class="vreq-sheet-title">' + esc(opts.heading || 'Decline request') + '</div>' +
            (opts.title ? '<div class="vreq-sheet-sub">' + esc(opts.title) + '</div>' : '') + '</div>' +
            '<label class="vreq-sheet-label" for="vreq-reason-in">Reason (optional)</label>' +
            '<textarea id="vreq-reason-in" class="vreq-sheet-input" rows="3" maxlength="500" placeholder="' +
                esc(opts.placeholder || 'They see this') + '"></textarea>' +
            '<div class="vreq-sheet-foot">' +
                '<button type="button" class="vreq-btn vreq-btn--ghost" data-vreq-sheet-cancel>Cancel</button>' +
                '<button type="button" class="vreq-btn vreq-btn--danger" data-vreq-sheet-go>' + esc(opts.confirm || 'Decline') + '</button>' +
            '</div>';
        return openSheet(inner, function (sheet, close) {
            var input = sheet.querySelector('textarea');
            sheet.addEventListener('click', function (e) {
                if (e.target.closest('[data-vreq-sheet-go]')) close((input.value || '').trim());
            });
            if (input) input.focus();
        });
    }

    window.VideoRequestSheet = { pickSeasons: pickSeasons, pickRequest: pickRequest, askReason: askReason,
        askSheet: askSheet,
        monitorLabel: function (m) { return MONITOR_LABELS[m] || ''; } };

    // ── where an approved request stands ───────────────────────────────────
    // the backend stamps approved rows with progress {owned, wanted, failed,
    // total} and state available | partial | failed | on_the_way. rows from
    // before that (or a db hiccup) fall back to in_library / available_at.
    function progressOf(r) {
        var p = (r && r.progress) || {};
        return { owned: Number(p.owned) || 0, wanted: Number(p.wanted) || 0,
            failed: Number(p.failed) || 0, total: Number(p.total) || 0,
            upgrading: Number(p.upgrading) || 0 };
    }

    // where a single row is at: pending | onway | available | denied
    function bucketOf(r) {
        if (r.status === 'pending') return 'pending';
        if (r.status === 'denied') return 'denied';
        if (r.state) return r.state === 'available' ? 'available' : 'onway';
        return (r.in_library || r.available_at) ? 'available' : 'onway';
    }

    // the status words + tone for a row. tone picks the colour:
    // pending | onway | partial | failed | available | denied
    function requestStatus(r) {
        if (!r || r.status === 'pending') return { text: 'Waiting', tone: 'pending' };
        if (r.status === 'denied') return { text: 'Declined', tone: 'denied' };
        // approved and held until an admin picks the release (#2199)
        if (r.awaiting_selection) return { text: 'Approved, waiting for a release to be picked', tone: 'held' };
        var st = r.state;
        if (!st) {
            return (r.in_library || r.available_at)
                ? { text: 'In your library', tone: 'available' }
                : { text: 'On the way', tone: 'onway' };
        }
        var p = progressOf(r);
        var show = r.kind === 'show';
        // #2516: here, and the quality profile still looking for a better copy
        if (st === 'available') {
            return { text: p.upgrading ? 'In your library · looking for a better copy' : 'In your library',
                tone: 'available' };
        }
        if (st === 'failed') return { text: 'Couldn’t find it', tone: 'failed' };
        // #2517: nothing searches it anymore
        if (st === 'stopped') {
            return { text: r.stopped === 'removed' ? 'Taken off the wishlist' : 'No longer on the wishlist',
                tone: 'failed' };
        }
        if (st === 'partial') {
            if (show && p.wanted > 0 && p.total > 0) {
                return { text: p.owned + ' of ' + p.total + ' episodes' +
                    (p.failed ? ' · ' + p.failed + ' failed' : ''), tone: 'partial' };
            }
            return { text: 'Partly here' + (p.failed ? ' · ' + p.failed + ' failed' : ''), tone: 'partial' };
        }
        return { text: stageWord(r) || 'On the way', tone: 'onway' };
    }

    // #2467: what an approved request is doing right now, from the backend's
    // r.search {stage, searches, last_search_at, refusal, next_search_at}
    function stageWord(r) {
        var st = r && r.search && r.search.stage;
        if (st === 'importing') return 'Importing';
        if (st === 'downloading') return 'Downloading';
        if (st === 'not_released') return 'Not out yet';
        if (st === 'waiting') return 'Waiting for its first search';
        if (st === 'not_found' || st === 'refused') return 'Still looking';
        return '';
    }

    // the line under the status: how often it was searched, when, why the
    // best release found was turned down, and when the next search is. ''
    // when there is nothing to add
    function searchLine(r, now) {
        var s = r && r.search;
        if (!s || !s.stage) return '';
        if (s.stage === 'not_released') return 'It gets searched for once it’s released';
        var next = untilTime(s.next_search_at, now);
        if (s.stage === 'waiting') return next ? 'First search ' + next : '';
        if (s.stage !== 'not_found' && s.stage !== 'refused' && s.stage !== 'gave_up') return '';
        var n = Number(s.searches) || 0;
        var parts = [];
        if (n > 0) parts.push('Searched ' + (n === 1 ? 'once' : n + ' times') + (s.refusal ? '' : ', nothing found yet'));
        var when = relativeTime(s.last_search_at, now);
        if (when) parts.push('last ' + when);
        if (s.refusal) parts.push('turned down: ' + s.refusal);
        if (next) parts.push('next search ' + next);
        return parts.join(' · ');
    }

    // 0-100 for a show still arriving, null when a bar would say nothing
    function progressPct(r) {
        if (!r || r.kind !== 'show' || r.status !== 'approved') return null;
        if (r.state !== 'partial' && r.state !== 'on_the_way') return null;
        var p = progressOf(r);
        if (!(p.total > 0)) return null;
        return Math.max(0, Math.min(100, Math.round((p.owned / p.total) * 100)));
    }

    // is there something left for a search to find
    function canSearchAgain(r) {
        if (!r || r.status !== 'approved') return false;
        if (r.state === 'failed' || (r.state === 'partial' && progressOf(r).failed > 0)) return true;
        // #2467: still looking, not out yet or not searched yet: search it now
        var st = r.search && r.search.stage;
        return r.state === 'on_the_way' && (st === 'waiting' || st === 'not_found' ||
            st === 'refused' || st === 'not_released');
    }

    // the chosen profile's name, '' for the default or one that's gone
    function qualityName(profiles, id) {
        var n = Number(id) || 0;
        if (!n) return '';
        for (var i = 0; i < (profiles || []).length; i++) {
            if (Number(profiles[i].id) === n) return profiles[i].name || '';
        }
        return '';
    }

    // what a card should say for this profile's asks, keyed by title identity.
    // 'available' beats 'requested'; declined asks say nothing.
    function cardStates(rows) {
        var out = {};
        (rows || []).forEach(function (r) {
            if (!r || r.status === 'denied' || !rowKey(r)) return;
            var key = rowKey(r);
            var st = (r.status === 'approved' && bucketOf(r) === 'available') ? 'available' : 'requested';
            if (out[key] !== 'available') out[key] = st;
        });
        return out;
    }

    // one identity per title: episodes scope to the season/episode, youtube
    // to the video id (two episodes of a show are different titles)
    function reqKey(kind, tmdb_id, season, episode, youtube_id) {
        if (kind === 'episode') return 'episode:' + tmdb_id + ':' + season + ':' + episode;
        if (kind === 'youtube') return 'youtube:' + youtube_id;
        return kind + ':' + tmdb_id;
    }
    function rowKey(r) {
        return reqKey(r.kind, r.tmdb_id, r.season_number, r.episode_number, r.youtube_id);
    }

    function kindLabel(kind) {
        return kind === 'movie' ? 'Movie' : kind === 'show' ? 'Show'
            : kind === 'episode' ? 'Episode' : kind === 'youtube' ? 'YouTube' : 'Show';
    }

    function quotaSpent(q) {
        return !!(q && Number(q.limit) > 0 && (Number(q.remaining) || 0) <= 0);
    }

    // ── time + avatar + source formatting (#2416) ──────────────────────────
    function parseServerTime(value) {
        if (!value) return null;
        var s = String(value).trim();
        if (!s) return null;
        var iso = /[zZ]|[+-]\d\d:?\d\d$/.test(s) ? s : s.replace(' ', 'T') + 'Z';
        var ms = Date.parse(iso);
        return isFinite(ms) ? ms : null;
    }

    function relativeTime(value, now) {
        var ms = parseServerTime(value);
        if (ms === null) return '';
        var ref = now || Date.now();
        var secs = Math.max(0, Math.round((ref - ms) / 1000));
        if (secs < 60) return 'just now';
        var mins = Math.round(secs / 60);
        if (mins < 60) return mins + ' min ago';
        var hours = Math.round(mins / 60);
        if (hours < 24) return hours + ' hour' + (hours === 1 ? '' : 's') + ' ago';
        var days = Math.round(hours / 24);
        if (days < 30) return days + ' day' + (days === 1 ? '' : 's') + ' ago';
        var months = Math.round(days / 30);
        if (months < 12) return months + ' month' + (months === 1 ? '' : 's') + ' ago';
        var years = Math.round(months / 12);
        return years + ' year' + (years === 1 ? '' : 's') + ' ago';
    }

    // a time still to come, the way relativeTime says one gone: 'in 3 hours'
    function untilTime(value, now) {
        var ms = parseServerTime(value);
        if (ms === null) return '';
        var secs = Math.round((ms - (now || Date.now())) / 1000);
        if (secs < 60) return 'any minute now';
        var mins = Math.round(secs / 60);
        if (mins < 60) return 'in ' + mins + ' min';
        var hours = Math.round(mins / 60);
        if (hours < 24) return 'in ' + hours + ' hour' + (hours === 1 ? '' : 's');
        var days = Math.round(hours / 24);
        return 'in ' + days + ' day' + (days === 1 ? '' : 's');
    }

    function exactTime(value) {
        var ms = parseServerTime(value);
        if (ms === null) return '';
        try {
            return new Date(ms).toLocaleString(undefined, {
                year: 'numeric', month: 'short', day: 'numeric',
                hour: 'numeric', minute: '2-digit'
            });
        } catch (e) {
            return new Date(ms).toISOString();
        }
    }

    function timeTag(value, fallback) {
        var rel = relativeTime(value);
        if (!rel) return '<span class="vreq-muted">' + esc(fallback || '—') + '</span>';
        var exact = exactTime(value);
        var ms = parseServerTime(value);
        var iso = ms !== null ? new Date(ms).toISOString() : '';
        return '<time class="vreq-time" datetime="' + esc(iso) + '" title="' + esc(exact) + '">' + esc(rel) + '</time>';
    }

    function initialsOf(name) {
        var s = String(name || '').trim();
        if (!s) return '?';
        var parts = s.split(/\s+/);
        if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
        return s.slice(0, 1).toUpperCase();
    }

    function safeAvatarUrl(url) {
        var s = String(url || '').trim();
        if (!s) return '';
        if (s.indexOf('/') === 0 || /^https?:\/\//i.test(s) || /^data:image\//i.test(s)) return s;
        return '';
    }

    function avatarHtml(name, avatarUrl, avatarColor, isSystem) {
        if (isSystem || name === 'System') {
            return '<span class="vreq-avatar vreq-avatar--sys" aria-hidden="true">' +
                '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
                '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg></span>';
        }
        var url = safeAvatarUrl(avatarUrl);
        var bg = /^#[0-9a-f]{3,8}$/i.test(String(avatarColor || '')) ? avatarColor : '#4f46e5';
        var init = esc(initialsOf(name));
        if (url) {
            return '<span class="vreq-avatar" style="background:' + esc(bg) + '" aria-hidden="true">' +
                '<img src="' + esc(url) + '" alt="" loading="lazy" onerror="this.remove()">' +
                '<span class="vreq-avatar-init">' + init + '</span></span>';
        }
        return '<span class="vreq-avatar" style="background:' + esc(bg) + '" aria-hidden="true">' +
            '<span class="vreq-avatar-init">' + init + '</span></span>';
    }

    var SOURCE_ICON = '<svg class="vreq-src-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>';
    var HISTORY_ICON = '<svg class="vreq-hist-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l4 2"/></svg>';
    var CHEVRON_ICON = '<svg class="vreq-hist-chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>';

    function sourceLabelOf(src) {
        var s = String(src || 'soulsync').toLowerCase();
        if (s === 'seerr') return 'Seerr';
        if (s === 'soulsync') return 'SoulSync';
        return s.charAt(0).toUpperCase() + s.slice(1);
    }

    // ``anime``: the row is an anime show's (the server marks it, R-D2)
    function kindDisplay(kind, anime) {
        if (anime && kind === 'show') return 'Anime';
        if (anime && kind === 'episode') return 'Anime episode';
        return kind === 'movie' ? 'Movie' : kind === 'show' ? 'TV Show'
            : kind === 'episode' ? 'Episode' : kind === 'youtube' ? 'YouTube' : 'TV Show';
    }
    // what the Media type filter sorts a row under: anime shows and their
    // episodes apart from tv's
    function filterKind(g) {
        if (g.anime && g.kind === 'show') return 'anime';
        if (g.anime && g.kind === 'episode') return 'anime_episode';
        return g.kind;
    }
    var FILTER_KINDS = [
        { value: 'movie', label: 'Movies' }, { value: 'show', label: 'TV Shows' },
        { value: 'anime', label: 'Anime' }, { value: 'episode', label: 'Episodes' },
        { value: 'anime_episode', label: 'Anime episodes' }, { value: 'youtube', label: 'YouTube' }
    ];

    // one group per title per bucket, preserving every individual requester + timeline (#2416)
    function groupRows(rows) {
        var byKey = {}, order = [];
        rows.forEach(function (r) {
            var bucket = bucketOf(r);
            var key = bucket + ':' + rowKey(r);
            var g = byKey[key];
            if (!g) {
                g = byKey[key] = {
                    key: key, bucket: bucket, kind: r.kind, tmdb_id: r.tmdb_id, anime: !!r.anime,
                    title: r.title, year: r.year, poster_url: r.poster_url, monitor: r.monitor,
                    follow: null,
                    quality_profile_id: r.quality_profile_id || null,
                    quality_profile_name: r.quality_profile_name || '',
                    target_library_id: r.target_library_id || null,
                    target_library_name: r.target_library_name || '',
                    season_number: r.season_number, episode_number: r.episode_number,
                    youtube_id: r.youtube_id, channel_youtube_id: r.channel_youtube_id,
                    channel_title: r.channel_title,
                    admin_response: r.admin_response,
                    created_at: r.created_at || null,
                    resolved_at: r.resolved_at || null,
                    available_at: r.available_at || null,
                    approved_by_name: r.approved_by_name || null,
                    approved_by_avatar_url: r.approved_by_avatar_url || null,
                    approved_by_avatar_color: r.approved_by_avatar_color || null,
                    last_modified_at: r.last_modified_at || null,
                    last_modified_by_name: r.last_modified_by_name || null,
                    last_modified_by_avatar_url: r.last_modified_by_avatar_url || null,
                    last_modified_by_avatar_color: r.last_modified_by_avatar_color || null,
                    requested_seasons: [],
                    sources: [],
                    requesters: [],
                    history: [],
                    lead: r, rows: []
                };
                order.push(g);
            }
            g.rows.push(r);
            // new episodes too: anyone who asked for them gets them
            var wants = r.follow === null || r.follow === undefined ? null : !!r.follow;
            g.follow = g.rows.length === 1 ? wants : g.follow === null || wants === null ? null : g.follow || wants;
            if (!g.lead.state && r.state) g.lead = r;
            if (r.awaiting_selection) g.held = true;
            if (!g.quality_profile_id && r.quality_profile_id) g.quality_profile_id = r.quality_profile_id;
            if (!g.quality_profile_name && r.quality_profile_name) g.quality_profile_name = r.quality_profile_name;
            if (!g.target_library_name && r.target_library_name) {
                g.target_library_name = r.target_library_name;
                g.target_library_id = r.target_library_id || null;
            }
            if (!g.poster_url && r.poster_url) g.poster_url = r.poster_url;
            if (!g.admin_response && r.admin_response) g.admin_response = r.admin_response;

            // Earliest created_at across consolidated requests
            var rCreatedMs = parseServerTime(r.created_at);
            var gCreatedMs = parseServerTime(g.created_at);
            if (rCreatedMs !== null && (gCreatedMs === null || rCreatedMs < gCreatedMs)) {
                g.created_at = r.created_at;
            }
            // Latest last_modified_at across consolidated requests
            var rModMs = parseServerTime(r.last_modified_at);
            var gModMs = parseServerTime(g.last_modified_at);
            if (rModMs !== null && (gModMs === null || rModMs > gModMs)) {
                g.last_modified_at = r.last_modified_at;
                g.last_modified_by_name = r.last_modified_by_name || g.last_modified_by_name;
                g.last_modified_by_avatar_url = r.last_modified_by_avatar_url || null;
                g.last_modified_by_avatar_color = r.last_modified_by_avatar_color || null;
            }
            if (!g.resolved_at && r.resolved_at) g.resolved_at = r.resolved_at;
            if (!g.approved_by_name && r.approved_by_name) {
                g.approved_by_name = r.approved_by_name;
                g.approved_by_avatar_url = r.approved_by_avatar_url || null;
                g.approved_by_avatar_color = r.approved_by_avatar_color || null;
            }
            // Sources
            var src = String(r.source || 'soulsync').toLowerCase();
            if (g.sources.indexOf(src) === -1) g.sources.push(src);
            // Specific seasons union
            if (Array.isArray(r.requested_seasons)) {
                r.requested_seasons.forEach(function (sn) {
                    var n = Number(sn);
                    if (isFinite(n) && n >= 0 && g.requested_seasons.indexOf(n) === -1) {
                        g.requested_seasons.push(n);
                    }
                });
            }
            // Individual requester entry retained for consolidated multi-user cards
            g.requesters.push({
                id: r.id,
                profile_id: r.profile_id,
                name: r.requester_name || 'Someone',
                avatar_url: r.requester_avatar_url || null,
                avatar_color: r.requester_avatar_color || '#6366f1',
                created_at: r.created_at || null,
                source: src,
                source_label: r.source_label || sourceLabelOf(src),
                note: r.note || null,
                requested_seasons: Array.isArray(r.requested_seasons) ? r.requested_seasons : null,
                monitor: r.monitor || null
            });
        });

        // Finalize per-group ordering, seasons, and merged history timeline
        order.forEach(function (g) {
            g.requested_seasons.sort(function (a, b) { return a - b; });
            g.requesters.sort(function (a, b) {
                return (parseServerTime(a.created_at) || 0) - (parseServerTime(b.created_at) || 0);
            });
            var seenEv = {}, merged = [];
            g.rows.forEach(function (r) {
                var evs = Array.isArray(r.history) ? r.history : [];
                if (!evs.length && r.created_at) {
                    evs = [{
                        event_type: 'submitted',
                        actor_id: r.profile_id,
                        actor_name: r.requester_name || 'Someone',
                        actor_avatar_url: r.requester_avatar_url || null,
                        actor_avatar_color: r.requester_avatar_color || '#6366f1',
                        source: r.source || 'soulsync',
                        details: r.note || null,
                        created_at: r.created_at
                    }];
                    if ((r.status === 'approved' || r.status === 'denied') && r.resolved_at) {
                        evs.push({
                            event_type: r.status === 'approved' ? 'approved' : 'declined',
                            actor_id: r.resolved_by,
                            actor_name: r.approved_by_name || 'Admin',
                            actor_avatar_url: r.approved_by_avatar_url || null,
                            actor_avatar_color: r.approved_by_avatar_color || null,
                            source: 'soulsync',
                            details: r.admin_response || null,
                            created_at: r.resolved_at
                        });
                    }
                    if (r.available_at) {
                        evs.push({
                            event_type: 'available',
                            actor_id: null,
                            actor_name: 'System',
                            source: 'system',
                            details: g.target_library_name ? 'Available in ' + g.target_library_name : 'Arrived in library',
                            created_at: r.available_at
                        });
                    }
                }
                evs.forEach(function (ev) {
                    // Keep every requester's own submitted event; dedupe shared group events (approved/declined/download_started/available)
                    var key = ev.event_type === 'submitted'
                        ? ('sub:' + r.id + ':' + (ev.actor_id || '') + ':' + (ev.created_at || ''))
                        : (ev.event_type + ':' + (ev.actor_name || '') + ':' + (ev.created_at || '') + ':' + (ev.details || ''));
                    if (seenEv[key]) return;
                    seenEv[key] = 1;
                    merged.push(ev);
                });
            });
            var evRank = { submitted: 0, approved: 1, declined: 1, modified: 2, searched: 2, requeued: 2, found: 3, download_started: 3, available: 4 };
            merged.sort(function (a, b) {
                var ta = parseServerTime(a.created_at) || 0;
                var tb = parseServerTime(b.created_at) || 0;
                if (ta !== tb) return ta - tb;
                return (evRank[a.event_type] || 5) - (evRank[b.event_type] || 5);
            });
            g.history = merged;
        });
        return order;
    }

    function joinNames(names) {
        if (names.length <= 1) return names[0] || '';
        if (names.length === 2) return names[0] + ' and ' + names[1];
        return names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1];
    }

    // may this profile approve or decline the whole group? admins any;
    // a moderator (requests.moderate) anyone's but their own (the server
    // stamps can_decide per row)
    function decides(g) {
        return g.bucket === 'pending' && g.rows.every(function (r) {
            return r.can_decide === undefined ? isAdmin() : !!r.can_decide;
        });
    }
    function mineIn(g) {
        var me = profileId();
        return g.rows.some(function (r) { return me != null && Number(r.profile_id) === Number(me); });
    }
    function decider() { return isAdmin() || state.moderator; }

    // ── a release picked by hand (#2199) ───────────────────────────────────
    // the kind's setting: 'auto' | 'manual' (Requests → Approval settings)
    // an anime show's asks follow anime's setting (tv's until it's saved)
    function holdsByDefault(kind, anime) {
        var a = state.acquisition || {};
        if (kind === 'movie') return a.movie === 'manual';
        if (kind === 'show' || kind === 'episode') {
            return (anime ? (a.anime || a.tv) : a.tv) === 'manual';
        }
        return false;
    }
    // may this viewer pick the release for a held title? admins any, a
    // moderator anyone's but their own (the same people who answer)
    function picks(g) {
        return !!g.held && g.kind !== 'youtube' && (isAdmin() || (state.moderator && !mineIn(g)));
    }
    // the video release picker for a held movie or episode. a show has a
    // season or more waiting: those are picked on Requests → Pick a release
    function pickRelease(g) {
        var vd = window.VideoDownload;
        if (!vd || !vd.manualSearch) { toast('The release picker isn’t loaded. Reload the page.', 'error'); return; }
        var ep = g.kind === 'episode';
        vd.manualSearch({
            title: ep ? String(g.title || '').replace(/ S\d+E\d+$/, '') : g.title,
            scope: ep ? 'episode' : 'movie',
            season: ep ? g.season_number : null, episode: ep ? g.episode_number : null,
            year: g.year || null, poster: g.poster_url || null,
            mediaId: g.tmdb_id, mediaSource: 'tmdb', tmdbId: g.tmdb_id
        });
    }
    // #2467: the ways in from an approved request still on its way: the
    // release picker (who answers requests, a movie or an episode), the
    // asker's own wishlist row (wishlists are per profile, so only theirs),
    // and Downloads while it's downloading or importing
    function shortcuts(g, viewer) {
        var r = g && g.lead;
        if (!r || r.status !== 'approved' || g.kind === 'youtube') return [];
        if (r.state !== 'on_the_way' && r.state !== 'partial') return [];
        var out = [];
        if (viewer.decides && !g.held && (g.kind === 'movie' || g.kind === 'episode')) {
            out.push({ id: 'manual', label: 'Manual search' });
        }
        if (viewer.mine) {
            var title = g.kind === 'episode' ? String(g.title || '').replace(/ S\d+E\d+$/, '') : String(g.title || '');
            out.push({ id: 'wishlist', label: 'Wishlist',
                href: '/wishlist?media=' + (g.kind === 'movie' ? 'movies' : 'tv') + '&q=' + encodeURIComponent(title) });
        }
        var st = r.search && r.search.stage;
        if (st === 'downloading' || st === 'importing') {
            out.push({ id: 'downloads', label: 'Downloads', href: '/active-downloads?media=video' });
        }
        return out;
    }
    function shortcutsHtml(g) {
        var list = shortcuts(g, { decides: decider(), mine: mineIn(g) });
        if (!list.length) return '';
        return '<div class="vreq-shortcuts">' + list.map(function (c) {
            return c.href
                ? '<a class="vreq-shortcut" href="' + esc(c.href) + '">' + esc(c.label) + '</a>'
                : '<button class="vreq-shortcut" type="button" data-vreq-manual="' + esc(g.key) + '">' + esc(c.label) + '</button>';
        }).join('') + '</div>';
    }
    function releaseToAuto(g) {
        act('/api/video/requests/' + g.rows[0].id + '/auto', 'POST', {}, 'It downloads automatically now');
    }

    function whoAsked(g) {
        if (!isAdmin() && !state.seeAll) return 'You asked';
        var seen = {}, names = [];
        g.rows.forEach(function (r) {
            var n = r.requester_name || 'Someone';
            if (!seen[n]) { seen[n] = 1; names.push(n); }
        });
        return joinNames(names) + ' asked';
    }

    var TABS = [
        { id: 'pending', label: 'Waiting', counted: true },
        { id: 'onway', label: 'On the way', counted: true },
        { id: 'available', label: 'Available' },
        { id: 'denied', label: 'Declined' },
        { id: 'all', label: 'All' }
    ];

    function effectiveQuality(g) {
        return g.quality_profile_name || qualityName(profilesCache.list, g.quality_profile_id) ||
            (g.kind === 'youtube' ? 'YouTube' : 'Default');
    }

    function effectiveLibrary(g) {
        if (g.target_library_name) return g.target_library_name;
        if (g.kind === 'youtube') return 'YouTube';
        return g.kind === 'movie' ? 'Movies' : g.anime ? 'Anime' : 'TV Shows';
    }

    function hasActiveFilters() {
        var f = state.filters || {};
        return !!(f.requester || f.kind || f.library || f.quality);
    }

    var STATUS_SORT_RANK = { pending: 0, held: 1, partial: 2, onway: 3, failed: 4, available: 5, denied: 6 };

    function visibleGroups(groups) {
        var f = state.filters || {};
        var list = state.tab === 'all'
            ? groups.slice()
            : groups.filter(function (g) { return g.bucket === state.tab; });
        if (f.requester) {
            list = list.filter(function (g) {
                return g.requesters.some(function (rq) { return rq.name === f.requester; });
            });
        }
        if (f.kind) {
            list = list.filter(function (g) { return filterKind(g) === f.kind; });
        }
        if (f.library) {
            list = list.filter(function (g) { return effectiveLibrary(g) === f.library; });
        }
        if (f.quality) {
            list = list.filter(function (g) { return effectiveQuality(g) === f.quality; });
        }
        var sort = state.sort || 'requested_desc';
        list.sort(function (a, b) {
            if (sort === 'requested_asc') {
                return (parseServerTime(a.created_at) || 0) - (parseServerTime(b.created_at) || 0);
            }
            if (sort === 'modified_desc') {
                var ma = parseServerTime(a.last_modified_at || a.resolved_at || a.created_at) || 0;
                var mb = parseServerTime(b.last_modified_at || b.resolved_at || b.created_at) || 0;
                return mb - ma;
            }
            if (sort === 'requester_asc') {
                var ra = (a.requesters[0] && a.requesters[0].name) || '';
                var rb = (b.requesters[0] && b.requesters[0].name) || '';
                return ra.localeCompare(rb) || ((parseServerTime(b.created_at) || 0) - (parseServerTime(a.created_at) || 0));
            }
            if (sort === 'status_asc') {
                var sa = STATUS_SORT_RANK[requestStatus(a.lead).tone];
                if (sa === undefined) sa = 9;
                var sb = STATUS_SORT_RANK[requestStatus(b.lead).tone];
                if (sb === undefined) sb = 9;
                if (sa !== sb) return sa - sb;
                return (parseServerTime(b.created_at) || 0) - (parseServerTime(a.created_at) || 0);
            }
            // default: requested_desc (newest first)
            return (parseServerTime(b.created_at) || 0) - (parseServerTime(a.created_at) || 0);
        });
        return list;
    }

    function emptyText() {
        if (hasActiveFilters()) {
            return 'No requests match the current filters.';
        }
        if (state.tab === 'pending') {
            return decider()
                ? 'Nothing waiting. When someone asks for a movie or show, it lands here.'
                : 'Nothing waiting. Hit Request on any movie or show you want.';
        }
        if (state.tab === 'onway') return 'Nothing on the way right now.';
        if (state.tab === 'available') return 'Nothing has arrived yet.';
        if (state.tab === 'denied') return 'Nothing declined.';
        return isAdmin() ? 'No requests yet.' : 'You haven’t asked for anything yet.';
    }

    // ── the title's own page (#2715 #2716) ──────────────────────────────────
    // a real link (a new tab, a copied address), opened in place on a plain
    // click: the movie or show, or one of its seasons (?season=N). its data
    // comes from TMDB, so a title not in the library yet opens too
    function detailHref(g, season) {
        if (g.kind === 'youtube' || !g.tmdb_id) return null;
        var kind = g.kind === 'episode' ? 'show' : g.kind;   // an episode opens its show
        return '/video-detail/tmdb/' + esc(kind) + '/' + esc(g.tmdb_id) + (season != null ? '?season=' + esc(season) : '');
    }
    function seasonLink(g, season, text, label) {
        var href = detailHref(g, season);
        if (!href) return '<span class="vreq-season-pill">' + esc(text) + '</span>';
        return '<a class="vreq-season-pill vreq-season-link" href="' + href + '" data-vreq-open data-vreq-season="' +
            esc(season) + '" aria-label="' + esc(label) + '" title="' + esc(label) + '">' + esc(text) + '</a>';
    }

    // ── render ──────────────────────────────────────────────────────────────
    function seasonsHtml(g) {
        if (g.kind === 'episode' && g.season_number != null && g.episode_number != null) {
            var ep = 'S' + String(g.season_number).padStart(2, '0') + 'E' + String(g.episode_number).padStart(2, '0');
            return '<div class="vreq-seasons"><span class="vreq-seasons-lbl">Episode</span>' +
                seasonLink(g, g.season_number, ep, 'View ' + g.title + ' season ' + g.season_number) + '</div>';
        }
        if (g.kind !== 'show') return '';
        if (g.requested_seasons && g.requested_seasons.length) {
            return '<div class="vreq-seasons"><span class="vreq-seasons-lbl">Seasons</span>' +
                g.requested_seasons.map(function (s) {
                    return seasonLink(g, s, s === 0 ? 'Specials' : String(s),
                        'View ' + g.title + (s === 0 ? ' specials' : ' season ' + s));
                }).join('') + '</div>';
        }
        var label = MONITOR_LABELS[g.monitor];
        if (!label) return '';
        if (g.follow === false) label += ', no new episodes';
        return '<div class="vreq-seasons"><span class="vreq-seasons-txt">' + esc(label) + '</span></div>';
    }

    function requestersHtml(g) {
        var canSeeNames = isAdmin() || state.seeAll;
        var me = profileId();
        var list = g.requesters || [];
        if (!canSeeNames || list.length <= 1) {
            var r0 = list[0];
            var display = !canSeeNames ? 'You' : (r0 && r0.name) || 'Someone';
            return '<span class="vreq-person">' +
                avatarHtml(display, r0 && r0.avatar_url, r0 && r0.avatar_color, false) +
                '<span class="vreq-person-name">' + esc(display) + '</span></span>';
        }
        // Multiple requesters consolidated on one media card: retain every individual requester + date
        return '<div class="vreq-requesters">' + list.map(function (rq) {
            var isMe = me != null && Number(rq.profile_id) === Number(me);
            var label = isMe ? rq.name + ' (You)' : rq.name;
            var dateBit = rq.created_at ? '<span class="vreq-req-chip-at">' + timeTag(rq.created_at) + '</span>' : '';
            var srcBit = rq.source === 'seerr' ? '<span class="vreq-req-chip-src">Seerr</span>' : '';
            return '<span class="vreq-req-chip">' +
                avatarHtml(rq.name, rq.avatar_url, rq.avatar_color, false) +
                '<span class="vreq-req-chip-name">' + esc(label) + '</span>' +
                dateBit + srcBit + '</span>';
        }).join('') + '</div>';
    }

    function sourcesHtml(g) {
        var srcs = (g.sources && g.sources.length) ? g.sources : ['soulsync'];
        return '<span class="vreq-sources">' + srcs.map(function (s) {
            var lbl = sourceLabelOf(s);
            var ext = s !== 'soulsync';
            return '<span class="vreq-source' + (ext ? ' vreq-source--ext' : '') + '">' +
                (ext ? SOURCE_ICON : '') + esc(lbl) + '</span>';
        }).join('') + '</span>';
    }

    var EVENT_LABELS = {
        submitted: 'Request submitted',
        approved: 'Request approved',
        declined: 'Request declined',
        modified: 'Request updated',
        download_started: 'Download initiated',
        available: 'Available in library',
        // #2467: what the searches found, one entry for a run of fruitless ones
        searched: 'Searched',
        found: 'Found a release',
        // #2517: its wishlist row had dropped off and was put back, or its
        // asker took it off (which stops it)
        requeued: 'Back on the wishlist',
        wish_removed: 'Taken off the wishlist'
    };

    function historyPanelHtml(g, open) {
        var evs = g.history || [];
        if (!open) return '';
        if (!evs.length) {
            return '<div class="vreq-history-panel" data-vreq-history-panel><div class="vreq-history-empty">No history events recorded yet.</div></div>';
        }
        return '<div class="vreq-history-panel" data-vreq-history-panel><ol class="vreq-timeline">' +
            evs.map(function (ev) {
                var type = String(ev.event_type || 'modified');
                var label = EVENT_LABELS[type] || 'Event';
                var actor = ev.actor_name || (type === 'available' || type === 'download_started' ||
                    type === 'searched' || type === 'found' || type === 'requeued' ? 'System' : '');
                // (wish_removed carries the person who took it off)
                var isSys = !ev.actor_id && (actor === 'System' || ev.source === 'system');
                var srcBadge = (type === 'submitted' && ev.source && ev.source !== 'soulsync')
                    ? ' <span class="vreq-tl-src">via ' + esc(sourceLabelOf(ev.source)) + '</span>' : '';
                return '<li class="vreq-tl-item vreq-tl-item--' + esc(type) + '">' +
                    '<span class="vreq-tl-dot" aria-hidden="true"></span>' +
                    '<div class="vreq-tl-body">' +
                        '<div class="vreq-tl-top">' +
                            '<span class="vreq-tl-title">' + esc(label) + srcBadge + '</span>' +
                            '<span class="vreq-tl-when">' + timeTag(ev.created_at) + '</span>' +
                        '</div>' +
                        (actor ? '<div class="vreq-tl-actor">' +
                            avatarHtml(actor, ev.actor_avatar_url, ev.actor_avatar_color, isSys) +
                            '<span>' + esc(actor) + '</span></div>' : '') +
                        (ev.details ? '<div class="vreq-tl-detail">' + esc(ev.details) + '</div>' : '') +
                    '</div></li>';
            }).join('') +
        '</ol></div>';
    }

    function row(g) {
        var poster = g.poster_url
            ? '<img class="vreq-poster" src="' + esc(g.poster_url) + '" alt="" loading="lazy" onerror="this.style.visibility=\'hidden\'">'
            : '<div class="vreq-poster vreq-poster--ph">' + (g.kind === 'movie' ? '🎬' : g.kind === 'youtube' ? '▶️' : '📺') + '</div>';
        var href = detailHref(g, null);
        // the poster opens it too: one tab stop (the title), the poster a big target for the pointer
        if (href) poster = '<a class="vreq-poster-link" href="' + href + '" data-vreq-open tabindex="-1" aria-hidden="true">' + poster + '</a>';
        var titleText = href
            ? '<a class="vreq-title-t vreq-title-link" href="' + href + '" data-vreq-open>' + esc(g.title) + '</a>'
            : '<span class="vreq-title-t">' + esc(g.title) + '</span>';
        var headerMeta = [g.year, kindDisplay(g.kind, g.anime)].filter(Boolean).join(' · ');
        var st = requestStatus(g.lead);
        var pct = progressPct(g.lead);
        var bar = pct == null ? ''
            : '<div class="vreq-progress" role="progressbar" aria-label="Episodes here" aria-valuemin="0"' +
              ' aria-valuemax="100" aria-valuenow="' + pct + '"><span style="width:' + pct + '%"></span></div>';
        var notes = g.rows.filter(function (r) { return r.note; }).map(function (r) {
            return '<div class="vreq-note">“' + esc(r.note) + '”' +
                ((isAdmin() || state.seeAll) && r.requester_name ? ' <span class="vreq-note-by">' + esc(r.requester_name) + '</span>' : '') + '</div>';
        }).join('');
        var first = g.rows[0];
        var approve = decides(g)
            ? '<button class="vreq-btn vreq-btn--primary" type="button" data-vreq-approve="' + first.id + '"' +
              (holdsByDefault(g.kind, g.anime) ? ' title="Approve, then pick its release"' : '') + '>Approve</button>'
            : '';
        if (!approve && isAdmin() && canSearchAgain(g.lead)) {
            approve = '<button class="vreq-btn" type="button" data-vreq-search="' + esc(g.key) + '">' +
                (g.lead.state === 'on_the_way' ? 'Search now' : 'Search again') + '</button>';
        }
        if (!approve && picks(g)) {
            approve = g.kind === 'show'
                ? '<a class="vreq-btn vreq-btn--primary" href="/requests?tab=pick" data-vreq-pick-tab>Pick releases</a>'
                : '<button class="vreq-btn vreq-btn--primary" type="button" data-vreq-pick="' + esc(g.key) + '">Pick release</button>';
        }

        // Metadata grid fields (#2416)
        var resolved = g.bucket !== 'pending';
        var decisionVerb = g.bucket === 'denied' ? 'Declined' : 'Approved';
        var decisionBlock = '';
        if (resolved && (g.approved_by_name || g.resolved_at)) {
            var deciderName = g.approved_by_name || 'Admin';
            decisionBlock =
                '<div class="vreq-field"><div class="vreq-field-lbl">' + decisionVerb + ' by</div>' +
                    '<div class="vreq-field-val"><span class="vreq-person">' +
                        avatarHtml(deciderName, g.approved_by_avatar_url, g.approved_by_avatar_color, deciderName === 'System' || deciderName === 'Auto-approval') +
                        '<span class="vreq-person-name">' + esc(deciderName) + '</span></span></div></div>' +
                '<div class="vreq-field"><div class="vreq-field-lbl">' + decisionVerb + ' on</div>' +
                    '<div class="vreq-field-val">' + timeTag(g.resolved_at) + '</div></div>';
        }
        var lastModHtml = g.last_modified_at
            ? '<span class="vreq-lastmod">' + timeTag(g.last_modified_at) +
              (g.last_modified_by_name ? ' <span class="vreq-lastmod-by">by ' + esc(g.last_modified_by_name) + '</span>' : '') +
              '</span>'
            : '<span class="vreq-muted">Not modified</span>';

        var metaGrid =
            '<div class="vreq-meta-grid">' +
                '<div class="vreq-field' + (g.requesters.length > 1 ? ' vreq-field--wide' : '') + '">' +
                    '<div class="vreq-field-lbl">Requested by' + (g.requesters.length > 1 ? ' (' + g.requesters.length + ')' : '') + '</div>' +
                    '<div class="vreq-field-val">' + requestersHtml(g) + '</div>' +
                '</div>' +
                (g.requesters.length > 1 ? '' :
                    '<div class="vreq-field"><div class="vreq-field-lbl">Requested on</div>' +
                        '<div class="vreq-field-val">' + timeTag(g.created_at) + '</div></div>') +
                decisionBlock +
                '<div class="vreq-field"><div class="vreq-field-lbl">Target library</div>' +
                    '<div class="vreq-field-val">' + esc(effectiveLibrary(g)) + '</div></div>' +
                '<div class="vreq-field"><div class="vreq-field-lbl">Quality profile</div>' +
                    '<div class="vreq-field-val">' + esc(effectiveQuality(g)) + '</div></div>' +
                '<div class="vreq-field"><div class="vreq-field-lbl">Request source</div>' +
                    '<div class="vreq-field-val">' + sourcesHtml(g) + '</div></div>' +
                '<div class="vreq-field"><div class="vreq-field-lbl">Last modified</div>' +
                    '<div class="vreq-field-val">' + lastModHtml + '</div></div>' +
            '</div>';

        var open = !!state.expanded[g.key];
        var evCount = (g.history && g.history.length) || 0;
        var footer =
            '<div class="vreq-card-foot">' +
                '<button type="button" class="vreq-history-toggle' + (open ? ' is-open' : '') + '" ' +
                    'data-vreq-history="' + esc(g.key) + '" aria-expanded="' + (open ? 'true' : 'false') + '">' +
                    '<span class="vreq-history-toggle-l">' + HISTORY_ICON +
                        '<span>' + (open ? 'Hide request history' : 'View request history') + '</span>' +
                        (evCount ? '<span class="vreq-history-count">' + evCount + '</span>' : '') +
                    '</span>' +
                    CHEVRON_ICON +
                '</button>' +
                historyPanelHtml(g, open) +
            '</div>';

        return '<article class="vreq-row vreq-card" data-vreq-row="' + esc(g.key) + '">' +
            '<div class="vreq-card-head">' +
                poster +
                '<div class="vreq-main">' +
                    '<div class="vreq-title">' + titleText + '</div>' +
                    (headerMeta ? '<div class="vreq-sub">' + esc(headerMeta) + '</div>' : '') +
                    seasonsHtml(g) +
                    '<div class="vreq-status-row"><span class="vreq-status vreq-status-pill vreq-status--' + st.tone + '">' + esc(st.text) + '</span></div>' +
                    (searchLine(g.lead) ? '<div class="vreq-search-line">' + esc(searchLine(g.lead)) + '</div>' : '') +
                    shortcutsHtml(g) +
                    bar +
                '</div>' +
                '<div class="vreq-actions">' +
                    approve +
                    '<button class="vreq-more" type="button" data-vreq-more="' + esc(g.key) + '" aria-label="More">⋯</button>' +
                '</div>' +
            '</div>' +
            metaGrid +
            (notes ? '<div class="vreq-notes-wrap">' + notes + '</div>' : '') +
            (g.bucket === 'denied' && g.admin_response
                ? '<div class="vreq-notes-wrap"><div class="vreq-note vreq-note--admin">“' + esc(g.admin_response) + '”</div></div>' : '') +
            footer +
        '</article>';
    }

    function uniqueSorted(arr) {
        var seen = {}, out = [];
        arr.forEach(function (v) {
            if (!v || seen[v]) return;
            seen[v] = 1;
            out.push(v);
        });
        out.sort(function (a, b) { return a.localeCompare(b); });
        return out;
    }

    function selectHtml(attr, label, value, options) {
        return '<label class="vreq-ctrl"><span class="vreq-ctrl-lbl">' + esc(label) + '</span>' +
            '<select class="vreq-ctrl-sel" ' + attr + ' aria-label="' + esc(label) + '">' +
            options.map(function (o) {
                return '<option value="' + esc(o.value) + '"' + (o.value === value ? ' selected' : '') + '>' +
                    esc(o.label) + '</option>';
            }).join('') + '</select></label>';
    }

    function renderToolbar(groups, shownCount) {
        var host = $('[data-vreq-toolbar]');
        if (!host) return;
        var tabs = TABS.map(function (t) {
            var n = t.id === 'all' ? groups.length
                : groups.filter(function (g) { return g.bucket === t.id; }).length;
            return '<button type="button" class="vreq-tab' + (state.tab === t.id ? ' active' : '') +
                '" role="tab" aria-selected="' + (state.tab === t.id) + '" data-vreq-tab="' + t.id + '">' +
                t.label + (t.counted && n ? ' · ' + n : '') + '</button>';
        }).join('');
        var resolved = groups.some(function (g) { return g.bucket !== 'pending'; });
        var clear = resolved
            ? '<button type="button" class="vreq-clear" data-vreq-clear>Clear history</button>'
            : '';

        // Filter + Sort controls (#2416)
        var f = state.filters || {};
        var requesters = uniqueSorted(groups.reduce(function (acc, g) {
            g.requesters.forEach(function (rq) { acc.push(rq.name); });
            return acc;
        }, []));
        var libraries = uniqueSorted(groups.map(effectiveLibrary));
        var qualities = uniqueSorted(groups.map(effectiveQuality));
        var kindsPresent = uniqueSorted(groups.map(filterKind));

        var controls = [];
        if ((isAdmin() || state.seeAll) && requesters.length > 0) {
            controls.push(selectHtml('data-vreq-filter="requester"', 'Requester', f.requester,
                [{ value: '', label: 'All requesters' }].concat(requesters.map(function (r) { return { value: r, label: r }; }))));
        }
        if (kindsPresent.length > 1 || f.kind) {
            var kindOpts = [{ value: '', label: 'All types' }];
            FILTER_KINDS.forEach(function (k) {
                if (kindsPresent.indexOf(k.value) !== -1 || f.kind === k.value) kindOpts.push(k);
            });
            controls.push(selectHtml('data-vreq-filter="kind"', 'Media type', f.kind, kindOpts));
        }
        if (libraries.length > 0) {
            controls.push(selectHtml('data-vreq-filter="library"', 'Library', f.library,
                [{ value: '', label: 'All libraries' }].concat(libraries.map(function (l) { return { value: l, label: l }; }))));
        }
        if (qualities.length > 0) {
            controls.push(selectHtml('data-vreq-filter="quality"', 'Quality', f.quality,
                [{ value: '', label: 'All qualities' }].concat(qualities.map(function (q) { return { value: q, label: q }; }))));
        }
        controls.push(selectHtml('data-vreq-sort', 'Sort', state.sort, [
            { value: 'requested_desc', label: 'Request date (newest)' },
            { value: 'requested_asc', label: 'Request date (oldest)' },
            { value: 'modified_desc', label: 'Last modified' },
            { value: 'requester_asc', label: 'Requester (A–Z)' },
            { value: 'status_asc', label: 'Status' }
        ]));

        var tabTotal = state.tab === 'all' ? groups.length
            : groups.filter(function (g) { return g.bucket === state.tab; }).length;
        var resetBtn = hasActiveFilters()
            ? '<button type="button" class="vreq-ctrl-reset" data-vreq-reset-filters>Reset (' + shownCount + '/' + tabTotal + ')</button>'
            : '';

        host.innerHTML =
            '<div class="vreq-toolbar-top">' +
                '<div class="vreq-tabs" role="tablist">' + tabs + '</div>' +
                clear +
            '</div>' +
            (groups.length > 0
                ? '<div class="vreq-controls" role="region" aria-label="Filter and sort requests">' +
                    controls.join('') + resetBtn + '</div>'
                : '');
    }

    // "2 of 3 requests left this week", or that they're used up
    function quotaLine(q) {
        if (!q || !(Number(q.limit) > 0)) return '';
        var limit = Number(q.limit), left = Math.max(0, Number(q.remaining) || 0), days = Number(q.days) || 7;
        var span = days === 1 ? 'today' : days === 7 ? 'this week' : days === 30 ? 'this month' : 'in the last ' + days + ' days';
        var word = kindWord(q);
        var noun = word + (limit === 1 ? 'request' : 'requests');
        if (left <= 0) return limit === 1 ? 'You’ve used your ' + noun + ' ' + span : 'You’ve used all ' + limit + ' ' + noun + ' ' + span;
        return left + ' of ' + limit + ' ' + noun + ' left ' + span;
    }
    // every limited kind's line, for the page header ("2 of 5 movie
    // requests left this week · 1 of 3 TV requests left this week"), anime's
    // too when the server sends one
    function quotasLine(qs, fallback) {
        var lines = ['movies', 'tv', 'anime'].map(function (k) { return qs && qs[k] ? quotaLine(qs[k]) : ''; })
            .filter(Boolean);
        return lines.length ? lines.join(' · ') : quotaLine(fallback);
    }
    // the quota an ask of this kind spends (a youtube video rides with TV,
    // or movies for a profile without TV, like the server's ask_limit_kind;
    // an anime show or episode spends anime's when the server sent one)
    function quotaFor(qs, kind, fallback, anime) {
        if (!qs) return fallback || null;
        if (anime && (kind === 'show' || kind === 'episode') && qs.anime) return qs.anime;
        var perms = window.SoulSyncPerms;
        var tv = !perms || perms.access('tv') || !perms.access('movies');
        var k = kind === 'movie' ? 'movies' : kind === 'youtube' ? (tv ? 'tv' : 'movies') : 'tv';
        return qs[k] || null;
    }

    // the header: the quiet quota line for members, approve all for admins
    function renderHead(groups) {
        var head = $('.vreq-head');
        if (!head) return;
        var text = head.querySelector('.vreq-head-text');
        if (!text) {
            text = document.createElement('div');
            text.className = 'vreq-head-text';
            while (head.firstChild) text.appendChild(head.firstChild);
            head.appendChild(text);
        }
        var quota = text.querySelector('.vreq-quota');
        var line = isAdmin() ? '' : quotasLine(state.quotas, state.quota);
        if (line && !quota) {
            quota = document.createElement('p');
            quota.className = 'vreq-quota';
            text.appendChild(quota);
        }
        if (quota) { quota.textContent = line; quota.hidden = !line; }

        var waiting = groups.filter(function (g) { return g.bucket === 'pending'; }).length;
        var btn = head.querySelector('[data-vreq-approve-all]');
        if (decider() && waiting > 1) {
            if (!btn) {
                btn = document.createElement('button');
                btn.type = 'button';
                btn.className = 'vreq-btn';
                btn.setAttribute('data-vreq-approve-all', '');
                btn.textContent = 'Approve all';
                head.appendChild(btn);
            }
            btn.hidden = false;
            btn.setAttribute('data-count', String(waiting));
        } else if (btn) {
            btn.hidden = true;
        }
    }

    function render() {
        var subH = $('.vreq-sub-h');
        if (subH) {
            subH.textContent = decider()
                ? 'What your household asked for. Approve once, everyone who asked hears about it.'
                : state.seeAll ? 'What everyone asked for, and where it’s at.'
                    : 'What you asked for, and where it’s at.';
        }
        var groups = groupRows(state.rows);
        state.groups = groups;
        var shown = visibleGroups(groups);
        renderHead(groups);
        renderToolbar(groups, shown.length);
        var host = $('[data-vreq-list]');
        if (!host) return;
        host.innerHTML = shown.length
            ? shown.map(row).join('')
            : '<div class="vreq-empty">' + emptyText() + '</div>';
    }

    function findGroup(key) {
        var gs = state.groups || [];
        for (var i = 0; i < gs.length; i++) if (gs[i].key === key) return gs[i];
        return null;
    }

    /** the badge counts what waits for an answer. the button hides only
     *  when nothing waits and nothing is on the way (#2593: an admin with
     *  13 on the way lost the button). active undefined: the page's own
     *  list, which can only bring the button back. anime: how many of the
     *  waiting are anime asks (the server says only while there is an anime
     *  side): the main badge is the rest, the anime badge beside it is
     *  anime; the two add up to n */
    function setBadge(n, active, anime) {
        var b = $('[data-video-requests-badge]');
        if (!b) return;
        var a = Math.max(0, Math.min(Number(anime) || 0, n));
        b.textContent = n - a;
        b.classList.toggle('hidden', !(n - a));
        var ab = $('[data-video-requests-anime-badge]');
        if (ab) {
            ab.textContent = a;
            ab.classList.toggle('hidden', !a);
            // waiting on this profile: anime's outline goes amber too (#2821)
            ab.classList.toggle('dl-nav-badge--attention', !!(state.moderator && a));
        }
        // waiting on this profile to answer: amber, and the dashboard row (#2821)
        if (window.reportRequestsPending) window.reportRequestsPending('video', state.moderator ? n : 0);
        var nav = b.closest('.nav-button');
        if (!nav) return;
        if (active === undefined) {
            if (n) nav.classList.remove('nav-idle');
        } else {
            nav.classList.toggle('nav-idle', !(n || active));
        }
    }

    function load() {
        state.loaded = true;
        // the named quality profiles label rows and fill the approve sheet
        loadProfiles().then(function () { if (state.groups) render(); });
        fetch('/api/video/requests', { headers: { 'Accept': 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) {
                if (!d || !d.success) return;
                state.rows = d.requests || [];
                state.quota = d.quota || null;
                state.quotas = d.quotas || null;
                state.moderator = !!d.moderator;
                state.seeAll = !!d.see_all;
                state.acquisition = d.acquisition || null;
                setBadge(d.pending || 0, undefined, state.rows.filter(function (r) {
                    return r.status === 'pending' && r.anime;
                }).length);
                remember(d);
                render();
                // back from a title opened here: the same card, in view (#2715)
                if (state.returnTo) {
                    var back = document.querySelector('[data-vreq-row="' + (window.CSS && CSS.escape ? CSS.escape(state.returnTo) : state.returnTo) + '"]');
                    state.returnTo = null;
                    if (back) back.scrollIntoView({ block: 'center' });
                }
            })
            .catch(function () { /* keep last */ });
    }

    function act(url, method, body, okMsg) {
        return fetch(url, { method: method,
            headers: { 'Content-Type': 'application/json' },
            body: body == null ? undefined : JSON.stringify(body) })
            .then(function (r) { return r.json().catch(function () { return null; }).then(function (j) { return { ok: r.ok, j: j }; }); })
            .then(function (res) {
                if (!res.ok || !res.j || !res.j.success) {
                    toast((res.j && res.j.error) || 'That didn’t work', 'error');
                    return null;
                }
                if (typeof okMsg === 'function') okMsg = okMsg(res.j);
                if (okMsg) toast(okMsg, 'success');
                return res.j;
            })
            .catch(function () { toast('That didn’t work', 'error'); return null; })
            .then(function (j) { load(); return j; });
    }

    // opts: {monitor?, quality_profile_id?} from the approve sheet
    function approve(g, opts, btn) {
        if (btn) { btn.disabled = true; btn.textContent = 'Approving…'; }
        opts = opts || {};
        var body = {};
        if (opts.monitor) body.monitor = opts.monitor;
        if (typeof opts.follow === 'boolean') body.follow = opts.follow;
        if (Number(opts.quality_profile_id) > 0) body.quality_profile_id = Number(opts.quality_profile_id);
        if (opts.series_type) body.series_type = opts.series_type;
        // the approver's choice for this one (#2199); left out, the setting decides
        if (opts.acquisition) body.acquisition = opts.acquisition;
        return act('/api/video/requests/' + g.rows[0].id + '/approve', 'POST', body, function (j) {
            if (j.acquisition === 'manual') return 'Approved. Pick its release when you’re ready';
            var who = (j.approved || 0) > 1 ? 'Everyone who asked' : (isAdmin() && g.rows[0].requester_name) || 'They';
            if (j.kind === 'movie') return 'Approved. ' + who + ' will hear when it lands';
            if (j.following === false) return 'Approved. ' + (j.wished || 0) + ' episodes wanted, new ones not added';
            return 'Approved. Following the show' + (j.wished ? ', ' + j.wished + ' episodes wanted' : '');
        });
    }

    function decline(g) {
        var names = whoAsked(g).replace(/ asked$/, '');
        askReason({ title: g.title, placeholder: names ? names + ' sees this' : 'They see this' })
            .then(function (reason) {
                if (reason === null) return;
                act('/api/video/requests/' + g.rows[0].id + '/deny', 'POST', { response: reason }, 'Declined');
            });
    }

    function withdraw(g) {
        var go = function () {
            Promise.all(g.rows.map(function (r) {
                return fetch('/api/video/requests/' + r.id, { method: 'DELETE' });
            })).then(function () { toast('Request withdrawn', 'info'); load(); })
              .catch(function () { toast('That didn’t work', 'error'); load(); });
        };
        if (typeof showConfirmDialog !== 'function') { go(); return; }
        showConfirmDialog({ title: 'Withdraw request', message: 'Take back your request for ' + g.title + '?',
            confirmText: 'Withdraw', destructive: true }).then(function (yes) { if (yes) go(); });
    }

    // admin: search a title now on every source, its backoff cleared. the
    // rows are on the requesters' wishlists, so it goes through the request
    // (#2467), not the admin's own wishlist
    function searchAgain(g) {
        act('/api/video/requests/' + g.lead.id + '/search', 'POST', {},
            function (j) {
                if (j.missing_target) return 'Set a download folder first';
                if (!j.total) return 'Nothing left to search for';
                return j.queued ? 'Searching again' : 'Already searching';
            });
    }

    function removeGroup(g) {
        Promise.all(g.rows.map(function (r) {
            return fetch('/api/video/requests/' + r.id, { method: 'DELETE' });
        })).then(load).catch(load);
    }

    // admin: every waiting title in one go, after a confirm naming the count
    function approveAll(btn) {
        var n = parseInt(btn.getAttribute('data-count'), 10) || 0;
        var go = function () {
            btn.disabled = true;
            btn.textContent = 'Approving…';
            act('/api/video/requests/approve-all', 'POST', {}, function (j) {
                var ok = j.approved || 0, bad = j.failed || 0;
                if (!ok && !bad) return 'Nothing was waiting';
                return 'Approved ' + ok + ' request' + (ok === 1 ? '' : 's') +
                    (bad ? ', ' + bad + ' couldn’t be added' : '. Everyone who asked will hear');
            }).then(function () { btn.disabled = false; btn.textContent = 'Approve all'; });
        };
        if (typeof showConfirmDialog !== 'function') { go(); return; }
        showConfirmDialog({
            title: 'Approve all ' + n + ' requests?',
            message: 'Everything waiting goes to the wishlist, and everyone who asked hears it’s on the way.',
            confirmText: 'Approve all'
        }).then(function (yes) { if (yes) go(); });
    }

    function clearResolved() {
        var go = function () {
            act('/api/video/requests/resolved', 'DELETE', null, function (j) {
                return 'Cleared ' + (j.removed || 0) + ' from history';
            });
        };
        if (typeof showConfirmDialog === 'function') {
            showConfirmDialog({
                title: 'Clear history',
                message: 'Remove every approved and declined request from this list? Approved titles keep downloading, this only clears the history.',
                confirmText: 'Clear',
                destructive: false
            }).then(function (yes) { if (yes) go(); });
        } else {
            go();
        }
    }

    // ── ⋯ menu ──────────────────────────────────────────────────────────────
    var menuEl = null;
    function closeMenu() {
        if (menuEl && menuEl.parentNode) menuEl.parentNode.removeChild(menuEl);
        menuEl = null;
        document.removeEventListener('click', onDocClick, true);
        window.removeEventListener('scroll', closeMenu, true);
        document.removeEventListener('keydown', onMenuKey, true);
    }
    function onDocClick(e) { if (menuEl && !menuEl.contains(e.target) && !e.target.closest('[data-vreq-more]')) closeMenu(); }
    function onMenuKey(e) { if (e.key === 'Escape') closeMenu(); }

    function openMenu(trigger, g) {
        var same = menuEl && menuEl._key === g.key;
        closeMenu();
        if (same) return;
        var items = [];
        var admin = isAdmin();
        // the quality is the admin's to change on approval; a moderator
        // approves at the quality the request was filed with
        var named = admin && (profilesCache.list || []).length > 1;
        if (decides(g)) {
            // the other way than the setting, for this one (#2199)
            if (g.kind !== 'youtube') {
                items.push(holdsByDefault(g.kind, g.anime)
                    ? { id: 'approve-auto', label: 'Approve & auto-download' }
                    : { id: 'approve-pick', label: 'Approve & pick release' });
            }
            if (g.kind === 'show') items.push({ id: 'seasons', label: named ? 'Approve with seasons and quality…' : 'Approve with seasons…' });
            else if (g.kind !== 'youtube' && named) items.push({ id: 'seasons', label: 'Approve with quality…' });
            items.push({ id: 'decline', label: 'Decline…', danger: true });
        }
        if (admin && canSearchAgain(g.lead)) {
            items.push({ id: 'retry', label: g.lead.state === 'on_the_way' ? 'Search now' : 'Search again' });
        }
        if (picks(g)) items.push({ id: 'pick-auto', label: 'Download automatically instead' });
        if (g.bucket === 'pending' && !admin && mineIn(g)) items.push({ id: 'withdraw', label: 'Withdraw', danger: true });
        if (g.kind === 'youtube') {
            items.push({ id: 'ytopen', label: 'Open on YouTube' });
        } else {
            items.push({ id: 'open', label: g.kind === 'movie' ? 'Open movie' : 'Open show' });
        }
        if (g.bucket !== 'pending' && (admin || mineIn(g))) items.push({ id: 'remove', label: 'Remove from history' });

        menuEl = document.createElement('div');
        menuEl.className = 'vreq-menu';
        menuEl.setAttribute('role', 'menu');
        menuEl._key = g.key;
        menuEl.innerHTML = items.map(function (it) {
            if (it.id === 'open') {
                // episodes open their show (there is no episode detail page)
                var openKind = g.kind === 'episode' ? 'show' : g.kind;
                return '<a class="vreq-menu-item" role="menuitem" href="/video-detail/tmdb/' + esc(openKind) + '/' +
                    esc(g.tmdb_id) + '" data-vreq-menu="open">' + esc(it.label) + '</a>';
            }
            if (it.id === 'ytopen') {
                return '<a class="vreq-menu-item" role="menuitem" target="_blank" rel="noopener" href="https://www.youtube.com/watch?v=' +
                    encodeURIComponent(g.youtube_id) + '" data-vreq-menu="open">' + esc(it.label) + '</a>';
            }
            return '<button type="button" class="vreq-menu-item' + (it.danger ? ' vreq-menu-item--danger' : '') +
                '" role="menuitem" data-vreq-menu="' + it.id + '">' + esc(it.label) + '</button>';
        }).join('');
        document.body.appendChild(menuEl);
        var r = trigger.getBoundingClientRect();
        var w = menuEl.offsetWidth, h = menuEl.offsetHeight;
        var top = r.bottom + 6;
        if (top + h > window.innerHeight - 8) top = Math.max(8, r.top - h - 6);
        menuEl.style.top = top + 'px';
        menuEl.style.left = Math.max(8, Math.min(window.innerWidth - w - 8, r.right - w)) + 'px';
        menuEl.addEventListener('click', function (e) {
            var it = e.target.closest('[data-vreq-menu]');
            if (!it) return;
            var which = it.getAttribute('data-vreq-menu');
            closeMenu();
            if (which === 'open') return;   // the link does the navigating
            if (which === 'decline') decline(g);
            else if (which === 'withdraw') withdraw(g);
            else if (which === 'remove') removeGroup(g);
            else if (which === 'retry') searchAgain(g);
            else if (which === 'approve-pick') approve(g, { acquisition: 'manual' });
            else if (which === 'approve-auto') approve(g, { acquisition: 'auto' });
            else if (which === 'pick-auto') releaseToAuto(g);
            else if (which === 'seasons') {
                pickRequest({ kind: g.kind, title: g.title, current: g.monitor || 'all', follow: g.follow,
                    heading: g.kind === 'show' ? 'Approve which seasons?' : 'Approve at which quality?',
                    confirm: 'Approve', profiles: isAdmin() ? profilesCache.list : [], quality: g.quality_profile_id,
                    typeFor: g.kind === 'show' ? g.tmdb_id : null })
                    .then(function (res) { if (res) approve(g, res); });
            }
        });
        setTimeout(function () {
            document.addEventListener('click', onDocClick, true);
            window.addEventListener('scroll', closeMenu, true);
            document.addEventListener('keydown', onMenuKey, true);
        }, 0);
        var firstItem = menuEl.querySelector('[data-vreq-menu]');
        if (firstItem) firstItem.focus();
    }

    function wire() {
        var page = $('.vreq-page');
        if (!page || page._wired) return;
        page._wired = true;
        // a release picked here (#2199) started downloading: the row moves on
        document.addEventListener('soulsync:video-download-started', function () {
            if (state.loaded) load();
        });
        page.addEventListener('click', function (e) {
            // a poster, title or season opens the title's page in place; a new
            // tab (a modified or middle click) is the browser's (#2715 #2716)
            var open = e.target.closest('[data-vreq-open]');
            if (open) {
                if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
                var orow = open.closest('[data-vreq-row]');
                var og = orow && findGroup(orow.getAttribute('data-vreq-row'));
                if (!og || !og.tmdb_id) return;
                e.preventDefault();
                state.returnTo = og.key;   // Back lands on this card again
                var season = open.getAttribute('data-vreq-season');
                document.dispatchEvent(new CustomEvent('soulsync:video-open-detail', { detail: {
                    kind: og.kind === 'episode' ? 'show' : og.kind, id: Number(og.tmdb_id), source: 'tmdb',
                    season: season == null || season === '' ? null : Number(season) } }));
                return;
            }
            var tab = e.target.closest('[data-vreq-tab]');
            if (tab) {
                state.tab = tab.getAttribute('data-vreq-tab');
                render();
                return;
            }
            if (e.target.closest('[data-vreq-clear]')) { clearResolved(); return; }
            if (e.target.closest('[data-vreq-reset-filters]')) {
                state.filters = { requester: '', kind: '', library: '', quality: '' };
                render();
                return;
            }
            var hist = e.target.closest('[data-vreq-history]');
            if (hist) {
                var hk = hist.getAttribute('data-vreq-history');
                if (hk) {
                    state.expanded[hk] = !state.expanded[hk];
                    render();
                }
                return;
            }
            var all = e.target.closest('[data-vreq-approve-all]');
            if (all) { approveAll(all); return; }
            var ap = e.target.closest('[data-vreq-approve]');
            if (ap) {
                var rowEl = ap.closest('[data-vreq-row]');
                var g = rowEl && findGroup(rowEl.getAttribute('data-vreq-row'));
                if (g) approve(g, null, ap);
                return;
            }
            var sn = e.target.closest('[data-vreq-search]');
            if (sn) {
                var sg = findGroup(sn.getAttribute('data-vreq-search'));
                if (sg) searchAgain(sg);
                return;
            }
            var mn = e.target.closest('[data-vreq-manual]');
            if (mn) {
                var manualGroup = findGroup(mn.getAttribute('data-vreq-manual'));
                if (manualGroup) pickRelease(manualGroup);
                return;
            }
            var pk = e.target.closest('[data-vreq-pick]');
            if (pk) {
                var pg = findGroup(pk.getAttribute('data-vreq-pick'));
                if (pg) pickRelease(pg);
                return;
            }
            var more = e.target.closest('[data-vreq-more]');
            if (more) {
                var mg = findGroup(more.getAttribute('data-vreq-more'));
                if (mg) openMenu(more, mg);
            }
        });
        page.addEventListener('change', function (e) {
            var filt = e.target.closest('[data-vreq-filter]');
            if (filt) {
                var fk = filt.getAttribute('data-vreq-filter');
                if (fk && state.filters) {
                    state.filters[fk] = filt.value || '';
                    render();
                    var nextFilt = page.querySelector('[data-vreq-filter="' + fk + '"]');
                    if (nextFilt) nextFilt.focus();
                }
                return;
            }
            var sort = e.target.closest('[data-vreq-sort]');
            if (sort) {
                state.sort = sort.value || 'requested_desc';
                render();
                var nextSort = page.querySelector('[data-vreq-sort]');
                if (nextSort) nextSort.focus();
            }
        });
    }

    // ── the shared request flow (detail page + cards) ───────────────────────
    // named quality profiles, fetched once per page load. [{id, name}], Default first
    var profilesCache = { list: null, inflight: null };
    function loadProfiles() {
        if (profilesCache.list) return Promise.resolve(profilesCache.list);
        if (profilesCache.inflight) return profilesCache.inflight;
        profilesCache.inflight = fetch('/api/video/downloads/quality/profiles', { headers: { 'Accept': 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) {
                var list = ((d && d.profiles) || []).map(function (p) {
                    return { id: Number(p.id) || 0, name: String(p.name || '') };
                });
                profilesCache.list = list.length ? list : [{ id: 0, name: 'Default' }];
                return profilesCache.list;
            })
            .catch(function () { return [{ id: 0, name: 'Default' }]; })
            .then(function (list) { profilesCache.inflight = null; return list; });
        return profilesCache.inflight;
    }

    // this profile's own asks, cached a minute. {rows, quota, states}
    var mineCache = { at: 0, pid: null, data: null, inflight: null };
    function profileId() {
        var cp = (typeof currentProfile !== 'undefined') ? currentProfile : null;
        return cp ? cp.id : null;
    }
    function remember(d) {
        var rows = (d && d.requests) || [];
        mineCache.data = { rows: rows, quota: (d && d.quota) || null, quotas: (d && d.quotas) || null,
            states: cardStates(rows) };
        mineCache.at = Date.now();
        mineCache.pid = profileId();
        return mineCache.data;
    }
    function mine(force) {
        var fresh = mineCache.data && mineCache.pid === profileId() && (Date.now() - mineCache.at) < 60000;
        if (fresh && !force) return Promise.resolve(mineCache.data);
        if (mineCache.inflight) return mineCache.inflight;
        mineCache.inflight = fetch('/api/video/requests', { headers: { 'Accept': 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) { return (d && d.success) ? remember(d) : (mineCache.data || null); })
            .catch(function () { return mineCache.data || null; })
            .then(function (v) { mineCache.inflight = null; return v; });
        return mineCache.inflight;
    }

    function canDl() {
        return (typeof canDownload !== 'function') || canDownload();
    }

    // what this profile may do per kind (#2166): {movie, show, youtube} each
    // 'download' | 'ask' | 'none', from the server's own rules. until it's
    // here the old one-switch answer stands in.
    var accessCache = { data: null, pid: null, inflight: null };
    function loadAccess(force) {
        var pid = profileId();
        if (!force && accessCache.data && accessCache.pid === pid) return Promise.resolve(accessCache.data);
        // a forced load (the profile changed) never reuses an answer already on
        // its way: that one was asked for whoever was signed in before, often
        // nobody yet at boot. only the newest ask may keep its answer.
        if (accessCache.inflight && !force) return accessCache.inflight;
        var ask = fetch('/api/video/requests/options', { headers: { 'Accept': 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) {
                if (accessCache.inflight === ask && d && d.success) {
                    accessCache.data = { modes: d.modes || {}, moderator: !!d.moderator };
                    accessCache.pid = pid;
                    document.dispatchEvent(new CustomEvent('soulsync:video-access-ready'));
                }
                return accessCache.data;
            })
            .catch(function () { return accessCache.data; })
            .then(function (v) {
                if (accessCache.inflight !== ask) return accessCache.inflight || accessCache.data;
                accessCache.inflight = null;
                return v;
            });
        accessCache.inflight = ask;
        return ask;
    }
    function kindKey(kind) {
        return kind === 'movie' ? 'movie' : kind === 'youtube' ? 'youtube' : 'show';
    }
    // ``anime``: the title is an anime show (the server's mark on a card or a
    // page). it goes by anime's mode while there are anime rows; unmarked it
    // goes by the show's, and an ask lets the server place it
    function modeFor(kind, anime) {
        var d = accessCache.data;
        if (!d || accessCache.pid !== profileId()) return null;
        var k = kindKey(kind);
        if (anime && k === 'show' && d.modes.anime) k = 'anime';
        return d.modes[k] || 'none';
    }
    // may this profile get this kind right away (the Get controls)?
    function canGet(kind, anime) {
        var m = modeFor(kind, anime);
        return m === null ? canDl() : m === 'download';
    }
    // may it ask for this kind at all (the Request button)?
    function mayAsk(kind, anime) {
        var m = modeFor(kind, anime);
        return m === null ? true : m !== 'none';
    }
    // a show asks by its title, so the server answers from the rows that hold
    // it (anime's for an anime show); a marked anime show asks as anime
    function loadOptions(kind, tmdbId, anime) {
        var q = 'kind=' + (anime && kind === 'show' ? 'anime' : encodeURIComponent(kind)) +
            (kind === 'show' && tmdbId ? '&tmdb_id=' + encodeURIComponent(tmdbId) : '');
        return fetch('/api/video/requests/options?' + q,
            { headers: { 'Accept': 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .catch(function () { return null; });
    }

    function changed() {
        document.dispatchEvent(new CustomEvent('soulsync:video-requests-changed'));
        pollBadge();   // a first request brings the nav back
    }

    // season 0 is the specials season — a real, requestable season. only a
    // missing value (null/undefined/'') or a non-number means "no season".
    function validRequestSeason(s) {
        if (s === undefined || s === null || s === '') return false;
        var n = Number(s);
        return isFinite(n) && n >= 0;
    }

    // item: {kind, tmdb_id, title, year?, poster_url?, anime?} for movie/show;
    // {kind:'episode', tmdb_id (show), season, episode, title, anime?} for episodes;
    // {kind:'youtube', youtube_id, title, channel?} for YouTube videos.
    // checks the quota first, then the seasons/quality sheet, then posts.
    // resolves {ok, already, in_library} or null when nothing was sent.
    function requestTitle(item) {
        if (!item) return Promise.resolve(null);
        var key = reqKey(item.kind, item.tmdb_id, item.season, item.episode, item.youtube_id);
        if (item.kind === 'episode' && (!item.tmdb_id || !validRequestSeason(item.season) || !item.episode)) return Promise.resolve(null);
        if (item.kind === 'youtube' && !item.youtube_id) return Promise.resolve(null);
        if (item.kind !== 'episode' && item.kind !== 'youtube' &&
            (!item.tmdb_id || (item.kind !== 'movie' && item.kind !== 'show'))) return Promise.resolve(null);
        var youtube = item.kind === 'youtube';
        var optKind = item.kind === 'movie' ? 'movie' : 'show';
        var marked = !!item.anime && optKind === 'show';
        return Promise.all([mine(true), youtube ? Promise.resolve(null)
            : loadOptions(optKind, item.tmdb_id, marked)]).then(function (res) {
            var m = res[0], opts = res[1];
            // the server says where it placed the show; the mark stands in
            // when it couldn't be asked
            var anime = opts && opts.anime !== undefined ? !!opts.anime : marked;
            if (m && m.states[key] === 'requested') {
                toast('Already requested. You’ll hear when it’s decided', 'info');
                return null;
            }
            if (opts && opts.mode === 'none') {
                toast((optKind === 'movie' ? 'Movies aren’t' : anime ? 'Anime isn’t' : 'Shows aren’t') +
                    ' part of your profile. Ask an admin if you’d like ' + (anime ? 'it' : 'them'), 'info');
                return null;
            }
            var spend = m ? quotaFor(m.quotas, item.kind, m.quota, anime) : null;
            if (quotaSpent(spend) && !(opts && opts.mode === 'download')) {
                toast(quotaLine(spend) || 'You’ve used your requests for now', 'warning');
                return null;
            }
            // youtube has no quality profiles and no seasons: no sheet
            var pick = youtube
                ? Promise.resolve({ monitor: null, quality_profile_id: null, get: false })
                : askSheet({ kind: item.kind, title: item.title || '', year: item.year, poster: item.poster_url,
                    anime: anime, opts: opts || { mode: 'ask', qualities: [], quota: spend } });
            return pick.then(function (choice) {
                if (!choice) return null;
                var body = { kind: item.kind, title: item.title, year: item.year,
                    poster_url: item.poster_url || null };
                if (item.kind === 'youtube') {
                    body.youtube_id = item.youtube_id;
                    if (item.channel) body.channel = item.channel;
                } else {
                    body.tmdb_id = item.tmdb_id;
                    if (item.kind === 'episode') { body.season = item.season; body.episode = item.episode; }
                }
                if (choice.monitor) body.monitor = choice.monitor;
                if (typeof choice.follow === 'boolean') body.follow = choice.follow;
                if (choice.quality_profile_id !== null && choice.quality_profile_id !== undefined) {
                    body.quality_profile_id = choice.quality_profile_id;
                }
                if (choice.get) body.get = true;
                return fetch('/api/video/requests', {
                    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
                    .then(function (r) {
                        return r.json().catch(function () { return null; }).then(function (j) {
                            return { status: r.status, j: j || {} };
                        });
                    })
                    .then(function (out) {
                        var j = out.j;
                        if (out.status === 429) {
                            // request limit used up: the server's own words, calmly
                            if (mineCache.data && j.quota) {
                                if (j.quota.kind && mineCache.data.quotas) mineCache.data.quotas[j.quota.kind] = j.quota;
                                else mineCache.data.quota = j.quota;
                            }
                            toast(j.error || 'You’ve used your requests for now', 'warning');
                            return null;
                        }
                        if (j.in_library) {
                            toast('That’s already in your library', 'info');
                            return { ok: false, in_library: true };
                        }
                        if (j.on_the_way) {
                            // someone already has it coming (#2160): say so, and
                            // repaint so the button stops offering it
                            toast('That’s already on the way', 'info');
                            changed();
                            return { ok: false, on_the_way: true };
                        }
                        if (!j.success) throw new Error(j.message || j.error || '');
                        if (j.got) {
                            toast('On its way. It starts downloading now', 'success');
                            document.dispatchEvent(new CustomEvent('soulsync:video-wishlist-changed'));
                            return { ok: true, got: true };
                        }
                        toast(j.already ? 'Already requested. You’ll hear when it’s decided'
                            : j.joined ? 'Someone already asked, you’re on it too. You’ll hear when it’s decided'
                                : 'Requested. You’ll hear when it’s decided', 'success');
                        mine(true).then(changed);
                        return { ok: true, already: !!j.already };
                    });
            });
        }).catch(function (err) {
            toast((err && err.message) || 'Couldn’t send the request', 'error');
            return null;
        });
    }

    // the card's quick action for a profile that can't download
    function cardButton(o) {
        if (!o || !mayAsk(o.kind, o.anime)) return '';
        var attrs = '';
        if (o.kind === 'youtube') {
            if (!o.youtubeId) return '';
            attrs = ' data-kind="youtube" data-youtube="' + esc(o.youtubeId) + '"' +
                (o.channel ? ' data-channel="' + esc(JSON.stringify({
                    youtube_id: o.channel.youtube_id || '', title: o.channel.title || '' })) + '"' : '');
        } else if (o.kind === 'episode') {
            if (!o.tmdbId || !validRequestSeason(o.season) || !o.episode) return '';
            attrs = ' data-kind="episode" data-tmdb="' + esc(o.tmdbId) + '"' +
                ' data-season="' + esc(o.season) + '" data-episode="' + esc(o.episode) + '"';
        } else {
            if (!o.tmdbId || (o.kind !== 'movie' && o.kind !== 'show')) return '';
            attrs = ' data-kind="' + esc(o.kind) + '" data-tmdb="' + esc(o.tmdbId) + '"';
        }
        if (o.anime && (o.kind === 'show' || o.kind === 'episode')) attrs += ' data-anime="1"';
        return '<button type="button" class="vreq-card-btn" data-vreq-card' + attrs +
            ' data-title="' + esc(o.title || '') + '" data-year="' + esc(o.year || '') + '"' +
            ' data-poster="' + esc(o.poster || '') + '"' +
            ' title="Request" aria-label="Request ' + esc(o.title || 'this') + '">' +
            '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"' +
            ' stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
            '<path d="M22 2 11 13"/><path d="M22 2 15 22l-4-9-9-4 20-7z"/></svg></button>';
    }

    // Requested / Available on un-owned cards, over the Preview ribbon. keyed
    // off the card's request button: every surface (search, discover, person,
    // studio, more like this) gets one for these profiles, whatever its own
    // data attributes are called. movies and shows belong to the shared title
    // status (video-title-status.js, #2160) when it's loaded: it knows about
    // everyone's requests and downloads, not just this profile's.
    var RIBBON_SEL = '.vsr-ribbon--preview, .vsr-ribbon--wish, .vsr-ribbon--req';
    function paintCards(root, states) {
        var btns = root.querySelectorAll('[data-vreq-card]');
        var shared = !!window.VideoTitleStatus;
        for (var i = 0; i < btns.length; i++) {
            var b = btns[i];
            var bk = b.getAttribute('data-kind');
            if (shared && (bk === 'movie' || bk === 'show')) continue;
            var st = states[reqKey(b.getAttribute('data-kind'), b.getAttribute('data-tmdb'),
                b.getAttribute('data-season'), b.getAttribute('data-episode'),
                b.getAttribute('data-youtube'))] || '';
            b.hidden = !!st;
            var card = b.closest('.vsr-card, .vd-sim-card, .vwlp-card') || b.parentNode;
            var ribbon = card && card.querySelector(RIBBON_SEL);
            if (ribbon && st) {
                ribbon.className = 'vsr-ribbon vsr-ribbon--req' + (st === 'available' ? ' vsr-ribbon--req-here' : '');
                ribbon.textContent = st === 'available' ? 'Available' : 'Requested';
            } else if (ribbon && ribbon.classList.contains('vsr-ribbon--req')) {
                ribbon.className = 'vsr-ribbon vsr-ribbon--preview';
                ribbon.textContent = 'Preview';
            }
        }
    }

    function hydrate(root) {
        if (canDl()) return;
        root = root || document;
        mine(false).then(function (m) { if (m) paintCards(root, m.states); });
    }

    // the card button sits inside a card <a>: capture it before the link does
    document.addEventListener('click', function (e) {
        var b = e.target.closest && e.target.closest('[data-vreq-card]');
        if (!b) return;
        e.preventDefault();
        e.stopPropagation();
        if (b.disabled) return;
        b.disabled = true;
        var item = { kind: b.getAttribute('data-kind'),
            title: b.getAttribute('data-title') || '', year: Number(b.getAttribute('data-year')) || null,
            poster_url: b.getAttribute('data-poster') || null };
        if (item.kind === 'youtube') {
            item.youtube_id = b.getAttribute('data-youtube') || '';
            try { item.channel = JSON.parse(b.getAttribute('data-channel') || 'null'); } catch (err) { item.channel = null; }
        } else {
            item.tmdb_id = Number(b.getAttribute('data-tmdb'));
            item.anime = b.getAttribute('data-anime') === '1';
            if (item.kind === 'episode') {
                // a missing attribute stays missing (null) instead of
                // collapsing to 0 — season 0 is the valid specials season.
                var sRaw = b.getAttribute('data-season'), eRaw = b.getAttribute('data-episode');
                item.season = (sRaw === null || sRaw === '') ? null : Number(sRaw);
                item.episode = (eRaw === null || eRaw === '') ? null : Number(eRaw);
            }
        }
        requestTitle(item).then(function () { b.disabled = false; });
    }, true);

    var repaintT;
    function repaintSoon() {
        clearTimeout(repaintT);
        repaintT = setTimeout(function () { hydrate(document); }, 200);
    }
    document.addEventListener('soulsync:video-requests-changed', repaintSoon);

    window.VideoRequests = {
        request: requestTitle,
        cardButton: cardButton,
        hydrate: hydrate,
        mine: mine,
        profiles: loadProfiles,
        access: loadAccess,
        mode: modeFor,
        canGet: canGet,
        mayAsk: mayAsk
    };

    function pollBadge() {
        fetch('/api/video/requests/counts', { headers: { 'Accept': 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) {
                if (!d || !d.success) return;
                state.moderator = !!d.moderator;
                setBadge(d.pending || 0, d.active || 0, d.anime || 0);
            })
            .catch(function () { /* non-critical */ });
    }

    function onPageShown(e) {
        if (!e || e.detail !== PAGE_ID) { closeMenu(); return; }
        wire();
        load();
    }

    // the server told this profile something about a request
    function onProfileNotify(e) {
        var link = e && e.detail && e.detail.link;
        if (link !== 'video-requests') return;
        pollBadge();
        if (!canDl()) mine(true).then(changed);
        var page = document.querySelector('[data-video-subpage="video-requests"]');
        if (state.loaded && page && !page.hidden) load();
    }

    function init() {
        document.addEventListener('soulsync:video-page-shown', onPageShown);
        window.addEventListener('soulsync:profile-notify', onProfileNotify);
        // what this profile may do per kind: now, and again when it switches
        loadAccess();
        window.addEventListener('ss:webui-profile-context-changed', function () { loadAccess(true); });
        // badge without visiting the page — same lazy cadence as the other navs
        setTimeout(pollBadge, 4000);
        setInterval(function () { if (!window.managerCovered?.()) pollBadge(); }, 60000);
        window.addEventListener('ss:manager-covered', function (e) { if (!e.detail) pollBadge(); });
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();
