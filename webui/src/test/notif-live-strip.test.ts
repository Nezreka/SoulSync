import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

import { extractFunction } from './vanilla-extract';

/**
 * The bell's "Working in the background" strip, run from the real script.
 * It took ~20 s to show anything: it asked last, behind every other seed, and
 * a slow answer stacked another ask every 3 s. Now it opens on what it last
 * showed (or a checking line), asks first, and one ask at a time.
 */

const JS = readFileSync(resolve(process.cwd(), 'static/downloads.js'), 'utf8').replace(
  /\r\n/g,
  '\n',
);

type Deferred = { resolve: (v: unknown) => void };

function harness(state: Record<string, unknown> = {}) {
  const renders: unknown[] = [];
  const fetches: Deferred[] = [];
  let tick: (() => void) | null = null;
  const notifState: Record<string, unknown> = { liveLast: null, liveInFlight: false, ...state };
  const scope = {
    _notifState: notifState,
    _notifViewerIsAdmin: () => true,
    document: { querySelector: () => ({}) },
    fetch: () =>
      new Promise((res) => {
        fetches.push({ resolve: res });
      }),
    setInterval: (fn: () => void) => {
      tick = fn;
      return 1;
    },
    clearInterval: () => {},
    _renderNotifLive: (d: unknown) => renders.push(d),
    _renderNotifLiveChecking: () => renders.push('checking'),
  };
  const keys = Object.keys(scope);
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  const seed = new Function(
    ...keys,
    `${extractFunction('_seedNotifLive', JS)}\nreturn _seedNotifLive;`,
  )(...keys.map((k) => scope[k as keyof typeof scope])) as () => void;
  const answer = async (body: unknown) => {
    fetches.shift()!.resolve({ ok: true, json: () => Promise.resolve(body) });
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
  };
  return { seed, renders, fetches, notifState, tick: () => tick && tick(), answer };
}

describe('the background work strip', () => {
  it('shows a checking line at once on the first open, then the answer', async () => {
    const h = harness();
    h.seed();
    expect(h.renders).toEqual(['checking']);
    const live = { success: true, lanes: [{ key: 'music', active: true }] };
    await h.answer(live);
    expect(h.renders.at(-1)).toBe(live);
    expect(h.notifState.liveLast).toBe(live);
  });

  it('opens on what it last showed, before the server answers', () => {
    const last = { success: true, lanes: [] };
    const h = harness({ liveLast: last });
    h.seed();
    expect(h.renders[0]).toBe(last);
    expect(h.fetches).toHaveLength(1);
  });

  it('never stacks a second ask behind a slow one', async () => {
    const h = harness();
    h.seed();
    h.tick();
    h.tick();
    h.tick();
    expect(h.fetches).toHaveLength(1);
    await h.answer({ success: true, lanes: [] });
    h.tick();
    expect(h.fetches).toHaveLength(1);
  });

  it('asks before the other seeds when the bell opens', () => {
    const open = extractFunction('_openNotifPanel', JS);
    expect(open.indexOf('_seedNotifLive();')).toBeGreaterThan(-1);
    expect(open.indexOf('_seedNotifLive();')).toBeLessThan(open.indexOf('_seedNotifTasks();'));
    expect(open.indexOf('_seedNotifLive();')).toBeLessThan(open.indexOf('_seedNotifSys();'));
  });
});
