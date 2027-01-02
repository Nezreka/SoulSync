import { useQuery } from '@tanstack/react-query';

import { readLook, type LinkLook } from './playlist-from-link';

/** the look as it goes: asked about every second until it's done */
export function useLook(started: LinkLook | null) {
  const { data, error } = useQuery({
    queryKey: ['player', 'playlist-from-link', started?.id],
    queryFn: () => readLook(started!.id),
    enabled: started !== null,
    initialData: started ?? undefined,
    refetchInterval: (q) => (q.state.data?.state === 'working' && !q.state.error ? 1000 : false),
    refetchOnWindowFocus: false,
    retry: 2,
  });
  return { look: started ? (data ?? started) : null, lost: error };
}
