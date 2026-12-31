// INITIALIZATION
// ===============================

/* Translations for the DOM this file draws. window.__t comes from i18n.js,
 * which the server renders with this request's language; a key it does not have
 * falls back to the English written here. A local fallback keeps tests that load
 * this file on its own (without i18n.js) from throwing on a bare __t. */
var __t = window.__t || function (key, fallback, params) {
  var text = fallback === undefined ? key : String(fallback);
  if (!params) return text;
  return text.replace(/\{\{?\s*(\w+)\s*\}?\}/g, function (match, name) {
    return Object.prototype.hasOwnProperty.call(params, name) ? params[name] : match;
  });
};
let navigationEpoch = 0;
let _optimisticNavPageId = null;

// Schedule heavy per-page init during browser idle time so navigation paints and
// the page becomes scrollable first. timeout caps the delay so content still loads
// promptly. Falls back to a macrotask in browsers without requestIdleCallback.
function _scheduleHeavyInit(fn) {
    if (typeof requestIdleCallback === 'function') {
        requestIdleCallback(fn, { timeout: 200 });
    } else {
        setTimeout(fn, 0);
    }
}

function notifyPageWillChange(nextPageId) {
    const fromPageId = typeof currentPage === 'string' ? currentPage : null;
    if (fromPageId === nextPageId) return;

    window.dispatchEvent(
        new CustomEvent(PAGE_WILL_CHANGE_EVENT, {
            detail: {
                fromPageId,
                toPageId: nextPageId,
            },
        }),
    );
}

// ---- Accent Color System ----

function getAccentFallbackColors() {
    let accent = localStorage.getItem('soulsync-accent') || '#1db954';
    if (!/^#[0-9a-fA-F]{6}$/.test(accent)) accent = '#1db954';
    // Compute a lighter variant for the second color
    const r = parseInt(accent.slice(1, 3), 16), g = parseInt(accent.slice(3, 5), 16), b = parseInt(accent.slice(5, 7), 16);
    const lighter = '#' + [Math.min(r + 20, 255), Math.min(g + 30, 255), Math.min(b + 12, 255)]
        .map(v => v.toString(16).padStart(2, '0')).join('');
    return [accent, lighter];
}

/* the accent darkened until it reads as text on white (WCAG AA, 4.5:1) */
function accentOnLight(h, s, l) {
    const lin = (c) => { c /= 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
    const lum = (c) => 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2]);
    const toRgb = (hh, ss, ll) => {
        if (ss === 0) { const v = Math.round(ll * 255); return [v, v, v]; }
        const q = ll < 0.5 ? ll * (1 + ss) : ll + ss - ll * ss;
        const p = 2 * ll - q;
        const f = (t) => {
            if (t < 0) t += 1;
            if (t > 1) t -= 1;
            if (t < 1 / 6) return p + (q - p) * 6 * t;
            if (t < 1 / 2) return q;
            if (t < 2 / 3) return p + (q - p) * (2 / 3 - t) * 6;
            return p;
        };
        return [f(hh + 1 / 3), f(hh), f(hh - 1 / 3)].map((v) => Math.round(v * 255));
    };
    for (let L = Math.min(l, 0.6); L > 0.05; L -= 0.01) {
        const c = toRgb(h, s, L);
        if (1.05 / (lum(c) + 0.05) >= 4.5) return c;
    }
    return [17, 20, 27];
}

/* theme preference: core + extra vibe themes */
const VALID_THEMES = {
    system: 1, dark: 1, light: 1, dim: 1, oled: 1,
    nord: 1, catppuccin: 1, forest: 1, 'high-contrast': 1,
    paper: 1, brutalist: 1, aero: 1, retro: 1,
    synthwave: 1, terminal: 1, amber: 1, gameboy: 1,
};

function resolveThemeName(pref, media) {
    if (pref === 'system') return media && media.matches ? 'light' : 'dark';
    return VALID_THEMES[pref] ? pref : 'dark';
}

function applyThemePreference(pref) {
    const clean = typeof pref === 'string' && VALID_THEMES[pref.trim().toLowerCase()]
        ? pref.trim().toLowerCase()
        : 'dark';
    const media = window.matchMedia ? window.matchMedia('(prefers-color-scheme: light)') : null;
    applyThemePreference._pref = clean;
    const resolved = resolveThemeName(clean, media);
    document.documentElement.dataset.theme = resolved;
    document.documentElement.dataset.themePref = clean;
    try { localStorage.setItem('soulsync-theme', clean); } catch (_) { /* storage blocked */ }
    if (media && !applyThemePreference._listening) {
        applyThemePreference._listening = true;
        const onChange = () => {
            if (applyThemePreference._pref !== 'system') return;
            const next = resolveThemeName('system', media);
            document.documentElement.dataset.theme = next;
            window.dispatchEvent(new CustomEvent('soulsync:theme-changed', { detail: { pref: 'system', resolved: next } }));
        };
        if (typeof media.addEventListener === 'function') media.addEventListener('change', onChange);
        else if (typeof media.addListener === 'function') media.addListener(onChange);
    }
    window.dispatchEvent(new CustomEvent('soulsync:theme-changed', { detail: { pref: clean, resolved } }));
    return resolved;
}

function getThemePreference() {
    if (applyThemePreference._pref) return applyThemePreference._pref;
    const boot = window.SOULSYNC_BOOT_PROFILE && window.SOULSYNC_BOOT_PROFILE.theme;
    if (typeof boot === 'string' && VALID_THEMES[boot]) return boot;
    const attrPref = document.documentElement.dataset.themePref || document.documentElement.dataset.theme;
    if (typeof attrPref === 'string' && VALID_THEMES[attrPref]) return attrPref;
    try {
        const stored = localStorage.getItem('soulsync-theme');
        if (stored && VALID_THEMES[stored]) return stored;
    } catch (_) { /* storage blocked */ }
    return 'dark';
}

window.applyThemePreference = applyThemePreference;
window.getThemePreference = getThemePreference;
try { applyThemePreference(getThemePreference()); } catch (_) { /* ignore early init error */ }

/* text on a solid accent fill (the sidebar badges, #2822): black or white,
   whichever reads better. one of them always clears 4.5:1. web_server.py
   _on_accent_rgb is the same rule for the first paint */
function accentInk(r, g, b) {
    const lin = (c) => { c /= 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
    const lum = 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
    return 1.05 / (lum + 0.05) >= (lum + 0.05) / 0.05 ? [255, 255, 255] : [0, 0, 0];
}

function applyAccentColor(hex) {
    // Validate hex format — reject corrupt values
    if (typeof hex !== 'string' || !/^#[0-9a-fA-F]{6}$/.test(hex)) {
        hex = '#1db954'; // fallback to default
    }
    // Convert hex to RGB
    const r = parseInt(hex.slice(1, 3), 16);
    const g = parseInt(hex.slice(3, 5), 16);
    const b = parseInt(hex.slice(5, 7), 16);

    // Convert RGB to HSL
    const rn = r / 255, gn = g / 255, bn = b / 255;
    const max = Math.max(rn, gn, bn), min = Math.min(rn, gn, bn);
    const l = (max + min) / 2;
    let h = 0, s = 0;
    if (max !== min) {
        const d = max - min;
        s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
        if (max === rn) h = ((gn - bn) / d + (gn < bn ? 6 : 0)) / 6;
        else if (max === gn) h = ((bn - rn) / d + 2) / 6;
        else h = ((rn - gn) / d + 4) / 6;
    }

    // Compute light variant: +16% lightness
    const lightL = Math.min(l + 0.16, 0.95);
    // Compute neon variant: high lightness + boosted saturation
    const neonL = Math.min(l + 0.30, 0.95);
    const neonS = Math.min(s + 0.1, 1.0);

    function hslToRgb(h, s, l) {
        if (s === 0) { const v = Math.round(l * 255); return [v, v, v]; }
        const hue2rgb = (p, q, t) => {
            if (t < 0) t += 1; if (t > 1) t -= 1;
            if (t < 1 / 6) return p + (q - p) * 6 * t;
            if (t < 1 / 2) return q;
            if (t < 2 / 3) return p + (q - p) * (2 / 3 - t) * 6;
            return p;
        };
        const q = l < 0.5 ? l * (1 + s) : l + s - l * s;
        const p = 2 * l - q;
        return [Math.round(hue2rgb(p, q, h + 1 / 3) * 255),
        Math.round(hue2rgb(p, q, h) * 255),
        Math.round(hue2rgb(p, q, h - 1 / 3) * 255)];
    }

    const light = hslToRgb(h, s, lightL);
    const neon = hslToRgb(h, neonS, neonL);

    const root = document.documentElement.style;
    root.setProperty('--accent-rgb', `${r}, ${g}, ${b}`);
    root.setProperty('--accent-light-rgb', `${light[0]}, ${light[1]}, ${light[2]}`);
    root.setProperty('--accent-neon-rgb', `${neon[0]}, ${neon[1]}, ${neon[2]}`);
    const onLight = accentOnLight(h, s, l);
    root.setProperty('--accent-on-light-rgb', `${onLight[0]}, ${onLight[1]}, ${onLight[2]}`);
    root.setProperty('--on-accent-rgb', accentInk(r, g, b).join(', '));

    // Store for instant restore on next page load
    localStorage.setItem('soulsync-accent', hex);
}

function applyParticlesSetting(enabled) {
    const canvas = document.getElementById('page-particles-canvas');
    if (canvas) canvas.style.display = enabled ? '' : 'none';
    if (window.pageParticles) {
        if (enabled) {
            // React-owned pages render inside #webui-react-root (itself a .page)
            // and have no page node of their own — the shell's currentPage
            // covers both worlds.
            const activePage = document.querySelector('.page.active:not(#webui-react-root)');
            const activeId = activePage
                ? activePage.id.replace('-page', '')
                : (typeof currentPage !== 'undefined' ? currentPage : null);
            if (activeId) {
                window.pageParticles.setPage(activeId);
            }
        } else {
            window.pageParticles.stop();
        }
    }
    window._particlesEnabled = enabled;
    localStorage.setItem('soulsync-particles', String(enabled));
}

function applyWorkerOrbsSetting(enabled) {
    window._workerOrbsEnabled = enabled;
    localStorage.setItem('soulsync-worker-orbs', String(enabled));
    if (window.workerOrbs) {
        if (enabled) {
            // The dashboard is React-rendered (no .page.active node) — the
            // shell's currentPage is the truth for both worlds.
            if (typeof currentPage !== 'undefined' && currentPage === 'dashboard') {
                window.workerOrbs.setPage('dashboard');
            }
        } else {
            window.workerOrbs.setPage('_disabled');
        }
    }
    // the video and games orbs read the same flag and decide for themselves
    if (window.videoWorkerOrbs) window.videoWorkerOrbs.refresh();
    if (window.gamesWorkerOrbs) window.gamesWorkerOrbs.refresh();
}

// (initAccentColorListeners lived here. The Appearance tab is React now and
// calls applyAccentColor and the four appliers itself: appearance-tab.tsx)

function applyReduceEffects(enabled) {
    if (enabled) {
        document.body.classList.add('reduce-effects');
    } else {
        document.body.classList.remove('reduce-effects');
    }
    window._reduceEffectsActive = enabled;
    localStorage.setItem('soulsync-reduce-effects', enabled ? '1' : '0');

    // Reduce Visual Effects is a full performance switch: also halt the canvas
    // animation loops (particles + worker orbs), not just CSS effects.
    const pcanvas = document.getElementById('page-particles-canvas');
    if (enabled) {
        if (window.pageParticles) window.pageParticles.stop();
        if (pcanvas) pcanvas.style.display = 'none';
        if (window.workerOrbs) window.workerOrbs.setPage('_disabled');
    } else {
        // Restore only what the user's own toggles still allow.
        const activePage = document.querySelector('.page.active:not(#webui-react-root)');
        const activeId = activePage
            ? activePage.id.replace('-page', '')
            : (typeof currentPage !== 'undefined' ? currentPage : null);
        if (window._particlesEnabled !== false) {
            if (pcanvas) pcanvas.style.display = '';
            if (window.pageParticles && activeId) window.pageParticles.setPage(activeId);
        }
        if (window._workerOrbsEnabled !== false && window.workerOrbs && activeId) {
            window.workerOrbs.setPage(activeId);
        }
    }
}

// Max Performance overrides Worker Orbs / Particles / Reduce Effects, so while it's
// on we lock those checkboxes (greyed + visually off) and restore them when it's
// off. We never fire their change handlers, so the user's real saved prefs
// (window._workerOrbsEnabled / _particlesEnabled / the reduce-effects localStorage)
// stay intact — saving reads those, not these forced-off boxes.
function _syncMaxPerfDependentToggles(maxPerfOn) {
    const ids = ['worker-orbs-enabled', 'particles-enabled', 'reduce-effects-enabled'];
    ids.forEach(id => {
        const cb = document.getElementById(id);
        if (!cb) return;
        const group = cb.closest('.form-group');
        if (maxPerfOn) {
            cb.disabled = true;
            cb.checked = false;
            if (group) group.classList.add('setting-overridden');
        } else {
            cb.disabled = false;
            if (group) group.classList.remove('setting-overridden');
            // Restore each box to the user's real per-device preference.
            if (id === 'worker-orbs-enabled') cb.checked = window._workerOrbsEnabled !== false;
            else if (id === 'particles-enabled') cb.checked = window._particlesEnabled === true;
            else if (id === 'reduce-effects-enabled') cb.checked = localStorage.getItem('soulsync-reduce-effects') === '1';
        }
    });
}

// Max Performance — the nuclear low-power switch for software-rendered / no-GPU
// setups (e.g. Docker). Superset of Reduce Visual Effects: body.max-performance CSS
// kills the expensive GPU properties AND all animation/transitions, while here we
// halt every JS canvas loop (particles + worker orbs; cursor-glow + API sparks gate
// on window._maxPerfActive themselves).
function applyMaxPerformance(enabled) {
    if (enabled) {
        document.body.classList.add('max-performance');
    } else {
        document.body.classList.remove('max-performance');
    }
    window._maxPerfActive = enabled;
    localStorage.setItem('soulsync-max-performance', enabled ? '1' : '0');

    const pcanvas = document.getElementById('page-particles-canvas');
    if (enabled) {
        if (window.pageParticles) window.pageParticles.stop();
        if (pcanvas) pcanvas.style.display = 'none';
        if (window.workerOrbs) window.workerOrbs.setPage('_disabled');
    } else {
        // Restore whatever the user's own toggles (and reduce-effects) still allow.
        const reduce = window._reduceEffectsActive === true;
        const activePage = document.querySelector('.page.active:not(#webui-react-root)');
        const activeId = activePage
            ? activePage.id.replace('-page', '')
            : (typeof currentPage !== 'undefined' ? currentPage : null);
        if (!reduce && window._particlesEnabled !== false) {
            if (pcanvas) pcanvas.style.display = '';
            if (window.pageParticles && activeId) window.pageParticles.setPage(activeId);
        }
        if (window._workerOrbsEnabled !== false && window.workerOrbs && activeId) {
            window.workerOrbs.setPage(activeId);
        }
    }
    if (window.videoWorkerOrbs) window.videoWorkerOrbs.refresh();
    if (window.gamesWorkerOrbs) window.gamesWorkerOrbs.refresh();
    _syncMaxPerfDependentToggles(enabled);
}

// Bootstrap accent and reduce-effects from localStorage instantly (prevents flash)
(function () {


    // Auto performance mode on likely-weak hardware. Only acts when this device has
    // NO stored preference yet (null) — so it runs at most once and never overrides
    // a choice the user (or a prior auto-run) made. Device-scoped via localStorage on
    // purpose: a weak laptop shouldn't flip the server setting for the user's other
    // machines. Mobile already disables these effects elsewhere, so skip it here.
    if (localStorage.getItem('soulsync-reduce-effects') === null) {
        const ua = navigator.userAgent || '';
        const isMobile = window.innerWidth <= 768 || /Mobi|Android|iPhone|iPad|iPod/i.test(ua);
        const cores = navigator.hardwareConcurrency || 0;   // widely supported
        const mem = navigator.deviceMemory || 0;            // Chromium only; 0 elsewhere
        // Conservative — avoid flagging capable machines: <=2 cores, or <=2GB, or a
        // low-mid box that's low on BOTH (<=4 cores AND <=4GB). A 4-core/8GB laptop
        // (mem>4) is NOT flagged; Firefox/Safari (mem unknown) only trip on <=2 cores.
        const weak = !isMobile && (
            (cores > 0 && cores <= 2) ||
            (mem > 0 && mem <= 2) ||
            (cores > 0 && cores <= 4 && mem > 0 && mem <= 4)
        );
        if (weak) {
            localStorage.setItem('soulsync-reduce-effects', '1');
            window._autoPerfModeApplied = true;   // show the explainer toast once the UI is up
        }
    }

    if (window._autoPerfModeApplied) {
        // Toast lives in downloads.js (loaded separately) — retry until it's defined.
        const fireToast = (tries) => {
            if (typeof showToast === 'function') {
                showToast('Performance mode is on — this looks like a lower-power device. ' +
                          'Turn effects back on in Settings → Appearance.', 'info');
            } else if (tries < 40) {
                setTimeout(() => fireToast(tries + 1), 250);
            }
        };
        whenPageReady(() => fireToast(0));
    }

    const reduceEffectsSaved = localStorage.getItem('soulsync-reduce-effects');
    if (reduceEffectsSaved === '1') {
        document.body.classList.add('reduce-effects');
        window._reduceEffectsActive = true;
    } else if (reduceEffectsSaved === '0') {
        document.body.classList.remove('reduce-effects');
        window._reduceEffectsActive = false;
    } else if (window._reduceEffectsActive) {
        document.body.classList.add('reduce-effects');
    }
    // Max Performance — device-scoped (localStorage wins over the server default,
    // same as reduce-effects). The window flag is seeded server-side in index.html
    // for a flash-free first paint; localStorage reconciles it here.
    const maxPerfSaved = localStorage.getItem('soulsync-max-performance');
    if (maxPerfSaved === '1') {
        document.body.classList.add('max-performance');
        window._maxPerfActive = true;
    } else if (maxPerfSaved === '0') {
        document.body.classList.remove('max-performance');
        window._maxPerfActive = false;
    } else if (window._maxPerfActive) {
        document.body.classList.add('max-performance');
    }
    const saved = localStorage.getItem('soulsync-accent');
    if (saved) applyAccentColor(saved);
    // Bootstrap particles setting from localStorage — OFF by default (continuous
    // full-page canvas = real GPU cost); only on when the user explicitly enabled it.
    const particlesSaved = localStorage.getItem('soulsync-particles');
    if (particlesSaved === 'true') {
        window._particlesEnabled = true;
    } else if (particlesSaved === 'false') {
        window._particlesEnabled = false;
    } else if (typeof window._particlesEnabled !== 'boolean') {
        window._particlesEnabled = false;
    }
    if (!window._particlesEnabled) {
        const canvas = document.getElementById('page-particles-canvas');
        if (canvas) canvas.style.display = 'none';
    }
    // Bootstrap worker orbs setting from localStorage
    const workerOrbsSaved = localStorage.getItem('soulsync-worker-orbs');
    if (workerOrbsSaved === 'false') {
        window._workerOrbsEnabled = false;
    } else if (workerOrbsSaved === 'true') {
        window._workerOrbsEnabled = true;
    } else if (typeof window._workerOrbsEnabled !== 'boolean') {
        window._workerOrbsEnabled = true;
    }
})();

async function bootstrapServerAppearanceSettings() {
    try {
        const response = await fetch('/api/settings', { credentials: 'same-origin' });
        const settings = await response.json();
        if (!response.ok || !settings || typeof settings !== 'object' || settings.error) return;

        const appearance = settings.ui_appearance || {};
        const preset = appearance.accent_preset || '#1db954';
        const custom = appearance.accent_color || '#1db954';
        const accent = preset === 'custom' ? custom : preset;
        applyAccentColor(accent);

        if (Object.prototype.hasOwnProperty.call(appearance, 'particles_enabled')) {
            applyParticlesSetting(appearance.particles_enabled !== false);
        }
        if (Object.prototype.hasOwnProperty.call(appearance, 'worker_orbs_enabled')) {
            applyWorkerOrbsSetting(appearance.worker_orbs_enabled !== false);
        }
        if (localStorage.getItem('soulsync-reduce-effects') === null) {
            applyReduceEffects(appearance.reduce_effects === true);
        }
    } catch (error) {
        console.warn('Could not bootstrap appearance settings:', error);
    }
}

// runs from setCurrentProfile, admins only. /api/settings is admin-only, so a
// member's boot fetch was a guaranteed 403, and those 4xx bursts get members
// banned by crowdsec / fail2ban (#1763). members lose nothing: the page
// template already injects the same appearance values.
let _serverAppearanceBootstrapped = false;
function bootstrapServerAppearanceForAdmin(profile) {
    if (_serverAppearanceBootstrapped || !profile) return;
    if (!(profile.is_admin || profile.id === 1)) return;
    _serverAppearanceBootstrapped = true;
    bootstrapServerAppearanceSettings();
}

// ── Password-manager autofill suppression ──────────────────────────────
// Bitwarden / 1Password / LastPass etc. attach an inline autofill overlay to
// every <input>/<select>/<textarea> and REBUILD it on every DOM mutation. This
// app mutates the DOM continuously (live service status, download/automation
// progress bars, the per-second "next run" countdown, innerHTML hub rebuilds),
// so the managers' whole-document MutationObserver storms the main thread. A
// captured DevTools trace (2026-06-29) showed Bitwarden's
// bootstrap-autofill-overlay.js (setupOverlayOnField / setupOverlayListeners)
// using ~6× the CPU of the entire SoulSync app — almost the whole freeze.
//
// None of these fields are credentials (they're search boxes, filters, config),
// so we mark them ignored and the managers skip them: once a field carries the
// ignore hint, the overlay is never (re)attached, so the mutation→re-setup storm
// stops. Real sign-in fields (password type + the auth overlays) are left alone
// so the user can still autofill the login / PIN screen. Purely additive data-*
// attributes — no functional effect on the app, and a no-op for any manager that
// doesn't honour them.
(function suppressPasswordManagerAutofill() {
    const SKIP_CONTAINERS = ['#login-overlay', '#launch-pin-overlay', '#profile-pin-dialog'];
    const isCredentialField = (el) => {
        if (el.type === 'password') return true;
        return SKIP_CONTAINERS.some(sel => typeof el.closest === 'function' && el.closest(sel));
    };
    const IGNORE_ATTRS = ['data-bwignore', 'data-1p-ignore', 'data-lpignore', 'data-form-type'];
    const tag = (el) => {
        if (el.dataset.pmTagged) return;            // tagged once — never touch again
        if (isCredentialField(el)) return;          // leave real login fields for the manager
        el.dataset.pmTagged = '1';
        el.setAttribute('data-bwignore', 'true');   // Bitwarden
        el.setAttribute('data-1p-ignore', '');      // 1Password
        el.setAttribute('data-lpignore', 'true');   // LastPass
        el.setAttribute('data-form-type', 'other'); // Dashlane
        if (!el.hasAttribute('autocomplete')) el.setAttribute('autocomplete', 'off');
    };
    const sweep = () => {
        document.querySelectorAll(
            'input:not([data-pm-tagged]),textarea:not([data-pm-tagged]),select:not([data-pm-tagged])'
        ).forEach(tag);
    };

    // Debounce: a burst of DOM mutations triggers at most one sweep per idle slot.
    // The `:not([data-pm-tagged])` selector makes the steady-state sweep a no-op
    // (it only ever processes freshly-added inputs), and our own attribute writes
    // don't re-arm the observer (it watches childList, not attributes).
    let pending = false, observer = null, disabled = false;
    const scheduleSweep = () => {
        if (disabled || pending) return;
        pending = true;
        const run = () => { pending = false; if (!disabled) sweep(); };
        if (typeof requestIdleCallback === 'function') requestIdleCallback(run, { timeout: 400 });
        else setTimeout(run, 300);
    };

    const startObserving = () => {
        if (observer) return;
        observer = new MutationObserver(scheduleSweep);
        observer.observe(document.body, { childList: true, subtree: true });
    };
    const start = () => { sweep(); startObserving(); };
    whenPageReady(start);

    // Benchmark hook (not used by the app): toggle the suppression at runtime so a
    // before/after can be measured without rebuilding. disable() strips the ignore
    // hints + stops the observer, so password managers re-attach their autofill
    // overlay — i.e. the pre-fix "before" behaviour. enable() re-tags + resumes.
    window.__pmSuppress = {
        disable() {
            disabled = true;
            if (observer) { observer.disconnect(); observer = null; }
            document.querySelectorAll('[data-pm-tagged]').forEach((el) => {
                IGNORE_ATTRS.forEach((a) => el.removeAttribute(a));
                delete el.dataset.pmTagged;
            });
        },
        enable() {
            disabled = false;
            sweep();
            startObserving();
        },
        get isActive() { return !disabled; },
    };
})();

// ── Profile System ─────────────────────────────────────────────
let currentProfile = null;
let profileLoginMode = false;
const PROFILE_CONTEXT_CHANGED_EVENT = 'ss:webui-profile-context-changed';

function notifyProfileContextChanged() {
    window.dispatchEvent(new CustomEvent(PROFILE_CONTEXT_CHANGED_EVENT));
}

// an admin changed what this profile may do (src/shell/my-permissions.ts):
// the sidebar follows without a reload (Requests for a new moderator, and
// the body classes the download buttons hide on)
window.addEventListener('ss:perms-changed', () => {
    if (!currentProfile) return;
    window.SoulSyncProfileNav?.apply(currentProfile);
    window.SoulSyncFeatures?.apply();
});

function setCurrentProfile(profile) {
    currentProfile = profile;
    // Script-scoped let — unreachable from React modules, so the name is
    // mirrored (the window._socketConnected pattern). The dashboard's
    // hello strip greets by it.
    window._currentProfileName = (profile && profile.name) || '';
    window.SoulSyncProfileGate?.setProfile(profile);
    bootstrapServerAppearanceForAdmin(profile);
    updateProfileIndicator();
    notifyProfileContextChanged();
}

// the path the browser opened, read before react's "/" redirect rewrites it
const PF_BOOT_PATH = (window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname);

// a not_allowed refusal is news when the page thought it was allowed: an
// admin just took it away, so the map refreshes and the member is told. when
// the server's map already says no, the call just shouldn't have been made
// and nobody needs a toast about it (#2472)
function refusalIsNews(body, map) {
    if (!map || !map.live || map.isAdmin || !body || !body.permission) return true;
    return !(map.effective && map.effective[body.permission] === false);
}

// with 2+ profiles every data api answers 401 profile_required to a browser
// that hasn't picked one. a page that's already open gets that when its
// profile is deleted: reload once so the picker shows. once a minute at
// most, so a server that keeps saying no can't spin us.
(function reloadWhenProfileIsGone() {
    const inner = window.fetch;
    if (typeof inner !== 'function') return;
    let reloading = false;
    let restrictedToastAt = 0;
    window.fetch = function (...args) {
        return inner.apply(this, args).then((res) => {
            // kids limits: the server says no to restricted titles with a
            // 403 restricted. one quiet toast every few seconds, not one per call
            if (res && res.status === 403) {
                res.clone().json().then((body) => {
                    // a permission the page thought they had (an admin just
                    // changed it): the server's own words, and the map
                    // refreshes so the control goes away
                    if (body && body.error === 'not_allowed') {
                        const perms = window.SoulSyncPerms;
                        const tell = (map) => {
                            // the server's map already said no: a call the page
                            // shouldn't have made (a member with music off still
                            // gets the sidebar's music polls at boot), not a
                            // change to tell anyone about (#2472)
                            if (!refusalIsNews(body, map)) return;
                            if (Date.now() - restrictedToastAt < 4000) return;
                            restrictedToastAt = Date.now();
                            if (perms) perms.load({ force: true });
                            if (typeof showToast === 'function') {
                                // said once, never kept in the panel (#2191)
                                showToast(body.message || "That isn't part of your profile. Ask an admin if you'd like it.", 'info',
                                    null, { history: false });
                            }
                        };
                        // at boot the map is the profile columns' guess: wait
                        // for the server's own before deciding
                        const map = perms ? perms.get() : null;
                        if (perms && !(map && map.live)) perms.load().then(tell, () => tell(null));
                        else tell(map);
                        return;
                    }
                    if (!body || body.restricted !== true) return;
                    if (Date.now() - restrictedToastAt < 4000) return;
                    restrictedToastAt = Date.now();
                    if (typeof showToast === 'function') showToast('Not available on this profile', 'info', null, { history: false });
                }).catch(() => { /* not json, not ours */ });
            }
            if (res && res.status === 401 && currentProfile && !reloading) {
                res.clone().json().then((body) => {
                    if (!body || !body.profile_required || reloading) return;
                    let last = 0;
                    try { last = Number(sessionStorage.getItem('ss_profile_required_reload')) || 0; } catch (e) { /* ignore */ }
                    if (Date.now() - last < 60000) return;
                    try { sessionStorage.setItem('ss_profile_required_reload', String(Date.now())); } catch (e) { /* ignore */ }
                    reloading = true;
                    window.location.reload();
                }).catch(() => { /* not json, not ours */ });
            }
            return res;
        });
    };
})();

// Temporary compatibility shim until existing profile rows are migrated to
// the current page ids.
const LEGACY_PROFILE_PAGE_ALIASES = {
    downloads: 'search',
    artists: 'search',
    // Library v2 became the Library; anything still naming the old route id
    // resolves to the same permission rather than to an unknown page.
    'library-v2': 'library',
};

function normalizeProfilePageId(pageId) {
    return LEGACY_PROFILE_PAGE_ALIASES[pageId] || pageId;
}

function normalizeProfilePageList(pageIds) {
    if (!Array.isArray(pageIds)) return pageIds;
    return pageIds.map(normalizeProfilePageId);
}

// where the profile lands, for every path in: the bare address, the react
// router's root and guards, and the denied page bounce. always a page they
// can open, so a bounce never loops. their own home wins on either side
// when they can open it; else the music side's landing when any music
// landing page opens for them; else the video side's; else help. a video
// answer is a video page id (video-discover), opened by the video side.
function getProfileHomePage() {
    if (!currentProfile) return 'dashboard';
    const home = currentProfile.home_page ? normalizeProfilePageId(currentProfile.home_page) : '';
    if (home.startsWith('video-') && profileVideoLandingPage() === home) return home;
    const nav = window.SoulSyncProfileNav;
    return profileMusicHomePage() || profileVideoLandingPage()
        // music and video off for the server (#3051): games is what's left
        || (nav && nav.audioMenuGone() && isPageAllowed('games') ? 'games' : 'help');
}

// the music side's landing: their music home when they can open it, else
// discover, else the first music page they have and haven't hidden (#2154).
// '' when the music side has no landing page for them
function profileMusicHomePage() {
    if (!currentProfile) return 'dashboard';
    if (profileAllowedSides() === 'video') return '';
    const home = currentProfile.home_page ? normalizeProfilePageId(currentProfile.home_page) : '';
    const nav = window.SoulSyncProfileNav;
    if (nav.audioMenuGone()) return '';
    return nav.landingPage({
        home: home && !home.startsWith('video-') ? home : '',
        isAdmin: !!currentProfile.is_admin,
        adminPage: 'dashboard',
        order: nav.MUSIC_LANDING,
        allowed: isPageAllowed,
        hidden: nav.featureHiddenPages(),
        fallback: '',
    });
}

// the video side's landing, by the video side's own page rule: their video
// home when they can open it, else video discover first for a member, the
// video dashboard for an admin. '' when the video side is off for them
function profileVideoLandingPage() {
    if (!currentProfile || profileAllowedSides() === 'music') return '';
    const home = currentProfile.home_page ? String(currentProfile.home_page) : '';
    const nav = window.SoulSyncProfileNav;
    const video = window.SoulSyncVideo;
    const allowed = video && typeof video.pageAllowed === 'function' ? video.pageAllowed : isPageAllowed;
    return nav.landingPage({
        home: home.startsWith('video-') ? home : '',
        isAdmin: !!currentProfile.is_admin || currentProfile.id === 1,
        adminPage: 'video-dashboard',
        order: nav.VIDEO_LANDING,
        allowed,
        hidden: nav.featureHiddenPages(),
        fallback: '',
    });
}

// open the landing page on its own side: a video page goes to the video
// side, a music page through navigateToPage
function openProfileHomePage(home, options = {}) {
    if (String(home).startsWith('video-')) {
        const video = window.SoulSyncVideo;
        if (video && typeof video.openPage === 'function') {
            video.openPage(home, options.replace === true ? 'replace' : undefined);
        }
        return;
    }
    navigateToPage(home, options);
}

function isPageAllowed(pageId) {
    if (!currentProfile) return true;
    if (currentProfile.id === 1) return true;
    const normalizedPageId = normalizeProfilePageId(pageId);
    if (normalizedPageId === 'help' || normalizedPageId === 'issues') return true;
    // friends and shared playlists: profile-nav.js holds the rule
    if (/^(video-|games-)?social$/.test(normalizedPageId)) {
        const nav = window.SoulSyncProfileNav;
        return !nav || !nav.navButtonVisible || nav.navButtonVisible(currentProfile, 'social', false);
    }
    // the player app gates each section by its own media access
    if (normalizedPageId === 'player') return true;
    // the games section is its own side, like the player: it is not one
    // of the music/video pages an allowed_pages list names, and it gates
    // itself (the finish-setup screen, its own API rules). Refusing it
    // here would bounce the router home AFTER the side switcher has
    // already flipped the chrome to games, leaving the shell showing
    // one side and the page on another.
    if (normalizedPageId === 'games') return true;
    // requests: admins answer them, profiles without download rights make them
    // (and moderators answer them, #2166: profile-nav.js holds the rule)
    if (normalizedPageId === 'requests') {
        const nav = window.SoulSyncProfileNav;
        return nav && nav.requestsVisible ? nav.requestsVisible(currentProfile, 'music')
            : (!!currentProfile.is_admin || !canDownload());
    }
    if (normalizedPageId === 'settings') return currentProfile.is_admin;
    if (normalizedPageId === 'artist-detail') {
        const ap = normalizeProfilePageList(currentProfile.allowed_pages);
        if (!ap) return true;
        return ap.includes('library') || ap.includes('search');
    }
    // the music release calendar reads the library's catalogue and opens its
    // pages, so it goes with the library
    if (normalizedPageId === 'releases') return isPageAllowed('library');
    // the charts page goes with discover (its shelf lives there)
    if (normalizedPageId === 'charts') return isPageAllowed('discover');
    // shows near you go with discover too (concerts are discovery)
    if (normalizedPageId === 'shows') return isPageAllowed('discover');
    // music news goes with discover too (its shelf and the inbox live there)
    if (normalizedPageId === 'news') return isPageAllowed('discover');
    if (normalizedPageId === 'label-detail') {
        const ap = normalizeProfilePageList(currentProfile.allowed_pages);
        if (!ap) return true;
        return ap.includes('search') || ap.includes('watchlist') || ap.includes('library');
    }
    const ap = normalizeProfilePageList(currentProfile.allowed_pages);
    if (!ap) return true; // null = all pages
    if (ap.includes(normalizedPageId)) return true;
    return false;
}

function canDownload() {
    if (!currentProfile) return true;
    if (currentProfile.id === 1) return true;
    // the server's permission map once it's in for this profile, so an
    // admin's change reaches an open page (src/shell/my-permissions.ts).
    // the profile's own column until then
    const perms = window.SoulSyncPerms;
    if (perms && perms.live() && perms.get().profileId === currentProfile.id) {
        return perms.mode('music') === 'download';
    }
    return currentProfile.can_download !== false && currentProfile.can_download !== 0;
}

function getCurrentProfileContext() {
    if (!currentProfile) return null;
    return {
        profileId: currentProfile.id,
        isAdmin: !!currentProfile.is_admin,
        // who's signed in, for the My Account header
        name: currentProfile.name || '',
        avatarColor: currentProfile.avatar_color || '',
        avatarUrl: currentProfile.avatar_url || '',
    };
}

function activatePage(pageId, options = {}) {
    const forceReload = options.forceReload === true;
    const pageElement = document.getElementById(`${pageId}-page`);
    const isPageVisible = pageElement ? pageElement.classList.contains('active') : false;

    if (!forceReload && pageId === currentPage && isPageVisible) return;

    showLegacyPage(pageId);
    setActivePageChrome(pageId);
    loadPageData(pageId);
}

function renderProfileAvatar(el, profile) {
    // Renders avatar as image (if avatar_url set) or colored initial fallback
    // Preserves existing classes, ensures 'profile-avatar' is present
    if (!el.classList.contains('profile-avatar') && !el.classList.contains('profile-indicator-avatar') && !el.classList.contains('pf-avatar')) {
        el.className = 'profile-avatar';
    }
    const initial = String(profile.name || '?').charAt(0).toUpperCase();
    el.style.background = profile.avatar_color || '#6366f1';
    el.textContent = '';
    if (profile.avatar_url) {
        const img = document.createElement('img');
        img.src = profile.avatar_url;
        img.alt = '';
        img.className = 'profile-avatar-img';
        img.onerror = () => {
            img.remove();
            el.textContent = initial;
        };
        el.appendChild(img);
    } else {
        el.textContent = initial;
    }
}

async function initProfileSystem() {
    try {
        // Check if a session already has a profile selected
        const currentRes = await fetch('/api/profiles/current');
        const currentData = await currentRes.json();
        profileLoginMode = !!currentData.login_mode;
        // Login mode: show the sign-in screen and defer everything else until
        // the user authenticates.
        if (currentData.login_required) {
            showLoginScreen();
            return false;
        }
        if (currentData.success && currentData.profile) {
            setCurrentProfile(currentData.profile);

            // Login mode → reveal the Sign out button in the profile bar.
            if (currentData.login_mode) {
                const lb = document.getElementById('logout-btn');
                if (lb) lb.style.display = '';
            }

            // Check if launch PIN is required
            if (currentData.launch_pin_required) {
                showLaunchPinScreen();
                return false; // Defer app init until PIN verified
            }

            return true; // Profile already selected, skip picker
        }

        // Fetch all profiles
        const res = await fetch('/api/profiles');
        const data = await res.json();
        const profiles = data.profiles || [];

        if (profiles.length === 0) {
            // No profiles yet — auto-select admin profile 1
            await selectProfile(1);
            return true;
        }

        if (profiles.length === 1) {
            // Only one profile — always auto-select (PIN only matters with multiple profiles)
            await selectProfile(profiles[0].id);

            // Re-check for launch PIN after auto-select
            const recheck = await fetch('/api/profiles/current');
            const recheckData = await recheck.json();
            if (recheckData.launch_pin_required) {
                showLaunchPinScreen();
                return false;
            }

            return true;
        }

        // "always open as me on this device": straight in, or straight to
        // their pin. the picker is still one tap away in the quick switch.
        const openAsId = pfOpenAsProfileId();
        if (openAsId !== null) {
            const openAs = profiles.find(p => Number(p.id) === openAsId);
            if (!openAs) {
                pfSetOpenAsProfile(null);
            } else if (openAs.has_pin) {
                showProfilePicker(profiles);
                showPinDialog(openAs, 'pin');
                return false;
            } else if (await selectProfile(openAs.id)) {
                const recheck = await fetch('/api/profiles/current');
                const recheckData = await recheck.json();
                if (recheckData.launch_pin_required) {
                    showLaunchPinScreen();
                    return false;
                }
                return true;
            }
        }

        // Multiple profiles or PIN required — show picker
        showProfilePicker(profiles);
        return false; // App init deferred until profile selected
    } catch (e) {
        console.error('Profile init error:', e);
        return true; // Fall through to normal init
    }
}

// ── Login Screen (username/password mode) ──────────────────────────────

function showLoginScreen() {
    const overlay = document.getElementById('login-overlay');
    if (!overlay) return;
    // Hide the entire app while locked, so removing the overlay (Safari "Hide
    // Distracting Items", devtools) reveals nothing — not even the empty chrome.
    // initApp() reveals it again on a successful sign-in (#852).
    document.body.classList.add('app-locked');
    overlay.style.display = 'flex';
    const u = document.getElementById('login-username');
    if (u) setTimeout(() => u.focus(), 50);
}

async function submitLogin() {
    const username = (document.getElementById('login-username')?.value || '').trim();
    const password = document.getElementById('login-password')?.value || '';
    const errEl = document.getElementById('login-error');
    const btn = document.getElementById('login-submit');
    const showErr = (msg) => { if (errEl) { errEl.textContent = msg; errEl.style.display = 'block'; } };
    if (errEl) errEl.style.display = 'none';
    if (!username || !password) { showErr('Enter your username and password'); return; }
    if (btn) { btn.disabled = true; btn.textContent = 'Signing in...'; }
    try {
        const res = await fetch('/api/auth/login', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username, password }),
        });
        const data = await res.json();
        if (data.success) {
            window.location.reload();   // authenticated → reload into the app
        } else {
            showErr(res.status === 429 ? 'Too many attempts — wait a moment.' : (data.error || 'Sign in failed'));
            if (btn) { btn.disabled = false; btn.textContent = 'Sign in'; }
        }
    } catch (e) {
        showErr('Connection error');
        if (btn) { btn.disabled = false; btn.textContent = 'Sign in'; }
    }
}

// something removed with its Undo still showing is sent before the profile
// changes: the server takes it off the list of whoever is signed in by then
async function pfFinishRemovals() {
    try { if (window.finishRemovals) await window.finishRemovals(); } catch (e) { /* the toast said so */ }
}

async function soulsyncLogout() {
    let next = null;
    // the pages' last answers (src/app/kept-answers.ts)
    try { indexedDB.deleteDatabase('soulsync-kept'); } catch (e) { /* none kept */ }
    await pfFinishRemovals();
    try {
        const res = await fetch('/api/auth/logout', { method: 'POST' });
        const data = await res.json().catch(() => ({}));
        // signing out at the auth proxy or the oidc provider too, so it
        // doesn't sign this browser straight back in
        if (data && typeof data.logout_url === 'string' && /^(https?:\/\/|\/(?!\/))/i.test(data.logout_url)) {
            next = data.logout_url;
        }
    } catch (e) { /* reload anyway */ }
    if (next) window.location.assign(next);
    else window.location.reload();
}

function showLoginRecovery() {
    const entry = document.getElementById('login-entry');
    const rec = document.getElementById('login-recovery');
    if (entry) entry.style.display = 'none';
    if (rec) rec.style.display = 'block';
    const u = document.getElementById('recovery-username');
    const lu = document.getElementById('login-username');
    if (u && lu && lu.value) u.value = lu.value;
    const errEl = document.getElementById('recovery-error');
    if (errEl) errEl.style.display = 'none';
}

function showLoginEntry() {
    const entry = document.getElementById('login-entry');
    const rec = document.getElementById('login-recovery');
    if (rec) rec.style.display = 'none';
    if (entry) entry.style.display = 'block';
}

async function fetchRecoveryQuestion() {
    const username = (document.getElementById('recovery-username')?.value || '').trim();
    const errEl = document.getElementById('recovery-error');
    const section = document.getElementById('recovery-answer-section');
    const qText = document.getElementById('recovery-question-text');
    const showErr = (m) => { if (errEl) { errEl.textContent = m; errEl.style.display = 'block'; } };
    if (errEl) errEl.style.display = 'none';
    if (!username) { showErr('Enter your username'); return; }
    try {
        const res = await fetch('/api/auth/recovery-question?username=' + encodeURIComponent(username));
        const data = await res.json();
        if (data.success && data.question) {
            if (qText) qText.textContent = data.question;
            if (section) section.style.display = 'block';
        } else {
            showErr('No recovery question is set for that account.');
        }
    } catch (e) { showErr('Connection error'); }
}

async function submitRecoveryReset() {
    const username = (document.getElementById('recovery-username')?.value || '').trim();
    const answer = document.getElementById('recovery-answer')?.value || '';
    const newPassword = document.getElementById('recovery-new-password')?.value || '';
    const confirmPassword = document.getElementById('recovery-new-password-confirm')?.value || '';
    const errEl = document.getElementById('recovery-error');
    const showErr = (m) => { if (errEl) { errEl.textContent = m; errEl.style.display = 'block'; } };
    if (errEl) errEl.style.display = 'none';
    if (!answer || !newPassword) { showErr('Enter your answer and a new password'); return; }
    if (newPassword.length < 6) { showErr('New password must be at least 6 characters'); return; }
    if (newPassword !== confirmPassword) { showErr('Passwords do not match'); return; }
    try {
        const res = await fetch('/api/auth/recovery-reset', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username, answer, new_password: newPassword }),
        });
        const data = await res.json();
        if (data.success) { window.location.reload(); }
        else { showErr(res.status === 429 ? 'Too many attempts — wait a moment.' : (data.error || 'Reset failed')); }
    } catch (e) { showErr('Connection error'); }
}

// ── Launch PIN Lock Screen ─────────────────────────────────────────────

function showLaunchPinScreen() {
    const overlay = document.getElementById('launch-pin-overlay');
    if (!overlay) return;
    // Hide the whole app while locked — bypassing the overlay reveals nothing (#852).
    document.body.classList.add('app-locked');
    overlay.style.display = 'flex';

    const input = document.getElementById('launch-pin-input');
    const submit = document.getElementById('launch-pin-submit');
    const error = document.getElementById('launch-pin-error');

    input.value = '';
    error.style.display = 'none';
    setTimeout(() => input.focus(), 100);

    const doSubmit = async () => {
        const pin = input.value.trim();
        if (!pin) return;

        submit.disabled = true;
        submit.textContent = 'Verifying...';

        try {
            const res = await fetch('/api/profiles/verify-launch-pin', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ pin })
            });
            const data = await res.json();

            if (data.success) {
                // signed out elsewhere meanwhile: the page picks a profile again
                if (data.profile_required) { window.location.reload(); return; }
                // Server session flag set by verify endpoint — consumed on next /api/profiles/current call
                overlay.style.display = 'none';
                initApp(); // Now safe to load the full app
            } else {
                error.textContent = data.error || 'Invalid PIN';
                error.style.display = 'block';
                input.value = '';
                input.focus();
                // Shake animation
                overlay.querySelector('.launch-pin-container').classList.add('shake');
                setTimeout(() => overlay.querySelector('.launch-pin-container').classList.remove('shake'), 500);
            }
        } catch (e) {
            error.textContent = 'Connection error';
            error.style.display = 'block';
        }

        submit.disabled = false;
        submit.textContent = 'Unlock';
    };

    // Remove old listeners to prevent stacking
    const newSubmit = submit.cloneNode(true);
    submit.parentNode.replaceChild(newSubmit, submit);
    newSubmit.addEventListener('click', doSubmit);

    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') doSubmit();
    });
}

// the Security & Access helpers (the PIN, the admin password, the recovery
// question): the System tab is React (system-security.tsx)

// ── Forgot PIN Recovery ────────────────────────────────────────────────

function showForgotPinView() {
    document.getElementById('launch-pin-entry').style.display = 'none';
    document.getElementById('launch-pin-recovery').style.display = 'block';
    document.getElementById('launch-recovery-input').value = '';
    document.getElementById('launch-recovery-error').style.display = 'none';
    setTimeout(() => document.getElementById('launch-recovery-input').focus(), 100);
}

function showPinEntryView() {
    document.getElementById('launch-pin-recovery').style.display = 'none';
    document.getElementById('launch-pin-entry').style.display = 'block';
    setTimeout(() => document.getElementById('launch-pin-input').focus(), 100);
}

async function submitRecoveryCredential() {
    const input = document.getElementById('launch-recovery-input');
    const error = document.getElementById('launch-recovery-error');
    const btn = document.getElementById('launch-recovery-submit');
    const credential = input.value.trim();

    if (!credential) return;

    btn.disabled = true;
    btn.textContent = 'Verifying...';
    error.style.display = 'none';

    try {
        const res = await fetch('/api/profiles/reset-pin-via-credential', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ credential })
        });
        const data = await res.json();

        if (data.success) {
            document.getElementById('launch-pin-overlay').style.display = 'none';
            initApp();
            setTimeout(() => showToast('PIN cleared. You can set a new one in Settings → Advanced.', 'success'), 1000);
        } else {
            error.textContent = data.error || 'Credential not recognized';
            error.style.display = 'block';
            input.value = '';
            input.focus();
            document.getElementById('launch-pin-container').classList.add('shake');
            setTimeout(() => document.getElementById('launch-pin-container').classList.remove('shake'), 500);
        }
    } catch (e) {
        error.textContent = 'Connection error';
        error.style.display = 'block';
    }

    btn.disabled = false;
    btn.textContent = 'Verify & Reset PIN';
}

// ── Profiles: shared bits ──────────────────────────────────────────────
// the picker, pin entry, quick switch and manage sheet all build their
// markup here; profiles.css is the look.

// one rule for every pin a person sets: 4 to 20 digits
const PROFILE_PIN_MIN = 4;
const PROFILE_PIN_MAX = 20;
const PROFILE_COLORS = [
    ['#6366f1', 'Indigo'], ['#ec4899', 'Pink'], ['#10b981', 'Green'], ['#f59e0b', 'Amber'],
    ['#3b82f6', 'Blue'], ['#ef4444', 'Red'], ['#8b5cf6', 'Purple'], ['#14b8a6', 'Teal'],
];
const PF_ICONS = {
    plus: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>',
    close: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12"/></svg>',
    more: '<svg viewBox="0 0 24 24" fill="currentColor"><circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/></svg>',
    back: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 4H8l-7 8 7 8h13a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2z"/><path d="m18 9-6 6M12 9l6 6"/></svg>',
    go: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M13 6l6 6-6 6"/></svg>',
    user: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></svg>',
    edit: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/></svg>',
    people: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/><path d="M16 4.5a3.5 3.5 0 0 1 0 7M18.5 20a6.5 6.5 0 0 0-3-5.5"/></svg>',
    signout: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5M21 12H9"/></svg>',
    devices: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="4" width="14" height="10" rx="2"/><path d="M6 18h6"/><rect x="17" y="8" width="5" height="12" rx="1.5"/></svg>',
    power: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v9"/><path d="M6.4 6.4a8 8 0 1 0 11.2 0"/></svg>',
};

let _pfUid = 0;
let _pfProfilesCache = [];

function profilePinError(pin) {
    if (!/^\d*$/.test(pin)) return 'Use digits only';
    if (pin.length < PROFILE_PIN_MIN) return `Use at least ${PROFILE_PIN_MIN} digits`;
    if (pin.length > PROFILE_PIN_MAX) return `Use ${PROFILE_PIN_MAX} digits at most`;
    return '';
}

function pfEl(tag, attrs = {}, children = []) {
    const el = document.createElement(tag);
    Object.entries(attrs).forEach(([key, value]) => {
        if (value === null || value === undefined || value === false) return;
        if (key === 'class') el.className = value;
        else if (key === 'text') el.textContent = value;
        else if (key === 'html') el.innerHTML = value;
        else if (key.startsWith('on') && typeof value === 'function') el.addEventListener(key.slice(2), value);
        else el.setAttribute(key, value === true ? '' : value);
    });
    (Array.isArray(children) ? children : [children]).forEach(child => {
        if (child !== null && child !== undefined && child !== false) el.append(child);
    });
    return el;
}

function pfAvatar(profile, sizeClass = '') {
    const el = pfEl('span', { class: ('pf-avatar ' + sizeClass).trim(), 'aria-hidden': 'true' });
    renderProfileAvatar(el, profile);
    return el;
}

function pfIsOwner(p) { return !!p && Number(p.id) === 1; }
function pfNoDownloads(p) { return !!p && !p.is_admin && (p.can_download === false || p.can_download === 0); }

// the one quiet line under a name on the picker. other people's rows only
// carry id/name/avatar/is_admin/has_pin/has_password, so everything past
// that is optional.
function profileMetaLine(p) {
    if (p.is_guest) return 'Watch and listen';
    const bits = [];
    if (pfIsOwner(p)) bits.push('Owner');
    else if (p.is_admin) bits.push('Admin');
    if (p.library_mode === 'own') bits.push('Own library');
    if (pfNoDownloads(p)) bits.push('Asks for downloads');
    if (p.has_pin) bits.push('PIN');
    return bits.slice(0, 2).join(' · ');
}

function pfOwnerName(profiles) {
    const owner = (profiles || []).find(pfIsOwner) || (profiles || []).find(p => p.is_admin);
    return owner ? owner.name : 'an admin';
}

async function pfFetchProfiles() {
    const res = await fetch('/api/profiles');
    const data = await res.json();
    _pfProfilesCache = data.profiles || [];
    return data;
}

async function pfReadJson(res) {
    try { return await res.json(); } catch (e) { return {}; }
}

// "always open as me on this device": a profile id kept in this browser
const PF_OPEN_AS_KEY = 'ss_open_as_profile';

function pfOpenAsProfileId() {
    try {
        const raw = localStorage.getItem(PF_OPEN_AS_KEY);
        const id = raw ? parseInt(raw, 10) : NaN;
        return Number.isFinite(id) && id > 0 ? id : null;
    } catch (e) { return null; }
}

function pfSetOpenAsProfile(id) {
    try {
        if (id) localStorage.setItem(PF_OPEN_AS_KEY, String(id));
        else localStorage.removeItem(PF_OPEN_AS_KEY);
    } catch (e) { /* ignore */ }
}

// a picture uploaded to soulsync, not a link to somewhere else
function pfIsUploadedAvatar(url) {
    return /^\/api\/profiles\/\d+\/avatar(\?|$)/.test(String(url || ''));
}

// sqlite times are utc with no zone: "2h ago", "3 days ago"
function pfAgo(value) {
    if (!value) return '';
    const text = String(value).trim();
    const ms = Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(text) ? text : text.replace(' ', 'T') + 'Z');
    if (!Number.isFinite(ms)) return '';
    const secs = Math.round((Date.now() - ms) / 1000);
    if (secs < 0) return '';
    if (secs < 60) return 'just now';
    const mins = Math.round(secs / 60);
    if (mins < 60) return `${mins}m ago`;
    const hours = Math.round(mins / 60);
    if (hours < 24) return `${hours}h ago`;
    const days = Math.round(hours / 24);
    if (days < 30) return days === 1 ? 'yesterday' : `${days} days ago`;
    return new Date(ms).toLocaleDateString();
}

// "in 2 days", "in 5h" for something that runs out
function pfUntil(value) {
    if (!value) return '';
    const text = String(value).trim();
    const ms = Date.parse(text.replace(' ', 'T') + 'Z');
    if (!Number.isFinite(ms)) return '';
    const mins = Math.round((ms - Date.now()) / 60000);
    if (mins <= 0) return '';
    if (mins < 60) return `in ${mins}m`;
    const hours = Math.round(mins / 60);
    if (hours < 48) return `in ${hours}h`;
    return `in ${Math.round(hours / 24)} days`;
}

// kids & limits: the choices and the words for them
const PROFILE_RATINGS = ['G', 'PG', 'PG-13', 'R'];
const PROFILE_LIMIT_PERIODS = [[1, 'day'], [7, 'week'], [30, 'month']];

function pfLimitText(limit, days) {
    const n = Number(limit) || 0;
    if (n <= 0) return '';
    const period = (PROFILE_LIMIT_PERIODS.find(([d]) => d === Number(days)) || [])[1];
    const noun = n === 1 ? 'request' : 'requests';
    return period ? `${n} ${noun}/${period}` : `${n} ${noun} per ${days} days`;
}

// ── layers: every profile modal goes through here, so escape, the focus
// trap and giving focus back all work the same way ───────────────────────

const _pfLayers = [];

function pfFocusables(root) {
    return Array.from(root.querySelectorAll(
        'button:not([disabled]), [href], input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])'
    )).filter(el => el.getClientRects().length > 0);
}

function pfOpenLayer(el, { onClose = null, escape = true, focus = null } = {}) {
    const existing = _pfLayers.find(entry => entry.el === el);
    if (existing) {
        existing.onClose = onClose;
        existing.escape = escape;
    } else {
        _pfLayers.push({ el, onClose, escape, returnTo: document.activeElement });
    }
    el.style.display = 'flex';
    document.body.classList.add('pf-modal-open');
    setTimeout(() => {
        const target = (typeof focus === 'function' ? focus() : focus) || pfFocusables(el)[0];
        if (target && el.contains(target)) target.focus();
    }, 40);
}

function pfCloseLayer(el) {
    const index = _pfLayers.findIndex(entry => entry.el === el);
    el.style.display = 'none';
    if (index < 0) return;
    const [entry] = _pfLayers.splice(index, 1);
    if (!_pfLayers.length) document.body.classList.remove('pf-modal-open');
    if (entry.returnTo && document.contains(entry.returnTo) && typeof entry.returnTo.focus === 'function') {
        try { entry.returnTo.focus(); } catch (e) { /* ignore */ }
    }
    if (entry.onClose) entry.onClose();
}

document.addEventListener('keydown', (e) => {
    const top = _pfLayers[_pfLayers.length - 1];
    if (!top) return;
    // the confirm dialog sits above every profile layer; it keeps its own keys
    const confirmOverlay = document.getElementById('confirm-modal-overlay');
    if (confirmOverlay && !confirmOverlay.classList.contains('hidden')) return;
    if (e.key === 'Escape') {
        if (document.querySelector('.pf-menu, .pf-popover')) return;   // an open menu closes first
        if (top.escape) {
            e.preventDefault();
            pfCloseLayer(top.el);
        }
        return;
    }
    if (e.key !== 'Tab') return;
    const items = pfFocusables(top.el);
    if (!items.length) { e.preventDefault(); return; }
    const first = items[0];
    const last = items[items.length - 1];
    if (!top.el.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
    else if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
}, true);

// a dialog card inside a fresh layer, removed from the page when it closes
function pfModal({ title, subtitle = '', size = '', layerClass = 'pf-layer--editor', onClose = null, dismissable = true }) {
    const titleId = 'pf-modal-title-' + (++_pfUid);
    const layer = pfEl('div', { class: 'pf-layer ' + layerClass });
    const card = pfEl('div', {
        class: ('pf-modal ' + (size ? 'pf-modal--' + size : '')).trim(),
        role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleId,
    });
    const titleEl = pfEl('h2', { class: 'pf-modal-title', id: titleId, text: title });
    const subEl = pfEl('p', { class: 'pf-modal-sub', text: subtitle });
    if (!subtitle) subEl.style.display = 'none';
    const closeBtn = pfEl('button', { type: 'button', class: 'pf-icon-btn', 'aria-label': 'Close', html: PF_ICONS.close });
    const head = pfEl('div', { class: 'pf-modal-head' }, [pfEl('div', { class: 'pf-modal-titles' }, [titleEl, subEl]), closeBtn]);
    const body = pfEl('div', { class: 'pf-modal-body' });
    const foot = pfEl('div', { class: 'pf-modal-foot' });
    card.append(head, body, foot);
    layer.append(card);
    document.body.append(layer);

    const close = () => pfCloseLayer(layer);
    closeBtn.addEventListener('click', close);
    if (dismissable) {
        layer.addEventListener('mousedown', (e) => { if (e.target === layer) close(); });
    }
    const open = (focus) => pfOpenLayer(layer, {
        focus,
        onClose: () => { layer.remove(); if (onClose) onClose(); },
    });
    return { layer, card, head, titleEl, subEl, body, foot, close, open };
}

// a switch: a title, one line saying what it does, and the toggle
function pfSwitch({ title, desc = '', checked = false, disabled = false, onChange = null }) {
    const id = 'pf-switch-' + (++_pfUid);
    const descId = id + '-desc';
    const input = pfEl('input', {
        type: 'checkbox', role: 'switch', id, class: 'pf-switch-input',
        'aria-describedby': desc ? descId : null,
    });
    input.checked = !!checked;
    input.disabled = !!disabled;
    const descEl = pfEl('span', { class: 'pf-switch-desc', id: descId, text: desc });
    const row = pfEl('label', { class: 'pf-switch-row' + (disabled ? ' is-disabled' : ''), for: id }, [
        pfEl('span', { class: 'pf-switch-text' }, [pfEl('span', { class: 'pf-switch-title', text: title }), descEl]),
        input,
        pfEl('span', { class: 'pf-switch-track', 'aria-hidden': 'true' }, pfEl('span', { class: 'pf-switch-thumb' })),
    ]);
    if (onChange) input.addEventListener('change', () => onChange(input.checked));
    return {
        row, input,
        get checked() { return input.checked; },
        set(value) { input.checked = !!value; },
        setDesc(text) { descEl.textContent = text; },
        setDisabled(value) { input.disabled = !!value; row.classList.toggle('is-disabled', !!value); },
    };
}

// a small menu of actions anchored to a button (the ⋯ on a card)
function pfOpenMenu(anchor, items) {
    pfCloseMenus();
    const menu = pfEl('div', { class: 'pf-menu', role: 'menu' });
    items.forEach(item => {
        if (item === 'sep') { menu.append(pfEl('div', { class: 'pf-menu-sep', role: 'separator' })); return; }
        const btn = pfEl('button', {
            type: 'button', role: 'menuitem', tabindex: '-1',
            class: 'pf-menu-item' + (item.danger ? ' pf-menu-item--danger' : ''),
        }, [item.icon ? pfEl('span', { html: item.icon, style: 'display:contents' }) : null,
            pfEl('span', { class: 'pf-menu-item-text', text: item.label })]);
        btn.addEventListener('click', () => { pfCloseMenus(false); item.run(); });
        menu.append(btn);
    });
    document.body.append(menu);
    const rect = anchor.getBoundingClientRect();
    const width = menu.offsetWidth;
    const height = menu.offsetHeight;
    let left = Math.min(rect.right - width, window.innerWidth - width - 16);
    left = Math.max(16, left);
    let top = rect.bottom + 6;
    if (top + height > window.innerHeight - 16) top = Math.max(16, rect.top - height - 6);
    menu.style.left = left + 'px';
    menu.style.top = top + 'px';
    anchor.setAttribute('aria-expanded', 'true');
    _pfWireMenu(menu, anchor, () => pfCloseMenus());
    return menu;
}

let _pfMenuCleanup = null;

function pfCloseMenus(restoreFocus = true) {
    if (_pfMenuCleanup) {
        const cleanup = _pfMenuCleanup;
        _pfMenuCleanup = null;
        cleanup(restoreFocus);
    }
}

// arrow keys between items, escape and tab and outside clicks close
function _pfWireMenu(menu, anchor, close) {
    const items = () => Array.from(menu.querySelectorAll('[role="menuitem"]')).filter(el => !el.hidden);
    const onKey = (e) => {
        const inInput = document.activeElement && document.activeElement.tagName === 'INPUT' && menu.contains(document.activeElement);
        if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); return; }
        if (inInput) {
            if (e.key === 'ArrowDown') { e.preventDefault(); items()[0]?.focus(); }
            return;
        }
        const list = items();
        const index = list.indexOf(document.activeElement);
        if (e.key === 'ArrowDown') { e.preventDefault(); list[(index + 1) % list.length]?.focus(); }
        else if (e.key === 'ArrowUp') { e.preventDefault(); list[(index - 1 + list.length) % list.length]?.focus(); }
        else if (e.key === 'Home') { e.preventDefault(); list[0]?.focus(); }
        else if (e.key === 'End') { e.preventDefault(); list[list.length - 1]?.focus(); }
        else if (e.key === 'Tab') { close(); }
    };
    const onDown = (e) => {
        if (!menu.contains(e.target) && !anchor.contains(e.target)) close();
    };
    const onScroll = (e) => { if (!menu.contains(e.target)) close(); };
    menu.addEventListener('keydown', onKey);
    setTimeout(() => {
        document.addEventListener('mousedown', onDown, true);
        document.addEventListener('touchstart', onDown, true);
    }, 0);
    window.addEventListener('resize', close);
    window.addEventListener('scroll', onScroll, true);
    _pfMenuCleanup = (restoreFocus) => {
        document.removeEventListener('mousedown', onDown, true);
        document.removeEventListener('touchstart', onDown, true);
        window.removeEventListener('resize', close);
        window.removeEventListener('scroll', onScroll, true);
        menu.remove();
        anchor.setAttribute('aria-expanded', 'false');
        if (restoreFocus && document.contains(anchor)) anchor.focus();
    };
    const search = menu.querySelector('.pf-menu-search');
    setTimeout(() => (search || items()[0])?.focus(), 0);
}

// ── Picker ─────────────────────────────────────────────────────────────

function showProfilePicker(profiles, canCancel = false) {
    _pfProfilesCache = profiles || [];
    const overlay = document.getElementById('profile-picker-overlay');
    const grid = document.getElementById('profile-picker-grid');
    const actions = document.getElementById('profile-picker-actions');
    const isAdmin = !!(currentProfile && currentProfile.is_admin);

    grid.innerHTML = '';
    pfPickerNote('');
    // a turned-off profile is only there for admins, dimmed, to turn back on.
    // the Guest is always the last tile
    _pfProfilesCache.filter(p => !p.disabled || isAdmin)
        .sort((a, b) => (a.is_guest ? 1 : 0) - (b.is_guest ? 1 : 0)).forEach(p => {
        const meta = p.disabled ? 'Off' : profileMetaLine(p);
        const isCurrent = !!(currentProfile && currentProfile.id === p.id);
        const tile = pfEl('button', {
            type: 'button',
            class: 'pf-tile' + (isCurrent ? ' is-current' : '') + (p.disabled ? ' is-off' : ''),
            'aria-label': p.name + (meta ? ', ' + meta : '') + (isCurrent ? ', current profile' : ''),
        }, [
            pfAvatar(p, 'pf-avatar--tile'),
            pfEl('span', { class: 'pf-tile-name', text: p.name }),
            pfEl('span', { class: 'pf-tile-meta', text: meta }),
        ]);
        tile.addEventListener('click', () => handleProfileClick(p, _pfProfilesCache.length));
        grid.append(tile);
    });

    if (isAdmin) {
        const add = pfEl('button', { type: 'button', class: 'pf-tile pf-tile--add' }, [
            pfEl('span', { class: 'pf-add-square', html: PF_ICONS.plus, 'aria-hidden': 'true' }),
            pfEl('span', { class: 'pf-tile-name', text: __t('shell.profile.addButton', 'Add profile') }),
            pfEl('span', { class: 'pf-tile-meta', text: '' }),
        ]);
        add.addEventListener('click', () => openProfileEditor({ mode: 'create' }));
        grid.append(add);
    }

    actions.innerHTML = '';
    if (isAdmin) {
        actions.append(pfEl('button', { type: 'button', class: 'pf-pill', id: 'manage-profiles-btn', text: 'Manage profiles', onclick: () => openProfileManager() }));
    } else if (currentProfile && canCancel) {
        actions.append(pfEl('button', { type: 'button', class: 'pf-pill', text: 'Edit my profile', onclick: () => openProfileEditor({ mode: 'self' }) }));
    }
    if (canCancel) {
        actions.append(pfEl('button', { type: 'button', class: 'pf-pill', text: __t('shell.common.cancel', 'Cancel'), onclick: () => hideProfilePicker() }));
    }
    actions.style.display = actions.childElementCount ? '' : 'none';

    const main = document.querySelector('.main-container');
    if (main) main.style.display = 'none';
    pfOpenLayer(overlay, {
        escape: !!canCancel,
        focus: () => grid.querySelector('.pf-tile.is-current') || grid.querySelector('.pf-tile'),
        onClose: () => {
            const container = document.querySelector('.main-container');
            if (container) container.style.display = 'flex';
        },
    });
}

// one quiet line under the picker grid ("This profile is turned off")
function pfPickerNote(text) {
    const grid = document.getElementById('profile-picker-grid');
    if (!grid || !grid.parentNode) return;
    let note = document.getElementById('profile-picker-note');
    if (!note) {
        note = pfEl('p', { id: 'profile-picker-note', class: 'pf-picker-note', role: 'status', 'aria-live': 'polite' });
        grid.parentNode.insertBefore(note, grid.nextSibling);
    }
    note.textContent = text || '';
}

function hideProfilePicker() {
    const overlay = document.getElementById('profile-picker-overlay');
    pfCloseLayer(overlay);
    overlay.style.display = 'none';
    const main = document.querySelector('.main-container');
    if (main) main.style.display = 'flex';
}

async function handleProfileClick(profile, profileCount = 0) {
    pfCloseMenus(false);
    // the pin only matters when there is someone to switch between
    if (!profileCount) {
        try { profileCount = ((await pfFetchProfiles()).profiles || []).length; } catch (e) { profileCount = 1; }
    }
    if (currentProfile && profile.id === currentProfile.id) {
        hideProfilePicker();
        return;
    }
    // the server says no to a turned-off profile (admins still get in)
    if (profile.disabled && !profile.is_admin) {
        pfPickerNote('This profile is turned off');
        return;
    }
    if (profile.is_guest) {
        // never a pin or password: the admin turning it on was the yes
        const ok = await selectProfile(profile.id);
        if (ok) window.location.reload();
        else pfPickerNote('Guest is turned off');
        return;
    }
    if (profileLoginMode && currentProfile) {
        showPinDialog(profile, 'password');
    } else if (profile.has_pin && profileCount > 1) {
        showPinDialog(profile, 'pin');
    } else {
        const ok = await selectProfile(profile.id);
        if (!ok) {
            // turned off since the picker loaded
            if (_pfLastSelect && _pfLastSelect.disabled) pfPickerNote('This profile is turned off');
            else if (typeof showToast === 'function') showToast(`Couldn't open ${profile.name}`, 'error');
            return;
        }
        // always a fresh load: with 2+ profiles everything the page fetched
        // before a card was picked got 401 profile_required (theme, settings,
        // react queries), and it has to load again as this profile
        window.location.reload();
    }
}

// ── PIN entry ──────────────────────────────────────────────────────────

// the pin's length is remembered after a right pin on this browser, so the
// next time it can go through the moment the last digit lands. until then
// it waits for enter: guessing 4 would burn a try on every longer pin.
function _pfPinLengthKey(profileId) { return 'ss_pin_len_' + profileId; }

function _pfKnownPinLength(profileId) {
    try { return parseInt(localStorage.getItem(_pfPinLengthKey(profileId)) || '0', 10) || 0; } catch (e) { return 0; }
}

function showPinDialog(profile, mode = 'pin') {
    const layer = document.getElementById('profile-pin-dialog');
    const isPassword = mode === 'password';
    const knownLength = isPassword ? 0 : _pfKnownPinLength(profile.id);
    let busy = false;
    let lockTimer = null;

    layer.innerHTML = '';
    layer.setAttribute('role', 'dialog');
    layer.setAttribute('aria-modal', 'true');
    layer.setAttribute('aria-labelledby', 'profile-pin-title');

    const card = pfEl('div', { class: 'pf-pin-card' });
    card.append(pfAvatar(profile, 'pf-avatar--lg'));
    card.append(pfEl('h2', {
        class: 'pf-pin-title', id: 'profile-pin-title',
        text: isPassword ? `Enter ${profile.name}'s password` : `Enter ${profile.name}'s PIN`,
    }));

    const error = pfEl('p', { class: 'pf-pin-error', id: 'profile-pin-error', role: 'alert', 'aria-live': 'assertive' });
    let input;
    let entry = null;
    let dots = null;
    const keys = [];

    if (isPassword) {
        input = pfEl('input', {
            type: 'password', id: 'profile-pin-input', class: 'pf-input pf-pin-password',
            autocomplete: 'current-password', maxlength: '200', 'aria-label': `${profile.name}'s password`,
            'aria-describedby': 'profile-pin-error',
        });
        input.name = 'password';
        // password managers pair a password with the username in its form. there's
        // no visible username here, so carry the profile name hidden beside it
        const login = pfEl('input', {
            type: 'text', name: 'username', autocomplete: 'username', value: profile.name,
            readonly: true, hidden: true, tabindex: '-1', 'aria-hidden': 'true',
        });
        const form = pfEl('form', { action: '/api/profiles/select', method: 'post', autocomplete: 'on', style: 'width:100%' }, [login, input]);
        form.addEventListener('submit', (e) => { e.preventDefault(); submit(); });
        card.append(form, error);
        const go = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--primary', text: 'Continue', style: 'margin-top:8px;width:100%' });
        go.addEventListener('click', () => submit());
        keys.push(go);
        card.append(go);
    } else {
        input = pfEl('input', {
            type: 'password', id: 'profile-pin-input', class: 'pf-pin-input',
            inputmode: 'numeric', autocomplete: 'off', maxlength: '64',
            'aria-label': `${profile.name}'s PIN`, 'aria-describedby': 'profile-pin-error',
        });
        dots = pfEl('div', { class: 'pf-pin-dots', 'aria-hidden': 'true' });
        entry = pfEl('div', { class: 'pf-pin-entry' }, [dots, input]);
        card.append(entry, error);

        const keypad = pfEl('div', { class: 'pf-keypad' });
        ['1', '2', '3', '4', '5', '6', '7', '8', '9'].forEach(d => keypad.append(_key(d)));
        const del = pfEl('button', { type: 'button', class: 'pf-key pf-key--quiet', 'aria-label': 'Delete', html: PF_ICONS.back });
        del.addEventListener('click', () => { input.value = input.value.slice(0, -1); onInput(); });
        keys.push(del);
        keypad.append(del, _key('0'));
        const go = pfEl('button', { type: 'button', class: 'pf-key pf-key--go', 'aria-label': 'Unlock', html: PF_ICONS.go });
        go.addEventListener('click', () => submit());
        keys.push(go);
        keypad.append(go);
        card.append(keypad);
    }

    function _key(digit) {
        const key = pfEl('button', { type: 'button', class: 'pf-key', text: digit, 'aria-label': digit });
        key.addEventListener('click', () => {
            if (input.value.length >= 64) return;
            input.value += digit;
            onInput();
            if (finePointer) input.focus();
        });
        keys.push(key);
        return key;
    }

    // how to get back in when the pin is gone: the owner proves it with a
    // service credential, everyone else asks the owner
    const foot = pfEl('div', { class: 'pf-pin-foot' });
    if (!isPassword) {
        if (pfIsOwner(profile)) {
            foot.append(pfEl('button', { type: 'button', class: 'pf-link', text: 'Forgot PIN?', onclick: () => showProfileForgotPin(profile) }));
        } else {
            foot.append(pfEl('span', { text: `Forgot? Ask ${pfOwnerName(_pfProfilesCache)} to reset it` }));
        }
    }
    foot.append(pfEl('button', { type: 'button', class: 'pf-link', text: __t('shell.common.cancel', 'Cancel'), onclick: () => pfCloseLayer(layer) }));
    card.append(foot);
    layer.append(card);

    function renderDots() {
        if (!dots) return;
        const count = Math.max(knownLength || PROFILE_PIN_MIN, input.value.length);
        dots.innerHTML = '';
        for (let i = 0; i < count; i++) {
            dots.append(pfEl('span', { class: 'pf-pin-dot' + (i < input.value.length ? ' is-filled' : '') }));
        }
    }

    function setError(text) {
        error.textContent = text;
        if (entry) entry.classList.toggle('is-error', !!text);
    }

    function onInput() {
        if (error.textContent && !lockTimer) setError('');
        renderDots();
        if (knownLength && input.value.length === knownLength) submit();
    }

    function setLocked(locked) {
        input.disabled = locked;
        keys.forEach(k => { k.disabled = locked; });
    }

    function lockFor(seconds) {
        let left = Math.max(1, seconds);
        setLocked(true);
        const tick = () => {
            setError(`Too many tries, wait ${left}s`);
            if (left <= 0) {
                clearInterval(lockTimer);
                lockTimer = null;
                setLocked(false);
                setError('');
                input.focus();
            }
            left -= 1;
        };
        clearInterval(lockTimer);
        tick();
        lockTimer = setInterval(tick, 1000);
    }

    function shake() {
        if (!entry) return;
        entry.classList.remove('is-shaking');
        void entry.offsetWidth;
        entry.classList.add('is-shaking');
    }

    async function submit() {
        const secret = input.value;
        if (!secret || busy || lockTimer) return;
        busy = true;
        try {
            await pfFinishRemovals();
            const res = await fetch('/api/profiles/select', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(isPassword
                    ? { profile_id: profile.id, password: secret }
                    : { profile_id: profile.id, pin: secret }),
            });
            const data = await pfReadJson(res);
            if (res.ok && data.success) {
                if (!isPassword) {
                    try { localStorage.setItem(_pfPinLengthKey(profile.id), String(secret.length)); } catch (e) { /* ignore */ }
                }
                // a fresh load, same reason as the no-pin pick above
                window.location.reload();
                return;
            }
            input.value = '';
            renderDots();
            if (res.status === 429) {
                lockFor(parseInt(res.headers.get('Retry-After') || '60', 10) || 60);
            } else {
                shake();
                const wrong = isPassword ? 'Wrong password, try again' : 'Wrong PIN, try again';
                setError(/invalid/i.test(data.error || '') ? wrong : (data.error || wrong));
                input.focus();
            }
        } catch (e) {
            setError('Connection error, try again');
        } finally {
            busy = false;
        }
    }

    input.addEventListener('input', onInput);
    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { e.preventDefault(); submit(); }
    });
    // digits typed while a key has focus still count
    layer.onkeydown = (e) => {
        if (isPassword || e.target === input || input.disabled || e.ctrlKey || e.metaKey || e.altKey) return;
        if (/^[0-9]$/.test(e.key)) { e.preventDefault(); input.value += e.key; onInput(); }
        else if (e.key === 'Backspace') { e.preventDefault(); input.value = input.value.slice(0, -1); onInput(); }
    };
    renderDots();

    // on a phone the keypad is the keyboard; only a real pointer gets the
    // input focused (and so the system keyboard stays down)
    const finePointer = !window.matchMedia || window.matchMedia('(pointer: fine)').matches;
    pfOpenLayer(layer, {
        focus: () => (isPassword || finePointer) ? input : keys[0],
        onClose: () => { clearInterval(lockTimer); lockTimer = null; },
    });
}

// the owner's way back in: a service credential clears the owner's pin.
// members are told to ask instead, the server refuses them here.
function showProfileForgotPin(profile) {
    const layer = document.getElementById('profile-pin-dialog');
    const target = profile || { id: 1, name: pfOwnerName(_pfProfilesCache) };
    layer.innerHTML = '';
    const card = pfEl('div', { class: 'pf-pin-card' });
    card.append(pfAvatar(target, 'pf-avatar--lg'));
    card.append(pfEl('h2', { class: 'pf-pin-title', id: 'profile-pin-title', text: `Reset ${target.name}'s PIN` }));
    card.append(pfEl('p', {
        class: 'pf-modal-sub',
        text: 'Paste any API key or token SoulSync already has (Plex token, Spotify secret, and so on). The PIN is cleared and the lock screen turns off.',
    }));
    const input = pfEl('input', {
        type: 'password', id: 'profile-recovery-input', class: 'pf-input', maxlength: '200',
        autocomplete: 'off', placeholder: 'API key or token', 'aria-label': 'API key or token',
        style: 'margin-top:20px', 'aria-describedby': 'profile-recovery-error',
    });
    const error = pfEl('p', { class: 'pf-pin-error', id: 'profile-recovery-error', role: 'alert', 'aria-live': 'assertive' });
    const go = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--primary', text: 'Clear the PIN', style: 'margin-top:8px;width:100%' });
    const back = pfEl('button', { type: 'button', class: 'pf-link', text: __t('shell.common.back', 'Back'), onclick: () => showPinDialog(target, 'pin') });
    card.append(input, error, go, pfEl('div', { class: 'pf-pin-foot' }, back));
    layer.append(card);

    const submit = async () => {
        const credential = input.value.trim();
        if (!credential) { error.textContent = 'Paste a key or token first'; return; }
        go.disabled = true;
        error.textContent = '';
        try {
            const res = await fetch('/api/profiles/reset-pin-via-credential', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ credential, profile_id: target.id }),
            });
            const data = await pfReadJson(res);
            if (res.ok && data.success) {
                try { localStorage.removeItem(_pfPinLengthKey(target.id)); } catch (e) { /* ignore */ }
                pfCloseLayer(layer);
                if (typeof showToast === 'function') showToast('PIN cleared. Set a new one from your profile.', 'success');
                handleProfileClick({ ...target, has_pin: false }, _pfProfilesCache.length);
                return;
            }
            if (res.status === 429) {
                const wait = parseInt(res.headers.get('Retry-After') || '60', 10) || 60;
                error.textContent = `Too many tries, wait ${wait}s`;
            } else {
                error.textContent = data.error || "That doesn't match anything SoulSync has";
            }
            input.value = '';
            input.focus();
        } catch (e) {
            error.textContent = 'Connection error, try again';
        }
        go.disabled = false;
    };
    go.addEventListener('click', submit);
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') submit(); });
    pfOpenLayer(layer, { focus: input });
}

// the last select answer, so a failed pick can say why
let _pfLastSelect = null;

// Reconnect the socket so its new handshake carries the CURRENT session
// cookie: Flask-SocketIO freezes the session at connect time, so after
// anything that changes this browser's session server-side (profile
// switch, own-password change, "sign out everywhere" — the server keeps
// THIS browser signed in under a new epoch) the existing socket would
// keep acting on, and being revocation-checked against, the stale
// session (#1837). The connect handler re-joins rooms and re-subscribes.
function pfReconnectSocket() {
    if (!socket) return;
    // the revocation sweep can drop the old socket before this runs, and a
    // server-side drop never auto-reconnects, so connect either way
    if (socket.connected) socket.disconnect();
    socket.connect();
}

async function selectProfile(profileId) {
    _pfLastSelect = null;
    await pfFinishRemovals();
    try {
        const res = await fetch('/api/profiles/select', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ profile_id: profileId })
        });
        const data = await res.json();
        _pfLastSelect = data;
        if (data.success) {
            // the player app's who's-watching gate skips a pick made just now
            try { sessionStorage.setItem('ss-profile-picked-at', String(Date.now())); } catch (e) { /* private mode */ }
            setCurrentProfile(data.profile);
            // New handshake for the switched profile's session (#1837);
            // the connect handler re-joins the profile room.
            pfReconnectSocket();
            // Invalidate ListenBrainz cache on profile switch (each profile has their own playlists)
            _invalidateListenBrainzCache();
        }
        return data.success;
    } catch (e) {
        console.error('Error selecting profile:', e);
        return false;
    }
}

// ── Quick switch: the small menu above the sidebar profile ─────────────

async function toggleProfileQuickSwitch() {
    const button = document.getElementById('profile-indicator-button');
    if (!button) return;
    if (button.getAttribute('aria-expanded') === 'true') { pfCloseMenus(); return; }
    let profiles = _pfProfilesCache;
    try { profiles = (await pfFetchProfiles()).profiles || []; } catch (e) { /* use what we had */ }
    openProfileQuickSwitch(button, profiles);
}

// who the quick switch offers: nobody for a member in login mode (#2162),
// otherwise every other profile that can be opened
function pfQuickSwitchTargets(profiles, me, loginMode) {
    if (!me || (loginMode && !me.is_admin)) return [];
    return (profiles || []).filter(p => p.id !== me.id && !(p.disabled && !p.is_admin));
}

function openProfileQuickSwitch(button, profiles) {
    pfCloseMenus(false);
    const me = currentProfile;
    if (!me) return;
    // turned-off profiles can't be opened, so they aren't offered here.
    // in login mode a member signs in as themselves and nobody else, so
    // there's no one to switch to (#2162; the server lists only them too)
    const others = pfQuickSwitchTargets(profiles, me, profileLoginMode);
    const menu = pfEl('div', { class: 'pf-popover', id: 'profile-quick-switch', role: 'menu', 'aria-label': 'Profiles' });

    const item = (children, run, extra = '') => {
        const btn = pfEl('button', { type: 'button', role: 'menuitem', tabindex: '-1', class: 'pf-menu-item ' + extra }, children);
        btn.addEventListener('click', () => { pfCloseMenus(false); run(); });
        return btn;
    };
    const label = (text, icon) => [pfEl('span', { html: icon, style: 'display:contents' }), pfEl('span', { class: 'pf-menu-item-text', text })];

    if (others.length) {
        // keep the user list inside its own scroll area so a big server's
        // imported users never push edit/manage/sign out off the screen (#2338)
        const switchWrap = pfEl('div', { class: 'pf-menu-switch' });
        switchWrap.append(pfEl('div', { class: 'pf-menu-label', text: 'SWITCH TO', 'aria-hidden': 'true' }));
        const scroll = pfEl('div', { class: 'pf-menu-scroll' });
        const rows = others.map(p => {
            const meta = profileLoginMode ? 'Password' : (p.has_pin ? 'PIN' : '');
            const btn = item([
                pfAvatar(p, 'pf-avatar--sm'),
                pfEl('span', { class: 'pf-menu-item-text' }, [
                    pfEl('span', { class: 'pf-menu-item-name', text: p.name }),
                    meta ? pfEl('span', { class: 'pf-menu-item-meta', text: meta }) : null,
                ]),
            ], () => handleProfileClick(p, profiles.length));
            scroll.append(btn);
            return { btn, name: String(p.name || '').toLowerCase() };
        });
        if (others.length > 5) {
            const empty = pfEl('div', { class: 'pf-menu-empty', text: 'No matching profiles' });
            empty.hidden = true;
            const search = pfEl('input', {
                type: 'search',
                class: 'pf-menu-search',
                placeholder: `Search ${others.length} profiles…`,
                'aria-label': 'Filter profiles',
                autocomplete: 'off',
            });
            search.addEventListener('input', () => {
                const q = search.value.trim().toLowerCase();
                let visible = 0;
                rows.forEach(({ btn, name }) => {
                    const hit = !q || name.includes(q);
                    btn.hidden = !hit;
                    if (hit) visible += 1;
                });
                empty.hidden = visible > 0;
            });
            switchWrap.append(pfEl('div', { class: 'pf-menu-search-wrap' }, search));
            scroll.append(empty);
        }
        switchWrap.append(scroll);
        menu.append(switchWrap);
    }

    const footer = pfEl('div', { class: 'pf-menu-footer' });
    if (others.length) footer.append(pfEl('div', { class: 'pf-menu-sep', role: 'separator' }));
    footer.append(item(label('Edit my profile', PF_ICONS.edit), () => openProfileEditor({ mode: 'self' })));
    // my account is the member's own media server login + music services;
    // the admin runs on the app's accounts, so it's theirs only
    if (!me.is_admin && typeof window.openMyAccountsModal === 'function') {
        footer.append(item(label('Profile & account', PF_ICONS.user), () => window.openMyAccountsModal()));
    }
    if (me.is_admin) {
        footer.append(item(label('Manage profiles', PF_ICONS.people), () => openProfileManager()));
    }
    if (profileLoginMode) {
        footer.append(pfEl('div', { class: 'pf-menu-sep', role: 'separator' }));
        footer.append(item(label('Sign out', PF_ICONS.signout), () => soulsyncLogout()));
    }
    menu.append(footer);

    document.body.append(menu);
    const rect = button.getBoundingClientRect();
    const width = menu.offsetWidth;
    const height = menu.offsetHeight;
    const left = Math.max(16, Math.min(rect.left, window.innerWidth - width - 16));
    let top = rect.top - height - 8;
    if (top < 16) top = Math.min(rect.bottom + 8, window.innerHeight - height - 16);
    menu.style.left = left + 'px';
    menu.style.top = Math.max(16, top) + 'px';
    button.setAttribute('aria-expanded', 'true');
    _pfWireMenu(menu, button, () => pfCloseMenus());
}

function updateProfileIndicator() {
    const indicator = document.getElementById('profile-indicator');
    if (!currentProfile || !indicator) return;

    const avatar = document.getElementById('profile-indicator-avatar');
    const name = document.getElementById('profile-indicator-name');

    renderProfileAvatar(avatar, currentProfile);
    name.textContent = currentProfile.name;
    indicator.style.display = 'flex';

    // Service Status quick-switch is admin-only — drop the clickable affordance
    // for non-admins so it doesn't look interactive.
    const statusSection = document.querySelector('.status-section--clickable');
    if (statusSection) statusSection.classList.toggle('status-section--locked', !currentProfile.is_admin);
    // and the panel itself is the admin's (#2155): which services the server
    // runs on and whether they're up. /status stays open (search and the
    // source pickers read it), only the panel goes.
    const statusAdmin = !!currentProfile.is_admin || currentProfile.id === 1;
    document.querySelectorAll('.status-section').forEach((el) => {
        el.style.display = statusAdmin ? '' : 'none';
    });

    // My Account (your media server identity + your own music services) is
    // inert for the admin, who uses the app's accounts and the full Settings
    // page. hidden for the admin, shown to everyone else.
    const myAccountsBtn = document.getElementById('my-accounts-btn');
    if (myAccountsBtn) myAccountsBtn.style.display = currentProfile.is_admin ? 'none' : '';

    // the avatar + name is a real button that opens the quick switch menu
    const indicatorButton = document.getElementById('profile-indicator-button');
    if (indicatorButton) {
        indicatorButton.onclick = (e) => { e.stopPropagation(); toggleProfileQuickSwitch(); };
        indicatorButton.setAttribute('aria-label', `${currentProfile.name}, switch profile`);
    }

    // the sidebar, cut down to what this profile may open (profile-nav.js
    // holds the rules; the server-rendered profile already ran them before
    // first paint, this is the authoritative pass and every profile switch)
    window.SoulSyncProfileNav.apply(currentProfile);
    // the Overlay Studio launcher is admin-only via a body class (robust to
    // the dashboard re-rendering it)
    document.body.classList.toggle('video-admin', !!currentProfile.is_admin);

    // what this profile chose to see (#1909). goes on top of the permission
    // filter above: the cached answer right away, the server's when it lands
    if (window.SoulSyncFeatures) {
        window.SoulSyncFeatures.apply();
        window.SoulSyncFeatures.load();
    }

    // Toggle download capability
    if (canDownload()) {
        document.body.classList.remove('downloads-disabled');
    } else {
        document.body.classList.add('downloads-disabled');
    }

    // Per-profile SIDE access (music | video | both): a single-side profile
    // never sees the Music↔Video switcher — they just live on their side.
    // Forcing the side here (boot + every profile switch) also covers a stale
    // localStorage side from a previous profile on the same browser. The video
    // API is enforced server-side too; this is the visible half.
    const sides = profileAllowedSides();
    const sideToggle = document.querySelector('.side-toggle');
    if (sideToggle) sideToggle.style.display = sides === 'both' ? '' : 'none';
    // Keep the pre-paint flash guard in sync: the html-level class (seeded from
    // this cache by the inline <head> script) hides the switcher on the NEXT
    // reload before the profile has even been fetched.
    document.documentElement.classList.toggle('side-locked', sides !== 'both');
    try { localStorage.setItem('ss_allowed_sides', sides); } catch (e) { /* ignore */ }
    // data-side="games" is exempt: the games section is not a music/video
    // side, so a single-side profile reading it is not on the wrong side —
    // the games page carries its own guard.
    if (sides !== 'both' &&
            document.body.getAttribute('data-side') !== sides &&
            document.body.getAttribute('data-side') !== 'games' &&
            typeof window._switchAppSide === 'function') {
        window._switchAppSide(sides, { force: true });
    }
}

// Per-profile side access — 'music' | 'video' | 'both'. Admins always both;
// non-admins default to music unless explicitly granted (mirrors the server's
// get_profile resolution, so a stale payload can't widen access).
function profileAllowedSides() {
    if (!currentProfile || currentProfile.is_admin || currentProfile.id === 1) return 'both';
    const s = currentProfile.allowed_sides;
    return (s === 'video' || s === 'both') ? s : 'music';
}

// A shared React page that shows the VIDEO side's view of itself under
// ?media=... is gated by that video page's permission (and the video side
// being on), not the music page's. /wishlist?media=tv is the video wishlist.
const SHARED_VIDEO_VIEWS = {
    wishlist: { media: ['movies', 'tv', 'anime', 'youtube'], videoPage: 'video-wishlist' },
    // /tools?media=video is the video tools page
    tools: { media: ['video'], videoPage: 'video-tools' },
    // /calendar?media=video is the video calendar (music has none)
    calendar: { media: ['video'], videoPage: 'video-calendar' },
    // /dashboard?media=video is the video dashboard
    dashboard: { media: ['video'], videoPage: 'video-dashboard' },
    // /automations?media=video is the video side's automations. admins only,
    // like the sidebar entry: it runs and switches off jobs for everyone
    automations: { media: ['video'], videoPage: 'video-automations', adminOnly: true },
    // /chat?media=video is the one chat page, opened from the video side
    chat: { media: ['video'], videoPage: 'video-chat' },
    // /social?media=video, the same for friends and shared playlists
    social: { media: ['video'], videoPage: 'video-social' },
};

function isPageAccessAllowed(pageId, search) {
    let media = null;
    try { media = new URLSearchParams(search || '').get('media'); } catch (e) { media = null; }
    if (media === 'games' && (pageId === 'automations' || pageId === 'settings' || pageId === 'active-downloads')) {
        if (!currentProfile || currentProfile.id === 1 || currentProfile.is_admin) return true;
        if (pageId === 'automations' || pageId === 'settings') return false;
        const nav = window.SoulSyncProfileNav;
        return nav && nav.navButtonVisible ? nav.navButtonVisible(currentProfile, 'games-downloads', 'games') : true;
    }
    const view = SHARED_VIDEO_VIEWS[pageId];
    if (!view || view.media.indexOf(media) === -1) return isPageAllowed(pageId);
    if (profileAllowedSides() === 'music') return false;
    if (view.adminOnly) return !currentProfile || !!currentProfile.is_admin || currentProfile.id === 1;
    return isPageAllowed(view.videoPage);
}

// =====================
// PERSONAL SETTINGS MODAL
// =====================

function _invalidateListenBrainzCache() {
    if (typeof listenbrainzPlaylistsLoaded !== 'undefined') listenbrainzPlaylistsLoaded = false;
    if (typeof listenbrainzPlaylistsCache !== 'undefined') {
        try { Object.keys(listenbrainzPlaylistsCache).forEach(k => delete listenbrainzPlaylistsCache[k]); } catch (e) { }
    }
    if (typeof listenbrainzTracksCache !== 'undefined') {
        try { Object.keys(listenbrainzTracksCache).forEach(k => delete listenbrainzTracksCache[k]); } catch (e) { }
    }
}

const PROFILE_PAGE_LABELS = {
    dashboard: 'Dashboard',
    sync: 'Sync',
    search: 'Search',
    discover: 'Discover',
    watchlist: 'Watchlist',
    wishlist: 'Wishlist',
    automations: 'Automations',
    'active-downloads': 'Downloads',
    library: 'Library',
    stats: 'Listening Stats',
    'playlist-explorer': 'Playlist Explorer',
    import: 'Import',
    tools: 'Tools',
    hydrabase: 'Hydrabase',
    issues: 'Issues',
    podcasts: 'Podcasts',
    audiobooks: 'Audiobooks',
    help: 'Help & Docs',
    settings: 'Settings',
    'artist-detail': 'Artist Detail',
    'video-dashboard': 'Video · Dashboard',
    'video-search': 'Video · Search',
    'video-discover': 'Video · Discover',
    'video-library': 'Video · Library',
    'video-watchlist': 'Video · Watchlist',
    'video-wishlist': 'Video · Wishlist',
    'video-downloads': 'Video · Downloads',
    'video-calendar': 'Video · Calendar',
    'video-tools': 'Video · Tools',
};

function getProfilePageLabel(pageId) {
    return PROFILE_PAGE_LABELS[pageId] || pageId.split('-').map(part => part ? part[0].toUpperCase() + part.slice(1) : part).join(' ');
}

// every page a profile can be given, by side. help and issues are always on
// and never listed. podcasts and audiobooks live with music.
const PROFILE_PAGE_GROUPS = [
    {
        side: 'music', label: 'Music',
        pages: ['dashboard', 'sync', 'podcasts', 'audiobooks', 'search', 'discover', 'watchlist', 'wishlist',
            'automations', 'active-downloads', 'library', 'stats', 'playlist-explorer', 'import'],
    },
    {
        side: 'video', label: 'Movies & TV',
        pages: ['video-dashboard', 'video-search', 'video-discover', 'video-library', 'video-watchlist',
            'video-wishlist', 'video-downloads', 'video-calendar', 'video-tools'],
    },
];

function profilePageSide(pageId) {
    if (pageId === 'help' || pageId === 'issues') return 'shared';
    return String(pageId).startsWith('video-') ? 'video' : 'music';
}

function _pfSidesAllow(sides, side) {
    return side === 'shared' || sides === 'both' || sides === side;
}

function _pfPlainPageLabel(pageId) {
    return getProfilePageLabel(pageId).replace(/^Video · /, '');
}

// the pages a home page can be: what the sides allow, narrowed by the
// page list when there is one. video pages keep their side in the label.
function profileHomeOptions(sides, allowedPages) {
    const allowed = Array.isArray(allowedPages) ? new Set(normalizeProfilePageList(allowedPages)) : null;
    const options = [];
    PROFILE_PAGE_GROUPS.forEach(group => {
        if (!_pfSidesAllow(sides, group.side)) return;
        group.pages.forEach(pageId => {
            if (allowed && !allowed.has(pageId)) return;
            options.push({ value: pageId, label: getProfilePageLabel(pageId) });
        });
    });
    options.push({ value: 'help', label: getProfilePageLabel('help') });
    return options;
}

// ── Manage profiles ────────────────────────────────────────────────────

let _pfManageState = null;

function _pfSidesOf(p) {
    if (p.is_admin) return 'both';
    return (p.allowed_sides === 'video' || p.allowed_sides === 'both') ? p.allowed_sides : 'music';
}

function _pfRoleLine(p) {
    if (p.is_guest) return 'Built-in';
    if (pfIsOwner(p)) return 'Owner';
    return p.is_admin ? 'Admin' : 'Member';
}

// the Guest's card: who it's for, and that it leaves no trace
function isOffGuestWords(p) {
    return p.disabled
        ? 'Off. Turn it on to let people without a profile watch and listen.'
        : 'For people without a profile. Watches and listens, records nothing, no PIN.';
}

function _pfSummary(p, loginMode) {
    if (p.disabled) return { text: 'Turned off. Everything is kept, nobody can open it.', warn: '' };
    if (p.is_admin) return { text: 'Everything, including settings' + (p.has_pin ? ' · PIN' : ''), warn: '' };
    const sides = _pfSidesOf(p);
    const bits = [sides === 'both' ? 'Music & movies' : sides === 'video' ? 'Movies & TV only' : 'Music only'];
    bits.push(pfNoDownloads(p) ? 'asks for downloads' : 'downloads');
    if (Array.isArray(p.allowed_pages)) bits.push(`${p.allowed_pages.length} pages`);
    if (p.library_mode === 'own') bits.push('own library');
    if (p.has_pin) bits.push('PIN');
    const warn = loginMode && !p.has_password ? "can't sign in yet, needs a login password" : '';
    return { text: bits.join(' · '), warn };
}

// Settings > People (#2166) is where people and access live now. the old
// Profiles modal below stays only for when the settings bundle isn't there
function pfOpenPeople(pill) {
    if (typeof window.openPeopleSettings !== 'function') return false;
    pfCloseMenus(false);
    const picker = document.getElementById('profile-picker-overlay');
    if (currentProfile && picker && picker.style.display !== 'none') hideProfilePicker();
    const manage = document.getElementById('profile-manage-panel');
    if (manage && manage.childElementCount) pfCloseLayer(manage);
    window.openPeopleSettings(pill);
    return true;
}

async function openProfileManager() {
    if (pfOpenPeople()) return;
    pfCloseMenus(false);
    const layer = document.getElementById('profile-manage-panel');
    layer.innerHTML = '';
    const modal = pfEl('div', { class: 'pf-modal pf-modal--wide', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'profile-manage-title' });
    // one primary action per tab: add a profile, or make an invite link
    const addBtn = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--primary', id: 'create-profile-btn' });
    let tab = 'people';
    addBtn.addEventListener('click', () => {
        if (tab === 'invites') openInviteCreator();
        else openProfileEditor({ mode: 'create' });
    });
    const closeBtn = pfEl('button', { type: 'button', class: 'pf-icon-btn', id: 'profile-manage-close', 'aria-label': 'Close', html: PF_ICONS.close });
    closeBtn.addEventListener('click', () => pfCloseLayer(layer));
    const sub = pfEl('p', { class: 'pf-modal-sub' });
    modal.append(pfEl('div', { class: 'pf-modal-head' }, [
        pfEl('div', { class: 'pf-modal-titles' }, [
            pfEl('h2', { class: 'pf-modal-title', id: 'profile-manage-title', text: 'Profiles' }),
            sub,
        ]),
        addBtn, closeBtn,
    ]));

    const tabDefs = [
        ['people', 'People', 'Who uses SoulSync here, and what each of them can do.'],
        ['invites', 'Invites', 'Send someone a link and they make their own profile.'],
        ['activity', 'Activity', 'Who changed what, newest first.'],
    ];
    const tabBar = pfEl('div', { class: 'pf-steps pf-manage-tabs', role: 'tablist', 'aria-label': 'Profiles' });
    const panes = {
        people: pfEl('div', { id: 'pf-manage-list', role: 'tabpanel' }),
        invites: pfEl('div', { id: 'pf-invite-list', role: 'tabpanel' }),
        activity: pfEl('div', { id: 'pf-audit-list', role: 'tabpanel' }),
    };
    const tabButtons = tabDefs.map(([id, label]) => {
        const btn = pfEl('button', { type: 'button', class: 'pf-step', role: 'tab', text: label, id: 'pf-manage-tab-' + id });
        panes[id].setAttribute('aria-labelledby', btn.id);
        btn.addEventListener('click', () => showTab(id));
        // arrow keys move along the tabs
        btn.addEventListener('keydown', (e) => {
            const i = tabDefs.findIndex(t => t[0] === id);
            let next = -1;
            if (e.key === 'ArrowRight') next = (i + 1) % tabDefs.length;
            else if (e.key === 'ArrowLeft') next = (i - 1 + tabDefs.length) % tabDefs.length;
            if (next < 0) return;
            e.preventDefault();
            showTab(tabDefs[next][0]);
            tabButtons[next].focus();
        });
        tabBar.append(btn);
        return btn;
    });
    const loaded = {};
    function showTab(id) {
        tab = id;
        tabDefs.forEach(([tid, , desc], i) => {
            const on = tid === id;
            tabButtons[i].setAttribute('aria-selected', String(on));
            tabButtons[i].tabIndex = on ? 0 : -1;
            panes[tid].style.display = on ? '' : 'none';
            if (on) sub.textContent = desc;
        });
        addBtn.style.display = id === 'activity' ? 'none' : '';
        addBtn.innerHTML = PF_ICONS.plus + (id === 'invites' ? '<span>Create invite link</span>' : '<span>Add profile</span>');
        if (id === 'invites' && !loaded.invites) { loaded.invites = true; loadInviteList(); }
        if (id === 'activity' && !loaded.activity) { loaded.activity = true; loadAuditList(true); }
    }

    const body = pfEl('div', { class: 'pf-modal-body' }, [tabBar, panes.people, panes.invites, panes.activity]);
    modal.append(body);
    layer.append(modal);
    showTab('people');
    layer.onmousedown = (e) => { if (e.target === layer) pfCloseLayer(layer); };
    pfOpenLayer(layer, {
        focus: addBtn,
        onClose: () => {
            _pfManageState = null;
            // the picker, when it's up, shows the new names too
            const picker = document.getElementById('profile-picker-overlay');
            if (picker && picker.style.display !== 'none') {
                pfFetchProfiles().then(d => showProfilePicker(d.profiles || [], !!currentProfile)).catch(() => {});
            }
        },
    });
    await loadProfileManageList();
}

async function loadProfileManageList() {
    const list = document.getElementById('pf-manage-list');
    if (!list) return;
    let data;
    try {
        data = await pfFetchProfiles();
    } catch (e) {
        list.innerHTML = '';
        list.append(pfEl('p', { class: 'pf-form-error', text: "Couldn't load profiles. Check the connection and try again." }));
        return;
    }
    const profiles = data.profiles || [];
    let loginMode = profileLoginMode;
    try { loginMode = !!(await (await fetch('/api/profiles/current')).json()).login_mode; } catch (e) { /* keep what we had */ }
    _pfManageState = {
        profiles, loginMode,
        librarySupported: data.own_library_supported !== false,
        libraryAvailable: data.own_library_available !== false,
        libraryHint: data.own_library_root_hint || '',
        // why it is off on this server (#2031: navidrome before 0.58)
        libraryReason: data.own_library_unsupported_reason || '',
    };

    list.innerHTML = '';
    if (loginMode) {
        list.append(pfEl('div', { class: 'pf-note pf-note--warn', style: 'margin-bottom:18px', text: 'Login mode is on. Everyone needs a login password to sign in; set one from the ⋯ menu on their card.' }));
    }
    // with other people around, an open owner profile is an open door
    const me = currentProfile;
    if (me && pfIsOwner(me) && profiles.length > 1) {
        const mine = profiles.find(p => p.id === me.id);
        if (mine && !mine.has_pin) {
            const add = pfEl('button', { type: 'button', class: 'pf-btn', id: 'set-admin-pin-btn', text: 'Add a PIN' });
            add.addEventListener('click', () => openProfilePinModal(mine));
            list.append(pfEl('div', { class: 'pf-nudge', id: 'admin-pin-section' }, [
                pfEl('div', {}, [pfEl('strong', { text: 'Lock your profile' }), pfEl('span', { text: 'Anyone here can open yours and change everything. A PIN stops that.' })]),
                add,
            ]));
        }
    }

    // what new people see is each template's Sidebar & look now (#2166)
    if (me && me.is_admin && typeof window.openPeopleSettings === 'function') {
        const open = pfEl('button', { type: 'button', class: 'pf-btn', id: 'pf-feature-defaults-btn', text: 'Open templates' });
        open.addEventListener('click', () => pfOpenPeople('templates'));
        list.append(pfEl('div', { class: 'pf-nudge', id: 'pf-feature-defaults' }, [
            pfEl('div', {}, [
                pfEl('strong', { text: 'What new people see' }),
                pfEl('span', { text: 'Each template has its own Sidebar & look, and People > Templates sets the one new people start as.' }),
            ]),
            open,
        ]));
    } else if (me && me.is_admin) {
        // no settings bundle: the old global default, as before (#2157)
        const line = pfEl('span', { text: 'Everything SoulSync has.' });
        const change = pfEl('button', { type: 'button', class: 'pf-btn', id: 'pf-feature-defaults-btn', text: 'Change' });
        const fill = (d) => { line.textContent = `${pfFeaturesLine(d, d.off, d.locked)}. Profiles that never picked their own follow it.`; };
        change.addEventListener('click', () => openFeatureDefaults(fill));
        list.append(pfEl('div', { class: 'pf-nudge', id: 'pf-feature-defaults' }, [
            pfEl('div', {}, [pfEl('strong', { text: 'What new profiles see' }), line]),
            change,
        ]));
        fetch('/api/profiles/feature-defaults').then(pfReadJson).then(d => { if (d && d.success) fill(d); }).catch(() => {});
    }

    const grid = pfEl('div', { class: 'pf-cards' });
    profiles.forEach(p => grid.append(_pfManageCard(p, loginMode)));
    list.append(grid);
}

function _pfManageCard(p, loginMode) {
    const me = currentProfile || {};
    const isSelf = me.id === p.id;
    // profile 1 is only ever changed by itself
    const canEdit = !pfIsOwner(p) || pfIsOwner(me);
    const summary = p.is_guest
        ? { text: isOffGuestWords(p) }
        : _pfSummary(p, loginMode && !p.is_admin);
    const isOff = !!p.disabled;
    const role = pfEl('span', { class: 'pf-card-role' }, [
        _pfRoleLine(p),
        isSelf ? pfEl('span', { class: 'pf-you', text: ' · You' }) : null,
        isOff ? pfEl('span', { class: 'pf-off-pill', text: 'Off', title: 'Turned off: nobody can open it' }) : null,
    ]);
    const main = pfEl('button', {
        type: 'button', class: 'pf-card-main', disabled: !canEdit,
        title: canEdit ? `Edit ${p.name}` : null,
    }, [
        pfAvatar(p, 'pf-avatar--md'),
        pfEl('span', { class: 'pf-card-name', text: p.name }),
        role,
        pfEl('span', { class: 'pf-card-summary' }, [
            summary.text,
            summary.warn ? pfEl('span', { class: 'pf-warn', text: ' · ' + summary.warn }) : null,
        ]),
        pfLimitsLine(p) ? pfEl('span', { class: 'pf-card-limits', text: pfLimitsLine(p) }) : null,
    ]);
    main.addEventListener('click', () => openProfileEditor({ mode: isSelf ? 'self' : 'edit', profile: p }));
    const card = pfEl('div', { class: 'pf-card' + (isSelf ? ' is-current' : '') + (isOff ? ' is-off' : '') }, main);

    const items = [];
    if (canEdit) items.push({ label: 'Edit', icon: PF_ICONS.edit, run: () => openProfileEditor({ mode: isSelf ? 'self' : 'edit', profile: p }) });
    if (!isSelf && !pfIsOwner(p) && p.has_pin && !p.is_guest) items.push({ label: 'Reset PIN', run: () => resetProfilePin(p) });
    if (!isSelf && !p.is_admin && !p.is_guest) items.push({ label: p.has_password ? 'Change login password' : 'Set login password', run: () => openProfilePasswordModal(p) });
    items.push({ label: 'Devices', icon: PF_ICONS.devices, run: () => openProfileDevices(p) });
    if (canEdit) items.push({ label: isSelf ? 'Sign out other devices' : 'Sign out everywhere', icon: PF_ICONS.signout, run: () => signOutProfileEverywhere(p) });
    // the owner and yourself can't be turned off: that would lock the door
    if (!isSelf && !pfIsOwner(p)) {
        items.push({ label: isOff ? 'Turn back on' : 'Turn off', icon: PF_ICONS.power, run: () => setProfileDisabled(p, !isOff) });
    }
    // the Guest is turned off, never deleted
    if (!isSelf && !pfIsOwner(p) && !p.is_guest) {
        if (items.length) items.push('sep');
        items.push({ label: 'Delete', danger: true, run: () => deleteProfile(p) });
    }
    if (items.length) {
        const more = pfEl('button', {
            type: 'button', class: 'pf-icon-btn pf-card-more', html: PF_ICONS.more,
            'aria-label': `More for ${p.name}`, 'aria-haspopup': 'menu', 'aria-expanded': 'false',
        });
        more.addEventListener('click', (e) => {
            e.stopPropagation();
            if (more.getAttribute('aria-expanded') === 'true') pfCloseMenus();
            else pfOpenMenu(more, items);
        });
        card.append(more);
    }
    return card;
}

// ── Invites: a link someone opens to make their own profile ────────────

const PF_INVITE_EXPIRY = [
    [24, () => __t('shell.invite.day1', '1 day')],
    [72, () => __t('shell.invite.day3', '3 days')],
    [168, () => __t('shell.invite.week1', '1 week')],
    [720, () => __t('shell.invite.day30', '30 days')],
];
const PF_INVITE_STATE = {
    open: () => __t('shell.invite.stateOpen', 'Open'),
    used: () => __t('shell.invite.stateUsed', 'Used'),
    revoked: () => __t('shell.invite.stateRevoked', 'Revoked'),
    expired: () => __t('shell.invite.stateExpired', 'Expired'),
};

// what an invite's preset gives, in the words the editor uses
function pfInvitePresetLine(preset) {
    const pr = preset || {};
    const match = pfPresetOf({
        allowed_sides: pr.allowed_sides, can_download: pr.can_download !== false,
        hide_explicit: !!pr.hide_explicit, max_rating: pr.max_rating || '',
    });
    const sides = pr.allowed_sides === 'both' ? 'Music & movies' : pr.allowed_sides === 'video' ? 'Movies & TV' : 'Music';
    const bits = [match ? match.name : sides];
    if (match) bits.push(sides.toLowerCase());
    if (pr.max_rating && !match) bits.push(`up to ${pr.max_rating}`);
    if (Array.isArray(pr.allowed_pages)) bits.push(`${pr.allowed_pages.length} pages`);
    const limit = pfLimitText(pr.request_limit, pr.request_limit_days);
    if (limit) bits.push(limit);
    return bits.join(' · ');
}

function pfInviteUrl(path) {
    const resolved = window.SoulSyncURL?.resolve ? window.SoulSyncURL.resolve(path) : path;
    return window.location.origin + resolved;
}

async function loadInviteList() {
    const list = document.getElementById('pf-invite-list');
    if (!list) return;
    let invites;
    try {
        const res = await fetch('/api/profiles/invites');
        const data = await pfReadJson(res);
        if (!res.ok || !data.success) throw new Error(data.error || '');
        invites = data.invites || [];
    } catch (e) {
        list.innerHTML = '';
        list.append(pfEl('p', { class: 'pf-form-error', text: "Couldn't load invites. Check the connection and try again." }));
        return;
    }
    list.innerHTML = '';
    if (!invites.length) {
        list.append(pfEl('div', { class: 'pf-empty' }, [
            pfEl('strong', { text: 'No invite links yet' }),
            pfEl('span', { text: 'Make one and send it. They pick their own name and PIN, you pick what they can use.' }),
        ]));
        return;
    }
    const rows = pfEl('ul', { class: 'pf-rows' });
    invites.forEach(inv => {
        const state = PF_INVITE_STATE[inv.state] ? inv.state : 'expired';
        let when = '';
        if (state === 'open') when = pfUntil(inv.expires_at) ? `runs out ${pfUntil(inv.expires_at)}` : '';
        else if (state === 'used') {
            const who = (_pfProfilesCache.find(p => Number(p.id) === Number(inv.used_by)) || {}).name;
            when = `${who ? 'used by ' + who : 'used'} ${pfAgo(inv.used_at)}`.trim();
        } else if (state === 'revoked') when = `revoked ${pfAgo(inv.revoked_at)}`.trim();
        else when = `made ${pfAgo(inv.created_at)}`.trim();
        const row = pfEl('li', { class: 'pf-row' + (state === 'open' ? '' : ' is-quiet') }, [
            pfEl('div', { class: 'pf-row-main' }, [
                pfEl('span', { class: 'pf-row-title', text: inv.note || 'Invite link' }),
                pfEl('span', { class: 'pf-row-meta', text: [pfInvitePresetLine(inv.preset), when].filter(Boolean).join(' · ') }),
            ]),
            pfEl('span', { class: 'pf-state pf-state--' + state, text: PF_INVITE_STATE[state]() }),
        ]);
        if (state === 'open') {
            const more = pfEl('button', {
                type: 'button', class: 'pf-icon-btn', html: PF_ICONS.more,
                'aria-label': `More for ${inv.note || 'this invite'}`, 'aria-haspopup': 'menu', 'aria-expanded': 'false',
            });
            more.addEventListener('click', (e) => {
                e.stopPropagation();
                if (more.getAttribute('aria-expanded') === 'true') pfCloseMenus();
                else pfOpenMenu(more, [{ label: 'Revoke', danger: true, run: () => revokeInvite(inv) }]);
            });
            row.append(more);
        } else {
            row.append(pfEl('span', { class: 'pf-row-spacer', 'aria-hidden': 'true' }));
        }
        rows.append(row);
    });
    list.append(rows);
}

async function revokeInvite(inv) {
    const ok = await showConfirmDialog({
        title: 'Revoke this invite?',
        message: 'The link stops working. Anyone who already joined with it keeps their profile.',
        confirmText: 'Revoke',
        destructive: true,
    });
    if (!ok) return;
    try {
        const res = await fetch(`/api/profiles/invites/${inv.id}`, { method: 'DELETE' });
        const data = await pfReadJson(res);
        if (!res.ok || !data.success) throw new Error(data.error || "Couldn't revoke it");
        showToast('Invite revoked', 'info');
    } catch (e) {
        showToast(e.message || 'Connection error', 'error');
    }
    loadInviteList();
}

function openInviteCreator() {
    const modal = pfModal({
        title: __t('shell.invite.createTitle', 'Create an invite link'),
        subtitle: __t('shell.invite.createSub', 'Whoever opens it picks a name and joins following the template you choose here.'),
        size: 'small', layerClass: 'pf-layer--small',
    });
    let hours = 168;

    // what they start as (#2166): a template, fine-tuned per person later
    const templatePick = pfTemplatePicker({ label: __t('shell.invite.startAs', 'They start as') });
    const noteId = 'pf-invite-note-' + (++_pfUid);
    const note = pfEl('input', { type: 'text', id: noteId, class: 'pf-input', maxlength: '200', autocomplete: 'off', placeholder: __t('shell.invite.notePlaceholder', 'For Kim') });
    const expiry = pfEl('div', { class: 'pf-seg', role: 'group', 'aria-label': __t('shell.invite.runsOut', 'Runs out after') });
    const expiryButtons = PF_INVITE_EXPIRY.map(([h, label]) => {
        // labels are thunks so the text follows the language at render time; the
        // tests pass plain strings, so accept both
        const btn = pfEl('button', { type: 'button', text: typeof label === 'function' ? label() : label });
        btn.addEventListener('click', () => { hours = h; sync(); });
        expiry.append(btn);
        return [btn, h];
    });
    const error = pfEl('p', { class: 'pf-form-error', role: 'alert', 'aria-live': 'polite' });
    const form = pfEl('div', {}, [
        pfEl('div', { class: 'pf-section-title', text: __t('shell.invite.startAs', 'They start as') }), templatePick.box,
        pfEl('p', { class: 'pf-help', text: __t('shell.invite.fineTune', 'Fine-tune anything in their permissions once they join.') }),
        pfEl('div', { class: 'pf-field', style: 'margin-top:18px' }, [
            pfEl('label', { class: 'pf-label', for: noteId, text: __t('shell.invite.noteLabel', 'Note (optional)') }), note,
            pfEl('p', { class: 'pf-help', text: 'Only you see it, to tell your links apart.' }),
        ]),
        pfEl('div', { class: 'pf-field' }, [pfEl('span', { class: 'pf-label', text: __t('shell.invite.runsOut', 'Runs out after') }), expiry]),
        error,
    ]);
    modal.body.append(form);

    function sync() {
        expiryButtons.forEach(([btn, h]) => btn.setAttribute('aria-pressed', String(h === hours)));
    }
    sync();

    const cancel = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--quiet', text: __t('shell.common.cancel', 'Cancel'), onclick: () => modal.close() });
    const create = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--primary', text: __t('shell.invite.createButton', 'Create link') });
    create.addEventListener('click', async () => {
        error.textContent = '';
        const template = templatePick.value();
        if (!template) {
            error.textContent = 'Pick the template they start as.';
            return;
        }
        create.disabled = true;
        try {
            const res = await fetch('/api/profiles/invites', {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    preset: { template_id: template.id },
                    note: note.value.trim() || undefined,
                    expires_hours: hours,
                }),
            });
            const data = await pfReadJson(res);
            if (!res.ok || !data.success || !data.path) throw new Error(data.error || "Couldn't make the link");
            showResult(pfInviteUrl(data.path), data.expires_hours || hours);
            loadInviteList();
        } catch (e) {
            error.textContent = e.message || 'Connection error';
            create.disabled = false;
        }
    });
    note.addEventListener('keydown', (e) => { if (e.key === 'Enter') create.click(); });
    modal.foot.append(cancel, create);

    // the link is shown once: the server only keeps its hash
    function showResult(url, h) {
        modal.titleEl.textContent = __t('shell.invite.sendTitle', 'Send this link');
        const span = (PF_INVITE_EXPIRY.find(([x]) => x === h) || [0, () => `${h} ${__t('shell.invite.hours', 'hours')}`])[1]();
        modal.subEl.textContent = __t('shell.invite.sendSub', 'It works once and runs out in {{span}}. You won\'t see it again after closing this.', { span });
        modal.subEl.style.display = '';
        modal.body.innerHTML = '';
        const field = pfEl('input', { type: 'text', class: 'pf-input pf-link-field', readonly: true, value: url, 'aria-label': __t('shell.invite.linkAria', 'Invite link'), spellcheck: 'false' });
        field.addEventListener('focus', () => field.select());
        const copy = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--primary', text: __t('shell.common.copy', 'Copy') });
        copy.addEventListener('click', async () => {
            let copied = false;
            try {
                if (navigator.clipboard && window.isSecureContext) {
                    await navigator.clipboard.writeText(url);
                    copied = true;
                }
            } catch (e) { /* fall through */ }
            if (!copied) {
                field.focus();
                field.select();
                try { copied = document.execCommand('copy'); } catch (e) { copied = false; }
            }
            if (copied) {
                copy.textContent = 'Copied';
                setTimeout(() => { copy.textContent = __t('shell.common.copy', 'Copy'); }, 1800);
            } else {
                showToast('Select the link and copy it', 'info');
            }
        });
        modal.body.append(pfEl('div', { class: 'pf-link-row' }, [field, copy]));
        modal.foot.innerHTML = '';
        const done = pfEl('button', { type: 'button', class: 'pf-btn', text: __t('shell.common.done', 'Done'), onclick: () => modal.close() });
        modal.foot.append(done);
        setTimeout(() => copy.focus(), 0);
    }

    modal.open(() => note);
    templatePick.ready.then(() => templatePick.focus());
}

// ── Activity: the admin log ────────────────────────────────────────────

const PF_AUDIT_PAGE = 30;
let _pfAuditOffset = 0;

// "Boulder reset Kim's PIN". their own things read as "their".
function pfAuditSentence(entry) {
    const actor = entry.actor_name || 'Someone';
    const self = entry.target_id != null && Number(entry.target_id) === Number(entry.actor_id);
    const target = entry.target_name || 'a profile';
    const theirs = self ? 'their' : `${target}'s`;
    switch (entry.action) {
        case 'profile_created': return `${actor} added ${target}`;
        case 'profile_updated': {
            const what = pfAuditFields(entry.detail);
            return self ? `${actor} changed their ${what}` : `${actor} changed ${theirs} ${what}`;
        }
        case 'profile_deleted': return `${actor} deleted ${target}`;
        case 'pin_reset': return self ? `${actor} changed their PIN` : `${actor} reset ${theirs} PIN`;
        case 'pin_removed': return `${actor} removed ${theirs} PIN`;
        case 'password_set': return `${actor} set ${theirs} login password`;
        case 'admin_granted': return `${actor} made ${target} an admin`;
        case 'admin_revoked': return `${actor} took admin away from ${target}`;
        case 'signed_out_everywhere': return self ? `${actor} signed out their other devices` : `${actor} signed ${target} out everywhere`;
        case 'invite_created': return `${actor} made an invite link`;
        case 'invite_revoked': return `${actor} revoked an invite link`;
        case 'invite_used': return `${entry.target_name || actor} joined with an invite link`;
        case 'avatar_changed': return `${actor} changed ${theirs} picture`;
        case 'profile_disabled': return `${actor} turned ${theirs} profile off`;
        case 'profile_enabled': return `${actor} turned ${theirs} profile back on`;
        case 'features_changed': return `${actor} changed what ${target} sees`;
        case 'feature_defaults_changed': return `${actor} changed what new profiles see`;
        case 'side_turned_off': return `${actor} turned ${entry.target_name} off for everyone`;
        case 'side_turned_on': return `${actor} turned ${entry.target_name} back on`;
        case 'device_signed_out': {
            // the device's label rides in detail when the server keeps it
            const where = entry.detail ? ` on ${entry.detail}` : ' on one device';
            return self ? `${actor} signed out one of their devices` : `${actor} signed ${target} out${where}`;
        }
        default: return `${actor}: ${String(entry.action || '').replace(/_/g, ' ')}`;
    }
}

// the changed fields, in plain words: "access and request limit"
function pfAuditFields(detail) {
    const words = {
        name: 'name', avatar_color: 'picture', avatar_url: 'picture', home_page: 'home page',
        allowed_sides: 'access', allowed_pages: 'access', can_download: 'download rights',
        hide_explicit: 'content limits', max_rating: 'content limits',
        request_limit: 'request limit', request_limit_days: 'request limit',
        library: 'library', library_mode: 'library', library_root: 'library', is_admin: 'admin rights',
    };
    const out = [];
    String(detail || '').split(',').map(s => s.trim()).filter(Boolean).forEach(field => {
        const word = words[field] || field.replace(/_/g, ' ');
        if (!out.includes(word)) out.push(word);
    });
    if (!out.length) return 'profile';
    if (out.length === 1) return out[0];
    if (out.length > 3) return out.slice(0, 3).join(', ') + ' and more';
    return out.slice(0, -1).join(', ') + ' and ' + out[out.length - 1];
}

async function loadAuditList(reset = false) {
    const list = document.getElementById('pf-audit-list');
    if (!list) return;
    if (reset) { _pfAuditOffset = 0; list.innerHTML = ''; }
    list.querySelector('.pf-more-row')?.remove();
    let entries;
    try {
        const res = await fetch(`/api/profiles/audit?limit=${PF_AUDIT_PAGE}&offset=${_pfAuditOffset}`);
        const data = await pfReadJson(res);
        if (!res.ok || !data.success) throw new Error(data.error || '');
        entries = data.entries || [];
    } catch (e) {
        list.append(pfEl('p', { class: 'pf-form-error', text: "Couldn't load the activity. Check the connection and try again." }));
        return;
    }
    let rows = list.querySelector('.pf-rows');
    if (!rows) {
        if (!entries.length) {
            list.append(pfEl('div', { class: 'pf-empty' }, [
                pfEl('strong', { text: 'Nothing yet' }),
                pfEl('span', { text: 'Profile changes, PIN resets and invites show up here.' }),
            ]));
            return;
        }
        rows = pfEl('ul', { class: 'pf-rows pf-rows--log' });
        list.append(rows);
    }
    entries.forEach(entry => {
        rows.append(pfEl('li', { class: 'pf-row pf-row--log' }, [
            pfEl('span', { class: 'pf-row-title', text: pfAuditSentence(entry) }),
            pfEl('span', { class: 'pf-row-meta', text: pfAgo(entry.created_at), title: entry.created_at ? entry.created_at + ' UTC' : null }),
        ]));
    });
    _pfAuditOffset += entries.length;
    if (entries.length === PF_AUDIT_PAGE) {
        const more = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--quiet', text: 'Load more' });
        more.addEventListener('click', () => { more.disabled = true; loadAuditList(false); });
        list.append(pfEl('div', { class: 'pf-more-row' }, more));
    }
}

async function resetProfilePin(p) {
    const ok = await showConfirmDialog({
        title: `Reset ${p.name}'s PIN?`,
        message: `${p.name} can open their profile without a PIN until they set a new one.`,
        confirmText: 'Reset PIN',
    });
    if (!ok) return;
    try {
        const res = await fetch(`/api/profiles/${p.id}/set-pin`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ pin: '' }),
        });
        const data = await pfReadJson(res);
        if (!res.ok || !data.success) throw new Error(data.error || "Couldn't reset the PIN");
        try { localStorage.removeItem(_pfPinLengthKey(p.id)); } catch (e) { /* ignore */ }
        showToast(`${p.name}'s PIN is reset`, 'success');
        loadProfileManageList();
    } catch (e) {
        showToast(e.message || 'Connection error', 'error');
    }
}

// every browser signed in as this profile loses it. yourself: this one stays.
async function signOutProfileEverywhere(p) {
    const isSelf = !!(currentProfile && currentProfile.id === p.id);
    const ok = await showConfirmDialog(isSelf ? {
        title: 'Sign out other devices?',
        message: 'Every other browser and phone signed in as you goes back to the profile picker. This one stays signed in.',
        confirmText: 'Sign out others',
    } : {
        title: `Sign ${p.name} out everywhere?`,
        message: `Every browser and phone signed in as ${p.name} goes back to the profile picker. Nothing else changes.`,
        confirmText: 'Sign out',
    });
    if (!ok) return false;
    try {
        const res = await fetch(`/api/profiles/${p.id}/sign-out-everywhere`, { method: 'POST' });
        const data = await pfReadJson(res);
        if (!res.ok || !data.success) throw new Error(data.error || "Couldn't sign out");
        // self: the server kept THIS browser signed in under the new epoch —
        // re-handshake so the socket isn't dropped as revoked (#1837)
        if (isSelf) pfReconnectSocket();
        showToast(isSelf ? 'Other devices are signed out' : `${p.name} is signed out everywhere`, 'success');
        return true;
    } catch (e) {
        showToast(e.message || 'Connection error', 'error');
        return false;
    }
}

// off keeps everything but nobody gets in. turning it back on just opens the door again.
async function setProfileDisabled(p, off) {
    if (off) {
        const ok = await showConfirmDialog({
            title: `Turn off ${p.name}'s profile?`,
            message: `Everything of theirs is kept, but nobody can open it until you turn it back on. Anyone using it right now is signed out.`,
            confirmText: 'Turn off',
            destructive: true,
        });
        if (!ok) return;
    }
    try {
        const res = await fetch(`/api/profiles/${p.id}`, {
            method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ disabled: !!off }),
        });
        const data = await pfReadJson(res);
        if (!res.ok || !data.success) throw new Error(data.error || "Couldn't change it");
        showToast(off ? `${p.name}'s profile is off` : `${p.name}'s profile is back on`, off ? 'info' : 'success');
    } catch (e) {
        showToast(e.message || 'Connection error', 'error');
    }
    loadProfileManageList();
}

// every browser signed in as someone, and a way to sign one out
function openProfileDevices(p) {
    pfCloseMenus(false);
    const isSelf = !!(currentProfile && currentProfile.id === p.id);
    const modal = pfModal({
        title: isSelf ? 'Your devices' : `${p.name}'s devices`,
        subtitle: 'Browsers and phones signed in right now.',
        size: 'small', layerClass: 'pf-layer--small',
    });
    const list = pfEl('div', { class: 'pf-devices', 'aria-live': 'polite' });
    modal.body.append(list);

    const everywhere = pfEl('button', {
        type: 'button', class: 'pf-btn pf-btn--quiet', style: 'margin-right:auto',
        text: isSelf ? 'Sign out other devices' : 'Sign out everywhere',
    });
    everywhere.addEventListener('click', async () => {
        everywhere.disabled = true;
        if (await signOutProfileEverywhere(p)) await load();
        everywhere.disabled = false;
    });
    const done = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--primary', text: __t('shell.common.done', 'Done'), onclick: () => modal.close() });
    modal.foot.append(everywhere, done);

    async function load() {
        let devices;
        try {
            const res = await fetch(`/api/profiles/${p.id}/devices`);
            const data = await pfReadJson(res);
            if (!res.ok || !data.success) throw new Error(data.error || '');
            devices = data.devices || [];
        } catch (e) {
            list.innerHTML = '';
            list.append(pfEl('p', { class: 'pf-form-error', text: "Couldn't load the devices. Check the connection and try again." }));
            return;
        }
        list.innerHTML = '';
        if (!devices.length) {
            list.append(pfEl('div', { class: 'pf-empty' }, [
                pfEl('strong', { text: 'Nowhere right now' }),
                pfEl('span', { text: 'A browser shows up here once it opens this profile.' }),
            ]));
            return;
        }
        const rows = pfEl('ul', { class: 'pf-rows' });
        devices.forEach(d => {
            const label = d.label || 'A browser';
            const seen = pfAgo(d.last_seen);
            const out = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--quiet pf-btn--sm', text: 'Sign out', 'aria-label': `Sign out ${label}` });
            out.addEventListener('click', () => revoke(d, label, out));
            rows.append(pfEl('li', { class: 'pf-row pf-row--device' }, [
                pfEl('div', { class: 'pf-row-main' }, [
                    pfEl('span', { class: 'pf-row-title' }, [
                        label,
                        d.current ? pfEl('span', { class: 'pf-state pf-state--open pf-device-here', text: 'This device' }) : null,
                    ]),
                    pfEl('span', { class: 'pf-row-meta' }, [
                        seen ? `Last seen ${seen}` : 'Signed in',
                        d.ip ? pfEl('span', { class: 'pf-device-ip', text: ' · ' + d.ip }) : null,
                    ]),
                ]),
                out,
            ]));
        });
        list.append(rows);
    }

    async function revoke(d, label, btn) {
        const ok = await showConfirmDialog(d.current ? {
            title: 'Sign out this device?',
            message: 'This browser goes back to the profile picker.',
            confirmText: 'Sign out',
        } : {
            title: `Sign out ${label}?`,
            message: `It goes back to the profile picker the next time it does anything. Other devices stay signed in.`,
            confirmText: 'Sign out',
        });
        if (!ok) return;
        btn.disabled = true;
        try {
            const res = await fetch(`/api/profiles/${p.id}/devices/${encodeURIComponent(d.id)}`, { method: 'DELETE' });
            const data = await pfReadJson(res);
            if (!res.ok || !data.success) throw new Error(data.error || "Couldn't sign it out");
            if (d.current) { window.location.reload(); return; }
            showToast(`${label} is signed out`, 'success');
            await load();
        } catch (e) {
            btn.disabled = false;
            showToast(e.message || 'Connection error', 'error');
        }
    }

    list.append(pfEl('p', { class: 'pf-help', text: 'Loading…' }));
    modal.open(done);
    load();
}

async function deleteProfile(p) {
    const ok = await showConfirmDialog({
        title: `Delete ${p.name}?`,
        message: 'Their wishlist, watchlist, history and connected accounts go with them. Open issues they reported stay with you.',
        confirmText: 'Delete',
        destructive: true,
    });
    if (!ok) return;
    try {
        const res = await fetch(`/api/profiles/${p.id}`, { method: 'DELETE' });
        const data = await pfReadJson(res);
        if (!res.ok || !data.success) throw new Error(data.error || `Couldn't delete ${p.name}`);
        showToast(`${p.name} is deleted`, 'success');
    } catch (e) {
        showToast(e.message || 'Connection error', 'error');
    }
    loadProfileManageList();
}

// a login password for someone else (login mode's sign-in, not the pin)
function openProfilePasswordModal(p) {
    const modal = pfModal({
        title: `${p.name}'s login password`,
        subtitle: window.__soulsyncOidcOnly
            ? 'Sign-in is OIDC only right now, so this is kept but only works once OIDC-only is turned off.'
            : 'Used to sign in when login mode is on. The PIN is separate.',
        size: 'small', layerClass: 'pf-layer--small',
    });
    const pw = pfEl('input', { type: 'password', class: 'pf-input', autocomplete: 'new-password', maxlength: '200', 'aria-label': 'New password', placeholder: 'New password' });
    const confirm = pfEl('input', { type: 'password', class: 'pf-input', autocomplete: 'new-password', maxlength: '200', 'aria-label': 'Confirm password', placeholder: 'Confirm password', style: 'margin-top:10px' });
    const error = pfEl('p', { class: 'pf-form-error', role: 'alert', 'aria-live': 'polite' });
    modal.body.append(pfEl('div', { class: 'pf-field' }, [pw, confirm]), error);

    const post = async (password) => {
        const res = await fetch(`/api/profiles/${encodeURIComponent(p.id)}/set-password`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ password }),
        });
        const data = await pfReadJson(res);
        if (!res.ok || !data.success) throw new Error(data.error || "Couldn't save the password");
        // own password changed: this browser stays signed in under a new
        // epoch — re-handshake so the socket isn't dropped as revoked (#1837)
        if (currentProfile && currentProfile.id === p.id) pfReconnectSocket();
    };
    if (p.has_password) {
        const remove = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--quiet', text: 'Remove password', style: 'margin-right:auto' });
        remove.addEventListener('click', async () => {
            remove.disabled = true;
            try { await post(''); modal.close(); showToast('Login password removed', 'info'); loadProfileManageList(); }
            catch (e) { error.textContent = e.message; remove.disabled = false; }
        });
        modal.foot.append(remove);
    }
    const cancel = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--quiet', text: __t('shell.common.cancel', 'Cancel'), onclick: () => modal.close() });
    const save = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--primary', text: 'Save password' });
    save.addEventListener('click', async () => {
        error.textContent = '';
        if (pw.value.length < 4) { error.textContent = 'Use at least 4 characters'; pw.focus(); return; }
        if (pw.value !== confirm.value) { error.textContent = "The passwords don't match"; confirm.focus(); return; }
        save.disabled = true;
        try { await post(pw.value); modal.close(); showToast(`Login password set for ${p.name}`, 'success'); loadProfileManageList(); }
        catch (e) { error.textContent = e.message; save.disabled = false; }
    });
    confirm.addEventListener('keydown', (e) => { if (e.key === 'Enter') save.click(); });
    modal.foot.append(cancel, save);
    modal.open(pw);
}

// set a pin on your own profile (the manage sheet's nudge)
function openProfilePinModal(p) {
    const modal = pfModal({ title: 'Add a PIN', subtitle: `${PROFILE_PIN_MIN} to ${PROFILE_PIN_MAX} digits. You'll type it when you open your profile.`, size: 'small', layerClass: 'pf-layer--small' });
    const pin = pfEl('input', { type: 'password', class: 'pf-input', inputmode: 'numeric', autocomplete: 'new-password', maxlength: String(PROFILE_PIN_MAX), 'aria-label': 'New PIN', placeholder: 'New PIN' });
    const confirm = pfEl('input', { type: 'password', class: 'pf-input', inputmode: 'numeric', autocomplete: 'new-password', maxlength: String(PROFILE_PIN_MAX), 'aria-label': 'Confirm PIN', placeholder: 'Confirm PIN', style: 'margin-top:10px' });
    const error = pfEl('p', { class: 'pf-form-error', role: 'alert', 'aria-live': 'polite' });
    modal.body.append(pfEl('div', { class: 'pf-field' }, [pin, confirm]), error);
    const save = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--primary', text: 'Save PIN' });
    save.addEventListener('click', async () => {
        const problem = profilePinError(pin.value);
        if (problem) { error.textContent = problem; pin.focus(); return; }
        if (pin.value !== confirm.value) { error.textContent = "The PINs don't match"; confirm.focus(); return; }
        save.disabled = true;
        try {
            const res = await fetch(`/api/profiles/${p.id}/set-pin`, {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ pin: pin.value }),
            });
            const data = await pfReadJson(res);
            if (!res.ok || !data.success) throw new Error(data.error || "Couldn't save the PIN");
            if (currentProfile && currentProfile.id === p.id) currentProfile.has_pin = true;
            modal.close();
            showToast('PIN saved', 'success');
            loadProfileManageList();
        } catch (e) {
            error.textContent = e.message || 'Connection error';
            save.disabled = false;
        }
    });
    confirm.addEventListener('keydown', (e) => { if (e.key === 'Enter') save.click(); });
    modal.foot.append(pfEl('button', { type: 'button', class: 'pf-btn pf-btn--quiet', text: __t('shell.common.cancel', 'Cancel'), onclick: () => modal.close() }), save);
    modal.open(pin);
}

// ── The profile editor: add, edit someone, or edit yourself ───────────
// add is two steps (who, then what they can do); edit shows the same two
// as tabs. kids and teen also set the content limits below.

const PROFILE_PRESETS = [
    { id: 'adult', name: 'Adult', desc: 'Music and movies, downloads anything', sides: 'both', can_download: true, hide_explicit: false, max_rating: '' },
    { id: 'teen', name: 'Teen', desc: 'Movies up to PG-13, asks before downloading', sides: 'both', can_download: false, hide_explicit: false, max_rating: 'PG-13' },
    { id: 'kids', name: 'Kids', desc: 'Clean music, movies up to PG, asks first', sides: 'both', can_download: false, hide_explicit: true, max_rating: 'PG' },
    { id: 'guest', name: 'Guest', desc: 'Listens to music, nothing else', sides: 'music', can_download: false, hide_explicit: false, max_rating: '' },
];

// templates (#2166): what a new person starts from. one radio card per
// template, the sign-up template picked first. `ready` settles once the list
// is in (or failed: then value() is null and the box says so)
function pfTemplatePicker({ label = __t('shell.profile.startFrom', 'Start from') } = {}) {
    const box = pfEl('div', { class: 'pf-presets', role: 'radiogroup', 'aria-label': label });
    box.append(pfEl('p', { class: 'pf-help', text: 'Loading templates…' }));
    let picked = null;
    let list = [];
    const buttons = [];
    function sync() {
        buttons.forEach(([btn, t]) => {
            const on = picked != null && t.id === picked.id;
            btn.setAttribute('aria-checked', String(on));
            btn.tabIndex = on ? 0 : -1;
        });
    }
    const ready = fetch('/api/permissions/templates', { headers: { Accept: 'application/json' } })
        .then(pfReadJson)
        .then((d) => {
            if (!d || !d.success || !Array.isArray(d.templates) || !d.templates.length) throw new Error('none');
            list = d.templates;
            box.innerHTML = '';
            list.forEach((t) => {
                const n = Array.isArray(t.followers) ? t.followers.length : 0;
                const desc = t.description || (n ? `${n} ${n === 1 ? 'person follows' : 'people follow'} it` : '');
                const btn = pfEl('button', { type: 'button', class: 'pf-preset', role: 'radio', 'data-template-id': String(t.id) }, [
                    pfEl('span', { class: 'pf-preset-name', text: t.name }),
                    desc ? pfEl('span', { class: 'pf-preset-desc', text: desc }) : null,
                ]);
                btn.addEventListener('click', () => { picked = t; sync(); });
                btn.addEventListener('keydown', (e) => {
                    const i = buttons.findIndex(([b]) => b === btn);
                    let next = -1;
                    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = (i + 1) % buttons.length;
                    else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = (i - 1 + buttons.length) % buttons.length;
                    if (next < 0) return;
                    e.preventDefault();
                    picked = buttons[next][1];
                    sync();
                    buttons[next][0].focus();
                });
                box.append(btn);
                buttons.push([btn, t]);
            });
            picked = list.find((t) => t.id === d.signup_template_id) || list[0];
            sync();
            return true;
        })
        .catch(() => {
            box.innerHTML = '';
            box.append(pfEl('p', { class: 'pf-form-error', text: "Couldn't load the templates. Close this and try again." }));
            return false;
        });
    return { box, ready, value: () => picked, focus: () => { const on = buttons.find(([, t]) => picked && t.id === picked.id); if (on) on[0].focus(); } };
}

// which preset a profile's settings line up with, if any
function pfPresetOf(p) {
    if (!p || p.is_admin) return null;
    const sides = _pfSidesOf(p);
    const dl = !pfNoDownloads(p);
    const explicit = !!p.hide_explicit;
    const rating = p.max_rating || '';
    return PROFILE_PRESETS.find(x => x.sides === sides && x.can_download === dl
        && x.hide_explicit === explicit && x.max_rating === rating) || null;
}

// the quiet kids & limits line on a card: "Kids · up to PG · 5 requests/week"
function pfLimitsLine(p) {
    if (!p || p.is_admin) return '';
    const bits = [];
    const preset = pfPresetOf(p);
    if (preset && (preset.id === 'kids' || preset.id === 'teen')) bits.push(preset.name);
    if (p.hide_explicit && !(preset && preset.id === 'kids')) bits.push('clean music');
    if (p.max_rating) bits.push(`up to ${p.max_rating}`);
    const limit = pfLimitText(p.request_limit, p.request_limit_days);
    if (limit) bits.push(limit);
    return bits.join(' · ');
}

// ── what a profile sees (#2157) ────────────────────────────────────────
// the same list and presets as Customize (core/ui_features.py), set by an
// admin for someone else or for new profiles, with a lock. it hides, it never
// grants: what they can open is still the page list above.

// the switches worth showing a profile with these sides and pages. mirrors
// ui_features.offered so the list follows the form before it's saved
function pfFeaturesOffered(features, sides, allowedPages) {
    const out = (features || []).filter(f => {
        // charts and news ride on discover's permission, checked below
        if (f.parent) return true;
        // a video-only profile can't hide its only side
        if (f.id === 'video' && sides === 'video') return false;
        const pages = f.pages.filter(pg => sides === 'both' || profilePageSide(pg) === sides);
        if (f.pages.length && !pages.length) return false;
        if (!f.pages.length && sides === 'video') return false;   // music videos live in music search
        if (Array.isArray(allowedPages) && pages.length && !pages.some(pg => allowedPages.includes(pg))) return false;
        return true;
    }).map(f => f.id);
    const parentOf = Object.fromEntries((features || []).filter(f => f.parent).map(f => [f.id, f.parent]));
    return out.filter(id => !parentOf[id] || out.includes(parentOf[id]));
}

// "Simple, locked" / "Everything" / "3 parts hidden"
function pfFeaturesLine(payload, off, locked) {
    const list = off || [];
    const preset = ((payload && payload.presets) || []).find(pr => pr.off.length === list.length && pr.off.every(x => list.includes(x)));
    const what = preset ? preset.label : `${list.length} ${list.length === 1 ? 'part' : 'parts'} hidden`;
    return locked ? `${what}, locked` : what;
}

// presets, one switch per part, and the lock. fst holds {off, locked} and
// gets dirty on any change, offDirty / lockDirty say which half (#2164);
// offered() says which switches show right now
function pfFeatureChooser(payload, fst, { offered = null, lockTitle = 'Lock it', lockDesc = '', onChange = null } = {}) {
    const box = pfEl('div');
    const changed = (redraw, half = 'off') => {
        fst.dirty = true;
        if (half === 'lock') fst.lockDirty = true; else fst.offDirty = true;
        if (redraw) render();
        if (onChange) onChange();
    };
    function render() {
        box.innerHTML = '';
        const presets = pfEl('div', { class: 'pf-presets pf-presets--2', role: 'radiogroup', 'aria-label': __t('shell.profile.startFrom', 'Start from') });
        (payload.presets || []).forEach(pr => {
            const same = pr.off.length === fst.off.length && pr.off.every(x => fst.off.includes(x));
            const btn = pfEl('button', { type: 'button', class: 'pf-preset', role: 'radio', 'aria-checked': String(same) }, [
                pfEl('span', { class: 'pf-preset-name', text: pr.label }),
                pfEl('span', { class: 'pf-preset-desc', text: pr.desc }),
            ]);
            btn.addEventListener('click', () => { fst.off = pr.off.slice(); changed(true); });
            presets.append(btn);
        });
        box.append(presets);
        const shown = typeof offered === 'function' ? offered() : null;
        (payload.groups || []).forEach(group => {
            const rows = (payload.features || []).filter(f => f.group === group.id
                && (!shown || shown.includes(f.id))
                // the video side's own switches mean nothing while it's off,
                // same for charts and news while discover is
                && !(f.group === 'video' && fst.off.includes('video'))
                && !(f.parent && fst.off.includes(f.parent)));
            if (!rows.length) return;
            box.append(pfEl('div', { class: 'pf-pages-group', text: group.label }));
            box.append(pfEl('div', { class: 'pf-group' }, rows.map(f => pfSwitch({
                title: f.label, desc: f.desc, checked: !fst.off.includes(f.id),
                onChange: (on) => {
                    fst.off = on ? fst.off.filter(x => x !== f.id) : fst.off.concat(f.id);
                    // a parent's switch redraws, its children come and go with it
                    changed(f.id === 'video' || (payload.features || []).some(c => c.parent === f.id));
                },
            }).row)));
        });
        const lock = pfSwitch({ title: lockTitle, desc: lockDesc, checked: fst.locked, onChange: (on) => { fst.locked = on; changed(false, 'lock'); } });
        box.append(pfEl('div', { class: 'pf-group', style: 'margin-top:12px' }, lock.row));
    }
    render();
    return { box, render };
}

// what new profiles see, and every profile that never picked its own
async function openFeatureDefaults(onSaved = null) {
    const modal = pfModal({
        title: 'What new profiles see',
        subtitle: 'Every profile that never picked its own follows this too. Admins always choose their own.',
        layerClass: 'pf-layer--small',
    });
    const error = pfEl('p', { class: 'pf-form-error', role: 'alert', 'aria-live': 'polite' });
    const cancel = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--quiet', text: __t('shell.common.cancel', 'Cancel'), onclick: () => modal.close() });
    const save = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--primary', text: 'Save', disabled: true });
    modal.foot.append(cancel, save);
    modal.open();
    let payload;
    try {
        const res = await fetch('/api/profiles/feature-defaults');
        payload = await pfReadJson(res);
        if (!res.ok || !payload.success) throw new Error(payload.error || "Couldn't load it");
    } catch (e) {
        modal.body.append(pfEl('p', { class: 'pf-form-error', text: e.message || 'Connection error' }));
        return;
    }
    const fst = { off: (payload.off || []).slice(), locked: !!payload.locked, dirty: false, reset: false };
    const chooser = pfFeatureChooser(payload, fst, {
        lockTitle: 'Lock it',
        lockDesc: "They see this, can't change it and don't get Customize. Anything they picked before is set aside. You still can, from their profile.",
    });
    modal.body.append(chooser.box, error);
    save.disabled = false;
    save.addEventListener('click', async () => {
        error.textContent = '';
        save.disabled = true;
        try {
            const res = await fetch('/api/profiles/feature-defaults', {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ off: fst.off, locked: fst.locked }),
            });
            const data = await pfReadJson(res);
            if (!res.ok || !data.success) throw new Error(data.error || "That didn't save");
            modal.close();
            showToast('Saved', 'success');
            if (onSaved) onSaved(data);
        } catch (e) {
            error.textContent = e.message || 'Connection error';
            save.disabled = false;
        }
    });
}

// the page checklist, shared by the editor and the invite modal. st holds
// sides and allowed_pages; every box ticked means "all pages" (null), which
// also covers pages added later.
function pfPagePicker(st, onChange = null) {
    const box = pfEl('div');
    let boxes = [];
    const read = () => {
        const shown = boxes.filter(cb => cb.checked).map(cb => cb.value);
        if (shown.length === boxes.length) { st.allowed_pages = null; return; }
        // pages of a side that's off keep whatever they were
        const hiddenKept = (st.allowed_pages || []).filter(id => !_pfSidesAllow(st.sides, profilePageSide(id)));
        st.allowed_pages = shown.concat(hiddenKept);
    };
    const render = () => {
        box.innerHTML = '';
        boxes = [];
        const allowed = st.allowed_pages ? new Set(st.allowed_pages) : null;
        PROFILE_PAGE_GROUPS.forEach(group => {
            if (!_pfSidesAllow(st.sides, group.side)) return;
            box.append(pfEl('div', { class: 'pf-pages-group', text: group.label }));
            const grid = pfEl('div', { class: 'pf-pages' });
            group.pages.forEach(pageId => {
                const cb = pfEl('input', { type: 'checkbox', value: pageId });
                cb.checked = allowed ? allowed.has(pageId) : true;
                cb.addEventListener('change', () => { read(); if (onChange) onChange(); });
                boxes.push(cb);
                grid.append(pfEl('label', {}, [cb, _pfPlainPageLabel(pageId)]));
            });
            box.append(grid);
        });
        box.append(pfEl('p', { class: 'pf-help', text: 'Help and Issues are always there.' }));
    };
    render();
    return { box, render };
}

// the request limit row: how many, and per what. st holds request_limit,
// request_limit_days and can_download (the words change with it).
function pfLimitRow(st) {
    const limitId = 'pf-limit-' + (++_pfUid);
    const limitSelect = pfEl('select', { class: 'pf-input pf-input--compact', id: limitId, 'aria-describedby': limitId + '-desc' });
    limitSelect.append(pfEl('option', { value: '0', text: 'Off' }));
    for (let n = 1; n <= 20; n++) limitSelect.append(pfEl('option', { value: String(n), text: String(n) }));
    // a limit set some other way (the api takes up to 1000) still shows
    if (st.request_limit > 20) limitSelect.append(pfEl('option', { value: String(st.request_limit), text: String(st.request_limit) }));
    const periodSelect = pfEl('select', { class: 'pf-input pf-input--compact', 'aria-label': 'Per' });
    PROFILE_LIMIT_PERIODS.forEach(([d, label]) => periodSelect.append(pfEl('option', { value: String(d), text: 'per ' + label })));
    const desc = pfEl('span', { class: 'pf-switch-desc', id: limitId + '-desc' });
    const row = pfEl('div', { class: 'pf-action-row' }, [
        pfEl('span', { class: 'pf-switch-text' }, [
            pfEl('label', { class: 'pf-switch-title', for: limitId, text: 'Request limit' }),
            desc,
        ]),
        pfEl('span', { class: 'pf-select-pair' }, [limitSelect, periodSelect]),
    ]);
    const sync = () => {
        limitSelect.value = String(st.request_limit);
        periodSelect.value = String(st.request_limit_days);
        periodSelect.style.display = st.request_limit > 0 ? '' : 'none';
        desc.textContent = st.can_download
            ? 'Only counts when they ask first. Downloads without asking are never capped.'
            : 'How many things they can ask for. An album or a movie is one ask.';
    };
    limitSelect.addEventListener('change', () => { st.request_limit = parseInt(limitSelect.value, 10) || 0; sync(); });
    periodSelect.addEventListener('change', () => { st.request_limit_days = parseInt(periodSelect.value, 10) || 7; });
    sync();
    return { row, sync };
}

async function openProfileEditor({ mode = 'create', profile = null, identityOnly = false } = {}) {
    pfCloseMenus(false);
    const me = currentProfile;
    if (!me) return;
    if (mode === 'self') profile = { ...me, ...(_pfProfilesCache.find(p => p.id === me.id) || {}) };
    const isCreate = mode === 'create';
    const isSelf = mode === 'self';
    const adminEditsOther = !isCreate && !isSelf && !!me.is_admin;
    const p = profile || {};
    // what someone can do lives in the person editor sheet now (#2166).
    // this editor keeps who they are, the PIN and the library folder, and
    // the sheet sends people here for those (identityOnly). no sheet (the
    // react bundle didn't load): the old editor below still has every field
    if (adminEditsOther && !identityOnly && typeof window.openPersonEditor === 'function'
        && window.openPersonEditor(p.id)) return;
    const permsElsewhere = adminEditsOther && identityOnly && typeof window.openPersonEditor === 'function';
    const loginMode = _pfManageState ? _pfManageState.loginMode : profileLoginMode;
    const librarySupported = _pfManageState ? _pfManageState.librarySupported : true;
    const libraryAvailable = _pfManageState ? _pfManageState.libraryAvailable !== false : true;
    const libraryReason = _pfManageState ? _pfManageState.libraryReason || '' : '';
    const libraryHint = _pfManageState
        ? _pfManageState.libraryHint.replace('<name>', (p.name || 'profile').toLowerCase().replace(/[^a-z0-9]+/g, '-'))
        : '';

    // everything the form edits, in one place
    const st = {
        name: p.name || '',
        avatar_color: p.avatar_color || PROFILE_COLORS[0][0],
        avatar_url: p.avatar_url || '',
        avatarKind: p.avatar_url ? 'image' : 'initials',
        is_admin: !!p.is_admin,
        sides: isCreate ? 'both' : _pfSidesOf({ ...p, is_admin: false }),
        can_download: isCreate ? true : !pfNoDownloads({ ...p, is_admin: false }),
        allowed_pages: Array.isArray(p.allowed_pages) ? normalizeProfilePageList(p.allowed_pages).slice() : null,
        home_page: p.home_page ? normalizeProfilePageId(p.home_page) : '',
        pinOn: !!p.has_pin,
        pin: '',
        password: '',
        library_mode: p.library_mode === 'own' ? 'own' : 'shared',
        library_root: p.library_root || libraryHint || '',
        preset: isCreate ? 'adult' : null,
        hide_explicit: !!p.hide_explicit,
        max_rating: PROFILE_RATINGS.includes(p.max_rating) ? p.max_rating : '',
        request_limit: Math.max(0, parseInt(p.request_limit, 10) || 0),
        request_limit_days: PROFILE_LIMIT_PERIODS.some(([d]) => d === Number(p.request_limit_days)) ? Number(p.request_limit_days) : 7,
        // an uploaded picture waits here until the profile exists
        avatarFile: null,
        avatarPreview: '',
        avatarRemoveUpload: false,
        openAsMe: !!(isSelf && pfOpenAsProfileId() === me.id),
    };
    const original = { ...st };

    // what shows for them (#2157), filled once it loads
    let featureState = null;
    // add: the template they start from (#2166)
    let templatePick = null;
    let featureChooser = null;

    const title = isCreate ? __t('shell.profile.addTitle', 'Add a profile') : isSelf ? __t('shell.profile.selfTitle', 'Your profile') : `${__t('shell.profile.editTitle', 'Edit')} ${p.name}`;
    // from the sheet, closing comes back to it
    const modal = pfModal({
        title, size: '', layerClass: 'pf-layer--editor', dismissable: false,
        onClose: permsElsewhere ? () => setTimeout(() => window.openPersonEditor(p.id), 0) : null,
    });
    const stepIds = ['identity', 'access'];
    const startFrom = __t('shell.profile.startFrom', 'Start from');
    const stepNames = isSelf
      ? [__t('shell.profile.stepProfile', 'Profile'), __t('shell.profile.stepSignIn', 'Sign-in')]
      : permsElsewhere
        ? [__t('shell.profile.who', 'Who'), __t('shell.profile.stepPinLibrary', 'PIN & library')]
        : isCreate
          ? [__t('shell.profile.who', 'Who'), startFrom]
          : [__t('shell.profile.who', 'Who'), __t('shell.profile.stepAccess', 'Access')];
    let step = 0;
    let furthest = isCreate ? 0 : 1;

    // step tabs
    const tabs = pfEl('div', { class: 'pf-steps', role: 'tablist' });
    const tabButtons = stepNames.map((name, i) => {
        const tab = pfEl('button', { type: 'button', class: 'pf-step', role: 'tab', text: (isCreate ? `${i + 1}. ` : '') + name });
        tab.addEventListener('click', () => { if (i <= furthest) goTo(i); });
        tabs.append(tab);
        return tab;
    });
    const panes = stepIds.map(() => pfEl('div', { role: 'tabpanel' }));
    const formError = pfEl('p', { class: 'pf-form-error', role: 'alert', 'aria-live': 'polite' });
    modal.body.append(tabs, ...panes, formError);

    // ── step 1: who ──
    const preview = pfEl('div', { class: 'pf-identity-preview' });
    const renderPreview = () => {
        preview.innerHTML = '';
        preview.append(pfAvatar({
            name: st.name.trim() || '?', avatar_color: st.avatar_color,
            avatar_url: st.avatarKind === 'image' ? (st.avatarPreview || st.avatar_url.trim()) : '',
        }, 'pf-avatar--lg'));
    };
    const nameId = 'pf-name-' + (++_pfUid);
    const nameInput = pfEl('input', { type: 'text', id: nameId, class: 'pf-input', maxlength: '20', autocomplete: 'off', value: st.name, 'aria-describedby': nameId + '-err' });
    const nameError = pfEl('p', { class: 'pf-field-error', id: nameId + '-err', role: 'alert' });
    nameInput.addEventListener('input', () => {
        st.name = nameInput.value;
        nameError.textContent = '';
        nameInput.classList.remove('is-invalid');
        renderPreview();
    });

    const seg = pfEl('div', { class: 'pf-seg', role: 'group', 'aria-label': 'Avatar' });
    const segInitials = pfEl('button', { type: 'button', text: __t('shell.profile.initialTab', 'Initial') });
    const segImage = pfEl('button', { type: 'button', text: __t('shell.profile.imageTab', 'Image') });
    seg.append(segInitials, segImage);
    const swatches = pfEl('div', { class: 'pf-swatches', role: 'group', 'aria-label': 'Colour' });
    PROFILE_COLORS.forEach(([color, colorName]) => {
        const sw = pfEl('button', { type: 'button', class: 'pf-swatch', style: `background:${color}`, 'aria-label': colorName, 'data-color': color });
        sw.addEventListener('click', () => { st.avatar_color = color; syncAvatarControls(); renderPreview(); });
        swatches.append(sw);
    });
    // an uploaded picture's url is ours, not something to show in the link box
    const urlInput = pfEl('input', { type: 'url', class: 'pf-input', placeholder: __t('shell.profile.pasteLink', 'or paste a link: https://…/photo.jpg'), 'aria-label': 'Image URL', value: pfIsUploadedAvatar(st.avatar_url) ? '' : st.avatar_url });
    urlInput.addEventListener('input', () => {
        st.avatar_url = urlInput.value;
        clearPicked();
        imageError.textContent = '';
        renderPreview();
        syncAvatarControls();
    });
    const fileInput = pfEl('input', { type: 'file', accept: 'image/*', class: 'pf-file-input', tabindex: '-1', 'aria-hidden': 'true' });
    const uploadBtn = pfEl('button', { type: 'button', class: 'pf-btn', text: __t('shell.profile.uploadPicture', 'Upload a picture') });
    const removeBtn = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--quiet', text: 'Remove' });
    const imageError = pfEl('p', { class: 'pf-field-error', role: 'alert' });
    uploadBtn.addEventListener('click', () => fileInput.click());
    fileInput.addEventListener('change', () => {
        const file = fileInput.files && fileInput.files[0];
        fileInput.value = '';
        if (!file) return;
        imageError.textContent = '';
        if (!/^image\//.test(file.type || '')) { imageError.textContent = "That file isn't an image"; return; }
        if (file.size > 3 * 1024 * 1024) { imageError.textContent = 'Pick a picture under 3 MB'; return; }
        clearPicked();
        st.avatarFile = file;
        try { st.avatarPreview = URL.createObjectURL(file); } catch (e) { st.avatarPreview = ''; }
        urlInput.value = '';
        renderPreview();
        syncAvatarControls();
    });
    removeBtn.addEventListener('click', () => {
        if (pfIsUploadedAvatar(st.avatar_url)) st.avatarRemoveUpload = true;
        clearPicked();
        st.avatar_url = '';
        urlInput.value = '';
        st.avatarKind = 'initials';
        renderPreview();
        syncAvatarControls();
    });
    function clearPicked() {
        if (st.avatarPreview) { try { URL.revokeObjectURL(st.avatarPreview); } catch (e) { /* ignore */ } }
        st.avatarFile = null;
        st.avatarPreview = '';
    }
    const imageHelp = pfEl('p', { class: 'pf-help' });
    const imageBox = pfEl('div', {}, [
        pfEl('div', { class: 'pf-upload-row' }, [uploadBtn, removeBtn, fileInput]),
        imageError, urlInput, imageHelp,
    ]);
    const syncAvatarControls = () => {
        segInitials.setAttribute('aria-pressed', String(st.avatarKind === 'initials'));
        segImage.setAttribute('aria-pressed', String(st.avatarKind === 'image'));
        swatches.style.display = st.avatarKind === 'initials' ? '' : 'none';
        imageBox.style.display = st.avatarKind === 'image' ? '' : 'none';
        swatches.querySelectorAll('.pf-swatch').forEach(sw => sw.setAttribute('aria-pressed', String(sw.dataset.color === st.avatar_color)));
        const hasImage = !!(st.avatarFile || st.avatar_url.trim());
        removeBtn.style.display = hasImage ? '' : 'none';
        uploadBtn.textContent = hasImage ? 'Choose another' : __t('shell.profile.uploadPicture', 'Upload a picture');
        imageHelp.textContent = st.avatarFile
            ? `${st.avatarFile.name} is saved with the profile. It's cropped square.`
            : pfIsUploadedAvatar(st.avatar_url)
                ? 'Your uploaded picture.'
                : __t('shell.profile.pictureHint', "Any picture up to 3 MB, cropped square. A link works too; if it won't load, the initial shows.");
    };
    segInitials.addEventListener('click', () => { st.avatarKind = 'initials'; syncAvatarControls(); renderPreview(); });
    segImage.addEventListener('click', () => { st.avatarKind = 'image'; syncAvatarControls(); renderPreview(); setTimeout(() => uploadBtn.focus(), 0); });

    panes[0].append(
        preview,
        pfEl('div', { class: 'pf-field' }, [pfEl('label', { class: 'pf-label', for: nameId, text: __t('shell.profile.nameLabel', 'Name') }), nameInput, nameError]),
        pfEl('div', { class: 'pf-field' }, [pfEl('span', { class: 'pf-label', text: __t('shell.profile.avatarTab', 'Avatar') }), seg, swatches, imageBox]),
    );
    renderPreview();
    syncAvatarControls();

    // ── step 2: access (or sign-in, for yourself) ──
    const pane2 = panes[1];
    const homeSelect = pfEl('select', { class: 'pf-input', 'aria-label': 'Opens on' });
    const renderHomeOptions = () => {
        const sides = (isSelf || st.is_admin) ? (me.is_admin || st.is_admin ? 'both' : _pfSidesOf(me)) : st.sides;
        const pages = (isSelf || st.is_admin) ? (st.is_admin || me.is_admin ? null : me.allowed_pages) : st.allowed_pages;
        const options = profileHomeOptions(sides, pages);
        homeSelect.innerHTML = '';
        homeSelect.append(pfEl('option', { value: '', text: 'Automatic' }));
        options.forEach(o => homeSelect.append(pfEl('option', { value: o.value, text: o.label })));
        if (st.home_page && !options.some(o => o.value === st.home_page)) st.home_page = '';
        homeSelect.value = st.home_page;
    };
    homeSelect.addEventListener('change', () => { st.home_page = homeSelect.value; });
    const homeField = pfEl('div', { class: 'pf-field' }, [
        pfEl('span', { class: 'pf-label', text: 'Opens on' }), homeSelect,
        pfEl('p', { class: 'pf-help', text: 'Automatic is the first page they can use.' }),
    ]);

    // pin: on/off plus the digits
    const pinInput = pfEl('input', {
        type: 'password', class: 'pf-input', inputmode: 'numeric', autocomplete: 'new-password',
        maxlength: String(PROFILE_PIN_MAX), 'aria-label': 'PIN',
        placeholder: p.has_pin ? 'New PIN, or leave empty to keep it' : `${PROFILE_PIN_MIN} to ${PROFILE_PIN_MAX} digits`,
    });
    const pinError = pfEl('p', { class: 'pf-field-error', role: 'alert' });
    pinInput.addEventListener('input', () => { st.pin = pinInput.value; pinError.textContent = ''; });
    const pinExtra = pfEl('div', { class: 'pf-group-extra' }, [pinInput, pinError]);
    const pinDesc = isSelf
        ? (pfIsOwner(me) ? 'Asked when anyone opens your profile. Turning it off also turns off the lock screen.' : 'Asked when anyone opens your profile.')
        : __t('shell.profile.pinHint', 'Asked when someone picks this profile.');
    const pinSwitch = pfSwitch({
        title: __t('shell.profile.pinLabel', 'PIN to open this profile'), desc: pinDesc, checked: st.pinOn,
        onChange: (on) => { st.pinOn = on; pinExtra.style.display = on ? '' : 'none'; if (on) setTimeout(() => pinInput.focus(), 0); },
    });
    pinExtra.style.display = st.pinOn ? '' : 'none';

    // login password: needed to create someone while login mode is on; your own lives in sign-in
    const passwordInput = pfEl('input', {
        type: 'password', class: 'pf-input', autocomplete: 'new-password', maxlength: '200', 'aria-label': 'Login password',
        placeholder: isSelf && p.has_password ? 'New password, or leave empty to keep it' : 'Login password',
    });
    const passwordError = pfEl('p', { class: 'pf-field-error', role: 'alert' });
    passwordInput.addEventListener('input', () => { st.password = passwordInput.value; passwordError.textContent = ''; });

    // own library (#1199): the switch and the folder, an existing profile only
    function ownLibraryGroup() {
        const folderInput = pfEl('input', { type: 'text', class: 'pf-input', spellcheck: 'false', autocomplete: 'off', 'aria-label': 'Output folder', placeholder: libraryHint || '/app/libraries/name', value: st.library_root });
        folderInput.addEventListener('input', () => { st.library_root = folderInput.value; });
        const folderBox = pfEl('div', { class: 'pf-group-extra' }, [
            folderInput,
            pfEl('p', { class: 'pf-help', text: 'Docker: mount this folder in docker-compose.yml. Then add it as a second music library on Plex, Jellyfin or Navidrome (0.58+, give their Navidrome user only that library) and pick that library under their account.' }),
        ]);
        const inactive = !librarySupported;
        // parked beats unsupported in the message: the server can be the
        // right one and the feature still be off, and a control that
        // cannot succeed has to say so rather than fail on save
        const parked = !libraryAvailable;
        const ownSwitch = pfSwitch({
            title: 'Own library',
            desc: parked ? 'Not available in this build yet.'
                : inactive ? `${libraryReason || 'Needs Plex, Jellyfin or Navidrome 0.58+.'} Until then their downloads go to the shared folder.`
                : 'Their downloads go to their own folder and their own server library.',
            checked: st.library_mode === 'own',
            disabled: parked || (inactive && st.library_mode !== 'own'),
            onChange: (on) => { st.library_mode = on ? 'own' : 'shared'; folderBox.style.display = on ? '' : 'none'; },
        });
        folderBox.style.display = st.library_mode === 'own' ? '' : 'none';
        return pfEl('div', { class: 'pf-group', style: 'margin-top:4px' }, [ownSwitch.row, folderBox]);
    }

    if (isSelf) {
        pane2.append(
            pfEl('div', { class: 'pf-section-title', text: 'Privacy' }),
            pfEl('div', { class: 'pf-group' }, [pinSwitch.row, pinExtra]),
            pfEl('div', { class: 'pf-section-title', text: 'Login password' }),
            pfEl('div', { class: 'pf-field' }, [passwordInput, passwordError,
                pfEl('p', { class: 'pf-help', text: window.__soulsyncOidcOnly
                    ? 'Sign-in is OIDC only right now, so this is kept but only works once OIDC-only is turned off.'
                    : 'For signing in when login mode is on. Separate from the PIN.' })]),
            pfEl('div', { class: 'pf-section-title', text: 'Home' }),
            homeField,
        );
        // this browser: skip the picker, and a way out for the others
        const deviceRows = [];
        if (!loginMode) {
            const openAsSwitch = pfSwitch({
                title: 'Always open as me on this device',
                desc: 'Skips the profile picker here. Anyone can still switch from the sidebar.',
                checked: st.openAsMe,
                onChange: (on) => { st.openAsMe = on; },
            });
            deviceRows.push(openAsSwitch.row);
        }
        const seeDevices = pfEl('button', { type: 'button', class: 'pf-btn', text: 'Devices' });
        seeDevices.addEventListener('click', () => openProfileDevices(me));
        deviceRows.push(pfEl('div', { class: 'pf-action-row' }, [
            pfEl('span', { class: 'pf-switch-text' }, [
                pfEl('span', { class: 'pf-switch-title', text: 'Where you are signed in' }),
                pfEl('span', { class: 'pf-switch-desc', text: 'Every browser and phone on your profile. Sign one out if it isn’t yours.' }),
            ]),
            seeDevices,
        ]));
        const signOutOthers = pfEl('button', { type: 'button', class: 'pf-btn', text: 'Sign out' });
        signOutOthers.addEventListener('click', async () => {
            signOutOthers.disabled = true;
            await signOutProfileEverywhere(me);
            signOutOthers.disabled = false;
        });
        deviceRows.push(pfEl('div', { class: 'pf-action-row' }, [
            pfEl('span', { class: 'pf-switch-text' }, [
                pfEl('span', { class: 'pf-switch-title', text: 'Sign out other devices' }),
                pfEl('span', { class: 'pf-switch-desc', text: 'Every other browser and phone signed in as you goes back to the picker.' }),
            ]),
            signOutOthers,
        ]));
        pane2.append(pfEl('div', { class: 'pf-section-title', text: 'This device' }), pfEl('div', { class: 'pf-group' }, deviceRows));
    } else if (permsElsewhere) {
        // who they are, their PIN and their folder. templates, downloads,
        // ratings, quality and the sidebar are one click away in the sheet
        const openPerms = pfEl('button', { type: 'button', class: 'pf-btn', text: __t('shell.profile.openPermissions', 'Open permissions') });
        openPerms.addEventListener('click', () => modal.close());
        pane2.append(
            pfEl('div', { class: 'pf-nudge', id: 'pf-open-permissions' }, [
                pfEl('div', {}, [
                    pfEl('strong', { text: 'What they can do' }),
                    pfEl('span', { text: 'Templates, downloads, ratings, quality and their sidebar are in their permissions. Closing this goes back there.' }),
                ]),
                openPerms,
            ]),
            pfEl('div', { class: 'pf-section-title', text: 'Privacy' }), pfEl('div', { class: 'pf-group' }, [pinSwitch.row, pinExtra]),
            pfEl('div', { class: 'pf-section-title', text: 'Library' }), ownLibraryGroup(),
        );
    } else if (isCreate) {
        // a new person follows a template (#2166): pick one here, fine-tune
        // anything in their permissions once they exist
        templatePick = pfTemplatePicker();
        pane2.append(
            pfEl('div', { class: 'pf-section-title', text: __t('shell.profile.startFrom', 'Start from') }), templatePick.box,
            pfEl('p', { class: 'pf-help', text: __t('shell.profile.fineTune', "Fine-tune anything in their permissions once they're added.") }),
            pfEl('div', { class: 'pf-section-title', text: 'Privacy' }), pfEl('div', { class: 'pf-group' }, [pinSwitch.row, pinExtra]),
        );
        if (loginMode) {
            pane2.append(pfEl('div', { class: 'pf-section-title', text: 'Login password' }),
                pfEl('div', { class: 'pf-field' }, [passwordInput, passwordError,
                    pfEl('p', { class: 'pf-help', text: 'Login mode is on, so they need one to sign in.' })]));
        }
    } else {
        // admin switch (editing someone else only)
        const accessBox = pfEl('div');
        const adminNote = pfEl('p', { class: 'pf-note', text: 'Admins can use everything, including settings and managing profiles.' });
        if (adminEditsOther) {
            const adminSwitch = pfSwitch({
                title: 'Admin', desc: 'Can manage profiles, settings and every page.', checked: st.is_admin,
                onChange: (on) => { st.is_admin = on; syncAccess(); },
            });
            pane2.append(pfEl('div', { class: 'pf-group', style: 'margin-bottom:6px' }, adminSwitch.row));
        }

        // presets fill the switches below
        const presets = pfEl('div', { class: 'pf-presets', role: 'radiogroup', 'aria-label': __t('shell.profile.startFrom', 'Start from') });
        const presetButtons = PROFILE_PRESETS.map(preset => {
            const btn = pfEl('button', { type: 'button', class: 'pf-preset', role: 'radio' }, [
                pfEl('span', { class: 'pf-preset-name', text: preset.name }),
                pfEl('span', { class: 'pf-preset-desc', text: preset.desc }),
            ]);
            btn.addEventListener('click', () => {
                st.preset = preset.id;
                st.sides = preset.sides;
                st.can_download = preset.can_download;
                st.hide_explicit = preset.hide_explicit;
                st.max_rating = preset.max_rating;
                syncAccess();
            });
            presets.append(btn);
            return { btn, preset };
        });

        const musicSwitch = pfSwitch({
            title: 'Music', desc: 'Library, discover, playlists, podcasts and audiobooks.',
            onChange: (on) => setSide('music', on),
        });
        const videoSwitch = pfSwitch({
            title: 'Movies & TV', desc: 'The video side: movies, shows and the calendar.',
            onChange: (on) => setSide('video', on),
        });
        const sideError = pfEl('p', { class: 'pf-field-error', role: 'alert', style: 'padding:0 16px 12px;margin:0' });
        const dlSwitch = pfSwitch({
            title: 'Download without asking',
            desc: 'Covers music, podcasts, audiobooks and video. Off: what they add becomes a request you approve.',
            onChange: (on) => { st.can_download = on; st.preset = _pfMatchPreset(); syncAccess(); },
        });

        // kids & limits: explicit music, a movie rating ceiling, a request cap
        const explicitSwitch = pfSwitch({
            title: 'Hide explicit music',
            desc: 'Albums and tracks marked explicit are left out for them.',
            onChange: (on) => { st.hide_explicit = on; st.preset = _pfMatchPreset(); syncAccess(); },
        });
        const ratingId = 'pf-rating-' + (++_pfUid);
        const ratingSelect = pfEl('select', { class: 'pf-input pf-input--compact', id: ratingId, 'aria-describedby': ratingId + '-desc' });
        ratingSelect.append(pfEl('option', { value: '', text: 'Any' }));
        PROFILE_RATINGS.forEach(r => ratingSelect.append(pfEl('option', { value: r, text: r })));
        ratingSelect.addEventListener('change', () => { st.max_rating = ratingSelect.value; st.preset = _pfMatchPreset(); syncAccess(); });
        const ratingRow = pfEl('div', { class: 'pf-action-row' }, [
            pfEl('span', { class: 'pf-switch-text' }, [
                pfEl('label', { class: 'pf-switch-title', for: ratingId, text: 'Movies & TV up to' }),
                pfEl('span', { class: 'pf-switch-desc', id: ratingId + '-desc', text: 'Titles without a rating are hidden too.' }),
            ]),
            ratingSelect,
        ]);
        const limit = pfLimitRow(st);
        const limitRow = limit.row;

        function setSide(side, on) {
            const hasMusic = st.sides !== 'video';
            const hasVideo = st.sides !== 'music';
            const nextMusic = side === 'music' ? on : hasMusic;
            const nextVideo = side === 'video' ? on : hasVideo;
            if (!nextMusic && !nextVideo) {
                sideError.textContent = 'Keep at least one side on.';
                syncAccess();
                return;
            }
            sideError.textContent = '';
            st.sides = nextMusic && nextVideo ? 'both' : nextMusic ? 'music' : 'video';
            st.preset = _pfMatchPreset();
            syncAccess();
        }

        // the page list, the home page, own library
        const pagePicker = pfPagePicker(st, () => renderHomeOptions());
        const pagesBox = pagePicker.box;
        const renderPages = pagePicker.render;

        // the page list sits with the sides: both are what they can open (#2164)
        const pagesSummary = pfEl('summary');
        const pagesDetails = pfEl('details', { class: 'pf-details', style: 'margin-top:10px' }, [pagesSummary, pagesBox]);
        const syncPagesSummary = () => { pagesSummary.textContent = pfPagesSummary(st); };
        pagesBox.addEventListener('change', syncPagesSummary);
        const details = pfEl('details', { class: 'pf-details' }, [pfEl('summary', { text: isCreate ? 'Home page' : 'Home page and library' })]);
        details.append(homeField);
        if (!isCreate) details.append(ownLibraryGroup());

        // what shows for them (#2157): an existing profile only, a new one
        // starts with what new profiles see
        const featuresBox = pfEl('div');
        if (adminEditsOther) {
            featuresBox.append(pfEl('p', { class: 'pf-help', text: 'Loading…' }));
            _pfLoadProfileFeatures(p.id, featuresBox, st, (fs, chooser) => { featureState = fs; featureChooser = chooser; });
        } else if (isCreate) {
            featuresBox.append(pfEl('p', { class: 'pf-help', text: 'They start with what new profiles see. Change it from their profile once they exist.' }));
        }
        // access first, then what shows of it: two layers, one place (#2164)
        const accessParts = [
            pfEl('div', { class: 'pf-section-title', text: __t('shell.profile.startFrom', 'Start from') }), presets,
            pfEl('div', { class: 'pf-section-title', text: 'What they can open' }),
            pfEl('p', { class: 'pf-help', text: "Anything off here is gone for them: not in their sidebar, and SoulSync refuses it." }),
            pfEl('div', { class: 'pf-group' }, [musicSwitch.row, videoSwitch.row, sideError]),
            pagesDetails,
            pfEl('div', { class: 'pf-section-title', text: 'What shows in their sidebar' }), featuresBox,
            pfEl('div', { class: 'pf-section-title', text: 'Downloads' }),
            pfEl('div', { class: 'pf-group' }, dlSwitch.row),
            pfEl('div', { class: 'pf-section-title', text: 'Kids & limits' }),
            pfEl('div', { class: 'pf-group' }, [explicitSwitch.row, ratingRow, limitRow]),
        ];
        accessBox.append(...accessParts);
        pane2.append(adminNote, accessBox);
        pane2.append(pfEl('div', { class: 'pf-section-title', text: 'Privacy' }), pfEl('div', { class: 'pf-group' }, [pinSwitch.row, pinExtra]));
        if (isCreate && loginMode) {
            pane2.append(pfEl('div', { class: 'pf-section-title', text: 'Login password' }),
                pfEl('div', { class: 'pf-field' }, [passwordInput, passwordError,
                    pfEl('p', { class: 'pf-help', text: 'Login mode is on, so they need one to sign in.' })]));
        }
        pane2.append(details);

        function _pfMatchPreset() {
            const fits = (x) => x.sides === st.sides && x.can_download === st.can_download
                && x.hide_explicit === st.hide_explicit && x.max_rating === st.max_rating;
            if (st.preset) {
                const current = PROFILE_PRESETS.find(x => x.id === st.preset);
                if (current && fits(current)) return st.preset;
            }
            const match = PROFILE_PRESETS.find(fits);
            return match ? match.id : null;
        }

        function syncAccess() {
            adminNote.style.display = st.is_admin ? '' : 'none';
            accessBox.style.display = st.is_admin ? 'none' : '';
            details.style.display = st.is_admin ? 'none' : '';
            presetButtons.forEach(({ btn, preset }) => btn.setAttribute('aria-checked', String(st.preset === preset.id)));
            musicSwitch.set(st.sides !== 'video');
            videoSwitch.set(st.sides !== 'music');
            dlSwitch.set(st.can_download);
            explicitSwitch.set(st.hide_explicit);
            ratingSelect.value = st.max_rating;
            limit.sync();
            // each limit only has something to act on when its side is on
            explicitSwitch.row.style.display = st.sides === 'video' ? 'none' : '';
            ratingRow.style.display = st.sides === 'music' ? 'none' : '';
            renderPages();
            syncPagesSummary();
            renderHomeOptions();
            // the switches follow the sides and pages picked above
            if (featureChooser) featureChooser.render();
        }
        if (!isCreate) st.preset = _pfMatchPreset();
        syncAccess();
    }
    renderHomeOptions();

    // ── footer ──
    const back = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--quiet', text: __t('shell.common.back', 'Back') });
    const cancel = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--quiet', text: __t('shell.common.cancel', 'Cancel'), onclick: () => modal.close() });
    const next = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--primary', text: __t('shell.common.next', 'Next') });
    const save = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--primary', text: isCreate ? __t('shell.profile.addButton', 'Add profile') : 'Save' });
    modal.foot.append(pfEl('span', { class: 'pf-foot-note' }), back, cancel, next, save);
    back.addEventListener('click', () => goTo(0));
    next.addEventListener('click', () => { if (checkIdentity()) goTo(1); });
    save.addEventListener('click', () => submit());
    nameInput.addEventListener('keydown', (e) => {
        if (e.key !== 'Enter') return;
        e.preventDefault();
        if (isCreate && step === 0) next.click(); else save.click();
    });

    function goTo(i) {
        step = i;
        furthest = Math.max(furthest, i);
        panes.forEach((pane, idx) => { pane.style.display = idx === i ? '' : 'none'; });
        tabButtons.forEach((tab, idx) => {
            tab.setAttribute('aria-selected', String(idx === i));
            tab.disabled = idx > furthest;
        });
        back.style.display = isCreate && i === 1 ? '' : 'none';
        cancel.style.display = isCreate && i === 1 ? 'none' : '';
        next.style.display = isCreate && i === 0 ? '' : 'none';
        save.style.display = isCreate && i === 0 ? 'none' : '';
        modal.body.scrollTop = 0;
    }

    function checkIdentity() {
        if (!st.name.trim()) {
            nameError.textContent = 'Give the profile a name';
            nameInput.classList.add('is-invalid');
            goTo(0);
            nameInput.focus();
            return false;
        }
        return true;
    }

    // everything is checked before anything is sent
    function validate() {
        formError.textContent = '';
        if (!checkIdentity()) return false;
        if (st.pinOn && (st.pin || !p.has_pin || isCreate)) {
            const problem = profilePinError(st.pin);
            if (problem) {
                pinError.textContent = st.pin ? problem : 'Type a PIN, or turn the PIN off';
                goTo(1);
                pinInput.focus();
                return false;
            }
        }
        if (st.password && st.password.length < 4) {
            passwordError.textContent = 'Use at least 4 characters';
            goTo(1);
            passwordInput.focus();
            return false;
        }
        if (isCreate && loginMode && !st.password) {
            passwordError.textContent = 'Login mode is on, so they need a password';
            goTo(1);
            passwordInput.focus();
            return false;
        }
        if (!isSelf && !st.is_admin && st.library_mode === 'own' && !st.library_root.trim()) {
            formError.textContent = 'An own library needs an output folder.';
            goTo(1);
            return false;
        }
        return true;
    }

    // payloads read a state, so an edit can send only what changed
    function identityPayload(s = st) {
        const out = {
            name: s.name.trim(),
            avatar_color: s.avatar_color,
            avatar_url: s.avatarKind === 'image' ? (s.avatar_url.trim() || null) : null,
            home_page: s.home_page || null,
        };
        // a picked file: the upload after the save sets the url
        if (s.avatarFile) delete out.avatar_url;
        return out;
    }

    function accessPayload(s = st) {
        if (s.is_admin) return {};
        return {
            allowed_sides: s.sides,
            can_download: s.can_download,
            allowed_pages: s.allowed_pages,
            hide_explicit: s.hide_explicit,
            max_rating: s.max_rating || null,
            request_limit: s.request_limit,
            request_limit_days: s.request_limit_days,
        };
    }

    function changedOnly(body, before) {
        const out = {};
        Object.keys(body).forEach(key => {
            if (JSON.stringify(body[key]) !== JSON.stringify(before[key])) out[key] = body[key];
        });
        return out;
    }

    async function send(url, method, body) {
        const res = await fetch(url, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
        const data = await pfReadJson(res);
        if (!res.ok || !data.success) {
            const err = new Error(data.error || 'Something went wrong');
            err.status = res.status;
            throw err;
        }
        return data;
    }

    // the picked picture goes up once the profile has an id
    async function uploadAvatar(targetId) {
        const form = new FormData();
        form.append('file', st.avatarFile, st.avatarFile.name || 'avatar');
        const res = await fetch(`/api/profiles/${targetId}/avatar`, { method: 'POST', body: form });
        const data = await pfReadJson(res);
        if (!res.ok || !data.success) throw new Error(data.error || "Couldn't upload the picture");
        return data.avatar_url || '';
    }

    async function submit() {
        if (!validate()) return;
        save.disabled = true;
        try {
            if (isCreate) await submitCreate();
            else await submitEdit();
        } finally {
            save.disabled = false;
        }
    }

    async function submitCreate() {
        const template = templatePick && templatePick.value();
        if (!template) {
            formError.textContent = "Pick a template they start from. If none showed, close this and try again.";
            goTo(1);
            return;
        }
        // made small (music only, asks first) and then put on the template,
        // so a failure in between never leaves them with more than that
        const body = {
            ...identityPayload(), can_download: false,
            pin: st.pinOn ? st.pin : undefined,
            password: st.password || undefined,
        };
        let created;
        try {
            created = await send('/api/profiles', 'POST', body);
        } catch (e) {
            if (e.status === 409) {
                nameError.textContent = 'Someone already has that name';
                nameInput.classList.add('is-invalid');
                goTo(0);
                nameInput.focus();
            } else {
                formError.textContent = e.message || 'Connection error';
            }
            return;
        }
        const newId = created.profile_id;
        const problems = [];
        try {
            await send(`/api/profiles/${newId}/permissions`, 'PUT', { template_id: template.id, reset: 'all' });
        } catch (e) {
            // the profile exists; it just isn't on the template yet
            problems.push(`they don't follow ${template.name} yet (${e.message || 'connection error'}), set it in their permissions`);
        }
        if (st.avatarFile && newId) {
            try {
                await uploadAvatar(newId);
            } catch (e) {
                problems.push(`the picture didn't upload: ${e.message}`);
            }
        }
        clearPicked();
        modal.close();
        _pfAfterSave();
        if (problems.length) {
            showToast(__t('shell.profile.readyBut', '{{name}} is ready, but {{problems}}', { name: body.name, problems: problems.join('; ') }), 'warning');
        } else {
            showToast(__t('shell.profile.readyFollows', '{{name}} is ready and follows {{template}}', { name: body.name, template: template.name }), 'success');
        }
        // the template is a start: offer the sheet to fine-tune it
        if (newId && typeof window.openPersonEditor === 'function' && typeof showConfirmDialog === 'function') {
            const go = await showConfirmDialog({
                title: __t('shell.profile.readyTitle', '{{name}} is ready', { name: body.name }),
                message: problems.length
                    ? __t('shell.profile.openToFinish', 'Open their permissions to finish setting them up.')
                    : __t('shell.profile.followsAndFineTune',
                        'They follow {{template}}. Fine-tune anything for them now, or later from People.',
                        { template: template.name }),
                confirmText: __t('shell.profile.openPermissions', 'Open permissions'),
                cancelText: __t('shell.common.done', 'Done'),
            });
            if (go) window.openPersonEditor(newId);
        }
    }

    // one PUT for what changed, then the picture, the pin and the password on
    // their own. if a later one fails the earlier ones stay saved, and the
    // message says exactly which is which.
    async function submitEdit() {
        const targetId = isSelf ? me.id : p.id;
        const saved = [];
        const failed = [];
        let body = identityPayload();
        let before = identityPayload(original);
        if (adminEditsOther) {
            Object.assign(body, accessPayload());
            Object.assign(before, accessPayload(original));
            if (st.is_admin !== original.is_admin) body.is_admin = st.is_admin;
            if (!st.is_admin) {
                const root = st.library_mode === 'own' ? st.library_root.trim() : '';
                const rootBefore = original.library_mode === 'own' ? original.library_root.trim() : '';
                if (st.library_mode !== original.library_mode || root !== rootBefore) {
                    body.library_mode = st.library_mode;
                    body.library_root = root;
                }
            }
        }
        // a switch to admin sends no access fields, so there is nothing to diff against
        body = changedOnly(body, before);
        if (isSelf) {
            if (st.openAsMe) pfSetOpenAsProfile(me.id);
            else if (pfOpenAsProfileId() === me.id) pfSetOpenAsProfile(null);
        }
        if (Object.keys(body).length) {
            try {
                const result = await send(`/api/profiles/${targetId}`, 'PUT', body);
                saved.push('profile');
                if (isSelf) {
                    setCurrentProfile({ ...currentProfile, ...body, ...(result.profile || {}) });
                }
            } catch (e) {
                formError.textContent = e.message || 'Connection error';
                return;
            }
        }

        if (st.avatarFile) {
            try {
                const url = await uploadAvatar(targetId);
                saved.push('picture');
                clearPicked();
                if (isSelf && url) setCurrentProfile({ ...currentProfile, avatar_url: url });
            } catch (e) {
                failed.push(['picture', e.message]);
            }
        } else if (st.avatarRemoveUpload && !st.avatar_url.trim()) {
            // the uploaded file goes too, not just the link to it
            try {
                const res = await fetch(`/api/profiles/${targetId}/avatar`, { method: 'DELETE' });
                const data = await pfReadJson(res);
                if (!res.ok || !data.success) throw new Error(data.error || "Couldn't remove the picture");
                if (isSelf) setCurrentProfile({ ...currentProfile, avatar_url: null });
            } catch (e) {
                failed.push(['picture removal', e.message]);
            }
        }

        const pinChanged = st.pinOn ? !!st.pin : !!p.has_pin;
        if (pinChanged) {
            try {
                await send(`/api/profiles/${targetId}/set-pin`, 'POST', { pin: st.pinOn ? st.pin : '' });
                saved.push(st.pinOn ? 'PIN' : 'PIN removal');
                try {
                    if (isSelf && st.pinOn) localStorage.setItem(_pfPinLengthKey(targetId), String(st.pin.length));
                    else localStorage.removeItem(_pfPinLengthKey(targetId));
                } catch (e) { /* ignore */ }
                if (isSelf) currentProfile.has_pin = st.pinOn;
            } catch (e) {
                failed.push(['PIN', e.message]);
            }
        }
        if (adminEditsOther && !st.is_admin && featureState && featureState.dirty) {
            try {
                await send(`/api/profiles/${targetId}/features`, 'POST', pfFeaturesBody(featureState));
                saved.push('what shows');
            } catch (e) {
                failed.push(['what shows', e.message]);
            }
        }
        if (isSelf && st.password) {
            try {
                const data = await send(`/api/profiles/${targetId}/set-password`, 'POST', { password: st.password });
                pfReconnectSocket();   // own password: new epoch, re-handshake (#1837)
                saved.push('login password');
                currentProfile.has_password = !!data.has_password;
            } catch (e) {
                failed.push(['login password', e.message]);
            }
        }

        if (failed.length) {
            const savedText = saved.length ? `Saved: ${saved.join(', ')}. ` : '';
            formError.textContent = savedText + failed.map(([what, why]) => `${what} didn't save: ${why}`).join(' ');
            _pfAfterSave();
            return;
        }
        modal.close();
        showToast('Saved', 'success');
        _pfAfterSave();
    }

    goTo(0);
    modal.open(nameInput);
}

// "Pages: all of them" / "Pages: 12 of 23", the page list's summary line
function pfPagesSummary(st) {
    const pages = PROFILE_PAGE_GROUPS.filter(g => _pfSidesAllow(st.sides, g.side)).flatMap(g => g.pages);
    if (!Array.isArray(st.allowed_pages)) return 'Pages: all of them';
    const on = pages.filter(pg => st.allowed_pages.includes(pg)).length;
    return `Pages: ${on} of ${pages.length}`;
}

// what the editor sends for "what shows" (#2164): only the halves the admin
// touched, so flipping the lock alone doesn't pin a copy of the default
function pfFeaturesBody(fst) {
    const body = {};
    if (fst.reset) body.reset = true;
    if (fst.offDirty) body.off = fst.off;
    if (fst.lockDirty) body.locked = fst.locked;
    return body;
}

// the editor's "what shows" section for one profile (#2157). the switches
// are the admin's set for them (what a lock shows), never their own pick:
// that one is named on its own line so it can't pass for the admin's (#2164)
async function _pfLoadProfileFeatures(profileId, box, st, ready) {
    let payload;
    try {
        const res = await fetch(`/api/profiles/${profileId}/features`);
        payload = await pfReadJson(res);
        if (!res.ok || !payload.success) throw new Error(payload.error || "Couldn't load it");
    } catch (e) {
        box.innerHTML = '';
        box.append(pfEl('p', { class: 'pf-form-error', text: `Couldn't load what shows for them: ${e.message || 'connection error'}` }));
        return;
    }
    const setOff = Array.isArray(payload.set_off) ? payload.set_off : (payload.off || []);
    const fst = {
        off: setOff.slice(), locked: !!payload.locked,
        dirty: false, offDirty: false, lockDirty: false, reset: false,
        // the switches follow the default until an admin sets this profile
        follows: payload.admin_set === undefined ? !!payload.follows_default : !payload.admin_set,
    };
    const own = Array.isArray(payload.own_off) ? payload.own_off : null;
    const status = pfEl('span', { class: 'pf-switch-desc' });
    const ownNote = pfEl('p', { class: 'pf-note', style: 'margin:0 0 10px' });
    const resetBtn = pfEl('button', { type: 'button', class: 'pf-btn', text: 'Reset to default' });
    const syncStatus = () => {
        const following = (fst.reset || fst.follows) && !fst.offDirty;
        status.textContent = following
            ? `Follows what new profiles see.${fst.locked ? ' Locked.' : ''}`
            : `${pfFeaturesLine(payload, fst.off, fst.locked)}. Saved with the profile.`;
        // nothing of their own to drop: no set, no lock by hand, no own pick
        resetBtn.disabled = (fst.reset && !fst.offDirty && !fst.lockDirty)
            || (fst.follows && !fst.dirty && !payload.lock_set && !own);
        ownNote.style.display = own && !fst.reset ? '' : 'none';
        if (!own) return;
        const theirs = pfFeaturesLine(payload, own, false);
        ownNote.textContent = fst.dirty
            ? `They picked their own (${theirs}). Saving replaces it with this.`
            : fst.locked
                ? `They picked their own before (${theirs}). It's ignored while this is locked.`
                : `They picked their own (${theirs}), so that's what shows for them. Changing anything here replaces it.`;
    };
    const chooser = pfFeatureChooser(payload, fst, {
        offered: () => pfFeaturesOffered(payload.features, st.sides, st.allowed_pages),
        lockTitle: 'Lock it',
        lockDesc: "They can't change it and Customize goes away for them.",
        onChange: syncStatus,
    });
    resetBtn.addEventListener('click', () => {
        const d = payload.default || { off: [], locked: false };
        fst.off = (d.off || []).slice();
        fst.locked = !!d.locked;
        fst.dirty = true;
        fst.offDirty = false;
        fst.lockDirty = false;
        fst.reset = true;
        chooser.render();
        syncStatus();
    });
    box.innerHTML = '';
    box.append(
        pfEl('p', { class: 'pf-help', text: "Of what they can open, which parts are in their sidebar. A hidden part still opens from a link. Unlocked, they can change it in Customize." }),
        ownNote,
        chooser.box,
        pfEl('div', { class: 'pf-action-row', style: 'margin-top:8px' }, [pfEl('span', { class: 'pf-switch-text' }, status), resetBtn]),
    );
    syncStatus();
    ready(fst, chooser);
}

function _pfAfterSave() {
    if (document.getElementById('pf-manage-list')) loadProfileManageList();
    const picker = document.getElementById('profile-picker-overlay');
    if (picker && picker.style.display !== 'none') {
        pfFetchProfiles().then(d => showProfilePicker(d.profiles || [], !!currentProfile)).catch(() => {});
    }
}

// Service worker registration. Runs as soon as the JS parses (doesn't
// need to wait for DOMContentLoaded). Cache-first image strategy +
// stale-while-revalidate static shell — see /sw.js for details. Skipped
// when the API isn't available (older browsers, file:// origin) or when
// the page is loaded from a non-secure origin (SW requires HTTPS or
// localhost).
if ('serviceWorker' in navigator) {
    const register = () => {
        navigator.serviceWorker.register(window.SoulSyncURL?.resolve('/sw.js') || '/sw.js', { scope: window.SoulSyncURL?.resolve('/') || '/' })
            .catch((err) => console.warn('[SW] registration failed:', err));
    };
    // opened on the player this file comes after the page has loaded
    if (document.readyState === 'complete') register();
    else window.addEventListener('load', register);
}

// ── Invite landing: /invite/<token> ────────────────────────────────────
// someone opened an invite link. before anything else boots (setup, login,
// the picker) they get one calm card: pick a name, join.

function pfInviteToken() {
    const match = /^\/invite\/([A-Za-z0-9_-]{8,200})\/?$/.exec(PF_BOOT_PATH || '');
    return match ? match[1] : '';
}

function pfGoHome() {
    const home = window.SoulSyncURL?.resolve ? window.SoulSyncURL.resolve('/') : '/';
    window.location.replace(home);
}

async function showInviteLanding(token) {
    document.body.classList.add('pf-invite-open');
    const main = document.querySelector('.main-container');
    if (main) main.style.display = 'none';
    const page = pfEl('div', { class: 'pf-picker pf-invite', role: 'main' });
    const inner = pfEl('div', { class: 'pf-invite-card' });
    page.append(inner);
    document.body.append(page);
    inner.append(pfEl('p', { class: 'pf-invite-loading', text: 'Opening your invite…', role: 'status' }));

    let invite = null;
    let status = 0;
    try {
        const res = await fetch(`/api/invite/${encodeURIComponent(token)}`);
        status = res.status;
        const data = await pfReadJson(res);
        if (res.ok && data.success) invite = data;
    } catch (e) {
        status = -1;
    }
    inner.innerHTML = '';
    if (!invite) {
        renderInviteProblem(inner, status);
        return;
    }

    const st = { name: '', color: PROFILE_COLORS[0][0] };
    const preview = pfEl('div', { class: 'pf-identity-preview' });
    const renderPreview = () => {
        preview.innerHTML = '';
        preview.append(pfAvatar({ name: st.name.trim() || '?', avatar_color: st.color }, 'pf-avatar--lg'));
    };
    const titleId = 'pf-invite-title';
    inner.setAttribute('aria-labelledby', titleId);
    inner.append(preview, pfEl('h1', { class: 'pf-invite-title', id: titleId, text: "You're invited to SoulSync" }));
    if (invite.note) inner.append(pfEl('p', { class: 'pf-invite-note', text: invite.note }));
    const what = invite.sides === 'both' ? 'music, movies and TV' : invite.sides === 'video' ? 'movies and TV' : 'music';
    inner.append(pfEl('p', { class: 'pf-modal-sub pf-invite-sub', text: `Make your profile for ${what}. It only takes a moment.` }));

    const form = pfEl('form', { class: 'pf-invite-form', novalidate: true });
    const nameId = 'pf-invite-name';
    const nameInput = pfEl('input', { type: 'text', id: nameId, class: 'pf-input', maxlength: '20', autocomplete: 'nickname', required: true, 'aria-describedby': nameId + '-err' });
    const nameError = pfEl('p', { class: 'pf-field-error', id: nameId + '-err', role: 'alert' });
    nameInput.addEventListener('input', () => { st.name = nameInput.value; nameError.textContent = ''; nameInput.classList.remove('is-invalid'); renderPreview(); });

    const swatches = pfEl('div', { class: 'pf-swatches', role: 'group', 'aria-label': 'Colour' });
    PROFILE_COLORS.forEach(([color, colorName]) => {
        const sw = pfEl('button', { type: 'button', class: 'pf-swatch', style: `background:${color}`, 'aria-label': colorName, 'data-color': color });
        sw.addEventListener('click', () => { st.color = color; syncSwatches(); renderPreview(); });
        swatches.append(sw);
    });
    const syncSwatches = () => swatches.querySelectorAll('.pf-swatch').forEach(sw => sw.setAttribute('aria-pressed', String(sw.dataset.color === st.color)));

    const pinId = 'pf-invite-pin';
    const pinInput = pfEl('input', { type: 'password', id: pinId, class: 'pf-input', inputmode: 'numeric', autocomplete: 'new-password', maxlength: String(PROFILE_PIN_MAX), 'aria-describedby': pinId + '-help ' + pinId + '-err' });
    const pinError = pfEl('p', { class: 'pf-field-error', id: pinId + '-err', role: 'alert' });
    pinInput.addEventListener('input', () => { pinError.textContent = ''; });

    const fields = [
        pfEl('div', { class: 'pf-field' }, [pfEl('label', { class: 'pf-label', for: nameId, text: 'Your name' }), nameInput, nameError]),
        pfEl('div', { class: 'pf-field' }, [pfEl('span', { class: 'pf-label', text: 'Colour' }), swatches]),
        pfEl('div', { class: 'pf-field' }, [
            pfEl('label', { class: 'pf-label', for: pinId, text: 'PIN (optional)' }), pinInput, pinError,
            pfEl('p', { class: 'pf-help', id: pinId + '-help', text: `${PROFILE_PIN_MIN} to ${PROFILE_PIN_MAX} digits, asked when your profile opens.` }),
        ]),
    ];
    let passwordInput = null;
    const passwordError = pfEl('p', { class: 'pf-field-error', role: 'alert' });
    if (invite.password_required) {
        const pwId = 'pf-invite-password';
        passwordInput = pfEl('input', { type: 'password', id: pwId, class: 'pf-input', autocomplete: 'new-password', maxlength: '200', required: true, 'aria-describedby': pwId + '-help' });
        passwordInput.addEventListener('input', () => { passwordError.textContent = ''; });
        passwordError.id = pwId + '-err';
        fields.push(pfEl('div', { class: 'pf-field' }, [
            pfEl('label', { class: 'pf-label', for: pwId, text: 'Password' }), passwordInput, passwordError,
            pfEl('p', { class: 'pf-help', id: pwId + '-help', text: 'At least 6 characters. You sign in with your name and this.' }),
        ]));
    }
    // sign-in is oidc only (#1839): no password here, the provider signs
    // them in and their account there is linked to the new profile
    if (invite.oidc) {
        fields.push(pfEl('p', { class: 'pf-help', text: `You'll sign in with your account at the provider. It's linked to this profile, and that's how you sign in from now on.` }));
    }
    const formError = pfEl('p', { class: 'pf-form-error', role: 'alert', 'aria-live': 'polite' });
    if (invite.error) formError.textContent = invite.error;
    const joinText = invite.oidc ? (invite.oidc_label || 'Continue') : 'Join';
    const join = pfEl('button', { type: 'submit', class: 'pf-btn pf-btn--primary pf-btn--block', text: joinText });
    form.append(...fields, formError, join);
    inner.append(form);
    renderPreview();
    syncSwatches();
    setTimeout(() => nameInput.focus(), 40);

    form.addEventListener('submit', async (e) => {
        e.preventDefault();
        formError.textContent = '';
        const name = nameInput.value.trim();
        if (!name) { nameError.textContent = 'Pick a name'; nameInput.classList.add('is-invalid'); nameInput.focus(); return; }
        const pin = pinInput.value;
        if (pin) {
            const problem = profilePinError(pin);
            if (problem) { pinError.textContent = problem; pinInput.focus(); return; }
        }
        const password = passwordInput ? passwordInput.value : '';
        if (passwordInput && password.length < 6) {
            passwordError.textContent = 'Use at least 6 characters';
            passwordInput.focus();
            return;
        }
        join.disabled = true;
        join.textContent = 'Joining…';
        try {
            const res = await fetch(`/api/invite/${encodeURIComponent(token)}/accept`, {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ name, avatar_color: st.color, pin: pin || undefined, password: password || undefined }),
            });
            const data = await pfReadJson(res);
            if (res.ok && data.success && data.oidc && data.url) {
                window.location.assign(data.url);
                return;
            }
            if (res.ok && data.success) {
                if (pin) {
                    try { localStorage.setItem(_pfPinLengthKey(data.profile_id), String(pin.length)); } catch (err) { /* ignore */ }
                }
                // signed in as the new profile: land on the app, not the link
                try { history.replaceState(null, '', '/'); } catch (err) { /* ignore */ }
                window.location.reload();
                return;
            }
            if (res.status === 409) {
                nameError.textContent = 'Someone here already has that name';
                nameInput.classList.add('is-invalid');
                nameInput.focus();
            } else if (res.status === 404) {
                inner.innerHTML = '';
                renderInviteProblem(inner, 404);
                return;
            } else if (res.status === 429) {
                formError.textContent = 'Too many tries. Wait a few minutes and try again.';
            } else {
                formError.textContent = data.error || "Couldn't join, try again";
            }
        } catch (err) {
            formError.textContent = 'Connection error, try again';
        }
        join.disabled = false;
        join.textContent = joinText;
    });
}

function renderInviteProblem(inner, status) {
    const tooMany = status === 429;
    const offline = status === -1;
    inner.setAttribute('aria-labelledby', 'pf-invite-title');
    inner.append(
        pfEl('h1', { class: 'pf-invite-title', id: 'pf-invite-title', text: tooMany ? 'Too many tries' : offline ? "Couldn't reach SoulSync" : "This invite link doesn't work any more" }),
        pfEl('p', {
            class: 'pf-modal-sub pf-invite-sub',
            text: tooMany ? 'Wait a few minutes, then open the link again.'
                : offline ? 'Check the connection and open the link again.'
                    : 'It may have been used already, or run out. Ask whoever sent it for a new one.',
        }),
    );
    const go = pfEl('button', { type: 'button', class: 'pf-btn pf-btn--primary pf-btn--block', text: 'Go to SoulSync', onclick: () => pfGoHome() });
    inner.append(go);
    setTimeout(() => go.focus(), 40);
}

whenPageReady(async function () {
    console.log('SoulSync WebUI initializing...');

    // an invite link comes before setup, login and the picker
    const inviteToken = pfInviteToken();
    if (inviteToken) {
        showInviteLanding(inviteToken);
        return;
    }

    // Check if first-run setup wizard should be shown
    const params = new URLSearchParams(window.location.search);
    const forceSetup = params.get('setup') === '1';
    let showWizard = forceSetup;

    if (!forceSetup) {
        try {
            const setupResp = await fetch('/api/setup/status');
            // Fail-safe (#842): only launch the wizard when the server DEFINITIVELY
            // says setup isn't done. A non-OK response (e.g. 401 while the launch
            // PIN is locked) must NOT trigger the wizard — otherwise a PIN-gated
            // returning user gets the full setup flow every visit.
            if (setupResp.ok) {
                const setupData = await setupResp.json();
                if (setupData.setup_complete === false) {
                    showWizard = !_setupPutOffJustNow();
                    localStorage.removeItem('soulsync_setup_complete');
                }
            }
        } catch (e) {
            console.warn('Setup status check failed, continuing normal init:', e);
        }
    }

    if (showWizard && await _setupFlowReady()) {
        window._onSetupWizardComplete = function () {
            _continueAppInit(true);
        };
        // the wizard runs before any profile is picked, let its calls through
        window.SoulSyncProfileGate?.setProfile(null);
        window.SoulSyncProfileGate?.open();
        window.openSetupWizard();
        return; // Defer init until wizard closes
    }

    _continueAppInit();
});

// the setup flow is a react module (webui/src/features/onboarding). module
// scripts normally run before this handler, but in dev the bundle comes from
// vite and can land later, so wait a moment for it to announce itself.
function _setupFlowReady() {
    if (typeof window.openSetupWizard === 'function') return Promise.resolve(true);
    return new Promise((resolve) => {
        const done = (ok) => {
            window.removeEventListener('soulsync:onboarding-ready', onReady);
            clearTimeout(timer);
            resolve(ok);
        };
        const onReady = () => done(typeof window.openSetupWizard === 'function');
        const timer = setTimeout(() => done(typeof window.openSetupWizard === 'function'), 8000);
        window.addEventListener('soulsync:onboarding-ready', onReady);
    });
}

// "Finish later" goes on to the profile picker, and a pick there loads the page
// again. that load doesn't open the setup a second time. the next one does.
const SETUP_PUT_OFF = 'ss-setup-put-off';
function _setupPutOffJustNow() {
    try {
        const yes = sessionStorage.getItem(SETUP_PUT_OFF) === '1';
        sessionStorage.removeItem(SETUP_PUT_OFF);
        return yes;
    } catch (e) {
        return false;
    }
}

async function _continueAppInit(afterSetup = false) {
    // Check profiles first — may show picker instead of app
    const profileReady = await initProfileSystem();
    if (!profileReady) {
        if (afterSetup) {
            try { sessionStorage.setItem(SETUP_PUT_OFF, '1'); } catch (e) { /* private mode: it asks again */ }
        }
        console.log('Waiting for profile selection...');
        return; // App init deferred until profile is selected via picker
    }

    initApp();
}

function initApp() {
    // a profile is picked and unlocked: calls held at boot go out now
    window.SoulSyncProfileGate?.open();
    // Unlocked / authenticated — reveal the app (the lock screens hide it via
    // body.app-locked so a bypassed overlay shows nothing). Do this FIRST so
    // component init below measures real layout, not a display:none container.
    document.body.classList.remove('app-locked');
    // no profile came back (the profile check failed): show the nav the old
    // way rather than leave it hidden
    document.documentElement.classList.remove('nav-pending');
    // the video side waits for this before it picks a page it can't yet check
    window._soulsyncAppStarted = true;
    window.dispatchEvent(new CustomEvent('ss:app-started'));
    // Initialize components
    initializeNavigation();
    initializeMobileNavigation();
    initializeMediaPlayer();
    initExpandedPlayer();
    // initializeSyncPage() was here. It ran on EVERY page load, not just sync,
    // and every branch inside it looks up sync markup that no longer exists —
    // the Beatport tab button, #beatport-clear-btn, the tab strip. Its one
    // cross-cutting job was initializeLiveLogViewer(), which targets
    // #sync-log-area; the React sidebar renders that textarea and drives its
    // own /api/logs poller (sync-sidebar.tsx), so the vanilla half is now a
    // no-op that would only race it.
    initializeWatchlist();
    if (typeof initializeSpotifyAuthCompletionListener === 'function') {
        initializeSpotifyAuthCompletionListener();
    }


    // Initialize WebSocket connection (falls back to HTTP polling if unavailable)
    initializeWebSocket();

    // Start global service status polling for sidebar (works on all pages)
    // Initial fetch for immediate data, then setInterval as fallback when WebSocket is disconnected
    fetchAndUpdateServiceStatus();
    setInterval(fetchAndUpdateServiceStatus, 5000); // Every 5 seconds (no-op when WebSocket active)

    // Check for updates on load and every hour
    checkForUpdates();
    setInterval(checkForUpdates, 3600000);

    // Refresh key data immediately when user returns to this tab
    document.addEventListener('visibilitychange', () => {
        if (!document.hidden) {
            fetchAndUpdateServiceStatus();
            // No dashboard-specific branch since the flip: the React cards'
            // own pollers are hidden-gated, so the tick that lands after the
            // tab returns refreshes them (the old .page.active check could
            // never match the React page anyway).
        }
    });

    // Start always-on download polling (batched, minimal overhead)
    startGlobalDownloadPolling();

    // Load initial data
    loadInitialData();

    // Handle window resize to re-check track title scrolling
    window.addEventListener('resize', function () {
        if (currentTrack) {
            const trackTitleElement = document.getElementById('track-title');
            const trackTitle = currentTrack.title || 'Unknown Track';
            setTimeout(() => {
                checkAndEnableScrolling(trackTitleElement, trackTitle);
            }, 100); // Small delay to allow layout to settle
        }
    });

    console.log('SoulSync WebUI initialized successfully!');
}

// ===============================
// NAVIGATION SYSTEM
// ===============================

function initializeNavigation() {
    // Sidebar navigation is now driven by native link navigation.
    // Page activation and active-state styling are synchronized from the
    // current URL by the shell bridge and route controllers.
}

const _DEEPLINK_VALID_PAGES = new Set([
    'dashboard', 'sync', 'search', 'discover', 'automations',
    // iss29-B07: '/library-v2' is a live alias that redirects to '/library'
    // (query string preserved). It was missing here, so this fallback resolved
    // a bookmark to it as 'dashboard'. React usually wins the race and the
    // right page appears anyway — which is exactly what makes the gap easy to
    // miss and unreliable to depend on.
    'library', 'library-v2', 'import', 'settings', 'help', 'issues', 'stats', 'watchlist',
    'wishlist', 'active-downloads', 'artist-detail', 'playlist-explorer',
    'hydrabase', 'tools', 'chat', 'social', 'podcasts', 'audiobooks', 'requests',
    'sample-studio', 'calendar'
]);

function _getPageFromPath() {
    const router = getWebRouter();
    const resolved = router?.resolvePageId?.((window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname));
    if (resolved) return resolved;

    const path = (window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname).replace(/^\/+|\/+$/g, '');
    if (!path) return 'dashboard';
    const segs = path.split('/');
    const basePage = segs[0];
    if (!_DEEPLINK_VALID_PAGES.has(basePage)) return 'dashboard';
    // Context-dependent pages fall back to a sensible parent
    if (basePage === 'playlist-explorer') return 'library';
    // The alias and its target are the same page as far as the shell chrome
    // is concerned (iss29-B07).
    if (basePage === 'library-v2') return 'library';
    return basePage;
}

function _normalizeArtistDetailSource(source) {
    const value = (source || '').toString().trim().toLowerCase();
    return value || 'library';
}

function buildArtistDetailPath(artistId, source = null, name = null, focusAlbumId = null) {
    if (!artistId) {
        throw new Error('artistId is required for artist-detail navigation');
    }
    const normalizedSource = _normalizeArtistDetailSource(source);
    let path = '/artist-detail/' + encodeURIComponent(normalizedSource) + '/' + encodeURIComponent(String(artistId));
    // Some sources (Bandcamp) have no numeric-ID lookup API at all — the
    // artist's display name has to travel with the URL, or a page load /
    // browser-back landing on this route has nothing to resolve against.
    if (name) {
        path += '?name=' + encodeURIComponent(name);
    }
    // ?album= names the album to open on arrival (the library's album grid).
    if (focusAlbumId) {
        path += (name ? '&' : '?') + 'album=' + encodeURIComponent(String(focusAlbumId));
    }
    return path;
}

function parseArtistDetailPath(pathname = (window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname)) {
    const segs = String(pathname || '').split('/').filter(Boolean);
    if (segs[0] !== 'artist-detail' || segs.length < 3) return null;

    const source = decodeURIComponent(segs[1] || '');
    const artistId = decodeURIComponent(segs.slice(2).join('/'));
    if (!source || !artistId) return null;

    const name = new URLSearchParams(window.location.search).get('name') || '';

    return {
        artistId,
        source: source.toLowerCase() === 'library' ? null : source,
        name,
    };
}

// ---- Label detail (a record label's catalog, monitored like a watchlist) ----
// A static legacy page; the label MBID rides the query string so a reload /
// browser-back can re-resolve it. Purely additive, parallel to artist-detail
// but far simpler (no dynamic route, no label stack).
let _labelDetailState = { id: null, name: null };
let _labelDetailReturnTo = 'search';   // where the Back button returns to

function buildLabelDetailPath(labelId, name = null) {
    if (!labelId) throw new Error('labelId is required for label-detail navigation');
    // Real path-based route (like artist-detail) so a refresh reloads the page.
    let path = '/label-detail/' + encodeURIComponent(String(labelId));
    if (name) path += '?name=' + encodeURIComponent(name);
    return path;
}


function navigateToLabelDetail(labelId, name = null, options = {}) {
    if (!labelId) return;
    // Remember where we came from so the label-detail Back button returns there
    // (raw history.back() is unreliable through the SPA router).
    if (typeof currentPage === 'string' && currentPage && currentPage !== 'label-detail') {
        _labelDetailReturnTo = currentPage;
    }
    window._labelDetailReturnTo = _labelDetailReturnTo;   // read by label-detail.js
    // The TanStack route component re-fires this on mount; skip the reload if
    // we're already showing this exact label (mirrors navigateToArtistDetail).
    if (String(labelId) === String(_labelDetailState.id) && currentPage === 'label-detail') {
        return;
    }
    _labelDetailState = { id: String(labelId), name: name || '' };
    navigateToPage('label-detail', {
        labelId: String(labelId),
        labelName: name || '',
        skipRouteChange: options.skipRouteChange === true,
    });
}

// ===============================
// MOBILE NAVIGATION
// ===============================

function initializeMobileNavigation() {
    const hamburgerBtn = document.getElementById('hamburger-btn');
    const sidebar = document.querySelector('.sidebar');
    const overlay = document.getElementById('mobile-overlay');

    if (!hamburgerBtn || !sidebar || !overlay) return;

    // One explicit state: the drawer is open only because someone opened it at
    // a mobile width. It is not a width, and it is not carried over from the
    // desktop layout.
    function openMobileNav() {
        sidebar.classList.add('mobile-open');
        hamburgerBtn.classList.add('active');
        hamburgerBtn.setAttribute('aria-expanded', 'true');
        hamburgerBtn.setAttribute('aria-label', 'Close navigation');
        overlay.classList.add('active');
        document.body.classList.add('mobile-nav-open');
        // Focus moves into the drawer so a keyboard isn't left behind the
        // backdrop, and Escape below puts it back on the opener.
        const first = sidebar.querySelector('.nav-button, a[href], button:not([disabled])');
        if (first) first.focus();
    }

    function closeMobileNav(restoreFocus) {
        const wasOpen = sidebar.classList.contains('mobile-open');
        sidebar.classList.remove('mobile-open');
        hamburgerBtn.classList.remove('active');
        hamburgerBtn.setAttribute('aria-expanded', 'false');
        hamburgerBtn.setAttribute('aria-label', 'Open navigation');
        overlay.classList.remove('active');
        document.body.classList.remove('mobile-nav-open');
        if (wasOpen && restoreFocus === true) hamburgerBtn.focus();
    }

    hamburgerBtn.addEventListener('click', () => {
        if (sidebar.classList.contains('mobile-open')) {
            closeMobileNav();
        } else {
            openMobileNav();
        }
    });

    overlay.addEventListener('click', () => closeMobileNav());

    document.addEventListener('keydown', (event) => {
        if (event.key !== 'Escape') return;
        if (!sidebar.classList.contains('mobile-open')) return;
        closeMobileNav(true);
    });

    // Crossing the breakpoint. Going desktop -> mobile the drawer defaults
    // CLOSED: nobody asked for it, and the drawer's slide transition made the
    // flip paint a half-open panel over the page. Going mobile -> desktop we
    // just drop the mobile-only classes; the collapse preference lives in
    // html[data-sidebar] and is untouched by any of this.
    const mobileQuery = window.matchMedia ? window.matchMedia('(max-width: 768px)') : null;
    if (mobileQuery) {
        const onBreakpoint = () => {
            // Kill the slide for one frame, so the layout change itself never
            // animates across the viewport.
            sidebar.classList.add('sidebar-no-transition');
            closeMobileNav();
            requestAnimationFrame(() => {
                requestAnimationFrame(() => sidebar.classList.remove('sidebar-no-transition'));
            });
        };
        if (mobileQuery.addEventListener) mobileQuery.addEventListener('change', onBreakpoint);
        else if (mobileQuery.addListener) mobileQuery.addListener(onBreakpoint);
    }

    // Backstop for the overlay click above: the overlay is one element at a
    // fixed z-index, so anything that paints over it swallows the tap and the
    // drawer stays open. Closing on any click that lands outside the drawer
    // doesn't care what's on top. The hamburger is excluded because its own
    // handler already toggles — without this guard the two would fight and
    // re-close the drawer the instant it opened.
    document.addEventListener('click', (event) => {
        if (!sidebar.classList.contains('mobile-open')) return;
        if (sidebar.contains(event.target)) return;
        if (hamburgerBtn.contains(event.target)) return;
        closeMobileNav();
    });

    // A drag inside the drawer must never count as a tap on the link under the
    // finger. Reported as "responds to scrolling as a tap first, making it
    // change pages on each scroll" — every attempt to scroll the nav list
    // navigated instead. Browsers normally cancel the synthetic click once a
    // touch moves far enough, but they don't when the gesture scrolled nothing,
    // which is exactly the case in a drawer whose list is short or already at
    // an edge. Track the movement ourselves and swallow the click.
    //
    // Capture phase so this runs BEFORE the .nav-button handlers below and the
    // anchors' own default navigation.
    let touchStart = null;
    let touchDragged = false;
    const TAP_SLOP_PX = 8;   // a tap wobbles a few px; a drag does not

    sidebar.addEventListener('touchstart', (event) => {
        touchStart = event.touches.length === 1
            ? { x: event.touches[0].clientX, y: event.touches[0].clientY }
            : null;
        touchDragged = false;
    }, { passive: true });

    sidebar.addEventListener('touchmove', (event) => {
        if (!touchStart) return;
        // Distance, not just vertical travel. A drag across the drawer moves
        // mostly sideways and a Y-only check waves it straight through — the
        // click then lands on whatever was under the FINGER AT TOUCHSTART,
        // which is how pressing one entry and dragging away still opened it.
        const dx = event.touches[0].clientX - touchStart.x;
        const dy = event.touches[0].clientY - touchStart.y;
        if (Math.hypot(dx, dy) > TAP_SLOP_PX) {
            touchDragged = true;
        }
    }, { passive: true });

    // A drag that ends without a click must not latch either: the next click to
    // come through here may be a page's tabs opening its nav button
    // (nav-hubs.js), with no touchstart in the sidebar to clear it.
    const settleTouch = () => setTimeout(() => { touchDragged = false; }, 400);
    sidebar.addEventListener('touchend', settleTouch, { passive: true });
    sidebar.addEventListener('touchcancel', settleTouch, { passive: true });

    sidebar.addEventListener('click', (event) => {
        if (!touchDragged) return;
        touchDragged = false;          // one click per gesture; never latch
        event.preventDefault();
        event.stopPropagation();
    }, true);

    // Close sidebar on nav button click (mobile only)
    document.querySelectorAll('.nav-button').forEach(btn => {
        btn.addEventListener('click', () => {
            if (window.innerWidth <= 768) {
                closeMobileNav();
            }
        });
    });

    // The drawer lies on top of every window, so the ones Service Status and
    // Support open came up behind it. In the capture phase: the rows stop
    // their click from travelling up.
    document.querySelectorAll('.status-section, .support-button').forEach(el => {
        el.addEventListener('click', (event) => {
            if (!event.target.closest('.status-test-btn')) closeMobileNav();
        }, true);
    });

    restoreNavSections();
    initSidebarCollapse();
}

// --- Collapsible sidebar sections (persisted per section in localStorage) ---
function _navSectionItems(label) {
    const items = [];
    let el = label.nextElementSibling;
    while (el && !el.classList.contains('nav-section-label')) {
        if (el.classList.contains('nav-button')) items.push(el);
        el = el.nextElementSibling;
    }
    return items;
}
function _setNavSectionCollapsed(label, collapsed) {
    label.classList.toggle('collapsed', collapsed);
    _navSectionItems(label).forEach(it => it.classList.toggle('nav-item-hidden', collapsed));
}
function toggleNavSection(label) {
    const collapsed = !label.classList.contains('collapsed');
    _setNavSectionCollapsed(label, collapsed);
    try {
        const saved = JSON.parse(localStorage.getItem('navSections') || '{}');
        saved[label.dataset.section] = collapsed;
        localStorage.setItem('navSections', JSON.stringify(saved));
    } catch (e) { /* localStorage unavailable — collapse still works for the session */ }
}
function restoreNavSections() {
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem('navSections') || '{}'); } catch (e) { saved = {}; }
    const path = (window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname);
    document.querySelectorAll('.nav-section-label').forEach(label => {
        // Expanded by default; collapsed only when the user explicitly collapsed it.
        let collapsed = saved[label.dataset.section] === true;
        // Never collapse the section holding the current page — the active item must stay visible.
        if (_navSectionItems(label).some(it => it.getAttribute('href') === path)) collapsed = false;
        _setNavSectionCollapsed(label, collapsed);
    });
}

// --- Collapsible sidebar (#1155, wishx) ---
// Two states: full width, or icons only. The width itself is CSS
// (--sidebar-w keyed off html[data-sidebar="collapsed"]); this only decides
// which state is on and remembers it. The attribute is applied before paint by
// the inline script in index.html's <head> — this runs later and just keeps the
// button label and the icon tooltips in sync, so the two must agree on the key.
const SIDEBAR_COLLAPSE_KEY = 'sidebarCollapsed';

function isSidebarCollapsed() {
    return document.documentElement.getAttribute('data-sidebar') === 'collapsed';
}

function setSidebarCollapsed(collapsed) {
    const sidebar = document.querySelector('.sidebar');
    const canAnimate = sidebar && window.matchMedia
        && window.matchMedia('(min-width: 769px)').matches
        && !document.body.classList.contains('reduce-effects')
        && !document.body.classList.contains('max-performance');
    const fromWidth = canAnimate ? sidebar.getBoundingClientRect().width : 0;
    const targetWidth = collapsed ? 68 : 240;

    if (canAnimate) {
        sidebar.style.transition = 'none';
        sidebar.style.width = `${fromWidth}px`;
        sidebar.style.minWidth = `${fromWidth}px`;
        sidebar.style.maxWidth = `${fromWidth}px`;
        sidebar.style.flexBasis = `${fromWidth}px`;
        sidebar.offsetWidth; // commit the starting width before the state flips
    }

    // Expanded carries no attribute so the plain :root width applies — one less
    // state for the CSS to special-case.
    if (collapsed) document.documentElement.setAttribute('data-sidebar', 'collapsed');
    else document.documentElement.removeAttribute('data-sidebar');

    if (canAnimate) {
        const transition = 'width 420ms cubic-bezier(0.22, 1, 0.36, 1), min-width 420ms cubic-bezier(0.22, 1, 0.36, 1), max-width 420ms cubic-bezier(0.22, 1, 0.36, 1), flex-basis 420ms cubic-bezier(0.22, 1, 0.36, 1)';
        requestAnimationFrame(() => {
            sidebar.style.transition = transition;
            sidebar.style.width = `${targetWidth}px`;
            sidebar.style.minWidth = `${targetWidth}px`;
            sidebar.style.maxWidth = `${targetWidth}px`;
            sidebar.style.flexBasis = `${targetWidth}px`;
        });
        const clearInlineAnimation = (event) => {
            if (event.target !== sidebar || event.propertyName !== 'width') return;
            sidebar.removeEventListener('transitionend', clearInlineAnimation);
            sidebar.style.transition = '';
            sidebar.style.width = '';
            sidebar.style.minWidth = '';
            sidebar.style.maxWidth = '';
            sidebar.style.flexBasis = '';
        };
        sidebar.addEventListener('transitionend', clearInlineAnimation);
    }

    try {
        if (collapsed) localStorage.setItem(SIDEBAR_COLLAPSE_KEY, '1');
        else localStorage.removeItem(SIDEBAR_COLLAPSE_KEY);
    } catch (e) { /* localStorage blocked — works for the session */ }
    const btn = document.getElementById('sidebar-collapse-toggle');
    if (btn) {
        const label = collapsed ? 'Expand sidebar' : 'Collapse sidebar';
        btn.title = label;
        btn.setAttribute('aria-label', label);
        btn.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
    }
    syncSidebarNavTitles(collapsed);
    return collapsed;
}

function toggleSidebarCollapsed() {
    return setSidebarCollapsed(!isSidebarCollapsed());
}

// Collapsed hides .nav-text, so the icon is all that's left to go on. Native
// title rather than a styled tooltip: .nav-button is overflow:hidden and the
// sidebar's stacking context is already delicate (see the visualiser's z-index
// note in style.css), so a ::after bubble would be clipped or fight for layer.
function syncSidebarNavTitles(collapsed) {
    document.querySelectorAll('.sidebar-nav .nav-button').forEach(btn => {
        if (!collapsed) { btn.removeAttribute('title'); return; }
        const label = (btn.querySelector('.nav-text')?.textContent || '').trim();
        if (label) btn.title = label;
    });
}

function initSidebarCollapse() {
    // Re-apply what the <head> script already read, so the button label and the
    // icon tooltips match the state on first load too.
    setSidebarCollapsed(isSidebarCollapsed());
}

/**
 * The wishlist hero button's behaviour, extracted from initializeWatchlist's
 * click closure to a NAMED top-level function so the React dashboard header
 * can call it too (window.openWishlistFromHero). It stays in init.js because
 * it reads activeDownloadProcesses / WishlistModalState / rehydrateModal —
 * all script-scoped, unreachable from a module. The body is the closure's,
 * verbatim.
 */
async function openWishlistFromHero() {
    // Fast path: check if we already know about an active wishlist process
    const clientProcess = activeDownloadProcesses['wishlist'];
    if (clientProcess && clientProcess.modalElement && document.body.contains(clientProcess.modalElement)) {
        clientProcess.modalElement.style.display = 'flex';
        WishlistModalState.setVisible();
        return;
    }
    // Slow path: ask the server (with timeout to prevent button feeling dead)
    try {
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 2000);
        const resp = await fetch('/api/active-processes', { signal: controller.signal });
        clearTimeout(timeout);
        if (resp.ok) {
            const data = await resp.json();
            const serverProcess = (data.active_processes || []).find(p => p.playlist_id === 'wishlist');
            if (serverProcess) {
                try {
                    WishlistModalState.clearUserClosed();
                    await rehydrateModal(serverProcess, true);
                } catch (e) {
                    console.debug('Rehydration failed, navigating to page:', e);
                    navigateToPage('wishlist');
                }
                return;
            }
        }
    } catch (e) {
        // Timeout or network error — just navigate
    }
    navigateToPage('wishlist');
}

function initializeWatchlist() {
    // Watchlist button navigates to watchlist page
    const watchlistButton = document.getElementById('watchlist-button');
    if (watchlistButton) {
        watchlistButton.addEventListener('click', () => navigateToPage('watchlist'));
    }

    // Wishlist button: quick check for active download, otherwise navigate to page
    const wishlistButton = document.getElementById('wishlist-button');
    if (wishlistButton) {
        wishlistButton.addEventListener('click', openWishlistFromHero);
    }

    // Update watchlist count initially
    updateWatchlistButtonCount();

    // Update count every 10 seconds
    setInterval(updateWatchlistButtonCount, 10000);

    // The wishlist SIDEBAR badge's poll. This used to start from
    // loadDashboardData on every dashboard visit (and leak — the interval was
    // never cleared, so in steady state it ran app-wide anyway). The dashboard
    // is React now and loadDashboardData is gone, so the poll lives here with
    // its watchlist twin; updateWishlistCount itself skips ticks while the
    // socket pushes.
    setInterval(updateWishlistCount, 10000);

    console.log('Watchlist system initialized');
}

// The sidebar's page ids are coarser than the URL space: several distinct routes
// share one page id (/audiobooks, /audiobooks/<asin>, /audiobooks/library, ...).
// Comparing page ids in navigateToPage's early-return used to swallow "go home"
// clicks from any sub-route, because the click looked like a no-op even though
// the URL was different and the click handler had already preventDefaulted the
// anchor. The guard now compares the resolved target path against the current
// path (see _navGuardPath), so a nav item is a reliable way back to its
// section's home page. The pointerdown/click double-fire is absorbed by the
// _lastNavTarget echo token below, restoring the old synchronous no-op.
function _navTargetPath(pageId, options = {}) {
    if (pageId === 'dashboard') return '/';
    if (pageId === 'artist-detail' && options.artistId) {
        return buildArtistDetailPath(options.artistId, options.artistSource, options.artistName, options.focusAlbumId);
    }
    if (pageId === 'label-detail' && options.labelId) {
        return buildLabelDetailPath(options.labelId, options.labelName);
    }
    return '/' + pageId;
}

// What the TanStack bridge actually navigates to for a pageId — the guard
// must compare against this, not the fallback branch's pushState path. They
// differ in one place: the bridge takes the dashboard to '/dashboard' (the
// route manifest path) while the legacy fallback pushes '/'.
function _navGuardPath(pageId, options = {}) {
    if (pageId === 'dashboard') return '/dashboard';
    return _navTargetPath(pageId, options);
}

function _normalizeNavPath(path) {
    const stripped = window.SoulSyncURL?.strip(String(path || '')) ?? String(path || '');
    const bare = stripped.split('?')[0].split('#')[0];
    if (bare.length > 1 && bare.endsWith('/')) return bare.slice(0, -1);
    return bare || '/';
}

// The sidebar fires navigateToPage twice per mouse click: pointerdown (for an
// instant response) and click ~100-200ms later. The guard above compares
// against window.location.pathname, which only changes once TanStack commits
// the navigation — async — so without its own synchronous signal the
// click-phase call would fire a second router.navigate to the same target
// (double loaders, double history entries). This records the last target
// synchronously; the echo honors it exactly once and stands down. History
// traversals (Back/forward) bypass navigateToPage, so popstate clears it.
let _lastNavTarget = null;
let _lastNavAt = 0;
// Just wider than the pointerdown->click gap (~150ms). A stale token can
// swallow at most one legitimate click before it expires or is consumed,
// so keep the window tight.
const _NAV_ECHO_WINDOW_MS = 1000;

function _noteNavTarget(target) {
    _lastNavTarget = target;
    _lastNavAt = Date.now();
}

function _isNavEcho(target) {
    if (_lastNavTarget !== target) return false;
    if (Date.now() - _lastNavAt > _NAV_ECHO_WINDOW_MS) {
        _lastNavTarget = null;
        return false;
    }
    _lastNavTarget = null;
    return true;
}

window.addEventListener('popstate', () => { _lastNavTarget = null; });

function navigateToPage(pageId, options = {}) {
    navigationEpoch += 1;

    const navTarget = _normalizeNavPath(_navGuardPath(pageId, options));
    // a query asks for one list of a page, also when that page is open already
    if (!options.forceReload && !options.query
        && (navTarget === _normalizeNavPath(window.location.pathname) || _isNavEcho(navTarget))) return;
    _noteNavTarget(navTarget);

    // Permission guard — redirect to home page if not allowed
    if (!isPageAllowed(pageId)) {
        const home = getProfileHomePage();
        if (home !== currentPage && isPageAllowed(home)) {
            openProfileHomePage(home, options);
        }
        return;
    }

    if (pageId === 'artist-detail' && !options.artistId) {
        return false;
    }
    if (pageId === 'label-detail' && !options.labelId) {
        return false;
    }

    const router = getWebRouter();
    if (router && !options.skipRouteChange) {
        notifyPageWillChange(pageId);
        const route = router.routeManifest?.find((entry) => entry.pageId === pageId);
        if (route?.kind === 'react') {
            showReactHost(pageId);
            setActivePageChrome(pageId);
        } else if (route?.kind === 'legacy' && pageId !== 'artist-detail' && pageId !== 'label-detail') {
            // Show legacy page immediately — don't wait for TanStack Router's async cycle
            showLegacyPage(pageId);
            setActivePageChrome(pageId);
            _optimisticNavPageId = pageId;
            // Defer data loading until the browser is idle, so the page paints AND
            // becomes scrollable before heavy sync init (settings form wiring, etc.)
            // runs. Falls back to a macrotask where requestIdleCallback is missing.
            _scheduleHeavyInit(() => loadPageData(pageId));
        }
        return router.navigateToPage(pageId, {
            replace: options.replace === true,
            query: options.query,
            artistId: options.artistId,
            artistSource: options.artistSource,
            artistName: options.artistName,
            focusAlbumId: options.focusAlbumId,
            labelId: options.labelId,
            labelName: options.labelName,
        });
    }

    // Fallback path for initial bootstrap or environments without TanStack routing.
    const route = router?.routeManifest?.find((entry) => entry.pageId === pageId);
    notifyPageWillChange(pageId);
    const legacyPageElement = document.getElementById(`${pageId}-page`);
    if (route?.kind === 'react' || !legacyPageElement) {
        showReactHost(pageId);
        setActivePageChrome(pageId);
    } else {
        activatePage(pageId, { forceReload: options.forceReload === true });
    }

    if (!options.skipPushState) {
        const urlPath = _navTargetPath(pageId, options);
        if ((window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname) !== urlPath) {
            if (options.replace === true) {
                history.replaceState({ page: pageId }, '', urlPath);
            } else {
                history.pushState({ page: pageId }, '', urlPath);
            }
        }
    }

    return true;
}

async function loadPageData(pageId) {
    try {
        // Stop any active polling when navigating away
        stopDbStatsPolling();
        stopDbUpdatePolling();
        stopWishlistCountPolling();
        stopLogPolling();
        // Stop watchlist/wishlist page timers when navigating away
        if (wishlistCountdownInterval) { clearInterval(wishlistCountdownInterval); wishlistCountdownInterval = null; }
        if (pageId !== 'sync') {
            cleanupBeatportContent();
        }
        switch (pageId) {
            // No 'dashboard' case: React owns /dashboard — the whole bento
            // grid — and loadPageData only runs for legacy-kind pages.
            // loadDashboardData (and its three leaked intervals) is deleted;
            // every card hydrates itself on mount.
            // No 'sync' case: React owns /sync, and loadPageData only runs for
            // legacy-kind pages, so this could never fire again.
            // No 'search' case: React owns /search — BOTH panels, enhanced and
            // basic — and loadPageData only runs for legacy-kind pages, so this
            // could never fire again. search.js, which used to bind the basic
            // panel, is deleted.
            // No 'label-detail' case: React owns /label-detail, and loadPageData
            // only runs for legacy-kind pages. The vanilla renderer it used to
            // call (label-detail.js) is deleted.
            // No 'active-downloads' case: React owns /active-downloads, and
            // loadPageData only runs for legacy-kind pages. The vanilla page
            // it used to call lives in pages-extra.js and is deleted.
            // No 'library' case: React owns /library, and loadPageData only runs
            // for legacy-kind pages. resolvePageId() returns null for a React
            // path and #library-page no longer exists, so neither route into
            // here can reach it — and initializeLibraryPage is deleted.
            case 'artist-detail':
                // Artist detail page is entered through the route handoff and legacy navigator.
                break;
            case 'discover':
                if (!discoverPageInitialized) {
                    if (typeof loadDiscoverPage === 'function') loadDiscoverPage();
                    discoverPageInitialized = true;
                }
                // Already initialized — DOM content persists, no reload needed
                break;
            // No 'playlist-explorer' case: React owns /playlist-explorer, and
            // loadPageData only runs for legacy-kind pages. The vanilla page it
            // used to call lived in pages-extra.js and is deleted, along with
            // #playlist-explorer-page.
            // 'settings' is React (src/routes/settings/route.tsx, SETTINGS_PORT.md
            // step V4c): it opens the page itself, as this case did
            case 'hydrabase':
                // Check connection status and pre-fill saved credentials
                try {
                    const hsResp = await fetch('/api/hydrabase/status');
                    const hsData = await hsResp.json();
                    _hydrabaseConnected = hsData.connected;
                    document.getElementById('hydra-connection-status').textContent = hsData.connected ? 'Connected' : 'Disconnected';
                    document.getElementById('hydra-connection-status').style.color = hsData.connected ? 'rgb(var(--accent-light-rgb))' : '#888';
                    document.getElementById('hydra-connect-btn').textContent = hsData.connected ? 'Disconnect' : 'Connect';
                    // Pre-fill saved credentials
                    if (hsData.saved_url) {
                        document.getElementById('hydra-ws-url').value = hsData.saved_url;
                    }
                    if (hsData.saved_api_key) {
                        document.getElementById('hydra-api-key').value = hsData.saved_api_key;
                    }
                    // Update peer count
                    if (hsData.peer_count !== null && hsData.peer_count !== undefined) {
                        document.getElementById('hydra-peer-count').textContent = `Peers: ${hsData.peer_count}`;
                    }
                } catch (e) { }
                // Load comparisons
                loadHydrabaseComparisons();
                break;
            // 'tools' is a React route now (P7). initializeToolsPage() wired the
            // vanilla cards AND called switchRepairTab('jobs') + a 10s
            // fetchAndUpdateDbStats interval — all of which write into ids and
            // classes the React page renders, so leaving this case in would have
            // it stomping React's own DOM on every visit.
            // 'wishlist' is a React route now — navigateToPage shows the React
            // host and never calls loadPageData for it.
            case 'automations':
                await loadAutomations();
                break;
            // 'chat' is a React route now: chat.js draws no page and has no
            // open() any more (it keeps the badges, toasts and builders).
            case 'help':
                initializeDocsPage();
                break;
        }
    } catch (error) {
        console.error(`Error loading ${pageId} data:`, error);
        showToast(`Failed to load ${pageId} data`, 'error');
    }
}

// ---- Dashboard cursor-following accent blob (two-layer liquid) ----
// Both layers lerp toward a target point: the cursor when it's hovering
// any .dash-card, otherwise the grid center (idle resting position).
// Core layer (--blob-x/y) follows faster, halo (--blob-x-soft/y-soft)
// trails. Each card renders both layers and clips them to its own bounds
// via overflow:hidden, so the blob spans the bento while gaps stay dark.
// Disabled entirely when body.reduce-effects is set.
(function initDashboardCursorBlob() {
    let grid = null;
    let cards = [];
    let cardRects = [];               // cached rects, refreshed each frame
    let targetX = 0, targetY = 0;
    let coreX = 0, coreY = 0;
    let softX = 0, softY = 0;
    let rafId = 0;
    let attached = false;
    let centeredOnce = false;

    const RECENTER_DELAY_MS = 1500;
    let recenterTimer = 0;

    const isReduced = () => document.body.classList.contains('reduce-effects')
        || document.body.classList.contains('max-performance');

    const gridCenter = () => {
        const r = grid.getBoundingClientRect();
        return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
    };

    // Two-pass per frame: read all rects first (one layout flush), then
    // write all CSS vars (no further reads). Avoids per-card layout thrash.
    const tick = () => {
        if (isReduced()) { rafId = 0; return; }

        coreX += (targetX - coreX) * 0.040;
        coreY += (targetY - coreY) * 0.040;
        softX += (targetX - softX) * 0.022;
        softY += (targetY - softY) * 0.022;

        const n = cards.length;
        if (cardRects.length !== n) cardRects.length = n;
        for (let i = 0; i < n; i++) cardRects[i] = cards[i].getBoundingClientRect();
        for (let i = 0; i < n; i++) {
            const r = cardRects[i];
            const s = cards[i].style;
            s.setProperty('--blob-x',      (coreX - r.left) + 'px');
            s.setProperty('--blob-y',      (coreY - r.top)  + 'px');
            s.setProperty('--blob-x-soft', (softX - r.left) + 'px');
            s.setProperty('--blob-y-soft', (softY - r.top)  + 'px');
        }

        const dx = Math.abs(targetX - softX) + Math.abs(targetX - coreX);
        const dy = Math.abs(targetY - softY) + Math.abs(targetY - coreY);
        if (dx + dy > 0.4) rafId = requestAnimationFrame(tick);
        else rafId = 0;
    };

    const ensureLoop = () => {
        if (!rafId && !isReduced()) rafId = requestAnimationFrame(tick);
    };

    const cancelRecenter = () => {
        if (recenterTimer) { clearTimeout(recenterTimer); recenterTimer = 0; }
    };
    const recenterNow = () => {
        recenterTimer = 0;
        if (!grid) return;
        const c = gridCenter();
        targetX = c.x; targetY = c.y;
        ensureLoop();
    };
    const scheduleRecenter = () => {
        if (recenterTimer) return;
        recenterTimer = setTimeout(recenterNow, RECENTER_DELAY_MS);
    };

    // Snap the blob to grid center the first time the grid becomes
    // measurable (page may not be visible at DOMContentLoaded).
    const snapToCenterIfReady = () => {
        if (!grid || centeredOnce) return;
        const r = grid.getBoundingClientRect();
        if (r.width === 0 || r.height === 0) return;  // not visible yet
        const c = { x: r.left + r.width / 2, y: r.top + r.height / 2 };
        targetX = coreX = softX = c.x;
        targetY = coreY = softY = c.y;
        centeredOnce = true;
        ensureLoop();
    };

    function attach() {
        if (attached) return;
        grid = document.querySelector('.dash-grid');
        if (!grid) return;
        attached = true;
        cards = Array.from(grid.querySelectorAll('.dash-card'));

        snapToCenterIfReady();

        grid.addEventListener('pointermove', (e) => {
            if (isReduced()) return;
            const onCard = e.target && e.target.closest && e.target.closest('.dash-card');
            if (onCard) {
                cancelRecenter();
                targetX = e.clientX;
                targetY = e.clientY;
                ensureLoop();
            } else {
                scheduleRecenter();
            }
        });
        grid.addEventListener('pointerleave', () => {
            if (!isReduced()) scheduleRecenter();
        });
        window.addEventListener('resize', () => {
            if (isReduced()) return;
            // Idle: snap immediately. Active: respect the existing delay.
            if (!recenterTimer) recenterNow();
        });

        // Re-resolve cards when active-downloads card toggles visibility.
        const cardObserver = new MutationObserver(() => {
            cards = Array.from(grid.querySelectorAll('.dash-card'));
            ensureLoop();
        });
        cardObserver.observe(grid, { childList: true, subtree: false, attributes: true, attributeFilter: ['style', 'class'] });

        // If the grid was hidden at attach time, snap once it becomes
        // measurable (page navigation, tab switch).
        if (!centeredOnce && 'IntersectionObserver' in window) {
            const visObserver = new IntersectionObserver((entries) => {
                for (const ent of entries) {
                    if (ent.isIntersecting) { snapToCenterIfReady(); break; }
                }
            });
            visObserver.observe(grid);
        }

        // React to reduce-effects toggle on body class.
        const bodyObserver = new MutationObserver(() => {
            if (isReduced()) {
                cancelRecenter();
                if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
            } else {
                centeredOnce = false;
                snapToCenterIfReady();
            }
        });
        bodyObserver.observe(document.body, { attributes: true, attributeFilter: ['class'] });
    }

    whenPageReady(attach);
    // Also retry on full load — covers late-mounted markup.
    window.addEventListener('load', () => {
        attach();
        snapToCenterIfReady();
    });
})();


// ===========================================
// APP BOOT
// ===========================================

/**
 * Hydrate the persisted download bubbles, then navigate to the landing page.
 *
 * Moved here from search.js when basic search was ported to React and that
 * file was deleted. It never had anything to do with search — it is the boot
 * routine, and init.js is where it is called from.
 */
async function loadInitialData() {
    try {
        const initialPath = (window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname);
        const initialNavigationEpoch = navigationEpoch;

        // the downloads you left running (the bubbles, the discover bar) draw
        // themselves when they're here. the page doesn't wait for them: it used
        // to stay hidden through all three, one after the other, on every start.
        //
        // `hydrateDiscoverDownloadsFromSnapshot` is published by the REACT
        // bundle at module load (see -discover.use-download-bar.ts), unlike the
        // two above it which live in shared-helpers.js. So when that bundle
        // fails to arrive — blocked, 404, offline dev server — the bare call
        // threw a ReferenceError that escaped to the catch below, skipping the
        // navigateToPage() further down. The user got the shell with no page
        // inside it at all. One absent feature must not cost the whole startup.
        try {
            void hydrateArtistBubblesFromSnapshot();
            void hydrateSearchBubblesFromSnapshot();
            // typeof on an undeclared identifier is safe; a bare call is not.
            if (typeof hydrateDiscoverDownloadsFromSnapshot === 'function') {
                void hydrateDiscoverDownloadsFromSnapshot();
            } else {
                console.warn('[init] discover download hydration unavailable — the React bundle did not load');
            }
        } catch (hydrationError) {
            console.warn('[init] snapshot hydration failed; navigating anyway', hydrationError);
        }

        // Navigate to user's home page (or dashboard for admin)
        const homePage = getProfileHomePage();
        const urlPage = _getPageFromPath();
        // media-aware: /wishlist?media=tv is the video wishlist, gated by that page
        let targetPage = (urlPage && urlPage !== 'dashboard' && isPageAccessAllowed(urlPage, window.location.search))
            ? urlPage
            : homePage;

        // A real navigation during startup means abandon it — whatever the user
        // asked for wins, and it has already activated its own page.
        if (navigationEpoch !== initialNavigationEpoch) {
            return;
        }

        // the landing is a video page (their video home, or the video side's
        // landing when no music page opens for them): the video side opens
        // it and the music boot picks no page of its own, so the two never
        // race for the screen. on the bare address only: any other url the
        // music side doesn't know is the video side's own deep link.
        if (targetPage.startsWith('video-')) {
            if (PF_BOOT_PATH === '/') openProfileHomePage(targetPage, { replace: true });
            return;
        }

        // The pathname changing is NOT the same thing. React's root route
        // redirects "/" to the profile's home path in beforeLoad (see
        // routes/index.tsx), which rewrites location.pathname while this async
        // function is still mid-flight. Treating that as "the user navigated
        // away" and returning meant showReactHost() below never ran: the URL
        // read /dashboard while the React host was never activated, so the page
        // was blank until you navigated by hand. Desktop wins that race and
        // never sees it; a phone is slow enough to lose it. A redirect only
        // answers the question startup was already asking, so adopt it.
        if ((window.SoulSyncURL?.strip(window.location.pathname) ?? window.location.pathname) !== initialPath) {
            const redirectedPage = _getPageFromPath();
            if (redirectedPage && isPageAccessAllowed(redirectedPage, window.location.search)) {
                targetPage = redirectedPage;
            }
        }

        if (targetPage === 'artist-detail') {
            const artistRoute = typeof parseArtistDetailPath === 'function' ? parseArtistDetailPath() : null;
            if (artistRoute && typeof navigateToArtistDetail === 'function') {
                navigateToArtistDetail(artistRoute.artistId, artistRoute.name || '', artistRoute.source);
            }
            return;
        }

        // Always apply the target page to the legacy shell chrome.
        const router = getWebRouter();
        const route = router?.routeManifest?.find((entry) => entry.pageId === targetPage);

        if (route?.kind === 'react') {
            showReactHost(targetPage);
            setActivePageChrome(targetPage);
            // Keep nested react-tab URLs like /import/auto or /import/singles intact.
            return;
        }

        navigateToPage(targetPage, { forceReload: true });
    } catch (error) {
        console.error('Error loading initial data:', error);
    }
}
