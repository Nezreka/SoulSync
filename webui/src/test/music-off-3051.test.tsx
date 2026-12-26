/**
 * Music can be off for the whole server like the other sides (#3051). Its
 * pages say so, its menu goes when podcasts and audiobooks aren't there
 * either, and what the sides share opens under a side that is on.
 */
import { act, cleanup, render, screen } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { nav } from '@/features/settings/nav';
import { SettingsPage } from '@/features/settings/settings-page';
import { startKind } from '@/platform/sides-off';
import { musicPageOf } from '@/routes/__root';
import { DlHeader, DownloadsMediaContext } from '@/routes/active-downloads/-ui/dl-header';
import { NotPartOfProfile as PlayerNotPart } from '@/routes/player/-ui/not-part';
import { applyFeatures, resetSideMemory } from '@/shell/features';

type W = {
  _switchAppSide?: unknown;
  profileAllowedSides?: unknown;
};
const w = window as W;

const TOGGLE = `
  <div class="side-toggle">
    <button class="side-toggle-btn" data-side-target="music"></button>
    <button class="side-toggle-btn" data-side-target="video"></button>
    <button class="side-toggle-btn" data-side-target="games"></button>
  </div>`;
const gone = (side: string) =>
  document.querySelector(`[data-side-target="${side}"]`)!.classList.contains('nav-feature-hidden');

beforeEach(() => {
  resetSideMemory();
  nav.reset();
});
afterEach(() => {
  cleanup();
  delete w._switchAppSide;
  delete w.profileAllowedSides;
  delete window.SOULSYNC_SIDES_OFF;
  delete window.SoulSyncProfileNav;
  localStorage.clear();
  document.body.innerHTML = '';
  document.body.removeAttribute('data-side');
  vi.unstubAllGlobals();
});

describe('the menus', () => {
  const at = (side: string, off: string[], sides = 'both') => {
    const calls: unknown[][] = [];
    w._switchAppSide = (...a: unknown[]) => calls.push(a);
    w.profileAllowedSides = () => sides;
    document.body.innerHTML = TOGGLE;
    document.body.setAttribute('data-side', side);
    applyFeatures(off, []);
    return calls;
  };

  it('podcasts or audiobooks left: the audio menu stays, and so do you', () => {
    expect(at('music', ['music'])).toEqual([]);
    expect(gone('music')).toBe(false);
  });

  it('nothing left in it: it goes, and the page opens under movies & tv', () => {
    expect(at('music', ['music', 'podcasts', 'audiobooks', 'audio_menu'])).toEqual([
      ['video', { force: true, sameMenu: true }],
    ]);
    expect(gone('music')).toBe(true);
    expect(gone('video')).toBe(false);
  });

  it('games when movies & tv is off too', () => {
    expect(at('music', ['music', 'video', 'audio_menu'])[0][0]).toBe('games');
    // from the side that went away as well, never to an empty menu
    expect(at('video', ['music', 'video', 'audio_menu'])[0][0]).toBe('games');
    expect(at('games', ['music', 'games', 'audio_menu'])[0][0]).toBe('video');
    // someone who has no movies & tv
    expect(at('music', ['music', 'audio_menu'], 'music')[0][0]).toBe('games');
  });

  it('nowhere else to be: the menu stays, with help and settings in it', () => {
    expect(at('music', ['music', 'video', 'games', 'audio_menu'])).toEqual([]);
    expect(gone('music')).toBe(false);
  });
});

describe('where you land', () => {
  const read = (p: string) => readFileSync(resolve(process.cwd(), p), 'utf8');
  type Landing = {
    landingPage: (o: object) => string;
    audioMenuGone: () => boolean;
    MUSIC_LANDING: string[];
  };
  const landing = (opts: object = {}) => {
    // eslint-disable-next-line @typescript-eslint/no-implied-eval
    new Function(read('static/profile-nav.js'))();
    const n = window.SoulSyncProfileNav as unknown as Landing;
    return n.landingPage({
      order: [...n.MUSIC_LANDING, 'podcasts'],
      adminPage: 'dashboard',
      fallback: 'help',
      ...opts,
    });
  };

  it('never on a music page, an own home or the dashboard included', () => {
    expect(landing({ isAdmin: true })).toBe('dashboard');
    expect(landing({ home: 'library' })).toBe('library');
    window.SOULSYNC_SIDES_OFF = ['music'];
    expect(landing({ isAdmin: true })).toBe('podcasts');
    expect(landing({ home: 'library' })).toBe('podcasts');
    // a home that is still there is still home
    expect(landing({ home: 'podcasts' })).toBe('podcasts');
  });

  it('knows an empty audio menu before the server has answered', () => {
    landing();
    const n = window.SoulSyncProfileNav as unknown as Landing;
    expect(n.audioMenuGone()).toBe(false);
    localStorage.setItem(
      'ss_features',
      JSON.stringify({ off: ['music', 'audio_menu'], pages: [] }),
    );
    expect(n.audioMenuGone()).toBe(true);
  });
});

describe('the pages', () => {
  it('music pages are music, the other sides under the same address are not', () => {
    for (const page of ['/dashboard', '/library', '/search', '/artist-detail/spotify/1', '/sync'])
      expect(musicPageOf(page, {})).not.toBeNull();
    expect(musicPageOf('/dashboard', { media: 'video' })).toBeNull();
    for (const page of ['/settings', '/wishlist', '/podcasts', '/audiobooks', '/games', '/player'])
      expect(musicPageOf(page, {})).toBeNull();
  });

  it('the player says it is off, not that you may not', () => {
    window.SOULSYNC_SIDES_OFF = ['music'];
    render(<PlayerNotPart what="Music" single />);
    expect(screen.getByText('Music is turned off on this server')).toBeTruthy();
  });

  it('downloads: music goes, or is called audio while podcasts and books use it', () => {
    const tabs = (off: string[], on: (id: string) => boolean) => {
      cleanup();
      window.SOULSYNC_SIDES_OFF = off;
      window.SoulSyncFeatures = {
        get: () => ({ loaded: true, off, hiddenPages: [], payload: { sides_off: off } }),
        isOn: on,
      } as unknown as typeof window.SoulSyncFeatures;
      render(
        <DownloadsMediaContext.Provider
          value={{
            media: 'video',
            setMedia: () => undefined,
            active: { music: 0, video: 0, games: 0 },
            reportActive: () => undefined,
          }}
        >
          <DlHeader
            tabs={[]}
            view="downloads"
            onView={() => undefined}
            chips={[]}
            filter="all"
            onFilter={() => undefined}
            historyCount={null}
            onOpenHistory={null}
            menu={[]}
            live={null}
            quiet=""
          />
        </DownloadsMediaContext.Provider>,
      );
      return screen
        .getAllByRole('tab')
        .map((t) => t.getAttribute('aria-label'))
        .filter(Boolean);
    };
    const saved = window.SoulSyncFeatures;
    try {
      expect(tabs([], () => true)).toEqual(['Music', 'Video', 'Games']);
      expect(tabs(['music'], (id) => id !== 'music')).toEqual(['Audio', 'Video', 'Games']);
      expect(tabs(['music'], (id) => !['music', 'podcasts', 'audiobooks'].includes(id))).toEqual([
        'Video',
        'Games',
      ]);
    } finally {
      window.SoulSyncFeatures = saved;
    }
  });
});

describe('settings', () => {
  const open = (tab: string, side = 'video') => {
    document.body.setAttribute('data-side', side);
    act(() => nav.go(tab));
    return [...document.querySelectorAll('[id^="stg-pill-"]')].map((pill) => pill.textContent);
  };
  beforeEach(() => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(new Response(JSON.stringify({ success: true })))),
    );
  });

  it("lose music's pills, and open on one that's there", () => {
    window.SOULSYNC_SIDES_OFF = ['music'];
    render(<SettingsPage tabs={{}} />);
    expect(open('quality', 'music')).toEqual(['Audiobooks', 'Movies and TV', 'YouTube', 'Games']);
    expect(nav.get().view).toBe('audiobooks');
    open('discovery', 'video');
    expect(nav.get().view).toBe('import-lists');
  });

  it('a tab with nothing left is gone', () => {
    window.SOULSYNC_SIDES_OFF = ['music', 'video'];
    document.body.setAttribute('data-side', 'games');
    render(<SettingsPage tabs={{}} />);
    const tab = (key: string) =>
      document.querySelector<HTMLElement>(`[data-tab="${key}"].stg-tab`)!;
    expect(tab('discovery').hidden).toBe(true);
    expect(tab('quality').hidden).toBe(false);
    expect(tab('connections').hidden).toBe(false);
  });

  it('a kind that is on is what a page opens with', () => {
    const kinds = ['music', 'audiobooks', 'video'] as const;
    expect(startKind(kinds, 'music', [])).toBe('music');
    expect(startKind(kinds, 'music', ['music'])).toBe('audiobooks');
    expect(startKind(kinds, 'music', ['music', 'audiobooks'])).toBe('video');
    // none of them on: where it was, never nothing
    expect(startKind(kinds, 'music', ['music', 'audiobooks', 'video'])).toBe('music');
  });
});
