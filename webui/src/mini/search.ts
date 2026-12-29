/** the mini player's search: your library, in one quick read */

import type { DesktopAsk } from '@/platform/desktop';

import { appURL } from '@/platform/url-base';

export interface FoundRow {
  key: string;
  kind: 'Song' | 'Album' | 'Artist';
  title: string;
  line: string;
  art: string;
  ask: DesktopAsk;
}

export interface Found {
  text: string;
  rows: FoundRow[];
  problem?: string;
}

interface Song {
  id: number;
  title: string;
  artist_name?: string | null;
  album_id?: number | null;
}
interface Named {
  id: number;
  title?: string | null;
  name?: string | null;
  artist_name?: string | null;
}

const cover = (kind: string, id?: number | null) =>
  id ? appURL(`/api/library/v2/artwork/${kind}/${id}?size=thumb`) : '';

const starts = (name: string, text: string) =>
  name.toLocaleLowerCase().startsWith(text.toLocaleLowerCase());

export async function find(text: string, signal?: AbortSignal): Promise<Found> {
  const ask = new URLSearchParams({ q: text, songs: '5', albums: '3', artists: '2' });
  let answer: Response;
  try {
    answer = await fetch(appURL(`/api/library/v2/quick-search?${ask}`), { signal });
  } catch {
    return { text, rows: [], problem: "SoulSync doesn't answer right now." };
  }
  if (answer.status === 401) return { text, rows: [], problem: 'Sign in to SoulSync first.' };
  if (!answer.ok) return { text, rows: [], problem: "Your music can't be searched right now." };
  const body = (await answer.json().catch(() => ({}))) as {
    songs?: Song[];
    albums?: Named[];
    artists?: Named[];
  };
  const songs = (body.songs ?? []).map(
    (x): FoundRow => ({
      key: `song${x.id}`,
      kind: 'Song',
      title: x.title,
      line: x.artist_name ?? 'Song',
      art: cover('album', x.album_id),
      ask: { song: x },
    }),
  );
  const albums = (body.albums ?? []).map(
    (x): FoundRow => ({
      key: `album${x.id}`,
      kind: 'Album',
      title: x.title ?? '',
      line: ['Album', x.artist_name].filter(Boolean).join(' · '),
      art: cover('album', x.id),
      ask: { album: x.id },
    }),
  );
  const artists = (body.artists ?? []).map(
    (x): FoundRow => ({
      key: `artist${x.id}`,
      kind: 'Artist',
      title: x.name ?? '',
      line: 'Artist',
      art: cover('artist', x.id),
      ask: { artist: x.id },
    }),
  );
  // a name typed out is the artist, before the songs that have it somewhere
  const [first, rest] = [
    artists.filter((x) => starts(x.title, text)),
    artists.filter((x) => !starts(x.title, text)),
  ];
  return { text, rows: [...first, ...songs, ...albums, ...rest] };
}
