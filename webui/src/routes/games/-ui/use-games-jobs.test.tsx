import { QueryClientProvider } from '@tanstack/react-query';
import { render, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '@/test/query-client';

const api = vi.hoisted(() => ({ fetchGamesJob: vi.fn(), fetchGamesJobs: vi.fn() }));
vi.mock('../-games.api', () => api);

import { useActiveGamesJobs, useGamesJob } from './use-games-jobs';

function One({ id }: { id: string }) {
  const job = useGamesJob(id);
  return <span>{job.data?.state ?? 'loading'}</span>;
}

function Active() {
  const jobs = useActiveGamesJobs('dat_sync');
  return <span>{jobs.data?.jobs.length ?? 'loading'}</span>;
}

describe('following a job refreshes what it changed (#2766 #2767)', () => {
  it('a catalog sync that finishes refreshes the Import header totals', async () => {
    const queryClient = createTestQueryClient();
    const spy = vi.spyOn(queryClient, 'invalidateQueries');
    api.fetchGamesJob
      .mockResolvedValueOnce({ job_id: 's1', state: 'running' })
      .mockResolvedValue({ job_id: 's1', state: 'done' });
    const view = render(
      <QueryClientProvider client={queryClient}>
        <One id="s1" />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(view.getByText('running')).toBeTruthy());
    expect(spy).not.toHaveBeenCalledWith({ queryKey: ['games', 'dashboard'] });
    // polling picks up the end on its own
    await waitFor(() => expect(view.getByText('done')).toBeTruthy(), { timeout: 5000 });
    expect(spy).toHaveBeenCalledWith({ queryKey: ['games', 'dashboard'] });
  });

  it('a job leaving the active list counts as finished too', async () => {
    const queryClient = createTestQueryClient();
    const spy = vi.spyOn(queryClient, 'invalidateQueries');
    api.fetchGamesJobs.mockResolvedValueOnce({ jobs: [{ job_id: 's2', state: 'running' }] });
    api.fetchGamesJobs.mockResolvedValue({ jobs: [] });
    const view = render(
      <QueryClientProvider client={queryClient}>
        <Active />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(view.getByText('1')).toBeTruthy());
    await waitFor(() => expect(view.getByText('0')).toBeTruthy(), { timeout: 5000 });
    expect(spy).toHaveBeenCalledWith({ queryKey: ['games', 'dashboard'] });
  });
});
