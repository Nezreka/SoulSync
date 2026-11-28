/**
 * The dashboard counts anime apart from shows while an anime library is
 * usable: the hero, the Recently added tabs and the scan strip. Without one
 * (no anime keys in the payload) everything reads as it did.
 */

import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { createTestQueryClient } from '@/test/query-client';

import type { RecentItem, VideoDashboardStats } from './-vdash.model';

import { videoHeroNumbers } from './-vdash.model';
import { RecentBand } from './video-bands';
import { VideoLibraryStrip } from './video-library-strip';

function stats(library: Partial<VideoDashboardStats['library']>): VideoDashboardStats {
  return {
    library: { movies: 120, shows: 94, episodes: 3100, ...library },
    downloads: { active: 0, finished: 0, speed_bps: 0 },
    watchlist: 0,
    wishlist: 0,
    server: 'plex',
    recent: [],
  };
}

describe('the hero', () => {
  it('reads anime as its own numbers beside shows', () => {
    expect(videoHeroNumbers(stats({ anime: 41, anime_episodes: 1650 }))).toEqual([
      { id: 'movies', label: 'Movies', value: '120' },
      { id: 'shows', label: 'Shows', value: '94' },
      { id: 'episodes', label: 'Episodes', value: '3,100' },
      { id: 'anime', label: 'Anime', value: '41' },
      { id: 'anime_episodes', label: 'Anime episodes', value: '1,650' },
    ]);
  });

  it('has no anime numbers without an anime library', () => {
    expect(videoHeroNumbers(stats({})).map((n) => n.id)).toEqual(['movies', 'shows', 'episodes']);
  });

  it('a library of anime alone is not an empty library', () => {
    expect(videoHeroNumbers(stats({ movies: 0, shows: 0, episodes: 0, anime: 3 }))).not.toEqual([]);
  });
});

describe('recently added', () => {
  const items: RecentItem[] = [
    { id: 1, kind: 'show', title: 'Frieren', anime: true },
    { id: 2, kind: 'show', title: 'Severance', anime: false },
    { id: 3, kind: 'movie', title: 'Alien' },
  ];

  it('anime has its own tab, and Shows leaves it out', () => {
    render(<RecentBand items={items} />);
    expect(screen.getAllByRole('tab').map((t) => t.textContent)).toEqual([
      'Everything',
      'Movies',
      'Shows',
      'Anime',
    ]);
    fireEvent.click(screen.getByRole('tab', { name: 'Shows' }));
    expect(screen.queryByTitle('Frieren')).toBeNull();
    expect(screen.getByTitle('Severance')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'Anime' }));
    expect(screen.getByTitle('Frieren')).toBeInTheDocument();
    expect(screen.queryByTitle('Severance')).toBeNull();
    expect(screen.getByTitle('Frieren').textContent).toContain('Anime');
  });

  it('without an anime library there is no Anime tab', () => {
    render(<RecentBand items={items.map((i) => ({ ...i, anime: false }))} />);
    expect(screen.getAllByRole('tab').map((t) => t.textContent)).toEqual([
      'Everything',
      'Movies',
      'Shows',
    ]);
  });
});

describe('the scan strip', () => {
  const scanning = (anime?: number) => ({
    state: 'scanning',
    phase: 'scanning shows',
    percent: 40,
    movies: 120,
    shows: 60,
    ...(anime != null ? { anime } : {}),
  });

  function strip(anime?: number) {
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <VideoLibraryStrip stats={stats({})} scan={scanning(anime)} isAdmin />
      </QueryClientProvider>,
    );
  }

  it('counts anime apart while scanning', () => {
    strip(25);
    expect(screen.getByText('120 movies, 60 shows, 25 anime · 40%')).toBeInTheDocument();
  });

  it('reads as it did without an anime library', () => {
    strip();
    expect(screen.getByText('120 movies, 60 shows · 40%')).toBeInTheDocument();
  });
});
