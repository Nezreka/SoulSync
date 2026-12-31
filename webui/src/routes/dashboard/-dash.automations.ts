/**
 * Pure core for the dashboard's Automations card — the live/upcoming view of
 * /api/automations, beside the Sync band.
 *
 * Playlist-pipeline and personalized-pipeline automations are EXCLUDED here:
 * those are the Sync band's rows, and showing them twice would recreate the
 * duplication the band merge just removed. This card is everything else the
 * engine runs — watchlist scans, wishlist processing, backups, notifications.
 *
 * Trigger labels reuse the Auto-Sync formatters where the vocabulary
 * overlaps (intervalLabel / weeklyLabel); the timed variants follow
 * automation_engine.py's trigger map (:460 — schedule, daily_time,
 * weekly_time, monthly_time) and everything else renders as an event.
 */

import { automationName } from '@/features/automations/names';
import { t as i18nT } from '@/i18n';

import { automationOutcome } from '../automations/-automations.format';
import { intervalLabel, nextRunText, parseDbUtc, weeklyLabel } from './-dash.autosync';
import { relativeTime } from './-dash.library';

export interface AutomationApiRow {
  id: number | string;
  name?: string;
  enabled?: number | boolean;
  trigger_type?: string;
  trigger_config?: Record<string, unknown> | string | null;
  action_type?: string;
  last_run?: string | null;
  next_run?: string | null;
  run_count?: number;
  last_error?: string | null;
  /** the handler's own result dict; -automations.format puts it into words */
  last_result?: unknown;
  is_system?: number | boolean;
  [key: string]: unknown;
}

/** The Sync band's rows — never duplicated here. */
const SYNCBAND_ACTIONS = new Set(['playlist_pipeline', 'personalized_pipeline']);

/** This dashboard is the MUSIC side; the shared engine also runs the video
 *  side's automations, whose action types all carry the video_ prefix
 *  (core/automation/handlers/registration.py) — they belong to the video
 *  dashboard, not here (Boulder's report). */
function isVideoAction(actionType: string): boolean {
  return actionType.startsWith('video_');
}

function config(row: AutomationApiRow): Record<string, unknown> {
  const raw = row.trigger_config;
  if (raw && typeof raw === 'object') return raw as Record<string, unknown>;
  if (typeof raw === 'string') {
    try {
      return JSON.parse(raw) as Record<string, unknown>;
    } catch {
      return {};
    }
  }
  return {};
}

/** autoSyncHoursFromTrigger's unit math (auto-sync.js:52). */
function hoursFrom(cfg: Record<string, unknown>): number {
  const interval = parseInt(String(cfg.interval), 10) || 0;
  const unit = String(cfg.unit || 'hours');
  if (!interval) return 0;
  if (unit === 'minutes') return Math.max(1, Math.round(interval / 60));
  if (unit === 'days') return interval * 24;
  if (unit === 'weeks') return interval * 168;
  return interval;
}

function humanizeEvent(name: string): string {
  return name.replace(/[_.]/g, ' ').trim();
}

export function triggerLabel(row: AutomationApiRow): string {
  const cfg = config(row);
  const type = row.trigger_type || '';
  if (type === 'schedule') {
    const hours = hoursFrom(cfg);
    return hours
      ? intervalLabel(hours)
      : i18nT('dashboard.automations.triggerScheduled', { defaultValue: 'Scheduled' });
  }
  if (type === 'daily_time') {
    return i18nT('dashboard.automations.triggerDaily', {
      defaultValue: 'Daily @ {{time}}',
      time: String(cfg.time || '00:00'),
    });
  }
  if (type === 'weekly_time') {
    return weeklyLabel(
      String(cfg.time || '00:00'),
      Array.isArray(cfg.days) ? (cfg.days as string[]) : [],
    );
  }
  if (type === 'monthly_time') {
    return i18nT('dashboard.automations.triggerMonthly', {
      defaultValue: 'Monthly · day {{day}} @ {{time}}',
      day: String(cfg.day ?? 1),
      time: String(cfg.time || '00:00'),
    });
  }
  const event = String(cfg.event || cfg.event_type || type || 'event');
  return i18nT('dashboard.automations.triggerEvent', {
    defaultValue: 'On {{event}}',
    event: humanizeEvent(event),
  });
}

export interface AutomationProgressState {
  status?: string;
  phase?: string;
  progress?: number;
  [key: string]: unknown;
}

export interface AutomationCardRow {
  id: number | string;
  name: string;
  /** showAutomationHistory needs it (the shared run-history modal). */
  actionType: string;
  trigger: string;
  enabled: boolean;
  nextRun: string | null;
  /** next_run as epoch ms, for the dashboard's timeline; null when it has none */
  nextRunAt: number | null;
  lastRun: {
    ago: string;
    ok: boolean;
    error: string | null;
    /** when it ran, epoch ms: the Just ran list sorts on it */
    at: number;
    /** what the run did, in words: the handler's own outcome, or "Completed" */
    said: string;
  } | null;
  /** Live state from /api/automations/progress while a run is in flight. */
  running: { phase: string; progress: number } | null;
  runCount: number;
  /** the install's own automation: only an admin runs or pauses it (S4) */
  system: boolean;
}

/** How far ahead the dashboard's Up next line looks. */
export const UP_NEXT_WINDOW_MS = 60 * 60 * 1000;

export interface UpNextMark {
  id: number | string;
  name: string;
  /** 0-100 along the line */
  at: number;
  running: boolean;
  /** how many runs this mark stands for: runs that land close together are
   *  one mark with a number, not a smear of overlapping dots */
  count: number;
  /** every run in the mark, for its tooltip */
  names: string[];
  /** the same runs by id, in the same order: the hover card looks each up */
  ids: Array<number | string>;
}

/** Marks closer than this (percent of the line) are drawn as one. */
export const UP_NEXT_MERGE_PCT = 2.4;

/** Fold marks that land almost on top of each other into one. The first of
 *  a group keeps its place and its name; a running mark never merges. */
export function groupUpNextMarks(marks: readonly UpNextMark[]): UpNextMark[] {
  const sorted = [...marks].sort((a, b) => Number(b.running) - Number(a.running) || a.at - b.at);
  const out: UpNextMark[] = [];
  for (const mark of sorted) {
    const last = out[out.length - 1];
    if (last && !last.running && !mark.running && mark.at - last.at <= UP_NEXT_MERGE_PCT) {
      last.count += 1;
      last.names.push(mark.name);
      last.ids.push(mark.id);
    } else {
      out.push({ ...mark, names: [...mark.names], ids: [...mark.ids] });
    }
  }
  return out;
}

/** The runs that finished most recently, newest first: the Just ran list. */
export function justRan(rows: readonly AutomationCardRow[], max = 4): AutomationCardRow[] {
  return rows
    .filter((row) => row.lastRun && Number.isFinite(row.lastRun.at) && !row.running)
    .sort((a, b) => (b.lastRun?.at ?? 0) - (a.lastRun?.at ?? 0))
    .slice(0, max);
}

/**
 * The marks on the Up next line: one per automation running now or due
 * inside the window, placed by how soon it runs. A run already under way
 * sits at the start. Anything further out is not on the line, it is in the
 * list under it.
 */
export function upNextMarks(
  rows: readonly AutomationCardRow[],
  nowMs: number,
  windowMs: number = UP_NEXT_WINDOW_MS,
): UpNextMark[] {
  const marks: UpNextMark[] = [];
  for (const row of rows) {
    if (row.running) {
      marks.push({
        id: row.id,
        name: row.name,
        at: 0,
        running: true,
        count: 1,
        names: [row.name],
        ids: [row.id],
      });
      continue;
    }
    if (!row.enabled || row.nextRunAt === null) continue;
    const ahead = row.nextRunAt - nowMs;
    if (ahead > windowMs) continue;
    marks.push({
      id: row.id,
      name: row.name,
      at: Math.round((Math.max(0, ahead) / windowMs) * 1000) / 10,
      running: false,
      count: 1,
      names: [row.name],
      ids: [row.id],
    });
  }
  return marks;
}

export function automationCardRows(
  rows: AutomationApiRow[],
  nowMs: number,
  progress: Record<string, AutomationProgressState> = {},
  /** the video dashboard shows only video_* actions; music, everything else */
  side: 'music' | 'video' = 'music',
): AutomationCardRow[] {
  const out: AutomationCardRow[] = [];
  for (const row of rows || []) {
    const actionType = String(row.action_type || '');
    if (
      side === 'video'
        ? !isVideoAction(actionType)
        : SYNCBAND_ACTIONS.has(actionType) || isVideoAction(actionType)
    )
      continue;
    const enabled = row.enabled !== false && row.enabled !== 0;
    const live = progress[String(row.id)];
    out.push({
      id: row.id,
      name: String(
        (row.name && automationName(String(row.name))) ||
          i18nT('dashboard.automations.untitled', {
            defaultValue: 'Automation #{{id}}',
            id: row.id,
          }),
      ),
      actionType: String(row.action_type || ''),
      trigger: triggerLabel(row),
      enabled,
      running:
        live?.status === 'running'
          ? {
              phase: String(
                live.phase ||
                  i18nT('dashboard.automations.runningFallback', { defaultValue: 'Running...' }),
              ),
              progress: Math.max(0, Math.min(100, Number(live.progress) || 0)),
            }
          : null,
      nextRun: enabled ? nextRunText(row.next_run, nowMs) : null,
      nextRunAt:
        enabled && row.next_run && Number.isFinite(parseDbUtc(String(row.next_run)))
          ? parseDbUtc(String(row.next_run))
          : null,
      lastRun: row.last_run
        ? {
            ago: relativeTime(
              // relativeTime parses via Date — pre-resolve the db-UTC stamp.
              new Date(parseDbUtc(String(row.last_run))).toISOString(),
              nowMs,
            ),
            ok: !row.last_error,
            error: row.last_error ? String(row.last_error) : null,
            at: parseDbUtc(String(row.last_run)),
            said: row.last_error
              ? i18nT('dashboard.automations.failed', {
                  defaultValue: 'Failed: {{error}}',
                  error: String(row.last_error),
                })
              : (automationOutcome(actionType, row.last_result)?.text ??
                i18nT('dashboard.automations.completed', { defaultValue: 'Completed' })),
          }
        : null,
      runCount: Number(row.run_count) || 0,
      system: row.is_system === true || row.is_system === 1,
    });
  }

  // Running first; then soonest-to-fire by raw stamp (not display buckets);
  // no next_run (event-triggered) after timed ones; disabled last. Stable
  // within groups.
  const stamp = (row: AutomationApiRow) => {
    if (!row.next_run) return Infinity;
    const t = parseDbUtc(String(row.next_run));
    return Number.isFinite(t) ? t : Infinity;
  };
  const byId = new Map((rows || []).map((r) => [r.id, r]));
  return out
    .map((r, i) => ({ r, i }))
    .sort((a, b) => {
      if (!!a.r.running !== !!b.r.running) return a.r.running ? -1 : 1;
      if (a.r.enabled !== b.r.enabled) return a.r.enabled ? -1 : 1;
      const sa = stamp(byId.get(a.r.id)!);
      const sb = stamp(byId.get(b.r.id)!);
      if (sa !== sb) return sa - sb;
      return a.i - b.i;
    })
    .map(({ r }) => r);
}
