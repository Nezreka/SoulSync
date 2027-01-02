/**
 * The findings inbox, as arithmetic.
 *
 * Everything here is pure so the hard parts — what the health number means,
 * which group the user should look at first, how wide each bar segment is —
 * can be pinned by tests instead of eyeballed in a browser.
 *
 * The problem this solves: the flat list made a user page 30-at-a-time
 * through thousands of rows with no way to see that 90% of them were one
 * safe, one-click type. Grouping turns "3,000 findings" into four decisions.
 */

import { t as i18nT } from '@/i18n';

import type { RepairJob, RepairJobRun } from './-tools.types';

// ── Shapes served by the backend ─────────────────────────────────────────────

/** One row of `GET /api/repair/findings/groups`. */
export interface FindingGroup {
  finding_type: string;
  pending: number;
  resolved: number;
  dismissed: number;
  /** Its own status, not a flavour of resolved: what the worker fixed by
   *  itself, with nobody asked. */
  auto_fixed?: number;
  total: number;
  /** Worst severity among the PENDING rows — a cleared error must not keep a
   *  group flagged red forever. */
  severity_max: string;
  last_seen?: string | null;
  job_ids?: string[];
  /** a few covers off this type's newest open findings, for the inbox row */
  art?: string[];
  /** Pending rows in this group that would overwrite a value someone set by
   *  hand. Counted server-side: "apply all" and "apply all except my own
   *  edits" are two different requests, and the choice has to be made before
   *  the click — not after walking every finding's diff. */
  manual_conflicts?: number;
  /** open findings a bulk run leaves for a person: duplicates Keep Best can't
   *  settle (#2179), and what Fix all safe skips: a tag that's only different,
   *  a guess (#3085) */
  needs_you?: number;
  /** rows per status per severity, e.g. {pending: {warning: 3, error: 1}}.
   *  what the severity filter reads: severity_max is the worst pending row
   *  only, so it hid resolved errors and pending warnings (review 5 R5-L-3) */
  severities?: Record<string, Record<string, number>>;
}

/** One row of `GET /api/repair/finding-types`. The backend owns this: the
 *  client used to keep its own list of 20 while the worker had 29 handlers,
 *  so nine working fixes had no button and two dead ends had one. */
export interface FindingTypeInfo {
  type: string;
  label: string;
  /** Null when nothing can fix this type — review only, never a button. */
  verb: string | null;
  fixable: boolean;
  destructive: boolean;
  job_ids?: string[];
  /** What the bulk-fix confirmation says, when the generic warning is wrong. */
  confirm?: string;
  /** Approving starts downloads (a grab, Wishlist rows, an upgrade search). */
  acquires?: boolean;
  /** #2789: approving moves, renames or rewrites files (music). */
  moves_files?: boolean;
  /** #2789: approving writes tags, art or lyrics into the files (music). */
  writes_tags?: boolean;
  /** #2789: made for a person to decide; never fixes itself (music). */
  needs_decision?: boolean;
  /** #2789: one word for all of the above (music). */
  nature?: FixNature | null;
  /** #2789: the server's verdict, by the same rule as `isSafeType`. */
  safe?: boolean;
  /** #2789: fixes itself: what Fix all safe and the automation run. */
  auto_fix?: boolean;
  /** #2789: what `auto_fix` is when nobody switched it. */
  auto_fix_default?: boolean;
  /** #2789: the page may offer the Fix automatically switch. */
  auto_fix_switch?: boolean;
  /** which way the fix goes, for the two tag types that go opposite ways */
  direction?: string;
  /** the type that goes the other way: switching this one on to fix
   *  itself switches that one off */
  auto_fix_opposite?: string;
  /** Served one-liner (video). Music's live in FINDING_TYPE_BLURBS below. */
  blurb?: string;
}

/** What approving a finding does (core/repair_fix_kinds.py). */
export type FixNature = 'data' | 'tags' | 'files' | 'acquires' | 'decision' | 'destructive';

/** Safe = approving only writes data or tags: nothing on disk moves or goes,
 *  nothing is downloaded and nobody's decision is guessed. The server sends
 *  its verdict (`safe`); without one this is the same rule over the same
 *  flags (core/repair_fix_kinds.is_safe_flags), and fix-kinds-parity.json
 *  holds the two in step. */
export function isSafeType(info: FindingTypeInfo | undefined): boolean {
  if (!info?.fixable) return false;
  if (typeof info.safe === 'boolean') return info.safe;
  return !info.destructive && !info.acquires && !info.moves_files && !info.needs_decision;
}

/** #2789: fixes itself, so Fix all safe and the automation take it. The
 *  person's switch when the server sends one, else safe. */
export function isAutoFixType(info: FindingTypeInfo | undefined): boolean {
  if (!info?.fixable) return false;
  return typeof info.auto_fix === 'boolean' ? info.auto_fix : isSafeType(info);
}

/** what a type's fix does, for the Fix automatically switch */
export function fixNatureNote(info: FindingTypeInfo | undefined): string {
  if (info?.acquires) {
    return i18nT('tools.groups.nature.acquires', { defaultValue: 'Fixing it starts downloads.' });
  }
  if (info?.moves_files) {
    return i18nT('tools.groups.nature.movesFiles', {
      defaultValue: 'Fixing it moves or rewrites files.',
    });
  }
  if (info?.writes_tags) {
    return i18nT('tools.groups.nature.writesTags', {
      defaultValue: "Fixing it writes into the files' tags.",
    });
  }
  if (info?.needs_decision) {
    return i18nT('tools.groups.nature.needsDecision', {
      defaultValue: 'This one is your call, so it always waits for you.',
    });
  }
  if (info?.destructive) {
    return i18nT('tools.groups.nature.destructive', {
      defaultValue: 'Fixing it removes files, so it always waits for you.',
    });
  }
  return i18nT('tools.groups.nature.data', {
    defaultValue: "Fixing it only changes SoulSync's own data.",
  });
}

// ── One line explaining every finding type ───────────────────────────────────

/**
 * What the type MEANS, in the user's terms, for the group row.
 *
 * The labels answer "what is this called"; these answer "why do I care". Kept
 * to one short line each — a group row is scanned, not read. Every slug in
 * the worker's FINDING_TYPE_META has an entry (a pytest guards the drift, and
 * `findingTypeBlurb` degrades to '' rather than printing a slug at the user).
 */
export const FINDING_TYPE_BLURBS: Record<string, string> = {
  get dead_file() {
    return i18nT('tools.groups.blurbs.deadFile', {
      defaultValue: 'Library rows whose audio file is missing from disk.',
    });
  },
  get library_unreachable() {
    return i18nT('tools.groups.blurbs.libraryUnreachable', {
      defaultValue: 'Most of the library could not be reached at once.',
    });
  },
  get orphan_file() {
    return i18nT('tools.groups.blurbs.orphanFile', {
      defaultValue: 'Audio files on disk with no matching row in the library.',
    });
  },
  get track_number_mismatch() {
    return i18nT('tools.groups.blurbs.trackNumberMismatch', {
      defaultValue: "Track numbers disagree with the release's order.",
    });
  },
  get missing_cover_art() {
    return i18nT('tools.groups.blurbs.missingCoverArt', {
      defaultValue: 'Albums or artists with no artwork stored.',
    });
  },
  get missing_artist_art() {
    return i18nT('tools.groups.blurbs.missingArtistArt', {
      defaultValue: 'Artists with no photo, and one found to use.',
    });
  },
  get missing_lyrics() {
    return i18nT('tools.groups.blurbs.missingLyrics', {
      defaultValue: 'Tracks with no lyrics saved.',
    });
  },
  get missing_replaygain() {
    return i18nT('tools.groups.blurbs.missingReplaygain', {
      defaultValue: 'No loudness tags, so playback volume jumps between tracks.',
    });
  },
  get replaygain_retag() {
    return i18nT('tools.groups.blurbs.replaygainRetag', {
      defaultValue: 'Loudness tags written before your current target level.',
    });
  },
  get zero_length_mp4() {
    return i18nT('tools.groups.blurbs.zeroLengthMp4', {
      defaultValue: "AAC that shows 0:00 and won't seek. Fixing keeps audio and tags.",
    });
  },
  get untagged_download() {
    return i18nT('tools.groups.blurbs.untaggedDownload', {
      defaultValue: 'Downloads with no title, artist or album tag.',
    });
  },
  get empty_folder() {
    return i18nT('tools.groups.blurbs.emptyFolder', {
      defaultValue: 'Folders left behind with no audio inside.',
    });
  },
  get expired_download() {
    return i18nT('tools.groups.blurbs.expiredDownload', {
      defaultValue: 'Finished downloads older than your retention window.',
    });
  },
  get metadata_gap() {
    return i18nT('tools.groups.blurbs.metadataGap', {
      defaultValue: 'Missing ISRC or MusicBrainz IDs. Fills the library, not your files.',
    });
  },
  get bpm_backfill() {
    return i18nT('tools.groups.blurbs.bpmBackfill', {
      defaultValue: 'Tracks missing BPM that Deezer or local analysis can fill in.',
    });
  },
  get duplicate_tracks() {
    return i18nT('tools.groups.blurbs.duplicateTracks', {
      defaultValue: 'The same track stored more than once.',
    });
  },
  get native_duplicate_releases() {
    return i18nT('tools.groups.blurbs.nativeDuplicateReleases', {
      defaultValue: 'Choose the surviving release. Provider editions and files stay.',
    });
  },
  get native_duplicate_tracks() {
    return i18nT('tools.groups.blurbs.nativeDuplicateTracks', {
      defaultValue: 'Review copies. Keep Best preserves protected files.',
    });
  },
  get single_album_redundant() {
    return i18nT('tools.groups.blurbs.singleAlbumRedundant', {
      defaultValue: 'Singles you also own inside the full album.',
    });
  },
  get mbid_mismatch() {
    return i18nT('tools.groups.blurbs.mbidMismatch', {
      defaultValue: 'MusicBrainz recording IDs in the library that point to another song.',
    });
  },
  get album_mbid_mismatch() {
    return i18nT('tools.groups.blurbs.albumMbidMismatch', {
      defaultValue: "Files carrying another MusicBrainz album ID than the library's.",
    });
  },
  get album_tag_inconsistency() {
    return i18nT('tools.groups.blurbs.albumTagInconsistency', {
      defaultValue: 'Tracks in one album carrying conflicting album tags.',
    });
  },
  get file_tags_differ() {
    return i18nT('tools.groups.blurbs.fileTagsDiffer', {
      defaultValue: "Takes your files' tags into SoulSync, album by album.",
    });
  },
  get album_genre_differs() {
    return i18nT('tools.groups.blurbs.albumGenreDiffers', {
      defaultValue: 'Albums with one genre in the Library and another in their files.',
    });
  },
  get artist_merge_made() {
    return i18nT('tools.groups.blurbs.artistMergeMade', {
      defaultValue: 'Artist merges SoulSync made by itself. Approve to undo one.',
    });
  },
  get artist_merge_doubt() {
    return i18nT('tools.groups.blurbs.artistMergeDoubt', {
      defaultValue: 'Two artists that look like one, left for you to decide.',
    });
  },
  get artist_merged_by_mistake() {
    return i18nT('tools.groups.blurbs.artistMergedByMistake', {
      defaultValue: 'One artist whose albums are filed under two names.',
    });
  },
  get provider_id_mismatch() {
    return i18nT('tools.groups.blurbs.providerIdMismatch', {
      defaultValue: "Artists holding a provider id that belongs to someone else's name.",
    });
  },
  get wrong_recording() {
    return i18nT('tools.groups.blurbs.wrongRecording', {
      defaultValue: "Songs matched to another recording, with that one's title or length.",
    });
  },
  get changed_release_facts() {
    return i18nT('tools.groups.blurbs.changedReleaseFacts', {
      defaultValue: "Albums that were given another release's title or date.",
    });
  },
  get mass_metadata_change() {
    return i18nT('tools.groups.blurbs.massMetadataChange', {
      defaultValue: 'One run that replaced a great many titles, lengths and dates.',
    });
  },
  get compilation_track_origin() {
    return i18nT('tools.groups.blurbs.compilationTrackOrigin', {
      defaultValue: 'Greatest hits songs that can go back to their original albums.',
    });
  },
  get incomplete_album() {
    return i18nT('tools.groups.blurbs.incompleteAlbum', {
      defaultValue: 'Albums missing tracks you do not own yet.',
    });
  },
  get path_mismatch() {
    return i18nT('tools.groups.blurbs.pathMismatch', {
      defaultValue: 'Files stored outside your file-organization template.',
    });
  },
  get missing_lossy_copy() {
    return i18nT('tools.groups.blurbs.missingLossyCopy', {
      defaultValue: 'Lossless tracks with no lossy copy for portable use.',
    });
  },
  get unwanted_content() {
    return i18nT('tools.groups.blurbs.unwantedContent', {
      defaultValue: 'Live takes, interviews or spoken word you filter out.',
    });
  },
  get unknown_artist() {
    return i18nT('tools.groups.blurbs.unknownArtist', {
      defaultValue: "Filed under an unknown or blank artist, or an album folder's name.",
    });
  },
  get acoustid_mismatch() {
    return i18nT('tools.groups.blurbs.acoustidMismatch', {
      defaultValue: 'The audio fingerprint says this is a different track.',
    });
  },
  get quality_upgrade() {
    return i18nT('tools.groups.blurbs.qualityUpgrade', {
      defaultValue: 'Files below the bitrate or format your profile asks for.',
    });
  },
  get quality_upgrade_review() {
    return i18nT('tools.groups.blurbs.qualityUpgradeReview', {
      defaultValue: 'Below the quality target. Applying wishlists and queues the track.',
    });
  },
  get quality_format_not_targeted() {
    return i18nT('tools.groups.blurbs.qualityFormatNotTargeted', {
      defaultValue: 'Formats outside your profile. Review the profile before replacing.',
    });
  },
  get quality_unknown() {
    return i18nT('tools.groups.blurbs.qualityUnknown', {
      defaultValue: 'Audio quality could not be measured. Inspect before replacing.',
    });
  },
  get missing_discography_track() {
    return i18nT('tools.groups.blurbs.missingDiscographyTrack', {
      defaultValue: 'Releases by your artists that are not in the library.',
    });
  },
  get library_retag() {
    return i18nT('tools.groups.blurbs.libraryRetag', {
      defaultValue: "Writes SoulSync's info into your files' tags.",
    });
  },
  get short_preview_track() {
    return i18nT('tools.groups.blurbs.shortPreviewTrack', {
      defaultValue: '30-second preview clips saved in place of full tracks.',
    });
  },
  get corrupt_audio() {
    return i18nT('tools.groups.blurbs.corruptAudio', {
      defaultValue: 'Files that fail to decode — damaged or truncated audio.',
    });
  },
  get canonical_version() {
    return i18nT('tools.groups.blurbs.canonicalVersion', {
      defaultValue: 'Albums with several versions and no pinned favourite.',
    });
  },
  get misfiled_song_repair() {
    return i18nT('tools.groups.blurbs.misfiledSongRepair', {
      defaultValue: 'Songs whose file tags say they belong on another album you own.',
    });
  },
  get genre_cleanup() {
    return i18nT('tools.groups.blurbs.genreCleanup', {
      defaultValue: 'Genre tags that are junk, duplicated or wrongly cased.',
    });
  },
  get comma_artist_split() {
    return i18nT('tools.groups.blurbs.commaArtistSplit', {
      defaultValue: 'One artist row holding several comma-separated names.',
    });
  },
  get suspect_album_tag() {
    return i18nT('tools.groups.blurbs.suspectAlbumTag', {
      defaultValue: 'Tracks probably filed under the wrong album due to bad tags.',
    });
  },
  get fake_lossless() {
    return i18nT('tools.groups.blurbs.fakeLossless', {
      defaultValue: 'FLAC upscaled from a lossy source; applying re-downloads it.',
    });
  },
  get album_needs_enrichment() {
    return i18nT('tools.groups.blurbs.albumNeedsEnrichment', {
      defaultValue: 'Albums still waiting on a metadata enrichment pass.',
    });
  },
  get album_release_year_mismatch() {
    return i18nT('tools.groups.blurbs.albumReleaseYearMismatch', {
      defaultValue: 'Album release years that disagree with the original release.',
    });
  },
};

export function findingTypeBlurb(findingType: string, info?: FindingTypeInfo): string {
  return info?.blurb || FINDING_TYPE_BLURBS[findingType] || '';
}

// ── Severity ─────────────────────────────────────────────────────────────────

/** Sort order. Anything unrecognised sorts as `info` — the quietest bucket,
 *  so an unknown severity can never jump the queue ahead of real errors. */
export const SEVERITY_RANK: Record<string, number> = { error: 0, critical: 0, warning: 1, info: 2 };

export function severityRank(severity: string | null | undefined): number {
  return SEVERITY_RANK[severity || 'info'] ?? 2;
}

/**
 * How much one pending finding of each severity costs the health score.
 *
 * An error is a broken file; 40 missing lyrics are not a quarter of that. The
 * spread is deliberately wide so the number tracks what is actually wrong
 * rather than what is merely numerous.
 */
export const SEVERITY_WEIGHTS: Record<string, number> = {
  error: 1,
  // the video side's word for error
  critical: 1,
  warning: 0.25,
  info: 0.02,
};

export function severityWeight(severity: string | null | undefined): number {
  return SEVERITY_WEIGHTS[severity || 'info'] ?? SEVERITY_WEIGHTS.info;
}

/** Weighted pending cost of one group. Uses `severity_max`, so a group whose
 *  pending rows are mixed is costed at its worst — which is the answer that
 *  errs toward telling the user something is wrong. */
export function groupWeight(group: FindingGroup): number {
  return severityWeight(group.severity_max) * Math.max(0, group.pending || 0);
}

// ── The health score ─────────────────────────────────────────────────────────

export type HealthBand = 'healthy' | 'attention' | 'unhealthy';

export interface LibraryHealth {
  score: number;
  band: HealthBand;
  /** The weighted pending cost before normalisation — what the bar segments
   *  are proportional to. */
  weighted: number;
  pending: number;
}

/**
 * `100 - weighted pending per 1,000 tracks`, clamped to 0.
 *
 * Normalising by library size is what makes the number comparable: 200 orphan
 * files in a 2,000-track library is a mess, and in a 200,000-track library it
 * is a Tuesday. A library whose track count is unknown (stats not loaded yet)
 * is scored as if it held 1,000 tracks — pessimistic, and it resolves upward
 * the moment the real count arrives rather than flashing a fake 100.
 */
export function libraryHealth(
  groups: readonly FindingGroup[],
  trackCount: number | null | undefined,
): LibraryHealth {
  let weighted = 0;
  let pending = 0;
  for (const group of groups) {
    weighted += groupWeight(group);
    pending += Math.max(0, group.pending || 0);
  }
  const per1k = Math.max(1, (trackCount || 0) / 1000);
  const score = Math.max(0, Math.round(100 - Math.min(100, weighted / per1k)));
  return { score, band: healthBand(score), weighted, pending };
}

export function healthBand(score: number): HealthBand {
  if (score >= 90) return 'healthy';
  if (score >= 70) return 'attention';
  return 'unhealthy';
}

export function healthBandLabel(band: HealthBand): string {
  if (band === 'healthy') {
    return i18nT('tools.groups.healthBand.healthy', { defaultValue: 'healthy' });
  }
  if (band === 'attention') {
    return i18nT('tools.groups.healthBand.attention', { defaultValue: 'needs attention' });
  }
  return i18nT('tools.groups.healthBand.unhealthy', { defaultValue: 'unhealthy' });
}

// ── The contribution bar ─────────────────────────────────────────────────────

export interface ContributionSegment {
  findingType: string;
  label: string;
  pending: number;
  severity: string;
  /** Percent of the bar. Weighted, not raw counts — otherwise 4,000 missing
   *  lyrics would bury three corrupt files under a single-pixel sliver. */
  percent: number;
}

/**
 * One segment per type with pending rows, widest contribution first.
 *
 * `labels` comes from the served catalog so the bar and the group rows can
 * never disagree about what a type is called.
 */
export function contributionSegments(
  groups: readonly FindingGroup[],
  labelOf: (findingType: string) => string,
): ContributionSegment[] {
  const withPending = groups.filter((group) => (group.pending || 0) > 0);
  const total = withPending.reduce((sum, group) => sum + groupWeight(group), 0);
  if (total <= 0) return [];
  return withPending
    .map((group) => ({
      findingType: group.finding_type,
      label: labelOf(group.finding_type),
      pending: group.pending,
      severity: group.severity_max || 'info',
      percent: (groupWeight(group) / total) * 100,
    }))
    .sort((a, b) => b.percent - a.percent || a.findingType.localeCompare(b.findingType));
}

// ── Inbox ordering ───────────────────────────────────────────────────────────

/**
 * Worst first — but destructive types go LAST within their severity band.
 *
 * The order is a recommendation about what to click, and the safe one-click
 * groups are the ones that should be clicked first. Putting "Delete 37 files"
 * above "Apply art to 412 albums" invites the expensive decision while the
 * user is still warming up.
 */
export function sortInboxGroups(
  groups: readonly FindingGroup[],
  isDestructive: (findingType: string) => boolean,
): FindingGroup[] {
  return [...groups].sort((a, b) => {
    const bySeverity = severityRank(a.severity_max) - severityRank(b.severity_max);
    if (bySeverity !== 0) return bySeverity;
    const byRisk = Number(isDestructive(a.finding_type)) - Number(isDestructive(b.finding_type));
    if (byRisk !== 0) return byRisk;
    const byCount = (b.pending || 0) - (a.pending || 0);
    if (byCount !== 0) return byCount;
    return a.finding_type.localeCompare(b.finding_type);
  });
}

/** Which count a group row shows, following the status segmented control. */
export function groupCountForStatus(group: FindingGroup, status: string, severity = ''): number {
  if (severity) {
    const by = group.severities;
    // an older payload has no breakdown: fall back to the worst pending row
    if (!by) {
      return (group.severity_max || 'info') === severity ? groupCountForStatus(group, status) : 0;
    }
    const statuses = status ? [status] : Object.keys(by);
    return statuses.reduce((n, s) => n + (by[s]?.[severity] || 0), 0);
  }
  if (status === 'resolved') return group.resolved || 0;
  if (status === 'dismissed') return group.dismissed || 0;
  if (status === 'pending') return group.pending || 0;
  if (status === 'auto_fixed') return group.auto_fixed || 0;
  return group.total || 0;
}

export interface InboxFilters {
  /** Job chip / dropdown. Matched against the group's own job_ids. */
  jobId?: string;
  severity?: string;
  status?: string;
}

/**
 * The groups the inbox actually renders.
 *
 * Filtering is client-side on purpose: the groups payload is one row per type
 * (tens of rows, not thousands), so re-querying the server for a dropdown
 * change would buy nothing and cost a round trip per keystroke.
 *
 * A group with nothing in the selected status is dropped — that is what makes
 * "Dismissed" show the dismissed groups and only those.
 */
export function visibleGroups(
  groups: readonly FindingGroup[],
  filters: InboxFilters,
): FindingGroup[] {
  return groups.filter((group) => {
    if (filters.jobId && !(group.job_ids || []).includes(filters.jobId)) return false;
    // the group has rows of this severity in this status (review 5 R5-L-3)
    return groupCountForStatus(group, filters.status || '', filters.severity || '') > 0;
  });
}

/** open findings of this type a run would take: the ones for a person stay */
export function takenByRun(group: FindingGroup): number {
  return Math.max(0, (group.pending || 0) - (group.needs_you || 0));
}

/**
 * How many pending findings "Fix all safe" would actually touch.
 *
 * The types that fix themselves (#2789: safe ones unless switched off, plus
 * any download or file type switched on), the set the server's `safe_only`
 * runs. A type with no handler would be counted and then silently skipped
 * by the run, which is how a button comes to report "Fixed 0 of 1,204".
 */
export function safeFixablePending(
  groups: readonly FindingGroup[],
  infoOf: (findingType: string) => FindingTypeInfo | undefined,
): number {
  let total = 0;
  for (const group of groups) {
    if (isAutoFixType(infoOf(group.finding_type))) total += takenByRun(group);
  }
  return total;
}

/** how many types the fix-all-safe question names before it sums the rest */
const SAFE_PLAN_MAX = 6;

/**
 * What "Fix all safe" is about to do, for the question it asks first.
 *
 * One click can write to tens of thousands of files, so "apply the default
 * fix to 83,619 findings?" is not enough to say yes to. This names each kind
 * of finding, how many, and what its fix is called, biggest first, and says
 * in plain words what a tag fix writes.
 */
export function fixAllSafePlan(
  groups: readonly FindingGroup[],
  infoOf: (findingType: string) => FindingTypeInfo | undefined,
  video = false,
): { total: number; message: string; confirmText: string; chosen: string[] } {
  const own = groups
    .map((group) => ({ group, info: infoOf(group.finding_type), count: takenByRun(group) }))
    .filter(({ info }) => isAutoFixType(info));
  const rows = own.filter(({ count }) => count > 0).sort((a, b) => b.count - a.count);
  const total = rows.reduce((sum, { count }) => sum + count, 0);
  const left = own.reduce((sum, { group, count }) => sum + (group.pending || 0) - count, 0);
  const line = ({ group, info, count }: (typeof rows)[number]) => {
    const label = info?.label || group.finding_type.replace(/_/g, ' ');
    const formatted = count.toLocaleString();
    return info?.verb
      ? i18nT('tools.groups.plan.lineWithVerb', {
          formatted,
          label,
          verb: info.verb,
          defaultValue: '{{formatted}}  {{label}} ({{verb}})',
        })
      : i18nT('tools.groups.plan.line', {
          formatted,
          label,
          defaultValue: '{{formatted}}  {{label}}',
        });
  };
  const shown = rows.slice(0, SAFE_PLAN_MAX);
  const rest = rows.slice(SAFE_PLAN_MAX);
  const lines = shown.map(line);
  if (rest.length) {
    const restTotal = rest.reduce((sum, { count }) => sum + count, 0);
    lines.push(
      i18nT('tools.groups.plan.moreTypes', {
        count: rest.length,
        formatted: restTotal.toLocaleString(),
        defaultValue_one: '{{formatted}}  in {{count}} more type',
        defaultValue_other: '{{formatted}}  in {{count}} more types',
      }),
    );
  }
  const retag = rows.some(({ group }) => group.finding_type === 'library_retag');
  // #2789: the ones a person switched on that are not safe, named outright
  const risky = rows.filter(({ info }) => !isSafeType(info));
  const chosen = risky.map(
    ({ group, info }) => info?.label || group.finding_type.replace(/_/g, ' '),
  );
  const doesParts = [
    risky.some(({ info }) => info?.acquires)
      ? i18nT('tools.groups.plan.doesAcquires', { defaultValue: 'starts downloads' })
      : '',
    risky.some(({ info }) => !info?.acquires)
      ? i18nT('tools.groups.plan.doesFiles', { defaultValue: 'moves or rewrites files' })
      : '',
  ].filter(Boolean);
  const does =
    doesParts.length > 1
      ? i18nT('tools.groups.plan.doesBoth', {
          first: doesParts[0],
          second: doesParts[1],
          defaultValue: '{{first}} and {{second}}',
        })
      : doesParts[0] || '';
  const paragraphs = [
    i18nT('tools.groups.plan.total', {
      count: total,
      formatted: total.toLocaleString(),
      defaultValue_one: 'This applies the default fix to {{formatted}} finding:',
      defaultValue_other: 'This applies the default fix to {{formatted}} findings:',
    }),
    lines.join('\n'),
    left
      ? i18nT('tools.groups.plan.left', {
          count: left,
          formatted: left.toLocaleString(),
          defaultValue_one:
            "{{formatted}} more stays open for you to decide: a tag that isn't blank, only different from your library, or a guess.",
          defaultValue_other:
            "{{formatted}} more stay open for you to decide: a tag that isn't blank, only different from your library, or a guess.",
        })
      : '',
    video
      ? i18nT('tools.groups.plan.video', {
          defaultValue:
            "These only change SoulSync's own data. Nothing on disk is touched and nothing is downloaded.",
        })
      : chosen.length
        ? i18nT('tools.groups.plan.chosen', {
            count: chosen.length,
            chosen: chosen.join(', '),
            does,
            defaultValue_one:
              'You set {{chosen}} to fix automatically, so this also {{does}} for it. Nothing is deleted, and nothing that is your call is decided for you.',
            defaultValue_other:
              'You set {{chosen}} to fix automatically, so this also {{does}} for them. Nothing is deleted, and nothing that is your call is decided for you.',
          })
        : i18nT('tools.groups.plan.safe', {
            defaultValue:
              'These only write tags and library data. No file is moved or deleted, nothing is downloaded, and any finding that would do that is left alone.',
          }),
    retag
      ? i18nT('tools.groups.plan.retag', {
          defaultValue:
            "Library Re-tag writes into each file's tags: only the fields that finding names (genre and year included), and a cover where the file has none.",
        })
      : '',
    i18nT('tools.groups.plan.footer', {
      defaultValue: 'It runs in the background and you can stop it at any time.',
    }),
  ];
  return {
    total,
    message: paragraphs.filter(Boolean).join('\n\n'),
    confirmText: i18nT('tools.groups.plan.confirm', {
      formatted: total.toLocaleString(),
      defaultValue: 'Fix {{formatted}}',
    }),
    chosen,
  };
}

// ── History sparkline ────────────────────────────────────────────────────────

/**
 * Findings-per-run for the hero's trend line, oldest → newest.
 *
 * `/api/repair/history` returns newest first, so this reverses. Runs that
 * created nothing still count as points — a flat line at zero is the shape of
 * a library that has stopped generating work, and hiding those points would
 * draw a trend out of the few bad days.
 */
export function findingsTrend(runs: readonly RepairJobRun[], limit = 20): number[] {
  return runs
    .slice(0, limit)
    .map((run) => Math.max(0, run.findings_created || 0))
    .reverse();
}

/**
 * Trend points as an SVG polyline over a `width` × `height` box.
 *
 * A single point (or a flat series) draws a horizontal line at mid-height
 * rather than dividing by a zero range.
 */
export function sparklinePoints(values: readonly number[], width = 120, height = 28): string {
  if (values.length === 0) return '';
  if (values.length === 1) return `0,${height / 2} ${width},${height / 2}`;
  const max = Math.max(...values);
  const min = Math.min(...values);
  const range = max - min;
  const step = width / (values.length - 1);
  return values
    .map((value, index) => {
      const x = index * step;
      const y = range === 0 ? height / 2 : height - ((value - min) / range) * height;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');
}

// ── The job filter ───────────────────────────────────────────────────────────

export interface JobFilterOption {
  value: string;
  label: string;
}

/**
 * The job filter's options, in the words the list uses.
 *
 * The list names findings ("Album Tag Drift") and the dropdown named the jobs
 * that raise them ("Album Tag Consistency"), in no order, so reading the list
 * and typing a letter in the dropdown never landed (#2113). A job that raises
 * one kind of finding now goes by that finding's name, from the same catalog
 * the list reads; a job raising several keeps its own name. Sorted A to Z,
 * and a job with nothing under `status` ('' is every status) is left out,
 * unless it is the one picked. Before the groups load, every job shows.
 */
export function jobFilterOptions(
  jobs: readonly RepairJob[],
  groups: readonly FindingGroup[],
  types: readonly FindingTypeInfo[],
  status: string,
  selected = '',
): JobFilterOption[] {
  const typeLabel = (type: string) =>
    types.find((info) => info.type === type)?.label || type.replace(/_/g, ' ');
  const counted = groups.length > 0;
  const options: JobFilterOption[] = [];
  for (const job of jobs) {
    const fed = groups.filter((group) => group.job_ids?.includes(job.job_id));
    const count = fed.reduce((sum, group) => sum + groupCountForStatus(group, status), 0);
    if (counted && count === 0 && job.job_id !== selected) continue;
    const labels = [...new Set(fed.map((group) => typeLabel(group.finding_type)))];
    options.push({ value: job.job_id, label: labels.length === 1 ? labels[0] : job.display_name });
  }
  // two jobs raising the same kind of finding: say which job each is
  const seen = new Map<string, number>();
  for (const option of options) seen.set(option.label, (seen.get(option.label) || 0) + 1);
  for (const option of options) {
    if ((seen.get(option.label) || 0) > 1) {
      const job = jobs.find((entry) => entry.job_id === option.value);
      if (job && job.display_name !== option.label) option.label += ` (${job.display_name})`;
    }
  }
  return options.sort((a, b) => a.label.localeCompare(b.label, undefined, { sensitivity: 'base' }));
}
