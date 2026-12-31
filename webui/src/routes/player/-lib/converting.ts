/**
 * the server's converting, for admins: how many videos at once, the GPU on,
 * off or auto, what it found, the test button, and the cache of songs
 * converted for browsers (alac, aiff, wma).
 * /api/player/converting/settings, /test and /song-cache/clear (api/player_stream.py).
 */

import { queryOptions } from '@tanstack/react-query';
import { HTTPError } from 'ky';

import { apiClient } from '@/app/api-client';

export type GpuMode =
  | 'auto'
  | 'off'
  | 'nvenc'
  | 'qsv'
  | 'vaapi'
  | 'videotoolbox'
  | 'amf'
  | 'v4l2m2m';

export interface ConvertingTried {
  key: string;
  label: string;
  works: boolean;
  reason: string;
  device: string | null;
  low_power: boolean;
}

export interface ConvertingTest {
  ok: boolean;
  label?: string;
  hw_decode?: boolean;
  seconds?: number;
  reason?: string;
  note?: string;
}

/** songs converted for browsers, kept so they play at once next time */
export interface SongCache {
  bytes: number;
  songs: number;
  gb: number;
  gb_range: [number, number];
}

export interface ConvertingStatus {
  slots: number;
  gpu: GpuMode;
  device: string;
  /** converting a 4K file for a screen that can't play it: ask first, allow, never */
  four_k?: 'ask' | 'allow' | 'never';
  /** max video bitrate (Mbps) for remote non-LAN viewers; 0 = unlimited */
  remote_bitrate_mbps?: number;
  /** a sleeping drive starts when a title's page opens */
  wake_drives?: boolean;
  slots_range: [number, number];
  modes: GpuMode[];
  ffmpeg: boolean;
  in_use: number | null;
  using: { key: string; label: string; device: string | null };
  tried: ConvertingTried[];
  broken: { key: string; label: string; reason: string }[];
  decode_cpu: { key: string; codec: string; bit_depth: number; reason: string }[];
  last_fallback: { at: number; backend: string; what: string; reason: string } | null;
  devices: string[];
  test?: ConvertingTest;
  song_cache?: SongCache;
  cleared?: number;
}

export const GPU_NAMES: Record<GpuMode, string> = {
  auto: 'Auto',
  off: 'Off (CPU)',
  nvenc: 'NVIDIA',
  qsv: 'Intel Quick Sync',
  vaapi: 'VA-API',
  videotoolbox: 'Apple',
  amf: 'AMD AMF',
  v4l2m2m: 'Raspberry Pi',
};

export const convertingKey = ['player', 'converting'] as const;

async function call<T>(run: () => Promise<T>, fallback: string): Promise<T> {
  try {
    return await run();
  } catch (error) {
    if (error instanceof HTTPError) {
      let words = '';
      try {
        const body = (await error.response.clone().json()) as { message?: unknown };
        words = typeof body.message === 'string' ? body.message : '';
      } catch {
        words = '';
      }
      throw new Error(words || fallback, { cause: error });
    }
    throw error;
  }
}

export const convertingQuery = () =>
  queryOptions({
    queryKey: convertingKey,
    queryFn: () =>
      call(
        () => apiClient.get('player/converting/settings').json<ConvertingStatus>(),
        "Couldn't load the converting settings.",
      ),
    staleTime: 30_000,
  });

export function saveConverting(
  changes: Partial<
    Pick<
      ConvertingStatus,
      'slots' | 'gpu' | 'device' | 'four_k' | 'remote_bitrate_mbps' | 'wake_drives'
    >
  > & {
    song_cache_gb?: number;
  },
) {
  return call(
    () => apiClient.put('player/converting/settings', { json: changes }).json<ConvertingStatus>(),
    "Couldn't save that setting.",
  );
}

export function clearSongCache() {
  return call(
    () => apiClient.post('player/converting/song-cache/clear').json<ConvertingStatus>(),
    "Couldn't empty the song cache.",
  );
}

export function testGpu() {
  return call(
    () => apiClient.post('player/converting/test', { timeout: 120_000 }).json<ConvertingStatus>(),
    "Couldn't run the test.",
  );
}
