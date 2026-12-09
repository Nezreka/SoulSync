/**
 * the episode list's Play buttons (#2525): a season plays its first
 * unwatched episode in soulsync's player, an episode plays itself. they show
 * once the server says this profile can play the show (/api/player/playable:
 * a file on disk, tv on, the rating cap and hidden libraries).
 */

import { useEffect, useState } from 'react';

declare global {
  interface Window {
    VideoPlay?: { go?: (href: string) => void };
  }
}

const known = new Map<number, { play: boolean; at: number }>();
const asking = new Map<number, Promise<boolean>>();
const CACHE_MS = 60_000;

export function seasonHref(showId: number, season: number): string {
  return `/player/tv/${showId}?play=1&season=${season}`;
}

export function episodeHref(showId: number, episodeId: number): string {
  return `/player/tv/${showId}/episode/${episodeId}?play=1`;
}

/** open the player in the app (the manager's router), else a full load */
export function openInPlayer(href: string) {
  if (window.VideoPlay?.go) window.VideoPlay.go(href);
  else window.location.assign(href);
}

export async function showPlayable(showId: number): Promise<boolean> {
  const hit = known.get(showId);
  if (hit && Date.now() - hit.at < CACHE_MS) return hit.play;
  const inFlight = asking.get(showId);
  if (inFlight) return inFlight;
  const ask = fetch('/api/player/playable', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ shows: [showId] }),
  })
    .then((r) => (r.ok ? r.json() : null))
    .then((d: { success?: boolean; shows?: number[] } | null) => {
      if (!d || d.success !== true) return false; // not remembered: asked again next time
      const play = (d.shows ?? []).map(Number).includes(showId);
      known.set(showId, { play, at: Date.now() });
      return play;
    })
    .catch(() => false)
    .finally(() => asking.delete(showId));
  asking.set(showId, ask);
  return ask;
}

/** forget the answers (tests, a profile switch) */
export function resetPlayable() {
  known.clear();
  asking.clear();
}

/** may this profile play the show here: false until the server says so */
export function useShowPlayable(showId: number | null): boolean {
  const [play, setPlay] = useState(false);
  useEffect(() => {
    let live = true;
    setPlay(false);
    if (showId == null) return;
    void showPlayable(showId).then((ok) => {
      if (live) setPlay(ok);
    });
    return () => {
      live = false;
    };
  }, [showId]);
  return play;
}
