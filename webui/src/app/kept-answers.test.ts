import { QueryClient, QueryObserver, type QueryObserverOptions } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { forgetKept, KEPT_DB, keepAnswers } from './kept-answers';

/** as much of indexeddb as kept-answers asks for (jsdom has none). answers come
 *  a tick later, and what goes in is copied, as in a browser */
function fakeStore() {
  const dbs = new Map<string, Map<string, unknown>>();
  const opened = new Set<{ name: string; onversionchange: (() => void) | null }>();
  const later = <T>(work: () => T) => {
    const request: Record<string, unknown> = { result: undefined };
    void Promise.resolve().then(() => {
      request.result = work();
      (request.onsuccess as (() => void) | undefined)?.();
    });
    return request;
  };
  const database = (name: string) => {
    const db = {
      name,
      onversionchange: null as (() => void) | null,
      close: () => opened.delete(db),
      createObjectStore: () => undefined,
      transaction: () => {
        if (!opened.has(db)) throw new Error('closed');
        const rows = dbs.get(name)!;
        return {
          objectStore: () => ({
            getAll: () => later(() => [...rows.values()].map((row) => structuredClone(row))),
            put: (row: { id: string }) => {
              const copy = structuredClone(row);
              return later(() => void rows.set(row.id, copy));
            },
            delete: (id: string) => later(() => void rows.delete(id)),
            clear: () => later(() => rows.clear()),
          }),
        };
      },
    };
    opened.add(db);
    return db;
  };
  return {
    rows: () => [...(dbs.get(KEPT_DB)?.keys() ?? [])],
    exists: () => dbs.has(KEPT_DB),
    open: (name: string) => {
      if (!dbs.has(name)) dbs.set(name, new Map());
      return later(() => database(name));
    },
    deleteDatabase: (name: string) =>
      later(() => {
        for (const db of [...opened]) if (db.name === name) db.onversionchange?.();
        dbs.delete(name);
      }),
  };
}

let store: ReturnType<typeof fakeStore>;

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  store = fakeStore();
  vi.stubGlobal('indexedDB', store);
  vi.stubGlobal('requestIdleCallback', (run: () => void) => run());
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const SHELF = { queryKey: ['shelf'], meta: { keep: true as const } };

/** somebody opens a page that shows this */
async function visit(
  stamp: string | null,
  options: Omit<QueryObserverOptions, 'queryFn'> & { answer: () => unknown },
) {
  const { answer, ...rest } = options;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const kept = keepAnswers(client, stamp);
  await kept.ready;
  const asks = vi.fn(async () => answer());
  const observer = new QueryObserver(client, { ...rest, queryFn: asks });
  const first = observer.getCurrentResult().data;
  const leave = observer.subscribe(() => undefined);
  await vi.advanceTimersByTimeAsync(10);
  return {
    first,
    now: () => observer.getCurrentResult(),
    asks,
    kept,
    /** long enough for it to be written down */
    stay: () => vi.advanceTimersByTimeAsync(6_000),
    leave,
  };
}

describe('kept answers', () => {
  it('the next visit starts with the last answer, and asks again', async () => {
    const one = await visit('sam', { ...SHELF, answer: () => ['old'] });
    expect(one.first).toBeUndefined();
    await one.stay();

    const two = await visit('sam', { ...SHELF, answer: () => ['new'] });
    expect(two.first).toEqual(['old']);
    expect(two.asks).toHaveBeenCalledTimes(1);
    expect(two.now().data).toEqual(['new']);
  });

  it('asks again for one that never gets old, too', async () => {
    const forever = { ...SHELF, staleTime: Number.POSITIVE_INFINITY };
    await (await visit('sam', { ...forever, answer: () => 1 })).stay();
    const two = await visit('sam', { ...forever, answer: () => 2 });
    expect([two.first, two.now().data]).toEqual([1, 2]);
  });

  it('another profile, other rights, another server or build: nothing, and it is thrown away', async () => {
    await (await visit('sam', { ...SHELF, answer: () => ['mine'] })).stay();
    expect(store.rows()).toHaveLength(1);

    const two = await visit('kim', { ...SHELF, answer: () => ['theirs'] });
    expect(two.first).toBeUndefined();
    expect(store.rows()).toHaveLength(0);
  });

  it('nobody signed in, or a guest: nothing is kept and nothing is left', async () => {
    await (await visit('sam', { ...SHELF, answer: () => 1 })).stay();
    const guest = await visit(null, { ...SHELF, answer: () => 2 });
    await guest.stay();
    expect(guest.first).toBeUndefined();
    expect(store.exists()).toBe(false);
  });

  it('only what says so is kept', async () => {
    await (await visit('sam', { queryKey: ['secret'], answer: () => 'x' })).stay();
    expect(store.rows()).toHaveLength(0);
  });

  it('a part of it, or nothing', async () => {
    const top = { queryKey: ['list'], meta: { keep: (d: unknown) => (d as number[]).slice(0, 1) } };
    await (await visit('sam', { ...top, answer: () => [1, 2, 3] })).stay();
    expect((await visit('sam', { ...top, answer: () => [1, 2, 3] })).first).toEqual([1]);

    const failed = { queryKey: ['broken'], meta: { keep: () => undefined } };
    await (await visit('sam', { ...failed, answer: () => 'no' })).stay();
    expect(store.rows()).toEqual(['["list"]']);
  });

  it('not longer than it says', async () => {
    const dealt = { ...SHELF, meta: { ...SHELF.meta, keepFor: 60_000 } };
    await (await visit('sam', { ...dealt, answer: () => 1 })).stay();
    vi.setSystemTime(Date.now() + 61_000);
    expect((await visit('sam', { ...dealt, answer: () => 2 })).first).toBeUndefined();
  });

  it("no longer allowed: it doesn't stay on the screen, nor in the browser", async () => {
    await (await visit('sam', { ...SHELF, answer: () => 1 })).stay();
    const two = await visit('sam', {
      ...SHELF,
      answer: () => {
        throw Object.assign(new Error('no'), { response: { status: 403 } });
      },
    });
    expect(two.first).toBe(1);
    expect(two.now().data).toBeUndefined();
    expect(two.now().isError).toBe(true);
    expect(store.rows()).toHaveLength(0);
  });

  it('a server that is away leaves it there', async () => {
    await (await visit('sam', { ...SHELF, answer: () => 1 })).stay();
    const two = await visit('sam', {
      ...SHELF,
      answer: () => {
        throw new Error('down');
      },
    });
    expect(two.now().data).toBe(1);
    expect(store.rows()).toHaveLength(1);
  });

  it('signed out: gone, and an open page writes nothing more', async () => {
    const one = await visit('sam', { ...SHELF, answer: () => 1 });
    await forgetKept();
    await one.stay();
    expect(store.exists()).toBe(false);
  });

  it('another library was picked: the answers were for the old one', async () => {
    const one = await visit('sam', { ...SHELF, answer: () => 1 });
    await one.stay();
    one.kept.clear();
    await vi.advanceTimersByTimeAsync(1);
    expect(store.rows()).toHaveLength(0);
  });

  it('a browser without a store goes on without', async () => {
    vi.stubGlobal('indexedDB', undefined);
    expect((await visit('sam', { ...SHELF, answer: () => 1 })).now().data).toBe(1);
    vi.stubGlobal('indexedDB', {
      open: () => {
        throw new Error('private window');
      },
    });
    expect((await visit('sam', { ...SHELF, answer: () => 2 })).now().data).toBe(2);
  });
});
