/**
 * when the page's own scripts may start: once every one of them is here. that's
 * DOMContentLoaded, except where the page opens on the player. there the
 * manager's scripts are only text at first (core/webui/assets.py) and become
 * scripts once the player has what it shows: a browser opens six connections to
 * a server, and thirty files of the manager sat in them while the covers waited.
 *
 * so a script of the page says whenPageReady(start), never DOMContentLoaded.
 */
(function () {
    'use strict';
    var held = window.SOULSYNC_PLAYER_FIRST === true;
    var before = [];
    var starts = [];
    var LONGEST_WAIT = 5000;
    var arrived;
    var here = new Promise(function (done) { arrived = done; });
    var asked = false;

    window.whenPageReady = function (start) {
        if (held) starts.push(start);
        else if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, { once: true });
        else start();
    };

    // one that breaks doesn't keep the next from starting, as with any event
    function run(list) {
        list.splice(0).forEach(function (start) {
            try { start(); } catch (e) { if (window.reportError) window.reportError(e); else console.error(e); }
        });
    }

    function all() {
        held = false;
        run(before);
        run(starts);
        arrived();
    }

    function parsed(then) {
        if (document.readyState !== 'loading') then();
        else document.addEventListener('DOMContentLoaded', then, { once: true });
    }

    /** the manager is wanted: every script in its place and in its order */
    function now() {
        if (!held || asked) return here;
        asked = true;
        // what they'll ask for goes out with them
        if (window.SoulSyncEarlyData) window.SoulSyncEarlyData.startLater();
        parsed(function () {
            var places = document.querySelectorAll('script[type="text/manager"]');
            var left = places.length;
            if (!left) { all(); return; }
            var one = function () { if (--left === 0) all(); };
            Array.prototype.forEach.call(places, function (place) {
                var el = document.createElement('script');
                el.async = false;
                el.fetchPriority = 'low';
                el.onload = el.onerror = one;
                el.src = place.getAttribute('data-src');
                place.replaceWith(el);
            });
        });
        return here;
    }

    // the covers in sight. what's further down takes its turn with the rest
    function allInSight() {
        var root = document.querySelector('[data-player-root]');
        return !!root && Array.prototype.every.call(root.getElementsByTagName('img'), function (img) {
            if (img.complete) return true;
            var at = img.getBoundingClientRect();
            return !at.width || at.bottom <= 0 || at.right <= 0 || at.top >= window.innerHeight || at.left >= window.innerWidth;
        });
    }

    function onceQuiet() {
        var got = -1;
        var look = setInterval(function () {
            var files = performance.getEntriesByType('resource').length;
            var quiet = files === got && allInSight();
            got = files;
            if (!asked && !quiet && performance.now() < LONGEST_WAIT) return;
            clearInterval(look);
            now();
        }, 150);
    }

    window.SoulSyncManagerScripts = {
        held: function () { return held; },
        now: now,
        here: function () { return held ? here : Promise.resolve(); },
        // after all of them, ahead of what they start themselves
        before: function (start) { if (held) before.push(start); else parsed(start); },
    };
    if (held) parsed(onceQuiet);
    else arrived();
})();
