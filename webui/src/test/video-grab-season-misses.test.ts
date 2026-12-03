import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * Grab season on the show page (#2368, #2369).
 *
 * an episode no source had was left on "No release found" and forgotten: it
 * goes on the wishlist now, which keeps searching. and a wholly missing season
 * none of whose episodes turned up alone gets one season pack search before
 * giving up: french packs are "Saison 1", which no episode search finds.
 */

const JS = readFileSync(resolve(process.cwd(), 'static/video/video-grab.js'), 'utf8');

interface Grab {
  season: (
    opts: Record<string, unknown>,
    onEp?: (en: number, state: string) => void,
  ) => Promise<{ grabbed: number; total: number; missed: number[]; pack: boolean }>;
}

const PACK = {
  accepted: true,
  username: 'indexer',
  title: 'La.Quete.d.Ewilan.Saison.1.FRENCH.1080p.WEB.x264-GRP',
  is_season_pack: true,
  download_url: 'http://x/nzb',
  protocol: 'usenet',
};

let grabs: Array<Record<string, unknown>>;
let searches: Array<Record<string, unknown>>;

function load(packOut: boolean, episodeHits: number[] = []): Grab {
  grabs = [];
  searches = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const json = (v: unknown) => new Response(JSON.stringify(v));
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {};
      if (url === '/api/video/downloads/config') {
        return json({ download_mode: 'hybrid', hybrid_order: ['soulseek', 'usenet'] });
      }
      if (url === '/api/video/downloads/search/start') {
        searches.push(body);
        if (body.scope === 'season') return json({ results: packOut ? [PACK] : [] });
        const hit = episodeHits.includes(Number(body.episode));
        return json({
          results: hit
            ? [{ accepted: true, username: 'u', filename: 'f.mkv', title: `S01E0${body.episode}` }]
            : [],
        });
      }
      if (url === '/api/video/downloads/grab') {
        grabs.push(body);
        return json({ ok: true, id: `dl-${grabs.length}` });
      }
      return json({});
    }),
  );
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function(JS)();
  return (window as unknown as { VideoGrab: Grab }).VideoGrab;
}

const OPTS = { title: "La quête d'Ewilan", season: 1, episodes: [1, 2, 3], tmdbId: 99 };

beforeEach(() => {
  delete (window as unknown as { VideoGrab?: Grab }).VideoGrab;
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Grab season', () => {
  it('names the episodes no source had, so the page can wishlist them', async () => {
    const res = await load(false, [2]).season(OPTS);
    expect(res).toMatchObject({ grabbed: 1, total: 3, missed: [1, 3], pack: false });
  });

  it('tries one season pack when a wholly missing season found nothing alone', async () => {
    const states: string[] = [];
    const res = await load(true).season({ ...OPTS, wholeSeason: true }, (en, s) =>
      states.push(`${en}:${s}`),
    );
    expect(res).toMatchObject({ grabbed: 3, total: 3, missed: [], pack: true });
    const pack = searches.filter((s) => s.scope === 'season');
    expect(pack).toHaveLength(1);
    // a pack lives on usenet or a torrent indexer, never soulseek
    expect(pack[0]).toMatchObject({ source: 'usenet', season: 1, tmdb_id: 99 });
    expect(grabs).toHaveLength(1);
    expect(grabs[0]).toMatchObject({ kind: 'season', release_title: PACK.title });
    expect((grabs[0].search_ctx as Record<string, unknown>).scope).toBe('season');
    expect(states.slice(-3)).toEqual(['1:grabbing', '2:grabbing', '3:grabbing']);
  });

  it('a season you already have part of never falls back to a pack', async () => {
    const res = await load(true).season({ ...OPTS, wholeSeason: false });
    expect(res.pack).toBe(false);
    expect(searches.some((s) => s.scope === 'season')).toBe(false);
  });

  it('no pack either: every episode is a miss to wishlist', async () => {
    const res = await load(false).season({ ...OPTS, wholeSeason: true });
    expect(res).toMatchObject({ grabbed: 0, missed: [1, 2, 3], pack: false });
    expect(grabs).toHaveLength(0);
  });
});
