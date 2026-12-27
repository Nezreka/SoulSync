import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { extractFunction } from './vanilla-extract';

/**
 * the video requests page, the shared request flow and the card ribbons.
 *
 * an approved request used to say "On the way" until the whole title landed,
 * even when half a show was already here or every search had given up. the
 * backend now stamps approved rows with progress + state, and these helpers
 * turn that into the words on the row.
 */

const JS = readFileSync(resolve(process.cwd(), 'static/video/video-requests.js'), 'utf8');
const CSS = readFileSync(resolve(process.cwd(), 'static/video/video-side.css'), 'utf8');

type Row = Record<string, unknown>;
type Helpers = {
  requestStatus: (r: Row) => { text: string; tone: string };
  progressPct: (r: Row) => number | null;
  bucketOf: (r: Row) => string;
  canSearchAgain: (r: Row) => boolean;
  searchLine: (r: Row, now?: number) => string;
  qualityName: (profiles: { id: number; name: string }[], id: unknown) => string;
  cardStates: (rows: Row[]) => Record<string, string>;
  quotaSpent: (q: unknown) => boolean;
};

function helpers(): Helpers {
  const names = [
    'progressOf',
    'bucketOf',
    'requestStatus',
    'stageWord',
    'searchLine',
    'parseServerTime',
    'relativeTime',
    'untilTime',
    'progressPct',
    'canSearchAgain',
    'qualityName',
    'cardStates',
    'quotaSpent',
    // cardStates keys rows through these
    'reqKey',
    'rowKey',
  ];
  const body = names.map((n) => extractFunction(n, JS)).join('\n');
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  return new Function(`${body}\nreturn { ${names.join(', ')} };`)() as Helpers;
}

const approved = (kind: string, state: string, p: Partial<Record<string, number>>): Row => ({
  status: 'approved',
  kind,
  state,
  progress: { owned: 0, wanted: 0, failed: 0, total: 0, ...p },
});

describe('the status words', () => {
  const h = helpers();

  it('says where a show is at, episode by episode', () => {
    expect(
      h.requestStatus(approved('show', 'partial', { owned: 3, wanted: 7, total: 10 })),
    ).toEqual({
      text: '3 of 10 episodes',
      tone: 'partial',
    });
    expect(
      h.requestStatus(approved('show', 'partial', { owned: 3, wanted: 6, failed: 1, total: 10 }))
        .text,
    ).toBe('3 of 10 episodes · 1 failed');
  });

  it('says partly here once nothing is left in flight', () => {
    expect(
      h.requestStatus(approved('show', 'partial', { owned: 9, failed: 1, total: 10 })).text,
    ).toBe('Partly here · 1 failed');
  });

  it('owns up when the searches gave up', () => {
    expect(h.requestStatus(approved('movie', 'failed', { failed: 1, total: 1 }))).toEqual({
      text: 'Couldn’t find it',
      tone: 'failed',
    });
  });

  it('keeps the plain states', () => {
    expect(h.requestStatus(approved('movie', 'on_the_way', { wanted: 1, total: 1 })).text).toBe(
      'On the way',
    );
    expect(h.requestStatus(approved('show', 'available', { owned: 10, total: 10 })).text).toBe(
      'In your library',
    );
    expect(h.requestStatus({ status: 'pending' }).text).toBe('Waiting');
    expect(h.requestStatus({ status: 'denied' }).text).toBe('Declined');
  });

  it('#2517: a request nothing searches anymore says why, and offers no search', () => {
    const removed = { ...approved('movie', 'stopped', {}), stopped: 'removed' };
    expect(h.requestStatus(removed)).toEqual({ text: 'Taken off the wishlist', tone: 'failed' });
    expect(h.canSearchAgain(removed)).toBe(false);
    const dropped = { ...approved('movie', 'stopped', {}), stopped: 'dropped' };
    expect(h.requestStatus(dropped).text).toBe('No longer on the wishlist');
  });

  it('#2516: a title here with its upgrade still being looked for says both, and is available', () => {
    const row = approved('movie', 'available', { owned: 1, total: 1, upgrading: 1 });
    expect(h.requestStatus(row)).toEqual({
      text: 'In your library · looking for a better copy',
      tone: 'available',
    });
    expect(h.bucketOf(row)).toBe('available');
    expect(h.requestStatus(approved('movie', 'available', { owned: 1, total: 1 })).text).toBe(
      'In your library',
    );
  });

  it('falls back to in_library when a row has no state', () => {
    expect(h.requestStatus({ status: 'approved', in_library: true }).text).toBe('In your library');
    expect(h.requestStatus({ status: 'approved' }).text).toBe('On the way');
  });

  it('puts only fully arrived titles in the available tab', () => {
    expect(h.bucketOf(approved('show', 'available', { owned: 1, total: 1 }))).toBe('available');
    // in_library is true for a show with one episode; the state knows better
    expect(
      h.bucketOf({ ...approved('show', 'partial', { owned: 1, wanted: 4 }), in_library: true }),
    ).toBe('onway');
    expect(h.bucketOf(approved('movie', 'failed', { failed: 1 }))).toBe('onway');
  });
});

describe('#2467: what an approved request is doing', () => {
  const h = helpers();
  const onWay = (search: Row): Row => ({
    ...approved('movie', 'on_the_way', { wanted: 1, total: 1 }),
    search,
  });
  const now = Date.parse('2026-12-07T12:00:00Z');

  it('names the stage instead of a bare on the way', () => {
    expect(h.requestStatus(onWay({ stage: 'downloading' })).text).toBe('Downloading');
    expect(h.requestStatus(onWay({ stage: 'importing' })).text).toBe('Importing');
    expect(h.requestStatus(onWay({ stage: 'not_released' })).text).toBe('Not out yet');
    expect(h.requestStatus(onWay({ stage: 'waiting' })).text).toBe('Waiting for its first search');
    expect(h.requestStatus(onWay({ stage: 'refused' }))).toEqual({
      text: 'Still looking',
      tone: 'onway',
    });
  });

  it('says how often it was searched, when, and why the best find was turned down', () => {
    expect(
      h.searchLine(
        onWay({ stage: 'not_found', searches: 3, last_search_at: '2026-12-07 10:00:00' }),
        now,
      ),
    ).toBe('Searched 3 times, nothing found yet · last 2 hours ago');
    expect(
      h.searchLine(
        onWay({
          stage: 'refused',
          searches: 1,
          last_search_at: '2026-12-07 11:30:00',
          refusal: '2160p WEB, over the size limit',
        }),
        now,
      ),
    ).toBe('Searched once · last 30 min ago · turned down: 2160p WEB, over the size limit');
    expect(h.searchLine(onWay({ stage: 'not_released' }))).toBe(
      'It gets searched for once it’s released',
    );
    expect(h.searchLine(onWay({ stage: 'downloading', searches: 2 }))).toBe('');
    expect(h.searchLine(approved('movie', 'on_the_way', {}))).toBe('');
  });

  it('says when the next search is, while the wishlist automation is on', () => {
    expect(
      h.searchLine(
        onWay({
          stage: 'not_found',
          searches: 5,
          last_search_at: '2026-12-07 10:00:00',
          next_search_at: '2026-12-07 15:00:00',
        }),
        now,
      ),
    ).toBe('Searched 5 times, nothing found yet · last 2 hours ago · next search in 3 hours');
    expect(
      h.searchLine(onWay({ stage: 'waiting', next_search_at: '2026-12-07 12:20:00' }), now),
    ).toBe('First search in 20 min');
    // the automation off: no promise of a search
    expect(h.searchLine(onWay({ stage: 'waiting' }), now)).toBe('');
  });
});

describe('the progress bar', () => {
  const h = helpers();

  it('draws for a show still arriving', () => {
    expect(h.progressPct(approved('show', 'partial', { owned: 3, wanted: 7, total: 10 }))).toBe(30);
    expect(h.progressPct(approved('show', 'on_the_way', { wanted: 10, total: 10 }))).toBe(0);
  });

  it('stays away when it would say nothing', () => {
    expect(h.progressPct(approved('movie', 'on_the_way', { wanted: 1, total: 1 }))).toBeNull();
    expect(h.progressPct(approved('show', 'available', { owned: 10, total: 10 }))).toBeNull();
    expect(h.progressPct(approved('show', 'on_the_way', { total: 0 }))).toBeNull();
    expect(h.progressPct({ status: 'pending', kind: 'show' })).toBeNull();
  });

  it('is styled', () => {
    expect(CSS).toContain('.vreq-progress');
    expect(CSS).toContain('.vreq-status--failed');
    expect(CSS).toContain('.vreq-status--partial');
  });
});

describe('search again', () => {
  const h = helpers();
  it('is offered only when something failed', () => {
    expect(h.canSearchAgain(approved('movie', 'failed', { failed: 1 }))).toBe(true);
    expect(h.canSearchAgain(approved('show', 'partial', { owned: 2, failed: 1 }))).toBe(true);
    expect(h.canSearchAgain(approved('show', 'partial', { owned: 2, wanted: 3 }))).toBe(false);
    expect(h.canSearchAgain(approved('show', 'on_the_way', { wanted: 3 }))).toBe(false);
    expect(h.canSearchAgain({ status: 'pending' })).toBe(false);
    // #2467: on the way and still looking (or not searched yet): Search now
    const looking = {
      ...approved('movie', 'on_the_way', { wanted: 1 }),
      search: { stage: 'refused' },
    };
    expect(h.canSearchAgain(looking)).toBe(true);
    const busy = {
      ...approved('movie', 'on_the_way', { wanted: 1 }),
      search: { stage: 'downloading' },
    };
    expect(h.canSearchAgain(busy)).toBe(false);
  });

  it('searches through the request, so the requesters rows are the ones searched', () => {
    // #2467: the wishlist retry searched the admin's own (empty) wishlist
    const fn = extractFunction('searchAgain', JS);
    expect(fn).toContain("'/api/video/requests/' + g.lead.id + '/search'");
    expect(fn).not.toContain('/api/video/wishlist/retry');
  });
});

describe('quality names and card states', () => {
  const h = helpers();
  const profiles = [
    { id: 0, name: 'Default' },
    { id: 4, name: '4K' },
  ];

  it('names a chosen profile and stays quiet for the default', () => {
    expect(h.qualityName(profiles, 4)).toBe('4K');
    expect(h.qualityName(profiles, 0)).toBe('');
    expect(h.qualityName(profiles, null)).toBe('');
    expect(h.qualityName(profiles, 99)).toBe('');
  });

  it('keys card states by kind and tmdb id', () => {
    const s = h.cardStates([
      { kind: 'movie', tmdb_id: 1, status: 'pending' },
      { kind: 'show', tmdb_id: 2, status: 'approved', state: 'available' },
      { kind: 'show', tmdb_id: 3, status: 'approved', state: 'partial' },
      { kind: 'movie', tmdb_id: 4, status: 'denied' },
    ]);
    expect(s).toEqual({ 'movie:1': 'requested', 'show:2': 'available', 'show:3': 'requested' });
  });

  it('keys episodes and youtube videos by their own identity', () => {
    const s = h.cardStates([
      { kind: 'episode', tmdb_id: 5, season_number: 2, episode_number: 7, status: 'pending' },
      { kind: 'episode', tmdb_id: 5, season_number: 2, episode_number: 8, status: 'pending' },
      { kind: 'youtube', youtube_id: 'dQw4w9WgXcQ', status: 'approved', state: 'available' },
    ]);
    expect(s).toEqual({
      'episode:5:2:7': 'requested',
      'episode:5:2:8': 'requested',
      'youtube:dQw4w9WgXcQ': 'available',
    });
  });

  it('knows a spent quota', () => {
    expect(h.quotaSpent({ limit: 3, remaining: 0 })).toBe(true);
    expect(h.quotaSpent({ limit: 3, remaining: 1 })).toBe(false);
    expect(h.quotaSpent(null)).toBe(false);
    expect(h.quotaSpent({ limit: 0, remaining: 0 })).toBe(false);
  });
});

// ── the live module in jsdom ────────────────────────────────────────────────
type Api = {
  request: (item: Row) => Promise<unknown>;
  cardButton: (o: Row) => string;
  hydrate: (root?: ParentNode) => void;
};
type Sheet = { pickRequest: (o: Row) => Promise<unknown> };

describe('the request flow', () => {
  let toasts: [string, string][];
  let posts: Row[];
  let quota: Row | null;
  let requests: Row[];
  let profiles: Row[];
  let showType: Row | null;
  // what /api/video/requests/options?kind= answers (#2168: the ask sheet's
  // qualities come from the profile's own rules, never the profile list)
  let options: Row;
  // every test evaluates a fresh copy of the module, and each copy's document
  // listeners and 200ms repaint timers outlive its test. a stale copy's repaint,
  // landing inside a later slow test, painted from its own cache and flipped
  // Requested back to Preview. track both and tear them down per test.
  let listeners: [string, EventListenerOrEventListenerObject][] = [];
  let timers: ReturnType<typeof setTimeout>[] = [];
  const realAdd = document.addEventListener.bind(document);
  const realSetTimeout = globalThis.setTimeout;

  beforeEach(() => {
    vi.spyOn(document, 'addEventListener').mockImplementation(
      (
        type: string,
        fn: EventListenerOrEventListenerObject,
        opts?: boolean | AddEventListenerOptions,
      ) => {
        listeners.push([type, fn]);
        realAdd(type, fn, opts);
      },
    );
    vi.stubGlobal('setTimeout', (fn: () => void, ms?: number) => {
      const id = realSetTimeout(fn, ms);
      timers.push(id);
      return id;
    });
    toasts = [];
    posts = [];
    quota = null;
    requests = [];
    showType = null;
    profiles = [{ id: 0, name: 'Default' }];
    options = { success: true, mode: 'ask', qualities: [], quota: null, asks_who: 'Boulder' };
    document.body.innerHTML = '';
    vi.stubGlobal('showToast', (m: string, t: string) => toasts.push([m, t]));
    vi.stubGlobal('canDownload', () => false);
    // the badge poll isn't under test
    vi.stubGlobal('setInterval', () => 0);
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, init?: RequestInit) => {
        let body: unknown = { success: true };
        if (url.startsWith('/api/video/downloads/quality/profiles')) body = { profiles };
        else if (url.includes('/series-type'))
          body = showType ?? { owned: false, anime_folder: false };
        else if (url === '/api/video/requests/options')
          // the no-kind call is the access one: the server answers the mode
          // for each kind there, and the dialog fields only come with ?kind=
          body = {
            success: true,
            modes: { movie: options.mode, show: options.mode, youtube: options.mode },
            moderator: false,
          };
        else if (url.startsWith('/api/video/requests/options')) body = options;
        else if (url === '/api/video/requests' && init?.method === 'POST') {
          posts.push(JSON.parse(typeof init.body === 'string' ? init.body : '{}'));
          body = { success: true, id: 1 };
        } else if (url.startsWith('/api/video/requests')) {
          body = { success: true, requests, quota, pending: 0 };
        }
        return Promise.resolve(new Response(JSON.stringify(body), { status: 200 }));
      }),
    );
    // eslint-disable-next-line @typescript-eslint/no-implied-eval
    new Function(JS)();
  });

  afterEach(() => {
    for (const [type, fn] of listeners) document.removeEventListener(type, fn);
    for (const id of timers) clearTimeout(id);
    listeners = [];
    timers = [];
    vi.unstubAllGlobals();
  });

  const api = () => (window as unknown as { VideoRequests: Api }).VideoRequests;
  const sheet = () => (window as unknown as { VideoRequestSheet: Sheet }).VideoRequestSheet;
  const flush = () => new Promise((r) => setTimeout(r, 0));

  it('stops at a spent quota before any sheet opens', async () => {
    quota = { limit: 2, days: 7, used: 2, remaining: 0 };
    const res = await api().request({ kind: 'show', tmdb_id: 7, title: 'Severance' });
    expect(res).toBeNull();
    expect(document.querySelector('.vreq-sheet')).toBeNull();
    expect(posts).toEqual([]);
    expect(toasts[0]).toEqual(['You’ve used all 2 requests this week', 'warning']);
  });

  const openAsk = async () => {
    for (let i = 0; i < 10 && !document.querySelector('.vreq-sheet--ask'); i++) await flush();
    expect(document.querySelector('.vreq-sheet--ask')).not.toBeNull();
  };

  it('offers only the allowed qualities and sends the pick', async () => {
    options = {
      ...options,
      mode: 'download',
      qualities: [
        { id: 2, name: 'Movie 1080p', default: true },
        { id: 4, name: 'Movie 4K', asks: true },
      ],
    };
    const pending = api().request({ kind: 'movie', tmdb_id: 9, title: 'Heat' });
    await openAsk();
    const opts = [...document.querySelectorAll<HTMLElement>('[data-vreq-q]')];
    expect(opts.map((o) => o.querySelector('.vreq-qname')!.textContent)).toEqual([
      'Movie 1080p',
      'Movie 4K',
    ]);
    // the usual one starts picked; a downloader gets it right away
    expect(opts[0].getAttribute('aria-checked')).toBe('true');
    const go = document.querySelector<HTMLElement>('[data-vreq-sheet-go]')!;
    expect(go.textContent).toBe('Get it');
    // movies get no season choices
    expect(document.querySelector('[data-vreq-choice]')).toBeNull();
    // the 4K one asks first, and the button follows
    expect(opts[1].textContent).toContain('Asks first');
    opts[1].click();
    expect(go.textContent).toBe('Ask for it');
    go.click();
    await pending;
    expect(posts).toEqual([
      expect.objectContaining({ kind: 'movie', tmdb_id: 9, quality_profile_id: 4 }),
    ]);
    expect(posts[0]).not.toHaveProperty('get');
  });

  it('gets it right away when a downloader keeps the usual quality', async () => {
    options = {
      ...options,
      mode: 'download',
      qualities: [
        { id: 2, name: 'Movie 1080p', default: true },
        { id: 4, name: 'Movie 4K', asks: true },
      ],
    };
    const pending = api().request({ kind: 'movie', tmdb_id: 9, title: 'Heat' });
    await openAsk();
    document.querySelector<HTMLElement>('[data-vreq-sheet-go]')!.click();
    await pending;
    expect(posts).toEqual([
      expect.objectContaining({ kind: 'movie', tmdb_id: 9, quality_profile_id: 2, get: true }),
    ]);
  });

  it('shows one allowed quality as a line, not a menu', async () => {
    options = { ...options, qualities: [{ id: 3, name: 'Movie 1080p', default: true }] };
    const pending = api().request({ kind: 'movie', tmdb_id: 9, title: 'Heat' });
    await openAsk();
    expect(document.querySelector('[data-vreq-q]')).toBeNull();
    expect(document.querySelector('[data-vreq-ask-quality]')!.textContent).toBe(
      'Comes in Movie 1080p',
    );
    expect(document.querySelector('[data-vreq-sheet-go]')!.textContent).toBe('Ask for it');
    document.querySelector<HTMLElement>('[data-vreq-sheet-go]')!.click();
    await pending;
    expect(posts).toEqual([expect.objectContaining({ quality_profile_id: 3 })]);
  });

  it('opens no sheet and sends nothing for a kind the profile can not request', async () => {
    options = { ...options, mode: 'none', qualities: [] };
    const res = await api().request({ kind: 'movie', tmdb_id: 9, title: 'Heat' });
    expect(res).toBeNull();
    expect(document.querySelector('.vreq-sheet')).toBeNull();
    expect(posts).toEqual([]);
    expect(toasts[0][0]).toContain('Movies aren’t part of your profile');
  });

  it('leaves the default out of the body', async () => {
    profiles = [
      { id: 0, name: 'Default' },
      { id: 4, name: '4K' },
    ];
    const res = sheet().pickRequest({ kind: 'show', title: 'Severance', profiles });
    document.querySelector<HTMLElement>('[data-vreq-choice="first_season"]')!.click();
    document.querySelector<HTMLElement>('[data-vreq-sheet-go]')!.click();
    expect(await res).toEqual({ monitor: 'first_season', quality_profile_id: 0, follow: false });
  });

  it('brings new episodes too, except for a first season to try (#3082)', async () => {
    const box = () => document.querySelector<HTMLInputElement>('[data-vreq-follow]')!;
    const choose = (id: string) =>
      document.querySelector<HTMLElement>(`[data-vreq-choice="${id}"]`)!.click();
    let res = sheet().pickRequest({ kind: 'show', title: 'Severance' });
    expect(box().checked).toBe(true);
    choose('first_season');
    expect(box().checked).toBe(false);
    choose('latest_season');
    expect(box().checked).toBe(true);
    // set by hand, it stays as set
    box().click();
    choose('all');
    expect(box().checked).toBe(false);
    document.querySelector<HTMLElement>('[data-vreq-sheet-go]')!.click();
    expect(await res).toMatchObject({ monitor: 'all', follow: false });

    // only new episodes: there's nothing to leave out
    await new Promise((r) => setTimeout(r, 200));
    res = sheet().pickRequest({ kind: 'show', title: 'Severance' });
    choose('future');
    expect(document.querySelector<HTMLElement>('[data-vreq-follow-row]')!.hidden).toBe(true);
    document.querySelector<HTMLElement>('[data-vreq-sheet-go]')!.click();
    expect(await res).not.toHaveProperty('follow');
  });

  it('asks where an unowned show is filed, pre-set to the stored type', async () => {
    showType = { owned: false, series_type: 'anime', source: 'hint-tmdb', anime_folder: true };
    const res = sheet().pickRequest({ kind: 'show', title: 'Frieren', typeFor: 209867 });
    for (let i = 0; i < 10 && !document.querySelector('[data-vreq-type]'); i++) await flush();
    const sel = document.querySelector<HTMLSelectElement>('[data-vreq-type]');
    expect(sel).not.toBeNull();
    expect(sel!.value).toBe('anime');
    expect(document.querySelector('[data-vreq-type-row]')!.textContent).toContain('suggestion');
    sel!.value = 'standard';
    document.querySelector<HTMLElement>('[data-vreq-sheet-go]')!.click();
    expect(await res).toEqual({
      monitor: 'all',
      quality_profile_id: 0,
      series_type: 'standard',
      follow: true,
    });
  });

  it.each([
    ['without an anime folder', { owned: false, series_type: 'anime', anime_folder: false }],
    ['for a show in the library', { owned: true, series_type: 'anime', anime_folder: true }],
  ])('leaves the type out %s', async (_label, t) => {
    showType = t;
    const res = sheet().pickRequest({ kind: 'show', title: 'X', typeFor: 1 });
    for (let i = 0; i < 5; i++) await flush();
    expect(document.querySelector('[data-vreq-type]')).toBeNull();
    document.querySelector<HTMLElement>('[data-vreq-sheet-go]')!.click();
    expect(await res).not.toHaveProperty('series_type');
  });

  it('paints Requested over the preview ribbon and hides the card action', async () => {
    requests = [{ kind: 'movie', tmdb_id: 9, status: 'pending' }];
    document.body.innerHTML =
      '<a class="vsr-card" data-vsr-source="tmdb">' +
      '<span class="vcard-ctrls">' +
      api().cardButton({ kind: 'movie', tmdbId: 9, title: 'Heat' }) +
      '</span><div class="vsr-poster"><span class="vsr-ribbon vsr-ribbon--preview">Preview</span></div></a>' +
      '<a class="vsr-card" data-vsr-source="tmdb">' +
      api().cardButton({ kind: 'show', tmdbId: 5, title: 'Other' }) +
      '<span class="vsr-ribbon vsr-ribbon--preview">Preview</span></a>';
    api().hydrate(document);
    for (let i = 0; i < 10 && !document.querySelector('.vsr-ribbon--req'); i++) await flush();
    const [a, b] = document.querySelectorAll('.vsr-card');
    expect(a.querySelector('.vsr-ribbon')!.textContent).toBe('Requested');
    expect(a.querySelector<HTMLButtonElement>('[data-vreq-card]')!.hidden).toBe(true);
    expect(b.querySelector('.vsr-ribbon')!.textContent).toBe('Preview');
    expect(b.querySelector<HTMLButtonElement>('[data-vreq-card]')!.hidden).toBe(false);
  });

  it('never paints for a profile that can download', async () => {
    vi.stubGlobal('canDownload', () => true);
    requests = [{ kind: 'movie', tmdb_id: 9, status: 'pending' }];
    document.body.innerHTML =
      '<a class="vsr-card">' +
      api().cardButton({ kind: 'movie', tmdbId: 9 }) +
      '<span class="vsr-ribbon vsr-ribbon--preview">Preview</span></a>';
    api().hydrate(document);
    await flush();
    await flush();
    expect(document.querySelector('.vsr-ribbon')!.textContent).toBe('Preview');
  });
});

describe('#2467: the ways in from a request on its way', () => {
  const JS2 = readFileSync(resolve(process.cwd(), 'static/video/video-requests.js'), 'utf8');
  const shortcuts = new Function(`${extractFunction('shortcuts', JS2)};return shortcuts;`)() as (
    g: unknown,
    viewer: { decides: boolean; mine: boolean },
  ) => Array<{ id: string; href?: string }>;
  const group = (
    kind: string,
    search: Record<string, unknown>,
    extra: Record<string, unknown> = {},
  ) => ({
    kind,
    title: kind === 'episode' ? 'Severance S02E03' : 'The Matrix',
    held: false,
    lead: { status: 'approved', state: 'on_the_way', search },
    ...extra,
  });
  const ids = (list: Array<{ id: string }>) => list.map((c) => c.id);

  it('offers the release picker to whoever answers requests, for a movie or an episode', () => {
    expect(
      ids(shortcuts(group('movie', { stage: 'not_found' }), { decides: true, mine: false })),
    ).toEqual(['manual']);
    expect(
      ids(shortcuts(group('show', { stage: 'not_found' }), { decides: true, mine: false })),
    ).toEqual([]);
    expect(
      ids(
        shortcuts(group('movie', { stage: 'not_found' }, { held: true }), {
          decides: true,
          mine: false,
        }),
      ),
    ).toEqual([]);
  });

  it('links the asker to their own wishlist row, and downloads while it downloads', () => {
    const got = shortcuts(group('episode', { stage: 'downloading' }), {
      decides: false,
      mine: true,
    });
    expect(got).toEqual([
      { id: 'wishlist', label: 'Wishlist', href: '/wishlist?media=tv&q=Severance' },
      { id: 'downloads', label: 'Downloads', href: '/active-downloads?media=video' },
    ]);
  });

  it('says nothing once it has arrived', () => {
    const done = { ...group('movie', {}), lead: { status: 'approved', state: 'available' } };
    expect(shortcuts(done, { decides: true, mine: true })).toEqual([]);
  });
});
