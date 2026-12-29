import type { AnyRouter } from '@tanstack/react-router';

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({ plays: false }));
vi.mock('@/features/playback/one-at-a-time', () => ({ somethingPlays: () => h.plays }));

import { fetchOtherPages, installMissingFiles, isMissingFile } from './other-pages';

const page = (fullPath: string, component: unknown = () => null) => ({
  fullPath,
  options: { component },
});

function routerAt(pathname: string) {
  const heard: (() => void)[] = [];
  const router = {
    state: { location: { pathname } },
    routesById: {
      a: page('/player/music'),
      b: page('/library'),
      c: page('/player/tv'),
      d: page('/player', null),
      e: page('/tools'),
    },
    loadRouteChunk: vi.fn(async () => {}),
    subscribe: (_: string, fn: () => void) => heard.push(fn),
  };
  return {
    router: router as unknown as AnyRouter,
    raw: router,
    went: () => heard.forEach((f) => f()),
  };
}

const fetched = (raw: { loadRouteChunk: ReturnType<typeof vi.fn> }) =>
  raw.loadRouteChunk.mock.calls.map(([r]) => (r as { fullPath: string }).fullPath);

const net = (value: unknown) =>
  Object.defineProperty(navigator, 'connection', { configurable: true, value });

beforeEach(() => {
  vi.useFakeTimers();
  h.plays = false;
});
afterEach(() => {
  vi.useRealTimers();
  net(undefined);
  sessionStorage.clear();
});

describe('the other pages, once there is nothing to do', () => {
  it('fetches the pages of the side you are on, and the other side when you go there', async () => {
    const { router, raw, went } = routerAt('/player/music');
    fetchOtherPages(router);
    expect(fetched(raw)).toEqual([]);
    await vi.advanceTimersByTimeAsync(20_000);
    expect(fetched(raw)).toEqual(['/player/music', '/player/tv']);

    went();
    await vi.advanceTimersByTimeAsync(20_000);
    expect(fetched(raw)).toHaveLength(2);

    raw.state.location.pathname = '/library';
    went();
    await vi.advanceTimersByTimeAsync(20_000);
    expect(fetched(raw).slice(2)).toEqual(['/library', '/tools']);
  });

  it.each([{ saveData: true }, { type: 'cellular' }])(
    'leaves them on a connection that counts: %o',
    async (connection) => {
      net(connection);
      const { router, raw } = routerAt('/library');
      fetchOtherPages(router);
      await vi.advanceTimersByTimeAsync(20_000);
      expect(fetched(raw)).toEqual([]);
    },
  );

  it('asks for nothing without a connection', async () => {
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
    const { router, raw } = routerAt('/library');
    fetchOtherPages(router);
    await vi.advanceTimersByTimeAsync(20_000);
    expect(fetched(raw)).toEqual([]);
  });
});

describe('a page whose file is gone', () => {
  const words = 'Failed to fetch dynamically imported module: http://x/static/dist/assets/a-1.js';
  const noted = () => sessionStorage.getItem(`tanstack_router_reload:${words}`);
  const gone = () => {
    const event = new Event('vite:preloadError') as Event & { payload?: unknown };
    event.payload = new TypeError(words);
    window.dispatchEvent(event);
  };

  it('is told from a page that broke', () => {
    expect(isMissingFile(new TypeError(words))).toBe(true);
    expect(isMissingFile(new Error('Importing a module script failed.'))).toBe(true);
    expect(isMissingFile(new Error('x is not a function'))).toBe(false);
    expect(isMissingFile(null)).toBe(false);
  });

  it('lets the tab reload, unless that ends the music or leaves it empty', () => {
    installMissingFiles();
    gone();
    expect(noted()).toBeNull();

    h.plays = true;
    gone();
    expect(noted()).toBe('1');

    sessionStorage.clear();
    h.plays = false;
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
    gone();
    expect(noted()).toBe('1');
  });
});
