/** what the playlist and mix editors look things up with */

import { useEffect, useState } from 'react';

import type { Choice } from './token-picker';

async function librarySearch(
  what: 'artists' | 'songs',
  term: string,
  signal: AbortSignal,
): Promise<Choice[]> {
  const q = new URLSearchParams({ search: term, limit: '25' });
  const response = await fetch(`/api/library/v2/${what}?${q}`, { signal });
  const data = (await response.json()) as {
    artists?: { name: string }[];
    songs?: { id: number; title: string; artist_name?: string; artist?: string }[];
  };
  if (what === 'artists')
    return (data.artists ?? []).map((a) => ({ value: a.name, label: a.name }));
  return (data.songs ?? []).map((x) => ({
    value: x.id,
    label: x.title,
    note: x.artist_name ?? x.artist,
  }));
}
export const findArtists = (term: string, signal: AbortSignal) =>
  librarySearch('artists', term, signal);
export const findSongs = (term: string, signal: AbortSignal) =>
  librarySearch('songs', term, signal);

/** the value once it has stood still for a moment */
export function useSettled<T>(value: T, ms: number): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const t = window.setTimeout(() => setSettled(value), ms);
    return () => window.clearTimeout(t);
  }, [value, ms]);
  return settled;
}
