/*
 * SoulSync — Video enrichment dashboard buttons (isolated).
 *
 * Polls /api/video/enrichment/<svc>/status and reflects it on the dashboard
 * TMDB/TVDB buttons (spin while running, tooltip status). Click toggles
 * pause/resume. The Manage Workers button fires 'soulsync:video-open-workers'
 * for the (isolated) video enrichment modal. Music code is never touched.
 *
 * Status arrives over the SAME WebSocket music uses (server emits 'enrichment:tmdb'
 * /'enrichment:tvdb'/'enrichment:omdb' every 2s) — so the browser does NOT poll.
 * A single fetch on first load fills the buttons instantly; the socket drives the
 * rest. Self-contained IIFE, no globals, no inline handlers. Music is never touched.
 */
(function () {
    'use strict';

    // All four push status over the shared socket every 2s (server emits
    // 'enrichment:<svc>') — including the standalone YouTube date enricher — so the
    // browser never polls /api/video/enrichment/<svc>/status.
    var SERVICES = ['tmdb', 'tvdb', 'omdb', 'youtube',
        'fanart', 'opensubtitles', 'ryd', 'sponsorblock', 'dearrow',
        'trakt', 'tvmaze', 'anilist', 'wikidata'];

    function onVideoSide() {
        return document.body.getAttribute('data-side') === 'video';
    }

    // the workers are the admins' (#2196): a member has no buttons, and the
    // status routes refuse them, so this never asks
    function viewerIsAdmin() {
        var ctx = null;
        try {
            ctx = typeof getCurrentProfileContext === 'function' ? getCurrentProfileContext() : null;
        } catch (e) { ctx = null; }
        return !!ctx && (ctx.isAdmin === true || ctx.profileId === 1);
    }

    function btn(svc) { return document.querySelector('[data-video-enrich="' + svc + '"]'); }

    function setText(root, sel, text) {
        var n = root.querySelector(sel);
        if (n) n.textContent = text;
    }

    function reflect(svc, d) {
        var b = btn(svc);
        if (!b) return;
        b.classList.remove('active', 'paused', 'complete', 'disabled');
        if (!d.enabled) b.classList.add('disabled');
        else if (d.idle) b.classList.add('complete');
        else if (d.running && !d.paused) b.classList.add('active');
        else if (d.paused) b.classList.add('paused');

        var tip = document.querySelector('[data-video-enrich-tooltip="' + svc + '"]');
        if (!tip) return;
        var status = !d.enabled ? (d.needs_key === false ? 'Disabled' : 'Not configured')
            : d.idle ? 'Complete'
                : (d.running && !d.paused) ? 'Running'
                    : d.paused ? 'Paused' : 'Idle';
        setText(tip, '[data-video-enrich-status]', status);
        var cur = (d.current_item && d.current_item.name)
            ? ((d.current_item.type || 'item') + ': ' + d.current_item.name)
            : (d.idle ? 'All matched' : 'No active matches');
        setText(tip, '[data-video-enrich-current]', cur);
        var matched = 0, total = 0, prog = d.progress || {};
        for (var k in prog) {
            if (Object.prototype.hasOwnProperty.call(prog, k)) {
                matched += prog[k].matched || 0;
                total += prog[k].total || 0;
            }
        }
        setText(tip, '[data-video-enrich-progress]', 'Progress: ' + matched + ' / ' + total);

        // Feed the idle worker-orbs animation real telemetry (isolated; no-op if
        // the orbs script isn't present). Drives the inbound pulses to the hub.
        if (window.videoWorkerOrbs && typeof window.videoWorkerOrbs.onStatus === 'function') {
            window.videoWorkerOrbs.onStatus(svc, d);
        }
    }

    function pollOne(svc) {
        fetch('/api/video/enrichment/' + svc + '/status', { headers: { 'Accept': 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) { if (d && !d.error) reflect(svc, d); })
            .catch(function () { /* ignore */ });
    }

    // One-time fetch so the buttons aren't blank until the first socket push.
    // Bundled: one /status-all response primes every service instead of one
    // request per service (the load-time flood fix); per-service only as a
    // fallback when the bundle fails.
    function primeOnce() {
        if (!onVideoSide() || document.hidden || window.managerCovered?.() || !viewerIsAdmin()) return;
        fetch('/api/video/enrichment/status-all', { headers: { 'Accept': 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (b) {
                if (b && b.services) {
                    SERVICES.forEach(function (svc) {
                        var d = b.services[svc];
                        if (d && !d.error) reflect(svc, d);
                    });
                } else {
                    SERVICES.forEach(pollOne);
                }
            })
            .catch(function () { SERVICES.forEach(pollOne); });
    }

    // Listen on the shared socket (set up by core.js) for the server-pushed
    // status — mirrors how the music workers report. Retries until the socket
    // global exists, then binds once.
    var _bound = false;
    function bindSocket() {
        if (_bound) return;
        if (typeof socket === 'undefined' || !socket || !socket.on) {
            setTimeout(bindSocket, 600);
            return;
        }
        _bound = true;
        SERVICES.forEach(function (svc) {
            socket.on('enrichment:' + svc, function (d) {
                if (onVideoSide() && d && !d.error) reflect(svc, d);
            });
        });
    }

    function toggle(svc) {
        var b = btn(svc);
        if (!b || b.classList.contains('disabled')) return;
        var action = b.classList.contains('paused') ? 'resume' : 'pause';
        fetch('/api/video/enrichment/' + svc + '/' + action,
            { method: 'POST', headers: { 'Accept': 'application/json' } })
            .then(function () { setTimeout(function () { pollOne(svc); }, 200); })
            .catch(function () { /* ignore */ });
    }

    function init() {
        // delegated: the buttons live in the React video dashboard, which
        // mounts them after this runs and remounts them on every visit
        document.addEventListener('click', function (e) {
            var t = e.target && e.target.closest ? e.target : null;
            if (!t) return;
            var b = t.closest('[data-video-enrich]');
            if (b) { toggle(b.getAttribute('data-video-enrich')); return; }
            if (t.closest('[data-video-manage-workers]')) {
                document.dispatchEvent(new CustomEvent('soulsync:video-open-workers'));
            }
        });
        // the page calls this on mount so fresh buttons show their state now,
        // not at the next socket push
        window.videoEnrichmentPrime = primeOnce;
        primeOnce();   // instant initial state
        bindSocket();  // then the socket pushes updates for all four (incl. youtube)
        // Re-prime when the user returns to the tab (socket kept pushing, but a
        // quick fetch snaps the buttons current immediately).
        document.addEventListener('visibilitychange', function () {
            if (!document.hidden) primeOnce();
        });
        window.addEventListener('ss:manager-covered', function (e) { if (!e.detail) primeOnce(); });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
