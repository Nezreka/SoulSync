/**
 * Pure core for the dashboard's Auto Sync card — the mini, read-and-trigger
 * view of the Auto-Sync schedule board. The card reuses the native board's
 * state builder so schedule semantics live in one place; this module only
 * turns that state into rich rows.
 *
 * The formatters replicate the vanilla labels 1:1 where cited:
 * - intervalLabel     = autoSyncIntervalLabel (auto-sync.js:68)
 * - weeklyLabel       = autoSyncWeeklyLabel (auto-sync.js:146)
 * - sourceLabel       = autoSyncSourceLabel's map (auto-sync.js:161)
 * - SOURCE_LOGOS      = _AUTO_SYNC_SOURCE_LOGOS (auto-sync.js:184)
 * - health matching   = the parseInt playlist_id filter (auto-sync.js:2000)
 * - run deltas        = autoSyncDelta over before/after_json (auto-sync.js:1499)
 */

import { t as i18nT } from '@/i18n';

import { relativeTime } from './-dash.library';

// ── The seam state's shape (what the card reads of it) ──────────────────────

export interface AutoSyncSeamPipelineState {
  status?: string;
  progress?: number;
  phase?: string;
  [key: string]: unknown;
}

export interface AutoSyncSeamPlaylist {
  id: number | string;
  name?: string;
  custom_name?: string;
  image_url?: string | null;
  /** The server's single source of truth for what to show (web_server.py
   *  get_mirrored_playlists_endpoint: alias if set, else upstream name). */
  display_name?: string;
  source?: string;
  source_playlist_id?: string;
  total_count?: number;
  in_library_count?: number;
  /** how many tracks the sync matcher has checked against the library; 0
   *  means nobody looked, not that none are owned */
  library_checked_count?: number;
  wishlisted_count?: number;
  pipeline_state?: AutoSyncSeamPipelineState | null;
  [key: string]: unknown;
}

export interface AutoSyncSeamHourly {
  automation_id: number | string;
  automation_name?: string;
  hours: number;
  enabled: boolean;
  next_run?: string | null;
}

export interface AutoSyncSeamWeekly {
  automation_id: number | string;
  automation_name?: string;
  time: string;
  days: string[];
  enabled: boolean;
  next_run?: string | null;
}

export interface AutoSyncSeamHistoryEntry {
  playlist_id?: number | string;
  status?: string;
  started_at?: string;
  before_json?: Record<string, unknown> | null;
  after_json?: Record<string, unknown> | null;
  [key: string]: unknown;
}

export interface AutoSyncSeamState {
  playlists: AutoSyncSeamPlaylist[];
  playlistSchedules: Record<string, AutoSyncSeamHourly>;
  weeklySchedules: Record<string, AutoSyncSeamWeekly>;
  runHistory: AutoSyncSeamHistoryEntry[];
}

// ── Formatters ──────────────────────────────────────────────────────────────

/** autoSyncIntervalLabel (auto-sync.js:68), verbatim semantics. */
export function intervalLabel(hours: number): string {
  if (hours === 168) {
    return i18nT('dashboard.sync.everyWeek', { defaultValue: 'Every week' });
  }
  if (hours >= 24) {
    const days = hours / 24;
    return i18nT('dashboard.sync.everyDays', {
      count: days,
      defaultValue_one: 'Every {{count}} day',
      defaultValue_other: 'Every {{count}} days',
    });
  }
  return i18nT('dashboard.sync.everyHours', {
    count: hours,
    defaultValue_one: 'Every {{count}} hour',
    defaultValue_other: 'Every {{count}} hours',
  });
}

const WEEKDAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];

function weekdayLabel(day: string): string {
  switch (day) {
    case 'mon':
      return i18nT('dashboard.sync.weekdayMon', { defaultValue: 'Mon' });
    case 'tue':
      return i18nT('dashboard.sync.weekdayTue', { defaultValue: 'Tue' });
    case 'wed':
      return i18nT('dashboard.sync.weekdayWed', { defaultValue: 'Wed' });
    case 'thu':
      return i18nT('dashboard.sync.weekdayThu', { defaultValue: 'Thu' });
    case 'fri':
      return i18nT('dashboard.sync.weekdayFri', { defaultValue: 'Fri' });
    case 'sat':
      return i18nT('dashboard.sync.weekdaySat', { defaultValue: 'Sat' });
    case 'sun':
      return i18nT('dashboard.sync.weekdaySun', { defaultValue: 'Sun' });
    default:
      return day;
  }
}

/** autoSyncWeeklyLabel (auto-sync.js:146): full/empty week → Daily, else the
 *  canonical Mon–Sun order regardless of how the days were toggled on. */
export function weeklyLabel(time: string, days: string[]): string {
  if (!Array.isArray(days) || days.length === 0 || days.length === 7) {
    return i18nT('dashboard.sync.dailyAt', { defaultValue: 'Daily @ {{time}}', time });
  }
  const ordered = WEEKDAYS.filter((d) => days.includes(d));
  return i18nT('dashboard.sync.weeklyAt', {
    defaultValue: '{{days}} @ {{time}}',
    days: ordered.map(weekdayLabel).join(', '),
    time,
  });
}

/** autoSyncSourceLabel's map (auto-sync.js:161); unknown sources capitalize. */
export const AUTOSYNC_SOURCE_LABELS: Record<string, string> = {
  spotify: 'Spotify',
  spotify_public: 'Spotify Link',
  tidal: 'Tidal',
  youtube: 'YouTube',
  deezer: 'Deezer',
  qobuz: 'Qobuz',
  beatport: 'Beatport',
  file: 'File Imports',
  itunes_link: 'iTunes Link',
  listenbrainz: 'ListenBrainz',
  lastfm: 'Last.fm Radio',
  soulsync_discovery: 'SoulSync Discovery',
  soulsync_smart: 'Smart playlist',
  soulsync_mix: 'Your mix',
};

export function sourceLabel(source: string | undefined): string {
  if (!source) return '';
  if (AUTOSYNC_SOURCE_LABELS[source]) return AUTOSYNC_SOURCE_LABELS[source];
  return source.charAt(0).toUpperCase() + source.slice(1);
}

/** _AUTO_SYNC_SOURCE_LOGOS (auto-sync.js:184) — the same brand-chip URLs the
 *  board headers use, so the visual language stays consistent. */
export const AUTOSYNC_SOURCE_LOGOS: Record<string, string> = {
  spotify: '/static/img/brands/spotify.png',
  spotify_public: '/static/img/brands/spotify.png',
  tidal: '/static/img/brands/tidal.svg',
  youtube: '/static/img/brands/youtube.svg',
  deezer: '/static/img/brands/deezer.png',
  qobuz: '/static/img/brands/qobuz.svg',
  itunes_link: '/static/img/brands/itunes.png',
  lastfm: '/static/img/brands/lastfm.png',
  listenbrainz: '/static/img/brands/listenbrainz.png',
  soulsync_discovery: '/static/favicon.png',
  soulsync_smart: '/static/favicon.png',
  soulsync_mix: '/static/favicon.png',
};

/** The automations table stamps next_run as UTC 'YYYY-MM-DD HH:MM:SS'
 *  (automation_engine strptime + tzinfo=utc) — but Date.parse reads that
 *  format as LOCAL time, skewing every countdown by the viewer's UTC
 *  offset. Tag bare db stamps as UTC before parsing; ISO strings with
 *  timezone info pass through untouched. */
export function parseDbUtc(stamp: string): number {
  if (/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(stamp)) {
    return Date.parse(stamp.replace(' ', 'T') + 'Z');
  }
  return Date.parse(stamp);
}

/** "in 12m" / "in 3h" / "in 2d" / "due now"; null when absent or unparseable. */
export function nextRunText(nextRun: string | null | undefined, nowMs: number): string | null {
  if (!nextRun) return null;
  const t = parseDbUtc(nextRun);
  if (!Number.isFinite(t)) return null;
  const diffMin = Math.floor((t - nowMs) / 60000);
  if (diffMin <= 0) return i18nT('dashboard.sync.nextRunDue', { defaultValue: 'due now' });
  if (diffMin < 60) {
    return i18nT('dashboard.sync.nextRunMinutes', {
      defaultValue: 'in {{count}}m',
      count: diffMin,
    });
  }
  const hrs = Math.floor(diffMin / 60);
  if (hrs < 24) {
    return i18nT('dashboard.sync.nextRunHours', {
      defaultValue: 'in {{count}}h',
      count: hrs,
    });
  }
  return i18nT('dashboard.sync.nextRunDays', {
    defaultValue: 'in {{count}}d',
    count: Math.floor(hrs / 24),
  });
}

// ── Row assembly ────────────────────────────────────────────────────────────

export interface AutoSyncRowCoverage {
  inLibrary: number;
  total: number;
  /** 0–100, rounded like the syncs card's pct. */
  pct: number;
}

export interface AutoSyncRowLastRun {
  ok: boolean;
  /** "2h ago" via the shared sync-card clock; '' when the stamp is missing. */
  ago: string;
  /** "+3 to library" — the in_library delta from the run's before/after
   *  snapshots; null when the snapshots are absent or the delta is 0. */
  delta: string | null;
}

export interface AutoSyncRowRunning {
  phase: string;
  /** 0–100. */
  progress: number;
}

export interface AutoSyncCardRow {
  /** The schedule's board key (mirrored playlist id or synthetic row id). */
  key: string;
  automationId: number | string;
  name: string;
  sourceKey: string;
  source: string;
  logo: string | null;
  /** The mirrored playlist's own cover art, when the source supplied one. */
  imageUrl: string | null;
  cadence: string;
  enabled: boolean;
  nextRun: string | null;
  /** next_run as epoch ms for sorting; null when absent or unparseable. */
  nextRunAt: number | null;
  coverage: AutoSyncRowCoverage | null;
  lastRun: AutoSyncRowLastRun | null;
  running: AutoSyncRowRunning | null;
}

function lastRunFor(
  key: string,
  history: AutoSyncSeamHistoryEntry[],
  nowMs: number,
): AutoSyncRowLastRun | null {
  const id = parseInt(key, 10);
  if (!Number.isFinite(id)) return null;
  // History arrives newest-first; the first match is the latest run — the
  // same parseInt equality the board's per-row history filter uses (:2000).
  const entry = (history || []).find((h) => parseInt(String(h.playlist_id), 10) === id);
  if (!entry) return null;
  const status = entry.status || '';
  const ok = status === 'completed' || status === 'finished';
  const before = (entry.before_json || {}) as Record<string, unknown>;
  const after = (entry.after_json || {}) as Record<string, unknown>;
  const libDelta = Number(after.in_library_count ?? NaN) - Number(before.in_library_count ?? NaN);
  const delta =
    Number.isFinite(libDelta) && libDelta > 0
      ? i18nT('dashboard.sync.deltaToLibrary', {
          defaultValue: '+{{count}} to library',
          count: libDelta,
        })
      : null;
  return {
    ok,
    ago: entry.started_at ? relativeTime(entry.started_at, nowMs) : '',
    delta,
  };
}

function runningFor(playlist: AutoSyncSeamPlaylist | undefined): AutoSyncRowRunning | null {
  const state = playlist?.pipeline_state;
  if (!state || state.status !== 'running') return null;
  return {
    phase: String(
      state.phase ||
        i18nT('dashboard.sync.runningPipeline', { defaultValue: 'Running pipeline...' }),
    ),
    progress: Math.max(0, Math.min(100, Number(state.progress) || 0)),
  };
}

export function coverageFor(
  playlist: AutoSyncSeamPlaylist | undefined,
): AutoSyncRowCoverage | null {
  if (!playlist) return null;
  const total = Number(playlist.total_count) || 0;
  if (total <= 0) return null;
  // unknown until every track was checked, a 0 from an unchecked mirror is not
  // "own none of it" (same rule as the sync page's libraryOwnedKnown, review 5 R5-K-1)
  if ((Number(playlist.library_checked_count) || 0) < total) return null;
  const inLibrary = Math.max(0, Math.min(total, Number(playlist.in_library_count) || 0));
  return { inLibrary, total, pct: Math.round((inLibrary / total) * 100) };
}

/**
 * Flatten the seam state into the card's rows: one row per schedule entry
 * (a playlist carrying BOTH an hourly and a weekly automation honestly shows
 * twice). Sorted: running first, then enabled by soonest next run (unknown
 * last), disabled at the bottom — "what's happening / what fires next" reads
 * top-down.
 */
export function autoSyncCardRows(state: AutoSyncSeamState, nowMs: number): AutoSyncCardRow[] {
  const rows: AutoSyncCardRow[] = [];
  const push = (
    key: string,
    automationId: number | string,
    automationName: string | undefined,
    cadence: string,
    enabled: boolean,
    nextRun: string | null | undefined,
  ) => {
    const playlist = (state.playlists || []).find((pl) => String(pl.id) === String(key));
    const sourceKey = playlist?.source || '';
    rows.push({
      key,
      automationId,
      name: String(
        playlist?.display_name ||
          playlist?.custom_name ||
          playlist?.name ||
          automationName ||
          i18nT('dashboard.sync.playlistFallback', {
            defaultValue: 'Playlist #{{id}}',
            id: key,
          }),
      ),
      sourceKey,
      source: playlist ? sourceLabel(sourceKey) : '',
      logo: AUTOSYNC_SOURCE_LOGOS[sourceKey] || null,
      imageUrl: playlist?.image_url || null,
      cadence,
      enabled,
      nextRun: nextRunText(nextRun, nowMs),
      nextRunAt: nextRun && Number.isFinite(parseDbUtc(nextRun)) ? parseDbUtc(nextRun) : null,
      coverage: coverageFor(playlist),
      lastRun: lastRunFor(key, state.runHistory, nowMs),
      running: runningFor(playlist),
    });
  };

  for (const [key, s] of Object.entries(state.playlistSchedules || {})) {
    push(key, s.automation_id, s.automation_name, intervalLabel(s.hours), s.enabled, s.next_run);
  }
  for (const [key, s] of Object.entries(state.weeklySchedules || {})) {
    push(
      key,
      s.automation_id,
      s.automation_name,
      weeklyLabel(s.time, s.days),
      s.enabled,
      s.next_run,
    );
  }

  const sortStamp = (r: AutoSyncCardRow) => {
    if (r.running) return -1;
    // Bucket by the countdown — due now < minutes < hours < days < none.
    if (r.nextRunAt === null) return 4;
    const diffMin = Math.floor((r.nextRunAt - nowMs) / 60000);
    if (diffMin <= 0) return 0;
    if (diffMin < 60) return 1;
    if (Math.floor(diffMin / 60) < 24) return 2;
    return 3;
  };
  rows.sort((a, b) => {
    if (a.enabled !== b.enabled) return a.enabled ? -1 : 1;
    const sa = sortStamp(a);
    const sb = sortStamp(b);
    if (sa !== sb) return sa - sb;
    return a.name.localeCompare(b.name);
  });
  return rows;
}
