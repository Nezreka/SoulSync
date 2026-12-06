/**
 * Further out: artists two steps from your taste, each "via" the
 * recommendations of yours that lead there (core/discovery/further_out.py).
 * The adventurousness dial sets how far it reaches; it refetches when the
 * dial is saved.
 */

import { useQuery } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';

import type { RecommendedArtist } from '../-discover.recommended';

import { RecommendedShelf } from './recommended-shelf';

interface FurtherOutResponse {
  success?: boolean;
  artists?: RecommendedArtist[];
  source?: string;
  refreshing?: boolean;
}

export function fetchFurtherOut(): Promise<FurtherOutResponse> {
  return readJson(apiClient.get('discover/further-out'));
}

export function FurtherOutShelf({
  watchingIds,
  images,
  buildDetailPath,
  onAddToWatchlist,
}: {
  watchingIds: Set<string>;
  images: Record<string, string>;
  buildDetailPath: (id: string, source: string | null) => string;
  onAddToWatchlist: (artistId: string, artistName: string, source?: string) => void;
}) {
  const q = useQuery({
    queryKey: ['discover', 'further-out'],
    queryFn: fetchFurtherOut,
    staleTime: 5 * 60_000,
    retry: false,
    // a first fan-out runs in the background: look again shortly
    refetchInterval: (query) => (query.state.data?.refreshing ? 20_000 : false),
  });
  return (
    <RecommendedShelf
      kind="further"
      artists={q.data?.artists ?? []}
      source={q.data?.source || 'spotify'}
      loaded={!q.isPending && !q.data?.refreshing}
      watchingIds={watchingIds}
      images={images}
      buildDetailPath={buildDetailPath}
      onAddToWatchlist={onAddToWatchlist}
    />
  );
}
