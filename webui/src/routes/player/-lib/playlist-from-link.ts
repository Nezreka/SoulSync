/**
 * a link the server makes a playlist of: a show or a tour on setlist.fm, a
 * drive on google maps, a playlist on soundcloud, whatever a plugin reads
 * (core/playlists/from_link.py). it looks first, in the background, and makes
 * nothing until it's told to.
 */

import { apiClient, readJson } from '@/app/api-client';

export type LinkKind = 'setlist' | 'trip' | 'soundcloud' | 'plugin';

export interface LinkLook {
  id: string;
  kind: LinkKind;
  state: 'working' | 'ready' | 'failed';
  /** what it's doing, in words */
  step: string;
  error: string | null;
  found?: {
    name: string;
    count: number;
    about: string | null;
    /** a refresh reads it again */
    refreshes: boolean;
    duration_ms: number | null;
    songs: { title: string; artist: string; why: string | null }[];
  };
}

const SOUNDCLOUD = /^(?:(?:www|m)\.)?soundcloud\.com$/;
const GOOGLE = /^(?:www\.|maps\.)?google\.(?:com|[a-z]{2,3})(?:\.[a-z]{2})?$/;

/** what kind of link it looks like. the server has the last word */
export function linkKind(raw: string): Exclude<LinkKind, 'plugin'> | null {
  const text = raw.trim();
  if (!text || /\s/.test(text)) return null;
  let url: URL;
  try {
    url = new URL(/^[a-z]+:\/\//i.test(text) ? text : `https://${text}`);
  } catch {
    return null;
  }
  const host = url.hostname.toLowerCase();
  if (/^(?:www\.)?setlist\.fm$/.test(host)) return 'setlist';
  if (host === 'maps.app.goo.gl' || (host === 'goo.gl' && url.pathname.startsWith('/maps')))
    return 'trip';
  // the app's share button gives a short one: only opening it tells what it is
  if (host === 'on.soundcloud.com') return url.pathname.length > 1 ? 'soundcloud' : null;
  if (SOUNDCLOUD.test(host))
    return /^\/[^/]+\/sets\/[^/]+/.test(url.pathname) ? 'soundcloud' : null;
  if (!GOOGLE.test(host)) return null;
  return url.pathname.includes('/maps/dir') || url.searchParams.has('daddr') ? 'trip' : null;
}

const SERVICES = { setlist: 'setlist.fm', trip: 'Google Maps', soundcloud: 'SoundCloud' };

/** whose link it is, null when it isn't one of these */
export function linkService(raw: string): string | null {
  const kind = linkKind(raw);
  return kind && SERVICES[kind];
}

const AT = 'player/music/playlists/from-link';

export const startLook = (url: string) => readJson<LinkLook>(apiClient.post(AT, { json: { url } }));

export const readLook = (id: string) => readJson<LinkLook>(apiClient.get(`${AT}/${id}`));

export const makeFromLook = (id: string) =>
  readJson<{ playlist_id: number; name: string }>(
    apiClient.post(`${AT}/${id}/make`, { timeout: 60_000 }),
  );
