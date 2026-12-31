import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';

import { AlbumTagHealthBadge } from './library-v2-page';

describe('AlbumTagHealthBadge (Phase 8 per-album UI)', () => {
  it('loads album tag health, previews Make it perfect, applies, polls to completion, and refreshes score', async () => {
    let healthCalls = 0;
    server.use(
      http.get('/api/library/v2/albums/42/tag-health', () => {
        healthCalls += 1;
        return HttpResponse.json({
          success: true,
          album_id: 42,
          score: healthCalls > 1 ? 100 : 72,
          grade: healthCalls > 1 ? 'A+' : 'C',
          badge: healthCalls > 1 ? 'perfect' : 'needs_attention',
          missing: healthCalls > 1 ? [] : ['synced_lyrics', 'bpm_key'],
          open_findings: healthCalls > 1 ? [] : ['library_retag'],
        });
      }),
      http.post('/api/library/v2/make-it-perfect', async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        expect(body.scope).toBe('album');
        expect(body.entity_id).toBe(42);
        if (body.dry_run) {
          return HttpResponse.json({
            success: true,
            dry_run: true,
            total_tracks: 3,
            previews: [
              { file_path: '/a.flac', changes: [{ changed: true }] },
              { file_path: '/b.flac', changes: [{ changed: true }] },
              { file_path: '/c.flac', changes: [{ changed: false }] },
            ],
          });
        }
        return HttpResponse.json({ success: true, run_id: 'alb-run-1', status: 'queued' });
      }),
      http.get('/api/library/v2/make-it-perfect/runs/alb-run-1', () =>
        HttpResponse.json({
          success: true,
          run: { status: 'completed', updated_files: 2, error: null },
        }),
      ),
    );

    render(<AlbumTagHealthBadge albumId={42} canTag pollIntervalMs={15} />);

    expect(await screen.findByText('Tag health: 72 (C)')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Make it perfect' }));
    const applyBtn = await screen.findByRole('button', { name: 'Apply to 2 tracks' });
    fireEvent.click(applyBtn);

    expect(await screen.findByText(/Updated 2 files/)).toBeInTheDocument();
    expect(await screen.findByText('Tag health: 100 (A+)')).toBeInTheDocument();
  });

  it('says when a file keeps the artist id it had (#3172)', async () => {
    server.use(
      http.get('/api/library/v2/albums/42/tag-health', () =>
        HttpResponse.json({ success: true, album_id: 42, score: 72, grade: 'C', missing: [] }),
      ),
      http.post('/api/library/v2/make-it-perfect', () =>
        HttpResponse.json({
          success: true,
          dry_run: true,
          total_tracks: 2,
          kept_ids: 2,
          previews: [{ file_path: '/a.flac', changes: [{ changed: true }] }],
        }),
      ),
    );

    render(<AlbumTagHealthBadge albumId={42} canTag pollIntervalMs={15} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Make it perfect' }));

    expect(
      await screen.findByText(/2 tracks name another MusicBrainz artist than the library/),
    ).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: /Apply to 1 track/ })).toBeInTheDocument();
  });
});
