/** what the map asks the server (api/artist_graph.py) */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useMemo } from 'react';

import { apiClient, readJson } from '@/app/api-client';

import type { LibraryAnswer, MapView, MissingAnswer, Scene, SceneAnswer } from './scene';

import { libraryScene, missingScene, smallScene } from './scene';

type NotYet =
  | { state: 'building'; done: number }
  | { state: 'empty' }
  | { state: 'unknown'; name?: string }
  | { state: 'failed'; error?: string };

export type Found = { state: 'ready'; scene: Scene } | NotYet;

/** how long to wait before asking again whether the map is there */
export const ASK_AGAIN_MS = 1200;
const FRESH_MS = 5 * 60_000;
const ROOT = 'artist-map';

const askAgain = (query: { state: { data?: { state: string } } }) =>
  query.state.data?.state === 'building' ? ASK_AGAIN_MS : false;

const libraryQuery = {
  queryKey: [ROOT, 'library'],
  queryFn: () => readJson<LibraryAnswer | NotYet>(apiClient.get('graph/map')),
  staleTime: FRESH_MS,
  refetchInterval: askAgain,
};

/** the map is worked out while you're still reading the page above it */
export function useEarlyMap() {
  const client = useQueryClient();
  return useCallback(() => {
    void client.prefetchQuery(libraryQuery);
  }, [client]);
}

const paths = {
  watchlist: () => 'graph/watchlist',
  genres: (name: string) => `graph/genre?name=${encodeURIComponent(name)}`,
  explore: (name: string) => `graph/explore?name=${encodeURIComponent(name)}`,
};

/** `name`: the genre or the artist, for the two views that are about one */
export function useMap(view: MapView, name: string | null): { found: Found; retry: () => void } {
  const ofLibrary = view === 'genre' || view === 'near' || view === 'new';
  const library = useQuery({ ...libraryQuery, enabled: ofLibrary });
  const missing = useQuery({
    queryKey: [ROOT, 'missing'],
    queryFn: () => readJson<MissingAnswer | NotYet>(apiClient.get('graph/map/new')),
    staleTime: FRESH_MS,
    refetchInterval: askAgain,
    enabled: view === 'new' && library.data?.state === 'ready',
  });
  const small = useQuery({
    queryKey: [ROOT, view, view === 'watchlist' ? '' : name],
    queryFn: () =>
      readJson<SceneAnswer | NotYet>(apiClient.get(paths[view as keyof typeof paths](name ?? ''))),
    staleTime: FRESH_MS,
    refetchInterval: askAgain,
    enabled: !ofLibrary && (view === 'watchlist' || !!name),
  });

  // the library changed between the two answers: the places wouldn't fit
  const apart =
    view === 'new' &&
    library.data?.state === 'ready' &&
    missing.data?.state === 'ready' &&
    library.data.built !== missing.data.built;
  const { refetch: again } = library;
  useEffect(() => {
    if (apart) void again();
  }, [apart, again]);

  const libraryData = library.data;
  const missingData = missing.data;
  const smallData = small.data;
  const found = useMemo((): Found => {
    const building: NotYet = { state: 'building', done: 0 };
    if (!ofLibrary) {
      if (small.isError) return { state: 'failed' };
      if (!smallData) return building;
      if (smallData.state !== 'ready') return smallData;
      return { state: 'ready', scene: smallScene(smallData, view as 'watchlist') };
    }
    if (library.isError) return { state: 'failed' };
    if (!libraryData) return building;
    if (libraryData.state !== 'ready') return libraryData;
    if (view !== 'new') return { state: 'ready', scene: libraryScene(libraryData, view) };
    if (missing.isError) return { state: 'failed' };
    if (!missingData || apart) return building;
    if (missingData.state !== 'ready') return missingData;
    return { state: 'ready', scene: missingScene(libraryData, missingData) };
  }, [
    ofLibrary,
    view,
    libraryData,
    missingData,
    smallData,
    apart,
    library.isError,
    missing.isError,
    small.isError,
  ]);

  const retry = () => {
    if (!ofLibrary) void small.refetch();
    else {
      void library.refetch();
      if (view === 'new') void missing.refetch();
    }
  };
  return { found, retry };
}

export function useWatched(enabled: boolean): Set<number> {
  const { data } = useQuery({
    queryKey: [ROOT, 'watched'],
    queryFn: () => readJson<{ ids: number[] }>(apiClient.get('graph/map/watched')),
    enabled,
    staleTime: 30_000,
  });
  return useMemo(() => new Set(data?.ids), [data]);
}

export interface Card {
  name: string;
  id: number | null;
  ids: Record<string, string>;
  tags: string[];
  genre: string | null;
  known: number;
  songs: number;
  watched: boolean;
  pic: string | null;
  watch: { source: string; id: string } | null;
}

export type Alike = Omit<Card, 'songs' | 'watch'> & { key: string };

const asked = (who: { id: number | null; name: string }) =>
  who.id === null ? `name=${encodeURIComponent(who.name)}` : `id=${who.id}`;

export function useCard(who: { id: number | null; name: string } | null) {
  return useQuery({
    queryKey: [ROOT, 'card', who?.id ?? who?.name],
    queryFn: () => readJson<Card>(apiClient.get(`graph/map/artist?${asked(who!)}`)),
    enabled: who !== null,
    staleTime: 60_000,
    retry: false,
  });
}

export function useAlike(who: { id: number | null; name: string } | null) {
  return useQuery({
    queryKey: [ROOT, 'like', who?.id ?? who?.name],
    queryFn: () =>
      readJson<{ artists: Alike[] }>(apiClient.get(`graph/map/like?${asked(who!)}&limit=30`)),
    enabled: who !== null,
    staleTime: FRESH_MS,
    retry: false,
    select: (d) => d.artists,
  });
}

export function useGenreList(enabled: boolean) {
  return useQuery({
    queryKey: [ROOT, 'genre-list'],
    queryFn: () =>
      readJson<{ state: 'ready'; genres: { name: string; count: number }[] } | NotYet>(
        apiClient.get('graph/genres'),
      ),
    enabled,
    staleTime: FRESH_MS,
    refetchInterval: askAgain,
  });
}

export interface KnownArtist {
  name: string;
  image_url?: string;
}

/** somebody who may not be on the map at all */
export function useArtistSearch(words: string) {
  return useQuery({
    queryKey: [ROOT, 'search', words],
    queryFn: () =>
      readJson<{ artists?: KnownArtist[] }>(
        apiClient.get(`discover/build-playlist/search-artists?query=${encodeURIComponent(words)}`),
      ),
    enabled: words.length > 1,
    staleTime: FRESH_MS,
    retry: false,
    select: (d) => d.artists ?? [],
  });
}

export async function askPictures(ids: number[], names: string[]) {
  const query = [
    ...ids.map((id) => `id=${id}`),
    ...names.map((name) => `name=${encodeURIComponent(name)}`),
  ].join('&');
  return readJson<{ ids: Record<string, string | null>; names: Record<string, string | null> }>(
    apiClient.get(`graph/map/pictures?${query}`),
  );
}

/** adds somebody to the watchlist or takes them off. says whether that worked */
export async function setWatched(
  who: { id: number | null; name: string; watch: Card['watch'] },
  on: boolean,
): Promise<boolean> {
  const id = who.watch?.id ?? (who.id === null ? null : String(who.id));
  if (!id) return false;
  const source = who.watch ? { source: who.watch.source } : {};
  const body = on
    ? { artist_id: id, artist_name: who.name, ...source }
    : { artist_id: id, ...source };
  try {
    const said = await readJson<{ success?: boolean }>(
      apiClient.post(on ? 'watchlist/add' : 'watchlist/remove', { json: body }),
    );
    if (said.success) window.updateWatchlistCount?.();
    return said.success === true;
  } catch {
    return false;
  }
}

export function useMapRefresh() {
  const client = useQueryClient();
  /** after the watchlist changed: who's watched, the cards, and that map */
  return useCallback(() => {
    for (const part of ['watched', 'card', 'like', 'watchlist']) {
      void client.invalidateQueries({ queryKey: [ROOT, part] });
    }
  }, [client]);
}
