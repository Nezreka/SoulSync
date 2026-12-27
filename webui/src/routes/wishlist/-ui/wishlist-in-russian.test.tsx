// The wishlist in another language: sentences that bend with their number,
// dates in the readable month, the names the page makes up for the server, and
// the page the router actually opens.

import { createMemoryHistory } from '@tanstack/react-router';
import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

import type { ParsedWishlistTrack } from '../-wishlist.types';

import { clearLabel, fmtDate } from '../-video.helpers';
import {
  describeTrouble,
  failingTitle,
  groupWishlistArtists,
  parseWishlistTrack,
  shortStamp,
  trackCountLabel,
  wishlistZones,
} from '../-wishlist.helpers';
import { summarizeRun } from '../-wishlist.run';

// a page has the language it was opened in
const ru = await vi.hoisted(async () => {
  const words = (await import('@/i18n/locales/ru/wishlist.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: words },
  });
  return words.wishlist;
});

const row = (overrides: Record<string, unknown> = {}) => ({
  spotify_track_id: 't1',
  retry_count: 0,
  spotify_data: {
    name: 'Xtal',
    album: { name: 'Selected Ambient Works', images: [{ url: 'cover.jpg' }] },
    artists: [{ name: 'Aphex Twin' }],
  },
  ...overrides,
});

const albumRow = (artist: string, album: string, name: string, retry = 0) => ({
  spotify_track_id: `${artist}-${album}-${name}`,
  retry_count: retry,
  spotify_data: {
    name,
    album: { name: album, images: [{ url: `${album}.jpg` }] },
    artists: [{ name: artist }],
  },
});

const track = (overrides: Partial<ParsedWishlistTrack> = {}): ParsedWishlistTrack => ({
  track: 'Xtal',
  artist: 'Aphex Twin',
  album: 'SAW',
  image: '',
  type: 'album',
  id: 't1',
  retry: 0,
  failing: false,
  lastTried: '',
  failReason: '',
  upgrade: false,
  currentQuality: '',
  ...overrides,
});

describe('the wishlist in russian', () => {
  it('bends its counts', () => {
    expect(trackCountLabel(1)).toBe('1 трек');
    expect(trackCountLabel(3)).toBe('3 трека');
    expect(trackCountLabel(5)).toBe('5 треков');
    expect(failingTitle(track({ retry: 4, lastTried: 'yesterday' }))).toBe(
      '4 неудачные попытки · последняя попытка yesterday',
    );
  });

  it('says what a run is doing', () => {
    expect(
      summarizeRun({ phase: 'analysis', analysis_progress: { total: 10, processed: 3 } })?.label,
    ).toBe('Подготовка · 3 из 10 треков');
    expect(
      summarizeRun({ phase: 'processing', tasks: [{ status: 'completed' }, { status: 'failed' }] })
        ?.label,
    ).toBe('Скачиваем 2 трека · Готово: 1 · С ошибкой: 1');
    expect(
      summarizeRun({ phase: 'processing', tasks: [], run_batches: { waiting: 75 } })?.label,
    ).toBe('Скачиваем · 75 альбомов ждут');
    expect(summarizeRun({ phase: 'complete', tasks: [{ status: 'completed' }] })?.label).toBe(
      'Завершено 1 трек · Готово: 1',
    );
  });

  it('files artists into zones with a russian sub line', () => {
    const parsed = [
      parseWishlistTrack(albumRow('Aphex Twin', 'SAW', 'Xtal') as never, 'album'),
      parseWishlistTrack(albumRow('Boards of Canada', 'MHTRTC', 'Roygbiv') as never, 'album'),
    ].filter((t): t is ParsedWishlistTrack => t !== null);
    const zones = wishlistZones(groupWishlistArtists(parsed, []));
    expect(zones).toHaveLength(1);
    expect(zones[0].title).toBe('Всё ещё ищем');
    expect(zones[0].sub).toBe('2 артиста · в очереди на следующий проход');
  });

  it('says what went wrong in russian', () => {
    expect(describeTrouble(track()).headline).toBe('Ожидает');
    expect(describeTrouble(track()).detail).toBe('Ещё не пробовали');
    expect(
      describeTrouble(
        track({ retry: 1, failing: true, failReason: 'post-processing failed: disk full' }),
      ),
    ).toMatchObject({
      headline: 'Скачано, но не удалось сохранить',
      detail: 'Файл пришёл, но сохранить его не удалось: disk full',
    });
  });

  it('writes dates in russian', () => {
    const now = Date.UTC(2026, 9, 21, 12);
    expect(shortStamp('2026-10-21 08:00:00', now)).toBe('сегодня');
    expect(shortStamp('2026-10-20 08:00:00', now)).toBe('вчера');
    expect(fmtDate('2021-03-04')).toBe('4 мар.');
    expect(clearLabel('tv')).toBe('эпизоды ТВ');
    expect(ru.videoHelpers.empty.noTvEpisodes).toBe('В списке желаний пока нет эпизодов ТВ');
  });

  it('keeps the stand-in names the server knows', () => {
    // media-player.js and the wishlist API match on the English names
    const parsed = parseWishlistTrack(row({ spotify_data: { name: 'B' } }) as never, 'single');
    expect(parsed).toMatchObject({ artist: 'Unknown Artist', album: 'Unknown', track: 'B' });
  });
});

function stubFetch(albums: unknown[], singles: unknown[] = []) {
  const json = (body: unknown) =>
    new Response(JSON.stringify(body), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = input instanceof Request ? input.url : String(input);
      if (url.includes('/api/audiobook-routes/check')) return json({ success: true, routed: [] });
      if (url.includes('/api/wishlist/artist-images'))
        return json({ success: true, artist_images: {}, artist_images_fallback: {} });
      if (url.includes('/api/download_status/batch')) return json({ batches: {} });
      if (url.includes('/api/wishlist/stats'))
        return json({
          total: albums.length + singles.length,
          albums: albums.length,
          singles: singles.length,
          next_run_in_seconds: 600,
          is_auto_processing: false,
        });
      if (url.includes('/api/active-processes')) return json({ active_processes: [] });
      if (url.includes('/api/wishlist/cycle')) return json({ cycle: 'albums' });
      if (url.includes('category=albums'))
        return json({ tracks: albums, total: albums.length, artist_images: {} });
      if (url.includes('category=singles')) return json({ tracks: singles, total: singles.length });
      if (url.includes('/api/watchlist/artists')) return json({ success: true, artists: [] });
      if (url.includes('/api/wishlist/retry-profile'))
        return json({ success: true, profile: 'default', profiles: [] });
      if (url.includes('/api/downloads/lidarr-whole-album'))
        return json({ available: false, default: false });
      if (url.includes('/api/wishlist/artist-photos')) return json({ success: true, photos: [] });
      return json({ success: true });
    }),
  );
}

describe('a wishlist page opened in russian', { timeout: 30_000 }, () => {
  beforeEach(() => {
    window.SoulSyncWebShellBridge = createShellBridge();
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    delete window.SoulSyncWebShellBridge;
  });

  const open = (albums: unknown[]) => {
    stubFetch(albums);
    const queryClient = createTestQueryClient();
    const router = createAppRouter({
      history: createMemoryHistory({ initialEntries: ['/wishlist'] }),
      queryClient,
    });
    render(<AppRouterProvider router={router} queryClient={queryClient} />);
    return router;
  };

  it('shows the page in russian', async () => {
    open([albumRow('Aphex Twin', 'SAW', 'Xtal'), albumRow('Aphex Twin', 'SAW', 'Ageispolis')]);
    await waitFor(() => expect(screen.getAllByText('Aphex Twin').length).toBeGreaterThan(0));
    expect(document.querySelector('.wishlist-page-count')?.textContent).toBe('2 трека');
    // the stat labels decline with their own number: «2 трека из альбомов», not «2 треки»
    const labels = [...document.querySelectorAll('.wlp-stat-label')].map((l) => l.textContent);
    expect(labels).toContain('трека из альбомов');
    expect(labels).toContain('синглов');
    expect(screen.getByText(ru.page.albumsEps)).toBeInTheDocument();
    expect(screen.queryByText('Albums/EPs')).toBeNull();
  });

  it('shows the empty state in russian', async () => {
    open([]);
    expect(await screen.findByText('Ваш список желаний пуст')).toBeInTheDocument();
  });
});
