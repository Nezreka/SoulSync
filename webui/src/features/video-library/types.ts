/**
 * the "your library" tab's payload: GET /api/video/detail/<kind>/<id>/library
 * (core/video/library_manage.py). paths are null for a profile that isn't an
 * admin; the facts are not.
 */

export type TitleKind = 'movie' | 'show';

export interface PlayVerdict {
  verdict: 'yes' | 'maybe' | 'no';
  reasons: string[];
}

export interface SubtitleTrack {
  language: string;
  hi: boolean;
  forced: boolean;
}

export interface LeavingInfo {
  leaves_at: number;
  action: 'recycle' | 'unmonitor' | 'unwish';
  rule: string | null;
}

export interface LibraryFile {
  id: number;
  path: string | null;
  filename: string;
  root: string | null;
  size_bytes: number;
  resolution: string | null;
  resolution_label: string;
  quality: string | null;
  video_codec: string | null;
  audio_codec: string | null;
  audio_channels: number | null;
  dynamic_range: string | null;
  atmos: boolean;
  /** "Director's Cut", "Extended": read off the file name by soulsync's folder scan */
  edition?: string | null;
  /** the file's audio languages ('ja', 'en'); null until soulsync has read them */
  audio_languages?: string[] | null;
  /** its embedded subtitle tracks' languages, same shape */
  subtitle_languages?: string[] | null;
  release_source: string | null;
  runtime_seconds: number | null;
  added_at: string | null;
  aspect: string | null;
  playable: PlayVerdict;
  /** only present once the disk was asked (a movie, or the open season). */
  reachable?: boolean;
  local_path?: string | null;
  /** null when soulsync can't see the folder; [] when it can and there are none. */
  subtitles?: SubtitleTrack[] | null;
  naming?: {
    expected?: string;
    expected_name?: string;
    conforms: boolean;
    /** both paths under the library folder, and which part a rename changes (#2658) */
    current_rel?: string;
    expected_rel?: string;
    change?: 'none' | 'folder' | 'name' | 'both' | 'case';
  } | null;
  best?: boolean;
  below_cutoff?: boolean;
  /** the profile's audio languages when this file has none of them (#2366) */
  language_miss?: string[] | null;
  /** the download that landed this file; absent for one soulsync didn't fetch */
  source?: FileSource;
  /** the video library this file sits in, by its folder (#2501); null in none */
  library_id?: number | null;
  library?: string | null;
}

export interface FileSource {
  release: string | null;
  via: string | null;
  indexer: string | null;
  at: string | null;
}

/** copies beyond the best one of each movie or episode */
export interface ExtraCopies {
  titles: number;
  files: number;
  size_bytes: number;
}

export interface ShowFolder {
  path: string | null;
  files: number;
  size_bytes?: number;
  /** the drive or share the folder is on */
  root?: string | null;
  name?: string;
  /** the fullest folder: where the rest would be brought */
  main?: boolean;
}

export interface Identity {
  tmdb_id: number | null;
  imdb_id: string | null;
  tvdb_id: number | null;
  match_status: string | null;
  /** the user fixed the match: ids are locked against scans. */
  fixed: boolean;
  manual_link: number | null;
  server: string | null;
}

export interface QualityBlock {
  profile_id: number | null;
  profile_name: string;
  cutoff_label: string;
  meets?: boolean;
  reasons?: { ok: boolean; text: string }[];
  below_cutoff?: number;
}

/** a trailer, featurette or deleted scene in the title's own folder */
export interface Extra {
  key: string;
  kind: string;
  name: string;
  filename: string;
  size_bytes: number | null;
  /** a show's extra: the special (season 0 episode) it looks like, by title (#2857) */
  special?: number | null;
}

export interface MovieLibrary {
  kind: 'movie';
  id: number;
  title: string;
  year: number | null;
  identity: Identity;
  summary: {
    files: number;
    size_bytes: number;
    watched: boolean;
    play_count: number | null;
    last_viewed_at: string | null;
    monitored: boolean;
    added_at: string | null;
  };
  quality: QualityBlock;
  copies: { count: number; roots: string[]; spans_drives: boolean; same_resolution: boolean };
  extra_copies?: ExtraCopies;
  files: LibraryFile[];
  /** every video library its files sit in (#2501): a 1080p file in Movies and
   * a 4K one in Movies 4K puts the movie in both */
  libraries?: { id: number; name: string }[];
  extras?: Extra[];
  /** the padlock: automation leaves this title and its files alone */
  locked?: boolean;
  recycle: boolean;
  /** on the Leaving Soon list (#2503): when it leaves (epoch seconds), and how */
  leaving?: LeavingInfo | null;
  can_manage: boolean;
}

export interface LibraryEpisode {
  id: number;
  episode_number: number;
  title: string | null;
  air_date: string | null;
  has_file: boolean;
  monitored: boolean;
  watched: boolean;
  aired: boolean;
  has_still?: boolean;
  runtime_minutes?: number | null;
  files: LibraryFile[];
}

export interface LibrarySeason {
  /** the season's own row, for its poster; absent on a show with no season rows */
  id?: number | null;
  has_poster?: boolean;
  extra_copies?: ExtraCopies;
  season_number: number;
  title: string;
  owned: number;
  total: number;
  /** aired, no file and monitored: what SoulSync hunts (#2177) */
  missing: number;
  /** aired, no file, nobody hunting it */
  missing_unmonitored?: number;
  upcoming: number;
  size_bytes: number;
  monitored: boolean;
  below_cutoff: number;
  res_mix: { label: string; count: number }[];
  episodes: LibraryEpisode[];
}

export interface ShowLibrary {
  kind: 'show';
  id: number;
  title: string;
  year: number | null;
  identity: Identity;
  extras?: Extra[];
  summary: {
    owned: number;
    total: number;
    /** aired, no file and monitored: what SoulSync hunts (#2177) */
    missing: number;
    /** aired, no file, nobody hunting it */
    missing_unmonitored?: number;
    upcoming: number;
    specials_owned: number;
    files: number;
    size_bytes: number;
    res_mix: { label: string; count: number }[];
    roots: string[];
    folders: ShowFolder[];
    seasons?: number;
    watched_episodes: number;
    series_type: string | null;
    monitored: boolean;
  };
  quality: QualityBlock;
  extra_copies?: ExtraCopies;
  seasons: LibrarySeason[];
  detail_season: number | null;
  /** the padlock: automation leaves this title and its files alone */
  locked?: boolean;
  recycle: boolean;
  /** on the Leaving Soon list (#2503): when it leaves (epoch seconds), and how */
  leaving?: LeavingInfo | null;
  can_manage: boolean;
}

export type TitleLibrary = MovieLibrary | ShowLibrary;

export interface MatchCandidate {
  id: number;
  title: string;
  year: number | null;
  overview: string;
  poster_url: string | null;
}

/* ── the page's own episode list (video-detail.js hands these over) ───────── */

/** one episode as the page's payload carries it: a library row or a TMDB one */
export interface PageEpisode {
  id?: number | null;
  episode_number: number;
  title?: string | null;
  overview?: string | null;
  air_date?: string | null;
  runtime_minutes?: number | null;
  owned?: boolean;
  watched?: boolean;
  view_offset_ms?: number | null;
  resolution?: string | null;
  rating?: number | null;
  has_still?: boolean;
  still_url?: string | null;
  added_at?: string | null;
  versions?: number | null;
}

export interface PageSeason {
  id?: number | null;
  season_number: number;
  episodes: PageEpisode[];
  episode_monitored?: number | null;
}

/** a grab in flight for one episode, from the page's download poller */
export interface EpisodeDownload {
  status?: string;
  progress?: number;
}

export interface EpisodeListProps {
  show: {
    /** the library row id, or the tmdb id on a preview page */
    id: number;
    title: string;
    year?: number | null;
    posterUrl?: string | null;
    tmdbId: number | null;
    /** a title in the library, or a TMDB preview of one that is not */
    source: 'library' | 'tmdb';
    /** the page's anime mark (is_anime): an episode ask goes by anime's mode */
    anime?: boolean;
  };
  season: PageSeason;
  missingOnly: boolean;
  nextUp: { season_number: number; episode_number: number } | null;
  /** this profile may grab and wishlist */
  canDownload: boolean;
  /** the grab engine is loaded */
  canGrab: boolean;
  /** live grabs, keyed "season_episode" */
  downloads: Record<string, EpisodeDownload>;
  /** grabs that finished while the page was open, same keys */
  finished: Record<string, unknown>;
}
