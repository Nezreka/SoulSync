import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { shellRouteManifest } from '@/platform/shell/route-manifest';

/**
 * Which side a page opens on is the address's business. It used to be the
 * side some tab was on last: with video used last every music address (a
 * bookmark, a reload, a middle click into a new tab) opened the video
 * dashboard, with games used last it opened under the games menu. Only an
 * address that names no page asks for the last side.
 *
 * These run the real video-side.js from its start.
 */

const read = (p: string) => readFileSync(resolve(process.cwd(), p), 'utf8').replace(/\r\n/g, '\n');
const NAV = read('static/profile-nav.js');
const SIDE = read('static/video/video-side.js');

type Side = 'music' | 'video' | 'games';
type G = typeof globalThis & {
  currentProfile?: object | null;
  SOULSYNC_BOOT_PROFILE?: object | null;
  SOULSYNC_SIDES_OFF?: string[];
  _soulsyncAppStarted?: boolean;
  _switchAppSide?: (side: string, opts?: { force?: boolean }) => void;
};
const g = globalThis as G;

const ADMIN = { id: 1, is_admin: true, can_download: true, allowed_pages: null };

const SHELL = `
  <div class="side-toggle"></div>
  <div class="sidebar-header"><span class="app-subtitle"></span></div>
  <nav class="sidebar-nav"><a class="nav-button" data-page="dashboard"></a></nav>
  <nav class="sidebar-nav video-nav">
    <a class="nav-button" data-video-page="video-dashboard"></a>
    <a class="nav-button" data-video-page="video-library"></a>
    <a class="nav-button" data-video-page="video-downloads"></a>
  </nav>
  <nav class="sidebar-nav games-nav">
    <a class="nav-button" data-games-path="/games" href="/games"></a>
  </nav>
  <div id="video-page-host">
    <div class="video-subpage" data-video-subpage="video-library"></div>
  </div>
  <div id="video-placeholder-slot"></div>`;

const router = { navigateToPage: vi.fn(), navigateToHref: vi.fn() };
let undo: (() => void)[] = [];

/** a tab opened at `path` while `last` is the side used last */
function open(path: string, last: Side | null) {
  if (last) localStorage.setItem('soulsync_side', last);
  window.history.replaceState(null, '', path);
  g.SOULSYNC_BOOT_PROFILE = ADMIN;
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function(NAV)();
  // what this start listens to goes away with it, or the next one's Back is
  // answered by every start before it
  for (const target of [document, window]) {
    const add = target.addEventListener.bind(target);
    const spy = vi.spyOn(target, 'addEventListener').mockImplementation(((
      type: string,
      fn: EventListener,
      opts?: boolean,
    ) => {
      add(type, fn, opts);
      undo.push(() => target.removeEventListener(type, fn, opts));
    }) as never);
    undo.push(() => spy.mockRestore());
  }
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function(SIDE)();
  vi.runAllTimers();
}

const side = () => document.body.getAttribute('data-side');
const stored = () => localStorage.getItem('soulsync_side');
const address = () => window.location.pathname + window.location.search;
const back = (path: string) => {
  window.history.replaceState(null, '', path);
  window.dispatchEvent(new PopStateEvent('popstate'));
  vi.runAllTimers();
};

beforeEach(() => {
  vi.useFakeTimers();
  document.body.innerHTML = SHELL;
  document.body.removeAttribute('data-side');
  document.body.removeAttribute('data-video-page');
  localStorage.clear();
  sessionStorage.clear();
  router.navigateToPage.mockReset();
  router.navigateToHref.mockReset();
  (window as { SoulSyncWebRouter?: unknown }).SoulSyncWebRouter = router;
});

afterEach(() => {
  for (const fn of undo.reverse()) fn();
  undo = [];
  delete g.SOULSYNC_BOOT_PROFILE;
  delete g.SOULSYNC_SIDES_OFF;
  delete window.SoulSyncProfileNav;
  delete (window as { SoulSyncWebRouter?: unknown }).SoulSyncWebRouter;
  vi.useRealTimers();
});

const MUSIC_PAGES = shellRouteManifest
  .filter((r) => !['player', 'games', 'calendar'].includes(r.pageId))
  .map((r) => r.path);

describe('an address opens on its own side', () => {
  it('knows the music pages it checks', () => {
    expect(MUSIC_PAGES).toContain('/library');
    expect(MUSIC_PAGES.length).toBeGreaterThan(20);
  });

  for (const last of ['video', 'games'] as const) {
    it.each(MUSIC_PAGES)(`%s is music's, with ${last} used last`, (path) => {
      open(path, last);
      expect(side()).toBe('music');
      // and it is the side used last from now on
      expect(stored()).toBe('music');
      // the router has the page: nothing takes it somewhere else
      expect(router.navigateToPage).not.toHaveBeenCalled();
      expect(address()).toBe(path);
    });
  }

  it.each([
    '/library?artist=42',
    '/settings?tab=downloads&view=sources',
    '/active-downloads?media=music&open=review',
    '/wishlist?media=audiobooks',
    '/audiobooks/library',
  ])('%s keeps what it says', (path) => {
    open(path, 'video');
    expect(side()).toBe('music');
    expect(address()).toBe(path);
  });

  for (const last of ['music', 'games'] as const) {
    it.each([
      ['/video-library', 'video-library'],
      ['/dashboard?media=video', 'video-dashboard'],
      ['/tools?media=video', 'video-tools'],
      ['/automations?media=video', 'video-automations'],
      ['/settings?media=video&tab=quality', 'video-settings'],
      ['/wishlist?media=tv', 'video-wishlist'],
      ['/calendar', 'video-calendar'],
      ['/social?media=video', 'video-social'],
      ['/social/owl?media=video', 'video-social'],
    ])(`%s is video's, with ${last} used last`, (path, page) => {
      open(path, last);
      expect(side()).toBe('video');
      expect(stored()).toBe('video');
      expect(document.body.getAttribute('data-video-page')).toBe(page);
    });
  }

  for (const last of ['music', 'video'] as const) {
    it.each([
      '/games',
      '/games/library',
      '/active-downloads?media=games',
      '/settings?media=games',
      '/automations?media=games',
      '/social?media=games',
      '/social/owl?media=games',
    ])(`%s is games', with ${last} used last`, (path) => {
      open(path, last);
      expect(side()).toBe('games');
      expect(stored()).toBe('games');
      expect(router.navigateToPage).not.toHaveBeenCalled();
    });
  }
});

describe('the bare address opens the side used last', () => {
  it('music, and for somebody new too', () => {
    open('/', 'music');
    expect(side()).toBe('music');
    expect(router.navigateToPage).not.toHaveBeenCalled();
  });

  it('nothing stored yet is music', () => {
    open('/', null);
    expect(side()).toBe('music');
  });

  it('video, on its dashboard', () => {
    open('/', 'video');
    expect(side()).toBe('video');
    expect(router.navigateToPage).toHaveBeenCalledWith('dashboard', {
      query: { media: 'video' },
      replace: true,
    });
  });

  it('games, on its own dashboard and not the music one', () => {
    open('/', 'games');
    expect(side()).toBe('games');
    expect(router.navigateToPage).toHaveBeenCalledTimes(1);
    expect(router.navigateToPage).toHaveBeenCalledWith('games', { replace: true });
  });

  it.each(['video', 'games'] as const)('not %s when that is off for the server', (last) => {
    g.SOULSYNC_SIDES_OFF = [last];
    open('/', last);
    expect(side()).toBe('music');
    expect(router.navigateToPage).not.toHaveBeenCalled();
  });

  it('games hidden for this person while it starts: nobody is sent there', () => {
    // the features move the side to music before the start gets to it
    g._soulsyncAppStarted = false;
    const later: (() => void)[] = [];
    const real = window.setTimeout;
    vi.spyOn(window, 'setTimeout').mockImplementation(((fn: () => void) => {
      later.push(fn);
      return 0;
    }) as never);
    localStorage.setItem('soulsync_side', 'games');
    open('/', 'games');
    window.setTimeout = real;
    document.body.setAttribute('data-side', 'music');
    for (const fn of later) fn();
    expect(router.navigateToPage).not.toHaveBeenCalled();
    delete g._soulsyncAppStarted;
  });

  it('the player covers the side used last and changes nothing about it', () => {
    open('/player/movies', 'video');
    expect(side()).toBe('video');
    expect(stored()).toBe('video');
    expect(router.navigateToPage).not.toHaveBeenCalled();
    expect(address()).toBe('/player/movies');
  });
});

describe('the video Downloads page', () => {
  for (const last of ['video', 'games'] as const) {
    it(`a reload stays on it, with what its address says, with ${last} used last`, () => {
      open('/active-downloads?media=video&open=recycle', last);
      expect(side()).toBe('video');
      expect(document.body.getAttribute('data-video-page')).toBe('video-downloads');
      expect(router.navigateToPage).not.toHaveBeenCalled();
      expect(address()).toBe('/active-downloads?media=video&open=recycle');
    });
  }

  it("the Video tab of the music side's Downloads stays on music", () => {
    open('/active-downloads?media=video', 'music');
    expect(side()).toBe('music');
    expect(stored()).toBe('music');
    expect(document.body.hasAttribute('data-video-page')).toBe(false);
  });

  it('/video-downloads is handed to the page and never written over it', () => {
    // it was re-asserted over the page's own address for 700 ms: a black page
    router.navigateToPage.mockImplementation((_page: string, o: { query: { media: string } }) => {
      window.history.replaceState(null, '', '/active-downloads?media=' + o.query.media);
    });
    open('/video-downloads', 'music');
    expect(router.navigateToPage).toHaveBeenCalledTimes(1);
    expect(router.navigateToPage).toHaveBeenCalledWith('active-downloads', {
      query: { media: 'video' },
      replace: true,
    });
    expect(address()).toBe('/active-downloads?media=video');
    expect(side()).toBe('video');
  });

  it('Back onto it stays on the video side', () => {
    open('/video-library', 'video');
    back('/active-downloads?media=video');
    expect(side()).toBe('video');
    expect(document.body.getAttribute('data-video-page')).toBe('video-downloads');
  });
});

describe('two tabs on two sides', () => {
  it('Back asks this tab which side it is on, not the one stored by the other', () => {
    open('/library', 'music');
    // the other tab goes to video
    localStorage.setItem('soulsync_side', 'video');
    back('/video-library');
    expect(side()).toBe('video');
    expect(document.body.getAttribute('data-video-page')).toBe('video-library');
  });

  it('and the same into games', () => {
    open('/library', 'music');
    localStorage.setItem('soulsync_side', 'games');
    back('/games/library');
    expect(side()).toBe('games');
  });
});

describe('a button on the video side that opens a place in Settings', () => {
  const go = (detail: unknown) =>
    document.dispatchEvent(new CustomEvent('soulsync:video-navigate', { detail }));

  it('opens that place, on the video side', () => {
    open('/video-library', 'video');
    router.navigateToPage.mockClear();
    // Discover without a TMDB key
    go({ page: 'video-settings', at: { tab: 'connections', view: 'services', open: 'tmdb' } });
    expect(router.navigateToPage).toHaveBeenCalledTimes(1);
    expect(router.navigateToPage).toHaveBeenCalledWith('settings', {
      query: { media: 'video', tab: 'connections', view: 'services', open: 'tmdb' },
      replace: false,
    });
  });

  it('opens Settings itself without one', () => {
    open('/video-library', 'video');
    router.navigateToPage.mockClear();
    go({ page: 'video-settings' });
    expect(router.navigateToPage).toHaveBeenCalledWith('settings', {
      query: { media: 'video' },
      replace: false,
    });
  });
});

describe('music off for the server, with nothing else in its menu (#3051)', () => {
  const off = (...sides: string[]) => {
    g.SOULSYNC_SIDES_OFF = sides;
    localStorage.setItem(
      'ss_features',
      JSON.stringify({ off: [...sides, 'audio_menu'], pages: [] }),
    );
  };

  it('a shared page opens as the same page of movies & tv', () => {
    off('music');
    open('/settings', 'music');
    expect(side()).toBe('video');
    expect(router.navigateToPage).toHaveBeenCalledWith('settings', {
      query: { media: 'video' },
      replace: true,
    });
  });

  it('a settings link keeps the place it names', () => {
    off('music');
    open('/settings?tab=downloads&view=clients', 'music');
    expect(router.navigateToPage).toHaveBeenCalledWith('settings', {
      query: { media: 'video', tab: 'downloads', view: 'clients', open: undefined },
      replace: true,
    });
  });

  it('the bare address opens under movies & tv', () => {
    off('music');
    open('/', 'music');
    expect(side()).toBe('video');
  });

  it('an old music link opens the same page of movies & tv', () => {
    off('music');
    open('/library', 'music');
    expect(side()).toBe('video');
    expect(address()).toBe('/video-library');
  });

  it('games when movies & tv is off as well, on its own settings', () => {
    off('music', 'video');
    document.querySelector('.games-nav')!.innerHTML +=
      '<a class="nav-button" data-games-path="/settings?media=games"></a>';
    open('/settings?tab=quality', 'music');
    expect(side()).toBe('games');
    expect(router.navigateToHref).toHaveBeenCalledWith('/settings?media=games&tab=quality', {
      replace: true,
    });
  });

  it('the menu says what it still has', () => {
    const words = () => document.querySelector('.app-subtitle')!.textContent;
    open('/podcasts', 'music');
    expect(words()).toBe('Music Sync & Manager');
    g.SOULSYNC_SIDES_OFF = ['music'];
    window.dispatchEvent(new Event('ss:features-changed'));
    expect(words()).toBe('Podcasts & Audiobooks');
  });

  it('the menu going away under a page opens it over there', () => {
    open('/library', 'music');
    window.history.replaceState(null, '', '/tools');
    g._switchAppSide!('video', { force: true, sameMenu: true } as never);
    expect(side()).toBe('video');
    expect(router.navigateToPage).toHaveBeenCalledWith('tools', {
      query: { media: 'video' },
      replace: true,
    });
    document.querySelector('.games-nav')!.innerHTML +=
      '<a class="nav-button" data-games-path="/settings?media=games"></a>';
    window.history.replaceState(null, '', '/settings');
    g._switchAppSide!('games', { force: true, sameMenu: true } as never);
    expect(router.navigateToHref).toHaveBeenCalledWith('/settings?media=games', { replace: true });
  });

  it('podcasts still there: the audio side is where they are', () => {
    g.SOULSYNC_SIDES_OFF = ['music'];
    localStorage.setItem('ss_features', JSON.stringify({ off: ['music'], pages: [] }));
    open('/podcasts', 'video');
    expect(side()).toBe('music');
  });
});
