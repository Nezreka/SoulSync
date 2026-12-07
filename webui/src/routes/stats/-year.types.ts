/**
 * Your Year in Listening — the payload of `GET /api/stats/year`.
 *
 * Mirrors `MusicDatabase.get_year_in_listening`. Every field the backend
 * always sends is required here; the ones it can legitimately leave null
 * (a leader for a silent month, a peak day on an empty install) are nullable
 * rather than optional, so a missing key is a contract break rather than
 * something the UI quietly papers over.
 */

export interface YearPeriod {
  start: string;
  end: string;
  label: string;
  months: number;
}

export interface YearTotals {
  plays: number;
  minutes: number;
  artists: number;
  albums: number;
  tracks: number;
  active_days: number;
}

export interface YearMonth {
  month: string;
  label: string;
  plays: number;
  minutes: number;
  top_artist: string | null;
}

/** Artist-shaped rows carry what `core/stats/enrich.py` attaches: artwork
 *  plus the id the surface needs to link through to artist detail. NOTE `id`
 *  is a TEXT column in `artists`, so it arrives as a string. */
export interface YearArtist {
  name: string;
  plays: number;
  months_on_top: number;
  image_url?: string | null;
  id?: string | number | null;
  global_listeners?: number | null;
  soul_id?: string | null;
  top_track?: string | null;
}

export interface YearAlbum {
  name: string;
  artist: string | null;
  plays: number;
  image_url?: string | null;
  id?: string | number | null;
  artist_id?: string | number | null;
}

export interface YearTrack {
  name: string;
  artist: string | null;
  album: string | null;
  plays: number;
  first_played: string | null;
  last_played: string | null;
  image_url?: string | null;
  id?: string | number | null;
  artist_id?: string | number | null;
}

export interface YearDiscovery {
  name: string;
  first_played: string | null;
  plays: number;
  image_url?: string | null;
  id?: string | number | null;
  soul_id?: string | null;
}

/** One day with music, for the calendar. */
export interface YearDay {
  date: string;
  plays: number;
  minutes: number;
}

export interface YearStreak {
  days: number;
  start: string | null;
  end: string | null;
}

export interface YearGenre {
  genre: string;
  plays: number;
  /** share of the plays the library could put a genre on, 0..1 */
  share: number;
}

export interface YearSprintEntry {
  name: string;
  monthly: number;
  cumulative: number;
}

export interface YearSprintMonth {
  month: string;
  label: string;
  entries: YearSprintEntry[];
}

export interface YearDecade {
  decade: number;
  label: string;
  plays: number;
  share: number;
}

export interface YearBookendTrack {
  name: string;
  artist: string;
  album: string;
  date: string | null;
}

export interface YearInListening {
  period: YearPeriod;
  has_data: boolean;
  totals: YearTotals;
  months: YearMonth[];
  top_artists: YearArtist[];
  top_albums: YearAlbum[];
  top_tracks: YearTrack[];
  discoveries: YearDiscovery[];
  peak_day: {
    date: string | null;
    plays: number;
    minutes?: number;
    top_artist?: string | null;
  };
  top_hour: { hour: number | null; plays: number };
  /** Optional: a year cached before these existed arrives without them, and
   *  their slides are simply left out until the worker rebuilds it. */
  days?: YearDay[];
  streak?: YearStreak;
  top_genres?: YearGenre[];
  /** 24 local-hour play counts (0..23), when computed by the updated backend. */
  hours?: number[];
  /** 7 weekday play counts (Mon=0..Sun=6), when computed by the updated backend. */
  weekdays?: number[];
  /** Month-by-month cumulative race data for top artists. */
  artist_sprint?: YearSprintMonth[];
  /** Release decade distribution from library album years. */
  decades?: YearDecade[];
  /** Play-weighted average release year for Listening Age. */
  release_year_avg?: number | null;
  /** First song played in this year window. */
  intro_track?: YearBookendTrack | null;
  /** Latest song played in this year window. */
  outro_track?: YearBookendTrack | null;
  cached?: boolean;
}

export interface YearInListeningPayload extends YearInListening {
  success: boolean;
  error?: string;
}

/** The kinds of slide the story can contain, in the order they can appear. */
export type YearSlideKind =
  | 'opening'
  | 'totals'
  | 'months'
  | 'artist-sprint'
  | 'top-artist'
  | 'artist-countdown'
  | 'trading-cards'
  | 'top-albums'
  | 'song-quiz'
  | 'top-track'
  | 'song-countdown'
  | 'top-genre'
  | 'listening-age'
  | 'discoveries'
  | 'streak'
  | 'busiest-day'
  | 'calendar'
  | 'when'
  | 'listening-place'
  | 'sound-status'
  | 'year-book'
  | 'persona'
  | 'receipt'
  | 'card';
