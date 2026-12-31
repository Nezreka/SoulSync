/**
 * the size songs are sent in, in this browser: the file as it is, or a smaller
 * copy the server makes (?kbps=, core/player/song_convert.py). for a slow line,
 * or one that counts what goes over it.
 */
import { useSyncExternalStore } from 'react';

import { visiting } from '@/platform/share-visit';

export const ORIGINAL = 0;

const KEY = 'ss-player:song_kbps';
const KEY_MOBILE = 'ss-player:song_kbps_mobile';

const listeners = new Set<() => void>();
const subscribe = (fn: () => void) => {
  listeners.add(fn);
  return () => void listeners.delete(fn);
};

type Connection = { type?: string; addEventListener?: unknown };
const connection = () => (navigator as Navigator & { connection?: Connection }).connection;

/** only some phone browsers say what they're connected by */
export const tellsMobileData = (): boolean =>
  typeof navigator !== 'undefined' && typeof connection()?.type === 'string';

function read(key: string): number {
  try {
    const n = Number(localStorage.getItem(key));
    return Number.isInteger(n) && n > 0 ? n : ORIGINAL;
  } catch {
    return ORIGINAL;
  }
}

export const getSongKbps = (mobile = false) => read(mobile ? KEY_MOBILE : KEY);

export function setSongKbps(kbps: number, mobile = false) {
  try {
    localStorage.setItem(mobile ? KEY_MOBILE : KEY, String(kbps));
  } catch {
    /* private mode */
  }
  for (const fn of listeners) fn();
}

export const useSongKbps = (mobile = false): number =>
  useSyncExternalStore(
    subscribe,
    () => getSongKbps(mobile),
    () => ORIGINAL,
  );

/** the size to ask for now. a shared link's songs come as their owner sends them */
export function wantedKbps(): number {
  if (visiting()) return ORIGINAL;
  return getSongKbps(tellsMobileData() && connection()?.type === 'cellular');
}

/** a copy that's here already will do: it's what was asked for, or better */
export const goodEnough = (have: number, want: number) =>
  have === ORIGINAL || (want !== ORIGINAL && have >= want);

/** what an hour of it is, for the setting. a cd as flac is around 900 kbps */
export const perHour = (kbps: number): string =>
  kbps === ORIGINAL
    ? 'about 400 MB in lossless, more in hi-res'
    : `about ${Math.round((kbps * 3600) / 8 / 1000 / 10) * 10} MB`;
