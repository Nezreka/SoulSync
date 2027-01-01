/**
 * Pure helpers for the Tools page — transcribed 1:1 from the vanilla source.
 *
 * Every function here is a straight port of a named vanilla function; the
 * comments name it so the two can be diffed later. No behaviour is "tidied up"
 * on the way across, including the quirks — those are called out individually
 * and covered by tests, so a future change to one is a deliberate decision
 * rather than an accident.
 */

import { t as i18nT } from '@/i18n';

import type {
  BulkFixStatus,
  CacheHealthScore,
  CacheHealthStats,
  RepairJob,
  RepairJobRun,
} from './-tools.types';

import { needsYouClause } from './-tools.keep-best-bulk';

// ── Duplicate "Keep Best" ranking ────────────────────────────────────────────
//
// From `_dupFmtRank` / `_dupKey` in enrichment.js (_renderFindingDetail's
// `duplicate_tracks` case). This MIRRORS core/library/duplicate_keep.py and has
// to stay mirrored: the backend docstring records that the two drifted once
// (both ranked bitrate-first, which kept an MP3 whenever the FLAC's bitrate was
// missing from the DB). -tools.core.dupe-parity.test.ts differential-tests this
// against a fixture generated from the Python.

const DUPLICATE_FORMAT_RANK: Record<string, number> = {
  flac: 10,
  wav: 9,
  aiff: 9,
  aif: 9,
  ape: 8,
  m4a: 7,
  ogg: 6,
  opus: 6,
  mp3: 5,
  aac: 5,
  wma: 3,
};

/** Quality rank by file extension; higher is better, unknown is 1. */
export function duplicateFormatRank(filePath: string | null | undefined): number {
  const extension = String(filePath || '')
    .split('.')
    .pop()
    ?.toLowerCase();
  return (extension && DUPLICATE_FORMAT_RANK[extension]) || 1;
}

export interface DuplicateTrackLike {
  id?: number | string | null;
  file_path?: string | null;
  bitrate?: number | null;
  duration?: number | null;
  track_number?: number | null;
  /** server playlists this copy is in, set by the duplicate detector */
  playlists?: readonly string[] | null;
}

/** Sort key for picking the keeper — higher tuple wins. A copy in a server
 *  playlist first (deleting it would drop the song from that playlist), then
 *  format tier, so lossless beats lossy even when the lossless copy has no
 *  bitrate recorded. Mirrors core/library/duplicate_keep.py. */
export function duplicateSortKey(
  track: DuplicateTrackLike,
): [number, number, number, number, number] {
  return [
    track.playlists?.length ? 1 : 0,
    duplicateFormatRank(track.file_path),
    track.bitrate || 0,
    track.duration || 0,
    track.track_number || 0,
  ];
}

/**
 * The copy to keep from a duplicate group, or null when the group is empty.
 *
 * Ties keep the EARLIER track, matching both the vanilla reduce (which only
 * swaps on a strict `>`) and Python's `max` (which returns the first maximum).
 */
export function pickDuplicateToKeep<T extends DuplicateTrackLike>(tracks: readonly T[]): T | null {
  if (!tracks.length) return null;
  return tracks.reduce((best, candidate) => {
    const bestKey = duplicateSortKey(best);
    const candidateKey = duplicateSortKey(candidate);
    for (let index = 0; index < bestKey.length; index += 1) {
      if (candidateKey[index] !== bestKey[index]) {
        return candidateKey[index] > bestKey[index] ? candidate : best;
      }
    }
    return best;
  }, tracks[0]);
}

// ── Repair job settings labels ───────────────────────────────────────────────

/** From `_prettifyRepairSettingKey` (enrichment.js). Full-key overrides first,
 *  then acronym fix-ups the naive Title Case would botch. */
const SETTING_FULL_KEY_LABELS: Record<string, string> = {
  get deep_audio_verify() {
    return i18nT('tools.core.settingLabels.deepAudioVerify', {
      defaultValue: 'Deep Audio Verify (ffmpeg decode — CPU heavy)',
    });
  },
};

/** Preserve structured setting values as JSON instead of "[object Object]". */
export function repairSettingText(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'object') return JSON.stringify(value);
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  return '';
}

const SETTING_ACRONYMS: Record<string, string> = {
  eps: 'EPs',
  id: 'ID',
  url: 'URL',
  mb: 'MB',
  ac: 'AC',
  os: 'OS',
  api: 'API',
  mp3: 'MP3',
  flac: 'FLAC',
  cd: 'CD',
};

/** `max_unresolved_fraction` → `maxUnresolvedFraction` — the key segment the
 *  `tools.server.setting*` catalogs use (mirrors core/repair_i18n.camel). */
function camelKey(key: string): string {
  return key
    .replace(/^_+/, '')
    .split(/[^A-Za-z0-9]+/)
    .filter(Boolean)
    .map((word, index) => (index === 0 ? word : word.charAt(0).toUpperCase() + word.slice(1)))
    .join('');
}

export function prettifyRepairSettingKey(key: string): string {
  const override = SETTING_FULL_KEY_LABELS[key];
  if (override) return override;
  const english = key
    .replace(/^_+/, '')
    .split('_')
    .map(
      (word) =>
        SETTING_ACRONYMS[word.toLowerCase()] || word.charAt(0).toUpperCase() + word.slice(1),
    )
    .join(' ');
  // The server sends no setting labels: the fields are named by their config
  // key, so the Russian label lives beside this helper, in the shared catalog.
  return i18nT(`tools.server.settings.${camelKey(key)}`, { defaultValue: english });
}

/** A select option's caption (`review`, `fill_missing`, `1w`) — same idea as
 *  prettifyRepairSettingKey, under its own catalog branch because the option
 *  values are shared between jobs with different meanings of the same word. */
export function settingOptionLabel(option: string): string {
  const english = option
    .replace(/^_+/, '')
    .split('_')
    .map(
      (word) =>
        SETTING_ACRONYMS[word.toLowerCase()] || word.charAt(0).toUpperCase() + word.slice(1),
    )
    .join(' ');
  return i18nT(`tools.server.settingOptions.${camelKey(option)}`, { defaultValue: english });
}

/** A `_section_*` key is a group divider, not a setting; its VALUE is the title. */
export function isRepairSettingSection(key: string): boolean {
  return key.startsWith('_section_');
}

// ── Job card badges ──────────────────────────────────────────────────────────

export type RepairJobBadge =
  | { kind: 'pending'; count: number }
  | { kind: 'historical'; count: number }
  | { kind: 'none' };

/**
 * From the badge block in `loadRepairJobs`.
 *
 * Prefers the CURRENT pending count so the badge agrees with what the Findings
 * tab actually shows, and falls back to the last run's `findings_created` only
 * when pending is zero — otherwise a scan that found 372 duplicates and then had
 * them all bulk-fixed still reads "372 findings" against an empty Pending tab,
 * which looks like a bug.
 */
export function repairJobBadge(
  job: Pick<RepairJob, 'pending_findings_count' | 'last_run'>,
): RepairJobBadge {
  const pending = job.pending_findings_count || 0;
  if (pending > 0) return { kind: 'pending', count: pending };
  const lastScan = job.last_run ? job.last_run.findings_created || 0 : 0;
  if (lastScan > 0) return { kind: 'historical', count: lastScan };
  return { kind: 'none' };
}

export type RepairJobDot = 'running' | 'enabled' | 'disabled';

/** From the `dotClass` ternary in `loadRepairJobs`. Running wins over disabled. */
export function repairJobDot(job: Pick<RepairJob, 'is_running' | 'enabled'>): RepairJobDot {
  if (job.is_running) return 'running';
  return job.enabled ? 'enabled' : 'disabled';
}

/** From `cardClass`: note this is NOT the same ternary as the dot — an enabled,
 *  idle job gets no class at all rather than 'enabled'. */
export function repairJobCardClass(job: Pick<RepairJob, 'is_running' | 'enabled'>): string {
  if (job.is_running) return 'running';
  return job.enabled ? '' : 'disabled';
}

/** A job runs in dry-run mode when its settings say so; drives the flow badge. */
export function isRepairJobDryRun(job: Pick<RepairJob, 'settings'>): boolean {
  return Boolean(job.settings && (job.settings as Record<string, unknown>).dry_run === true);
}

// ── Findings ─────────────────────────────────────────────────────────────────

export const FINDING_SEVERITY_ICONS: Record<string, string> = {
  info: 'ℹ️',
  warning: '⚠️',
  // The backend's top severity is `error`; `critical` stays mapped because
  // older rows and the CSS class both use that word.
  error: '🔴',
  critical: '🔴',
};

export function findingSeverityIcon(severity: string | null | undefined): string {
  return FINDING_SEVERITY_ICONS[severity as string] || FINDING_SEVERITY_ICONS.info;
}

/** CSS modifier for a severity. The stylesheet has `.repair-finding-card.critical`
 *  and no `.error`, so the emitted `error` maps onto it rather than churning
 *  the stylesheet (and losing the styling for rows already stored either way). */
export function findingSeverityClass(severity: string | null | undefined): string {
  const value = String(severity || 'info');
  if (value === 'error' || value === 'critical') return 'critical';
  return value === 'warning' ? 'warning' : 'info';
}

export const FINDING_TYPE_LABELS: Record<string, string> = {
  get dead_file() {
    return i18nT('tools.core.typeLabels.deadFile', { defaultValue: 'Dead File' });
  },
  get library_unreachable() {
    return i18nT('tools.core.typeLabels.libraryUnreachable', {
      defaultValue: 'Unreachable Library',
    });
  },
  get orphan_file() {
    return i18nT('tools.core.typeLabels.orphanFile', { defaultValue: 'Orphan' });
  },
  get acoustid_mismatch() {
    return i18nT('tools.core.typeLabels.acoustidMismatch', { defaultValue: 'Wrong Song' });
  },
  get acoustid_no_match() {
    return i18nT('tools.core.typeLabels.acoustidNoMatch', { defaultValue: 'No Match' });
  },
  get fake_lossless() {
    return i18nT('tools.core.typeLabels.fakeLossless', { defaultValue: 'Fake Lossless' });
  },
  get duplicate_tracks() {
    return i18nT('tools.core.typeLabels.duplicateTracks', { defaultValue: 'Duplicate' });
  },
  get native_duplicate_tracks() {
    return i18nT('tools.core.typeLabels.nativeDuplicateTracks', { defaultValue: 'Duplicate' });
  },
  get native_duplicate_releases() {
    return i18nT('tools.core.typeLabels.nativeDuplicateReleases', {
      defaultValue: 'Duplicate Release',
    });
  },
  get incomplete_album() {
    return i18nT('tools.core.typeLabels.incompleteAlbum', { defaultValue: 'Incomplete' });
  },
  get path_mismatch() {
    return i18nT('tools.core.typeLabels.pathMismatch', { defaultValue: 'Path Mismatch' });
  },
  get metadata_gap() {
    return i18nT('tools.core.typeLabels.metadataGap', { defaultValue: 'Missing Metadata' });
  },
  get missing_cover_art() {
    return i18nT('tools.core.typeLabels.missingCoverArt', { defaultValue: 'Missing Art' });
  },
  get track_number_mismatch() {
    return i18nT('tools.core.typeLabels.trackNumberMismatch', {
      defaultValue: 'Track Number',
    });
  },
  get missing_lyrics() {
    return i18nT('tools.core.typeLabels.missingLyrics', { defaultValue: 'Missing Lyrics' });
  },
  get expired_download() {
    return i18nT('tools.core.typeLabels.expiredDownload', { defaultValue: 'Expired' });
  },
  get missing_replaygain() {
    return i18nT('tools.core.typeLabels.missingReplaygain', {
      defaultValue: 'No ReplayGain',
    });
  },
  get replaygain_retag() {
    return i18nT('tools.core.typeLabels.replaygainRetag', { defaultValue: 'RG Re-analyze' });
  },
  get zero_length_mp4() {
    return i18nT('tools.core.typeLabels.zeroLengthMp4', { defaultValue: 'Shows 0:00' });
  },
  get untagged_download() {
    return i18nT('tools.core.typeLabels.untaggedDownload', { defaultValue: 'Untagged' });
  },
  get empty_folder() {
    return i18nT('tools.core.typeLabels.emptyFolder', { defaultValue: 'Empty Folder' });
  },
  get missing_lossy_copy() {
    return i18nT('tools.core.typeLabels.missingLossyCopy', { defaultValue: 'No Lossy Copy' });
  },
  get library_retag() {
    return i18nT('tools.core.typeLabels.libraryRetag', { defaultValue: 'Re-tag' });
  },
  get quality_upgrade() {
    return i18nT('tools.core.typeLabels.qualityUpgrade', { defaultValue: 'Low Quality' });
  },
  get quality_upgrade_review() {
    return i18nT('tools.core.typeLabels.qualityUpgradeReview', {
      defaultValue: 'Quality Upgrade Review',
    });
  },
  get quality_format_not_targeted() {
    return i18nT('tools.core.typeLabels.qualityFormatNotTargeted', {
      defaultValue: 'Format Not in Profile',
    });
  },
  get quality_unknown() {
    return i18nT('tools.core.typeLabels.qualityUnknown', { defaultValue: 'Quality Unknown' });
  },
  get short_preview_track() {
    return i18nT('tools.core.typeLabels.shortPreviewTrack', { defaultValue: 'Preview Clip' });
  },
  get album_genre_differs() {
    return i18nT('tools.core.typeLabels.albumGenreDiffers', { defaultValue: 'Two Genres' });
  },
  get genre_cleanup() {
    return i18nT('tools.core.typeLabels.genreCleanup', { defaultValue: 'Genres' });
  },
  get genre_enrichment() {
    return i18nT('tools.core.typeLabels.genreEnrichment', { defaultValue: 'Genre Enrichment' });
  },
  get comma_artist_split() {
    return i18nT('tools.core.typeLabels.commaArtistSplit', { defaultValue: 'Comma Artist' });
  },
  get suspect_album_tag() {
    return i18nT('tools.core.typeLabels.suspectAlbumTag', { defaultValue: 'Suspect Album' });
  },
};

/** Unknown types fall back to the raw id with underscores spaced out. */
export function findingTypeLabel(findingType: string): string {
  return FINDING_TYPE_LABELS[findingType] || findingType.replace(/_/g, ' ');
}

/** Finding types with an automated fix, mapped to their button label. Note
 *  `missing_discography_track` is fixable but has NO entry in the type labels
 *  above — that asymmetry is in the vanilla and is preserved. */
export const FINDING_FIXABLE_TYPES: Record<string, string> = {
  get dead_file() {
    return i18nT('tools.core.fixLabels.deadFile', { defaultValue: 'Re-download or remove' });
  },
  get library_unreachable() {
    return i18nT('tools.core.fixLabels.libraryUnreachable', { defaultValue: 'They are gone' });
  },
  get orphan_file() {
    return i18nT('tools.core.fixLabels.orphanFile', { defaultValue: 'Resolve' });
  },
  get track_number_mismatch() {
    return i18nT('tools.core.fixLabels.trackNumberMismatch', { defaultValue: 'Fix' });
  },
  get missing_cover_art() {
    return i18nT('tools.core.fixLabels.missingCoverArt', { defaultValue: 'Apply Art' });
  },
  get missing_lyrics() {
    return i18nT('tools.core.fixLabels.missingLyrics', { defaultValue: 'Apply Lyrics' });
  },
  get missing_replaygain() {
    return i18nT('tools.core.fixLabels.missingReplaygain', { defaultValue: 'Apply RG' });
  },
  get replaygain_retag() {
    return i18nT('tools.core.fixLabels.replaygainRetag', { defaultValue: 'Re-analyze' });
  },
  get zero_length_mp4() {
    return i18nT('tools.core.fixLabels.zeroLengthMp4', { defaultValue: 'Fix Length' });
  },
  get untagged_download() {
    return i18nT('tools.core.fixLabels.untaggedDownload', { defaultValue: 'Write Tags' });
  },
  get empty_folder() {
    return i18nT('tools.core.fixLabels.emptyFolder', { defaultValue: 'Delete Folder' });
  },
  get expired_download() {
    return i18nT('tools.core.fixLabels.expiredDownload', { defaultValue: 'Delete' });
  },
  get metadata_gap() {
    return i18nT('tools.core.fixLabels.metadataGap', { defaultValue: 'Apply' });
  },
  // duplicate_tracks (3.6.1's) has no fixer since the native detector replaced it (G16-3)
  get native_duplicate_tracks() {
    return i18nT('tools.core.fixLabels.nativeDuplicateTracks', { defaultValue: 'Keep Best' });
  },
  get native_duplicate_releases() {
    return i18nT('tools.core.fixLabels.nativeDuplicateReleases', {
      defaultValue: 'Review Merge',
    });
  },
  get incomplete_album() {
    return i18nT('tools.core.fixLabels.incompleteAlbum', { defaultValue: 'Auto-Fill' });
  },
  get missing_lossy_copy() {
    return i18nT('tools.core.fixLabels.missingLossyCopy', { defaultValue: 'Convert' });
  },
  get acoustid_mismatch() {
    return i18nT('tools.core.fixLabels.acoustidMismatch', { defaultValue: 'Fix' });
  },
  get quality_upgrade() {
    return i18nT('tools.core.fixLabels.qualityUpgrade', { defaultValue: 'Upgrade' });
  },
  get quality_upgrade_review() {
    return i18nT('tools.core.fixLabels.qualityUpgradeReview', {
      defaultValue: 'Wishlist & Upgrade',
    });
  },
  get quality_format_not_targeted() {
    return i18nT('tools.core.fixLabels.qualityFormatNotTargeted', {
      defaultValue: 'Leave As-is',
    });
  },
  get quality_unknown() {
    return i18nT('tools.core.fixLabels.qualityUnknown', { defaultValue: 'Leave As-is' });
  },
  get missing_discography_track() {
    return i18nT('tools.core.fixLabels.missingDiscographyTrack', {
      defaultValue: 'Add to Wishlist',
    });
  },
  get library_retag() {
    return i18nT('tools.core.fixLabels.libraryRetag', { defaultValue: 'Apply Tags' });
  },
  get short_preview_track() {
    return i18nT('tools.core.fixLabels.shortPreviewTrack', { defaultValue: 'Re-download' });
  },
  get fake_lossless() {
    return i18nT('tools.core.fixLabels.fakeLossless', { defaultValue: 'Re-download' });
  },
  get album_genre_differs() {
    return i18nT('tools.core.fixLabels.albumGenreDiffers', { defaultValue: 'Use New Genre' });
  },
  get genre_cleanup() {
    return i18nT('tools.core.fixLabels.genreCleanup', { defaultValue: 'Clean Genres' });
  },
  get genre_enrichment() {
    return i18nT('tools.core.fixLabels.genreEnrichment', { defaultValue: 'Apply Genres' });
  },
  get comma_artist_split() {
    return i18nT('tools.core.fixLabels.commaArtistSplit', { defaultValue: 'Split Artists' });
  },
  get suspect_album_tag() {
    return i18nT('tools.core.fixLabels.suspectAlbumTag', { defaultValue: 'Re-identify' });
  },
};

export function findingFixLabel(findingType: string, entityType?: string | null): string | null {
  // a poisoned album is fixed one track at a time, so its finding opens the
  // album instead of the single-track re-identify (#1567)
  if (findingType === 'suspect_album_tag' && entityType === 'album') {
    return i18nT('tools.core.openAlbum', { defaultValue: 'Open album' });
  }
  return FINDING_FIXABLE_TYPES[findingType] ?? null;
}

/** Types whose fix ends in a re-download — but only while the finding names a
 *  catalogue track. The corruption detector also walks the library folders, so
 *  it raises rows with `entity_type: 'file'` and no id for audio no lib2 row
 *  points at. Nothing can be re-requested for those, so the fix is a plain
 *  delete; saying "Re-download" was a promise the backend answered with
 *  "No track ID associated with this finding". */
const SUBJECTLESS_DELETE_ONLY_TYPES = new Set([
  'corrupt_audio',
  'short_preview_track',
  'fake_lossless',
]);

/** The button label for ONE finding row — `findingFixLabel` by type, unless the
 *  row has no track behind it and the type's verb only makes sense with one. */
export function findingRowFixLabel(finding: {
  finding_type: string;
  entity_type?: string | null;
  entity_id?: string | number | null;
}): string | null {
  if (!finding.entity_id && SUBJECTLESS_DELETE_ONLY_TYPES.has(finding.finding_type)) {
    return i18nT('tools.core.deleteFile', { defaultValue: 'Delete File' });
  }
  return findingFixLabel(finding.finding_type, finding.entity_type);
}

/** The `lib2:<track id>` the redownload modal searches for, or null when the
 *  finding names no catalogue track. A file-subject finding (fake lossless)
 *  carries the FILE's id as `entity_id`; handing that to the modal would
 *  search for, and replace, whichever track happens to share the number. */
export function findingRedownloadTrackId(finding: {
  entity_type?: string | null;
  entity_id?: string | number | null;
  details?: Record<string, unknown> | null;
}): string | null {
  if (!finding.entity_id) return null;
  if (finding.entity_type !== 'file') return String(finding.entity_id);
  const linked = finding.details?.library_v2 as { track_id?: unknown } | undefined;
  const trackId = linked?.track_id;
  return typeof trackId === 'number' || (typeof trackId === 'string' && trackId !== '')
    ? `lib2:${trackId}`
    : null;
}

export const FINDING_ACTION_LABELS: Record<string, string> = {
  get removed_db_entry() {
    return i18nT('tools.core.actionLabels.removedDbEntry', { defaultValue: 'Entry Removed' });
  },
  get added_to_wishlist() {
    return i18nT('tools.core.actionLabels.addedToWishlist', { defaultValue: 'Wishlisted' });
  },
  get deleted_file() {
    return i18nT('tools.core.actionLabels.deletedFile', { defaultValue: 'File Deleted' });
  },
  get genres_cleaned() {
    return i18nT('tools.core.actionLabels.genresCleaned', { defaultValue: 'Genres Cleaned' });
  },
  get artists_split() {
    return i18nT('tools.core.actionLabels.artistsSplit', { defaultValue: 'Artists Split' });
  },
  get kept_whole() {
    return i18nT('tools.core.actionLabels.keptWhole', { defaultValue: 'Kept As One Artist' });
  },
  get already_gone() {
    return i18nT('tools.core.actionLabels.alreadyGone', { defaultValue: 'Already Gone' });
  },
  get fixed_track_number() {
    return i18nT('tools.core.actionLabels.fixedTrackNumber', { defaultValue: 'Track # Fixed' });
  },
  get applied_cover_art() {
    return i18nT('tools.core.actionLabels.appliedCoverArt', { defaultValue: 'Art Applied' });
  },
  get applied_metadata() {
    return i18nT('tools.core.actionLabels.appliedMetadata', { defaultValue: 'Metadata Applied' });
  },
  get applied_lyrics() {
    return i18nT('tools.core.actionLabels.appliedLyrics', { defaultValue: 'Lyrics Applied' });
  },
  get wrote_tags() {
    return i18nT('tools.core.actionLabels.wroteTags', { defaultValue: 'Tags Written' });
  },
  get already_tagged() {
    return i18nT('tools.core.actionLabels.alreadyTagged', { defaultValue: 'Already Tagged' });
  },
  get fixed_length() {
    return i18nT('tools.core.actionLabels.fixedLength', { defaultValue: 'Length Fixed' });
  },
  get deleted_expired() {
    return i18nT('tools.core.actionLabels.deletedExpired', { defaultValue: 'Deleted' });
  },
  get removed_duplicates() {
    return i18nT('tools.core.actionLabels.removedDuplicates', {
      defaultValue: 'Duplicates Removed',
    });
  },
  get one_genre() {
    return i18nT('tools.core.actionLabels.oneGenre', { defaultValue: 'New Genre Used' });
  },
  get genres_applied() {
    return i18nT('tools.core.actionLabels.genresApplied', { defaultValue: 'Genres Applied' });
  },
  get genres_kept() {
    return i18nT('tools.core.actionLabels.genresKept', { defaultValue: 'Kept As Is' });
  },
  get ignored() {
    return i18nT('tools.core.actionLabels.ignored', { defaultValue: 'Ignored' });
  },
  // the file a finding was about vanished before it was fixed (#1143)
  get obsolete() {
    return i18nT('tools.core.actionLabels.obsolete', { defaultValue: 'File Gone' });
  },
  // the video side's fix actions
  get wishlisted() {
    return i18nT('tools.core.actionLabels.wishlisted', { defaultValue: 'Wishlisted' });
  },
  get grabbed() {
    return i18nT('tools.core.actionLabels.grabbed', { defaultValue: 'Grabbed' });
  },
  get refreshed() {
    return i18nT('tools.core.actionLabels.refreshed', { defaultValue: 'Refreshed' });
  },
  get removed() {
    return i18nT('tools.core.actionLabels.removed', { defaultValue: 'Removed' });
  },
  get marked_deleted() {
    return i18nT('tools.core.actionLabels.markedDeleted', { defaultValue: 'Marked Deleted' });
  },
  get forgotten() {
    return i18nT('tools.core.actionLabels.forgotten', { defaultValue: 'Forgotten' });
  },
  get flagged() {
    return i18nT('tools.core.actionLabels.flagged', { defaultValue: 'Flagged' });
  },
  get cleaned() {
    return i18nT('tools.core.actionLabels.cleaned', { defaultValue: 'Cleaned' });
  },
  get renamed() {
    return i18nT('tools.core.actionLabels.renamed', { defaultValue: 'Renamed' });
  },
  get queued() {
    return i18nT('tools.core.actionLabels.queued', { defaultValue: 'Queued' });
  },
  // retired by a later scan that no longer saw the problem
  get 'superseded by a newer scan'() {
    return i18nT('tools.core.actionLabels.supersededByNewerScan', {
      defaultValue: 'Gone on rescan',
    });
  },
};

/** The badge shown on a non-pending finding: the user action if we have a label
 *  for it, else the raw status. */
export function findingStatusBadge(
  status: string,
  userAction: string | null | undefined,
): string | null {
  if (status === 'pending') return null;
  return FINDING_ACTION_LABELS[userAction as string] || status;
}

/** From `loadRepairFindings`: the path shown under a finding, first hit wins. */
export function findingFilePath(finding: {
  file_path?: string | null;
  details?: Record<string, unknown> | null;
}): string {
  const details = finding.details || {};
  return (
    finding.file_path || (details.original_path as string) || (details.file_path as string) || ''
  );
}

// ── Pagination ───────────────────────────────────────────────────────────────

export const REPAIR_PAGE_SIZE_OPTIONS = [30, 60, 100] as const;
export const REPAIR_DEFAULT_PAGE_SIZE = 30;

/** From the IIFE behind `REPAIR_FINDINGS_PAGE_SIZE` — anything not in the
 *  allowed set (including a NaN parse) falls back to 30. */
export function normalizeFindingsPageSize(raw: string | number | null | undefined): number {
  const size = typeof raw === 'number' ? raw : Number.parseInt(String(raw ?? ''), 10);
  return (REPAIR_PAGE_SIZE_OPTIONS as readonly number[]).includes(size)
    ? size
    : REPAIR_DEFAULT_PAGE_SIZE;
}

export interface FindingsPagination {
  totalPages: number;
  /** Numbered buttons to render, 0-based. Empty when there's a single page. */
  pages: number[];
  showFirst: boolean;
  showFirstEllipsis: boolean;
  showLast: boolean;
  showLastEllipsis: boolean;
  showPrev: boolean;
  showNext: boolean;
}

/**
 * From `renderRepairFindingsPagination`. The window is 7 wide, anchored 3 before
 * the current page and shifted back when it would overrun the end.
 */
export function findingsPagination(
  total: number,
  currentPage: number,
  pageSize: number,
): FindingsPagination {
  const totalPages = Math.ceil(total / pageSize);
  if (totalPages <= 1) {
    return {
      totalPages,
      pages: [],
      showFirst: false,
      showFirstEllipsis: false,
      showLast: false,
      showLastEllipsis: false,
      showPrev: false,
      showNext: false,
    };
  }

  let startPage = Math.max(0, currentPage - 3);
  const endPage = Math.min(totalPages, startPage + 7);
  if (endPage - startPage < 7) startPage = Math.max(0, endPage - 7);

  const pages: number[] = [];
  for (let page = startPage; page < endPage; page += 1) pages.push(page);

  return {
    totalPages,
    pages,
    showFirst: startPage > 0,
    showFirstEllipsis: startPage > 1,
    showLast: endPage < totalPages,
    showLastEllipsis: endPage < totalPages - 1,
    showPrev: currentPage > 0,
    showNext: currentPage < totalPages - 1,
  };
}

// ── Mass-orphan safety gate ──────────────────────────────────────────────────

/** From core.js. Deliberately duplicated as a constant here so the React page
 *  doesn't depend on a vanilla global — the value must stay in step. */
export const MASS_ORPHAN_THRESHOLD = 20;

/**
 * Whether a bulk orphan fix needs the type-the-phrase dialog.
 *
 * From `_isMassOrphanFix`: the count alone isn't enough — at least one visible
 * finding must carry the backend's `mass_orphan` flag (set when >50% of scanned
 * files look like orphans, i.e. probably a path mismatch rather than real
 * orphans). The vanilla reads that flag off the DOM; the caller passes it in
 * here instead.
 */
export function isMassOrphanFix(
  jobId: string | null | undefined,
  count: number,
  anyFindingFlaggedMassOrphan: boolean,
): boolean {
  if (count <= MASS_ORPHAN_THRESHOLD) return false;
  if (jobId === 'orphan_file_detector' || !jobId) return anyFindingFlaggedMassOrphan;
  return false;
}

// ── Cache health ─────────────────────────────────────────────────────────────

/** From the shared scoring expression in `_loadCacheHealthStats` and
 *  `openCacheHealthModal` (they compute it identically). */
export function cacheHealthScore(
  stats: Pick<CacheHealthStats, 'junk_entities' | 'stale_mb_nulls'>,
): CacheHealthScore {
  if (stats.junk_entities === 0 && stats.stale_mb_nulls === 0) return 'healthy';
  return stats.junk_entities > 50 ? 'poor' : 'fair';
}

export function cacheHealthLabel(score: CacheHealthScore): string {
  if (score === 'healthy') {
    return i18nT('tools.core.cacheHealth.healthy', { defaultValue: 'Healthy' });
  }
  return score === 'fair'
    ? i18nT('tools.core.cacheHealth.fair', { defaultValue: 'Needs Cleanup' })
    : i18nT('tools.core.cacheHealth.poor', { defaultValue: 'Needs Attention' });
}

/** The modal words the same score differently from the inline bar. */
export function cacheHealthModalLabel(score: CacheHealthScore): string {
  if (score === 'healthy') {
    return i18nT('tools.core.cacheHealth.modalHealthy', { defaultValue: 'Cache is healthy' });
  }
  return score === 'fair'
    ? i18nT('tools.core.cacheHealth.modalFair', { defaultValue: 'Minor issues detected' })
    : i18nT('tools.core.cacheHealth.modalPoor', { defaultValue: 'Cleanup recommended' });
}

const CACHE_SOURCE_COLORS: Record<string, string> = {
  spotify: '#1DB954',
  itunes: '#FC3C44',
  deezer: '#A238FF',
  musicbrainz: '#BA478F',
};

export function cacheSourceColor(source: string): string {
  return CACHE_SOURCE_COLORS[source] || '#666';
}

export function cacheSourceLabel(source: string): string {
  return source === 'musicbrainz' ? 'MusicBrainz' : source;
}

/** From the by-source bar block: MusicBrainz is folded in from its own total,
 *  and every bar is scaled against the largest source (min 1, so an all-zero
 *  set can't divide by zero). */
export function cacheSourceBars(
  stats: Pick<CacheHealthStats, 'by_source' | 'total_musicbrainz'>,
): Array<{ source: string; label: string; count: number; percent: number; color: string }> {
  const sources: Record<string, number> = { ...stats.by_source };
  if (stats.total_musicbrainz) sources.musicbrainz = stats.total_musicbrainz;
  const max = Math.max(...Object.values(sources), 1);
  return Object.entries(sources).map(([source, count]) => ({
    source,
    label: cacheSourceLabel(source),
    count,
    percent: Math.round((count / max) * 100),
    color: cacheSourceColor(source),
  }));
}

// ── Formatting ───────────────────────────────────────────────────────────────

/** From `_formatFileSize`. Note 0 bytes renders as '-', not '0 B'. */
export function formatFileSize(bytes: number | null | undefined): string {
  if (!bytes) return '-';
  if (bytes < 1024) {
    return i18nT('tools.core.size.bytes', { size: bytes, defaultValue: '{{size}} B' });
  }
  if (bytes < 1048576) {
    return i18nT('tools.core.size.kb', {
      size: (bytes / 1024).toFixed(1),
      defaultValue: '{{size}} KB',
    });
  }
  return i18nT('tools.core.size.mb', {
    size: (bytes / 1048576).toFixed(1),
    defaultValue: '{{size}} MB',
  });
}

/** From `formatCacheAge` (wishlist-tools.js). Compact form: 'now', '5m', '3h',
 *  '2d', '4mo'. Months are a flat 30 days. */
/**
 * Parse a timestamp the way its WRITER meant it.
 *
 * Every timestamp on this page comes from SQLite's CURRENT_TIMESTAMP, which
 * is UTC and formatted `YYYY-MM-DD HH:MM:SS` — no `T`, no zone. JS parses
 * exactly that shape as LOCAL time, so west of Greenwich every run and every
 * finding was read as happening in the future: ages came out negative and
 * printed as "now", and a run from this morning claimed to be minutes old.
 * That is what made the run history unreadable.
 *
 * Anything already carrying a `T`, a `Z` or an offset is a real ISO string
 * and is left alone.
 */
export function parseDbTimestamp(timestamp: string): number {
  const bare = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(\.\d+)?$/.test(timestamp.trim());
  return new Date(bare ? `${timestamp.trim().replace(' ', 'T')}Z` : timestamp).getTime();
}

export function formatCacheAge(
  timestamp: string | null | undefined,
  now: number = Date.now(),
): string {
  if (!timestamp) return '—';
  const minutes = Math.floor((now - parseDbTimestamp(timestamp)) / 60000);
  // A future stamp is clock skew, not a negative age. Say "now" rather than
  // printing "-3h" at somebody.
  if (minutes < 1) return i18nT('tools.core.age.now', { defaultValue: 'now' });
  if (minutes < 60) {
    return i18nT('tools.core.age.minutes', { count: minutes, defaultValue: '{{count}}m' });
  }
  const hours = Math.floor(minutes / 60);
  if (hours < 24) {
    return i18nT('tools.core.age.hours', { count: hours, defaultValue: '{{count}}h' });
  }
  const days = Math.floor(hours / 24);
  if (days < 30) {
    return i18nT('tools.core.age.days', { count: days, defaultValue: '{{count}}d' });
  }
  return i18nT('tools.core.age.months', {
    count: Math.floor(days / 30),
    defaultValue: '{{count}}mo',
  });
}

/**
 * From `timeAgo` (stats-automations.js), used by the backup list.
 *
 * The bare-timestamp branch is load-bearing: backups are written with
 * `datetime.utcfromtimestamp(...)` (web_server.py, list_backups_endpoint), i.e.
 * naive UTC, so without the 'Z' the browser reads them as LOCAL and every backup
 * looks hours off. `includes('-', 10)` looks for a timezone offset AFTER the date
 * part, so the date's own dashes don't count as one.
 *
 * IMPORTANT — the opposite is true elsewhere, and "fixing" it would break it:
 * `last_full_refresh` is written with `datetime.now().isoformat()`
 * (music_database.py), i.e. naive LOCAL, and the DB-updater card parses it with a
 * bare `new Date(...)`. Local-written + local-parsed is already correct there.
 * Do NOT normalise that one to UTC when the card is ported.
 */
export function timeAgo(dateStr: string | null | undefined, now: number = Date.now()): string {
  if (!dateStr) return '';
  let stamp = dateStr;
  if (!stamp.includes('Z') && !stamp.includes('+') && !stamp.includes('-', 10)) stamp += 'Z';
  const seconds = Math.floor((now - new Date(stamp).getTime()) / 1000);
  if (seconds < 5) return i18nT('tools.core.ago.justNow', { defaultValue: 'just now' });
  if (seconds < 60) {
    return i18nT('tools.core.ago.seconds', { count: seconds, defaultValue: '{{count}}s ago' });
  }
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) {
    return i18nT('tools.core.ago.minutes', { count: minutes, defaultValue: '{{count}}m ago' });
  }
  const hours = Math.floor(minutes / 60);
  if (hours < 24) {
    return i18nT('tools.core.ago.hours', { count: hours, defaultValue: '{{count}}h ago' });
  }
  const days = Math.floor(hours / 24);
  if (days < 30) {
    return i18nT('tools.core.ago.days', { count: days, defaultValue: '{{count}}d ago' });
  }
  return i18nT('tools.core.ago.months', {
    count: Math.floor(days / 30),
    defaultValue: '{{count}}mo ago',
  });
}

/** From `_renderScoreBar`: a 0..1 score to a percent plus its band class. */
export function scoreBar(value: number | null | undefined): {
  percent: number;
  band: 'good' | 'warn' | 'bad';
} {
  const percent = Math.round((value || 0) * 100);
  const band = percent >= 80 ? 'good' : percent >= 50 ? 'warn' : 'bad';
  return { percent, band };
}

/** From `updateBackupManagerUI` — 'Never'/'—' when there are no backups. */
export function backupSummary(
  backups: readonly { created: string; size_mb: number }[] | null | undefined,
  now: number = Date.now(),
): { lastBackup: string; latestSize: string } {
  if (backups && backups.length > 0) {
    return {
      lastBackup: timeAgo(backups[0].created, now),
      latestSize: i18nT('tools.core.size.mb', {
        size: backups[0].size_mb,
        defaultValue: '{{size}} MB',
      }),
    };
  }
  return {
    lastBackup: i18nT('tools.core.never', { defaultValue: 'Never' }),
    latestSize: '—',
  };
}

/**
 * From `renderBackupList`: the API returns naive UTC, so a 'Z' is appended when
 * the string doesn't already carry one. NB this check is weaker than `timeAgo`'s
 * — it only looks for 'Z', not for a `+hh:mm` offset. Kept as-is.
 */
export function backupTimestamp(created: string): Date {
  return new Date(created + (created.includes('Z') ? '' : 'Z'));
}

/** From `updateDuplicateCleanProgressUI` — GB above 1024 MB, else MB. Note the
 *  stat row uses 2 decimals and the completion toast uses 1 for MB. */
export function formatFreedSpace(spaceMb: number, decimals: 1 | 2 = 2): string {
  if (spaceMb >= 1024) {
    return i18nT('tools.core.size.gb', {
      size: (spaceMb / 1024).toFixed(2),
      defaultValue: '{{size}} GB',
    });
  }
  return i18nT('tools.core.size.mb', {
    size: spaceMb.toFixed(decimals),
    defaultValue: '{{size}} MB',
  });
}

/** From `loadMetadataCacheStats`: the card sums the four first-party sources
 *  only — discogs and musicbrainz are deliberately not counted here. */
export function metadataCacheCardCount(bucket: Record<string, number> | null | undefined): number {
  const counts = bucket || {};
  return (
    (counts.spotify || 0) + (counts.itunes || 0) + (counts.deezer || 0) + (counts.beatport || 0)
  );
}

// ── Job card meta + settings ─────────────────────────────────────────────────

/**
 * The `metaParts` line under a job's description, joined with ' · ' by the card.
 *
 * From `loadRepairJobs`. Note the two different "nothing yet" answers: Last is
 * 'Never', but Next is 'Pending' when the job is enabled and '-' when it isn't —
 * a disabled job has no next run to wait for.
 */
export function repairJobMeta(
  job: Pick<RepairJob, 'enabled' | 'next_run' | 'last_run'>,
  now: number = Date.now(),
): string[] {
  const parts: string[] = [];
  const lastAge = job.last_run
    ? formatCacheAge(job.last_run.finished_at, now)
    : i18nT('tools.core.never', { defaultValue: 'Never' });
  parts.push(i18nT('tools.core.meta.last', { age: lastAge, defaultValue: 'Last: {{age}}' }));
  const nextAge = job.next_run
    ? formatCacheAge(job.next_run, now)
    : job.enabled
      ? i18nT('tools.core.meta.pending', { defaultValue: 'Pending' })
      : '-';
  parts.push(i18nT('tools.core.meta.next', { age: nextAge, defaultValue: 'Next: {{age}}' }));
  if (job.last_run) {
    parts.push(
      i18nT('tools.core.meta.scanned', {
        scanned: (job.last_run.items_scanned || 0).toLocaleString(),
        defaultValue: 'Scanned: {{scanned}}',
      }),
    );
    if (job.last_run.auto_fixed) {
      parts.push(
        i18nT('tools.core.meta.fixed', {
          count: job.last_run.auto_fixed,
          defaultValue: 'Fixed: {{count}}',
        }),
      );
    }
    if (job.last_run.duration_seconds) {
      parts.push(
        i18nT('tools.core.meta.duration', {
          seconds: job.last_run.duration_seconds.toFixed(1),
          defaultValue: '{{seconds}}s',
        }),
      );
    }
  }
  return parts;
}

export type RepairSettingInput =
  | { kind: 'section'; title: string }
  | { kind: 'select'; options: string[] }
  | { kind: 'checkbox' }
  | { kind: 'number'; allowNegative: boolean }
  | { kind: 'text' };

/**
 * How one settings row renders. From the `settingsRows` map in `loadRepairJobs`.
 *
 * The negative case is real: a number setting whose current value is below zero
 * gets no `min`, because some thresholds (e.g. a dB offset) are legitimately
 * negative and clamping them at 0 would make them un-editable.
 */
export function repairSettingInput(
  key: string,
  value: unknown,
  options?: unknown[] | null,
): RepairSettingInput {
  if (isRepairSettingSection(key)) return { kind: 'section', title: String(value) };
  if (Array.isArray(options) && options.length) {
    return { kind: 'select', options: options.map((option) => String(option)) };
  }
  if (typeof value === 'boolean') return { kind: 'checkbox' };
  if (typeof value === 'number') return { kind: 'number', allowNegative: value < 0 };
  return { kind: 'text' };
}

/** `saveRepairJobSettings` coerces 'true'/'false' text back to booleans. */
export function coerceRepairSettingValue(raw: string): string | boolean {
  if (raw === 'true') return true;
  if (raw === 'false') return false;
  return raw;
}

// ── History ──────────────────────────────────────────────────────────────────

export type RepairHistoryStatus = 'success' | 'error' | 'running';

/** From `loadRepairHistory`. Anything that is neither completed nor failed —
 *  including a run still in flight — shows as 'running'. */
export function repairHistoryStatusClass(status: string | null | undefined): RepairHistoryStatus {
  if (status === 'completed') return 'success';
  if (status === 'failed') return 'error';
  return 'running';
}

/** The stat pills on a history row; scanned is always shown, the rest only when
 *  non-zero. */
export function repairHistoryStats(
  run: Pick<RepairJobRun, 'items_scanned' | 'findings_created' | 'auto_fixed' | 'errors'>,
): Array<{ kind: string; count: number; label: string }> {
  const stats = [
    {
      kind: '',
      count: run.items_scanned || 0,
      label: i18nT('tools.core.historyStat.scanned', { defaultValue: 'scanned' }),
    },
  ];
  if (run.findings_created) {
    stats.push({
      kind: 'findings',
      count: run.findings_created,
      label: i18nT('tools.core.historyStat.findings', { defaultValue: 'findings' }),
    });
  }
  if (run.auto_fixed) {
    stats.push({
      kind: 'fixed',
      count: run.auto_fixed,
      label: i18nT('tools.core.historyStat.fixed', { defaultValue: 'fixed' }),
    });
  }
  if (run.errors) {
    stats.push({
      kind: 'errors',
      count: run.errors,
      label: i18nT('tools.core.historyStat.errors', { defaultValue: 'errors' }),
    });
  }
  return stats;
}

// ── Finding detail ───────────────────────────────────────────────────────────

/** One `_gridRows` row: label, value, optional value class. */
export type FindingDetailRow = [key: string, value: string, cls?: string];

type Details = Record<string, unknown>;

/** Detail values are scalars in practice; the cast tells the linter so. An
 *  unexpected object still stringifies exactly as the vanilla's `String(v)` did. */
type Scalar = string | number | boolean | bigint | null | undefined;
const str = (v: unknown): string => (v == null ? '' : String(v as Scalar));
const num = (v: unknown): number => (typeof v === 'number' ? v : Number(v) || 0);
const arr = <T>(v: unknown): T[] => (Array.isArray(v) ? (v as T[]) : []);

/**
 * From the `fake_lossless` branch. The bar is only drawn when BOTH the detected
 * cutoff and the expected minimum are present and non-zero; the nyquist fallback
 * chain (`nyquist_khz` → `sample_rate / 2000` → 22.05) is the vanilla's.
 */
export function fakeLosslessSpectrum(
  details: Details | null | undefined,
): { cutoff: number; expectedMin: number; cutoffPct: number; expectedPct: number } | null {
  const d = details || {};
  // #2482: a new finding carries what the check measured: music up to
  // music_to_khz and nothing from silent_from_khz up
  const cutoff = num(d.detected_cutoff_khz) || num(d.music_to_khz);
  const expectedMin = num(d.expected_min_khz) || num(d.silent_from_khz);
  if (!cutoff || !expectedMin) return null;
  const nyquist = num(d.nyquist_khz) || (d.sample_rate ? num(d.sample_rate) / 2000 : 22.05);
  return {
    cutoff,
    expectedMin,
    cutoffPct: Math.min(100, Math.round((cutoff / nyquist) * 100)),
    expectedPct: Math.min(100, Math.round((expectedMin / nyquist) * 100)),
  };
}

/** From the `incomplete_album` branch — the completion bar is skipped entirely
 *  when the expected track count is missing or zero. */
export function incompleteAlbumCompletion(
  details: Details | null | undefined,
): { actual: number; expected: number; percent: number } | null {
  const d = details || {};
  const actual = num(d.actual_tracks);
  const expected = num(d.expected_tracks);
  if (expected <= 0) return null;
  return { actual, expected, percent: Math.round((actual / expected) * 100) };
}

export interface LibraryRetagTrack {
  label: string;
  /** Shown under the label only when it differs from it — i.e. the track had a
   *  title, so the label is NOT already the filename. */
  filename: string | null;
  rows: FindingDetailRow[];
}

export interface LibraryRetagDetail {
  meta: string;
  /** True when nothing would change tag-wise but a cover refresh would happen. */
  coverOnly: boolean;
  tracks: LibraryRetagTrack[];
  overflow: number;
  unmatched: string[];
}

/** third #1062 review G16-2: a native Library Re-tag finding stores its
 *  changed tag rows as `diff` (field, file_value, db_value, manual; sibling
 *  files labelled "Title (song.mp3)"). 3.6.1 showed every change, old to new;
 *  v2 showed only the validation grid, which has no row for source ids,
 *  lyrics or a sibling copy, so the change Apply Tags makes wasn't visible. */
export function nativeRetagChanges(diff: unknown): FindingDetailRow[] {
  return arr<{
    field?: string;
    file_value?: unknown;
    db_value?: unknown;
    changed?: boolean;
    manual?: boolean;
  }>(diff)
    .filter((row) => row && row.changed !== false && row.field)
    .slice(0, LIBRARY_RETAG_TRACK_CAP)
    .map((row) => {
      const before = row.file_value === '' || row.file_value == null ? '∅' : str(row.file_value);
      const after = row.db_value === '' || row.db_value == null ? '∅' : str(row.db_value);
      const change = i18nT('tools.core.retag.change', {
        before,
        after,
        defaultValue: '{{before}}   →   {{after}}',
      });
      const manual = row.manual
        ? i18nT('tools.core.retag.setByHand', { defaultValue: '   (set by hand)' })
        : '';
      return [str(row.field), `${change}${manual}`, 'highlight'];
    });
}

/** Cap from the vanilla — huge albums would otherwise render thousands of rows. */
export const LIBRARY_RETAG_TRACK_CAP = 40;

/** From the `library_retag` branch. An empty `old` renders as ∅ so a blank tag
 *  being filled in is visible rather than looking like a no-op. */
export function libraryRetagDetail(details: Details | null | undefined): LibraryRetagDetail {
  const d = details || {};
  const meta: string[] = [];
  if (d.source) {
    meta.push(
      i18nT('tools.core.retag.source', { value: str(d.source), defaultValue: 'Source: {{value}}' }),
    );
  }
  if (d.mode) {
    meta.push(
      i18nT('tools.core.retag.mode', { value: str(d.mode), defaultValue: 'Mode: {{value}}' }),
    );
  }
  if (d.cover_action) {
    meta.push(
      i18nT('tools.core.retag.cover', {
        value: str(d.cover_action),
        defaultValue: 'Cover: {{value}}',
      }),
    );
  }

  const all = arr<{ file_path?: string; title?: string; changes?: Record<string, unknown> }>(
    d.tracks,
  );
  const changed = all.filter((t) => t.changes && Object.keys(t.changes).length > 0);

  const tracks = changed.slice(0, LIBRARY_RETAG_TRACK_CAP).map((t) => {
    const filename = (t.file_path || '').split(/[\\/]/).pop() || '';
    const label =
      t.title || filename || i18nT('tools.core.retag.unknownTrack', { defaultValue: 'Unknown' });
    const rows: FindingDetailRow[] = Object.entries(t.changes || {}).map(([field, change]) => {
      const c = (change || {}) as { old?: unknown; new?: unknown };
      const before = c.old === '' || c.old == null ? '∅' : str(c.old);
      return [
        field.replace(/_/g, ' '),
        i18nT('tools.core.retag.change', {
          before,
          after: str(c.new),
          defaultValue: '{{before}}   →   {{after}}',
        }),
        'highlight',
      ];
    });
    return { label, filename: filename && filename !== label ? filename : null, rows };
  });

  return {
    meta: meta.join('  ·  '),
    coverOnly: changed.length === 0 && Boolean(d.cover_action),
    tracks,
    overflow: Math.max(0, changed.length - LIBRARY_RETAG_TRACK_CAP),
    unmatched: arr<string>(d.unmatched),
  };
}

export interface CommaSplitChip {
  name: string;
  /** The trailing verification mark, '' when the part is neither in the library
   *  nor verified against a source. */
  mark: string;
  inLibrary: boolean;
  libraryArtistId: string | null;
}

/** From the `comma_artist_split` branch. When the backend sent no per-part
 *  resolution we fall back to the bare split names, all unverified. */
export function commaSplitChips(details: Details | null | undefined): CommaSplitChip[] {
  interface ResolvedPart {
    name?: string;
    in_library?: boolean;
    verified_via?: string;
    library_artist_id?: string | number | null;
  }
  const d = details || {};
  const resolution = arr<ResolvedPart>(d.parts_resolution);
  const source: ResolvedPart[] = resolution.length
    ? resolution
    : arr<string>(d.split_artists).map((name) => ({ name }));

  return source.map((p) => {
    const inLibrary = Boolean(p.in_library);
    const id = p.library_artist_id;
    return {
      name: str(p.name),
      mark: inLibrary
        ? i18nT('tools.core.commaSplit.inLibrary', { defaultValue: ' ✓ in your library' })
        : p.verified_via
          ? i18nT('tools.core.commaSplit.verifiedVia', {
              via: p.verified_via,
              defaultValue: ' ✓ {{via}}',
            })
          : '',
      inLibrary,
      libraryArtistId: id != null && id !== '' ? String(id) : null,
    };
  });
}

/** Cap on the comma-split track list, same value and intent as the retag cap. */
export const COMMA_SPLIT_TRACK_CAP = 40;

/**
 * The `default:` arm — dump every scalar detail key as a row. Nested objects are
 * skipped (they have no sensible one-line form) and so are the `*_thumb_url`
 * keys, which are already rendered as images by the media strip.
 */
export function genericDetailRows(details: Details | null | undefined): FindingDetailRow[] {
  return (
    Object.entries(details || {})
      // ids, fingerprints and bookkeeping flags are ours, not the reader's
      .filter(
        ([k, v]) =>
          typeof v !== 'object' &&
          v !== '' &&
          !k.startsWith('_') &&
          !/(_thumb_url|_url|_id|_ids|_fingerprint|_native|_scope|_hash)$/.test(k) &&
          k !== 'schema',
      )
      .map(([k, v]) => [k.replace(/_/g, ' ').replace(/\b\w/g, (l) => l.toUpperCase()), String(v)])
  );
}

// ── Bulk fix ─────────────────────────────────────────────────────────────────

export interface FindingsBulkBarState {
  showBar: boolean;
  countLabel: string;
  showFixAll: boolean;
  fixAllLabel: string;
  selectAllChecked: boolean;
  selectAllIndeterminate: boolean;
}

/**
 * From `_updateFindingsBulkBar`. "Fix All" only appears once the whole page is
 * selected AND there are more matching findings than that page holds — it is the
 * escape hatch from per-page selection to the filter-wide background run.
 */
export function findingsBulkBarState(
  selectedCount: number,
  cardsOnPage: number,
  total: number,
): FindingsBulkBarState {
  const allPageSelected = selectedCount > 0 && selectedCount >= cardsOnPage;
  return {
    showBar: selectedCount > 0,
    countLabel:
      selectedCount > 0
        ? i18nT('tools.core.bulk.selected', {
            count: selectedCount,
            defaultValue: '{{count}} selected',
          })
        : '',
    showFixAll: total > 0 && allPageSelected && total > selectedCount,
    fixAllLabel: i18nT('tools.core.bulk.fixAll', {
      count: total,
      defaultValue: 'Fix All {{count}}',
    }),
    selectAllChecked: cardsOnPage > 0 && selectedCount >= cardsOnPage,
    selectAllIndeterminate: selectedCount > 0 && selectedCount < cardsOnPage,
  };
}

/**
 * From the tail of `_watchBulkFixRun`. A stopped run keeps the same sentence with
 * its first letter lowercased and a prefix in front — hence the charAt dance.
 * Severity is keyed on `fixed`, so a run that fixed nothing reports as an error
 * even when nothing actually failed.
 */
export function bulkFixRunMessage(
  status: Pick<
    BulkFixStatus,
    | 'fixed'
    | 'failed'
    | 'skipped'
    | 'partial'
    | 'total'
    | 'stopped'
    | 'error'
    | 'note'
    | 'errors'
    | 'needs_you'
    | 'finding_type'
  >,
): { message: string; type: 'success' | 'error' } {
  const fixed = status.fixed || 0;
  const failed = status.failed || 0;
  const skipped = status.skipped || 0;
  const partial = status.partial || 0;
  // #2179: a Keep Best all says what it kept and who it left for you, never
  // a bare "skipped" that reads like it did the work
  const held = heldCount(status.needs_you);
  const verb =
    status.finding_type === 'native_duplicate_tracks'
      ? i18nT('tools.core.bulk.verbKeptBest', { defaultValue: 'Kept best on' })
      : i18nT('tools.core.bulk.verbFixed', { defaultValue: 'Fixed' });
  const otherSkipped = Math.max(skipped - held, 0);
  const failedText = failed
    ? i18nT('tools.core.bulk.failedClause', { count: failed, defaultValue: ', {{count}} failed' })
    : '';
  const skippedText = otherSkipped
    ? i18nT('tools.core.bulk.skippedClause', {
        count: otherSkipped,
        defaultValue: ', {{count}} skipped',
      })
    : '';
  const partialText = partialClause(partial);
  const needsYouText = needsYouClause(status.needs_you, held);
  let message = i18nT('tools.core.bulk.runMessage', {
    verb,
    fixed,
    partial: partialText,
    needsYou: needsYouText,
    failed: failedText,
    skipped: skippedText,
    total: status.total || 0,
    defaultValue: '{{verb}} {{fixed}}{{partial}}{{needsYou}}{{failed}}{{skipped}} of {{total}}',
  });
  if (status.stopped) {
    const rest = `${message.charAt(0).toLowerCase()}${message.slice(1)}`;
    message = i18nT('tools.core.bulk.stopped', {
      message: rest,
      defaultValue: 'Bulk fix stopped — {{message}}',
    });
  }
  // A run-level error (e.g. the LRCLib circuit breaker stopping the
  // run, #1879) explains WHY the run stopped — prefer it over the
  // first per-finding error. A run-level note (the breaker skipping
  // the remaining lyrics findings in a mixed run that otherwise
  // completed) takes the same slot.
  if (status.stopped && status.error) {
    message += `: ${status.error}`;
  } else if (status.note) {
    message += `: ${status.note}`;
  } else {
    const errors = status.errors;
    if (errors && errors.length > 0) message += `: ${errors[0].error}`;
  }
  return {
    message,
    type: fixed > 0 || partial > 0 || (skipped > 0 && failed === 0) ? 'success' : 'error',
  };
}

/** findings a run left for you: the server counts each one under one reason */
function heldCount(needs: Record<string, number> | null | undefined): number {
  return Object.values(needs || {}).reduce((sum, n) => sum + (n || 0), 0);
}

/** a bulk re-tag fills blank tags and leaves the tags that differ on the
 *  finding: said apart, so "fixed" never counts a row that is still open. */
function partialClause(partial: number): string {
  return partial
    ? i18nT('tools.core.bulk.partialClause', {
        count: partial,
        defaultValue:
          ', filled the blank tags in {{count}} more (what differs is left for you to review)',
      })
    : '';
}

/** From the tail of `bulkFixFindings` — the per-id loop's own summary. Note it
 *  omits the "of N" that the background run reports. */
export function bulkFixLoopMessage(
  fixed: number,
  failed: number,
  lastError: string,
  skipped = 0,
  otherArtistSkipped = 0,
  partial = 0,
  keepBest?: { needs: Record<string, number>; only: boolean },
): { message: string; type: 'success' | 'error' } {
  // #2179: the duplicates a Keep Best left for you, by why
  const held = heldCount(keepBest?.needs);
  const verb = keepBest?.only
    ? i18nT('tools.core.bulk.verbKeptBest', { defaultValue: 'Kept best on' })
    : i18nT('tools.core.bulk.verbFixed', { defaultValue: 'Fixed' });
  const otherSkipped = Math.max(skipped - held, 0);
  const failedText = failed
    ? i18nT('tools.core.bulk.failedClause', { count: failed, defaultValue: ', {{count}} failed' })
    : '';
  const skippedText = otherSkipped
    ? i18nT('tools.core.bulk.skippedClause', {
        count: otherSkipped,
        defaultValue: ', {{count}} skipped',
      })
    : '';
  const partialText = partialClause(partial);
  const needsYouText = needsYouClause(keepBest?.needs, held);
  let message = i18nT('tools.core.bulk.loopMessage', {
    verb,
    fixed,
    partial: partialText,
    needsYou: needsYouText,
    failed: failedText,
    skipped: skippedText,
    defaultValue: '{{verb}} {{fixed}}{{partial}}{{needsYou}}{{failed}}{{skipped}}',
  });
  if (failed && lastError) message += `: ${lastError}`;
  // A failed gated finding's own error already carries this sentence.
  if (otherArtistSkipped && !lastError.includes('other artists were not added')) {
    const otherArtistsText = i18nT('tools.core.bulk.otherArtists', {
      count: otherArtistSkipped,
      defaultValue:
        '{{count}} track(s) by other artists were not added to the wishlist. To add them, fix the album on its own (reopen its finding first if it resolved)',
    });
    message += `: ${otherArtistsText}`;
  }
  // Same rule as bulkFixRunMessage: skipped-by-design softens the type
  // only when nothing actually failed.
  return {
    message,
    type: fixed > 0 || partial > 0 || (skipped > 0 && failed === 0) ? 'success' : 'error',
  };
}

/**
 * `/tools?job=<id>` from a vanilla link (the download origins modal points at
 * the expired download cleaner). only a job that actually exists counts, a
 * stale or typoed id just lands on the page like before.
 */
export function linkedJobId(search: string, jobIds: readonly string[]): string | null {
  const wanted = new URLSearchParams(search).get('job');
  return wanted && jobIds.includes(wanted) ? wanted : null;
}
