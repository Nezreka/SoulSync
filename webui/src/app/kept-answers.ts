import type { Query, QueryClient, QueryKey } from '@tanstack/react-query';

/**
 * what a page showed last, kept in this browser for its next visit.
 *
 * a query that says `meta: { keep: true }` has its last answer written down
 * (indexeddb, so a big catalogue is no problem). the next visit starts with
 * those and asks for every one of them again: the page is there at once, and
 * right a moment later.
 *
 * whose they are: the page carries a stamp from the server (keep_stamp in
 * core/security/session_profile.py) made from the profile, what it may see, the
 * server and its build. another stamp: everything kept is thrown away. a guest
 * and a page nobody signed in to have no stamp, and signing out throws it away
 * as well.
 */
declare module '@tanstack/react-query' {
  interface Register {
    queryMeta: {
      /** shown first on the next visit. a function keeps a part of it, or
       *  nothing when it says undefined */
      keep?: true | ((data: unknown) => unknown);
      /** ms it may be shown again (a month when nothing's said) */
      keepFor?: number;
    };
  }
}

const STORE = 'answers';
export const KEPT_DB = 'soulsync-kept';
/** a slow disk doesn't hold the page up: it starts without them */
const PATIENCE_MS = 250;
/** later than this it isn't "the last time" any more */
const A_MONTH = 30 * 24 * 3600_000;
const AN_HOUR = 3600_000;
/** a list asked in many ways (sorting, letters) leaves only its newest */
const MOST = 60;
/** the page has better things to do in its first seconds */
const WRITE_AFTER_MS = 4_000;

interface Kept {
  id: string;
  stamp: string;
  at: number;
  until: number;
  key: QueryKey;
  data: unknown;
}

const asked = <T>(request: IDBRequest<T>) =>
  new Promise<T>((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error as Error);
  });

function open(): Promise<IDBDatabase> {
  const request = indexedDB.open(KEPT_DB, 1);
  request.onupgradeneeded = () => request.result.createObjectStore(STORE, { keyPath: 'id' });
  return asked(request);
}

/** gone, whoever's it was. never fails: a browser without a store has nothing kept */
export function forgetKept(): Promise<void> {
  return new Promise((resolve) => {
    try {
      const request = indexedDB.deleteDatabase(KEPT_DB);
      request.onsuccess = request.onerror = request.onblocked = () => resolve();
    } catch {
      resolve();
    }
  });
}

/** no longer allowed: what was kept of it doesn't stay on the screen either */
const refused = (error: unknown) => {
  const status = (error as { response?: { status?: number } } | null)?.response?.status;
  return status === 401 || status === 403;
};

export interface KeptAnswers {
  /** the kept ones are in the client by now, or there are none to wait for */
  ready: Promise<void>;
  /** what's kept isn't true any more (another library was picked) */
  clear: () => void;
}

/** starts reading at once. `stamp` null: nobody's, so nothing is kept or left */
export function keepAnswers(client: QueryClient, stamp: string | null | undefined): KeptAnswers {
  const nothing = () => undefined;
  try {
    // the artists page used to leave its last list here, signed out or not
    localStorage.removeItem('soulsync.library.artistsPage.v1');
  } catch {
    // no storage, nothing left in it
  }
  if (typeof indexedDB === 'undefined') return { ready: Promise.resolve(), clear: nothing };
  if (!stamp) return { ready: forgetKept(), clear: nothing };
  const cache = client.getQueryCache();
  /** the query's data as it was last read or written */
  const written = new Map<string, unknown>();
  /** shown from the store, and not answered by the server yet */
  const unproven = new Set<string>();
  const waiting = new Map<string, Query>();
  let db: IDBDatabase | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;

  const write = () => {
    timer = undefined;
    const now = [...waiting.values()];
    waiting.clear();
    if (!db) return;
    try {
      const store = db.transaction(STORE, 'readwrite').objectStore(STORE);
      for (const query of now) {
        const { data } = query.state;
        const keep = query.meta?.keep;
        if (!keep || data === undefined || written.get(query.queryHash) === data) continue;
        written.set(query.queryHash, data);
        const what = typeof keep === 'function' ? keep(data) : data;
        if (what === undefined) continue;
        const at = Date.now();
        const row: Kept = {
          id: query.queryHash,
          stamp,
          at,
          until: at + (query.meta?.keepFor ?? A_MONTH),
          key: query.queryKey,
          data: what,
        };
        // an answer that can't be copied (it holds a function) isn't kept
        store.put(row).onerror = (event) => event.preventDefault();
      }
    } catch {
      // the store went away: signed out in another tab, or the disk is full
    }
  };

  const change = (how: (store: IDBObjectStore) => void) => {
    try {
      if (db) how(db.transaction(STORE, 'readwrite').objectStore(STORE));
    } catch {
      // gone already
    }
  };

  cache.subscribe((event) => {
    if (event.type !== 'updated') return;
    const { query, action } = event;
    if (action.type === 'success' && !action.manual) {
      unproven.delete(query.queryHash);
      if (!query.meta?.keep || written.get(query.queryHash) === query.state.data) return;
      waiting.set(query.queryHash, query);
      timer ??= setTimeout(() => {
        if ('requestIdleCallback' in window) requestIdleCallback(write, { timeout: 5_000 });
        else write();
      }, WRITE_AFTER_MS);
    } else if (action.type === 'error' && unproven.has(query.queryHash) && refused(action.error)) {
      unproven.delete(query.queryHash);
      change((store) => store.delete(query.queryHash));
      // after react query is done with this one
      queueMicrotask(() => query.setState({ data: undefined, dataUpdatedAt: 0, status: 'error' }));
    }
  });

  const read = async () => {
    const opened = await open();
    db = opened;
    // signed out in another tab: let go of it, and write nothing more
    opened.onversionchange = () => {
      db = null;
      opened.close();
    };
    const rows = (await asked(
      opened.transaction(STORE, 'readonly').objectStore(STORE).getAll(),
    )) as Kept[];
    rows.sort((a, b) => b.at - a.at);
    const now = Date.now();
    // at > now: the clock was wrong when it was written
    const good = rows
      .filter((row) => row.stamp === stamp && row.at <= now && row.until > now)
      .slice(0, MOST);
    for (const row of good) {
      // the page was faster
      if (client.getQueryData(row.key) !== undefined) continue;
      unproven.add(row.id);
      // the page it's for may be opened later than this one
      const query = cache.build(client, { queryKey: row.key, gcTime: AN_HOUR });
      query.setData(row.data, { updatedAt: 1, manual: true });
      written.set(row.id, query.state.data);
      // whoever shows it asks for it again, also one that never gets old
      query.invalidate();
    }
    if (good.length < rows.length) {
      const stay = new Set(good.map((row) => row.id));
      change((store) => {
        for (const row of rows) if (!stay.has(row.id)) store.delete(row.id);
      });
    }
  };

  const reading = read().catch(() => undefined);
  const late = new Promise<void>((resolve) => setTimeout(resolve, PATIENCE_MS));
  return {
    ready: Promise.race([reading, late]),
    clear: () => {
      written.clear();
      change((store) => store.clear());
    },
  };
}
