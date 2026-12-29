/**
 * static/sw.js run against a small made-up browser: what it keeps, what it
 * leaves alone, and what shows when nobody answers.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const CODE = readFileSync(resolve(process.cwd(), 'static/sw.js'), 'utf8');
const ORIGIN = 'http://soul.test';

type Ask = { url: string; method: string; mode: string };
type Key = string | Ask;
const ask = (path: string, mode = 'cors'): Ask => ({
  url: new URL(path, ORIGIN).href,
  method: 'GET',
  mode,
});

class FakeCache {
  held = new Map<string, Response>();
  key = (k: Key) => new URL(typeof k === 'string' ? k : k.url, ORIGIN).href;
  bare = (href: string) => href.split('?')[0];
  find(k: Key, ignoreSearch?: boolean) {
    const want = this.key(k);
    return [...this.held.keys()].filter((h) =>
      ignoreSearch ? this.bare(h) === this.bare(want) : h === want,
    );
  }
  match = async (k: Key, o: { ignoreSearch?: boolean } = {}) => {
    const [first] = this.find(k, o.ignoreSearch);
    return first ? this.held.get(first)?.clone() : undefined;
  };
  put = async (k: Key, r: Response) => {
    this.held.delete(this.key(k));
    this.held.set(this.key(k), r);
  };
  delete = async (k: Key, o: { ignoreSearch?: boolean } = {}) => {
    const gone = this.find(k, o.ignoreSearch);
    gone.forEach((h) => this.held.delete(h));
    return gone.length > 0;
  };
  keys = async () => [...this.held.keys()].map((url) => ({ url, method: 'GET', mode: 'cors' }));
}

const file = (body: string, type = 'text/javascript', status = 200) =>
  new Response(body, { status, headers: { 'Content-Type': type } });

function browser(scope = '/') {
  const stores = new Map<string, FakeCache>();
  const caches = {
    open: async (name: string) => {
      if (!stores.has(name)) stores.set(name, new FakeCache());
      return stores.get(name)!;
    },
    keys: async () => [...stores.keys()],
    delete: async (name: string) => stores.delete(name),
  };
  const fetch = vi.fn<(k: Key) => Promise<Response>>(async () => file('x'));
  const heard: Record<string, (event: unknown) => void> = {};
  const self = {
    registration: { scope: ORIGIN + scope, navigationPreload: { enable: vi.fn(async () => {}) } },
    location: { origin: ORIGIN },
    clients: { claim: vi.fn(async () => {}) },
    skipWaiting: vi.fn(),
    addEventListener: (name: string, run: (event: unknown) => void) => (heard[name] = run),
  };
  // oxlint-disable-next-line typescript/no-implied-eval -- the file as the browser runs it
  new Function('self', 'caches', 'fetch', CODE)(self, caches, fetch);

  const settle = () => new Promise((r) => setTimeout(r, 0));
  const fire = async (name: string) => {
    const jobs: Promise<unknown>[] = [];
    heard[name]({ waitUntil: (p: Promise<unknown>) => jobs.push(p) });
    await Promise.all(jobs);
  };
  const get = async (request: Ask, preload?: Response) => {
    let answer: Promise<Response> | undefined;
    const jobs: Promise<unknown>[] = [];
    heard.fetch({
      request,
      preloadResponse: Promise.resolve(preload),
      respondWith: (p: Promise<Response>) => (answer = p),
      waitUntil: (p: Promise<unknown>) => jobs.push(p),
    });
    const got = await answer;
    await Promise.all(jobs);
    await settle();
    return got;
  };
  const store = (part: string) => [...stores].find(([name]) => name.includes(`-${part}-`))?.[1];
  return { stores, fetch, self, fire, get, store };
}

let b: ReturnType<typeof browser>;
beforeEach(() => (b = browser()));

describe('files', () => {
  it('asks for a built file once', async () => {
    const js = ask('/static/dist/assets/main-abc.js');
    expect(await (await b.get(js))!.text()).toBe('x');
    expect(await (await b.get(js))!.text()).toBe('x');
    expect(b.fetch).toHaveBeenCalledTimes(1);
  });

  it.each(['/static/dist/assets/main-abc.js', '/static/init.js?v=1'])(
    "never keeps a proxy's sign-in page as %s",
    async (path) => {
      b.fetch.mockResolvedValueOnce(file('<html>sign in', 'text/html; charset=utf-8'));
      await b.get(ask(path));
      expect(await (await b.get(ask(path)))!.text()).toBe('x');
    },
  );

  it('lets the last version of a script go when the new one is in', async () => {
    await b.get(ask('/static/init.js?v=1'));
    await b.get(ask('/static/init.js?v=2'));
    expect((await b.store('static')!.keys()).map((k) => k.url)).toEqual([
      `${ORIGIN}/static/init.js?v=2`,
    ]);
  });

  it('drops the oldest pictures instead of growing for ever', async () => {
    for (let i = 0; i < 1600; i++) await b.get(ask(`/api/image-proxy?url=${i}`));
    const held = (await b.store('images')!.keys()).map((k) => k.url);
    expect(held.length).toBeLessThanOrEqual(1525);
    expect(held.length).toBeGreaterThanOrEqual(1500);
    expect(held.at(-1)).toContain('url=1599');
    expect(held).not.toContain(`${ORIGIN}/api/image-proxy?url=0`);
  });

  it('clears what an older version of it kept', async () => {
    b.stores.set('soulsync-root-static-v2', new FakeCache());
    b.stores.set('someone-else', new FakeCache());
    await b.fire('activate');
    expect([...b.stores.keys()]).toEqual(['someone-else']);
  });
});

describe('pages', () => {
  const OFFLINE = '<h1>away</h1><img src="%BASE%/static/pwa-icon-192.png">';
  const page = ask('/player/music', 'navigate');
  const ready = async (at: ReturnType<typeof browser>) => {
    at.fetch.mockImplementation(async (k) =>
      String(typeof k === 'string' ? k : k.url).endsWith('offline.html')
        ? file(OFFLINE, 'text/html')
        : file('x'),
    );
    await at.fire('install');
  };

  it('come from the server and are never kept', async () => {
    await ready(b);
    b.fetch.mockResolvedValue(file('<html>signed in as ada', 'text/html'));
    expect(await (await b.get(page))!.text()).toContain('ada');
    const kept = await Promise.all(
      [...b.stores.values()].flatMap((s) => [...s.held.values()].map((r) => r.clone().text())),
    );
    expect(kept.join()).not.toContain('ada');
  });

  it('use the answer the browser already asked for', async () => {
    await ready(b);
    b.fetch.mockClear();
    const got = await b.get(page, file('early', 'text/html'));
    expect(await got!.text()).toBe('early');
    expect(b.fetch).not.toHaveBeenCalled();
  });

  it('show the waiting page when nobody answers', async () => {
    await ready(b);
    b.fetch.mockRejectedValue(new TypeError('failed'));
    const got = (await b.get(page))!;
    expect(got.status).toBe(503);
    expect(await got.text()).toContain('<h1>away</h1><img src="/static/pwa-icon-192.png">');
    // and what it's drawn with is there too
    expect((await b.get(ask('/static/tokens.css')))!.ok).toBe(true);
    expect((await b.get(ask('/static/pwa-icon-192.png')))!.ok).toBe(true);
  });

  it('show it under a path of its own too', async () => {
    b = browser('/music/');
    await ready(b);
    b.fetch.mockRejectedValue(new TypeError('failed'));
    const got = await b.get(ask('/music/player', 'navigate'));
    expect(await got!.text()).toContain('src="/music/static/pwa-icon-192.png"');
  });

  it('show it when a proxy says the server is gone, but not for our own errors', async () => {
    await ready(b);
    b.fetch.mockResolvedValue(file('bad gateway', 'text/html', 502));
    expect(await (await b.get(page))!.text()).toContain('away');
    b.fetch.mockResolvedValue(file('not yours', 'text/html', 403));
    expect(await (await b.get(page))!.text()).toBe('not yours');
  });

  it.each([
    '/api/library/v2/tracks/7/download',
    '/auth/oidc/start',
    '/callback?code=1',
    '/static/x.pdf',
  ])('leave %s to the browser', async (path) => {
    await ready(b);
    b.fetch.mockClear();
    b.fetch.mockRejectedValue(new TypeError('failed'));
    const got = await b.get(ask(path, 'navigate'));
    expect(got === undefined || got.type === 'error').toBe(true);
  });
});
