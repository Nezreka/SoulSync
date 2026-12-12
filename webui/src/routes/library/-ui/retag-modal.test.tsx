import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import { KeptNote, RetagModal } from './retag-modal';

describe('a title kept for its version word (#2549)', () => {
  const track = {
    track_id: 1,
    album_id: 5,
    title: 'Song',
    track_number: 1,
    album_title: 'Album',
    album_type: 'album',
    file_path: '/music/song.flac',
    has_changes: false,
    diff: [],
  };

  it('says why the title stays', () => {
    render(
      <KeptNote
        track={{
          ...track,
          kept: [
            {
              field: 'Title',
              file_value: 'Song (Instrumental)',
              db_value: 'Song',
              changed: false,
              reason: 'version_word',
            },
          ],
        }}
      />,
    );
    expect(screen.getByText(/kept as Song \(Instrumental\)/)).toBeTruthy();
    expect(screen.getByText(/names a version/)).toBeTruthy();
  });

  it('shows nothing when nothing was kept', () => {
    const { container } = render(<KeptNote track={track} />);
    expect(container.textContent).toBe('');
  });
});

beforeEach(() => {
  server.use(
    http.get('/api/library/v2/tag-history/batches', () =>
      HttpResponse.json({ success: true, batches: [] }),
    ),
  );
});

it('uses the selected policy for both preview and writing', async () => {
  const previews: URLSearchParams[] = [];
  let written: Record<string, unknown> | undefined;
  server.use(
    http.get('/api/library/v2/albums/5/tag-preview', ({ request }) => {
      previews.push(new URL(request.url).searchParams);
      return HttpResponse.json({
        success: true,
        tracks: [
          {
            track_id: 1,
            album_id: 5,
            title: 'Song',
            file_path: '/music/song.opus',
            has_changes: true,
            diff: [{ field: 'Title', file_value: '', db_value: 'Song', changed: true }],
          },
        ],
      });
    }),
    http.post('/api/library/v2/tags/write', async ({ request }) => {
      written = (await request.json()) as Record<string, unknown>;
      return HttpResponse.json({ success: true, job_id: 'policy-write' });
    }),
    http.get('/api/library/v2/jobs/status', () =>
      HttpResponse.json({ running: false, result: { written: 1 } }),
    ),
  );
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <RetagModal entity="albums" id={5} title="Album" onClose={vi.fn()} />
    </QueryClientProvider>,
  );
  await screen.findAllByText('Song');
  fireEvent.change(screen.getByLabelText('Tag values'), { target: { value: 'fill_missing' } });
  fireEvent.change(screen.getByLabelText('Cover art'), { target: { value: 'skip' } });
  fireEvent.change(screen.getByLabelText('Lyrics'), { target: { value: 'fetch' } });
  fireEvent.change(screen.getByLabelText('Provider'), { target: { value: 'deezer' } });
  await waitFor(() => expect(screen.getByRole('button', { name: 'Write tags (1)' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Write tags (1)' }));
  await screen.findByText(/Done: 1 written/);
  const policy = { mode: 'fill_missing', cover_art: 'skip', lyrics: 'fetch', source: 'deezer' };
  expect(written).toMatchObject(policy);
  expect(Object.fromEntries(previews.at(-1)!)).toMatchObject(policy);
});

describe('Library v2 retag preview', () => {
  it('shows hand-tag protection without offering a write', async () => {
    server.use(
      http.get('/api/library/v2/albums/5/tag-preview', () =>
        HttpResponse.json({
          success: true,
          changed_count: 0,
          tracks: [
            {
              track_id: 1,
              title: 'Handwritten',
              album_id: 5,
              file_path: '/music/manual.opus',
              protected: true,
              has_changes: false,
              diff: [],
            },
          ],
        }),
      ),
    );
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <RetagModal entity="albums" id={5} title="Album" onClose={vi.fn()} />
      </QueryClientProvider>,
    );
    expect(await screen.findByText('Hand-tagged file protected')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Write tags (0)' })).toBeDisabled();
    expect(screen.queryByText('tags match')).not.toBeInTheDocument();
  });

  it('groups by stable album id and labels release types even when rows are interleaved', async () => {
    const previewTrack = (trackId: number, albumId: number, albumType: string, title: string) => ({
      track_id: trackId,
      title,
      track_number: trackId,
      album_id: albumId,
      album_title: 'Shared title',
      album_type: albumType,
      file_path: `/music/${trackId}.flac`,
      diff: [{ field: 'title', file_value: 'old', db_value: title, changed: true }],
      has_changes: true,
    });

    server.use(
      http.get('/api/library/v2/artists/7/tag-preview', () =>
        HttpResponse.json({
          success: true,
          tracks: [
            previewTrack(1, 10, 'album', 'Album track one'),
            previewTrack(2, 11, 'single', 'Single track'),
            previewTrack(3, 10, 'album', 'Album track two'),
          ],
          changed_count: 3,
          truncated: false,
        }),
      ),
    );

    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <RetagModal entity="artists" id={7} title="Artist" onClose={vi.fn()} />
      </QueryClientProvider>,
    );

    expect(await screen.findAllByText('Shared title')).toHaveLength(2);
    expect(screen.getByText('2 of 2 changing')).toBeInTheDocument();
    expect(screen.getByText('1 of 1 changing')).toBeInTheDocument();
    expect(screen.getByText('Album')).toBeInTheDocument();
    expect(screen.getByText('Single')).toBeInTheDocument();
  });

  it('offers a hand-set field as a choice instead of deciding for the user', async () => {
    // lib2's override layer means a title someone corrected IS the library's
    // title, so a re-tag keeps it. The preview has to SHOW that, with what the
    // catalogue wanted, or "keep mine" is a decision made behind their back.
    server.use(
      http.get('/api/library/v2/albums/5/tag-preview', () =>
        HttpResponse.json({
          success: true,
          tracks: [
            {
              track_id: 1,
              title: 'One Dance',
              track_number: 1,
              album_id: 10,
              album_title: 'Views',
              album_type: 'album',
              file_path: '/music/1.flac',
              diff: [
                {
                  field: 'Title',
                  file_value: 'One Dance',
                  db_value: 'One Dance (Radio Edit)',
                  changed: true,
                  manual: true,
                  manual_key: 'title',
                  provider_value: 'One Dance',
                },
              ],
              has_changes: true,
              has_manual_conflict: true,
            },
          ],
          changed_count: 1,
          truncated: false,
        }),
      ),
    );

    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <RetagModal entity="albums" id={5} title="Views" onClose={vi.fn()} />
      </QueryClientProvider>,
    );

    expect(await screen.findByText(/set by hand/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Keep mine \(/i })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.getByText('Current file')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Use "One Dance"/ })).toHaveAttribute(
      'aria-pressed',
      'false',
    );
    expect(screen.getByRole('button', { name: /Use "One Dance"/ })).toHaveTextContent(
      'Discovery / provider',
    );
  });

  it.each(['keep', 'release-title', 'keep-all'])(
    'preserves manual edits unless explicitly released (release title: %s)',
    async (choice) => {
      let body: Record<string, unknown> = {};
      server.use(
        http.get('/api/library/v2/albums/5/tag-preview', () =>
          HttpResponse.json({
            success: true,
            tracks: [
              {
                track_id: 1,
                title: 'One Dance',
                track_number: 1,
                album_id: 10,
                album_title: 'Views',
                album_type: 'album',
                file_path: '/music/1.flac',
                diff: [
                  {
                    field: 'Title',
                    file_value: 'a',
                    db_value: 'b',
                    changed: true,
                    manual: true,
                    manual_key: 'title',
                    provider_value: 'c',
                  },
                  {
                    field: 'Album',
                    file_value: 'd',
                    db_value: 'e',
                    changed: true,
                    manual: true,
                    manual_key: 'album_title',
                    provider_value: 'f',
                  },
                ],
                has_changes: true,
                has_manual_conflict: true,
              },
            ],
            changed_count: 1,
            truncated: false,
          }),
        ),
        http.post('/api/library/v2/tags/write', async ({ request }) => {
          body = (await request.json()) as Record<string, unknown>;
          return HttpResponse.json({ success: true, job_id: 'j-1' });
        }),
        http.get('/api/library/v2/jobs/status', () =>
          HttpResponse.json({
            success: true,
            running: false,
            current: 1,
            total: 1,
            result: { written: 1, skipped: 0, failed: 0 },
          }),
        ),
      );

      render(
        <QueryClientProvider client={createTestQueryClient()}>
          <RetagModal entity="albums" id={5} title="Views" onClose={vi.fn()} />
        </QueryClientProvider>,
      );

      // Release the title only; the album title keeps the hand-set value.
      const useProvider = await screen.findByRole('button', { name: /Use "c"/ });
      if (choice !== 'keep') fireEvent.click(useProvider);
      if (choice === 'keep-all') {
        fireEvent.click(screen.getByRole('button', { name: /Use "f"/ }));
        fireEvent.click(screen.getByRole('button', { name: /Keep mine for all/ }));
        for (const button of screen.getAllByRole('button', { name: /Keep mine \(/ })) {
          expect(button).toHaveAttribute('aria-pressed', 'true');
        }
      }
      fireEvent.click(screen.getByRole('button', { name: /Write tags/ }));
      await screen.findByText(/Done: 1 written/);

      // Per (track, field), not a blanket flag: settling the title must not hand
      // the album title over with it.
      expect(body.overwrite_manual).toEqual(
        choice === 'release-title' ? [[1, 'title']] : undefined,
      );
    },
  );
});

it('refreshes provider metadata explicitly before showing a new full preview', async () => {
  const depths: string[] = [];
  server.use(
    http.get('/api/library/v2/albums/5/tag-preview', ({ request }) => {
      depths.push(new URL(request.url).searchParams.get('depth') ?? 'light');
      return HttpResponse.json({
        success: true,
        tracks: [],
        changed_count: 0,
        truncated: false,
        refresh:
          new URL(request.url).searchParams.get('depth') === 'full'
            ? { refreshed: 2, errors: [] }
            : null,
      });
    }),
  );
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <RetagModal entity="albums" id={5} title="Album" onClose={vi.fn()} />
    </QueryClientProvider>,
  );
  await screen.findByText('No tracks with files.');
  fireEvent.click(await screen.findByRole('button', { name: /Refresh providers.*Full Retag/i }));
  await screen.findByText(/Provider metadata refreshed/);
  expect(depths).toContain('full');
});

it('reports an unavailable full refresh without claiming provider success', async () => {
  server.use(
    http.get('/api/library/v2/albums/5/tag-preview', () =>
      HttpResponse.json({
        success: true,
        tracks: [],
        refresh: { refreshed: 0, unavailable: 2, errors: [] },
      }),
    ),
  );
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <RetagModal entity="albums" id={5} title="Album" onClose={vi.fn()} />
    </QueryClientProvider>,
  );
  await screen.findByText('No tracks with files.');
  fireEvent.click(screen.getByRole('button', { name: /Refresh providers.*Full Retag/i }));
  await screen.findByText(/No fresh provider metadata available/);
  expect(screen.queryByText(/Provider metadata refreshed/)).not.toBeInTheDocument();
});

it('offers Sync to Plex when Plex is the server, and says what it did', async () => {
  // third #1062 review G15-5: 3.6.1's tag writer had "Sync to Plex/Jellyfin"
  let written: Record<string, unknown> | undefined;
  server.use(
    http.get('/api/library/v2/albums/5/tag-preview', () =>
      HttpResponse.json({
        success: true,
        server_type: 'plex',
        tracks: [
          {
            track_id: 1,
            album_id: 5,
            title: 'Song',
            file_path: '/music/song.opus',
            has_changes: true,
            diff: [{ field: 'Title', file_value: '', db_value: 'Song', changed: true }],
          },
        ],
      }),
    ),
    http.post('/api/library/v2/tags/write', async ({ request }) => {
      written = (await request.json()) as Record<string, unknown>;
      return HttpResponse.json({ success: true, job_id: 'sync-write' });
    }),
    http.get('/api/library/v2/jobs/status', () =>
      HttpResponse.json({
        running: false,
        result: {
          written: 1,
          server_sync: { server: 'plex', synced: 1, failed: 0, skipped: 0, errors: [] },
        },
      }),
    ),
  );
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <RetagModal entity="albums" id={5} title="Album" onClose={vi.fn()} />
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByLabelText('Sync to Plex'));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Write tags (1)' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Write tags (1)' }));
  await screen.findByText(/1 updated on Plex/);
  expect(written).toMatchObject({ sync_to_server: true });
});

it('hides the server sync for Navidrome, which reads tags itself', async () => {
  server.use(
    http.get('/api/library/v2/albums/5/tag-preview', () =>
      HttpResponse.json({ success: true, server_type: 'navidrome', tracks: [] }),
    ),
  );
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <RetagModal entity="albums" id={5} title="Album" onClose={vi.fn()} />
    </QueryClientProvider>,
  );
  await screen.findByRole('button', { name: 'Write tags (0)' });
  expect(screen.queryByLabelText(/Sync to/)).toBeNull();
});

it('shows recent music tag batches and undoes a batch with one click', async () => {
  let undoneId: string | null = null;
  server.use(
    http.get('/api/library/v2/albums/5/tag-preview', () =>
      HttpResponse.json({ success: true, server_type: 'navidrome', tracks: [] }),
    ),
    http.get('/api/library/v2/tag-history/batches', () =>
      HttpResponse.json({
        success: true,
        batches: undoneId
          ? []
          : [
              {
                batch_id: 'batch-abc',
                label: 'Album tag update',
                file_count: 3,
                created_at: '2026-12-05 12:00:00',
                undone_at: null,
              },
            ],
      }),
    ),
    http.post('/api/library/v2/tag-history/batches/batch-abc/undo', () => {
      undoneId = 'batch-abc';
      return HttpResponse.json({
        success: true,
        batch_id: 'batch-abc',
        restored_files: 3,
        restored_fields: 6,
        errors: [],
      });
    }),
  );
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <RetagModal entity="albums" id={5} title="Album" onClose={vi.fn()} />
    </QueryClientProvider>,
  );
  await screen.findByText('Album tag update');
  fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
  await screen.findByText(/Undid tag batch: restored 3 files/);
  expect(undoneId).toBe('batch-abc');
});
