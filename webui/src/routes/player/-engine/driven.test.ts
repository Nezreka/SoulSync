/** this browser driven from another: orders, and saying what's in its queue */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { PlayerEngine, PlayerState } from './engine';
import type { PlayItem } from './types';

const h = vi.hoisted(() => ({
  sent: [] as [string, string, unknown?][],
  orders: [] as unknown[],
  fail: false,
  visiting: false,
}));
vi.mock('@/app/api-client', () => ({
  readJson: async (p: Promise<unknown>) => p,
  apiClient: {
    get: async (url: string) => {
      h.sent.push(['get', url]);
      return { orders: h.orders.splice(0) };
    },
    put: async (url: string, o: { json: unknown }) => {
      h.sent.push(['put', url, o.json]);
      if (h.fail) throw new Error('offline');
      return {};
    },
  },
}));
vi.mock('./browser', () => ({ screenId: () => 'me' }));
vi.mock('./queue-sync', () => ({ deviceKey: () => 'pc' }));
vi.mock('@/platform/share-visit', () => ({ visiting: () => h.visiting }));

import { drivable, obey, queueToSay, type RemoteOrder, takeOrders } from './driven';

const track = (id: string, more: Partial<PlayItem> = {}): PlayItem => ({
  type: 'track',
  id,
  title: `t${id}`,
  ...more,
});
const order = (action: string, args: RemoteOrder['args'] = {}): RemoteOrder => ({
  id: action,
  action,
  args,
});

function player(items: PlayItem[], index = 0) {
  const listeners = new Set<() => void>();
  let state = {
    queue: { items, index },
    item: items[index],
    volume: 0.5,
    muted: false,
    live: false,
    room: false,
  } as unknown as PlayerState;
  const engine = {
    getState: () => state,
    subscribe: (l: () => void) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
  };
  const on: Record<string, ReturnType<typeof vi.fn>> = {};
  for (const k of 'resume pause toggle next previous stop seek setVolume jump playItems playNext append'.split(
    ' ',
  ))
    on[k] = vi.fn();
  return {
    engine: { ...engine, ...on } as unknown as PlayerEngine,
    /** what was asked of it */
    on,
    change: (patch: Partial<PlayerState>) => {
      state = { ...state, ...patch };
      listeners.forEach((l) => l());
    },
    listeners,
  };
}
const nudge = (what: string, session = 'me') =>
  window.dispatchEvent(new CustomEvent('ss:player-remote', { detail: { session, what } }));
const settle = () => vi.advanceTimersByTimeAsync(0);

beforeEach(() => {
  vi.useFakeTimers();
  h.sent.length = 0;
  h.orders = [];
  h.fail = false;
  h.visiting = false;
});
afterEach(() => vi.useRealTimers());

describe('an order', () => {
  it('does what the button here would', () => {
    const { engine, on } = player([track('1'), track('2'), track('3')]);
    for (const o of ['play', 'pause', 'toggle', 'next', 'prev', 'stop']) obey(engine, order(o));
    obey(engine, order('seek', { ms: 61_500 }));
    obey(engine, order('volume', { percent: 40 }));
    for (const k of ['resume', 'pause', 'toggle', 'next', 'previous', 'stop'])
      expect(on[k], k).toHaveBeenCalledTimes(1);
    expect(on.seek).toHaveBeenCalledWith(61.5);
    expect(on.setVolume).toHaveBeenCalledWith(0.4);
  });

  it('for a song of the queue finds it where it is now', () => {
    const { engine, on } = player([track('1'), track('2'), track('3')]);
    obey(engine, order('jump', { index: 1, item_id: '2' }));
    obey(engine, order('jump', { index: 1, item_id: '3' }));
    obey(engine, order('jump', { index: 1, item_id: '9' }));
    expect(on.jump.mock.calls).toEqual([[1], [2]]);
  });
});

describe('what it says about itself', () => {
  it('plays what it is given, now, next or last', () => {
    const { engine, on } = player([track('1')]);
    const items = [
      { item_type: 'track' as const, item_id: '5', duration: 9, meta: { title: 'A' } },
    ];
    for (const how of ['now', 'next', 'last'] as const) obey(engine, order('put', { how, items }));
    obey(engine, order('put', { how: 'now', items: [] }));
    for (const k of ['playItems', 'playNext', 'append'])
      expect(on[k].mock.calls, k).toEqual([
        [[expect.objectContaining({ type: 'track', id: '5', title: 'A' })]],
      ]);
  });

  it('how loud it is, and never for a visitor of a shared link', () => {
    const { engine } = player([track('1')]);
    const state = { ...engine.getState(), volume: 1.6, muted: true };
    expect(drivable(state)).toEqual({ key: 'pc', volume: 100, muted: true });
    h.visiting = true;
    expect(drivable(state)).toBeUndefined();
  });

  it('its queue, around the song that plays when it is very long', () => {
    const { engine } = player(
      Array.from({ length: 1500 }, (_, i) => track(String(i), i === 701 ? { missing: true } : {})),
      700,
    );
    const said = queueToSay(engine.getState());
    expect([said.items.length, said.index, said.first, said.total]).toEqual([900, 700, 600, 1500]);
    expect(said.items[100].item_id).toBe('700');
    expect(said.items[101]).toMatchObject({ missing: true, meta: { title: 't701' } });
    expect(said.fixed).toBe(false);
  });

  it("that a channel, a listening party or adverts can't be moved", () => {
    const { engine } = player([track('1')]);
    const s = engine.getState();
    expect(queueToSay({ ...s, live: true }).fixed).toBe(true);
    expect(queueToSay({ ...s, room: true }).fixed).toBe(true);
    const ads = { ...s.queue, items: [track('1'), { ...track('2'), type: 'commercial' as const }] };
    expect(queueToSay({ ...s, queue: ads })).toMatchObject({ fixed: true, items: [] });
  });
});

describe('taking orders', () => {
  it('fetches them when told, only its own, and says at once how it is now', async () => {
    const { engine, on } = player([track('1')]);
    const beat = vi.fn();
    const mine = takeOrders(engine, beat);
    h.orders = [order('pause')];
    nudge('order', 'another');
    await settle();
    expect(h.sent).toEqual([]);
    nudge('order');
    await settle();
    expect(h.sent).toEqual([['get', 'player/remote/browsers/me/orders']]);
    expect(on.pause).toHaveBeenCalledTimes(1);
    expect(beat).toHaveBeenCalledTimes(1);
    // the beat's own answer brings the ones whose nudge was lost
    mine.answered({ orders: [order('next')], watched: false, known: false });
    expect(on.next).toHaveBeenCalledTimes(1);
    mine.answered({ orders: [], watched: false, known: false });
    expect(beat).toHaveBeenCalledTimes(2);
    mine.end();
    nudge('order');
    await settle();
    expect(h.sent).toHaveLength(1);
  });

  it('says its queue when somebody looks, and again while they do and it changes', async () => {
    const { engine, change, listeners } = player([track('1'), track('2')]);
    const mine = takeOrders(engine, vi.fn());
    change({ queue: { ...engine.getState().queue, index: 1 } });
    await vi.advanceTimersByTimeAsync(1000);
    expect(h.sent).toEqual([]);
    nudge('look');
    expect(h.sent).toHaveLength(1);
    expect(h.sent[0]).toMatchObject(['put', 'player/remote/browsers/me/queue', { index: 1 }]);
    // the position moving on is no change of the queue
    change({ position: 5 });
    await vi.advanceTimersByTimeAsync(1000);
    expect(h.sent).toHaveLength(1);
    change({ queue: { ...engine.getState().queue, index: 0 } });
    await vi.advanceTimersByTimeAsync(1000);
    expect(h.sent).toHaveLength(2);
    // they closed it
    await vi.advanceTimersByTimeAsync(12_000);
    change({ queue: { ...engine.getState().queue, index: 1 } });
    await vi.advanceTimersByTimeAsync(1000);
    expect(h.sent).toHaveLength(2);
    mine.end();
    expect(listeners.size).toBe(0);
  });

  it('says it with a beat when the server has none: the nudge, or the call, was lost', async () => {
    const { engine, change } = player([track('1')]);
    const mine = takeOrders(engine, vi.fn());
    h.fail = true;
    nudge('look');
    await settle();
    h.fail = false;
    mine.answered({ orders: [], watched: true, known: false });
    await vi.advanceTimersByTimeAsync(1000);
    expect(h.sent).toHaveLength(2);
    mine.answered({ orders: [], watched: true, known: true });
    await vi.advanceTimersByTimeAsync(1000);
    expect(h.sent).toHaveLength(2);
    // the server has one, but not the change that didn't get there
    h.fail = true;
    change({ queue: { ...engine.getState().queue, index: 0 } });
    await vi.advanceTimersByTimeAsync(1000);
    h.fail = false;
    expect(h.sent).toHaveLength(3);
    mine.answered({ orders: [], watched: true, known: true });
    await vi.advanceTimersByTimeAsync(1000);
    expect(h.sent).toHaveLength(4);
    mine.end();
  });
});
