/**
 * Following games jobs from any page (#2766): a job lives on the server,
 * so the page only asks for it. Opening or reloading the page finds a
 * running job again without starting anything; polling runs while a job
 * is running and slows down when nothing is.
 */
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef } from 'react';

import { type GamesJob, fetchGamesJob, fetchGamesJobs } from '../-games.api';

const RUNNING_MS = 2000;
const IDLE_MS = 15000;

/** when a job stops running, what it changed (the library, the catalogs,
 *  the Import header's totals) is fetched again */
function useRefreshWhenFinished(jobs: Array<Pick<GamesJob, 'job_id' | 'state'>>) {
  const queryClient = useQueryClient();
  const seen = useRef<Map<string, string>>(new Map());
  useEffect(() => {
    let finished = false;
    const now = new Map(jobs.map((j) => [j.job_id, j.state] as const));
    for (const [id, before] of seen.current) {
      // stopped running, or left the active list (it finished)
      if (before === 'running' && now.get(id) !== 'running') finished = true;
    }
    seen.current = now;
    if (finished) {
      void queryClient.invalidateQueries({ queryKey: ['games', 'dashboard'] });
      void queryClient.invalidateQueries({ queryKey: ['games', 'setup'] });
      void queryClient.invalidateQueries({ queryKey: ['games', 'collections'] });
      void queryClient.invalidateQueries({ queryKey: ['games', 'catalogs'] });
      void queryClient.invalidateQueries({ queryKey: ['games', 'library'] });
      void queryClient.invalidateQueries({ queryKey: ['games', 'jobs'] });
    }
  }, [jobs, queryClient]);
}

export function useGamesJob(jobId: string | null | undefined) {
  const query = useQuery({
    queryKey: ['games', 'jobs', 'one', jobId],
    queryFn: () => fetchGamesJob(jobId as string),
    enabled: Boolean(jobId),
    refetchInterval: (q) => (q.state.data?.state === 'running' ? RUNNING_MS : false),
  });
  useRefreshWhenFinished(query.data ? [query.data] : []);
  return query;
}

/** every active job (running, paused, stopped by a restart) */
export function useActiveGamesJobs(kind?: GamesJob['kind']) {
  const query = useQuery({
    queryKey: ['games', 'jobs', 'active', kind ?? 'all'],
    queryFn: () => fetchGamesJobs({ active: true, ...(kind ? { kind } : {}) }),
    refetchInterval: (q) =>
      q.state.data?.jobs.some((j) => j.state === 'running') ? RUNNING_MS : IDLE_MS,
  });
  useRefreshWhenFinished(query.data?.jobs ?? []);
  return query;
}
