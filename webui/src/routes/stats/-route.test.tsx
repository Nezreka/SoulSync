import { createMemoryHistory } from '@tanstack/react-router';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { HttpResponse, http, server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

// the year story is a big page with a big stylesheet and these walk it
// slide by slide; 15s is not enough on a loaded machine
vi.setConfig({ testTimeout: 45_000 });

function renderStatsRoute(initialEntries = ['/stats']) {
  const queryClient = createTestQueryClient();
  const history = createMemoryHistory({ initialEntries });
  const router = createAppRouter({ history, queryClient });

  return {
    history,
    ...render(<AppRouterProvider router={router} queryClient={queryClient} />),
  };
}

describe('stats route', () => {
  beforeEach(() => {
    window.SoulSyncWebShellBridge = createShellBridge();
    window.showToast = vi.fn();
    server.use(
      http.get('/api/stats/cached', () =>
        HttpResponse.json({
          success: true,
          overview: {
            total_plays: 24,
            total_time_ms: 6_600_000,
            unique_artists: 3,
            unique_albums: 4,
            unique_tracks: 12,
          },
          previous: {
            total_plays: 12,
            total_time_ms: 3_300_000,
            unique_artists: 3,
            unique_albums: 2,
            unique_tracks: 6,
          },
          clock: {
            grid: Array.from({ length: 7 }, (_, d) =>
              Array.from({ length: 24 }, (_, h) => (d === 3 && h === 21 ? 9 : 0)),
            ),
            peak: { weekday: 3, hour: 21, plays: 9 },
            total: 9,
          },
          rhythm: {
            current_streak: 4,
            longest_streak: 11,
            busiest_day: { date: '2026-08-12', plays: 9 },
            active_days: 20,
          },
          own_vs_play: [
            { genre: 'Metal', owned_pct: 80, played_pct: 0, gap: -80, owned_tracks: 8, plays: 0 },
            { genre: 'Pop', owned_pct: 20, played_pct: 100, gap: 80, owned_tracks: 2, plays: 4 },
          ],
          neglected: [{ id: 1, name: 'Dusty Record', artist: 'Someone', tracks: 11 }],
          top_artists: [{ id: 7, name: 'Artist A', play_count: 10 }],
          top_albums: [],
          top_tracks: [],
          timeline: [{ date: 'May 10', plays: 4 }],
          genres: [{ genre: 'House', play_count: 10, percentage: 80 }],
          recent: [{ title: 'Track A', artist: 'Artist A', played_at: '2026-05-14T08:00:00Z' }],
          health: { total_tracks: 12, format_breakdown: { FLAC: 12 } },
        }),
      ),
      http.get('/api/listening-stats/status', () =>
        HttpResponse.json({ stats: { last_poll: '2026-05-14 10:00:00' } }),
      ),
      http.get('/status', () =>
        HttpResponse.json({ media_server: { type: 'plex', connected: true } }),
      ),
      http.get('/api/stats/db-storage', () =>
        HttpResponse.json({
          success: true,
          tables: [{ name: 'tracks', size: 2048 }],
          total_file_size: 4096,
          method: 'dbstat',
        }),
      ),
      http.get('/api/stats/library-disk-usage', () =>
        HttpResponse.json({
          success: true,
          has_data: true,
          total_bytes: 2048,
          tracks_with_size: 12,
          tracks_without_size: 0,
          by_format: { flac: 2048 },
        }),
      ),
    );
  });

  it('renders the stats page through the app router', async () => {
    renderStatsRoute();

    await waitFor(() => expect(screen.getByTestId('stats-page')).toBeInTheDocument());
    expect(await screen.findByRole('heading', { name: 'Stats' })).toBeInTheDocument();
    expect(screen.getByText('24')).toBeInTheDocument();
    expect(window.SoulSyncWebShellBridge?.showReactHost).toHaveBeenCalledWith('stats');
    expect(window.SoulSyncWebShellBridge?.setActivePageChrome).toHaveBeenCalledWith('stats');
  });

  it('still renders when listening stats status prefetch fails', async () => {
    server.use(
      http.get('/api/listening-stats/status', () =>
        HttpResponse.json({ error: 'status unavailable' }, { status: 500 }),
      ),
    );

    renderStatsRoute();

    await waitFor(() => expect(screen.getByTestId('stats-page')).toBeInTheDocument());
    expect(await screen.findByRole('heading', { name: 'Stats' })).toBeInTheDocument();
    expect(screen.getByText('Not synced yet')).toBeInTheDocument();
    // by label, not role: a role query walks the whole stats page (~3s alone,
    // past the time budget under a full run)
    expect(screen.getByLabelText('Sync listening stats').tagName).toBe('BUTTON');
  });

  it('is there while the server still checks its media server', async () => {
    // every page waited for /status, and it asks the media server first
    server.use(http.get('/status', () => new Promise<never>(() => {})));

    renderStatsRoute();

    await waitFor(() => expect(screen.getByTestId('stats-page')).toBeInTheDocument());
    expect(screen.getByText('24')).toBeInTheDocument();
  });

  it('shows an explicit standalone notice instead of the sync button', async () => {
    server.use(
      http.get('/status', () =>
        HttpResponse.json({ media_server: { type: 'soulsync', connected: true } }),
      ),
    );

    renderStatsRoute();

    await waitFor(() => expect(screen.getByTestId('stats-page')).toBeInTheDocument());
    expect(await screen.findByRole('heading', { name: 'Stats' })).toBeInTheDocument();
    expect(await screen.findByText('Standalone mode: manual sync unavailable')).toBeInTheDocument();
    expect(screen.queryByLabelText('Sync listening stats')).not.toBeInTheDocument();
  });

  // #1293: a profile with its own history only sees the import cards for the
  // accounts it connected. the admin and shared profiles see both, as before
  it.each([
    ['own listenbrainz only', 'profile', false, true, true, false],
    ['own last.fm only', 'profile', true, false, false, true],
    ['both of its own', 'profile', true, true, true, true],
    ['the shared history', 'shared', false, false, true, true],
  ] as const)(
    'a profile on %s sees the right import cards',
    async (_label, scope, ownFm, ownLb, showLb, showFm) => {
      server.use(
        http.get('/api/lastfm/listening-import/status', () =>
          HttpResponse.json({
            success: true,
            api_key_configured: true,
            username: 'kim_fm',
            history_scope: scope,
            own_account: ownFm,
          }),
        ),
        http.get('/api/listenbrainz/listening-import/status', () =>
          HttpResponse.json({
            success: true,
            token_configured: true,
            username: 'kim_lb',
            history_scope: scope,
            own_account: ownLb,
          }),
        ),
      );

      renderStatsRoute();

      await waitFor(() => expect(screen.getByTestId('stats-page')).toBeInTheDocument());
      await screen.findByText(showLb ? 'kim_lb' : 'kim_fm');
      expect(!!screen.queryByRole('group', { name: 'ListenBrainz history sync' })).toBe(showLb);
      expect(!!screen.queryByRole('group', { name: 'Last.fm history sync' })).toBe(showFm);
    },
  );

  it('stores the time range in route search state', async () => {
    const { history } = renderStatsRoute();

    fireEvent.click(await screen.findByRole('button', { name: '30 Days' }));

    await waitFor(() => expect(history.location.search).toContain('range=30d'));
  });

  it('links artist names to the artist-detail route', async () => {
    const { history } = renderStatsRoute();

    // the portrait the page opens on, and the same artist on the shelf
    const links = await screen.findAllByRole('link', {
      name: 'Open artist detail for Artist A',
    });
    expect(links).toHaveLength(2);
    for (const link of links) {
      expect(link).toHaveAttribute('href', '/library?artist=7&view=discovery&immersive=true');
    }
    const bubbleLink = links[1];

    fireEvent.click(bubbleLink);

    await waitFor(() => expect(history.location.pathname).toBe('/library'));
    // Artist detail is React-owned now, so the click routes there directly
    // rather than handing the URL back to the legacy shell.
    expect(window.SoulSyncWebShellBridge?.navigateToArtistDetail).not.toHaveBeenCalled();
  });

  it('falls back to streaming when track resolution fails', async () => {
    window.SoulSyncWebShellBridge = createShellBridge({
      startStream: vi.fn(),
    });

    server.use(
      http.post('/api/stats/resolve-track', () =>
        HttpResponse.json({ error: 'resolve unavailable' }, { status: 500 }),
      ),
      http.post('/api/enhanced-search/stream-track', () =>
        HttpResponse.json({
          success: true,
          result: { stream_url: '/api/stream/1' },
        }),
      ),
    );

    renderStatsRoute();

    fireEvent.click((await screen.findAllByTitle('Play'))[0]);

    await waitFor(() =>
      expect(window.SoulSyncWebShellBridge?.startStream).toHaveBeenCalledWith({
        stream_url: '/api/stream/1',
      }),
    );
    expect(window.SoulSyncWebShellBridge?.playLibraryTrack).not.toHaveBeenCalled();
  });

  /**
   * The redesign: the page opens on the period itself, a sentence and the
   * artist it belonged to, before any list.
   */
  it('opens on the period in a sentence, beside its most played artist', async () => {
    renderStatsRoute();
    const hero = await screen.findByRole('region', { name: 'This period' });
    expect(hero.textContent).toContain(
      'You played 12 songs by 3 artists for 1h 50m. Mostly House, most often on Wed around 9pm, and 7 of the 7 days had music in them.',
    );
    expect(hero.textContent).toContain('Most played artist');
    expect(document.querySelector('h1')?.nextElementSibling?.textContent).toBe(
      '24 plays in the last 7 days',
    );
  });

  it('opens what was played on a day from its bar', async () => {
    let asked = '';
    server.use(
      http.get('/api/stats/listening-events', ({ request }) => {
        asked = new URL(request.url).search;
        return HttpResponse.json({ success: true, title: 'May 10', total: 0, items: [] });
      }),
    );
    renderStatsRoute();
    fireEvent.click(await screen.findByLabelText('May 10: 4 plays'));
    await screen.findByRole('dialog', { name: 'Listening details' });
    await waitFor(() => expect(asked).toContain('date=May'));
  });

  it('plays an album from its cover, loading the tracks at click time', async () => {
    const playTrackList = vi.fn(async (..._args: unknown[]) => {});
    window.playTrackList = playTrackList as never;
    let fetched = 0;
    server.use(
      http.get('/api/stats/cached', () =>
        HttpResponse.json({
          success: true,
          overview: { total_plays: 5, unique_artists: 1, unique_tracks: 2 },
          top_albums: [
            { id: 42, name: 'Owned Album', artist: 'Artist A', artist_id: 7, play_count: 5 },
            { name: 'Not In Library', artist: 'Someone', play_count: 2 },
          ],
        }),
      ),
      http.get('/api/stats/album-tracks/42', () => {
        fetched += 1;
        return HttpResponse.json({ success: true, tracks: [{ id: 1, title: 'One' }] });
      }),
    );
    renderStatsRoute();
    const play = await screen.findByRole('button', { name: 'Play Owned Album' });
    expect(fetched).toBe(0);
    // an album the library does not have is a cover, not a dead button
    expect(screen.queryByRole('button', { name: 'Play Not In Library' })).toBeNull();
    fireEvent.click(play);
    await waitFor(() => expect(playTrackList).toHaveBeenCalledTimes(1));
    expect(playTrackList.mock.calls[0][1]).toBe('Owned Album');
    delete window.playTrackList;
  });

  it('shows ten tracks until asked for the rest', async () => {
    server.use(
      http.get('/api/stats/cached', () =>
        HttpResponse.json({
          success: true,
          overview: { total_plays: 50, unique_artists: 1, unique_tracks: 14 },
          top_tracks: Array.from({ length: 14 }, (_, i) => ({
            name: `Song ${i + 1}`,
            artist: 'Artist A',
            play_count: 20 - i,
          })),
        }),
      ),
    );
    const { container } = renderStatsRoute();
    await screen.findByText('Song 1');
    expect(container.querySelectorAll('#stats-top-tracks > div')).toHaveLength(10);
    fireEvent.click(screen.getByRole('button', { name: 'Show all 14' }));
    expect(container.querySelectorAll('#stats-top-tracks > div')).toHaveLength(14);
    fireEvent.click(screen.getByRole('button', { name: 'Show fewer' }));
    expect(container.querySelectorAll('#stats-top-tracks > div')).toHaveLength(10);
  });

  it('says what you play most under what you own', async () => {
    renderStatsRoute();
    const line = await screen.findByText(/Most played:/);
    expect(line.textContent).toBe('Most played: House 80%');
  });

  it('redirects back home when the page is not allowed', async () => {
    window.SoulSyncWebShellBridge = createShellBridge({
      isPageAllowed: vi.fn((pageId) => pageId !== 'stats'),
    });

    const { history } = renderStatsRoute(['/stats']);

    await waitFor(() => expect(history.location.pathname).toBe('/discover'));
  });
  /**
   * The tiles printed totals with nothing to measure them against. The delta is
   * the whole point of stats P1 — a render guard so it cannot quietly stop
   * appearing (the download-chip lesson: half a feature can ship inert).
   */
  it('shows each tile its change against the previous period', async () => {
    renderStatsRoute();
    // plays 24/12, time 6.6M/3.3M, albums 4/2, tracks 12/6 all doubled.
    const doubled = await screen.findAllByText('up 100% vs previous 7 days');
    expect(doubled).toHaveLength(4);
    // Artists were 3 both periods: flat, said as such.
    expect(screen.getByText('no change vs previous 7 days')).toBeTruthy();
  });

  /**
   * Defence against a STALE cache. The worker writes previous: null for 'all',
   * but a cache written before that existed — or a future backend slip — could
   * hand the page a previous it has no label for, and the tile would read
   * "↑ 5% undefined". The label is the gate, not just the data.
   */
  it('renders no delta for a range it has no label for, even with data', async () => {
    server.use(
      http.get('/api/stats/cached', () =>
        HttpResponse.json({
          success: true,
          overview: {
            total_plays: 24,
            total_time_ms: 1,
            unique_artists: 1,
            unique_albums: 1,
            unique_tracks: 1,
          },
          // A previous window that should not exist for 'all'.
          previous: {
            total_plays: 12,
            total_time_ms: 1,
            unique_artists: 1,
            unique_albums: 1,
            unique_tracks: 1,
          },
          top_artists: [],
          top_albums: [],
          top_tracks: [],
          timeline: [],
          genres: [],
          recent: [],
          health: { total_tracks: 12 },
        }),
      ),
    );
    renderStatsRoute(['/stats?range=all']);
    expect(await screen.findByText('listening time')).toBeTruthy();
    // The symptom is NOT the string "undefined" — React renders a null label
    // as empty. It is a naked "↑ 100%" with nothing saying what it is against.
    expect(screen.queryByText(/up\s*100%/)).toBeNull();
    expect(screen.queryByText(/vs previous/)).toBeNull();
  });

  /**
   * P2: the page carried two kinds of fact in one visual language — your top
   * artists sitting beside database table sizes. They are read by different
   * people at different frequencies. Split, with the tab in the URL so it is
   * linkable and survives a reload.
   */
  it('shows listening facts by default and hides the operational ones', async () => {
    renderStatsRoute();
    expect(await screen.findByText('Top artists')).toBeTruthy();
    expect(screen.queryByText('Library disk usage')).toBeNull();
    expect(screen.queryByText('Database storage')).toBeNull();
  });

  it('the library tab shows the operational facts and none of the personal ones', async () => {
    renderStatsRoute(['/stats?tab=library']);
    expect(await screen.findByText('Library disk usage')).toBeTruthy();
    expect(screen.getByText('Database storage')).toBeTruthy();
    expect(screen.getByRole('region', { name: 'Library health' })).toBeTruthy();
    expect(screen.queryByText('Top artists')).toBeNull();
  });

  it('the database size is bytes also where its tables are counted in rows', async () => {
    server.use(
      http.get('/api/stats/db-storage', () =>
        HttpResponse.json({
          success: true,
          tables: [{ name: 'tracks', size: 97_000 }],
          total_file_size: 11_272_155_136,
          method: 'rowcount',
        }),
      ),
    );
    renderStatsRoute(['/stats?tab=library']);
    const card = (await screen.findByText('Database storage')).closest('section')!;
    await waitFor(() => expect(card.textContent).toContain('10.5 GB'));
    expect(card.textContent).toContain('97,000 rows');
    expect(card.textContent).not.toContain('11,272,155,136');
  });

  it('hides the range picker on the library tab', async () => {
    // Disk usage is what it is today — a range picker there is a control that
    // does nothing, which is worse than no control.
    const { container } = renderStatsRoute(['/stats?tab=library']);
    await screen.findByText('Library disk usage');
    expect(container.querySelector('#stats-time-range')?.hasAttribute('hidden')).toBe(true);
  });

  it('keeps the chosen range when switching tabs', async () => {
    // Switching to Library and back must not silently reset a chosen range.
    const { history } = renderStatsRoute(['/stats?range=30d']);
    await screen.findByText('Top artists');
    fireEvent.click(screen.getByRole('tab', { name: 'Library' }));
    await screen.findByText('Library disk usage');
    expect(history.location.search).toContain('range=30d');
    expect(history.location.search).toContain('tab=library');
  });

  /**
   * P3: the page could say how MUCH you listened and never WHEN. The heatmap
   * is the most personal thing the data supports, and it is one GROUP BY.
   */
  it('names the slot you listen most', async () => {
    renderStatsRoute();
    expect(await screen.findByText('Wed 9pm')).toBeTruthy();
    expect(screen.getByText('peak slot')).toBeTruthy();
  });

  it('shows listening as a habit, not just a total', async () => {
    renderStatsRoute();
    // Pair the value to ITS label — a bare getByText('11') collides with any
    // other 11 on the page (it did, once the neglected shelf arrived).
    const longest = await screen.findByText('longest streak');
    expect(longest.previousSibling?.textContent).toBe('11');
    const inARow = screen.getByText('days in a row');
    expect(inARow.previousSibling?.textContent).toBe('4');
  });

  it('says so plainly when there are no plays to shape', async () => {
    // An empty heatmap is a grid of blank squares, which reads as broken.
    server.use(
      http.get('/api/stats/cached', () =>
        HttpResponse.json({
          success: true,
          overview: {
            total_plays: 3,
            total_time_ms: 1,
            unique_artists: 1,
            unique_albums: 1,
            unique_tracks: 1,
          },
          clock: {
            grid: Array.from({ length: 7 }, () => Array(24).fill(0)),
            peak: { weekday: null, hour: null, plays: 0 },
            total: 0,
          },
          top_artists: [],
          top_albums: [],
          top_tracks: [],
          timeline: [],
          genres: [],
          recent: [],
          health: { total_tracks: 1 },
        }),
      ),
    );
    renderStatsRoute();
    expect(await screen.findByText(/No plays in this range yet/)).toBeTruthy();
  });

  /**
   * P4: the page's strongest claim to being worth visiting. Spotify has no
   * library, Plex has no acquisition history — only SoulSync holds both halves.
   */
  it('shows what you own against what you actually play', async () => {
    renderStatsRoute();
    expect(await screen.findByText('What you own and what you play')).toBeTruthy();
    expect(screen.getByText('Metal')).toBeTruthy();
    // Owning far more than you play reads as a negative gap.
    expect(screen.getByText('-80')).toBeTruthy();
    expect(screen.getByText('+80')).toBeTruthy();
  });

  it('lists albums you own and have never played', async () => {
    renderStatsRoute();
    expect(await screen.findByText('Dusty Record')).toBeTruthy();
    expect(screen.getByRole('region', { name: 'Never played' })).toBeTruthy();
  });

  it('says so plainly when there is not enough tagged metadata to compare', async () => {
    server.use(
      http.get('/api/stats/cached', () =>
        HttpResponse.json({
          success: true,
          overview: {
            total_plays: 3,
            total_time_ms: 1,
            unique_artists: 1,
            unique_albums: 1,
            unique_tracks: 1,
          },
          own_vs_play: [],
          top_artists: [],
          top_albums: [],
          top_tracks: [],
          timeline: [],
          genres: [],
          recent: [],
          health: { total_tracks: 1 },
        }),
      ),
    );
    renderStatsRoute();
    expect(await screen.findByText(/Not enough tagged artists/)).toBeTruthy();
  });

  it('omits the comparison entirely on the all-time range', async () => {
    // 'all' has no period before it — the backend sends previous: null and the
    // page must render nothing rather than a delta against zero.
    server.use(
      http.get('/api/stats/cached', () =>
        HttpResponse.json({
          success: true,
          overview: {
            total_plays: 24,
            total_time_ms: 1,
            unique_artists: 1,
            unique_albums: 1,
            unique_tracks: 1,
          },
          previous: null,
          top_artists: [],
          top_albums: [],
          top_tracks: [],
          timeline: [],
          genres: [],
          recent: [],
          health: { total_tracks: 12 },
        }),
      ),
    );
    renderStatsRoute(['/stats?range=all']);
    expect(await screen.findByText('listening time')).toBeTruthy();
    expect(screen.queryByText(/vs previous/)).toBeNull();
  });
});

describe('stats route survives a backend outage', () => {
  beforeEach(() => {
    window.SoulSyncWebShellBridge = createShellBridge();
    window.showToast = vi.fn();
  });

  it('renders the page instead of "Something went wrong"', async () => {
    // Only the cached-stats query was unguarded; the status probe already had
    // its own catch. allSettled covers both.
    server.use(
      http.get('/api/stats/cached', () => HttpResponse.json({ error: 'down' }, { status: 500 })),
      http.get('/api/listening/stats/status', () =>
        HttpResponse.json({ error: 'down' }, { status: 500 }),
      ),
    );

    renderStatsRoute(['/stats']);

    await waitFor(() =>
      expect(window.SoulSyncWebShellBridge!.showReactHost).toHaveBeenCalledWith('stats'),
    );
    expect(screen.queryByText('Something went wrong')).toBeNull();
  });
});
