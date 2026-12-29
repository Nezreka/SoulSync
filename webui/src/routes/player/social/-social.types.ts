/**
 * MetaSync Social (design-metasync-social.md §7): the wire shapes of
 * api/social.py, exactly as the backend contract names them. every string
 * here is another person's say-so and is shown as plain text only.
 */

export type SocialVisibility = 'public' | 'code_only' | 'friends_only';

/** one period of the §3.1 stats_snapshot (v1 spec): a rolling summary, never a log */
export interface SnapshotPeriod {
  minutes?: number;
  play_count?: number;
  unique_artists?: number;
  top_artists?: { mbid?: string; name: string; play_count: number; genres?: string[] }[];
  top_tracks?: {
    recording_mbid?: string;
    release_group_mbid?: string;
    title: string;
    artist: string;
    album?: string;
    duration_ms?: number;
    play_count: number;
  }[];
  top_genres?: { name: string; share: number }[];
}

export interface StatsSnapshot {
  period_30d?: SnapshotPeriod;
  period_6m?: SnapshotPeriod;
  top_albums?: { release_group_mbid?: string; title: string; artist: string; play_count: number }[];
  obscurity_score?: number;
  computed_at?: string;
}

export interface SocialPresence {
  track_title: string;
  artist_name: string;
  album_name?: string;
  paused: boolean;
  /** ISO string, or epoch seconds / milliseconds — the backend's clock, not ours */
  updated_at: string | number;
}

export interface SocialPlaylistRef {
  entry_key: string;
  name: string;
  track_count?: number;
  mode?: 'mirror' | 'stream';
}

export interface PublicCard {
  profile_id: string;
  handle: string;
  display_name: string;
  bio: string;
  avatar_data_url: string;
  avatar_color: string;
}

export interface FriendCard extends PublicCard {
  source: string;
  presence: SocialPresence | null;
  taste_match: number | null;
  stats_snapshot: StatsSnapshot | null;
  playlists: SocialPlaylistRef[];
}

export interface PendingCard {
  friendship_id: string;
  profile: PublicCard;
  created_at: string;
}

/** the signed-in profile's own social profile, as the overview returns it */
export interface OwnProfile extends PublicCard {
  enabled: boolean;
  friend_code: string;
  visibility: SocialVisibility;
  show_now_playing: boolean;
  show_top_plays: boolean;
  show_playlists: boolean;
  stats_snapshot?: StatsSnapshot | null;
}

/** Genre Lift & Obscurity, computed locally against the SIN baselines (§7.2) */
export interface GenreLiftEntry {
  genre: string;
  lift: number;
  plays?: number;
  share?: number;
  baseline_share?: number;
}

export interface BaselinesTelemetry {
  week?: string;
  genre_lift?: GenreLiftEntry[];
  obscurity_percentile?: number;
  obscurity_score?: number;
  obscurity?: { percentile?: number; score?: number; label?: string } | null;
}

export interface SocialOverview {
  profile: OwnProfile | null;
  household: FriendCard[];
  friends: FriendCard[];
  incoming: PendingCard[];
  outgoing: PendingCard[];
  baselines_telemetry: BaselinesTelemetry | null;
}

/** the parts of a % Taste Match, however the backend breaks them down */
export interface TasteBreakdown {
  artists?: number;
  genres?: number;
  tracks?: number;
  period_30d?: number;
  period_6m?: number;
  shared_artists?: string[];
  shared_genres?: string[];
  [key: string]: unknown;
}

export interface RotationItem {
  name?: string;
  title?: string;
  artist?: string;
  play_count?: number;
  genres?: string[];
}

export interface SocialView {
  profile: FriendCard;
  taste_match: number | null;
  taste_breakdown: TasteBreakdown | null;
  in_their_rotation: RotationItem[];
  playlists: SocialPlaylistRef[];
}

export interface BlendResult {
  ok: boolean;
  playlist_id: number;
  name: string;
  track_count: number;
  owned_count: number;
  missing_count: number;
}

export interface ProfileSaveBody {
  profile_id: number;
  enabled: boolean;
  handle: string;
  display_name: string;
  bio: string;
  avatar_data_url: string;
  avatar_color: string;
  visibility: SocialVisibility;
  show_now_playing: boolean;
  show_top_plays: boolean;
  show_playlists: boolean;
}
