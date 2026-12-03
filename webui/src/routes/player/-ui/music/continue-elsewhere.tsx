/**
 * "Continue from <device>": the newest music queue another device of yours
 * left (a phone app, a car, another browser), picked up here at the same
 * song and spot (api/player_queue.py). hidden while this one plays music,
 * and once dismissed for that queue.
 */

import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import type { PlayItem } from '../../-engine/types';

import { fetchElsewhere, type ElsewhereQueue } from '../../-engine/queue-sync';
import { albumArtwork } from '../../-lib/images';
import { getEngine, usePlayer } from '../playback/use-player';
import c from './continue-elsewhere.module.css';

const DISMISSED = 'ss_continue_dismissed';

/** the queue's songs as the player plays them (like an artist's queue) */
export function queueItems(q: ElsewhereQueue): PlayItem[] {
  return q.rows.map((r) => ({
    type: 'track' as const,
    id: String(r.track_id),
    title: r.track_title,
    subtitle: r.artist_name ?? undefined,
    artwork: albumArtwork(r.album_id),
    href: `/player/music/album/${r.album_id}`,
    duration: r.duration ? r.duration / 1000 : null,
    parentId: String(r.album_id),
    parentTitle: r.album_title ?? undefined,
  }));
}

function dismissedKey(q: ElsewhereQueue): string {
  return `${q.device}|${q.changed_at}`;
}

export function ContinueElsewhere() {
  const state = usePlayer();
  const q = useQuery({
    queryKey: ['player', 'queue', 'elsewhere'],
    queryFn: fetchElsewhere,
    staleTime: 30_000,
    refetchOnWindowFocus: true,
  });
  const [dismissed, setDismissed] = useState(() => {
    try {
      return sessionStorage.getItem(DISMISSED) ?? '';
    } catch {
      return '';
    }
  });
  const queue = q.data;
  const playingMusic = state.item?.type === 'track' && state.status !== 'idle';
  if (!queue || !queue.rows.length || playingMusic || dismissed === dismissedKey(queue))
    return null;
  const now = queue.rows[queue.index] ?? queue.rows[0];
  return (
    <section className={c.card} aria-label={`Continue from ${queue.device}`}>
      <div className={c.text}>
        <span className={c.kicker}>Continue from {queue.device}</span>
        <span className={c.song}>
          {now.track_title}
          {now.artist_name ? <span className={c.artist}> · {now.artist_name}</span> : null}
        </span>
        <span className={c.more}>
          {queue.rows.length === 1 ? '1 song' : `${queue.rows.length} songs`} in its queue
        </span>
      </div>
      <div className={c.actions}>
        <button
          type="button"
          className={c.play}
          data-nav
          onClick={() =>
            getEngine().playItems(queueItems(queue), queue.index, {
              startAt: queue.position_ms / 1000,
            })
          }
        >
          Continue here
        </button>
        <button
          type="button"
          className={c.dismiss}
          aria-label="Not now"
          data-nav
          onClick={() => {
            const key = dismissedKey(queue);
            setDismissed(key);
            try {
              sessionStorage.setItem(DISMISSED, key);
            } catch {
              /* private mode: dismissed for this view only */
            }
          }}
        >
          Not now
        </button>
      </div>
    </section>
  );
}
