import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';

import { ManagedLibraryPresetCard, TagHealthCard } from './tag-health-and-preset';

describe('TagHealthCard (Phase 8 UI)', () => {
  it('displays tag health with category chips, runs paged preview, polls run to completion, and handles 409', async () => {
    const previewBodies: Array<Record<string, unknown>> = [];
    let pollStep = 0;
    let healthCalls = 0;

    server.use(
      http.get('/api/library/v2/tag-health', () => {
        healthCalls += 1;
        return HttpResponse.json({
          success: true,
          score: healthCalls > 1 ? 96 : 88,
          grade: healthCalls > 1 ? 'A' : 'B',
          badge: healthCalls > 1 ? 'perfect' : 'good',
          total_albums: 40,
          total_tracks: 420,
          open_issue_count: healthCalls > 1 ? 0 : 12,
          summary:
            healthCalls > 1
              ? 'No open tag issues'
              : '10 files out of sync with library tags, 2 missing cover art',
          categories:
            healthCalls > 1
              ? []
              : [
                  {
                    key: 'out_of_sync_tags',
                    job_id: 'library_retag',
                    label: 'files out of sync with library tags',
                    count: 10,
                    fix_action: 'retag_files',
                  },
                  {
                    key: 'missing_cover_art',
                    job_id: 'missing_cover_art',
                    label: 'missing cover art',
                    count: 2,
                    fix_action: 'fill_cover_art',
                  },
                ],
        });
      }),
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
            previews: [
              {
                file_path: '/music/a.flac',
                available: true,
                changes: [{ changed: true }],
              },
            ],
          });
        }
        return HttpResponse.json({
          success: true,
          run_id: 'run-xyz',
          status: 'queued',
        });
      }),
      http.get('/api/library/v2/make-it-perfect/runs/run-xyz', () => {
        pollStep += 1;
        if (pollStep === 1) {
          return HttpResponse.json({
            success: true,
            run: {
              run_id: 'run-xyz',
              scope: 'library',
              entity_id: null,
              status: 'paused',
              total_tracks: 75,
              processed_tracks: 20,
              updated_files: 12,
              skipped_locked: 1,
              batch_id: 'b-1',
              error: null,
            },
          });
        }
        return HttpResponse.json({
          success: true,
          run: {
            run_id: 'run-xyz',
            scope: 'library',
            entity_id: null,
            status: 'completed',
            total_tracks: 75,
            processed_tracks: 75,
            updated_files: 40,
            skipped_locked: 1,
            batch_id: 'b-1',
            error: null,
          },
        });
      }),
    );

    render(<TagHealthCard pollIntervalMs={15} />);

    expect(await screen.findByText('88')).toBeInTheDocument();
    expect(screen.getByText(/Grade B/)).toBeInTheDocument();
    expect(screen.getByText('files out of sync with library tags')).toBeInTheDocument();
    expect(screen.getByText('missing cover art')).toBeInTheDocument();

    // Paged dry_run preview
    fireEvent.click(screen.getByRole('button', { name: 'Preview Make it perfect' }));
    expect(await screen.findByText(/Previewed 50 of 75 tracks/)).toBeInTheDocument();
    expect(previewBodies[0]).toMatchObject({
      scope: 'library',
      dry_run: true,
      limit: 50,
      after_track_id: 0,
    });

    // Load next page
    fireEvent.click(screen.getByRole('button', { name: 'Next 50 tracks' }));
    expect(await screen.findByText(/Previewed 25 of 75 tracks/)).toBeInTheDocument();
    expect(previewBodies[1]).toMatchObject({ after_track_id: 50 });

    // Start background run -> polls paused -> completed -> refreshes Tag Health to 96
    fireEvent.click(screen.getByRole('button', { name: 'Run Make it perfect' }));
    expect(
      await screen.findByText(/Make it perfect finished: 75 of 75 tracks/),
    ).toBeInTheDocument();
    expect(await screen.findByText('96')).toBeInTheDocument();
  });

  it('surfaces 409 conflict cleanly when another run is already active', async () => {
    server.use(
      http.get('/api/library/v2/tag-health', () =>
        HttpResponse.json({
          success: true,
          score: 90,
          grade: 'B',
          badge: 'good',
          total_albums: 10,
          total_tracks: 100,
          open_issue_count: 1,
          summary: '1 missing cover art',
          categories: [],
        }),
      ),
      http.post('/api/library/v2/make-it-perfect', async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        if (body.dry_run) {
          return HttpResponse.json({
            success: true,
            dry_run: true,
            total_tracks: 10,
            returned_tracks: 10,
            has_more: false,
            next_after_track_id: null,
            previews: [],
          });
        }
        return HttpResponse.json(
          {
            success: false,
            error: 'Another Make it perfect run is already active (run_id=other)',
          },
          { status: 409 },
        );
      }),
    );

    render(<TagHealthCard pollIntervalMs={50} />);
    expect(await screen.findByText('90')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Preview Make it perfect' }));
    expect(await screen.findByRole('button', { name: 'Run Make it perfect' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Run Make it perfect' }));
    expect(await screen.findByText(/already active/)).toBeInTheDocument();
  });

  it('picks up an active_run resumed after a server restart and polls it to completion', async () => {
    let polls = 0;
    server.use(
      http.get('/api/library/v2/tag-health', () =>
        HttpResponse.json({
          success: true,
          score: polls > 0 ? 100 : 85,
          grade: polls > 0 ? 'A+' : 'B',
          badge: polls > 0 ? 'perfect' : 'good',
          total_albums: 20,
          total_tracks: 200,
          open_issue_count: polls > 0 ? 0 : 15,
          summary: polls > 0 ? 'No open tag issues' : '15 files out of sync with library tags',
          categories: [],
          active_run:
            polls > 0
              ? null
              : {
                  run_id: 'resumed-1',
                  scope: 'library',
                  entity_id: null,
                  status: 'running',
                  total_tracks: 200,
                  processed_tracks: 90,
                  updated_files: 40,
                  skipped_locked: 0,
                  batch_id: 'b-r',
                  error: null,
                },
        }),
      ),
      http.get('/api/library/v2/make-it-perfect/runs/resumed-1', () => {
        polls += 1;
        return HttpResponse.json({
          success: true,
          run: {
            run_id: 'resumed-1',
            scope: 'library',
            entity_id: null,
            status: 'completed',
            total_tracks: 200,
            processed_tracks: 200,
            updated_files: 100,
            skipped_locked: 0,
            batch_id: 'b-r',
            error: null,
          },
        });
      }),
    );

    render(<TagHealthCard pollIntervalMs={15} />);
    expect(
      await screen.findByText(/Make it perfect finished: 200 of 200 tracks/),
    ).toBeInTheDocument();
    expect(await screen.findByText('100')).toBeInTheDocument();
  });

  it('renders a Stop button beside active progress, posts /stop, and stops polling', async () => {
    let stopCalls = 0;
    let pollCalls = 0;
    let stopped = false;

    server.use(
      http.get('/api/library/v2/tag-health', () =>
        HttpResponse.json({
          success: true,
          score: 84,
          grade: 'B',
          badge: 'good',
          total_albums: 15,
          total_tracks: 150,
          open_issue_count: 10,
          summary: '10 files out of sync with library tags',
          categories: [],
          active_run: stopped
            ? null
            : {
                run_id: 'stop-me-1',
                scope: 'library',
                entity_id: null,
                status: 'running',
                total_tracks: 150,
                processed_tracks: 30,
                updated_files: 12,
                skipped_locked: 0,
                batch_id: 'b-s',
                error: null,
              },
        }),
      ),
      http.get('/api/library/v2/make-it-perfect/runs/stop-me-1', () => {
        pollCalls += 1;
        return HttpResponse.json({
          success: true,
          run: {
            run_id: 'stop-me-1',
            scope: 'library',
            entity_id: null,
            status: stopped ? 'stopped' : 'running',
            total_tracks: 150,
            processed_tracks: 30,
            updated_files: 12,
            skipped_locked: 0,
            batch_id: 'b-s',
            error: null,
          },
        });
      }),
      http.post('/api/library/v2/make-it-perfect/runs/stop-me-1/stop', () => {
        stopCalls += 1;
        stopped = true;
        return HttpResponse.json({
          success: true,
          run: {
            run_id: 'stop-me-1',
            scope: 'library',
            entity_id: null,
            status: 'stopped',
            total_tracks: 150,
            processed_tracks: 30,
            updated_files: 12,
            skipped_locked: 0,
            batch_id: 'b-s',
            error: null,
          },
        });
      }),
    );

    render(<TagHealthCard pollIntervalMs={20} />);
    expect(
      await screen.findByText(/Running Make it perfect: 30 \/ 150 tracks/),
    ).toBeInTheDocument();
    const stopBtn = screen.getByRole('button', { name: 'Stop' });
    fireEvent.click(stopBtn);

    expect(
      await screen.findByText(/Make it perfect stopped after 30 of 150 tracks/),
    ).toBeInTheDocument();
    expect(stopCalls).toBe(1);
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull();

    const pollsAfterStop = pollCalls;
    await new Promise((r) => setTimeout(r, 60));
    expect(pollCalls).toBe(pollsAfterStop);
  });
});

describe('ManagedLibraryPresetCard (Phase 13 UI)', () => {
  it('loads checklist, lets user uncheck an item, sends exclude_keys, and fires onApplied', async () => {
    let appliedPayload: Record<string, unknown> | null = null;
    let applied = false;
    const onApplied = vi.fn();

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

    render(<ManagedLibraryPresetCard onApplied={onApplied} />);

    expect(await screen.findByText('Album tag consistency')).toBeInTheDocument();
    const rgCheckbox = screen.getByLabelText(/ReplayGain loudness tags/);
    expect(rgCheckbox).toBeChecked();

    fireEvent.click(rgCheckbox);
    expect(rgCheckbox).not.toBeChecked();

    fireEvent.click(screen.getByRole('button', { name: 'Apply Managed library preset' }));
    await waitFor(() => expect(appliedPayload).not.toBeNull());
    expect(appliedPayload).toEqual({
      exclude_keys: ['repair.jobs.replaygain_filler.enabled'],
    });
    expect(await screen.findByText(/Applied 1 settings \(1 skipped\)/)).toBeInTheDocument();
    expect(onApplied).toHaveBeenCalledTimes(1);
  });
});
