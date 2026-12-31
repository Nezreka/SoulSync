/**
 * Wave 3: Paste any music link anywhere in the web player search box.
 * Detects Spotify, Apple Music, Tidal, Qobuz, Deezer, YouTube, SoundCloud,
 * Bandcamp, MusicBrainz, Discogs, song.link URLs, spotify: URIs, and MBIDs, and
 * the links that make a playlist (setlist.fm, google maps directions).
 */

import { appURL } from '@/platform/url-base';

export interface ResolvedLinkLibrary {
  in_library: boolean;
  playable: boolean;
  track_id: number | null;
  album_id: number | null;
  artist_id: number | null;
  owned_tracks: number;
  total_tracks: number;
}

export interface ResolvedLinkActions {
  play_now: boolean;
  open_album: boolean;
  open_artist: boolean;
  wishlist: boolean;
  download_now: boolean;
  import_playlist: boolean;
}

export interface CatalogChainStep {
  catalog: string;
  status: string;
}

export interface ResolvedMusicLink {
  available: boolean;
  query: string;
  input_service?: string;
  source?: string;
  resolved_via?: string;
  catalog_chain?: CatalogChainStep[];
  kind?: 'track' | 'album' | 'artist' | 'playlist';
  id?: string;
  url?: string;
  title?: string;
  artist?: string;
  album?: string;
  image_url?: string;
  duration_ms?: number;
  release_date?: string;
  total_tracks?: number;
  isrc?: string | null;
  mbid?: string | null;
  tracks?: {
    id: string;
    title: string;
    artist: string;
    album: string;
    duration_ms: number;
    isrc?: string | null;
    image_url?: string;
  }[];
  library?: ResolvedLinkLibrary;
  actions?: ResolvedLinkActions;
  /** holds no songs itself, but makes a playlist (a setlist, a drive) */
  from_link?: boolean;
  error?: string;
}

const MBID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const SPOTIFY_URI_RE = /^spotify:(track|album|artist|playlist):[A-Za-z0-9]+$/i;
const HTTP_LINK_RE = /^https?:\/\/\S+$/i;
const BARE_MUSIC_HOST_RE =
  /^(?:open\.spotify\.com|music\.apple\.com|itunes\.apple\.com|tidal\.com|listen\.tidal\.com|qobuz\.com|open\.qobuz\.com|play\.qobuz\.com|(?:www\.)?deezer\.com|(?:www\.|m\.|music\.)?youtube\.com|youtu\.be|(?:www\.|m\.|on\.)?soundcloud\.com|[a-z0-9-]+\.bandcamp\.com|musicbrainz\.org|(?:www\.)?discogs\.com|song\.link|album\.link|artist\.link|odesli\.co|(?:www\.)?setlist\.fm|maps\.app\.goo\.gl)\/\S+$/i;

export function isMusicLinkInput(raw: string): boolean {
  const s = raw.trim();
  if (!s || /\s/.test(s)) return false;
  return (
    HTTP_LINK_RE.test(s) || SPOTIFY_URI_RE.test(s) || MBID_RE.test(s) || BARE_MUSIC_HOST_RE.test(s)
  );
}

const SERVICE_NAMES: Record<string, string> = {
  spotify: 'Spotify',
  itunes: 'Apple Music',
  tidal: 'Tidal',
  qobuz: 'Qobuz',
  deezer: 'Deezer',
  youtube: 'YouTube',
  soundcloud: 'SoundCloud',
  bandcamp: 'Bandcamp',
  musicbrainz: 'MusicBrainz',
  discogs: 'Discogs',
  songlink: 'song.link',
  setlistfm: 'setlist.fm',
  road_trip: 'Google Maps',
  plugin: 'Plugin',
};

export function formatServiceName(service?: string): string {
  if (!service) return '';
  const base = service.split(':')[0].toLowerCase();
  return SERVICE_NAMES[base] ?? service;
}

export function formatLinkMatchBadge(res: ResolvedMusicLink): string {
  const src = formatServiceName(res.input_service || res.source);
  const via = formatServiceName(res.resolved_via);
  if (src && via && src !== via) return `${src} · matched via ${via}`;
  return via || src || 'Link';
}

export async function resolveMusicLink(
  url: string,
  signal?: AbortSignal,
): Promise<ResolvedMusicLink> {
  const resp = await fetch(appURL('/api/links/resolve'), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url }),
    credentials: 'same-origin',
    signal,
  });
  return (await resp.json()) as ResolvedMusicLink;
}

export async function runLinkAction(
  action: 'wishlist' | 'download',
  item: ResolvedMusicLink,
): Promise<{ success: boolean; added?: number; updated?: number; error?: string }> {
  const resp = await fetch(appURL('/api/links/action'), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action, item }),
    credentials: 'same-origin',
  });
  return (await resp.json()) as {
    success: boolean;
    added?: number;
    updated?: number;
    error?: string;
  };
}
