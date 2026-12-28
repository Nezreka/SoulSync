/**
 * which skin is on and the ones of your own, kept in this browser. what
 * people share goes through the server (shared.ts).
 */

import { useSyncExternalStore } from 'react';

import { DEFAULT_SKIN, findSkin, idFor, SHELF } from './shelf';
import { type Skin, takeSkin } from './skin';

const ON = 'ss-player:skin';
const OWN = 'ss-player:skins';
/** more than this and the list is slow to look through */
export const MOST_OWN = 60;

interface State {
  on: Skin;
  own: readonly Skin[];
}

/** one broken entry costs that one, not all of them */
export function readOwn(text: string | null): Skin[] {
  let rows: unknown;
  try {
    rows = JSON.parse(text ?? '[]');
  } catch {
    return [];
  }
  if (!Array.isArray(rows)) return [];
  const seen = new Set<string>();
  const out: Skin[] = [];
  for (const row of rows) {
    const s = takeSkin(row);
    if (!s || typeof s === 'string' || seen.has(s.id)) continue;
    seen.add(s.id);
    out.push(s);
  }
  return out.slice(0, MOST_OWN);
}

const ids = (own: readonly Skin[]) => [...SHELF, ...own].map((s) => s.id);

/** ``one`` as one of your own. an id the shelf or another of yours has gets a new one */
export function add(own: readonly Skin[], one: Skin): [Skin[], Skin] {
  const taken = ids(own);
  const mine = taken.includes(one.id) ? { ...one, id: idFor(one.name, taken) } : one;
  return [[mine, ...own].slice(0, MOST_OWN), mine];
}

/** a change to the skin that's on. one from the shelf stays as it is: the change makes a copy of yours */
export function change(own: readonly Skin[], on: Skin, by: Partial<Skin>): [Skin[], Skin] {
  if (own.some((s) => s.id === on.id)) {
    const next = { ...on, ...by, id: on.id };
    return [own.map((s) => (s.id === on.id ? next : s)), next];
  }
  const name = (on.name.startsWith('My ') ? on.name : `My ${on.name}`).slice(0, 40);
  return add(own, { ...on, ...by, id: idFor(name, ids(own)), name, by: 'You' });
}

/** ``on`` under a name of its own. ``taken``: ids it can't have besides the ones here */
export function rename(
  own: readonly Skin[],
  on: Skin,
  name: string,
  taken: readonly string[] = [],
): [Skin[], Skin] {
  const plain = name.trim().split(/\s+/).join(' ').slice(0, 40).trim() || on.name;
  const used = [...ids(own).filter((id) => id !== on.id), ...taken];
  const id = plain === on.name && !used.includes(on.id) ? on.id : idFor(plain, used);
  const named = { ...on, id, name: plain };
  return [own.map((s) => (s.id === on.id ? named : s)), named];
}

/** the same look, whoever it's from and whatever its id is */
export function same(a: Skin, b: Skin): boolean {
  const bare = (s: Skin) => JSON.stringify(sorted({ ...s, id: '', by: '' }));
  return bare(a) === bare(b);
}

/** keys in one order, or the same skin from two places looks like two */
function sorted(v: unknown): unknown {
  if (typeof v !== 'object' || v === null || Array.isArray(v)) return v;
  return Object.fromEntries(
    Object.entries(v)
      .sort(([a], [b]) => (a < b ? -1 : 1))
      .map(([k, x]) => [k, sorted(x)]),
  );
}

const SERVER: State = { on: DEFAULT_SKIN, own: [] };
let state: State | null = null;
const listeners = new Set<() => void>();

function get(): State {
  if (state) return state;
  try {
    const own = readOwn(localStorage.getItem(OWN));
    state = { own, on: findSkin(localStorage.getItem(ON), own) };
  } catch {
    state = SERVER; // no storage: it lasts the visit
  }
  return state;
}

export function useSkins(): State {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    get,
    () => SERVER,
  );
}

export const skins = {
  get,
  /** put ``on`` on. ``own``: yours, when they changed too */
  set(on: Skin, own: readonly Skin[] = get().own) {
    state = { on, own };
    try {
      localStorage.setItem(ON, on.id);
      localStorage.setItem(OWN, JSON.stringify(own));
    } catch {
      /* private window: it lasts the visit */
    }
    for (const l of listeners) l();
  },
  /** somebody's look, on to see how it is. it's only yours once it's kept */
  tryOn(on: Skin) {
    state = { on, own: get().own };
    for (const l of listeners) l();
  },
  take(one: Skin): Skin {
    const [own, mine] = add(get().own, one);
    skins.set(mine, own);
    return mine;
  },
  change(by: Partial<Skin>) {
    const [own, mine] = change(get().own, get().on, by);
    skins.set(mine, own);
  },
  remove(id: string) {
    const { on, own } = get();
    skins.set(
      on.id === id ? DEFAULT_SKIN : on,
      own.filter((s) => s.id !== id),
    );
  },
  /** for tests: forget what's in memory, read it again */
  reload() {
    state = null;
    for (const l of listeners) l();
  },
};
