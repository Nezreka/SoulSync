import { useEffect, useRef } from 'react';

import type { DetailSeason } from '../-player.types';

/**
 * `?play=1` on a movie, show or episode page: the manager's Play button
 * (#2525) lands here and the title starts as soon as the page can play it.
 * it plays once; the flag comes off the url, so back or a reload shows the
 * page without starting it again.
 */

export function playSearch(search: Record<string, unknown>): { play?: true } {
  const v = search.play;
  return v === 1 || v === '1' || v === true || v === 'true' ? { play: true } : {};
}

/** the url without its play flag, everything else kept */
export function withoutPlay(href: string): string {
  const url = new URL(href, 'http://x');
  url.searchParams.delete('play');
  const q = url.searchParams.toString();
  return url.pathname + (q ? `?${q}` : '') + url.hash;
}

/**
 * run ``play`` once, when ``wanted`` and the page has something to play
 * (``play`` defined). ``settled``: the page knows it can't (no file, not
 * this profile's), so the flag goes without playing.
 */
export function usePlayOnArrival(
  wanted: boolean | undefined,
  play: (() => void) | undefined,
  settled = false,
) {
  const done = useRef(false);
  useEffect(() => {
    if (!wanted || done.current) return;
    if (!play && !settled) return;
    done.current = true;
    if (typeof window !== 'undefined') {
      const here = window.location.pathname + window.location.search + window.location.hash;
      window.history.replaceState(window.history.state, '', withoutPlay(here));
    }
    play?.();
  }, [wanted, play, settled]);
}

/** the episode the manager's Play starts (#2525): in ``season``, its first
 * unwatched owned one (else its first owned one); without, the one up next,
 * else the first owned one */
export function arrivalEpisode(
  seasons: readonly DetailSeason[],
  season: number | undefined,
  upNext: number | undefined,
): number | undefined {
  const owned = (list: DetailSeason['episodes']) =>
    list.filter((e) => e.owned !== false).sort((a, b) => a.episode_number - b.episode_number);
  if (season !== undefined) {
    const eps = owned(seasons.find((x) => x.season_number === season)?.episodes ?? []);
    return (eps.find((e) => !e.watched) ?? eps[0])?.id;
  }
  if (upNext !== undefined) return upNext;
  for (const x of seasons) {
    const first = owned(x.episodes)[0];
    if (first) return first.id;
  }
  return undefined;
}
