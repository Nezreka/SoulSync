import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import {
  ActionButton,
  AlbumOverflowMenu,
  ArtistAliases,
  LibraryV2CanWriteContext,
  MirrorStatusBanner,
} from './library-v2-page';

function renderWithQueryClient(node: React.ReactNode, canWrite = true) {
  const queryClient = createTestQueryClient();
  return render(
    <QueryClientProvider client={queryClient}>
      <LibraryV2CanWriteContext.Provider value={canWrite}>{node}</LibraryV2CanWriteContext.Provider>
    </QueryClientProvider>,
  );
}

describe('library v2 remaining mutation boundaries', () => {
  it('keeps view-only toolbar actions available while write actions fail closed', () => {
    const openManageTracks = vi.fn();
    const openHistory = vi.fn();
    const mutate = vi.fn();

    renderWithQueryClient(
      <>
        <ActionButton
          icon="tracks"
          label="Manage Tracks"
          requiresWrite={false}
          onClick={openManageTracks}
        />
        <ActionButton icon="history" label="History" requiresWrite={false} onClick={openHistory} />
        <ActionButton icon="delete" label="Delete" onClick={mutate} />
      </>,
      false,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Manage Tracks' }));
    fireEvent.click(screen.getByRole('button', { name: 'History' }));

    expect(openManageTracks).toHaveBeenCalledOnce();
    expect(openHistory).toHaveBeenCalledOnce();
    // #2210: a write it may not make is not drawn at all
    expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull();
    expect(mutate).not.toHaveBeenCalled();
  });

  it('keeps album details and history visible but hides album mutations read-only', () => {
    const album = {
      id: 12,
      title: 'Album',
      year: 2026,
      album_type: 'album',
      release_date: '2026-01-01',
      explicit: false,
      label: null,
      style: null,
      mood: null,
      user_overrides: {},
      quality_profile_id: 1,
    } as React.ComponentProps<typeof AlbumOverflowMenu>['album'];

    renderWithQueryClient(<AlbumOverflowMenu album={album} />, false);
    fireEvent.click(screen.getByTitle('More actions'));

    expect(screen.getByRole('button', { name: 'Album details' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'History' })).toBeEnabled();
    for (const name of [
      'Preview Retag',
      'Use File Tags',
      'Analyze ReplayGain',
      'Preview Rename / Organize',
      /Reassign to another artist/,
      /Other versions/,
      'Change Cover',
      /Enrich/,
      'Delete',
    ]) {
      // #2210: not drawn for a profile that can't use them
      expect(screen.queryByRole('button', { name })).toBeNull();
    }
  });

  it('offers reassign only for a release that actually owns files', () => {
    // A discography row owns nothing to move, so the preview can only answer
    // "That album has no files on disk to reassign" — a dead end the menu
    // should not walk the user into.
    const base = {
      id: 12,
      title: 'Album',
      year: 2026,
      album_type: 'album',
      release_date: '2026-01-01',
      explicit: false,
      label: null,
      style: null,
      mood: null,
      user_overrides: {},
      quality_profile_id: 1,
    };
    const reassign = /Reassign to another artist/;

    const { unmount } = renderWithQueryClient(
      <AlbumOverflowMenu
        album={
          { ...base, owns_files: false } as React.ComponentProps<typeof AlbumOverflowMenu>['album']
        }
      />,
    );
    fireEvent.click(screen.getByTitle('More actions'));
    expect(screen.getByRole('button', { name: reassign })).toBeDisabled();
    unmount();

    renderWithQueryClient(
      <AlbumOverflowMenu
        album={
          { ...base, owns_files: true } as React.ComponentProps<typeof AlbumOverflowMenu>['album']
        }
      />,
    );
    fireEvent.click(screen.getByTitle('More actions'));
    expect(screen.getByRole('button', { name: reassign })).toBeEnabled();
  });

  it('starts a radio from an album with files, and not from one without', () => {
    const radio = (window.startSetRadio = vi.fn(async () => true));
    const album = { id: 7, title: 'Hurry Up Tomorrow' } as React.ComponentProps<
      typeof AlbumOverflowMenu
    >['album'];
    const { unmount } = renderWithQueryClient(
      <AlbumOverflowMenu album={{ ...album, owns_files: false }} />,
    );
    fireEvent.click(screen.getByTitle('More actions'));
    expect(screen.queryByRole('button', { name: 'Start radio' })).toBeNull();
    unmount();
    renderWithQueryClient(<AlbumOverflowMenu album={{ ...album, owns_files: true }} />, false);
    fireEvent.click(screen.getByTitle('More actions'));
    fireEvent.click(screen.getByRole('button', { name: 'Start radio' }));
    expect(radio).toHaveBeenCalledWith('album', 7, 'Hurry Up Tomorrow');
    delete window.startSetRadio;
  });

  it('does not unlink or open alias linking for read-only profiles', async () => {
    let writes = 0;
    server.use(
      http.get('/api/library/v2/artists/7/aliases', () =>
        HttpResponse.json({
          success: true,
          canonical_artist_id: 7,
          aliases: [
            { id: 7, name: 'Canonical' },
            { id: 8, name: 'Provider Alias' },
          ],
        }),
      ),
      http.delete('/api/library/v2/artists/8/link-alias', () => {
        writes += 1;
        return HttpResponse.json({ success: true });
      }),
    );

    renderWithQueryClient(<ArtistAliases artistId={7} artistName="Canonical" />, false);

    // #2210: the aliases read as names; unlinking and linking aren't drawn
    expect(await screen.findByText('Provider Alias')).toBeInTheDocument();
    expect(screen.queryByTitle(/Unlink Provider Alias/)).toBeNull();
    expect(screen.queryByRole('button', { name: '+ Link alias' })).toBeNull();
    expect(writes).toBe(0);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('links the picked artist as an alias of this one', async () => {
    const linked: { id: string; body: unknown }[] = [];
    server.use(
      http.get('/api/library/v2/artists/7/aliases', () =>
        HttpResponse.json({ success: true, canonical_artist_id: 7, aliases: [] }),
      ),
      http.get('/api/library/v2/artists', () =>
        HttpResponse.json({ success: true, artists: [{ id: 9, name: 'Other Spelling' }] }),
      ),
      http.post('/api/library/v2/artists/:id/link-alias', async ({ params, request }) => {
        linked.push({ id: String(params.id), body: await request.json() });
        return HttpResponse.json({ success: true });
      }),
    );

    renderWithQueryClient(<ArtistAliases artistId={7} artistName="Canonical" />);
    fireEvent.click(screen.getByRole('button', { name: '+ Link alias' }));
    fireEvent.change(screen.getByPlaceholderText(/other artist row/), {
      target: { value: 'Other' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Link' }));

    await waitFor(() => expect(linked).toEqual([{ id: '9', body: { alias_of: 7 } }]));
  });

  it('moves the music of a linked artist and goes on to its files', async () => {
    const linked: { id: string; body: unknown }[] = [];
    const onPreviewRetag = vi.fn();
    server.use(
      http.get('/api/library/v2/artists/7/aliases', () =>
        HttpResponse.json({
          success: true,
          canonical_artist_id: 7,
          aliases: [
            { id: 7, name: 'Canonical' },
            { id: 8, name: 'Shown Together', music_moved: false },
            { id: 9, name: 'Moved Before', music_moved: true },
          ],
        }),
      ),
      http.get('/api/library/v2/artists', () =>
        HttpResponse.json({ success: true, artists: [{ id: 10, name: 'Other Spelling' }] }),
      ),
      http.post('/api/library/v2/artists/:id/link-alias', async ({ params, request }) => {
        linked.push({ id: String(params.id), body: await request.json() });
        return HttpResponse.json({ success: true, moved_albums: 2 });
      }),
    );

    renderWithQueryClient(
      <ArtistAliases artistId={7} artistName="Canonical" onPreviewRetag={onPreviewRetag} />,
    );

    // an alias that is only shown here offers the move, a moved one doesn't
    fireEvent.click(await screen.findByTitle('Move the music of Shown Together to Canonical'));
    expect(screen.queryByTitle('Move the music of Moved Before to Canonical')).toBeNull();
    expect(linked).toEqual([]);
    const ask = screen.getByRole('dialog', { name: /Move the music of Shown Together/ });
    fireEvent.click(within(ask).getByRole('button', { name: 'Move music' }));
    expect(await screen.findByText(/2 albums moved here/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Done' }));

    // a new link: the choice comes first
    fireEvent.click(screen.getByRole('button', { name: '+ Link alias' }));
    fireEvent.click(screen.getByRole('radio', { name: /Move the music here/ }));
    fireEvent.change(screen.getByPlaceholderText(/other artist row/), {
      target: { value: 'Other' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Link and move' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Preview tags' }));
    expect(onPreviewRetag).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(linked).toEqual([
      { id: '8', body: { alias_of: 7, move_music: true } },
      { id: '10', body: { alias_of: 7, move_music: true } },
    ]);
  });

  it('surfaces an alias-unlink 4xx and retries the same alias', async () => {
    let attempts = 0;
    server.use(
      http.get('/api/library/v2/artists/7/aliases', () =>
        HttpResponse.json({
          success: true,
          canonical_artist_id: 7,
          aliases: [
            { id: 7, name: 'Canonical' },
            { id: 8, name: 'Provider Alias' },
          ],
        }),
      ),
      http.delete('/api/library/v2/artists/8/link-alias', () => {
        attempts += 1;
        return HttpResponse.json(
          attempts === 1
            ? { success: false, error: 'Alias relation is locked' }
            : { success: true },
          { status: attempts === 1 ? 409 : 200 },
        );
      }),
    );

    renderWithQueryClient(<ArtistAliases artistId={7} artistName="Canonical" />);

    fireEvent.click(await screen.findByTitle(/Unlink Provider Alias/));
    expect(await screen.findByRole('alert')).toHaveTextContent('Alias relation is locked');

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    expect(attempts).toBe(2);
  });

  it('surfaces a failed album ReplayGain job and offers retry', async () => {
    let starts = 0;
    server.use(
      http.post('/api/library/v2/albums/12/replaygain', () => {
        starts += 1;
        return HttpResponse.json({ success: true, job_id: `rg-${starts}` });
      }),
      http.get('/api/library/v2/jobs/status', ({ request }) => {
        const jobId = new URL(request.url).searchParams.get('job_id');
        return HttpResponse.json({
          running: false,
          error: jobId === 'rg-1' ? 'ReplayGain scanner crashed' : null,
        });
      }),
    );
    const album = {
      id: 12,
      title: 'Album',
      year: 2026,
      album_type: 'album',
      release_date: '2026-01-01',
      explicit: false,
      label: null,
      style: null,
      mood: null,
      user_overrides: {},
      quality_profile_id: 1,
    } as React.ComponentProps<typeof AlbumOverflowMenu>['album'];

    renderWithQueryClient(<AlbumOverflowMenu album={album} />);
    fireEvent.click(screen.getByTitle('More actions'));
    fireEvent.click(screen.getByRole('button', { name: 'Analyze ReplayGain' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('ReplayGain scanner crashed');
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    expect(starts).toBe(2);
  });

  it('shows a failed mirror retry and lets the user retry again', async () => {
    let attempts = 0;
    server.use(
      http.get('/api/library/v2/mirror-status', () =>
        HttpResponse.json({
          success: true,
          pending: 0,
          failed: attempts >= 2 ? 0 : 1,
        }),
      ),
      http.post('/api/library/v2/mirror-retry', () => {
        attempts += 1;
        return HttpResponse.json(
          attempts === 1 ? { success: false, error: 'Mirror database is busy' } : { success: true },
        );
      }),
    );

    renderWithQueryClient(<MirrorStatusBanner />);

    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Mirror database is busy');
    fireEvent.click(screen.getByRole('button', { name: 'Retry again' }));

    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    expect(attempts).toBe(2);
  });
});
