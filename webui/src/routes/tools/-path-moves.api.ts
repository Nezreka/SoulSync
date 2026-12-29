/**
 * Path Mismatch moves (#2829, api/repair.py): every move a Path Mismatch fix
 * makes is recorded, a run can be undone, and files an older run took out of
 * a library folder can be found and moved back. One job at a time on the
 * server, polled through /status.
 */

import { t as i18nT } from '@/i18n';

export interface PathMoveBatch {
  batch_id: string;
  kind: 'path_mismatch' | 'restore';
  moves: number;
  undone: number;
  undo_failed: number;
  started: string;
  finished: string;
  roots: { from_root: string | null; to_root: string | null; count: number }[];
}

export interface PastMoveGroup {
  from: string;
  to: string;
  from_root: string;
  to_root: string;
  moves: number;
  restorable: number;
  gone: number;
  occupied: number;
  no_root: number;
  first: string | null;
  last: string | null;
  examples: { from: string; to: string }[];
}

export interface PastMoves {
  moves: number;
  restorable: number;
  gone: number;
  occupied: number;
  no_root: number;
  groups: PastMoveGroup[];
}

export interface PathMoveJob {
  status: 'idle' | 'running' | 'done' | 'error';
  action: 'undo' | 'restore' | null;
  checked: number;
  total: number;
  /** what it waits for before the first file moves, null while it moves */
  waiting?: string | null;
  result: Record<string, unknown> | null;
  error: string | null;
}

const BASE = '/api/repair/path-moves';

async function getJson<T>(url: string): Promise<T | null> {
  try {
    const response = await fetch(url);
    if (!response.ok) return null;
    return (await response.json()) as T;
  } catch {
    return null;
  }
}

export async function fetchPathMoveBatches(): Promise<PathMoveBatch[] | null> {
  const data = await getJson<{ batches?: PathMoveBatch[] }>(BASE);
  return data ? (data.batches ?? []) : null;
}

export const fetchPastMoves = () => getJson<PastMoves>(`${BASE}/past`);

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** start a job and wait for it to end; null when it could not start or failed */
export async function runPathMoveJob(
  path: string,
  body: unknown,
  onProgress?: (state: PathMoveJob) => void,
): Promise<PathMoveJob | null> {
  try {
    const response = await fetch(`${BASE}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body ?? {}),
    });
    if (!response.ok) {
      const data = (await response.json().catch(() => ({}))) as { error?: string };
      window.showToast?.(data.error || `HTTP ${response.status}`, 'error');
      return null;
    }
  } catch {
    window.showToast?.(
      i18nT('tools.pathMovesApi.couldNotStart', { defaultValue: 'Could not start' }),
      'error',
    );
    return null;
  }
  for (;;) {
    await sleep(1000);
    const state = await getJson<PathMoveJob>(`${BASE}/status`);
    if (!state) continue;
    onProgress?.(state);
    if (state.status === 'running') continue;
    if (state.status === 'error') {
      const error =
        state.error || i18nT('tools.pathMovesApi.unknownError', { defaultValue: 'unknown error' });
      window.showToast?.(
        i18nT('tools.pathMovesApi.failed', { error, defaultValue: 'Failed: {{error}}' }),
        'error',
      );
      return null;
    }
    return state;
  }
}
