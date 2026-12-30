import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * #2033: every ranked release says why it ranks where it does, and the
 * cross-source Auto pick compares the server's rank values instead of the
 * old flat score, so it takes what the wishlist and every other picker take.
 */

const JS = readFileSync(resolve(process.cwd(), 'static/video/video-download-view.js'), 'utf8');
const ESC = JS.slice(JS.indexOf('function esc'), JS.indexOf('function toast'));
const SRC = JS.slice(JS.indexOf('function rankCompare'), JS.indexOf('function resultCardHTML'));

interface Row {
  accepted?: boolean;
  scope_fit?: number;
  score?: number;
  rank?: number[];
  username?: string;
  breakdown?: { group: string; label: string; points: number }[];
}
// the vanilla file's functions on their own, as the other view tests load theirs
// eslint-disable-next-line @typescript-eslint/no-implied-eval
const api = new Function(`${ESC}; ${SRC}; return { rankCompare, rankWhyHTML };`)() as {
  rankCompare: (a: Row, b: Row) => number;
  rankWhyHTML: (r: Row) => string;
};

describe('rankCompare', () => {
  it('compares the rank values in order', () => {
    // equal quality, the format decides; availability never gets a say
    const megusta = { rank: [1, 395, 100, 0, 0, 5, 600] };
    const other = { rank: [1, 395, 0, 15, 0, 50, 3000] };
    expect(api.rankCompare(megusta, other)).toBeGreaterThan(0);
    expect(api.rankCompare(other, megusta)).toBeLessThan(0);
    expect(api.rankCompare(megusta, { rank: [...megusta.rank] })).toBe(0);
  });

  it('in a pack search the pack beats a better episode (#2748)', () => {
    const pack = { rank: [1, 300, 0, 0, 0, 5, 9000], scope_fit: 2 };
    const episode = { rank: [1, 400, 0, 0, 0, 50, 900], scope_fit: 0 };
    expect(api.rankCompare(pack, episode)).toBeGreaterThan(0);
    // meeting the profile still comes first
    expect(api.rankCompare({ ...pack, rank: [0, ...pack.rank.slice(1)] }, episode)).toBeLessThan(0);
  });

  it('falls back to accepted then score for a row without rank', () => {
    expect(
      api.rankCompare({ accepted: true, score: 1 }, { accepted: false, score: 900 }),
    ).toBeGreaterThan(0);
    expect(
      api.rankCompare({ accepted: true, score: 9 }, { accepted: true, score: 3 }),
    ).toBeGreaterThan(0);
  });

  it('is what the cross-source Auto pick uses', () => {
    const across = JS.slice(JS.indexOf('function _grabBestAcross'), JS.indexOf('function onClick'));
    expect(across).toContain('rankCompare(r, best) > 0');
    expect(across).not.toContain('r.score');
  });
});

describe('rankWhyHTML', () => {
  const row: Row = {
    username: '',
    breakdown: [
      { group: 'quality', label: 'WEB-DL 1080p tier (#8 on your ladder)', points: 355 },
      { group: 'quality', label: 'Preferred codec (HEVC)', points: 40 },
      { group: 'formats', label: 'Custom format: MeGusta', points: 100 },
      { group: 'tiebreak', label: '0.6 GB is 0.4 GB from your 1 GB preferred size', points: 0 },
    ],
  };

  it('lists every factor under its group, in compare order, with totals', () => {
    const html = api.rankWhyHTML(row);
    expect(html).toContain('<details class="vdl-why">');
    const q = html.indexOf('Quality');
    const f = html.indexOf('Custom formats');
    const t = html.indexOf('Tie-breaks');
    expect(q).toBeGreaterThan(-1);
    expect(f).toBeGreaterThan(q);
    expect(t).toBeGreaterThan(f);
    expect(html).toContain('<b>+395</b>');
    expect(html).toContain('Custom format: MeGusta');
    expect(html).toContain('<em>+100</em>');
    expect(html).toContain('closer wins');
    expect(html).toContain('then seeders, then the bigger file');
  });

  it("shows the indexer's Prowlarr priority after the tie-breaks, as an order (#2858)", () => {
    const html = api.rankWhyHTML({
      ...row,
      breakdown: [...row.breakdown!, { group: 'indexer', label: 'Prowlarr priority 5', points: 0 }],
    });
    const t = html.indexOf('Tie-breaks');
    const i = html.indexOf('<span>Indexer</span></div>');
    expect(i).toBeGreaterThan(t);
    expect(html).toContain('<span>Prowlarr priority 5</span><em>lower wins a tie</em>');
    expect(html).not.toContain('<span>Indexer</span><b>');
    expect(html).toContain("then the indexer's Prowlarr priority, then seeders");
  });

  it('says free slots for a Soulseek row', () => {
    expect(api.rankWhyHTML({ ...row, username: 'peer' })).toContain('then free slots and queue');
  });

  it('escapes labels and draws nothing without a breakdown', () => {
    const html = api.rankWhyHTML({
      breakdown: [{ group: 'formats', label: '<b>x</b>', points: -5 }],
    });
    expect(html).toContain('&lt;b&gt;x&lt;/b&gt;');
    expect(html).toContain('<em>-5</em>');
    expect(html).not.toContain('Quality');
    expect(api.rankWhyHTML({})).toBe('');
  });

  it('is on every release card and pack card', () => {
    const card = JS.slice(JS.indexOf('function resultCardHTML'), JS.indexOf('var TRACK_LABEL'));
    expect(card).toContain('rankWhyHTML(r)');
    const pack = JS.slice(
      JS.indexOf('function _packCardHTML'),
      JS.indexOf('function _isSeasonPack'),
    );
    expect(pack).toContain('rankWhyHTML(r)');
  });
});

describe('preferred size setting', () => {
  // the sliders are React (src/features/settings/tabs/video-quality.tsx,
  // SETTINGS_PORT.md video pass V1): video-quality.test.tsx drives them
  const SETTINGS = readFileSync(
    resolve(process.cwd(), 'src/features/settings/tabs/video-quality.tsx'),
    'utf8',
  );

  it('has a movie and an episode slider that save the profile keys', () => {
    expect(SETTINGS).toContain('id="vq-movie-pref"');
    expect(SETTINGS).toContain('id="vq-episode-pref"');
    expect(SETTINGS).toContain('change((cur) => ({ ...cur, preferred_movie_gb: v }))');
    expect(SETTINGS).toContain('change((cur) => ({ ...cur, preferred_episode_gb: v }))');
    // the slider's words come from the catalog now
    expect(SETTINGS).toContain("('settings.quality.video.prefAround'");
    expect(SETTINGS).toContain("defaultValue: 'Around {{value}} GB'");
    expect(SETTINGS).toContain("('settings.quality.video.prefOff'");
  });
});
