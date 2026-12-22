/**
 * One music queue per profile, across the web player and music apps
 * (api/player_queue.py).
 *
 * - this browser's queue of songs goes to the server under its own id, so a
 *   phone app or another browser can continue from it (and this one from
 *   theirs: see fetchElsewhere)
 * - one browser plays one thing: a tab that starts playing pauses the others
 */

import { apiClient, readJson } from '@/app/api-client';

import type { PlayerEngine, PlayerState } from './engine';

const KEY = 'ss_player_device_key';
const SAVE_AFTER_MS = 2_000;
const POSITION_EVERY_MS = 20_000;

export function deviceKey(): string {
  try {
    const have = localStorage.getItem(KEY);
    if (have && have.length >= 8) return have;
    const made =
      globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    localStorage.setItem(KEY, made);
    return made;
  } catch {
    return 'no-storage-browser';
  }
}

/** "Web player · Chrome on Windows" */
export function deviceName(ua = globalThis.navigator?.userAgent ?? ''): string {
  const browser = /Edg\//.test(ua)
    ? 'Edge'
    : /Firefox\//.test(ua)
      ? 'Firefox'
      : /Chrome\//.test(ua)
        ? 'Chrome'
        : /Safari\//.test(ua)
          ? 'Safari'
          : 'a browser';
  const os = /Windows/.test(ua)
    ? 'Windows'
    : /Android/.test(ua)
      ? 'Android'
      : /iPhone|iPad/.test(ua)
        ? 'iOS'
        : /Mac OS X/.test(ua)
          ? 'Mac'
          : /Linux/.test(ua)
            ? 'Linux'
            : '';
  return `Web player · ${browser}${os ? ` on ${os}` : ''}`;
}

/** what to save: the queue's songs and the one playing, or null when the
 *  queue holds anything else (a video, a podcast: not a music queue) */
export function songQueue(
  state: PlayerState,
): { track_ids: number[]; current_id: number | null; position_ms: number } | null {
  // a room's queue is the room's, not what this profile was playing
  if (state.room) return null;
  // a song that isn't in the library can't be named to another app; the rest go
  const items = state.queue.items.filter((i) => !i.missing);
  if (!items.length || items.some((i) => i.type !== 'track') || state.item?.missing) return null;
  const ids = items.map((i) => Number(i.id)).filter((n) => Number.isInteger(n));
  if (ids.length !== items.length) return null;
  const cur = state.item?.type === 'track' ? Number(state.item.id) : null;
  return {
    track_ids: ids,
    current_id: cur,
    position_ms: Math.max(0, Math.round((state.position || 0) * 1000)),
  };
}

let installed = false;

export function installQueueSync(engine: PlayerEngine): void {
  if (installed) return;
  installed = true;
  let lastShape = '';
  let lastPositionAt = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;

  const save = (body: NonNullable<ReturnType<typeof songQueue>>) => {
    void readJson(
      apiClient.put('player/queue', {
        json: { ...body, device_key: deviceKey(), device_name: deviceName() },
        throwHttpErrors: false,
      }),
    ).catch(() => undefined); // offline: the next change tries again
  };

  engine.subscribe(() => {
    const state = engine.getState();
    const body = songQueue(state);
    if (!body) return;
    const shape = `${body.track_ids.join(',')}|${body.current_id}`;
    const playing = state.status === 'playing';
    const now = Date.now();
    if (shape !== lastShape) {
      lastShape = shape;
      lastPositionAt = now;
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => save(songQueue(engine.getState()) ?? body), SAVE_AFTER_MS);
    } else if (playing && now - lastPositionAt > POSITION_EVERY_MS) {
      lastPositionAt = now;
      save(body);
    }
  });

  // one browser plays one thing
  const Channel = globalThis.BroadcastChannel;
  if (!Channel) return;
  const tab = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  const channel = new Channel('soulsync-player');
  let wasPlaying = false;
  engine.subscribe(() => {
    const playing = engine.getState().status === 'playing';
    if (playing && !wasPlaying) channel.postMessage({ type: 'playing', tab });
    wasPlaying = playing;
  });
  channel.onmessage = (e: MessageEvent) => {
    const msg = e.data as { type?: string; tab?: string } | null;
    if (msg?.type === 'playing' && msg.tab !== tab && engine.getState().status === 'playing') {
      // here only: a listening room this tab is in plays on for the others
      engine.asRoom(() => engine.pause());
    }
  };
}

export interface ElsewhereQueue {
  device: string;
  changed_at: string;
  index: number;
  position_ms: number;
  rows: {
    track_id: number;
    track_title: string;
    artist_name: string | null;
    album_id: number;
    album_title: string | null;
    duration: number | null;
  }[];
}

/** the newest queue another device of this profile left (three days at most) */
export async function fetchElsewhere(): Promise<ElsewhereQueue | null> {
  const res = await readJson<{ success?: boolean; queue?: ElsewhereQueue | null }>(
    apiClient.get('player/queue/elsewhere', { searchParams: { device_key: deviceKey() } }),
  );
  return res.queue ?? null;
}
