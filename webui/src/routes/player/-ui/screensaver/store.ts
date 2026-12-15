/**
 * the screensaver's switchboard, in the notice host's shape: a module
 * store anything can flip (the header button, the idle watcher) and one
 * host that renders it. the prefs are this device's alone, like the
 * player's other ss-player keys: which scene, how long before it starts
 * itself, and whether it makes a sound.
 */

import { useSyncExternalStore } from 'react';

import { getEngine, isVideoOpen } from '../playback/use-player';

export interface ScreensaverPrefs {
  sceneId: string | null;
  /** minutes of quiet before it starts itself; 0 is never */
  idleMinutes: number;
  audio: boolean;
}

const KEY_SCENE = 'ss-player:screensaver-scene';
const KEY_IDLE = 'ss-player:screensaver-idle';
const KEY_AUDIO = 'ss-player:screensaver-audio';

export const IDLE_CHOICES = [0, 2, 5, 10, 15] as const;
export const DEFAULT_IDLE_MINUTES = 5;

export function readPrefs(): ScreensaverPrefs {
  try {
    const rawIdle = localStorage.getItem(KEY_IDLE);
    const idle = rawIdle === null ? NaN : Number(rawIdle);
    return {
      sceneId: localStorage.getItem(KEY_SCENE),
      idleMinutes: (IDLE_CHOICES as readonly number[]).includes(idle) ? idle : DEFAULT_IDLE_MINUTES,
      audio: localStorage.getItem(KEY_AUDIO) === '1',
    };
  } catch {
    return { sceneId: null, idleMinutes: DEFAULT_IDLE_MINUTES, audio: false };
  }
}

export function writePrefs(patch: Partial<ScreensaverPrefs>) {
  try {
    if (patch.sceneId !== undefined)
      patch.sceneId
        ? localStorage.setItem(KEY_SCENE, patch.sceneId)
        : localStorage.removeItem(KEY_SCENE);
    if (patch.idleMinutes !== undefined) localStorage.setItem(KEY_IDLE, String(patch.idleMinutes));
    if (patch.audio !== undefined) localStorage.setItem(KEY_AUDIO, patch.audio ? '1' : '0');
  } catch {
    // a device that refuses storage just gets the defaults each time
  }
}

// ── open / closed ─────────────────────────────────────────────────────

let open = false;
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => {
    listeners.delete(l);
  };
};

export function isScreensaverOpen(): boolean {
  return open;
}

export function useScreensaverOpen(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => open,
    () => false,
  );
}

/** is a video up and actually playing? the saver never covers that */
export function videoIsPlaying(): boolean {
  const st = getEngine().getState();
  return st.kind === 'video' && (st.status === 'playing' || st.status === 'buffering');
}

/**
 * open the saver. a video that is playing (or up full screen) is never
 * covered: the ask is simply ignored, like roku leaving playback alone.
 */
export function openScreensaver(): boolean {
  if (open) return true;
  if (videoIsPlaying() || isVideoOpen()) return false;
  open = true;
  emit();
  return true;
}

export function closeScreensaver() {
  if (!open) return;
  open = false;
  emit();
}
