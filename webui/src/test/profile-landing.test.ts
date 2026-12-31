import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getProfileHomePath } from '@/platform/shell/bridge';
import { resolveShellPageFromPath, shellRouteManifest } from '@/platform/shell/route-manifest';
import { createShellBridge } from '@/test/shell-bridge';

import { extractFunction } from './vanilla-extract';

/**
 * Where the bare address lands a profile, on either side.
 *
 * A member with the music side off landed on /help: the landing only ever
 * answered a music page, so with none open to them it fell through to help,
 * while the video side picked its own page underneath and lost the race.
 * The landing now answers for both sides: their own home on either side
 * when they can open it, else the music side's landing when any music
 * landing page opens for them, else the video side's, else help.
 *
 * These run the real init.js, shell-bridge.js, profile-nav.js and
 * video-side.js. A function this fix added is lifted only when it exists,
 * so on the old code the old answer is the one under test.
 */

const read = (p: string) => readFileSync(resolve(process.cwd(), p), 'utf8').replace(/\r\n/g, '\n');
const INIT = read('static/init.js');
const BRIDGE = read('static/shell-bridge.js');
const NAV = read('static/profile-nav.js');
const SIDE = read('static/video/video-side.js');

type Profile = {
  id: number;
  is_admin: boolean;
  can_download?: boolean;
  allowed_pages?: string[] | null;
  allowed_sides?: string;
  home_page?: string | null;
};

const VIDEO_PAGES = [
  'video-dashboard',
  'video-search',
  'video-discover',
  'video-library',
  'video-watchlist',
  'video-wishlist',
  'video-calendar',
];

const ADMIN: Profile = { id: 1, is_admin: true, allowed_pages: null };
const MUSIC_MEMBER: Profile = {
  id: 4,
  is_admin: false,
  allowed_sides: 'music',
  allowed_pages: ['discover', 'search', 'library'],
};
// music off, the video side on (an anime-only member has this shape too:
// the server writes allowed_sides from the profile's access)
const VIDEO_MEMBER: Profile = {
  id: 3,
  is_admin: false,
  allowed_sides: 'video',
  allowed_pages: ['video-search', 'video-discover', 'video-library'],
};

const SIDEBAR = `
  <div class="sidebar-header"><span class="app-subtitle"></span></div>
  <nav class="sidebar-nav">
    <a class="nav-button" data-page="dashboard"></a>
    <a class="nav-button" data-page="discover"></a>
    <a class="nav-button" data-page="search"></a>
    <a class="nav-button" data-page="help"></a>
  </nav>
  <nav class="sidebar-nav video-nav">
    <a class="nav-button" data-video-page="video-dashboard"></a>
    <a class="nav-button" data-video-page="video-search"></a>
    <a class="nav-button" data-video-page="video-discover"></a>
    <a class="nav-button" data-video-page="video-library"></a>
    <a class="nav-button" data-video-page="video-help"></a>
  </nav>
  <div id="video-page-host">
    <div class="video-subpage" data-video-subpage="video-discover"></div>
    <div class="video-subpage" data-video-subpage="video-search"></div>
    <div class="video-subpage" data-video-subpage="video-library"></div>
  </div>
  <div id="video-placeholder-slot"></div>`;

type G = typeof globalThis & {
  currentProfile?: Profile | null;
  SOULSYNC_BOOT_PROFILE?: Profile | null;
  _soulsyncAppStarted?: boolean;
};
const g = globalThis as G;

/** the named functions out of a vanilla file; any the file lacks are left out */
function lift(names: string[], src: string): string {
  return names
    .map((name) => {
      try {
        return extractFunction(name, src);
      } catch {
        return '';
      }
    })
    .join('\n');
}

const ALIASES = /^const LEGACY_PROFILE_PAGE_ALIASES = \{[\s\S]*?\n\};\n/m.exec(INIT)![0];

// the landing and its page rule, as init.js has them
const LANDING = [
  'normalizeProfilePageId',
  'normalizeProfilePageList',
  'canDownload',
  'isPageAllowed',
  'profileAllowedSides',
  'getProfileHomePage',
  'profileMusicHomePage',
  'profileVideoLandingPage',
  'profileVideoHomePage',
  'openProfileHomePage',
];

interface Shell {
  getProfileHomePage: () => string;
  isPageAllowed: (pageId: string) => boolean;
  loadInitialData: () => Promise<void>;
  activateLegacyPath: (pathname: string) => void;
}

interface Spies {
  navigateToPage: ReturnType<typeof vi.fn>;
  showReactHost: ReturnType<typeof vi.fn>;
  activatePage: ReturnType<typeof vi.fn>;
}

/**
 * init.js's landing, its boot routine and shell-bridge.js's catch-all, for one
 * profile. What they call on the music side is recorded: a music-off member
 * must never be sent to a music page.
 */
function shell(profile: Profile, spies: Spies, bootPath = '/'): Shell {
  const body = [
    // stand-ins for the collaborators the landing reaches, declared first so
    // a real one lifted below replaces them
    'function openProfileHomePage(home, options) { return navigateToPage(home, options); }',
    'function profileVideoHomePage() { return ""; }',
    ALIASES,
    lift(LANDING, INIT),
    extractFunction('loadInitialData', INIT),
    extractFunction('activateLegacyPath', BRIDGE),
  ].join('\n');
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  const make = new Function(
    'currentProfile',
    'deps',
    `const { navigateToPage, showReactHost, activatePage, getWebRouter, PF_BOOT_PATH } = deps;
     let navigationEpoch = 0;
     let currentPage = 'dashboard';
     let _optimisticNavPageId = null;
     // never there: the page doesn't wait for yesterday's downloads
     const hydrateArtistBubblesFromSnapshot = () => new Promise(() => {});
     const hydrateSearchBubblesFromSnapshot = () => new Promise(() => {});
     const _getPageFromPath = () => 'dashboard';
     const isPageAccessAllowed = (pageId) => isPageAllowed(pageId);
     const setActivePageChrome = () => {};
     const notifyPageWillChange = () => {};
     ${body}
     return { getProfileHomePage, isPageAllowed, loadInitialData, activateLegacyPath };`,
  );
  const router = {
    routeManifest: [...shellRouteManifest],
    resolvePageId: (pathname: string) => resolveShellPageFromPath(pathname),
    navigateToPage: vi.fn(),
    getRouterPath: () => window.location.pathname,
  };
  return make(profile, {
    ...spies,
    getWebRouter: () => router,
    PF_BOOT_PATH: bootPath,
  }) as Shell;
}

function spies(): Spies {
  return { navigateToPage: vi.fn(), showReactHost: vi.fn(), activatePage: vi.fn() };
}

function loadNav(boot: Profile | null) {
  g.SOULSYNC_BOOT_PROFILE = boot;
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function(NAV)();
}

// the real video side, with a router stand-in for its React hand-offs
function bootVideoSide() {
  const router = { navigateToPage: vi.fn() };
  (window as { SoulSyncWebRouter?: unknown }).SoulSyncWebRouter = router;
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function(SIDE)();
  return router;
}

function homeOf(profile: Profile): string {
  return shell(profile, spies()).getProfileHomePage();
}

// the root route's redirect for this profile, through the real bridge.ts
function rootPath(profile: Profile): string {
  const s = shell(profile, spies());
  const bridge = createShellBridge({
    getProfileHomePage: vi.fn(() => s.getProfileHomePage() as never),
    isPageAllowed: vi.fn((pageId: string) => s.isPageAllowed(pageId)),
  });
  return getProfileHomePath(bridge);
}

const MUSIC_PAGES = new Set(shellRouteManifest.map((route) => route.pageId as string));
const musicCalls = (fn: ReturnType<typeof vi.fn>) =>
  fn.mock.calls.map((call) => String(call[0])).filter((page) => MUSIC_PAGES.has(page));

beforeEach(() => {
  document.body.innerHTML = SIDEBAR;
  document.body.removeAttribute('data-side');
  document.body.removeAttribute('data-video-page');
  document.documentElement.className = '';
  localStorage.clear();
  sessionStorage.clear();
  window.history.replaceState(null, '', '/');
  g.currentProfile = null;
  g._soulsyncAppStarted = false;
});

afterEach(() => {
  delete g.SOULSYNC_BOOT_PROFILE;
  delete g.currentProfile;
  delete g._soulsyncAppStarted;
  delete window.SoulSyncProfileNav;
  delete window.SoulSyncVideo;
  delete (window as { SoulSyncWebRouter?: unknown }).SoulSyncWebRouter;
  vi.useRealTimers();
});

describe('the landing, side by side', () => {
  beforeEach(() => {
    loadNav(null);
  });

  it('a music member lands on discover, as before', () => {
    expect(homeOf(MUSIC_MEMBER)).toBe('discover');
    expect(rootPath(MUSIC_MEMBER)).toBe('/discover');
  });

  it('the admin lands on the dashboard, as before', () => {
    expect(homeOf(ADMIN)).toBe('dashboard');
    expect(rootPath(ADMIN)).toBe('/dashboard');
  });

  it('a music-off member lands on video discover, not help', () => {
    expect(homeOf(VIDEO_MEMBER)).toBe('video-discover');
    expect(rootPath(VIDEO_MEMBER)).toBe('/video-discover');
  });

  it('a music-off member with every page lands on video discover, not music discover', () => {
    // the page list alone says yes to music discover: the side says no
    const member = { ...VIDEO_MEMBER, allowed_pages: null };
    expect(homeOf(member)).toBe('video-discover');
    expect(rootPath(member)).toBe('/video-discover');
  });

  it('without video discover: the first video page they have', () => {
    const member = { ...VIDEO_MEMBER, allowed_pages: ['video-library', 'video-search'] };
    expect(homeOf(member)).toBe('video-search');
  });

  it('music on but every music landing page off: the video side', () => {
    const member: Profile = {
      id: 5,
      is_admin: false,
      allowed_sides: 'both',
      allowed_pages: ['video-discover', 'video-library'],
    };
    expect(homeOf(member)).toBe('video-discover');
    expect(rootPath(member)).toBe('/video-discover');
  });

  it('neither side: help, which everyone has', () => {
    // a profile with no side caches music, with no music page open
    const member: Profile = { id: 6, is_admin: false, allowed_sides: 'music', allowed_pages: [] };
    expect(homeOf(member)).toBe('help');
    expect(rootPath(member)).toBe('/help');
  });

  it('their own music home wins', () => {
    const member = { ...MUSIC_MEMBER, allowed_sides: 'both', home_page: 'library' };
    expect(homeOf(member)).toBe('library');
  });

  it('their own video home wins, on every path in', () => {
    const member: Profile = {
      ...MUSIC_MEMBER,
      allowed_sides: 'both',
      allowed_pages: [...(MUSIC_MEMBER.allowed_pages ?? []), ...VIDEO_PAGES],
      home_page: 'video-search',
    };
    expect(homeOf(member)).toBe('video-search');
    expect(rootPath(member)).toBe('/video-search');
  });

  it('a video home they lost goes to the music landing', () => {
    const member = { ...MUSIC_MEMBER, allowed_sides: 'both', home_page: 'video-calendar' };
    expect(homeOf(member)).toBe('discover');
  });
});

describe('the shell hands a video page to the video side', () => {
  beforeEach(() => {
    loadNav(VIDEO_MEMBER);
    g.currentProfile = VIDEO_MEMBER;
    g._soulsyncAppStarted = true;
  });

  it('the catch-all opens /video-search on the video side, not the music dashboard', () => {
    vi.useFakeTimers();
    bootVideoSide();
    vi.runAllTimers();
    const s = spies();
    shell(VIDEO_MEMBER, s).activateLegacyPath('/video-search');
    expect(document.body.getAttribute('data-video-page')).toBe('video-search');
    expect(musicCalls(s.navigateToPage)).toEqual([]);
    expect(musicCalls(s.showReactHost)).toEqual([]);
  });

  it('a video home after a denied page bounce opens on the video side', () => {
    const member: Profile = {
      ...MUSIC_MEMBER,
      allowed_sides: 'both',
      allowed_pages: [...(MUSIC_MEMBER.allowed_pages ?? []), ...VIDEO_PAGES],
      home_page: 'video-library',
    };
    loadNav(member);
    g.currentProfile = member;
    vi.useFakeTimers();
    bootVideoSide();
    vi.runAllTimers();
    const s = spies();
    // a music page they were refused: the bounce goes to their video home
    shell(member, s).activateLegacyPath('/settings');
    expect(document.body.getAttribute('data-side')).toBe('video');
    expect(document.body.getAttribute('data-video-page')).toBe('video-library');
    expect(musicCalls(s.navigateToPage)).toEqual([]);
  });
});

describe('the bare address: the boot, the root route and the video side agree', () => {
  // three things land a page at boot: the video side's own start, the music
  // boot (loadInitialData) and the root route's redirect (the catch-all).
  // they used to answer differently, and the last one wins.
  const member = { ...VIDEO_MEMBER, allowed_pages: null };

  // the root route's redirect: the router rewrites the url, then its
  // catch-all route hands the path to the shell
  const redirect = (s: Shell) => {
    const path = rootPath(member);
    window.history.replaceState(null, '', path);
    s.activateLegacyPath(path);
  };

  beforeEach(() => {
    loadNav(member);
    g.currentProfile = member;
  });

  it('video side first, then the music boot and the redirect', async () => {
    vi.useFakeTimers();
    const router = bootVideoSide();
    g._soulsyncAppStarted = true;
    vi.runAllTimers();
    const s = spies();
    const shellNow = shell(member, s);
    await shellNow.loadInitialData();
    redirect(shellNow);
    vi.runAllTimers();
    expect(document.body.getAttribute('data-side')).toBe('video');
    expect(document.body.getAttribute('data-video-page')).toBe('video-discover');
    expect(window.location.pathname).toBe('/video-discover');
    expect(musicCalls(s.navigateToPage)).toEqual([]);
    expect(musicCalls(s.showReactHost)).toEqual([]);
    // nothing handed the screen to a React page (the video dashboard)
    expect(router.navigateToPage).not.toHaveBeenCalled();
  });

  it('the music boot and the redirect first, then the video side', async () => {
    vi.useFakeTimers();
    const router = bootVideoSide();
    const s = spies();
    const shellNow = shell(member, s);
    await shellNow.loadInitialData();
    redirect(shellNow);
    vi.runAllTimers();
    expect(document.body.getAttribute('data-video-page')).toBe('video-discover');
    expect(window.location.pathname).toBe('/video-discover');
    expect(musicCalls(s.navigateToPage)).toEqual([]);
    expect(musicCalls(s.showReactHost)).toEqual([]);
    expect(router.navigateToPage).not.toHaveBeenCalled();
  });

  it('a deep link is left to the video side', async () => {
    window.history.replaceState(null, '', '/video-library');
    vi.useFakeTimers();
    bootVideoSide();
    g._soulsyncAppStarted = true;
    vi.runAllTimers();
    const s = spies();
    await shell(member, s, '/video-library').loadInitialData();
    vi.runAllTimers();
    expect(document.body.getAttribute('data-video-page')).toBe('video-library');
    // and no music page underneath it for a profile with no music side
    expect(musicCalls(s.navigateToPage)).toEqual([]);
    expect(musicCalls(s.showReactHost)).toEqual([]);
  });
});

describe('the music button on a games page', () => {
  it('goes to their music home, not the video page they start on', () => {
    const member: Profile = {
      id: 7,
      is_admin: false,
      allowed_sides: 'both',
      allowed_pages: null,
      home_page: 'video-library',
    };
    document.body.innerHTML = SIDEBAR;
    window.history.replaceState(null, '', '/games');
    loadNav(member);
    g.currentProfile = member;
    const landing = ['getProfileHomePage', 'profileMusicHomePage'];
    // eslint-disable-next-line @typescript-eslint/no-implied-eval
    const real = new Function(
      'currentProfile',
      `function profileVideoHomePage() { return ''; }
       ${ALIASES}
       ${lift(LANDING, INIT)}
       return { ${landing.map((n) => `${n}: typeof ${n} === 'function' ? ${n} : undefined`).join(', ')} };`,
    )(member) as Record<string, unknown>;
    landing.forEach((name) => vi.stubGlobal(name, real[name]));
    const router = bootVideoSide();
    (window as unknown as { _switchAppSide: (side: string) => void })._switchAppSide('music');
    expect(router.navigateToPage.mock.calls.map((call) => call[0])).toEqual(['discover']);
    expect(document.body.dataset.side).toBe('music');
    vi.unstubAllGlobals();
  });
});
