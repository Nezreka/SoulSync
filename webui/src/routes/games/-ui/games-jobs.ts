/**
 * Pure helpers for collections indexed in place and their jobs
 * (#2766 #2770 #2771 #2773): durations, job states, the console review's
 * filters and totals. No React, so they unit-test directly.
 */
import type {
  GamesDatSyncRow,
  GamesIndexSystemRow,
  GamesJob,
  GamesJobState,
  GamesPlatformFolder,
} from '../-games.api';

export function isActiveJob(state: GamesJobState | undefined | null): boolean {
  return state === 'running' || state === 'paused' || state === 'interrupted';
}

export const JOB_STATE_LABEL: Record<GamesJobState, string> = {
  running: 'Running',
  paused: 'Paused',
  interrupted: 'Stopped by a restart',
  done: 'Finished',
  cancelled: 'Cancelled',
  failed: 'Failed',
};

/** 45s · 12m 05s · 2h 03m */
export function formatDuration(seconds: number | null | undefined): string {
  const s = Math.max(0, Math.round(seconds ?? 0));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${String(s % 60).padStart(2, '0')}s`;
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m`;
}

/** 0..1 of the whole job: bytes when they're known (hashing time follows
 *  size), files otherwise; null before the files are counted */
export function jobFraction(job: Pick<GamesJob, 'progress'>): number | null {
  const p = job.progress;
  if (!p.counted) return null;
  if (p.bytes_total) return Math.min(1, (p.bytes_done ?? 0) / p.bytes_total);
  if (p.files_total) return Math.min(1, (p.files_done ?? 0) / p.files_total);
  return 1;
}

export function indexRows(job: Pick<GamesJob, 'kind' | 'progress'>): GamesIndexSystemRow[] {
  return job.kind === 'index' ? (job.progress.systems as GamesIndexSystemRow[]) : [];
}

export function datRows(job: Pick<GamesJob, 'kind' | 'progress' | 'systems'>): GamesDatSyncRow[] {
  return job.kind === 'dat_sync'
    ? (job.systems ?? (job.progress.systems as GamesDatSyncRow[]))
    : [];
}

// ── console review (#2770 #2771) ─────────────────────────────────────────

export type FolderFilter = 'all' | 'selected' | 'unknown' | 'unsupported' | 'populated' | 'changed';

/** a folder with nothing to index: no game candidates (empty, only
 *  gamelists / docs / artwork), or one that went away */
export function isEmptyFolder(f: GamesPlatformFolder): boolean {
  return f.content === 'empty' || f.content === 'metadata' || f.content === 'missing';
}

export function folderMatches(
  f: GamesPlatformFolder,
  opts: { query: string; filter: FolderFilter; showEmpty: boolean },
): boolean {
  const q = opts.query.trim().toLowerCase();
  if (q && !f.folder.toLowerCase().includes(q) && !(f.system ?? '').toLowerCase().includes(q)) {
    return false;
  }
  // a folder that changed, or that can't be read, is always worth a look
  const flagged = Boolean(f.change) || f.content === 'error';
  if (!opts.showEmpty && isEmptyFolder(f) && !flagged && opts.filter !== 'changed') return false;
  switch (opts.filter) {
    case 'selected':
      return Boolean(f.system);
    case 'unknown':
      return !f.system && (f.state === 'unknown' || f.state === 'ambiguous');
    case 'unsupported':
      return f.state === 'unsupported';
    case 'populated':
      return (f.files ?? 0) > 0;
    case 'changed':
      return Boolean(f.change);
    default:
      return true;
  }
}

/** what indexing would take on: the folders selected, the distinct
 *  consoles (one catalog each, however many folders map to it), files, bytes */
export function selectionTotals(folders: GamesPlatformFolder[]): {
  folders: number;
  consoles: string[];
  files: number;
  bytes: number;
} {
  const picked = folders.filter((f) => f.system && f.change !== 'missing');
  return {
    folders: picked.length,
    consoles: [...new Set(picked.map((f) => f.system as string))].sort(),
    files: picked.reduce((n, f) => n + (f.files ?? 0), 0),
    bytes: picked.reduce((n, f) => n + (f.bytes ?? 0), 0),
  };
}

/** the console a folder would get if it were selected: its own (or only)
 *  match, or none (the user has to pick) */
export function defaultConsole(f: GamesPlatformFolder): string | null {
  if (f.system) return f.system;
  return f.options.length === 1 ? f.options[0] : null;
}

/** the edits "Select visible" / "Skip visible" send: only supported rows
 *  change, a folder needing a pick is left for the user */
export function bulkEdits(
  visible: GamesPlatformFolder[],
  action: 'select' | 'skip',
): Record<string, string | null> {
  const out: Record<string, string | null> = {};
  for (const f of visible) {
    if (f.state === 'unsupported' || f.change === 'missing') continue;
    if (action === 'skip') {
      if (f.system) out[f.folder] = '';
    } else if (!f.system) {
      const code = defaultConsole(f);
      // a preset match comes back by dropping the skip; an override sets it
      if (code) out[f.folder] = f.options.includes(code) && f.chosen ? null : code;
    }
  }
  return out;
}

/** the status words the report uses for a file that wasn't verified */
export const REASON_LABEL: Record<string, string> = {
  bad_dump: 'Bad dump',
  hack: 'Hack',
  translation: 'Translation',
  trained: 'Trained',
  unknown: 'Not in the catalog',
  failed: 'Couldn’t be read',
};
