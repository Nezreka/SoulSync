/**
 * What you own that matches the search, refreshed when the answer changes:
 * another library picked in the sidebar (#1199), or a download that finished.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import { SHELL_LIBRARY_SCOPE_CHANGED_EVENT } from '@/platform/shell/bridge';

import {
  LIBRARY_HITS_KEY,
  libraryHitsQueryOptions,
  type LibraryHits,
  NO_LIBRARY_HITS,
} from './-search.library';
import { DOWNLOADS_FINISHED_EVENT, RECHECK_AFTER_MS } from './-search.use-library-check';

export function useLibraryHits(query: string, wanted: boolean): LibraryHits {
  const client = useQueryClient();
  const [scope, setScope] = useState(0);
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const switched = () => setScope((n) => n + 1);
    const ask = () => void client.invalidateQueries({ queryKey: LIBRARY_HITS_KEY });
    const finished = () => {
      ask();
      clearTimeout(timer);
      timer = setTimeout(ask, RECHECK_AFTER_MS);
    };
    window.addEventListener(SHELL_LIBRARY_SCOPE_CHANGED_EVENT, switched);
    window.addEventListener(DOWNLOADS_FINISHED_EVENT, finished);
    return () => {
      clearTimeout(timer);
      window.removeEventListener(SHELL_LIBRARY_SCOPE_CHANGED_EVENT, switched);
      window.removeEventListener(DOWNLOADS_FINISHED_EVENT, finished);
    };
  }, [client]);

  // the library is its own part of a profile: without it there is nothing to
  // list and the server would only refuse
  const allowed = window.SoulSyncWebShellBridge?.isPageAllowed?.('library') !== false;
  const asked = query.trim();
  const { data } = useQuery({
    ...libraryHitsQueryOptions(asked, scope),
    enabled: wanted && allowed && asked.length > 0,
  });
  return (wanted && allowed && asked && data) || NO_LIBRARY_HITS;
}
