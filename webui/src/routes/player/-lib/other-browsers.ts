/**
 * your other browsers, seen from this one: what plays in your other tabs and
 * computers, and telling one of them what to do (core/player/browsers.py).
 * -engine/driven.ts is the other end.
 */

import { queryOptions, useQueryClient, type QueryClient } from '@tanstack/react-query';
import { useEffect } from 'react';

import { apiClient, readJson } from '@/app/api-client';

import type { ItemType, PlayItem } from '../-engine/types';

import { screenId } from '../-engine/browser';
import { REMOTE_EVENT, type RemoteNews } from '../-engine/driven';
import { deviceKey } from '../-engine/queue-sync';

export interface OtherBrowser {
  session: string;
  /** "Chrome on Windows" */
  name: string;
  /** another tab of this very browser */
  same_browser: boolean;
  volume: number | null;
  muted: boolean;
  /** seconds since it last said anything */
  seen: number;
  now: {
    item_type: ItemType;
    item_id: string;
    title: string | null;
    subtitle: string | null;
    artwork: string | null;
    href: string | null;
    position: number;
    duration: number | null;
    playing: boolean;
    live: boolean;
  };
}

interface QueueItem {
  item_type: ItemType;
  item_id: string;
  duration: number | null;
  missing: boolean;
  meta: Record<string, string | undefined>;
}
export interface OtherQueue {
  items: QueueItem[];
  /** the one that plays, in the whole queue */
  index: number;
  /** where ``items`` starts in the whole queue */
  first: number;
  total: number;
  /** a channel or a listening party: it can't be moved */
  fixed: boolean;
}
export type OtherBrowserDetail = OtherBrowser & { queue: OtherQueue | null };

const ROOT = 'player/remote/browsers';
const KEY = ['player', 'browsers'] as const;
const who = () => ({ session: screenId(), key: deviceKey() });

export const otherBrowsersQuery = () =>
  queryOptions({
    queryKey: KEY,
    queryFn: async () =>
      (await readJson<{ browsers?: OtherBrowser[] }>(apiClient.get(ROOT, { searchParams: who() })))
        .browsers ?? [],
    staleTime: 5_000,
    // the server says when something changes; this is for a nudge that was lost
    refetchInterval: 30_000,
  });

export const otherBrowserQuery = (session: string) =>
  queryOptions({
    queryKey: [...KEY, session],
    queryFn: async () =>
      (
        await readJson<{ browser: OtherBrowserDetail }>(
          apiClient.get(`${ROOT}/${encodeURIComponent(session)}`, { searchParams: who() }),
        )
      ).browser,
    refetchInterval: 4_000,
    retry: false,
  });

/** what the server says about them while this page is open */
export function useOtherBrowserNews() {
  const qc = useQueryClient();
  useEffect(() => {
    const heard = (e: Event) => {
      const news = (e as CustomEvent<RemoteNews | undefined>).detail;
      if (news?.what === 'changed' && news.session !== screenId())
        void qc.invalidateQueries({ queryKey: KEY });
    };
    window.addEventListener(REMOTE_EVENT, heard);
    return () => window.removeEventListener(REMOTE_EVENT, heard);
  }, [qc]);
}

type Order =
  | { action: 'play' | 'pause' | 'next' | 'prev' | 'stop' }
  | { action: 'seek'; args: { ms: number } }
  | { action: 'volume'; args: { percent: number } }
  | { action: 'jump'; args: { index: number; item_id: string } };

/** what an order will have done, shown before the browser says so */
function shown(b: OtherBrowser, o: Order): OtherBrowser {
  if (o.action === 'play' || o.action === 'pause')
    return { ...b, now: { ...b.now, playing: o.action === 'play' } };
  if (o.action === 'seek') return { ...b, now: { ...b.now, position: o.args.ms / 1000 } };
  if (o.action === 'volume') return { ...b, volume: o.args.percent, muted: false };
  return b;
}

/** tell one what to do. throws the server's words */
export async function tellBrowser(qc: QueryClient, session: string, order: Order) {
  await qc.cancelQueries({ queryKey: KEY });
  const one = [...KEY, session];
  const detail = qc.getQueryData<OtherBrowserDetail>(one);
  if (detail) qc.setQueryData(one, { ...detail, ...shown(detail, order) });
  qc.setQueryData<OtherBrowser[]>(KEY, (was) =>
    was?.map((b) => (b.session === session ? shown(b, order) : b)),
  );
  try {
    await readJson(
      apiClient.post(`${ROOT}/${encodeURIComponent(session)}/command`, { json: order }),
    );
  } catch (e) {
    void qc.invalidateQueries({ queryKey: KEY });
    throw e;
  }
}

/** its queue as this player plays it, and where in it to start */
export function queueToTake(q: OtherQueue): { items: PlayItem[]; index: number } {
  return {
    items: q.items.map((x) => ({
      type: x.item_type,
      id: x.item_id,
      title: x.meta.title ?? '',
      subtitle: x.meta.subtitle,
      artwork: x.meta.artwork ?? null,
      href: x.meta.href,
      parentId: x.meta.parent_id,
      parentTitle: x.meta.parent_title,
      duration: x.duration,
      ...(x.missing ? { missing: true } : {}),
    })),
    index: Math.max(0, q.index - q.first),
  };
}
