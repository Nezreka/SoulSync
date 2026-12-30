/**
 * you watch something over its page and come back to it: the page has to ask the
 * server again, or an episode you just finished still looks unwatched. and not
 * before the server knows: asking beside the save got the old answer back.
 */

import type { Query, QueryClient } from '@tanstack/react-query';

import { useQueryClient } from '@tanstack/react-query';
import { useEffect } from 'react';

const onTheWay = new Set<Promise<unknown>>();

/** a save or a watched mark that left just now */
export function placeOnTheWay(sent: Promise<unknown>) {
  const done = sent.catch(() => undefined).finally(() => onTheWay.delete(done));
  onTheWay.add(done);
}

/** once every save that left has landed (or failed) */
export async function placesSaved() {
  while (onTheWay.size) await Promise.all(onTheWay);
}

/** the pages and rows that show where you are in something */
const SHOWS_PLACES = new Set([
  'show',
  'movie',
  'youtube',
  'podcast',
  'progress',
  'continue',
  'home',
  'video-playlist',
]);

const showsPlaces = (q: Query) =>
  q.queryKey[0] === 'player' && SHOWS_PLACES.has(String(q.queryKey[1]));

/** a title's own page has its places from the title: the whole library can wait for the next grid */
const onTitlePage = () => /\/player\/(movies|tv)\/[^/]+/.test(window.location.pathname);

export async function refreshPlaces(queryClient: QueryClient) {
  await placesSaved();
  await Promise.all([
    queryClient.invalidateQueries({ predicate: showsPlaces }),
    queryClient.invalidateQueries({
      queryKey: ['player', 'video-catalog'],
      refetchType: onTitlePage() ? 'none' : 'active',
    }),
  ]);
}

/** `watching`: what plays now and whether it covers the page, null for nothing */
export function usePagesCatchUp(watching: string | null) {
  const queryClient = useQueryClient();
  useEffect(() => {
    if (!watching) return;
    return () => void refreshPlaces(queryClient);
  }, [watching, queryClient]);
}
