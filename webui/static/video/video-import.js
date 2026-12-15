/*
 * SoulSync — Video Import page (isolated).
 *
 * Mirrors the music Import page's job for the video side: a "Needs Attention" queue
 * of downloads that finished but couldn't be auto-placed (sample / wrong episode /
 * not-an-upgrade / corrupt / parse fail). Each one is resolved by HAND — pick the
 * right movie or show+episode (library/owned results float to the top, falling back
 * to a full TMDB search) and place it, or dismiss it.
 *
 * Reads /api/video/import/failed; resolves via /import/<id>/place + /dismiss; the
 * identity picker reuses /api/video/search. Polls every 5s while shown, like the
 * music page. Self-contained IIFE, no globals.
 *
 * Above that queue sits the import folder (#2129): /api/video/import/folder lists
 * what is in it and what SoulSync thinks each entry is; Import sends it through
 * the download importer (/import/folder/import), Change… opens the same picker.
 */
(function () {
    'use strict';

    var PAGE_ID = 'video-import';
    var POLL_MS = 5000;
    var state = { loaded: false, items: [], resolve: null, expanded: {},
        folder: { loaded: false, path: '', auto: false, items: [], error: null } };
    var _lastFolderSig = null;
    var pollTimer = null;
    var searchTimer = null;
    var _lastSig = null;

    function $(s, r) { return (r || document).querySelector(s); }
    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }
    function basename(p) { return String(p || '').replace(/\\/g, '/').replace(/\/+$/, '').split('/').pop(); }
    function toast(msg, kind) { if (typeof showToast === 'function') showToast(msg, kind || 'info'); }
    function isShown() { return document.body.getAttribute('data-video-page') === PAGE_ID; }
    function fmtSize(bytes) {
        if (bytes == null) return '';
        var gb = bytes / (1024 * 1024 * 1024);
        return gb >= 0.1 ? (Math.round(gb * 10) / 10) + ' GB' : Math.round(bytes / (1024 * 1024)) + ' MB';
    }
    function pad2(n) { n = parseInt(n, 10) || 0; return (n < 10 ? '0' : '') + n; }

    // Why the auto-importer parked it — classified into a colored chip so the
    // queue reads at a glance (the full error text lives in the drawer).
    var REASONS = [
        [/sample|too short|short file|duration|min\b/i, ['sample', 'Sample / too short']],
        [/upgrade|better|not an? improvement|existing copy/i, ['upgrade', 'Not an upgrade']],
        [/corrupt|unreadable|ffprobe|damaged|invalid stream/i, ['corrupt', 'Corrupt file']],
        [/parse|identif|match|recogni|couldn.t tell|unknown episode|wrong episode/i, ['identify', "Couldn't identify"]],
    ];
    function classifyReason(text) {
        var t = String(text || '');
        for (var i = 0; i < REASONS.length; i++) if (REASONS[i][0].test(t)) return REASONS[i][1];
        return ['other', 'Needs attention'];
    }

    // ── needs-attention list ──────────────────────────────────────────────────
    function load() {
        loadFolder();
        fetch('/api/video/import/failed', { headers: { Accept: 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) {
                state.loaded = true;
                state.items = (d && d.items) || [];
                render();
            })
            .catch(function () { state.loaded = true; render(); });
    }

    // ── import folder (#2129) ─────────────────────────────────────────────────
    function loadFolder() {
        fetch('/api/video/import/folder', { headers: { Accept: 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) {
                var f = state.folder;
                f.loaded = true;
                f.path = (d && d.path) || '';
                f.auto = !!(d && d.auto);
                f.items = (d && d.items) || [];
                f.error = (d && d.error) || (d ? null : 'Couldn\u2019t read the import folder');
                renderFolder();
            })
            .catch(function () { state.folder.loaded = true; state.folder.error = 'Couldn\u2019t read the import folder'; renderFolder(); });
    }

    // what an entry is, in a few words: "Movie", "S02E03", "12 episodes, 2 seasons"
    function folderWhat(it) {
        var g = it.guess || {};
        if (g.scope === 'movie') return 'Movie';
        if (g.scope === 'episode') {
            return (g.season != null && g.episode != null) ? 'S' + pad2(g.season) + 'E' + pad2(g.episode) : 'Episode';
        }
        var eps = g.episodes || [];
        var seasons = {};
        eps.forEach(function (k) { seasons[k[0]] = 1; });
        var ns = Object.keys(seasons).length;
        if (!eps.length) return 'Show, no episode numbers found';
        return eps.length + ' episode' + (eps.length === 1 ? '' : 's') +
            (ns > 1 ? ', ' + ns + ' seasons' : ', season ' + Object.keys(seasons)[0]);
    }

    // the one chip that says where it stands, most urgent first
    function folderChip(it) {
        var m = it.match || {};
        if (it.importing) return ['other', 'Importing\u2026'];
        if (it.partial) return ['sample', 'Still copying'];
        if (it.tried) return ['corrupt', 'Didn\u2019t import'];
        if (m.confidence === 'high') return ['upgrade', 'Sure match'];
        if (m.confidence === 'low') return ['identify', 'Check the match'];
        return ['identify', 'No match'];
    }

    function folderCard(it) {
        var g = it.guess || {};
        var m = it.match || {};
        var ep = g.kind === 'show';
        var chip = folderChip(it);
        var title = m.title || g.title || it.name;
        var year = m.title ? m.year : g.year;
        var art = m.poster_url
            ? '<div class="vimp-art"><img src="' + esc(m.poster_url) + '" alt="" loading="lazy" ' +
              'onerror="this.parentNode.classList.add(\'vimp-art--none\');this.remove()">' +
              '<span class="vimp-art-badge">' + (ep ? '📺' : '🎬') + '</span></div>'
            : '<div class="vimp-art vimp-art--none">' + (ep ? '📺' : '🎬') +
              '<span class="vimp-art-badge">' + (ep ? '📺' : '🎬') + '</span></div>';
        var note = it.tried ? (it.tried.error || 'It\u2019s still here after an import') : (m.why || '');
        var canImport = !!m.tmdb_id && !it.partial && !it.importing;
        return '<div class="vimp-card vimp-card--folder" data-vimp-fcard="' + esc(it.key) + '" data-vtype="' + (ep ? 'tv' : 'movie') + '">' +
            '<div class="vimp-card-row">' + art +
                '<div class="vimp-card-main">' +
                    '<div class="vimp-card-title" title="' + esc(title) + '">' + esc(title) +
                        (year ? ' <span class="vimp-card-year">(' + esc(year) + ')</span>' : '') + '</div>' +
                    '<div class="vimp-card-meta">' +
                        '<span class="vimp-rchip vimp-rchip--' + chip[0] + '">' + esc(chip[1]) + '</span>' +
                        '<span class="vimp-qchip">' + esc(folderWhat(it)) + '</span>' +
                        '<span class="vimp-card-file" title="' + esc(it.path) + '">' + esc(it.name) + '</span>' +
                    '</div>' +
                    (note ? '<div class="vimp-folder-why">' + esc(note) + '</div>' : '') +
                '</div>' +
                '<div class="vimp-card-side">' +
                    '<span class="vimp-card-size">' + esc(fmtSize(it.size)) + '</span>' +
                    '<button class="vimp-btn vimp-btn--ghost" type="button" data-vimp-fchange="' + esc(it.key) + '"' +
                        (it.importing ? ' disabled' : '') + '>Change&hellip;</button>' +
                    '<button class="vimp-btn vimp-btn--place" type="button" data-vimp-fimport="' + esc(it.key) + '"' +
                        (canImport ? '' : ' disabled') + '>' + PLACE_SVG + ' Import</button>' +
                '</div>' +
            '</div>' +
        '</div>';
    }

    function renderFolder(force) {
        var f = state.folder;
        var list = $('[data-vimp-folder-list]');
        var note = $('[data-vimp-folder-note]');
        var pathEl = $('[data-vimp-folder-path]');
        var auto = $('[data-vimp-auto]');
        if (!list) return;
        if (pathEl) pathEl.textContent = f.path || '';
        updateCount();
        if (auto) { auto.checked = f.auto; auto.disabled = !f.path; }
        var sig = JSON.stringify([f.path, f.items, f.error]);
        if (!force && sig === _lastFolderSig) return;
        _lastFolderSig = sig;
        var msg = '';
        if (!f.loaded) msg = '';
        else if (!f.path) msg = 'No import folder yet. Set one in Settings, Library, Video folders, then drop movies or episodes in it.';
        else if (f.error) msg = f.error;
        else if (!f.items.length) msg = 'Nothing in the import folder. Drop movie or episode files (or folders) in it and they show up here.';
        if (note) { note.textContent = msg; note.hidden = !msg; }
        list.innerHTML = f.items.map(folderCard).join('');
    }

    // the badge by the title: everything on the page waiting on you
    function updateCount() {
        var count = $('[data-vimp-count]');
        var n = state.items.length + state.folder.items.length;
        if (count) count.textContent = n ? String(n) : '';
    }

    function folderItem(key) {
        for (var i = 0; i < state.folder.items.length; i++)
            if (String(state.folder.items[i].key) === String(key)) return state.folder.items[i];
        return null;
    }

    function folderImport(key, override) {
        var body = { key: key };
        if (override) for (var k in override) body[k] = override[k];
        return fetch('/api/video/import/folder/import', {
            method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
            body: JSON.stringify(body),
        }).then(function (r) { return r.json().catch(function () { return null; }); })
            .then(function (d) {
                if (d && d.success) { toast('Importing \u201c' + key + '\u201d', 'info'); loadFolder(); return true; }
                toast((d && d.error) || 'Couldn\u2019t import it', 'error');
                return false;
            })
            .catch(function () { toast('Couldn\u2019t import it', 'error'); return false; });
    }

    function saveAuto(on) {
        fetch('/api/video/import/folder/settings', {
            method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
            body: JSON.stringify({ auto: !!on }),
        }).then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) {
                if (!d) { toast('Couldn\u2019t save', 'error'); return; }
                state.folder.auto = !!d.auto;
                toast(d.auto ? 'Sure matches import on their own now' : 'Nothing imports until you say so', 'success');
            })
            .catch(function () { toast('Couldn\u2019t save', 'error'); });
    }

    function onFolderClick(e) {
        var imp = e.target.closest('[data-vimp-fimport]');
        if (imp) { if (!imp.disabled) { imp.disabled = true; folderImport(imp.getAttribute('data-vimp-fimport')); } return; }
        var ch = e.target.closest('[data-vimp-fchange]');
        if (ch) { var it = folderItem(ch.getAttribute('data-vimp-fchange')); if (it) openResolveFolder(it); return; }
    }

    function isEpisode(it) { return it.scope === 'episode' || it.kind === 'show'; }

    function drawerHTML(it) {
        function fact(k, v, cls) {
            return v ? '<div class="vimp-f' + (cls ? ' ' + cls : '') + '"><span class="vimp-fk">' + esc(k) +
                '</span><span class="vimp-fv">' + v + '</span></div>' : '';
        }
        var se = (it.season != null && it.episode != null)
            ? 'S' + pad2(it.season) + 'E' + pad2(it.episode) : '';
        var facts = '';
        facts += fact('Identified as', esc([it.title, it.year ? '(' + it.year + ')' : '', se].filter(Boolean).join(' ')));
        facts += fact('Release', esc(it.release_title));
        facts += fact('Quality', esc(it.quality_label));
        facts += fact('On disk', it.file_exists ? esc(fmtSize(it.file_size)) :
            '<span class="vimp-fv-warn">file is gone</span>');
        if (it.size_bytes && it.file_size && Math.abs(it.size_bytes - it.file_size) > 1024 * 1024) {
            facts += fact('Advertised', esc(fmtSize(it.size_bytes)) + ' <span class="vimp-fv-dim">(differs from disk)</span>');
        }
        facts += fact('Source', esc([it.source, it.username ? '👤 ' + it.username : ''].filter(Boolean).join('  ·  ')));
        facts += fact('Attempts', it.attempts > 1 ? esc(it.attempts + 'x') : '');
        facts += fact('Grabbed', esc(String(it.grabbed_at || '').slice(0, 16).replace('T', '  ')));
        var path = it.file
            ? '<div class="vimp-f vimp-f--wide"><span class="vimp-fk">Path</span>' +
              '<span class="vimp-fv vimp-mono">' + esc(it.file) + '</span>' +
              '<button class="vimp-copy" type="button" data-vimp-copy="' + esc(it.file) + '" title="Copy path">⧉</button></div>'
            : '';
        var reason = it.reason
            ? '<div class="vimp-f vimp-f--wide vimp-f--err"><span class="vimp-fk">Why it\'s here</span>' +
              '<span class="vimp-fv">' + esc(it.reason) + '</span></div>'
            : '';
        return '<div class="vimp-dr-facts">' + facts + path + reason + '</div>' +
            '<div class="vimp-dr-actions">' +
                '<button class="vimp-btn vimp-btn--danger" type="button" data-vimp-delete="' + esc(it.id) + '"' +
                    (it.file_exists ? '' : ' disabled title="The file is no longer on disk"') + '>Delete file</button>' +
                '<span class="vimp-dr-spacer"></span>' +
                '<button class="vimp-btn vimp-btn--ghost" type="button" data-vimp-dismiss="' + esc(it.id) + '">Dismiss</button>' +
                '<button class="vimp-btn vimp-btn--place" type="button" data-vimp-place="' + esc(it.id) + '">' + PLACE_SVG + ' Place&hellip;</button>' +
            '</div>';
    }

    var PLACE_SVG = '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>';

    function card(it) {
        var ep = isEpisode(it);
        var open = !!state.expanded[it.id];
        var rc = classifyReason(it.reason);
        var se = (it.season != null && it.episode != null)
            ? ' · S' + pad2(it.season) + 'E' + pad2(it.episode) : '';
        var art = it.poster_url
            ? '<div class="vimp-art"><img src="' + esc(it.poster_url) + '" alt="" loading="lazy" ' +
              'onerror="this.parentNode.classList.add(\'vimp-art--none\');this.remove()">' +
              '<span class="vimp-art-badge">' + (ep ? '📺' : '🎬') + '</span></div>'
            : '<div class="vimp-art vimp-art--none">' + (ep ? '📺' : '🎬') +
              '<span class="vimp-art-badge">' + (ep ? '📺' : '🎬') + '</span></div>';
        return '<div class="vimp-card' + (open ? ' vimp-card--open' : '') +
            '" data-vimp-card="' + esc(it.id) + '" data-vtype="' + (ep ? 'tv' : 'movie') + '">' +
            '<div class="vimp-card-row">' +
                art +
                '<div class="vimp-card-main">' +
                    '<div class="vimp-card-title" title="' + esc(it.title || it.release_title) + '">' +
                        esc(it.title || it.release_title || 'Unknown') +
                        (it.year ? ' <span class="vimp-card-year">(' + esc(it.year) + ')</span>' : '') +
                        esc(se) + '</div>' +
                    '<div class="vimp-card-meta">' +
                        '<span class="vimp-rchip vimp-rchip--' + rc[0] + '">' + esc(rc[1]) + '</span>' +
                        (it.quality_label ? '<span class="vimp-qchip">' + esc(it.quality_label) + '</span>' : '') +
                        '<span class="vimp-card-file" title="' + esc(it.file) + '">' + esc(basename(it.file) || '—') + '</span>' +
                    '</div>' +
                '</div>' +
                '<div class="vimp-card-side">' +
                    (it.file_size != null ? '<span class="vimp-card-size">' + esc(fmtSize(it.file_size)) + '</span>' : '') +
                    '<button class="vimp-btn vimp-btn--place" type="button" data-vimp-place="' + esc(it.id) + '">' + PLACE_SVG + ' Place&hellip;</button>' +
                    '<span class="vimp-caret">' + (open ? '▴' : '▾') + '</span>' +
                '</div>' +
            '</div>' +
            '<div class="vimp-drawer"' + (open ? '' : ' hidden') + '>' + (open ? drawerHTML(it) : '') + '</div>' +
        '</div>';
    }

    function render(force) {
        var grid = $('[data-vimp-grid]');
        var loading = $('[data-vimp-loading]');
        var empty = $('[data-vimp-empty]');
        if (!grid) return;
        if (loading) loading.classList.toggle('hidden', state.loaded);
        updateCount();
        if (!state.loaded) { grid.innerHTML = ''; return; }
        // The 5s poll re-renders the whole grid; skip when nothing changed so an
        // open drawer (or a text selection) never blinks away under the user.
        var sig = JSON.stringify([state.items, state.expanded]);
        if (!force && sig === _lastSig) return;
        _lastSig = sig;
        if (!state.items.length) {
            grid.innerHTML = '';
            if (empty) empty.classList.remove('hidden');
            return;
        }
        if (empty) empty.classList.add('hidden');
        grid.innerHTML = state.items.map(card).join('');
    }

    function itemById(id) {
        for (var i = 0; i < state.items.length; i++)
            if (String(state.items[i].id) === String(id)) return state.items[i];
        return null;
    }

    // ── resolve modal ─────────────────────────────────────────────────────────
    function openResolve(item) {
        // a pack is placed whole by default: every file matched to its
        // episode by its name, under the show you pick (#2755)
        state.resolve = {
            item: item,
            kind: item.is_pack ? 'pack' : (item.scope === 'episode' || item.kind === 'show') ? 'episode' : 'movie',
            query: item.title || basename(item.file) || '',
            results: [], picked: null,
            season: item.season != null ? String(item.season) : '',
            episode: item.episode != null ? String(item.episode) : '',
            searching: false,
        };
        ensureModal();
        renderModal();
        runSearch();
        var input = $('[data-vimp-q]');
        if (input) { input.value = state.resolve.query; input.focus(); }
    }

    // the same picker, for an import folder entry: a show folder is the whole
    // series, so it needs no season or episode
    function openResolveFolder(it) {
        var g = it.guess || {};
        var m = it.match || {};
        state.resolve = {
            item: { file: it.path, reason: m.why || '', title: g.title },
            folderKey: it.key,
            series: g.scope === 'series',
            kind: g.kind === 'show' ? 'episode' : 'movie',
            query: g.title || it.name || '',
            results: [], picked: null, season: g.season != null ? g.season : '',
            episode: g.episode != null ? g.episode : '', searching: false,
        };
        ensureModal();
        renderModal();
        runSearch();
        var input = $('[data-vimp-q]');
        if (input) { input.value = state.resolve.query; input.focus(); }
    }

    function closeResolve() {
        state.resolve = null;
        var m = $('[data-vimp-modal]');
        if (m) m.remove();
    }

    function ensureModal() {
        if ($('[data-vimp-modal]')) return;
        var m = document.createElement('div');
        m.className = 'vimp-modal';
        m.setAttribute('data-vimp-modal', '');
        m.innerHTML =
            '<div class="vimp-modal-scrim" data-vimp-close></div>' +
            '<div class="vimp-modal-card" role="dialog" aria-label="Place file">' +
                '<div class="vimp-modal-head">' +
                    '<div class="vimp-modal-titles">' +
                        '<h2 class="vimp-modal-title">Place this file</h2>' +
                        '<div class="vimp-modal-file" data-vimp-modal-file></div>' +
                    '</div>' +
                    '<button class="vimp-modal-x" type="button" data-vimp-close aria-label="Close">&times;</button>' +
                '</div>' +
                '<div class="vimp-kindtabs" data-vimp-kindtabs>' +
                    '<button class="vimp-kindtab" type="button" data-vimp-kind="movie">Movie</button>' +
                    '<button class="vimp-kindtab" type="button" data-vimp-kind="episode">Episode</button>' +
                    '<button class="vimp-kindtab" type="button" data-vimp-kind="pack" style="display:none">Whole pack</button>' +
                '</div>' +
                '<div class="vimp-hero" data-vimp-hero hidden>' +
                    '<div class="vimp-hero-bg" data-vimp-hero-bg></div>' +
                    '<div class="vimp-hero-scrim"></div>' +
                    '<div class="vimp-hero-body">' +
                        '<div class="vimp-hero-eyebrow" data-vimp-hero-eyebrow></div>' +
                        '<h3 class="vimp-hero-title" data-vimp-hero-title></h3>' +
                        '<div class="vimp-hero-pills" data-vimp-hero-pills></div>' +
                    '</div>' +
                '</div>' +
                '<div class="vimp-search">' +
                    '<svg class="vimp-search-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="7" cy="7" r="4.6"/><path d="M10.8 10.8 14 14" stroke-linecap="round"/></svg>' +
                    '<input type="text" class="vimp-search-input" data-vimp-q placeholder="Search your library &amp; TMDB&hellip;" autocomplete="off" spellcheck="false">' +
                '</div>' +
                '<div class="vimp-results" data-vimp-results></div>' +
                '<div class="vimp-ep" data-vimp-ep hidden>' +
                    '<label class="vimp-ep-field">Season <input type="number" min="0" data-vimp-season></label>' +
                    '<label class="vimp-ep-field" data-vimp-epf>Episode <input type="number" min="0" data-vimp-episode></label>' +
                    '<label class="vimp-ep-field vimp-ep-field--wide" data-vimp-epf>Title <input type="text" data-vimp-eptitle placeholder="optional"></label>' +
                '</div>' +
                '<div class="vimp-modal-foot">' +
                    '<button class="vimp-btn vimp-btn--ghost" type="button" data-vimp-close>Cancel</button>' +
                    '<button class="vimp-btn vimp-btn--place" type="button" data-vimp-confirm disabled>Place file</button>' +
                '</div>' +
            '</div>';
        document.body.appendChild(m);
    }

    function renderModal() {
        var r = state.resolve;
        if (!r) return;
        var fileEl = $('[data-vimp-modal-file]');
        if (fileEl) fileEl.textContent = basename(r.item.file) + (r.item.reason ? ': ' + r.item.reason : '');
        var head = $('.vimp-modal-title');
        if (head) head.textContent = r.folderKey ? 'What is this?' : 'Place this file';
        var epTab = $('[data-vimp-kind="episode"]');
        if (epTab) epTab.textContent = r.series ? 'Show' : 'Episode';
        var packTab = $('[data-vimp-kind="pack"]');
        if (packTab) packTab.style.display = r.item.is_pack ? '' : 'none';
        var pack = r.kind === 'pack';
        var tabs = document.querySelectorAll('[data-vimp-kind]');
        for (var i = 0; i < tabs.length; i++)
            tabs[i].classList.toggle('vimp-kindtab--on', tabs[i].getAttribute('data-vimp-kind') === r.kind);
        var ep = $('[data-vimp-ep]');
        if (ep) ep.hidden = !((r.kind === 'episode' && !r.series) || pack) || !r.picked;
        // a pack needs no episode: its files say which they are
        var epf = document.querySelectorAll('[data-vimp-epf]');
        for (var j = 0; j < epf.length; j++) epf[j].style.display = pack ? 'none' : '';
        var go = $('[data-vimp-confirm]');
        if (go && !r.placing) go.textContent = r.folderKey ? 'Import' : pack ? 'Place pack' : 'Place file';
        var sEl = $('[data-vimp-season]');
        if (sEl) {
            sEl.placeholder = pack ? 'every season' : '';
            if (r.season !== '' || pack) sEl.value = r.season;
        }
        var eEl = $('[data-vimp-episode]'); if (eEl && r.episode !== '') eEl.value = r.episode;
        renderHero();
        renderResults();
        updateConfirm();
    }

    // Picked-title hero: Discover-banner-inspired — blurred poster wash, eyebrow,
    // gradient title, frosted pills (year / In library / S·E). Hidden until picked.
    function renderHero() {
        var hero = $('[data-vimp-hero]');
        var r = state.resolve;
        if (!hero || !r) return;
        var pk = r.picked;
        if (!pk) { hero.hidden = true; return; }
        hero.hidden = false;
        var bg = hero.querySelector('[data-vimp-hero-bg]');
        if (bg) {
            if (pk.poster) { bg.style.backgroundImage = 'url("' + String(pk.poster).replace(/"/g, '') + '")'; bg.classList.remove('vimp-hero-bg--none'); }
            else { bg.style.backgroundImage = 'none'; bg.classList.add('vimp-hero-bg--none'); }
        }
        var eb = hero.querySelector('[data-vimp-hero-eyebrow]');
        if (eb) eb.textContent = r.kind === 'pack' ? 'Placing the whole pack'
            : r.kind === 'episode' ? 'Placing as episode' : 'Placing as movie';
        var t = hero.querySelector('[data-vimp-hero-title]');
        if (t) t.textContent = pk.title || 'Unknown';
        var pills = hero.querySelector('[data-vimp-hero-pills]');
        if (pills) {
            var html = '';
            if (pk.year) html += '<span class="vimp-hero-pill">' + esc(pk.year) + '</span>';
            if (pk.owned) html += '<span class="vimp-hero-pill vimp-hero-pill--owned">In library</span>';
            if (r.kind === 'pack')
                html += '<span class="vimp-hero-pill">' + (r.season !== '' ? 'Season ' + esc(String(r.season))
                    : 'Every season') + '</span>';
            else if (r.kind === 'episode' && (r.season !== '' || r.episode !== ''))
                html += '<span class="vimp-hero-pill">S' + esc(String(r.season || '?')) +
                    ' · E' + esc(String(r.episode || '?')) + '</span>';
            pills.innerHTML = html;
        }
    }

    function renderResults() {
        var box = $('[data-vimp-results]');
        var r = state.resolve;
        if (!box || !r) return;
        if (r.searching) { box.innerHTML = '<div class="vimp-res-note">Searching&hellip;</div>'; return; }
        if (!r.results.length) { box.innerHTML = '<div class="vimp-res-note">No matches — try a different search.</div>'; return; }
        box.innerHTML = r.results.map(function (it, idx) {
            var on = r.picked && String(r.picked.media_id) === String(it.media_id);
            var meta = [it.year, it.owned ? 'In library' : null].filter(Boolean).join(' · ');
            var art = it.poster
                ? '<img class="vimp-res-img" src="' + esc(it.poster) + '" alt="" loading="lazy" onerror="this.style.visibility=\'hidden\'">'
                : '<div class="vimp-res-ph">' + (r.kind === 'movie' ? '🎬' : '📺') + '</div>';
            return '<button class="vimp-res' + (on ? ' vimp-res--on' : '') + (it.owned ? ' vimp-res--owned' : '') +
                '" type="button" data-vimp-pick="' + idx + '">' + art +
                '<span class="vimp-res-info"><span class="vimp-res-title">' + esc(it.title) + '</span>' +
                (meta ? '<span class="vimp-res-meta">' + esc(meta) + '</span>' : '') + '</span>' +
                '<span class="vimp-res-check">✓</span></button>';
        }).join('');
    }

    function updateConfirm() {
        var btn = $('[data-vimp-confirm]');
        var r = state.resolve;
        if (!btn || !r) return;
        var ok = !!r.picked && (r.kind === 'movie' || r.kind === 'pack' || r.series ||
            (r.kind === 'episode' && r.season !== '' && r.episode !== ''));
        btn.disabled = !ok;
    }

    // Normalise a /api/video/search result into the picker's shape; keep only the
    // kind we're resolving (movies for 'movie', shows for 'episode'). The API
    // normalises TMDB's media_type to `kind` ("movie"/"show"/"person") — read that
    // first; the media_type fallbacks are for raw TMDB payloads that never arrive
    // here. Owned titles (library_id present) are flagged so they can float to the top.
    function normResults(raw, kind) {
        var want = kind === 'movie' ? ['movie'] : ['tv', 'show'];
        var out = [];
        (raw || []).forEach(function (it) {
            var mt = String(it.kind || it.media_type || it.type || (it.first_air_date ? 'tv' : 'movie')).toLowerCase();
            if (want.indexOf(mt) === -1) return;
            var date = it.year || it.release_date || it.first_air_date || '';
            out.push({
                media_id: it.tmdb_id != null ? it.tmdb_id : it.id,
                title: it.title || it.name || 'Unknown',
                year: String(date).slice(0, 4) || null,
                poster: it.poster_url || it.poster || (it.poster_path ? 'https://image.tmdb.org/t/p/w185' + it.poster_path : ''),
                owned: it.library_id != null,
            });
        });
        out.sort(function (a, b) { return (b.owned ? 1 : 0) - (a.owned ? 1 : 0); });   // library first
        return out;
    }

    function runSearch() {
        var r = state.resolve;
        if (!r) return;
        var q = (r.query || '').trim();
        if (!q) { r.results = []; r.searching = false; renderResults(); return; }
        r.searching = true; renderResults();
        fetch('/api/video/search?q=' + encodeURIComponent(q), { headers: { Accept: 'application/json' } })
            .then(function (res) { return res.ok ? res.json() : null; })
            .then(function (d) {
                if (!state.resolve || state.resolve !== r) return;
                r.searching = false;
                r.results = normResults((d && d.results) || [], r.kind);
                renderResults();
            })
            .catch(function () { if (state.resolve === r) { r.searching = false; renderResults(); } });
    }

    function place() {
        var r = state.resolve;
        if (!r || !r.picked) return;
        if (r.folderKey) { importPicked(r); return; }
        if (r.kind === 'pack') { placePack(r); return; }
        var body = {
            scope: r.kind, media_id: r.picked.media_id,
            title: r.picked.title, year: r.picked.year ? parseInt(r.picked.year, 10) : null,
        };
        if (r.kind === 'episode') {
            body.season = parseInt(r.season, 10);
            body.episode = parseInt(r.episode, 10);
            var t = $('[data-vimp-eptitle]'); if (t && t.value.trim()) body.episode_title = t.value.trim();
        }
        var btn = $('[data-vimp-confirm]'); if (btn) { btn.disabled = true; btn.textContent = 'Placing…'; }
        fetch('/api/video/import/' + r.item.id + '/place', {
            method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
            body: JSON.stringify(body),
        }).then(function (res) { return res.ok ? res.json() : res.json().catch(function () { return null; }); })
            .then(function (d) {
                if (d && d.success) { toast('Placed “' + r.picked.title + '”', 'success'); delete state.expanded[r.item.id]; closeResolve(); load(); }
                else { toast((d && d.error) || 'Couldn’t place the file', 'error');
                    if (btn) { btn.disabled = false; btn.textContent = 'Place file'; } }
            })
            .catch(function () { toast('Couldn’t place the file', 'error');
                if (btn) { btn.disabled = false; btn.textContent = 'Place file'; } });
    }

    // the whole pack as the picked show: the server matches every file in the
    // pack's folder to its episode by its name (#2755). a season keeps it to
    // that season, none takes every season the names carry
    function placePack(r) {
        var season = String(r.season || '').trim();
        var body = {
            scope: 'pack', media_id: r.picked.media_id, title: r.picked.title,
            year: r.picked.year ? parseInt(r.picked.year, 10) : null,
            season: season !== '' ? parseInt(season, 10) : null,
        };
        var btn = $('[data-vimp-confirm]'); if (btn) { btn.disabled = true; btn.textContent = 'Placing…'; }
        r.placing = true;
        function fail(msg) {
            r.placing = false;
            toast(msg || 'Couldn’t place the pack', 'error');
            if (state.resolve === r && btn) { btn.disabled = false; btn.textContent = 'Place pack'; }
            load();
        }
        fetch('/api/video/import/' + r.item.id + '/place', {
            method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
            body: JSON.stringify(body),
        }).then(function (res) { return res.json().catch(function () { return null; }); })
            .then(function (d) {
                if (!(d && d.success)) { fail(d && d.error); return; }
                // it runs on the server: say so and follow it to the end
                if (btn) btn.textContent = 'Placing the pack…';
                watchPack(r, fail);
            })
            .catch(function () { fail(); });
    }

    // poll a whole-pack placement until it is done (#2755)
    function watchPack(r, fail) {
        var id = r.item.id;
        function tick() {
            fetch('/api/video/import/' + id + '/place-pack', { headers: { Accept: 'application/json' } })
                .then(function (res) { return res.json().catch(function () { return null; }); })
                .then(function (d) {
                    if (d && d.state === 'running') { setTimeout(tick, 1500); return; }
                    if (!(d && d.success)) { fail(d && d.error); return; }
                    r.placing = false;
                    toast('Placed ' + d.imported + ' episode' + (d.imported === 1 ? '' : 's') + ' of “' +
                        r.picked.title + '”' + (d.failed ? ', ' + d.failed + ' couldn’t be placed' : ''), 'success');
                    delete state.expanded[id];
                    if (state.resolve === r) closeResolve();
                    load();
                })
                .catch(function () { setTimeout(tick, 3000); });
        }
        tick();
    }

    function importPicked(r) {
        var body = {
            tmdb_id: r.picked.media_id, kind: r.kind === 'episode' ? 'show' : 'movie',
            title: r.picked.title, year: r.picked.year ? parseInt(r.picked.year, 10) : null,
            poster_url: r.picked.poster || null,
        };
        if (r.kind === 'episode' && !r.series) {
            body.season = parseInt(r.season, 10);
            body.episode = parseInt(r.episode, 10);
        }
        var btn = $('[data-vimp-confirm]');
        if (btn) { btn.disabled = true; btn.textContent = 'Importing…'; }
        r.placing = true;
        folderImport(r.folderKey, body).then(function (ok) {
            r.placing = false;
            if (ok) closeResolve();
            else if (btn) { btn.disabled = false; btn.textContent = 'Import'; }
        });
    }

    function _dismissCall(id, del, doneMsg) {
        fetch('/api/video/import/' + id + '/dismiss', {
            method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
            body: JSON.stringify({ delete_file: !!del }),
        }).then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) { if (d && d.success) { toast(doneMsg, 'info'); delete state.expanded[id]; load(); }
                else toast('Couldn’t dismiss', 'error'); })
            .catch(function () { toast('Couldn’t dismiss', 'error'); });
    }

    function dismiss(id) {
        var it = itemById(id);
        if (typeof showConfirmDialog === 'function') {
            showConfirmDialog({
                title: 'Dismiss this import',
                message: 'Remove “' + ((it && it.title) || basename(it && it.file)) + '” from the list? ' +
                    'The file stays on disk.',
                confirmText: 'Dismiss', cancelText: 'Cancel',
            }).then(function (ok) { if (ok) _dismissCall(id, false, 'Dismissed'); });
        } else { _dismissCall(id, false, 'Dismissed'); }
    }

    function dismissDelete(id) {
        var it = itemById(id);
        if (typeof showConfirmDialog !== 'function') return;
        showConfirmDialog({
            title: 'Delete this file',
            message: 'Delete “' + basename(it && it.file) + '” from disk and remove it from the ' +
                'list? This can’t be undone.',
            confirmText: 'Delete file', cancelText: 'Cancel', destructive: true,
        }).then(function (ok) { if (ok) _dismissCall(id, true, 'File deleted'); });
    }

    // ── events ────────────────────────────────────────────────────────────────
    function onGridClick(e) {
        var p = e.target.closest('[data-vimp-place]');
        if (p) { var it = itemById(p.getAttribute('data-vimp-place')); if (it) openResolve(it); return; }
        var d = e.target.closest('[data-vimp-dismiss]');
        if (d) { dismiss(d.getAttribute('data-vimp-dismiss')); return; }
        var del = e.target.closest('[data-vimp-delete]');
        if (del) { if (!del.disabled) dismissDelete(del.getAttribute('data-vimp-delete')); return; }
        var cp = e.target.closest('[data-vimp-copy]');
        if (cp) {
            var path = cp.getAttribute('data-vimp-copy');
            if (navigator.clipboard) navigator.clipboard.writeText(path).then(function () { toast('Path copied', 'success'); }, function () {});
            else toast('Copy not supported here', 'info');
            return;
        }
        // click anywhere else on the card ROW → toggle its detail drawer
        // (clicks inside the drawer body — selecting a path, say — don't close it)
        if (e.target.closest('button, a, input') || e.target.closest('.vimp-drawer')) return;
        var cardEl = e.target.closest('[data-vimp-card]');
        if (cardEl) {
            var id = cardEl.getAttribute('data-vimp-card');
            if (state.expanded[id]) delete state.expanded[id];
            else state.expanded[id] = true;
            render(true);
        }
    }

    function onModalClick(e) {
        if (e.target.closest('[data-vimp-close]')) { closeResolve(); return; }
        var k = e.target.closest('[data-vimp-kind]');
        if (k) { state.resolve.kind = k.getAttribute('data-vimp-kind'); state.resolve.picked = null;
            runSearch(); renderModal(); return; }
        var pk = e.target.closest('[data-vimp-pick]');
        if (pk) { var r = state.resolve;
            r.picked = r.results[parseInt(pk.getAttribute('data-vimp-pick'), 10)] || null;
            renderModal(); return; }
    }

    function onModalInput(e) {
        var r = state.resolve; if (!r) return;
        if (e.target.matches('[data-vimp-q]')) {
            r.query = e.target.value;
            clearTimeout(searchTimer); searchTimer = setTimeout(runSearch, 300); return;
        }
        if (e.target.matches('[data-vimp-season]')) { r.season = e.target.value; renderHero(); updateConfirm(); return; }
        if (e.target.matches('[data-vimp-episode]')) { r.episode = e.target.value; renderHero(); updateConfirm(); return; }
    }

    function startPoll() {
        if (pollTimer) return;
        pollTimer = setInterval(function () { if (isShown() && !state.resolve) load(); }, POLL_MS);
    }

    function onShown(e) {
        if (e && e.detail !== PAGE_ID) return;
        load();
        startPoll();
    }

    function init() {
        var grid = $('[data-vimp-grid]');
        if (grid) grid.addEventListener('click', onGridClick);
        var refresh = $('[data-vimp-refresh]');
        if (refresh) refresh.addEventListener('click', load);
        var flist = $('[data-vimp-folder-list]');
        if (flist) flist.addEventListener('click', onFolderClick);
        var autoBox = $('[data-vimp-auto]');
        if (autoBox) autoBox.addEventListener('change', function () { saveAuto(autoBox.checked); });
        // The resolve modal is created on demand; delegate from the document.
        document.addEventListener('click', function (e) {
            if (state.resolve && e.target.closest('[data-vimp-modal]')) {
                if (e.target.closest('[data-vimp-confirm]')) { place(); return; }
                onModalClick(e);
            }
        });
        document.addEventListener('input', function (e) {
            if (state.resolve && e.target.closest('[data-vimp-modal]')) onModalInput(e);
        });
        document.addEventListener('soulsync:video-page-shown', onShown);
        if (isShown()) onShown({ detail: PAGE_ID });
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();
