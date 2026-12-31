/** explore (core/player/explore.py): the cards, and what somebody did with them */

import { queryOptions, type QueryClient } from '@tanstack/react-query';

import { apiClient } from '@/app/api-client';

export type Ring = 'near' | 'step' | 'new';

export interface ExploreCard {
  id: string;
  /** the playlist it opens as */
  key: string;
  title: string;
  blurb: string;
  kind: string;
  kind_label: string;
  /** how close it is to what this profile plays */
  ring: Ring;
  genres: string[];
  artists: string[];
  artist_count: number;
  /** how many of them have music here */
  have: number;
  tiles: string[];
  /** one for this time of the day */
  suits_now: boolean;
}

export interface ExploreFeed {
  day_part: 'morning' | 'afternoon' | 'evening' | 'night';
  weekend: boolean;
  /** false: nothing played yet, so nothing is close to anything */
  knows_you: boolean;
  genres: { id: string; name: string }[];
  cards: ExploreCard[];
}

export const EXPLORE_KEY = ['player', 'explore'] as const;

export const exploreQuery = () =>
  queryOptions({
    queryKey: EXPLORE_KEY,
    queryFn: async () => apiClient.get('player/explore').json<ExploreFeed>(),
    staleTime: 10 * 60_000,
  });

export async function saySeen(what: {
  shown?: string[];
  opened?: string;
  hidden?: string;
  back?: string;
}) {
  await apiClient.post('player/explore/seen', { json: what });
}

/** take a card off the page for a month; it's back at once when that can't be saved */
export async function hideCard(queryClient: QueryClient, card: ExploreCard) {
  const before = queryClient.getQueryData<ExploreFeed>(EXPLORE_KEY);
  queryClient.setQueryData<ExploreFeed>(EXPLORE_KEY, (feed) =>
    feed ? { ...feed, cards: feed.cards.filter((c) => c.id !== card.id) } : feed,
  );
  try {
    await saySeen({ hidden: card.id });
  } catch (error) {
    queryClient.setQueryData(EXPLORE_KEY, before);
    throw error;
  }
}
