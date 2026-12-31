// The artist page in another language: the words the page bends with their
// count, the labels the catalogs carry, the names the page makes up (which
// stay English for the player) and the page the router actually opens.

import { createMemoryHistory } from '@tanstack/react-router';
import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { HttpResponse, http, server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

import { backButtonLabel } from '../-artist-detail.back-label';
import { yearsLabel } from '../-artist-detail.connections';
import { deleteArtistScope } from '../-artist-detail.delete-artist';
import { enhancedSectionsFor } from '../-artist-detail.enhanced';
import { sectionStatsLabels } from '../-artist-detail.filters';
import { artistDisplayName, artistEditFieldLabel } from '../-artist-detail.meta';
import { albumBits, describeMapping, describeMatch } from '../-artist-detail.reassign';
import { reidentifyResultBits } from '../-artist-detail.reidentify';
import { holdingText } from './in-playlists';

// a page has the language it was opened in
const ru = await vi.hoisted(async () => {
  const words = (await import('@/i18n/locales/ru/artist.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: words },
  });
  return words.artist;
});

afterEach(() => {
  vi.unstubAllGlobals();
  window.SoulSyncWebShellBridge = undefined;
  delete document.body.dataset.artistSource;
});

describe('the artist page in russian', () => {
  it('bends its counts', () => {
    expect(sectionStatsLabels({ visible: 5, owned: 3, missing: 2 })).toEqual({
      owned: '3 в библиотеке',
      missing: '2 не хватает',
    });
    expect(deleteArtistScope(45, 234)).toBe('45 альбомов и 234 трека');
    expect(deleteArtistScope(1, 1)).toBe('1 альбом и 1 трек');
    expect(reidentifyResultBits({ year: 1992, total_tracks: 13 })).toBe('1992 · 13 треков');
    expect(reidentifyResultBits({ total_tracks: 1 })).toBe('1 трек');
  });

  it('lines the reassign summary up with the count', () => {
    expect(describeMapping({ success: true, mapped_count: 1, unmapped_count: 0 })).toBe(
      'Совпадает 1 трек',
    );
    expect(describeMapping({ success: true, mapped_count: 12, unmapped_count: 0 })).toBe(
      'Совпадают 12 треков',
    );
    expect(describeMapping({ success: true, mapped_count: 9, unmapped_count: 3 })).toBe(
      '9 из 12 треков совпадают — 3 останутся у текущего артиста',
    );
    expect(describeMapping({ success: true })).toBe('Нечего сопоставлять');
    expect(describeMatch({ mapped: true, matched_by: 'title' } as never)).toBe('по названию');
  });

  it('writes a release card in russian', () => {
    expect(albumBits({ id: '1', name: 'X', year: 2019, total_tracks: 12 })).toBe(
      '2019 · 12 треков',
    );
  });

  it('labels the back button with the page it came from', () => {
    expect(backButtonLabel([{ type: 'page', pageId: 'search' }])).toBe('← Назад в Поиск');
    expect(backButtonLabel([{ type: 'page', pageId: 'library' }])).toBe('← Назад в Библиотеку');
    expect(backButtonLabel([{ type: 'artist', name: 'Aphex Twin' }])).toBe('← Назад к Aphex Twin');
    expect(backButtonLabel([])).toBe('← Назад');
  });

  it('names the edit form fields', () => {
    expect(artistEditFieldLabel({ key: 'summary', label: 'Summary / Bio' })).toBe(
      'Описание / биография',
    );
  });

  it('keeps the stand-in name the player looks for', () => {
    // media-player.js looks for "Unknown Artist" by name
    expect(artistDisplayName({})).toBe('Unknown Artist');
  });

  it('names the enhanced view sections in russian', () => {
    const labels = enhancedSectionsFor([{ record_type: 'album' }]).map((s) => s.label);
    expect(labels).toContain('Альбомы');
    expect(labels).toContain('EP');
    expect(labels).toContain('Синглы');
    expect(labels).not.toContain('Albums');
    expect(labels).not.toContain('EPs');
  });

  it('says in russian for how long a band member played', () => {
    expect(yearsLabel([{ from: '1990', to: '1994' }], false)).toBe('с 1990 по 1994');
    expect(yearsLabel([{ from: '1971', to: '1971' }], false)).toBe('1971');
    expect(yearsLabel([{ from: null, to: '1994' }], false)).toBe('до 1994');
    expect(yearsLabel([{ from: '2006', to: null }], true)).toBe('с 2006 по настоящее время');
    expect(yearsLabel([{ from: '1990', to: null }], false)).toBe('с 1990');
  });

  it('names the playlists of other profiles without doubling the noun', () => {
    const text = holdingText(
      { playlists: [{ id: 1, name: 'Дорога', songs: 2 }], total: 1, others: 5 },
      true,
    );
    expect(text).toBe(
      'В 1 из ваших плейлистов: Дорога и у других профилей — 5 плейлистов. Он остаётся в списке, но не будет играть.',
    );
  });
});

describe('an artist page opened in russian', { timeout: 30_000 }, () => {
  const open = () => {
    window.SoulSyncWebShellBridge = createShellBridge({
      isPageAllowed: vi.fn((page: string) => page !== 'library'),
    });
    window.showToast = vi.fn();
    window.loadSimilarArtists = vi.fn();
    window.cancelSimilarArtistsLoad = vi.fn();
    window.observeLazyBackgrounds = vi.fn();
    server.use(
      http.get('/api/artist-detail/:id', () =>
        HttpResponse.json({
          success: true,
          artist: { id: 'x', name: 'Aphex Twin' },
          discography: { albums: [{ id: 'a1', title: 'Drukqs' }], source: 'deezer' },
        }),
      ),
      http.get('/api/library/v2/enabled', () =>
        HttpResponse.json({ success: true, enabled: true, can_write: true }),
      ),
      http.get('/api/library/v2/mirror-status', () =>
        HttpResponse.json({ success: true, pending: 0, failed: 0 }),
      ),
      http.get('/api/library/v2/artists', () =>
        HttpResponse.json({ success: true, artists: [], total: 0, page: 1, pages: 1 }),
      ),
      http.get('/api/library/v2/artists/:id', () =>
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
    );
    const queryClient = createTestQueryClient();
    const router = createAppRouter({
      history: createMemoryHistory({
        initialEntries: ['/artist-detail/deezer/2481?name=Aphex%20Twin'],
      }),
      queryClient,
    });
    render(<AppRouterProvider router={router} queryClient={queryClient} />);
    return router;
  };

  it('shows the page in russian', async () => {
    open();
    expect(await screen.findByText('Drukqs')).toBeInTheDocument();
    expect(screen.getByText(ru.discographyFilters.show)).toBeInTheDocument();
    expect(screen.getByText(ru.filters.live)).toBeInTheDocument();
    expect(screen.getByText(ru.discographyFilters.include)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText('Albums')).toBeNull());
  });
});
