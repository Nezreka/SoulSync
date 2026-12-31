/**
 * the react side of the player core: one engine for the page, its state as
 * a hook, and the one bit of UI state that isn't the engine's (is the video
 * full screen, or tucked into the bar).
 */

import { useMemo, useSyncExternalStore } from 'react';

import { joinPage } from '@/features/playback/one-at-a-time';
import { visiting } from '@/platform/share-visit';

import type { PlayOptions, PlayerState } from '../../-engine/engine';
import type { PlayItem } from '../../-engine/types';

import { browserDeps } from '../../-engine/browser';
import { PlayerEngine } from '../../-engine/engine';
import { installQueueSync } from '../../-engine/queue-sync';
import { MEDIA_KIND } from '../../-engine/types';
import { fetchUpNext, upNextFor } from '../../-lib/video-playlists';

let engine: PlayerEngine | null = null;

/** the page's one engine, made the first time anything plays or asks */
export function getEngine(): PlayerEngine {
  if (!engine) {
    engine = new PlayerEngine(browserDeps());
    // one music queue across your devices, and one playing tab per browser
    if (!visiting()) {
      installQueueSync(engine);
      joinPage(engine);
    }
    // the page going away or out of sight: save where we are now
    const save = () => engine?.saveNow();
    document.addEventListener('visibilitychange', () => document.hidden && save());
    window.addEventListener('pagehide', save);
  }
  return engine;
}

type NowPlaying = Pick<PlayerState, 'item' | 'status'>;

// Track lists need the active song and pause state. Position and buffering
// updates must leave the snapshot identical, even with thousands of rows.
export function nowPlayingSnapshot(read: () => NowPlaying) {
  let last: NowPlaying | undefined;
  return () => {
    const { item, status } = read();
    if (!last || last.item !== item || last.status !== status) last = { item, status };
    return last;
  };
}

export function usePlayer(): PlayerState;
export function usePlayer(view: 'now-playing'): NowPlaying;
export function usePlayer(view?: 'now-playing'): NowPlaying {
  const e = getEngine();
  const read = useMemo(() => (view ? nowPlayingSnapshot(e.getState) : e.getState), [e, view]);
  return useSyncExternalStore(e.subscribe, read, read);
}

// ── the video view: full screen, or in the bar ─────────────────────────

let videoOpen = false;
const viewListeners = new Set<() => void>();
const setVideoOpen = (open: boolean) => {
  if (videoOpen === open) return;
  videoOpen = open;
  for (const l of viewListeners) l();
};

/** is the full video view up right now (playing or not)? */
export function isVideoOpen(): boolean {
  return videoOpen;
}

export function useVideoOpen(): [boolean, (open: boolean) => void] {
  const open = useSyncExternalStore(
    (l) => {
      viewListeners.add(l);
      return () => viewListeners.delete(l);
    },
    () => videoOpen,
    () => false,
  );
  return [open, setVideoOpen];
}

// ── "play from beginning" for a card that plays itself ────────────────

const FROM_START_MS = 10_000;
let fromStart: { match: (item: PlayItem) => boolean; until: number } | null = null;

/**
 * run a card's own play, but from the top: the next play of a matching item
 * (within a few seconds, it may fetch first) starts over. anything else
 * playing next is left alone, and the ask is used once.
 */
export function playFromStart<T>(match: (item: PlayItem) => boolean, run: () => T): T {
  fromStart = { match, until: Date.now() + FROM_START_MS };
  return run();
}

function takeFromStart(item: PlayItem | undefined): boolean {
  const ask = fromStart;
  if (!ask || !item) return false;
  if (Date.now() > ask.until) {
    fromStart = null;
    return false;
  }
  if (!ask.match(item)) return false;
  fromStart = null;
  return true;
}

let together: { take: (items: PlayItem[], start: number) => void; until: number } | null = null;

/**
 * run a card's own play, but hand its songs to ``take`` instead of playing
 * them (a listening party for them). the ask is used once, within a few seconds
 */
export function playInto<T>(take: (items: PlayItem[], start: number) => void, run: () => T): T {
  together = { take, until: Date.now() + FROM_START_MS };
  return run();
}

/** play these from ``start``; a video opens full screen.
 * one episode, collection movie or youtube video played on its own (never the
 * guide) gets what comes after it from the server: the next episodes, the
 * rest of the collection, the channel's next video. */
export function playItems(items: PlayItem[], start = 0, options?: PlayOptions) {
  if (!items.length) return;
  const into = together;
  together = null;
  if (into && Date.now() < into.until && items.every((x) => x.type === 'track')) {
    into.take(items, start);
    return;
  }
  const wantsStart = takeFromStart(items[Math.min(start, items.length - 1)]);
  if (wantsStart && options?.startAt === undefined && !options?.live)
    options = { ...options, from: 'start' };
  const eng = getEngine();
  eng.playItems(items, start, options);
  const first = items[Math.min(start, items.length - 1)];
  setVideoOpen(MEDIA_KIND[first.type] === 'video');

  // a shared link is what's in it, and nothing after
  const follow = visiting() ? null : upNextFor(items, options?.live);
  if (follow) {
    const startedType = follow.type;
    const startedId = follow.id;
    void fetchUpNext(startedType, startedId)
      .then((res) => {
        if (!res.items.length) return;
        const cur = eng.getState();
        if (
          cur.item?.type === startedType &&
          String(cur.item.id) === startedId &&
          cur.queue.items.length === 1
        ) {
          eng.append(res.items);
        }
      })
      .catch(() => {});
  }
}
