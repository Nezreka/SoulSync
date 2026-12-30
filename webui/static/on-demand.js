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

    function script(src) {
        return new Promise(function (done, failed) {
            var el = document.createElement('script');
            el.src = src;
            el.onload = done;
            el.onerror = function () { el.remove(); failed(new Error(src)); };
            document.head.appendChild(el);
        });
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
                    if (typeof window.showToast === 'function') {
                        window.showToast(__t('common.onDemand.failed', "That didn't load. Check the connection to your server and try again."), 'error');
                    }
                });
                return coming;
            };
        });
        window[name] = standIn;
    });
})();
