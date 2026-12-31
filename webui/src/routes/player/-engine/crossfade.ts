/**
 * Plexamp-grade music transitions & lookahead pre-caching for Desktop /player:
 * - Equal-power (cos/sin) crossfade between tracks so there is no mid-fade volume dip
 * - Smart album gapless: automatically disables crossfade for consecutive tracks
 *   from the same album so concept & live albums play seamlessly
 * - Lookahead pre-cache: silently fetches the next N queued tracks into a bounded
 *   Blob URL ring buffer so track transitions and crossfades start in 0ms
 */

import { useSyncExternalStore } from 'react';

import { onOutput } from '@/platform/audio-output';
import { visiting } from '@/platform/share-visit';
import { appURL } from '@/platform/url-base';

import type { AudioInfo } from './engine';
import type { Loudness } from './loudness';
import type { PlayItem } from './types';

import { notify } from '../-ui/notice';
import { loudnessFromHeaders } from './loudness';
import { goodEnough, ORIGINAL, wantedKbps } from './song-size';

export const CROSSFADE_OPTIONS = [0, 2, 4, 6, 8, 10, 12] as const;
export const PREFETCH_OPTIONS = [0, 3, 5, 10] as const;

const KEY_CROSSFADE = 'ss-player:crossfade_sec';
const KEY_SMART_GAPLESS = 'ss-player:smart_gapless';
const KEY_PREFETCH = 'ss-player:prefetch_count';

const listeners = new Set<() => void>();
function emit() {
  for (const fn of listeners) fn();
}
function subscribe(fn: () => void) {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

export function getCrossfadeSeconds(): number {
  try {
    const raw = localStorage.getItem(KEY_CROSSFADE);
    if (raw === null) return 4;
    const n = Number(raw);
    return Number.isFinite(n) && n >= 0 && n <= 12 ? n : 4;
  } catch {
    return 4;
  }
}

export function setCrossfadeSeconds(sec: number) {
  try {
    localStorage.setItem(KEY_CROSSFADE, String(Math.max(0, Math.min(12, Math.round(sec)))));
  } catch {
    /* private mode */
  }
  emit();
}

export function getSmartGapless(): boolean {
  try {
    const raw = localStorage.getItem(KEY_SMART_GAPLESS);
    return raw === null ? true : raw === '1';
  } catch {
    return true;
  }
}

export function setSmartGapless(on: boolean) {
  try {
    localStorage.setItem(KEY_SMART_GAPLESS, on ? '1' : '0');
  } catch {
    /* private mode */
  }
  emit();
}

export function getPrefetchCount(): number {
  try {
    const raw = localStorage.getItem(KEY_PREFETCH);
    if (raw === null) return 5;
    const n = Number(raw);
    return Number.isFinite(n) && n >= 0 && n <= 10 ? n : 5;
  } catch {
    return 5;
  }
}

export function setPrefetchCount(count: number) {
  try {
    localStorage.setItem(KEY_PREFETCH, String(Math.max(0, Math.min(10, Math.round(count)))));
  } catch {
    /* private mode */
  }
  emit();
}

export function useCrossfadeSeconds(): number {
  return useSyncExternalStore(subscribe, getCrossfadeSeconds, () => 4);
}

export function useSmartGapless(): boolean {
  return useSyncExternalStore(subscribe, getSmartGapless, () => true);
}

export function usePrefetchCount(): number {
  return useSyncExternalStore(subscribe, getPrefetchCount, () => 5);
}

/** Smart album rule: pure gapless between consecutive tracks on the same album. */
export function shouldCrossfade(
  curr: PlayItem | null | undefined,
  next: PlayItem | null | undefined,
  crossfadeSec = getCrossfadeSeconds(),
  smartGapless = getSmartGapless(),
): boolean {
  if (crossfadeSec <= 0 || !curr || !next) return false;
  if (curr.type !== 'track' || next.type !== 'track') return false;
  if (curr.id === next.id) return false;
  if (smartGapless && curr.parentId && next.parentId && curr.parentId === next.parentId) {
    return false;
  }
  return true;
}

// ── Lookahead Track Blob Pre-Cache ───────────────────────────────────────────

const MAX_CACHED_BLOBS = 12;
// whole files held in page memory: hi-res flac runs 50-150 MB a track, and
// a count alone let the cache reach a gigabyte. a byte budget too, and one
// file over the per-track limit isn't kept (it streams as usual)
const MAX_CACHED_BYTES = 200 * 1024 * 1024;
const MAX_TRACK_BYTES = 80 * 1024 * 1024;

/** a song that's here before it's played, and what its answer said about it */
export interface AheadSong {
  url: string;
  blob: Blob;
  loudness: Loudness | null;
  /** what the file in the library is */
  audio: AudioInfo | null;
  /** the size of this copy: 0 is the file itself */
  kbps: number;
}
const ahead = new Map<string, AheadSong>();
const inflight = new Set<string>();

function cachedBytes(): number {
  let total = 0;
  for (const song of ahead.values()) total += song.blob.size;
  return total;
}

function drop(id: string) {
  const song = ahead.get(id);
  ahead.delete(id);
  if (song) URL.revokeObjectURL(song.url);
}

function evictOldest() {
  const oldest = ahead.keys().next().value;
  if (oldest === undefined) return false;
  drop(oldest);
  return true;
}

/** it's here, in the size this browser wants or better */
function here(id: string): AheadSong | null {
  const song = ahead.get(id);
  return song && goodEnough(song.kbps, wantedKbps()) ? song : null;
}

/** the browser says data is metered or saving: don't fetch ahead */
function savingData(): boolean {
  const c = (navigator as Navigator & { connection?: { saveData?: boolean } }).connection;
  return !!c?.saveData;
}

export function getCachedTrack(trackId: string): AheadSong | null {
  const hit = here(trackId);
  if (!hit) return null;
  // Refresh LRU order
  ahead.delete(trackId);
  ahead.set(trackId, hit);
  return hit;
}

export const getCachedTrackBlobUrl = (trackId: string): string | null =>
  getCachedTrack(trackId)?.url ?? null;

/** Pre-cached Blob object for Web Audio gapless decoding (same LRU budget as blobCache). */
export function getCachedTrackBlob(trackId: string): Blob | null {
  return here(trackId)?.blob ?? null;
}

/** a pre-cached song's loudness, when its bytes brought it */
export function getCachedTrackLoudness(trackId: string): Loudness | null {
  return ahead.get(trackId)?.loudness ?? null;
}

/**
 * a song's bytes as a browser plays them: one it can't (alac, aiff, wma)
 * comes converted (the server converts it once and keeps it), and any song in
 * the size picked for this browser
 */
export function browserTrackUrl(id: string): string {
  const kbps = wantedKbps();
  return appURL(
    `/api/player/stream/track/${encodeURIComponent(id)}?convert=1${kbps ? `&kbps=${kbps}` : ''}`,
  );
}

/** what the bytes said about themselves. an older server says nothing */
function factsFrom(h: Headers | undefined): Pick<AheadSong, 'loudness' | 'audio' | 'kbps'> {
  let audio: AudioInfo | null = null;
  try {
    audio = JSON.parse(h?.get('X-Song-Facts') ?? 'null') as AudioInfo | null;
  } catch {
    /* no facts, no chip */
  }
  return {
    loudness: h ? loudnessFromHeaders(h) : null,
    audio,
    kbps: Number(h?.get('X-Song-Kbps')) || ORIGINAL,
  };
}

const warmed = new Set<string>();

/**
 * nothing fetched ahead (pre-cache off, or saving data): still ask the
 * server to get the next song ready, so one it has to convert starts at
 * once. a HEAD: the server converts it if it must, no bytes come back
 */
function warmNext(items: readonly PlayItem[], currentIndex: number) {
  const next = items[currentIndex + 1];
  if (!next || next.type !== 'track' || next.missing || next.barred || warmed.has(next.id)) return;
  if (warmed.size > 500) warmed.clear();
  warmed.add(next.id);
  void fetch(browserTrackUrl(next.id), { method: 'HEAD', credentials: 'same-origin' }).catch(
    () => undefined,
  );
}

export function prefetchUpcomingTracks(items: readonly PlayItem[], currentIndex: number) {
  if (typeof window === 'undefined' || typeof fetch !== 'function') return;
  // a shared link's songs play from addresses made one at a time
  if (visiting()) return;
  const count = getPrefetchCount();
  if (currentIndex < 0) return;
  if (count <= 0 || savingData()) {
    warmNext(items, currentIndex);
    return;
  }
  const upcoming = items
    .slice(currentIndex + 1, currentIndex + 1 + count)
    .filter(
      (it) =>
        it.type === 'track' && !it.missing && !it.barred && !here(it.id) && !inflight.has(it.id),
    );

  for (const track of upcoming) {
    inflight.add(track.id);
    // converted when a browser can't play the file: the blob must be something it plays
    const url = browserTrackUrl(track.id);
    void fetch(url, { credentials: 'same-origin' })
      .then(async (res) => {
        if (!res.ok) return;
        const blob = await res.blob();
        if (blob.size > MAX_TRACK_BYTES) return;
        drop(track.id);
        ahead.set(track.id, {
          url: URL.createObjectURL(blob),
          blob,
          ...factsFrom(res.headers),
        });
        while (
          (ahead.size > MAX_CACHED_BLOBS || cachedBytes() > MAX_CACHED_BYTES) &&
          evictOldest()
        );
      })
      .catch(() => undefined)
      .finally(() => {
        inflight.delete(track.id);
      });
  }
}

/**
 * Spawns a detached fade-out clone of the currently playing audio element and
 * smoothly crossfades out (equal-power cosine curve) while ramping the primary
 * incoming deck in (equal-power sine curve).
 */
export interface CrossfadeLevels {
  /** the outgoing song's levelling (linear): its tail keeps the level it played at */
  outLevel?: number;
  /** the outgoing copy through web audio, levelled and equalized like the song
   *  on ``main``; null: it isn't, or it needn't be */
  levelOut?: (el: HTMLMediaElement, linear: number, main: HTMLMediaElement) => (() => void) | null;
  /** the incoming element's full volume, read as it fades in (it may change mid-fade) */
  inVolume?: () => number;
  /** the volume the old song fades from, read all the way through: a mute or
   *  the slider is heard at once */
  outVolume?: () => number;
  /** the fade is over */
  done?: () => void;
  /** DJ mode tempo ease: starts incoming deck at this playbackRate (0.94..1.06) and eases to 1.0 */
  tempoRatio?: number;
}

export function startEqualPowerCrossfade(
  primaryEl: HTMLMediaElement,
  durationSec: number,
  targetVolume: number,
  levels: CrossfadeLevels = {},
): () => void {
  if (typeof document === 'undefined' || durationSec <= 0) return () => undefined;
  const clampedVol = Math.max(0, Math.min(1, targetVolume));
  const outLevel = levels.outLevel ?? 1;
  const outEl = document.createElement('audio');
  onOutput(outEl, notify);
  outEl.src = primaryEl.currentSrc || primaryEl.src;
  outEl.currentTime = primaryEl.currentTime;
  outEl.playbackRate = primaryEl.playbackRate;
  // the tail plays at the level the song had: through web audio when the song
  // does, else turned down on the element
  const unwire = levels.levelOut?.(outEl, outLevel, primaryEl) ?? null;
  const outVolume = () =>
    Math.max(0, Math.min(1, levels.outVolume?.() ?? clampedVol)) *
    (unwire ? 1 : Math.min(1, outLevel));
  outEl.volume = outVolume();
  void outEl.play().catch(() => undefined);
  const inVolume = () => Math.max(0, Math.min(1, levels.inVolume?.() ?? clampedVol));

  primaryEl.volume = 0;
  const startTempo =
    levels.tempoRatio && Math.abs(levels.tempoRatio - 1) > 0.001
      ? Math.max(0.94, Math.min(1.06, levels.tempoRatio))
      : 1;
  if (startTempo !== 1) {
    primaryEl.playbackRate = startTempo;
  }
  const startedAt = Date.now();
  const totalMs = Math.max(400, durationSec * 1000);
  const release = () => {
    outEl.pause();
    outEl.removeAttribute('src');
    outEl.load();
    unwire?.();
    if (startTempo !== 1) primaryEl.playbackRate = 1;
  };
  const timer = window.setInterval(() => {
    const t = Math.min(1, (Date.now() - startedAt) / totalMs);
    const outGain = Math.cos((t * Math.PI) / 2);
    const inGain = Math.sin((t * Math.PI) / 2);
    outEl.volume = Math.max(0, Math.min(1, outGain * outVolume()));
    primaryEl.volume = Math.max(0, Math.min(1, inGain * inVolume()));
    if (startTempo !== 1) {
      primaryEl.playbackRate = startTempo + (1 - startTempo) * t;
    }
    if (t >= 1) {
      window.clearInterval(timer);
      release();
      levels.done?.();
    }
  }, 50);

  return () => {
    window.clearInterval(timer);
    release();
    primaryEl.volume = inVolume();
  };
}
