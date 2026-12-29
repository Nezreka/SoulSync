/**
 * Tools page — the endpoint layer.
 *
 * Raw `fetch`, not the ky client, for the same reason the explorer port used it:
 * ky throws on any non-2xx, and several of these calls deliberately DON'T treat
 * a bad response as fatal (a status poll that 500s must leave the previous UI
 * state alone rather than blanking the card). Matching the vanilla's error
 * handling exactly matters more here than sharing a client.
 *
 * Each function names the vanilla it came from. Where the vanilla's handling is
 * odd — swallowed errors, a success flag checked in addition to the HTTP status,
 * a fetch whose result is ignored — that is preserved and commented, not tidied.
 *
 * NOT in scope: the discovery-pool modal, manual library match and config
 * migration each live in their own self-contained vanilla file and are opened,
 * not re-implemented. Their endpoints stay there.
 */

import { runBackup } from '@/app/backup-job';
import { t as i18nT } from '@/i18n';

import type { FindingGroup, FindingTypeInfo } from './-tools.groups';
import type { KeepBestSummary } from './-tools.keep-best-bulk';
import type {
  BackupListResponse,
  BulkFixStatus,
  CacheHealthStats,
  DatabaseStats,
  DbRefreshType,
  DbUpdateState,
  DiscoveryPoolStats,
  DuplicateCleanState,
  MediaScanStatus,
  MetadataCacheStats,
  MetadataUpdateState,
  ReconcileIdsState,
  RepairFinding,
  RepairFindingCounts,
  RepairFindingsPage,
  RepairJob,
  RepairJobProgress,
  RepairJobRun,
  RepairStatus,
} from './-tools.types';

import { repairUrl } from './-tools.media';

const JSON_HEADERS = { 'Content-Type': 'application/json' } as const;

function postJson(url: string, body?: unknown): Promise<Response> {
  if (body === undefined) return fetch(url, { method: 'POST' });
  return fetch(url, { method: 'POST', headers: JSON_HEADERS, body: JSON.stringify(body) });
}

// ── Library Maintenance: status + jobs ───────────────────────────────────────

/**
 * `updateRepairStatus`. Returns null instead of throwing when the endpoint is
 * unavailable — the vanilla logs a warning and leaves the UI as it was, which
 * matters because this runs on a 5s poll.
 */
export async function fetchRepairStatus(): Promise<RepairStatus | null> {
  try {
    const response = await fetch(repairUrl('/status'));
    if (!response.ok) return null;
    return (await response.json()) as RepairStatus;
  } catch {
    return null;
  }
}

/** `openRepairModal`'s progress hydrate. `{}` means nothing is running. */
export async function fetchRepairProgress(): Promise<Record<string, RepairJobProgress>> {
  try {
    const response = await fetch(repairUrl('/progress'));
    if (!response.ok) return {};
    return ((await response.json()) as Record<string, RepairJobProgress>) || {};
  } catch {
    return {};
  }
}

/** `toggleRepairMaster`. Throws on failure so the caller can toast. */
export async function toggleRepairMaster(): Promise<{ enabled: boolean }> {
  const response = await fetch(repairUrl('/toggle'), { method: 'POST' });
  if (!response.ok) {
    throw new Error(i18nT('tools.api.failedToggle', { defaultValue: 'Failed to toggle' }));
  }
  return (await response.json()) as { enabled: boolean };
}

/** `loadRepairJobs`. */
export async function fetchRepairJobs(): Promise<RepairJob[]> {
  const response = await fetch(repairUrl('/jobs'));
  if (!response.ok) {
    throw new Error(i18nT('tools.api.failedFetchJobs', { defaultValue: 'Failed to fetch jobs' }));
  }
  const data = (await response.json()) as { jobs?: RepairJob[] };
  return data.jobs || [];
}

/**
 * `toggleRepairJob`. The vanilla does NOT check the response — it flips the card
 * visuals optimistically and only catches a thrown network error.
 */
export async function setRepairJobEnabled(jobId: string, enabled: boolean): Promise<void> {
  await postJson(repairUrl(`/jobs/${jobId}/toggle`), { enabled });
}

/**
 * `saveRepairJobSettings`. Also unchecked in the vanilla — it toasts success as
 * soon as the request resolves, whatever the status.
 */
export async function saveRepairJobSettings(
  jobId: string,
  intervalHours: number | null,
  settings: Record<string, unknown>,
): Promise<void> {
  await fetch(repairUrl(`/jobs/${jobId}/settings`), {
    method: 'PUT',
    headers: JSON_HEADERS,
    body: JSON.stringify({ interval_hours: intervalHours, settings }),
  });
}

/** `runRepairJobNow`. Unchecked; the caller reloads the list after 1s. */
export async function runRepairJob(jobId: string): Promise<void> {
  await postJson(repairUrl(`/jobs/${jobId}/run`));
}

/**
 * `stopRepairJobNow`. This one DOES read the body: `stopped` false means the job
 * was already idle, which the caller reports differently and follows with a
 * reload, and an `error` field is thrown so the button can be restored.
 */
export async function stopRepairJob(jobId: string): Promise<{ stopped: boolean }> {
  const response = await postJson(repairUrl(`/jobs/${jobId}/stop`));
  const data = (await response.json()) as { stopped?: boolean; error?: string };
  if (data.error) throw new Error(data.error);
  return { stopped: Boolean(data.stopped) };
}

/**
 * `loadRepairHistory`. Typed as RepairJobRun[] rather than `RepairJob['last_run'][]`
 * — that alias includes null/undefined (a job may never have run), but a row in
 * the history list always exists, so borrowing it would force pointless null
 * checks all through the history tab.
 */
export async function fetchRepairHistory(limit = 50): Promise<RepairJobRun[]> {
  const response = await fetch(repairUrl(`/history?limit=${limit}`));
  if (!response.ok) {
    throw new Error(
      i18nT('tools.api.failedFetchHistory', { defaultValue: 'Failed to fetch history' }),
    );
  }
  const data = (await response.json()) as { runs?: RepairJobRun[] };
  return data.runs || [];
}

// ── Library Maintenance: findings ────────────────────────────────────────────

export interface FindingsQuery {
  jobId?: string;
  severity?: string;
  status?: string;
  /** Scopes the list to one finding type — the unit the inbox works in. */
  findingType?: string;
  /** Whitelisted server-side: newest | oldest | severity | path. */
  sort?: string;
  /** Title + path search. Non-empty search escapes the grouping entirely. */
  q?: string;
  /** One album (or artist) group's rows by the grid's own key, never a title
   *  search (review 5 W3-TU-1). */
  group?: { groupBy: 'album' | 'artist'; artist: string; album: string | null };
  page?: number;
  limit?: number;
}

/**
 * `loadRepairFindings`. Only non-empty filters are sent — an empty `job_id`
 * means "all jobs" and must be omitted rather than passed blank.
 */
export async function fetchRepairFindings(query: FindingsQuery): Promise<RepairFindingsPage> {
  const params = new URLSearchParams();
  if (query.jobId) params.set('job_id', query.jobId);
  if (query.severity) params.set('severity', query.severity);
  if (query.status) params.set('status', query.status);
  if (query.findingType) params.set('finding_type', query.findingType);
  if (query.sort) params.set('sort', query.sort);
  if (query.q) params.set('q', query.q);
  if (query.group) {
    params.set('group_by', query.group.groupBy);
    params.set('group_artist', query.group.artist);
    if (query.group.album !== null) params.set('group_album', query.group.album);
  }
  params.set('page', String(query.page ?? 0));
  params.set('limit', String(query.limit ?? 30));

  const response = await fetch(repairUrl(`/findings?${params}`));
  if (!response.ok) {
    // Carry the server's own message. The endpoint returns {error: "..."} on a
    // 500, and discarding it left users staring at a bare "Error loading
    // findings" with no way to tell us what broke — unfixable from their side
    // and undiagnosable from ours.
    let detail = `HTTP ${response.status}`;
    try {
      const body = (await response.json()) as { error?: string };
      if (body?.error) detail = body.error;
    } catch {
      /* non-JSON body — the status is all we have */
    }
    throw new Error(detail);
  }
  const data = (await response.json()) as Partial<RepairFindingsPage>;
  return { items: data.items || [], total: data.total || 0, page: data.page || 0 };
}

export interface FindingAlbumGroup {
  group_by: 'album' | 'artist';
  key: string;
  artist: string | null;
  album: string | null;
  count: number;
  worst_score: number | null;
  best_score: number | null;
  worst_quality: string;
  best_quality: string;
  album_thumb_url: string | null;
  artist_thumb_url: string | null;
  artist_id: string | null;
  finding_types?: string[];
  error_count?: number;
  first_seen: string | null;
  last_seen: string | null;
}

export interface FindingAlbumQuery {
  groupBy: 'album' | 'artist';
  jobId?: string;
  status?: string;
  findingType?: string;
  q?: string;
  limit?: number;
}

/**
 * Findings folded to one row per album or artist, worst audio first.
 *
 * Degrades to an empty list rather than throwing, the same way
 * `fetchFindingGroups` does: a grouped view that cannot load should leave the
 * flat list usable instead of taking the whole surface down with it.
 */
export async function fetchFindingAlbums(query: FindingAlbumQuery): Promise<FindingAlbumGroup[]> {
  try {
    const params = new URLSearchParams({ group_by: query.groupBy });
    if (query.jobId) params.set('job_id', query.jobId);
    if (query.status) params.set('status', query.status);
    if (query.findingType) params.set('finding_type', query.findingType);
    if (query.q) params.set('q', query.q);
    if (query.limit) params.set('limit', String(query.limit));
    const response = await fetch(repairUrl(`/findings/albums?${params}`));
    if (!response.ok) return [];
    const data = (await response.json()) as { groups?: FindingAlbumGroup[] };
    return data.groups || [];
  } catch {
    return [];
  }
}

/** `loadRepairFindingsDashboard`. */
export async function fetchFindingCounts(): Promise<RepairFindingCounts> {
  const response = await fetch(repairUrl('/findings/counts'));
  if (!response.ok) {
    throw new Error(
      i18nT('tools.api.failedFetchCounts', { defaultValue: 'Failed to fetch counts' }),
    );
  }
  return (await response.json()) as RepairFindingCounts;
}

/**
 * The inbox payload: one row per finding TYPE with per-status counts.
 *
 * Empty array rather than a throw on failure — the inbox degrading to "no
 * groups" alongside a visible error beats the whole maintenance surface
 * disappearing because one of three parallel loads lost its connection.
 */
export async function fetchFindingGroups(filters?: {
  jobId?: string;
  severity?: string;
}): Promise<FindingGroup[]> {
  // the inbox's job and severity filters: each row then counts exactly what
  // its Fix all / Dismiss all / Reopen all act on (review 5 W3-TT)
  const params = new URLSearchParams();
  if (filters?.jobId) params.set('job_id', filters.jobId);
  if (filters?.severity) params.set('severity', filters.severity);
  const query = params.toString();
  try {
    const response = await fetch(repairUrl(`/findings/groups${query ? `?${query}` : ''}`));
    if (!response.ok) return [];
    const data = (await response.json()) as { groups?: FindingGroup[] };
    return data.groups || [];
  } catch {
    return [];
  }
}

/**
 * The finding-type catalog — label, verb, fixable, destructive, per type.
 *
 * The single source of truth for what the UI may offer. Same degradation as
 * the groups call: an empty catalog renders review-only rows, which is the
 * safe way to be wrong.
 */
export async function fetchFindingTypes(): Promise<FindingTypeInfo[]> {
  try {
    const response = await fetch(repairUrl('/finding-types'));
    if (!response.ok) return [];
    const data = (await response.json()) as { types?: FindingTypeInfo[] };
    return data.types || [];
  } catch {
    return [];
  }
}

/** #2789: switch one finding type's "Fix automatically". Answers with the
 *  catalog as it is now, or throws with the server's reason. */
export async function setAutoFix(findingType: string, on: boolean): Promise<FindingTypeInfo[]> {
  const response = await postJson(repairUrl('/auto-fix'), {
    finding_type: findingType,
    auto_fix: on,
  });
  const data = (await response.json()) as { types?: FindingTypeInfo[]; error?: string };
  if (!response.ok) {
    throw new Error(
      data.error ||
        i18nT('tools.api.couldNotChangeAutoFix', {
          defaultValue: 'Could not change Fix automatically',
        }),
    );
  }
  return data.types || [];
}

export interface UndoFindingResult {
  success: boolean;
  error?: string;
  /** tags that were empty before and could not be removed again */
  kept?: string[];
  /** a cover the fix embedded is still in the file */
  cover_left?: boolean;
}

/** Put back the tags a fix changed. The finding reopens. */
export async function undoFinding(id: number): Promise<UndoFindingResult> {
  try {
    const response = await postJson(repairUrl(`/findings/${id}/undo`));
    return (await response.json()) as UndoFindingResult;
  } catch (e) {
    return {
      success: false,
      error:
        e instanceof Error
          ? e.message
          : i18nT('tools.api.couldNotUndoThat', { defaultValue: 'Could not undo that' }),
    };
  }
}

/** The undo half of dismiss — dismiss is permanent by design, which is only
 *  safe to offer freely if it can be taken back. */
export async function reopenFinding(id: number): Promise<boolean> {
  try {
    const response = await postJson(repairUrl(`/findings/${id}/reopen`));
    const data = (await response.json()) as { success?: boolean };
    return Boolean(data.success);
  } catch {
    return false;
  }
}

/** Reopen all dismissed findings, optionally filtered by job and/or
 *  type. The bulk undo for dismiss. Returns the count reopened, or
 *  throws with the backend error message. */
export async function reopenFindingsBulk(
  jobId?: string,
  findingType?: string,
  severity?: string,
): Promise<number> {
  const response = await postJson(repairUrl('/findings/reopen-all'), {
    job_id: jobId,
    finding_type: findingType,
    // the inbox's severity filter (review 5 W3-TT)
    severity: severity || undefined,
  });
  const data = (await response.json()) as { success?: boolean; reopened?: number; error?: string };
  if (!data.success) {
    throw new Error(
      data.error ||
        i18nT('tools.api.failedReopenFindings', { defaultValue: 'Failed to reopen findings' }),
    );
  }
  return data.reopened ?? 0;
}

/** Dismiss every PENDING finding of one type — the group-level dismiss.
 *  Scoped by type server-side; the alternative was shipping thousands of ids
 *  to the browser only to post them straight back. */
export async function dismissFindingType(
  findingType: string,
  filters?: { jobId?: string; severity?: string },
): Promise<{ success?: boolean; updated?: number; error?: string }> {
  const response = await postJson(repairUrl('/findings/bulk'), {
    finding_type: findingType,
    action: 'dismiss',
    // the inbox's filters: only the rows the group row counted (review 5 W3-TT)
    job_id: filters?.jobId || undefined,
    severity: filters?.severity || undefined,
  });
  return (await response.json()) as { success?: boolean; updated?: number; error?: string };
}

/**
 * The view a selection was made in: the list's filters. Fix Selected and
 * Dismiss Selected send it, and the server acts only on ids that view still
 * lists (plus the library picked in the header), so a stale or wrong
 * selection can't reach another type, job or album (review 5 W3-TT).
 */
export interface FindingsViewScope {
  jobId?: string;
  status?: string;
  severity?: string;
  findingType?: string;
  q?: string;
  group?: FindingsQuery['group'];
}

export function viewScopeBody(scope: FindingsViewScope): Record<string, string> {
  const body: Record<string, string> = {};
  if (scope.jobId) body.job_id = scope.jobId;
  if (scope.status) body.status = scope.status;
  if (scope.severity) body.severity = scope.severity;
  if (scope.findingType) body.finding_type = scope.findingType;
  if (scope.q?.trim()) body.q = scope.q.trim();
  if (scope.group) {
    body.group_by = scope.group.groupBy;
    body.group_artist = scope.group.artist;
    if (scope.group.album !== null) body.group_album = scope.group.album;
  }
  return body;
}

export interface FixResult {
  success?: boolean;
  /** a bulk fix of a row the view no longer lists, refused by the server */
  refused?: boolean;
  message?: string;
  error?: string;
  /** the fix was held back by design, not failed — e.g. an incomplete
   *  album whose only missing tracks are other artists', fixed in bulk. */
  skipped_by_design?: boolean;
  /** a bulk re-tag filled the blank tags and left the ones that differ:
   *  the finding is still open for those. */
  partial?: boolean;
  /** tracks the album gate held back on this fix, including on a fix
   *  that otherwise succeeded. */
  other_artist_skipped?: number;
  /** an orphan delete stopped because a library track shares its filename. */
  needs_confirm?: boolean;
  library_paths?: string[];
  /** #2179: a bulk Keep Best left this duplicate open for a person, and why
   *  (same_recording, playlist, protected) */
  needs_you?: string;
}

/**
 * `fixRepairFinding` / `selectDuplicateToKeep` / `applyCoverArtTarget` — all
 * three POST the same endpoint; only the `fix_action` differs (an action name, a
 * track id to keep, or 'album'/'artist' for which image to apply).
 *
 * `bulk` must be set by any caller fixing MORE than the one finding the
 * user is looking at (the "Fix Selected" loop posts once per id but is a
 * bulk run). It decides whether the album completeness fixer may
 * wishlist other artists' tracks: only a fix of one specific finding
 * counts as asking for that album.
 */
/** #2829: what a Path Mismatch group fix would move, by folder */
export interface PathMismatchScopeGroup {
  from: string;
  to: string;
  from_root: string;
  to_root: string;
  kind: 'same' | 'cross' | 'outside';
  count: number;
}

export interface PathMismatchScope {
  total: number;
  same: number;
  cross: number;
  outside: number;
  unknown: number;
  groups: PathMismatchScopeGroup[];
}

export async function fetchPathMismatchScope(filters: {
  jobId?: string | null;
  severity?: string | null;
}): Promise<PathMismatchScope | null> {
  try {
    const body: { job_id?: string; severity?: string } = {};
    if (filters.jobId) body.job_id = filters.jobId;
    if (filters.severity) body.severity = filters.severity;
    const response = await postJson(repairUrl('/path-mismatch/scope'), body);
    if (!response.ok) return null;
    return (await response.json()) as PathMismatchScope;
  } catch {
    return null;
  }
}

export async function fixFinding(
  id: number,
  fixAction?: string | null,
  options?: { bulk?: boolean; scope?: FindingsViewScope },
): Promise<FixResult> {
  const body: { fix_action?: string; bulk?: boolean; scope?: Record<string, string> } = {};
  if (fixAction) body.fix_action = fixAction;
  if (options?.bulk) body.bulk = true;
  // the server refuses a bulk fix of a row this view no longer lists
  if (options?.scope) body.scope = viewScopeBody(options.scope);
  const response = await postJson(repairUrl(`/findings/${id}/fix`), body);
  return (await response.json()) as FixResult;
}

/** one place a cover can live, and what Apply Art does there (#2169) */
export interface CoverPlanStep {
  place: 'library' | 'files' | 'folder';
  action: 'write' | 'keep' | 'skip';
  why: string;
  count?: number;
  file?: string;
  /** the picked cover replaces the library's own (#2202) */
  replace?: boolean;
  /** the library's saved cover no longer loads (#2202) */
  broken?: boolean;
}

/** a cover Apply Art can take: one tile of the finding (#2202) */
export type CoverPick = 'library' | 'folder' | 'files' | 'found';

export const COVER_PICKS: readonly CoverPick[] = ['library', 'folder', 'files', 'found'];

/** a cover finding as it is now: the library, the files and the folder,
 *  the found cover and its source, and what Apply Art does in each (#2169).
 *  `choices` are the tiles with a picture, `pick` the best of them, and
 *  `plans` what Apply Art does with each one picked (#2202) */
export interface CoverFindingState {
  album_id: number;
  library: { has: boolean; locked: boolean; broken?: boolean; url: string | null };
  files: { with: number; without: number; unknown: number; url: string | null };
  folder: { file: string | null; exists: boolean; url: string | null };
  found: { url: string | null; source: string | null };
  settings: { embed: boolean; sidecar: boolean };
  plan: CoverPlanStep[];
  choices: CoverPick[];
  pick: CoverPick | null;
  plans: Partial<Record<CoverPick, CoverPlanStep[]>>;
}

/** null when the album left the library or the call failed: the finding
 *  still shows what the scan saw */
export async function fetchCoverFindingState(id: number): Promise<CoverFindingState | null> {
  try {
    const response = await fetch(repairUrl(`/findings/${id}/cover`));
    if (!response.ok) return null;
    const data = (await response.json()) as Partial<CoverFindingState> & { success?: boolean };
    // anything not shaped like a state is no state: the scan's view stands
    if (data.success !== true || !data.library || !data.files || !data.folder || !data.found)
      return null;
    const choices = Array.isArray(data.choices)
      ? data.choices.filter((pick): pick is CoverPick => COVER_PICKS.includes(pick))
      : [];
    return {
      ...data,
      plan: Array.isArray(data.plan) ? data.plan : [],
      choices,
      pick: data.pick && choices.includes(data.pick) ? data.pick : (choices[0] ?? null),
      plans: data.plans && typeof data.plans === 'object' ? data.plans : {},
    } as CoverFindingState;
  } catch {
    return null;
  }
}

/** one copy in a Keep Best preview (#2172) */
export interface KeepBestCopy {
  file_id: number;
  action: 'keep' | 'remove' | 'protected';
  path: string;
  playlists: string[];
  ignored_playlists: string[];
  playlists_covered: string[];
  playlist_moves: string[];
  playlists_blocked: string;
  protected_reasons: string[];
}

export interface KeepBestPreview {
  success: boolean;
  error?: string;
  kept_file_id?: number;
  move_playlist_entries?: boolean;
  copies?: KeepBestCopy[];
}

/** what Keep Best would do for a duplicate finding with this fix action,
 *  nothing changed (#2172). null when the call failed */
export async function fetchKeepBestPreview(
  id: number,
  action: string,
): Promise<KeepBestPreview | null> {
  try {
    const response = await fetch(
      repairUrl(`/findings/${id}/keep-best-preview?action=${encodeURIComponent(action)}`),
    );
    if (response.status >= 500) return null;
    return (await response.json()) as KeepBestPreview;
  } catch {
    return null;
  }
}

/** what a Keep Best all over the open duplicate findings in this view would
 *  do before it runs: how many go through and how many need you, with moving
 *  playlist entries off and on (#2179). null when the call failed */
export async function fetchKeepBestSummary(filters?: {
  jobId?: string;
  severity?: string;
}): Promise<KeepBestSummary | null> {
  const params = new URLSearchParams();
  if (filters?.jobId) params.set('job_id', filters.jobId);
  if (filters?.severity) params.set('severity', filters.severity);
  const query = params.toString();
  try {
    const response = await fetch(
      repairUrl(`/findings/keep-best-summary${query ? `?${query}` : ''}`),
    );
    if (!response.ok) return null;
    const data = (await response.json()) as Partial<KeepBestSummary> & { success?: boolean };
    if (data.success !== true) return null;
    return {
      total: data.total || 0,
      ready: data.ready || 0,
      ready_with_move: data.ready_with_move || 0,
      needs_you: data.needs_you || {},
      needs_you_with_move: data.needs_you_with_move || {},
    };
  } catch {
    return null;
  }
}

/** `resolveRepairFinding`. Response ignored by the vanilla. */
export async function resolveFinding(id: number): Promise<void> {
  await postJson(repairUrl(`/findings/${id}/resolve`));
}

/** `dismissRepairFinding`. Response ignored by the vanilla. */
export async function dismissFinding(id: number): Promise<void> {
  await postJson(repairUrl(`/findings/${id}/dismiss`));
}

/** Used by `bulkFixFindings`' inline dismiss paths, which DO check `resp.ok`. */
export async function dismissFindingChecked(id: number): Promise<boolean> {
  const response = await postJson(repairUrl(`/findings/${id}/dismiss`));
  return response.ok;
}

export interface AlbumActionResult {
  success?: boolean;
  total?: number;
  /** ids the server would not touch because they are not this group's */
  refused?: number;
  updated?: number;
  fixed?: number;
  failed?: number;
  skipped?: number;
  other_artist_skipped?: number;
  error?: string;
}

/**
 * Resolve Album / Dismiss All. The server picks the group's pending findings
 * by its own key and refuses any id outside it, so the tray can never act on
 * another album's rows (review 5 W3-TU-1).
 */
export async function albumFindingAction(
  action: 'fix' | 'dismiss',
  group: { groupBy: 'album' | 'artist'; artist: string; album: string | null },
  ids: number[],
  scope?: { jobId?: string; findingType?: string },
): Promise<AlbumActionResult> {
  const response = await postJson(repairUrl('/findings/album-action'), {
    action,
    group_by: group.groupBy,
    artist: group.artist,
    album: group.album,
    ids,
    job_id: scope?.jobId || undefined,
    finding_type: scope?.findingType || undefined,
  });
  const data = (await response.json()) as AlbumActionResult;
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

/** `bulkRepairAction`. `scope` is the view the ids were picked in; the
 *  server skips any id that view no longer lists and says how many in
 *  `refused` (review 5 W3-TT). */
export async function bulkFindingAction(
  ids: number[],
  action: string,
  scope?: FindingsViewScope,
): Promise<{ updated: number; refused: number }> {
  const body: { ids: number[]; action: string; scope?: Record<string, string> } = { ids, action };
  if (scope) body.scope = viewScopeBody(scope);
  const response = await postJson(repairUrl('/findings/bulk'), body);
  const data = (await response.json().catch(() => ({}))) as {
    updated?: number;
    refused?: number;
    error?: string;
  };
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return { updated: data.updated ?? 0, refused: data.refused ?? 0 };
}

export interface ClearFindingsResult {
  success?: boolean;
  deleted?: number;
  error?: string;
}

/** `clearRepairFindings` and the discography "Just Clear" path. */
/**
 * Delete findings matching the CURRENT filters.
 *
 * Takes the same shape the list query does, because the button promises
 * "matching current filters" and used to send only two of them — a user who
 * had searched for one album and pressed Clear lost every finding the job and
 * status filters matched (#1142). Anything added to `FindingsQuery` that
 * narrows the list has to be threaded through here too.
 */
export async function clearFindings(
  filters: Pick<FindingsQuery, 'jobId' | 'status' | 'severity' | 'findingType' | 'q' | 'group'>,
): Promise<ClearFindingsResult> {
  const body: Record<string, string> = {};
  if (filters.jobId) body.job_id = filters.jobId;
  if (filters.status) body.status = filters.status;
  if (filters.severity) body.severity = filters.severity;
  if (filters.findingType) body.finding_type = filters.findingType;
  if (filters.q?.trim()) body.q = filters.q.trim();
  // a drilled-in album or artist card (review 5 W3-TT-2)
  if (filters.group) {
    body.group_by = filters.group.groupBy;
    body.group_artist = filters.group.artist;
    if (filters.group.album !== null) body.group_album = filters.group.album;
  }
  const response = await postJson(repairUrl('/findings/clear'), body);
  return (await response.json()) as ClearFindingsResult;
}

export interface BulkFixStartResult {
  started?: boolean;
  already_running?: boolean;
  total?: number;
  error?: string;
}

/**
 * `fixAllMatchingFindings`. Runs in the BACKGROUND: at library scale a
 * synchronous fix-all outlives every browser and proxy timeout, so the user was
 * told it failed while the server quietly kept going. This returns immediately
 * and the caller polls `fetchBulkFixStatus`.
 */
export async function startBulkFix(options: {
  jobId?: string;
  severity?: string;
  fixAction?: string | null;
  /** Scopes the run to one finding type. A `fixAction` is only accepted when
   *  the resolved selection is a single type — the backend 400s otherwise,
   *  because one type's "delete" is another's "track id to keep". */
  findingType?: string;
  /** Skips every destructive type. What "Fix all safe" sends. */
  safeOnly?: boolean;
}): Promise<BulkFixStartResult> {
  const body: Record<string, string | boolean> = {};
  if (options.jobId) body.job_id = options.jobId;
  if (options.severity) body.severity = options.severity;
  if (options.fixAction) body.fix_action = options.fixAction;
  if (options.findingType) body.finding_type = options.findingType;
  if (options.safeOnly) body.safe_only = true;
  const response = await postJson(repairUrl('/findings/bulk-fix-start'), body);
  return (await response.json()) as BulkFixStartResult;
}

/**
 * `_watchBulkFixRun`'s poll and `_checkBulkFixResume`. Returns null on a
 * transient failure so the poller keeps going rather than declaring the run
 * finished — the vanilla's `catch { return; }` has exactly that effect.
 */
export async function fetchBulkFixStatus(): Promise<BulkFixStatus | null> {
  try {
    const response = await fetch(repairUrl('/bulk-fix/status'));
    return (await response.json()) as BulkFixStatus;
  } catch {
    return null;
  }
}

/** `stopBulkFixRun`. Fire and forget — the vanilla explicitly swallows failures. */
export function stopBulkFix(): void {
  void fetch(repairUrl('/bulk-fix/stop'), { method: 'POST' }).catch(() => {});
}

// ── Cache health ─────────────────────────────────────────────────────────────

/**
 * `_loadCacheHealthStats` / `openCacheHealthModal`. The inline bar hides itself
 * when both totals are zero; that check belongs to the caller, so this returns
 * the stats untouched.
 */
export async function fetchCacheHealth(): Promise<CacheHealthStats | null> {
  try {
    const response = await fetch('/api/repair/cache-health');
    if (!response.ok) return null;
    return (await response.json()) as CacheHealthStats;
  } catch {
    return null;
  }
}

// ── Database updater ─────────────────────────────────────────────────────────

/** `fetchAndUpdateDbStats`. */
export async function fetchDatabaseStats(): Promise<DatabaseStats | null> {
  try {
    const response = await fetch('/api/database/stats');
    if (!response.ok) return null;
    return (await response.json()) as DatabaseStats;
  } catch {
    return null;
  }
}

export interface StartDbUpdateResult {
  ok: boolean;
  error?: string;
}

/**
 * `handleDbUpdateButtonClick`.
 *
 * Checks BOTH the HTTP status and the body's success flag: a 200 carrying
 * `success: false` must not be mistaken for a started job (#859). Deep scan and
 * full refresh use distinct backend flags and deep takes precedence server-side,
 * so only its flag is sent when it is selected.
 */
export async function startDatabaseUpdate(
  refreshType: DbRefreshType,
): Promise<StartDbUpdateResult> {
  const body =
    refreshType === 'deep' ? { deep_scan: true } : { full_refresh: refreshType === 'full' };
  const response = await postJson('/api/database/update', body);
  const data = (await response.json().catch(() => ({}))) as { success?: boolean; error?: string };
  if (response.ok && data.success !== false) return { ok: true };
  return {
    ok: false,
    error:
      data.error ||
      i18nT('tools.api.failedStartUpdate', { defaultValue: 'Failed to start update.' }),
  };
}

/** `handleDbUpdateButtonClick`'s stop branch. */
export async function stopDatabaseUpdate(): Promise<boolean> {
  const response = await fetch('/api/database/update/stop', { method: 'POST' });
  return response.ok;
}

/**
 * `checkAndUpdateDbProgress` and `armDbUpdateSafetyPoll`'s tick. Null on failure
 * keeps the poll alive — the vanilla explicitly does NOT stop polling on a
 * network error.
 */
export async function fetchDbUpdateStatus(timeoutMs = 10000): Promise<DbUpdateState | null> {
  try {
    const response = await fetch('/api/database/update/status', {
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!response.ok) return null;
    return (await response.json()) as DbUpdateState;
  } catch {
    return null;
  }
}

// ── Reconcile IDs from file tags ─────────────────────────────────────────────

export interface StartReconcileResult {
  ok: boolean;
  error?: string;
}

/** `handleReconcileIdsButtonClick`. */
export async function startReconcileIds(): Promise<StartReconcileResult> {
  const response = await fetch('/api/library/reconcile-embedded-ids', { method: 'POST' });
  if (response.ok) return { ok: true };
  const data = (await response.json().catch(() => ({}))) as { error?: string };
  return {
    ok: false,
    error: data.error || i18nT('tools.api.couldNotStart', { defaultValue: 'could not start' }),
  };
}

/** `checkAndUpdateReconcileIdsProgress`. */
export async function fetchReconcileIdsStatus(
  timeoutMs = 10000,
): Promise<ReconcileIdsState | null> {
  try {
    const response = await fetch('/api/library/reconcile-embedded-ids/status', {
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!response.ok) return null;
    return (await response.json()) as ReconcileIdsState;
  } catch {
    return null;
  }
}

// ── Duplicate cleaner ────────────────────────────────────────────────────────

export interface StartDuplicateCleanResult {
  ok: boolean;
  error?: string;
}

/** `handleDuplicateCleanButtonClick`. */
export async function startDuplicateClean(): Promise<StartDuplicateCleanResult> {
  const response = await fetch('/api/duplicate-cleaner/start', {
    method: 'POST',
    headers: JSON_HEADERS,
  });
  if (response.ok) return { ok: true };
  const data = (await response.json().catch(() => ({}))) as { error?: string };
  return { ok: false, error: data.error };
}

/** `handleDuplicateCleanButtonClick`'s stop branch. */
export async function stopDuplicateClean(): Promise<boolean> {
  const response = await fetch('/api/duplicate-cleaner/stop', { method: 'POST' });
  return response.ok;
}

/** `checkAndUpdateDuplicateCleanProgress`. Null keeps the poll alive. */
export async function fetchDuplicateCleanStatus(
  timeoutMs = 10000,
): Promise<DuplicateCleanState | null> {
  try {
    const response = await fetch('/api/duplicate-cleaner/status', {
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!response.ok) return null;
    return (await response.json()) as DuplicateCleanState;
  } catch {
    return null;
  }
}

// ── Metadata updater ─────────────────────────────────────────────────────────

/** `handleMetadataUpdateButtonClick`. Throws with the server's message. */
export async function startMetadataUpdate(
  refreshIntervalDays: number,
  photoSource?: 'hd' | 'spotify',
): Promise<void> {
  const response = await postJson('/api/metadata/start', {
    refresh_interval_days: refreshIntervalDays,
    ...(photoSource ? { photo_source: photoSource } : {}),
  });
  const data = (await response.json()) as { success?: boolean; error?: string };
  if (!data.success) {
    throw new Error(
      data.error ||
        i18nT('tools.api.failedStartMetadataUpdate', {
          defaultValue: 'Failed to start metadata update',
        }),
    );
  }
}

/** `handleMetadataUpdateButtonClick`'s stop branch. */
export async function stopMetadataUpdate(): Promise<void> {
  const response = await fetch('/api/metadata/stop', { method: 'POST', headers: JSON_HEADERS });
  if (!response.ok) {
    throw new Error(
      i18nT('tools.api.failedStopMetadataUpdate', {
        defaultValue: 'Failed to stop metadata update',
      }),
    );
  }
}

/** `checkMetadataUpdateStatus` / `checkAndRestoreMetadataUpdateState`. */
export async function fetchMetadataUpdateStatus(): Promise<MetadataUpdateState | null> {
  try {
    const response = await fetch('/api/metadata/status');
    const data = (await response.json()) as { success?: boolean; status?: MetadataUpdateState };
    if (data.success && data.status) return data.status;
    return null;
  } catch {
    return null;
  }
}

// ── Media server + scan ──────────────────────────────────────────────────────

/**
 * `checkAndHideMetadataUpdaterForNonPlex` / `checkAndShowMediaScanForPlex`.
 * Both call this; the metadata card shows for Plex AND Jellyfin, the scan card
 * for Plex only.
 */
export async function fetchActiveMediaServer(): Promise<string | null> {
  try {
    const response = await fetch('/api/active-media-server');
    const data = (await response.json()) as { success?: boolean; active_server?: string };
    return data.success ? (data.active_server ?? null) : null;
  } catch {
    return null;
  }
}

export interface ScanRequestResult {
  success?: boolean;
  error?: string;
  scan_info?: { delay_seconds?: number } | null;
}

/** `handleMediaScanButtonClick`. The delay drives the countdown before polling. */
export async function requestMediaScan(reason: string): Promise<ScanRequestResult> {
  const response = await postJson('/api/scan/request', { reason });
  return (await response.json()) as ScanRequestResult;
}

/** `handleMediaScanButtonClick`'s completion poll. */
export async function fetchMediaScanStatus(): Promise<MediaScanStatus | null> {
  try {
    const response = await fetch('/api/scan/status');
    const data = (await response.json()) as { success?: boolean; status?: MediaScanStatus };
    if (data.success && data.status) return data.status;
    return null;
  } catch {
    return null;
  }
}

// ── Backups ──────────────────────────────────────────────────────────────────

/** `loadBackupList`. */
export async function fetchBackups(): Promise<BackupListResponse | null> {
  try {
    const response = await fetch('/api/database/backups');
    const data = (await response.json()) as BackupListResponse;
    return data.success ? data : null;
  } catch {
    return null;
  }
}

export interface BackupNowResult {
  success?: boolean;
  size_mb?: number;
  error?: string;
}

/** `handleBackupNowClick`. */
export function createBackup(report?: (message: string) => void): Promise<BackupNowResult> {
  return runBackup('/api/database/backup', report);
}

/** `downloadBackup` builds an <a> rather than fetching; this is just the URL. */
export function backupDownloadUrl(filename: string): string {
  return `/api/database/backups/${encodeURIComponent(filename)}/download`;
}

export interface RestoreBackupResult {
  success?: boolean;
  restored_from?: string;
  artist_count?: number;
  safety_backup?: string;
  version_warning?: string;
  /** Set when the backup was taken on a different SoulSync version; the caller
   *  confirms and retries with force. */
  version_mismatch?: boolean;
  backup_version?: string;
  current_version?: string;
  error?: string;
}

/** `restoreBackup`. `force` re-sends after the version-mismatch confirmation. */
export async function restoreBackup(filename: string, force = false): Promise<RestoreBackupResult> {
  const url = `/api/database/backups/${encodeURIComponent(filename)}/restore`;
  const response = force ? await postJson(url, { force: true }) : await postJson(url);
  return (await response.json()) as RestoreBackupResult;
}

/** `deleteBackup`. */
export async function deleteBackup(
  filename: string,
): Promise<{ success?: boolean; deleted?: string; error?: string }> {
  const response = await fetch(`/api/database/backups/${encodeURIComponent(filename)}`, {
    method: 'DELETE',
  });
  return (await response.json()) as { success?: boolean; deleted?: string; error?: string };
}

// ── Metadata cache ───────────────────────────────────────────────────────────

/** `loadMetadataCacheStats`. Silently null — the cache may not be initialised. */
export async function fetchMetadataCacheStats(): Promise<MetadataCacheStats | null> {
  try {
    const response = await fetch('/api/metadata-cache/stats');
    if (!response.ok) return null;
    return (await response.json()) as MetadataCacheStats;
  } catch {
    return null;
  }
}

export interface ClearCacheResult {
  success?: boolean;
  cleared?: number;
}

/** `clearMetadataCache`. */
export async function clearMetadataCache(): Promise<ClearCacheResult> {
  const response = await fetch('/api/metadata-cache/clear', { method: 'DELETE' });
  return (await response.json()) as ClearCacheResult;
}

/**
 * `clearMetadataCacheBySource`. Same endpoint as clear-all with a `source` query
 * param, NOT a separate route (web_server.py has exactly two clear routes:
 * `/clear` and `/clear-musicbrainz`).
 *
 * The vanilla interpolates the source raw; encoded here because it costs nothing
 * for the current values (spotify/itunes/deezer/beatport/discogs are all
 * URL-safe) and stops a future source name from breaking the query.
 */
export async function clearMetadataCacheBySource(source: string): Promise<ClearCacheResult> {
  const response = await fetch(`/api/metadata-cache/clear?source=${encodeURIComponent(source)}`, {
    method: 'DELETE',
  });
  return (await response.json()) as ClearCacheResult;
}

/**
 * `clearMusicBrainzCache`. `failedOnly` is also how the Failed MB Lookups modal
 * clears everything, so the two share this call.
 */
export async function clearMusicBrainzCache(failedOnly = false): Promise<ClearCacheResult> {
  const url = failedOnly
    ? '/api/metadata-cache/clear-musicbrainz?failed_only=true'
    : '/api/metadata-cache/clear-musicbrainz';
  const response = await fetch(url, { method: 'DELETE' });
  return (await response.json()) as ClearCacheResult;
}

// ── Blacklist ────────────────────────────────────────────────────────────────

export interface BlacklistEntry {
  id: number;
  track_artist?: string | null;
  track_title?: string | null;
  blocked_filename?: string | null;
  blocked_username?: string | null;
  created_at?: string | null;
}

/**
 * `loadBlacklistCount` and `openBlacklistModal` hit the same endpoint but read
 * it DIFFERENTLY, so both flags are returned rather than one collapsed answer:
 *
 * - the count does `data.entries?.length || 0` and never looks at `success`
 * - the modal treats `!data.success` as an empty list, even if entries came back
 *
 * Collapsing that to "just the entries" would make the modal show rows the
 * vanilla hides. Each caller reproduces its own behaviour from these two fields.
 */
export async function fetchBlacklist(): Promise<{
  success: boolean;
  entries: BlacklistEntry[];
}> {
  try {
    const response = await fetch('/api/library/blacklist');
    const data = (await response.json()) as { success?: boolean; entries?: BlacklistEntry[] };
    return { success: Boolean(data.success), entries: data.entries || [] };
  } catch {
    return { success: false, entries: [] };
  }
}

/** `_removeBlacklistEntry`. */
export async function removeBlacklistEntry(id: number): Promise<boolean> {
  const response = await fetch(`/api/library/blacklist/${id}`, { method: 'DELETE' });
  const data = (await response.json()) as { success?: boolean };
  return Boolean(data.success);
}

// ── Discovery pool (stats only) ──────────────────────────────────────────────

/**
 * `loadDiscoveryPoolStats` — just the two card counters. The modal itself stays
 * in stats-automations.js and is opened by name, so its endpoints aren't here.
 *
 * NULL, not zeroes, when the payload has no `stats`. The vanilla reads
 * `data.stats.matched` unguarded, so a missing `stats` throws into an empty
 * catch and the card keeps whatever it was showing — which on first load is the
 * em dash placeholder. Returning zeroes here would print a confident "0 matched"
 * over a pool that simply failed to load.
 */
export async function fetchDiscoveryPoolStats(): Promise<DiscoveryPoolStats | null> {
  try {
    const response = await fetch('/api/discovery-pool');
    const data = (await response.json()) as { stats?: DiscoveryPoolStats };
    if (!data.stats) return null;
    return { matched: data.stats.matched || 0, failed: data.stats.failed || 0 };
  } catch {
    return null;
  }
}

// ── Artist lookup (findings → artist page) ───────────────────────────────────

/**
 * `openFindingArtist`'s fallback for findings that predate the stored
 * `artist_id`. limit=50 because the search is a CONTAINS match sorted
 * alphabetically, so a short name ("Low") can sort behind many substring hits
 * and a small page would push the exact match off page one.
 */
export async function searchLibraryArtists(
  name: string,
  limit = 50,
): Promise<Array<{ id: string | number; name: string }>> {
  const response = await fetch(
    `/api/library/artists?search=${encodeURIComponent(name)}&limit=${limit}`,
  );
  const data = (await response.json()) as {
    artists?: Array<{ id: string | number; name: string }>;
  };
  return data?.artists || [];
}

/** Exact (case-insensitive) name match only — the vanilla refuses to guess a
 *  fuzzy result and says so instead. */
export function findExactArtist<T extends { name?: string | null; id?: unknown }>(
  artists: readonly T[],
  name: string,
): T | null {
  const match = artists.find((artist) => (artist.name || '').toLowerCase() === name.toLowerCase());
  return match && match.id != null ? match : null;
}

export type { RepairFinding };
