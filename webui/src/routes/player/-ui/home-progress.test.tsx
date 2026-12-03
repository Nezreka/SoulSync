/**
 * the home rows' movie, episode and youtube cards draw the same watched bar
 * and check: the catalog sends this profile's watched ids and a progress map
 * (api/player.py video-catalog), the decoded rows carry position_seconds,
 * duration_seconds and watched, and one card path draws all three kinds.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { decodeCatalog } from '../-lib/catalog';
import {
  movieCard,
  recentEpisodeCards,
  recentMovieCards,
  recentYoutubeCards,
  withWatched,
} from '../-lib/rails';

vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => vi.fn(),
  Link: ({ to, children }: { to: string; children: React.ReactNode }) => (
    <a href={to}>{children}</a>
  ),
}));

const place = (position_seconds: number, duration_seconds: number) => ({
  position_seconds,
  duration_seconds,
  watched: false,
});

const wire = () => ({
  fields: { movie: ['id', 'title', 'runtime_seconds', 'added_at'] },
  movies: [
    [1, 'Half way', 6000, '2026-12-01'],
    [2, 'Seen it', 6000, '2026-11-30'],
    [3, 'Never played', 6000, '2026-11-29'],
  ],
  recent_episodes: [
    {
      id: 10,
      show_id: 1,
      show_title: 'S',
      season_number: 1,
      episode_number: 1,
      title: null,
      has_still: false,
      added_at: null,
      runtime_seconds: 2400,
    },
    {
      id: 11,
      show_id: 1,
      show_title: 'S',
      season_number: 1,
      episode_number: 2,
      title: null,
      has_still: false,
      added_at: null,
      runtime_seconds: 2400,
    },
  ],
  youtube: [
    {
      id: 'half',
      youtube_id: 'half',
      title: 'Y',
      duration_seconds: 600,
      published_at: null,
      thumbnail_url: null,
      channel_id: 'UC1',
      channel_title: 'C',
      added_at: null,
      position_seconds: 300,
      watched: false,
    },
    {
      id: 'done',
      youtube_id: 'done',
      title: 'Y2',
      duration_seconds: 600,
      published_at: null,
      thumbnail_url: null,
      channel_id: 'UC1',
      channel_title: 'C',
      added_at: null,
      position_seconds: 0,
      watched: true,
    },
  ],
  watched: { movie: ['2'], episode: ['11'], youtube: ['done'] },
  progress: {
    movie: { '1': place(1500, 6000) },
    episode: { '10': place(1200, 2400) },
    youtube: { half: place(300, 600) },
  },
});

describe('home cards: the same bar and check for movies, episodes and youtube', () => {
  it('the catalog decode keeps the watched ids and the progress map', () => {
    const cat = decodeCatalog(wire());
    expect(cat.watched?.movie).toEqual(['2']);
    expect(cat.progress?.movie?.['1']?.position_seconds).toBe(1500);
    const [half, seen, fresh] = cat.movies;
    expect([half!.position_seconds, half!.watched]).toEqual([1500, false]);
    expect([seen!.position_seconds, seen!.watched]).toEqual([0, true]);
    expect([fresh!.position_seconds, fresh!.watched]).toEqual([0, false]);
  });

  it('a part watched title gets a bar, a finished one the check, for all three kinds', () => {
    const cat = decodeCatalog(wire());
    const movies = recentMovieCards(cat.movies);
    expect(movies.map((c) => [c.progress, c.have])).toEqual([
      [0.25, undefined],
      [undefined, 'Watched'],
      [undefined, 'In your library'],
    ]);
    const eps = recentEpisodeCards(cat.recent_episodes);
    expect(eps.map((c) => [c.progress, c.have])).toEqual([
      [0.5, undefined],
      [undefined, 'Watched'],
    ]);
    const yts = recentYoutubeCards(cat.youtube);
    expect(yts.map((c) => [c.progress, c.have])).toEqual([
      [0.5, undefined],
      [undefined, 'Watched'],
    ]);
  });

  it('any home row (a collection, a library row) gets them from the map', () => {
    const cat = decodeCatalog(wire());
    const bare = (key: string) => ({
      key,
      title: 't',
      art: null,
      shape: 'poster' as const,
      have: 'In your library',
    });
    const out = withWatched(
      [
        bare('movie:1'),
        bare('lib-3:movie:2'),
        bare('lib-3:movie:3'),
        bare('youtube:half'),
        bare('episode:10'),
      ],
      cat.watched,
      cat.progress,
    );
    expect(out.map((c) => [c.progress, c.have])).toEqual([
      [0.25, undefined],
      [undefined, 'Watched'],
      [undefined, undefined],
      [0.5, undefined],
      [0.5, undefined],
    ]);
    // a continue card keeps its own bar
    const cont = { ...bare('movie:2'), progress: 0.9, have: undefined };
    expect(withWatched([cont], cat.watched, cat.progress)[0]).toBe(cont);
  });

  it('an older server (no watched, no progress) draws the cards as before', () => {
    const { watched: _w, progress: _p, ...old } = wire();
    old.youtube = old.youtube.map(
      ({ position_seconds: _ps, watched: _yw, ...v }) => v,
    ) as typeof old.youtube;
    const cat = decodeCatalog(old);
    expect(cat.movies.every((m) => m.position_seconds === undefined)).toBe(true);
    expect(movieCard(cat.movies[0]!)).toMatchObject({
      have: 'In your library',
      progress: undefined,
    });
    expect(recentEpisodeCards(cat.recent_episodes)[0]!.progress).toBeUndefined();
  });

  it('the card draws the bar', async () => {
    const { Card } = await import('./kit');
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <Card card={movieCard(decodeCatalog(wire()).movies[0]!)} />
      </QueryClientProvider>,
    );
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('25');
  });
});
