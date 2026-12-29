import { queryOptions } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';
import { t as i18nT } from '@/i18n';

import type {
  OutboxProblems,
  AutomationActivity,
  AutomationBlocks,
  AutomationHistoryResponse,
  AutomationsListResponse,
  AutomationsMasterState,
  AutomationsProgressResponse,
  AutomationsSide,
} from './-automations.types';

export const AUTOMATIONS_QUERY_KEY = ['automations'] as const;

// /api/automations resolves the profile from the Flask SESSION, so no profile
// header is sent — but the profile still keys the query: automations are
// per-profile rows, and switching profiles must not serve the previous
// profile's list out of the cache.

export function automationsListQueryOptions(profileId: number) {
  return queryOptions({
    queryKey: [...AUTOMATIONS_QUERY_KEY, 'list', profileId] as const,
    queryFn: () => readJson<AutomationsListResponse>(apiClient.get('automations')),
    // tools flips the [System] job rows server-side, so a cached list can show
    // a toggle that changed behind it. refetch on every visit.
    refetchOnMount: 'always',
  });
}

/**
 * The per-side global pause. Not profile-scoped: it lives in the engine, gates
 * every automation on that side for everyone, and is admin-only to change.
 */
export function automationsMasterQueryOptions() {
  return queryOptions({
    queryKey: [...AUTOMATIONS_QUERY_KEY, 'master'] as const,
    queryFn: () => readJson<AutomationsMasterState>(apiClient.get('automations/master')),
  });
}

/**
 * In-flight run progress. The vanilla page fetched this once after rendering
 * to catch up on runs already going when the page opened; live updates arrive
 * over the socket.
 */
export function automationsProgressQueryOptions() {
  return queryOptions({
    queryKey: [...AUTOMATIONS_QUERY_KEY, 'progress'] as const,
    queryFn: () => readJson<AutomationsProgressResponse>(apiClient.get('automations/progress')),
  });
}

/**
 * The last 24 hours by automation and the last week by day. Keyed by profile
 * for the same reason the list is. Refetched on every visit: it is a clock.
 */
export function automationsActivityQueryOptions(
  profileId: number,
  side: AutomationsSide = 'music',
) {
  return queryOptions({
    queryKey: [...AUTOMATIONS_QUERY_KEY, 'activity', profileId, side] as const,
    queryFn: () =>
      readJson<AutomationActivity>(
        apiClient.get('automations/activity', side !== 'music' ? { searchParams: { side } } : {}),
      ),
    refetchOnMount: 'always',
    staleTime: 30_000,
  });
}

/** The notes that didn't go out on one side: retrying and dead. */
export function automationsOutboxQueryOptions(profileId: number, side: AutomationsSide = 'music') {
  return queryOptions({
    queryKey: [...AUTOMATIONS_QUERY_KEY, 'outbox', profileId, side] as const,
    queryFn: () =>
      readJson<OutboxProblems>(
        apiClient.get('automations/outbox', side !== 'music' ? { searchParams: { side } } : {}),
      ),
    refetchOnMount: 'always',
    staleTime: 15_000,
  });
}

/** The last few runs of one automation, for its opened row. */
export function automationRunsQueryOptions(id: number, limit = 5) {
  return queryOptions({
    queryKey: [...AUTOMATIONS_QUERY_KEY, 'runs', id, limit] as const,
    queryFn: () =>
      readJson<AutomationHistoryResponse>(
        apiClient.get(`automations/${id}/history`, { searchParams: { limit, offset: 0 } }),
      ),
    staleTime: 15_000,
  });
}

// ── mutations ───────────────────────────────────────────────────────────────
//
// All of these mirror the vanilla handlers verb-for-verb. The endpoints answer
// `{error}` on failure with a 200, so an HTTP-level check alone is not enough —
// every one asserts on the payload as the vanilla code did.

interface MutationResponse {
  success?: boolean;
  error?: string;
  /** bulk-toggle / group report how many rows changed. */
  updated?: number;
}

function assertOk(payload: MutationResponse, fallback: string): MutationResponse {
  if (payload.error) throw new Error(payload.error);
  if (payload.success === false) throw new Error(fallback);
  return payload;
}

/** switch it on or off: the state asked for, so asking again lands the same (#2582) */
export async function toggleAutomation(id: number, enabled: boolean): Promise<void> {
  assertOk(
    await readJson<MutationResponse>(
      apiClient.post(`automations/${id}/toggle`, { json: { enabled } }),
    ),
    i18nT('automations.api.couldNotToggle', { defaultValue: 'Could not toggle the automation' }),
  );
}

/** Send a dead (or waiting) note again with fresh tries. Admin only. */
export async function replayNote(id: number): Promise<void> {
  assertOk(
    await readJson<MutationResponse>(apiClient.post(`automations/outbox/${id}/replay`)),
    i18nT('automations.api.couldNotReplay', { defaultValue: 'Could not replay the note' }),
  );
}

export async function runAutomation(id: number): Promise<void> {
  assertOk(
    await readJson<MutationResponse>(apiClient.post(`automations/${id}/run`)),
    i18nT('automations.api.couldNotStart', { defaultValue: 'Could not start the automation' }),
  );
}

export async function duplicateAutomation(id: number): Promise<void> {
  assertOk(
    await readJson<MutationResponse>(apiClient.post(`automations/${id}/duplicate`)),
    i18nT('automations.api.couldNotDuplicate', {
      defaultValue: 'Could not duplicate the automation',
    }),
  );
}

export async function deleteAutomation(id: number): Promise<void> {
  assertOk(
    await readJson<MutationResponse>(apiClient.delete(`automations/${id}`)),
    i18nT('automations.api.couldNotDelete', { defaultValue: 'Could not delete the automation' }),
  );
}

/** Enable/disable every automation in a group in one call. Returns how many changed. */
export async function bulkToggleAutomations(ids: number[], enabled: boolean): Promise<number> {
  const payload = assertOk(
    await readJson<MutationResponse>(
      apiClient.post('automations/bulk-toggle', { json: { automation_ids: ids, enabled } }),
    ),
    i18nT('automations.api.couldNotUpdateThose', {
      defaultValue: 'Could not update those automations',
    }),
  );
  return payload.updated ?? 0;
}

/**
 * The per-side master pause. Admin-only server-side (403 otherwise), and NOT
 * profile-scoped — it silences the whole side for everyone.
 */
export async function setAutomationsMaster(side: AutomationsSide, enabled: boolean): Promise<void> {
  assertOk(
    await readJson<MutationResponse>(
      apiClient.post('automations/master', { json: { side, enabled } }),
    ),
    i18nT('automations.api.couldNotUpdateMaster', {
      defaultValue: 'Could not update the master switch',
    }),
  );
}

/**
 * Move one automation into a group (or out of it with null).
 *
 * Note the endpoint: PUT /api/automations/<id> with just {group_name}. The
 * PLURAL /api/automations/group below is a different route used for bulk
 * regrouping — mixing them up silently regroups the wrong set.
 */
export async function assignAutomationGroup(id: number, groupName: string | null): Promise<void> {
  assertOk(
    await readJson<MutationResponse>(
      apiClient.put(`automations/${id}`, { json: { group_name: groupName || null } }),
    ),
    i18nT('automations.api.couldNotMove', { defaultValue: 'Could not move the automation' }),
  );
}

/**
 * Change WHEN an automation runs, without opening the builder.
 *
 * A partial PUT is enough: `update_automation` writes only the keys it is
 * given, and — importantly — nulls `next_run` whenever the trigger shape
 * changes, so the scheduler recomputes the slot instead of keeping the
 * leftover timestamp from the old interval. Getting that for free is why this
 * goes through the same endpoint the builder uses rather than a new one.
 */
export async function updateAutomationTrigger(
  id: number,
  triggerConfig: Record<string, unknown>,
  triggerType?: string,
): Promise<void> {
  const payload: Record<string, unknown> = { trigger_config: triggerConfig };
  // #1289 item 12: when the Tools page writes an interval, it must also reset
  // the trigger type to 'schedule' — otherwise a daily/weekly/monthly trigger
  // keeps its type but gets an interval config, corrupting the schedule.
  if (triggerType) {
    payload.trigger_type = triggerType;
  }
  assertOk(
    await readJson<MutationResponse>(apiClient.put(`automations/${id}`, { json: payload })),
    i18nT('automations.api.couldNotChangeSchedule', {
      defaultValue: 'Could not change the schedule',
    }),
  );
}

/**
 * Bulk-set the group on many automations. Used for rename (same ids, new name)
 * and for dissolving a group (same ids, null). Returns how many changed.
 */
export async function regroupAutomations(ids: number[], groupName: string | null): Promise<number> {
  const payload = assertOk(
    await readJson<MutationResponse>(
      apiClient.put('automations/group', {
        json: { automation_ids: ids, group_name: groupName },
      }),
    ),
    i18nT('automations.api.couldNotUpdateGroup', { defaultValue: 'Could not update the group' }),
  );
  return payload.updated ?? 0;
}

/**
 * Block definitions — the builder's palette, and the label source for any
 * trigger/action type not in the static maps.
 *
 * Scoped per side server-side: the music list never carries a video-only
 * type, and the video side reads its own list from the video api.
 * Long-lived: these change only when the app ships new block types.
 */
export function automationBlocksQueryOptions(side: AutomationsSide = 'music') {
  return queryOptions({
    queryKey: [...AUTOMATIONS_QUERY_KEY, 'blocks', side] as const,
    queryFn: () =>
      readJson<AutomationBlocks>(
        apiClient.get(
          side === 'video'
            ? 'video/automations/blocks'
            : side === 'games'
              ? 'games/automations/blocks'
              : 'automations/blocks',
        ),
      ),
    staleTime: Infinity,
  });
}
