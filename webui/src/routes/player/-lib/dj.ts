/** the DJ's half on the server (core/player/dj.py): what it can do, and the songs it picks */

import { apiClient } from '@/app/api-client';

import type { DjGot, DjServer } from '../-engine/dj';
import type { DjMode } from '../-engine/dj-book';

import { radioItem, type RadioTrack } from './radio';

/** a song nobody has listened to yet is analysed first */
const PATIENCE = 30_000;

interface Answer {
  picks: { at: number; mode?: string; track: RadioTrack }[];
  planned: number;
  message?: string | null;
}

export const djServer: DjServer = {
  modes: async () =>
    (await apiClient.get('player/music/dj').json<{ modes: DjMode[] }>()).modes ?? [],

  songs: async (ask): Promise<DjGot> => {
    const got = await apiClient
      .get(`player/music/dj/${ask.mode}`, {
        timeout: PATIENCE,
        searchParams: {
          queue: ask.queue.join(','),
          ...(ask.last ? { last: 1 } : {}),
          ...(ask.start == null ? {} : { start: ask.start }),
          ...(ask.count ? { count: ask.count } : {}),
          recent: ask.recent.join(','),
          exclude: ask.exclude.join(','),
        },
      })
      .json<Answer>();
    return {
      picks: (got.picks ?? []).map((p) => ({
        at: p.at,
        mode: p.mode ?? ask.mode,
        song: p.track.track_id,
        track: radioItem(p.track),
      })),
      planned: got.planned ?? 0,
      message: got.message,
    };
  },
};
