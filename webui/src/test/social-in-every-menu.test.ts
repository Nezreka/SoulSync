import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

/**
 * Social (friends, the playlist catalog, your links) is one page in all three
 * menus, next to Chat where there is one. It's about music, so it goes with
 * music access whichever menu it's in.
 */

const read = (p: string) => readFileSync(resolve(process.cwd(), p), 'utf8').replace(/\r\n/g, '\n');
const NAV = read('static/profile-nav.js');
const HTML = read('index.html');

type Nav = { navButtonVisible: (p: object, page: string, side: boolean | 'games') => boolean };
const nav = () => (window as unknown as { SoulSyncProfileNav: Nav }).SoulSyncProfileNav;
const perms = (on: string[]) => {
  (window as { SoulSyncPerms?: unknown }).SoulSyncPerms = {
    live: () => true,
    get: () => ({ profileId: 3 }),
    on: (id: string) => on.includes(id),
    mode: () => 'off',
  };
};
const MEMBER = { id: 3, is_admin: false, allowed_sides: 'both', allowed_pages: ['library'] };
const MENUS = [
  ['social', false],
  ['video-social', true],
  ['games-social', 'games'],
] as const;

beforeEach(() => {
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function(NAV)();
});
afterEach(() => {
  delete (window as { SoulSyncPerms?: unknown }).SoulSyncPerms;
  delete (window as { SoulSyncProfileNav?: unknown }).SoulSyncProfileNav;
});

describe('Social is in every menu', () => {
  it('one entry each, after Chat, all of the same page', () => {
    const at = (needle: string) => {
      expect(HTML.split(needle)).toHaveLength(2);
      return HTML.indexOf(needle);
    };
    expect(at('data-page="social" href="/social"')).toBeGreaterThan(at('data-page="chat"'));
    expect(at('data-video-page="video-social"')).toBeGreaterThan(
      at('data-video-page="video-chat"'),
    );
    at('data-games-page="games-social" data-games-path="/social?media=games"');
  });

  it.each(MENUS)(
    '%s shows for whoever has music, whatever pages were picked for them',
    (id, side) => {
      perms(['music.access', 'games.access']);
      expect(nav().navButtonVisible(MEMBER, id, side)).toBe(true);
      perms(['games.access']);
      expect(nav().navButtonVisible(MEMBER, id, side)).toBe(false);
      expect(nav().navButtonVisible({ ...MEMBER, id: 1, is_admin: true }, id, side)).toBe(true);
    },
  );

  it('before the permissions are in, a video-only profile has none', () => {
    expect(nav().navButtonVisible(MEMBER, 'social', false)).toBe(true);
    expect(nav().navButtonVisible({ ...MEMBER, allowed_sides: 'video' }, 'social', false)).toBe(
      false,
    );
  });
});
