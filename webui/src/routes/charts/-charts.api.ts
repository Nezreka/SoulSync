/**
 * Charts (core/discovery/charts.py): a country's most played songs (Deezer's
 * own country charts) and albums (Apple), with how each moved since the day
 * before, days at #1, and whether you own it.
 */

import { queryOptions } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';
import { getLanguage, t as i18nT } from '@/i18n';

export const WORLD = 'world';

/** The country's name in the interface language: 'US' → «США».
 *
 * The server sends the region code beside its English name, and Intl knows
 * every region — the English name is only the fallback for a code it cannot
 * place (or a pack folder that is not a locale tag). "world" is no country,
 * and reads after "Top in". */
export function countryName(code: string | undefined, fallback: string): string {
  if (!code) return fallback;
  if (code === WORLD) return i18nT('charts.page.theWorld', { defaultValue: 'the world' });
  const language = getLanguage();
  const locale = language && language !== 'en' ? language : 'en-US';
  try {
    return new Intl.DisplayNames([locale], { type: 'region' }).of(code.toUpperCase()) ?? fallback;
  } catch {
    return fallback;
  }
}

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
  /** itunes: what sells there, the only list by country and style */
  source: 'deezer' | 'apple' | 'itunes' | null;
  fetched_at: number | null;
  error?: string | null;
  refreshing: boolean;
  can_save: boolean;
}

export interface ChartStyle {
  id: string;
  name: string;
}

export interface ChartRegion {
  code: string;
  name: string;
  deezer: boolean;
}

export const CHARTS_KEY = ['charts'] as const;

/** one chart. refresh asks the server to fetch it now (the try again button) */
export function fetchChart(kind: ChartKind, region?: string, style?: string, refresh = false) {
  return readJson<ChartPayload>(
    apiClient.get('discover/charts', {
      searchParams: {
        kind,
        ...(region ? { region } : {}),
        ...(style ? { style } : {}),
        ...(refresh ? { refresh: '1' } : {}),
      },
      // a cold chart is held up to 4 s server side while it's fetched
      timeout: 20_000,
    }),
  );
}

/** each country, kind and style is its own entry, so switching back is instant and
 *  a new one never shows the last one's list under its name */
export const chartQuery = (kind: ChartKind, region?: string, style?: string) =>
  queryOptions({
    queryKey: [...CHARTS_KEY, kind, region ?? 'mine', style ?? ''],
    queryFn: () => fetchChart(kind, region, style),
    // still fetching: ask again soon, sooner while there's nothing to show
    refetchInterval: (q) =>
      q.state.data?.refreshing ? (q.state.data.rows?.length ? 8_000 : 2_000) : false,
    staleTime: 5 * 60_000,
  });

export const regionsQuery = () =>
  queryOptions({
    queryKey: [...CHARTS_KEY, 'regions'],
    queryFn: () =>
      readJson<{
        success: boolean;
        regions: ChartRegion[];
        styles?: ChartStyle[];
        region: string;
      }>(apiClient.get('discover/charts/regions')),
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
  if (move === 'new') return i18nT('charts.row.labelNew', { defaultValue: 'New' });
  if (move === 'back') return i18nT('charts.row.labelBack', { defaultValue: 'Back' });
  if (typeof move !== 'number' || move === 0) return '';
  return move > 0
    ? i18nT('charts.row.labelUp', { move, defaultValue: '▲ {{move}}' })
    : i18nT('charts.row.labelDown', { move: -move, defaultValue: '▼ {{move}}' });
}

export function moveTone(move: ChartMove): 'up' | 'down' | 'new' | 'same' {
  if (move === 'new' || move === 'back') return 'new';
  if (typeof move !== 'number' || move === 0) return 'same';
  return move > 0 ? 'up' : 'down';
}
