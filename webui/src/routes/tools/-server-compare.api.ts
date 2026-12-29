/**
 * Tools > Server Comparison (api/library_reconcile.py, #2722 #2723).
 *
 * Both sides' counts with when each was measured, a census of the server's
 * tracks, the tracks on each side with no link, and linking the ones that
 * are the same file. Admin only.
 */

import { t as i18nT } from '@/i18n';

export interface SideCounts {
  measured_at?: string;
  artists?: number;
  albums?: number;
  tracks?: number;
  tracks_with_file?: number;
  tracks_linked?: number;
  tracks_unlinked?: number;
  /** the server couldn't give these: shown as unknown, never 0 */
  unavailable?: string[];
  error?: string;
  detail_error?: string;
}

export interface CompareSnapshot {
  at: string;
  server: string;
  /** manual, or deep_before / deep_after / full_before / full_after */
  kind: string;
  soulsync: SideCounts;
  server_side: SideCounts | null;
}

export interface CensusStatus {
  census: { finished_at: string; tracks: number } | null;
  job: {
    running: boolean;
    read?: number;
    error?: string | null;
    started_at?: string | null;
    finished_at?: string | null;
  };
}

export interface CompareOverview extends CensusStatus {
  success: boolean;
  server: string;
  latest: CompareSnapshot | null;
  history: CompareSnapshot[];
  notes: string[];
}

export interface UnlinkedTrack {
  track_id: number;
  title: string | null;
  artist: string | null;
  album: string | null;
  path: string | null;
  size: number | null;
  file_state: string;
}

export interface ServerTrack {
  server_id: string;
  library_id?: string;
  title: string | null;
  artist: string | null;
  album: string | null;
  path: string | null;
  size: number | null;
}

export type MatchStatus = 'confident' | 'ambiguous' | 'none';

export interface Proposal extends Omit<UnlinkedTrack, 'file_state'> {
  status: MatchStatus;
  reason: string | null;
  candidates: ServerTrack[];
}

export interface LinkReport {
  linked: number;
  skipped: number;
  unresolved: number;
  failed: number;
  errors: string[];
}

const BASE = '/api/library/reconcile';

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    ...init,
    headers: init?.body ? { 'Content-Type': 'application/json' } : undefined,
  });
  const data = (await response.json().catch(() => ({}))) as T & { error?: string };
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

export const fetchCompareOverview = () => call<CompareOverview>('');

export const compareNow = () => call<{ snapshot: CompareSnapshot }>('/compare', { method: 'POST' });

export const startCensus = () =>
  call<CensusStatus & { started: boolean }>('/census', { method: 'POST' });

export const fetchCensusStatus = () => call<CensusStatus>('/census');

export function fetchUnlinked(opts: { offset?: number; q?: string; folder?: string } = {}) {
  const p = new URLSearchParams({ offset: String(opts.offset ?? 0), limit: '100' });
  if (opts.q) p.set('q', opts.q);
  if (opts.folder) p.set('folder', opts.folder);
  return call<{ total: number; items: UnlinkedTrack[] }>(`/unlinked?${p}`);
}

export function fetchServerOnly(opts: { offset?: number; q?: string } = {}) {
  const p = new URLSearchParams({ offset: String(opts.offset ?? 0), limit: '100' });
  if (opts.q) p.set('q', opts.q);
  return call<{ total: number; items: ServerTrack[] }>(`/server-only?${p}`);
}

export const proposeMatches = (trackIds: number[]) =>
  call<{ proposals: Proposal[]; counts: Record<MatchStatus, number> }>('/propose', {
    method: 'POST',
    body: JSON.stringify({ track_ids: trackIds }),
  });

export const linkMatches = (pairs: Array<{ track_id: number; server_id: string }>) =>
  call<LinkReport>('/link', { method: 'POST', body: JSON.stringify({ pairs }) });

/** a number, or what to show when a side couldn't give it */
export function countText(side: SideCounts | null | undefined, key: keyof SideCounts): string {
  if (!side || side.error) {
    return i18nT('tools.serverCompareApi.notAvailable', { defaultValue: 'Not available' });
  }
  const v = side[key];
  if (typeof v === 'number') return v.toLocaleString();
  return side.unavailable?.includes(String(key))
    ? i18nT('tools.serverCompareApi.notAvailable', { defaultValue: 'Not available' })
    : '—';
}

/** server minus SoulSync, signed; null when either side is unknown */
export function difference(
  server: SideCounts | null | undefined,
  soulsync: SideCounts | null | undefined,
  key: 'artists' | 'albums' | 'tracks',
): number | null {
  const a = server?.[key];
  const b = soulsync?.[key];
  return typeof a === 'number' && typeof b === 'number' ? a - b : null;
}

const KIND_LABEL: Record<string, string> = {
  get manual() {
    return i18nT('tools.serverCompareApi.kind.manual', { defaultValue: 'Compared' });
  },
  get deep_before() {
    return i18nT('tools.serverCompareApi.kind.deepBefore', { defaultValue: 'Before a deep scan' });
  },
  get deep_after() {
    return i18nT('tools.serverCompareApi.kind.deepAfter', { defaultValue: 'After a deep scan' });
  },
  get full_before() {
    return i18nT('tools.serverCompareApi.kind.fullBefore', {
      defaultValue: 'Before a full refresh',
    });
  },
  get full_after() {
    return i18nT('tools.serverCompareApi.kind.fullAfter', { defaultValue: 'After a full refresh' });
  },
};

export const snapshotLabel = (kind: string) => KIND_LABEL[kind] ?? kind;
