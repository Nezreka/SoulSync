/**
 * when a video ends with nothing after it, the player goes back to the
 * item's page instead of sitting on the last frame:
 *   * an episode: its show, on that episode's season, that episode open
 *   * a movie: its movie page
 *   * a youtube video: its channel, opened on that video (there's no page
 *     for a video on its own)
 * the guide, trailers, home videos and anything without a page just close,
 * which leaves you where you opened it. the same rule runs on the android
 * app (VideoEndReturn.kt) and the roku (pbEndReturn in playerlogic.brs).
 */

import { apiClient } from '@/app/api-client';

import type { PlayItem } from '../-engine/types';

import { youtubeVideoHref } from './rails';

/** the end screen waits this long (any touch stops it) so the stars and watch again stay reachable */
export const RETURN_AFTER_S = 10;

export interface EpisodeContext {
  show_id: number | null;
  season_number: number | null;
  episode_number: number | null;
}

/** where an ended item goes back to, or null to just close */
export function endReturnHref(
  item: PlayItem | null | undefined,
  live: boolean,
  episode?: EpisodeContext | null,
): string | null {
  if (!item || live) return null;
  if (item.type === 'movie') return `/player/movies/${encodeURIComponent(item.id)}`;
  if (item.type === 'youtube') return youtubeVideoHref(item.id, item.parentId) ?? null;
  if (item.type === 'episode') {
    const show = episode?.show_id ?? (item.parentId ? Number(item.parentId) : null);
    if (!show || !Number.isFinite(show)) return null;
    const params = new URLSearchParams();
    if (episode?.season_number != null) params.set('season', String(episode.season_number));
    if (episode?.season_number != null && episode.episode_number != null)
      params.set('episode', String(episode.episode_number));
    const q = params.toString();
    return `/player/tv/${show}${q ? `?${q}` : ''}`;
  }
  return null;
}

/**
 * is the page you're on already where it goes back to (the show, or one of
 * its episodes' pages under it)? then it replaces that page, so Back goes
 * where you were before, not to the same show twice
 */
export function sameEndPage(here: string, href: string): boolean {
  const path = href.split('?')[0];
  return here === path || here.startsWith(`${path}/`);
}

/** the show, season and number of an episode (the server knows; up-next rows don't carry them) */
export async function fetchEpisodeContext(id: string): Promise<EpisodeContext | null> {
  try {
    const body = await apiClient
      .get(`player/episode/${encodeURIComponent(id)}/context`)
      .json<EpisodeContext & { success?: boolean }>();
    return body.success === false ? null : body;
  } catch {
    return null;
  }
}
