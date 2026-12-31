/*
 * Scripts that come when somebody uses them.
 *
 * index.html lists them (#on-demand-files): the name the rest of the app calls
 * them by, the file, and which calls start it. each gets a stand-in under that
 * name. the first call loads the file, which puts the real thing in the
 * stand-in's place, and the call goes on there. a stylesheet of its own sits in
 * the head as <link rel="on-demand" data-for="Name">, which browsers leave
 * alone (one that says disabled is fetched anyway), and keeps its place among
 * the others once it's made a real one.
 *
 * and a whole side's scripts (#side-files, in their order). opened on that side
 * they load as if they stood in the page. opened anywhere else they come when
 * the page is quiet, or right away when somebody goes there (video-side.js says
 * when), and never while the side is off (#2783).
 */
(function () {
    'use strict';

    var list = document.getElementById('on-demand-files');
    var files = list ? JSON.parse(list.textContent) : {};
    var LONGEST_WAIT_FOR_LOOKS = 5000;

    function looks(name) {
        var link = document.querySelector('link[data-for="' + name + '"]');
        if (!link || link.rel === 'stylesheet') return Promise.resolve();
        return new Promise(function (done) {
            link.addEventListener('load', done, { once: true });
            link.addEventListener('error', done, { once: true });
            // plain beats never
            setTimeout(done, LONGEST_WAIT_FOR_LOOKS);
            link.rel = 'stylesheet';
        });
    }

    function script(src, inOrder) {
        return new Promise(function (done, failed) {
            var el = document.createElement('script');
            el.src = src;
            // several at once run in the order they were asked for
            if (inOrder) el.async = false;
            el.onload = done;
            el.onerror = function () { el.remove(); failed(new Error(src)); };
            document.head.appendChild(el);
        });
    }

    function didntLoad() {
        if (typeof window.showToast !== 'function') return;
        window.showToast(__t('common.onDemand.failed', "That didn't load. Check the connection to your server and try again."), 'error');
    }

    Object.keys(files).forEach(function (name) {
        var file = files[name];
        var coming = null;
        var standIn = {};
        file.calls.forEach(function (call) {
            standIn[call] = function () {
                var args = arguments;
                var here = window[name];
                // somebody kept the stand-in from before it came
                if (here && here !== standIn) return here[call].apply(here, args);
                // clicked twice while it loads: opened once
                if (coming) return coming;
                coming = Promise.all([looks(name), script(file.src)]).then(function () {
                    var real = window[name];
                    if (real && real !== standIn) return real[call].apply(real, args);
                }).catch(function () {
                    // the next click asks again
                    coming = null;
                    didntLoad();
                });
                return coming;
            };
        });
        window[name] = standIn;
    });

    var sideList = document.getElementById('side-files');
    var sideFiles = sideList ? JSON.parse(sideList.textContent) : {};
    // what those scripts listen for. sent before they're here it waits for them,
    // and goes out again to everybody once they are
    var HEARD = {
        video: ['page-shown', 'open-detail', 'open-workers', 'discover-browse', 'search-query', 'scan-start',
            'access-ready', 'meta-changed', 'poster-changed', 'download-started', 'requests-changed', 'watchlist-changed',
            'wishlist-changed'],
    };
    var sides = {};

    function sideOf(name) {
        if (sides[name]) return sides[name];
        var side = sides[name] = { here: !sideFiles[name], coming: null, waiting: [], got: {}, wanted: false };
        side.hold = function (e) {
            // off: whoever is on the page hears it as always, nothing comes for it
            if (side.passing || window.SoulSyncSides.off(name)) return;
            e.stopImmediatePropagation();
            side.waiting.push([e.type, e.detail]);
            ready(name).catch(function () { /* said already */ });
        };
        if (!side.here) listening(name, 'addEventListener');
        return side;
    }

    function listening(name, how) {
        (HEARD[name] || []).forEach(function (word) {
            document[how]('soulsync:' + name + '-' + word, sideOf(name).hold, true);
        });
    }

    function arrived(name) {
        var side = sideOf(name);
        side.here = true;
        listening(name, 'removeEventListener');
        sendOn(side);
    }

    function sendOn(side) {
        side.passing = true;
        side.waiting.splice(0).forEach(function (e) {
            document.dispatchEvent(new CustomEvent(e[0], { detail: e[1] }));
        });
        side.passing = false;
    }

    // the page is still being read: they go in right here, and everything after
    // them finds them where they always stood
    function now(name) {
        var side = sideOf(name);
        if (side.here || side.coming) return;
        if (document.readyState !== 'loading' || !document.currentScript) {
            ready(name).catch(function () { /* said already */ });
            return;
        }
        document.write(sideFiles[name].map(function (src) {
            return '<script src="' + src.replace(/"/g, '&quot;') + '"><\/script>';
        }).join(''));
        arrived(name);
    }

    // quiet: nobody waits for it, so nobody hears when it fails
    function ready(name, quiet) {
        var side = sideOf(name);
        if (side.here) return Promise.resolve();
        if (!quiet) side.wanted = true;
        if (side.coming) return side.coming;
        side.coming = Promise.all(sideFiles[name].map(function (src) {
            // one that ran must never run twice
            if (side.got[src]) return undefined;
            var got = function () { side.got[src] = true; };
            // once more on its own: one hiccup shouldn't cost the whole side
            return script(src, true).then(got, function () { return script(src, true).then(got); });
        })).then(function () {
            // still being read: they start when the page has been
            if (document.readyState !== 'loading') return undefined;
            return new Promise(function (done) {
                document.addEventListener('DOMContentLoaded', function () { setTimeout(done, 0); }, { once: true });
            });
        }).then(function () {
            arrived(name);
        }).catch(function (e) {
            // the next one who asks tries again
            side.coming = null;
            if (side.wanted) didntLoad();
            side.wanted = false;
            // the react pages listen too, and they are here
            sendOn(side);
            throw e;
        });
        return side.coming;
    }

    window.SoulSyncSides = {
        now: now,
        ready: ready,
        here: function (name) { return sideOf(name).here; },
        // video-side.js knows (#2783)
        off: function () { return false; },
    };
    Object.keys(sideFiles).forEach(sideOf);
})();
