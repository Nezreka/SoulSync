import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';

import { ManagedLibraryPresetCard, TagHealthCard } from './tag-health-and-preset';

describe('TagHealthCard (Phase 8 UI)', () => {
  it('displays library tag health, runs paged Make it perfect preview, and handles 409 conflict', async () => {
    const previewBodies: Array<Record<string, unknown>> = [];
    let runCount = 0;

    server.use(
      http.get('/api/library/v2/tag-health', () =>
        HttpResponse.json({
          success: true,
          score: 88,
          grade: 'B',
          badge: 'good',
          total_albums: 40,
          total_tracks: 420,
          open_issue_count: 12,
          summary: '10 missing lyrics, 2 missing cover art',
          categories: [],
        }),
      ),
      http.post('/api/library/v2/make-it-perfect', async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        if (body.dry_run) {
          previewBodies.push(body);
          const after = Number(body.after_track_id || 0);
          return HttpResponse.json({
            success: true,
            dry_run: true,
            total_tracks: 75,
            returned_tracks: after === 0 ? 50 : 25,
            has_more: after === 0,
            next_after_track_id: after === 0 ? 50 : null,
            previews: [{ file_path: '/music/a.flac', available: true, changes: [{ changed: true }] }],
          });
        }
        runCount += 1;
        if (runCount === 1) {
          return HttpResponse.json({ success: true, run_id: 'run-xyz', status: 'queued' });
        }
        return HttpResponse.json(
          { success: false, error: 'Another Make it perfect run is already active (run_id=run-xyz)' },
          { status: 409 },
        );
      }),
    );

    render(<TagHealthCard />);

    expect(await screen.findByText('88')).toBeInTheDocument();
    expect(screen.getByText(/Grade B/)).toBeInTheDocument();
    expect(screen.getByText('10 missing lyrics, 2 missing cover art')).toBeInTheDocument();

    // Paged dry_run preview
    fireEvent.click(screen.getByRole('button', { name: 'Preview Make it perfect' }));
    expect(await screen.findByText(/Previewed 50 of 75 tracks/)).toBeInTheDocument();
    expect(previewBodies[0]).toMatchObject({ scope: 'library', dry_run: true, limit: 50, after_track_id: 0 });

    // Load next page
    fireEvent.click(screen.getByRole('button', { name: 'Next 50 tracks' }));
    expect(await screen.findByText(/Previewed 25 of 75 tracks/)).toBeInTheDocument();
    expect(previewBodies[1]).toMatchObject({ after_track_id: 50 });

    // Start background run
    fireEvent.click(screen.getByRole('button', { name: 'Run Make it perfect' }));
    expect(await screen.findByText(/Make it perfect started in the background/)).toBeInTheDocument();

    // Second overlapping click surfaces 409 message cleanly
    fireEvent.click(screen.getByRole('button', { name: 'Run Make it perfect' }));
    expect(await screen.findByText(/already active/)).toBeInTheDocument();
  });
});

describe('ManagedLibraryPresetCard (Phase 13 UI)', () => {
  it('loads checklist, lets user uncheck an item, and sends exclude_keys on Apply', async () => {
    let appliedPayload: Record<string, unknown> | null = null;
    let applied = false;

    server.use(
      http.get('/api/library/v2/presets/managed-library', () =>
        HttpResponse.json({
          success: true,
          preset_id: 'managed_library',
          title: 'Managed library',
          description: 'Turns on recommended defaults. Every option stays switchable.',
          total: 2,
          already_set_count: applied ? 1 : 0,
          fully_applied: false,
          settings: [
            {
              key: 'repair.jobs.album_tag_consistency.enabled',
              label: 'Album tag consistency',
              category: 'repair',
              description: 'Align album tags across tracks.',
              target_value: true,
              current_value: applied ? true : null,
              already_set: applied,
            },
            {
              key: 'repair.jobs.replaygain_filler.enabled',
              label: 'ReplayGain loudness tags',
              category: 'repair',
              description: 'Compute ReplayGain loudness.',
              target_value: true,
              current_value: null,
              already_set: false,
            },
          ],
        }),
      ),
      http.post('/api/library/v2/presets/managed-library', async ({ request }) => {
        appliedPayload = (await request.json()) as Record<string, unknown>;
        applied = true;
        return HttpResponse.json({
          success: true,
          preset_id: 'managed_library',
          applied: ['repair.jobs.album_tag_consistency.enabled'],
          skipped: ['repair.jobs.replaygain_filler.enabled'],
          total: 2,
        });
      }),
    );

    render(<ManagedLibraryPresetCard />);

    expect(await screen.findByText('Album tag consistency')).toBeInTheDocument();
    const rgCheckbox = screen.getByLabelText(/ReplayGain loudness tags/);
    expect(rgCheckbox).toBeChecked();

    // Opt out of ReplayGain before applying
    fireEvent.click(rgCheckbox);
    expect(rgCheckbox).not.toBeChecked();

    fireEvent.click(screen.getByRole('button', { name: 'Apply Managed library preset' }));
    await waitFor(() => expect(appliedPayload).not.toBeNull());
    expect(appliedPayload).toEqual({
      exclude_keys: ['repair.jobs.replaygain_filler.enabled'],
    });
    expect(await screen.findByText(/Applied 1 settings \(1 skipped\)/)).toBeInTheDocument();
  });
});
