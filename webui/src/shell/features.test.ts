/**
 * #1909 (neonmaus): each profile can hide the parts of soulsync it doesn't
 * use. These pin the sidebar filter, the pre-paint replay in index.html and
 * the load/save round trip.
 */

import { HttpResponse, http } from 'msw';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { server } from '@/test/msw';

import {
  applyFeatures,
  FEATURES_CACHE_KEY,
  FEATURES_CHANGED_EVENT,
  getFeatures,
  installFeatures,
  isFeatureOn,
  LOCKED_ATTR,
  renderOffer,
  loadFeatures,
  resetSideMemory,
  saveFeatures,
  showFeature,
} from './features';
import { NOTE_ID } from './hidden-page-note';

const SIDEBAR = `
  <div class="side-toggle"></div>
  <nav class="sidebar-nav">
    <a class="nav-button" data-page="dashboard"></a>
    <button class="nav-section-label" data-section="find"></button>
    <a class="nav-button" data-page="search"></a>
    <a class="nav-button" data-page="podcasts"></a>
    <a class="nav-button" data-page="audiobooks"></a>
    <button class="nav-section-label" data-section="system"></button>
    <a class="nav-button" data-page="chat"></a>
    <a class="nav-button" data-page="tools"></a>
  </nav>
  <nav class="sidebar-nav video-nav">
    <a class="nav-button" data-video-page="video-dashboard"></a>
    <button class="nav-section-label" data-section="video-system"></button>
    <a class="nav-button" data-video-page="video-chat"></a>
  </nav>`;

const hidden = (sel: string) =>
  document.querySelector(sel)!.classList.contains('nav-feature-hidden');

function payload(off: string[], pages: string[]) {
  return {
    success: true,
    features: [],
    groups: [],
    presets: [],
    off,
    preset: off.length ? 'custom' : 'full',
    hidden_pages: pages,
  };
}

beforeEach(() => {
  document.body.innerHTML = SIDEBAR;
  localStorage.clear();
  resetSideMemory();
});

afterEach(() => {
  server.resetHandlers();
  document.body.innerHTML = '';
  document.documentElement.removeAttribute('data-features-off');
  document.documentElement.removeAttribute(LOCKED_ATTR);
});

describe('the sidebar filter', () => {
  it('hides the pages of what is off and nothing else', () => {
    applyFeatures(['podcasts'], ['podcasts']);
    expect(hidden('[data-page="podcasts"]')).toBe(true);
    expect(hidden('[data-page="search"]')).toBe(false);
    expect(hidden('[data-page="audiobooks"]')).toBe(false);
    expect(document.documentElement.getAttribute('data-features-off')).toBe('podcasts');
  });

  it('drops a section title once nothing under it shows', () => {
    applyFeatures(['chat', 'tools'], ['chat', 'tools', 'video-chat']);
    expect(hidden('[data-section="system"]')).toBe(true);
    expect(hidden('[data-section="find"]')).toBe(false);
    expect(hidden('[data-section="video-system"]')).toBe(true);
  });

  it('counts a page the profile may not open as gone too', () => {
    // init.js hides pages a profile isn't given with style.display
    document.querySelector<HTMLElement>('[data-page="tools"]')!.style.display = 'none';
    applyFeatures(['chat'], ['chat']);
    expect(hidden('[data-section="system"]')).toBe(true);
  });

  it('puts everything back when a feature comes back on', () => {
    applyFeatures(['chat', 'tools'], ['chat', 'tools']);
    applyFeatures([], []);
    expect(hidden('[data-page="chat"]')).toBe(false);
    expect(hidden('[data-section="system"]')).toBe(false);
  });

  it('hides the audio/video switch with the video side', () => {
    applyFeatures(['video'], ['video-dashboard', 'video-chat']);
    expect(hidden('.side-toggle')).toBe(true);
    applyFeatures([], []);
    expect(hidden('.side-toggle')).toBe(false);
  });

  it('moves someone parked on the video side back to music', () => {
    const calls: unknown[][] = [];
    (window as { _switchAppSide?: unknown })._switchAppSide = (...a: unknown[]) => calls.push(a);
    document.body.setAttribute('data-side', 'video');
    applyFeatures(['video'], ['video-dashboard']);
    expect(calls).toEqual([['music', { force: true }]]);
    delete (window as { _switchAppSide?: unknown })._switchAppSide;
    document.body.removeAttribute('data-side');
  });
});

describe('a side off for the whole server (#2973)', () => {
  const answer = (off: string[], sidesOff: string[], pages: string[]) =>
    server.use(
      http.get('*/api/profiles/me/features', () =>
        HttpResponse.json({ ...payload(off, pages), sides_off: sidesOff }),
      ),
    );

  it('leaves the menu of someone who never hid it, from the first frame on', async () => {
    answer([], ['video', 'podcasts'], ['podcasts', 'video-dashboard', 'video-chat']);
    await loadFeatures();
    expect(hidden('[data-page="podcasts"]')).toBe(true);
    expect(hidden('.side-toggle')).toBe(true);
    expect(isFeatureOn('podcasts')).toBe(false);
    expect(isFeatureOn('discover')).toBe(true);
    // the next page load starts with it gone
    expect(JSON.parse(localStorage.getItem(FEATURES_CACHE_KEY)!).off).toEqual([
      'video',
      'podcasts',
    ]);
    // and it's back once the server's switch is
    answer([], [], []);
    await loadFeatures();
    expect(hidden('[data-page="podcasts"]')).toBe(false);
    expect(hidden('.side-toggle')).toBe(false);
  });

  it('never becomes their own pick when they show something else again', async () => {
    const saved: unknown[] = [];
    answer(['chat', 'tools'], ['video'], ['chat', 'tools', 'video-dashboard', 'video-chat']);
    server.use(
      http.post('*/api/profiles/me/features', async ({ request }) => {
        saved.push(await request.json());
        return HttpResponse.json({ ...payload(['tools'], ['tools']), sides_off: ['video'] });
      }),
    );
    await loadFeatures();
    await showFeature('chat');
    expect(saved).toEqual([{ off: ['tools'] }]);
  });
});

describe('the pre-paint replay in index.html', () => {
  // the inline script under the sidebar hides the cached answer before the
  // shell bundle loads. it has to land on exactly what applyFeatures does,
  // or the sidebar jumps when the bundle takes over.
  const html = readFileSync(resolve(__dirname, '../../index.html'), 'utf8');
  const start = html.indexOf("JSON.parse(localStorage.getItem('ss_features')");
  const open = html.lastIndexOf('<script>', start);
  const close = html.indexOf('</script>', start);
  const source = html.slice(open + '<script>'.length, close);

  it('is there and reads the same cache key', () => {
    expect(start).toBeGreaterThan(0);
    expect(FEATURES_CACHE_KEY).toBe('ss_features');
  });

  it('matches applyFeatures', () => {
    const off = ['chat', 'tools', 'video', 'podcasts'];
    const pages = ['chat', 'tools', 'podcasts', 'video-dashboard', 'video-chat'];
    localStorage.setItem('ss_features', JSON.stringify({ off, pages }));
    new Function(source)();
    const replay = [...document.querySelectorAll('*')].map((el) =>
      el.classList.contains('nav-feature-hidden'),
    );
    const attr = document.documentElement.getAttribute('data-features-off');

    document.body.innerHTML = SIDEBAR;
    applyFeatures(off, pages);
    const live = [...document.querySelectorAll('*')].map((el) =>
      el.classList.contains('nav-feature-hidden'),
    );
    expect(replay).toEqual(live);
    expect(replay.some(Boolean)).toBe(true);
    expect(attr).toBe(document.documentElement.getAttribute('data-features-off'));
  });

  it('does nothing without a cache, or with a broken one', () => {
    new Function(source)();
    localStorage.setItem('ss_features', '{nope');
    new Function(source)();
    expect(document.querySelectorAll('.nav-feature-hidden')).toHaveLength(0);
  });

  it('3-way side toggle hides games or video individually and matches pre-paint replay', () => {
    const THREE_SIDES = `
      <div class="side-toggle">
        <button class="side-toggle-btn" data-side-target="music"></button>
        <button class="side-toggle-btn" data-side-target="video"></button>
        <button class="side-toggle-btn" data-side-target="games"></button>
      </div>
      <nav class="sidebar-nav games-nav">
        <a class="nav-button" data-games-page="games-dashboard"></a>
        <a class="nav-button" data-games-page="games-tools"></a>
      </nav>`;
    document.body.innerHTML = THREE_SIDES;
    applyFeatures(['games'], ['games-dashboard', 'games-tools']);
    expect(
      document
        .querySelector('[data-side-target="games"]')
        ?.classList.contains('nav-feature-hidden'),
    ).toBe(true);
    expect(
      document
        .querySelector('[data-side-target="video"]')
        ?.classList.contains('nav-feature-hidden'),
    ).toBe(false);
    expect(document.querySelector('.side-toggle')?.classList.contains('nav-feature-hidden')).toBe(
      false,
    );
    expect(document.querySelector('.side-toggle')?.getAttribute('data-visible-sides')).toBe('2');

    applyFeatures(['video', 'games'], ['games-dashboard', 'games-tools']);
    expect(document.querySelector('.side-toggle')?.classList.contains('nav-feature-hidden')).toBe(
      true,
    );
    expect(document.querySelector('.side-toggle')?.getAttribute('data-visible-sides')).toBe('1');
  });
});

describe('load and save', () => {
  it('loads the server answer, caches it and tells React', async () => {
    server.use(
      http.get('*/api/profiles/me/features', () =>
        HttpResponse.json(payload(['chat'], ['chat', 'video-chat'])),
      ),
    );
    let told = 0;
    const onChange = () => told++;
    window.addEventListener(FEATURES_CHANGED_EVENT, onChange);
    await loadFeatures();
    window.removeEventListener(FEATURES_CHANGED_EVENT, onChange);

    expect(told).toBe(1);
    expect(isFeatureOn('chat')).toBe(false);
    expect(isFeatureOn('podcasts')).toBe(true);
    expect(hidden('[data-page="chat"]')).toBe(true);
    expect(JSON.parse(localStorage.getItem(FEATURES_CACHE_KEY)!)).toEqual({
      off: ['chat'],
      pages: ['chat', 'video-chat'],
      locked: false,
    });
  });

  it('keeps what it had when the server does not answer', async () => {
    server.use(
      http.get('*/api/profiles/me/features', () =>
        HttpResponse.json(payload(['tools'], ['tools'])),
      ),
    );
    await loadFeatures();
    server.use(http.get('*/api/profiles/me/features', () => HttpResponse.error()));
    await loadFeatures();
    expect(getFeatures().off).toEqual(['tools']);
    expect(hidden('[data-page="tools"]')).toBe(true);
  });

  it('a failed save throws and changes nothing', async () => {
    server.use(
      http.get('*/api/profiles/me/features', () => HttpResponse.json(payload([], []))),
      http.post('*/api/profiles/me/features', () =>
        HttpResponse.json({ success: false, error: 'disk full' }, { status: 500 }),
      ),
    );
    await loadFeatures();
    await expect(saveFeatures({ off: ['chat'] })).rejects.toThrow('disk full');
    expect(isFeatureOn('chat')).toBe(true);
    expect(hidden('[data-page="chat"]')).toBe(false);
  });

  it('a save posts the choice and applies the answer', async () => {
    let body: unknown = null;
    server.use(
      http.post('*/api/profiles/me/features', async ({ request }) => {
        body = await request.json();
        return HttpResponse.json(payload(['podcasts', 'audiobooks'], ['podcasts', 'audiobooks']));
      }),
    );
    await saveFeatures({ preset: 'simple' });
    expect(body).toEqual({ preset: 'simple' });
    expect(hidden('[data-page="audiobooks"]')).toBe(true);
  });

  it('install primes from the cache and exposes the api', () => {
    localStorage.setItem(FEATURES_CACHE_KEY, JSON.stringify({ off: ['stats'], pages: ['stats'] }));
    installFeatures();
    expect(window.SoulSyncFeatures?.isOn('stats')).toBe(false);
    expect(document.documentElement.getAttribute('data-features-off')).toBe('stats');
  });
});

describe('the one-time offer above Customize', () => {
  const box = () => document.querySelector('.sidebar-customize')!;
  beforeEach(() => {
    document.body.innerHTML =
      '<div class="sidebar-customize"><button class="sidebar-customize-btn"></button></div>';
  });

  it('shows only to a profile that never chose', () => {
    renderOffer(false);
    expect(box().querySelector('.sidebar-customize-offer')).not.toBeNull();
    expect(box().classList.contains('has-offer')).toBe(true);
    renderOffer(false);
    expect(box().querySelectorAll('.sidebar-customize-offer')).toHaveLength(1);
    renderOffer(true);
    expect(box().querySelector('.sidebar-customize-offer')).toBeNull();
    // an older server that doesn't send it never nags
    renderOffer(undefined);
    expect(box().querySelector('.sidebar-customize-offer')).toBeNull();
  });

  it('keep everything is a choice, so the offer goes', async () => {
    let body: unknown = null;
    server.use(
      http.post('*/api/profiles/me/features', async ({ request }) => {
        body = await request.json();
        return HttpResponse.json({ ...payload([], []), chosen: true });
      }),
    );
    renderOffer(false);
    (box().querySelector('.sidebar-customize-keep') as HTMLButtonElement).click();
    await expect.poll(() => box().querySelector('.sidebar-customize-offer')).toBeNull();
    expect(body).toEqual({ preset: 'full' });
  });
});

describe('#2157: switching a part back on brings the sidebar back', () => {
  type W = { _switchAppSide?: unknown; profileAllowedSides?: unknown };
  let calls: unknown[][] = [];
  beforeEach(() => {
    calls = [];
    (window as W)._switchAppSide = (side: string, o: unknown) => {
      calls.push([side, o]);
      document.body.setAttribute('data-side', side);
    };
  });
  afterEach(() => {
    delete (window as W)._switchAppSide;
    delete (window as W).profileAllowedSides;
    document.body.removeAttribute('data-side');
  });

  it('puts someone moved off the video side back on it', () => {
    document.body.setAttribute('data-side', 'video');
    applyFeatures(['video'], ['video-dashboard']);
    expect(document.body.getAttribute('data-side')).toBe('music');
    applyFeatures([], []);
    expect(calls).toEqual([
      ['music', { force: true }],
      ['video', { force: true }],
    ]);
    expect(hidden('.side-toggle')).toBe(false);
  });

  it('leaves someone who chose music on music', () => {
    document.body.setAttribute('data-side', 'music');
    applyFeatures(['video'], ['video-dashboard']);
    applyFeatures([], []);
    expect(calls).toEqual([]);
  });

  it('never moves a video-only profile off its only side', () => {
    // the reporter: a profile that can only open the video side hid it and
    // landed on an empty music sidebar with no switch back
    (window as W).profileAllowedSides = () => 'video';
    document.body.setAttribute('data-side', 'video');
    applyFeatures(['video'], []);
    expect(calls).toEqual([]);
    expect(hidden('.side-toggle')).toBe(false);
    // and one already stranded on music goes home
    document.body.setAttribute('data-side', 'music');
    applyFeatures([], []);
    expect(calls).toEqual([['video', { force: true }]]);
  });

  it('comes back after a refresh too', async () => {
    // the save cached the answer; the next load replays it, not the old one
    server.use(http.post('*/api/profiles/me/features', () => HttpResponse.json(payload([], []))));
    localStorage.setItem(FEATURES_CACHE_KEY, JSON.stringify({ off: ['chat'], pages: ['chat'] }));
    await saveFeatures({ off: [] });
    expect(JSON.parse(localStorage.getItem(FEATURES_CACHE_KEY)!)).toEqual({
      off: [],
      pages: [],
      locked: false,
    });
  });
});

describe('#2157: a profile an admin locked', () => {
  const locked = (off: string[], pages: string[]) => ({
    ...payload(off, pages),
    features: [{ id: 'podcasts', label: 'Podcasts', desc: '', group: 'more', pages: ['podcasts'] }],
    chosen: true,
    locked: true,
  });
  beforeEach(() => {
    document.body.innerHTML = `${SIDEBAR}
      <div class="sidebar-customize"><button class="sidebar-customize-btn"></button></div>`;
  });

  it('#2164: Customize goes away, no offer either, and comes back on unlock', async () => {
    server.use(http.get('*/api/profiles/me/features', () => HttpResponse.json(locked([], []))));
    await loadFeatures();
    const box = document.querySelector<HTMLElement>('.sidebar-customize')!;
    expect(box.hidden).toBe(true);
    expect(document.documentElement.hasAttribute(LOCKED_ATTR)).toBe(true);
    expect(document.querySelector('.sidebar-customize-offer')).toBeNull();
    // the next page load hides it before paint too
    expect(JSON.parse(localStorage.getItem(FEATURES_CACHE_KEY)!).locked).toBe(true);

    server.use(http.get('*/api/profiles/me/features', () => HttpResponse.json(payload([], []))));
    await loadFeatures();
    expect(box.hidden).toBe(false);
    expect(document.documentElement.hasAttribute(LOCKED_ATTR)).toBe(false);
    expect(JSON.parse(localStorage.getItem(FEATURES_CACHE_KEY)!).locked).toBe(false);
  });

  it('#2164: the pre-paint replay hides Customize from the cache', () => {
    const html = readFileSync(resolve(__dirname, '../../index.html'), 'utf8');
    const start = html.indexOf("JSON.parse(localStorage.getItem('ss_features')");
    const source = html.slice(
      html.lastIndexOf('<script>', start) + '<script>'.length,
      html.indexOf('</script>', start),
    );
    localStorage.setItem('ss_features', JSON.stringify({ off: [], pages: [], locked: true }));
    new Function(source)();
    expect(document.documentElement.hasAttribute(LOCKED_ATTR)).toBe(true);
    document.documentElement.removeAttribute(LOCKED_ATTR);
    localStorage.setItem('ss_features', JSON.stringify({ off: [], pages: [] }));
    new Function(source)();
    expect(document.documentElement.hasAttribute(LOCKED_ATTR)).toBe(false);
  });

  it('#2164: the stylesheet hides Customize while the attribute is on', () => {
    const css = readFileSync(resolve(__dirname, '../../static/style.css'), 'utf8');
    expect(css).toMatch(
      new RegExp(`html\\[${LOCKED_ATTR}\\] \\.sidebar-customize \\{ display: none; \\}`),
    );
  });

  it("the hidden page note has no 'show it' button", async () => {
    document.querySelector('[data-page="podcasts"]')!.classList.add('active');
    server.use(
      http.get('*/api/profiles/me/features', () =>
        HttpResponse.json(locked(['podcasts'], ['podcasts'])),
      ),
    );
    await loadFeatures();
    const note = document.getElementById(NOTE_ID)!;
    expect(note.textContent).toContain('by an admin');
    expect(note.querySelector('.hidden-page-note-show')).toBeNull();
  });

  it('a refused save reloads, so the picker turns read only', async () => {
    let reads = 0;
    server.use(
      http.get('*/api/profiles/me/features', () => {
        reads++;
        return HttpResponse.json(locked([], []));
      }),
      http.post('*/api/profiles/me/features', () =>
        HttpResponse.json(
          { success: false, error: 'An admin set it', locked: true },
          { status: 403 },
        ),
      ),
    );
    await expect(saveFeatures({ off: ['chat'] })).rejects.toThrow('An admin set it');
    await expect.poll(() => reads).toBe(1);
    await expect.poll(() => getFeatures().payload?.locked).toBe(true);
  });
});
