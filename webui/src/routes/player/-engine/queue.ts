/**
 * the play queue, as plain data and pure functions: what plays now, what's
 * next, shuffle and repeat. the engine holds one and replaces it; nothing
 * here touches a media element, so it's tested on its own.
 *
 * shuffle reorders what's still to come and keeps the order it had, so
 * turning shuffle off puts it back (the way music apps behave).
 */

import type { PlayItem, RepeatMode } from './types';

export interface Queue {
  items: PlayItem[];
  index: number;
  repeat: RepeatMode;
  shuffle: boolean;
  /** the order before shuffle, to restore it */
  unshuffled: PlayItem[] | null;
  /** where its next songs come from, for a shuffle over more than a queue
   *  holds (-lib/shuffle.ts). a new queue has none, whatever else is done to
   *  this one keeps it */
  source?: SongSource | null;
}

/** a shuffle the server hands out a batch at a time */
export interface SongSource {
  /** the songs it goes through: the library's filters */
  view: Record<string, string>;
  seed: string;
  /** where it goes on; null: every song had its turn, a new round is next */
  after: string | null;
}

export const EMPTY_QUEUE: Queue = {
  items: [],
  index: -1,
  repeat: 'off',
  shuffle: false,
  unshuffled: null,
};

export const keyOf = (item: Pick<PlayItem, 'type' | 'id'>) => `${item.type}:${item.id}`;

export function current(q: Queue): PlayItem | null {
  return q.items[q.index] ?? null;
}

/** a new queue of these, starting at ``start``; repeat carries over, shuffle doesn't */
export function play(q: Queue, items: PlayItem[], start = 0): Queue {
  if (!items.length) return { ...EMPTY_QUEUE, repeat: q.repeat };
  return {
    items: items.slice(),
    index: Math.min(Math.max(0, start), items.length - 1),
    repeat: q.repeat,
    shuffle: false,
    unshuffled: null,
  };
}

/**
 * where to go after the current item. ``auto`` is the item ending by itself:
 * repeat one replays it then; a person pressing next always moves on.
 * null: nothing left.
 */
export function nextIndex(q: Queue, auto: boolean): number | null {
  if (!q.items.length) return null;
  if (auto && (q.repeat === 'one' || q.repeat === 'endless')) return q.index;
  if (q.index + 1 < q.items.length) return q.index + 1;
  // past the end: any repeat goes round (repeat one only holds an item that ends by itself)
  return q.repeat === 'off' ? null : 0;
}

export function previousIndex(q: Queue): number | null {
  if (!q.items.length) return null;
  if (q.index > 0) return q.index - 1;
  return q.repeat === 'off' ? null : q.items.length - 1;
}

export function goTo(q: Queue, index: number): Queue {
  return index >= 0 && index < q.items.length ? { ...q, index } : q;
}

/** right after the current one, in this order */
export function playNext(q: Queue, items: PlayItem[]): Queue {
  if (!q.items.length) return play(q, items);
  const at = q.index + 1;
  return {
    ...q,
    items: [...q.items.slice(0, at), ...items, ...q.items.slice(at)],
    unshuffled: q.unshuffled ? [...q.unshuffled, ...items] : null,
  };
}

/** a radio from the song playing: it keeps playing, and these replace
 * everything that was coming after it (shuffle ends: the radio is an order) */
export function replaceUpcoming(q: Queue, items: PlayItem[]): Queue {
  if (!q.items.length || q.index < 0) return play(q, items);
  return {
    ...q,
    items: [...q.items.slice(0, q.index + 1), ...items],
    shuffle: false,
    unshuffled: null,
    source: null,
  };
}

/** without the songs that played more than ``keep`` ago: a queue that never
 *  ends would only grow */
export function trimPlayed(q: Queue, keep: number): Queue {
  const n = q.index - keep;
  if (n <= 0) return q;
  const gone = new Set(q.items.slice(0, n));
  return {
    ...q,
    items: q.items.slice(n),
    index: keep,
    unshuffled: q.unshuffled ? q.unshuffled.filter((x) => !gone.has(x)) : null,
  };
}

/** at the end; songs somebody picked go before the ones the player found by
 *  itself to keep the music going */
export function append(q: Queue, items: PlayItem[]): Queue {
  if (!q.items.length) return play(q, items);
  const onto = (now: PlayItem[], first: number) => {
    let at = now.length;
    if (!items.every((x) => x.similar)) while (at > first && now[at - 1].similar) at--;
    return [...now.slice(0, at), ...items, ...now.slice(at)];
  };
  return {
    ...q,
    items: onto(q.items, q.index + 1),
    unshuffled: q.unshuffled ? onto(q.unshuffled, 0) : null,
  };
}

export function remove(q: Queue, index: number): Queue {
  if (index < 0 || index >= q.items.length || index === q.index) return q;
  const gone = q.items[index];
  return {
    ...q,
    items: q.items.filter((_, i) => i !== index),
    index: index < q.index ? q.index - 1 : q.index,
    unshuffled: q.unshuffled ? q.unshuffled.filter((x) => x !== gone) : null,
  };
}

/** ``item`` back where it was in ``was`` (an undone remove): before the first
 *  of its followers still there, never before what plays */
export function putBack(q: Queue, item: PlayItem, was: Queue): Queue {
  if (q.items.includes(item) || !was.items.some((x) => q.items.includes(x))) return q;
  const into = (now: PlayItem[], then: PlayItem[], first: number) => {
    const after = then.slice(then.indexOf(item) + 1).find((x) => now.includes(x));
    const at = Math.max(first, after ? now.indexOf(after) : now.length);
    return [...now.slice(0, at), item, ...now.slice(at)];
  };
  return {
    ...q,
    items: into(q.items, was.items, q.index + 1),
    unshuffled: q.unshuffled && into(q.unshuffled, was.unshuffled ?? was.items, 0),
  };
}

/** nothing after the one playing */
export function clearUpcoming(q: Queue): Queue {
  const items = q.items.slice(0, q.index + 1);
  const kept = new Set(items);
  return { ...q, items, unshuffled: q.unshuffled && q.unshuffled.filter((x) => kept.has(x)) };
}

/** the order of ``was`` again (an undone clear or flow), with what plays now
 *  as the one playing, and what was added meanwhile kept, last */
export function backTo(q: Queue, was: Queue): Queue {
  const playing = q.items[q.index];
  const index = was.items.indexOf(playing);
  if (index < 0) return q;
  const added = q.items.slice(q.index + 1).filter((x) => !was.items.includes(x));
  return {
    ...was,
    repeat: q.repeat,
    items: [...was.items, ...added],
    index,
    unshuffled: was.unshuffled && [...was.unshuffled, ...added],
  };
}

/** drag a row: from one place to another; the playing item stays the playing item */
export function move(q: Queue, from: number, to: number): Queue {
  if (from === to || from < 0 || to < 0 || from >= q.items.length || to >= q.items.length) return q;
  const items = q.items.slice();
  const [was] = items.splice(from, 1);
  // a found song put before a picked one is picked now, and so is one of the
  // DJ's wherever it goes
  const picked = was.similar && from !== q.index && items[to] && !items[to].similar;
  const own = was.dj && from !== q.index;
  const moved =
    picked || own
      ? { ...was, ...(picked ? { similar: false } : {}), ...(own ? { dj: undefined } : {}) }
      : was;
  items.splice(to, 0, moved);
  const at = q.index;
  const index =
    from === at ? to : at + (from < at && to >= at ? -1 : from > at && to <= at ? 1 : 0);
  return {
    ...q,
    items,
    index,
    unshuffled: q.unshuffled && q.unshuffled.map((x) => (x === was ? moved : x)),
  };
}

export function setRepeat(q: Queue, repeat: RepeatMode): Queue {
  return { ...q, repeat };
}

/** the next repeat mode, the way the button cycles */
export const REPEAT_CYCLE: Record<RepeatMode, RepeatMode> = {
  off: 'all',
  all: 'one',
  one: 'endless',
  endless: 'off',
};

/** a seeded random (mulberry32), so a shuffle can be tested */
function rng(seed: number) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function setShuffle(q: Queue, on: boolean, seed = Date.now()): Queue {
  if (on === q.shuffle || !q.items.length) return { ...q, shuffle: on };
  const playing = q.items[q.index];
  if (on) {
    const rest = q.items.filter((_, i) => i !== q.index);
    const random = rng(seed);
    for (let i = rest.length - 1; i > 0; i--) {
      const j = Math.floor(random() * (i + 1));
      [rest[i], rest[j]] = [rest[j], rest[i]];
    }
    return { ...q, items: [playing, ...rest], index: 0, shuffle: true, unshuffled: q.items };
  }
  const items = q.unshuffled ?? q.items;
  return {
    ...q,
    items,
    index: Math.max(0, items.indexOf(playing)),
    shuffle: false,
    unshuffled: null,
  };
}

/** what comes after the current item, for an up-next list */
export function upcoming(q: Queue): { item: PlayItem; index: number }[] {
  return q.items.map((item, index) => ({ item, index })).filter((x) => x.index > q.index);
}
