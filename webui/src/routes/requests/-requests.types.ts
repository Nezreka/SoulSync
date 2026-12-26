import { z } from 'zod';

/** 'playlist': the songs one playlist sync asked for, as one request (#2302) */
export type MusicRequestKind = 'album' | 'track' | 'playlist';
/** awaiting_selection: approved, held until an admin picks the release (#2199). */
export type MusicRequestHistoryStatus =
  | 'awaiting_selection'
  | 'approved'
  | 'available'
  | 'declined'
  | 'removed';
export type MusicRequestStatus = 'pending' | MusicRequestHistoryStatus;

export interface MusicRequestTrack {
  id: string;
  title: string;
  artist?: string;
}

export interface RequestHistoryEvent {
  event_type: string;
  actor_id?: number | null;
  actor_name?: string | null;
  actor_avatar_url?: string | null;
  actor_avatar_color?: string | null;
  source?: string | null;
  details?: string | null;
  created_at?: string | null;
}

export interface RequestEnrichmentFields {
  requester_avatar_url?: string | null;
  requester_avatar_color?: string | null;
  approved_by_name?: string | null;
  approved_by_avatar_url?: string | null;
  approved_by_avatar_color?: string | null;
  last_modified_at?: string | null;
  last_modified_by_name?: string | null;
  target_library_name?: string | null;
  quality_profile_name?: string | null;
  source?: string | null;
  source_label?: string | null;
  history?: RequestHistoryEvent[];
}

/** a waiting ask: wishlist rows of one profile grouped by album (or a lone track). */
export interface MusicRequestGroup extends RequestEnrichmentFields {
  key: string;
  profile_id: number;
  requester_name: string;
  kind: MusicRequestKind;
  title: string;
  artist?: string;
  album?: string;
  image_url?: string | null;
  track_ids: string[];
  tracks: MusicRequestTrack[];
  track_count: number;
  created_at?: string | null;
  status: 'pending';
}

/** a decided ask, kept as history. */
export interface MusicRequestRow extends RequestEnrichmentFields {
  id: number;
  profile_id: number;
  requester_name?: string | null;
  group_key: string;
  kind: MusicRequestKind;
  title: string;
  artist?: string | null;
  image_url?: string | null;
  tracks: MusicRequestTrack[];
  track_count: number;
  status: MusicRequestHistoryStatus;
  admin_response?: string | null;
  created_at?: string | null;
  resolved_at?: string | null;
  available_at?: string | null;
  seen_at?: string | null;
}

export type MusicVideoRequestKind = 'video';
export type MusicVideoRequestStatus = 'pending' | 'approved' | 'available' | 'declined';

/**
 * A music-video ask. Unlike tracks, videos have no wishlist to derive a
 * pending queue from, so pending rows are stored (same table as history).
 */
export interface MusicVideoRequest extends RequestEnrichmentFields {
  id: number;
  profile_id: number;
  requester_name?: string | null;
  video_id: string;
  url: string;
  title: string;
  channel?: string | null;
  artist?: string | null;
  thumbnail_url?: string | null;
  status: MusicVideoRequestStatus;
  admin_response?: string | null;
  resolved_at?: string | null;
  available_at?: string | null;
  seen_at?: string | null;
  created_at?: string | null;
}

export type MediaRequestKind = 'audiobook' | 'podcast' | 'game';

/**
 * An audiobook or podcast episode ask (#2188), from a profile that asks
 * first for books or episodes. Stored like a video ask: the row is the queue
 * and the history.
 */
export interface MediaRequest extends RequestEnrichmentFields {
  id: number;
  profile_id: number;
  requester_name?: string | null;
  kind: MediaRequestKind;
  item_key: string;
  title: string;
  /** the author, or the show an episode is from */
  subtitle?: string | null;
  image_url?: string | null;
  status: MusicVideoRequestStatus | 'awaiting_selection';
  admin_response?: string | null;
  resolved_at?: string | null;
  available_at?: string | null;
  created_at?: string | null;
  seen_at?: string | null;
}

/** how an approved request gets its release, per kind (#2199). anime reads
 *  tv's until its own is saved. */
export type AcquisitionMode = 'auto' | 'manual';
export type AcquisitionKind = 'music' | 'movie' | 'tv' | 'anime' | 'audiobook';
export type AcquisitionModes = Record<AcquisitionKind, AcquisitionMode>;

/** GET /api/requests/acquisition: the modes, and whether this viewer may change them */
export interface AcquisitionSettings {
  modes: AcquisitionModes;
  mayChange: boolean;
  /** there is an anime side: anime has its own row */
  animeSide: boolean;
}

/** a music ask approved on hold: its wishlist rows wait for a pick. */
export interface AwaitingMusicGroup extends Omit<MusicRequestGroup, 'status'> {
  status: 'awaiting_selection';
  approved_at?: string | null;
}

/** a book ask approved on hold. */
export interface AwaitingMedia extends MediaRequest {
  asin?: string;
}

/** a movie, show or episode approved on hold (the video side's queue). */
export interface AwaitingVideoTitle {
  id: number;
  kind: 'movie' | 'show' | 'episode';
  tmdb_id: number;
  title: string;
  year?: number | null;
  poster_url?: string | null;
  season_number?: number | null;
  episode_number?: number | null;
  approved_at?: string | null;
  requesters: string[];
  request_ids: number[];
  seasons: Array<{ season_number: number; episodes: number[] }>;
  downloading: boolean;
  /** an anime show's (the server's anime rule); absent from older servers */
  anime?: boolean;
}

export interface AwaitingQueue {
  music: AwaitingMusicGroup[];
  media: AwaitingMedia[];
  video: AwaitingVideoTitle[];
}

export interface MusicRequestCounts {
  pending: number;
  approved: number;
  available: number;
  declined: number;
  removed: number;
}

/** a member's request limit: asks per window, and how many are left. */
export interface RequestQuota {
  limit: number;
  days: number;
  used: number;
  remaining: number;
}

export interface MusicRequestListResponse {
  success: boolean;
  error?: string;
  pending: MusicRequestGroup[];
  history: MusicRequestRow[];
  pending_videos: MusicVideoRequest[];
  video_history: MusicVideoRequest[];
  pending_media?: MediaRequest[];
  media_history?: MediaRequest[];
  counts: Partial<MusicRequestCounts>;
  asks_first: boolean;
  quota?: Partial<RequestQuota> | null;
  acquisition?: Partial<AcquisitionModes>;
  /** is there an anime side (an anime library): anime gets its own setting */
  anime_side?: boolean;
  /** asks waiting for this viewer to pick a release */
  awaiting?: number;
}

export interface MusicRequestList {
  pending: MusicRequestGroup[];
  history: MusicRequestRow[];
  pendingVideos: MusicVideoRequest[];
  videoHistory: MusicVideoRequest[];
  pendingMedia?: MediaRequest[];
  mediaHistory?: MediaRequest[];
  counts: MusicRequestCounts;
  asksFirst: boolean;
  quota: RequestQuota | null;
  /** how approved requests download, per kind (#2199); every kind automatic when absent */
  acquisition?: AcquisitionModes;
  /** anime's row shows in the approval settings only with an anime side */
  animeSide?: boolean;
  awaiting?: number;
}

export interface MusicRequestBadgeCounts {
  pending: number;
  updates: number;
}

export const REQUEST_TAB_VALUES = [
  'pick',
  'waiting',
  'on-the-way',
  'available',
  'declined',
  'all',
] as const;
export type RequestTab = (typeof REQUEST_TAB_VALUES)[number];

export const requestSearchSchema = z.object({
  tab: z.enum(REQUEST_TAB_VALUES).default('waiting').catch('waiting'),
});

export type RequestsSearch = z.infer<typeof requestSearchSchema>;

/** one row on the page: a waiting group, a history row, or a video ask. */
export type RequestItem =
  | { source: 'pending'; status: 'pending'; group: MusicRequestGroup }
  | { source: 'history'; status: MusicRequestHistoryStatus; row: MusicRequestRow }
  | { source: 'video-pending'; status: 'pending'; video: MusicVideoRequest }
  | {
      source: 'video-history';
      status: MusicRequestHistoryStatus;
      video: MusicVideoRequest;
    }
  | { source: 'media-pending'; status: 'pending'; media: MediaRequest }
  | { source: 'media-history'; status: MusicRequestHistoryStatus; media: MediaRequest };
