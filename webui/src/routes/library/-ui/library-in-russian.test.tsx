// The library in another language (#3008): sentences that bend with their
// number, the names the page makes up, which go to the server in english, and
// what the page decides, which must not hang on its own words.

import { createMemoryHistory } from '@tanstack/react-router';
import { render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { HttpResponse, http, server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

import type { LibrarySong } from '../-library-v2.songs';

import { albumQueueRows, artistQueueRows } from '../-library-v2.play';
import { songQueueTrack } from '../-library-v2.songs';
import { lib2Track } from '../-library-v2.test-fixtures';
import { type ListNoun, LoadMore } from './load-more';
import { renameHintTitle } from './rename-hint';

// a page has the language it was opened in
const ru = await vi.hoisted(async () => {
  const words = (await import('@/i18n/locales/ru/library.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: words },
  });
  return words.library;
});

const query = (failed = false) =>
  ({
    hasNextPage: true,
    hasPreviousPage: false,
    isFetching: false,
    isFetchingNextPage: false,
    isFetchingPreviousPage: false,
    isFetchNextPageError: failed,
    isFetchPreviousPageError: false,
    fetchNextPage: async () => undefined,
    fetchPreviousPage: async () => undefined,
  }) as unknown as Parameters<typeof LoadMore>[0]['query'];

describe('the library in russian', () => {
  it.each([
    ['songs', 300, '1–75 из 300 песен'],
    ['songs', 301, '1–75 из 301 песни'],
    ['artists', 92, '1–75 из 92 артистов'],
    ['albums', 121, '1–75 из 121 альбома'],
  ] as const)('says how much of the list is shown: %s, %i', (noun, total, words) => {
    render(<LoadMore query={query()} first={1} last={75} total={total} noun={noun} />);
    expect(screen.getByText(words)).toBeInTheDocument();
  });

  it.each(['artists', 'albums', 'songs'] as ListNoun[])('has no english in the footer: %s', (n) => {
    const { container } = render(
      <>
        <LoadMore query={query()} total={82} noun={n} />
        <LoadMore query={query(true)} total={82} noun={n} />
      </>,
    );
    expect(container.textContent).not.toMatch(/[a-z]/i);
  });

  it('bends the rename hint', () => {
    expect(renameHintTitle(1)).toMatch(/^1 файл лежит/);
    expect(renameHintTitle(3)).toMatch(/^3 файла лежат/);
    expect(renameHintTitle(12)).toMatch(/^12 файлов лежит/);
  });

  it('gives the player the english stand-in names it looks for', () => {
    // media-player.js drops "Unknown Album" from a lookup and turns down a
    // song by "Unknown Artist"
    const song = songQueueTrack({ file_path: '/m/a.flac' } as LibrarySong);
    expect(song).toMatchObject({
      title: 'Unknown Track',
      artist: 'Unknown Artist',
      album: 'Unknown Album',
    });
    const file = { path: '/m/a.flac', format: 'flac', bitrate: null, file_state: 'active' };
    const track = { ...lib2Track({ id: 1, title: '' }), file } as never;
    const rows = [
      ...albumQueueRows({ id: 1, title: '', image_url: null, tracks: [track] }, 'Joni'),
      ...artistQueueRows([{ ...file, track_id: 1, album_id: 1 } as never], 'Joni'),
    ];
    expect(rows).toHaveLength(2);
    for (const row of rows)
      expect(row).toMatchObject({ title: 'Unknown Track', album: 'Unknown Album' });
  });
});

describe('an artist page in russian', { timeout: 30_000 }, () => {
  const open = (artist: Record<string, unknown>) => {
    window.artistDetailLabelStack = [];
    window.SoulSyncWebShellBridge = createShellBridge();
    server.use(
      http.get('/api/library/v2/enabled', () =>
        HttpResponse.json({ success: true, enabled: true, can_write: true }),
      ),
      http.get('/api/library/v2/mirror-status', () =>
        HttpResponse.json({ success: true, pending: 0, failed: 0 }),
      ),
      http.get('/api/library/v2/artists/1', () =>
        HttpResponse.json({
          success: true,
          artist: {
            id: 1,
            name: 'Portishead',
            provider_ids: { spotify: 'sp-1' },
            media_server_sources: [],
            genres: [],
            monitored: false,
            monitor_new_items: 'all',
            albums: [],
            eps: [],
            singles: [],
            album_count: 0,
            single_count: 0,
            discography_count: 0,
            total_size_bytes: 0,
            user_overrides: {},
            ...artist,
          },
        }),
      ),
      http.get('/api/library/v2/artists/1/queue-status', () =>
        HttpResponse.json({ success: true, tracks: {}, albums: {} }),
      ),
      http.get('/api/library/v2/artists/1/aliases', () =>
        HttpResponse.json({ success: true, canonical_artist_id: 1, aliases: [] }),
      ),
      http.get('/api/library/v2/artists/1/match-status', () =>
        HttpResponse.json({ success: true, services: [], enrichment_coverage: {} }),
      ),
      http.get('/api/library/v2/ui-preferences', () =>
        HttpResponse.json({ success: true, preferences: null }),
      ),
      http.get('/api/artist/hero-stats', () => HttpResponse.json({ success: true })),
      http.get('/api/artist/:id/top-tracks', () =>
        HttpResponse.json({ success: false, tracks: [] }),
      ),
      http.get('/api/artist/0/lastfm-top-tracks', () =>
        HttpResponse.json({ success: true, tracks: [] }),
      ),
    );
    const queryClient = createTestQueryClient();
    const router = createAppRouter({
      history: createMemoryHistory({ initialEntries: ['/library?artist=1&header=rich'] }),
      queryClient,
    });
    render(<AppRouterProvider router={router} queryClient={queryClient} />);
    return router;
  };

  // it compared its own words with the english ones, which never matched
  it('opens on the discography of an artist you have nothing of', async () => {
    const router = open({});
    expect(await screen.findByText(ru.page.artistEyebrow.notInLibrary)).toBeInTheDocument();
    await waitFor(() => expect(router.state.location.search).toMatchObject({ releases: 'all' }));
    expect(screen.queryByText(ru.page.releasesEmptyState.libraryTitle)).toBeNull();
  });

  it("doesn't call it empty when you have guest spots of theirs", async () => {
    open({ guest_track_count: 6, guest_release_count: 6 });
    expect(await screen.findByText(ru.page.artistEyebrow.featured)).toBeInTheDocument();
    await screen.findAllByRole('button', { name: ru.page.artistDetailView.myLibrary });
    expect(screen.queryByText(ru.page.releasesEmptyState.libraryTitle)).toBeNull();
  });
});
