import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { extractFunction, extractVar } from './vanilla-extract';

/**
 * M2: the games side toggle vs restricted profiles.
 *
 * switchSide('games') in video-side.js persists + applies the side
 * BEFORE it navigates, and the games route's guard asks init.js
 * isPageAllowed('games'). A profile with an allowed_pages list can
 * never have 'games' in it (the id is new), so the old verdict was
 * "refused": the router bounced home while the chrome stayed flipped
 * to games forever. Games is its own side that gates itself (the
 * finish-setup screen, its own API rules) — the same verdict
 * isPageAllowed gives the player — so the navigation lands and the
 * two can never disagree.
 *
 * This runs the REAL isPageAllowed (lifted out of init.js) and the
 * REAL switchSide/applySide/persistSide (lifted out of video-side.js)
 * against a router stub whose only job is to apply the route guard's
 * verdict the way guardPageAccess does: allowed → land on /games,
 * refused → bounce to the profile home.
 */

const read = (p: string) => readFileSync(resolve(process.cwd(), p), 'utf8').replace(/\r\n/g, '\n');
const INIT = read('static/init.js');
const SIDE = read('static/video/video-side.js');

type Profile = {
  id: number;
  is_admin: boolean;
  can_download?: boolean;
  allowed_pages?: string[] | null;
  home_page?: string | null;
};

// a member limited to three music pages — 'games' can never be listed
const RESTRICTED: Profile = {
  id: 3,
  is_admin: false,
  can_download: false,
  allowed_pages: ['discover', 'search', 'library'],
  home_page: null,
};
const UNRESTRICTED: Profile = { id: 4, is_admin: false, can_download: true, allowed_pages: null };

type G = typeof globalThis & { currentProfile?: Profile | null };
const g = globalThis as G;

function loadIsPageAllowed(): (pageId: string) => boolean {
  const aliases = /const LEGACY_PROFILE_PAGE_ALIASES = \{[\s\S]*?\n\};/.exec(INIT)?.[0];
  if (!aliases) throw new Error('LEGACY_PROFILE_PAGE_ALIASES not found in init.js');
  const src = [
    aliases,
    extractFunction('normalizeProfilePageId', INIT),
    extractFunction('normalizeProfilePageList', INIT),
    extractFunction('isPageAllowed', INIT),
    'return isPageAllowed;',
  ].join('\n');
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  return new Function(src)() as (pageId: string) => boolean;
}

function loadSwitchSide(): (side: string) => void {
  const src = [
    extractVar('SIDE_KEY', SIDE),
    extractVar('MUSIC_SUBTITLE', SIDE),
    extractVar('VIDEO_SUBTITLE', SIDE),
    extractVar('GAMES_SUBTITLE', SIDE),
    // i18n.js puts this on the page. here it knows one line in another language
    `var __t = (key, fallback) => (key === 'nav.side.taglineGames' ? 'Ретро-игры' : fallback);`,
    extractFunction('sideSubtitle', SIDE),
    extractFunction('currentSide', SIDE),
    extractFunction('drawSubtitle', SIDE),
    extractFunction('persistSide', SIDE),
    extractFunction('applySide', SIDE),
    // the games branch never reaches these; they exist so the lifted
    // function's other branches still parse against real names
    'function onPlayerNow() { return false; }',
    'function sideAllowed() { return true; }',
    extractFunction('switchSide', SIDE),
    'return switchSide;',
  ].join('\n');
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  return new Function(src)() as (side: string) => void;
}

const SIDEBAR = `
  <div class="sidebar-header"><span class="app-subtitle"></span></div>
  <div class="side-toggle">
    <button class="side-toggle-btn" data-side-target="music"></button>
    <button class="side-toggle-btn" data-side-target="video"></button>
    <button class="side-toggle-btn" data-side-target="games"></button>
  </div>`;

let landedOn: string | null;

function clickGamesToggle(profile: Profile) {
  g.currentProfile = profile;
  const isPageAllowed = loadIsPageAllowed();
  const switchSide = loadSwitchSide();
  landedOn = null;
  // the router the shell hands the toggle: navigation to a page runs
  // that route's guard, whose verdict is isPageAllowed's — a refusal
  // redirects to the profile home instead of landing.
  window.SoulSyncWebRouter = {
    navigateToPage: (pageId: string) => {
      landedOn = isPageAllowed(pageId) ? `/${pageId}` : '/discover';
      return Promise.resolve(true);
    },
  } as unknown as NonNullable<typeof window.SoulSyncWebRouter>;
  // the binding video-side.js init() installs on the toggle buttons
  const btn = document.querySelector<HTMLButtonElement>('[data-side-target="games"]')!;
  btn.addEventListener('click', () => switchSide(btn.getAttribute('data-side-target')!));
  btn.click();
}

beforeEach(() => {
  document.body.innerHTML = SIDEBAR;
  document.body.removeAttribute('data-side');
  localStorage.clear();
  window.history.replaceState(null, '', '/');
});

afterEach(() => {
  delete g.currentProfile;
  delete window.SoulSyncWebRouter;
});

describe('the games toggle cannot strand the shell on the wrong side', () => {
  it('a restricted profile lands on games, with the chrome in agreement', () => {
    clickGamesToggle(RESTRICTED);
    expect(landedOn).toBe('/games');
    expect(document.body.getAttribute('data-side')).toBe('games');
    expect(localStorage.getItem('soulsync_side')).toBe('games');
  });

  it('an unrestricted profile lands on games, with the chrome in agreement', () => {
    clickGamesToggle(UNRESTRICTED);
    expect(landedOn).toBe('/games');
    // the line under the name, in the reader's language
    expect(document.querySelector('.app-subtitle')!.textContent).toBe('Ретро-игры');
    expect(document.body.getAttribute('data-side')).toBe('games');
    expect(localStorage.getItem('soulsync_side')).toBe('games');
  });

  it('the guard verdict for games is allow — while the restriction still bites elsewhere', () => {
    g.currentProfile = RESTRICTED;
    const isPageAllowed = loadIsPageAllowed();
    expect(isPageAllowed('games')).toBe(true);
    // the same profile is still refused the pages it was never given
    expect(isPageAllowed('settings')).toBe(false);
    expect(isPageAllowed('tools')).toBe(false);
    expect(isPageAllowed('discover')).toBe(true);
  });
});
