/**
 * Active-downloads page shapes.
 *
 * Every field is traced to its producer rather than inferred from how the
 * vanilla read it:
 *   - download rows   → core/downloads/status.py, and there are TWO shapes
 *   - batch summaries → build_unified_downloads_response
 *   - album bundle    → _build_album_bundle_status
 *   - quarantine      → core/imports/quarantine.py list_quarantine_entries
 *   - config          → web_server.py get_verification_config
 */

import { t as i18nT } from '@/i18n';

// ── Downloads ─────────────────────────────────────────────────────────────

/**
 * A download row.
 *
 * The server emits this from two different builders and they do NOT carry the
 * same fields — the union is real, not defensive typing:
 *
 *   LIVE task rows  have history_id, retry_info, retry_trigger, progress,
 *                   error, batch_*, playlist_id, track_index, batch_total;
 *                   they have NO created_at and NO file_path.
 *   HISTORY rows    (is_persistent_history: true) have created_at and
 *                   file_path; they have NO history_id, retry_info or
 *                   retry_trigger, and their task_id is `history-<id>`.
 *
 * That split is exactly why verifHistoryId has two branches, and why the
 * unverified detail panel shows "File"/"Downloaded" for some rows and not
 * others. Typing them as one always-present shape would hide that.
 */
export interface AdlDownload {
  task_id: string;
  title: string;
  artist: string;
  album: string;
  artwork: string;
  status: string;
  progress: number;
  error: string | null;
  verification_status: string | null;
  metadata_status?: string | null;
  batch_id: string;
  batch_name: string;
  batch_source: string;
  playlist_id: string;
  track_index: number;
  batch_total: number;
  /**
   * 1-based position within the batch queue - the DISPLAY ordinal.
   * track_index is an identity (original playlist/wishlist position, used
   * for cancel addressing) and must never be shown as a position: #1183
   * had a 2-track album sub-batch printing "Track 4930 of 2".
   */
  batch_position?: number | null;
  timestamp: number;
  priority: number;
  quality: string;
  is_persistent_history: boolean;

  /** Live rows only — the library_history id, set at import. */
  history_id?: string | number | null;
  /**
   * Live rows only — a torrent/usenet release picked from search: what its
   * import did ("imported 9 of 12; 3 not imported: ..."), and whether some
   * of its songs didn't make it.
   */
  release_summary?: string | null;
  /** Live rows only — a torrent/usenet release picked from search. */
  release_pick?: boolean;
  release_partial?: boolean;
  /** Live rows only — retry-engine attempt info. */
  retry_info?: string | number | null;
  retry_trigger?: string | null;
  /** History rows only. */
  created_at?: string;
  file_path?: string;

  /**
   * Where it came from — "YouTube"/"Tidal"/"Soulseek" (#1156). Present on
   * every row now: live rows resolve it from the transfer username, history
   * rows carry library_history.download_source. Empty until a source is
   * picked (pending/searching).
   */
  download_source?: string;
  /** In-flight rows only — what the engine is doing right now (#1156). */
  live_detail?: AdlLiveDetail;

  /**
   * Live rows started by a quality upgrade: the file it replaces, as it is
   * now (core/downloads/upgrade_rows.py). `label` is short, "MP3 320".
   */
  upgrade_of?: AdlUpgradeOf | null;

  /** The artist's photo from the library or watchlist (core/downloads/row_art.py). */
  artist_image?: string;
  /** History rows only: 'download' | 'podcast' (library_history.event_type). */
  event_type?: string;
  /** History rows only: what acoustid said about the file. */
  acoustid_result?: string;
  /** History rows only: what we asked for (the row's own title/artist). */
  expected_title?: string;
  expected_artist?: string;
  /** History rows only: what the source handed over, to show beside the ask. */
  got_title?: string;
  got_artist?: string;

  /**
   * Waiting rows only (status `waiting`, #2414): a track only a source with a
   * download cooldown has, waiting for it (core/downloads/source_waits.py).
   * It has no batch; it cancels by `id`.
   */
  waiting?: AdlWaiting;
}

/** Where a waiting track is in its source's line, and when it should start. */
export interface AdlWaiting {
  id: number;
  source: string;
  source_label: string;
  position: number;
  queue_length: number;
  /** epoch seconds */
  starts_at: number;
  /** "next", "in 23 min", "in 2 h 5 min" */
  starts_in: string;
  since?: number | null;
  pinned?: boolean;
}

/**
 * The live narration for one in-flight task (#1156). Every field is
 * optional by design — the engine attaches what it knows at that moment,
 * and the renderer shows what arrived. Searching rows carry the query
 * ladder; downloading rows carry the chosen peer/file and raw queue state.
 */
export interface AdlLiveDetail {
  source?: string;
  query?: string;
  query_index?: number;
  query_count?: number;
  responses?: number;
  results?: number;
  by_source?: Record<string, number>;
  username?: string;
  filename?: string;
  candidate_index?: number;
  candidate_count?: number;
  picked?: {
    quality?: string;
    bitrate?: number | null;
    size?: number | null;
    confidence?: number;
    queue_length?: number | null;
    free_upload_slots?: number | null;
    upload_speed?: number | null;
  };
  slskd_state?: string;
  queued_seconds?: number;
  tried_sources?: number;
  exhausted_sources?: string[];
  speed?: number;
  size?: number;
  bytes?: number;
  held_reason?: string;
  release_title?: string;
}

/** GET /api/downloads/task/<id>/detail — the terminal-row expansion data. */
export interface AdlTaskDetail {
  task_id: string;
  status: string;
  status_kind: string;
  title: string;
  artist: string;
  album: string;
  source: string;
  reason: string;
  quarantine_entry_id: string;
  file_path: string;
  quality: string;
  acoustid_result: string;
  thumb_url: string;
  expected: { title?: string; artist?: string };
  downloaded: { title?: string; artist?: string; album?: string };
  /** why the search took what it took, or why nothing passed. */
  decision?: AdlDecision | null;
}

/** core/downloads/track_detail.py _decision_payload. */
export interface AdlDecision {
  outcome?: string;
  accepted_total?: number;
  rejected_total?: number;
  rejected_counts?: Record<string, number>;
  search_mode?: string;
  searched_at?: string;
}

/** One live batch. `album_bundle` is present only for release downloads. */
export interface AdlBatch {
  batch_id: string;
  playlist_id: string;
  batch_name: string;
  source_page: string;
  /** what the batch holds: 'audiobook', 'music_video', or '' for music */
  batch_type?: string;
  phase: string;
  total: number;
  completed: number;
  failed: number;
  active: number;
  queued: number;
  album_bundle?: AdlAlbumBundle;
}

/**
 * Release-download progress.
 *
 * EVERY field is optional: the builder ends with a comprehension that strips
 * every key whose value is None, so a bundle mid-search carries almost nothing.
 */
export interface AdlAlbumBundle {
  state?: string;
  source?: string;
  release?: string;
  progress?: number;
  progress_percent?: number;
  /** Pre-formatted by the downloader (e.g. "1.2 MB/s"), not a byte count. */
  speed?: string;
  downloaded?: string;
  size?: string;
  seeders?: number;
  grabs?: number;
  count?: number;
}

export interface AdlDownloadsResponse {
  success?: boolean;
  downloads?: AdlDownload[];
  batches?: AdlBatch[];
  total?: number;
}

/** One completed batch in the history rail. */
export interface AdlBatchHistoryEntry {
  playlist_name?: string;
  tracks_downloaded?: number;
  tracks_failed?: number;
  total_tracks?: number;
  completed_at?: string;
  source_page?: string;
}

// ── Verification / quarantine ─────────────────────────────────────────────

export interface AdlVerificationConfig {
  acoustid_enabled?: boolean;
  require_verified?: boolean;
}

/**
 * Server-side counts for the review queue.
 *
 * The quarantine list used to load once and never again, so its number sat at
 * whatever it was when you last opened the tab. This is a listdir plus one
 * indexed count, cheap enough to poll.
 */
export interface AdlReviewSummary {
  quarantine: number;
  unverified: number;
  total: number;
}

/** A quarantined file plus its sidecar. */
export interface AdlQuarantineEntry {
  library_status?: 'present' | 'missing' | 'unknown';
  library_match?: {
    album: string;
    filename: string;
    quality: string;
    verification_status: string;
  } | null;
  /** Only tracks added by the album_tracks expansion carry this provenance. */
  album_extra?: { album: string; download_source: string } | null;
  id: string;
  filename: string;
  original_filename: string;
  reason: string;
  expected_track: string;
  expected_artist: string;
  group_key: string;
  timestamp: string;
  size_bytes: number;
  /**
   * Whether the sidecar embedded the full pipeline context.
   *
   * Drives which approve button the row gets: with context it can be
   * re-imported in one click; without (legacy thin sidecar) the only option is
   * Recover-to-Staging.
   */
  has_full_context: boolean;
  trigger: string;
  source_username: string;
  source_filename: string;
  thumb_url: string;
  quality: string;
  /** what the release said and what the file measured, in seconds; null when unknown */
  expected_length_s?: number | null;
  actual_length_s?: number | null;
}

/** the file a quality upgrade replaces, as it is now */
export interface AdlUpgradeOf {
  format?: string;
  bitrate?: number | null;
  bit_depth?: number | null;
  sample_rate?: number | null;
  label?: string;
  lib2_track_id?: number;
}

// ── Filters ───────────────────────────────────────────────────────────────

/**
 * The status filter chips. `label` is a getter so it follows the active
 * language at render time — the array itself stays a plain constant and its
 * `value`s still drive the `AdlFilter` union.
 */
export const ADL_FILTERS = [
  {
    value: 'all',
    get label(): string {
      return i18nT('downloads.types.filterAll', { defaultValue: 'All' });
    },
  },
  {
    value: 'active',
    get label(): string {
      return i18nT('downloads.types.filterActive', { defaultValue: 'Active' });
    },
  },
  {
    value: 'queued',
    get label(): string {
      return i18nT('downloads.types.filterQueued', { defaultValue: 'Queued' });
    },
  },
  {
    value: 'completed',
    get label(): string {
      return i18nT('downloads.types.filterCompleted', { defaultValue: 'Completed' });
    },
  },
  {
    value: 'failed',
    get label(): string {
      return i18nT('downloads.types.filterFailed', { defaultValue: 'Failed' });
    },
  },
  // across every status: the rows replacing a file you already have
  {
    value: 'upgrades',
    get label(): string {
      return i18nT('downloads.types.filterUpgrades', { defaultValue: 'Upgrades' });
    },
  },
] as const;

export type AdlFilter = (typeof ADL_FILTERS)[number]['value'] | 'unverified' | 'clients';

/* ── The Clients tab: external download clients, adapter-uniform rows ────── */

export interface ClientTorrentItem {
  id: string;
  name: string;
  state: string;
  progress: number;
  size: number;
  downloaded: number;
  download_speed: number;
  upload_speed: number;
  seeders?: number;
  peers?: number;
  eta?: number | null;
  ratio?: number | null;
  seeding_time?: number | null;
  save_path?: string | null;
  content_path?: string | null;
  /** the client's own category (qbittorrent category, transmission/deluge label). */
  category?: string | null;
  /** the tracker's host, never its announce url (#2123). */
  tracker?: string | null;
  /** the client has it stopped, even when state says completed (#2125). */
  paused?: boolean;
  error?: string | null;
  /** present when SoulSync itself dispatched this item; indexer = the grab's indexer. */
  soulsync?: { kind?: string; title?: string; indexer?: string };
}

export interface ClientUsenetItem {
  id: string;
  name: string;
  state: string;
  progress: number;
  size: number;
  downloaded: number;
  download_speed: number;
  eta?: number | null;
  save_path?: string | null;
  incomplete_path?: string | null;
  category?: string | null;
  error?: string | null;
  soulsync?: { kind?: string; title?: string };
}

export interface ClientSlskdItem {
  id: string;
  filename: string;
  username: string;
  state: string;
  progress: number;
  size: number;
  transferred: number;
  speed: number;
  time_remaining?: number | null;
  file_path?: string | null;
  soulsync?: { kind?: string; title?: string };
}

export interface ClientOverview<T> {
  configured: boolean;
  connected: boolean;
  type?: string;
  error?: string;
  items: T[];
  /** slskd only: who is pulling FROM this install. */
  uploads?: ClientSlskdItem[];
  /** slskd only: how many completed transfers the server trimmed away. */
  counts?: { downloads_completed?: number; uploads_completed?: number };
}

export type AdlSubView = 'unverified' | 'quarantine' | 'deleted';

/** One file in the <transfer>/.deleted quarantine - the music recycle bin. */
export interface AdlDeletedEntry {
  id: string;
  name: string;
  rel: string;
  size: number;
  /** null for files quarantined before the manifest existed. */
  deleted_at: string | null;
  /** 'repair' | 'duplicate-cleaner' | 'album_bundle_orphan' | 'corrupt_audio' | null when unknown. */
  source: string | null;
  original_path: string;
}

export interface AdlDeletedList {
  entries: AdlDeletedEntry[];
  total_size: number;
  count: number;
  keep_days: number;
}

/**
 * Which statuses each FILTER pill accepts.
 *
 * Deliberately separate from the status→class mapping below, because they
 * disagree on one value: `cancelled` is filtered as FAILED but renders with its
 * own `cancelled` class. Deriving the filter from the class would silently drop
 * every cancelled row out of the Failed pill.
 */
export const ADL_FILTER_STATUSES: Record<string, readonly string[]> = {
  active: ['downloading', 'searching', 'post_processing', 'importing', 'staged'],
  queued: ['queued', 'unavailable', 'waiting'],
  completed: ['completed', 'skipped', 'already_owned'],
  failed: ['failed', 'not_found', 'cancelled'],
};

/** Verification statuses that put a row in the review queue. */
export const ADL_REVIEW_STATUSES: readonly string[] = ['unverified', 'force_imported'];

/**
 * Statuses the bulk verification actions treat as "done".
 *
 * Note this is the COMPLETED set, not the filter's — _verifUnverifiedIds used
 * ['completed','skipped','already_owned'] while the unverified filter pill used
 * the same three. Kept as one constant since they agree.
 */
export const ADL_DONE_STATUSES: readonly string[] = ['completed', 'skipped', 'already_owned'];

/** How long a finished batch card lingers before it disappears (seconds). */
export const BATCH_FADE_SECONDS = 15;

/** Poll intervals, in milliseconds. */
export const ADL_POLL_MS = 2000;
export const ADL_BATCH_HISTORY_POLL_MS = 60000;
/** Quarantine refreshes every 7th downloads poll (~15s). */
export const ADL_QUARANTINE_EVERY_N_POLLS = 7;
