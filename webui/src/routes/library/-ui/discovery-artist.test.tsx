import { createMemoryHistory } from '@tanstack/react-router';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { HttpResponse, http, server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

import { resetGoingBackForTests } from '../../artist-detail/-artist-detail.back-label';

/** An artist the catalogue does not hold opens on the same Library v2 artist
 *  page as every other artist (dev had one artist page for everyone), read
 *  from the provider: no My Library, nothing written until you act. */
function renderAt(entry: string) {
  const queryClient = createTestQueryClient();
  const history = createMemoryHistory({ initialEntries: [entry] });
  const router = createAppRouter({ history, queryClient });
  return {
    history,
    router,
    ...render(<AppRouterProvider router={router} queryClient={queryClient} />),
  };
}

const ARTIST_URL = '/artist-detail/spotify/sp-1?name=Boards%20of%20Canada';

describe('an artist the catalogue does not hold', () => {
  let resolveResponse: number | null;
  let materializeCalls: unknown[];
  let monitoredAlbums: unknown[];
  let wishedAlbums: Record<string, { album_id: number; wished: boolean }>;

  beforeEach(() => {
    window.artistDetailLabelStack = [];
    resetGoingBackForTests();
    window.SoulSyncWebShellBridge = createShellBridge();
    window.showToast = vi.fn();
    window.loadSimilarArtists = vi.fn();
    window.cancelSimilarArtistsLoad = vi.fn();
    window.observeLazyBackgrounds = vi.fn();
    window.openDownloadMissingModalForArtistAlbum = vi.fn();
    resolveResponse = null;
    materializeCalls = [];
    monitoredAlbums = [];
    wishedAlbums = {};
    server.use(
      http.get('/api/library/v2/discovery/album-status', () =>
        HttpResponse.json({ success: true, statuses: wishedAlbums }),
      ),
      http.get('/api/library/v2/enabled', () =>
        HttpResponse.json({ success: true, enabled: true, can_write: true }),
      ),
      http.get('/api/library/v2/mirror-status', () =>
        HttpResponse.json({ success: true, pending: 0, failed: 0 }),
      ),
      http.get('/api/library/v2/discovery/artist', () =>
        HttpResponse.json({ success: true, artist_id: resolveResponse, owned: true }),
      ),
      http.post('/api/library/v2/discovery/artist', async ({ request }) => {
        materializeCalls.push(await request.json());
        return HttpResponse.json({ success: true, artist_id: 55 });
      }),
      http.post('/api/library/v2/discovery/album', async ({ request }) => {
        monitoredAlbums.push(await request.json());
        return HttpResponse.json({ success: true, artist_id: 55, album_id: 77 });
      }),
      http.get('/api/artist-detail/:id', ({ params }) => {
        const secondArtist = params.id === 'sp-2';
        return HttpResponse.json({
          success: true,
          artist: {
            id: secondArtist ? 'sp-2' : 'sp-1',
            name: secondArtist ? 'Tycho' : 'Boards of Canada',
            image_url: 'https://cdn.test/a.jpg',
          },
          discography: {
            albums: [
              {
                id: 'a1',
                title: 'Music Has the Right to Children',
                album_type: 'album',
                release_date: '1998-04-20',
                track_count: 1,
              },
            ],
            eps: [],
            singles: [],
            source: 'spotify',
          },
        });
      }),
      http.get('/api/album/:id/tracks', () =>
        HttpResponse.json({
          success: true,
          tracks: [{ id: 't1', name: 'Roygbiv', track_number: 1, duration_ms: 148000 }],
        }),
      ),
      http.get('/api/library/v2/artists/55', () =>
        HttpResponse.json({ success: false, error: 'not seeded' }, { status: 404 }),
      ),
      http.post('/api/watchlist/check', () =>
        HttpResponse.json({ success: true, is_watching: false }),
      ),
      http.get('/api/artist/:id/top-tracks', () =>
        HttpResponse.json({ success: true, tracks: [] }),
      ),
      http.get('/api/artist/0/lastfm-top-tracks', () =>
        HttpResponse.json({ success: true, tracks: [] }),
      ),
      http.get('/api/artist/:name/concerts', () =>
        HttpResponse.json({ success: true, configured: false, events: [] }),
      ),
      http.get('/api/artist/:name/connections', () =>
        HttpResponse.json({
          success: true,
          mbid: 'mb-1',
          members: [],
          member_of: [],
          related: [{ mbid: 'mb-2', name: 'Hell Interface', library_id: null, how: 'same person' }],
        }),
      ),
      http.get('/api/artist/:id/videos', () => HttpResponse.json({ success: true, videos: [] })),
    );
  });

  afterEach(() => {
    window.SoulSyncWebShellBridge = undefined;
    delete document.body.dataset.artistSource;
  });

  it('renders on the library artist page without creating a catalogue row', async () => {
    const { router } = renderAt(ARTIST_URL);

    expect(await screen.findByText('Music Has the Right to Children')).toBeInTheDocument();
    // the one artist page, not the old provider page
    expect(document.querySelector('.artist-detail-page')).toBeNull();
    expect(router.state.location.pathname).toBe('/library');
    expect(router.state.location.search).toMatchObject({ discover: 'spotify:sp-1' });
    expect(screen.getByText('Not in your library')).toBeInTheDocument();
    expect(await screen.findByText('Hell Interface')).toBeInTheDocument();
    // nothing in the library: no My Library view
    expect(screen.queryByRole('button', { name: 'My Library' })).not.toBeInTheDocument();
    // Read-only until the user asks for something (issues §28.6 question 1).
    expect(materializeCalls).toHaveLength(0);
    expect(monitoredAlbums).toHaveLength(0);
  });

  it.each([
    ['rich', true],
    ['compact', false],
  ])(
    'opens in the header arrivals from elsewhere get, the video only with the rich one (%s)',
    async (header, rich) => {
      // the backdrop video looks its clip up on YouTube: a compact header has
      // no backdrop, so it asks nothing
      server.use(
        http.get('/api/library/v2/ui-preferences', () =>
          HttpResponse.json({
            success: true,
            preferences: { artist_page: { header_elsewhere: header } },
          }),
        ),
      );
      renderAt(ARTIST_URL);
      expect(await screen.findByText('Music Has the Right to Children')).toBeInTheDocument();
      await waitFor(() => expect(Boolean(document.querySelector('[data-live]'))).toBe(rich));
      // a compact header of its own, not the hero with its video switched off
      expect(Boolean(document.querySelector('.artist-hero-identity'))).toBe(rich);
      expect(
        screen.getByRole('button', { name: rich ? 'Compact header' : /^Rich header/ }),
      ).toBeInTheDocument();
    },
  );

  it('returns an unowned artist to its exact source without browser history', async () => {
    (window as { artistDetailLabelStack?: unknown[] }).artistDetailLabelStack = [
      { type: 'page', pageId: 'discover', href: '/discover' },
    ];
    const { router, history } = renderAt('/search?q=Boards%20of%20Canada');
    await waitFor(() => expect(router.state.location.pathname).toBe('/search'));
    await act(async () => router.navigate({ href: ARTIST_URL }));

    const back = vi.spyOn(router.history, 'back');
    fireEvent.click(await screen.findByRole('button', { name: '← Back to Search' }));

    expect(back).not.toHaveBeenCalled();
    await waitFor(() => expect(history.location.pathname).toBe('/search'));
    expect(history.location.search).toBe('?q=Boards+of+Canada');
  });

  it('walks artist hops back to the previous artist and then the exact source', async () => {
    (window as { artistDetailLabelStack?: unknown[] }).artistDetailLabelStack = [];
    const { router, history } = renderAt('/search?q=Boards%20of%20Canada');
    await waitFor(() => expect(router.state.location.pathname).toBe('/search'));
    await act(async () => router.navigate({ href: ARTIST_URL }));
    await screen.findByText('Boards of Canada');

    await act(async () => router.navigate({ href: '/artist-detail/spotify/sp-2?name=Tycho' }));
    fireEvent.click(await screen.findByRole('button', { name: '← Back to Boards of Canada' }));

    // an unknown artist is the library's artist page, read from the provider
    await waitFor(() => expect(history.location.pathname).toBe('/library'));
    expect(new URLSearchParams(history.location.search).get('discover')).toBe('spotify:sp-1');
    fireEvent.click(await screen.findByRole('button', { name: '← Back to Search' }));

    await waitFor(() => expect(history.location.pathname).toBe('/search'));
    expect(history.location.search).toBe('?q=Boards+of+Canada');
  });

  it('monitors a release from the bookmark on its card', async () => {
    const { router } = renderAt(ARTIST_URL);
    await screen.findByText('Music Has the Right to Children');

    fireEvent.click(screen.getByRole('button', { name: 'Add to Wishlist' }));

    await waitFor(() => expect(monitoredAlbums).toHaveLength(1));
    expect(monitoredAlbums[0]).toMatchObject({
      source: 'spotify',
      artist_source: 'spotify',
      artist_provider_id: 'sp-1',
      artist_name: 'Boards of Canada',
      album_provider_id: 'a1',
      album_name: 'Music Has the Right to Children',
      album_type: 'album',
      track_count: 1,
    });
    expect(await screen.findByRole('button', { name: 'On your Wishlist' })).toBeDisabled();
    expect(router.state.location.pathname).toBe('/library');
    expect(screen.queryByRole('button', { name: 'My Library' })).not.toBeInTheDocument();
    // The bookmark is not a click on the card.
    expect(window.openDownloadMissingModalForArtistAlbum).not.toHaveBeenCalled();
    expect(materializeCalls).toHaveLength(0);
  });

  it('shows a release already on the Wishlist as wishlisted after a reload', async () => {
    // the tick used to live in component state only, so it was gone on reload
    wishedAlbums = { a1: { album_id: 77, wished: true } };
    renderAt(ARTIST_URL);
    await screen.findByText('Music Has the Right to Children');

    expect(await screen.findByRole('button', { name: 'On your Wishlist' })).toBeDisabled();
    expect(monitoredAlbums).toHaveLength(0);
  });

  it('opens a release in the shared download dialog, with its tracks', async () => {
    renderAt(ARTIST_URL);

    fireEvent.click(await screen.findByText('Music Has the Right to Children'));

    await waitFor(() => expect(window.openDownloadMissingModalForArtistAlbum).toHaveBeenCalled());
    const call = vi.mocked(window.openDownloadMissingModalForArtistAlbum!).mock.calls[0]!;
    expect(call[2]).toEqual([expect.objectContaining({ id: 't1', name: 'Roygbiv' })]);
    expect(call[3]).toMatchObject({ id: 'a1', name: 'Music Has the Right to Children' });
    expect(call[4]).toMatchObject({ name: 'Boards of Canada' });
    // Opening is not monitoring.
    expect(monitoredAlbums).toHaveLength(0);
    expect(materializeCalls).toHaveLength(0);
  });

  it('opens a known artist in the header this profile picked for arrivals from elsewhere', async () => {
    resolveResponse = 42;
    server.use(
      http.get('/api/library/v2/ui-preferences', () =>
        HttpResponse.json({
          success: true,
          preferences: { artist_page: { header: 'rich', header_elsewhere: 'compact' } },
        }),
      ),
    );
    const { router } = renderAt(ARTIST_URL);
    await waitFor(() =>
      expect(router.state.location.search).toMatchObject({ artist: 42, header: 'compact' }),
    );
  });

  it('uses the elsewhere header when arriving from Wishlist without a header in the URL', async () => {
    server.use(
      http.get('/api/library/v2/ui-preferences', () =>
        HttpResponse.json({
          success: true,
          preferences: { artist_page: { header: 'rich', header_elsewhere: 'compact' } },
        }),
      ),
    );
    const { router } = renderAt('/wishlist');
    await waitFor(() => expect(router.state.location.pathname).toBe('/wishlist'));

    await act(async () => {
      await router.navigate({ href: '/library?artist=42&view=discovery&immersive=true' });
    });

    await waitFor(() =>
      expect(router.state.location.search).toMatchObject({ artist: 42, header: 'compact' }),
    );
  });

  it('uses the library header setting when opening an artist from the library index', async () => {
    server.use(
      http.get('/api/library/v2/ui-preferences', () =>
        HttpResponse.json({
          success: true,
          preferences: { artist_page: { header: 'compact', header_elsewhere: 'rich' } },
        }),
      ),
    );
    const { router } = renderAt('/library');
    await waitFor(() => expect(router.state.location.pathname).toBe('/library'));

    await act(async () => {
      await router.navigate({ href: '/library?artist=42&view=discovery&immersive=true' });
    });

    await waitFor(() =>
      expect(router.state.location.search).toMatchObject({ artist: 42, header: 'compact' }),
    );
  });

  it('opens a known artist in native Discovery', async () => {
    resolveResponse = 42;
    const { router } = renderAt(ARTIST_URL);
    await waitFor(() =>
      expect(router.state.location.search).toMatchObject({
        artist: 42,
        view: 'discovery',
        header: 'rich',
        releases: 'all',
        releaseView: 'cards',
      }),
    );
    expect(router.state.location.pathname).toBe('/library');
    expect(materializeCalls).toHaveLength(0);
  });

  it('still answers the old Library v2 discovery links, album ones included', async () => {
    const { router } = renderAt(
      '/library?discover=%22spotify%3Asp-1%22&discoverName=%22Boards%20of%20Canada%22' +
        '&discoverAlbum=%22spotify%3Aa1%22',
    );

    expect(await screen.findByText('Music Has the Right to Children')).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/library');
    // the album link opens that release's download dialog
    await waitFor(() => expect(window.openDownloadMissingModalForArtistAlbum).toHaveBeenCalled());
    const call = vi.mocked(window.openDownloadMissingModalForArtistAlbum!).mock.calls[0]!;
    expect(call[3]).toMatchObject({ id: 'a1' });
  });
});
