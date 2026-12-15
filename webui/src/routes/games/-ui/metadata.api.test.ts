import { HttpResponse, http } from 'msw';
import { describe, expect, it } from 'vitest';

import { server } from '@/test/msw';

import { fetchMetaJob } from './metadata.api';

describe('following a metadata job', () => {
  it('reads a job the server no longer knows (a restart) as lost, not as an error', async () => {
    server.use(
      http.get('/api/games/metadata/migration/jobs/gone', () =>
        HttpResponse.json({ error: 'not found' }, { status: 404 }),
      ),
    );
    const job = await fetchMetaJob('gone');
    expect(job.status).toBe('lost');
    expect(job.error).toMatch(/restarted/);
  });

  it('still fails on a real error', async () => {
    server.use(
      http.get('/api/games/metadata/migration/jobs/boom', () =>
        HttpResponse.json({ error: 'boom' }, { status: 500 }),
      ),
    );
    await expect(fetchMetaJob('boom')).rejects.toThrow();
  });
});
