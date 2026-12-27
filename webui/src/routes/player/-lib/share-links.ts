/** share links: making, listing and ending them (api/share_links.py).
 * most are one-time; a playlist's is standing, and turns instead of ending */

import { queryOptions } from '@tanstack/react-query';

import { apiClient } from '@/app/api-client';

export const SHARE_LINKS_PERMISSION = 'share.links';

export type ShareLinkKind =
  | 'movie'
  | 'show'
  | 'season'
  | 'episode'
  | 'album'
  | 'track'
  | 'playlist';

/** a playlist link's kind: the list of songs only, or playing from here */
export type ShareLinkMode = 'mirror' | 'stream';

/** what a link is to: a season is its show's id and its number */
export interface ShareLinkAsk {
  kind: ShareLinkKind;
  id: string;
  season?: number;
  /** playlist links only; mirror unless said */
  mode?: ShareLinkMode;
  title: string;
  subtitle?: string | null;
  artwork?: string | null;
}

/** a server's claim on a playlist link: it holds the link's machine door,
 * so the list answers only its signed asks (the page never changes) */
export interface ShareLinkClaim {
  /** the claiming server's fingerprint, the short form people compare */
  fingerprint: string;
  /** seconds since 1970 */
  at: number;
}

export interface ShareLink {
  id: number;
  kind: ShareLinkKind;
  title: string;
  subtitle: string;
  count: number;
  state: 'waiting' | 'open' | 'live' | 'ended';
  created_at: number;
  /** seconds since 1970, like every time here */
  open_by: number;
  opened_at: number | null;
  watch_until: number | null;
  art: string | null;
  /** what's on over there right now */
  playing: string | null;
  /** a playlist link's kind; null for a one-time link */
  mode: ShareLinkMode | null;
  /** a standing link: it stands until it's ended or turned */
  persistent: boolean;
  /** the server that claimed this link's list, when one has */
  claim?: ShareLinkClaim | null;
  /** whose it is: an admin sees everyone's */
  by?: string;
}

export interface NewShareLink {
  link: ShareLink;
  url: string;
  /** who can open it: anywhere, anywhere but never tried, or this network only */
  reach: 'anywhere' | 'maybe' | 'home';
  /** the address leads to a server that asks nobody to sign in */
  no_login: boolean;
}

const KEY = ['player', 'share-links'] as const;

export const shareLinksQuery = () =>
  queryOptions({
    queryKey: KEY,
    queryFn: async () => (await apiClient.get('share-links').json<{ links: ShareLink[] }>()).links,
    // it says what's playing over there
    refetchInterval: 20_000,
  });

export const createShareLink = async (ask: ShareLinkAsk) =>
  apiClient
    .post('share-links', {
      json: {
        kind: ask.kind,
        id: ask.id,
        season: ask.season,
        mode: ask.kind === 'playlist' ? ask.mode : undefined,
      },
    })
    .json<NewShareLink>();

export const endShareLink = async (id: number) => apiClient.delete(`share-links/${id}`).json();

/** a standing link's new address: the old one and its visits die */
export const rotateShareLink = async (id: number) =>
  apiClient.post(`share-links/${id}/rotate`).json<NewShareLink>();

/** let a server's claim on a playlist link go: its list opens to any
 * server again, until another claims it */
export const clearShareClaim = async (id: number) =>
  apiClient.post(`share-links/${id}/clear-claim`).json();

const KINDS = new Set<string>(['movie', 'show', 'season', 'episode', 'album', 'track']);

/** what a menu's title is as a link, or null when it can't be one */
export function shareLinkFor(target: {
  kind: string;
  id?: string | null;
  href?: string | null;
  title: string;
  subtitle?: string | null;
  artwork?: string | null;
  owned?: boolean;
}): ShareLinkAsk | null {
  if (target.owned === false || !KINDS.has(target.kind)) return null;
  const kind = target.kind as ShareLinkKind;
  const about = { title: target.title, subtitle: target.subtitle, artwork: target.artwork };
  if (kind === 'season') {
    const at = (target.href ?? '').match(/\/player\/tv\/(\d+)\?season=(\d+)/);
    return at ? { kind, id: at[1], season: Number(at[2]), ...about } : null;
  }
  return target.id && /^\d+$/.test(target.id) ? { kind, id: target.id, ...about } : null;
}

/** "2 h", "35 min": what's left until then */
export function leftWords(until: number, now = Date.now() / 1000): string {
  const minutes = Math.max(1, Math.round((until - now) / 60));
  return minutes < 90 ? `${minutes} min` : `${Math.round(minutes / 60)} h`;
}
