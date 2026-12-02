/**
 * Music news (core/discovery/news.py): stories from music sites' feeds, and
 * the ones about your artists. The server's news worker fetches; these only
 * read what it stored, and an admin manages the feeds.
 */

import { keepPreviousData, queryOptions } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';

export type NewsMode = 'for-you' | 'top';
export type NewsReason = 'watchlist' | 'played' | 'library';

export interface NewsArtist {
  name: string;
  artist_id?: number | null;
  reason: NewsReason | string;
  spotify_artist_id?: string;
  deezer_artist_id?: string;
  itunes_artist_id?: string;
}

export interface NewsStory {
  id: number;
  title: string;
  link: string;
  summary: string;
  image: string | null;
  published: string | null;
  source: { id: number; name: string; group: string };
  artists: NewsArtist[];
  saved?: boolean;
}

export interface NewsGroup {
  id: string;
  label: string;
  feeds: number;
}

export interface NewsPayload {
  success: boolean;
  mode: NewsMode;
  group: string;
  stories: NewsStory[];
  has_more: boolean;
  groups: NewsGroup[];
  failing: string[];
  enabled: boolean;
  refreshing: boolean;
  last_run: string | null;
  admin: boolean;
}

export interface NewsFeed {
  id: number;
  url: string;
  name: string;
  group: string;
  group_label: string;
  enabled: boolean;
  builtin: boolean;
  state: 'ok' | 'failing' | 'off' | 'waiting';
  fails: number;
  error: string | null;
  checked_at: string | null;
  ok_at: string | null;
  stories: number;
}

export interface NewsFeedsPayload {
  success: boolean;
  feeds: NewsFeed[];
  groups: { id: string; label: string; feeds: number; enabled: number }[];
  all_groups: { id: string; label: string }[];
  enabled: boolean;
  refreshing: boolean;
  last_run: string | null;
}

export const NEWS_KEY = ['news'] as const;
export const NEWS_PAGE = 30;

export const newsQuery = (mode: NewsMode, group: string, limit: number = NEWS_PAGE) =>
  queryOptions({
    queryKey: [...NEWS_KEY, 'stories', mode, group, limit],
    queryFn: () =>
      readJson<NewsPayload>(
        apiClient.get('discover/news', {
          searchParams: { mode, limit, ...(group ? { group } : {}) },
        }),
      ),
    placeholderData: keepPreviousData,
    // the worker is fetching: look again shortly for what it found
    refetchInterval: (q) => (q.state.data?.refreshing ? 6_000 : false),
    staleTime: 2 * 60_000,
  });

export const feedsQuery = () =>
  queryOptions({
    queryKey: [...NEWS_KEY, 'feeds'],
    queryFn: () => readJson<NewsFeedsPayload>(apiClient.get('discover/news/feeds')),
    refetchInterval: (q) => (q.state.data?.refreshing ? 5_000 : false),
  });

export function saveStory(id: number) {
  return readJson<{ success: boolean }>(apiClient.post(`discover/news/${id}/save`));
}

export function addFeed(body: { url: string; name?: string; group?: string }) {
  return readJson<{ success: boolean; feed?: NewsFeed; error?: string }>(
    apiClient.post('discover/news/feeds', { json: body }),
  );
}

export function setFeedEnabled(id: number, enabled: boolean) {
  return readJson<{ success: boolean }>(
    apiClient.put(`discover/news/feeds/${id}`, { json: { enabled } }),
  );
}

export function removeFeed(id: number) {
  return readJson<{ success: boolean }>(apiClient.delete(`discover/news/feeds/${id}`));
}

export function setGroupEnabled(group: string, enabled: boolean) {
  return readJson<{ success: boolean; changed: number }>(
    apiClient.put(`discover/news/groups/${encodeURIComponent(group)}`, { json: { enabled } }),
  );
}

export function setNewsEnabled(enabled: boolean) {
  return readJson<{ success: boolean; enabled: boolean }>(
    apiClient.put('discover/news/settings', { json: { enabled } }),
  );
}

export function refreshNews() {
  return readJson<{ success: boolean; started: boolean }>(apiClient.post('discover/news/refresh'));
}

/** "12 min ago", "3 h ago", "2 days ago" */
export function ago(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return '';
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return '';
  const mins = Math.round((now - t) / 60_000);
  if (mins < 2) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  const h = Math.round(mins / 60);
  if (h < 24) return `${h} h ago`;
  const d = Math.round(h / 24);
  return d === 1 ? 'yesterday' : `${d} days ago`;
}

const REASON: Record<string, string> = {
  watchlist: 'On your Watchlist',
  played: 'You play them a lot',
  library: 'In your library',
};

export function reasonLabel(reason: string): string {
  return REASON[reason] ?? '';
}

/** "Showing cached stories from Pitchfork and NME" - a failing feed never blanks the page */
export function failingLine(names: string[]): string {
  if (!names.length) return '';
  const who =
    names.length === 1
      ? names[0]
      : names.length <= 3
        ? `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`
        : `${names.length} feeds`;
  return `${who} didn't answer last time. Showing cached stories.`;
}

/** tell this profile when an artist on its watchlist is in the news */
export function fetchNewsNotify(): Promise<{ on: boolean }> {
  return readJson<{ on?: boolean }>(apiClient.get('discover/news/notify')).then((r) => ({
    on: Boolean(r.on),
  }));
}

export function setNewsNotify(on: boolean): Promise<{ on: boolean }> {
  return readJson<{ on?: boolean }>(apiClient.put('discover/news/notify', { json: { on } })).then(
    (r) => ({
      on: Boolean(r.on),
    }),
  );
}
