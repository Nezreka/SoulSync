import { t as i18nT } from '@/i18n';

/**
 * The video wishlist's server shapes, traced from api/video/wishlist.py
 * (query_wishlist, _annotate_live_state, _annotate_trouble) and
 * api/video/youtube.py (query_youtube_wishlist). Not guessed: every field here
 * is one those builders write.
 */

/**
 * The video tabs. Their URL values sit beside music and audiobooks. Anime is
 * a tab only while an anime library is usable (the counts carry `anime`);
 * TV then leaves anime out.
 */
export type VideoMedia = 'movies' | 'tv' | 'anime' | 'youtube';

export const VIDEO_MEDIA: readonly VideoMedia[] = ['movies', 'tv', 'anime', 'youtube'];

export function isVideoMedia(value: unknown): value is VideoMedia {
  return value === 'movies' || value === 'tv' || value === 'anime' || value === 'youtube';
}

/** The kind the list endpoint and the clear endpoint take for each tab. */
export const MEDIA_KIND: Record<VideoMedia, 'movie' | 'show' | 'anime' | 'youtube'> = {
  movies: 'movie',
  tv: 'show',
  anime: 'anime',
  youtube: 'youtube',
};

/** the tabs that list shows (grouped by show, season, episode) */
export function isShowMedia(media: VideoMedia): boolean {
  return media === 'tv' || media === 'anime';
}

/** What one source did on the row's last search (core: source_outcome). */
export interface VideoSourceOutcome {
  ran?: boolean;
  results?: number;
  accepted?: number;
  rejected?: number;
  reason?: string | null;
  samples?: {
    title?: string;
    accepted?: boolean;
    rejected?: string | null;
    quality?: string | null;
    source?: string | null;
    indexer?: string | null;
    seeders?: number | null;
  }[];
}

export interface VideoSearchSnapshot {
  chain?: string[];
  sources?: Record<string, VideoSourceOutcome>;
}

/** core.video.wishlist_evidence.row_trouble. null = the receipt can't say. */
export type VideoRowTrouble = 'unsearchable' | 'notfound' | 'awaiting' | 'refused' | null;

/** Fields every acquirable row carries: a movie, an episode, a YouTube video. */
export interface VideoWishRowBase {
  status?: string | null;
  /** an active download row exists for it (live state). */
  downloading?: boolean;
  /** owned below the profile's cutoff: the upgrade watch. */
  upgrade_from?: string | null;
  muted?: boolean;
  search_attempts?: number;
  last_search_at?: string | null;
  last_refusal?: string | null;
  last_refusal_quality?: string | null;
  search_snapshot?: VideoSearchSnapshot | null;
  trouble?: VideoRowTrouble;
  /** #2199: approved, held until someone picks the release by hand. */
  awaiting_selection?: boolean;
}

/** #2517: an approved request behind a wish (api/video/wishlist.py _annotate_requests). */
export interface VideoRequestLink {
  id: number;
  requester?: string | null;
  /** 'soulsync' | 'seerr' | … where it was asked. */
  source?: string | null;
  season_number?: number | null;
  episode_number?: number | null;
  /** held for a release pick. */
  held?: boolean;
}

/** #2517: what a card in everyone's view (or any card with a request) carries. */
export interface VideoWishWho {
  /** everyone's view: the profile ids whose wishlist has it. */
  wanted_by?: number[];
  wanted_by_names?: string[];
  /** approved requests that haven't arrived yet. */
  requests?: VideoRequestLink[];
}

export interface VideoMovieItem extends VideoWishRowBase, VideoWishWho {
  kind?: 'movie';
  tmdb_id: number;
  title: string;
  poster_url?: string | null;
  year?: number | string | null;
  library_id?: number | null;
  /** #2029: a second copy wanted in another library (null = the title's own row). */
  video_library_id?: number | null;
  video_library_name?: string | null;
}

export interface VideoEpisode extends VideoWishRowBase {
  episode_number: number;
  title?: string | null;
  still_url?: string | null;
  overview?: string | null;
  air_date?: string | null;
  /** YouTube only: the video id. */
  source_id?: string;
  /** YouTube only: deleted, private or members-only. */
  unavailable?: boolean;
}

export interface VideoSeason {
  season_number: number;
  /** YouTube only: the upload year (also season_number). */
  year?: number;
  poster_url?: string | null;
  episodes: VideoEpisode[];
}

/** A TV show, or a YouTube channel shaped like one (year = season, video = episode). */
export interface VideoShowItem extends VideoWishWho {
  kind?: 'show' | 'channel';
  source?: 'youtube';
  tmdb_id: number;
  /** YouTube only: the channel id. */
  youtube_id?: string;
  title: string;
  poster_url?: string | null;
  library_id?: number | null;
  year?: number | string | null;
  wanted: number;
  done: number;
  muted?: boolean;
  downloading_count?: number;
  upgrade_count?: number;
  seasons: VideoSeason[];
}

export interface VideoPagination {
  page: number;
  total_pages: number;
  total_count: number;
  has_prev: boolean;
  has_next: boolean;
}

export interface VideoWishlistCounts {
  movie?: number;
  show?: number;
  episode?: number;
  /** only while an anime library is usable; show / episode then leave anime out */
  anime?: number;
  anime_episode?: number;
  total?: number;
  channel?: number;
  video?: number;
}

export interface VideoWishlistResponse<T> {
  success?: boolean;
  /** #2517: the list is everyone's (asked for, and allowed). */
  everyone?: boolean;
  /** #2517: this profile may switch to everyone's (admins, moderators, see-all). */
  can_see_everyone?: boolean;
  counts?: VideoWishlistCounts;
  items?: T[];
  pagination?: VideoPagination;
  error?: string;
}

export type VideoSort = 'added' | 'oldest' | 'wanted' | 'title';

export const VIDEO_SORTS: { key: VideoSort; label: string }[] = [
  {
    key: 'added',
    get label() {
      return i18nT('wishlist.videoTypes.sortRecentlyAdded', { defaultValue: 'Recently added' });
    },
  },
  {
    key: 'oldest',
    get label() {
      return i18nT('wishlist.videoTypes.sortOldestFirst', { defaultValue: 'Oldest first' });
    },
  },
  {
    key: 'wanted',
    get label() {
      return i18nT('wishlist.common.mostWanted', { defaultValue: 'Most wanted' });
    },
  },
  {
    key: 'title',
    get label() {
      return i18nT('wishlist.common.sortAZ', { defaultValue: 'A–Z' });
    },
  },
];

/** The diagnostics drawer payload (GET /wishlist/diagnostics). */
export interface VideoDiagnostics {
  success?: boolean;
  row?: VideoWishRowBase & { search_attempts?: number };
  ids?: { tmdb_id?: number | null; tvdb_id?: number | null; imdb_id?: string | null };
  target_dir?: string | null;
  downloads?: { status?: string; progress?: number; release_title?: string }[];
}
