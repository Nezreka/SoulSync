/**
 * Charts (core/discovery/charts.py): a country's most played songs (Deezer's
 * own country charts) and albums (Apple), with how each moved since the day
 * before, days at #1, and whether you own it.
 */

import { keepPreviousData, queryOptions } from '@tanstack/react-query';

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
  owned: boolean | null;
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

export const chartQuery = (kind: ChartKind, region?: string) =>
  queryOptions({
    queryKey: [...CHARTS_KEY, kind, region ?? 'mine'],
    queryFn: () =>
      readJson<ChartPayload>(
        apiClient.get('discover/charts', { searchParams: { kind, ...(region ? { region } : {}) } }),
      ),
    placeholderData: keepPreviousData,
    // a chart that's being fetched is asked again shortly; a fresh one stays
    refetchInterval: (q) => (q.state.data?.refreshing ? 8_000 : false),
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
