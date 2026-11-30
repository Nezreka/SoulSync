/**
 * the sidebar's hubs: Wanted, Downloads and Maintenance.
 *
 * the sidebar listed twenty pages a side, and several read as the same thing
 * twice (Watchlist and Wishlist, Tools and Issues and Automations, Downloads
 * and Import). pages that belong together now share one entry, and a row of
 * tabs at the top of the page moves between them. the urls don't change.
 *
 * the pages' own nav buttons stay in the sidebar, folded away. everything
 * that decides about a page already writes there: what a profile may open
 * (profile-nav.js), what it chose to see (shell/features.ts), the counts, the
 * lit page. so a hub and its tabs only ever mirror those buttons, and hold no
 * rule of their own. a hub needs two pages: with one left (a member, the
 * Simple preset) that page shows as itself.
 *
 * loads right under the sidebar, so the fold happens before first paint. the
 * tabs live in .main-content, which isn't parsed yet by then: they are drawn
 * once it is.
 */
(function () {
    'use strict';

    var FOLDED = 'nav-in-hub';
    /** states of a page the hub's own icon shows for it */
    var LIVE = ['nav-downloads-active', 'nav-watchlist-scanning', 'nav-attention'];
    var hubs = [];
    var bar = null;
    var drawn = '';
    var shown = null;

    // only on a real change: the observer below watches these same attributes
    function setClass(el, name, on) {
        if (el.classList.contains(name) !== on) el.classList.toggle(name, on);
    }
    function setAttr(el, name, value) {
        if (value === null) {
            if (el.hasAttribute(name)) el.removeAttribute(name);
        } else if (el.getAttribute(name) !== value) {
            el.setAttribute(name, value);
        }
    }

    /** may this profile open it, and does it want to see it */
    function offered(btn) {
        return btn.style.display !== 'none' && !btn.classList.contains('nav-feature-hidden');
    }

    /** what a count says right now, null when it says nothing */
    function readBadge(el) {
        if (!el || el.classList.contains('hidden') || el.style.display === 'none') return null;
        var text = (el.textContent || '').trim();
        if (!text || text === '0') return null;
        return {
            text: text,
            title: el.getAttribute('title') || '',
            urgent: el.classList.contains('dl-nav-badge--attention')
                || el.classList.contains('dl-nav-badge--review'),
        };
    }

    function badgeOf(btn) {
        return readBadge(btn.querySelector('.dl-nav-badge:not(.dl-nav-badge--anime), .issues-nav-badge'));
    }

    /** the video wishlist, watchlist and requests count anime in a badge of
     *  its own, beside the rest */
    function animeBadgeOf(btn) {
        return readBadge(btn.querySelector('.dl-nav-badge--anime'));
    }

    /** a badge's number: past five digits the full one is in its title
     *  (shell/nav-badges.ts) */
    function countOf(badge) {
        return Number((/k$/.test(badge.text) ? badge.title : badge.text).replace(/\D/g, '')) || 0;
    }

    /** a page's two counts as one: they are the same thing counted apart */
    function wholeOf(btn) {
        var rest = badgeOf(btn);
        var anime = animeBadgeOf(btn);
        if (!rest || !anime) return rest || anime;
        var n = countOf(rest) + countOf(anime);
        return {
            text: n < 100000 ? n.toLocaleString() : Math.floor(n / 1000).toLocaleString() + 'k',
            title: n.toLocaleString() + ', ' + countOf(anime).toLocaleString() + ' of them anime',
            urgent: rest.urgent || anime.urgent,
        };
    }

    function labelOf(btn) {
        var el = btn.querySelector('.nav-text');
        return ((el && el.textContent) || '').trim();
    }

    /** a hub has room for one count: something waiting on you, else the first
     *  page's that has one. adding them up would mix artists with songs. */
    function hubBadge(pages) {
        var first = null;
        for (var i = 0; i < pages.length; i++) {
            var b = wholeOf(pages[i]);
            if (b && b.urgent) return b;
            if (b && !first) first = b;
        }
        return first;
    }

    function drawBadge(host, badge, className, mark) {
        mark = mark || 'data-hub-badge';
        var el = host.querySelector('[' + mark + ']');
        if (!badge) {
            if (el) el.remove();
            return;
        }
        if (!el) {
            el = document.createElement('span');
            el.setAttribute(mark, '');
            host.appendChild(el);
        }
        setAttr(el, 'class', className + (badge.urgent ? ' ' + className.split(' ')[0] + '--attention' : ''));
        setAttr(el, 'title', badge.title || null);
        if (el.textContent !== badge.text) el.textContent = badge.text;
    }

    function syncHub(hub) {
        var pages = hub.pages.filter(offered);
        var on = pages.length > 1;
        hub.open = on ? pages : [];
        hub.pages.forEach(function (p) { setClass(p, FOLDED, on && pages.indexOf(p) > -1); });
        var display = on ? '' : 'none';
        if (hub.el.style.display !== display) hub.el.style.display = display;
        hub.current = null;
        hub.pages.forEach(function (p) {
            if (!hub.current && p.classList.contains('active')) hub.current = p;
        });
        if (!on) return;
        setClass(hub.el, 'active', !!hub.current);
        setAttr(hub.el, 'aria-current', hub.current ? 'true' : null);
        setAttr(hub.el, 'href', pages[0].getAttribute('href'));
        LIVE.forEach(function (name) {
            setClass(hub.el, name, pages.some(function (p) { return p.classList.contains(name); }));
        });
        drawBadge(hub.el, hubBadge(pages), 'dl-nav-badge');
    }

    /** the hub of the page on screen, on the side that is showing */
    function currentHub() {
        var side = (document.body && document.body.getAttribute('data-side')) || 'music';
        for (var i = 0; i < hubs.length; i++) {
            if (hubs[i].side === side && hubs[i].current && hubs[i].open.length > 1) return hubs[i];
        }
        return null;
    }

    function drawBar() {
        var main = document.querySelector('.main-content');
        if (!main) return;
        var hub = currentHub();
        if (!hub) {
            if (bar) bar.hidden = true;
            return;
        }
        if (!bar) {
            bar = document.createElement('nav');
            bar.id = 'nav-hub-bar';
            bar.className = 'nav-hub-bar';
            main.insertBefore(bar, main.firstChild);
        }
        // the links are only rebuilt when the pages change, so a count coming
        // in never takes the focus off one
        var key = hub.side + '/' + hub.name + '/' + hub.open.map(function (p) {
            return hub.pages.indexOf(p) + labelOf(p);
        }).join(',');
        if (key !== drawn) {
            drawn = key;
            bar.textContent = '';
            setAttr(bar, 'aria-label', labelOf(hub.el));
            hub.links = hub.open.map(function (p) {
                var a = document.createElement('a');
                a.className = 'nav-hub-tab';
                a.href = p.getAttribute('href');
                a.textContent = labelOf(p);
                a._navPage = p;
                bar.appendChild(a);
                return a;
            });
        }
        hub.links.forEach(function (a) {
            setAttr(a, 'aria-current', a._navPage === hub.current ? 'page' : null);
            // anime's after the rest: a first count coming in later goes before it
            var anime = animeBadgeOf(a._navPage);
            if (badgeOf(a._navPage) && !a.querySelector('[data-hub-badge]')) drawBadge(a, null, '', 'data-hub-anime');
            drawBadge(a, badgeOf(a._navPage), 'nav-hub-count');
            drawBadge(a, anime, 'nav-hub-count nav-hub-count--anime', 'data-hub-anime');
        });
        if (bar.hidden) bar.hidden = false;
        // on a narrow phone the row scrolls: bring the page you're on into it
        if (shown !== hub.current) {
            shown = hub.current;
            var lit = bar.querySelector('[aria-current="page"]');
            if (lit) bar.scrollLeft = lit.offsetLeft - (bar.clientWidth - lit.offsetWidth) / 2;
        }
    }

    function sync() {
        hubs.forEach(syncHub);
        drawBar();
    }

    /** where a click on the hub or a tab goes: that page's own nav button,
     *  which already knows how to open it on every side */
    function onClick(event) {
        if (event.defaultPrevented || event.button !== 0
            || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        var el = event.target && event.target.closest
            ? event.target.closest('.nav-hub, .nav-hub-tab') : null;
        if (!el) return;
        var page = el._navPage;
        if (!page) {
            var hub = hubs.filter(function (h) { return h.el === el; })[0];
            page = hub && hub.open[0];
        }
        if (!page) return;
        event.preventDefault();
        event.stopImmediatePropagation();
        page.click();
    }

    function init() {
        document.querySelectorAll('.sidebar-nav .nav-hub').forEach(function (el) {
            var nav = el.closest('.sidebar-nav');
            var pages = (el.getAttribute('data-hub-pages') || '').split(/\s+/).map(function (id) {
                return nav.querySelector('.nav-button[data-page="' + id + '"], .nav-button[data-video-page="'
                    + id + '"], .nav-button[data-games-page="' + id + '"]');
            }).filter(Boolean);
            hubs.push({
                el: el,
                name: el.getAttribute('data-nav-hub'),
                side: nav.classList.contains('video-nav') ? 'video'
                    : nav.classList.contains('games-nav') ? 'games' : 'music',
                pages: pages, open: [], current: null, links: [],
            });
        });
        if (!hubs.length) return;
        sync();
        var observer = new MutationObserver(sync);
        hubs.forEach(function (hub) {
            hub.pages.forEach(function (p) {
                observer.observe(p, {
                    attributes: true, attributeFilter: ['class', 'style'],
                    childList: true, characterData: true, subtree: true,
                });
            });
        });
        observer.observe(document.body, { attributes: true, attributeFilter: ['data-side'] });
        // window, capture: ahead of the shell's own link handler on document,
        // which would follow the href past the page's nav button
        window.addEventListener('click', onClick, true);
        if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', sync);
    }

    window.SoulSyncNavHubs = { sync: sync };
    init();
})();
