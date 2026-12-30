import type { ResponsePromise } from 'ky';

import { infiniteQueryOptions, queryOptions } from '@tanstack/react-query';

import type { FilesDeleted } from '@/features/playlists/files-too';
import type { PlaylistFolder } from '@/features/playlists/folders';
import type { SourceProblem } from '@/features/playlists/source-problem';

import { apiClient, readJson, refusalText } from '@/app/api-client';
import { appURL } from '@/platform/url-base';

import type { Chapter, PlayItem } from './-engine/types';
import type { HomeLayout, LayoutCatalog } from './-lib/home-layout';
import type { ServerPremiere } from './-lib/premieres';
import type { ServerResume } from './-lib/rails';
import type {
  CatalogBook,
  PlayerLibrary,
  Extras,
  ExtraTitle,
  LibAlbum,
  LibAlbumDetail,
  LibArtist,
  LibArtistDetail,
  LibSong,
  MovieDetail,
  MovieLibraryPayload,
  OwnedBook,
  Moments,
  Pagination,
  PlayerProfile,
  Share,
  ShareItem,
  SocialHome,
  SocialPerson,
  SocialPrefs,
  Person,
  PersonLibrary,
  PodcastShow,
  PodcastSub,
  ProgressMeta,
  ProgressRow,
  ShowDetail,
  ShowLibraryPayload,
  VideoCatalog,
  YtChannel,
  YtVideo,
} from './-player.types';

import { decodeCatalog, type CatalogWire } from './-lib/catalog';
import { albumName } from './-lib/music';
import { asRoomPlayer, roomPlayer } from './-lib/room-player';
import { setGuideClock } from './-lib/schedule';

const MINUTE = 60_000;

/** home's rows: the next visit starts with the last answer (app/kept-answers.ts) */
const KEEP = { keep: true } as const;

// ── progress (the player's own store) ──────────────────────────────────

/** the name Settings picks to show (#2367). the player only shows a title,
 *  it never searches with one, so the detail's title is that name here */
function shownTitle<T extends { title?: string | null; display_title?: string | null }>(d: T): T {
  return d && d.display_title ? { ...d, title: d.display_title } : d;
}

export const continueQuery = (itemTypes: string[] = []) =>
  queryOptions({
    queryKey: ['player', 'continue', itemTypes.join(',')],
    queryFn: async () => {
      const body = await readJson<{ items?: ProgressRow[] }>(
        apiClient.get('player/continue', {
          // with what you're part way through at a friend's: a card opens it there
          searchParams: itemTypes.length
            ? { item_type: itemTypes.join(','), limit: 30, friends: 1 }
            : { limit: 30, friends: 1 },
        }),
      );
      return body.items ?? [];
    },
    staleTime: 30_000,
    meta: KEEP,
  });

export async function removeProgress(itemType: string, itemId: string): Promise<void> {
  const result = await apiClient
    .delete('player/progress', {
      searchParams: { item_type: itemType, item_id: itemId, dismiss: '1' },
    })
    .json<{ removed: boolean }>();
  if (!result.removed) throw new Error("Couldn't remove it from the row");
}

export async function finishProgress(
  itemType: string,
  itemId: string,
  meta?: ProgressMeta | null,
): Promise<ProgressRow | null> {
  const body = await apiClient
    .post('player/progress/finish', { json: { item_type: itemType, item_id: itemId, meta } })
    .json<{ progress?: ProgressRow }>();
  return body.progress ?? null;
}

/** watched or not, one id or many of a kind. youtube_channel marks every
 *  video of a channel (the server knows them all, past the page's cap) */
export async function markWatched(
  itemType: string,
  ids: string | string[],
  watched: boolean,
): Promise<number> {
  const list = Array.isArray(ids) ? ids : [ids];
  const body = await apiClient
    .post('player/watched', {
      json: { item_type: itemType, item_id: list[0], item_ids: list, watched },
    })
    .json<{ count?: number }>();
  return body.count ?? list.length;
}

export const progressLookupQuery = (itemType: string, itemIds: string[]) =>
  queryOptions({
    queryKey: ['player', 'progress', itemType, itemIds.join(',')],
    queryFn: async () => {
      if (!itemIds.length) return {} as Record<string, ProgressRow>;
      const body = await apiClient
        .post('player/progress/lookup', {
          json: { item_type: itemType, item_ids: itemIds.slice(0, 500) },
        })
        .json<{ progress?: Record<string, ProgressRow> }>();
      return body.progress ?? {};
    },
    staleTime: 30_000,
  });

export const videoCatalogQuery = () =>
  queryOptions({
    queryKey: ['player', 'video-catalog'],
    queryFn: async (): Promise<VideoCatalog> =>
      decodeCatalog(await apiClient.get('player/video-catalog').json<CatalogWire>()),
    staleTime: 30_000,
    refetchInterval: 60_000,
    refetchOnWindowFocus: true,
    meta: KEEP,
  });

/**
 * the Live Guide's pool: the catalog as it was the first time anyone asked
 * today (core/player/guide_day.py). every device (this, the android app)
 * schedules channels from it, so a download mid-day doesn't re-seed the
 * shared timeline. browsing and the home rails keep videoCatalogQuery
 */
export const guideCatalogQuery = () =>
  queryOptions({
    queryKey: ['player', 'video-catalog', 'guide'],
    queryFn: async (): Promise<VideoCatalog> => {
      const wire = await apiClient
        .get('player/video-catalog', { searchParams: { guide: '1' } })
        .json<CatalogWire>();
      // before anything is scheduled from this pool: days are counted on
      // the server's clock, so every device lays out the same guide
      if (wire.clock) setGuideClock(wire.clock);
      return decodeCatalog(wire);
    },
    // it only changes once a day; a check now and then catches the new day
    staleTime: 10 * 60_000,
    refetchInterval: 15 * 60_000,
  });

/** visiting a friend: the kinds they share that this profile may see */
export const sharedHereQuery = () =>
  queryOptions({
    queryKey: ['player', 'shared-here'],
    queryFn: () =>
      apiClient.get('player/shared').json<{ movies: boolean; tv: boolean; music: boolean }>(),
    staleTime: 5 * MINUTE,
    retry: 1,
  });

// ── music (library v2) ─────────────────────────────────────────────────

export const artistsQuery = (opts: {
  friends?: '1';
  page?: number;
  limit?: number;
  sort?: string;
  search?: string;
  /** a to z, or # for whatever starts with something else */
  letter?: string;
}) =>
  queryOptions({
    queryKey: ['player', 'music', 'artists', opts],
    queryFn: () =>
      apiClient
        .get('library/v2/artists', {
          searchParams: {
            page: opts.page ?? 1,
            limit: opts.limit ?? 120,
            sort: opts.sort ?? 'name',
            ...(opts.search ? { search: opts.search } : {}),
            ...(opts.friends ? { friends: opts.friends } : {}),
            ...(opts.letter ? { letter: opts.letter } : {}),
          },
        })
        .json<{ artists?: LibArtist[]; pagination?: Pagination }>(),
    staleTime: 2 * MINUTE,
  });

export const albumsQuery = (opts: {
  friends?: '1';
  page?: number;
  limit?: number;
  sort?: string;
  search?: string;
  genre?: string;
  label?: string;
  letter?: string;
}) =>
  queryOptions({
    queryKey: ['player', 'music', 'albums', opts],
    queryFn: () =>
      apiClient
        .get('library/v2/albums', {
          searchParams: {
            page: opts.page ?? 1,
            limit: opts.limit ?? 120,
            sort: opts.sort ?? 'added',
            ...(opts.search ? { search: opts.search } : {}),
            ...(opts.friends ? { friends: opts.friends } : {}),
            ...(opts.genre ? { genre: opts.genre } : {}),
            ...(opts.label ? { label: opts.label } : {}),
            ...(opts.letter ? { letter: opts.letter } : {}),
          },
        })
        .json<{ albums?: LibAlbum[]; pagination?: Pagination }>()
        .then((res) => ({
          ...res,
          albums: res.albums?.map((a) => ({ ...a, title: albumName(a.title) })),
        })),
    staleTime: 2 * MINUTE,
  });

/** home's Recently Added Music: the newest albums you own off the added
 *  index (the album list sorted by added took 17s cold on a big library) */
export const recentAlbumsQuery = (limit = 50) =>
  queryOptions({
    queryKey: ['player', 'music', 'recent-albums', limit],
    queryFn: () =>
      apiClient
        .get('library/v2/recent-albums', { searchParams: { limit } })
        .json<{ albums?: LibAlbum[] }>(),
    staleTime: 2 * MINUTE,
    meta: KEEP,
  });

export const songsQuery = (opts: {
  friends?: '1';
  page?: number;
  limit?: number;
  sort?: string;
  search?: string;
}) =>
  queryOptions({
    queryKey: ['player', 'music', 'songs', opts],
    queryFn: () =>
      apiClient
        .get('library/v2/songs', {
          searchParams: {
            page: opts.page ?? 1,
            limit: opts.limit ?? 100,
            sort: opts.sort ?? 'title',
            ...(opts.search ? { search: opts.search } : {}),
            ...(opts.friends ? { friends: opts.friends } : {}),
          },
        })
        .json<{ songs?: LibSong[]; pagination?: Pagination }>(),
    staleTime: 5 * MINUTE,
  });

/** the same songs from all over the library for a seed: the guide's music channel
 *  for a day (core/player/guide/assembly.py music_pool_path asks the same way) */
export const seededSongsQuery = (seed: string, count: number) =>
  queryOptions({
    queryKey: ['player', 'music', 'songs', 'seeded', seed, count],
    queryFn: () =>
      apiClient
        .get('library/v2/songs/shuffle', { searchParams: { count, seed, view: 'guide' } })
        .json<{
          songs?: Pick<LibSong, 'id' | 'title' | 'artist_name' | 'duration' | 'album_id'>[];
        }>(),
    staleTime: 30 * MINUTE,
  });

export const artistQuery = (id: number) =>
  queryOptions({
    queryKey: ['player', 'music', 'artist', id],
    queryFn: async () =>
      (await apiClient.get(`library/v2/artists/${id}`).json<{ artist?: LibArtistDetail }>())
        .artist ?? null,
    staleTime: 2 * MINUTE,
  });

/** an artist's own page: with the releases that aren't in the library, when
 *  this profile plays those. the server fetches the list in the background */
export const artistPageQuery = (id: number) =>
  queryOptions({
    queryKey: ['player', 'music', 'artist', id, 'page'],
    queryFn: async () =>
      (
        await apiClient
          .get(`library/v2/artists/${id}`, { searchParams: { resolve: 1 } })
          .json<{ artist?: LibArtistDetail }>()
      ).artist ?? null,
    staleTime: 2 * MINUTE,
    refetchInterval: (query) => (query.state.data?.listing?.status === 'pending' ? 2000 : false),
  });

export const albumQuery = (id: number) =>
  queryOptions({
    queryKey: ['player', 'music', 'album', id],
    // resolve=1: the server fetches the release's real tracklist in the
    // background (the manager's album page does the same), so missing songs
    // get their names; the page asks again until it lands
    queryFn: async () => {
      const album = (
        await apiClient.get(`library/v2/albums/${id}?resolve=1`).json<{ album?: LibAlbumDetail }>()
      ).album;
      return album ? { ...album, title: albumName(album.title) } : null;
    },
    staleTime: 2 * MINUTE,
    refetchInterval: (query) =>
      query.state.data?.tracklist_sync?.status === 'pending' ? 2000 : false,
  });

// ── playlists (music): yours and mirrored ─────────────────────────────

export interface PlaylistSummary {
  id: number;
  name: string;
  description: string | null;
  /** yours: you made it (editable); mirrored: from spotify, deezer and the rest */
  kind: 'yours' | 'mirrored';
  /** fills itself from your library by rules: yours, but the rules pick the songs */
  smart?: boolean;
  liked: boolean;
  source: string | null;
  owner: string | null;
  track_count: number;
  image_url: string | null;
  cover_tiles: string[];
  updated_at: string | null;
  /** yours, or shared with you by someone else: what you may do on it */
  role?: 'owner' | 'editor' | 'viewer';
  /** shared with you: whose it is */
  shared_by?: string | null;
  /** why its service won't hand it over any more */
  source_problem?: SourceProblem | null;
  /** its songs stay out of the library until one is added */
  kept_apart?: boolean;
  /** you pinned it: it leads your lists */
  pinned?: boolean;
  /** its place among the pinned ones, or in the order you dragged; null: none yet */
  position?: number | null;
  /** the folder you put it in; null: none */
  folder_id?: number | null;
}

export interface PlaylistSong {
  /** 1-based, in order: what remove and reorder take */
  position: number;
  /** which song it is, with its position: what the batch edit takes */
  key?: string | null;
  title: string;
  artist: string;
  album: string;
  album_id: number | null;
  artist_id: number | null;
  duration_ms: number;
  image_url: string | null;
  added_at: string | null;
  /** the library track it plays; null: not in your library, or hidden from this profile */
  track_id: number | null;
  /** why it can't play: hidden as explicit for this profile, or not in the library */
  unplayable?: 'explicit' | 'missing' | null;
  /** it isn't here and plays from this friend (core/friends/merged.py) */
  friend?: { id: number; name: string; song: number; album_id: number };
  /** it plays from this server and is kept out of the library (core/playlists/apart.py) */
  apart?: number;
}

export interface PlaylistDetail extends PlaylistSummary {
  songs: PlaylistSong[];
  /** this profile hides explicit music */
  hides_explicit?: boolean;
  duration_ms: number;
  playable_count: number;
}

export const playlistsQuery = () =>
  queryOptions({
    queryKey: ['player', 'playlists'],
    queryFn: async () => {
      const body = await apiClient.get('player/playlists').json<{
        yours?: PlaylistSummary[];
        mirrored?: PlaylistSummary[];
        folders?: PlaylistFolder[];
      }>();
      return {
        yours: body.yours ?? [],
        mirrored: body.mirrored ?? [],
        // an older server has none
        folders: body.folders ?? [],
      };
    },
    staleTime: 2 * MINUTE,
    meta: KEEP,
  });

export const playlistQuery = (id: number) =>
  queryOptions({
    queryKey: ['player', 'playlist', id],
    queryFn: async () =>
      (await apiClient.get(`player/playlists/${id}`).json<{ playlist: PlaylistDetail }>()).playlist,
    staleTime: MINUTE,
  });

// ── discovery playlists: soulsync's own (flow, daily mixes, fresh tape…) ──

/** a shelf as the server names it: made, sounds, fresh, picks, people… */
export type DiscoverSection = string;

export interface DiscoverCard {
  /** stable, url-safe: "flow", "daily-2", "lb-12" */
  key: string;
  name: string;
  blurb: string;
  section: DiscoverSection;
  /** every song is in the library */
  owned: boolean;
  track_count: number | null;
  cover_tiles: string[];
  updated_at: string | null;
}

export interface DiscoverSong extends Omit<PlaylistSong, 'added_at' | 'artist_id'> {
  artist_id: number | null;
  /** already on this profile's wishlist */
  wanted: boolean;
}

export interface DiscoverDetail extends DiscoverCard {
  songs: DiscoverSong[];
  playable_count: number;
  hides_explicit: boolean;
  /** who a card of explore is about: yours, and the way on from the others */
  artists?: {
    name: string;
    artist_id: number | null;
    image_url: string | null;
    /** the card of the artists around this one */
    key: string | null;
  }[];
}

export const discoverPlaylistsQuery = () =>
  queryOptions({
    queryKey: ['player', 'discover-playlists'],
    queryFn: async () => {
      const res = await apiClient.get('player/discover-playlists', { throwHttpErrors: false });
      // discover turned off for this profile: none, quietly
      if (res.status === 403) return [];
      if (!res.ok) throw new Error(`discover playlists: ${res.status}`);
      const body = await res.json<{
        sections?: { id: DiscoverSection; label: string; playlists: DiscoverCard[] }[];
      }>();
      return body.sections ?? [];
    },
    staleTime: 5 * MINUTE,
    meta: KEEP,
  });

export const discoverPlaylistQuery = (key: string) =>
  queryOptions({
    queryKey: ['player', 'discover-playlist', key],
    queryFn: async () =>
      (
        await apiClient
          .get(`player/discover-playlists/${encodeURIComponent(key)}`)
          .json<{ playlist: DiscoverDetail }>()
      ).playlist,
    staleTime: MINUTE,
  });

/** the songs you don't have, onto your wishlist: soulsync gets them, then they play */
export async function getDiscoverSongs(key: string, positions?: number[]) {
  return apiClient
    .post(`player/discover-playlists/${encodeURIComponent(key)}/get`, {
      json: positions ? { positions } : {},
    })
    .json<{ added: number; already: number; skipped: number }>();
}

/** a song as the playlist routes take it: by name, with its library track */
export interface SongRef {
  title: string;
  artist: string;
  album?: string | null;
  duration_ms?: number | null;
  lib2_track_id?: number | null;
}

function songBody(songs: SongRef[]) {
  return songs.map((x) => ({
    title: x.title,
    artist: x.artist,
    album: x.album ?? undefined,
    duration_ms: x.duration_ms ?? undefined,
    ...(x.lib2_track_id ? { lib2_track_id: x.lib2_track_id } : {}),
  }));
}

/** your playlists: every edit the manager's playlists page has */
export const playlistEdits = {
  create: async (name: string, songs: SongRef[] = []) =>
    apiClient
      .post('user-playlists', {
        json: { name, ...(songs.length ? { tracks: songBody(songs) } : {}) },
      })
      .json<{ id: number; added?: number }>(),
  add: async (id: number, songs: SongRef[], allowDuplicates = false) =>
    apiClient
      .post(`user-playlists/${id}/tracks`, {
        json: { tracks: songBody(songs), allow_duplicates: allowDuplicates },
      })
      .json<{ added: number; duplicates: unknown[]; track_count: number }>(),
  /** untick in the picker: these songs, wherever they are in it */
  removeSongs: async (id: number, songs: SongRef[]) =>
    apiClient
      .post(`user-playlists/${id}/tracks/remove`, { json: { tracks: songBody(songs) } })
      .json(),
  removeAt: async (id: number, position: number) =>
    apiClient.delete(`user-playlists/${id}/tracks/${position}`).json(),
  reorder: async (id: number, order: number[]) =>
    apiClient.put(`user-playlists/${id}/order`, { json: { order } }).json(),
  rename: async (id: number, name: string) =>
    apiClient.patch(`mirrored-playlists/${id}/custom-name`, { json: { custom_name: name } }).json(),
  describe: async (id: number, description: string) =>
    apiClient.patch(`user-playlists/${id}`, { json: { description } }).json(),
  duplicate: async (id: number, name?: string) =>
    apiClient
      .post(`user-playlists/${id}/duplicate`, { json: name ? { name } : {} })
      .json<{ id: number }>(),
  /** files is a delete preview's token: the files it downloaded go too */
  remove: async (id: number, files: string | null = null) =>
    apiClient
      .delete(`mirrored-playlists/${id}`, files ? { searchParams: { files } } : {})
      .json<{ files?: FilesDeleted }>(),
  /** a mirrored playlist made yours: an editable copy, the mirror keeps syncing */
  copyMirror: async (id: number, name?: string) =>
    apiClient
      .post(`user-playlists/from-mirror/${id}`, { json: name ? { name } : {} })
      .json<{ id: number }>(),
  /** which of your playlists already hold these songs */
  membership: async (songs: SongRef[]) =>
    apiClient
      .post('user-playlists/membership', { json: { tracks: songBody(songs) } })
      .json<{ total: number; playlists: Record<string, number> }>(),
  like: async (songs: SongRef[]) =>
    apiClient.post('user-playlists/liked', { json: { tracks: songBody(songs) } }).json(),
  unlike: async (songs: SongRef[]) =>
    apiClient.post('user-playlists/liked/remove', { json: { tracks: songBody(songs) } }).json(),
};

// ── player settings (per profile) and watching now ────────────────────

export type PlayerAccentColor = 'emerald' | 'violet' | 'ocean' | 'amber' | 'rose' | 'crimson';

export type CommercialEra = 'auto' | '70s' | '80s' | '90s' | '2000s' | 'kids' | 'mix';
export type CommercialMode = 'short' | 'cable';

/** what happens at an intro, credits or a recap: a button, skipped on its own, or nothing */
export type SkipMode = 'ask' | 'auto' | 'never';

export interface PlayerSettings {
  share_activity: boolean;
  autoplay_next: boolean;
  still_watching_after: number;
  /** music goes on with songs like it when the queue runs out */
  keep_music_going?: boolean;
  /** songs in a playlist or mix that aren't in the library are found online */
  play_missing_songs?: boolean;
  skip_intro?: SkipMode;
  skip_credits?: SkipMode;
  skip_recap?: SkipMode;
  /** the next episode counts down from where the credits start */
  next_at_credits?: boolean;
  /** what films and shows start in: a language code, or 'file' for the file's own */
  audio_language?: string;
  subtitle_language?: string;
  /** subtitles on when it's spoken in another language, always, or never */
  subtitles?: 'auto' | 'always' | 'off';
  /** starting something partway through asks resume or start over (web and the app) */
  ask_resume?: boolean;
  show_movie_ratings: boolean;
  show_tv_episode_count: boolean;
  show_year_on_cards: boolean;
  show_episode_badges?: boolean;
  /** the channel and video title over youtube cards */
  show_youtube_titles?: boolean;
  accent_color?: PlayerAccentColor;
  commercials_enabled?: boolean;
  commercials_era?: CommercialEra;
  commercials_mode?: CommercialMode;
  /** the sidebar's places in this profile's order ("/player/movies", "lib:5") */
  sidebar_order?: string[];
  /** places left out of the sidebar */
  sidebar_hidden?: string[];
  /** plugins whose page has a place of its own in the sidebar */
  sidebar_plugins?: string[];
  /** volume levelling for music (smart: album gain while an album plays in order) */
  loudness_mode?: 'off' | 'track' | 'album' | 'smart';
  /** the loudness levelled music plays at, LUFS */
  loudness_target?: number;
  /** dB on top of levelling */
  loudness_preamp?: number;
  /** never turn a song up past where its peak distorts */
  loudness_prevent_clipping?: boolean;
  /** level very quiet or very loud videos */
  video_loudness?: boolean;
}

export interface CommercialClip {
  id: string;
  title: string;
  era: string;
  year?: number | null;
  duration_seconds: number;
  source: string;
  stream_path: string;
}

export interface CommercialsConfig {
  enabled: boolean;
  era: CommercialEra;
  mode: CommercialMode;
  can_edit?: boolean;
  clips: CommercialClip[];
  status?: CommercialsStatus;
}

export const commercialsConfigQuery = () =>
  queryOptions({
    queryKey: ['player', 'commercials-config'],
    queryFn: () => apiClient.get('player/commercials/config').json<CommercialsConfig>(),
    staleTime: 30_000,
  });

/** the clips the day's breaks are scheduled from, frozen for the day like the pool */
export const guideCommercialsQuery = () =>
  queryOptions({
    queryKey: ['player', 'commercials-config', 'guide'],
    queryFn: () =>
      apiClient
        .get('player/commercials/config', { searchParams: { guide: '1' } })
        .json<CommercialsConfig>(),
    staleTime: 10 * 60_000,
    refetchInterval: 15 * 60_000,
    meta: KEEP,
  });

/**
 * what's new and when it airs: the slot, the item and the channels it could
 * go on, all from the server, so every device airs it in the same place.
 * asked again every few minutes: something that lands this afternoon
 * premieres tonight. the server gives a slot at least half an hour ahead.
 */
export const guidePremieresQuery = () =>
  queryOptions({
    queryKey: ['player', 'guide', 'premieres'],
    queryFn: () =>
      apiClient
        .get('player/guide/premieres')
        .json<{ success: boolean; premieres: ServerPremiere[] }>()
        .then((d) => d.premieres ?? []),
    staleTime: 2 * 60_000,
    refetchInterval: 5 * 60_000,
  });

/** the holiday channels on today, from the same frozen pool as the rest */
export const guideSeasonsQuery = () =>
  queryOptions({
    queryKey: ['player', 'guide', 'seasons'],
    queryFn: async () =>
      (
        await apiClient
          .get('player/guide/seasons')
          .json<{ channels?: import('./-lib/channels').ServerSeasonChannel[] }>()
      ).channels ?? [],
    staleTime: 10 * 60_000,
    retry: false,
  });

export type SeasonsMode = 'season' | 'always' | 'off';

export interface SeasonsConfig {
  mode: SeasonsMode;
  /** the holidays with channels on the guide now */
  on: string[];
  /** the next one, and the day its channels come on */
  next: { name: string; from: string } | null;
  can_edit: boolean;
}

export const seasonsConfigQuery = () =>
  queryOptions({
    queryKey: ['player', 'seasons-config'],
    queryFn: () => apiClient.get('player/guide/seasons/config').json<SeasonsConfig>(),
    staleTime: 60_000,
    retry: false,
  });

export const saveSeasonsConfig = (mode: SeasonsMode) =>
  apiClient.put('player/guide/seasons/config', { json: { mode } }).json<SeasonsConfig>();

export async function saveCommercialsConfig(
  changes: Partial<Pick<CommercialsConfig, 'enabled' | 'era' | 'mode'>>,
): Promise<CommercialsConfig> {
  return apiClient.put('player/commercials/config', { json: changes }).json<CommercialsConfig>();
}

export interface CommercialsStatus {
  ready: boolean;
  total_count: number;
  cached_count: number;
  local_count: number;
  cache_mb: number;
  max_cache_mb?: number;
  warming: boolean;
  eras: Record<string, number>;
  error?: string | null;
  /** the fetch button's answer: false when the cache is already full */
  started?: boolean;
}

export const commercialsStatusQuery = () =>
  queryOptions({
    queryKey: ['player', 'commercials-status'],
    queryFn: () => apiClient.get('player/commercials/status').json<CommercialsStatus>(),
    staleTime: 15_000,
  });

export async function warmCommercials(era: CommercialEra = 'mix'): Promise<CommercialsStatus> {
  return apiClient.post('player/commercials/warm', { json: { era } }).json<CommercialsStatus>();
}

export async function clearCommercialsCache(): Promise<CommercialsStatus> {
  return apiClient.delete('player/commercials/cache').json<CommercialsStatus>();
}

export const playerSettingsQuery = () =>
  queryOptions({
    queryKey: ['player', 'settings'],
    queryFn: async () =>
      apiClient.get('player/settings').json<{
        settings: PlayerSettings;
        about: Record<keyof PlayerSettings, string>;
        /** what the language settings offer. an older server has none */
        languages?: { code: string; name: string }[];
        /** the smaller copies of a song this server makes (kbps). none: it can't */
        song_kbps?: number[];
        /** what the admin set for everyone (player setup) */
        server?: { name: string; sidebar_order: string[]; sidebar_hidden: string[] };
      }>(),
    staleTime: 5 * MINUTE,
    meta: KEEP,
  });

export async function savePlayerSettings(changes: Partial<PlayerSettings>) {
  return (
    await apiClient.put('player/settings', { json: changes }).json<{ settings: PlayerSettings }>()
  ).settings;
}

export interface WatchingSession {
  profile_id: number;
  profile: { name: string; avatar_color?: string | null; avatar_url?: string | null };
  item_type: string;
  item_id: string;
  position: number;
  duration: number | null;
  playing: boolean;
  live: boolean;
  channel: { id: string; name: string; number: number | null } | null;
  meta: ProgressMeta;
  started: number;
  seen: number;
  /** this profile's own screen */
  you?: boolean;
}

export const watchingNowQuery = () =>
  queryOptions({
    queryKey: ['player', 'watching-now'],
    queryFn: async () =>
      apiClient.get('player/presence').json<{ sessions: WatchingSession[]; sharing: boolean }>(),
    staleTime: 10_000,
    refetchInterval: 15_000,
  });

export interface TogetherPlace {
  item_type: string;
  item_id: string;
  position: number;
  duration: number | null;
  finished: boolean;
  meta: ProgressMeta;
  updated: number;
}

export interface TogetherTitle {
  key: string;
  mine: TogetherPlace;
  others: (TogetherPlace & { profile_id: number; profile: WatchingSession['profile'] })[];
}

export const togetherQuery = () =>
  queryOptions({
    queryKey: ['player', 'together'],
    queryFn: async () =>
      (await apiClient.get('player/presence/together').json<{ titles: TogetherTitle[] }>()).titles,
    staleTime: MINUTE,
  });

// ── watch parties (watch together + theater waiting rooms) ────────────

export interface WatchPartyLobbyTrack {
  track_id: string;
  title: string;
  artist: string;
  album_id: number | null;
  artwork: string | null;
  duration_ms: number | null;
  started_at: number;
  live_position?: number;
}

export interface WatchPartyMember {
  profile_id: number;
  /** ``guest_id``: someone who came by the host's link */
  profile: WatchingSession['profile'] & { guest?: boolean; guest_id?: number };
  status: 'rsvp' | 'joined';
  ready: boolean;
  joined_at: number;
  seen_at: number;
  is_host: boolean;
  you: boolean;
}

export interface WatchPartyMessage {
  id: number;
  profile_id: number;
  profile: WatchingSession['profile'];
  kind: 'chat' | 'reaction' | 'system';
  body: string;
  created_at: number;
  you: boolean;
}

export interface WatchPartyPeeBreak {
  profile_id: number;
  profile?: WatchingSession['profile'];
  started_at: number;
  ends_at: number;
}

export interface WatchParty {
  id: string;
  host_profile_id: number;
  host_profile: WatchingSession['profile'];
  is_host: boolean;
  is_member: boolean;
  can_control: boolean;
  majority_ready?: boolean;
  title: string;
  /** 'track': a listening party (``music`` has its queue) */
  item_type: 'movie' | 'episode' | 'youtube' | 'track';
  item_id: string;
  meta: ProgressMeta;
  music?: PartyMusic | null;
  pee_break?: WatchPartyPeeBreak | null;
  resume_at?: number | null;
  pee_cooldown_remaining?: number;
  show_id: number | null;
  status: 'scheduled' | 'lobby' | 'playing' | 'paused' | 'ended';
  scheduled_for: number | null;
  control_mode: 'host' | 'everyone';
  /** said to a listening party's host: is there a link for people with no
   *  account, or may this profile not share */
  guest_link?: 'no' | 'off' | 'on';
  position: number;
  position_at: number;
  live_position: number;
  server_now: number;
  lobby_track: WatchPartyLobbyTrack | null;
  members: WatchPartyMember[];
  member_count: number;
  ready_count: number;
  messages: WatchPartyMessage[];
  created_at: number;
  updated_at: number;
}

/** a song in a listening party's queue. one this profile may not play has no name */
export interface PartySong {
  id: number;
  track_id: number | null;
  title: string | null;
  artist: string | null;
  album: string | null;
  album_id: number | null;
  artwork: string | null;
  duration_ms: number;
  added_by: number;
  /** said to a guest by link, who gets no numbers of people */
  yours?: boolean;
  /** 1: somebody added it. 0: the party began with it */
  asked?: number;
  profile: WatchingSession['profile'];
  may_play: boolean;
}

/** who adds songs: only the host, others by suggestion, anyone */
export type PartyAdds = 'host' | 'suggest' | 'everyone';
/** 'host': a jukebox. only the host's player is heard, the others pick */
export type PartySound = 'all' | 'host';

export interface PartyMusic {
  /** the song that's on */
  song_id: number;
  adds: PartyAdds;
  can_add: 'yes' | 'suggest' | 'no';
  /** these two aren't said by an older server: everybody hears it there */
  sound?: PartySound;
  /** does it play on the device asking */
  plays?: boolean;
  /** the last song is over, and nothing comes after it */
  finished: boolean;
  /** changes with the queue: name it, and the songs only come when they're new */
  rev: number;
  songs?: PartySong[];
  suggestions?: PartySong[];
  /** in the list of parties: just the one that's on */
  song?: PartySong | null;
}

export const watchPartiesQuery = () =>
  queryOptions({
    queryKey: ['player', 'parties'],
    queryFn: async () =>
      (
        await apiClient
          .get('player/parties?music=1', { headers: asRoomPlayer() })
          .json<{ parties: WatchParty[] }>()
      ).parties,
    staleTime: 4_000,
    refetchInterval: 6_000,
  });

export const watchPartyQuery = (partyId: string) =>
  queryOptions({
    queryKey: ['player', 'party', partyId],
    queryFn: async () =>
      (
        await apiClient
          .get(`player/parties/${encodeURIComponent(partyId)}`)
          .json<{ party: WatchParty }>()
      ).party,
    staleTime: 1_500,
    // a party that's gone stops asking (the room says so instead of spinning)
    refetchInterval: (q) => (q.state.status === 'error' ? false : 2_500),
    retry: 1,
  });

const partyUrl = (id: string, more = '') => `player/parties/${encodeURIComponent(id)}${more}`;
/** a party as the server answers it; a refusal throws with its words */
const partyOf = async (call: ResponsePromise<{ party: WatchParty }>): Promise<WatchParty> =>
  (await readJson(call)).party;

export const watchPartyApi = {
  /** ``rev``: the listening party's queue as it is here already */
  get: (partyId: string, rev?: number): Promise<WatchParty> =>
    partyOf(
      apiClient.get(partyUrl(partyId, rev === undefined ? '' : `?rev=${rev}`), {
        headers: asRoomPlayer(),
      }),
    ),
  /** the open request that says when to ``get`` again (-lib/party-bell.ts) */
  events: (partyId: string, signal: AbortSignal): Promise<Response> =>
    apiClient.get(partyUrl(partyId, '/events'), { signal, timeout: false, throwHttpErrors: false }),
  create: (payload: {
    title?: string;
    item_type: 'movie' | 'episode' | 'youtube';
    item_id: string;
    meta?: ProgressMeta;
    show_id?: number | null;
    scheduled_for?: number | null;
    control_mode?: 'host' | 'everyone';
    lobby_music?: boolean;
  }): Promise<WatchParty> => partyOf(apiClient.post('player/parties', { json: payload })),
  /** a listening party with these songs (library ids), playing from ``index`` at ``position`` */
  listen: (payload: {
    tracks: number[];
    index: number;
    position: number;
    title?: string;
    adds: PartyAdds;
    sound?: PartySound;
    control_mode: 'host' | 'everyone';
    invite?: number[];
  }): Promise<WatchParty> =>
    partyOf(
      apiClient.post('player/parties', {
        headers: asRoomPlayer(),
        json: { item_type: 'track', player: roomPlayer(), ...payload },
      }),
    ),
  /** songs for its queue, or up as suggestions. 'now': the first of them plays */
  addSongs: (
    partyId: string,
    tracks: number[],
    where: 'end' | 'next' | 'now',
  ): Promise<{ party: WatchParty; added: 'queue' | 'suggested' }> =>
    readJson(
      apiClient.post(partyUrl(partyId, '/songs'), {
        headers: asRoomPlayer(),
        json: { tracks, where },
      }),
    ),
  changeSong: (
    partyId: string,
    songId: number,
    action: 'move' | 'remove' | 'accept' | 'dismiss',
    before?: number | null,
  ): Promise<WatchParty> =>
    partyOf(
      apiClient.post(partyUrl(partyId, `/songs/${songId}`), {
        headers: asRoomPlayer(),
        json: { action, before: before ?? null },
      }),
    ),
  join: (partyId: string, opts?: { ready?: boolean; rsvp?: boolean }): Promise<WatchParty> =>
    partyOf(
      apiClient.post(partyUrl(partyId, '/join'), { headers: asRoomPlayer(), json: opts ?? {} }),
    ),
  /** tell more people about it. who's there or was told already isn't told again */
  invite: async (partyId: string, profileIds: number[]): Promise<void> => {
    await readJson(apiClient.post(partyUrl(partyId, '/invite'), { json: { invite: profileIds } }));
  },
  /** someone who came by link has to go */
  putGuestOut: (partyId: string, guest: number): Promise<WatchParty> =>
    partyOf(apiClient.delete(partyUrl(partyId, `/guests/${guest}`), { headers: asRoomPlayer() })),
  leave: async (partyId: string): Promise<void> => {
    await readJson(apiClient.post(partyUrl(partyId, '/leave'), { headers: asRoomPlayer() }));
  },
  state: (
    partyId: string,
    payload: {
      action?:
        | 'start'
        | 'play'
        | 'resume'
        | 'pause'
        | 'pee_break'
        | 'seek'
        | 'lobby'
        | 'end'
        | 'next'
        | 'previous'
        | 'song';
      position?: number;
      /** 'song': go to this one. 'next': only while this one is on */
      song_id?: number;
      shuffle_lobby_music?: boolean;
      control_mode?: 'host' | 'everyone';
      adds?: PartyAdds;
      sound?: PartySound;
      /** the device a jukebox plays on */
      player?: string;
    },
  ): Promise<WatchParty> =>
    partyOf(
      apiClient.post(partyUrl(partyId, '/state'), { headers: asRoomPlayer(), json: payload }),
    ),
  chat: async (
    partyId: string,
    kind: 'chat' | 'reaction',
    body: string,
  ): Promise<WatchPartyMessage> =>
    (
      await readJson<{ message: WatchPartyMessage }>(
        apiClient.post(partyUrl(partyId, '/chat'), { json: { kind, body } }),
      )
    ).message,
  remove: async (partyId: string): Promise<void> => {
    await readJson(apiClient.delete(partyUrl(partyId)));
  },
};

// ── notes: comments on a title, marks on a moment ─────────────────────

export interface Note {
  id: number;
  profile_id: number;
  profile: WatchingSession['profile'];
  item_type: string;
  item_id: string;
  /** a mark's moment, in seconds; null: a comment */
  at: number | null;
  body: string;
  shared: boolean;
  mine: boolean;
  created_at: number;
  edited_at: number | null;
  /** a reply's comment; null on a comment */
  parent_id?: number | null;
  /** a comment's reactions, by reaction id: how many */
  reactions?: Record<string, number>;
  /** the ones of those that are yours */
  my_reactions?: string[];
}

export const notesQuery = (itemType: string, itemId: string) =>
  queryOptions({
    queryKey: ['player', 'notes', itemType, itemId],
    queryFn: async () =>
      (
        await apiClient
          .get(`player/notes/${itemType}/${encodeURIComponent(itemId)}`)
          .json<{ notes: Note[] }>()
      ).notes,
    staleTime: 30_000,
  });

export const noteEdits = {
  add: async (
    itemType: string,
    itemId: string,
    note: { body?: string; at?: number; shared?: boolean; parent_id?: number },
  ) =>
    (
      await apiClient
        .post(`player/notes/${itemType}/${encodeURIComponent(itemId)}`, { json: note })
        .json<{ note: Note }>()
    ).note,
  edit: async (id: number, changes: { body?: string; shared?: boolean }) =>
    (await apiClient.patch(`player/note/${id}`, { json: changes }).json<{ note: Note }>()).note,
  remove: async (id: number) => apiClient.delete(`player/note/${id}`).json(),
  /** add or take back a reaction on a comment or a reply */
  react: async (id: number, emoji: string) =>
    apiClient
      .post(`player/note/${id}/react`, { json: { emoji } })
      .json<{ reactions: Record<string, number>; my_reactions: string[] }>(),
};

// ── the social layer: reactions at moments, send to, sent to you ──────

export const socialQuery = () =>
  queryOptions({
    queryKey: ['player', 'social'],
    queryFn: async () => apiClient.get('player/social').json<SocialHome>(),
    staleTime: 5 * MINUTE,
  });

export const saveSocialPrefs = async (changes: Partial<SocialPrefs>) =>
  (await apiClient.put('player/social/prefs', { json: changes }).json<{ prefs: SocialPrefs }>())
    .prefs;

/** how finely the heat line is cut */
export const HEAT_BUCKETS = 160;

export const momentsQuery = (itemType: string, itemId: string, duration?: number | null) =>
  queryOptions({
    queryKey: ['player', 'moments', itemType, itemId, duration ? Math.round(duration) : 0],
    queryFn: async () => {
      const search: Record<string, string | number> = {};
      if (duration && duration > 0) {
        search.duration = Math.round(duration);
        search.buckets = HEAT_BUCKETS;
      }
      return apiClient
        .get(`player/social/moments/${itemType}/${encodeURIComponent(itemId)}`, {
          searchParams: search,
        })
        .json<Moments>();
    },
    staleTime: 30_000,
  });

export const reactAt = async (itemType: string, itemId: string, at: number, emoji: string) =>
  (
    await apiClient
      .post(`player/social/react/${itemType}/${encodeURIComponent(itemId)}`, {
        json: { at, emoji },
      })
      .json<{ reaction: { id: number; at: number; emoji: string; merged: boolean } }>()
  ).reaction;

export const socialPeopleQuery = () =>
  queryOptions({
    queryKey: ['player', 'social', 'people'],
    queryFn: async () =>
      (await apiClient.get('player/social/people').json<{ people: SocialPerson[] }>()).people,
    staleTime: MINUTE,
  });

export interface SendResult {
  sent: number;
  to: string[];
  skipped: string[];
}

/** send a title, or a moment in it; a refusal throws with the server's words */
export const sendShare = async (body: {
  to: number[];
  item: ShareItem;
  at?: number | null;
  message?: string;
  emoji?: string | null;
}): Promise<SendResult> => {
  try {
    return await apiClient.post('player/social/send', { json: body }).json<SendResult>();
  } catch (e) {
    throw new Error(await refusalText(e, "That didn't send. Try again."));
  }
};

export const inboxQuery = () =>
  queryOptions({
    queryKey: ['player', 'social', 'inbox'],
    queryFn: async () =>
      apiClient.get('player/social/inbox').json<{ shares: Share[]; unseen: number }>(),
    staleTime: MINUTE,
  });

export const shareQuery = (id: number) =>
  queryOptions({
    queryKey: ['player', 'social', 'share', id],
    queryFn: async () =>
      apiClient.get(`player/social/share/${id}`).json<{ share: Share; mine: boolean }>(),
    staleTime: 30_000,
  });

export const replyToShare = async (id: number, emoji: string) =>
  (
    await apiClient
      .post(`player/social/share/${id}/reply`, { json: { emoji } })
      .json<{ share: Share }>()
  ).share;

export const hideShare = async (id: number) => apiClient.delete(`player/social/share/${id}`).json();

// ── an artist's most played songs ─────────────────────────────────────

export interface TopTrack {
  track_id: number;
  title: string;
  artist: string;
  duration_ms: number;
  album_id: number;
  album: string;
  plays: number;
  explicit: boolean;
}

export const topTracksQuery = (artistId: number) =>
  queryOptions({
    queryKey: ['player', 'music', 'artist-top', artistId],
    queryFn: async () =>
      (
        await apiClient
          .get(`player/music/artist/${artistId}/top`, { searchParams: { limit: 10 } })
          .json<{ tracks: TopTrack[] }>()
      ).tracks,
    staleTime: 5 * MINUTE,
  });

/** your playlists with songs an artist is on */
export const artistPlaylistsQuery = (artistId: number) =>
  queryOptions({
    queryKey: ['player', 'playlists', 'with-artist', artistId],
    queryFn: async () =>
      (
        await readJson<{ playlists: AlbumMorePlaylist[] }>(
          apiClient.get(`player/music/artist/${artistId}/playlists`),
        )
      ).playlists,
    staleTime: MINUTE,
  });

export interface AlbumMorePlaylist {
  id: number;
  name: string;
  image_url?: string | null;
  cover_tiles?: string[];
  track_count: number;
  matched_tracks: number;
}

export interface AlbumMoreSimilar {
  id: number;
  title: string;
  artist_name: string;
  year?: number | null;
  image_url?: string | null;
  remote_image_url?: string | null;
  score?: number | null;
  reason?: 'sonic' | 'genre';
}

/** the same album as another record: "Deluxe Edition", or "Standard" */
export interface AlbumEdition {
  id: number;
  title: string;
  label: string;
  /** what tells two of one label apart: a year, or how long it is */
  note?: string;
  year: number | null;
  songs: number;
  here: boolean;
}

export interface AlbumMore {
  album_id: number;
  /** this album and its others, empty when there's only this one */
  editions?: AlbumEdition[];
  featured_on: AlbumMorePlaylist[];
  similar_albums: AlbumMoreSimilar[];
}

export const albumMoreQuery = (albumId: number) =>
  queryOptions({
    queryKey: ['player', 'music', 'album-more', albumId],
    queryFn: async () =>
      apiClient
        .get(`player/music/album/${albumId}/more`, { searchParams: { limit: 12 } })
        .json<AlbumMore>(),
    staleTime: 5 * MINUTE,
  });

// ── the guide's made channels and this profile's lineup ───────────────

export const guideChannelsQuery = () =>
  queryOptions({
    queryKey: ['player', 'guide', 'channels'],
    queryFn: async () =>
      apiClient.get('player/guide/channels').json<{
        server: import('./-lib/channels').SavedChannel[];
        mine: import('./-lib/channels').SavedChannel[];
        can_edit_server: boolean;
      }>(),
    staleTime: 5 * MINUTE,
  });

export const lineupQuery = () =>
  queryOptions({
    queryKey: ['player', 'guide', 'lineup'],
    queryFn: async () =>
      (
        await apiClient
          .get('player/guide/lineup')
          .json<{ entries: import('./-lib/channels').LineupEntry[] }>()
      ).entries,
    staleTime: 5 * MINUTE,
  });

/** POST /api/player/guide/channels/preview; programs are rows named by fields,
 *  start and end in seconds after base_s */
export interface ChannelPreview {
  count: number;
  hours: number;
  blurb: string;
  art: string[];
  base_s: string;
  fields?: string[];
  programs: [
    number,
    number,
    string,
    string,
    number | null,
    string,
    string,
    string | null,
    number,
    string | null,
  ][];
}

export const guideEdits = {
  add: async (scope: 'server' | 'mine', spec: import('./-lib/channels').ChannelSpec) =>
    (
      await apiClient
        .post('player/guide/channels', { json: { scope, spec } })
        .json<{ channel: import('./-lib/channels').SavedChannel }>()
    ).channel,
  edit: async (id: string, spec: import('./-lib/channels').ChannelSpec) =>
    (
      await apiClient
        .put(`player/guide/channels/${id}`, { json: { spec } })
        .json<{ channel: import('./-lib/channels').SavedChannel }>()
    ).channel,
  remove: async (id: string) => apiClient.delete(`player/guide/channels/${id}`).json(),
  /** what a channel being made would air: counted, and its next hours as the guide will air them */
  preview: async (
    spec: import('./-lib/channels').ChannelSpec,
    channelId?: string | null,
    signal?: AbortSignal,
  ) =>
    apiClient
      .post('player/guide/channels/preview', {
        json: { spec, ...(channelId ? { channel_id: `made-${channelId}` } : {}) },
        signal,
        timeout: 30_000,
      })
      .json<ChannelPreview>(),
  saveLineup: async (entries: import('./-lib/channels').LineupEntry[]) =>
    (
      await apiClient
        .put('player/guide/lineup', { json: { entries } })
        .json<{ entries: import('./-lib/channels').LineupEntry[] }>()
    ).entries,
};

// ── what the guide knows beyond its catalog ───────────────────────────

export interface GuidePerson {
  id: number;
  name: string;
  photo_url: string | null;
  titles: number;
  job: string | null;
}

export async function findPeople(q: string): Promise<GuidePerson[]> {
  return (
    await apiClient
      .get('player/guide/people', { searchParams: { q } })
      .json<{ people: GuidePerson[] }>()
  ).people;
}

export const personTitlesQuery = (id: number) =>
  queryOptions({
    queryKey: ['player', 'guide', 'person', id],
    queryFn: async () =>
      apiClient
        .get(`player/guide/people/${id}`)
        .json<{ name: string; movies: number[]; shows: number[] }>(),
    staleTime: 30 * MINUTE,
  });

export interface Reminder {
  channel_id: string;
  starts_at: number;
  program_key: string;
  title: string;
  subtitle: string | null;
  channel_name: string | null;
}

export const remindersQuery = () =>
  queryOptions({
    queryKey: ['player', 'guide', 'reminders'],
    queryFn: async () =>
      (await apiClient.get('player/guide/reminders').json<{ reminders: Reminder[] }>()).reminders,
    staleTime: MINUTE,
  });

export const reminderEdits = {
  add: async (
    r: Omit<Reminder, 'subtitle' | 'channel_name'> & { subtitle?: string; channel_name?: string },
  ) => apiClient.post('player/guide/reminders', { json: r }).json(),
  remove: async (channelId: string, startsAt: number) =>
    apiClient
      .delete('player/guide/reminders', {
        searchParams: { channel_id: channelId, starts_at: String(startsAt) },
      })
      .json(),
};

// ── lyrics ─────────────────────────────────────────────────────────────

export type LyricsSourceId =
  | 'sidecar'
  | 'embedded'
  | 'lrclib'
  | 'paxsenix'
  | 'lyricsplus'
  | 'betterlyrics'
  | 'lrcred'
  | 'netease'
  | 'musixmatch'
  | 'whisper';

export interface Lyrics {
  success: boolean;
  synced: string | null;
  enhanced?: string | null;
  plain: string | null;
  sync_type?: 'word' | 'line' | 'plain' | 'none';
  source: LyricsSourceId | null;
  error?: string;
  retryable?: boolean;
}

export interface LyricsSourcesResponse {
  success: boolean;
  providers: Array<{ id: string; label: string; word_sync: boolean; enabled: boolean }>;
  order: string[];
  enabled: Record<string, boolean>;
  prefer_word_synced: boolean;
  ai: {
    enabled: boolean;
    configured: boolean;
    model: string;
    target_language: string;
  };
}

export interface LyricsTranslateLine {
  index: number;
  translation?: string;
  romanisation?: string;
}

export interface LyricsTranslateResponse {
  success: boolean;
  lines?: LyricsTranslateLine[];
  target_language?: string;
  mode?: string;
  cached?: boolean;
  provider?: string;
  error?: string;
}

/** a song's lyrics. ``byName``: it isn't in the library, so by what it's called */
export const lyricsQuery = (trackId: string, byName?: PlayItem | null) =>
  queryOptions({
    queryKey: ['player', 'lyrics', trackId],
    queryFn: async (): Promise<Lyrics> => {
      const options = { throwHttpErrors: false, timeout: 45_000 };
      const res = await (byName
        ? apiClient.post('lyrics/fetch', {
            ...options,
            json: {
              title: byName.title,
              artist: byName.subtitle ?? '',
              album: byName.parentTitle ?? '',
              duration: Math.round(byName.duration ?? 0),
            },
          })
        : apiClient.get(`player/lyrics/track/${trackId}`, options));
      return (await res.json()) as Lyrics;
    },
    staleTime: Number.POSITIVE_INFINITY,
    // a busy lrclib says so: try again later, not on every render
    retry: (n, e) => n < 1 && !!e,
  });

export const lyricsSourcesQuery = () =>
  queryOptions({
    queryKey: ['player', 'lyrics', 'sources'],
    queryFn: async (): Promise<LyricsSourcesResponse> => {
      const res = await apiClient.get('player/lyrics/sources', {
        throwHttpErrors: false,
        timeout: 15_000,
      });
      return (await res.json()) as LyricsSourcesResponse;
    },
    staleTime: 60_000,
  });

export async function translateTrackLyrics(
  trackId: string,
  payload: { lines: string[]; mode: 'translate' | 'romanise' | 'both'; target_language?: string },
): Promise<LyricsTranslateResponse> {
  const res = await apiClient.post(`player/lyrics/track/${trackId}/translate`, {
    json: payload,
    throwHttpErrors: false,
    timeout: 60_000,
  });
  return (await res.json()) as LyricsTranslateResponse;
}

export async function saveTrackLyricsOffset(
  trackId: string,
  payload: { offset_ms: number; synced?: string | null; enhanced?: string | null },
): Promise<Lyrics & { offset_ms?: number }> {
  const res = await apiClient.post(`player/lyrics/track/${trackId}/offset`, {
    json: payload,
    throwHttpErrors: false,
    timeout: 20_000,
  });
  return (await res.json()) as Lyrics & { offset_ms?: number };
}

// ── video ──────────────────────────────────────────────────────────────

export const movieDetailQuery = (id: number) =>
  queryOptions({
    queryKey: ['player', 'movie', id],
    queryFn: () => apiClient.get(`video/detail/movie/${id}`).json<MovieDetail>().then(shownTitle),
    staleTime: 2 * MINUTE,
  });

export const movieFilesQuery = (id: number) =>
  queryOptions({
    queryKey: ['player', 'movie-files', id],
    queryFn: () => apiClient.get(`video/detail/movie/${id}/library`).json<MovieLibraryPayload>(),
    staleTime: 2 * MINUTE,
  });

/** one copy of a title, in any library (core/player/versions.py) */
export interface TitleVersion {
  item_id: number;
  file_id: number;
  height: number | null;
  resolution: string | null;
  video_codec: string | null;
  audio_codec: string | null;
  dynamic_range: string | null;
  audio_channels: number | null;
  atmos: boolean;
  edition: string | null;
  size_bytes: number | null;
  library: string | null;
  file_name: string | null;
}

/** every copy of a movie or episode, the 4K library's too, best first */
export const versionsQuery = (kind: 'movie' | 'episode', id: number) =>
  queryOptions({
    queryKey: ['player', 'versions', kind, id],
    queryFn: async () =>
      (await apiClient.get(`player/versions/${kind}/${id}`).json<{ versions?: TitleVersion[] }>())
        .versions ?? [],
    staleTime: 2 * MINUTE,
    retry: false,
  });

export const showDetailQuery = (id: number) =>
  queryOptions({
    queryKey: ['player', 'show', id],
    queryFn: () => apiClient.get(`video/detail/show/${id}`).json<ShowDetail>().then(shownTitle),
    staleTime: 2 * MINUTE,
  });

/**
 * every season's files for a show, in one request. no ?season: naming one
 * makes the server check each of that season's files on disk (the
 * manager's library tab wants that), which on a sleeping drive takes
 * longer than a page should wait. the player only needs what's on record.
 */
export const showFilesQuery = (id: number) =>
  queryOptions({
    queryKey: ['player', 'show-files', id],
    queryFn: () =>
      apiClient
        .get(`video/detail/show/${id}/library`, { timeout: 60_000 })
        .json<ShowLibraryPayload>(),
    staleTime: 2 * MINUTE,
  });

export interface FollowedChannel {
  id: string;
  title: string;
  poster_url?: string | null;
  followed?: boolean;
  video_count?: number;
  owned_count?: number;
}

// ── podcasts + audiobooks ──────────────────────────────────────────────

export const podcastSubsQuery = () =>
  queryOptions({
    queryKey: ['player', 'podcasts'],
    queryFn: async () =>
      (await apiClient.get('podcasts/watchlist').json<{ podcasts?: PodcastSub[] }>()).podcasts ??
      [],
    staleTime: 5 * MINUTE,
    meta: KEEP,
  });

export const podcastShowQuery = (feedUrl: string) =>
  queryOptions({
    queryKey: ['player', 'podcast', feedUrl],
    queryFn: async () =>
      (
        await readJson<{ show?: PodcastShow }>(
          apiClient.get('podcasts/show', { searchParams: { url: feedUrl } }),
        )
      ).show ?? null,
    staleTime: 10 * MINUTE,
  });

export const booksQuery = () =>
  queryOptions({
    queryKey: ['player', 'books'],
    queryFn: async () =>
      (await apiClient.get('audiobooks/library').json<{ books?: OwnedBook[] }>()).books ?? [],
    staleTime: 5 * MINUTE,
    meta: KEEP,
  });

export const catalogBookQuery = (asin: string) =>
  queryOptions({
    queryKey: ['player', 'book', asin],
    queryFn: async () =>
      (
        await apiClient
          .get(`audiobooks/book/${encodeURIComponent(asin)}`)
          .json<{ book?: CatalogBook }>()
      ).book ?? null,
    staleTime: 30 * MINUTE,
    retry: false,
  });

// ── profiles ───────────────────────────────────────────────────────────

export const profilesQuery = () =>
  queryOptions({
    queryKey: ['player', 'profiles'],
    queryFn: async () =>
      (await apiClient.get('profiles').json<{ profiles?: PlayerProfile[] }>()).profiles ?? [],
    staleTime: MINUTE,
  });

export type SelectResult =
  | { ok: true }
  | { ok: false; needs: 'pin' | 'password'; error?: string }
  | { ok: false; needs?: undefined; error: string };

/**
 * the same call the manager's picker makes (init.js selectProfile). the
 * caller reloads afterwards, as the manager does, so everything fetched for
 * the old profile is fetched again for the new one.
 */
export async function selectProfile(
  profileId: number,
  secret?: { pin?: string; password?: string },
): Promise<SelectResult> {
  await window.finishRemovals?.();
  const res = await apiClient.post('profiles/select', {
    json: {
      profile_id: profileId,
      ...(secret?.pin ? { pin: secret.pin } : {}),
      ...(secret?.password ? { password: secret.password } : {}),
    },
    throwHttpErrors: false,
  });
  let body: {
    success?: boolean;
    error?: string;
    pin_required?: boolean;
    password_required?: boolean;
  } = {};
  try {
    body = await res.json();
  } catch {
    body = {};
  }
  if (res.ok && body.success) {
    try {
      sessionStorage.setItem('ss-profile-picked-at', String(Date.now()));
    } catch {
      /* private mode */
    }
    return { ok: true };
  }
  if (body.password_required || body.error === 'password_required')
    return {
      ok: false,
      needs: 'password',
      error: secret?.password ? 'That password is not right' : undefined,
    };
  if (body.pin_required || body.error === 'pin_required')
    return { ok: false, needs: 'pin', error: secret?.pin ? 'That PIN is not right' : undefined };
  if (res.status === 429) return { ok: false, error: 'Too many tries. Wait a moment.' };
  return { ok: false, error: body.error || 'Could not switch profile' };
}

// ── youtube ────────────────────────────────────────────────────────────

export const youtubeHomeQuery = () =>
  queryOptions({
    queryKey: ['player', 'youtube'],
    queryFn: async () => {
      const body = await apiClient
        .get('player/youtube')
        .json<{ channels?: YtChannel[]; latest?: YtVideo[]; downloads?: YtVideo[] }>();
      return {
        channels: body.channels ?? [],
        latest: body.latest ?? [],
        downloads: body.downloads ?? [],
      };
    },
    staleTime: 2 * MINUTE,
  });

export const youtubeChannelQuery = (channelId: string) =>
  queryOptions({
    queryKey: ['player', 'youtube', 'channel', channelId],
    queryFn: () =>
      readJson<{ channel: YtChannel; videos: YtVideo[] }>(
        apiClient.get(`player/youtube/channel/${encodeURIComponent(channelId)}`),
      ),
    staleTime: 2 * MINUTE,
    retry: false,
  });

// ── trailers (the video side's own extras + its billboard setting) ─────

export interface Trailer {
  key: string;
  name?: string | null;
}

/** the title's tmdb extras: trailer, videos, gallery, keywords, collection, picks */
export const extrasQuery = (kind: 'movie' | 'show', id: number) =>
  queryOptions({
    queryKey: ['player', 'extras', kind, id],
    queryFn: () => apiClient.get(`video/detail/${kind}/${id}/extras`).json<Extras>(),
    staleTime: 30 * MINUTE,
    retry: false,
  });

export const videoPrefsQuery = () =>
  queryOptions({
    queryKey: ['player', 'video-prefs'],
    queryFn: () => apiClient.get('video/prefs').json<{ billboard_autoplay?: boolean }>(),
    staleTime: 30 * MINUTE,
    retry: false,
  });

export interface EpisodeExtra {
  guest_stars?: {
    name: string;
    character?: string | null;
    tmdb_id?: number | null;
    photo?: string | null;
  }[];
  crew?: {
    name: string;
    job: string;
    tmdb_id?: number | null;
    photo?: string | null;
  }[];
  still_url?: string | null;
  rating?: number | null;
  overview?: string | null;
  runtime_minutes?: number | null;
  air_date?: string | null;
}

export const episodeExtraQuery = (tmdbId: number, season: number, episode: number) =>
  queryOptions({
    queryKey: ['player', 'episode-extra', tmdbId, season, episode],
    queryFn: () =>
      readJson<EpisodeExtra>(apiClient.get(`video/episode/${tmdbId}/${season}/${episode}`)),
    staleTime: 30 * MINUTE,
    retry: false,
  });

export type VideoIssueEntityType = 'movie' | 'show' | 'episode';

export async function submitVideoIssue(body: {
  entity_type: VideoIssueEntityType;
  entity_id: number;
  category: string;
  title: string;
  description?: string;
}): Promise<{ success: boolean; issue?: { id: number }; error?: string }> {
  const res = await apiClient.post('video/issues', {
    json: body,
    throwHttpErrors: false,
  });
  const data = (await res.json().catch(() => ({}))) as {
    success?: boolean;
    issue?: { id: number };
    error?: string;
  };
  if (!res.ok || data.success === false) {
    throw new Error(data.error || `Failed to submit issue (${res.status})`);
  }
  return { success: true, issue: data.issue };
}

export const personQuery = (tmdbId: number) =>
  queryOptions({
    queryKey: ['player', 'person', tmdbId],
    queryFn: () => readJson<Person>(apiClient.get(`video/person/${tmdbId}`)),
    staleTime: 30 * MINUTE,
    retry: false,
  });

/** the person page's local half (their titles here, up next, collaborators) */
export const personLibraryQuery = (tmdbId: number) =>
  queryOptions({
    queryKey: ['player', 'person-library', tmdbId],
    queryFn: () => readJson<PersonLibrary>(apiClient.get(`video/person/${tmdbId}/library`)),
    staleTime: MINUTE,
    retry: false,
  });

/** follow or unfollow someone: the video watchlist's person follow */
export async function followPerson(
  tmdbId: number,
  follow: boolean,
  who: { name: string; photo?: string | null },
): Promise<boolean> {
  const res = follow
    ? await apiClient.post(`video/person/${tmdbId}/follow`, {
        json: { name: who.name, photo: who.photo ?? null },
        throwHttpErrors: false,
      })
    : await apiClient.delete(`video/person/${tmdbId}/follow`, { throwHttpErrors: false });
  const data = (await res.json().catch(() => ({}))) as { following?: boolean; error?: string };
  if (!res.ok) throw new Error(data.error || 'Could not change the follow');
  return !!data.following;
}

/** login mode decides whether the menu offers sign out (the manager's rule) */
export const currentProfileQuery = () =>
  queryOptions({
    queryKey: ['player', 'current-profile'],
    queryFn: () => apiClient.get('profiles/current').json<{ login_mode?: boolean }>(),
    staleTime: 10 * MINUTE,
  });

// ── guide ──────────────────────────────────────────────────────────────

export const musicChannelsQuery = () =>
  queryOptions({
    queryKey: ['player', 'music-channels'],
    queryFn: async () =>
      (
        await apiClient
          .get('player/music-channels', {
            timeout: 32_000,
            retry: { limit: 1, statusCodes: [503] },
          })
          .json<{ channels?: import('./-lib/channels').ServerMusicChannel[] }>()
      ).channels ?? [],
    staleTime: 5 * MINUTE,
    retry: false,
  });

export const favoritesQuery = () =>
  queryOptions({
    queryKey: ['player', 'guide-favorites'],
    queryFn: async () =>
      (await apiClient.get('player/guide/favorites').json<{ channels?: string[] }>()).channels ??
      [],
    staleTime: 5 * MINUTE,
  });

/** home's Favorite channels row: what's on the favorites now (asked again while the guide builds) */
export const favoritesNowQuery = () =>
  queryOptions({
    queryKey: ['player', 'guide-favorites-now'],
    queryFn: () =>
      apiClient
        .get('player/guide/favorites/now')
        .json<import('./-lib/favorite-channels').FavoritesNow>(),
    staleTime: MINUTE,
    refetchInterval: (q) => (q.state.data?.building ? 2_500 : MINUTE),
    retry: false,
  });

export async function saveFavorites(channels: string[]): Promise<string[]> {
  return (
    (
      await readJson<{ channels?: string[] }>(
        apiClient.put('player/guide/favorites', { json: { channels } }),
      )
    ).channels ?? []
  );
}

export const keywordQuery = (name: string) =>
  queryOptions({
    queryKey: ['player', 'keyword', name],
    queryFn: () =>
      readJson<{ found?: boolean; movies?: ExtraTitle[]; shows?: ExtraTitle[] }>(
        apiClient.get('player/keyword', { searchParams: { name } }),
      ),
    staleTime: 30 * MINUTE,
    retry: false,
  });

// ── titles you don't own, and asking for them ──────────────────────────

export interface TmdbTitle extends MovieDetail {
  redirect?: { source: string; kind: 'movie' | 'show'; id: number };
  poster_url?: string | null;
  backdrop_url?: string | null;
  season_count?: number | null;
  network?: string | null;
  trailer?: { key: string; name?: string | null } | null;
  recommendations?: ExtraTitle[];
}

/** the video side's tmdb detail (redirects to the library title when owned) */
export const tmdbTitleQuery = (kind: 'movie' | 'show', tmdbId: number) =>
  queryOptions({
    queryKey: ['player', 'tmdb', kind, tmdbId],
    queryFn: () => readJson<TmdbTitle>(apiClient.get(`video/tmdb/${kind}/${tmdbId}`)),
    staleTime: 30 * MINUTE,
    retry: false,
  });

export type RequestMode = 'download' | 'ask' | 'none';

/** what this profile may do per kind: get it, ask for it, or neither */
export const requestOptionsQuery = () =>
  queryOptions({
    queryKey: ['player', 'request-options'],
    queryFn: async () =>
      (
        await apiClient
          .get('video/requests/options')
          .json<{ modes?: { movie?: RequestMode; show?: RequestMode; youtube?: RequestMode } }>()
      ).modes ?? {},
    staleTime: 5 * MINUTE,
  });

/** where a title you don't own stands for this profile, by the same rule the
 *  manager's posters and the seerr api use (core/video/title_status.py):
 *  'available' nothing to ask for, 'mine' you asked, 'on_the_way' it's on the
 *  wishlist or being fetched, 'others' someone else asked, 'open' ask away */
export interface TitleStanding {
  status?: string | null;
  request?: 'available' | 'mine' | 'on_the_way' | 'others' | 'open';
}

export const titleStandingQuery = (kind: 'movie' | 'show', tmdbId: number) =>
  queryOptions({
    queryKey: ['player', 'title-standing', kind, tmdbId],
    queryFn: async () => {
      const res = await apiClient.get(`video/title-status/${kind}/${tmdbId}`, {
        throwHttpErrors: false,
      });
      if (!res.ok) return {} as TitleStanding;
      return (await res.json()) as TitleStanding;
    },
    staleTime: MINUTE,
    retry: false,
  });

export type RequestResult =
  | { state: 'got' }
  | { state: 'asked'; already: boolean }
  | { state: 'on-the-way' }
  | { state: 'owned' }
  | { state: 'error'; message: string };

/** file it through the video side's own request route: its rules, its quotas */
export async function requestTitle(body: {
  kind: 'movie' | 'show' | 'episode';
  tmdb_id: number;
  title: string;
  season?: number;
  episode?: number;
  year?: number | string | null;
  poster_url?: string | null;
  /** a profile that may download (admins always) gets it now: straight to the wishlist */
  get?: boolean;
}): Promise<RequestResult> {
  const res = await apiClient.post('video/requests', { json: body, throwHttpErrors: false });
  let data: {
    success?: boolean;
    got?: boolean;
    asked?: boolean;
    already?: boolean;
    on_the_way?: boolean;
    error?: string;
    message?: string;
  } = {};
  try {
    data = await res.json();
  } catch {
    data = {};
  }
  if (data.success && data.got) return { state: 'got' };
  if (data.success) return { state: 'asked', already: !!data.already };
  if (data.on_the_way) return { state: 'on-the-way' };
  if ((data.error ?? '').toLowerCase().includes('already in the library'))
    return { state: 'owned' };
  return { state: 'error', message: data.message || data.error || 'Could not ask for it' };
}

export type MusicTrackRequestResult =
  | { state: 'wishlist' }
  | { state: 'requested' }
  | { state: 'owned' }
  | { state: 'error'; message: string };

/** Put a missing album track onto this profile's wishlist (or pending music request queue). */
export async function requestMusicTrack(body: {
  title: string;
  artist: string;
  album?: string | null;
  album_id?: number | null;
  artist_id?: number | null;
  track_id?: number | string | null;
  track_number?: number | null;
  disc_number?: number | null;
  duration_ms?: number | null;
  year?: number | null;
  image_url?: string | null;
}): Promise<MusicTrackRequestResult> {
  const res = await apiClient.post('player/music/request-track', {
    json: body,
    throwHttpErrors: false,
  });
  let data: {
    success?: boolean;
    skipped?: boolean;
    mode?: 'download' | 'ask';
    error?: string;
    message?: string;
  } = {};
  try {
    data = await res.json();
  } catch {
    data = {};
  }
  if (data.success && data.skipped) return { state: 'owned' };
  if (data.success) return { state: data.mode === 'ask' ? 'requested' : 'wishlist' };
  return { state: 'error', message: data.message || data.error || 'Could not request track' };
}

/** the media server's own resume list, as the video side's dashboard shows it */
export const serverResumeQuery = () =>
  queryOptions({
    queryKey: ['player', 'continue', 'server'],
    queryFn: async () =>
      (await apiClient.get('video/dashboard/continue-watching').json<{ items?: ServerResume[] }>())
        .items ?? [],
    staleTime: 60_000,
    refetchOnWindowFocus: true,
    meta: KEEP,
  });

// ── discover: the video side's tmdb lists, owned titles stamped ────────

export const discoverListQuery = (key: string, pages = 2) =>
  queryOptions({
    queryKey: ['player', 'discover', key, pages],
    queryFn: async () =>
      (
        await apiClient
          .get('video/discover/list', { searchParams: { key, pages } })
          .json<{ items?: ExtraTitle[] }>()
      ).items ?? [],
    staleTime: 30 * MINUTE,
    retry: false,
    meta: KEEP,
  });

/** one wall blended from tmdb's picks for titles you own (more votes rank higher) */
export const discoverForYouQuery = () =>
  queryOptions({
    queryKey: ['player', 'discover', 'foryou'],
    queryFn: async () =>
      (await apiClient.get('video/discover/foryou').json<{ items?: ExtraTitle[] }>()).items ?? [],
    staleTime: 30 * MINUTE,
    retry: false,
  });

/** "more like <a title you own>" rails */
export const discoverMoreLikeQuery = () =>
  queryOptions({
    queryKey: ['player', 'discover', 'morelike'],
    queryFn: async () =>
      (
        await apiClient
          .get('video/discover/morelike')
          .json<{ rails?: { title: string; items: ExtraTitle[] }[] }>()
      ).rails ?? [],
    staleTime: 30 * MINUTE,
    retry: false,
    meta: KEEP,
  });

export interface StudioCollection {
  id: number;
  name: string;
  media_type: 'movie' | 'show';
  summary?: string | null;
  poster?: string | null;
  member_posters?: string[];
  pinned?: boolean;
  /** franchise | chart | studio | network | theme | list | people | other */
  group?: string;
  /** library ids of the members this profile can see */
  members: number[];
  /** list members not in the library */
  missing?: number;
  /** its own row on home (the effective switch: an admin's choice, or the default) */
  home?: boolean;
  /** a live channel in the guide */
  guide?: boolean;
  home_explicit?: boolean;
  guide_explicit?: boolean;
  home_default?: boolean;
  guide_default?: boolean;
  /** the home row's title: the name, with movies / shows added when two share it */
  home_title?: string | null;
  seasonal?: boolean;
}

export interface CollectionPlacement {
  home: boolean;
  guide: boolean;
  home_explicit: boolean;
  guide_explicit: boolean;
  home_default: boolean;
  guide_default: boolean;
}

/** admin: a collection's home row and guide channel. null = back to the default */
export async function setCollectionPlacement(
  id: number,
  body: { home?: boolean | null; guide?: boolean | null },
): Promise<CollectionPlacement> {
  return apiClient
    .put(`player/collections/${id}/placement`, { json: body })
    .json<CollectionPlacement>();
}

/** the collections built in collection studio, with what you can see of each */
export const studioCollectionsQuery = () =>
  queryOptions({
    queryKey: ['player', 'collections'],
    queryFn: async () =>
      (
        await apiClient
          .get('player/collections', { timeout: 60_000 })
          .json<{ collections?: StudioCollection[] }>()
      ).collections ?? [],
    staleTime: 10 * MINUTE,
    meta: KEEP,
  });

export type MakerSort = 'popular' | 'newest' | 'rated';

export interface MakerPage {
  found?: boolean;
  card?: {
    name?: string | null;
    logo?: string | null;
    description?: string | null;
    headquarters?: string | null;
    origin_country?: string | null;
  } | null;
  titles: ExtraTitle[];
  page?: number;
  has_more?: boolean;
}

/** everything a studio or a network made, a page at a time */
export const makerQuery = (kind: 'studio' | 'network', name: string, sort: MakerSort) =>
  infiniteQueryOptions({
    queryKey: ['player', 'maker', kind, name, sort],
    queryFn: async ({ pageParam }) =>
      await apiClient
        .get('player/maker', { searchParams: { kind, name, sort, page: pageParam } })
        .json<MakerPage>(),
    initialPageParam: 1,
    getNextPageParam: (last, all) => (last.has_more ? all.length + 1 : undefined),
    staleTime: 30 * MINUTE,
    retry: false,
  });

export interface TmdbSearchHit {
  kind: 'movie' | 'show' | 'person';
  tmdb_id: number;
  title: string;
  year?: string | number | null;
  poster?: string | null;
  library_id?: number | null;
  known_for?: string | null;
  department?: string | null;
}

/** tmdb's multi-search, as the video side runs it (owned ones stamped, kids capped) */
export const tmdbSearchQuery = (q: string) =>
  queryOptions({
    queryKey: ['player', 'tmdb-search', q],
    queryFn: async () =>
      (
        await apiClient
          .get('video/search', { searchParams: { q } })
          .json<{ results?: TmdbSearchHit[] }>()
      ).results ?? [],
    staleTime: 5 * MINUTE,
    retry: false,
  });

/** tmdb title logos for a few titles ("movie:603") */
export const logosQuery = (items: string[]) =>
  queryOptions({
    queryKey: ['player', 'logos', items],
    queryFn: async () =>
      (
        await apiClient
          .get('player/logos', { searchParams: { items: items.join(',') } })
          .json<{ logos?: Record<string, string | null> }>()
      ).logos ?? {},
    staleTime: 60 * MINUTE,
    enabled: items.length > 0,
  });

// ── home layout, per profile and per screen ────────────────────────────

export const homeLayoutQuery = (device: string) =>
  queryOptions({
    queryKey: ['player', 'home-layout', device],
    queryFn: async () =>
      await apiClient.get('player/home-layout', { searchParams: { device } }).json<{
        layout?: HomeLayout;
        scope?: 'device' | 'all' | null;
        catalog?: LayoutCatalog;
      }>(),
    staleTime: 5 * MINUTE,
    meta: KEEP,
  });

/** save for this screen, or for every screen of the profile ('*') */
export async function saveHomeLayout(layout: unknown, device: string, fromDevice?: string) {
  await apiClient.put('player/home-layout', {
    json: { layout, device, ...(fromDevice ? { from_device: fromDevice } : {}) },
  });
}

/** this screen follows the shared layout again; without a device, all go to the default */
export async function resetHomeLayout(device?: string) {
  await apiClient.delete('player/home-layout', {
    searchParams: device ? { device } : {},
  });
}

// ── the rows of the movies, tv, music and youtube pages ────────────────

export const pageLayoutQuery = (page: string, device: string) =>
  queryOptions({
    queryKey: ['player', 'page-layout', page, device],
    queryFn: async () =>
      await apiClient
        .get(`player/page-layout/${encodeURIComponent(page)}`, { searchParams: { device } })
        .json<{
          layout?: { rows: HomeLayout['rows'] };
          scope?: 'device' | 'all' | null;
          catalog?: LayoutCatalog;
        }>(),
    staleTime: 5 * MINUTE,
  });

/** save for this screen, or for every screen of the profile ('*') */
export async function savePageLayout(
  page: string,
  layout: unknown,
  device: string,
  fromDevice?: string,
) {
  await apiClient.put(`player/page-layout/${encodeURIComponent(page)}`, {
    json: { layout, device, ...(fromDevice ? { from_device: fromDevice } : {}) },
  });
}

/** this screen follows the shared layout again; without a device, the page goes to its default */
export async function resetPageLayout(page: string, device?: string) {
  await apiClient.delete(`player/page-layout/${encodeURIComponent(page)}`, {
    searchParams: device ? { device } : {},
  });
}

// ── the music page's listening rows ────────────────────────────────────

export interface ListeningAlbum {
  album_id: number;
  title: string;
  artist: string | null;
  year: number | null;
  image_url: string | null;
  plays?: number;
}
export interface ListeningArtist {
  artist_id: number;
  name: string;
  plays: number;
  image_url: string | null;
}
export interface ListeningTrack {
  track_id: number;
  title: string;
  artist: string | null;
  album_id: number;
  album: string | null;
  plays: number;
  image_url: string | null;
}
export interface MusicListening {
  recent: ListeningAlbum[];
  heavy_rotation: ListeningArtist[];
  top_albums: ListeningAlbum[];
  top_tracks: ListeningTrack[];
  all_time_artists: ListeningArtist[];
}

/** this profile's plays as albums, artists and tracks of its library */
export const musicListeningQuery = () =>
  queryOptions({
    queryKey: ['player', 'music-listening'],
    queryFn: async () => await apiClient.get('player/music/listening').json<MusicListening>(),
    staleTime: 2 * MINUTE,
  });

// ── libraries: their own pages, and who can't see them ─────────────────

/** the video libraries this profile can see */
export const playerLibrariesQuery = () =>
  queryOptions({
    queryKey: ['player', 'libraries'],
    queryFn: async () =>
      (await apiClient.get('player/libraries').json<{ libraries?: PlayerLibrary[] }>()).libraries ??
      [],
    staleTime: 5 * MINUTE,
    meta: KEEP,
  });

// ── watchlist (per profile, in player.db) ──────────────────────────────

export type WatchlistKind = 'movie' | 'show' | 'youtube';

export interface WatchlistItem {
  item_type: WatchlistKind;
  /** a library id, a youtube id, or "tmdb:<id>" for a title you don't own (#2845) */
  item_id: string;
  meta?: ProgressMeta | null;
  added_at: number;
  /** the tmdb id when the server knows it */
  tmdb_id?: number | null;
}

export const watchlistQuery = () =>
  queryOptions({
    queryKey: ['player', 'watchlist'],
    queryFn: async () =>
      (await apiClient.get('player/watchlist').json<{ items?: WatchlistItem[] }>()).items ?? [],
    staleTime: MINUTE,
  });

export async function addToWatchlist(
  item_type: WatchlistKind,
  item_id: string,
  meta?: ProgressMeta,
) {
  await apiClient.put('player/watchlist', { json: { item_type, item_id, meta } });
}

export async function removeFromWatchlist(item_type: WatchlistKind, item_id: string) {
  await apiClient.delete('player/watchlist', { searchParams: { item_type, item_id } });
}

// ── watchlist sync with plex, jellyfin and emby (#2845) ─────────────────

export type WatchlistService = 'plex' | 'jellyfin';
export type SyncDirection = 'import' | 'export' | 'both';

export interface WatchlistSyncCounts {
  added_here: number;
  removed_here: number;
  added_there: number;
  removed_there: number;
  not_on_service?: number;
  waiting: number;
  held: number;
  here: number;
  there: number;
}

export interface WatchlistSyncService {
  service: WatchlistService;
  available: boolean;
  connected: boolean;
  account: string;
  direction: SyncDirection;
  auto: boolean;
  last_run: number | null;
  last_ok: number | null;
  last_error: string | null;
  counts: WatchlistSyncCounts | null;
  synced_once: boolean;
  holds: string;
  can_use_server_account?: boolean;
  uses_server_account?: boolean;
  user_set?: boolean;
}

export interface WatchlistSyncStatus {
  enabled: boolean;
  is_admin: boolean;
  services: WatchlistSyncService[];
}

export interface SyncTitle {
  kind: 'movie' | 'show';
  tmdb_id: number;
  title: string;
  year: number | null;
}

export interface WatchlistSyncResult {
  status: 'ok' | 'partial' | 'error' | 'preview';
  error?: string;
  counts?: WatchlistSyncCounts & { here?: number; there?: number };
  warnings?: string[];
  errors?: string[];
  first_sync?: boolean;
  to_watchlist?: SyncTitle[];
  off_watchlist?: SyncTitle[];
  to_service?: SyncTitle[];
  off_service?: SyncTitle[];
  held?: number;
  services?: WatchlistSyncService[];
}

export const watchlistSyncQuery = () =>
  queryOptions({
    queryKey: ['player', 'watchlist-sync'],
    queryFn: () => apiClient.get('player/watchlist/sync').json<WatchlistSyncStatus>(),
    staleTime: 30_000,
  });

/** what you play, on your Discord profile (core/playback/discord_status.py) */
export interface DiscordStatus {
  on: boolean;
  /** there's an application ID to use */
  ready: boolean;
  /** the helper asked in the last half minute */
  helper_connected: boolean;
  /** an admin only, from here down: on the server's own Discord */
  here?: boolean;
  here_found?: boolean;
  here_problem?: string;
  application_id?: string;
  built_in?: boolean;
}

export const discordStatusQuery = () =>
  queryOptions({
    queryKey: ['player', 'discord'],
    queryFn: () => apiClient.get('player/discord').json<DiscordStatus>(),
    // is the helper there yet? only asked while the settings are open
    refetchInterval: (q) => (q.state.data?.on ? 5000 : false),
  });

export const saveDiscordStatus = (changes: {
  on?: boolean;
  here?: boolean;
  new_link?: boolean;
  application_id?: string;
}) => apiClient.put('player/discord', { json: changes }).json<DiscordStatus>();

export const setWatchlistSyncEnabled = (enabled: boolean) =>
  apiClient
    .put('player/watchlist/sync/enabled', { json: { enabled } })
    .json<{ enabled: boolean }>();

export const startPlexWatchlistPin = () =>
  apiClient.post('player/watchlist/sync/plex/pin').json<{ pin_id: number; url: string }>();

export const checkPlexWatchlistPin = (pinId: number) =>
  apiClient
    .post(`player/watchlist/sync/plex/pin/${pinId}`)
    .json<{ connected: boolean; services?: WatchlistSyncService[] }>();

export const connectWatchlistService = (service: WatchlistService, serverAccount = false) =>
  apiClient
    .post(`player/watchlist/sync/${service}/connect`, { json: { server_account: serverAccount } })
    .json<{ services: WatchlistSyncService[] }>();

export const updateWatchlistSync = (
  service: WatchlistService,
  body: { direction?: SyncDirection; auto?: boolean },
) =>
  apiClient
    .put(`player/watchlist/sync/${service}`, { json: body })
    .json<{ services: WatchlistSyncService[] }>();

export const disconnectWatchlistService = (service: WatchlistService) =>
  apiClient.delete(`player/watchlist/sync/${service}`).json<{ services: WatchlistSyncService[] }>();

export const runWatchlistSync = (
  service: WatchlistService,
  body: { preview?: boolean; force?: boolean } = {},
) =>
  apiClient
    .post(`player/watchlist/sync/${service}/run`, { json: body, timeout: 120_000 })
    .json<WatchlistSyncResult>();

export interface ArtistQueueRow {
  track_id: number;
  track_title: string;
  duration?: number | null;
  album_id: number;
  album_title?: string | null;
  album_image_url?: string | null;
  artist_name?: string | null;
  file_state: 'active' | 'missing';
}

/** what an artist's play button queues: their tracks on disk, credits included.
 *  more: they have more than these */
export async function artistQueue(
  artistId: number,
): Promise<{ rows: ArtistQueueRow[]; more: boolean }> {
  const body = await apiClient
    .get(`library/v2/artists/${artistId}/play-queue`, { searchParams: { limit: 500 } })
    .json<{ files?: ArtistQueueRow[]; pagination?: { has_next?: boolean } }>();
  return {
    rows: (body.files ?? []).filter((f) => f.file_state === 'active'),
    more: Boolean(body.pagination?.has_next),
  };
}

/** how an item plays: its length, parts and chapters (an audiobook's, read from its files) */
export const playableQuery = (itemType: string, itemId: string) =>
  queryOptions({
    queryKey: ['player', 'playable', itemType, itemId],
    queryFn: async () =>
      await apiClient
        .get(`player/playable/${itemType}/${encodeURIComponent(itemId)}`)
        .json<{ duration?: number; chapters?: { start: number; title: string }[] }>(),
    staleTime: 10 * MINUTE,
    retry: false,
  });

/**
 * a movie's or an episode's chapters with their pictures, for its detail
 * page. the server answers from what it already knows (never reads the file),
 * so it's instant; none until the file's been played or its pictures made.
 */
export const chaptersQuery = (itemType: string, itemId: string, part?: number | string | null) =>
  queryOptions({
    queryKey: ['player', 'chapters', itemType, itemId, part ?? null],
    queryFn: async () => {
      const body = await apiClient
        .get(`player/chapters/${itemType}/${encodeURIComponent(itemId)}`, {
          searchParams: part ? { part: String(part) } : {},
        })
        .json<{ chapters?: Chapter[] }>();
      return (body.chapters ?? []).map((c) => ({ ...c, thumb: c.thumb ? appURL(c.thumb) : null }));
    },
    staleTime: 10 * MINUTE,
    retry: false,
  });

// ── player media issue reports (all media types) ───────────────────────

export type PlayerIssueItemType =
  | 'movie'
  | 'episode'
  | 'youtube'
  | 'home'
  | 'track'
  | 'podcast'
  | 'podcast_episode'
  | 'audiobook'
  | 'music_video'
  | 'commercial'
  | 'show'
  | 'season';

export type PlayerIssueCategory =
  | 'playback'
  | 'audio'
  | 'subtitles'
  | 'metadata'
  | 'quality'
  | 'other';

export interface PlayerIssue {
  id: number;
  profile_id: number;
  profile_name: string;
  item_type: PlayerIssueItemType;
  item_id: string;
  title: string;
  subtitle: string;
  file_path: string;
  category: PlayerIssueCategory;
  note: string;
  position_sec: number;
  status: 'open' | 'resolved' | 'dismissed';
  admin_note: string;
  created_at: number;
  resolved_at?: number | null;
}

export interface PlayerIssuesResponse {
  success: boolean;
  can_manage: boolean;
  open_count: number;
  issues: PlayerIssue[];
}

export const playerIssuesQuery = (status?: string) =>
  queryOptions({
    queryKey: ['player', 'issues', status ?? 'all'],
    queryFn: () =>
      apiClient
        .get('player/issues', { searchParams: status ? { status } : {} })
        .json<PlayerIssuesResponse>(),
    staleTime: 30_000,
  });

export async function reportPlayerIssue(payload: {
  item_type: PlayerIssueItemType;
  item_id: string;
  title: string;
  subtitle?: string;
  category: PlayerIssueCategory;
  note?: string;
  position_sec?: number;
  /** which copy, for a title with more than one file */
  part?: string;
}): Promise<{ success: boolean; issue: PlayerIssue }> {
  return apiClient.post('player/issues', { json: payload }).json();
}

export async function updatePlayerIssue(
  issueId: number,
  changes: { status?: 'open' | 'resolved' | 'dismissed'; admin_note?: string },
): Promise<{ success: boolean; issue: PlayerIssue }> {
  return apiClient.put(`player/issues/${issueId}`, { json: changes }).json();
}

// ── notifications (core/player/notifications.py) ────────────────────────

export type NotificationKind =
  | 'new_episode'
  | 'featured_movie'
  | 'watchlist_available'
  | 'request_done'
  | 'season_premiere'
  | 'leaving_soon'
  | 'download_ready'
  | 'party_invite'
  | 'admin_message'
  | 'new_music'
  | 'home_memories'
  | 'digest'
  | 'test';

export interface PlayerNotification {
  id: number;
  kind: NotificationKind;
  title: string;
  body: string;
  image: string | null;
  /** a /player path */
  link: string | null;
  created_at: number;
  read: boolean;
  group_key?: string | null;
}

export interface NotificationList {
  notifications: PlayerNotification[];
  unread: number;
  latest_id: number;
}

export interface NotificationPrefs {
  kinds: Record<string, boolean>;
  featured_not_in_library: boolean;
  memories_time: string;
  quiet_hours: boolean;
  quiet_start: string;
  quiet_end: string;
  digest: boolean;
  digest_time: string;
  timezone: string;
}

export interface NotificationKindInfo {
  id: string;
  label: string;
  help: string;
  default: boolean;
  locked?: boolean;
  device?: string;
}

export const notificationsQuery = () =>
  queryOptions({
    queryKey: ['player', 'notifications'],
    queryFn: async () =>
      apiClient
        .get('player/notifications', { searchParams: { limit: 50 } })
        .json<NotificationList>(),
    staleTime: 30_000,
  });

export const notificationPrefsQuery = () =>
  queryOptions({
    queryKey: ['player', 'notification-prefs'],
    queryFn: async () =>
      apiClient
        .get('player/notifications/prefs')
        .json<{ prefs: NotificationPrefs; kinds: NotificationKindInfo[] }>(),
    staleTime: 5 * MINUTE,
  });

export async function markNotificationsRead(ids: number[] | 'all'): Promise<void> {
  await apiClient.post('player/notifications/read', {
    json: ids === 'all' ? { all: true } : { ids },
  });
}

export async function deleteNotification(id: number): Promise<void> {
  await apiClient.delete(`player/notifications/${id}`);
}

export type NotificationPrefsChange = Partial<Omit<NotificationPrefs, 'kinds'>> & {
  kinds?: Record<string, boolean>;
};

export async function saveNotificationPrefs(changes: NotificationPrefsChange) {
  return apiClient
    .put('player/notifications/prefs', { json: changes })
    .json<{ prefs: NotificationPrefs; kinds: NotificationKindInfo[] }>();
}

export async function sendTestNotification(): Promise<NotificationList> {
  return apiClient.post('player/notifications/test').json<NotificationList>();
}

// ── item info (scrap/ITEM_INFO_CONTRACT.md) ────────────────────────────

export type InfoItemType =
  | 'movie'
  | 'episode'
  | 'track'
  | 'audiobook'
  | 'podcast_episode'
  | 'home'
  | 'youtube';

export interface InfoRow {
  label: string;
  value: string;
  mono?: boolean;
  copy?: boolean;
}

export interface InfoSection {
  id: string;
  title: string;
  group?: string;
  rows: InfoRow[];
}

export interface ItemInfo {
  item_type: InfoItemType;
  item_id: string;
  title: string;
  subtitle: string;
  artwork: string | null;
  sections: InfoSection[];
}

/** what an item is and what file it is: the server words every value */
export const itemInfoQuery = (type: InfoItemType, id: string) =>
  queryOptions({
    queryKey: ['player', 'info', type, id],
    queryFn: async () => {
      try {
        return await apiClient
          .get(`player/info/${type}/${encodeURIComponent(id)}`)
          .json<ItemInfo & { success: boolean }>();
      } catch (e) {
        throw new Error(await refusalText(e, "Couldn't load this item's info."));
      }
    },
    staleTime: MINUTE,
    retry: false,
  });

// ── games pillar (Desktop /player) ────────────────────────────────────

export interface PlayerGame {
  id: number;
  name: string;
  system: string;
  system_name: string;
  region: string | null;
  revision: string | null;
  igdb_id: number | null;
  summary: string | null;
  genres: string[];
  release_date: string | null;
  year: number | null;
  developer: string | null;
  publisher: string | null;
  rating: number | null;
  age_rating: string | null;
  max_players_offline: number | null;
  max_players_online: number | null;
  coop: boolean;
  splitscreen: boolean;
  cover_url: string | null;
  boxart_url: string | null;
  backdrop_url: string | null;
  roms_owned: number;
  roms_total: number;
  imported_at: string | null;
  has_sram: boolean;
  has_instant_resume: boolean;
  last_played_at: string | null;
  /** this profile's time in it, from its play sessions */
  play_seconds?: number;
  /** a multi-disc game: how many discs (0 for one disc or a cart) */
  disc_count?: number;
  /** this profile's star */
  favorite?: boolean;
}

export interface PlayerGameSystem {
  code: string;
  name: string;
  owned_games: number;
}

export interface PlayerContinueGame {
  game_id: number;
  game_name: string;
  system: string;
  last_played_at: string | null;
  has_instant_resume: boolean;
  has_sram: boolean;
  boxart_url: string | null;
}

export interface PlayerLiveGameSession {
  id: string;
  game_id: number;
  game_name: string;
  system_code: string;
  system_name?: string;
  core_id: string;
  host_profile_id: number;
  driver_profile_id: number;
  state: string;
  hls_url: string | null;
  viewer_count: number;
  coop_available: boolean;
  max_players: number;
  slots?: Record<string, { profile_id: number; client_kind: string; local: boolean }>;
  started_at: string;
  boxart_url: string | null;
}

export interface PlayerGamesReadiness {
  ready: boolean;
  missing: string[];
  library_folder_set: boolean;
  bios_folder_set: boolean;
  owned_games: number;
  systems_count: number;
  cores_installed: number;
  cores_total: number;
  bios_ready_systems: number;
  bios_missing_systems: number;
}

export interface PlayerGamesCatalog {
  ready: boolean;
  missing: string[];
  profile_id: number;
  games: PlayerGame[];
  systems: PlayerGameSystem[];
  /** this profile's favorite games, newest first (owned ones) */
  favorites?: number[];
  continue_playing: PlayerContinueGame[];
  live_sessions: PlayerLiveGameSession[];
  readiness: PlayerGamesReadiness;
}

export const playerGamesCatalogQuery = () =>
  queryOptions({
    queryKey: ['player', 'games', 'catalog'] as const,
    queryFn: async () => apiClient.get('games/player/catalog').json<PlayerGamesCatalog>(),
    staleTime: 30_000,
    retry: false,
    meta: KEEP,
  });

/** star or unstar a game for this profile */
export async function setGameFavorite(gameId: number, on: boolean): Promise<void> {
  await apiClient.post(`games/favorites/${gameId}`, { json: { on } }).json();
}

/** "23 h 40 m", "45 m", "" when never played */
export function playTimeText(seconds: number | null | undefined): string {
  const s = Math.max(0, Math.round(seconds ?? 0));
  if (s < 60) return '';
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return h ? `${h} h${m ? ` ${m} m` : ''}` : `${m} m`;
}

// ── link a device by the code on its screen (DESIGN-CONNECT 11) ──

export interface DeviceLinkStatus {
  success: boolean;
  /** the connect service is reachable and hands out short codes */
  available: boolean;
  /** this profile may claim a code */
  allowed: boolean;
  words: string | null;
  /** this server's fingerprint, for the device's Verify step; null when not allowed */
  fingerprint: string | null;
  /** the device joins as whoever approves it (the setting is on) */
  binds_profile: boolean;
  profile_name: string | null;
  own_devices: boolean;
  is_admin: boolean;
}

export interface DeviceLinkClaim {
  claim_id: string;
  code: string;
  device_name: string;
  app: string;
  app_version: string;
  binds_profile: boolean;
  seconds_left: number;
}

export const deviceLinkQuery = () =>
  queryOptions({
    queryKey: ['player', 'device-link'],
    queryFn: () => apiClient.get('devices/link').json<DeviceLinkStatus>(),
    staleTime: 15_000,
  });

export const claimDeviceCode = (code: string) =>
  readJson<{ success: boolean; claim: DeviceLinkClaim; profile_name: string | null }>(
    apiClient.post('devices/link/claim', { json: { code } }),
  );

export const approveDeviceLink = (claimId: string) =>
  readJson<{ success: boolean; device_name: string; binds_profile: boolean }>(
    apiClient.post(`devices/link/${encodeURIComponent(claimId)}/approve`),
  );

export const denyDeviceLink = (claimId: string) =>
  readJson<{ success: boolean }>(
    apiClient.post(`devices/link/${encodeURIComponent(claimId)}/deny`),
  );

export const setOwnDeviceLinking = (own_devices: boolean) =>
  readJson<{ success: boolean; own_devices: boolean }>(
    apiClient.put('devices/link/settings', { json: { own_devices } }),
  );
