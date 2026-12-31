import { createMemoryHistory } from '@tanstack/react-router';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

const res = (body: unknown) =>
  new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  });

function albumRow(artist: string, album: string, name: string, retry = 0) {
  return {
    spotify_track_id: `${artist}-${album}-${name}`,
    retry_count: retry,
    spotify_data: {
      name,
      album: { name: album, images: [{ url: `${album}.jpg` }] },
      artists: [{ name: artist }],
    },
  };
}

/** The server's answer to "which of these artists are filed as audiobooks". */
async function routedAnswer(input: RequestInfo | URL, routed: string[]) {
  const body = (await (input as Request).clone().json()) as { names?: string[] };
  return res({ success: true, routed: (body.names ?? []).filter((name) => routed.includes(name)) });
}

function stubFetch(
  opts: {
    total?: number;
    albums?: unknown[];
    singles?: unknown[];
    processing?: boolean;
    /** Artists the server reports as filed under audiobooks. */
    routed?: string[];
    /** a wishlist batch already running, and what its status says. */
    run?: { batchId: string; status: unknown };
    /** every POST, as [url, parsed body]. */
    posts?: [string, unknown][];
    /** the stats read fails (#2689): the page must not say "empty" */
    statsFail?: boolean;
    /** the album tracks read fails */
    tracksFail?: boolean;
    /** every GET of the tracks, as its url */
    trackReads?: string[];
    /** what /api/wishlist/artist-images answers, by artist */
    artistImages?: Record<string, string>;
    /** the stats read never answers (#2649): the list must not wait on it */
    statsHang?: boolean;
    /** while it holds a promise, an album tracks read answers once it settles */
    holdAlbums?: { hold?: Promise<void> };
  } = {},
) {
  const {
    albums = [albumRow('Aphex Twin', 'SAW', 'Xtal')],
    singles = [],
    processing = false,
    routed = [],
    run,
    posts = [],
    statsFail = false,
    tracksFail = false,
    trackReads = [],
    artistImages = {},
    statsHang = false,
    holdAlbums,
  } = opts;
  const total = opts.total ?? albums.length + singles.length;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = input instanceof Request ? input.url : String(input);
      if (url.includes('/api/audiobook-routes/check')) return routedAnswer(input, routed);
      if (url.includes('/api/wishlist/artist-images')) {
        const asked = ((await (input as Request).clone().json()) as { names?: string[] }).names;
        return res({
          success: true,
          artist_images: Object.fromEntries(
            Object.entries(artistImages).filter(([name]) => (asked ?? []).includes(name)),
          ),
          artist_images_fallback: {},
        });
      }
      const method = input instanceof Request ? input.method : init?.method;
      if (method === 'POST') {
        const raw =
          input instanceof Request
            ? await input.clone().text()
            : typeof init?.body === 'string'
              ? init.body
              : '';
        posts.push([url, raw ? JSON.parse(raw) : null]);
        if (url.includes('/api/wishlist/download_missing'))
          return res({ success: true, batch_id: 'new-run' });
        if (url.includes('/cancel_batch')) return res({ success: true, cancelled_batches: 2 });
      }
      if (url.includes('/api/download_status/batch'))
        return res({ batches: run ? { [run.batchId]: run.status } : {} });
      if (url.includes('/api/wishlist/stats') && statsHang) return new Promise<Response>(() => {});
      if (url.includes('/api/wishlist/stats') && statsFail)
        return new Response('upstream timeout', { status: 504 });
      if (url.includes('/api/wishlist/stats'))
        return res({
          total,
          albums: albums.length,
          singles: singles.length,
          next_run_in_seconds: 600,
          is_auto_processing: processing,
        });
      // The live poller hits this on mount; stub it so nothing silently 404s.
      if (url.includes('/api/active-processes'))
        return res({
          active_processes: run ? [{ playlist_id: 'wishlist', batch_id: run.batchId }] : [],
        });
      if (url.includes('/api/wishlist/cycle')) return res({ cycle: 'albums' });
      if (url.includes('/api/wishlist/tracks')) trackReads.push(url);
      if (url.includes('category=albums') && tracksFail)
        return new Response('boom', { status: 500 });
      if (url.includes('category=albums')) {
        if (holdAlbums?.hold) await holdAlbums.hold;
        // a page, as the server pages: offset/limit in the stored order
        const params = new URL(url, 'http://x').searchParams;
        const offset = Number(params.get('offset') ?? 0);
        const limit = params.has('limit') ? Number(params.get('limit')) : albums.length;
        return res({
          tracks: albums.slice(offset, offset + limit),
          total: albums.length,
          artist_images: { 'Aphex Twin': 'library.jpg' },
        });
      }
      if (url.includes('category=singles')) return res({ tracks: singles, artist_images: {} });
      if (url.includes('/api/watchlist/artists')) return res({ success: true, artists: [] });
      throw new Error(`unexpected fetch: ${url}`);
    }),
  );
}

function renderRoute(entries = ['/wishlist']) {
  const queryClient = createTestQueryClient();
  const history = createMemoryHistory({ initialEntries: entries });
  const router = createAppRouter({ history, queryClient });
  return {
    history,
    router,
    ...render(<AppRouterProvider router={router} queryClient={queryClient} />),
  };
}

describe('wishlist route', () => {
  beforeEach(() => {
    window.SoulSyncWebShellBridge = createShellBridge();
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    delete window.SoulSyncWebShellBridge;
  });

  it('renders the nebula with orbs, counts and the stats strip', async () => {
    stubFetch({
      albums: [albumRow('Aphex Twin', 'SAW', 'Xtal'), albumRow('Aphex Twin', 'SAW', 'Ageispolis')],
      singles: [],
    });
    renderRoute();

    await waitFor(() => expect(screen.getAllByText('Aphex Twin').length).toBeGreaterThan(0));
    // "2 tracks" legitimately appears in the header count AND in the orb meta,
    // so scope to the header rather than asserting uniqueness.
    expect(document.querySelector('.wishlist-page-count')?.textContent).toBe('2 tracks');
    // both album tracks land under one orb...
    expect(document.querySelectorAll('.wl-orb-group')).toHaveLength(1);
    // ...whose album fan is NOT mounted until the orb is opened — a
    // 400-track wishlist used to render every track row on first paint
    // (perf sweep, Aug 2026). Expanding mounts the single grouped tile.
    // the artist panel only exists once an orb is opened
    expect(document.querySelectorAll('.wlp-sheet-album')).toHaveLength(0);
    fireEvent.click(document.querySelector('.wl-orb')!);
    expect(document.querySelectorAll('.wlp-sheet-album')).toHaveLength(1);
    expect(screen.getByText('Album Tracks')).toBeInTheDocument();
    // cycle 'albums' renders as the friendly label
    expect(screen.getByText('Albums/EPs')).toBeInTheDocument();
  });

  it('shows the empty state and hides the stats strip when nothing is wishlisted', async () => {
    stubFetch({ total: 0, albums: [], singles: [] });
    renderRoute();

    await waitFor(() => expect(screen.getByText('Your wishlist is empty')).toBeInTheDocument());
    expect(screen.queryByText('Album Tracks')).not.toBeInTheDocument();
  });

  it('marks an artist as stuck once a track hits the threshold', async () => {
    stubFetch({ albums: [albumRow('Aphex Twin', 'SAW', 'Xtal', 4)] });
    renderRoute();

    // the orb names its tries and files the artist under a trouble zone
    await waitFor(() => expect(screen.getByText('4 tries')).toBeInTheDocument());
    expect(document.querySelector('.wl-orb-meta--stuck')).toBeTruthy();
    expect(document.querySelector('.wlp-zone--hunting')).toBeNull();
  });

  it('does not mark failing below the threshold', async () => {
    stubFetch({ albums: [albumRow('Aphex Twin', 'SAW', 'Xtal', 2)] });
    renderRoute();

    await waitFor(() => expect(screen.getAllByText('Aphex Twin').length).toBeGreaterThan(0));
    expect(screen.queryByText(/failing/)).not.toBeInTheDocument();
    expect(document.querySelector('.wl-orb-meta--stuck')).toBeNull();
    expect(document.querySelector('.wlp-zone--hunting')).toBeTruthy();
  });

  it('opens one artist panel at a time', async () => {
    stubFetch({
      albums: [
        albumRow('Aphex Twin', 'SAW', 'Xtal'),
        albumRow('Boards of Canada', 'MHTRTC', 'Roygbiv'),
      ],
    });
    renderRoute();

    await waitFor(() => expect(document.querySelectorAll('.wl-orb-group')).toHaveLength(2));
    const orbs = () => [...document.querySelectorAll('.wl-orb-group')];
    expect(orbs().filter((o) => o.classList.contains('expanded'))).toHaveLength(0);

    fireEvent.click(orbs()[0].querySelector('.wl-orb')!);
    expect(orbs()[0].classList.contains('expanded')).toBe(true);
    expect(screen.getByRole('complementary', { name: 'Aphex Twin on the wishlist' })).toBeTruthy();
    // the nebula lifts above the sticky command bar while a panel floats
    expect(document.querySelector('.wl-nebula.has-sheet')).toBeTruthy();

    // Accordion: opening the second closes the first.
    fireEvent.click(orbs()[1].querySelector('.wl-orb')!);
    expect(orbs()[0].classList.contains('expanded')).toBe(false);
    expect(orbs()[1].classList.contains('expanded')).toBe(true);

    expect(document.querySelectorAll('.wlp-sheet')).toHaveLength(1);
    expect(
      screen.getByRole('complementary', { name: 'Boards of Canada on the wishlist' }),
    ).toBeTruthy();

    // Clicking the open one closes it.
    fireEvent.click(orbs()[1].querySelector('.wl-orb')!);
    expect(orbs()[1].classList.contains('expanded')).toBe(false);
    expect(document.querySelector('.wlp-sheet')).toBeNull();
    expect(document.querySelector('.wl-nebula.has-sheet')).toBeNull();

    // and the panel's own close button does the same
    fireEvent.click(orbs()[0].querySelector('.wl-orb')!);
    fireEvent.click(screen.getByLabelText('Close artist panel'));
    expect(document.querySelector('.wlp-sheet')).toBeNull();
    expect(orbs()[0].classList.contains('expanded')).toBe(false);

    // escape closes it, and so does a tap on the backdrop (tablet / phone)
    fireEvent.click(orbs()[0].querySelector('.wl-orb')!);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(document.querySelector('.wlp-sheet')).toBeNull();
    fireEvent.click(orbs()[0].querySelector('.wl-orb')!);
    fireEvent.click(document.querySelector('.wlp-sheet-scrim')!);
    expect(document.querySelector('.wlp-sheet')).toBeNull();

    // a hidden dialog the shell keeps in the page (the profile picker is one)
    // must not swallow escape: that broke it in the real app
    const parked = document.createElement('div');
    parked.setAttribute('role', 'dialog');
    parked.hidden = true;
    document.body.appendChild(parked);
    fireEvent.click(orbs()[0].querySelector('.wl-orb')!);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(document.querySelector('.wlp-sheet')).toBeNull();
    parked.remove();
    // nor one parked faded out (the track detail overlay: opacity 0, no pointer events)
    const faded = document.createElement('div');
    faded.style.opacity = '0';
    faded.style.pointerEvents = 'none';
    faded.innerHTML = '<div role="dialog" aria-modal="true"></div>';
    document.body.appendChild(faded);
    fireEvent.click(orbs()[0].querySelector('.wl-orb')!);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(document.querySelector('.wlp-sheet')).toBeNull();
    faded.remove();

    // but not while a dialog opened from the panel is the thing being closed
    fireEvent.click(orbs()[0].querySelector('.wl-orb')!);
    const dialog = document.createElement('div');
    dialog.setAttribute('role', 'dialog');
    document.body.appendChild(dialog);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(document.querySelector('.wlp-sheet')).toBeTruthy();
    dialog.remove();
  });

  it('files artists into zones by what went wrong, worst first', async () => {
    const stuck = (artist: string, reason: string) => ({
      ...albumRow(artist, `${artist} LP`, 'Song', 4),
      failure_reason: reason,
    });
    stubFetch({
      albums: [
        albumRow('Healthy', 'Fine', 'Waiting', 0),
        stuck('Nomatch', 'No matching track found'),
        stuck(
          'Clipped',
          'File integrity check failed: Incomplete audio: only ~30s actually decodes of a 234s file (13%)',
        ),
      ],
    });
    renderRoute();

    await waitFor(() => expect(document.querySelectorAll('.wlp-zone')).toHaveLength(3));
    const zones = [...document.querySelectorAll('.wlp-zone')].map((z) =>
      z.getAttribute('aria-label'),
    );
    expect(zones).toEqual(['Downloaded, then rejected', 'No match found', 'Still hunting']);

    // the panel explains the rejection in words, not the raw log line
    fireEvent.click(document.querySelector('[data-artist="Clipped"] .wl-orb')!);
    expect(screen.getByRole('note')).toHaveTextContent('Only ~30s of 3:54 actually played');
  });

  it('the name under an orb opens the panel, like the picture (#3188)', async () => {
    stubFetch();
    window._navigateToArtistFromWishlist = vi.fn();
    renderRoute();

    await waitFor(() => expect(document.querySelector('.wl-orb-label')).toBeTruthy());
    fireEvent.click(document.querySelector('.wl-orb-label')!);
    expect(document.querySelector('.wlp-sheet')).toBeTruthy();
    expect(window._navigateToArtistFromWishlist).not.toHaveBeenCalled();

    // the artist's page is one step further, in the panel
    fireEvent.click(screen.getByRole('button', { name: 'Open artist' }));
    expect(window._navigateToArtistFromWishlist).toHaveBeenCalledWith('Aphex Twin');

    fireEvent.click(document.querySelector('.wl-orb-label')!);
    expect(document.querySelector('.wlp-sheet')).toBeNull();
  });

  it('one stuck song has its reason said once, two have theirs in the rows (#3189)', async () => {
    const stuck = (name: string) => ({
      ...albumRow('Nomatch', 'Nomatch LP', name, 4),
      failure_reason: 'No matching track found',
    });
    const reason = 'None of your sources had a match yet.';
    const open = async () => {
      await waitFor(() => expect(document.querySelector('.wl-orb')).toBeTruthy());
      fireEvent.click(document.querySelector('.wl-orb')!);
    };
    stubFetch({ albums: [stuck('A Song With Quite a Long Name')] });
    const { unmount } = renderRoute();
    await open();
    const row = document.querySelector('.wlp-sheet-song')!;
    expect(row.querySelector('.wlp-sheet-track-name')).toHaveTextContent(
      /^A Song With Quite a Long Name$/,
    );
    expect(row).toHaveTextContent('4 tries');
    expect(row).not.toHaveTextContent(reason);
    expect(screen.getByRole('note')).toHaveTextContent(reason);
    unmount();

    stubFetch({ albums: [stuck('First'), stuck('Second')] });
    renderRoute();
    await open();
    const rows = [...document.querySelectorAll('.wlp-sheet-song')];
    expect(rows).toHaveLength(2);
    for (const each of rows) expect(each).toHaveTextContent(reason);
  });

  it('filters orbs by the query in the URL', async () => {
    stubFetch({
      albums: [
        albumRow('Aphex Twin', 'SAW', 'Xtal'),
        albumRow('Boards of Canada', 'MHTRTC', 'Roygbiv'),
      ],
    });
    renderRoute(['/wishlist?q=canada']);

    await waitFor(() => expect(document.querySelectorAll('.wl-orb-group')).toHaveLength(1));
    expect(screen.getAllByText('Boards of Canada').length).toBeGreaterThan(0);
    expect(screen.queryByText('Aphex Twin')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Filter wishlist')).toHaveValue('canada');
  });

  it('the failing chip narrows to artists with stuck tracks', async () => {
    stubFetch({
      albums: [
        albumRow('Aphex Twin', 'SAW', 'Xtal', 5),
        albumRow('Boards of Canada', 'MHTRTC', 'Roygbiv', 0),
      ],
    });
    renderRoute(['/wishlist?failing=true']);

    await waitFor(() => expect(document.querySelectorAll('.wl-orb-group')).toHaveLength(1));
    expect(screen.getAllByText('Aphex Twin').length).toBeGreaterThan(0);
  });

  it('removing an album or a track asks nothing, and offers Undo', async () => {
    const calls: string[] = [];
    stubFetch();
    // capture POSTs on top of the standard stub
    const base = globalThis.fetch as unknown as (
      i: RequestInfo | URL,
      init?: RequestInit,
    ) => Promise<Response>;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (i: RequestInfo | URL, init?: RequestInit) => {
        const url = i instanceof Request ? i.url : String(i);
        if (url.includes('remove-album') || url.includes('remove-track')) {
          calls.push(url);
          return res({ success: true });
        }
        return base(i, init);
      }),
    );
    window.showConfirmDialog = vi.fn(async () => true);
    window.showToast = vi.fn();
    renderRoute();

    await waitFor(() => expect(document.querySelector('.wl-orb')).toBeTruthy());
    fireEvent.click(document.querySelector('.wl-orb')!);

    fireEvent.click(screen.getByLabelText('Remove album SAW'));
    await waitFor(() => expect(calls.some((u) => u.includes('remove-album'))).toBe(true));

    fireEvent.click(screen.getByLabelText('Remove Xtal'));
    await waitFor(() => expect(calls.some((u) => u.includes('remove-track'))).toBe(true));
    expect(window.showConfirmDialog).not.toHaveBeenCalled();
    expect(window.showToast).toHaveBeenCalledWith(
      'Removed the track from the wishlist',
      'success',
      null,
      expect.objectContaining({ action: expect.objectContaining({ label: 'Undo' }) }),
    );
  });

  it('removing an album sends its artist, so a shared name stays one artist', async () => {
    // review 5 R5-X1-2: two artists' "SAW" are two cards. a bare album name
    // removed and ignore-listed both
    const posts: [string, unknown][] = [];
    stubFetch({
      albums: [
        albumRow('Aphex Twin', 'SAW', 'Xtal'),
        albumRow('Boards of Canada', 'SAW', 'Roygbiv'),
      ],
      posts,
    });
    const base = globalThis.fetch as unknown as (
      i: RequestInfo | URL,
      init?: RequestInit,
    ) => Promise<Response>;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (i: RequestInfo | URL, init?: RequestInit) => {
        const url = i instanceof Request ? i.url : String(i);
        if (url.includes('remove-album')) {
          await base(i, init).catch(() => undefined); // records the body
          return res({ success: true });
        }
        return base(i, init);
      }),
    );
    window.showConfirmDialog = vi.fn(async () => true);
    renderRoute();

    const orb = await screen.findByRole('button', { name: /^Boards of Canada,/ });
    fireEvent.click(orb);
    fireEvent.click(screen.getByLabelText('Remove album SAW'));
    await waitFor(() =>
      expect(posts).toContainEqual([
        expect.stringContaining('/api/wishlist/remove-album'),
        { album_name: 'SAW', artist_name: 'Boards of Canada' },
      ]),
    );
  });

  it('Undo keeps the album, and nothing is sent', async () => {
    const calls: string[] = [];
    stubFetch();
    const base = globalThis.fetch as unknown as (
      i: RequestInfo | URL,
      init?: RequestInit,
    ) => Promise<Response>;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (i: RequestInfo | URL, init?: RequestInit) => {
        const url = i instanceof Request ? i.url : String(i);
        if (url.includes('remove-album')) {
          calls.push(url);
          return res({ success: true });
        }
        return base(i, init);
      }),
    );
    let undo: () => void = () => {};
    window.showToast = vi.fn(
      (_m: string, _t?: string, _h?: unknown, opts?: { action?: { run?: () => void } }) => {
        undo = () => opts?.action?.run?.();
        return true;
      },
    ) as never;
    renderRoute();

    await waitFor(() => expect(document.querySelector('.wl-orb')).toBeTruthy());
    fireEvent.click(document.querySelector('.wl-orb')!);
    fireEvent.click(screen.getByLabelText('Remove album SAW'));

    await waitFor(() => expect(document.querySelector('.wl-orb')).toBeNull());
    act(() => undo());
    Reflect.deleteProperty(window, 'showToast');
    await waitFor(() => expect(document.querySelector('.wl-orb')).toBeTruthy());
    expect(calls).toEqual([]);
  });

  it('delegates the action bar and download button to the downloads.js globals', async () => {
    stubFetch();
    window.openWishlistIgnoreModal = vi.fn();
    window.cleanupWishlistOverview = vi.fn();
    window.clearEntireWishlist = vi.fn();
    window._nebulaDownload = vi.fn();
    renderRoute();

    // the three rare jobs live behind the ⋯ menu; each pick closes it
    const more = await screen.findByRole('button', { name: 'More wishlist actions' });
    for (const name of ['Ignored', 'Cleanup', 'Clear All']) {
      fireEvent.click(more);
      fireEvent.click(screen.getByRole('menuitem', { name }));
    }

    // These own module-scoped state (activeDownloadProcesses, WishlistModalState),
    // so they are invoked rather than reimplemented.
    expect(window.openWishlistIgnoreModal).toHaveBeenCalled();
    expect(window.cleanupWishlistOverview).toHaveBeenCalled();
    expect(window.clearEntireWishlist).toHaveBeenCalled();
  });

  it('downloads the whole wishlist in one click, no category step (#1822)', async () => {
    const posts: [string, unknown][] = [];
    stubFetch({ posts });
    renderRoute();

    const now = await screen.findByRole('button', { name: /Download now/ });
    await waitFor(() => expect(now).not.toBeDisabled());
    fireEvent.click(now);

    await waitFor(() =>
      expect(posts).toContainEqual([expect.stringContaining('/api/wishlist/download_missing'), {}]),
    );
    // the run shows on the page straight away
    expect(await screen.findByRole('status')).toBeTruthy();
    expect(screen.getByRole('button', { name: /Downloading/ })).toBeDisabled();
  });

  it('keeps the album / single split behind the arrow', async () => {
    const posts: [string, unknown][] = [];
    stubFetch({ posts });
    renderRoute();

    const arrow = await screen.findByRole('button', { name: 'Choose what to download' });
    await waitFor(() => expect(arrow).not.toBeDisabled());
    fireEvent.click(arrow);
    fireEvent.click(screen.getByRole('menuitem', { name: /Albums & EPs only/ }));

    await waitFor(() =>
      expect(posts).toContainEqual([
        expect.stringContaining('/api/wishlist/download_missing'),
        { category: 'albums' },
      ]),
    );
  });

  it('follows a running batch, opens its details and stops the whole run', async () => {
    const posts: [string, unknown][] = [];
    stubFetch({
      posts,
      run: {
        batchId: 'auto-1',
        status: {
          phase: 'downloading',
          tasks: [{ status: 'completed' }, { status: 'failed' }, { status: 'downloading' }],
        },
      },
    });
    window._nebulaDownload = vi.fn();
    window.showConfirmDialog = vi.fn(async () => true);
    renderRoute();

    expect(await screen.findByText('Downloading 3 tracks · 1 done · 1 failed')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'View details' }));
    expect(window._nebulaDownload).toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    await waitFor(() =>
      expect(posts.map(([url]) => url)).toContainEqual(
        expect.stringContaining('/api/playlists/auto-1/cancel_batch'),
      ),
    );
  });

  it('hands the countdown to downloads.js with the cycle and remaining seconds', async () => {
    stubFetch();
    window.startWishlistCountdownTimer = vi.fn();
    renderRoute();

    await waitFor(() =>
      expect(window.startWishlistCountdownTimer).toHaveBeenCalledWith('albums', 600),
    );
    // and renders the element that helper writes into
    expect(document.getElementById('wishlist-next-auto-timer')).toBeTruthy();
  });

  it('renders the ids the vanilla download dialog reads its counts from', async () => {
    stubFetch({ albums: [albumRow('A', 'X', 'a1')], singles: [] });
    renderRoute();

    await waitFor(() => expect(document.getElementById('wishlist-stat-albums')).toBeTruthy());
    expect(document.getElementById('wishlist-stat-albums')?.textContent).toBe('1');
    expect(document.getElementById('wishlist-stat-singles')?.textContent).toBe('0');
  });

  it('marks the field and orbs as processing while a run is in flight', async () => {
    stubFetch({ processing: true });
    renderRoute();

    await waitFor(() =>
      expect(document.querySelector('.wl-nebula-field.nebula-processing')).toBeTruthy(),
    );
    expect(document.querySelector('.wl-orb-group.orb-processing')).toBeTruthy();
  });

  it('does not mark processing when nothing is running', async () => {
    stubFetch({ processing: false });
    renderRoute();

    await waitFor(() => expect(document.querySelector('.wl-orb-group')).toBeTruthy());
    expect(document.querySelector('.nebula-processing')).toBeNull();
    expect(document.querySelector('.orb-processing')).toBeNull();
  });

  it('refreshes when vanilla code announces a wishlist change', async () => {
    // Cleanup / Clear All run in downloads.js and change the wishlist under the
    // page. Without this the orbs keep showing removed tracks until you
    // navigate away and back.
    const calls: string[] = [];
    const albums = [albumRow('Aphex Twin', 'SAW', 'Xtal')];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (i: RequestInfo | URL) => {
        const url = i instanceof Request ? i.url : String(i);
        calls.push(url);
        if (url.includes('/api/audiobook-routes/check')) return routedAnswer(i, []);
        if (url.includes('/api/wishlist/stats'))
          return res({ total: 1, albums: 1, singles: 0, next_run_in_seconds: 600 });
        if (url.includes('/api/wishlist/cycle')) return res({ cycle: 'albums' });
        if (url.includes('category=albums')) return res({ tracks: albums, artist_images: {} });
        if (url.includes('category=singles')) return res({ tracks: [], artist_images: {} });
        if (url.includes('/api/active-processes')) return res({ active_processes: [] });
        if (url.includes('/api/watchlist/artists')) return res({ success: true, artists: [] });
        throw new Error(`unexpected fetch: ${url}`);
      }),
    );
    renderRoute();

    await waitFor(() => expect(document.querySelector('.wl-orb-group')).toBeTruthy());
    const before = calls.filter((u) => u.includes('category=albums')).length;

    act(() => {
      window.dispatchEvent(new CustomEvent('ss:wishlist-changed'));
    });

    await waitFor(() => {
      expect(calls.filter((u) => u.includes('category=albums')).length).toBeGreaterThan(before);
    });
  });

  it('gives the audiobook tab the same premier presentation as music', async () => {
    stubFetch();
    // The shared stub doesn't know the audiobook wishlist endpoint; wrap it
    // so the hero renders with real counts, not just its empty shell.
    const base = globalThis.fetch as unknown as (
      i: RequestInfo | URL,
      init?: RequestInit,
    ) => Promise<Response>;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (i: RequestInfo | URL, init?: RequestInit) => {
        const url = i instanceof Request ? i.url : String(i);
        if (url.includes('/api/audiobooks/wishlist'))
          return res({
            success: true,
            items: [],
            counts: {
              total: 3,
              wanted: 1,
              searching: 0,
              grabbed: 1,
              done: 1,
              failed: 1,
              cancelled: 0,
            },
            worker: {
              retry_after_seconds: 21600,
              batch_size: 5,
              action_type: 'audiobook_process_wishlist',
              automation_name: 'Auto-Process Audiobook Wishlist',
            },
          });
        return base(i, init);
      }),
    );
    renderRoute(['/wishlist?media=audiobooks']);

    // Same wlp hero as the music tab, not the legacy header.
    await waitFor(() => expect(document.querySelector('.wlp-hero')).toBeInTheDocument());
    expect(document.querySelector('.wishlist-page-title')).not.toBeInTheDocument();
    // The hero is wired to the live counts: stats strip + automation card.
    await waitFor(() =>
      expect(document.querySelector('.wlp-stats')?.textContent).toContain('Not Found Yet'),
    );
    expect(document.querySelector('.wlp-stats')?.textContent).toContain('In Library');
    expect(document.querySelector('.wlp-nextrun')?.textContent).toContain(
      'Auto-Process Audiobook Wishlist',
    );
    // A failed title raises the triage banner, like failing tracks do on music.
    expect(screen.getByRole('alert')).toHaveTextContent('1 title not found yet');
    // Its Clear All action is still there.
    expect(screen.getByRole('button', { name: 'Clear All' })).toBeInTheDocument();
  });

  describe('artists filed as audiobooks', () => {
    const albums = [
      albumRow('Aphex Twin', 'SAW', 'Xtal'),
      albumRow('Aphex Twin', 'SAW', 'Ageispolis'),
      albumRow('Bobby & Max', 'Folge 93', 'Teil 1'),
      albumRow('Bobby & Max', 'Folge 93', 'Teil 2'),
      albumRow('Bobby & Max', 'Folge 93', 'Teil 3'),
    ];

    it('leaves them out of the music tab and its counts', async () => {
      stubFetch({ albums, routed: ['Bobby & Max'] });
      renderRoute();

      await waitFor(() => expect(screen.getAllByText('Aphex Twin').length).toBeGreaterThan(0));
      await waitFor(() =>
        expect(document.querySelector('.wishlist-page-count')?.textContent).toBe('2 tracks'),
      );
      expect(screen.queryByText('Bobby & Max')).not.toBeInTheDocument();
      expect(document.querySelectorAll('.wl-orb-group')).toHaveLength(1);
      expect(document.getElementById('wishlist-stat-albums')?.textContent).toBe('2');
    });

    it('lists them under the audiobook tab instead', async () => {
      stubFetch({ albums, routed: ['Bobby & Max'] });
      const base = globalThis.fetch as unknown as (i: RequestInfo | URL) => Promise<Response>;
      vi.stubGlobal(
        'fetch',
        vi.fn(async (i: RequestInfo | URL) => {
          const url = i instanceof Request ? i.url : String(i);
          if (url.includes('/api/audiobooks/wishlist')) {
            return res({ success: true, items: [], counts: {}, worker: {} });
          }
          return base(i);
        }),
      );
      renderRoute(['/wishlist?media=audiobooks']);

      const section = await waitFor(() => {
        const found = document.querySelector('.wlp-routed');
        expect(found).toBeInTheDocument();
        return found as HTMLElement;
      });
      expect(section.textContent).toContain('Bobby & Max');
      expect(section.textContent).toContain('3 tracks');
      expect(section.textContent).not.toContain('Aphex Twin');
    });

    it('"Search now" on the audiobook tab also sends them to downloads', async () => {
      const bulkCalls: { action: string; ids: string[] }[] = [];
      let passes = 0;
      stubFetch({ albums, routed: ['Bobby & Max'] });
      const base = globalThis.fetch as unknown as (i: RequestInfo | URL) => Promise<Response>;
      vi.stubGlobal(
        'fetch',
        vi.fn(async (i: RequestInfo | URL) => {
          const url = i instanceof Request ? i.url : String(i);
          if (url.includes('/api/audiobooks/wishlist/search')) {
            passes += 1;
            return res({ success: true, summary: { checked: 0, grabbed: 0 } });
          }
          if (url.includes('/api/audiobooks/wishlist')) {
            return res({ success: true, items: [], counts: {}, worker: {} });
          }
          if (url.includes('wishlist/bulk')) {
            const body = (await (i as Request).json()) as { action: string; track_ids: string[] };
            bulkCalls.push({ action: body.action, ids: body.track_ids });
            return res({
              success: true,
              results: body.track_ids.map((id) => ({ id, ok: true, message: 'Queued' })),
            });
          }
          return base(i);
        }),
      );
      renderRoute(['/wishlist?media=audiobooks']);
      await waitFor(() => expect(document.querySelector('.wlp-routed')).toBeInTheDocument());

      fireEvent.click(screen.getByRole('button', { name: 'Search now' }));

      await waitFor(() => expect(bulkCalls).toHaveLength(1));
      // the audiobook pass still runs, and ONLY the audio plays are grabbed
      expect(passes).toBe(1);
      expect(bulkCalls[0].action).toBe('grab');
      expect(bulkCalls[0].ids).toEqual([
        'Bobby & Max-Folge 93-Teil 1',
        'Bobby & Max-Folge 93-Teil 2',
        'Bobby & Max-Folge 93-Teil 3',
      ]);
      await waitFor(() =>
        expect(document.body.textContent).toContain('Sent 3 of 3 tracks from the music search'),
      );
    });

    it('shows no audiobook section when no artist is filed there', async () => {
      stubFetch({ albums, routed: [] });
      renderRoute(['/wishlist?media=audiobooks']);
      await waitFor(() => expect(document.querySelector('.wlp-hero')).toBeInTheDocument());
      expect(document.querySelector('.wlp-routed')).not.toBeInTheDocument();
    });
  });

  it('redirects away when the profile may not see the wishlist', async () => {
    stubFetch();
    window.SoulSyncWebShellBridge = createShellBridge({ isPageAllowed: (p) => p !== 'wishlist' });
    const { history } = renderRoute();
    await waitFor(() => expect(history.location.pathname).not.toBe('/wishlist'));
  });

  it('offers a one-click retry for every stuck track from the triage banner', async () => {
    const bulkCalls: { action: string; ids: string[] }[] = [];
    stubFetch({
      albums: [
        albumRow('Aphex Twin', 'SAW', 'Xtal', 5),
        albumRow('Boards of Canada', 'MHTRTC', 'Roygbiv', 0),
      ],
    });
    const base = globalThis.fetch as unknown as (
      i: RequestInfo | URL,
      init?: RequestInit,
    ) => Promise<Response>;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (i: RequestInfo | URL, init?: RequestInit) => {
        const url = i instanceof Request ? i.url : String(i);
        if (url.includes('wishlist/bulk')) {
          // ky POSTs a Request object; the JSON body lives on it, not init.
          const body = (await (i as Request).json()) as {
            action: string;
            track_ids: string[];
          };
          bulkCalls.push({ action: body.action, ids: body.track_ids });
          return res({
            success: true,
            results: body.track_ids.map((id) => ({ id, ok: true, message: 'Retrying' })),
          });
        }
        return base(i, init);
      }),
    );
    renderRoute();

    // The banner names the stuck count…
    await waitFor(() => expect(screen.getByText('Retry all now')).toBeInTheDocument());
    expect(screen.getByRole('alert')).toHaveTextContent('1 track keeps failing');

    fireEvent.click(screen.getByText('Retry all now'));
    // …and searches ONLY for the stuck track, not the healthy one: its clock
    // goes back, then it is queued. clearing the clock alone started nothing
    await waitFor(() => expect(bulkCalls).toHaveLength(2));
    expect(bulkCalls).toEqual([
      { action: 'retry', ids: ['Aphex Twin-SAW-Xtal'] },
      { action: 'grab', ids: ['Aphex Twin-SAW-Xtal'] },
    ]);
    // the only zone with stuck tracks doesn't repeat the banner's button
    expect(document.querySelector('.wlp-zone-retry')).toBeNull();
  });

  it('a zone retries only its own stuck tracks, the panel only its artist', async () => {
    const bulkCalls: { action: string; ids: string[] }[] = [];
    stubFetch({
      albums: [
        { ...albumRow('Lost One', 'A', 'x', 4), failure_reason: 'No matching track found' },
        { ...albumRow('Lost Two', 'B', 'y', 5), failure_reason: 'No matching track found' },
        {
          ...albumRow('Bad File', 'C', 'z', 4),
          failure_reason: 'AcoustID verification failed: Audio mismatch',
        },
        albumRow('Calm', 'D', 'w', 0),
      ],
    });
    const base = globalThis.fetch as unknown as (
      i: RequestInfo | URL,
      init?: RequestInit,
    ) => Promise<Response>;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (i: RequestInfo | URL, init?: RequestInit) => {
        const url = i instanceof Request ? i.url : String(i);
        if (url.includes('wishlist/bulk')) {
          const body = (await (i as Request).json()) as { action: string; track_ids: string[] };
          bulkCalls.push({ action: body.action, ids: body.track_ids });
          return res({
            success: true,
            results: body.track_ids.map((id) => ({ id, ok: true, message: 'Retrying' })),
          });
        }
        return base(i, init);
      }),
    );
    renderRoute();

    await waitFor(() => expect(screen.getByText('Retry all 2')).toBeInTheDocument());
    // the healthy zone has nothing to retry
    expect(document.querySelector('.wlp-zone--hunting .wlp-zone-retry')).toBeNull();

    fireEvent.click(screen.getByText('Retry all 2'));
    await waitFor(() => expect(bulkCalls).toHaveLength(2));
    expect(bulkCalls).toEqual([
      { action: 'retry', ids: ['Lost One-A-x', 'Lost Two-B-y'] },
      { action: 'grab', ids: ['Lost One-A-x', 'Lost Two-B-y'] },
    ]);

    fireEvent.click(document.querySelector('[data-artist="Bad File"] .wl-orb')!);
    const panel = screen.getByRole('complementary', { name: 'Bad File on the wishlist' });
    fireEvent.click(within(panel).getByText('Retry now'));
    await waitFor(() => expect(bulkCalls).toHaveLength(4));
    expect(bulkCalls.slice(2)).toEqual([
      { action: 'retry', ids: ['Bad File-C-z'] },
      { action: 'grab', ids: ['Bad File-C-z'] },
    ]);
  });

  it('the list view splits into the same zones', async () => {
    window.localStorage.setItem('wishlistView', 'list');
    stubFetch({
      albums: [
        { ...albumRow('Lost One', 'A', 'x', 4), failure_reason: 'No matching track found' },
        albumRow('Calm', 'D', 'w', 0),
      ],
    });
    try {
      renderRoute();

      await waitFor(() => expect(document.querySelectorAll('.wl-list-zone')).toHaveLength(2));
      expect(
        [...document.querySelectorAll('.wl-list-zone .wlp-zone-title')].map((z) => z.textContent),
      ).toEqual(['No match found', 'Still hunting']);
    } finally {
      window.localStorage.removeItem('wishlistView');
    }
  });

  it('grabs a whole artist and a single album from the artist panel', async () => {
    const bulkCalls: { action: string; ids: string[] }[] = [];
    stubFetch({
      albums: [albumRow('Aphex Twin', 'SAW', 'Xtal'), albumRow('Aphex Twin', 'SAW', 'Ageispolis')],
    });
    const base = globalThis.fetch as unknown as (
      i: RequestInfo | URL,
      init?: RequestInit,
    ) => Promise<Response>;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (i: RequestInfo | URL, init?: RequestInit) => {
        const url = i instanceof Request ? i.url : String(i);
        if (url.includes('wishlist/bulk')) {
          // ky POSTs a Request object; the JSON body lives on it, not init.
          const body = (await (i as Request).json()) as {
            action: string;
            track_ids: string[];
          };
          bulkCalls.push({ action: body.action, ids: body.track_ids });
          return res({
            success: true,
            results: body.track_ids.map((id) => ({ id, ok: true, message: 'Queued' })),
          });
        }
        return base(i, init);
      }),
    );
    renderRoute();

    await waitFor(() => expect(document.querySelector('.wl-orb')).toBeTruthy());
    fireEvent.click(document.querySelector('.wl-orb')!);

    // Fan header: one click queues the artist's whole wishlist share.
    fireEvent.click(screen.getByLabelText('Download all tracks by Aphex Twin now'));
    await waitFor(() => expect(bulkCalls).toHaveLength(1));
    expect(bulkCalls[0]).toEqual({
      action: 'grab',
      ids: ['Aphex Twin-SAW-Xtal', 'Aphex Twin-SAW-Ageispolis'],
    });

    // Album tile: grab just that album.
    fireEvent.click(screen.getByLabelText('Download album SAW now'));
    await waitFor(() => expect(bulkCalls).toHaveLength(2));
    expect(bulkCalls[1].action).toBe('grab');
    expect(bulkCalls[1].ids).toHaveLength(2);
  });

  it('removes a whole artist by exact track id, never by album name', async () => {
    const bulkCalls: { action: string; ids: string[] }[] = [];
    stubFetch({
      albums: [albumRow('Aphex Twin', 'SAW', 'Xtal'), albumRow('Aphex Twin', 'SAW', 'Ageispolis')],
    });
    const base = globalThis.fetch as unknown as (
      i: RequestInfo | URL,
      init?: RequestInit,
    ) => Promise<Response>;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (i: RequestInfo | URL, init?: RequestInit) => {
        const url = i instanceof Request ? i.url : String(i);
        if (url.includes('wishlist/bulk')) {
          // ky POSTs a Request object; the JSON body lives on it, not init.
          const body = (await (i as Request).json()) as {
            action: string;
            track_ids: string[];
          };
          bulkCalls.push({ action: body.action, ids: body.track_ids });
          return res({
            success: true,
            results: body.track_ids.map((id) => ({ id, ok: true, message: 'Skipped' })),
          });
        }
        // The name-based album endpoint must NOT be touched: it matches by
        // album title across the whole wishlist, so a shared title would
        // nuke another artist's tracks.
        if (url.includes('remove-album')) {
          throw new Error('remove-album must not be used for artist removal');
        }
        return base(i, init);
      }),
    );
    window.showConfirmDialog = vi.fn(async () => true);
    renderRoute();

    await waitFor(() => expect(document.querySelector('.wl-orb')).toBeTruthy());
    fireEvent.click(document.querySelector('.wl-orb')!);
    fireEvent.click(screen.getByLabelText('Remove Aphex Twin from the wishlist'));

    await waitFor(() => expect(bulkCalls).toHaveLength(1));
    // Exact ids, one call — no per-album name matching.
    expect(bulkCalls[0]).toEqual({
      action: 'skip',
      ids: ['Aphex Twin-SAW-Xtal', 'Aphex Twin-SAW-Ageispolis'],
    });
  });

  it('sorts the nebula without touching the list sort', async () => {
    stubFetch({
      albums: [
        albumRow('Boards of Canada', 'MHTRTC', 'Roygbiv'),
        albumRow('Aphex Twin', 'SAW', 'Xtal'),
      ],
    });
    renderRoute();

    await waitFor(() => expect(document.querySelectorAll('.wl-orb-group')).toHaveLength(2));
    const names = () =>
      [...document.querySelectorAll('.wl-orb-group')].map(
        (o) => o.getAttribute('data-artist') ?? '',
      );
    // Both hold one track: busiest-first keeps API order.
    expect(names()).toEqual(['Boards of Canada', 'Aphex Twin']);

    fireEvent.change(screen.getByLabelText('Sort nebula'), { target: { value: 'name' } });
    expect(names()).toEqual(['Aphex Twin', 'Boards of Canada']);
  });
});

describe('wishlist route survives a backend outage', () => {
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

    const { router } = renderRoute(['/wishlist']);

    // Positive proof the PAGE component mounted — useReactPageShell calls this
    // on mount, so it cannot pass while the error component is showing instead.
    await waitFor(() =>
      expect(window.SoulSyncWebShellBridge!.showReactHost).toHaveBeenCalledWith('wishlist'),
    );
    expect(screen.queryByText('Something went wrong')).toBeNull();
    expect(router.state.location.pathname).toBe('/wishlist');
  });

  describe('a big wishlist loads honestly (#2689, #2690)', () => {
    it('never says empty when the stats read fails: the tracks are the truth', async () => {
      stubFetch({ statsFail: true, albums: [albumRow('Aphex Twin', 'SAW', 'Xtal')] });
      renderRoute();
      expect((await screen.findAllByText('Aphex Twin')).length).toBeGreaterThan(0);
      expect(screen.queryByText('Your wishlist is empty')).toBeNull();
    });

    it('says the wishlist did not load, and tries again, instead of "empty"', async () => {
      stubFetch({ tracksFail: true });
      renderRoute();
      expect(await screen.findByText('Your wishlist didn’t load')).toBeTruthy();
      expect(screen.queryByText('Your wishlist is empty')).toBeNull();
      stubFetch({});
      fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
      expect((await screen.findAllByText('Aphex Twin')).length).toBeGreaterThan(0);
    });

    it('still says empty when it truly is', async () => {
      stubFetch({ albums: [], singles: [] });
      renderRoute();
      expect(await screen.findByText('Your wishlist is empty')).toBeTruthy();
    });

    it('asks for the compact tracks, without the artist photo map', async () => {
      const trackReads: string[] = [];
      stubFetch({ trackReads });
      renderRoute();
      await screen.findAllByText('Aphex Twin');
      expect(trackReads.length).toBeGreaterThanOrEqual(2);
      for (const url of trackReads) {
        expect(url).toContain('view=compact');
        expect(url).toContain('images=0');
      }
    });

    it('draws the list without waiting on the stats (#2649)', async () => {
      stubFetch({ statsHang: true });
      renderRoute();
      expect((await screen.findAllByText('Aphex Twin')).length).toBeGreaterThan(0);
    });

    it('reads a big category a page at a time, the next once the last answered', async () => {
      const trackReads: string[] = [];
      const albums = Array.from({ length: 2000 }, (_, i) => albumRow('Aphex Twin', 'SAW', `t${i}`));
      albums.push(albumRow('Burial', 'Untrue', 'Archangel'));
      stubFetch({ trackReads, albums });
      renderRoute();
      // Burial is only on the second page
      expect((await screen.findAllByText('Burial')).length).toBeGreaterThan(0);
      const albumReads = trackReads.filter((u) => u.includes('category=albums'));
      expect(albumReads).toHaveLength(2);
      expect(albumReads[0]).toContain('offset=0');
      expect(albumReads[0]).toContain('limit=2000');
      expect(albumReads[1]).toContain('offset=2000');
    });

    it('a refresh joins the read already going instead of asking again', async () => {
      const trackReads: string[] = [];
      const holdAlbums: { hold?: Promise<void> } = {};
      stubFetch({ trackReads, holdAlbums });
      renderRoute();
      expect((await screen.findAllByText('Aphex Twin')).length).toBeGreaterThan(0);
      const albumReads = () => trackReads.filter((u) => u.includes('category=albums')).length;
      const first = albumReads();
      // a refresh whose read the server is slow to answer, then another
      // (a run lands a track every few seconds): the second joins the first
      let release = () => {};
      holdAlbums.hold = new Promise<void>((resolve) => {
        release = resolve;
      });
      act(() => {
        window.dispatchEvent(new CustomEvent('ss:wishlist-changed'));
      });
      await waitFor(() => expect(albumReads()).toBe(first + 1));
      act(() => {
        window.dispatchEvent(new CustomEvent('ss:wishlist-changed'));
      });
      await new Promise((r) => setTimeout(r, 50));
      expect(albumReads()).toBe(first + 1);
      holdAlbums.hold = undefined;
      release();
      expect((await screen.findAllByText('Aphex Twin')).length).toBeGreaterThan(0);
    });

    it('fetches the artists’ photos on their own, for the artists on screen', async () => {
      const posts: [string, unknown][] = [];
      stubFetch({
        posts,
        albums: [albumRow('Aphex Twin', 'SAW', 'Xtal'), albumRow('Burial', 'Untrue', 'Archangel')],
        artistImages: { Burial: 'burial.jpg' },
      });
      renderRoute();
      await screen.findAllByText('Burial');
      await waitFor(() => expect(document.querySelector('img[src="burial.jpg"]')).not.toBeNull());
      // the photo request isn't one of the page's actions
      expect(posts.some(([url]) => url.includes('artist-images'))).toBe(false);
    });
  });
});
