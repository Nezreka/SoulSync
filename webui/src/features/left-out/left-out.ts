/**
 * keeping a song, an artist, a playlist or a mix out of your recommendations.
 * its plays go on counting in your history, stats and scrobbles
 * (core/personalized/left_out.py).
 */
import { QueryClient, QueryClientContext, useQuery } from '@tanstack/react-query';
import { useContext, useState } from 'react';

import { apiClient, readJson } from '@/app/api-client';
import { t as i18nT, useTranslation } from '@/i18n';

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
export const KEEP_OUT = "Don't learn my taste from this";
export const LET_IN = 'Learn my taste from this again';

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
  if (!plays) {
    return i18nT('discover.leftOut.toastNoPlays', {
      defaultValue: "{{name}} won't shape your recommendations",
      name: what.name,
    });
  }
  return i18nT('discover.leftOut.toastPlays', {
    defaultValue_one:
      "{{name}} won't shape your recommendations. Its {{count}} play stays in your history",
    defaultValue_other:
      "{{name}} won't shape your recommendations. Its {{count}} plays stay in your history",
    count: plays,
    name: what.name,
  });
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
    window.showToast?.(
      i18nT('discover.leftOut.saveFailed', {
        defaultValue: "Couldn't save that. Try again in a moment.",
      }),
      'error',
    );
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
    () =>
      i18nT('discover.leftOut.backToast', {
        defaultValue: '{{name}} shapes your recommendations again',
        name: item.name,
      }),
  );
}

/** where a page brings no query client of its own, nothing is asked or offered */
const nobody = new QueryClient();

/** the menu item for one thing: what it says now, and what choosing it does */
export function useLeftOut(what: LeftOutThing | null) {
  const { t } = useTranslation();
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
    label: item
      ? t('discover.leftOut.letInLabel', { defaultValue: LET_IN })
      : t('discover.leftOut.keepOutLabel', { defaultValue: KEEP_OUT }),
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
