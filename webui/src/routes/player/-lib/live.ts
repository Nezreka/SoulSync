/**
 * Live TV API client (/api/live/*): HDHomeRun discovery, M3U/XMLTV sources,
 * channels, EPG program windows, and shared HLS tuning.
 */

import { apiClient, readJson } from '@/app/api-client';

export type LiveSourceKind = 'hdhomerun' | 'm3u' | 'xmltv';

export interface LiveSource {
  id: string;
  kind: LiveSourceKind;
  name: string;
  url: string;
  tuner_count: number;
  device_id?: string | null;
  enabled: boolean;
  channel_count?: number;
  last_refresh_at?: number | null;
  last_error?: string | null;
}

export interface LiveChannel {
  id: string;
  source_id: string;
  source_name?: string;
  source_kind?: LiveSourceKind;
  guide_number: string;
  name: string;
  custom_name?: string | null;
  display_name: string;
  stream_url: string;
  logo_url?: string | null;
  /** an admin's own logo for the station (#2691) */
  custom_logo_url?: string | null;
  /** the station's logo: the admin's, else the playlist's, else the guide feed's */
  logo?: string | null;
  logo_source?: 'custom' | 'playlist' | 'guide' | null;
  group_title?: string | null;
  /** the playlist's groups (group-title split on ';') (#2695) */
  groups?: string[];
  tvg_id?: string | null;
  epg_id?: string | null;
  effective_epg_id: string;
  enabled: boolean;
}

/** a lineup group and how many channels are in it (#2695) */
export interface LiveGroup {
  name: string;
  channels: number;
}

export interface LiveProgram {
  epg_channel_id: string;
  start_ts: number;
  end_ts: number;
  title: string;
  subtitle?: string | null;
  description?: string | null;
  category?: string | null;
  icon_url?: string | null;
  episode_num?: string | null;
  is_new?: number | boolean;
  is_live?: number | boolean;
  /** the feed's marks (#2693): previously shown (and not new), premiere */
  is_repeat?: number | boolean;
  is_premiere?: number | boolean;
  video_quality?: 'SD' | 'HD' | 'UHD' | null;
  rating?: string | null;
  /** every category the feed gives, in its order (#2694) */
  categories?: string[];
  placeholder?: boolean;
}

export interface DiscoveredHdhr {
  friendly_name: string;
  model_number: string;
  firmware_version: string;
  device_id: string;
  device_auth: string;
  base_url: string;
  lineup_url: string;
  tuner_count: number;
}

export interface LiveTuneResult {
  success: boolean;
  error?: string;
  message?: string;
  session?: {
    channel_id: string;
    source_id: string;
    channel_name: string;
    viewers: number;
    playlist_url: string;
    ready?: boolean;
    /** how far the browser reads ahead, from the playback settings (#2674) */
    client_buffer_seconds?: number;
  };
  channel?: LiveChannel;
}

export async function fetchLiveSources(): Promise<LiveSource[]> {
  const res = await readJson<{ success?: boolean; sources?: LiveSource[] }>(
    apiClient.get('live/sources'),
  );
  return res.sources ?? [];
}

export async function addLiveSource(body: {
  kind: LiveSourceKind;
  name: string;
  url: string;
  tuner_count?: number;
  device_id?: string;
  device_auth?: string;
}): Promise<{ success: boolean; source?: LiveSource; error?: string }> {
  return readJson(apiClient.post('live/sources', { json: body }));
}

export async function deleteLiveSource(id: string): Promise<{ success: boolean }> {
  return readJson(apiClient.delete(`live/sources/${encodeURIComponent(id)}`));
}

export async function refreshLiveSource(id: string): Promise<{
  success: boolean;
  added?: number;
  updated?: number;
  programs?: number;
  error?: string;
}> {
  return readJson(apiClient.post(`live/sources/${encodeURIComponent(id)}/refresh`, { json: {} }));
}

export async function discoverHdHomeRun(
  host?: string,
): Promise<{ success: boolean; devices?: DiscoveredHdhr[]; error?: string }> {
  return readJson(apiClient.post('live/hdhomerun/discover', { json: host ? { host } : {} }));
}

export async function fetchLiveChannels(includeDisabled = false): Promise<LiveChannel[]> {
  const res = await readJson<{ success?: boolean; channels?: LiveChannel[] }>(
    apiClient.get('live/channels', { searchParams: includeDisabled ? { all: '1' } : {} }),
  );
  return res.channels ?? [];
}

export async function updateLiveChannel(
  id: string,
  patch: {
    enabled?: boolean;
    custom_name?: string;
    epg_id?: string;
    guide_number?: string;
    /** an admin's own logo for the station (#2691); '' puts the playlist's back */
    custom_logo_url?: string;
  },
): Promise<{ success: boolean; channel?: LiveChannel; error?: string }> {
  return readJson(apiClient.patch(`live/channels/${encodeURIComponent(id)}`, { json: patch }));
}

export async function fetchLivePrograms(
  startTs?: number,
  endTs?: number,
): Promise<Record<string, LiveProgram[]>> {
  const params: Record<string, number> = {};
  if (startTs != null) params.start = startTs;
  if (endTs != null) params.end = endTs;
  const res = await readJson<{ success?: boolean; programs?: Record<string, LiveProgram[]> }>(
    apiClient.get('live/programs', { searchParams: params }),
  );
  return res.programs ?? {};
}

/** the header the server tells viewers apart by (#2699) */
export const LIVE_CLIENT_HEADER = 'X-SoulSync-Client-Id';

/**
 * this tab's id for live tv. the server counts viewers per tab: several
 * browsers can reach it from one address (behind docker, every one can), and
 * a viewer who tunes another channel lets go of the last one, so without its
 * own id one tab's channel flip would cut another tab off (#2699)
 */
export function liveClientId(): string {
  const key = 'soulsync.live.client';
  try {
    const kept = sessionStorage.getItem(key);
    if (kept) return kept;
    const made =
      typeof crypto !== 'undefined' && 'randomUUID' in crypto
        ? crypto.randomUUID()
        : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
    sessionStorage.setItem(key, made);
    return made;
  } catch {
    return 'web';
  }
}

function liveHeaders(): Record<string, string> {
  return { [LIVE_CLIENT_HEADER]: liveClientId() };
}

/**
 * a tune waits on the server for the channel's first playlist, as long as the
 * admin's startup timeout (up to 120 s) and answers then either way. the
 * shared client's 10 s deadline gave up first on a cold converted channel
 * while the server went on to answer 200 (#2698)
 */
export const LIVE_TUNE_TIMEOUT_MS = 130_000;

export async function tuneLiveChannel(id: string, signal?: AbortSignal): Promise<LiveTuneResult> {
  return readJson(
    apiClient.post(`live/tune/${encodeURIComponent(id)}`, {
      json: {},
      timeout: LIVE_TUNE_TIMEOUT_MS,
      headers: liveHeaders(),
      signal,
    }),
  );
}

export async function leaveLiveChannel(id: string): Promise<void> {
  await apiClient
    .post(`live/leave/${encodeURIComponent(id)}`, { json: {}, headers: liveHeaders() })
    .catch(() => {});
}

export interface LiveConvertResult {
  success: boolean;
  converted?: boolean;
  /** why not: no_session, no_video (radio), already (converting already),
   *  always_copy (the admin set video to always copy) */
  reason?: string;
  ready?: boolean;
  message?: string;
}

/** the player got sound but no picture: ask the server to convert the
 *  channel (once, for everyone on it) (#2697) */
export async function convertLiveChannel(
  id: string,
  signal?: AbortSignal,
): Promise<LiveConvertResult> {
  return readJson(
    apiClient.post(`live/convert/${encodeURIComponent(id)}`, {
      json: {},
      timeout: LIVE_TUNE_TIMEOUT_MS,
      headers: liveHeaders(),
      signal,
    }),
  );
}

export async function heartbeatLiveChannel(channelId: string): Promise<{
  success: boolean;
  session?: { timeshift_seconds?: number; timeshift_max_seconds?: number; viewers?: number };
}> {
  return readJson(
    apiClient.post(`live/heartbeat/${encodeURIComponent(channelId)}`, {
      json: {},
      headers: liveHeaders(),
    }),
  );
}

export interface LiveDvrRule {
  id: string;
  name: string;
  channel_id?: string | null;
  title_match: string;
  new_only: number;
  pad_before_min: number;
  pad_after_min: number;
  keep_limit: number;
  library_type: 'tv' | 'movie';
  target_dir: string;
  enabled: number;
}

export interface LiveDvrRecording {
  id: string;
  rule_id?: string | null;
  channel_id: string;
  source_id: string;
  title: string;
  subtitle?: string | null;
  episode_num?: string | null;
  start_ts: number;
  end_ts: number;
  status: 'scheduled' | 'recording' | 'completed' | 'failed' | 'conflict' | 'cancelled';
  file_path?: string | null;
  nfo_path?: string | null;
  edl_path?: string | null;
  error?: string | null;
}

export async function fetchDvrRules(): Promise<LiveDvrRule[]> {
  const res = await readJson<{ success?: boolean; rules?: LiveDvrRule[] }>(
    apiClient.get('live/dvr/rules'),
  );
  return res.rules ?? [];
}

export async function addDvrRule(body: {
  name: string;
  title_match: string;
  channel_id?: string;
  new_only?: boolean;
  library_type?: 'tv' | 'movie';
  target_dir?: string;
}): Promise<{ success: boolean; rule?: LiveDvrRule; error?: string }> {
  return readJson(apiClient.post('live/dvr/rules', { json: body }));
}

export async function deleteDvrRule(ruleId: string): Promise<{ success: boolean }> {
  return readJson(apiClient.delete(`live/dvr/rules/${encodeURIComponent(ruleId)}`));
}

export async function fetchDvrRecordings(): Promise<LiveDvrRecording[]> {
  const res = await readJson<{ success?: boolean; recordings?: LiveDvrRecording[] }>(
    apiClient.get('live/dvr/recordings'),
  );
  return res.recordings ?? [];
}

export async function scheduleDvrRecording(body: {
  channel_id: string;
  title: string;
  start_ts: number;
  end_ts: number;
  subtitle?: string;
  episode_num?: string;
  description?: string;
}): Promise<{ success: boolean; recording?: LiveDvrRecording; error?: string }> {
  return readJson(apiClient.post('live/dvr/recordings', { json: body }));
}

export async function deleteDvrRecording(
  recId: string,
  deleteFiles = false,
): Promise<{ success: boolean }> {
  return readJson(
    apiClient.delete(`live/dvr/recordings/${encodeURIComponent(recId)}`, {
      searchParams: deleteFiles ? { delete_files: '1' } : {},
    }),
  );
}

// ── guide data health (#2675) ────────────────────────────────────────────

export interface EpgProgramSlot {
  title: string;
  start_ts: number;
  end_ts: number;
}

export interface EpgSourceHealth {
  id: string;
  kind: LiveSourceKind;
  name: string;
  enabled: boolean;
  channel_count: number;
  last_refresh_at: number | null;
  next_refresh_at: number | null;
  last_error: string | null;
  programs: number;
  epg_channels: number;
  coverage_start: number | null;
  coverage_end: number | null;
  offset_minutes: number;
}

export interface EpgChannelHealth {
  id: string;
  source_id: string;
  guide_number: string | null;
  display_name: string;
  tvg_id: string | null;
  epg_id: string | null;
  /** how it found its listings: 'guide id' | 'tvg-id' | 'number' | 'name'; null: none */
  matched_by: string | null;
  matched_epg: string | null;
  programs: number;
  until: number | null;
  now: EpgProgramSlot | null;
  next: EpgProgramSlot | null;
}

export interface EpgHealth {
  success: boolean;
  sources: EpgSourceHealth[];
  channels: EpgChannelHealth[];
  refresh_hours: number;
  counts: { matched: number; unmatched: number };
  /** every guide id the listings hold, for picking one by hand */
  guide_ids: string[];
}

export async function fetchEpgHealth(): Promise<EpgHealth> {
  return readJson(apiClient.get('live/epg-health'));
}

export async function setLiveSourceOffset(
  id: string,
  offsetMinutes: number,
): Promise<{ success: boolean; error?: string }> {
  return readJson(
    apiClient.patch(`live/sources/${encodeURIComponent(id)}`, {
      json: { offset_minutes: offsetMinutes },
    }),
  );
}

export async function setLiveRefreshHours(
  hours: number,
): Promise<{ success: boolean; refresh_hours: number }> {
  return readJson(apiClient.put('live/settings', { json: { refresh_hours: hours } }));
}

// ── which channel sources the guide shows (#2673) ──────────────────────────

export interface GuideSources {
  /** imported M3U / IPTV channels */
  iptv: boolean;
  /** antenna tuners (HDHomeRun) */
  ota: boolean;
  /** the channels SoulSync makes from the library */
  generated: boolean;
  /** channels people made (Make a channel) */
  custom: boolean;
}

export async function fetchGuideSources(): Promise<GuideSources> {
  const res = await readJson<{ sources?: GuideSources }>(apiClient.get('live/guide-sources'));
  return res.sources ?? { iptv: true, ota: true, generated: true, custom: true };
}

export async function saveGuideSources(patch: Partial<GuideSources>): Promise<GuideSources> {
  const res = await readJson<{ sources: GuideSources }>(
    apiClient.put('live/guide-sources', { json: patch }),
  );
  return res.sources;
}

// ── live tv playback settings and stream diagnostics (#2674) ─────────────

export interface LivePlayback {
  video: 'auto' | 'copy' | 'transcode';
  encoder: 'inherit' | 'cpu';
  segment_seconds: number;
  timeshift_minutes: number;
  client_buffer_seconds: number;
  max_streams: number;
  startup_timeout_seconds: number;
  reconnect: boolean;
  cache_dir: string;
  /** the x264 preset when the cpu converts (#2701) */
  cpu_preset: 'ultrafast' | 'superfast' | 'veryfast' | 'faster' | 'fast';
  /** 0 = the source's; the cpu converts at most this tall / this fast */
  cpu_max_height: number;
  cpu_max_fps: number;
}

export interface LiveSettings {
  success: boolean;
  refresh_hours: number;
  playback: LivePlayback;
  /** what Converting uses, so "inherit" can say what it means */
  converting_with: string;
  default_cache_dir: string;
  error?: string;
}

export async function fetchLiveSettings(): Promise<LiveSettings> {
  return readJson(apiClient.get('live/settings'));
}

export async function saveLivePlayback(patch: Partial<LivePlayback>): Promise<LiveSettings> {
  return readJson(apiClient.put('live/settings', { json: { playback: patch } }));
}

export interface LiveDiagnostics {
  running: boolean;
  exit_code: number | null;
  mode: string | null;
  transcode: boolean;
  encoder: string | null;
  segment_seconds: number | null;
  segments: number;
  newest_segment_age: number | null;
  bitrate_kbps: number | null;
  viewers: number;
  timeshift_seconds: number;
  timeshift_max_seconds: number;
  source: { video: string | null; audio: string | null; errors: string[] };
  /** why auto copied or converted (#2700) */
  reason?: string | null;
  deinterlace?: boolean;
  /** the cpu's preset and limits when it converts (#2701) */
  limits?: { cpu_preset?: string; max_height?: number; max_fps?: number };
  /** the encoder's running speed, 1 = live (#2701) */
  speed?: number | null;
  falling_behind?: boolean;
}

export async function fetchLiveDiagnostics(channelId: string): Promise<LiveDiagnostics | null> {
  const res = await readJson<{ success?: boolean; diagnostics?: LiveDiagnostics }>(
    apiClient.get(`live/sessions/${encodeURIComponent(channelId)}/diagnostics`),
  ).catch(() => null);
  return res?.diagnostics ?? null;
}

// ── which channel groups each template and profile may watch (#2696) ────

export interface GroupRule {
  allow: string[];
  deny: string[];
}

export interface GroupRules {
  templates: Record<string, GroupRule>;
  profiles: Record<string, GroupRule>;
}

export interface GroupAccess {
  success: boolean;
  rules: GroupRules;
  groups: LiveGroup[];
  /** channels in the lineup */
  channels: number;
  templates: { id: number; name: string; sees: number }[];
  profiles: {
    id: number;
    name: string;
    template_id: number | null;
    is_admin: boolean;
    sees: number;
    /** where its rule comes from: its own, its template's, or none (every channel) */
    rule_from: 'profile' | 'template' | null;
  }[];
}

export async function fetchGroupAccess(): Promise<GroupAccess> {
  return readJson(apiClient.get('live/group-access'));
}

export async function saveGroupAccess(rules: GroupRules): Promise<GroupAccess> {
  return readJson(apiClient.put('live/group-access', { json: { rules } }));
}
