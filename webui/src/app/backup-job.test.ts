import { afterEach, expect, it, vi } from 'vitest';

import { runBackup } from './backup-job';

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it('starts once and polls through a transient failure until verification finishes', async () => {
  vi.useFakeTimers();
  const fetcher = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ pending: true, job_id: 'abc' }, { status: 202 }))
    .mockResolvedValueOnce(Response.json({ pending: true, stage: 'copy', done: 15, total: 20 }))
    .mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValueOnce(Response.json({ pending: true, stage: 'verify' }))
    .mockResolvedValueOnce(Response.json({ pending: false, result: { success: true } }));
  vi.stubGlobal('fetch', fetcher);
  const progress = vi.fn();
  const result = runBackup('/api/video/backups', progress);
  await vi.advanceTimersByTimeAsync(9000);
  expect(await result).toEqual({ success: true });
  expect(progress.mock.calls).toEqual([['Copying the database (75%)'], ['Checking the copy']]);
  expect(fetcher).toHaveBeenCalledTimes(5);
  expect(fetcher).toHaveBeenCalledWith('/api/video/backups', {
    method: 'POST',
    headers: { Prefer: 'respond-async' },
  });
  expect(
    fetcher.mock.calls.slice(1).every(([url]) => url === '/api/video/backups/status/abc'),
  ).toBe(true);
});

it('never starts a second backup if the first job is lost on restart', async () => {
  vi.useFakeTimers();
  const fetcher = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ job_id: 'abc' }, { status: 202 }))
    .mockResolvedValueOnce(new Response(null, { status: 404 }));
  vi.stubGlobal('fetch', fetcher);
  const result = runBackup('/api/database/backup');
  await vi.advanceTimersByTimeAsync(2200);
  expect(await result).toMatchObject({ success: false });
  expect(fetcher).toHaveBeenCalledTimes(2);
});
