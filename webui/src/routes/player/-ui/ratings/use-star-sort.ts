/** stars for a library sorted by "My rating" or "Server rating" */

import { useQuery } from '@tanstack/react-query';
import { useMemo } from 'react';

import type { VideoSort } from '../../-lib/video';

import { STAR_SORTS } from '../../-lib/video';
import { ratingsLookupQuery } from './ratings-api';

export function useStarSort(
  kind: 'movie' | 'show',
  ids: readonly (string | number)[],
  sort: VideoSort,
): Map<string, number> | undefined {
  const keys = useMemo(() => ids.map(String), [ids]);
  const on = STAR_SORTS.has(sort);
  const q = useQuery(ratingsLookupQuery(kind, keys, on));
  return useMemo(() => {
    if (!on || !q.data) return undefined;
    if (sort === 'mine') return new Map(Object.entries(q.data.mine));
    return new Map(Object.entries(q.data.server).map(([id, v]) => [id, v.average]));
  }, [on, q.data, sort]);
}
