import type { CatalogEntry } from '../-lib/playlist-catalog';
import type { PlaylistSong } from '../-player.api';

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

/** a song they play a lot, with your copy of it when you have one */
export interface TopSong extends Pick<
  PlaylistSong,
  'position' | 'title' | 'artist' | 'album' | 'duration_ms' | 'image_url' | 'track_id'
> {
  album_id: number | null;
  artist_id: number | null;
  unplayable: 'missing' | 'explicit' | null;
  play_count: number;
}

export interface TopAlbum {
  title: string;
  artist: string;
  play_count: number;
  /** your copy */
  album_id?: number | null;
  image_url?: string | null;
}

/** one period of the §3.1 stats_snapshot (v1 spec): a rolling summary, never a log */
export interface SnapshotPeriod {
  minutes?: number;
  play_count?: number;
  unique_artists?: number;
  top_artists?: TopArtist[];
  top_tracks?: TopSong[];
  top_genres?: { name: string; share: number }[];
}

export interface StatsSnapshot {
  period_30d?: SnapshotPeriod;
  period_6m?: SnapshotPeriod;
  top_albums?: TopAlbum[];
  computed_at?: string;
}

export interface SocialPresence {
  track_title: string;
  artist_name: string;
  album_name?: string;
  paused: boolean;
  duration_ms?: number;
  position_ms?: number;
  /** your copy of it (only on their page) */
  song?: TopSong | null;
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
  /** how their page is dressed (-looks.ts) */
  template_id?: string;
  accent?: string | null;
  /** in a search: this one is you */
  you?: boolean;
}

export interface FriendCard extends PublicCard {
  source: string;
  presence: SocialPresence | null;
  taste_match: number | null;
  stats_snapshot: StatsSnapshot | null;
  /** they have messages on */
  enc_public_key?: string | null;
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

export interface SharedArtist extends ArtistWay {
  name: string;
  mine: number;
  theirs: number;
}

export interface SocialView {
  profile: FriendCard;
  taste_match: number | null;
  taste_breakdown: TasteBreakdown | null;
  in_their_rotation: RotationItem[];
  playlists: CatalogEntry[];
  /** the artists you both play, with who plays them how much */
  shared?: SharedArtist[];
  shared_genres?: string[];
  /** the month they joined, 2026-12 */
  since?: string | null;
  /** your own page: how it stands with others */
  own?: {
    on_metasync: boolean;
    /** metasync doesn't have the look you picked (it may be too old for looks) */
    look_waits?: boolean;
    visibility: SocialVisibility;
    show_top_plays: boolean;
    show_playlists: boolean;
  };
}

/** saved here. sent: metasync has it too, else message says why not */
export interface SaveResult {
  ok: boolean;
  sent: boolean;
  /** everything but the look: metasync doesn't know looks yet */
  look_waits?: boolean;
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
  template_id: string;
  accent: string | null;
  visibility: SocialVisibility;
  show_now_playing: boolean;
  show_top_plays: boolean;
  show_playlists: boolean;
}
