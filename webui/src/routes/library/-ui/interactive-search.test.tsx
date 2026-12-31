import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import type { LibraryV2HistoryEntry, SourceSearchResult } from '../-library-v2.api';

import { isPastedLink } from '../-library-v2.api';
import {
  classifyGrabOutcome,
  InteractiveSearchModal,
  sortSourceSearchResults,
} from './interactive-search';

describe('classifyGrabOutcome', () => {
  const NOW = Date.parse('2026-01-01T00:00:00Z');

  function entry(overrides: Partial<LibraryV2HistoryEntry>): LibraryV2HistoryEntry {
    return {
      date: new Date(NOW).toISOString(),
      event_type: 'x',
      category: 'info',
      title: null,
      detail: null,
      source: null,
      ...overrides,
    };
  }

  it('reports pending when there is no fresh terminal event', () => {
    expect(classifyGrabOutcome([], NOW)).toEqual({ status: 'pending' });
    expect(classifyGrabOutcome([entry({ category: 'info' })], NOW)).toEqual({
      status: 'pending',
    });
  });

  it('ignores a stale event left over from an earlier grab of the same track', () => {
    const stale = entry({ category: 'quarantined', date: new Date(NOW - 60_000).toISOString() });
    expect(classifyGrabOutcome([stale], NOW)).toEqual({ status: 'pending' });
  });

  it('reports failed for a fresh quarantined event, combining title + detail', () => {
    const fresh = entry({
      category: 'quarantined',
      title: 'Quarantined',
      detail: 'AcoustID mismatch',
    });
    expect(classifyGrabOutcome([fresh], NOW)).toEqual({
      status: 'failed',
      message: 'Quarantined: AcoustID mismatch',
    });
  });

  it('reports failed for a fresh failed-category event with no detail', () => {
    const fresh = entry({ category: 'failed', title: 'Grab failed', detail: null });
    expect(classifyGrabOutcome([fresh], NOW)).toEqual({
      status: 'failed',
      message: 'Grab failed',
    });
  });

  it('reports imported for a fresh imported event', () => {
    expect(classifyGrabOutcome([entry({ category: 'imported' })], NOW)).toEqual({
      status: 'imported',
    });
  });

  it('tolerates ~10s of clock skew around the grab start time', () => {
    const justInside = entry({ category: 'imported', date: new Date(NOW - 9_000).toISOString() });
    expect(classifyGrabOutcome([justInside], NOW)).toEqual({ status: 'imported' });

    const tooOld = entry({ category: 'imported', date: new Date(NOW - 11_000).toISOString() });
    expect(classifyGrabOutcome([tooOld], NOW)).toEqual({ status: 'pending' });
  });
});

describe('library v2 interactive grab', () => {
  it('searches without a text field, and Escape closes the dialog', async () => {
    const searches: unknown[] = [];
    server.use(
      http.get('/api/search/sources', () => HttpResponse.json({ mode: 'soulseek', sources: [] })),
      http.post('/api/search', async ({ request }) => {
        searches.push(await request.json());
        return HttpResponse.json({ results: [] });
      }),
    );
    const onClose = vi.fn();
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <InteractiveSearchModal canWrite initialQuery="Artist" onClose={onClose} />
      </QueryClientProvider>,
    );

    // An artist-wide search has no library entity, so it still sends its text.
    await waitFor(() => expect(searches).toEqual([{ query: 'Artist' }]));
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  });

  it('does not let a track-scoped dialog attach an album result', async () => {
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({
          mode: 'usenet',
          sources: [{ name: 'usenet', display_name: 'Usenet' }],
        }),
      ),
      http.post('/api/search', () =>
        HttpResponse.json({
          results: [{ result_type: 'album', title: 'Whole Album', artist: 'Artist', size: 10 }],
        }),
      ),
    );
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <InteractiveSearchModal
          canWrite
          initialQuery="Artist Track"
          entity={{ trackId: 42 }}
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    );

    const blocked = await screen.findByRole('button', { name: 'Album result' });
    expect(blocked).toBeDisabled();
    expect(blocked).toHaveAttribute(
      'title',
      'An album result cannot be attached to one library track',
    );
    // the source didn't say how many
    expect(screen.getByText('album · ? tracks')).toBeInTheDocument();
  });

  it('plays a track hit before it is taken, and offers no play for a release (#1911)', async () => {
    const startStream = vi.fn(async (_result: Record<string, unknown>) => {});
    window.startStream = startStream as unknown as typeof window.startStream;
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({ mode: 'soulseek', sources: [{ name: 'soulseek' }] }),
      ),
      http.post('/api/search', () =>
        HttpResponse.json({
          results: [
            {
              result_type: 'track',
              username: 'peer1',
              filename: 'Music/Artist - Song.flac',
              title: 'Song',
              artist: 'Artist',
              size: 30_000_000,
            },
            { result_type: 'track', username: 'usenet', filename: 'Release', size: 10 },
          ],
        }),
      ),
    );
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <InteractiveSearchModal canWrite initialQuery="Artist Song" onClose={vi.fn()} />
      </QueryClientProvider>,
    );

    const listen = await screen.findAllByRole('button', { name: /^Listen to/ });
    // the usenet hit is a whole release: one play button, the peer's
    expect(listen).toHaveLength(1);
    fireEvent.click(listen[0]);
    await waitFor(() =>
      expect(startStream).toHaveBeenCalledWith(
        expect.objectContaining({ username: 'peer1', filename: 'Music/Artist - Song.flac' }),
      ),
    );
    Reflect.deleteProperty(window, 'startStream');
  });

  it('keeps unknown publish dates behind known releases in both age directions', () => {
    const result = (title: string, publishDate?: string): SourceSearchResult => ({
      result_type: 'track',
      username: 'usenet',
      filename: `${title}.flac`,
      title,
      size: 1,
      _source_metadata: { publish_date: publishDate },
    });
    const rows = [
      result('Unknown'),
      result('Older', '2020-01-01T00:00:00Z'),
      result('Newer', '2025-01-01T00:00:00Z'),
      result('Invalid', 'not-a-date'),
    ];

    expect(sortSourceSearchResults(rows, 'age', -1).map((row) => row.title)).toEqual([
      'Older',
      'Newer',
      'Unknown',
      'Invalid',
    ]);
    expect(sortSourceSearchResults(rows, 'age', 1).map((row) => row.title)).toEqual([
      'Newer',
      'Older',
      'Unknown',
      'Invalid',
    ]);
  });

  it('keeps Prowlarr release/context fields separate and never shows seeders for Usenet', async () => {
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({
          mode: 'usenet',
          sources: [{ name: 'usenet', display_name: 'Usenet' }],
        }),
      ),
      http.post('/api/search', () =>
        HttpResponse.json({
          results: [
            {
              result_type: 'track',
              source: 'usenet',
              username: 'usenet',
              filename: 'opaque',
              release_title: 'TEAM-WEB-Various.Artists-Compilation-FLAC-2026',
              artist: 'Real Artist',
              matched_album_title: 'Real Album',
              size: 4096,
              _source_metadata: { protocol: 'usenet', indexer: 'NZBGeek', grabs: 42, seeders: 999 },
            },
          ],
        }),
      ),
    );
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <InteractiveSearchModal canWrite initialQuery="Real Artist Real Album" onClose={vi.fn()} />
      </QueryClientProvider>,
    );

    await screen.findByText('TEAM-WEB-Various.Artists-Compilation-FLAC-2026');
    expect(screen.getByText('Real Artist')).toBeInTheDocument();
    expect(screen.getByText('Matched to Real Album')).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Peers' })).not.toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Grabs' })).toBeInTheDocument();
    expect(screen.queryByText(/999 seeders/i)).not.toBeInTheDocument();
    const grabs = screen.getByRole('checkbox', { name: 'Grabs' });
    fireEvent.click(grabs);
    expect(screen.queryByRole('columnheader', { name: 'Grabs' })).not.toBeInTheDocument();
    fireEvent.click(grabs); // restore persisted preference for following tests
  });

  it('shows the candidate download error and retries the same result', async () => {
    let attempts = 0;
    const submitted: unknown[] = [];
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({
          mode: 'soulseek',
          sources: [{ name: 'soulseek', display_name: 'Soulseek' }],
        }),
      ),
      http.post('/api/search', () =>
        HttpResponse.json({
          results: [
            {
              result_type: 'track',
              username: 'peer-one',
              filename: 'Artist/Selected.flac',
              title: 'Selected',
              artist: 'Artist',
              quality: 'flac',
              size: 4096,
              free_upload_slots: 1,
              queue_length: 0,
            },
          ],
        }),
      ),
      http.post('/api/download', async ({ request }) => {
        attempts += 1;
        submitted.push(await request.json());
        return HttpResponse.json(
          attempts === 1
            ? { success: false, error: 'Download client rejected the transfer' }
            : { success: true },
        );
      }),
    );

    const queryClient = createTestQueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <InteractiveSearchModal canWrite initialQuery="Artist Selected" onClose={vi.fn()} />
      </QueryClientProvider>,
    );

    fireEvent.click(await screen.findByRole('button', { name: 'Download' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Download client rejected the transfer',
    );
    const retry = screen.getByRole('button', { name: 'Retry' });
    expect(retry).toBeEnabled();

    fireEvent.click(retry);

    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    expect(screen.getByRole('button', { name: 'Started ✓' })).toBeDisabled();
    expect(attempts).toBe(2);
    expect(submitted[1]).toEqual(submitted[0]);
  });

  it('iss27-12: searches every source by default and clicking Usenet selects Usenet', async () => {
    const searches: unknown[] = [];
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({
          mode: 'hybrid',
          sources: [
            { name: 'soulseek', display_name: 'Soulseek' },
            { name: 'usenet', display_name: 'Usenet' },
          ],
        }),
      ),
      http.post('/api/search', async ({ request }) => {
        searches.push(await request.json());
        return HttpResponse.json({ results: [] });
      }),
    );

    const queryClient = createTestQueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <InteractiveSearchModal
          canWrite
          initialQuery="Artist Selected"
          entity={{ trackId: 321, albumId: 12 }}
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    );

    // The initial auto-run waits for the source list, then fans out to
    // every configured source instead of relying on a single fallback pick.
    // A library entity sends no text: the server searches its track and release.
    await waitFor(() => expect(searches).toHaveLength(2));
    expect(searches).toEqual(
      expect.arrayContaining([
        { source: 'soulseek', lib2_track_id: 321, lib2_album_id: 12 },
        { source: 'usenet', lib2_track_id: 321, lib2_album_id: 12 },
      ]),
    );

    // Regression: the selected-looking Usenet chip must INCLUDE Usenet. The
    // old exclusion-set implementation did the opposite and made live
    // Usenet results appear to have disappeared. The click searches again.
    fireEvent.click(await screen.findByRole('button', { name: 'Usenet' }));
    expect(screen.getByRole('button', { name: 'Usenet' })).toHaveAttribute('aria-pressed', 'true');

    await waitFor(() => expect(searches).toHaveLength(3));
    expect(searches[2]).toEqual({ source: 'usenet', lib2_track_id: 321, lib2_album_id: 12 });
  });

  it('searches the sources outside the download setup only on request', async () => {
    const searches: unknown[] = [];
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({
          mode: 'soulseek',
          sources: [{ name: 'soulseek', display_name: 'Soulseek' }],
          extra: [
            { name: 'youtube', display_name: 'YouTube' },
            { name: 'soundcloud', display_name: 'SoundCloud' },
          ],
        }),
      ),
      http.post('/api/search', async ({ request }) => {
        searches.push(((await request.json()) as { source?: string }).source);
        return HttpResponse.json({ results: [] });
      }),
    );

    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <InteractiveSearchModal
          canWrite
          initialQuery="x"
          entity={{ trackId: 1 }}
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    );

    await waitFor(() => expect(searches).toEqual(['soulseek']));
    fireEvent.click(await screen.findByRole('button', { name: '+ YouTube, SoundCloud' }));
    await waitFor(() => expect(searches).toHaveLength(4));
    expect(searches.slice(1).sort()).toEqual(['soulseek', 'soundcloud', 'youtube']);
  });

  it('keeps what the download checks passed over behind filter chips', async () => {
    const hit = (title: string, decision?: object) => ({
      result_type: 'track',
      username: 'hifi',
      filename: `hifi::${title}`,
      size: 1,
      title,
      artist: 'Topic, A7S',
      quality: 'flac',
      ...(decision ? { decision } : {}),
    });
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({ mode: 'hifi', sources: [{ name: 'hifi', display_name: 'HiFi' }] }),
      ),
      http.post('/api/search', () =>
        HttpResponse.json({
          queries: ['Topic Kernkraft 400 (A Better Day)', 'Kernkraft 400 (A Better Day)'],
          target: { title: 'Kernkraft 400 (A Better Day)', artists: ['Topic', 'A7S'] },
          results: [
            hit('Kernkraft 400 (A Better Day)', { accepted: true, code: 'accepted' }),
            hit('Kernkraft 400 (Sped Up)', {
              accepted: false,
              code: 'version_conflict',
              detail: 'sped up version, asked for the original',
              stage: 'version',
            }),
            hit('Kernkraft 400 (cover)', {
              accepted: false,
              code: 'artist_mismatch',
              detail: 'Robbe vs Topic, A7S',
              stage: 'identity',
            }),
          ],
        }),
      ),
    );

    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <InteractiveSearchModal
          canWrite
          initialQuery="x"
          entity={{ trackId: 1 }}
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    );

    expect(await screen.findByText('Kernkraft 400 (A Better Day)')).toBeInTheDocument();
    expect(
      screen.getByText('Searching for “Kernkraft 400 (A Better Day)” by Topic, A7S · 2 searches'),
    ).toBeInTheDocument();
    expect(screen.queryByText('Kernkraft 400 (Sped Up)')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'All filtered · 2' })).toBeInTheDocument();

    // one reason at a time, below a divider the list scrolls to...
    const scrolled = vi.fn();
    Element.prototype.scrollIntoView = scrolled;
    fireEvent.click(screen.getByRole('button', { name: 'wrong version · 1' }));
    expect(screen.getByText('Kernkraft 400 (Sped Up)')).toBeInTheDocument();
    expect(screen.getByText('Filtered — shown anyway · 1')).toBeInTheDocument();
    expect(screen.getByText(/1 of 3 results · 1 filtered shown/)).toBeInTheDocument();
    expect(scrolled).toHaveBeenCalledOnce();
    expect(screen.getByText('version: sped up')).toBeInTheDocument();
    expect(screen.queryByText('Kernkraft 400 (cover)')).not.toBeInTheDocument();
    // ...or all of them
    fireEvent.click(screen.getByRole('button', { name: 'All filtered · 2' }));
    expect(screen.getByText('Kernkraft 400 (cover)')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'All filtered · 2' }));
    expect(screen.queryByText('Kernkraft 400 (Sped Up)')).not.toBeInTheDocument();
    Reflect.deleteProperty(Element.prototype, 'scrollIntoView');
  });

  it('#1980: with nothing passing, the filtered hits show by themselves, nearest miss first', async () => {
    const hit = (title: string, artist: string, decision: object) => ({
      result_type: 'track',
      username: 'deezer_dl',
      filename: `dz::${artist}`,
      size: 1,
      title,
      artist,
      quality: 'mp3',
      decision,
    });
    const wrongArtist = (artist: string) =>
      hit('The First Noel', artist, {
        accepted: false,
        code: 'artist_mismatch',
        detail: `${artist} vs Frank Sinatra`,
        stage: 'identity',
      });
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({
          mode: 'deezer',
          sources: [{ name: 'deezer_dl', display_name: 'Deezer' }],
        }),
      ),
      http.post('/api/search', () =>
        HttpResponse.json({
          results: [
            wrongArtist('Christafari'),
            wrongArtist('Josh Groban'),
            hit('The First Noel', 'Frank Sinatra', {
              accepted: false,
              code: 'duration_mismatch',
              detail: '3:30 vs expected 2:42',
              stage: 'duration',
            }),
          ],
        }),
      ),
    );
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <InteractiveSearchModal
          canWrite
          initialQuery="x"
          entity={{ trackId: 1 }}
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    );
    expect(await screen.findByText('Frank Sinatra')).toBeInTheDocument();
    const artists = screen
      .getAllByText(/^(Frank Sinatra|Christafari|Josh Groban)$/)
      .map((el) => el.textContent);
    expect(artists[0]).toBe('Frank Sinatra');
    expect(screen.getByRole('button', { name: 'All filtered · 3' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });

  it('iss27-01: merges results from the sources that succeed when one source search fails', async () => {
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({
          mode: 'hybrid',
          sources: [
            { name: 'soulseek', display_name: 'Soulseek' },
            { name: 'usenet', display_name: 'Usenet' },
          ],
        }),
      ),
      http.post('/api/search', async ({ request }) => {
        const body = (await request.json()) as { source?: string };
        if (body.source === 'usenet') {
          return HttpResponse.json({ error: 'Usenet indexer timed out' }, { status: 500 });
        }
        return HttpResponse.json({
          results: [
            {
              result_type: 'track',
              username: 'peer',
              filename: 'Found.flac',
              title: 'Found',
              quality: 'flac',
              size: 10,
            },
          ],
        });
      }),
    );

    const queryClient = createTestQueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <InteractiveSearchModal canWrite initialQuery="Artist Selected" onClose={vi.fn()} />
      </QueryClientProvider>,
    );

    // Soulseek's result still renders even though Usenet's search failed —
    // one source failing must not blank the whole result set (iss27-01).
    await screen.findByText('Found');
    expect(screen.queryByText(/search failed/i)).not.toBeInTheDocument();
    // dd28-06: ...but the failure must still be SAID. Previously a Usenet
    // timeout or 500 produced no banner, no chip state and no log the user
    // could see, so "Usenet never finds anything" looked like a property of
    // Usenet instead of a broken call.
    await screen.findByText(/Usenet could not be searched/i);
  });

  it('iss27-12: source chips expose an intuitive exact subset and normalize all', async () => {
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({
          mode: 'hybrid',
          sources: [
            { name: 'soulseek', display_name: 'Soulseek' },
            { name: 'usenet', display_name: 'Usenet' },
            { name: 'tidal', display_name: 'Tidal' },
          ],
        }),
      ),
      http.post('/api/search', () => HttpResponse.json({ results: [] })),
    );

    const queryClient = createTestQueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <InteractiveSearchModal canWrite initialQuery="Artist Selected" onClose={vi.fn()} />
      </QueryClientProvider>,
    );

    await screen.findByRole('button', { name: 'Tidal' });
    expect(screen.getByRole('button', { name: 'All sources' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.getByRole('button', { name: 'Soulseek' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );

    // From "All", the first individual click selects exactly that source;
    // further clicks build a true multi-select subset.
    fireEvent.click(screen.getByRole('button', { name: 'Soulseek' }));
    expect(screen.getByRole('button', { name: 'Soulseek' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.getByRole('button', { name: 'Usenet' })).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(screen.getByRole('button', { name: 'Usenet' }));
    expect(screen.getByRole('button', { name: 'All sources' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );
    expect(screen.getByRole('button', { name: 'Tidal' })).toHaveAttribute('aria-pressed', 'false');

    // Selecting the final source is equivalent to "All sources" and is
    // normalized back to that one canonical state.
    fireEvent.click(screen.getByRole('button', { name: 'Tidal' }));
    expect(screen.getByRole('button', { name: 'All sources' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.getByRole('button', { name: 'Usenet' })).toHaveAttribute('aria-pressed', 'false');
  });

  it('iss27-14: renders a fast source before a slow source finishes', async () => {
    let releaseSlow!: () => void;
    const slowGate = new Promise<void>((resolve) => {
      releaseSlow = resolve;
    });
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({
          mode: 'hybrid',
          sources: [
            { name: 'soulseek', display_name: 'Soulseek' },
            { name: 'usenet', display_name: 'Usenet' },
          ],
        }),
      ),
      http.post('/api/search', async ({ request }) => {
        const body = (await request.json()) as { source?: string };
        if (body.source === 'soulseek') {
          await slowGate;
          return HttpResponse.json({
            results: [
              {
                result_type: 'track',
                username: 'peer',
                filename: 'Slow.flac',
                title: 'Slow Soulseek result',
                size: 10,
              },
            ],
          });
        }
        return HttpResponse.json({
          results: [
            {
              result_type: 'track',
              username: 'usenet',
              filename: 'Fast.flac',
              title: 'Fast Usenet result',
              size: 10,
            },
          ],
        });
      }),
    );

    const queryClient = createTestQueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <InteractiveSearchModal canWrite initialQuery="Artist Selected" onClose={vi.fn()} />
      </QueryClientProvider>,
    );

    expect(await screen.findByText('Fast Usenet result')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent(/remaining sources are still searching/i);
    const clientStatus = screen.getByLabelText('Search client status');
    expect(clientStatus).toHaveTextContent(/Usenet.*Finished/);
    expect(clientStatus).toHaveTextContent(/Soulseek.*Searching/);
    expect(screen.queryByText('Slow Soulseek result')).not.toBeInTheDocument();

    releaseSlow();
    expect(await screen.findByText('Slow Soulseek result')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('status')).not.toBeInTheDocument());
  });

  it('iss27-13: renders switch chrome as a sibling of the accessible checkbox', async () => {
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({
          mode: 'soulseek',
          sources: [{ name: 'soulseek', display_name: 'Soulseek' }],
        }),
      ),
      http.post('/api/search', () => HttpResponse.json({ results: [] })),
    );

    const queryClient = createTestQueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <InteractiveSearchModal canWrite initialQuery="Artist Selected" onClose={vi.fn()} />
      </QueryClientProvider>,
    );

    const quality = await screen.findByRole('checkbox', { name: 'Quality check' });
    expect(quality).toBeChecked();
    expect(quality.nextElementSibling).toHaveAttribute('aria-hidden', 'true');
  });

  it('filters to only results meeting the quality profile cutoff (deep-dive D3)', async () => {
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({
          mode: 'hybrid',
          sources: [{ name: 'soulseek', display_name: 'Soulseek' }],
        }),
      ),
      http.get('/api/library/v2/quality-profiles', () =>
        HttpResponse.json({
          success: true,
          profiles: [
            {
              id: 1,
              name: 'Lossless',
              description: null,
              upgrade_policy: 'until_cutoff',
              upgrade_cutoff_index: 0,
              ranked_targets: [{ label: 'FLAC', format: 'flac' }],
              repair_job_id: 'x',
            },
          ],
        }),
      ),
      http.post('/api/search', () =>
        HttpResponse.json({
          results: [
            {
              result_type: 'track',
              username: 'peer',
              filename: 'Good.flac',
              title: 'Good',
              quality: 'flac',
              size: 10,
            },
            {
              result_type: 'track',
              username: 'peer',
              filename: 'Bad.mp3',
              title: 'Bad',
              quality: 'mp3',
              bitrate: 128,
              size: 5,
            },
          ],
        }),
      ),
    );

    const queryClient = createTestQueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <InteractiveSearchModal
          canWrite
          initialQuery="Artist Selected"
          entity={{ qualityProfileId: 1 }}
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    );

    await screen.findByText('Good');
    expect(screen.getByText('Bad')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('checkbox', { name: 'Only show results meeting cutoff' }));

    await waitFor(() => expect(screen.queryByText('Bad')).not.toBeInTheDocument());
    expect(screen.getByText('Good')).toBeInTheDocument();
  });

  it('§52.12.4: requires an explicit Force confirmation before grabbing a below-profile candidate with Quality check off', async () => {
    let downloadCalls = 0;
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({
          mode: 'hybrid',
          sources: [{ name: 'soulseek', display_name: 'Soulseek' }],
        }),
      ),
      http.get('/api/library/v2/quality-profiles', () =>
        HttpResponse.json({
          success: true,
          profiles: [
            {
              id: 1,
              name: 'Lossless',
              description: null,
              upgrade_policy: 'until_cutoff',
              upgrade_cutoff_index: 0,
              ranked_targets: [{ label: 'FLAC', format: 'flac' }],
              repair_job_id: 'x',
            },
          ],
        }),
      ),
      http.post('/api/search', () =>
        HttpResponse.json({
          results: [
            {
              result_type: 'track',
              username: 'peer',
              filename: 'Bad.mp3',
              title: 'Bad',
              quality: 'mp3',
              bitrate: 128,
              size: 5,
            },
          ],
        }),
      ),
      http.post('/api/download', () => {
        downloadCalls += 1;
        return HttpResponse.json({ success: true });
      }),
    );

    // the SoulSync modal, never the browser's prompt
    const browserConfirm = vi.spyOn(window, 'confirm');
    const answer = { value: false };
    const confirmDialog = vi.fn(async () => answer.value);
    window.showConfirmDialog = confirmDialog as never;
    const queryClient = createTestQueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <InteractiveSearchModal
          canWrite
          initialQuery="Artist Selected"
          entity={{ qualityProfileId: 1 }}
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    );

    try {
      await screen.findByText('Bad');
      fireEvent.click(screen.getByRole('checkbox', { name: 'Quality check' }));
      fireEvent.click(screen.getByRole('button', { name: 'Download' }));

      // Declined the Force confirmation — nothing dispatched.
      await waitFor(() => expect(confirmDialog).toHaveBeenCalled());
      const options = (
        confirmDialog.mock.calls[0] as unknown as [{ message: string; confirmText: string }]
      )[0];
      expect(options.message).toMatch(/below.*profile/i);
      expect(options.confirmText).toBe('Force download');
      expect(downloadCalls).toBe(0);

      answer.value = true;
      fireEvent.click(screen.getByRole('button', { name: 'Download' }));

      await waitFor(() => expect(downloadCalls).toBe(1));
      expect(browserConfirm).not.toHaveBeenCalled();
    } finally {
      delete window.showConfirmDialog;
      browserConfirm.mockRestore();
    }
  });

  it('shows the selected client download progress after dispatch', async () => {
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({ mode: 'hifi', sources: [{ name: 'hifi', display_name: 'HiFi' }] }),
      ),
      http.post('/api/search', () =>
        HttpResponse.json({
          results: [
            {
              result_type: 'track',
              source: 'hifi',
              username: 'hifi',
              filename: 'Track.flac',
              title: 'Track',
              artist: 'Artist',
              quality: 'flac',
              size: 4096,
            },
          ],
        }),
      ),
      http.post('/api/download', () => HttpResponse.json({ success: true })),
      http.get('/api/library/v2/tracks/42/queue-status', () =>
        HttpResponse.json({
          tracks: { 42: { status: 'downloading', progress_pct: 37 } },
          albums: { 12: 1 },
        }),
      ),
      http.get('/api/library/v2/tracks/42/history', () =>
        HttpResponse.json({ success: true, history: [] }),
      ),
    );
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <InteractiveSearchModal
          canWrite
          initialQuery="Artist Track"
          entity={{ trackId: 42, albumId: 12 }}
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    );

    fireEvent.click(await screen.findByRole('button', { name: 'Download' }));
    expect(
      await screen.findByRole('button', { name: 'Downloading 37%' }, { timeout: 5000 }),
    ).toBeDisabled();
  }, 7000);

  it('surfaces a quarantine outcome that lands after the grab dispatch resolves', async () => {
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({
          mode: 'soulseek',
          sources: [{ name: 'soulseek', display_name: 'Soulseek' }],
        }),
      ),
      http.post('/api/search', () =>
        HttpResponse.json({
          results: [
            {
              result_type: 'track',
              username: 'peer',
              filename: 'Artist/Track.flac',
              title: 'Track',
              artist: 'Artist',
              quality: 'flac',
              size: 4096,
            },
          ],
        }),
      ),
      http.post('/api/download', () => HttpResponse.json({ success: true })),
      http.get('/api/library/v2/tracks/42/queue-status', () =>
        HttpResponse.json({ tracks: {}, albums: {} }),
      ),
      http.get('/api/library/v2/tracks/42/history', () =>
        HttpResponse.json({
          success: true,
          history: [
            {
              date: new Date().toISOString(),
              event_type: 'import_file_quarantined',
              category: 'quarantined',
              title: 'Quarantined',
              detail: 'AcoustID mismatch',
              source: 'acquisition',
            },
          ],
        }),
      ),
    );

    const queryClient = createTestQueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <InteractiveSearchModal
          canWrite
          initialQuery="Artist Track"
          entity={{ trackId: 42 }}
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    );

    fireEvent.click(await screen.findByRole('button', { name: 'Download' }));

    // Dispatch resolving is NOT the real outcome — a grab naming a library
    // entity must wait for the pipeline's verdict instead of claiming
    // success immediately.
    expect(await screen.findByRole('button', { name: 'Verifying…' })).toBeDisabled();

    expect(await screen.findByRole('alert', {}, { timeout: 8000 })).toHaveTextContent(
      'AcoustID mismatch',
    );
    expect(screen.getByRole('button', { name: 'Retry' })).toBeEnabled();
  }, 10_000);

  it('§35: invalidates stale library rows as soon as autolink reports imported', async () => {
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({
          mode: 'soulseek',
          sources: [{ name: 'soulseek', display_name: 'Soulseek' }],
        }),
      ),
      http.post('/api/search', () =>
        HttpResponse.json({
          results: [
            {
              result_type: 'track',
              username: 'peer',
              filename: 'Artist/Track.flac',
              title: 'Track',
              artist: 'Artist',
              quality: 'flac',
              size: 4096,
            },
          ],
        }),
      ),
      http.post('/api/download', () => HttpResponse.json({ success: true })),
      http.get('/api/library/v2/tracks/42/queue-status', () =>
        HttpResponse.json({ tracks: {}, albums: {} }),
      ),
      http.get('/api/library/v2/tracks/42/history', () =>
        HttpResponse.json({
          success: true,
          history: [
            {
              date: new Date().toISOString(),
              event_type: 'import_file_completed',
              category: 'imported',
              title: 'Imported',
              detail: null,
              source: 'acquisition',
            },
          ],
        }),
      ),
    );

    const queryClient = createTestQueryClient();
    const staleAlbumKey = ['library-v2', 'album', 12, false] as const;
    queryClient.setQueryData(staleAlbumKey, { tracks_present: 1 });
    render(
      <QueryClientProvider client={queryClient}>
        <InteractiveSearchModal
          canWrite
          initialQuery="Artist Track"
          entity={{ trackId: 42, albumId: 12 }}
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    );

    fireEvent.click(await screen.findByRole('button', { name: 'Download' }));
    expect(
      await screen.findByRole('button', { name: 'Imported ✓' }, { timeout: 8000 }),
    ).toBeDisabled();
    expect(queryClient.getQueryState(staleAlbumKey)?.isInvalidated).toBe(true);
  }, 10_000);

  it('retries a failed download task in its batch via /download-candidate', async () => {
    const searches: unknown[] = [];
    const retries: unknown[] = [];
    const onClose = vi.fn();
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({
          mode: 'soulseek',
          sources: [{ name: 'soulseek', display_name: 'Soulseek' }],
        }),
      ),
      http.post('/api/search', async ({ request }) => {
        searches.push(await request.json());
        return HttpResponse.json({
          target: { title: 'Lost Forever', album: 'Utopia', artists: ['Travis Scott'] },
          queries: ['Travis Scott Lost Forever'],
          results: [
            {
              result_type: 'album',
              source: 'usenet',
              username: 'usenet',
              filename: '',
              title: 'Utopia Full Album',
              artist: 'Travis Scott',
              size: 1000,
            },
            {
              result_type: 'track',
              source: 'soulseek',
              username: 'alice',
              filename: 'Travis Scott/Lost Forever.flac',
              title: 'Lost Forever',
              artist: 'Travis Scott',
              album: 'Utopia',
              quality: 'flac',
              bitrate: 1411,
              size: 32_000_000,
            },
          ],
        });
      }),
      http.post('/api/downloads/task/task-42/download-candidate', async ({ request }) => {
        retries.push(await request.json());
        return HttpResponse.json({ success: true });
      }),
    );

    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <InteractiveSearchModal
          canWrite
          initialQuery="Travis Scott Lost Forever"
          downloadTaskId="task-42"
          onClose={onClose}
        />
      </QueryClientProvider>,
    );

    await waitFor(() =>
      expect(searches).toEqual([{ source: 'soulseek', download_task_id: 'task-42' }]),
    );
    expect(await screen.findByRole('button', { name: 'Album result' })).toBeDisabled();

    fireEvent.click(await screen.findByRole('button', { name: 'Download' }));
    await waitFor(() => expect(retries).toHaveLength(1));
    expect(retries[0]).toMatchObject({
      username: 'alice',
      filename: 'Travis Scott/Lost Forever.flac',
      quality_check: true,
      // a pick skips AcoustID, as the old windows' picks did
      skip_acoustid: true,
    });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('grabs a wrong-song wishlist track via /api/wishlist/inspect/download and blocks whole releases', async () => {
    const searches: unknown[] = [];
    const grabs: unknown[] = [];
    const onClose = vi.fn();
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({
          mode: 'soulseek',
          sources: [{ name: 'soulseek', display_name: 'Soulseek' }],
        }),
      ),
      http.post('/api/search', async ({ request }) => {
        searches.push(await request.json());
        return HttpResponse.json({
          results: [
            {
              result_type: 'track',
              source: 'torrent',
              username: 'torrent',
              filename: 'ssc1-tok',
              title: 'Dead or Alive (Torrent)',
              artist: 'Lil Yee',
              quality: 'flac',
              size: 20_000_000,
            },
            {
              result_type: 'track',
              source: 'soulseek',
              username: 'bob',
              filename: 'Lil Yee/Dead or Alive.flac',
              title: 'Dead or Alive',
              artist: 'Lil Yee',
              quality: 'flac',
              size: 25_000_000,
            },
          ],
        });
      }),
      http.post('/api/wishlist/inspect/download', async ({ request }) => {
        grabs.push(await request.json());
        return HttpResponse.json({ success: true });
      }),
    );

    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <InteractiveSearchModal
          canWrite
          initialQuery="Lil Yee Dead or Alive"
          wishlistTrackId="sp-1"
          onClose={onClose}
        />
      </QueryClientProvider>,
    );

    await waitFor(() =>
      expect(searches).toEqual([{ source: 'soulseek', wishlist_track_id: 'sp-1' }]),
    );
    expect(await screen.findByRole('button', { name: 'Whole release' })).toBeDisabled();

    fireEvent.click(await screen.findByRole('button', { name: 'Download' }));
    await waitFor(() => expect(grabs).toHaveLength(1));
    expect(grabs[0]).toMatchObject({
      track_id: 'sp-1',
      candidate: expect.objectContaining({
        username: 'bob',
        filename: 'Lil Yee/Dead or Alive.flac',
      }),
      quality_check: true,
      // a pick skips AcoustID, as the old windows' picks did
      skip_acoustid: true,
    });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  /** #2751: the one song search, opened for a failed or quarantined download:
   *  why it needs a hand, the wanted length against each hit's, the match,
   *  a messageable peer, and a retype that still retries the same task. */
  it('shows a quarantined task its reason, lengths, match and peer, and retypes the search', async () => {
    const searches: Record<string, unknown>[] = [];
    const retries: unknown[] = [];
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({
          mode: 'soulseek',
          sources: [{ name: 'soulseek', display_name: 'Soulseek' }],
        }),
      ),
      http.post('/api/search', async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        searches.push(body);
        return HttpResponse.json({
          target: {
            title: body.name ?? 'Kiss the Girl',
            album: 'The Little Mermaid',
            artists: [body.artist ?? 'Samuel E. Wright'],
            duration_ms: 163_000,
          },
          note: 'Downloaded, but quarantined (integrity check failed: Duration mismatch)',
          queries: ['Samuel E. Wright Kiss the Girl'],
          results: [
            {
              result_type: 'track',
              source: 'soulseek',
              username: 'mermaidfan',
              filename: 'Disney/Kiss the Girl.flac',
              title: 'Kiss the Girl',
              artist: 'Samuel E. Wright',
              quality: 'flac',
              size: 20_000_000,
              duration: 173_100,
              free_upload_slots: 1,
              decision: {
                accepted: true,
                code: 'accepted',
                stage: 'decision',
                detail: '',
                score: 0.99,
              },
            },
          ],
        });
      }),
      http.post('/api/downloads/task/q-7/download-candidate', async ({ request }) => {
        retries.push(await request.json());
        return HttpResponse.json({ success: true });
      }),
    );

    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <InteractiveSearchModal
          canWrite
          initialQuery="Samuel E. Wright Kiss the Girl"
          downloadTaskId="q-7"
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    );

    expect(await screen.findByRole('note')).toHaveTextContent(
      'Downloaded, but quarantined (integrity check failed: Duration mismatch)',
    );
    expect(
      await screen.findByText(/Searching for “Kiss the Girl” by Samuel E\. Wright · 2:43 long/),
    ).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /Length/ })).toBeInTheDocument();
    expect(screen.getByText('2:53')).toHaveAttribute('title', 'Wanted 2:43');
    expect(screen.getByText('Match 99%')).toBeInTheDocument();
    const peer = screen.getByRole('button', { name: 'mermaidfan' });
    expect(peer).toHaveAttribute('data-chat-msg-user', 'mermaidfan');
    expect(searches).toEqual([{ source: 'soulseek', download_task_id: 'q-7' }]);

    fireEvent.click(screen.getByRole('button', { name: 'Edit search' }));
    const title = screen.getByLabelText('Title, or a pasted link');
    expect(title).toHaveValue('Kiss the Girl');
    expect(screen.getByLabelText('Artist to search for')).toHaveValue('Samuel E. Wright');
    fireEvent.change(title, { target: { value: 'Kiss the Girl (Film Version)' } });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    await waitFor(() =>
      expect(searches.at(-1)).toEqual({
        source: 'soulseek',
        download_task_id: 'q-7',
        name: 'Kiss the Girl (Film Version)',
        artist: 'Samuel E. Wright',
      }),
    );

    // a pick still retries this task inside its batch
    fireEvent.click(await screen.findByRole('button', { name: 'Download' }));
    await waitFor(() => expect(retries).toHaveLength(1));
    expect(retries[0]).toMatchObject({ username: 'mermaidfan' });
  });

  it('searches a held request as its requester and picks into their library (#2199)', async () => {
    const searches: unknown[] = [];
    const picks: unknown[] = [];
    const onClose = vi.fn();
    const onPicked = vi.fn();
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({
          mode: 'soulseek',
          sources: [{ name: 'soulseek', display_name: 'Soulseek' }],
        }),
      ),
      http.post('/api/search', () => HttpResponse.json({ error: 'wrong route' }, { status: 500 })),
      http.post('/api/requests/music/pick/search', async ({ request }) => {
        searches.push(await request.json());
        return HttpResponse.json({
          target: { title: 'River', album: 'Blue', artists: ['Joni Mitchell'] },
          results: [
            {
              result_type: 'track',
              source: 'usenet',
              username: 'usenet',
              filename: 'nzb-1',
              title: 'Blue (FLAC)',
              artist: 'Joni Mitchell',
              size: 300_000_000,
            },
            {
              result_type: 'track',
              source: 'soulseek',
              username: 'carol',
              filename: 'Joni Mitchell/Blue/River.flac',
              title: 'River',
              artist: 'Joni Mitchell',
              quality: 'flac',
              size: 30_000_000,
            },
          ],
        });
      }),
      http.post('/api/requests/music/pick/download', async ({ request }) => {
        picks.push(await request.json());
        return HttpResponse.json({ success: true });
      }),
    );

    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <InteractiveSearchModal
          canWrite
          initialQuery="Joni Mitchell River"
          requestPick={{ profileId: 3, trackId: '9' }}
          onPicked={onPicked}
          onClose={onClose}
        />
      </QueryClientProvider>,
    );

    await waitFor(() =>
      expect(searches).toEqual([{ source: 'soulseek', profile_id: 3, track_id: '9' }]),
    );
    expect(await screen.findByRole('button', { name: 'Whole release' })).toBeDisabled();
    fireEvent.click(await screen.findByRole('button', { name: 'Download' }));
    await waitFor(() => expect(picks).toHaveLength(1));
    expect(picks[0]).toMatchObject({
      profile_id: 3,
      track_id: '9',
      candidate: expect.objectContaining({ username: 'carol' }),
    });
    expect(onPicked).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('a wish retyped downloads as typed; a pasted link is searched once, on its own source', async () => {
    const searches: Record<string, unknown>[] = [];
    const grabs: Record<string, unknown>[] = [];
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({
          mode: 'hybrid',
          sources: [
            { name: 'soulseek', display_name: 'Soulseek' },
            { name: 'deezer_dl', display_name: 'Deezer' },
          ],
        }),
      ),
      http.post('/api/search', async ({ request }) => {
        searches.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({
          target: { title: 'Ghost', album: '', artists: ['Various Artists'] },
          results: [
            {
              result_type: 'track',
              source: 'soulseek',
              username: `peer${searches.length}`,
              filename: `x/Ghost ${searches.length}.flac`,
              title: `Ghost ${searches.length}`,
              artist: 'Aphex Twin',
              quality: 'flac',
              size: 10_000_000,
            },
          ],
        });
      }),
      http.post('/api/wishlist/inspect/download', async ({ request }) => {
        grabs.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ success: true });
      }),
    );

    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <InteractiveSearchModal
          canWrite
          initialQuery="Various Artists Ghost"
          wishlistTrackId="w-1"
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(searches).toHaveLength(2));

    fireEvent.click(await screen.findByRole('button', { name: 'Edit search' }));
    fireEvent.change(screen.getByLabelText('Artist to search for'), {
      target: { value: 'Aphex Twin' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    await waitFor(() => expect(searches).toHaveLength(4));
    expect(searches.slice(2).map((s) => s.artist)).toEqual(['Aphex Twin', 'Aphex Twin']);
    fireEvent.click((await screen.findAllByRole('button', { name: 'Download' }))[0]);
    await waitFor(() => expect(grabs).toHaveLength(1));
    // the pick downloads as what was searched for, not what the row said
    expect(grabs[0]).toMatchObject({ track_id: 'w-1', name: 'Ghost', artist: 'Aphex Twin' });

    fireEvent.click(screen.getByRole('button', { name: 'Edit search' }));
    fireEvent.change(screen.getByLabelText('Title, or a pasted link'), {
      target: { value: 'https://www.deezer.com/en/track/3135556' },
    });
    expect(screen.getByLabelText('Artist to search for')).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    await waitFor(() => expect(searches).toHaveLength(5));
    // one request, no source: the server searches the link's own
    expect(searches[4]).toEqual({
      wishlist_track_id: 'w-1',
      name: 'https://www.deezer.com/en/track/3135556',
      artist: 'Aphex Twin',
    });
    await waitFor(() =>
      expect(screen.getAllByRole('button', { name: 'Download' })).toHaveLength(1),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Download' }));
    await waitFor(() => expect(grabs).toHaveLength(2));
    expect(grabs[1]).not.toHaveProperty('name');
    expect(grabs[1]).not.toHaveProperty('artist');
  });

  it.each([
    ['wishlist', { wishlistTrackId: 'w-9' }, '/api/wishlist/inspect/download'],
    ['task', { downloadTaskId: 't-9' }, '/api/downloads/task/t-9/download-candidate'],
    [
      'request',
      { requestPick: { profileId: 3, trackId: '9' } },
      '/api/requests/music/pick/download',
    ],
  ] as const)(
    'a pasted link shows its exact track first, marked, and a %s pick downloads that track',
    async (_kind, context, grabUrl) => {
      const grabs: Record<string, unknown>[] = [];
      const linked = {
        result_type: 'track',
        source: 'deezer',
        username: 'deezer_dl',
        filename: '3135556||Mazzy Star - Fade Into You (Remix)',
        title: 'Fade Into You (Remix)',
        artist: 'Mazzy Star',
        quality: 'mp3',
        bitrate: 128,
        size: 3_000_000,
        linked: true,
        // the link is what was asked for: shown on top even when filtered
        decision: {
          accepted: false,
          code: 'version_conflict',
          stage: 'version',
          detail: 'remix',
          score: 0.6,
        },
      };
      const better = {
        ...linked,
        filename: '1||Mazzy Star - Fade Into You',
        title: 'Fade Into You',
        quality: 'flac',
        bitrate: 1411,
        size: 30_000_000,
        linked: false,
        decision: { accepted: true, code: 'accepted', stage: 'decision', detail: '', score: 0.99 },
      };
      const reply = () => HttpResponse.json({ results: [better, linked] });
      server.use(
        http.get('/api/search/sources', () =>
          HttpResponse.json({
            mode: 'soulseek',
            sources: [{ name: 'soulseek', display_name: 'Soulseek' }],
          }),
        ),
        http.post('/api/search', reply),
        http.post('/api/requests/music/pick/search', reply),
        http.post(grabUrl, async ({ request }) => {
          grabs.push((await request.json()) as Record<string, unknown>);
          return HttpResponse.json({ success: true });
        }),
      );
      window.showConfirmDialog = vi.fn(async () => true);

      render(
        <QueryClientProvider client={createTestQueryClient()}>
          <InteractiveSearchModal
            canWrite
            initialQuery="Mazzy Star"
            onClose={vi.fn()}
            {...context}
          />
        </QueryClientProvider>,
      );

      const badge = await screen.findByText('Linked track');
      const rows = screen.getAllByRole('row').slice(1);
      expect(rows[0]).toContainElement(badge);
      expect(rows[0]).toHaveTextContent('Fade Into You (Remix)');
      expect(rows[1]).toHaveTextContent('Fade Into You');
      fireEvent.click(within(rows[0]).getByRole('button', { name: 'Download' }));
      await waitFor(() => expect(grabs).toHaveLength(1));
      expect(JSON.stringify(grabs[0])).toContain('3135556||Mazzy Star - Fade Into You (Remix)');
      delete window.showConfirmDialog;
    },
  );

  /** review fixes (#2751) */
  function sources() {
    return http.get('/api/search/sources', () =>
      HttpResponse.json({
        mode: 'soulseek',
        sources: [{ name: 'soulseek', display_name: 'Soulseek' }],
      }),
    );
  }

  function soulseekRow(filename: string, decision?: Record<string, unknown>) {
    return {
      result_type: 'track',
      source: 'soulseek',
      username: 'peer',
      filename,
      title: filename,
      artist: 'Mazzy Star',
      quality: 'flac',
      size: 20_000_000,
      ...(decision ? { decision } : {}),
    };
  }

  it("starts Edit search from the row's own names, and an untouched one is no retype", async () => {
    const searches: Record<string, unknown>[] = [];
    const grabs: Record<string, unknown>[] = [];
    server.use(
      sources(),
      http.post('/api/search', async ({ request }) => {
        searches.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({
          // the wishlist mirror's library title differs from the row's own
          target: { title: 'Fade into You (Remastered)', album: 'X', artists: ['Mazzy Star'] },
          edit: { name: 'Fade Into You', artist: 'Mazzy Star, Hope Sandoval' },
          results: [soulseekRow('Mazzy/Fade.flac')],
        });
      }),
      http.post('/api/wishlist/inspect/download', async ({ request }) => {
        grabs.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ success: true });
      }),
    );
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <InteractiveSearchModal canWrite initialQuery="x" wishlistTrackId="w-2" onClose={vi.fn()} />
      </QueryClientProvider>,
    );
    await screen.findByText('Mazzy/Fade.flac');
    fireEvent.click(await screen.findByRole('button', { name: 'Edit search' }));
    expect(screen.getByLabelText('Title, or a pasted link')).toHaveValue('Fade Into You');
    expect(screen.getByLabelText('Artist to search for')).toHaveValue('Mazzy Star, Hope Sandoval');
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    expect(screen.queryByRole('button', { name: 'Search for the original again' })).toBeNull();
    fireEvent.click(await screen.findByRole('button', { name: 'Download' }));
    await waitFor(() => expect(grabs).toHaveLength(1));
    expect(grabs[0]).not.toHaveProperty('name');
    expect(grabs[0]).not.toHaveProperty('artist');
    expect(searches.every((s) => !('name' in s) && !('artist' in s))).toBe(true);
  });

  it.each([
    ['blacklisted', 'You blacklisted this file'],
    ['preview', 'rejects preview clips'],
    ['duration_mismatch', 'this far off the expected length'],
  ])('refuses to override a %s hit the import would refuse anyway', async (code, why) => {
    const grabs: unknown[] = [];
    server.use(
      sources(),
      http.post('/api/search', () =>
        HttpResponse.json({
          results: [
            soulseekRow('Mazzy/blocked.flac', {
              accepted: false,
              code,
              stage: 'policy',
              detail: '',
              score: 0.9,
            }),
          ],
        }),
      ),
      http.post('/api/wishlist/inspect/download', async ({ request }) => {
        grabs.push(await request.json());
        return HttpResponse.json({ success: true });
      }),
    );
    window.showConfirmDialog = vi.fn(async () => true);
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <InteractiveSearchModal canWrite initialQuery="x" wishlistTrackId="w-3" onClose={vi.fn()} />
      </QueryClientProvider>,
    );
    const button = await screen.findByRole('button', { name: "Can't use" });
    expect(button).toBeDisabled();
    expect(button.getAttribute('title')).toContain(why);
    fireEvent.click(button);
    expect(window.showConfirmDialog).not.toHaveBeenCalled();
    expect(grabs).toHaveLength(0);
    delete window.showConfirmDialog;
  });

  it('a library track offers only a pasted link, and keeps AcoustID on', async () => {
    const searches: Record<string, unknown>[] = [];
    const grabs: Record<string, unknown>[] = [];
    server.use(
      sources(),
      http.post('/api/search', async ({ request }) => {
        searches.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ results: [soulseekRow('Mazzy/Fade.flac')] });
      }),
      http.post('/api/download', async ({ request }) => {
        grabs.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ success: true });
      }),
    );
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <InteractiveSearchModal
          canWrite
          initialQuery="x"
          entity={{ trackId: 7 }}
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Paste a link' }));
    expect(screen.queryByLabelText('Artist to search for')).toBeNull();
    const field = screen.getByLabelText('A pasted link');
    fireEvent.change(field, { target: { value: 'Another Song' } });
    expect(screen.getByRole('button', { name: 'Search' })).toBeDisabled();
    fireEvent.change(field, { target: { value: 'https://www.deezer.com/track/3135556' } });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    await waitFor(() =>
      expect(searches.at(-1)).toEqual({
        lib2_track_id: 7,
        name: 'https://www.deezer.com/track/3135556',
        artist: '',
      }),
    );
    expect(screen.getByRole('checkbox', { name: 'AcoustID check' })).toBeChecked();
  });

  it("shows a failed task's own finds at once, while the fresh search runs", async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.use(
      sources(),
      http.get('/api/downloads/task/t-5/candidates', () =>
        HttpResponse.json({
          candidates: [
            {
              username: 'oldpeer',
              filename: 'Mazzy/From the failed run.flac',
              size: 1,
              quality: 'flac',
              source: 'soulseek',
            },
            {
              username: 'badpeer',
              filename: 'Mazzy/Blacklisted.flac',
              size: 1,
              quality: 'flac',
              source: 'soulseek',
              decision: {
                accepted: false,
                code: 'blacklisted',
                stage: 'policy',
                detail: 'you blacklisted this file',
                score: null,
              },
            },
          ],
        }),
      ),
      http.post('/api/search', async () => {
        await gate;
        return HttpResponse.json({ results: [soulseekRow('Mazzy/Fresh.flac')] });
      }),
    );
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <InteractiveSearchModal canWrite initialQuery="x" downloadTaskId="t-5" onClose={vi.fn()} />
      </QueryClientProvider>,
    );
    expect(
      await screen.findByText('Found by the automatic search that failed · 2'),
    ).toBeInTheDocument();
    expect(screen.getByText('From the failed run.flac')).toBeInTheDocument();
    expect(screen.queryByText('Mazzy/Fresh.flac')).toBeNull();
    // a blacklisted find is refused like any hit, not a quiet failed pick
    const blockedRow = screen.getByText('Blacklisted.flac').closest('tr')!;
    expect(within(blockedRow).getByRole('button', { name: "Can't use" })).toBeDisabled();
    release();
    expect(await screen.findByText('Mazzy/Fresh.flac')).toBeInTheDocument();
    expect(screen.getByText('From the failed run.flac')).toBeInTheDocument();
  });

  it('a blank artist is a free search for the title alone', async () => {
    const searches: Record<string, unknown>[] = [];
    server.use(
      sources(),
      http.post('/api/search', async ({ request }) => {
        searches.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({
          edit: { name: 'Kiss the Girl', artist: 'Samuel E. Wright' },
          results: [],
        });
      }),
    );
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <InteractiveSearchModal canWrite initialQuery="x" downloadTaskId="t-6" onClose={vi.fn()} />
      </QueryClientProvider>,
    );
    await screen.findByText('No results from the searched sources.');
    fireEvent.click(await screen.findByRole('button', { name: 'Edit search' }));
    fireEvent.change(screen.getByLabelText('Artist to search for'), { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    await waitFor(() =>
      expect(searches.at(-1)).toEqual({
        source: 'soulseek',
        download_task_id: 't-6',
        name: 'Kiss the Girl',
        artist: '',
      }),
    );
  });
});

describe('isPastedLink', () => {
  it.each([
    ['https://www.deezer.com/en/track/3135556', true],
    ['deezer.com/track/1', true],
    ['https://listen.tidal.com/track/42', true],
    ['open.qobuz.com/track/9', true],
    ['https://on.soundcloud.com/abc', true],
    ['Mr.Blue/Sky', false],
    ['https://example.com/track/1', false],
    ['Fade Into You', false],
    ['deezer.com', false],
  ])('%s -> %s', (text, expected) => {
    expect(isPastedLink(text)).toBe(expected);
  });
});
