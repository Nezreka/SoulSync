/**
 * Charts (core/discovery/charts.py): a country's most played songs (Deezer's
 * own country charts) and albums (Apple), with how each moved since the day
 * before, days at #1, and whether you own it.
 */

import { queryOptions } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';

export type ChartKind = 'songs' | 'albums';
/** positive: up that many places. 'new' first time on the chart, 'back' re-entry */
export type ChartMove = number | 'new' | 'back' | null;

export interface ChartRow {
  rank: number;
  title: string;
  artist: string;
  album?: string | null;
  image?: string | null;
  deezer_id?: string | null;
  apple_id?: string | null;
  /** #2545: the song's real album on deezer; the apple feed has none */
  album_id?: string | null;
  /** deezer's explicit flag; null when the feed doesn't say */
  explicit?: boolean | null;
  owned: boolean | null;
  /** an owned song's library file, so play starts from the library */
  file_path?: string | null;
  move: ChartMove;
  peak: number;
  days_on_chart: number;
  days_at_1: number;
}

export interface ChartPayload {
  success: boolean;
  region: string;
  country: string;
  kind: ChartKind;
  rows: ChartRow[];
  day: string | null;
  source: 'deezer' | 'apple' | null;
  fetched_at: number | null;
  error?: string | null;
  refreshing: boolean;
  can_save: boolean;
}

export interface ChartRegion {
  code: string;
  name: string;
  deezer: boolean;
}

export const CHARTS_KEY = ['charts'] as const;

/** one chart. refresh asks the server to fetch it now (the try again button) */
export function fetchChart(kind: ChartKind, region?: string, refresh = false) {
  return readJson<ChartPayload>(
    apiClient.get('discover/charts', {
      searchParams: { kind, ...(region ? { region } : {}), ...(refresh ? { refresh: '1' } : {}) },
      // a cold chart is held up to 4 s server side while it's fetched
      timeout: 20_000,
    }),
  );
}

/** each country and kind is its own entry, so switching back is instant and
 *  a new one never shows the last one's list under its name */
export const chartQuery = (kind: ChartKind, region?: string) =>
  queryOptions({
    queryKey: [...CHARTS_KEY, kind, region ?? 'mine'],
    queryFn: () => fetchChart(kind, region),
    // still fetching: ask again soon, sooner while there's nothing to show
    refetchInterval: (q) =>
      q.state.data?.refreshing ? (q.state.data.rows?.length ? 8_000 : 2_000) : false,
    staleTime: 5 * 60_000,
  });

export const regionsQuery = () =>
  queryOptions({
    queryKey: [...CHARTS_KEY, 'regions'],
    queryFn: () =>
      readJson<{ success: boolean; regions: ChartRegion[]; region: string }>(
        apiClient.get('discover/charts/regions'),
      ),
    staleTime: 60 * 60_000,
  });

export function setChartRegion(region: string) {
  return readJson<{ success: boolean; region?: string; error?: string }>(
    apiClient.put('discover/charts/region', { json: { region } }),
  );
}

export function keepChart(region: string) {
  return readJson<{ success: boolean; playlist_id?: number; error?: string }>(
    apiClient.post('discover/charts/save', { json: { region } }),
  );
}

/** "▲ 3", "▼ 2", "New", "Back", or "" for no change / first day */
export function moveLabel(move: ChartMove): string {
  if (move === 'new') return 'New';
  if (move === 'back') return 'Back';
  if (typeof move !== 'number' || move === 0) return '';
  return move > 0 ? `▲ ${move}` : `▼ ${-move}`;
}

export function moveTone(move: ChartMove): 'up' | 'down' | 'new' | 'same' {
  if (move === 'new' || move === 'back') return 'new';
  if (typeof move !== 'number' || move === 0) return 'same';
  return move > 0 ? 'up' : 'down';
}
