/**
 * keeping a song, an artist, a playlist or a mix out of your recommendations.
 * its plays go on counting in your history, stats and scrobbles
 * (core/personalized/left_out.py).
 */
import { QueryClient, QueryClientContext, useQuery } from '@tanstack/react-query';
import { useContext, useState } from 'react';

import { apiClient, readJson } from '@/app/api-client';

export type LeftOutKind = 'artist' | 'track' | 'playlist' | 'mix';

export interface LeftOutThing {
  kind: LeftOutKind;
  name: string;
  /** a song's artist */
  artist?: string;
  /** a playlist's id, a mix's key */
  key?: string | number;
}

export interface LeftOutItem {
  id: number;
  kind: LeftOutKind;
  key: string;
  name: string;
  artist: string | null;
}

export const LEFT_OUT_KEY = ['left-out'] as const;
export const KEEP_OUT = 'Keep out of my recommendations';
export const LET_IN = 'Use in my recommendations again';

export async function fetchLeftOut(): Promise<LeftOutItem[]> {
  const res = await readJson<{ items?: LeftOutItem[] }>(apiClient.get('discover/left-out'));
  return res.items ?? [];
}

const folded = (text: string | number | null | undefined) =>
  String(text ?? '')
    .trim()
    .toLowerCase();
/** the player writes a mix's key with dashes, discover with underscores */
const mixKey = (key: string | number | undefined) => folded(key).replaceAll('_', '-');

export function findLeftOut(
  items: readonly LeftOutItem[],
  what: LeftOutThing,
): LeftOutItem | undefined {
  return items.find((item) => {
    if (item.kind !== what.kind) return false;
    if (what.kind === 'mix') return mixKey(item.key) === mixKey(what.key);
    if (what.kind === 'playlist') return item.key === String(what.key);
    return (
      folded(item.name) === folded(what.name) &&
      (what.kind === 'artist' || folded(item.artist) === folded(what.artist))
    );
  });
}

export function leftOutToast(what: LeftOutThing, plays: number): string {
  if (!plays) return `${what.name} won't shape your recommendations`;
  return `${what.name} won't shape your recommendations. ${plays === 1 ? 'Its 1 play stays' : `Its ${plays} plays stay`} in your history`;
}

async function change(
  client: QueryClient | undefined,
  run: () => Promise<{ success?: boolean; error?: string; plays?: number }>,
  said: (plays: number) => string,
): Promise<boolean> {
  try {
    const res = await run();
    if (res.success === false) throw new Error(res.error || 'not saved');
    window.showToast?.(said(res.plays ?? 0), 'success');
    void client?.invalidateQueries({ queryKey: LEFT_OUT_KEY });
    void client?.invalidateQueries({ queryKey: ['discover'] });
    return true;
  } catch {
    window.showToast?.("Couldn't save that. Try again in a moment.", 'error');
    return false;
  }
}

export function keepOut(client: QueryClient | undefined, what: LeftOutThing) {
  return change(
    client,
    () => readJson(apiClient.post('discover/left-out', { json: what })),
    (plays) => leftOutToast(what, plays),
  );
}

export function letIn(client: QueryClient | undefined, item: Pick<LeftOutItem, 'id' | 'name'>) {
  return change(
    client,
    () => readJson(apiClient.delete(`discover/left-out/${item.id}`)),
    () => `${item.name} shapes your recommendations again`,
  );
}

/** where a page brings no query client of its own, nothing is asked or offered */
const nobody = new QueryClient();

/** the menu item for one thing: what it says now, and what choosing it does */
export function useLeftOut(what: LeftOutThing | null) {
  const client = useContext(QueryClientContext);
  const [busy, setBusy] = useState(false);
  const list = useQuery(
    {
      queryKey: LEFT_OUT_KEY,
      queryFn: fetchLeftOut,
      staleTime: 60_000,
      enabled: !!what && !!client,
    },
    client ?? nobody,
  );
  const item = what ? findLeftOut(list.data ?? [], what) : undefined;
  return {
    /** false where the profile can't have it: nothing to offer */
    offered: !!what && !!client && !list.isError,
    out: !!item,
    busy: busy || (!!what && list.isPending),
    label: item ? LET_IN : KEEP_OUT,
    toggle: async () => {
      if (!what || busy) return false;
      setBusy(true);
      try {
        return await (item ? letIn(client, item) : keepOut(client, what));
      } finally {
        setBusy(false);
      }
    },
  };
}
