import { getRouteApi } from '@tanstack/react-router';
import { useEffect, useRef } from 'react';

import type { DownloadsOpen } from '../route';

const route = getRouteApi('/active-downloads');

/**
 * #2128: `?open=recycle` lands on this side's recycle bin, `?open=review` and
 * `?open=quarantine` on those lists. It runs once, then the param leaves the
 * url, so a reload or a step back doesn't keep forcing the list open over
 * whatever the user picked since.
 */
export function useOpenFromAddress(places: Partial<Record<DownloadsOpen, () => void>>) {
  const { open: wanted, media } = route.useSearch();
  const navigate = route.useNavigate();
  const run = useRef(places);
  run.current = places;
  useEffect(() => {
    if (!wanted) return;
    run.current[wanted]?.();
    void navigate({ search: { media }, replace: true });
  }, [wanted, media, navigate]);
}
