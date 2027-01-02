/** the share page's own calls (api/share_links.py) */

import type { ItemType, PlayItem } from '@/routes/player/-engine/types';
import type { RoomCalls } from '@/routes/player/-lib/listening';
import type { WatchParty } from '@/routes/player/-player.api';

import { t as i18nT } from '@/i18n';
import { shareHeaders, startShareVisit, SHARE_HEADER } from '@/platform/share-visit';
import { appURL } from '@/platform/url-base';

/** one song of a playlist link, as a list shows it: a name, never a file */
export interface ShareTrackMeta {
  title: string;
  artist: string;
  album: string;
  duration_ms: number;
}

export interface ShareCard {
  kind: 'movie' | 'show' | 'season' | 'episode' | 'album' | 'track' | 'playlist' | 'party';
  title: string;
  subtitle: string;
  overview: string;
  count: number;
  art: string | null;
  wide: string | null;
  /** who sent it */
  by: string;
  /** a playlist link's kind: the list only, or playing from the server */
  mode?: 'mirror' | 'stream';
  /** its files may be downloaded */
  files?: boolean;
  /** a listening party that also wants its PIN */
  pin?: boolean;
  /** a playlist link's songs, named */
  tracks?: ShareTrackMeta[];
}

export interface ShareVisitAnswer extends ShareCard {
  items: PlayItem[];
  /** seconds since 1970 */
  watch_until: number;
  /** a listening party's link: the room, and when it was asked for and came
   *  (the clocks of the two are never the same) */
  room?: { party: WatchParty; sent: number; got: number };
}

interface Wire extends ShareCard {
  key?: string;
  pictures: string;
  watch_until: number;
  party?: WatchParty;
  items: (Omit<PlayItem, 'type'> & { type: ItemType })[];
}

/** the link said no, in words for the person reading */
export class ShareError extends Error {
  constructor(
    message: string,
    readonly code: string,
    /** like the player's own calls say it */
    readonly response?: { status: number },
  ) {
    super(message);
  }
}

const TIMEOUT_MS = 60_000;

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  let res: Response;
  try {
    res = await fetch(appURL(path), {
      ...init,
      credentials: 'omit',
      cache: 'no-store',
      signal: init.signal ?? AbortSignal.timeout(TIMEOUT_MS),
    });
  } catch {
    throw new ShareError(
      i18nT('share.api.offline', {
        defaultValue: "Can't reach the server right now. Try again in a moment.",
      }),
      'offline',
    );
  }
  const body = (await res.json().catch(() => null)) as
    | (T & { success?: boolean; message?: string; error?: string })
    | null;
  if (!res.ok || !body?.success)
    throw new ShareError(
      body?.message ??
        i18nT('share.api.failed', { defaultValue: 'Something went wrong. Try again.' }),
      body?.error ?? 'failed',
      { status: res.status },
    );
  return body;
}

// ── the tab's own key: a refresh keeps it, closing the tab doesn't ─────

const slot = (token: string) => `soulsync.share.${token}`;

function savedKey(token: string): string | null {
  try {
    return sessionStorage.getItem(slot(token));
  } catch {
    return null;
  }
}

function keep(token: string, key: string | null) {
  try {
    if (key) sessionStorage.setItem(slot(token), key);
    else sessionStorage.removeItem(slot(token));
  } catch {
    /* no storage: it plays until the page is refreshed */
  }
}

function begin(key: string, { party, ...body }: Wire, sent: number): ShareVisitAnswer {
  startShareVisit({ key, pictures: body.pictures });
  return {
    ...body,
    room: party && { party, sent, got: Date.now() },
    art: picture(body.art),
    wide: picture(body.wide),
    items: body.items.map((i) => ({
      ...i,
      artwork: picture(i.artwork),
      backdrop: picture(i.backdrop),
    })),
  };
}

const picture = (url: string | null | undefined) => (url ? appURL(url) : null);

/** what the link is, before Play. looking never uses it up */
export async function lookAtLink(token: string): Promise<ShareCard> {
  const card = await call<ShareCard>(`/api/shared/${encodeURIComponent(token)}`);
  return { ...card, art: picture(card.art), wide: picture(card.wide) };
}

const json = (body: object): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
});

/** Play: the link is used up, and this tab has it. ``name``: who comes into
 *  a listening party, and its ``pin`` if it has one */
export async function openLink(
  token: string,
  name?: string,
  pin?: string,
): Promise<ShareVisitAnswer> {
  const sent = Date.now();
  const body = await call<Wire>(
    `/api/shared/${encodeURIComponent(token)}/open`,
    name === undefined ? { method: 'POST' } : json({ name, pin }),
  );
  keep(token, body.key!);
  return begin(body.key!, body, sent);
}

/** the key opens nothing any more */
export const forgetVisit = (token: string) => keep(token, null);

// ── a listening party's guest ─────────────────────────────────────────

export interface FoundSong {
  track_id: number;
  title: string;
  artist: string | null;
  album: string | null;
  artwork: string | null;
  duration_ms: number;
}

/** what can be saved, each with an address of its own */
export interface LinkFiles {
  busy: boolean;
  /** null for one song: that is the whole of it */
  all: { url: string; name: string; size: number } | null;
  songs: { id: number; name: string; size: number; url: string }[];
}

export const linkFiles = () =>
  call<LinkFiles>('/api/shared/files', { headers: shareHeaders('/api/shared/files') });

/** starts the browser's own download, or says why it can't right now */
export async function saveFile(url: string): Promise<void> {
  const there = await fetch(appURL(url), { method: 'HEAD', credentials: 'omit' }).catch(() => null);
  if (!there?.ok)
    throw new ShareError(
      there?.status === 503
        ? i18nT('share.api.tooManyDownloads', {
            defaultValue: 'Too many downloads at once. Try again in a few minutes.',
          })
        : i18nT('share.api.gone', { defaultValue: "That can't be downloaded any more." }),
      'files',
    );
  window.location.assign(appURL(url));
}

/** one of the host's, to look through for a song */
export interface HostArtist {
  id: number;
  name: string;
  artwork: string | null;
}
export interface HostAlbum {
  id: number;
  title: string;
  artist: string;
  year: number | null;
  artwork: string | null;
}

const inRoom = <T>(path: string, init: RequestInit = {}) => {
  // read when it's sent: a guest who comes in again has another key
  const { headers, ...rest } = init;
  return call<T>(`/api/shared/party${path}`, {
    ...rest,
    headers: { ...(headers as Record<string, string>), ...shareHeaders('/api/shared/party') },
  });
};

export const guestCalls: RoomCalls = {
  get: async (_, rev) =>
    (await inRoom<{ party: WatchParty }>(rev === undefined ? '' : `?rev=${rev}`)).party,
  addSongs: (_, tracks) => inRoom('/songs', json({ tracks })),
  changeSong: async (_, song, action) =>
    (await inRoom<{ party: WatchParty }>(`/songs/${song}`, json({ action }))).party,
  chat: (_, kind, body) => inRoom('/chat', json({ kind, body })),
  leave: async () => void (await inRoom('/leave', json({}))),
  events: (_, signal) =>
    fetch(appURL('/api/shared/party/events'), {
      headers: shareHeaders('/api/shared/party'),
      credentials: 'omit',
      cache: 'no-store',
      signal,
    }),
  state: () =>
    Promise.reject(
      new Error(
        i18nT('share.api.hostOnly', { defaultValue: 'Only the host can control the music here' }),
      ),
    ),
};

export const findSongs = async (q: string, signal?: AbortSignal) =>
  (await inRoom<{ songs: FoundSong[] }>(`/find?q=${encodeURIComponent(q)}`, { signal })).songs;

export const browseArtists = (page: number, signal?: AbortSignal) =>
  inRoom<{ artists: HostArtist[]; more: boolean }>(`/browse?page=${page}`, { signal });

export const browseArtist = (id: number, signal?: AbortSignal) =>
  inRoom<{ artist: { name: string }; albums: HostAlbum[] }>(`/browse?artist=${id}`, { signal });

export const browseAlbum = (id: number, signal?: AbortSignal) =>
  inRoom<{ album: HostAlbum; songs: FoundSong[] }>(`/browse?album=${id}`, { signal });

/** this tab opened it before (a refresh): the same thing again, or null */
export async function comeBack(token: string): Promise<ShareVisitAnswer | null> {
  const key = savedKey(token);
  if (!key) return null;
  const sent = Date.now();
  try {
    const body = await call<Wire>('/api/shared/visit', { headers: { [SHARE_HEADER]: key } });
    return begin(key, body, sent);
  } catch (e) {
    if (e instanceof ShareError && e.code === 'over') keep(token, null);
    throw e;
  }
}
