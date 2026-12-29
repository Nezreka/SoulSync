import type { CatalogEntry } from '../-lib/playlist-catalog';

/**
 * MetaSync Social (design-metasync-social.md §7): the wire shapes of
 * api/social.py, exactly as the backend contract names them. every string
 * here is another person's say-so and is shown as plain text only.
 */

export type SocialVisibility = 'public' | 'code_only' | 'friends_only';

/** your page of them, or else the key of the music around them (explore) */
export interface ArtistWay {
  artist_id?: number | null;
  image_url?: string | null;
  key?: string | null;
}

export interface TopArtist extends ArtistWay {
  mbid?: string;
  name: string;
  play_count: number;
  genres?: string[];
}

/** one period of the §3.1 stats_snapshot (v1 spec): a rolling summary, never a log */
export interface SnapshotPeriod {
  minutes?: number;
  play_count?: number;
  unique_artists?: number;
  top_artists?: TopArtist[];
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
}

/** Genre Lift & Obscurity, computed locally against the SIN baselines (§7.2) */
export interface GenreLiftEntry {
  genre: string;
  lift: number;
  plays?: number;
}

export interface BaselinesTelemetry {
  genre_lift?: GenreLiftEntry[];
  /** null: the baselines know none of your artists */
  obscurity_percentile?: number | null;
}

export interface SocialOverview {
  profile: OwnProfile | null;
  household: FriendCard[];
  friends: FriendCard[];
  incoming: PendingCard[];
  outgoing: PendingCard[];
  blocked?: PendingCard[];
  baselines_telemetry: BaselinesTelemetry | null;
  /** whose plays this profile's top plays are: its own, its own and those of
   * everybody without an account (the admin's), or everybody's (nothing is sent) */
  listening: 'own' | 'household' | 'shared';
  /** metasync is set up on this server */
  configured: boolean;
  /** why friends on other servers can't be shown right now */
  trouble: string | null;
}

/** the shape api/social.py actually sends (telemetry.taste_breakdown):
 * a combined score, per-period artist overlap + genre similarity as
 * 0..1 fractions, and the shared artist names */
export interface TasteBreakdown {
  score?: number;
  per_period?: {
    period_30d?: { artist_overlap?: number; genre_similarity?: number };
    period_6m?: { artist_overlap?: number; genre_similarity?: number };
  };
  shared_artists?: string[];
}

export interface RotationItem extends ArtistWay {
  name: string;
  play_count?: number;
  genres?: string[];
}

export interface SocialView {
  profile: FriendCard;
  taste_match: number | null;
  taste_breakdown: TasteBreakdown | null;
  in_their_rotation: RotationItem[];
  playlists: CatalogEntry[];
  /** your own page: how it stands with others */
  own?: {
    on_metasync: boolean;
    visibility: SocialVisibility;
    show_top_plays: boolean;
    show_playlists: boolean;
  };
}

/** saved here. sent: metasync has it too, else message says why not */
export interface SaveResult {
  ok: boolean;
  sent: boolean;
  message?: string;
  code?: string;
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
