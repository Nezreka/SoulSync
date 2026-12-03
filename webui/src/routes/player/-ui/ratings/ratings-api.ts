/**
 * ratings and reviews (api/player_reviews.py). your rating is half stars,
 * 0.5 to 5; songs and albums share theirs with the music apps. a review is
 * your rating plus what you thought; its reactions and replies are the
 * comments' own.
 */

import { queryOptions } from '@tanstack/react-query';

import { apiClient, refusalText } from '@/app/api-client';

import type { Note } from '../../-player.api';

export type RateKind =
  | 'movie'
  | 'show'
  | 'season'
  | 'episode'
  | 'album'
  | 'track'
  | 'audiobook'
  | 'podcast_episode'
  | 'youtube';

export interface ServerScore {
  /** average stars, or null when nobody rated it */
  average: number | null;
  count: number;
  /** how many gave each half star, "0.5" to "5" */
  distribution: Record<string, number>;
}

export interface RateCan {
  rate: boolean;
  review: boolean;
  /** false: a kid's profile, stars only */
  words: boolean;
  /** an admin: can take down any shared review */
  moderate: boolean;
}

export interface TitleRating {
  rating: number | null;
  server: ServerScore;
  reviews: number;
  can: RateCan;
}

/** what the app knows of a title: the server keeps it for lists and Home */
export interface RateMeta {
  title?: string;
  subtitle?: string | null;
  artwork?: string | null;
  href?: string;
}

export interface Review {
  id: number;
  note_id: number;
  profile_id: number;
  profile: Note['profile'];
  item_type: RateKind;
  item_id: string;
  body: string;
  spoiler: boolean;
  shared: boolean;
  mine: boolean;
  created_at: number;
  edited_at: number | null;
  rating: number | null;
  helpful: number;
  my_helpful: boolean;
  friend?: boolean;
  reactions: Record<string, number>;
  my_reactions: string[];
  replies: Note[];
}

export type ReviewSort = 'newest' | 'helpful' | 'friends';

export interface ReviewsPage {
  mine: Review | null;
  reviews: Review[];
  total: number;
  rating: number | null;
  server: ServerScore;
  can: RateCan;
  sort: ReviewSort;
}

export interface TitleDress {
  title: string;
  subtitle: string | null;
  artwork: string | null;
  href: string | null;
}

export interface MyRating extends TitleDress {
  item_type: RateKind;
  item_id: string;
  rating: number;
  rated_at: number;
  review: { id: number; body: string; spoiler: boolean; shared: boolean } | null;
}

export interface RecentReview extends Omit<Review, 'title'> {
  title: TitleDress;
}

const path = (kind: string, id: string) => `${kind}/${encodeURIComponent(id)}`;

async function say<T>(p: Promise<T>, fallback: string): Promise<T> {
  try {
    return await p;
  } catch (e) {
    throw new Error(await refusalText(e, fallback));
  }
}

export const ratingQuery = (kind: string, id: string) =>
  queryOptions({
    queryKey: ['player', 'rating', kind, id],
    queryFn: () => apiClient.get(`player/ratings/${path(kind, id)}`).json<TitleRating>(),
    staleTime: 60_000,
    retry: false,
  });

export const reviewsQuery = (kind: string, id: string, sort: ReviewSort) =>
  queryOptions({
    queryKey: ['player', 'reviews', kind, id, sort],
    queryFn: () =>
      apiClient
        .get(`player/reviews/${path(kind, id)}`, { searchParams: { sort } })
        .json<ReviewsPage>(),
    staleTime: 30_000,
    retry: false,
  });

export const myRatingsQuery = (kind: string, sort: string) =>
  queryOptions({
    queryKey: ['player', 'my-ratings', kind, sort],
    queryFn: () =>
      apiClient
        .get('player/ratings', { searchParams: { ...(kind ? { kind } : {}), sort, limit: 500 } })
        .json<{ total: number; counts: Record<string, number>; ratings: MyRating[] }>(),
    staleTime: 30_000,
  });

export const recentReviewsQuery = () =>
  queryOptions({
    queryKey: ['player', 'reviews-recent'],
    queryFn: async () =>
      (await apiClient.get('player/reviews/recent').json<{ reviews: RecentReview[] }>()).reviews,
    staleTime: 5 * 60_000,
    retry: false,
  });

/** your ratings and the server's averages for a library's titles (its sort) */
export const ratingsLookupQuery = (kind: string, ids: readonly string[], enabled: boolean) =>
  queryOptions({
    queryKey: [
      'player',
      'ratings-lookup',
      kind,
      ids.length,
      ids[0] ?? '',
      ids[ids.length - 1] ?? '',
    ],
    queryFn: () =>
      apiClient.post('player/ratings/lookup', { json: { item_type: kind, item_ids: ids } }).json<{
        mine: Record<string, number>;
        server: Record<string, { average: number; count: number }>;
      }>(),
    enabled: enabled && ids.length > 0,
    staleTime: 60_000,
  });

export const reviewSettingsQuery = () =>
  queryOptions({
    queryKey: ['player', 'review-settings'],
    queryFn: () =>
      apiClient
        .get('player/reviews/settings')
        .json<{ settings: { kids_text: boolean }; admin: boolean }>(),
    staleTime: 60_000,
  });

export const rateEdits = {
  set: (kind: string, id: string, rating: number | null, meta?: RateMeta) =>
    say(
      apiClient
        .put(`player/ratings/${path(kind, id)}`, { json: { rating: rating ?? 0, meta } })
        .json<{ rating: number | null; server: ServerScore }>(),
      "That rating didn't save.",
    ),
  saveReview: (
    kind: string,
    id: string,
    review: {
      rating?: number;
      body?: string;
      spoiler?: boolean;
      shared?: boolean;
      meta?: RateMeta;
    },
  ) =>
    say(
      apiClient
        .put(`player/reviews/${path(kind, id)}`, { json: review })
        .json<{ review: Review; server: ServerScore }>(),
      "That review didn't save.",
    ),
  removeReview: (reviewId: number) =>
    say(apiClient.delete(`player/review/${reviewId}`).json(), "Couldn't delete that review."),
  helpful: (reviewId: number) =>
    say(
      apiClient
        .post(`player/review/${reviewId}/helpful`)
        .json<{ helpful: number; my_helpful: boolean }>(),
      "That didn't save.",
    ),
  reply: (reviewId: number, body: string) =>
    say(
      apiClient
        .post(`player/review/${reviewId}/replies`, { json: { body } })
        .json<{ reply: Note }>(),
      "That reply didn't post.",
    ),
  react: (reviewId: number, emoji: string) =>
    say(
      apiClient
        .post(`player/review/${reviewId}/react`, { json: { emoji } })
        .json<{ reactions: Record<string, number>; my_reactions: string[] }>(),
      "That reaction didn't save.",
    ),
  /** something just finished: should we ask "rate it?" */
  prompt: async (kind: string, id: string, meta?: RateMeta, opts?: { atEnd?: boolean }) => {
    try {
      return await apiClient
        .post('player/ratings/prompt', {
          // at_end: the player's end screen asks, at the credits or the end
          json: { item_type: kind, item_id: id, meta, ...(opts?.atEnd ? { at_end: true } : {}) },
        })
        .json<
          { ask: false } | ({ ask: true; item_type: RateKind; item_id: string } & TitleDress)
        >();
    } catch {
      return { ask: false as const };
    }
  },
  saveSettings: (settings: { kids_text: boolean }) =>
    say(
      apiClient
        .put('player/reviews/settings', { json: settings })
        .json<{ settings: { kids_text: boolean } }>(),
      "Couldn't save that setting.",
    ),
};

/** 4.5 -> "4.5", 4 -> "4" */
export function starsText(stars: number | null | undefined): string {
  if (!stars) return '';
  return Number.isInteger(stars) ? String(stars) : stars.toFixed(1);
}
