/**
 * The /api/games payloads (api/games in the server tree), typed to the
 * shapes the routes return. Credentials never appear here: the settings
 * surface is write-only, so setup carries configured booleans only.
 */

export interface GamesAcquisitionSettings {
  region_preference_order: string;
  organization_template: string;
  /** extra folders / globs / extensions ROM scans skip (#2741) */
  scan_exclusions?: string;
  /** folder name -> console ("" skips it) (#2740) */
  platform_folder_map?: Record<string, string>;
  colon_replacement: string;
  disc_format_preference: string;
  acquisition_sources: string[];
  seed_ratio_goal: number;
  seed_time_goal_hours: number;
  seed_remove_data: boolean;
  auto_clear_extracted_sets: boolean;
  /** a stuck torrent: minutes with no metadata, then minutes dead or too slow
   * (0 turns a rule off), the speed floor, the ETA cap and the attempt cap */
  stall_metadata_minutes?: number;
  stall_dead_minutes?: number;
  stall_min_kbps?: number;
  stall_max_eta_days?: number;
  stall_max_attempts?: number;
}

export interface GamesPlaySettings {
  cores_folder: string | null;
  saves_folder: string | null;
  max_concurrent_sessions: number;
  default_run_ahead_tier1: boolean;
  /** the stream's height: 720, 1080 or 1440 (its bitrate follows) */
  stream_resolution?: number;
  /** PS5/PS4 & PC Remote Play LAN quality tier (1080p60 ceiling on PS5/PS4) */
  remote_play_quality?: 'auto' | 'standard' | 'high' | 'max';
  /** the most frames a second a gaming PC is asked for: 60, 90 or 120 */
  remote_play_fps?: number;
  /** the largest picture a gaming PC sends: 720, 1080, 1440 or 2160 lines; 0 is what the screen has */
  remote_play_resolution?: number;
  /** HDR and surround sound, where the screen and the speakers have them */
  remote_play_hdr?: boolean;
  remote_play_surround?: boolean;
  /** 3D cores render above their console's resolution, matched to the stream */
  high_quality_stream?: boolean;
  enhanced_graphics?: boolean;
  /** the console's own start-up intro (the PlayStation logo), not skipped */
  console_intro?: boolean;
  turn_url: string | null;
  turn_username: string | null;
  turn_credential_configured: boolean;
  turn_secret_configured?: boolean;
  /** streaming through Docker's bridge network (#2852): saved, and in force (an env var fills a blank) */
  stream_udp_ports?: string;
  stream_advertise_address?: string;
  stream_udp_ports_effective?: string;
  stream_advertise_address_effective?: string;
}

export interface GamesSetup {
  ready: boolean;
  /** human labels for the required pieces still missing */
  missing: string[];
  configured: { igdb: boolean; screenscraper: boolean };
  credentials: {
    igdb_client_id: boolean;
    igdb_client_secret: boolean;
    screenscraper_user: boolean;
    screenscraper_password: boolean;
    screenscraper_dev_id: boolean;
    screenscraper_dev_password: boolean;
  };
  folders: {
    library_folder: string | null;
    import_folder?: string | null;
    bios_folder: string | null;
    dat_folder: string | null;
    /** false when the library folder can't be written (a read-only mount, #2743) */
    library_writable?: boolean;
  };
  acquisition?: GamesAcquisitionSettings;
  play?: GamesPlaySettings;
  dat: {
    available: boolean;
    systems: Array<{ code: string; name: string; games: number; roms: number }>;
  };
}

/** the settings POST body: any subset; a credential left out is untouched */
export interface GamesSettingsBody {
  igdb_client_id?: string;
  igdb_client_secret?: string;
  screenscraper_user?: string;
  screenscraper_password?: string;
  screenscraper_dev_id?: string;
  screenscraper_dev_password?: string;
  library_folder?: string;
  bios_folder?: string;
  dat_folder?: string;
  region_preference_order?: string;
  organization_template?: string;
  scan_exclusions?: string;
  /** folder name -> console ("" skips it) (#2740) */
  platform_folder_map?: Record<string, string>;
  colon_replacement?: string;
  disc_format_preference?: string;
  acquisition_sources?: string[];
  seed_ratio_goal?: number;
  seed_time_goal_hours?: number;
  seed_remove_data?: boolean;
  auto_clear_extracted_sets?: boolean;
  stall_metadata_minutes?: number;
  stall_dead_minutes?: number;
  stall_min_kbps?: number;
  stall_max_eta_days?: number;
  stall_max_attempts?: number;
  cores_folder?: string;
  saves_folder?: string;
  max_concurrent_sessions?: number;
  default_run_ahead_tier1?: boolean;
  stream_resolution?: number;
  remote_play_quality?: 'auto' | 'standard' | 'high' | 'max';
  /** the most frames a second a gaming PC is asked for: 60, 90 or 120 */
  remote_play_fps?: number;
  remote_play_resolution?: number;
  remote_play_hdr?: boolean;
  remote_play_surround?: boolean;
  high_quality_stream?: boolean;
  enhanced_graphics?: boolean;
  console_intro?: boolean;
  turn_url?: string;
  turn_username?: string;
  turn_credential?: string;
  turn_secret?: string;
  stream_udp_ports?: string;
  stream_advertise_address?: string;
}

export interface GamesSystemStat {
  code: string;
  name: string;
  dat_source: string;
  games: number;
  roms: number;
  owned_games: number;
  partial_games: number;
  /** fully-owned share of the catalog, 0..1 */
  completeness: number;
}

export interface GamesRecentImport {
  id: number;
  rom_id: number;
  size: number | null;
  imported_at: string;
  rom_name: string;
  game_id: number;
  game_name: string;
  system: string;
  /** one entry per game: discs of its set filed, and how many releases
   *  (revisions, regions) of it came in. older servers send neither */
  discs?: number;
  versions?: number;
  files?: number;
  /** boxart, else the IGDB cover, else a title screen or snap */
  boxart_url?: string | null;
}

export interface GamesDashboard {
  systems: GamesSystemStat[];
  totals: {
    games: number;
    owned_games: number;
    partial_games: number;
    roms: number;
    completeness: number;
  };
  recently_imported: GamesRecentImport[];
  wishlist?: GamesWishlistCounts;
  downloads?: GamesDownloadCounts;
  watching_now?: GamesSession[];
  continue_playing?: GamesContinuePlayingItem[];
  bios_warnings?: Array<{
    system: string;
    system_name: string;
    subfolder: string | null;
    status: string;
  }>;
  server_load?: GamesServerLoad;
}

export interface GamesLibraryItem {
  id: number;
  system_id: number;
  system: string;
  name: string;
  region: string | null;
  revision: string | null;
  rom_count: number;
  roms_owned: number;
  roms_total: number;
  /** a multi-disc game: how many discs, and how many are filed (0 for one disc or a cart) */
  disc_count?: number;
  discs_owned?: number;
  /** true only when the full rom set is filed (Boulder's rule): every disc of a set */
  owned: boolean;
  wishlisted?: boolean;
  wishlist_id?: number | null;
  wishlist_status?: string | null;
  enrichment_state: string;
  igdb_id?: number | null;
  cover_url?: string | null;
  release_date?: string | null;
  developer?: string | null;
  publisher?: string | null;
  rating?: number | null;
  /** the /api/games/art URL (or IGDB cover fallback) — never a local filesystem path */
  boxart_url: string | null;
}

export interface GamesLibraryPage {
  items: GamesLibraryItem[];
  total: number;
  page: number;
  per_page: number;
  pages: number;
}

export interface GamesArt {
  id: number;
  game_id: number;
  kind: string;
  source: string;
  source_url: string | null;
  fetched_at: string;
  /** the /api/games/art URL the file is served from (no local path) */
  url: string | null;
}

export interface GamesRom {
  id: number;
  game_id: number;
  name: string;
  size: number | null;
  crc32: string | null;
  md5: string | null;
  sha1: string | null;
  owned: boolean;
  owned_file: {
    id: number;
    rom_id: number;
    /** the name the copy was filed as — never its absolute path */
    filename: string | null;
    size: number | null;
    sha1: string | null;
    imported_at: string;
  } | null;
}

export interface GamesMetadata {
  igdb_id: number | null;
  name: string | null;
  slug: string | null;
  summary: string | null;
  /** a JSON array string from the server, or null */
  genres: string | null;
  release_date: string | null;
  developer: string | null;
  publisher: string | null;
  rating: number | null;
  max_players_offline: number | null;
  max_players_online: number | null;
  coop: number | null;
  splitscreen: number | null;
  cover_url: string | null;
  enrichment_state: string;
  enrichment_error: string | null;
  enriched_at: string | null;
}

export interface GamesDetail extends GamesLibraryItem {
  wishlist_monitored?: boolean | null;
  wishlist_region_preference?: string | null;
  wishlist_upgrade_policy?: string | null;
  upgrade_reason?: string | null;
  metadata: GamesMetadata | null;
  art: GamesArt[];
  roms: GamesRom[];
}

export interface GamesWishlistItem {
  id: number;
  game_id: number;
  igdb_id?: number | null;
  game_name: string;
  system: string;
  system_name: string;
  region: string | null;
  revision: string | null;
  developer?: string | null;
  publisher?: string | null;
  release_date?: string | null;
  rating?: number | null;
  region_preference: string | null;
  effective_regions: string[];
  monitored: boolean;
  upgrade_policy: string;
  upgrade_reason: string | null;
  status: string;
  owned: boolean;
  roms_owned: number;
  roms_total: number;
  unverified_count: number;
  active_download: boolean;
  last_searched_at: string | null;
  last_result: string | null;
  /** downloads started against its budget, and why it stopped */
  attempts?: number;
  stopped_reason?: string | null;
  added_at: string;
  updated_at: string;
  boxart_url: string | null;
}

export interface GamesWishlistCounts {
  total: number;
  monitored: number;
  wanted: number;
  searching: number;
  downloading: number;
  fulfilled: number;
  not_found: number;
  paused: number;
}

export interface GamesWishlistResponse {
  items: GamesWishlistItem[];
  counts: GamesWishlistCounts;
}

export interface GamesDownloadItem {
  id: number;
  wishlist_id: number | null;
  game_id: number;
  igdb_id?: number | null;
  game_name: string;
  /** a disc of a multi-disc game: "Disc 2 of 4" */
  disc_label?: string | null;
  region?: string | null;
  revision?: string | null;
  system: string;
  system_name: string;
  boxart_url?: string | null;
  backdrop_url?: string | null;
  release_date?: string | null;
  release_year?: string | null;
  developer?: string | null;
  publisher?: string | null;
  rating?: number | null;
  age_rating?: string | null;
  summary?: string | null;
  genres?: string[];
  source: string;
  release_title: string;
  indexer_name: string | null;
  username?: string | null;
  size_bytes: number | null;
  is_set_pack: boolean;
  is_upgrade: boolean;
  upgrade_reason: string | null;
  status: string;
  progress: number;
  speed_bps: number;
  eta_seconds: number | null;
  error: string | null;
  verification_status: string | null;
  verification_detail: string | null;
  filed_filename: string | null;
  seeding_status: string;
  /** stuck or not, in plain words (core/games/stall.py describe) */
  stall?: GamesDownloadStall | null;
  /** which try of one search this is */
  attempt?: number;
  /** given up on as stalled: never grabbed again unless allowed */
  blocklisted?: boolean;
  created_at: string;
  completed_at: string | null;
  updated_at: string;
}

/** a release blocklisted as stalled or skipped (GET downloads/blocklist) */
export interface GamesBlockedRelease {
  id: number;
  game_id: number;
  game_name: string;
  release_title: string;
  source: string;
  reason: string;
  /** you skipped it ("Try another release"), it didn't stall */
  skipped_by_user: boolean;
  created_at: string | null;
}

export interface GamesDownloadStall {
  /** no_metadata | no_peers | client_stalled | slow | too_long | peer_queue |
   * no_progress | queued | paused | gave_up */
  kind: string;
  /** "No peers for 32 min, trying another release in 13 min" */
  text: string;
  attempt: number;
  snoozed: boolean;
  /** "Keep waiting" makes sense (it's stuck, not held by the client) */
  can_snooze: boolean;
}

export interface GamesDownloadJob {
  id: number;
  download_id: number | null;
  game_id: number | null;
  game_name: string | null;
  system: string;
  job_type: string;
  source: string | null;
  title: string;
  status: string;
  detail: string | null;
  stats: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
}

export interface GamesDownloadCounts {
  total: number;
  active: number;
  queued: number;
  downloading: number;
  extracting: number;
  verifying: number;
  completed: number;
  failed: number;
  hash_failed: number;
  set_extractions: number;
  verifications_passed: number;
  verifications_failed: number;
}

/** the breaker: too many downloads started too fast pauses every games
 * download until you resume them (core/games/acq_guard.py) */
export interface GamesDownloadsGuard {
  paused: boolean;
  reason: string | null;
  paused_at: number | null;
  limit: number;
  window_min: number;
  recent_grabs: number;
}

/** one wish's attempts: downloads started against its budget, why it
 * stopped, what it blocked */
export interface GamesWishAttempts {
  wishlist_id: number;
  game_id: number;
  game_name: string;
  system: string;
  status: string;
  monitored: boolean;
  attempts: number;
  budget: number;
  search_misses: number;
  stopped_reason: string | null;
  stopped_at: string | null;
  last_result: string | null;
  last_searched_at: string | null;
  blocked_count: number;
  active_count: number;
}

/** what failed for one wish, never tried for it again: a file, a checksum,
 * or a Soulseek peer */
export interface GamesWishBlock {
  id: number;
  kind: 'ref' | 'sha1' | 'peer';
  label: string;
  reason: string;
  created_at: string | null;
}

/** what a download loop left (the cleanup only stops downloads; it reports
 * files and touches none) */
export interface GamesLoopCleanupReport {
  wishlist_id: number;
  game_name: string | null;
  active: number;
  cancelled: number;
  downloads: number;
  rewritten: Array<{ file: string; times: number }>;
  duplicates: Array<{ sha1: string; files: string[] }>;
  slskd_leftovers: Array<{ file: string; size: number }>;
  slskd_leftover_bytes: number;
}

export interface GamesDownloadsResponse {
  downloads: GamesDownloadItem[];
  jobs: GamesDownloadJob[];
  counts: GamesDownloadCounts;
  /** what the rows were paged from: downloads matching the status filter,
   * and every job type's per-status count */
  totals?: { downloads: number; jobs: Record<string, Record<string, number>> };
  guard?: GamesDownloadsGuard;
  wishes?: GamesWishAttempts[];
}

export interface GamesWatchRuleConfig {
  include_retail: boolean;
  include_translations: boolean;
  include_hacks: boolean;
  include_homebrew: boolean;
  include_prototypes: boolean;
  include_demos: boolean;
  include_revisions: boolean;
  include_unlicensed: boolean;
  edition_preference: 'one_1g1r' | 'all_regions';
  systems: string[];
  region_preference: string;
  min_rating: number;
  exclude_terms: string;
  scan_igdb_catalog: boolean;
  auto_wishlist: boolean;
  upgrade_policy: 'verified_and_chd' | 'verified_only' | 'none';
}

export interface GamesWatchGlobalConfig extends GamesWatchRuleConfig {
  global_override_enabled: boolean;
  custom_watch_count: number;
}

export interface GamesWatchItem {
  id: number;
  kind: string;
  target: string;
  system_code: string | null;
  game_id: number | null;
  region_preference: string | null;
  auto_wishlist: boolean;
  config: GamesWatchRuleConfig | null;
  has_custom_config: boolean;
  last_matched_at: string | null;
  last_match_count: number;
  created_at: string;
}

export interface GamesChdmanStatus {
  installed: boolean;
  source: 'system' | 'managed' | null;
  version: string | null;
  platform: string;
  can_install: boolean;
  install_hint: string;
  ok?: boolean;
  already_installed?: boolean;
  error?: string;
}

export interface GamesCoreItem {
  core_id: string;
  display_name: string;
  systems: string[];
  tier: string;
  license: string;
  osi_approved: boolean;
  arch_floor: string;
  arch_supported: boolean;
  supports_run_ahead: boolean;
  default_run_ahead_frames: number;
  notes: string;
  status: string;
  version_hash: string | null;
  serialization_verified: boolean;
  installed_at: string | null;
  /** the installed library's size on disk */
  size_bytes?: number | null;
  /** 'required': won't start without a Vulkan game host; 'preferred': OpenGL otherwise */
  vulkan?: 'required' | 'preferred' | null;
  /** whether this server's game host renders through Vulkan (null: the core doesn't care) */
  host_vulkan?: boolean | null;
}

/** one installed build of a core; games run on the default unless held to another */
export interface CoreVersion {
  hash: string;
  label: string;
  source: 'latest' | 'stable' | 'file';
  installed_at: string;
  size_bytes: number;
  is_default: boolean;
  games: { id: number; name: string }[];
}

export interface CoreVersions {
  core_id: string;
  display_name: string;
  versions: CoreVersion[];
  /** a release being fetched */
  job: {
    state: 'running' | 'done' | 'failed';
    release: string;
    progress: number;
    error: string | null;
  } | null;
}

export interface CoreSetting {
  key: string;
  label: string;
  /** the core's own */
  default: string;
  values: string[];
}

export interface CoreSettings {
  core_id: string;
  display_name: string;
  settings: CoreSetting[];
  /** what SoulSync picks by itself (the resolution, the renderer) */
  auto: Record<string, string>;
  /** the admin's, for every game on the emulator */
  saved: Record<string, string>;
}

export interface GamesBiosFile {
  filename: string;
  description: string;
  expected_md5: string;
  required: boolean;
  status: string;
  actual_md5: string | null;
  matched_filename?: string | null;
  matched_location?: string | null;
  matched_by?: string | null;
  in_zip?: boolean;
  needs_organize?: boolean;
}

export interface GamesBiosSystem {
  system: string;
  system_name: string;
  subfolder: string | null;
  status: string;
  ready: boolean;
  files: GamesBiosFile[];
}

export interface GamesBiosUnrecognizedFile {
  filename: string;
  location: string;
  size: number;
  md5: string;
  in_zip: boolean;
}

export interface GamesBiosChecklist {
  configured: boolean;
  folder_reachable: boolean;
  systems: GamesBiosSystem[];
  warnings: Array<{
    system: string;
    system_name: string;
    subfolder: string | null;
    status: string;
  }>;
  unrecognized_files?: GamesBiosUnrecognizedFile[];
  needs_organize?: boolean;
}

export interface GamesBiosUploadResult {
  accepted: Array<{
    uploaded_name: string;
    system: string;
    subfolder: string;
    saved_as: string;
    md5: string;
    matched_by: string;
    note: string;
  }>;
  rejected: Array<{
    filename: string;
    reason: string;
    md5: string | null;
    size?: number;
  }>;
  checklist: GamesBiosChecklist;
}

export interface GamesLrps2Spike {
  viable: boolean;
  host_capable: boolean;
  single_host_only: boolean;
  checks: Array<{ id: string; label: string; passed: boolean; detail: string }>;
  verdict: string;
}

export interface GamesClientCapability {
  client_kind: string;
  label: string;
  play: boolean;
  watch: boolean;
  manage: boolean;
  play_transport: string | null;
  watch_transport: string;
  input_methods: string[];
  haptics: string | null;
  tv_game_mode_hint: boolean;
  exclusion_reason: string | null;
}

export interface GamesSaveRecord {
  id: number;
  profile_id: number;
  game_id: number;
  size: number;
  sha256: string | null;
  updated_at: string;
}

export interface GamesSaveStateRecord {
  id: number;
  profile_id: number;
  game_id: number;
  session_id: string | null;
  kind: string;
  slot: number;
  core_id: string;
  core_version_hash: string;
  size: number;
  label: string | null;
  compatible: boolean;
  created_at: string;
}

export interface GamesSaveBackupRecord {
  id: number;
  profile_id: number;
  game_id: number;
  size: number;
  sha256: string | null;
  reason: string;
  created_at: string;
}

export interface GamesSavesResponse {
  /** a battery save, a memory card of the game's own, or kept by the console with its other games' */
  kind: 'battery' | 'card' | 'console';
  sram: GamesSaveRecord | null;
  states: GamesSaveStateRecord[];
  backups: GamesSaveBackupRecord[];
  note: string;
}

export interface GamesContinuePlayingItem {
  game_id: number;
  game_name: string;
  system: string;
  last_played_at: string;
  has_instant_resume: boolean;
  has_sram: boolean;
  boxart_url: string | null;
}

export interface GamesServerLoad {
  active_sessions: number;
  max_concurrent_sessions: number;
  cpu_load_pct: number;
  gpu_encode_pct: number;
  note: string;
}

export interface GamesSession {
  id: string;
  game_id: number;
  game_name: string;
  system_code: string;
  system_name: string;
  is_2d?: boolean;
  core_id: string;
  core_version_hash: string;
  host_profile_id: number;
  host_client_kind: string;
  state: string;
  handoff_state: string;
  handoff_epoch: number;
  driver_profile_id: number;
  preflight_profile_id: number | null;
  active_disc_index: number;
  disc_count: number;
  run_ahead_active: number;
  cpu_cost_pct: number;
  gpu_encode_pct: number;
  bitrate_kbps: number;
  slots: Record<
    string,
    {
      profile_id: number;
      client_kind: string;
      local: boolean;
      connected_at: string;
      /** this browser's own; missing when the server can't tell */
      here?: boolean;
    }
  >;
  viewers: Array<{ profile_id: number; client_kind: string; joined_at: string }>;
  viewer_count: number;
  /** a PC or PlayStation stream: its half of the way, from the bridge */
  remote_stream?: import('@/features/settings/tabs/remote-bridge.api').RemoteStreamStats | null;
  /** a PlayStation that can be put in rest mode when the stream ends */
  remote_can_rest?: boolean;
  /** a PC that can be told a controller is a PlayStation one */
  remote_pad_kinds?: boolean;
  telemetry: Record<string, number>;
  max_players: number;
  coop_available: boolean;
  encode: Record<string, unknown> | null;
  hls_url: string;
  insurance_checkpoints: Array<{
    index: number;
    slot: number;
    core_id: string;
    label: string;
    created_at: string;
  }>;
  boxart_url: string | null;
  started_at: string;
  /** why it stopped by itself (a crash); null while it runs and however else it ended */
  stopped?: string | null;
}

export interface GamesSessionStartResponse {
  session: GamesSession;
  resumed_from: string;
  toast: string | null;
  encode: Record<string, unknown>;
  ice_servers: Array<{ urls: string[]; username?: string; credential?: string }>;
  webrtc: {
    signaling_mode: string;
    playout_delay_hint_s: number;
    data_channel: { label: string; ordered: boolean; maxRetransmits: number };
  };
}

export interface GamesChatMessage {
  id: number;
  session_id: string;
  profile_id: number;
  kind: string;
  body: string;
  created_at: string;
}

export interface GamesImportReport {
  moved?: number;
  warnings?: string[];
  system: string;
  library_folder: string;
  imported: Array<{ source: string; filed_as: string }>;
  already_present: string[];
  skipped: Array<{ source: string; entry: string; status: string; reason: string }>;
  failed: Array<{ source: string; entry: string; status: string; reason: string; error: string }>;
  counts: { imported: number; already_present: number; skipped: number; failed: number };
}

export interface GamesEnrichOutcome {
  game_id: number;
  state: string;
  metadata: boolean;
  art: Record<string, string>;
  errors: string[];
  notes: string[];
}

export interface GamesIgdbSearchHit {
  igdb_id: number;
  name: string;
  slug: string | null;
  summary: string | null;
  genres: string[];
  release_date: string | null;
  developer: string | null;
  publisher: string | null;
  rating: number | null;
  age_rating: string | null;
  max_players_offline: number | null;
  max_players_online: number | null;
  coop: boolean;
  splitscreen: boolean;
  cover_url: string | null;
  systems: Array<{ code: string; label: string }>;
  catalog_game_id: number | null;
  catalog_system: string | null;
  owned: boolean;
  roms_owned: number;
  roms_total: number;
  wishlisted: boolean;
  wishlist_id: number | null;
}

export interface GamesCompanySearchHit {
  igdb_id: number | null;
  name: string;
  slug: string | null;
  logo_url: string | null;
  parent_name: string | null;
  founded_year: number | null;
  game_count: number;
}

export interface GamesSearchResponse {
  results: GamesLibraryItem[];
  igdb_results?: GamesIgdbSearchHit[];
  companies?: GamesCompanySearchHit[];
  igdb_configured?: boolean;
  igdb_error?: string | null;
  served_by?: string[];
  query: string;
}

export interface GamesFileSearchCandidate {
  source: string;
  release_title: string;
  ref_key: string;
  size_bytes: number;
  indexer_name: string | null;
  username: string | null;
  filename: string | null;
  seeders: number;
  is_set_pack: boolean;
  region: string | null;
  format_hint: string | null;
  score: number;
  accepted: boolean;
  reject_reason: string | null;
}

export interface GamesFileSearchResponse {
  query: string;
  system: string;
  sources: string[];
  candidates: GamesFileSearchCandidate[];
  errors?: string[];
}

export interface GamesImportScanItem {
  system?: string | null;
  relative_path?: string;
  compatible_systems?: string[];
  filename: string;
  entry: string;
  status:
    | 'addon'
    | 'verified'
    | 'already_owned'
    | 'bad_dump'
    | 'hack'
    | 'translation'
    | 'trained'
    | 'sheet'
    | 'unknown';
  raw_status: string;
  reason: string;
  game_id: number | null;
  game_name: string | null;
  rom_name: string | null;
  region: string | null;
  revision: string | null;
  header_stripped: boolean;
  size: number | null;
  sha1: string | null;
  crc32: string | null;
}

export interface GamesImportScanPreview {
  system: string;
  library_folder_configured: boolean;
  counts: {
    total: number;
    verified: number;
    already_owned: number;
    addon?: number;
    bad_dump: number;
    hack: number;
    translation: number;
    trained: number;
    unknown: number;
  };
  items: GamesImportScanItem[];
}

export interface GamesUnverifiedFileItem {
  id: number;
  game_id: number | null;
  game_name: string | null;
  system: string;
  system_name: string;
  filename: string | null;
  size: number | null;
  sha1: string | null;
  reason: string | null;
  added_at: string | null;
}

export interface GamesSimilarItem {
  igdb_id: number;
  name: string;
  system: string;
  system_label: string;
  cover_url: string | null;
  release_date: string | null;
  rating: number | null;
}

/** one disc of a multi-disc game */
export interface GameDisc {
  number: number;
  game_id: number;
  name: string;
  owned: boolean;
}

export interface GamesTitleDetail {
  /** a multi-disc game's discs (empty for one disc or a cart) */
  discs?: GameDisc[];
  disc_count?: number;
  discs_owned?: number;
  /** filed without a checksum check: an .rvz, with no DolphinTool to read it */
  unchecked?: boolean;
  source: 'catalog' | 'igdb';
  title_id: string;
  catalog_game_id: number | null;
  igdb_id: number | null;
  system: string;
  system_label: string;
  name: string;
  alternative_names?: string[];
  region: string | null;
  revision: string | null;
  owned: boolean;
  roms_owned: number;
  roms_total: number;
  wishlisted: boolean;
  wishlist_id: number | null;
  wishlist_status: string | null;
  upgrade_reason: string | null;
  enrichment_state: string;
  boxart_url: string | null;
  cover_url: string | null;
  backdrop_url: string | null;
  artworks?: string[];
  summary: string | null;
  storyline: string | null;
  genres: string[];
  themes: string[];
  game_modes: string[];
  perspectives?: string[];
  keywords?: string[];
  engines?: string[];
  franchises: string[];
  collection_name?: string | null;
  collection_games?: GamesSimilarItem[];
  regional_releases?: Array<{ region: string; date: string; platform: string | null }>;
  websites?: Array<{ label: string; url: string }>;
  release_date: string | null;
  developer: string | null;
  publisher: string | null;
  rating: number | null;
  user_rating_count?: number | null;
  critic_rating: number | null;
  critic_rating_count?: number | null;
  total_rating: number | null;
  rating_count: number | null;
  age_rating: string | null;
  max_players_offline: number | null;
  max_players_online: number | null;
  coop: boolean;
  splitscreen: boolean;
  systems: Array<{ code: string; label: string }>;
  screenshots: Array<{ url: string | null; thumb_url: string | null }>;
  videos: Array<{ name: string; youtube_id: string }>;
  similar_games: GamesSimilarItem[];
  art: GamesArt[];
  roms: GamesRom[];
  metadata: GamesMetadata | null;
  cores?: GamesCoreItem[];
  bios?: GamesBiosSystem;
  play_override?: {
    core_id: string | null;
    run_ahead_frames: number | null;
    crt_shader: string | null;
    core_version_hash?: string | null;
    core_settings?: Record<string, string>;
  } | null;
  dat_source?: string;
  allows_set_extraction?: boolean;
  extensions?: string[];
}

export interface GamesConsoleHub {
  console: {
    code: string;
    spec_code: string;
    name: string;
    short_name: string;
    manufacturer: string;
    release_year: number | null;
    generation: string;
    media_type: string;
    tagline: string;
    dat_source: string;
    allows_set_extraction: boolean;
    extensions: string[];
  };
  stats: {
    catalog_games: number;
    owned_games: number;
    partial_games: number;
    roms: number;
    completeness: number;
    wishlisted_count: number;
    dat_loaded: boolean;
  };
  owned_items: GamesLibraryItem[];
  catalog_items: GamesLibraryItem[];
  games: GamesIgdbSearchHit[];
  genres: Array<{ name: string; count: number }>;
  igdb_configured: boolean;
  igdb_error: string | null;
  cores: GamesCoreItem[];
  bios: GamesBiosSystem;
}

export interface GamesCompanyRef {
  igdb_id: number;
  name: string;
  slug: string | null;
  logo_url: string | null;
  founded_year?: number | null;
  country?: string | null;
  game_count?: number;
}

export interface GamesCompanyGame {
  igdb_id: number | null;
  catalog_game_id: number | null;
  name: string;
  summary: string | null;
  cover_url: string | null;
  backdrop_url?: string | null;
  release_date: string | null;
  developer: string | null;
  publisher: string | null;
  genres: string[];
  franchises?: string[];
  rating: number | null;
  age_rating: string | null;
  coop: boolean;
  systems: Array<{ code: string; label: string }>;
  primary_system: string;
  primary_system_label: string;
  owned: boolean;
  roms_owned: number;
  roms_total: number;
  wishlisted: boolean;
  roles: string[];
}

export interface GamesCompanyDetail {
  company: {
    igdb_id: number | null;
    name: string;
    slug: string | null;
    description: string | null;
    country?: string | null;
    founded_year: number | null;
    logo_url: string | null;
    backdrop_url?: string | null;
    parent: GamesCompanyRef | null;
    subsidiaries: GamesCompanyRef[];
    websites: Array<{ label: string; url: string }>;
  };
  watchlist: {
    developer_watched: boolean;
    developer_watch_id: number | null;
    publisher_watched: boolean;
    publisher_watch_id: number | null;
  };
  stats: {
    total_games: number;
    developed_count: number;
    published_count: number;
    owned_games: number;
    wishlisted_count?: number;
    completeness_pct?: number;
    avg_rating?: number | null;
    first_release_year?: number | null;
    last_release_year?: number | null;
  };
  consoles: Array<{ code: string; label: string; count: number }>;
  genres?: Array<{ name: string; count: number }>;
  franchises?: Array<{ name: string; count: number }>;
  games: GamesCompanyGame[];
  igdb_error: string | null;
}
