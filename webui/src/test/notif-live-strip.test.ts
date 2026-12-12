import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

import { extractFunction } from './vanilla-extract';

/**
 * The bell's "Working in the background" strip, run from the real script.
 * It took ~20 s to show anything: it asked last, behind every other seed, and
 * a slow answer stacked another ask every 3 s. Now it opens on what it last
 * showed (or a checking line), asks first, one ask at a time, drops an ask
 * that hangs, and says so when the server stops answering.
 */

const JS = readFileSync(resolve(process.cwd(), 'static/downloads.js'), 'utf8').replace(
  /\r\n/g,
  '\n',
);

type Pending = {
  resolve: (v: unknown) => void;
  reject: (e: unknown) => void;
};

function harness(state: Record<string, unknown> = {}) {
  const renders: { data: unknown; stale?: boolean }[] = [];
  const fetches: Pending[] = [];
  const asked = { count: 0 };
  const timeouts: (() => void)[] = [];
  let tick: (() => void) | null = null;
  const notifState: Record<string, unknown> = {
    liveLast: null,
    liveAt: 0,
    liveMisses: 0,
    liveInFlight: false,
    liveAsk: 0,
    liveGen: 0,
    liveTimer: null,
    ...state,
  };
  const scope = {
    _notifState: notifState,
    _notifViewerIsAdmin: () => true,
    _NOTIF_LIVE_TIMEOUT_MS: 9000,
    _NOTIF_LIVE_STALE_MISSES: 3,
    _NOTIF_LIVE_STALE_MS: 30000,
    document: { querySelector: () => ({}) },
    fetch: (_url: string, opts?: { signal?: AbortSignal }) =>
      new Promise((res, rej) => {
        asked.count += 1;
        fetches.push({ resolve: res, reject: rej });
        opts?.signal?.addEventListener('abort', () => rej(new Error('aborted')));
      }),
    setInterval: (fn: () => void) => {
      tick = fn;
      return 1;
    },
    clearInterval: () => {},
    setTimeout: (fn: () => void) => {
      timeouts.push(fn);
      return timeouts.length;
    },
    clearTimeout: () => {},
    _renderNotifLive: (data: unknown, stale?: boolean) => renders.push({ data, stale }),
    _renderNotifLiveChecking: () => renders.push({ data: 'checking' }),
  };
  const keys = Object.keys(scope);
  const names = ['_seedNotifLive', '_notifLiveIsStale', '_notifLiveRestart'];
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  const api = new Function(
    ...keys,
    `${names.map((n) => extractFunction(n, JS)).join('\n')}\nreturn { seed: _seedNotifLive, restart: _notifLiveRestart };`,
  )(...keys.map((k) => scope[k as keyof typeof scope])) as {
    seed: () => void;
    restart: () => void;
  };
  const flush = async () => {
    for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
  };
  const answer = async (body: unknown) => {
    fetches.shift()!.resolve({ ok: true, json: () => Promise.resolve(body) });
    await flush();
  };
  const fail = async () => {
    fetches.shift()!.reject(new Error('down'));
    await flush();
  };
  return {
    ...api,
    renders,
    fetches,
    asked,
    timeouts,
    notifState,
    tick: () => tick && tick(),
    answer,
    fail,
    flush,
  };
}

const LIVE = { success: true, lanes: [{ key: 'music', active: true }] };

describe('the background work strip', () => {
  it('shows a checking line at once on the first open, then the answer', async () => {
    const h = harness();
    h.seed();
    expect(h.renders).toEqual([{ data: 'checking' }]);
    await h.answer(LIVE);
    expect(h.renders.at(-1)).toEqual({ data: LIVE, stale: false });
    expect(h.notifState.liveLast).toBe(LIVE);
  });

  it('opens on what it last showed, before the server answers', () => {
    const h = harness({ liveLast: LIVE, liveAt: Date.now() });
    h.seed();
    expect(h.renders[0]).toEqual({ data: LIVE, stale: false });
    expect(h.fetches).toHaveLength(1);
  });

  it('never stacks a second ask behind a slow one', async () => {
    const h = harness();
    h.seed();
    h.tick();
    h.tick();
    h.tick();
    expect(h.asked.count).toBe(1);
    await h.answer({ success: true, lanes: [] });
    h.tick();
    expect(h.asked.count).toBe(2);
  });

  it('drops an ask that never answers, so the strip keeps going', async () => {
    const h = harness();
    h.seed();
    h.tick();
    expect(h.asked.count).toBe(1);
    h.timeouts[0]!(); // the 9 s limit: the hung ask is aborted
    await h.flush();
    expect(h.notifState.liveInFlight).toBe(false);
    h.tick();
    expect(h.asked.count).toBe(2);
  });

  it('says it is not updating after a few misses, and goes live again when it answers', async () => {
    const h = harness({ liveLast: LIVE, liveAt: Date.now() });
    h.seed();
    await h.fail();
    expect(h.renders.at(-1)).toEqual({ data: LIVE, stale: false });
    h.tick();
    await h.fail();
    h.tick();
    await h.fail();
    expect(h.renders.at(-1)).toEqual({ data: LIVE, stale: true });
    h.tick();
    await h.answer(LIVE);
    expect(h.renders.at(-1)).toEqual({ data: LIVE, stale: false });
  });

  it('ignores an answer asked before a pause or resume', async () => {
    const h = harness({ liveLast: LIVE, liveAt: Date.now() });
    h.seed();
    h.restart(); // the pause button: what was out is from before
    const before = h.renders.length;
    await h.answer({ success: true, lanes: [{ key: 'music', active: true, old: true }] });
    expect(h.renders).toHaveLength(before);
    expect(h.notifState.liveLast).toBe(LIVE);
  });

  it('a frame from before a closed spell is not "not updating" when the bell opens again', () => {
    const h = harness({ liveLast: LIVE, liveAt: Date.now() - 10 * 60 * 1000 });
    h.seed();
    expect(h.renders[0]).toEqual({ data: LIVE, stale: false });
  });

  it('a pause the server refused flips nothing, and a closed panel is not seeded again', async () => {
    const run = async (answer: { ok: boolean; body?: unknown }, panelOpen: boolean) => {
      const lead = { state: 'working' };
      const notifState = { panelOpen, liveLast: { lanes: [{ key: 'music', lead }] } };
      const calls: string[] = [];
      const scope = {
        _notifState: notifState,
        _notifLiveRestart: () => calls.push('restart'),
        _seedNotifLive: () => calls.push('seed'),
        showToast: () => calls.push('toast'),
        fetch: () => Promise.resolve({ ok: answer.ok, json: () => Promise.resolve(answer.body) }),
      };
      const keys = Object.keys(scope);
      // eslint-disable-next-line @typescript-eslint/no-implied-eval
      const control = new Function(
        ...keys,
        `${extractFunction('_notifLiveControl', JS)}\nreturn _notifLiveControl;`,
      )(...keys.map((k) => scope[k as keyof typeof scope])) as (l: string, a: string) => void;
      control('music', 'pause');
      for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
      return { state: notifState.liveLast.lanes[0]!.lead.state, calls };
    };
    const refused = await run({ ok: false }, true);
    expect(refused.state).toBe('working');
    expect(refused.calls).toEqual(['restart', 'seed', 'toast']);
    const said_no = await run({ ok: true, body: { success: false } }, true);
    expect(said_no.state).toBe('working');
    const done = await run({ ok: true, body: { success: true } }, true);
    expect(done.state).toBe('paused');
    expect(done.calls).toEqual(['restart', 'seed']);
    const closed = await run({ ok: true, body: { success: true } }, false);
    expect(closed.calls).toEqual(['restart']);
  });

  it('asks before the other seeds when the bell opens', () => {
    const open = extractFunction('_openNotifPanel', JS);
    expect(open.indexOf('_seedNotifLive();')).toBeGreaterThan(-1);
    expect(open.indexOf('_seedNotifLive();')).toBeLessThan(open.indexOf('_seedNotifTasks();'));
    expect(open.indexOf('_seedNotifLive();')).toBeLessThan(open.indexOf('_seedNotifSys();'));
  });
});
