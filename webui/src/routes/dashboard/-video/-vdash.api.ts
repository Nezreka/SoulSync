/**
 * The video dashboard's reads. Every band hydrates on its own, so one slow
 * endpoint never holds the page, and a failed one renders nothing rather
 * than a broken band.
 */

import { queryOptions } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';

import type {
  ActiveDownload,
  ContinueItem,
  Coverage,
  ScanStatus,
  VideoDashboardStats,
} from './-vdash.model';

import { DL_POLL_ACTIVE_MS, DL_POLL_IDLE_MS, inFlight } from './-vdash.model';

export const VDASH_KEY = ['video-dashboard'] as const;

export function statsQuery() {
  return queryOptions({
    queryKey: [...VDASH_KEY, 'stats'] as const,
    queryFn: () =>
      readJson<VideoDashboardStats>(apiClient.get('video/dashboard', { timeout: 30_000 })),
    refetchOnWindowFocus: true,
  });
}

/** the one band that changes while you are not looking (you watched
 * something on the TV), so it re-reads on focus */
export function continueQuery() {
  return queryOptions({
    queryKey: [...VDASH_KEY, 'continue'] as const,
    queryFn: async () =>
      (
        await readJson<{ items?: ContinueItem[] }>(
          apiClient.get('video/dashboard/continue-watching'),
        )
      ).items ?? [],
    refetchOnWindowFocus: true,
  });
}

/** fast while something moves, slow when idle. the downloads page is the
 * primary surface, so this never polls faster than it does. */
export function downloadsQuery() {
  return queryOptions({
    queryKey: [...VDASH_KEY, 'downloads'] as const,
    queryFn: async () =>
      (await readJson<{ downloads?: ActiveDownload[] }>(apiClient.get('video/downloads/active')))
        .downloads ?? [],
    refetchInterval: (q) => (inFlight(q.state.data).length ? DL_POLL_ACTIVE_MS : DL_POLL_IDLE_MS),
  });
}

/** a small poster: the proxy takes ?w=, a tmdb url has its size in the path */
function tilePoster(url: string): string {
  if (url.includes('/api/video/poster/')) return `${url}${url.includes('?') ? '&' : '?'}w=185`;
  if (url.includes('image.tmdb.org')) return url.replace(/\/t\/p\/[^/]+\//, '/t/p/w185/');
  return url;
}

/** What a count is made of: its posters and its parts. */
export interface TileFacts {
  posters: string[];
  /** watchlist: show / person / studio. wishlist: movie / episode / show.
   *  + anime (and the wishlist's anime_episode) while an anime library is
   *  usable, which show / episode then leave out */
  counts: Record<string, number>;
}

/** What the two count tiles are made of: the newest shows (and anime, while
 * an anime library is usable) on the watchlist and the newest movies on the
 * wishlist as posters, and how each total splits (both lists answer their
 * counts with any page). Extra, so a failed read is an empty answer and the
 * tiles show their numbers alone. */
export function tilePostersQuery() {
  const posters = async (path: string): Promise<TileFacts> => {
    try {
      const data = await readJson<{
        items?: { poster_url?: string | null }[];
        counts?: Record<string, number>;
      }>(apiClient.get(path, { searchParams: { sort: 'added', limit: 12 } }));
      return {
        posters: (data.items ?? [])
          .map((item) => item.poster_url)
          .filter((url): url is string => typeof url === 'string' && url.length > 0)
          .slice(0, 5)
          .map(tilePoster),
        counts: data.counts ?? {},
      };
    } catch {
      return { posters: [], counts: {} };
    }
  };
  return queryOptions({
    queryKey: [...VDASH_KEY, 'tile-posters'] as const,
    queryFn: async () => {
      const [shows, wishlist] = await Promise.all([
        posters('video/watchlist?kind=show'),
        posters('video/wishlist?kind=movie'),
      ]);
      // the counts say whether there is an anime side; only then ask for it
      if (typeof shows.counts.anime !== 'number') return { watchlist: shows, wishlist };
      const anime = await posters('video/watchlist?kind=anime');
      const mixed: string[] = [];
      for (let n = 0; n < Math.max(shows.posters.length, anime.posters.length); n += 1) {
        if (shows.posters[n]) mixed.push(shows.posters[n]);
        if (anime.posters[n]) mixed.push(anime.posters[n]);
      }
      return { watchlist: { ...shows, posters: mixed.slice(0, 5) }, wishlist };
    },
    staleTime: 60_000,
  });
}

export function scanQuery() {
  return queryOptions({
    queryKey: [...VDASH_KEY, 'scan'] as const,
    queryFn: () => readJson<ScanStatus>(apiClient.get('video/scan/status')),
  });
}

/** open issues, for everyone */
export function issuesQuery() {
  return queryOptions({
    queryKey: [...VDASH_KEY, 'issues'] as const,
    queryFn: async () =>
      (await readJson<{ counts?: { open?: number } }>(apiClient.get('video/issues/counts'))).counts
        ?.open ?? 0,
    retry: false,
  });
}

/** pending maintenance findings. admin only: a 403 just leaves the tile out */
export function findingsQuery(isAdmin: boolean) {
  return queryOptions({
    queryKey: [...VDASH_KEY, 'findings', isAdmin] as const,
    queryFn: async () =>
      isAdmin
        ? ((await readJson<{ pending?: number }>(apiClient.get('video/repair/findings/counts')))
            .pending ?? 0)
        : 0,
    retry: false,
  });
}

export function coverageQuery() {
  return queryOptions({
    queryKey: [...VDASH_KEY, 'coverage'] as const,
    queryFn: () => readJson<Coverage>(apiClient.get('video/enrichment/coverage')),
    staleTime: 10 * 60_000,
  });
}
