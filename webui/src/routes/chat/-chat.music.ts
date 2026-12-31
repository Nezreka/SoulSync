/**
 * posting the music cards (chat.js shareNowPlaying / searchWanted /
 * postWantedCard): what's playing becomes a Now Playing card, a metadata
 * search result becomes a Wanted card. the server re-checks both
 * (core/chat_codec.py np_of / want_of); this keeps the card honest before
 * it goes out, and keeps art to links a receiver can load.
 */

import { t as i18nT } from '@/i18n';

export interface NowPlayingMeta {
  t: string;
  a: string;
  al: string;
  src: string;
  id: string;
  img: string;
  dur: number;
  br: number;
}

export interface WantedItem {
  name: string;
  artist: string;
  artist_id: string;
  artist_image: string;
  album: string;
  album_id: string;
  type: string;
  year: string;
  source: string;
  id: string;
  image_url: string;
  total_tracks?: number;
  duration_ms?: number;
  track_number?: number;
  disc_number?: number;
}

/** art a receiver can load: a web link or one of our api paths */
export function safeArt(url: unknown): string {
  const s = String(url ?? '');
  return /^https?:\/\//.test(s) || s.startsWith('/api/') ? s : '';
}

/** the source prefix the player keeps on ids and names ("library||Song") */
function unprefix(s: unknown): string {
  return String(s ?? '').replace(/^[a-z0-9_-]+\|\|/i, '');
}

type Track = Record<string, unknown>;

/** the player's current track as a card, or null when nothing's playing */
export function nowPlayingMeta(
  cur: Track | null | undefined,
  mediaSeconds?: number,
): NowPlayingMeta | null {
  if (!cur || (!cur.title && !cur.name)) return null;
  let dur = 0;
  if (Number(cur.duration_ms) > 0) dur = Math.round(Number(cur.duration_ms));
  else if (Number(cur.duration) > 0) {
    const d = Number(cur.duration);
    // seconds or ms, whichever the source gave
    dur = d > 1000 ? Math.round(d) : Math.round(d * 1000);
  } else if (mediaSeconds && Number.isFinite(mediaSeconds) && mediaSeconds > 0) {
    dur = Math.round(mediaSeconds * 1000);
  }
  return {
    t: unprefix(cur.title || cur.name || 'Unknown Track'),
    a: unprefix(cur.artist || 'Unknown Artist'),
    al: unprefix(cur.album || ''),
    src: String(cur.source || (cur.is_library ? 'library' : 'stream')),
    id: String(cur.id ?? ''),
    img: safeArt(cur.image_url || cur.album_cover_url || cur.thumb_url || ''),
    dur,
    br: Number(cur.bitrate) || 0,
  };
}

export function nowPlayingText(np: NowPlayingMeta): string {
  return `🎵 Now Playing: ${np.a} - ${np.t}${np.al ? ` (${np.al})` : ''}`;
}

type Img = string | { url?: string } | undefined;
function firstImage(images: unknown): string {
  const i = Array.isArray(images) ? (images[0] as Img) : undefined;
  return typeof i === 'string' ? i : (i?.url ?? '');
}

interface SearchArtist {
  id?: unknown;
  name?: string;
  image_url?: string;
  images?: unknown;
}

/** an enhanced-search answer as Wanted rows: albums first, then tracks, 15 each */
export function wantedItems(data: Record<string, unknown> | null | undefined): WantedItem[] {
  if (!data) return [];
  const primary = String(data.metadata_source || data.primary_source || 'spotify');
  const artists = new Map<string, { id: string; img: string }>();
  for (const ar of (data.artists || data.spotify_artists || []) as SearchArtist[]) {
    const key = (ar.name ?? '').toLowerCase().trim();
    if (key && !artists.has(key))
      artists.set(key, { id: String(ar.id ?? ''), img: ar.image_url || firstImage(ar.images) });
  }
  const artistOf = (name: string, first?: SearchArtist) => {
    const known = artists.get(name.toLowerCase().trim());
    return { img: first?.image_url || known?.img || '', id: String(first?.id || known?.id || '') };
  };
  const out: WantedItem[] = [];
  const albums = (data.albums || data.spotify_albums || data.results || []) as Record<
    string,
    unknown
  >[];
  for (const al of albums.slice(0, 15)) {
    const arts = al.artists as SearchArtist[] | undefined;
    const artist = String(al.artist || arts?.[0]?.name || '');
    const ar = artistOf(artist, arts?.[0]);
    const name = String(al.name || al.title || '');
    out.push({
      name,
      artist,
      artist_id: ar.id,
      artist_image: ar.img,
      album: name,
      album_id: String(al.id ?? ''),
      type: String(al.album_type || 'album'),
      year: al.release_date ? String(al.release_date).slice(0, 4) : String(al.year ?? ''),
      source: String(al.source || primary),
      id: String(al.id ?? ''),
      image_url: String(
        al.image_url ||
          firstImage(al.images) ||
          al.cover_xl ||
          al.cover_big ||
          al.cover_medium ||
          '',
      ),
      total_tracks: Number(al.total_tracks) || 0,
    });
  }
  const tracks = (data.tracks || data.spotify_tracks || []) as Record<string, unknown>[];
  for (const tr of tracks.slice(0, 15)) {
    const arts = tr.artists as SearchArtist[] | undefined;
    const artist = String(tr.artist || arts?.[0]?.name || '');
    const ar = artistOf(artist, arts?.[0]);
    const album = tr.album as
      | string
      | { name?: string; id?: unknown; images?: unknown }
      | undefined;
    out.push({
      name: String(tr.name || tr.title || ''),
      artist,
      artist_id: ar.id,
      artist_image: ar.img,
      album: typeof album === 'string' ? album : (album?.name ?? ''),
      album_id: typeof album === 'object' && album?.id ? String(album.id) : '',
      type: 'track',
      year: tr.release_date ? String(tr.release_date).slice(0, 4) : '',
      source: String(tr.source || primary),
      id: String(tr.id ?? ''),
      image_url: String(
        tr.image_url ||
          firstImage(tr.images) ||
          (typeof album === 'object' ? firstImage(album?.images) : '') ||
          '',
      ),
      duration_ms: Number(tr.duration_ms) || 0,
      track_number: Number(tr.track_number) || 1,
      disc_number: Number(tr.disc_number) || 1,
    });
  }
  return out;
}

/** a Wanted row as the card's envelope, and the text every client sees */
export function wantedCard(item: WantedItem): { text: string; want: Record<string, unknown> } {
  const t = item.name || 'Unknown Title';
  const a = item.artist || 'Unknown Artist';
  const ty = item.type || 'album';
  const y = String(item.year || '').slice(0, 4);
  const want: Record<string, unknown> = {
    t,
    a,
    ty,
    al: item.album || '',
    src: item.source || 'spotify',
    id: String(item.id || ''),
    img: safeArt(item.image_url),
    y,
  };
  const arImg = safeArt(item.artist_image);
  if (arImg) want.ar_img = arImg;
  if (item.artist_id) want.ar_id = String(item.artist_id);
  if (item.album_id) want.al_id = String(item.album_id);
  if (item.duration_ms) want.dur = item.duration_ms;
  if (item.total_tracks) want.tot = item.total_tracks;
  if (item.track_number) want.tn = item.track_number;
  if (item.disc_number) want.disc = item.disc_number;
  return { text: `🔍 In Search Of: [${ty.toUpperCase()}] ${a} - ${t}${y ? ` (${y})` : ''}`, want };
}

/** the metadata sources the Wanted search can ask (chat.js's pills) */
export function wantSources(): readonly [string, string][] {
  return [
    ['auto', i18nT('chat.music.allSources', { defaultValue: 'All Sources' })],
    ['spotify', 'Spotify'],
    ['deezer', 'Deezer'],
    ['itunes', 'Apple Music'],
    ['discogs', 'Discogs'],
    ['musicbrainz', 'MusicBrainz'],
  ];
}
