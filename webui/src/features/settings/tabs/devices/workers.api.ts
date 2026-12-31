/** Processync workers (api/workers.py), drawn in Settings > Devices. */

import { call } from './api';

export interface WorkerClaim {
  claim_id: string;
  /** the pairing code's first half, as shown: "ABC-•••" */
  code_hint: string;
  fingerprint: string;
  hostname: string;
  platform: string;
  worker_version: string;
  /** unix seconds */
  created_at: number;
  expires_at: number;
}

export interface Worker {
  id: number;
  name: string;
  fingerprint: string;
  platform: string;
  worker_version: string;
  enabled: boolean;
  revoked: boolean;
  /** the server stopped offering this worker jobs for a while: its
   * work was not checking out. flagged_until is unix seconds. */
  flagged: boolean;
  flagged_reason: string | null;
  flagged_until: number | null;
  jobs_completed: number;
  jobs_failed: number;
  /** unix seconds */
  last_seen_at: number | null;
  created_at: number;
}

export interface Workers {
  /** the master switch: no jobs are offered while it is off */
  enabled: boolean;
  /** song analysis runs at all (Settings > System, and the music side is on) */
  analysis_on?: boolean;
  /** the per-type switches (workers.<type>.enabled): one kind of job
   * can be turned off for workers without touching the others */
  loudness_enabled?: boolean;
  markers_enabled?: boolean;
  thumbnails_enabled?: boolean;
  hear_enabled?: boolean;
  workers: Worker[];
}

/** the settings fields that switch one kind of worker job on or off */
export type WorkerJobTypeField =
  | 'loudness_enabled'
  | 'markers_enabled'
  | 'thumbnails_enabled'
  | 'hear_enabled';

const post = (body?: unknown): RequestInit => ({
  method: 'POST',
  body: JSON.stringify(body ?? {}),
});
const patch = (body: unknown): RequestInit => ({ method: 'PATCH', body: JSON.stringify(body) });

export const getWorkers = () => call<Workers>('/api/workers');
export const getWorkerClaims = () => call<{ claims: WorkerClaim[] }>('/api/workers/claims');
export const approveWorkerClaim = (claimId: string) =>
  call<{ worker: Worker }>(`/api/workers/claims/${claimId}/approve`, post());
export const denyWorkerClaim = (claimId: string) =>
  call(`/api/workers/claims/${claimId}/deny`, post());
export const setWorkerEnabled = (id: number, enabled: boolean) =>
  call<{ worker: Worker }>(`/api/workers/${id}`, patch({ enabled }));
export const setWorkersMaster = (enabled: boolean) =>
  call<{ enabled: boolean }>('/api/workers/settings', patch({ enabled }));
export const setWorkersJobType = (field: WorkerJobTypeField, enabled: boolean) =>
  call<{ enabled: boolean } & Partial<Record<WorkerJobTypeField, boolean>>>(
    '/api/workers/settings',
    patch({ [field]: enabled }),
  );
export const revokeWorker = (id: number) => call(`/api/workers/${id}`, { method: 'DELETE' });
