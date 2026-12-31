/**
 * The inbox's pure half: which rows a filter shows, what a status means to
 * a person, which actions a row earns, and the small formatters the rows
 * share. Nothing here touches the network or the DOM.
 */

import type { TFunction } from 'i18next';

import { t as i18nT } from '@/i18n';

import type {
  ImportInboxFile,
  ImportInboxFilter,
  ImportInboxItem,
  ImportInboxStatus,
  ImportOutcomeSummary,
  ImportStagingFile,
  ImportTrackOutcome,
} from './-import.types';

import { formatDuration, formatImportBytes } from './-import.helpers';

export type InboxTone = 'neutral' | 'info' | 'success' | 'warning' | 'danger';

export interface InboxStatusMeta {
  label: string;
  tone: InboxTone;
  /** one line under the pill when the row has nothing better to say */
  hint: string;
}

export const INBOX_STATUS_META: Record<ImportInboxStatus, InboxStatusMeta> = {
  waiting: {
    get label() {
      return i18nT('import.inbox.status.waiting.label', { defaultValue: 'Waiting' });
    },
    tone: 'neutral',
    get hint() {
      return i18nT('import.inbox.status.waiting.hint', { defaultValue: 'Not looked at yet' });
    },
  },
  identifying: {
    get label() {
      return i18nT('import.inbox.status.identifying.label', { defaultValue: 'Identifying' });
    },
    tone: 'info',
    get hint() {
      return i18nT('import.inbox.status.identifying.hint', { defaultValue: 'Looking it up' });
    },
  },
  needs_review: {
    get label() {
      return i18nT('import.inbox.status.needsReview.label', { defaultValue: 'Needs review' });
    },
    tone: 'warning',
    get hint() {
      return i18nT('import.inbox.status.needsReview.hint', {
        defaultValue: 'Probable match, wants a look',
      });
    },
  },
  needs_identify: {
    get label() {
      return i18nT('import.inbox.status.needsIdentify.label', {
        defaultValue: 'Needs identifying',
      });
    },
    tone: 'danger',
    get hint() {
      return i18nT('import.inbox.status.needsIdentify.hint', {
        defaultValue: 'Could not work out what this is',
      });
    },
  },
  queued: {
    get label() {
      return i18nT('import.inbox.status.queued.label', { defaultValue: 'Queued' });
    },
    tone: 'info',
    get hint() {
      return i18nT('import.inbox.status.queued.hint', {
        defaultValue: 'Approved, importing on the next pass',
      });
    },
  },
  importing: {
    get label() {
      return i18nT('import.inbox.status.importing.label', { defaultValue: 'Importing' });
    },
    tone: 'info',
    get hint() {
      return i18nT('import.inbox.status.importing.hint', {
        defaultValue: 'Tagging and moving files',
      });
    },
  },
  imported: {
    get label() {
      return i18nT('import.inbox.status.imported.label', { defaultValue: 'Imported' });
    },
    tone: 'success',
    get hint() {
      return i18nT('import.inbox.status.imported.hint', { defaultValue: 'In the library' });
    },
  },
  partial: {
    get label() {
      return i18nT('import.inbox.status.partial.label', { defaultValue: 'Partially imported' });
    },
    tone: 'warning',
    get hint() {
      return i18nT('import.inbox.status.partial.hint', {
        defaultValue: 'Some tracks imported — the rest did not make it',
      });
    },
  },
  failed: {
    get label() {
      return i18nT('import.inbox.status.failed.label', { defaultValue: 'Failed' });
    },
    tone: 'danger',
    get hint() {
      return i18nT('import.inbox.status.failed.hint', {
        defaultValue: 'The import did not finish',
      });
    },
  },
  dismissed: {
    get label() {
      return i18nT('import.inbox.status.dismissed.label', { defaultValue: 'Dismissed' });
    },
    tone: 'neutral',
    get hint() {
      return i18nT('import.inbox.status.dismissed.hint', {
        defaultValue: 'Left in the import folder',
      });
    },
  },
};

/** statuses a person has to do something about, in the order they should see them. */
const ATTENTION_ORDER: ImportInboxStatus[] = ['needs_review', 'needs_identify', 'failed'];
const HISTORY: ImportInboxStatus[] = ['imported', 'partial', 'failed', 'dismissed'];

/**
 * Waiting counts as attention only while auto-import is OFF. With it on, a
 * fresh drop is about to be picked up (next scan, once its files stop
 * changing) and needs nobody; showing it under Needs attention read as
 * "something is wrong" the moment files landed.
 */
export function isAttention(status: ImportInboxStatus, workerRunning: boolean): boolean {
  if (status === 'waiting') return !workerRunning;
  return ATTENTION_ORDER.includes(status);
}

export function filterInboxItems(
  items: ImportInboxItem[],
  filter: ImportInboxFilter,
  workerRunning: boolean,
): ImportInboxItem[] {
  switch (filter) {
    case 'attention':
      return sortInbox(
        items.filter((item) => item.in_staging && isAttention(item.status, workerRunning)),
      );
    case 'history':
      return items.filter((item) => HISTORY.includes(item.status)).sort(byNewest);
    case 'all':
      return sortInbox(items);
  }
}

/** live work first, then what needs a person, then the rest; newest inside each */
const STATUS_RANK: ImportInboxStatus[] = [
  'importing',
  'queued',
  'identifying',
  'needs_review',
  'needs_identify',
  'partial',
  'failed',
  'waiting',
  'imported',
  'dismissed',
];

function byNewest(a: ImportInboxItem, b: ImportInboxItem): number {
  return String(b.processed_at || b.created_at || '').localeCompare(
    String(a.processed_at || a.created_at || ''),
  );
}

export function sortInbox(items: ImportInboxItem[]): ImportInboxItem[] {
  return [...items].sort((a, b) => {
    const rank = STATUS_RANK.indexOf(a.status) - STATUS_RANK.indexOf(b.status);
    if (rank !== 0) return rank;
    return byNewest(a, b) || a.name.localeCompare(b.name);
  });
}

export interface InboxCounts {
  attention: number;
  all: number;
  history: number;
}

export function countInbox(items: ImportInboxItem[], workerRunning: boolean): InboxCounts {
  return {
    attention: items.filter((item) => item.in_staging && isAttention(item.status, workerRunning))
      .length,
    all: items.length,
    history: items.filter((item) => HISTORY.includes(item.status)).length,
  };
}

export type InboxAction = 'approve' | 'identify' | 'dismiss' | 'retry' | 'remove';

/**
 * Which buttons a row shows. The rule is "what can a person do about this
 * state", not "what endpoints exist": a waiting item can be identified by
 * hand, a needs-review item can be approved or corrected, a failure retried
 * or corrected, and history rows earn nothing. dismissing leaves the files in
 * the folder, removing takes them out (#3184).
 */
export function inboxActions(item: ImportInboxItem): InboxAction[] {
  if (!item.in_staging) return [];
  switch (item.status) {
    case 'needs_review':
      return ['approve', 'identify', 'dismiss', 'remove'];
    case 'needs_identify':
      return ['identify', 'dismiss', 'remove'];
    case 'failed':
      return ['retry', 'identify', 'remove'];
    case 'waiting':
      return ['identify', 'remove'];
    default:
      return [];
  }
}

/** what a row is called: one file by its song, an album by its folder (#1289,
 * #3183: a song with an album tag showed the album and never its own title) */
export function itemTitle(item: ImportInboxItem): string {
  const song = item.kind === 'single' || item.files.length === 1 ? item.files[0]?.title : null;
  return song || item.name || item.folder_name;
}

/** the files as they are sent to be imported by nothing but their own tags. the
 * files of an album say so, or its songs would be filed as singles (#3183) */
export function ownTagsFiles(item: ImportInboxItem): ImportStagingFile[] {
  const together = item.kind === 'album' && item.files.length > 1;
  return item.files.map((file, index) => ({
    filename: file.filename,
    rel_path: file.rel_path,
    full_path: file.full_path,
    title: file.title,
    artist: file.artist,
    album: file.album,
    track_number: file.track_number || (together ? index + 1 : file.track_number),
    disc_number: file.disc_number,
    extension: file.extension,
    size: file.size,
    duration_ms: file.duration_ms,
    bitrate: file.bitrate,
    // "from tags" is a promise: no catalogue lookup on the server (#1772)
    from_own_tags: true,
    ...(together ? { album_files: item.files.length } : {}),
  }));
}

/** "12 tracks · FLAC · 48:12 · 412 MB", dropping the parts that are zero */
export function describeItemFiles(item: ImportInboxItem, t: TFunction = i18nT): string {
  const parts: string[] = [];
  parts.push(
    item.kind === 'single'
      ? t('import.inbox.describe.singleFile', { defaultValue: '1 file' })
      : t('import.inbox.describe.tracks', {
          count: item.file_count,
          defaultValue_one: '{{count}} track',
          defaultValue_other: '{{count}} tracks',
        }),
  );
  if (item.formats.length) parts.push(item.formats.join('/'));
  if (item.total_duration_ms) parts.push(formatDuration(item.total_duration_ms));
  if (item.total_size) parts.push(formatImportBytes(item.total_size, t));
  return parts.join(' · ');
}

/** "FLAC · 3:41 · 1,013 kbps · 31 MB" for one file */
export function describeFile(file: ImportInboxFile, t: TFunction = i18nT): string {
  const parts: string[] = [file.format];
  if (file.duration_ms) parts.push(formatDuration(file.duration_ms));
  if (file.bitrate) parts.push(formatBitrate(file.bitrate));
  if (file.size) parts.push(formatImportBytes(file.size, t));
  return parts.join(' · ');
}

export function formatBitrate(bitrate: number | null | undefined): string {
  if (!bitrate) return '';
  return `${Math.round(bitrate / 1000).toLocaleString()} kbps`;
}

/** The match summary a row shows: "9/12 tracks matched" or the live track. */
export function describeItemMatch(item: ImportInboxItem, t: TFunction = i18nT): string {
  if (item.live && item.live.track_total > 0) {
    return item.live.track_name
      ? t('import.inbox.describe.liveTrack', {
          index: item.live.track_index,
          total: item.live.track_total,
          name: item.live.track_name,
          defaultValue: 'Track {{index}}/{{total}}: {{name}}',
        })
      : t('import.inbox.describe.liveTrackBare', {
          index: item.live.track_index,
          total: item.live.track_total,
          defaultValue: 'Track {{index}}/{{total}}',
        });
  }
  if (item.match && item.match.total_tracks > 0) {
    return t('import.inbox.describe.tracksMatched', {
      matched: item.match.matched_count,
      count: item.match.total_tracks,
      defaultValue_one: '{{matched}}/{{count}} track matched',
      defaultValue_other: '{{matched}}/{{count}} tracks matched',
    });
  }
  return '';
}

/** what the import did, counted: the history row's summary, or tallied from
 * its tracks for rows written before the summary existed. null before it ran. */
export function importOutcomeCounts(item: ImportInboxItem): ImportOutcomeSummary | null {
  if (item.match?.summary) return item.match.summary;
  const ran = (item.match?.matches ?? []).filter((m) => m.import_status);
  if (!ran.length) return null;
  const count = (status: ImportTrackOutcome) =>
    ran.filter((m) => m.import_status === status).length;
  return {
    imported: count('completed'),
    upgraded: count('upgraded'),
    skipped_owned: count('skipped_owned'),
    failed: count('failed'),
  };
}

/** "12 imported · 47 already in library · 2 upgraded", '' before it ran */
export function describeImportOutcome(item: ImportInboxItem, t: TFunction = i18nT): string {
  const counts = importOutcomeCounts(item);
  if (!counts) return '';
  const parts: string[] = [];
  if (counts.imported)
    parts.push(
      t('import.inbox.outcome.imported', { n: counts.imported, defaultValue: '{{n}} imported' }),
    );
  if (counts.skipped_owned)
    parts.push(
      t('import.inbox.outcome.alreadyInLibrary', {
        n: counts.skipped_owned,
        defaultValue: '{{n}} already in library',
      }),
    );
  if (counts.upgraded)
    parts.push(
      t('import.inbox.outcome.upgraded', { n: counts.upgraded, defaultValue: '{{n}} upgraded' }),
    );
  if (counts.failed)
    parts.push(
      t('import.inbox.outcome.failed', { n: counts.failed, defaultValue: '{{n}} failed' }),
    );
  return parts.join(' · ');
}

/** a run that found everything already in the library imported nothing, so
 * "Imported" would be the wrong word for it */
export function everythingWasOwned(item: ImportInboxItem): boolean {
  const counts = importOutcomeCounts(item);
  return Boolean(
    counts && counts.skipped_owned > 0 && !counts.imported && !counts.upgraded && !counts.failed,
  );
}

export const TRACK_OUTCOME_META: Record<ImportTrackOutcome, { label: string; tone: InboxTone }> = {
  completed: {
    get label() {
      return i18nT('import.inbox.trackOutcome.completed', { defaultValue: 'Imported' });
    },
    tone: 'success',
  },
  upgraded: {
    get label() {
      return i18nT('import.inbox.trackOutcome.upgraded', { defaultValue: 'Upgraded' });
    },
    tone: 'info',
  },
  skipped_owned: {
    get label() {
      return i18nT('import.inbox.trackOutcome.skippedOwned', {
        defaultValue: 'Already in library',
      });
    },
    tone: 'neutral',
  },
  failed: {
    get label() {
      return i18nT('import.inbox.trackOutcome.failed', { defaultValue: 'Failed' });
    },
    tone: 'danger',
  },
  left_behind: {
    get label() {
      return i18nT('import.inbox.trackOutcome.leftBehind', { defaultValue: 'Left in Import' });
    },
    tone: 'warning',
  },
};

export interface ImportOutcomeLine {
  key: string;
  number: string;
  track: string;
  file: string;
  outcome: ImportTrackOutcome;
  why: string;
}

/** one line per track the import decided something about, in track order,
 * then the files it left in Import with the reason (#2220) */
export function importOutcomeLines(
  item: ImportInboxItem,
  t: TFunction = i18nT,
): ImportOutcomeLine[] {
  const ran = (item.match?.matches ?? [])
    .filter((m) => m.import_status)
    .map((m, index) => ({
      key: `${m.file_path || m.file}-${index}`,
      number: m.track_number != null && m.track_number !== '' ? String(m.track_number) : '',
      track: m.track_name || m.file,
      file: m.file,
      outcome: m.import_status as ImportTrackOutcome,
      why: (m.import_status === 'failed' ? m.import_error : m.import_reason) || '',
    }))
    .sort((a, b) => (Number(a.number) || 0) - (Number(b.number) || 0));
  if (!ran.length) return ran;
  const left = (item.match?.left_behind ?? []).map((entry, index) => ({
    key: `left-${entry.file}-${index}`,
    number: '-',
    track: entry.file,
    file: entry.file,
    outcome: 'left_behind' as const,
    why:
      entry.why ||
      t('import.inbox.outcome.notMatched', {
        defaultValue: 'not matched to a track on this release',
      }),
  }));
  return [...ran, ...left];
}

/** the release the rest of this folder went to, when a run imported some of
 * it: Fix match opens on it, so the leftovers join their album (#2220) */
export function siblingRelease(
  item: ImportInboxItem,
): { id: string; source: string; name: string; artist: string; image_url?: string | null } | null {
  const source = item.match?.source;
  if (!item.album_id || !source) return null;
  const counts = importOutcomeCounts(item);
  const imported = counts && counts.imported + counts.upgraded + counts.skipped_owned > 0;
  if (!imported && item.identification_method !== 'sibling_release') return null;
  return {
    id: String(item.album_id),
    source,
    name: item.guessed_name || item.name,
    artist: item.artist,
    image_url: item.image_url ?? null,
  };
}

export function confidencePercent(item: ImportInboxItem): number | null {
  if (item.confidence == null) return null;
  return Math.round(item.confidence * 100);
}

export function confidenceTone(percent: number): 'high' | 'medium' | 'low' {
  if (percent >= 90) return 'high';
  if (percent >= 70) return 'medium';
  return 'low';
}

const METHOD_LABELS: Record<string, { label: string; key: string }> = {
  tags: { label: 'from tags', key: 'import.inbox.method.tags' },
  folder_name: { label: 'from folder name', key: 'import.inbox.method.folderName' },
  acoustid: { label: 'by fingerprint', key: 'import.inbox.method.acoustid' },
  filename: { label: 'from filenames', key: 'import.inbox.method.filename' },
  exact_id: { label: 'from embedded ids', key: 'import.inbox.method.exactId' },
  manual: { label: 'by hand', key: 'import.inbox.method.manual' },
  rematch_hint: { label: 'by re-identify', key: 'import.inbox.method.rematchHint' },
  sibling_release: {
    label: 'from the rest of the folder',
    key: 'import.inbox.method.siblingRelease',
  },
};

export function methodLabel(method: string | null | undefined, t: TFunction = i18nT): string {
  if (!method) return '';
  const entry = METHOD_LABELS[method];
  return entry ? t(entry.key, { defaultValue: entry.label }) : method.replace(/_/g, ' ');
}

/** "just now" / "12m ago" for the row's time column, blank when unknown */
export function timeAgo(
  iso: string | null | undefined,
  now: number = Date.now(),
  t: TFunction = i18nT,
): string {
  if (!iso) return '';
  const then = new Date(iso).getTime();
  if (!Number.isFinite(then)) return '';
  const seconds = Math.max(0, Math.round((now - then) / 1000));
  if (seconds < 60) return t('import.inbox.time.justNow', { defaultValue: 'just now' });
  const minutes = Math.round(seconds / 60);
  if (minutes < 60)
    return t('import.inbox.time.minutesAgo', { minutes, defaultValue: '{{minutes}}m ago' });
  const hours = Math.round(minutes / 60);
  if (hours < 24) return t('import.inbox.time.hoursAgo', { hours, defaultValue: '{{hours}}h ago' });
  const days = Math.round(hours / 24);
  return t('import.inbox.time.daysAgo', { days, defaultValue: '{{days}}d ago' });
}

/** The row's subtitle: what it is, from the best thing we know. */
export function itemSubtitle(item: ImportInboxItem): string {
  if (item.kind === 'single') {
    return item.files[0]?.filename || item.folder_name;
  }
  return item.rel_path || item.folder_name;
}

/** Seconds until the worker's next pass, from its last scan and the interval. */
export function secondsToNextScan(
  lastScanIso: string | null | undefined,
  intervalSeconds: number,
  now: number = Date.now(),
): number | null {
  if (!lastScanIso) return null;
  const last = new Date(lastScanIso).getTime();
  if (!Number.isFinite(last)) return null;
  return Math.max(0, Math.round((last + intervalSeconds * 1000 - now) / 1000));
}
