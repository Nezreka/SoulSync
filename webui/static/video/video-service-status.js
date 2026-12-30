/*
 * Video-side Service Status — the sidebar dots (data-video-only section) + the switch modal.
 *
 * Mirrors the music service-switch look (reuses the .ss-* modal classes) but the video side has
 * its OWN sources: TMDB/TVDB metadata (required), the video media server (Plex/Jellyfin) and the
 * video download chain. All three are shown here, not changed: a server switch means a fresh
 * library scan and the chain has its own editor, so each gets a way into Settings (#1301).
 * Reads /api/video/service-status.
 */
(function () {
    'use strict';
    var API = '/api/video';
    var SOURCES = ['torrent', 'extto', 'soulseek', 'usenet'];
    // Real service logos, same sources the music side uses (torrent/usenet have no logo → emoji).
    var DL_INFO = {
        soulseek: { name: 'Soulseek', logo: '/static/img/brands/slskd.png', emoji: '🎵' },
        torrent: { name: 'Torrent', logo: null, emoji: '🧲' },
        extto: { name: 'EXT.to', logo: null, emoji: 'EX' },
        usenet: { name: 'Usenet', logo: null, emoji: '📰' }
    };
    var SRV_INFO = {
        plex: { name: 'Plex', logo: '/static/img/brands/plex.png', emoji: '🖥️', dark: true },
        jellyfin: { name: 'Jellyfin', logo: '/static/img/brands/jellyfin.png', emoji: '🖥️' }
    };
    var META_INFO = {
        tmdb: { name: 'TMDB', logo: '/static/img/brands/tmdb.svg', emoji: '🎬' },
        tvdb: { name: 'TVDB', logo: '/static/img/brands/tvdb.svg', emoji: '📺' }
    };
    var SRC_LABEL = { soulseek: 'Soulseek', torrent: 'Torrent', extto: 'EXT.to', usenet: 'Usenet' };

    // A service logo (img, with emoji fallback on load error) — mirrors the music _ssCard media.
    function media(cls, logo, emoji, dark) {
        var e = emoji || '🎬';
        return logo
            ? '<img class="' + cls + (dark ? ' ss-disc--dark' : '') + '" src="' + logo + '" alt="" ' +
              'onerror="this.outerHTML=\'<span class=&quot;ss-card-emoji&quot;>' + e + '</span>\'">'
            : '<span class="ss-card-emoji">' + e + '</span>';
    }

    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }
    function onVideoSide() { return document.body.getAttribute('data-side') === 'video'; }
    function isAdmin() {
        var ctx = (typeof getCurrentProfileContext === 'function') ? getCurrentProfileContext() : null;
        return !ctx || ctx.isAdmin !== false;   // fail-open to match the shell's admin gating
    }
    function toast(m, err) { if (typeof showToast === 'function') showToast(m, err ? 'error' : 'success'); }

    // ── sidebar dots ────────────────────────────────────────────────────────────
    function setDot(indId, nameId, ok, name) {
        var ind = document.getElementById(indId);
        if (ind) {
            var dot = ind.querySelector('.status-dot');
            if (dot) dot.className = 'status-dot ' + (ok ? 'connected' : 'disconnected');
            // ready means "status has landed", not "configured". tying it to ok hid
            // unset rows forever and left a blank gap in the sidebar
            ind.setAttribute('data-status-ready', 'true');
        }
        var nm = document.getElementById(nameId);
        if (nm && name != null) nm.textContent = name;
    }
    function applyStatus(d) {
        if (!d) return;
        var m = d.metadata || {}, s = d.server || {}, dl = d.download || {};
        setDot('video-metadata-indicator', 'video-metadata-name', !!m.configured,
            m.configured ? 'TMDB / TVDB' : 'TMDB / TVDB — add keys');
        setDot('video-server-indicator', 'video-server-name', !!s.configured,
            s.configured ? (s.name || 'Media Server') : 'Media server not set');
        setDot('video-download-indicator', 'video-download-name', !!dl.configured, dl.name || 'Downloads');
    }
    function fetchStatus() {
        return fetch(API + '/service-status', { headers: { Accept: 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) { if (onVideoSide()) applyStatus(d); return d; })
            .catch(function () { return null; });
    }
    var pollTimer = null;
    function startPolling() {
        if (pollTimer) return;
        if (onVideoSide()) fetchStatus();
        // Service config (server/metadata/download keys) changes only when the
        // user edits settings — a 5s poll was pure noise (a request every 5s
        // forever). 60s keeps the dots honest; the side-flip observer and the
        // tab-refocus listener below repaint INSTANTLY on the moments that
        // actually matter.
        pollTimer = setInterval(function () {
            if (onVideoSide() && !document.hidden && !window.managerCovered?.()) fetchStatus();
        }, 60000);
        // Refresh the instant the shell flips to the video side (don't wait a minute).
        try {
            new MutationObserver(function () { if (onVideoSide()) fetchStatus(); })
                .observe(document.body, { attributes: true, attributeFilter: ['data-side'] });
        } catch (e) { /* MutationObserver is always available in target browsers */ }
        document.addEventListener('visibilitychange', function () {
            if (!document.hidden && onVideoSide()) fetchStatus();
        });
        window.addEventListener('ss:manager-covered', function (e) { if (!e.detail && onVideoSide()) fetchStatus(); });
    }

    // ── the switch modal (reuses the .ss-* styling from service-switch.css) ──────
    var _tab = 'server', _data = null;
    var _TABS = [
        { id: 'metadata', name: 'Metadata', emoji: '🎬' },
        { id: 'server', name: 'Media Server', emoji: '🖥️' },
        { id: 'download', name: 'Downloads', emoji: '⬇️' }
    ];

    function ensureOverlay() {
        var o = document.getElementById('video-service-switch-overlay');
        if (o) return o;
        o = document.createElement('div');
        o.id = 'video-service-switch-overlay';
        o.className = 'modal-overlay ss-overlay hidden';
        o.innerHTML =
            '<div class="ss-modal" role="dialog" aria-modal="true" aria-label="Video Sources" tabindex="-1">' +
                '<div class="ss-topbar">' +
                    '<div class="ss-topbar-icon"><img src="/static/trans2.png" alt="SoulSync" class="ss-topbar-logo"></div>' +
                    '<div class="ss-topbar-titles">' +
                        '<h3 class="ss-topbar-title">Video Sources</h3>' +
                        '<div class="ss-topbar-sub">What the video side uses for metadata, server, and downloads</div>' +
                    '</div>' +
                    '<button class="ss-icon-btn ss-icon-btn--close" title="Close" onclick="closeVideoServiceSwitchModal()">&times;</button>' +
                '</div>' +
                '<div class="ss-body"><div class="ss-rail" id="vss-rail"></div><div class="ss-panel" id="vss-panel"></div></div>' +
            '</div>';
        document.body.appendChild(o);
        o.addEventListener('click', function (e) { if (e.target === o) closeVideoServiceSwitchModal(); });
        return o;
    }

    function load() {
        var panel = document.getElementById('vss-panel');
        if (panel) panel.innerHTML = '<div class="ss-empty">Loading…</div>';
        return fetch(API + '/service-status', { headers: { Accept: 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) { _data = d || {}; render(); applyStatus(d); })
            .catch(function () {
                var p = document.getElementById('vss-panel');
                if (p) p.innerHTML = '<div class="ss-empty">Couldn\'t load video status.</div>';
            });
    }

    function render() { renderRail(); renderPanel(); }

    function renderRail() {
        var rail = document.getElementById('vss-rail');
        if (!rail) return;
        var cur = {
            metadata: (_data.metadata || {}).name || 'TMDB / TVDB',
            server: (_data.server || {}).name || 'No server',
            download: (_data.download || {}).name || 'Soulseek'
        };
        // The rail tab shows the active service's logo where there's a single one (server /
        // download); metadata spans two services so it keeps a glyph.
        var s = _data.server || {}, dl = _data.download || {};
        var railIc = {
            metadata: '<span class="ss-tab-emoji">🎬</span>',
            server: s.active && SRV_INFO[s.active]
                ? media('ss-tab-logo', SRV_INFO[s.active].logo, SRV_INFO[s.active].emoji, SRV_INFO[s.active].dark)
                : '<span class="ss-tab-emoji">🖥️</span>',
            download: (dl.mode && dl.mode !== 'hybrid' && DL_INFO[dl.mode])
                ? media('ss-tab-logo', DL_INFO[dl.mode].logo, DL_INFO[dl.mode].emoji)
                : '<span class="ss-tab-emoji">⬇️</span>'
        };
        rail.innerHTML = _TABS.map(function (t) {
            return '<button class="ss-tab' + (t.id === _tab ? ' active' : '') + '" onclick="_vssTab(\'' + t.id + '\')">' +
                railIc[t.id] +
                '<span class="ss-tab-text"><span class="ss-tab-cat">' + t.name + '</span>' +
                '<span class="ss-tab-cur">' + esc(cur[t.id]) + '</span></span></button>';
        }).join('');
    }

    function card(label, logo, emoji, active, locked, onclick, badge, dark) {
        return '<button class="ss-card' + (active ? ' active' : '') + (locked ? ' ss-card--locked' : '') + '" ' +
            (onclick && !locked ? 'onclick="' + onclick + '"' : 'disabled') + '>' +
            '<span class="ss-card-disc' + (dark ? ' ss-disc--dark' : '') + '">' + media('ss-card-logo', logo, emoji, dark) + '</span>' +
            '<span class="ss-card-label">' + esc(label) + '</span>' +
            (badge ? '<span class="ss-card-badge">' + esc(badge) + '</span>' : '') +
            (active ? '<span class="ss-card-check">✓</span>' : '') + '</button>';
    }

    function renderPanel() {
        var panel = document.getElementById('vss-panel');
        if (!panel) return;
        if (_tab === 'metadata') panel.innerHTML = panelMetadata();
        else if (_tab === 'server') panel.innerHTML = panelServer();
        else { panel.innerHTML = panelDownload(); }
    }

    function panelMetadata() {
        var m = _data.metadata || {};
        return '<div class="ss-grid">' +
            card('TMDB', META_INFO.tmdb.logo, META_INFO.tmdb.emoji, !!m.tmdb, true, null, m.tmdb ? 'Set' : 'Missing') +
            card('TVDB', META_INFO.tvdb.logo, META_INFO.tvdb.emoji, !!m.tvdb, true, null, m.tvdb ? 'Set' : 'Missing') +
            '</div>' +
            '<div class="ss-hint">TMDB &amp; TVDB are <strong>required</strong> and can\'t be swapped &mdash; the video side matches and enriches everything from them. Set the keys in <strong>Settings &rarr; Connections</strong>.</div>';
    }

    // one quiet line of why, one way into the right Settings spot
    function foot(kind, note) {
        var label = kind === 'server' ? 'Change in Settings' : 'Edit in Settings';
        return '<div class="ss-foot"><p class="ss-foot-note">' + note + '</p>' +
            '<button class="ss-cta" onclick="_vssOpenSettings(\'' + kind + '\')">' + label +
            '<span class="ss-cta-arrow" aria-hidden="true">&rarr;</span></button></div>';
    }

    function panelServer() {
        var s = _data.server || {};
        var info = SRV_INFO[s.active] || null;
        var others = ['plex', 'jellyfin'].filter(function (srv) { return srv !== s.active && s[srv]; })
            .map(function (srv) { return SRV_INFO[srv].name; });
        return '<div class="ss-facts">' +
                '<div class="ss-fact"><span class="ss-fact-k">Server</span><span class="ss-fact-v">' +
                    (info ? media('ss-chain-logo', info.logo, info.emoji, info.dark) : '') +
                    esc(s.name || 'None yet') + '</span></div>' +
                '<div class="ss-fact"><span class="ss-fact-k">Status</span><span class="ss-fact-v">' +
                    '<span class="ss-dot ss-dot--' + (s.configured ? 'ok' : 'bad') + '"></span>' +
                    (s.configured ? 'Set up' : 'Not set up yet') + '</span></div>' +
                '<div class="ss-fact"><span class="ss-fact-k">Also set up</span><span class="ss-fact-v' +
                    (others.length ? '' : ' ss-fact-v--quiet') + '">' +
                    (others.length ? esc(others.join(', ')) : 'No other servers') + '</span></div>' +
            '</div>' +
            foot('server', 'Switching servers starts the video library over with a fresh scan, so it lives in Settings.');
    }

    function panelDownload() {
        var d = _data.download || {};
        var mode = d.mode || 'soulseek';
        var order = (mode === 'hybrid' && d.hybrid_order && d.hybrid_order.length)
            ? d.hybrid_order : [mode];
        var steps = order.map(function (src, i) {
            var info = DL_INFO[src] || { name: src, emoji: '\u2b07\ufe0f', logo: null };
            return '<li class="ss-chain-step">' +
                '<span class="ss-chain-rank">' + (i + 1) + '</span>' +
                '<span class="ss-chain-disc">' + media('ss-chain-logo', info.logo, info.emoji) + '</span>' +
                '<span class="ss-chain-name">' + esc(info.name) + '</span></li>';
        }).join('');
        return '<div class="ss-section-title">' + (order.length > 1 ? 'Download chain' : 'Download source') + '</div>' +
            '<ol class="ss-chain">' + steps + '</ol>' +
            foot('download', order.length > 1
                ? 'Tried top to bottom until one has the file. The chain is edited in Settings.'
                : 'Every video download comes from here. Add a second source in Settings and it becomes hybrid.');
    }

    // ── actions ──────────────────────────────────────────────────────────────────
    function guardAdmin() {
        if (isAdmin()) return true;
        toast('Only an admin can change sources', true);
        return false;
    }
    window._vssTab = function (t) { _tab = t; render(); };
    // the video half of each settings tab: connections -> video side, the
    // server section; downloads -> the video chain
    window._vssOpenSettings = function (kind) {
        closeVideoServiceSwitchModal();
        if (typeof navigateToPage === 'function') navigateToPage('settings');
        if (typeof switchSettingsTab === 'function') switchSettingsTab(kind === 'server' ? 'connections' : 'downloads');
        whenSettingsShow(function () {
            try {
                if (kind === 'server' && typeof window.switchServiceKind === 'function') window.switchServiceKind('video');
                if (kind === 'download' && typeof window.switchDownloadChain === 'function') window.switchDownloadChain('video');
            } catch (e) { /* best effort: settings is open either way */ }
            setTimeout(function () {
                var el = document.querySelector(kind === 'server' ? '[data-video-server-toggle="plex"]' : '#download-chain-widget');
                var spot = el && (kind === 'server' ? (el.closest('.settings-group') || el) : el);
                if (!spot) return;
                spot.scrollIntoView({ behavior: 'smooth', block: 'start' });
                spot.classList.add('ss-landed');
                setTimeout(function () { spot.classList.remove('ss-landed'); }, 2200);
            }, 140);
        });
    };

    window.openVideoServiceSwitchModal = function (tab) {
        if (!guardAdmin()) return;
        _tab = (tab === 'metadata' || tab === 'server' || tab === 'download') ? tab : 'server';
        ensureOverlay().classList.remove('hidden');
        load();
    };
    window.closeVideoServiceSwitchModal = function () {
        var o = document.getElementById('video-service-switch-overlay');
        if (o) o.classList.add('hidden');
    };
    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') {
            var o = document.getElementById('video-service-switch-overlay');
            if (o && !o.classList.contains('hidden')) closeVideoServiceSwitchModal();
        }
    });

    // ── sidebar test buttons ────────────────────────────────────────────────
    // Live probes for the sidebar bolt buttons, reusing endpoints that already
    // exist: /enrichment/{tmdb,tvdb}/test for metadata and /server-config/test
    // for the active server. The download row has no button on purpose — it
    // shows a PREFERENCE (mode + hybrid order), not a connection.
    function testVideoConnection(kind) {
        if (typeof showLoadingOverlay === 'function') {
            showLoadingOverlay('Testing ' + (kind === 'server' ? 'video server' : 'TMDB / TVDB') + '...');
        }
        function done() { if (typeof hideLoadingOverlay === 'function') hideLoadingOverlay(); }
        function post(url, body) {
            return fetch(url, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body || {})
            })
                .then(function (r) { return r.json(); })
                .catch(function () { return null; });
        }
        var p;
        if (kind === 'server') {
            p = fetch(API + '/server', { headers: { Accept: 'application/json' } })
                .then(function (r) { return r.ok ? r.json() : null; })
                .then(function (d) {
                    var srv = d && d.server;
                    if (!srv) { toast('No video server configured', true); return null; }
                    return post(API + '/server-config/test', { server: srv });
                });
        } else {
            p = Promise.all([post(API + '/enrichment/tmdb/test'), post(API + '/enrichment/tvdb/test')])
                .then(function (results) {
                    var msgs = results.map(function (res) {
                        if (!res) return 'no response';
                        return res.message || res.error || 'no response';
                    });
                    var ok = results.every(function (res) { return res && res.success; });
                    return { success: ok, message: msgs.join(' — '), error: msgs.join(' — ') };
                });
        }
        p.then(function (res) {
            if (!res) return;
            if (res.success) toast(res.message || 'Connection verified');
            else toast(res.error || res.message || 'Connection test failed', true);
            fetchStatus();
        }).catch(function () {
            toast('Connection test failed', true);
        }).then(done);
    }
    window.testVideoConnection = testVideoConnection;

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', startPolling);
    else startPolling();
})();
