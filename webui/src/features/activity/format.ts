/** Pure helpers for the Activity view (#2769): durations, states, progress. */

import type { ActivityJob, JobAction, JobState } from './api';

export const STATE_LABEL: Record<JobState, string> = {
  running: 'Running',
  queued: 'Queued',
  paused: 'Paused',
  interrupted: 'Stopped by a restart',
  cancelling: 'Stopping',
  done: 'Finished',
  failed: 'Failed',
  cancelled: 'Cancelled',
};

/** a library upgrade that waits has failed: no restart stopped it */
export function upgradeFailed(job: Pick<ActivityJob, 'source' | 'state'>): boolean {
  return job.source === 'library-upgrade' && job.state === 'interrupted';
}

export const ACTION_LABEL: Record<JobAction, string> = {
  pause: 'Pause',
  resume: 'Resume',
  cancel: 'Cancel',
};

/** 45s · 12m 05s · 2h 03m */
export function formatDuration(seconds: number | null | undefined): string {
  const s = Math.max(0, Math.round(seconds ?? 0));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${String(s % 60).padStart(2, '0')}s`;
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m`;
}

/** the elapsed time, moved on to now for a job that is still running */
export function elapsedNow(job: ActivityJob, receivedAt: number, now: number): number | null {
  if (job.elapsed_s == null) return null;
  return job.state === 'running'
    ? job.elapsed_s + Math.max(0, now - receivedAt) / 1000
    : job.elapsed_s;
}

/** 0..1, or null when the job can't say how far along it is */
export function fraction(job: Pick<ActivityJob, 'progress'>): number | null {
  const p = job.progress;
  if (!p || !p.total) return null;
  return Math.max(0, Math.min(1, p.done / p.total));
}

const BYTES = ['B', 'KB', 'MB', 'GB', 'TB'];

function amount(n: number, unit: string): string {
  if (unit === 'bytes') {
    let v = n;
    let i = 0;
    while (v >= 1024 && i < BYTES.length - 1) {
      v /= 1024;
      i += 1;
    }
    return `${v >= 10 || i === 0 ? Math.round(v) : v.toFixed(1)} ${BYTES[i]}`;
  }
  return Math.round(n).toLocaleString();
}

/** "4 of 10 files", "58%", "1,204 done" */
export function progressText(job: Pick<ActivityJob, 'progress'>): string {
  const p = job.progress;
  if (!p) return '';
  if (p.unit === '%') return `${Math.round(p.done)}%`;
  const unit = p.unit === 'bytes' ? '' : p.unit ? ` ${p.unit}` : '';
  if (p.total) {
    return p.unit === 'bytes'
      ? `${amount(p.done, 'bytes')} of ${amount(p.total, 'bytes')}`
      : `${amount(p.done, p.unit)} of ${amount(p.total, p.unit)}${unit}`;
  }
  return `${amount(p.done, p.unit)}${unit} done`;
}

/** "just now", "4 min ago", "3 h ago", "Tue 14:02" */
export function whenText(epochS: number | null, now: number): string {
  if (!epochS) return '';
  const ago = Math.max(0, now / 1000 - epochS);
  if (ago < 45) return 'just now';
  if (ago < 3600) return `${Math.round(ago / 60)} min ago`;
  if (ago < 86400) return `${Math.round(ago / 3600)} h ago`;
  const d = new Date(epochS * 1000);
  return d.toLocaleString(undefined, { weekday: 'short', hour: '2-digit', minute: '2-digit' });
}

/** the clock time a job started at, for the row's title attribute */
export function clockText(epochS: number | null): string {
  return epochS ? new Date(epochS * 1000).toLocaleString() : '';
}

export function isLive(state: JobState): boolean {
  return state === 'running' || state === 'cancelling';
}
