/**
 * "Copy to our server" on a friend's titles, for this server's admins, while
 * the friend lets them (api/friend_copies.py). The copy comes in at watching
 * speed and is filed like any download.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { currentPlace, type Place } from '@/platform/place';
import { useMyPermissions } from '@/platform/shell/my-permissions';
import { appURL } from '@/platform/url-base';

import d from './download-sheet.module.css';
import { CheckIcon, DownloadIcon } from './icons';
import { styles as s } from './kit';

export type CopyKind = 'movie' | 'show' | 'episode' | 'album' | 'track';
export type CopiedAs = 'movie' | 'episode' | 'track';

/** a show comes as its episodes, an album as its songs */
export const COPIED_AS: Record<CopyKind, CopiedAs> = {
  movie: 'movie',
  show: 'episode',
  episode: 'episode',
  album: 'track',
  track: 'track',
};

export const copyKindOf = (kind: string): CopyKind | null =>
  kind in COPIED_AS ? (kind as CopyKind) : null;

export const COPIES_KEY = ['friend-copies', 'in'] as const;

interface Pull {
  friend_id: number;
  kind: CopiedAs;
  item_id: number;
  state: string;
}

async function ask<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(appURL(path), {
    method: body ? 'POST' : 'GET',
    credentials: 'same-origin',
    headers: {
      Accept: 'application/json',
      ...(body ? { 'Content-Type': 'application/json' } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = (await res.json().catch(() => ({}))) as T & { success?: boolean; message?: string };
  if (!res.ok || data.success === false) throw new Error(data.message || 'That didn’t work.');
  return data;
}

/** what may be copied from the friend being visited, or ``from``; null at
 *  home, for a member, or while the friend allows none */
export function useCopying(
  from?: Place,
): { place: Place; kinds: CopiedAs[]; asks: boolean } | null {
  const place = from ?? currentPlace();
  const { isAdmin } = useMyPermissions();
  const about = useQuery({
    queryKey: ['friend-copying', place?.id ?? 0],
    queryFn: () =>
      ask<{ copies: string; kinds: CopiedAs[] }>(`/api/friend-servers/${place?.id}/copies`),
    enabled: !!place && isAdmin,
    staleTime: 5 * 60_000,
    retry: false,
  });
  if (!place || !isAdmin || !about.data || about.data.copies === 'off') return null;
  return { place, kinds: about.data.kinds ?? [], asks: about.data.copies === 'ask' };
}

/** asks for it, and says how it went. false when nothing was asked for */
export async function copyHome(
  place: Place,
  what: { kind: CopyKind; id: string; season?: number },
  title: string,
): Promise<'asked' | 'coming' | 'here' | false> {
  const toast = (m: string, type: 'success' | 'info' | 'error') => window.showToast?.(m, type);
  if (what.kind === 'show' && what.season === undefined) {
    const yes = await window.showConfirmDialog?.({
      title: `Copy all of ${title}?`,
      message: `Every episode ${place.name} has and you don't. It comes in one episode at a time, about as fast as it plays.`,
      confirmText: 'Copy every episode',
    });
    if (!yes) return false;
  }
  try {
    const r = await ask<{ asked: number; started: number; refused: number; have: number }>(
      `/api/friend-servers/${place.id}/copies`,
      what,
    );
    if (r.started) {
      toast(
        `Copying ${title} from ${place.name}. It arrives about as fast as it plays.`,
        'success',
      );
      return 'coming';
    }
    if (r.asked) {
      toast(`Asked ${place.name} for ${title}. It starts when they say yes.`, 'success');
      return 'asked';
    }
    if (r.refused) {
      toast(`${place.name} said no to ${title}.`, 'info');
      return false;
    }
    toast(`${title} is on your server already.`, 'info');
    return 'here';
  } catch (e) {
    toast((e as Error).message, 'error');
    return false;
  }
}

const WORDS = { asked: 'Asked', coming: 'Copying', here: 'On your server' } as const;

/** a single title's copy, as this server knows it */
export function stateOf(pulls: Pull[], friend: number, kind: CopyKind, id: string) {
  const own = pulls.filter(
    (p) => p.friend_id === friend && p.kind === kind && `${p.item_id}` === id,
  );
  if (own.some((p) => p.state === 'asked')) return 'asked';
  if (own.some((p) => ['ready', 'queued', 'running'].includes(p.state))) return 'coming';
  return null;
}

export function CopyButton({
  kind,
  id,
  title,
  season,
  label = 'Copy to our server',
  small = false,
  from,
}: {
  kind: CopyKind;
  id: string;
  title: string;
  /** one season of a show */
  season?: number;
  label?: string;
  small?: boolean;
  /** the friend it's at, when you aren't visiting */
  from?: Place;
}) {
  const copying = useCopying(from);
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<keyof typeof WORDS | null>(null);
  const offered = !!copying && copying.kinds.includes(COPIED_AS[kind]);
  const pulls = useQuery({
    queryKey: COPIES_KEY,
    queryFn: () => ask<{ waiting: Pull[]; going: Pull[] }>('/api/friend-copies/in'),
    enabled: offered,
    staleTime: 15_000,
    retry: false,
  });
  if (!offered) return null;
  const known = [...(pulls.data?.waiting ?? []), ...(pulls.data?.going ?? [])];
  const state = done ?? stateOf(known, copying.place.id, kind, id);
  const words = state ? WORDS[state] : label;
  const go = async () => {
    setBusy(true);
    const what = { kind, id, ...(season === undefined ? {} : { season }) };
    const now = await copyHome(copying.place, what, title);
    setBusy(false);
    if (now) setDone(now);
    void client.invalidateQueries({ queryKey: COPIES_KEY });
  };
  return (
    <button
      type="button"
      className={`${s.btn} ${d.button}${small ? ` ${d.small}` : ''}`}
      data-state={state ? 'on' : 'idle'}
      disabled={busy || !!state}
      aria-label={`${words}: ${title}`}
      onClick={() => void go()}
      data-nav
    >
      {state ? <CheckIcon /> : <DownloadIcon />}
      {words}
    </button>
  );
}
