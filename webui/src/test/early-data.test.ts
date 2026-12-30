import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { runInNewContext } from 'node:vm';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { continueQuery, homeLayoutQuery, videoCatalogQuery } from '@/routes/player/-player.api';

/**
 * static/early-data.js: the page's first GETs start from <head>, and the
 * first caller of each url gets that answer. these pin who gets what, that
 * nothing goes out the gate would refuse, and that the urls are still the
 * ones the pages ask for.
 */

const SOURCE = readFileSync(resolve(process.cwd(), 'static/early-data.js'), 'utf8');
const GATE = readFileSync(resolve(process.cwd(), 'static/profile-api-gate.js'), 'utf8');
const ORIGIN = 'http://soulsync.test';

interface Profile {
  id: number;
  is_admin: boolean;
  allowed_pages?: string[] | null;
  allowed_sides?: string | null;
  home_page?: string | null;
  can?: Record<string, boolean>;
}

interface EarlyData {
  plan(
    path: string,
    search: string,
    profile: Profile | null,
    rules: unknown,
  ): { each: string[]; batch: string[] };
  keyOf(input: unknown): string | null;
  stats: { started: string[]; used: string[]; unused: { url: string; why: string }[] };
}

// what core/security/session_profile.py client_gate_rules() hands the page.
// tests/test_early_batch.py fails when the server's rules move away from this
// copy, so the gate below is always checked against the real rules
const RULES = JSON.parse(readFileSync(resolve(process.cwd(), 'src/test/gate-rules.json'), 'utf8'));

const ADMIN: Profile = { id: 1, is_admin: true, allowed_pages: null, allowed_sides: 'both' };
const MEMBER: Profile = {
  id: 7,
  is_admin: false,
  allowed_pages: ['dashboard', 'discover', 'library', 'player', 'settings'],
  allowed_sides: 'music',
  // what the server renders in (session_profile.EARLY_DATA_PERMISSIONS)
  can: {
    'music.access': true,
    'music.discover': true,
    'music.library': true,
    'movies.access': false,
    'tv.access': false,
    'anime.access': false,
  },
};

/** a stand-in XMLHttpRequest that records nothing, for the write hook */
class FakeXHR {
  open(_method: string, _url: string) {}
  send() {}
}

function memoryStorage(seed: Record<string, string> = {}) {
  const data = new Map(Object.entries(seed));
  return {
    getItem: (k: string) => (data.has(k) ? data.get(k)! : null),
    setItem: (k: string, v: string) => void data.set(k, v),
    removeItem: (k: string) => void data.delete(k),
  };
}

function load(opts: {
  path?: string;
  search?: string;
  profile?: Profile | null;
  raw?: typeof fetch;
  storage?: Record<string, string>;
  xhr?: typeof FakeXHR;
}) {
  const path = opts.path ?? '/dashboard';
  const search = opts.search ?? '';
  const raw = opts.raw ?? vi.fn<typeof fetch>(async () => Response.json({ fresh: true }));
  const window: Record<string, unknown> = {
    fetch: raw,
    SOULSYNC_BOOT_PROFILE: opts.profile === undefined ? null : opts.profile,
    SOULSYNC_PROFILE_GATE: RULES,
  };
  const location = { origin: ORIGIN, href: `${ORIGIN}${path}${search}`, pathname: path, search };
  runInNewContext(SOURCE, {
    window,
    location,
    localStorage: memoryStorage(opts.storage),
    URL,
    URLSearchParams,
    Response,
    Request,
    TextDecoder,
    DOMException,
    setTimeout,
    clearTimeout,
    Date,
    XMLHttpRequest: opts.xhr ?? FakeXHR,
  });
  return {
    fetch: window.fetch as typeof fetch,
    early: window.SoulSyncEarlyData as EarlyData,
    raw: raw as ReturnType<typeof vi.fn<typeof fetch>>,
  };
}

/** the plan alone, nothing started */
function planFor(path: string, profile: Profile | null, search = '', storage = {}) {
  const { early } = load({ path: '/nowhere', profile: null, storage });
  return early.plan(path, search, profile, RULES);
}

/** profile-api-gate.js's verdict on a GET for this profile */
function gateRefusal(profile: Profile, url: string): string {
  const window: Record<string, unknown> = {
    fetch: async () => Response.json({}),
    SOULSYNC_PROFILE_GATE: RULES,
    location: { href: `${ORIGIN}/`, origin: ORIGIN },
  };
  runInNewContext(GATE, { window, URL, Response, Request });
  const gate = window.SoulSyncProfileGate as { refusal(path: string, p: Profile): string };
  return gate.refusal(url.split('?')[0], profile);
}

/** what a fetch was asked for, as text */
function href(input: RequestInfo | URL): string {
  if (input instanceof Request) return input.url;
  return input instanceof URL ? input.href : input;
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('what a load starts', () => {
  it('signed out: only the boot calls the server answers without a profile', () => {
    // and not /status: a pick in place would read the copy from before it
    expect(planFor('/discover', null)).toEqual({
      each: ['/api/setup/status', '/api/profiles/current'],
      batch: [],
    });
  });

  it("a member without a route's permission never gets it started", () => {
    const noDiscover = { ...MEMBER, can: { ...MEMBER.can, 'music.discover': false } };
    expect(planFor('/discover', noDiscover).each).not.toContain('/api/discover/hero');
    expect(planFor('/discover', noDiscover).each).not.toContain('/api/discover/similar-artists');
    expect(planFor('/dashboard', noDiscover).each).toContain(
      '/api/discover/personalized/popular-picks',
    );
    expect(planFor('/dashboard', noDiscover).each).not.toContain(
      '/api/discover/personalized/hidden-gems',
    );
    // no permissions rendered in: nothing that needs one
    const unknown = { ...MEMBER, can: undefined };
    expect(planFor('/discover', unknown).each).toEqual([
      '/api/setup/status',
      '/api/profiles/current',
      '/status',
    ]);
    // the catalog takes movies, tv or anime
    const both = { ...MEMBER, allowed_sides: 'both' };
    expect(planFor('/player', both).each).not.toContain('/api/player/video-catalog');
    expect(
      planFor('/player', { ...both, can: { ...MEMBER.can, 'tv.access': true } }).each,
    ).toContain('/api/player/video-catalog');
    expect(
      planFor('/player', { ...both, can: { ...MEMBER.can, 'anime.access': true } }).each,
    ).toContain('/api/player/video-catalog');
    // an admin has them all
    expect(planFor('/discover', { ...ADMIN, can: {} }).each).toContain('/api/discover/hero');
  });

  it("an admin on discover: the boot chain, settings, the page's slow ones, and the shell's batch", () => {
    const { each, batch } = planFor('/discover', ADMIN);
    expect(each).toEqual([
      '/api/setup/status',
      '/api/profiles/current',
      '/status',
      '/api/settings',
      '/api/discover/hero',
      '/api/discover/similar-artists',
    ]);
    expect(batch).toContain('/api/watchlist/count');
    expect(batch.filter((u) => each.includes(u))).toEqual([]);
  });

  it('a member gets no batch, no settings, and nothing for a page they lack', () => {
    const member = { ...MEMBER, allowed_pages: ['dashboard'] };
    const { each, batch } = planFor('/discover', member);
    expect(each).toEqual(['/api/setup/status', '/api/profiles/current', '/status']);
    expect(batch).toEqual([]);
  });

  it('a music-only member never starts a video call', () => {
    for (const path of ['/dashboard', '/discover', '/library', '/player', '/settings', '/']) {
      const { each } = planFor(path, MEMBER);
      expect(each.filter((u) => u.startsWith('/api/video'))).toEqual([]);
      expect(each).not.toContain('/api/settings');
      expect(each).not.toContain('/api/settings/config-status');
    }
  });

  it('nothing it starts is something the gate would refuse that profile', () => {
    const profiles: Profile[] = [
      ADMIN,
      MEMBER,
      { ...MEMBER, allowed_sides: 'video' },
      { ...MEMBER, allowed_sides: 'both', allowed_pages: null },
      { ...MEMBER, allowed_pages: ['player'] },
      { id: 9, is_admin: false, allowed_pages: null, allowed_sides: null },
    ];
    for (const profile of profiles) {
      for (const path of ['/', '/dashboard', '/discover', '/library', '/player', '/settings']) {
        const { each, batch } = planFor(path, profile);
        for (const url of [...each, ...batch]) {
          expect([profile.id, path, url, gateRefusal(profile, url)]).toEqual([
            profile.id,
            path,
            url,
            '',
          ]);
        }
      }
    }
  });

  it('/ follows the home page the way the shell lands', () => {
    expect(planFor('/', ADMIN).each).toContain('/api/discover/personalized/popular-picks');
    expect(planFor('/', { ...ADMIN, home_page: 'discover' }).each).toContain('/api/discover/hero');
    expect(planFor('/', { ...MEMBER, home_page: 'library-v2' }).each).toContain(
      '/api/library/v2/enabled',
    );
    // a video home, or a member's hidden-pages fallback: unknown, so nothing
    expect(planFor('/', { ...ADMIN, home_page: 'video-dashboard' }).each).toEqual([
      '/api/setup/status',
      '/api/profiles/current',
      '/status',
      '/api/settings',
    ]);
    expect(planFor('/', MEMBER).each).toEqual([
      '/api/setup/status',
      '/api/profiles/current',
      '/status',
    ]);
  });

  it("the library list only when it's the plain first page", () => {
    const artists = '/api/library/v2/artists?sort=name&monitored=all&page=1';
    expect(planFor('/library', ADMIN).each).toContain(artists);
    expect(planFor('/library', ADMIN, '?sort=added').each).not.toContain(artists);
    expect(
      planFor('/library', ADMIN, '', { 'soulsync:library-index:1': '{"sort":"added"}' }).each,
    ).not.toContain(artists);
    // left on the plain list: still the plain list
    expect(planFor('/library', ADMIN, '', { 'soulsync:library-index:1': '{}' }).each).toContain(
      artists,
    );
  });

  it("the player's home layout only for a screen that has its id", () => {
    expect(planFor('/player', ADMIN).each.some((u) => u.includes('home-layout'))).toBe(false);
    expect(
      planFor('/player', ADMIN, '', { 'ss-player-device': 'd-0123456789abcdef' }).each,
    ).toContain('/api/player/home-layout?device=d-0123456789abcdef');
  });

  it("a load of the player leaves out the manager's own numbers: it rests under there", () => {
    const resting = ['/status', '/api/repair/status', '/api/watchlist/count'];
    const asked = (path: string) => {
      const { each, batch } = planFor(path, ADMIN);
      return [...each, ...batch];
    };
    expect(asked('/dashboard')).toEqual(expect.arrayContaining(resting));
    for (const path of ['/player', '/player/']) {
      expect(asked(path).filter((url) => resting.includes(url))).toEqual([]);
      expect(asked(path)).toContain('/api/player/video-catalog');
    }
  });

  it('the video dashboard, an invite link and a forced wizard skip what they never ask', () => {
    expect(planFor('/dashboard', ADMIN, '?media=video').each).not.toContain(
      '/api/discover/personalized/popular-picks',
    );
    expect(planFor('/invite/abcdefgh123', ADMIN)).toEqual({ each: [], batch: [] });
    expect(planFor('/discover', null, '?setup=1').each).not.toContain('/api/setup/status');
  });

  it('every url is one the app still asks for', () => {
    // a renamed endpoint would leave its early copy unused (tests/perf
    // catches that end to end); this catches it in the unit run
    const src = (rel: string) => readFileSync(resolve(process.cwd(), rel), 'utf8');
    const haystack = [
      'static/init.js',
      'static/core.js',
      'src/routes/discover/-discover.api.ts',
      'src/routes/library/-library-v2.api.ts',
      'src/routes/player/-player.api.ts',
    ]
      .map(src)
      .join('\n');
    const { each } = planFor('/dashboard', ADMIN, '', {});
    const all = new Set([
      ...each,
      ...planFor('/discover', ADMIN).each,
      ...planFor('/library', ADMIN).each,
      ...planFor('/player', ADMIN).each,
    ]);
    for (const url of all) {
      const path = url.split('?')[0].replace(/^\/api\//, '');
      if (path === '/status' || path === 'settings') continue;
      expect([url, haystack.includes(path)]).toEqual([url, true]);
    }
  });

  it('the player asks for its early urls word for word, options included', async () => {
    // friends=1 joined the page's continue call and not this file's: the early
    // answer sat unused and home waited for a second one
    const device = 'd-0123456789abcdef';
    const { early } = load({ path: '/player', profile: ADMIN });
    const asked: (string | null)[] = [];
    vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
      const url = new URL(input instanceof Request ? input.url : input, ORIGIN);
      asked.push(early.keyOf(ORIGIN + url.pathname + url.search));
      return Response.json({});
    });
    for (const query of [continueQuery(), videoCatalogQuery(), homeLayoutQuery(device)])
      await (query.queryFn as unknown as () => Promise<unknown>)().catch(() => null);
    const { each } = planFor('/player', ADMIN, '', { 'ss-player-device': device });
    const paths = each.filter((url) => url.startsWith('/api/player/'));
    expect(paths).toHaveLength(3);
    for (const url of paths) expect(asked).toContain(early.keyOf(ORIGIN + url));
  });

  it('can be inlined by jinja: no template syntax in the file', () => {
    expect(SOURCE).not.toMatch(/\{\{|\{%|\{#/);
  });
});

describe('who gets the early answer', () => {
  it('the first caller of a url, whatever form it asks in; the next one goes to the network', async () => {
    const raw = vi.fn<typeof fetch>(async (input) => Response.json({ url: href(input) }));
    const { fetch, early } = load({ path: '/discover', profile: ADMIN, raw });
    const started = raw.mock.calls.length;
    // ky: an absolute Request with a signal
    const res = await fetch(
      new Request(`${ORIGIN}/api/discover/hero`, { signal: new AbortController().signal }),
    );
    expect(await res.json()).toEqual({ url: '/api/discover/hero' });
    expect(raw.mock.calls.length).toBe(started);
    await fetch('/api/discover/hero');
    expect(raw.mock.calls.length).toBe(started + 1);
    expect(early.stats.used).toContain('/api/discover/hero');
  });

  it('matches a query in any order', async () => {
    const { fetch, raw } = load({ path: '/library', profile: ADMIN });
    const started = raw.mock.calls.length;
    await fetch('/api/library/v2/artists?page=1&sort=name&monitored=all');
    expect(raw.mock.calls.length).toBe(started);
  });

  it('a server error or a network failure is asked again', async () => {
    const raw = vi.fn<typeof fetch>(async () => new Response('down', { status: 503 }));
    const { fetch } = load({ path: '/discover', profile: ADMIN, raw });
    const before = raw.mock.calls.length;
    expect((await fetch('/api/discover/hero')).status).toBe(503);
    expect(raw.mock.calls.length).toBe(before + 1);

    const broken = vi.fn<typeof fetch>(async () => {
      throw new TypeError('network');
    });
    const second = load({ path: '/discover', profile: ADMIN, raw: broken });
    const n = broken.mock.calls.length;
    await expect(second.fetch('/api/discover/hero')).rejects.toThrow('network');
    expect(broken.mock.calls.length).toBe(n + 1);
  });

  it('a 4xx early answer is the answer: never sent twice (#1763)', async () => {
    const raw = vi.fn<typeof fetch>(async () => Response.json({ error: 'no' }, { status: 403 }));
    const { fetch } = load({ path: '/discover', profile: ADMIN, raw });
    const before = raw.mock.calls.length;
    const res = await fetch('/api/discover/hero');
    expect(res.status).toBe(403);
    expect(await res.json()).toEqual({ error: 'no' });
    expect(raw.mock.calls.length).toBe(before);
  });

  it('any api write drops every early answer, /status too; the presence beat and error reports do not', async () => {
    const { fetch, raw } = load({ path: '/settings', profile: ADMIN });
    const started = raw.mock.calls.length;
    await fetch('/api/player/presence', { method: 'POST' });
    await fetch('/api/help/client-errors', { method: 'POST' });
    // reads sent as POST
    await fetch('/api/watchlist/check-batch', { method: 'POST', body: '{}' });
    await fetch('/api/settings/path-preview', { method: 'POST', body: '{}' });
    await fetch('/api/settings/config-status');
    expect(raw.mock.calls.length).toBe(started + 4);
    // a write in another family entirely
    await fetch('/api/watchlist/add', { method: 'POST', body: '{}' });
    await fetch('/api/setup/status');
    await fetch('/api/settings');
    await fetch('/status');
    expect(raw.mock.calls.length).toBe(started + 4 + 4);
  });

  it('picking a profile in place drops the early /status', async () => {
    const { fetch, raw } = load({ path: '/discover', profile: ADMIN });
    const started = raw.mock.calls.length;
    await fetch('/api/profiles/select', { method: 'POST', body: '{"profile_id":2}' });
    await fetch('/status');
    expect(raw.mock.calls.length).toBe(started + 2);
  });

  it('an XMLHttpRequest upload is a write too', async () => {
    class Recorder {
      open(_method: string, _url: string) {}
      send() {}
    }
    const { fetch, raw } = load({ path: '/discover', profile: ADMIN, xhr: Recorder });
    const started = raw.mock.calls.length;
    const xhr = new Recorder();
    xhr.open('POST', '/api/chat/files/upload');
    xhr.send();
    await fetch('/api/discover/hero');
    expect(raw.mock.calls.length).toBe(started + 1);
  });

  it.each([
    ['no-store cache', { cache: 'no-store' }],
    ['a reload', { cache: 'reload' }],
    ['no cookies', { credentials: 'omit' }],
    ['its own header', { headers: { 'X-Requested-With': 'x' } }],
    ['a range', { headers: { Range: 'bytes=0-1' } }],
    ['a non-json accept', { headers: { Accept: 'text/html' } }],
  ] as const)('a GET with %s goes to the network', async (_name, init) => {
    const { fetch, raw } = load({ path: '/discover', profile: ADMIN });
    const started = raw.mock.calls.length;
    await fetch('/api/discover/hero', init as RequestInit);
    expect(raw.mock.calls.length).toBe(started + 1);
    // and the early copy is still there for a plain read
    await fetch('/api/discover/hero', { headers: { Accept: 'application/json' } });
    expect(raw.mock.calls.length).toBe(started + 1);
  });

  it('an answer nobody asked for in time is not served', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    const { fetch, raw, early } = load({ path: '/discover', profile: ADMIN });
    const started = raw.mock.calls.length;
    vi.setSystemTime(Date.now() + 16_000);
    await fetch('/api/discover/hero');
    expect(raw.mock.calls.length).toBe(started + 1);
    expect(early.stats.unused).toContainEqual({ url: '/api/discover/hero', why: 'expired' });
  });

  it('/status is shared by every boot caller, each reading its own copy', async () => {
    const { fetch, raw } = load({ path: '/discover', profile: ADMIN });
    const started = raw.mock.calls.length;
    const [a, b] = await Promise.all([fetch('/status'), fetch('/status')]);
    expect(await a.json()).toEqual({ fresh: true });
    expect(await b.json()).toEqual({ fresh: true });
    expect(raw.mock.calls.length).toBe(started);
  });

  it('an aborted caller is rejected, not left hanging', async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    const raw = vi.fn<typeof fetch>(async () => {
      await gate;
      return Response.json({});
    });
    const { fetch } = load({ path: '/discover', profile: ADMIN, raw });
    const controller = new AbortController();
    const pending = fetch('/api/discover/hero', { signal: controller.signal });
    controller.abort();
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' });
    release();
  });

  it('the batch: each line answers its url as the url would have', async () => {
    const lines = [
      {
        url: '/api/watchlist/count',
        status: 200,
        headers: { 'content-type': 'application/json', 'cache-control': 'no-cache', etag: '"w1"' },
        body: '{"count":3}',
      },
      { url: '/api/weather', status: 403, headers: {}, body: '{"error":"no"}' },
      { url: '/api/update-check', status: 0, skipped: true },
    ];
    const raw = vi.fn<typeof fetch>(async (input) => {
      const url = href(input);
      if (url.startsWith('/api/batch?')) {
        return new Response(lines.map((l) => JSON.stringify(l)).join('\n') + '\n', {
          headers: { 'Content-Type': 'application/x-ndjson' },
        });
      }
      return Response.json({ network: url });
    });
    const { fetch } = load({ path: '/discover', profile: ADMIN, raw });
    const batchCall = raw.mock.calls.find((c) => href(c[0]).startsWith('/api/batch?'));
    expect(new URL(href(batchCall![0]), ORIGIN).searchParams.getAll('u')).toContain(
      '/api/watchlist/count',
    );
    const before = raw.mock.calls.length;
    const count = await fetch('/api/watchlist/count');
    expect(await count.json()).toEqual({ count: 3 });
    expect(count.headers.get('etag')).toBe('"w1"');
    expect(count.headers.get('cache-control')).toBe('no-cache');
    expect(count.url).toBe(`${ORIGIN}/api/watchlist/count`);
    expect(raw.mock.calls.length).toBe(before);
    // refused inside the batch: that's the answer, not asked again
    const weather = await fetch('/api/weather');
    expect(weather.status).toBe(403);
    expect(raw.mock.calls.length).toBe(before);
    // skipped (busy, or past the deadline): the caller asks for itself
    expect(await (await fetch('/api/update-check')).json()).toEqual({
      network: '/api/update-check',
    });
    // never in the stream at all: the same
    expect(await (await fetch('/api/help/status')).json()).toEqual({
      network: '/api/help/status',
    });
  });
});
