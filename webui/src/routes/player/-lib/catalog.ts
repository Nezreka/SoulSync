/**
 * the video catalog arrives as positional rows to stay small on a big
 * library (core/player/catalog.py MOVIE_FIELDS / SHOW_FIELDS). this turns
 * them back into objects, by the field names the server sends with them, so
 * a reordered column can never be read as the wrong thing.
 */

import type {
  CatalogEpisode,
  CatalogMovie,
  CatalogProgress,
  CatalogRecentEpisode,
  CatalogShow,
  CatalogYoutube,
  PlayerLibrary,
  VideoCatalog,
  CatalogHome,
} from '../-player.types';

export interface CatalogWire {
  fields?: { movie?: string[]; show?: string[] };
  genres?: Record<string, string>;
  movies?: unknown[][];
  shows?: unknown[][];
  recent_episodes?: CatalogRecentEpisode[];
  youtube?: CatalogYoutube[];
  /** clips of home libraries switched into the guide (guide pool only) */
  home?: CatalogHome[];
  kinds?: VideoCatalog['kinds'];
  libraries?: PlayerLibrary[];
  /** this profile's watched ids and part watched places (api/player.py video-catalog) */
  watched?: VideoCatalog['watched'];
  progress?: CatalogProgress;
  /** the guide's clock: only sent with the day's frozen pool */
  clock?: { tz?: string | null; offset_minutes?: number | null } | null;
}

function reader(fields: string[] | undefined) {
  const index = new Map((fields ?? []).map((name, i) => [name, i]));
  return (row: unknown[], name: string): unknown => {
    const i = index.get(name);
    return i === undefined ? undefined : row[i];
  };
}

const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const str = (v: unknown): string | null => (typeof v === 'string' && v ? v : null);

/**
 * this profile's place on a title from the catalog's watched ids and
 * progress map, so every card made from it draws the same bar and check.
 * a row the server already put its own place on keeps it.
 */
export function placeOn<
  T extends { position_seconds?: number; duration_seconds?: number | null; watched?: boolean },
>(
  item: T,
  kind: 'movie' | 'episode' | 'youtube',
  id: string | number,
  watched: Set<string> | undefined,
  progress: CatalogProgress | undefined,
  length: number | null,
): T {
  if (item.position_seconds !== undefined || item.watched !== undefined) return item;
  if (!watched && !progress) return item;
  const place = progress?.[kind]?.[String(id)];
  return {
    ...item,
    position_seconds: place ? place.position_seconds : 0,
    duration_seconds: place?.duration_seconds ?? item.duration_seconds ?? length,
    watched: !place && !!watched?.has(String(id)),
  };
}

export function decodeCatalog(wire: CatalogWire): VideoCatalog {
  const genreName = (ids: unknown): string[] =>
    Array.isArray(ids)
      ? ids.map((id) => wire.genres?.[String(id)]).filter((g): g is string => !!g)
      : [];

  const seen = wire.watched
    ? {
        movie: new Set(wire.watched.movie ?? []),
        episode: new Set(wire.watched.episode ?? []),
        youtube: new Set(wire.watched.youtube ?? []),
      }
    : undefined;
  const m = reader(wire.fields?.movie);
  const movies: CatalogMovie[] = (wire.movies ?? []).map((row) => {
    const movie: CatalogMovie = {
      id: Number(m(row, 'id')),
      title: str(m(row, 'title')) ?? '',
      year: num(m(row, 'year')),
      runtime_seconds: num(m(row, 'runtime_seconds')),
      content_rating: str(m(row, 'content_rating')),
      rating: num(m(row, 'rating')),
      genres: genreName(m(row, 'genre_ids')),
      added_at: str(m(row, 'added_at')),
      has_poster: !!m(row, 'has_poster'),
      has_backdrop: !!m(row, 'has_backdrop'),
      studio: str(m(row, 'studio')),
      tmdb_id: num(m(row, 'tmdb_id')),
      collection_id: num(m(row, 'collection_id')),
      collection: str(m(row, 'collection')),
      library_id: num(m(row, 'library_id')),
    };
    return placeOn(movie, 'movie', movie.id, seen?.movie, wire.progress, movie.runtime_seconds);
  });

  const sh = reader(wire.fields?.show);
  const shows: CatalogShow[] = (wire.shows ?? []).map((row) => {
    const episodes = (sh(row, 'episodes') as CatalogEpisode[] | undefined) ?? [];
    return {
      id: Number(sh(row, 'id')),
      title: str(sh(row, 'title')) ?? '',
      year: num(sh(row, 'year')),
      network: str(sh(row, 'network')),
      content_rating: str(sh(row, 'content_rating')),
      rating: num(sh(row, 'rating')),
      genres: genreName(sh(row, 'genre_ids')),
      added_at: str(sh(row, 'added_at')),
      has_poster: !!sh(row, 'has_poster'),
      has_backdrop: !!sh(row, 'has_backdrop'),
      episode_count: num(sh(row, 'episode_count')) ?? episodes.length,
      episodes,
      tmdb_id: num(sh(row, 'tmdb_id')),
      library_id: num(sh(row, 'library_id')),
    };
  });

  return {
    libraries: Array.isArray(wire.libraries) ? wire.libraries : [],
    movies,
    shows,
    recent_episodes: (wire.recent_episodes ?? []).map((e) =>
      placeOn(e, 'episode', e.id, seen?.episode, wire.progress, e.runtime_seconds ?? null),
    ),
    youtube: (wire.youtube ?? []).map((v) =>
      placeOn(v, 'youtube', v.id, seen?.youtube, wire.progress, v.duration_seconds),
    ),
    home: Array.isArray(wire.home) ? wire.home : [],
    kinds: wire.kinds ?? { movies: false, shows: false, youtube: false },
    ...(wire.watched ? { watched: wire.watched } : {}),
    ...(wire.progress ? { progress: wire.progress } : {}),
  };
}
