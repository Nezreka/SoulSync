import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';

/**
 * the get modal's Grab season (#3005) and Grab whole show (#3006), clicked in
 * the real window against a fake server: a full series pack, else a pack per
 * season, else the episodes, by the season pack preference.
 */

const read = (name: string) => readFileSync(resolve(process.cwd(), `static/video/${name}`), 'utf8');
const SCRIPTS = `${read('video-grab.js')}\n${read('video-download-view.js')}`;

type Ep = { episode_number: number; owned?: boolean; air_date?: string };
type Season = { season_number: number; episodes?: Ep[]; episode_total?: number };
type Row = Record<string, unknown>;

const eps = (n: number, year: number, owned: number[] = []): Ep[] =>
  Array.from({ length: n }, (_, i) => ({
    episode_number: i + 1,
    air_date: `${year}-01-0${i + 1}`,
    owned: owned.includes(i + 1),
  }));
const THREE: Season[] = [
  { season_number: 0, episodes: eps(2, 2018) },
  { season_number: 1, episodes: eps(3, 2019) },
  { season_number: 2, episodes: eps(3, 2020) },
];
const pack = (more: Row = {}): Row => ({
  accepted: true,
  username: 'idx',
  title: 'Show.Pack',
  ...more,
});
const seriesPack = (more: Row = {}) =>
  pack({ is_series_pack: true, title: 'Show.S01-S02', ...more });

type Server = {
  plan?: (missing: number) => string[];
  /** what a search finds: 'series:usenet', 'season 1:usenet', 'episode' */
  has?: Record<string, Row[]>;
  active?: Row[];
  wishlist?: boolean;
  lazy?: Record<number, Ep[]>;
  /** a search ('season 1') or a season's episodes ('load 2') that answers when this settles */
  hold?: { what: string; until: Promise<void> };
};

async function openShow(seasons: Season[], server: Server = {}, tvId: number | null = 77) {
  const calls: string[] = [];
  const toasts: string[] = [];
  const asked: Row[] = [];
  let id = 100;
  const status = vi.fn();
  const fetch = vi.fn(async (url: string, opt?: { body?: string }) => {
    const body = opt?.body ? JSON.parse(opt.body) : {};
    if (url.includes('/season-plan')) {
      const missing = Number(new URL(url, 'http://x').searchParams.get('missing'));
      return Response.json({ plan: server.plan?.(missing) ?? ['pack', 'episodes'] });
    }
    if (url.includes('/downloads/config'))
      return Response.json({
        download_mode: 'hybrid',
        hybrid_order: ['soulseek', 'usenet', 'torrent'],
      });
    if (url.includes('/search/start')) {
      const what = body.scope === 'season' ? `season ${body.season}` : body.scope;
      calls.push(`${what}:${body.source}`);
      asked.push(body);
      if (server.hold?.what === what) await server.hold?.until;
      return Response.json({
        live: true,
        results: server.has?.[`${what}:${body.source}`] ?? server.has?.[what] ?? [],
      });
    }
    if (url.includes('/downloads/grab')) {
      const c = body.search_ctx;
      calls.push(`grab ${c.scope} ${c.season ?? '-'} ${c.episode ?? '-'} for ${body.media_id}`);
      return Response.json({ ok: true, id: ++id });
    }
    if (url.includes('/wishlist/add')) {
      calls.push(
        `wish ${body.episodes.map((e: Row) => `${String(e.season_number)}x${String(e.episode_number)}`).join()}`,
      );
      return Response.json({ success: server.wishlist ?? true });
    }
    if (url.includes('/downloads/active')) return Response.json({ downloads: server.active ?? [] });
    if (url.includes('/downloads/status')) {
      status(url);
      return Response.json({ download: { id: 1, status: 'downloading', progress: 5 } });
    }
    const lazy = /\/tmdb\/show\/77\/season\/(\d+)/.exec(url);
    if (lazy && server.hold?.what === `load ${lazy[1]}`) await server.hold.until;
    if (lazy) return Response.json({ episodes: server.lazy?.[Number(lazy[1])] ?? [] });
    return Response.json({});
  });
  const win = {} as { VideoDownload: { render: (el: Element, opts: object) => void } };
  // the vanilla files as the page loads them, each test in its own window
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function('window', 'fetch', 'showToast', SCRIPTS)(win, fetch, (t: string) => toasts.push(t));
  const box = document.createElement('div');
  box.setAttribute('data-vgm-dl-content', '');
  document.body.append(box);
  win.VideoDownload.render(box, {
    kind: 'show',
    id: 5,
    source: 'library',
    tvId,
    detail: { title: 'Show', year: 2019, seasons },
  });
  const show = box.querySelector<HTMLButtonElement>('[data-vdl-grab-show]')!;
  const season = (n: number) =>
    box.querySelector<HTMLButtonElement>(`[data-vdl-season-grab="${n}"]`)!;
  const row = (key: string) =>
    box.querySelector(`[data-vdl-ep="${key}"] [data-vdl-ep-status]`)!.textContent;
  // the config has answered
  await vi.waitFor(() => expect(fetch.mock.calls.length).toBeGreaterThan(2));
  await new Promise((r) => setTimeout(r, 20));
  const done = async (btn: HTMLButtonElement) => {
    btn.click();
    expect(btn.disabled).toBe(true);
    await vi.waitFor(
      () => expect(btn.textContent).toMatch(/^Grab (season|whole show|\d+ ticked)$/),
      4000,
    );
  };
  return { box, calls, asked, toasts, show, season, row, done, status };
}

afterEach(() => {
  document.body.replaceChildren();
});

describe('Grab whole show (#3006)', () => {
  it('takes the full series as one pack', async () => {
    const w = await openShow(THREE, {
      has: { 'series:torrent': [seriesPack()], episode: [pack()] },
    });
    expect(w.show.textContent).toBe('Grab whole show');
    await w.done(w.show);
    expect(w.calls).toEqual(['series:usenet', 'series:torrent', 'grab series - - for 5']);
    expect(w.toasts).toEqual(['Grabbing the whole show as one pack']);
    await vi.waitFor(() => expect(w.row('1_1')).toContain('5%'));
    expect(w.row('2_3')).toContain('5%');
    expect(w.row('0_1'), 'specials start unticked').toBe('');
    expect(w.status.mock.calls.length, 'six rows, one question').toBe(1);
    // everything is on its way: nothing left to grab twice
    expect(w.show.disabled).toBe(true);
  });

  it('looks for the whole of a show with one season too, and says how long it is (#3225)', async () => {
    const one = [
      THREE[0],
      {
        season_number: 1,
        episodes: [...eps(3, 2019), { episode_number: 4, air_date: '2099-01-01' }],
      },
    ];
    const batch = await openShow(one, { has: { series: [seriesPack({ title: 'Show - 01-03' })] } });
    await batch.done(batch.show);
    expect(batch.calls).toEqual(['series:usenet', 'grab series - - for 5']);
    expect(
      batch.asked.find((b) => b.scope === 'series')?.episodes,
      'out, without the specials',
    ).toBe(3);

    const its = pack({ is_season_pack: true, season: 1 });
    const season = await openShow(one, { has: { series: [its] } });
    await season.done(season.show);
    expect(season.calls).toContain('grab series - - for 5');

    const other = await openShow(THREE, { has: { series: [its], episode: [pack()] } });
    await other.done(other.show);
    expect(other.calls.join(), 'one of two seasons is not the show').not.toContain('grab series');
  });

  it('tells the manual search how long the show is as well (#3225)', async () => {
    const w = await openShow(THREE);
    w.box.querySelector<HTMLButtonElement>('[data-vdl-search-show]')!.click();
    await vi.waitFor(() => expect(w.asked).toHaveLength(1));
    expect(w.asked[0]).toMatchObject({ scope: 'series', season_end: 2, episodes: 6 });
  });

  it('goes season by season without one, then episode by episode', async () => {
    const w = await openShow(THREE, {
      has: { 'season 1': [pack({ is_season_pack: true, title: 'Show.S01' })], episode: [pack()] },
    });
    await w.done(w.show);
    expect(w.calls.filter((c) => c.startsWith('series'))).toEqual([
      'series:usenet',
      'series:torrent',
    ]);
    expect(w.calls.filter((c) => c.startsWith('grab'))).toEqual([
      'grab season 1 - for 5',
      'grab episode 2 1 for 5',
      'grab episode 2 2 for 5',
      'grab episode 2 3 for 5',
    ]);
    expect(w.toasts, 'told once').toEqual(['Grabbing 1 season as a pack, 3 episodes']);
  });

  it('leaves what nobody has to the wishlist', async () => {
    const w = await openShow(THREE);
    await w.done(w.show);
    expect(w.calls.filter((c) => c.startsWith('wish'))).toEqual([
      'wish 1x1,1x2,1x3',
      'wish 2x1,2x2,2x3',
    ]);
    expect(w.toasts).toEqual(['Nothing found, 6 added to wishlist']);
    expect(w.row('1_1')).toBe('No release found');
  });

  it('refuses a series pack that stops short of the last season', async () => {
    const w = await openShow(THREE, {
      has: { series: [seriesPack({ season: 1, season_end: 1 })], episode: [pack()] },
    });
    await w.done(w.show);
    expect(w.calls.join()).not.toContain('grab series');
    const full = await openShow(THREE, {
      has: { series: [seriesPack({ season: 1, season_end: 2 })] },
    });
    await full.done(full.show);
    expect(full.calls).toContain('grab series - - for 5');
  });

  it('never downloads again what is already here', async () => {
    const w = await openShow(
      [
        THREE[1],
        { season_number: 2, episodes: eps(3, 2020, [1]) },
        { season_number: 3, episodes: eps(2, 2021, [1, 2]) },
      ],
      {
        has: {
          series: [seriesPack()],
          'season 1': [pack({ is_season_pack: true })],
          episode: [pack()],
        },
        plan: (missing) => (missing >= 3 ? ['pack', 'episodes'] : ['episodes', 'pack']),
      },
    );
    await w.done(w.show);
    expect(w.calls.join(), 'a series pack would bring all of it').not.toContain('series');
    expect(w.calls.filter((c) => c.startsWith('grab'))).toEqual([
      'grab season 1 - for 5',
      'grab episode 2 2 for 5',
      'grab episode 2 3 for 5',
    ]);
  });

  it('grabs only what is ticked, and says so', async () => {
    const w = await openShow(THREE, {
      has: { series: [seriesPack()], season: [], episode: [pack()] },
    });
    w.box.querySelector<HTMLInputElement>('[data-vdl-ep-cb="1_2"]')!.click();
    expect(w.show.textContent).toBe('Grab 5 ticked');
    await w.done(w.show);
    expect(w.calls.join()).not.toContain('series');
    expect(w.calls.join(), 'a pack of season 1 has the unticked one').not.toContain('season 1');
    expect(w.calls).toContain('season 2:usenet');
    expect(w.calls.filter((c) => c.startsWith('grab')).length).toBe(5);
    expect(w.calls).not.toContain('grab episode 1 2 for 5');
  });

  it('looks for no pack when the preference is episodes', async () => {
    const w = await openShow(THREE, {
      plan: () => ['episodes'],
      has: { series: [seriesPack()], episode: [pack()] },
    });
    await w.done(w.show);
    expect(w.calls.filter((c) => /^(series|season)/.test(c))).toEqual([]);
    expect(w.toasts).toEqual(['Grabbing 6 episodes']);
  });

  it('waits for the seasons that are still loading', async () => {
    const answer = Promise.withResolvers<void>();
    const w = await openShow(
      [
        { season_number: 1, episode_total: 3 },
        { season_number: 2, episode_total: 3 },
      ],
      {
        hold: { what: 'load 2', until: answer.promise },
        lazy: { 1: eps(3, 2019), 2: eps(3, 2020) },
        has: { episode: [pack()] },
      },
    );
    await vi.waitFor(() => expect(w.show.disabled).toBe(false));
    w.show.click();
    await new Promise((r) => setTimeout(r, 30));
    expect(w.calls).toEqual([]);
    answer.resolve();
    await vi.waitFor(() => expect(w.toasts).toEqual(['Grabbing 6 episodes']), 4000);
  });

  it('gives the rest to the wishlist when the window closes', async () => {
    const answer = Promise.withResolvers<void>();
    const hold = { what: 'season 1', until: answer.promise };
    const w = await openShow(THREE, { hold, has: { episode: [pack()] } });
    w.show.click();
    await vi.waitFor(() => expect(w.calls).toContain('season 1:usenet'));
    expect(w.row('1_1'), 'the one being asked for').toBe('Searching…');
    expect(w.row('2_1'), 'its turn comes later').toBe('');
    w.box.remove();
    answer.resolve();
    await vi.waitFor(() => expect(w.calls).toContain('wish 2x1,2x2,2x3'), 4000);
    expect(w.calls.join()).not.toContain('season 2');
  });

  it('knows a pack that is already on its way when it opens again', async () => {
    const down = (scope: string, season: number | null) => ({
      id: 9,
      status: 'downloading',
      progress: 12,
      title: 'Show',
      media_id: 5,
      media_source: 'library',
      search_ctx: { scope, season, episode: null, title: 'Show' },
    });
    const one = await openShow(THREE, { active: [down('season', 1)] });
    await vi.waitFor(() => expect(one.row('1_3')).toContain('Downloading'));
    expect(one.row('2_1')).toBe('');
    await one.done(one.show);
    expect(one.calls.filter((c) => c.startsWith('wish'))).toEqual(['wish 2x1,2x2,2x3']);

    const all = await openShow(THREE, { active: [down('series', null)] });
    await vi.waitFor(() => expect(all.row('2_1')).toContain('Downloading'));
    expect(all.row('0_1')).toBe('');
    expect(all.show.disabled).toBe(true);
  });
});

describe('Grab season (#3005)', () => {
  it('follows the preference', async () => {
    const has = { 'season 1': [pack({ is_season_pack: true })], episode: [pack()] };
    const first = await openShow(THREE, { has });
    await first.done(first.season(1));
    expect(first.calls).toEqual(['season 1:usenet', 'grab season 1 - for 5']);
    expect(first.toasts).toEqual(['Grabbing season 1 as one pack']);

    const last = await openShow(THREE, { has, plan: () => ['episodes', 'pack'] });
    await last.done(last.season(1));
    expect(last.calls.join()).not.toContain('season 1:');
    expect(last.calls.filter((c) => c.startsWith('grab')).length).toBe(3);
  });

  it('tries the other one when the first found nothing', async () => {
    const noPack = await openShow(THREE, { has: { episode: [pack()] } });
    await noPack.done(noPack.season(1));
    expect(noPack.calls.slice(0, 2)).toEqual(['season 1:usenet', 'season 1:torrent']);
    expect(noPack.calls.filter((c) => c.startsWith('grab')).length).toBe(3);

    const onlyPack = await openShow(THREE, {
      has: { 'season 1': [pack({ is_season_pack: true })] },
      plan: () => ['episodes', 'pack'],
    });
    await onlyPack.done(onlyPack.season(1));
    expect(onlyPack.calls.at(-1)).toBe('grab season 1 - for 5');
  });

  it('packs only and episodes only never do the other', async () => {
    const packs = await openShow(THREE, { has: { episode: [pack()] }, plan: () => ['pack'] });
    await packs.done(packs.season(1));
    expect(packs.calls.join()).not.toContain('episode');
    expect(packs.calls.at(-1)).toBe('wish 1x1,1x2,1x3');
    expect(packs.row('1_1')).toBe('No release found');
    expect(packs.toasts).toEqual(['Nothing out yet, season 1 added to wishlist']);

    const single = await openShow(THREE, {
      has: { 'season 1': [pack({ is_season_pack: true })] },
      plan: () => ['episodes'],
    });
    await single.done(single.season(1));
    expect(single.calls.join()).not.toContain('season 1:');
    expect(single.calls.at(-1)).toBe('wish 1x1,1x2,1x3');
  });

  it('says when the wishlist can’t keep looking', async () => {
    const w = await openShow(THREE, { plan: () => ['pack'] }, null);
    await w.done(w.season(1));
    expect(w.toasts[0]).toContain('no TMDB match');
  });
});
