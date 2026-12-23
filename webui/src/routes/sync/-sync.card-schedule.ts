/**
 * A playlist's sync interval, on its card.
 *
 * The Auto-Sync modal expresses one integer per playlist with ten preset lanes
 * (plus one more for every custom interval anyone has ever created), a
 * filterable sidebar with source groups and expandable variant sub-groups,
 * drop highlighting, and a bulk popover with its own custom-interval expander.
 * A dropdown on the card sets the same value with none of that.
 *
 * The board is not removed — it stays as a VIEW, which is what it is good at:
 * seeing everything on one cadence at a glance. What changes is that it is no
 * longer the only way to set the value.
 *
 * ONE ENDPOINT, LAZILY. `useAutoSync` loads five endpoints and only when the
 * modal opens; cards need intervals on every visit, and paying five requests
 * per page load to render a dropdown would undo the page's own speed. So this
 * fetches `/api/automations` alone and reuses `buildAutoSyncScheduleState` to
 * read it — the same pure builder the board uses, so the card and the board can
 * never disagree about what a playlist is scheduled for.
 */

import { useCallback, useEffect, useState } from 'react';

import { t as i18nT } from '@/i18n';

import type { AutoSyncHistoryEntry, MirroredRow } from './-sync.autosync';

import {
  createAutomation,
  deleteAutomation,
  fetchAutomations,
  fetchPipelineHistory,
  updateAutomation,
} from './-sync.api';
import {
  AUTO_SYNC_BUCKETS,
  autoSyncCanSchedulePlaylist,
  autoSyncEnabledFlag,
  autoSyncIntervalLabel,
  autoSyncIsPipelineAutomation,
  autoSyncIsScheduleOwned,
  autoSyncNextRunLabel,
  autoSyncIsPersonalizedAutomation,
  autoSyncPersonalizedEntry,
  autoSyncSchedulePayload,
  autoSyncSsdId,
  autoSyncSsdTarget,
  autoSyncTriggerForHours,
  autoSyncWeeklyLabel,
  autoSyncWeeklyTrigger,
  buildAutoSyncScheduleState,
  detectBrowserTimezone,
} from './-sync.autosync';

/** What a card knows about its own schedule. */
export interface CardSchedule {
  /** Hours between runs, or null when it runs on a weekly day instead. */
  hours: number | null;
  /** The automation backing it, needed to update or delete. */
  automationId: number | string;
  /** True when the schedule is a weekly day rather than an interval. */
  weekly: boolean;
  /** The weekly trigger itself, so the editor can open on what is set. */
  weeklyConfig?: { days: string[]; time: string; tz: string };
  /** When it next runs, as the automation reports it. */
  nextRun?: string | null;
  /** The row's own action config, carried through a reschedule (#1704). */
  actionConfig?: Record<string, unknown>;
}

export type CardScheduleMap = Readonly<Record<string, CardSchedule>>;

/** The options a card's dropdown offers, plus its "off" entry. */
export const CARD_SCHEDULE_OPTIONS: readonly { value: string; label: string }[] = [
  {
    value: '',
    get label() {
      return i18nT('sync.autosync.notScheduled', { defaultValue: 'Not scheduled' });
    },
  },
  ...AUTO_SYNC_BUCKETS.map((h) => ({
    value: String(h),
    get label() {
      return autoSyncIntervalLabel(h);
    },
  })),
];

/**
 * Whether an enabled, owned Playlist Pipeline automation covers every mirrored
 * playlist ("Process all mirrored playlists"). #1289: such a playlist is
 * scheduled even though it has no per-playlist automation row.
 *
 * Only timer triggers count: 'schedule', 'daily_time', 'weekly_time',
 * 'monthly_time' — the four the backend scheduler treats as self-running
 * (core/automation/schedule.py::next_run_at). A manual- or event-trigger
 * "process all" pipeline runs nothing on its own.
 *
 * Deliberately does not validate trigger_config: a misconfigured automation
 * is broken as an automation, which the Automations page surfaces; this
 * predicate answers whether an enabled, owned all-pipeline exists on a timer.
 */
export function hasAllPlaylistPipeline(automations: unknown[]): boolean {
  const TIMER_TRIGGERS = ['schedule', 'daily_time', 'weekly_time', 'monthly_time'];
  return (automations || []).some((auto) => {
    const a = auto as {
      action_config?: { all?: unknown };
      trigger_type?: string;
    } | null;
    if (!autoSyncIsPipelineAutomation(a)) return false;
    if (!autoSyncIsScheduleOwned(a)) return false;
    if (!autoSyncEnabledFlag(a)) return false;
    if (!TIMER_TRIGGERS.includes(a?.trigger_type ?? '')) return false;
    const all = a?.action_config?.all;
    return all === true || all === 'true';
  });
}

/**
 * Read every owned schedule out of an automations payload.
 *
 * Delegates to the board's own builder rather than re-deriving: the mapping
 * from an automation to "this playlist runs every N hours" has real subtlety in
 * it (ownership, trigger shape, id extraction) and two copies would drift.
 */
export function cardSchedulesFrom(automations: unknown[]): CardScheduleMap {
  // a personalized schedule names its playlist by kind and variant, not by a
  // mirrored id, and the builder can only place it on a row it is handed. so
  // it gets one stand-in row per scheduled kind, keyed `ssd:<ssd id>`: a
  // "refresh & mirror" copy of daily mix 1 read "not scheduled" while its
  // daily automation ran fine
  const standIns: MirroredRow[] = [];
  const standInKey = new Map<string, string>();
  for (const auto of (automations || []) as never[]) {
    if (!autoSyncIsPersonalizedAutomation(auto)) continue;
    const entry = autoSyncPersonalizedEntry(auto);
    if (!entry) continue;
    const ssdId = autoSyncSsdId(entry);
    if (standIns.some((r) => r.source_playlist_id === ssdId)) continue;
    const id = -(standIns.length + 1);
    standIns.push({
      id,
      source: 'soulsync_discovery',
      source_playlist_id: ssdId,
      kind: entry.kind,
      variant: entry.variant,
      _personalized: true,
    });
    standInKey.set(String(id), `ssd:${ssdId}`);
  }
  const state = buildAutoSyncScheduleState(standIns, (automations || []) as never[]);
  const out: Record<string, CardSchedule> = {};
  const keyOf = (playlistId: string) => standInKey.get(playlistId) ?? playlistId;
  for (const [rawId, entry] of Object.entries(state.playlistSchedules)) {
    const playlistId = keyOf(rawId);
    out[playlistId] = {
      hours: entry.hours,
      automationId: entry.automation_id,
      weekly: false,
      nextRun: entry.next_run ?? null,
      actionConfig: entry.action_config,
    };
  }
  for (const [rawId, entry] of Object.entries(state.weeklySchedules)) {
    const playlistId = keyOf(rawId);
    // A weekly schedule has no interval to show. The card says so rather than
    // pretending it is unscheduled, which would invite someone to overwrite a
    // weekly plan by picking an hourly one without realising.
    out[playlistId] = {
      hours: null,
      automationId: entry.automation_id,
      weekly: true,
      nextRun: entry.next_run ?? null,
      actionConfig: entry.action_config,
      weeklyConfig: {
        days: Array.isArray(entry.days) ? [...entry.days] : [],
        // autoSyncWeeklyTrigger's own fallback, kept in step with it.
        time: entry.time || '09:00',
        tz: entry.tz || detectBrowserTimezone(),
      },
    };
  }
  return out;
}

/**
 * A row's schedule: its own (by mirrored id), or for a discovery mirror the
 * schedule its personalized playlist runs on.
 */
export function cardScheduleFor(
  schedules: CardScheduleMap,
  row: MirroredRow | null | undefined,
): CardSchedule | undefined {
  if (!row) return undefined;
  const own = row.id !== undefined ? schedules[String(row.id)] : undefined;
  if (own) return own;
  const target = autoSyncSsdTarget(row);
  return target ? schedules[`ssd:${autoSyncSsdId(target)}`] : undefined;
}

/**
 * The label a card shows for its current schedule.
 *
 * `now` is optional so the cadence alone is still available; when it is given,
 * the NEXT RUN rides along. The board showed both ("Every 6 hours · next in
 * 3h") and the cadence on its own answers a different, weaker question — how
 * often, but not whether anything is about to happen.
 */
export function cardScheduleLabel(
  schedule: CardSchedule | undefined,
  now?: number,
  coveredByAllPipeline = false,
): string {
  // #1289: a playlist covered by an "all mirrored playlists" pipeline is
  // scheduled even without its own automation row.
  const notScheduled = () => i18nT('sync.autosync.notScheduled', { defaultValue: 'Not scheduled' });
  if (!schedule) {
    return coveredByAllPipeline
      ? i18nT('sync.autosync.allPlaylistsPipeline', { defaultValue: 'All-playlists pipeline' })
      : notScheduled();
  }
  const hasBase = schedule.weekly || !!schedule.hours;
  const base = schedule.weekly
    ? i18nT('sync.autosync.weekly', { defaultValue: 'Weekly' })
    : schedule.hours
      ? autoSyncIntervalLabel(schedule.hours)
      : notScheduled();
  if (now === undefined || !hasBase) return base;
  const next = autoSyncNextRunLabel(schedule.nextRun, now);
  return next
    ? i18nT('sync.autosync.scheduleWithNextRun', {
        defaultValue: '{{base}} · {{next}}',
        base,
        next,
      })
    : base;
}

export interface CardScheduleController {
  schedules: CardScheduleMap;
  /** This row's schedule, wherever it is keyed (see cardScheduleFor). */
  scheduleFor: (row: MirroredRow | null | undefined) => CardSchedule | undefined;
  /** True when an enabled, owned Playlist Pipeline covers all mirrored playlists (#1289). */
  hasAllPipeline: boolean;
  /**
   * Recent pipeline runs, for the repeated-failure signal the board's `!` / `⚠`
   * glyph carried. The card's ring reports the CURRENT run; this reports the
   * pattern — "the last three all failed" — which nothing else on the page says.
   */
  history: AutoSyncHistoryEntry[];
  /** Null until the first load lands — cards render no control before then. */
  loaded: boolean;
  /** Set an interval, or pass null to unschedule. */
  set: (row: MirroredRow, hours: number | null) => Promise<void>;
  /** Set a weekly cadence. Replaces an hourly one rather than sitting beside it. */
  setWeekly: (
    row: MirroredRow,
    weekly: { days: string[]; time?: string; tz?: string },
  ) => Promise<void>;
  /** Playlist ids currently being written, so a card can disable its select. */
  busy: ReadonlySet<string>;
  /**
   * Re-read the automations.
   *
   * Every write here already refreshes itself, so this exists for cadences
   * changed ELSEWHERE — the Bulk schedule modal holds its own copy of the same
   * automations, and nothing told this map when that copy changed.
   */
  reload: () => Promise<void>;
}

export interface UseCardSchedulesOptions {
  toast?: (message: string, kind: string) => void;
}

export function useCardSchedules(options: UseCardSchedulesOptions = {}): CardScheduleController {
  const [schedules, setSchedules] = useState<CardScheduleMap>({});
  const [hasAllPipeline, setHasAllPipeline] = useState(false);
  const [history, setHistory] = useState<AutoSyncHistoryEntry[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState<ReadonlySet<string>>(() => new Set());

  const load = useCallback(async () => {
    try {
      // In PARALLEL, so the health signal costs no added latency. The history
      // window is bounded (the endpoint caps at 100), which means a playlist
      // whose runs fall outside it simply shows no signal — the same as it
      // looked to anyone who never opened the Auto-Sync modal.
      const [res, historyRes] = await Promise.all([
        fetchAutomations(),
        fetchPipelineHistory(100).catch(() => null),
      ]);
      const data = (await res.json()) as { automations?: unknown[] } | unknown[];
      const rows = Array.isArray(data) ? data : (data.automations ?? []);
      setSchedules(cardSchedulesFrom(rows));
      setHasAllPipeline(hasAllPlaylistPipeline(rows));

      if (historyRes) {
        const payload = (await historyRes.json()) as { history?: AutoSyncHistoryEntry[] };
        setHistory(Array.isArray(payload.history) ? payload.history : []);
      }
    } catch {
      // Best-effort: a card without its interval still works, and a failed
      // read must not stop the library rendering.
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const set = useCallback(
    async (row: MirroredRow, hours: number | null) => {
      // MirroredRow.id is optional on the type; a row without one cannot be
      // scheduled at all, and guessing an id would schedule the wrong playlist.
      if (row.id === undefined) return;
      const playlistId = String(row.id);
      const toast = options.toast ?? ((m: string, k: string) => window.showToast?.(m, k));

      if (hours !== null && !autoSyncCanSchedulePlaylist(row)) {
        toast(
          i18nT('sync.autosync.sourceCannotRefresh', {
            defaultValue: 'That playlist source cannot be refreshed by Auto-Sync.',
          }),
          'info',
        );
        return;
      }

      setBusy((prev) => new Set(prev).add(playlistId));
      try {
        const existing = cardScheduleFor(schedules, row);
        if (hours === null) {
          if (!existing) return;
          const res = await deleteAutomation(existing.automationId);
          if (!res.ok) {
            throw new Error(
              i18nT('sync.autosync.failedToUnschedule', { defaultValue: 'Failed to unschedule' }),
            );
          }
          toast(
            i18nT('sync.autosync.noLongerScheduledToast', {
              defaultValue: '{{name}} is no longer scheduled',
              name:
                row.name || i18nT('sync.autosync.playlistFallback', { defaultValue: 'Playlist' }),
            }),
            'success',
          );
        } else {
          const payload = autoSyncSchedulePayload(
            row,
            row.id,
            {
              trigger_type: 'schedule',
              trigger_config: autoSyncTriggerForHours(hours),
            },
            existing?.actionConfig,
          );
          // A weekly schedule is REPLACED rather than updated in place: the two
          // are different trigger shapes, and updating one into the other is
          // how you end up with a row that claims both.
          const res =
            existing && !existing.weekly
              ? await updateAutomation(existing.automationId, payload)
              : await createAutomation(payload);
          const data = (await res.json()) as { error?: string };
          if (!res.ok || data.error) {
            throw new Error(
              data.error ||
                i18nT('sync.autosync.failedToSaveSchedule', {
                  defaultValue: 'Failed to save schedule',
                }),
            );
          }
          if (existing?.weekly) await deleteAutomation(existing.automationId);
          toast(
            i18nT('sync.autosync.syncsIntervalToast', {
              defaultValue: '{{name}} syncs {{interval}}',
              name:
                row.name || i18nT('sync.autosync.playlistFallback', { defaultValue: 'Playlist' }),
              interval: autoSyncIntervalLabel(hours),
            }),
            'success',
          );
        }
        await load();
      } catch (err) {
        toast(
          i18nT('sync.autosync.errorToast', {
            defaultValue: 'Error: {{message}}',
            message: err instanceof Error ? err.message : String(err),
          }),
          'error',
        );
      } finally {
        setBusy((prev) => {
          const next = new Set(prev);
          next.delete(playlistId);
          return next;
        });
      }
    },
    [schedules, load, options.toast],
  );

  const setWeekly = useCallback(
    async (row: MirroredRow, weekly: { days: string[]; time?: string; tz?: string }) => {
      if (row.id === undefined) return;
      const playlistId = String(row.id);
      const toast = options.toast ?? ((m: string, k: string) => window.showToast?.(m, k));

      if (!autoSyncCanSchedulePlaylist(row)) {
        toast(
          i18nT('sync.autosync.sourceCannotRefresh', {
            defaultValue: 'That playlist source cannot be refreshed by Auto-Sync.',
          }),
          'info',
        );
        return;
      }
      const config = autoSyncWeeklyTrigger(weekly);
      // Refused here as well as in the editor, because a preset reaches this
      // without passing through the editor at all.
      if (!config.days.length) {
        toast(
          i18nT('sync.autosync.pickAtLeastOneDay', {
            defaultValue: 'Pick at least one day for the weekly schedule.',
          }),
          'error',
        );
        return;
      }

      setBusy((prev) => new Set(prev).add(playlistId));
      try {
        const existing = cardScheduleFor(schedules, row);
        const payload = autoSyncSchedulePayload(
          row,
          row.id,
          {
            trigger_type: 'weekly_time',
            trigger_config: config,
          },
          existing?.actionConfig,
        );
        // An HOURLY row is a different trigger shape, so it is replaced rather
        // than updated into a weekly one — updating across shapes is how you
        // end up with a row that claims both.
        const res = existing?.weekly
          ? await updateAutomation(existing.automationId, payload)
          : await createAutomation(payload);
        const data = (await res.json()) as { error?: string };
        if (!res.ok || data.error) {
          throw new Error(
            data.error ||
              i18nT('sync.autosync.failedToSaveSchedule', {
                defaultValue: 'Failed to save schedule',
              }),
          );
        }
        if (existing && !existing.weekly) await deleteAutomation(existing.automationId);
        toast(
          i18nT('sync.autosync.syncsIntervalToast', {
            defaultValue: '{{name}} syncs {{interval}}',
            name: row.name || i18nT('sync.autosync.playlistFallback', { defaultValue: 'Playlist' }),
            interval: autoSyncWeeklyLabel(config),
          }),
          'success',
        );
        await load();
      } catch (err) {
        toast(
          i18nT('sync.autosync.errorToast', {
            defaultValue: 'Error: {{message}}',
            message: err instanceof Error ? err.message : String(err),
          }),
          'error',
        );
      } finally {
        setBusy((prev) => {
          const next = new Set(prev);
          next.delete(playlistId);
          return next;
        });
      }
    },
    [schedules, load, options.toast],
  );

  const scheduleFor = useCallback(
    (row: MirroredRow | null | undefined) => cardScheduleFor(schedules, row),
    [schedules],
  );

  return {
    schedules,
    scheduleFor,
    hasAllPipeline,
    history,
    loaded,
    set,
    setWeekly,
    busy,
    reload: load,
  };
}
