/** the share page's own calls (api/share_links.py) */

import type { ItemType, PlayItem } from '@/routes/player/-engine/types';

import { startShareVisit, SHARE_HEADER } from '@/platform/share-visit';
import { appURL } from '@/platform/url-base';

/** one song of a playlist link, as a list shows it: a name, never a file */
export interface ShareTrackMeta {
  title: string;
  artist: string;
  album: string;
  duration_ms: number;
}

export interface ShareCard {
  kind: 'movie' | 'show' | 'season' | 'episode' | 'album' | 'track' | 'playlist';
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
  /** a playlist link's songs, named */
  tracks?: ShareTrackMeta[];
}

export interface ShareVisitAnswer extends ShareCard {
  items: PlayItem[];
  /** seconds since 1970 */
  watch_until: number;
}

interface Wire extends ShareCard {
  key?: string;
  pictures: string;
  watch_until: number;
  items: (Omit<PlayItem, 'type'> & { type: ItemType })[];
}

/** the link said no, in words for the person reading */
export class ShareError extends Error {
  constructor(
    message: string,
    readonly code: string,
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
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
  } catch {
    throw new ShareError("Can't reach the server right now. Try again in a moment.", 'offline');
  }
  const body = (await res.json().catch(() => null)) as
    | (T & { success?: boolean; message?: string; error?: string })
    | null;
  if (!res.ok || !body?.success)
    throw new ShareError(
      body?.message ?? 'Something went wrong. Try again.',
      body?.error ?? 'failed',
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

function begin(key: string, body: Wire): ShareVisitAnswer {
  startShareVisit({ key, pictures: body.pictures });
  return {
    ...body,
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

/** Play: the link is used up, and this tab has it */
export async function openLink(token: string): Promise<ShareVisitAnswer> {
  const body = await call<Wire>(`/api/shared/${encodeURIComponent(token)}/open`, {
    method: 'POST',
  });
  keep(token, body.key!);
  return begin(body.key!, body);
}

/** this tab opened it before (a refresh): the same thing again, or null */
export async function comeBack(token: string): Promise<ShareVisitAnswer | null> {
  const key = savedKey(token);
  if (!key) return null;
  try {
    const body = await call<Wire>('/api/shared/visit', { headers: { [SHARE_HEADER]: key } });
    return begin(key, body);
  } catch (e) {
    if (e instanceof ShareError && e.code === 'over') keep(token, null);
    throw e;
  }
}
