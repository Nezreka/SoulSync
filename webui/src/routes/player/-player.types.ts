/** shapes the player reads. only the fields it uses are typed. */

// ── the player's own api ───────────────────────────────────────────────

export interface ProgressMeta {
  title?: string;
  subtitle?: string;
  artwork?: string;
  backdrop?: string;
  href?: string;
  parent_id?: string;
  parent_title?: string;
}

export interface ProgressRow {
  /** a friend's title (f3_movie): what it is there is `kind` */
  item_type: string;
  /** set on a friend's title, on this server's own rail */
  friend?: { id: number; name: string };
  kind?: string | null;
  item_id: string;
  position_seconds: number;
  duration_seconds: number | null;
  finished: boolean;
  meta: ProgressMeta | null;
  updated_at: string | null;
  /**
   * the server's pick by card shape (core/player/card_art.py, #2819): a wide
   * card takes landscape_url (the episode's still, else its show's backdrop;
   * a movie's backdrop), a tall one poster_url. null: there is none
   */
  landscape_url?: string | null;
  poster_url?: string | null;
  still_url?: string | null;
}

export interface CatalogMovie {
  id: number;
  title: string;
  year: number | null;
  runtime_seconds: number | null;
  content_rating: string | null;
  rating: number | null;
  genres: string[];
  added_at: string | null;
  has_poster: boolean;
  has_backdrop: boolean;
  studio: string | null;
  tmdb_id: number | null;
  /** the franchise tmdb files it under (a box set) */
  collection_id?: number | null;
  collection?: string | null;
  /** the library its files sit in (a title in no library folder is in the main one) */
  library_id?: number | null;
  /** where this profile is in it: 0 when not started or finished (api/player.py video-catalog) */
  position_seconds?: number;
  /** its length in seconds, for the bar */
  duration_seconds?: number | null;
  /** finished (false while a rewatch is part way) */
  watched?: boolean;
}

/** [episode id, season, episode, seconds, title] */
/** [id, season, episode, seconds, title, has_still (1/0, newer servers)] */
export type CatalogEpisode = [number, number, number, number | null, string, number?];

export interface CatalogShow {
  id: number;
  title: string;
  year: number | null;
  network: string | null;
  content_rating: string | null;
  rating: number | null;
  genres: string[];
  added_at: string | null;
  has_poster: boolean;
  has_backdrop: boolean;
  /** every owned episode */
  episode_count: number;
  /** a sample of the owned episodes, spread across the run, in airing order */
  episodes: CatalogEpisode[];
  tmdb_id: number | null;
  library_id?: number | null;
}

export interface CatalogRecentEpisode {
  id: number;
  show_id: number;
  show_title: string;
  season_number: number;
  episode_number: number;
  title: string | null;
  has_still: boolean;
  added_at: string | null;
  /** its length, for the guide's premiere slot */
  runtime_seconds?: number | null;
  /** the season's own poster, when it has one: home rows show it like plex */
  season_id?: number | null;
  has_season_poster?: boolean;
  /** the server's pick by card shape (#2819): still, else the show's backdrop; season, else show poster */
  landscape_url?: string | null;
  poster_url?: string | null;
  /** where this profile is in it: 0 when not started or finished (api/player.py video-catalog) */
  position_seconds?: number;
  /** its length in seconds, for the bar */
  duration_seconds?: number | null;
  /** finished (false while a rewatch is part way) */
  watched?: boolean;
}

export interface CatalogYoutube {
  /** the youtube video id */
  id: string;
  youtube_id: string;
  title: string;
  duration_seconds: number | null;
  published_at: string | null;
  thumbnail_url: string | null;
  channel_id: string | null;
  channel_title: string | null;
  added_at: string | null;
  /** the year's season poster soulsync wrote next to the download (api/player.py) */
  season_poster?: string | null;
  /** where this profile is in it, 0 when not started or finished (core/player/youtube.with_progress) */
  position_seconds?: number;
  watched?: boolean;
}

/**
 * a video library as the player lists it (core/player/libraries.py). one
 * with own_page has its own entry in the sidebar and its own page; the rest
 * are part of Movies / TV. a library hidden from this profile is never sent.
 */
export interface PlayerLibrary {
  id: number;
  /** home: clips from a camera or a phone (core/video/home_videos.py) */
  kind: 'movie' | 'show' | 'home';
  name: string;
  own_page: boolean;
  main: boolean;
  /** whether the guide schedules its titles (home libraries start off) */
  in_guide?: boolean;
  /** a 4K library: its name or a folder says so (home marks a 4K copy) */
  uhd?: boolean;
}

/** a home video the guide may schedule (only home libraries switched into the guide) */
export interface CatalogHome {
  id: number;
  title: string;
  duration_s: number | null;
  thumb_url: string | null;
  album: string;
  filmed_at: string | null;
}

export interface VideoCatalog {
  /** the libraries this profile can see (none sent by an older server) */
  libraries?: PlayerLibrary[];
  /** home videos in the guide's pool (guide=1 only) */
  home?: CatalogHome[];
  movies: CatalogMovie[];
  shows: CatalogShow[];
  recent_episodes: CatalogRecentEpisode[];
  youtube: CatalogYoutube[];
  kinds: { movies: boolean; shows: boolean; youtube: boolean };
  /** this profile's watched ids (core/player/watched_overlay.py); none from an older server */
  watched?: { movie: string[]; episode: string[]; youtube: string[] };
  /** this profile's part watched titles by kind and id; none from an older server */
  progress?: CatalogProgress;
}

/** a part watched title's place: the same fields a youtube video or a recent episode carries */
export interface CatalogPlace {
  position_seconds: number;
  duration_seconds: number | null;
  watched: boolean;
}

export type CatalogProgress = Partial<
  Record<'movie' | 'episode' | 'youtube', Record<string, CatalogPlace>>
>;

// ── music (library v2) ─────────────────────────────────────────────────

export interface Pagination {
  page: number;
  total_pages: number;
  total_count: number;
  has_next: boolean;
}

export interface LibArtist {
  id: number;
  name: string;
  image_url: string | null;
  remote_image_url?: string | null;
  genres?: string[];
  album_count?: number;
  track_count?: number;
  added_at?: string | null;
  friend?: LibFriend;
}

/** the friend a row of a list is at, when it isn't here (core/friends/merged.py) */
export interface LibFriend {
  id: number;
  name: string;
  online: boolean;
}

export interface LibAlbum {
  id: number;
  title: string;
  album_type?: string | null;
  year?: number | null;
  image_url: string | null;
  remote_image_url?: string | null;
  added_at?: string | null;
  artist_id?: number | null;
  artist_name?: string | null;
  track_count?: number;
  tracks_present?: number;
  friend?: LibFriend;
}

export interface LibRelease {
  id: number;
  title: string;
  album_type?: string | null;
  year?: number | null;
  release_date?: string | null;
  image_url: string | null;
  remote_image_url?: string | null;
  /** 'library' or 'discography' (a provider-only release) */
  origin?: string;
  tracks_present?: number;
  track_count?: number;
}

/** how far the list of an artist's releases that aren't in the library is
 *  (resolve=1). off: this profile only plays what is */
export interface ArtistListing {
  status: 'off' | 'pending' | 'ready';
}

export interface LibArtistDetail {
  id: number;
  name: string;
  image_url: string | null;
  remote_image_url?: string | null;
  summary?: string | null;
  /** the resolved bio and tags with their sources (core/library2/artist_about) */
  about?: { bio?: string | null; bio_source?: string | null; tags?: string[] } | null;
  style?: string | null;
  mood?: string | null;
  label?: string | null;
  genres?: string[];
  /** what MetaSync knows where the library knows nothing */
  from_network?: { genres?: string[] };
  album_count?: number;
  single_count?: number;
  albums?: LibRelease[];
  eps?: LibRelease[];
  singles?: LibRelease[];
  appears_on?: LibRelease[];
  /** what they have announced, soonest first */
  coming?: import('./-ui/music/favorites-api').ComingRelease[];
  listing?: ArtistListing;
}

export interface LibTrackFile {
  file_id?: number;
  format?: string | null;
  bitrate?: number | null;
  sample_rate?: number | null;
  bit_depth?: number | null;
  quality_tier?: string | null;
}

export interface LibTrack {
  id: number | null;
  title: string;
  track_number?: number | null;
  disc_number?: number | null;
  /** milliseconds */
  duration?: number | null;
  explicit?: boolean;
  is_missing?: boolean;
  file_status?: string | null;
  file_count?: number;
  server_track_id?: string | number | null;
  artists?: { id?: number; name: string }[] | string[];
  file?: LibTrackFile | null;
}

export interface LibAlbumDetail {
  id: number;
  /** the release's tracklist being fetched in the background (resolve=1) */
  tracklist_sync?: { status?: string | null } | null;
  title: string;
  album_type?: string | null;
  year?: number | null;
  release_date?: string | null;
  image_url: string | null;
  genres?: string[];
  label?: string | null;
  /** what MetaSync knows where the library knows nothing */
  from_network?: { genres?: string[]; label?: string };
  primary_artist?: { id: number; name: string } | null;
  tracks: LibTrack[];
  track_count?: number;
  tracks_present?: number;
}

export interface LibSong {
  id: number;
  title: string;
  artist_name?: string | null;
  album_title?: string | null;
  album_id?: number | null;
  duration?: number | null;
  album_thumb_url?: string | null;
  friend?: LibFriend;
}

// ── video detail ───────────────────────────────────────────────────────

export interface CastMember {
  name: string;
  character?: string | null;
  photo?: string | null;
  tmdb_id?: number | null;
}

/** this profile's place in a title you own */
export interface PersonWatch {
  state: 'watched' | 'started' | 'new';
  /** 0..1: how far into a movie, or the share of a show's episodes watched */
  progress: number;
  /** a file to play (a movie row can be a wish with no file) */
  playable?: boolean;
  episodes?: number;
  episodes_watched?: number;
}

export interface PersonCredit {
  kind: 'movie' | 'show';
  tmdb_id: number;
  title: string;
  year?: number | string | null;
  /** the release or first air date, yyyy-mm-dd */
  date?: string | null;
  role?: string | null;
  department?: string | null;
  /** every job on this title: an actor who also produced it has both */
  jobs?: { department: string; role?: string | null }[] | null;
  poster?: string | null;
  backdrop?: string | null;
  popularity?: number | null;
  /** tmdb's audience score, 0..10, and how many votes it stands on */
  rating?: number | null;
  votes?: number | null;
  episodes?: number | null;
  /** dated after today */
  upcoming?: boolean;
  /** the library title when you own it */
  library_id?: number | null;
  watch?: PersonWatch | null;
}

/** a title of theirs in your library, from the library's own credits */
export interface PersonTitle {
  kind: 'movie' | 'show';
  library_id: number;
  tmdb_id?: number | null;
  title: string;
  year?: number | string | null;
  rating?: number | null;
  poster?: string | null;
  roles?: string[];
  watch?: PersonWatch | null;
}

export interface PersonImage {
  thumb: string;
  full: string;
  /** a still knows the title it's from */
  kind?: 'movie' | 'show';
  tmdb_id?: number;
  title?: string | null;
}

export interface Person {
  name: string;
  biography?: string | null;
  birthday?: string | null;
  deathday?: string | null;
  place_of_birth?: string | null;
  known_for?: string | null;
  photo?: string | null;
  /** tmdb profile images, a small and a full copy of each */
  photos?: PersonImage[] | null;
  /** scenes and stills they're tagged in */
  stills?: PersonImage[] | null;
  /** imdb, wikipedia, socials: only the ones tmdb has */
  links?: { site: string; label: string; url: string }[] | null;
  also_known_as?: string[] | null;
  credits?: PersonCredit[];
  /** their owned titles this profile hasn't finished, started ones first */
  up_next?: PersonTitle[];
}

/** the page's local half: no tmdb call, so it's there first */
export interface PersonLibrary {
  name?: string | null;
  photo?: string | null;
  titles: PersonTitle[];
  up_next: PersonTitle[];
  collaborators: {
    tmdb_id: number;
    name: string;
    photo?: string | null;
    /** titles in your library they're both on */
    shared: number;
    job: string;
  }[];
  following: boolean;
  can_follow: boolean;
}

export interface VideoDetailBase {
  id: number;
  title: string;
  year?: number | null;
  overview?: string | null;
  tagline?: string | null;
  content_rating?: string | null;
  rating?: number | null;
  imdb_rating?: number | null;
  rt_rating?: number | null;
  metacritic?: number | null;
  trakt_rating?: number | null;
  awards?: string | null;
  status?: string | null;
  genres?: string[];
  runtime_minutes?: number | null;
  logo?: string | null;
  has_poster?: boolean;
  has_backdrop?: boolean;
  cast?: CastMember[];
  crew?: { name: string; job: string; tmdb_id?: number | null; photo?: string | null }[];
  studio?: string | null;
  subtitle_langs?: string[] | string | null;
  watched?: boolean | null;
  play_count?: number | null;
  imdb_id?: string | null;
  /** a scene during or after the credits */
  mediastinger?: string | boolean | null;
}

export interface MovieDetail extends VideoDetailBase {
  kind: 'movie';
  release_date?: string | null;
  digital_release_date?: string | null;
}

export interface DetailEpisode {
  id: number;
  episode_number: number;
  title?: string | null;
  overview?: string | null;
  air_date?: string | null;
  runtime_minutes?: number | null;
  has_still?: boolean;
  owned?: boolean;
  rating?: number | null;
  watched?: boolean | null;
  resolution?: string | null;
  versions?: number | null;
  /** a missing episode already asked for: its wishlist status ('wanted',
   *  'downloading', ...) or 'requested' while a request waits for approval.
   *  the server stamps it (any profile's wish: it's fetched for the house) */
  wanted?: string | null;
}

export interface DetailSeason {
  id: number;
  season_number: number;
  title?: string | null;
  has_poster?: boolean;
  episode_total?: number;
  episode_owned?: number;
  episodes: DetailEpisode[];
}

export interface ShowDetail extends VideoDetailBase {
  kind: 'show';
  network?: string | null;
  seasons?: DetailSeason[];
  season_count?: number;
  first_air_date?: string | null;
  last_air_date?: string | null;
  episode_total?: number | null;
  episode_owned?: number | null;
  /** season 0, apart from the two above (#3031) */
  special_total?: number;
  special_owned?: number;
  watched_episodes?: number | null;
  next_up?: {
    season_number: number;
    episode_number: number;
    title?: string | null;
    resume?: boolean;
    view_offset_ms?: number | null;
    runtime_minutes?: number | null;
  } | null;
}

export type PlayVerdict = 'yes' | 'maybe' | 'no';

export interface VideoFile {
  id: number;
  resolution?: string | null;
  resolution_label?: string | null;
  quality?: string | null;
  video_codec?: string | null;
  audio_codec?: string | null;
  audio_channels?: number | null;
  audio_languages?: string | null;
  subtitle_languages?: string | null;
  dynamic_range?: string | null;
  atmos?: boolean | number | null;
  size_bytes?: number | null;
  runtime_seconds?: number | null;
  release_source?: string | null;
  filename?: string | null;
  playable?: { verdict: PlayVerdict; reasons?: string[] } | null;
}

export interface MovieLibraryPayload {
  files?: VideoFile[];
  /** #2565: a stream folder's .strm or link for it, never where it points */
  stream?: { state: string; type: 'strm' | 'link'; error?: string | null } | null;
}

export interface ShowLibraryPayload {
  seasons?: {
    season_number: number;
    episodes: { id: number; episode_number: number; files?: VideoFile[] }[];
  }[];
}

// ── podcasts + audiobooks ──────────────────────────────────────────────

export interface PodcastSub {
  id: number;
  feed_url: string;
  title: string;
  author?: string | null;
  artwork_url?: string | null;
  episode_count?: number | null;
  description?: string | null;
}

export interface PodcastEpisode {
  guid?: string | null;
  title: string;
  enclosure_url?: string | null;
  pub_date?: string | null;
  duration_seconds?: number | null;
  description?: string | null;
  artwork_url?: string | null;
  season?: number | null;
  episode_number?: number | null;
  downloaded?: boolean;
}

export interface PodcastShow {
  title: string;
  author?: string | null;
  description?: string | null;
  artwork_url?: string | null;
  feed_url?: string | null;
  categories?: string[];
  episodes: PodcastEpisode[];
}

export interface OwnedBook {
  asin: string;
  title: string;
  author?: string | null;
  narrator?: string | null;
  series_title?: string | null;
  series_sequence?: string | number | null;
  runtime_minutes?: number | null;
  imported_at?: string | null;
  catalog_asin?: string | null;
  cover_url?: string | null;
}

export interface CatalogBook {
  asin: string;
  title: string;
  subtitle?: string | null;
  summary?: string | null;
  runtime_minutes?: number | null;
  cover_url?: string | null;
  cover_url_large?: string | null;
  authors?: ({ name: string } | string)[];
  narrators?: ({ name: string } | string)[];
  genres?: ({ name: string } | string)[];
  release_date?: string | null;
}

// ── profiles ───────────────────────────────────────────────────────────

export interface PlayerProfile {
  id: number;
  name: string;
  avatar_color?: string | null;
  avatar_url?: string | null;
  is_admin?: boolean;
  has_pin?: boolean;
  has_password?: boolean;
  disabled?: boolean;
}

// ── youtube ────────────────────────────────────────────────────────────

export interface YtChannel {
  id: string;
  title: string;
  handle?: string | null;
  avatar?: string | null;
  banner?: string | null;
  subscribers?: number | null;
  followed: boolean;
  video_count?: number;
  downloaded_count: number;
  latest_at?: string | null;
  /** how many of its videos this profile hasn't finished; none from an older server */
  unwatched_count?: number;
  description?: string | null;
}

export interface YtVideo {
  id: string;
  title: string;
  channel_id: string | null;
  channel_title: string | null;
  thumbnail: string;
  duration_seconds: number | null;
  published_at: string | null;
  views: number | null;
  downloaded: boolean;
  downloaded_at?: string | null;
  /** where this profile is in it, 0 when not started or finished; none from an older server */
  position_seconds?: number;
  watched?: boolean;
}

// ── tmdb extras (the video side's own: trailers, gallery, collection…) ─

export interface ExtraTitle {
  title: string;
  tmdb_id: number;
  kind: 'movie' | 'show';
  poster?: string | null;
  year?: string | number | null;
  /** the library title, when you own it */
  library_id?: number | null;
}

/** one tmdb review (core/video/enrichment/clients.py _parse_extras) */
export interface TitleReview {
  author: string;
  content: string;
  /** out of 10 */
  rating?: number | null;
  created?: string | null;
  avatar?: string | null;
}

export interface Extras {
  trailer?: { key: string; name?: string | null } | null;
  /** every review, newest first; `review` is the older single field */
  reviews?: TitleReview[];
  review?: TitleReview | null;
  videos?: { key: string; name?: string | null; type?: string | null }[];
  gallery?: {
    backdrops?: { thumb: string; full: string }[];
    posters?: { thumb: string; full: string }[];
  };
  keywords?: string[];
  recommendations?: ExtraTitle[];
  similar?: ExtraTitle[];
  collection?: {
    id: number;
    name?: string | null;
    poster?: string | null;
    items?: ExtraTitle[];
  } | null;
  facts?: { budget?: number; revenue?: number; original_language?: string; countries?: string[] };
  next_episode?: {
    season_number?: number | null;
    episode_number?: number | null;
    name?: string | null;
    air_date?: string | null;
  } | null;
}

// ── the social layer: reactions, moments, send to ─────────────────────

/** one of the 18 animated reactions (noto animated emoji) */
export interface SocialReaction {
  id: string;
  /** the noto asset name: /static/emoji/<codepoint>.json */
  codepoint: string;
  emoji: string;
  label: string;
}

export type SocialSee = 'everyone' | 'mine' | 'off';

export interface SocialPrefs {
  /** whose reactions show while watching */
  see: SocialSee;
  /** a sender hears when you watched what they sent */
  tell_sender: boolean;
  /** "rate it?" after finishing something */
  rate_prompt?: boolean;
}

export interface SocialHome {
  reactions: SocialReaction[];
  quick: string[];
  attribution: string;
  /** false for the guest: no social ui at all */
  enabled: boolean;
  /** a capped profile (a kid's) sends no note */
  capped: boolean;
  prefs: SocialPrefs;
  unseen?: number;
}

export interface MomentReaction {
  id: number;
  at: number;
  emoji: string;
  profile_id: number;
  name: string | null;
  avatar_color?: string | null;
  mine: boolean;
}

export interface MomentPeak {
  at: number;
  count: number;
  emoji: string;
}

export interface Moments {
  see: SocialSee;
  reactions: MomentReaction[];
  heat?: number[];
  peaks?: MomentPeak[];
  activity: { people: number; reactions: number; top: string[] };
  /** "3 people reacted", empty when quiet */
  line: string;
}

export interface SocialPerson {
  id: number;
  name: string | null;
  avatar_color?: string | null;
  avatar_url?: string | null;
  last_sent?: number | null;
}

export interface SocialWho {
  name?: string | null;
  avatar_color?: string | null;
  avatar_url?: string | null;
}

export interface Share {
  id: number;
  from_profile: number;
  to_profile: number;
  item_type: string;
  item_id: string;
  parent_id: string | null;
  title: string;
  subtitle: string | null;
  artwork: string | null;
  /** the moment it was sent from, in seconds */
  at: number | null;
  message: string;
  emoji: string | null;
  created_at: number;
  seen: boolean;
  opened: boolean;
  finished: boolean;
  finished_at: number | null;
  reply_emoji: string | null;
  reply_at: number | null;
  from: SocialWho;
  to: SocialWho;
  link: string;
}

/** what a send carries about the title */
export interface ShareItem {
  item_type: string;
  item_id: string;
  title: string;
  subtitle?: string | null;
  artwork?: string | null;
  parent_id?: string | null;
}
