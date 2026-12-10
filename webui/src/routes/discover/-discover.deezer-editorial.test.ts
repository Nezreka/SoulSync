import { HttpResponse, http } from 'msw';
import { describe, expect, it } from 'vitest';

import { server } from '@/test/msw';

import {
  fetchDeezerEditorial,
  fetchDeezerEditorialGenres,
  searchDeezerPlaylists,
} from './-discover.deezer-editorial';

const PLAYLIST = {
  id: '1306931615',
  title: 'Rock Essentials',
  creator: 'Rod - Deezer Rock Editor',
  track_count: 100,
  image_url: 'https://cdn/1000.jpg',
  link: 'https://www.deezer.com/playlist/1306931615',
  source: 'deezer',
};

describe('fetchDeezerEditorial', () => {
  it('returns the playlists for a genre', async () => {
    let asked = '';
    server.use(
      http.get('/api/discover/deezer/editorial', ({ request }) => {
        asked = new URL(request.url).searchParams.get('genre') ?? '';
        return HttpResponse.json({ success: true, playlists: [PLAYLIST], count: 1 });
      }),
    );
    const rows = await fetchDeezerEditorial(152);
    expect(asked).toBe('152');
    expect(rows[0].title).toBe('Rock Essentials');
  });

  it('a dead shelf is an empty shelf, never a thrown page', async () => {
    // the row must not be able to take Discover down with it
    server.use(http.get('/api/discover/deezer/editorial', () => HttpResponse.error()));
    await expect(fetchDeezerEditorial(0)).resolves.toEqual([]);
  });

  it('survives a response with no playlists key', async () => {
    server.use(
      http.get('/api/discover/deezer/editorial', () => HttpResponse.json({ success: true })),
    );
    await expect(fetchDeezerEditorial(0)).resolves.toEqual([]);
  });
});

describe('fetchDeezerEditorialGenres', () => {
  it('returns the chips', async () => {
    server.use(
      http.get('/api/discover/deezer/genres', () =>
        HttpResponse.json({ success: true, genres: [{ id: 0, name: 'Top' }] }),
      ),
    );
    await expect(fetchDeezerEditorialGenres()).resolves.toEqual([{ id: 0, name: 'Top' }]);
  });

  it('an unreachable genre list hides the chips, not the shelf', async () => {
    server.use(http.get('/api/discover/deezer/genres', () => HttpResponse.error()));
    await expect(fetchDeezerEditorialGenres()).resolves.toEqual([]);
  });
});

describe('searchDeezerPlaylists', () => {
  it('asks the server with q, not a genre', async () => {
    // the route has supported ?q= since the shelf shipped and nothing called
    // it — the capability existed and no user could reach it
    let asked: URLSearchParams | null = null;
    server.use(
      http.get('/api/discover/deezer/editorial', ({ request }) => {
        asked = new URL(request.url).searchParams;
        return HttpResponse.json({ success: true, playlists: [PLAYLIST] });
      }),
    );
    const rows = await searchDeezerPlaylists('deep house');
    expect(asked!.get('q')).toBe('deep house');
    expect(asked!.get('genre')).toBeNull();
    expect(rows).toHaveLength(1);
  });

  it('asks nothing for a blank query', async () => {
    server.use(
      http.get('/api/discover/deezer/editorial', () => {
        throw new Error('searched for nothing');
      }),
    );
    await expect(searchDeezerPlaylists('   ')).resolves.toEqual([]);
  });

  it('a failed search is an empty result, not a thrown page', async () => {
    server.use(http.get('/api/discover/deezer/editorial', () => HttpResponse.error()));
    await expect(searchDeezerPlaylists('x')).resolves.toEqual([]);
  });
});
