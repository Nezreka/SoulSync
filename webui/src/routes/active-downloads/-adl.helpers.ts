/**
 * Pure formatting and classification for the downloads page.
 *
 * Ported from pages-extra.js 2510–3684. These are the functions whose output is
 * user-visible text, so each one is a byte-for-byte port of the original rather
 * than a tidier equivalent — the tests pin the exact strings.
 */

import type { TFunction } from 'i18next';

import { t as i18nT } from '@/i18n';

import type { AdlAlbumBundle, AdlBatch, AdlDownload, AdlQuarantineEntry } from './-adl.types';

// ── Status ────────────────────────────────────────────────────────────────

export type AdlStatusClass = 'active' | 'queued' | 'completed' | 'failed' | 'cancelled';

/**
 * The row's visual class.
 *
 * `pending` maps to queued, and anything unrecognised ALSO maps to queued —
 * an unknown status renders as a pending row rather than disappearing.
 */
export function statusClass(status: string): AdlStatusClass {
  switch (status) {
    case 'downloading':
    case 'searching':
    case 'post_processing':
      return 'active';
    case 'queued':
    case 'pending':
    case 'waiting':
      return 'queued';
    case 'completed':
    case 'skipped':
    case 'already_owned':
      return 'completed';
    case 'failed':
    case 'not_found':
      return 'failed';
    case 'cancelled':
      return 'cancelled';
    default:
      return 'queued';
  }
}

/**
 * The label text. Three statuses prefix a spinner element, which is why the
 * caller renders a node rather than a string.
 */
export function statusLabel(
  status: string,
  t: TFunction = i18nT,
): { spinner: boolean; text: string } {
  switch (status) {
    case 'downloading':
      return {
        spinner: true,
        text: t('downloads.helpers.statusDownloading', { defaultValue: 'Downloading' }),
      };
    case 'searching':
      return {
        spinner: true,
        text: t('downloads.helpers.statusSearching', { defaultValue: 'Searching' }),
      };
    case 'post_processing':
      return {
        spinner: true,
        text: t('downloads.helpers.statusProcessing', { defaultValue: 'Processing' }),
      };
    case 'queued':
    case 'pending':
      return {
        spinner: false,
        text: t('downloads.helpers.statusQueued', { defaultValue: 'Queued' }),
      };
    case 'waiting':
      return {
        spinner: false,
        text: t('downloads.helpers.statusWaiting', { defaultValue: 'Waiting' }),
      };
    case 'completed':
      return {
        spinner: false,
        text: t('downloads.helpers.statusCompleted', { defaultValue: 'Completed' }),
      };
    case 'skipped':
      return {
        spinner: false,
        text: t('downloads.helpers.statusSkipped', { defaultValue: 'Skipped' }),
      };
    case 'already_owned':
      return {
        spinner: false,
        text: t('downloads.helpers.statusOwned', { defaultValue: 'Owned' }),
      };
    case 'failed':
      return {
        spinner: false,
        text: t('downloads.helpers.statusFailed', { defaultValue: 'Failed' }),
      };
    case 'not_found':
      return {
        spinner: false,
        text: t('downloads.helpers.statusNotFound', { defaultValue: 'Not Found' }),
      };
    case 'cancelled':
      return {
        spinner: false,
        text: t('downloads.helpers.statusCancelled', { defaultValue: 'Cancelled' }),
      };
    default:
      // The raw status, so an unmapped one is visible rather than blank.
      return { spinner: false, text: status };
  }
}

/** Older workers call every exhausted search "not found", even after a match. */
export function downloadFailureSummary(
  dl: Pick<AdlDownload, 'status' | 'error'>,
  t: TFunction = i18nT,
) {
  if (!['failed', 'not_found'].includes(dl.status) || !dl.error?.startsWith('No match found for '))
    return null;
  const diagnostics = dl.error.split('Breakdown: ')[1] || '';
  if (diagnostics.includes('passed filters but download failed to start')) {
    // newer workers say why (#1981): "(why: deezer_dl: the download client refused it)"
    const why = /failed to start \(why: ([^)]*)\)/.exec(diagnostics)?.[1];
    return {
      status: 'failed',
      message: why
        ? t('downloads.helpers.failureCouldNotStart', {
            defaultValue: 'Matching results found, but the download could not start: {{why}}.',
            why,
          })
        : t('downloads.helpers.failureNoReason', {
            defaultValue:
              'Matching results found, but the download could not start. No specific failure reason was recorded.',
          }),
    };
  }
  if (diagnostics.includes('results but none passed quality/artist filters'))
    return {
      status: dl.status,
      message: t('downloads.helpers.failureFilters', {
        defaultValue: 'Results found, but none passed the quality or artist filters.',
      }),
    };
  if (diagnostics.includes('search error'))
    return {
      status: 'failed',
      message: t('downloads.helpers.failureSearchError', {
        defaultValue: 'Some searches failed. Expand details for the source errors.',
      }),
    };
  if (diagnostics.includes('no results found'))
    return {
      status: dl.status,
      message: t('downloads.helpers.failureNoResults', {
        defaultValue: 'No results found from the searched sources.',
      }),
    };
  return null;
}

// ── Formatting ────────────────────────────────────────────────────────────

/**
 * `1.5 MB` / `12 GB`. Empty string for anything non-finite or <= 0.
 *
 * The decimal rule is the original's and is not the obvious one: ONE decimal
 * only when the number is under 10 AND the unit is not bytes, so you get
 * "1.5 MB" but "12 MB" and "900 B".
 */
export function formatBytes(bytes: unknown): string {
  const value = Number(bytes);
  if (!Number.isFinite(value) || value <= 0) return '';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let size = value;
  let unit = 0;
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024;
    unit += 1;
  }
  const decimals = size >= 10 || unit === 0 ? 0 : 1;
  return `${size.toFixed(decimals)} ${units[unit]}`;
}

export function formatSpeed(bytesPerSecond: unknown): string {
  const formatted = formatBytes(bytesPerSecond);
  return formatted ? `${formatted}/s` : '';
}

/** `45s` / `12m` / `1h 5m`. Empty for falsy, negative or non-finite. */
export function formatDuration(sec: number, t: TFunction = i18nT): string {
  if (!sec || sec < 0 || !Number.isFinite(sec)) return '';
  const unit = (key: string, one: string, n: number) => t(key, { defaultValue: one, n });
  if (sec < 60) return unit('downloads.helpers.durSeconds', '{{n}}s', Math.round(sec));
  if (sec < 3600) return unit('downloads.helpers.durMinutes', '{{n}}m', Math.round(sec / 60));
  return `${unit('downloads.helpers.durHours', '{{n}}h', Math.floor(sec / 3600))} ${unit(
    'downloads.helpers.durMinutes',
    '{{n}}m',
    Math.round((sec % 3600) / 60),
  )}`;
}

// ── Album bundle (release downloads) ──────────────────────────────────────

/**
 * 0–100.
 *
 * Accepts BOTH a fraction and a percentage: a value <= 1 is multiplied by 100.
 * That means a genuine 1% reads as 100% — a real edge in the original, kept
 * because the server sends fractions for some sources and percents for others,
 * and changing it would silently mis-scale one of them.
 */
export function bundleProgressPercent(bundle: AdlAlbumBundle | null | undefined): number {
  if (!bundle) return 0;
  const raw = bundle.progress_percent ?? bundle.progress ?? 0;
  let progress = Number(raw);
  if (!Number.isFinite(progress)) progress = 0;
  if (progress <= 1) progress *= 100;
  return Math.max(0, Math.min(100, Math.round(progress)));
}

const SOURCE_LABELS: Record<string, string> = {
  torrent: 'Torrent',
  usenet: 'Usenet',
  soulseek: 'Soulseek',
  youtube: 'YouTube',
  tidal: 'Tidal',
  qobuz: 'Qobuz',
  hifi: 'HiFi',
  deezer_dl: 'Deezer',
  amazon: 'Amazon',
  lidarr: 'Lidarr',
  soundcloud: 'SoundCloud',
};

/** Known source → display name; an unknown one shows raw, none shows 'Release'. */
export function sourceLabel(source: unknown, t: TFunction = i18nT): string {
  const key = String(source ?? '').toLowerCase();
  if (key === 'friend') {
    return t('downloads.helpers.sourceFriend', { defaultValue: "Friend's server" });
  }
  if (key === 'plugin') {
    return t('downloads.helpers.sourcePlugin', { defaultValue: 'Plugin' });
  }
  return (
    SOURCE_LABELS[key] ||
    (source ? String(source) : t('downloads.helpers.sourceRelease', { defaultValue: 'Release' }))
  );
}

/** Unknown states fall back to the raw value with underscores as spaces. */
export function bundleStateLabel(state: unknown, t: TFunction = i18nT): string {
  switch (String(state ?? '').toLowerCase()) {
    case 'searching':
      return t('downloads.helpers.stateSearching', { defaultValue: 'searching for release' });
    case 'downloading':
      return t('downloads.helpers.stateDownloading', { defaultValue: 'downloading release' });
    case 'staged':
      return t('downloads.helpers.stateStaged', { defaultValue: 'matching tracks' });
    case 'failed':
      return t('downloads.helpers.stateFailed', { defaultValue: 'release failed' });
    default:
      return state
        ? String(state).replace(/_/g, ' ')
        : t('downloads.helpers.stateDownloading', { defaultValue: 'downloading release' });
  }
}

/** `Torrent downloading release 42% - Album (1.2 MB/s of 300 MB)` */
export function bundleProgressText(
  bundle: AdlAlbumBundle | null | undefined,
  t: TFunction = i18nT,
): string {
  const pct = bundleProgressPercent(bundle);
  const source = sourceLabel(bundle?.source, t);
  const state = bundleStateLabel(bundle?.state, t);
  const release = bundle?.release ? ` - ${bundle.release}` : '';
  // NB: the bundle's speed/size are pre-formatted strings from the downloader,
  // not byte counts — formatSpeed/formatBytes would return '' for them.
  const speed = formatSpeed(bundle?.speed);
  const size = formatBytes(bundle?.size);
  const inner =
    speed && size
      ? t('downloads.helpers.bundleSpeedOfSize', {
          defaultValue: '{{speed}} of {{size}}',
          speed,
          size,
        })
      : speed || size;
  const detail = inner ? ` (${inner})` : '';
  return `${source} ${state} ${pct}%${release}${detail}`;
}

// ── Batch colour ──────────────────────────────────────────────────────────

/**
 * A stable colour index 0–7 for a batch, or -1 for no batch.
 *
 * Hashed from the id rather than assigned in arrival order, so a batch keeps
 * its colour across reloads and across the list/panel.
 */
export function batchColorIndex(batchId: string | null | undefined): number {
  if (!batchId) return -1;
  let hash = 0;
  for (let i = 0; i < batchId.length; i++) {
    hash = ((hash << 5) - hash + batchId.charCodeAt(i)) | 0;
  }
  return Math.abs(hash) % 8;
}

// ── Verification ──────────────────────────────────────────────────────────

/**
 * The library_history id a review action needs, or null when there is none.
 *
 * Two sources, and both are needed: a persisted history row encodes it in
 * `task_id` as `history-<n>`, while a still-live completed task carries
 * `history_id` directly. Without the second branch the review buttons only
 * appear once a task has aged into persistent history.
 */
export function verificationHistoryId(dl: AdlDownload): string | null {
  if (dl.is_persistent_history && dl.task_id) {
    const match = /^history-(\d+)$/.exec(String(dl.task_id));
    if (match) return match[1];
  }
  if (dl.history_id) return String(dl.history_id);
  return null;
}

/** Stable key for an unverified row's expanded state. */
export function unverifiedKey(dl: AdlDownload): string {
  return verificationHistoryId(dl) || dl.task_id || '';
}

/**
 * The probed-quality chip (`FLAC 16/44`, `MP3 320`, …).
 *
 * Completed rows with a probed quality only — this is read from the file
 * itself after import, so an in-flight row has nothing truthful to show.
 */
export function qualityChipTitle(t: TFunction = i18nT): string {
  return t('downloads.helpers.qualityChipTitle', {
    defaultValue: 'Audio quality of the downloaded file (read from the file itself)',
  });
}

export function showQualityChip(dl: AdlDownload): boolean {
  return dl.status === 'completed' && Boolean(dl.quality);
}

export interface VerifBadge {
  className: string;
  glyph: string;
  title: string;
}

/** AcoustID had no entry, and the setting that lets those in found the id and
 *  the length right (#2963). not "verified": nothing listened to it */
export const ID_MATCHED_TITLE =
  'Matched by ID: AcoustID has no entry for this song, and its MusicBrainz ID and length match.';

/** The ✔/⚠/⚑/🛡✔ chip. Completed rows only; null for anything else. */
export function verificationBadge(dl: AdlDownload, t: TFunction = i18nT): VerifBadge | null {
  if (dl.status !== 'completed') return null;
  switch (dl.verification_status) {
    case 'force_imported':
      return {
        className: 'verif-badge verif-force',
        glyph: '⚑',
        title: t('downloads.helpers.verifyForceImported', {
          defaultValue:
            'Force-imported: accepted as best available candidate after repeated mismatches (version-mismatch fallback). Library AcoustID scans report these as informational.',
        }),
      };
    case 'unverified':
      return {
        className: 'verif-badge verif-unverified',
        glyph: '⚠',
        title: t('downloads.helpers.verifyUnverified', {
          defaultValue:
            'Imported but not hard-verified (AcoustID could not confirm — e.g. cross-script metadata or no fingerprint match).',
        }),
      };
    case 'verified':
      return {
        className: 'verif-badge verif-ok',
        glyph: '✔',
        title: t('downloads.helpers.verifyVerified', {
          defaultValue: 'AcoustID verified: audio fingerprint matches the expected track.',
        }),
      };
    case 'human_verified':
      return {
        className: 'verif-badge verif-human',
        glyph: '🛡✔',
        title: t('downloads.helpers.verifyHumanVerified', {
          defaultValue:
            'Human verified: you confirmed this file is the right track. The AcoustID scanner skips it.',
        }),
      };
    case 'id_matched':
      return {
        className: 'verif-badge verif-human',
        glyph: '✔',
        title: t('downloads.helpers.idMatchedTitle', {
          defaultValue:
            'Matched by ID: AcoustID has no entry for this song, and its MusicBrainz ID and length match.',
        }),
      };
    default:
      return null;
  }
}

export interface ReasonBadge {
  className: string;
  label: string;
  title: string;
}

/** The wordy FORCE-IMPORTED / ACOUSTID UNCONFIRMED chip in the review queue. */
export function reasonBadge(dl: AdlDownload, t: TFunction = i18nT): ReasonBadge | null {
  if (dl.verification_status === 'force_imported') {
    return {
      className: 'verif-reason-badge verif-rb-force',
      label: t('downloads.helpers.reasonForceLabel', { defaultValue: 'FORCE-IMPORTED' }),
      title: t('downloads.helpers.reasonForceTitle', {
        defaultValue:
          'Accepted as best candidate after the retry budget was exhausted (version-mismatch fallback)',
      }),
    };
  }
  if (dl.verification_status === 'unverified') {
    return {
      className: 'verif-reason-badge verif-rb-unv',
      label: t('downloads.helpers.reasonUnconfirmedLabel', {
        defaultValue: 'ACOUSTID UNCONFIRMED',
      }),
      title: t('downloads.helpers.reasonUnconfirmedTitle', {
        defaultValue:
          'AcoustID could not hard-confirm this file (ambiguous / cross-script / no fingerprint match)',
      }),
    };
  }
  return null;
}

/** Why an unverified row was flagged — the first line of its detail panel. */
export function unverifiedReasonText(dl: AdlDownload, t: TFunction = i18nT): string {
  return dl.verification_status === 'force_imported'
    ? t('downloads.helpers.unverifiedForceReason', {
        defaultValue:
          'Accepted as the best available candidate after the retry budget was exhausted (version-mismatch fallback). A library AcoustID scan reports these as informational.',
      })
    : t('downloads.helpers.unverifiedReason', {
        defaultValue:
          'AcoustID could not hard-confirm this file (ambiguous / cross-script metadata / no fingerprint match). Imported, but not verified.',
      });
}

// ── Quarantine ────────────────────────────────────────────────────────────

/** Trigger → [label, class]; anything unknown reads QUARANTINED. */
export function quarantineTrigger(
  trigger: string | undefined,
  t: TFunction = i18nT,
): [string, string] {
  switch (String(trigger ?? '')) {
    case 'integrity':
      return [
        t('downloads.helpers.quarDurationIntegrity', { defaultValue: 'DURATION / INTEGRITY' }),
        'verif-rb-int',
      ];
    case 'acoustid':
      return [
        t('downloads.helpers.quarAcoustidMismatch', { defaultValue: 'ACOUSTID MISMATCH' }),
        'verif-rb-force',
      ];
    case 'acoustid_unverified':
      return [
        t('downloads.helpers.quarAcoustidUnverified', { defaultValue: 'ACOUSTID UNVERIFIED' }),
        'verif-rb-unv',
      ];
    case 'bit_depth':
      return [
        t('downloads.helpers.quarBitDepthFilter', { defaultValue: 'BIT DEPTH FILTER' }),
        'verif-rb-int',
      ];
    default:
      return [
        t('downloads.helpers.quarQuarantined', { defaultValue: 'QUARANTINED' }),
        'verif-rb-unv',
      ];
  }
}

/**
 * Sources that put their own service name in `source_username`.
 *
 * Anything else with a username came from Soulseek, where that field holds the
 * PEER's name — so it collapses to 'Soulseek' rather than showing a stranger's
 * handle as if it were a service.
 */
const STREAMING_SOURCES = [
  'youtube',
  'tidal',
  'qobuz',
  'hifi',
  'deezer_dl',
  'lidarr',
  'soundcloud',
  'amazon',
  'torrent',
  'usenet',
  'friend',
  'plugin',
];

export function quarantineSourceLabel(entry: AdlQuarantineEntry, t: TFunction = i18nT): string {
  const username = String(entry.source_username ?? '').toLowerCase();
  if (STREAMING_SOURCES.includes(username)) return sourceLabel(username, t);
  return entry.source_username ? sourceLabel('soulseek', t) : '';
}

// ── Batch ETA ─────────────────────────────────────────────────────────────

export interface RateSample {
  t: number;
  done: number;
}

/** How many samples the rate window keeps. */
export const RATE_WINDOW = 8;

/**
 * Append a sample and return the completion rate in tracks/sec.
 *
 * A sample is only recorded when `done` actually CHANGED — otherwise a stalled
 * batch would accumulate identical samples and its rate would decay toward zero
 * while the window filled, making the ETA drift upward for no reason.
 *
 * Mutates `samples` in place (it is the caller's per-batch array) and returns 0
 * until there are two points to measure between.
 */
export function sampleRate(samples: RateSample[], done: number, now: number): number {
  const last = samples[samples.length - 1];
  if (!last || last.done !== done) samples.push({ t: now, done });
  while (samples.length > RATE_WINDOW) samples.shift();
  if (samples.length < 2) return 0;
  const first = samples[0];
  const latest = samples[samples.length - 1];
  const dt = (latest.t - first.t) / 1000;
  const dd = latest.done - first.done;
  return dt > 0 && dd > 0 ? dd / dt : 0;
}

/**
 * The ETA string on a batch card's stat line.
 *
 * A release download reports the downloader's own speed/size instead of a
 * track-completion estimate, because there is only one file in flight.
 */
export function batchEta(
  batch: AdlBatch,
  samples: RateSample[],
  now: number,
  t: TFunction = i18nT,
): string {
  if (batch.phase === 'album_downloading') {
    const bundle = batch.album_bundle ?? {};
    const bits: string[] = [];
    if (bundle.speed) bits.push(bundle.speed);
    if (bundle.downloaded && bundle.size) bits.push(`${bundle.downloaded} / ${bundle.size}`);
    return bits.join(' · ');
  }
  if (batch.phase !== 'downloading') return '';
  const total = batch.total || 0;
  const done = (batch.completed || 0) + (batch.failed || 0);
  const remaining = total - done;
  if (remaining <= 0) return '';
  const rate = sampleRate(samples, done, now);
  if (rate <= 0) return '';
  return t('downloads.helpers.etaLeft', {
    defaultValue: '~{{duration}} left',
    duration: formatDuration(remaining / rate),
  });
}

// ── Live detail (#1156) ───────────────────────────────────────────────────

/**
 * The expanded row's label/value pairs for an in-flight task.
 *
 * Pure so the narration is testable as data. Every field is optional — the
 * engine attaches what it knows at that moment and this renders what arrived,
 * so a frame with nothing new collapses to an empty list (row shows no panel).
 */
export function liveDetailLines(dl: AdlDownload, t: TFunction = i18nT): Array<[string, string]> {
  const d = dl.live_detail;
  if (!d) return [];
  const lines: Array<[string, string]> = [];

  if (d.source && !d.username) {
    lines.push([
      dl.status === 'searching'
        ? t('downloads.helpers.statusSearching', { defaultValue: 'Searching' })
        : t('downloads.helpers.detailSource', { defaultValue: 'Source' }),
      d.source,
    ]);
  }
  if (d.query) {
    const ladder = d.query_count ? ` (${(d.query_index ?? 0) + 1}/${d.query_count})` : '';
    lines.push([
      t('downloads.helpers.detailQuery', { defaultValue: 'Query' }),
      `"${d.query}"${ladder}`,
    ]);
  }
  if (d.results != null) {
    const found = t('downloads.helpers.detailResults', {
      count: d.results,
      defaultValue_one: '{{count}} result',
      defaultValue_other: '{{count}} results',
    });
    const peers = d.responses
      ? t('downloads.helpers.detailPeers', {
          count: d.responses,
          defaultValue_one: ' from {{count}} peer',
          defaultValue_other: ' from {{count}} peers',
        })
      : '';
    lines.push([t('downloads.helpers.detailFound', { defaultValue: 'Found' }), `${found}${peers}`]);
  }
  if (d.by_source && Object.keys(d.by_source).length > 0) {
    const split = Object.entries(d.by_source)
      .sort((a, b) => b[1] - a[1])
      .map(([name, count]) => `${name} ${count}`)
      .join(' · ');
    lines.push([t('downloads.helpers.detailBySource', { defaultValue: 'By source' }), split]);
  }
  if (d.username) {
    // Streaming plugins use the source name as the username, so repeating it
    // says nothing; a Soulseek row names the actual peer.
    const isPeer =
      (d.source || '') === 'Soulseek' || (d.source || '').toLowerCase().includes('soulseek');
    lines.push([
      t('downloads.helpers.detailSource', { defaultValue: 'Source' }),
      isPeer
        ? t('downloads.helpers.detailPeerName', {
            defaultValue: 'Soulseek · peer {{peer}}',
            peer: d.username,
          })
        : d.source || d.username,
    ]);
  }
  if (d.release_title) {
    lines.push([
      t('downloads.helpers.detailRelease', { defaultValue: 'Release' }),
      d.release_title,
    ]);
  }
  if (d.filename) {
    lines.push([t('downloads.helpers.detailFile', { defaultValue: 'File' }), d.filename]);
  }
  if (d.candidate_count) {
    lines.push([
      t('downloads.helpers.detailCandidate', { defaultValue: 'Candidate' }),
      t('downloads.helpers.detailCandidateOf', {
        defaultValue: '{{current}} of {{total}}',
        current: (d.candidate_index ?? 0) + 1,
        total: d.candidate_count,
      }),
    ]);
  }
  if (d.picked) {
    const bits: string[] = [];
    if (d.picked.quality) bits.push(d.picked.quality.toUpperCase());
    if (d.picked.bitrate) bits.push(`${d.picked.bitrate} kbps`);
    if (d.picked.size) bits.push(formatBytes(d.picked.size));
    if (d.picked.confidence != null) {
      bits.push(
        t('downloads.helpers.detailConfidence', {
          defaultValue: 'confidence {{value}}',
          value: d.picked.confidence,
        }),
      );
    }
    if (bits.length) {
      lines.push([
        t('downloads.helpers.detailPicked', { defaultValue: 'Picked' }),
        bits.join(' · '),
      ]);
    }
  }
  if (d.picked && (d.picked.queue_length != null || d.picked.free_upload_slots != null)) {
    // why a 'Queued, Remotely' is what it is: the peer's own queue and slots
    const bits: string[] = [];
    if (d.picked.free_upload_slots != null) {
      bits.push(
        t('downloads.helpers.detailFreeSlots', {
          defaultValue: '{{number}} free slots',
          number: d.picked.free_upload_slots,
        }),
      );
    }
    if (d.picked.queue_length != null) {
      bits.push(
        t('downloads.helpers.detailQueue', {
          defaultValue: 'queue {{number}}',
          number: d.picked.queue_length,
        }),
      );
    }
    const avg = formatSpeed(d.picked.upload_speed);
    if (avg) {
      bits.push(
        t('downloads.helpers.detailAvgSpeed', { defaultValue: '{{speed}} avg', speed: avg }),
      );
    }
    if (bits.length) {
      lines.push([
        t('downloads.helpers.detailPeerStats', { defaultValue: 'Peer stats' }),
        bits.join(' · '),
      ]);
    }
  }
  if (d.slskd_state) {
    lines.push([
      t('downloads.helpers.detailQueueState', { defaultValue: 'Queue state' }),
      d.slskd_state,
    ]);
  }
  if (d.queued_seconds != null) {
    lines.push([
      t('downloads.helpers.detailWaited', { defaultValue: 'Waited' }),
      t('downloads.helpers.detailWaitedRemote', {
        defaultValue: '{{seconds}}s in the remote queue',
        seconds: d.queued_seconds,
      }),
    ]);
  }
  const speed = formatSpeed(d.speed);
  if (speed) lines.push([t('downloads.helpers.detailSpeed', { defaultValue: 'Speed' }), speed]);
  if (d.size) {
    const done = d.bytes ? `${formatBytes(d.bytes)} / ` : '';
    lines.push([
      t('downloads.helpers.detailSize', { defaultValue: 'Size' }),
      `${done}${formatBytes(d.size)}`,
    ]);
  }
  if (d.tried_sources) {
    lines.push([
      t('downloads.helpers.detailTried', { defaultValue: 'Tried' }),
      t('downloads.helpers.detailTriedPairs', {
        defaultValue: '{{number}} peer/file pairs so far',
        number: d.tried_sources,
      }),
    ]);
  }
  if (d.exhausted_sources?.length) {
    lines.push([
      t('downloads.helpers.detailExhausted', { defaultValue: 'Exhausted' }),
      d.exhausted_sources.join(' · '),
    ]);
  }
  if (d.held_reason) {
    lines.push([t('downloads.helpers.detailHeld', { defaultValue: 'Held' }), d.held_reason]);
  }
  return lines;
}

// ── quality upgrades ──────────────────────────────────────────────────────

/** a row started by a quality upgrade (it names the file it replaces) */
export function isUpgradeRow(dl: AdlDownload): boolean {
  return Boolean(dl.upgrade_of && (dl.upgrade_of.label || dl.upgrade_of.format));
}

/** the format word of a probed quality, "FLAC 24/96" -> "FLAC" */
function formatWord(quality: string | null | undefined): string {
  const word =
    String(quality || '')
      .trim()
      .split(/[\s/]+/)[0] || '';
  return word.toUpperCase();
}

/**
 * The upgrade on one line: "MP3 320 → FLAC" once the new file is in,
 * "Replacing MP3 320" while it is still being found. null for other rows.
 */
export function upgradeLine(dl: AdlDownload, t: TFunction = i18nT): string | null {
  if (!isUpgradeRow(dl)) return null;
  const from = dl.upgrade_of?.label || String(dl.upgrade_of?.format || '').toUpperCase();
  const to = dl.status === 'completed' ? formatWord(dl.quality) : '';
  return to
    ? `${from} → ${to}`
    : t('downloads.helpers.upgradeReplacing', { defaultValue: 'Replacing {{from}}', from });
}

// ── Quarantine kinds ──────────────────────────────────────────────────────

/** The tag a quarantined row wears: what stopped it. */
export const TRIGGER_TAGS: Record<string, string> = {
  integrity: 'Failed integrity check',
  acoustid: 'AcoustID mismatch',
  acoustid_unverified: 'Not confirmed',
  bit_depth: 'Bit depth filter',
};

export function triggerTag(trigger: string | undefined, t: TFunction = i18nT): string {
  switch (String(trigger ?? '')) {
    case 'integrity':
      return t('downloads.helpers.tagIntegrity', { defaultValue: 'Failed integrity check' });
    case 'acoustid':
      return t('downloads.helpers.tagAcoustidMismatch', { defaultValue: 'AcoustID mismatch' });
    case 'acoustid_unverified':
      return t('downloads.helpers.tagNotConfirmed', { defaultValue: 'Not confirmed' });
    case 'bit_depth':
      return t('downloads.helpers.tagBitDepthFilter', { defaultValue: 'Bit depth filter' });
    default:
      return t('downloads.helpers.tagQuarantined', { defaultValue: 'Quarantined' });
  }
}

/** One kind of quarantined file the review menu can delete at once. */
export interface QuarantineKind {
  key: string;
  /** "Delete all <label>" */
  label: string;
  /** "the 3 quarantined files <what>", in the confirm */
  what: string;
  matches: (entry: AdlQuarantineEntry) => boolean;
}

/** A trigger's kind entry: its trigger tag label and the confirm phrase for it. */
function triggerKind(trigger: string): QuarantineKind {
  return {
    key: trigger,
    get label() {
      return triggerTag(trigger);
    },
    get what() {
      return i18nT('downloads.helpers.kindTaggedWhat', {
        defaultValue: 'tagged “{{tag}}”',
        tag: triggerTag(trigger),
      });
    },
    matches: (entry: AdlQuarantineEntry) => entry.trigger === trigger,
  };
}

/** the one kind that isn't what a check said, but what the library has by now */
export const IN_LIBRARY_KIND = 'in_library';

/** The copies already in the library, then one kind per trigger. */
export const QUARANTINE_KINDS: QuarantineKind[] = [
  {
    key: IN_LIBRARY_KIND,
    get label() {
      return i18nT('downloads.helpers.kindInLibraryLabel', { defaultValue: 'in your library' });
    },
    get what() {
      return i18nT('downloads.helpers.kindInLibraryWhat', {
        defaultValue: 'whose track is already in your library',
      });
    },
    matches: (entry) => entry.library_status === 'present',
  },
  ...Object.keys(TRIGGER_TAGS).map(triggerKind),
];

/** The kinds these entries hold, each with its count, in menu order. */
export function quarantineKinds(
  entries: AdlQuarantineEntry[],
): { kind: QuarantineKind; count: number }[] {
  return QUARANTINE_KINDS.map((kind) => ({
    kind,
    count: entries.filter(kind.matches).length,
  })).filter(({ count }) => count > 0);
}
