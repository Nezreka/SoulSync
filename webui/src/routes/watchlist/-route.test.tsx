import { createMemoryHistory } from '@tanstack/react-router';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

function createResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function artistRow(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    artist_name: 'Aphex Twin',
    date_added: '2026-01-01T00:00:00Z',
    last_scan_timestamp: '2026-01-02T00:00:00Z',
    created_at: null,
    updated_at: null,
    image_url: null,
    spotify_artist_id: 'sp-aphex',
    itunes_artist_id: null,
    deezer_artist_id: null,
    discogs_artist_id: null,
    musicbrainz_artist_id: null,
    amazon_artist_id: null,
    include_albums: true,
    include_eps: false,
    include_singles: true,
    include_live: false,
    include_live_tracks: false,
    include_remixes: false,
    include_acoustic: false,
    include_compilations: false,
    ...overrides,
  };
}

interface StubOptions {
  count?: number;
  nextRunInSeconds?: number;
  artists?: Record<string, unknown>[];
  globalOverride?: boolean;
  labels?: Record<string, unknown>[];
  podcasts?: Record<string, unknown>[];
  scanCompletedAt?: string | null;
  /** false = an artist matched on no provider at all, which the server allows. */
  configProviderIds?: boolean;
  /** The global auto-download default the server reports. */
  globalAutoDownload?: boolean;
  /** The artist's stored three-state auto-download preference. */
  autoDownloadPref?: number | null;
  /** Collects what was POSTed, for tests that care about the payload and not
   *  just that a request happened. */
  bodies?: { url: string; body: Record<string, unknown> }[];
  /** #1822: the artist follows the watchlist defaults. */
  followDefaults?: boolean;
  /** #1822: artists with their own rules, as the defaults form reports. */
  customCount?: number;
  /** what you own of the panel's artist and how much you play them. */
  library?: Record<string, unknown> | null;
  listening?: Record<string, unknown> | null;
  /** what scans added to the wishlist, by release */
  found?: Record<string, unknown>[];
  /** #2175: the library-wide release statuses, absent on an older server */
  libraryStatuses?: string[];
  /** #2175: the artist's own release statuses, null = the library's */
  artistStatuses?: string[] | null;
}

function stubFetch(options: StubOptions = {}) {
  const {
    artists = [artistRow()],
    count = artists.length,
    nextRunInSeconds = 3600,
    globalOverride = false,
    labels = [],
    podcasts = [],
    scanCompletedAt = null,
    configProviderIds = true,
    globalAutoDownload = true,
    autoDownloadPref = null,
    bodies,
    followDefaults = false,
    customCount = 0,
    library = null,
    listening = null,
    found = [],
    libraryStatuses,
    artistStatuses = null,
  } = options;

  const calls: string[] = [];

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = input instanceof Request ? input.url : String(input);
      calls.push(url);
      if (bodies) {
        // ky hands fetch a Request, so the payload is on the Request and NOT in
        // init.body — reading only init.body silently records nothing.
        const raw =
          input instanceof Request
            ? await input.clone().text()
            : typeof init?.body === 'string'
              ? init.body
              : '';
        if (raw) bodies.push({ url, body: JSON.parse(raw) as Record<string, unknown> });
      }

      if (url.includes('/api/watchlist/found')) {
        return createResponse({ success: true, releases: found });
      }
      if (url.includes('/api/watchlist/count')) {
        return createResponse({ success: true, count, next_run_in_seconds: nextRunInSeconds });
      }
      if (url.includes('/api/watchlist/artists')) {
        return createResponse({ success: true, artists });
      }
      if (url.includes('/api/watchlist/scan/status')) {
        return createResponse({
          success: true,
          status: 'idle',
          completed_at: scanCompletedAt,
          summary: scanCompletedAt
            ? { total_artists: 4, new_tracks_found: 3, tracks_added_to_wishlist: 2 }
            : {},
        });
      }
      if (url.includes('/api/watchlist/global-config')) {
        return createResponse({
          success: true,
          config: {
            global_override_enabled: globalOverride,
            include_albums: true,
            include_eps: true,
            include_singles: true,
            include_live: false,
            include_live_tracks: false,
            include_remixes: false,
            include_acoustic: false,
            include_compilations: false,
            include_instrumentals: false,
            exclude_terms: '',
            global_auto_download: globalAutoDownload,
            custom_artist_count: customCount,
            ...(libraryStatuses ? { release_statuses: libraryStatuses } : {}),
          },
        });
      }
      if (url.includes('/api/labels/watchlist')) {
        return createResponse({ labels });
      }
      if (url.includes('/api/podcasts/watchlist/settings')) {
        return createResponse({ success: true });
      }
      if (url.includes('/api/podcasts/watchlist/remove')) {
        return createResponse({ success: true, is_watching: false });
      }
      if (url.includes('/api/podcasts/watchlist')) {
        return createResponse({ success: true, count: podcasts.length, podcasts });
      }
      if (url.includes('/api/watchlist/reset-to-defaults')) {
        return createResponse({ success: true, reset: customCount });
      }
      // the panel plays a Library v2 album through the library page's queue rows
      if (url.includes('/api/library/v2/albums/9')) {
        return createResponse({
          success: true,
          album: {
            id: 9,
            title: 'Syro',
            image_url: null,
            tracks: [{ id: 1, title: 'Minipops 67', file: { path: '/m/syro/01.flac' } }],
          },
        });
      }
      if (url.includes('/link-provider')) {
        return createResponse({ success: true });
      }
      if (url.includes('/config')) {
        return createResponse({
          success: true,
          config: {
            include_albums: true,
            include_eps: false,
            include_singles: true,
            include_live: false,
            include_live_tracks: false,
            include_remixes: false,
            include_acoustic: false,
            include_compilations: false,
            include_instrumentals: false,
            lookback_days: 90,
            preferred_metadata_source: null,
            auto_download: true,
            auto_download_pref: autoDownloadPref,
            global_auto_download: globalAutoDownload,
            quality_profile_id: null,
            follow_defaults: followDefaults,
            release_statuses: artistStatuses,
            ...(libraryStatuses ? { library_release_statuses: libraryStatuses } : {}),
            defaults: {
              include_albums: true,
              include_eps: true,
              include_singles: true,
              include_live: false,
              include_live_tracks: false,
              include_remixes: false,
              include_acoustic: false,
              include_compilations: false,
              include_instrumentals: false,
              include_other_artists: false,
            },
          },
          artist: {
            id: 'sp-aphex',
            name: 'Aphex Twin',
            image_url: null,
            followers: 1234567,
            popularity: 71,
            genres: ['idm', 'ambient', 'braindance', 'electronic'],
          },
          spotify_artist_id: configProviderIds ? 'sp-aphex' : null,
          itunes_artist_id: null,
          deezer_artist_id: configProviderIds ? 'dz-aphex' : null,
          discogs_artist_id: null,
          amazon_artist_id: null,
          musicbrainz_artist_id: null,
          watchlist_name: 'Aphex Twin',
          library,
          listening,
          global_metadata_source: 'deezer',
          quality_profiles: [
            { id: 1, name: 'Lossless', is_default: true },
            { id: 2, name: 'MP3 320' },
          ],
        });
      }
      if (url.includes('/api/watchlist/update-similar-artists')) {
        return createResponse({ success: true });
      }
      if (url.includes('/api/watchlist/similar-artists-status')) {
        return createResponse({ success: true, status: 'running', artists_processed: 2 });
      }
      if (url.includes('/api/library/search-service')) {
        return createResponse({
          success: true,
          results: [{ id: 'dz-999', name: 'Aphex Twin', extra: '2.1M fans', image: null }],
        });
      }

      throw new Error(`unexpected fetch: ${url}`);
    }),
  );

  return calls;
}

function renderWatchlistRoute(initialEntries = ['/watchlist']) {
  const queryClient = createTestQueryClient();
  const history = createMemoryHistory({ initialEntries });
  const router = createAppRouter({ history, queryClient });

  return {
    history,
    router,
    ...render(<AppRouterProvider router={router} queryClient={queryClient} />),
  };
}

/** the toast as downloads.js has it: on screen, then closed by hand here */
function stubToast() {
  const toasts: {
    message: string;
    opts?: { onClose?: () => void; action?: { run?: () => void } };
  }[] = [];
  window.showToast = vi.fn((message: string, _type?: string, _help?: unknown, opts?: never) => {
    toasts.push({ message, opts });
    return true;
  }) as never;
  const last = () => toasts[toasts.length - 1];
  return {
    last,
    close: () => act(async () => last().opts?.onClose?.()),
    undo: () =>
      act(async () => {
        last().opts?.action?.run?.();
        last().opts?.onClose?.();
      }),
  };
}

describe('watchlist route', () => {
  beforeEach(() => {
    window.SoulSyncWebShellBridge = createShellBridge();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    delete window.SoulSyncWebShellBridge;
    delete window.openDownloadOriginsModal;
    delete window.openWatchlistHistoryModal;
    delete window.openBlocklistModal;
  });

  it('renders the artist grid with counts, pills and source badges', async () => {
    stubFetch();
    renderWatchlistRoute();

    await waitFor(() => {
      expect(screen.getByText('Aphex Twin')).toBeInTheDocument();
    });

    expect(screen.getByText('1 artist')).toBeInTheDocument();
    expect(screen.getByText('in 1h 00m')).toBeInTheDocument();
    // the card stays quiet: rules and sources ride in its tooltip
    const card = document.querySelector('[data-artist-id="sp-aphex"]') as HTMLElement;
    expect(card.title).toContain('Albums, Singles');
    expect(card.title).toContain('Matched on Spotify');
    // Not enabled on this artist, so it must not be listed at all.
    expect(card.title).not.toContain('EPs');
  });

  it('shows the empty state instead of the grid when nothing is watched', async () => {
    stubFetch({ artists: [], count: 0 });
    renderWatchlistRoute();

    await waitFor(() => {
      expect(screen.getByText('Your watchlist is empty')).toBeInTheDocument();
    });

    expect(screen.getByRole('button', { name: 'Open Search' })).toBeInTheDocument();
  });

  it('marks an artist with its own rules, not one on the defaults (#1822)', async () => {
    stubFetch({
      artists: [
        artistRow({ follow_defaults: false }),
        artistRow({
          id: 2,
          artist_name: 'Boards',
          spotify_artist_id: 'sp-boc',
          follow_defaults: true,
        }),
      ],
    });
    renderWatchlistRoute();

    await waitFor(() => expect(screen.getByText('Boards')).toBeInTheDocument());
    expect(document.querySelectorAll('.wl-custom')).toHaveLength(1);
    expect(screen.queryByText(/Global override is active/)).not.toBeInTheDocument();
  });

  it('shows the last-scan strip only once a scan has completed', async () => {
    stubFetch({ scanCompletedAt: null });
    const { unmount } = renderWatchlistRoute();

    await waitFor(() => {
      expect(screen.getByText('Aphex Twin')).toBeInTheDocument();
    });
    expect(screen.getByText('No scans yet')).toBeInTheDocument();

    unmount();
    vi.unstubAllGlobals();

    stubFetch({ scanCompletedAt: '2026-07-25T00:00:00Z' });
    renderWatchlistRoute();

    await waitFor(() => {
      expect(screen.getByText('2 new tracks added')).toBeInTheDocument();
    });
    expect(
      screen.getByText(/checked 4 of 4 artists, found 3 new tracks and added 2 to the wishlist/),
    ).toBeInTheDocument();
  });

  it('applies the sort and filter carried in the URL', async () => {
    stubFetch({
      artists: [
        artistRow({ id: 1, artist_name: 'Aphex Twin', spotify_artist_id: 'sp-1' }),
        artistRow({ id: 2, artist_name: 'Boards of Canada', spotify_artist_id: 'sp-2' }),
        artistRow({ id: 3, artist_name: 'Clark', spotify_artist_id: 'sp-3' }),
      ],
    });
    renderWatchlistRoute(['/watchlist?sort=name-desc']);

    await waitFor(() => {
      expect(screen.getByText('Aphex Twin')).toBeInTheDocument();
    });

    const names = screen
      .getAllByText(/Aphex Twin|Boards of Canada|Clark/)
      .map((node) => node.textContent);
    expect(names).toEqual(['Clark', 'Boards of Canada', 'Aphex Twin']);
  });

  it('narrows the grid to the filter carried in the URL', async () => {
    stubFetch({
      artists: [
        artistRow({ id: 1, artist_name: 'Aphex Twin', spotify_artist_id: 'sp-1' }),
        artistRow({ id: 2, artist_name: 'Boards of Canada', spotify_artist_id: 'sp-2' }),
        artistRow({ id: 3, artist_name: 'Clark', spotify_artist_id: 'sp-3' }),
      ],
    });
    renderWatchlistRoute(['/watchlist?q=canada']);

    await waitFor(() => {
      expect(screen.getByText('Boards of Canada')).toBeInTheDocument();
    });

    expect(screen.queryByText('Aphex Twin')).not.toBeInTheDocument();
    expect(screen.queryByText('Clark')).not.toBeInTheDocument();
    // The input reflects the URL rather than starting blank, so a shared link
    // does not lie about what is being filtered.
    expect(screen.getByPlaceholderText('Find an artist')).toHaveValue('canada');
  });

  it('does not fetch labels until the Labels tab is opened', async () => {
    const calls = stubFetch();
    renderWatchlistRoute(['/watchlist']);

    await waitFor(() => {
      expect(screen.getByText('Aphex Twin')).toBeInTheDocument();
    });

    // The labels blueprint is a separate round trip; the artists tab must not
    // pay for it.
    expect(calls.some((url) => url.includes('/api/labels/watchlist'))).toBe(false);
  });

  it('loads labels when the route opens straight onto the Labels tab', async () => {
    const calls = stubFetch({
      labels: [
        {
          id: 5,
          musicbrainz_label_id: 'mb-warp',
          discogs_label_id: null,
          label_name: 'Warp Records',
          source: 'musicbrainz',
          backlog: false,
          date_added: '2026-01-01T00:00:00Z',
          last_scan_timestamp: null,
        },
      ],
    });
    renderWatchlistRoute(['/watchlist?tab=labels']);

    await waitFor(() => {
      expect(calls.some((url) => url.includes('/api/labels/watchlist'))).toBe(true);
    });

    // The artist grid belongs to the other tab and must not be on screen.
    expect(screen.queryByText('Aphex Twin')).not.toBeInTheDocument();
  });

  it('selects an artist and removes it, hitting remove-batch with its id', async () => {
    const calls = stubFetch({
      artists: [
        artistRow({ id: 1, artist_name: 'Aphex Twin', spotify_artist_id: 'sp-1' }),
        artistRow({ id: 2, artist_name: 'Boards of Canada', spotify_artist_id: 'sp-2' }),
      ],
    });
    window.showConfirmDialog = vi.fn(async () => true);
    renderWatchlistRoute();

    await waitFor(() => expect(screen.getByText('Aphex Twin')).toBeInTheDocument());

    // Remove Selected is hidden until something is ticked.
    expect(screen.queryByRole('button', { name: 'Remove Selected' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByLabelText('Select Aphex Twin'));
    expect(screen.getByText('1 selected')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Remove Selected' }));

    await waitFor(() => {
      expect(calls.some((url) => url.includes('/api/watchlist/remove-batch'))).toBe(true);
    });
    expect(window.showConfirmDialog).toHaveBeenCalled();
  });

  it('does not remove anything when the confirm is declined', async () => {
    const calls = stubFetch();
    window.showConfirmDialog = vi.fn(async () => false);
    renderWatchlistRoute();

    await waitFor(() => expect(screen.getByText('Aphex Twin')).toBeInTheDocument());
    fireEvent.click(screen.getByLabelText('Select Aphex Twin'));
    fireEvent.click(screen.getByRole('button', { name: 'Remove Selected' }));

    await waitFor(() => expect(window.showConfirmDialog).toHaveBeenCalled());
    expect(calls.some((url) => url.includes('remove-batch'))).toBe(false);
  });

  it('Select All takes only the visible artists when a filter is applied', async () => {
    stubFetch({
      artists: [
        artistRow({ id: 1, artist_name: 'Aphex Twin', spotify_artist_id: 'sp-1' }),
        artistRow({ id: 2, artist_name: 'Boards of Canada', spotify_artist_id: 'sp-2' }),
        artistRow({ id: 3, artist_name: 'Clark', spotify_artist_id: 'sp-3' }),
      ],
    });
    renderWatchlistRoute(['/watchlist?q=canada']);

    await waitFor(() => expect(screen.getByText('Boards of Canada')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: 'Select artists' }));
    fireEvent.click(screen.getByLabelText('Select all visible artists'));

    // One visible, so one selected — not all three. This is what stops a
    // filtered Select All from wiping the whole watchlist.
    expect(screen.getByText('1 selected')).toBeInTheDocument();
  });

  it('ticking the checkbox does not also open the artist detail view', async () => {
    stubFetch();
    const { router } = renderWatchlistRoute();

    await waitFor(() => expect(screen.getByText('Aphex Twin')).toBeInTheDocument());
    fireEvent.click(screen.getByLabelText('Select Aphex Twin'));

    expect(screen.getByText('1 selected')).toBeInTheDocument();
    // detailId in the router state is what opens the detail view; the checkbox
    // has to stop the card's own click from firing. Asserted on router state
    // rather than window.location, which memory history never touches.
    expect(router.state.location.search).not.toMatchObject({ detailId: 'sp-aphex' });
  });

  it('the overflow menu opens artist config, the artist name opens artist detail', async () => {
    stubFetch();
    const { router } = renderWatchlistRoute();

    await waitFor(() => expect(screen.getByText('Aphex Twin')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: 'More actions for Aphex Twin' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Edit rules' }));
    await waitFor(() => {
      expect(router.state.location.search).toMatchObject({ configId: 'sp-aphex' });
    });
    // The menu must not also trip the artist detail click.
    expect(router.state.location.search).not.toMatchObject({ detailId: 'sp-aphex' });

    // the panel names the artist too, so click the one in the roster
    const roster = document.querySelector('.wl-roster') as HTMLElement;
    fireEvent.click(within(roster).getByText('Aphex Twin'));
    await waitFor(() => {
      expect(router.state.location.search).toMatchObject({ detailId: 'sp-aphex' });
    });
  });

  it('renders followed labels and switches the count chip to labels', async () => {
    stubFetch({
      labels: [
        {
          id: 5,
          musicbrainz_label_id: 'mb-warp',
          discogs_label_id: null,
          label_name: 'Warp Records',
          source: 'musicbrainz',
          backlog: true,
          date_added: '2026-01-01T00:00:00Z',
          last_scan_timestamp: null,
        },
      ],
    });
    renderWatchlistRoute(['/watchlist?tab=labels']);

    await waitFor(() => expect(screen.getByText('Warp Records')).toBeInTheDocument());

    expect(screen.getByText('1 label')).toBeInTheDocument();
    expect(screen.getByText('Full backlog')).toBeInTheDocument();
    expect(screen.getByText('Not scanned yet')).toBeInTheDocument();
  });

  it('renders a scanned label without doubling the word "Scanned"', async () => {
    // Regression guard: the card prefixed "Scanned " onto a helper that already
    // returns "Scanned 3d ago", so it read "Scanned Scanned 3d ago".
    stubFetch({
      labels: [
        {
          id: 6,
          musicbrainz_label_id: 'mb-ninja',
          discogs_label_id: null,
          label_name: 'Ninja Tune',
          source: 'musicbrainz',
          backlog: false,
          date_added: null,
          last_scan_timestamp: '2020-01-01T00:00:00Z',
        },
      ],
    });
    renderWatchlistRoute(['/watchlist?tab=labels']);

    await waitFor(() => expect(screen.getByText('Ninja Tune')).toBeInTheDocument());
    expect(screen.queryByText(/Scanned Scanned/)).not.toBeInTheDocument();
    expect(screen.getByText(/^Scanned \d+mo ago$/)).toBeInTheDocument();
  });

  it('toggles label backlog without opening the label', async () => {
    const calls = stubFetch({
      labels: [
        {
          id: 5,
          musicbrainz_label_id: 'mb-warp',
          discogs_label_id: null,
          label_name: 'Warp Records',
          source: 'musicbrainz',
          backlog: false,
          date_added: null,
          last_scan_timestamp: null,
        },
      ],
    });
    renderWatchlistRoute(['/watchlist?tab=labels']);

    await waitFor(() => expect(screen.getByText('Warp Records')).toBeInTheDocument());

    fireEvent.click(screen.getByTitle('Monitoring new releases only — click for full backlog'));

    await waitFor(() => {
      expect(calls.some((url) => url.includes('/api/labels/watchlist/backlog'))).toBe(true);
    });
    // The action buttons sit inside the card; they must not navigate.
    expect(window.SoulSyncWebShellBridge?.navigateToLabelDetail).not.toHaveBeenCalled();
  });

  it('opens the label when the card body is clicked', async () => {
    stubFetch({
      labels: [
        {
          id: 5,
          musicbrainz_label_id: 'mb-warp',
          discogs_label_id: null,
          label_name: 'Warp Records',
          source: 'musicbrainz',
          backlog: false,
          date_added: null,
          last_scan_timestamp: null,
        },
      ],
    });
    renderWatchlistRoute(['/watchlist?tab=labels']);

    await waitFor(() => expect(screen.getByText('Warp Records')).toBeInTheDocument());
    fireEvent.click(screen.getByText('Warp Records'));

    expect(window.SoulSyncWebShellBridge?.navigateToLabelDetail).toHaveBeenCalledWith(
      'mb-warp',
      'Warp Records',
    );
  });

  it('shows the labels empty state when nothing is followed', async () => {
    stubFetch({ labels: [] });
    renderWatchlistRoute(['/watchlist?tab=labels']);

    await waitFor(() => {
      expect(screen.getByText('No labels followed yet')).toBeInTheDocument();
    });
    expect(screen.getByText('0 labels')).toBeInTheDocument();
  });

  it('switches to podcasts tab and renders watchlisted podcasts', async () => {
    stubFetch({
      podcasts: [
        {
          id: 10,
          feed_url: 'https://example.com/feed.xml',
          itunes_id: 998877,
          title: 'Syntax - Tasty Web Development',
          author: 'Wes Bos & Scott Tolinski',
          artwork_url: 'https://example.com/syntax.jpg',
          auto_download: false,
          retention_days: 14,
          episode_count: 700,
          date_added: '2026-01-01T00:00:00Z',
          last_scan_timestamp: null,
        },
      ],
    });
    renderWatchlistRoute(['/watchlist?tab=podcasts']);

    await waitFor(() => {
      expect(screen.getByText('Syntax - Tasty Web Development')).toBeInTheDocument();
    });
    expect(screen.getByText('Wes Bos & Scott Tolinski')).toBeInTheDocument();
    expect(screen.getByText('1 podcast')).toBeInTheDocument();
    expect(screen.getByText('👁️ Monitored')).toBeInTheDocument();
    expect(screen.getByText('⏳ 14d')).toBeInTheDocument();
    expect(screen.getByText('700 eps')).toBeInTheDocument();
  });

  it('#3051: music off for the server leaves the podcasts and authors', async () => {
    window.SOULSYNC_SIDES_OFF = ['music'];
    try {
      stubFetch({ podcasts: [] });
      renderWatchlistRoute(['/watchlist']);
      await waitFor(() => {
        expect(screen.getByText('No podcasts in watchlist')).toBeInTheDocument();
      });
      const tabs = screen.getAllByRole('tab').map((tab) => tab.textContent);
      expect(tabs.map((text) => text?.replace(/\d+$/, ''))).toEqual(['Podcasts', 'Audiobooks']);
      expect(screen.queryByRole('button', { name: /Scan now|Add artist/ })).toBeNull();
    } finally {
      delete window.SOULSYNC_SIDES_OFF;
    }
  });

  it('#3051: a music page says music is off, and its menu entry stays lit', async () => {
    window.SOULSYNC_SIDES_OFF = ['music'];
    try {
      stubFetch();
      renderWatchlistRoute(['/stats']);
      await waitFor(() => {
        expect(screen.getByText('Music is turned off on this server')).toBeInTheDocument();
      });
      expect(window.SoulSyncWebShellBridge!.showReactHost).toHaveBeenCalledWith('stats');
      expect(window.SoulSyncWebShellBridge!.setActivePageChrome).toHaveBeenCalledWith('stats');
    } finally {
      delete window.SOULSYNC_SIDES_OFF;
    }
  });

  it('shows the podcasts empty state when nothing is followed', async () => {
    stubFetch({ podcasts: [] });
    renderWatchlistRoute(['/watchlist?tab=podcasts']);

    await waitFor(() => {
      expect(screen.getByText('No podcasts in watchlist')).toBeInTheDocument();
    });
    expect(screen.getByText('0 podcasts')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Explore Podcasts' })).toBeInTheDocument();
  });

  it('opens podcast settings modal and saves updated retention duration and auto-download', async () => {
    const calls = stubFetch({
      podcasts: [
        {
          id: 10,
          feed_url: 'https://example.com/feed.xml',
          itunes_id: 998877,
          title: 'Syntax Podcast',
          author: 'Wes & Scott',
          auto_download: false,
          retention_days: 14,
        },
      ],
    });
    renderWatchlistRoute(['/watchlist?tab=podcasts']);

    await waitFor(() => {
      expect(screen.getByText('Syntax Podcast')).toBeInTheDocument();
    });

    // Open menu
    fireEvent.click(screen.getByRole('button', { name: 'Podcast options' }));
    // Click Download Settings
    fireEvent.click(screen.getByRole('button', { name: /Download Settings/ }));

    // Modal opens
    await waitFor(() => {
      expect(screen.getByRole('dialog', { name: 'Podcast Settings' })).toBeInTheDocument();
    });

    // Select 30 days preset
    fireEvent.click(screen.getByRole('button', { name: '30 days' }));

    // Toggle auto-download
    const autoDownloadToggle = screen.getByRole('checkbox', { name: /Auto-download new episodes/ });
    fireEvent.click(autoDownloadToggle);

    // Save
    fireEvent.click(screen.getByRole('button', { name: 'Save Changes' }));

    await waitFor(() => {
      expect(calls.some((url) => url.includes('/api/podcasts/watchlist/settings'))).toBe(true);
    });
  });

  it('removes a podcast at once, and tells the server when the Undo is over', async () => {
    const calls = stubFetch({
      podcasts: [
        {
          id: 10,
          feed_url: 'https://example.com/feed.xml',
          itunes_id: 998877,
          title: 'Syntax Podcast',
          author: 'Wes & Scott',
          auto_download: false,
          retention_days: 14,
        },
      ],
    });
    window.showConfirmDialog = vi.fn();
    const toast = stubToast();
    renderWatchlistRoute(['/watchlist?tab=podcasts']);

    await waitFor(() => {
      expect(screen.getByText('Syntax Podcast')).toBeInTheDocument();
    });

    // Open menu
    fireEvent.click(screen.getByRole('button', { name: 'Podcast options' }));
    // Click Remove from Watchlist
    fireEvent.click(screen.getByRole('button', { name: /Remove from Watchlist/ }));

    expect(window.showConfirmDialog).not.toHaveBeenCalled();
    expect(screen.queryByText('Syntax Podcast')).toBeNull();
    expect(toast.last().message).toBe('Removed Syntax Podcast from your watchlist');
    const sent = () => calls.some((url) => url.includes('/api/podcasts/watchlist/remove'));
    expect(sent()).toBe(false);
    await toast.close();
    await waitFor(() => expect(sent()).toBe(true));
  });

  it('opens the watchlist defaults from the URL and saves them', async () => {
    const bodies: { url: string; body: Record<string, unknown> }[] = [];
    stubFetch({ bodies });
    renderWatchlistRoute(['/watchlist?settings=true']);

    const dialog = await screen.findByRole('dialog', { name: 'Watchlist defaults' });
    // no override switch any more, and nothing greyed out
    expect(within(dialog).queryByText(/Enable Global Override/)).not.toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole('button', { name: 'Save defaults' }));

    await waitFor(() => {
      expect(bodies.some((call) => call.url.includes('/api/watchlist/global-config'))).toBe(true);
    });
    const saved = bodies.find((call) => call.url.includes('/api/watchlist/global-config'))!.body;
    expect(saved.global_override_enabled).toBe(false);
  });

  it('refuses defaults with no release type, and says why', async () => {
    stubFetch();
    window.showToast = vi.fn();
    renderWatchlistRoute(['/watchlist?settings=true']);

    const dialog = await screen.findByRole('dialog', { name: 'Watchlist defaults' });
    const inDialog = within(dialog);

    // each box is found through its description text and the label around it.
    // a checkbox role query has to compute every label's accessible name, and
    // three of those took this test past its time budget.
    for (const text of [/Full-length studio albums/, /Extended plays/, /Single tracks and/]) {
      const box = inDialog.getByText(text).closest('label')!.querySelector('input')!;
      expect(box.type).toBe('checkbox');
      if (box.checked) fireEvent.click(box);
    }
    fireEvent.click(inDialog.getByRole('button', { name: 'Save defaults' }));

    await waitFor(() => {
      expect(window.showToast).toHaveBeenCalledWith(
        'Please select at least one release type',
        'error',
      );
    });
  });

  it('resets custom artists to the defaults, after asking', async () => {
    const calls = stubFetch({ customCount: 3 });
    window.showConfirmDialog = vi.fn(async () => true);
    renderWatchlistRoute(['/watchlist?settings=true']);

    const dialog = await screen.findByRole('dialog', { name: 'Watchlist defaults' });
    expect(within(dialog).getByText(/3 artists have their own rules/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Reset all to defaults' }));

    await waitFor(() => {
      expect(calls.some((url) => url.includes('/api/watchlist/reset-to-defaults'))).toBe(true);
    });
  });

  // ── #2175: MusicBrainz release statuses, library wide and per artist ──────

  it('saves the library-wide release statuses, every one on until you pick', async () => {
    const bodies: { url: string; body: Record<string, unknown> }[] = [];
    // an older server says nothing about statuses: that is every one
    stubFetch({ bodies });
    renderWatchlistRoute(['/watchlist?settings=true']);

    const dialog = await screen.findByRole('dialog', { name: 'Watchlist defaults' });
    const statuses = within(dialog).getByRole('group', { name: 'Release statuses' });
    const pills = within(statuses).getAllByRole('button');
    expect(pills.map((pill) => pill.textContent)).toEqual([
      'Official',
      'Promotion',
      'Bootleg',
      'Pseudo-Release',
      'Withdrawn',
      'Expunged',
      'Cancelled',
    ]);
    expect(pills.every((pill) => pill.getAttribute('aria-pressed') === 'true')).toBe(true);

    for (const pill of pills.slice(1)) fireEvent.click(pill);
    // the last one on stays on: a filter that lets nothing through is never meant
    expect(within(statuses).getByRole('button', { name: 'Official' })).toBeDisabled();

    fireEvent.click(within(dialog).getByRole('button', { name: 'Save defaults' }));
    await waitFor(() => {
      expect(bodies.some((call) => call.url.includes('/api/watchlist/global-config'))).toBe(true);
    });
    const saved = bodies.find((call) => call.url.includes('/api/watchlist/global-config'))!.body;
    expect(saved.release_statuses).toEqual(['official']);
  });

  it('an artist follows the library statuses until it picks its own', async () => {
    const bodies: { url: string; body: Record<string, unknown> }[] = [];
    stubFetch({ bodies, libraryStatuses: ['official', 'promotion'] });
    renderWatchlistRoute(['/watchlist?configId=sp-aphex']);

    const select = await screen.findByLabelText('Release status');
    expect(select).toHaveValue('inherit');
    expect(
      screen.getByRole('option', { name: 'Use the default (Official, Promotion)' }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('group', { name: 'Release statuses' })).not.toBeInTheDocument();

    // picking its own starts from the library's
    fireEvent.change(select, { target: { value: 'custom' } });
    const chips = screen.getByRole('group', { name: 'Release statuses' });
    expect(within(chips).getByRole('checkbox', { name: 'Official' })).toBeChecked();
    expect(within(chips).getByRole('checkbox', { name: 'Promotion' })).toBeChecked();
    fireEvent.click(within(chips).getByRole('checkbox', { name: 'Bootleg' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => {
      expect(bodies.some((call) => call.url.includes('/config'))).toBe(true);
    });
    const saved = bodies.find((call) => call.url.includes('/config'))!.body;
    expect(saved.release_statuses).toEqual(['official', 'promotion', 'bootleg']);
  });

  it('an artist with its own statuses goes back to the library with null', async () => {
    const bodies: { url: string; body: Record<string, unknown> }[] = [];
    stubFetch({ bodies, libraryStatuses: ['official'], artistStatuses: ['bootleg'] });
    renderWatchlistRoute(['/watchlist?configId=sp-aphex']);

    const select = await screen.findByLabelText('Release status');
    expect(select).toHaveValue('custom');
    const chips = screen.getByRole('group', { name: 'Release statuses' });
    expect(within(chips).getByRole('checkbox', { name: 'Bootleg' })).toBeChecked();
    expect(within(chips).getByRole('checkbox', { name: 'Official' })).not.toBeChecked();

    fireEvent.change(select, { target: { value: 'inherit' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => {
      expect(bodies.some((call) => call.url.includes('/config'))).toBe(true);
    });
    expect(bodies.find((call) => call.url.includes('/config'))!.body.release_statuses).toBeNull();
  });

  it('opens artist config from the URL with the stored values', async () => {
    stubFetch();
    renderWatchlistRoute(['/watchlist?configId=sp-aphex']);

    // Waiting on the dialog alone is not enough: it mounts before its config
    // query resolves, so assertions on stored values would race the fetch.
    await waitFor(() => {
      expect(screen.getByLabelText('Quality Profile')).toBeInTheDocument();
    });

    // configId opens the one artist panel on its Rules tab
    expect(screen.getByRole('tab', { name: 'Rules' })).toHaveAttribute('aria-selected', 'true');

    // Stored config, not defaults: EPs off, singles on, lookback 90.
    expect(screen.getByRole('checkbox', { name: 'EPs' })).not.toBeChecked();
    expect(screen.getByRole('checkbox', { name: 'Singles' })).toBeChecked();
    expect(screen.getByLabelText('Scan lookback')).toHaveValue('90');
  });

  it('defaults the quality profile to Use default rather than the first profile', async () => {
    stubFetch();
    renderWatchlistRoute(['/watchlist?configId=sp-aphex']);

    // Waiting on the dialog alone is not enough: it mounts before its config
    // query resolves, so assertions on stored values would race the fetch.
    await waitFor(() => {
      expect(screen.getByLabelText('Quality Profile')).toBeInTheDocument();
    });

    // quality_profile_id is null, so the select must sit on "" — landing on
    // "Lossless" would silently pin a profile the user never chose.
    expect(screen.getByLabelText('Quality Profile')).toHaveValue('');
    expect(screen.getByRole('option', { name: 'Use default' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Lossless (Default)' })).toBeInTheDocument();
  });

  it('only offers matched providers as a scan source', async () => {
    stubFetch();
    renderWatchlistRoute(['/watchlist?configId=sp-aphex']);

    // Waiting on the dialog alone is not enough: it mounts before its config
    // query resolves, so assertions on stored values would race the fetch.
    await waitFor(() => {
      expect(screen.getByLabelText('Quality Profile')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('tab', { name: 'Sources' }));
    // Matched on Spotify + Deezer only.
    expect(screen.getByRole('button', { name: 'Spotify' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Deezer' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Apple Music' })).not.toBeInTheDocument();
    // And the global default is named, not just "Default".
    expect(screen.getByRole('button', { name: /Default \(Deezer\)/ })).toBeInTheDocument();
  });

  it('saves the artist config with the edited values', async () => {
    const calls = stubFetch();
    renderWatchlistRoute(['/watchlist?configId=sp-aphex']);

    // Waiting on the dialog alone is not enough: it mounts before its config
    // query resolves, so assertions on stored values would race the fetch.
    await waitFor(() => {
      expect(screen.getByLabelText('Quality Profile')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('checkbox', { name: 'EPs' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => {
      expect(calls.filter((url) => url.includes('/config')).length).toBeGreaterThan(1);
    });
  });

  // ── auto-download: a global default an artist can override ────────────────
  // swiftpawpaw: the Global Override only picked release formats, so turning
  // auto-download off meant opening all 225 artists one at a time.

  it('saves the global auto-download default without touching the format override', async () => {
    const bodies: { url: string; body: Record<string, unknown> }[] = [];
    stubFetch({ bodies });
    renderWatchlistRoute(['/watchlist?settings=true']);

    await waitFor(() => {
      expect(
        screen.getByRole('checkbox', { name: /Auto-download new releases by default/ }),
      ).toBeInTheDocument();
    });

    fireEvent.click(
      screen.getByRole('checkbox', { name: /Auto-download new releases by default/ }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Save defaults' }));

    await waitFor(() => {
      expect(bodies.some((call) => call.url.includes('global-config'))).toBe(true);
    });
    const saved = bodies.find((call) => call.url.includes('global-config'))!.body;
    expect(saved.global_auto_download).toBe(false);
    // The format override is a SEPARATE switch and must not have moved: folding
    // the two together would force auto-download on for everyone using it.
    expect(saved.global_override_enabled).toBe(false);
  });

  it('shows an untouched artist as following the global, and says which way', async () => {
    stubFetch({ autoDownloadPref: null, globalAutoDownload: false });
    renderWatchlistRoute(['/watchlist?configId=sp-aphex']);

    await waitFor(() => {
      expect(screen.getByLabelText('New releases from this artist')).toBeInTheDocument();
    });

    expect(screen.getByLabelText('New releases from this artist')).toHaveValue('inherit');
    // "Off" alone is ambiguous between "I set this" and "the global is off".
    expect(screen.getByText(/currently OFF/)).toBeInTheDocument();
  });

  it('posts the three-state preference, never the legacy boolean', async () => {
    const bodies: { url: string; body: Record<string, unknown> }[] = [];
    stubFetch({ bodies });
    renderWatchlistRoute(['/watchlist?configId=sp-aphex']);

    await waitFor(() => {
      expect(screen.getByLabelText('New releases from this artist')).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText('New releases from this artist'), {
      target: { value: 'never' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => {
      expect(bodies.some((call) => call.url.includes('/config'))).toBe(true);
    });
    const saved = bodies.find((call) => call.url.includes('/config'))!.body;
    expect(saved.auto_download_pref).toBe(0);
    // The server reads a sent `auto_download` as a deliberate choice, so posting
    // it on every save would pin every artist the user ever opened.
    expect('auto_download' in saved).toBe(false);
  });

  it('leaves an artist inheriting when the user saves without touching auto-download', async () => {
    const bodies: { url: string; body: Record<string, unknown> }[] = [];
    stubFetch({ bodies, autoDownloadPref: null });
    renderWatchlistRoute(['/watchlist?configId=sp-aphex']);

    await waitFor(() => {
      expect(screen.getByLabelText('Quality Profile')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('checkbox', { name: 'EPs' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => {
      expect(bodies.some((call) => call.url.includes('/config'))).toBe(true);
    });
    // Still null: editing release types must not silently opt this artist out of
    // every future global flip.
    expect(bodies.find((call) => call.url.includes('/config'))!.body.auto_download_pref).toBe(null);
  });

  it('refuses to save an artist with no release type', async () => {
    stubFetch();
    window.showToast = vi.fn();
    renderWatchlistRoute(['/watchlist?configId=sp-aphex']);

    // Waiting on the dialog alone is not enough: it mounts before its config
    // query resolves, so assertions on stored values would race the fetch.
    await waitFor(() => {
      expect(screen.getByLabelText('Quality Profile')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('checkbox', { name: 'Albums' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Singles' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => {
      expect(window.showToast).toHaveBeenCalledWith(
        'Please select at least one release type',
        'error',
      );
    });
  });

  it('shows matched and unmatched providers, and links a new one', async () => {
    const calls = stubFetch();
    renderWatchlistRoute(['/watchlist?configId=sp-aphex']);

    // Waiting on the dialog alone is not enough: it mounts before its config
    // query resolves, so assertions on stored values would race the fetch.
    await waitFor(() => {
      expect(screen.getByLabelText('Quality Profile')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('tab', { name: 'Sources' }));
    // Matched rows offer Fix + clear; unmatched offer Match.
    expect(screen.getAllByRole('button', { name: 'Fix' })).toHaveLength(2);
    expect(screen.getAllByRole('button', { name: 'Match' })).toHaveLength(4);
    expect(screen.getByLabelText('Clear Spotify match')).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole('button', { name: 'Match' })[0]);
    // The search box seeds with the stored watchlist name.
    expect(screen.getByLabelText('Search Apple Music')).toHaveValue('Aphex Twin');

    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    await waitFor(() => {
      expect(screen.getByText('2.1M fans')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: 'Select' }));
    await waitFor(() => {
      expect(calls.some((url) => url.includes('/link-provider'))).toBe(true);
    });
  });

  it('clears a provider match through the same endpoint', async () => {
    const calls = stubFetch();
    renderWatchlistRoute(['/watchlist?configId=sp-aphex']);

    fireEvent.click(await screen.findByRole('tab', { name: 'Sources' }));
    await waitFor(() => {
      expect(screen.getByLabelText('Clear Spotify match')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByLabelText('Clear Spotify match'));

    await waitFor(() => {
      expect(calls.some((url) => url.includes('/link-provider'))).toBe(true);
    });
  });

  it('a following artist shows the switch on, and a rule change gives it its own rules', async () => {
    const bodies: { url: string; body: Record<string, unknown> }[] = [];
    stubFetch({ bodies, followDefaults: true });
    renderWatchlistRoute(['/watchlist?configId=sp-aphex']);

    const follow = await screen.findByRole('switch', { name: /Follow watchlist defaults/ });
    expect(follow).toBeChecked();
    expect(screen.getByText('Defaults')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('checkbox', { name: 'Live albums' }));
    expect(follow).not.toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => {
      expect(bodies.some((call) => call.url.includes('/config'))).toBe(true);
    });
    const saved = bodies.find((call) => call.url.includes('/config'))!.body;
    expect(saved.follow_defaults).toBe(false);
    expect(saved.include_live).toBe(true);
  });

  it('switching an artist back to the defaults saves follow_defaults', async () => {
    const bodies: { url: string; body: Record<string, unknown> }[] = [];
    stubFetch({ bodies, followDefaults: false });
    renderWatchlistRoute(['/watchlist?configId=sp-aphex']);

    const follow = await screen.findByRole('switch', { name: /Follow watchlist defaults/ });
    expect(follow).not.toBeChecked();
    fireEvent.click(follow);
    // the chips show the defaults it will get (EPs is on in the defaults)
    expect(screen.getByRole('checkbox', { name: 'EPs' })).toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => {
      expect(bodies.some((call) => call.url.includes('/config'))).toBe(true);
    });
    expect(bodies.find((call) => call.url.includes('/config'))!.body.follow_defaults).toBe(true);
  });

  it('plays an owned find from its cover, and opens the artist from its name', async () => {
    window.playTrackList = vi.fn();
    stubFetch({
      found: [
        {
          artist_name: 'Aphex Twin',
          album_name: 'Syro',
          album_image_url: null,
          found_at: '2026-11-05T16:00:00',
          track_count: 1,
          tracks: ['Minipops 67'],
          library_album_id: 9,
        },
      ],
    });
    const { router } = renderWatchlistRoute();

    const play = await screen.findByRole('button', { name: 'Play Syro by Aphex Twin' });
    fireEvent.click(play);
    await waitFor(() => expect(window.playTrackList).toHaveBeenCalled());
    // playing is not opening
    expect(router.state.location.search).not.toMatchObject({ detailId: 'sp-aphex' });

    const shelf = screen.getByRole('region', { name: 'Found by your watchlist' });
    fireEvent.click(within(shelf).getByRole('button', { name: 'Aphex Twin' }));
    await waitFor(() => {
      expect(router.state.location.search).toMatchObject({ detailId: 'sp-aphex' });
    });
  });

  it('opens the artist from a find you do not own yet', async () => {
    window.playTrackList = vi.fn();
    stubFetch({
      found: [
        {
          artist_name: 'Aphex Twin',
          album_name: 'Syro',
          album_image_url: null,
          found_at: '2026-11-05T16:00:00',
          track_count: 1,
          tracks: ['Minipops 67'],
          library_album_id: null,
        },
      ],
    });
    const { router } = renderWatchlistRoute();

    fireEvent.click(await screen.findByRole('button', { name: 'Open Aphex Twin' }));
    await waitFor(() => {
      expect(router.state.location.search).toMatchObject({ detailId: 'sp-aphex' });
    });
    expect(window.playTrackList).not.toHaveBeenCalled();
  });

  it('keeps the panel inside the old stylesheet scope, so its drawer has a background', async () => {
    stubFetch();
    renderWatchlistRoute(['/watchlist?detailId=sp-aphex']);
    await waitFor(() => {
      expect(document.querySelector('.watchlist-inspector-drawer')).not.toBeNull();
    });
    // watchlist-premier.css defines the drawer surface under this class
    const drawer = document.querySelector('.watchlist-inspector-drawer') as HTMLElement;
    expect(drawer.closest('.watchlist-page-container')).not.toBeNull();
  });

  it('opens the artist panel on its overview, with every genre and the stats', async () => {
    stubFetch();
    renderWatchlistRoute(['/watchlist?detailId=sp-aphex']);

    // The panel shell mounts before its config query resolves, so wait on a
    // value that only exists once the payload has landed.
    await waitFor(() => {
      expect(screen.getByText('1,234,567')).toBeInTheDocument();
    });

    expect(screen.getByText('71/100')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Overview' })).toHaveAttribute('aria-selected', 'true');
    // the overview shows ALL genres
    expect(screen.getByText('electronic')).toBeInTheDocument();
    expect(screen.getByText('braindance')).toBeInTheDocument();
  });

  it('shows your listening and your library on the overview', async () => {
    stubFetch({
      listening: {
        play_count: 212,
        plays_30d: 18,
        last_played: new Date(Date.now() - 3 * 86_400_000).toISOString(),
        months: [
          ...Array.from({ length: 11 }, (_, i) => ({
            month: `2025-${String(i + 1).padStart(2, '0')}`,
            plays: 0,
          })),
          { month: '2025-12', plays: 9 },
        ],
        top_tracks: [
          {
            title: 'Xtal',
            album: 'Selected Ambient Works 85-92',
            play_count: 40,
            thumb_url: '',
          },
          { title: 'Avril 14th', album: 'Avril 14th', play_count: 22, thumb_url: '' },
        ],
      },
      library: {
        artist_id: 77,
        album_count: 4,
        track_count: 52,
        recent_albums: [
          {
            id: 9,
            title: 'Syro',
            year: 2014,
            thumb_url: '',
            added_at: new Date(Date.now() - 2 * 86_400_000).toISOString(),
            track_count: 12,
          },
        ],
      },
    });
    const navigateToPage = vi.fn();
    vi.stubGlobal('navigateToPage', navigateToPage);
    const playTrackList = vi.fn(async () => {});
    vi.stubGlobal('playTrackList', playTrackList);
    renderWatchlistRoute(['/watchlist?detailId=sp-aphex']);

    const panel = within(await screen.findByRole('dialog'));
    expect(await panel.findByText('Your listening')).toBeInTheDocument();
    expect(panel.getByText('212')).toBeInTheDocument();
    expect(panel.getByText(/last played 3 days ago/)).toBeInTheDocument();
    expect(panel.getByRole('button', { name: /Xtal/ })).toBeInTheDocument();
    // a single's album is its title, said once
    expect(panel.getAllByText('Avril 14th')).toHaveLength(1);
    expect(panel.getByLabelText('December 2025: 9 plays')).toBeInTheDocument();
    expect(panel.getByText('4 albums · 52 tracks')).toBeInTheDocument();
    expect(panel.getByText('added 2 days ago')).toBeInTheDocument();

    // an owned album plays, from the library's files
    fireEvent.click(panel.getByTitle('Play Syro'));
    await waitFor(() => expect(playTrackList).toHaveBeenCalledTimes(1));
    expect(playTrackList).toHaveBeenCalledWith(
      [
        expect.objectContaining({
          title: 'Minipops 67',
          file_path: '/m/syro/01.flac',
          is_library: true,
        }),
      ],
      'Syro',
    );
    expect(navigateToPage).not.toHaveBeenCalled();

    // Open is what goes to the library artist
    fireEvent.click(panel.getByRole('button', { name: 'Open' }));
    expect(navigateToPage).toHaveBeenCalledWith('artist-detail', {
      artistId: 77,
      artistName: 'Aphex Twin',
    });
  });

  it('hides listening and library when there is nothing to say', async () => {
    stubFetch();
    renderWatchlistRoute(['/watchlist?detailId=sp-aphex']);

    await waitFor(() => {
      expect(screen.getByText('1,234,567')).toBeInTheDocument();
    });
    expect(screen.queryByText('Your listening')).not.toBeInTheDocument();
    expect(screen.queryByText('In your library')).not.toBeInTheDocument();
  });

  it('switches to Rules inside the same panel (#1822: one artist view, not three)', async () => {
    stubFetch();
    const { router } = renderWatchlistRoute(['/watchlist?detailId=sp-aphex']);

    fireEvent.click(await screen.findByRole('tab', { name: 'Rules' }));

    expect(await screen.findByText('What to grab')).toBeInTheDocument();
    expect(screen.getAllByRole('dialog')).toHaveLength(1);
    const panel = within(screen.getByRole('dialog'));
    expect(panel.getByRole('checkbox', { name: 'Albums' })).toBeChecked();
    expect(panel.getByRole('checkbox', { name: 'EPs' })).not.toBeChecked();
    expect(router.state.location.search).toMatchObject({ detailId: 'sp-aphex' });
  });

  it('only shows a save bar once something changed', async () => {
    stubFetch();
    renderWatchlistRoute(['/watchlist?configId=sp-aphex']);

    fireEvent.click(await screen.findByRole('checkbox', { name: 'EPs' }));
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
    expect(screen.queryByRole('button', { name: 'Save changes' })).not.toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'EPs' })).not.toBeChecked();
  });

  it('removes the artist from the panel at once, sent when the Undo is over', async () => {
    const calls = stubFetch();
    const toast = stubToast();
    renderWatchlistRoute(['/watchlist?detailId=sp-aphex']);

    fireEvent.click(await screen.findByRole('button', { name: 'Artist actions' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Remove from watchlist' }));

    // the panel and the row are both gone
    await waitFor(() => expect(screen.queryByText('Aphex Twin')).toBeNull());
    const sent = () => calls.some((url) => url.includes('/api/watchlist/remove'));
    expect(sent()).toBe(false);
    await toast.close();
    await waitFor(() => expect(sent()).toBe(true));
  });

  it('Undo puts the artist back, and the server never hears of it', async () => {
    const calls = stubFetch();
    const toast = stubToast();
    renderWatchlistRoute(['/watchlist?detailId=sp-aphex']);

    fireEvent.click(await screen.findByRole('button', { name: 'Artist actions' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Remove from watchlist' }));
    await waitFor(() => expect(screen.queryByText('Aphex Twin')).toBeNull());

    await toast.undo();
    expect(await screen.findByText('Aphex Twin')).toBeInTheDocument();
    expect(calls.some((url) => url.includes('/api/watchlist/remove'))).toBe(false);
  });

  it('opens an artist the library holds there: the name, and View Discography in its discovery view', async () => {
    stubFetch({
      library: { artist_id: 77, album_count: 4, track_count: 52, recent_albums: [] },
    });
    const { router } = renderWatchlistRoute(['/watchlist?detailId=sp-aphex']);

    // the library part arrives with the panel's payload
    await screen.findByText('4 albums · 52 tracks');
    fireEvent.click(screen.getByRole('button', { name: 'View Discography' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/library'));
    expect(router.state.location.search).toMatchObject({ artist: 77, releases: 'all' });

    await act(() => router.navigate({ href: '/watchlist?detailId=sp-aphex' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Aphex Twin' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/library'));
    expect(router.state.location.search).toMatchObject({ artist: 77 });
  });

  it('disables View Discography for an artist with no provider ids', async () => {
    stubFetch({ configProviderIds: false });
    renderWatchlistRoute(['/watchlist?detailId=sp-aphex']);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'View Discography' })).toBeInTheDocument();
    });

    expect(screen.getByRole('button', { name: 'View Discography' })).toBeDisabled();
  });

  it('starts a scan and shows Cancel only while one is running', async () => {
    const calls = stubFetch();
    renderWatchlistRoute();

    await waitFor(() => expect(screen.getByText('Aphex Twin')).toBeInTheDocument());
    expect(screen.queryByRole('button', { name: /Stop scan/ })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Scan now/ }));
    await waitFor(() => {
      expect(calls.some((url) => url.endsWith('/api/watchlist/scan'))).toBe(true);
    });
  });

  it('renders the live deck from a pushed socket frame', async () => {
    stubFetch();
    renderWatchlistRoute();

    await waitFor(() => expect(screen.getByText('Aphex Twin')).toBeInTheDocument());

    // core.js re-broadcasts scan:watchlist on this window event; the page must
    // pick it up without any polling.
    act(() => {
      window.dispatchEvent(
        new CustomEvent('ss:watchlist-scan', {
          detail: {
            success: true,
            status: 'scanning',
            current_artist_name: 'Boards of Canada',
            current_album: 'Geogaddi',
            current_track_name: 'Dandelion',
            current_phase: 'checking_album_2_of_5',
            current_artist_index: 3,
            total_artists: 40,
            tracks_found_this_scan: 7,
            tracks_added_this_scan: 2,
            recent_wishlist_additions: [{ track_name: 'Roygbiv', artist_name: 'Boards of Canada' }],
          },
        }),
      );
    });

    await waitFor(() => {
      expect(screen.getByText('4 / 40 artists')).toBeInTheDocument();
    });
    expect(screen.getByText('Checking album 2 of 5')).toBeInTheDocument();
    expect(screen.getByText('Geogaddi')).toBeInTheDocument();
    expect(screen.getByText('Dandelion')).toBeInTheDocument();
    expect(screen.getByText('Roygbiv')).toBeInTheDocument();
    // Cancel appears only while scanning.
    expect(screen.getByRole('button', { name: /Stop scan/ })).toBeInTheDocument();
  });

  it('shows the completion summary and the track ledger when a scan finishes', async () => {
    stubFetch();
    renderWatchlistRoute();

    await waitFor(() => expect(screen.getByText('Aphex Twin')).toBeInTheDocument());

    act(() => {
      window.dispatchEvent(
        new CustomEvent('ss:watchlist-scan', {
          detail: {
            success: true,
            status: 'completed',
            summary: {
              total_artists: 40,
              successful_scans: 38,
              new_tracks_found: 19,
              tracks_added_to_wishlist: 10,
            },
            scan_track_events: [
              { track_name: 'Roygbiv', artist_name: 'Boards of Canada', status: 'added' },
              { track_name: 'Xtal', artist_name: 'Aphex Twin', status: 'skipped' },
            ],
          },
        }),
      );
    });

    await waitFor(() => {
      expect(screen.getByText('10 new tracks added')).toBeInTheDocument();
    });
    expect(
      screen.getByText(
        /checked 38 of 40 artists, found 19 new tracks and added 10 to the wishlist/,
      ),
    ).toBeInTheDocument();

    // The ledger is collapsed until asked for.
    expect(screen.queryByText('Roygbiv')).not.toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: /Show tracks/ }));
    expect(screen.getByText('Added to wishlist (1)')).toBeInTheDocument();
    expect(screen.getByText(/already queued or blocklisted \(1\)/)).toBeInTheDocument();
  });

  it('opens the shared vanilla modals from the menu', async () => {
    stubFetch();
    window.openDownloadOriginsModal = vi.fn();
    window.openWatchlistHistoryModal = vi.fn();
    window.openBlocklistModal = vi.fn();
    renderWatchlistRoute();

    await waitFor(() => expect(screen.getByText('Aphex Twin')).toBeInTheDocument());

    // monthly jobs live behind ⋯ (#1822); each pick closes the menu
    const more = screen.getByRole('button', { name: /Tools/ });
    for (const name of ['Download origins', 'Scan history', 'Blocklist']) {
      fireEvent.click(more);
      fireEvent.click(screen.getByRole('menuitem', { name: new RegExp(`^${name}`) }));
    }

    // These modals live in other vanilla files and are shared with other
    // pages, so the React page invokes them rather than reimplementing them.
    expect(window.openDownloadOriginsModal).toHaveBeenCalledWith('watchlist');
    expect(window.openWatchlistHistoryModal).toHaveBeenCalled();
    expect(window.openBlocklistModal).toHaveBeenCalledWith('artist');
  });

  it('runs the similar-artists update and blocks Scan while it works', async () => {
    const calls = stubFetch();
    renderWatchlistRoute();

    await waitFor(() => expect(screen.getByText('Aphex Twin')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /Tools/ }));
    fireEvent.click(screen.getByRole('menuitem', { name: /Update similar artists/ }));

    await waitFor(() => {
      expect(calls.some((url) => url.includes('/api/watchlist/update-similar-artists'))).toBe(true);
    });

    // Both drive the same worker, so Scan is disabled until it reports done.
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Updating similar artists/ })).toBeDisabled();
    });
  });

  it('redirects away when the profile may not see the watchlist', async () => {
    stubFetch();
    window.SoulSyncWebShellBridge = createShellBridge({
      isPageAllowed: (pageId) => pageId !== 'watchlist',
    });

    const { history } = renderWatchlistRoute();

    await waitFor(() => {
      expect(history.location.pathname).not.toBe('/watchlist');
    });
  });

  it('survives a search param that arrives as a non-string', async () => {
    stubFetch();
    // TanStack JSON-parses search values, so an all-digits filter arrives as a
    // number. A bare z.string() would throw SearchParamError and kill the route.
    renderWatchlistRoute(['/watchlist?q=311']);

    await waitFor(() => {
      expect(screen.getByPlaceholderText('Find an artist')).toHaveValue('311');
    });
  });
});

describe('watchlist route survives a backend outage', () => {
  /**
   * The loader WARMS the cache; it must not gate the route. With Promise.all a
   * single failing request rejected the loader and TanStack replaced the whole
   * page with defaultErrorComponent — where the vanilla page stayed usable.
   *
   * Asserting the absence of that fallback also catches the other half: a page
   * that crashes on missing data throws into the same boundary.
   */
  beforeEach(() => {
    window.SoulSyncWebShellBridge = createShellBridge();
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    delete window.SoulSyncWebShellBridge;
  });

  it('renders the page instead of "Something went wrong"', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(JSON.stringify({ error: 'backend down' }), {
            status: 500,
            headers: { 'Content-Type': 'application/json' },
          }),
      ),
    );

    const { router } = renderWatchlistRoute(['/watchlist']);

    // Positive proof the PAGE component mounted — useReactPageShell calls this
    // on mount, so it cannot pass while the error component is showing instead.
    await waitFor(() =>
      expect(window.SoulSyncWebShellBridge!.showReactHost).toHaveBeenCalledWith('watchlist'),
    );
    expect(screen.queryByText('Something went wrong')).toBeNull();
    expect(router.state.location.pathname).toBe('/watchlist');
  });
});
