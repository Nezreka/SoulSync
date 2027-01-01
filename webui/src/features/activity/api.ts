/**
 * The Activity routes (#2769, api/activity.py: /api/jobs): the jobs running now and the
 * ones that finished lately, from every job system, in one shape. A member
 * gets their own jobs, an admin every one. Errors come back as values.
 */

import { t as i18nT } from '@/i18n';
import { appURL } from '@/platform/url-base';

export type JobState =
  | 'running'
  | 'queued'
  | 'paused'
  | 'interrupted'
  | 'cancelling'
  | 'done'
  | 'failed'
  | 'cancelled';

export type JobAction = 'cancel' | 'pause' | 'resume';

export interface ActivityJob {
  key: string;
  source: string;
  id: string;
  type: string;
  title: string;
  scope: string | null;
  state: JobState;
  phase: string;
  started_at: number | null;
  finished_at: number | null;
  elapsed_s: number | null;
  progress: { done: number; total: number | null; unit: string } | null;
  summary: string;
  error: string | null;
  link: { href: string; label: string } | null;
  owner: number | null;
  controls: JobAction[];
}

export interface ActivityPayload {
  success: boolean;
  /** what goes on by itself: running, queued, cancelling */
  running: number;
  /** what waits for someone: paused, interrupted */
  waiting: number;
  active: ActivityJob[];
  history?: ActivityJob[];
  sources: { key: string; label: string }[];
  is_admin: boolean;
  days: number;
  /** the server's own system automations are in the history (admins, asked for) */
  system?: boolean;
}

export type Result<T> = { ok: true; data: T } | { ok: false; error: string; status: number };

async function request<T>(path: string, init?: RequestInit): Promise<Result<T>> {
  let response: Response;
  try {
    response = await fetch(appURL(path), {
      ...init,
      headers: { Accept: 'application/json' },
    });
  } catch (error) {
    if ((error as Error)?.name === 'AbortError') throw error;
    return {
      ok: false,
      error: i18nT('activity.api.unreachable', { defaultValue: "Couldn't reach SoulSync." }),
      status: 0,
    };
  }
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  if (!response.ok) {
    const said = (body as { error?: string } | null)?.error;
    return {
      ok: false,
      error:
        said || i18nT('activity.api.somethingWentWrong', { defaultValue: 'Something went wrong.' }),
      status: response.status,
    };
  }
  return { ok: true, data: body as T };
}

/** system: the history also has the server's own scheduled system automations */
export function getActivity(withHistory: boolean, system = false, signal?: AbortSignal) {
  const query = withHistory ? (system ? '?system=1' : '') : '?history=0';
  return request<ActivityPayload>(`/api/jobs${query}`, { signal });
}

/** a failed library upgrade goes on from where it stopped (admins) */
export function retryLibraryUpgrade() {
  return request<{ success: boolean }>('/api/library/v2/import', { method: 'POST' });
}

export function controlJob(job: Pick<ActivityJob, 'source' | 'id'>, action: JobAction) {
  const path = `/api/jobs/${encodeURIComponent(job.source)}/${encodeURIComponent(job.id)}/${action}`;
  return request<{ success: boolean; job: ActivityJob }>(path, { method: 'POST' });
}
