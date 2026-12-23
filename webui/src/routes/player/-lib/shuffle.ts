/**
 * shuffle over more songs than a queue holds: the whole library, or everything
 * by an artist. the server hands them out a batch at a time
 * (/api/library/v2/songs/shuffle?after=), each once, and the engine asks for
 * the next as the queue runs low. every song played: another round starts.
 */
import { apiClient } from '@/app/api-client';

import type { SongSource } from '../-engine/queue';
import type { PlayItem } from '../-engine/types';
import type { LibSong } from '../-player.types';

import { songItems } from './play-items';

/** songs a shuffle starts with, and how many it goes on with */
export const SHUFFLE_FIRST = 100;
const SHUFFLE_MORE = 50;

export interface ShuffleBatch {
  items: PlayItem[];
  source: SongSource;
}

async function batch(from: Pick<SongSource, 'view'> & Partial<SongSource>, count: number) {
  const answer = await apiClient
    .get('library/v2/songs/shuffle', {
      searchParams: {
        ...from.view,
        count,
        after: from.after ?? '0',
        ...(from.after && from.seed ? { seed: from.seed } : {}),
      },
    })
    .json<{ songs?: LibSong[]; seed?: string; next?: string | null }>();
  return {
    items: songItems(answer.songs ?? []),
    source: { view: from.view, seed: answer.seed ?? '', after: answer.next ?? null },
  };
}

export const startShuffle = (view: Record<string, string> = {}): Promise<ShuffleBatch> =>
  batch({ view }, SHUFFLE_FIRST);

/** the songs after those. an empty answer: there are none at all any more */
export async function moreShuffled(from: SongSource): Promise<ShuffleBatch> {
  const next = await batch(from, SHUFFLE_MORE);
  // the round had ended on the last song it gave
  if (!next.items.length && from.after) return batch({ view: from.view }, SHUFFLE_MORE);
  return next;
}
