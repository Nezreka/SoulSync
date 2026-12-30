/**
 * this browser, driven from another of yours (core/player/browsers.py): its
 * beats say it takes orders and how loud it is, an order runs on the engine
 * like a click would, and while somebody looks at its queue it says what is
 * in it.
 *
 * the server nudges the page (``ss:player-remote``) and the orders are
 * fetched; one whose nudge was lost comes with the next beat.
 */

import { apiClient, readJson } from '@/app/api-client';
import { currentPlace } from '@/platform/place';
import { visiting } from '@/platform/share-visit';

import type { PlayerEngine, PlayerState } from './engine';

import { type QueueItem, toPlayItem } from '../-lib/queue-items';
import { screenId } from './browser';
import { deviceKey } from './queue-sync';

export interface RemoteOrder {
  id: string;
  action: string;
  args: {
    ms?: number;
    percent?: number;
    index?: number;
    item_id?: string;
    items?: QueueItem[];
    how?: 'now' | 'next' | 'last';
  };
}
/** what a beat's answer says to a browser that can be driven */
export interface RemoteAnswer {
  orders: RemoteOrder[];
  /** somebody looks at it */
  watched: boolean;
  /** the server has its queue */
  known: boolean;
}

export const REMOTE_EVENT = 'ss:player-remote';
export interface RemoteNews {
  session: string;
  what: 'order' | 'look' | 'changed';
}

const MAX_QUEUE = 1000;
/** how much of a longer queue goes before the song that plays */
const BEFORE = 100;
const WATCHED_MS = 12_000;
const SAY_AFTER_MS = 250;

const url = (path: string) => `player/remote/browsers/${encodeURIComponent(screenId())}/${path}`;

/** other browsers are of a profile here: not a shared link's visitor, and not
 *  while a friend's server plays, whose ids name other titles */
export const hasOthers = () => !visiting() && currentPlace() === null;

/** the beat's half for this */
export function drivable(state: PlayerState) {
  if (!hasOthers()) return undefined;
  return {
    key: deviceKey(),
    volume: Math.round(Math.min(1, state.volume) * 100),
    muted: state.muted,
  };
}

export function obey(engine: PlayerEngine, { action, args }: RemoteOrder) {
  const { queue } = engine.getState();
  switch (action) {
    case 'play':
      return engine.resume();
    case 'pause':
      return engine.pause();
    case 'toggle':
      return engine.toggle();
    case 'next':
      return engine.next();
    case 'prev':
      return engine.previous();
    case 'stop':
      return engine.stop();
    case 'seek':
      return engine.seek((args.ms ?? 0) / 1000);
    case 'volume':
      return engine.setVolume((args.percent ?? 0) / 100);
    case 'put': {
      const items = (args.items ?? []).map(toPlayItem);
      if (!items.length) return;
      if (args.how === 'next') return engine.playNext(items);
      return args.how === 'last' ? engine.append(items) : engine.playItems(items);
    }
    case 'jump': {
      // the queue may have moved since it was shown there
      const at = args.index ?? -1;
      const to =
        queue.items[at]?.id === args.item_id
          ? at
          : queue.items.findIndex((x) => x.id === args.item_id);
      if (to >= 0) engine.jump(to);
    }
  }
}

export function queueToSay({ queue, live, room }: PlayerState) {
  const { items, index } = queue;
  // an advert can't be named to another browser, and a channel or a listening
  // party isn't this browser's to hand over
  const fixed = live || room || items.some((x) => x.type === 'commercial');
  const named = items.every((x) => x.type !== 'commercial');
  const first = items.length > MAX_QUEUE ? Math.max(0, index - BEFORE) : 0;
  return {
    items: (named ? items.slice(first, first + MAX_QUEUE) : []).map((x) => ({
      item_type: x.type,
      item_id: x.id,
      duration: x.duration ?? null,
      missing: !!x.missing,
      meta: {
        title: x.title,
        subtitle: x.subtitle,
        artwork: x.artwork ?? undefined,
        href: x.href,
        parent_id: x.parentId,
        parent_title: x.parentTitle,
      },
    })),
    index,
    first,
    total: items.length,
    fixed,
  };
}

/** this page takes orders until the answer is called. ``beat`` tells the server at once how it is now */
export function takeOrders(engine: PlayerEngine, beat: () => void) {
  let watchedUntil = 0;
  let said: unknown = null;
  let timer: ReturnType<typeof setTimeout> | null = null;

  const say = () => {
    timer = null;
    const state = engine.getState();
    if (!state.item) return;
    said = state.queue;
    void readJson(apiClient.put(url('queue'), { json: queueToSay(state) })).catch(() => {
      said = null; // said again with the next beat
    });
  };
  const sayIfNew = () => {
    if (Date.now() > watchedUntil || timer || engine.getState().queue === said) return;
    timer = setTimeout(say, SAY_AFTER_MS);
  };
  const run = (orders: readonly RemoteOrder[]) => {
    if (!orders.length) return;
    for (const o of orders) obey(engine, o);
    beat();
  };
  const watched = () => {
    watchedUntil = Date.now() + WATCHED_MS;
  };

  const heard = (e: Event) => {
    const news = (e as CustomEvent<RemoteNews | undefined>).detail;
    if (news?.session !== screenId()) return;
    if (news.what === 'order') {
      void readJson<{ orders?: RemoteOrder[] }>(apiClient.get(url('orders')))
        .then((r) => run(r.orders ?? []))
        .catch(() => undefined);
    } else if (news.what === 'look') {
      watched();
      say();
    }
  };
  window.addEventListener(REMOTE_EVENT, heard);
  const quiet = engine.subscribe(sayIfNew);

  return {
    answered(answer: RemoteAnswer | undefined) {
      if (!answer) return;
      if (answer.watched) {
        watched();
        if (!answer.known) said = null;
        sayIfNew();
      }
      run(answer.orders);
    },
    end() {
      window.removeEventListener(REMOTE_EVENT, heard);
      quiet();
      if (timer) clearTimeout(timer);
    },
  };
}
