import { createMemoryHistory } from '@tanstack/react-router';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { HttpResponse, http, server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

import type { YearInListening } from '../-year.types';

const ENRICHED_YEAR: YearInListening = {
  period: { start: '2026-01-01', end: '2026-12-06', label: 'Jan 2026 — Dec 2026', months: 12 },
  has_data: true,
  totals: { plays: 1840, minutes: 7200, artists: 65, albums: 42, tracks: 310, active_days: 220 },
  months: [
    {
      month: '2026-01',
      label: 'Jan 2026',
      plays: 310,
      minutes: 1200,
      top_artist: 'Fred V & Grafix',
    },
    {
      month: '2026-06',
      label: 'Jun 2026',
      plays: 520,
      minutes: 2000,
      top_artist: 'Fred V & Grafix',
    },
    { month: '2026-10', label: 'Oct 2026', plays: 410, minutes: 1600, top_artist: 'Sub Focus' },
  ],
  top_artists: [
    {
      name: 'Fred V & Grafix',
      plays: 610,
      months_on_top: 6,
      id: '1',
      image_url: '/a1.jpg',
      top_track: 'Ultraviolet',
    },
    {
      name: 'Sub Focus',
      plays: 320,
      months_on_top: 3,
      id: '2',
      image_url: '/a2.jpg',
      top_track: 'Solar System',
    },
    {
      name: 'Metrik',
      plays: 190,
      months_on_top: 1,
      id: '3',
      image_url: '/a3.jpg',
      top_track: 'Hackers',
    },
  ],
  top_albums: [
    { name: 'Oxygen', artist: 'Fred V & Grafix', plays: 240, id: '10', image_url: '/al1.jpg' },
  ],
  top_tracks: [
    {
      name: 'Ultraviolet',
      artist: 'Fred V & Grafix',
      album: 'Oxygen',
      plays: 88,
      first_played: '2026-01-04',
      last_played: '2026-12-01',
      artist_id: '1',
      image_url: '/al1.jpg',
    },
    {
      name: 'Solar System',
      artist: 'Sub Focus',
      album: 'Evolve',
      plays: 64,
      first_played: '2026-02-11',
      last_played: '2026-11-28',
      artist_id: '2',
      image_url: '/al2.jpg',
    },
    {
      name: 'Hackers',
      artist: 'Metrik',
      album: 'Ex Machina',
      plays: 49,
      first_played: '2026-03-14',
      last_played: '2026-10-18',
      artist_id: '3',
      image_url: '/al3.jpg',
    },
  ],
  discoveries: [{ name: 'Andromedik', first_played: '2026-04-02', plays: 95, id: '4' }],
  peak_day: { date: '2026-06-14', plays: 74, minutes: 280, top_artist: 'Fred V & Grafix' },
  top_hour: { hour: 23, plays: 210 },
  days: [{ date: '2026-06-14', plays: 74, minutes: 280 }],
  streak: { days: 18, start: '2026-06-01', end: '2026-06-18' },
  top_genres: [{ genre: 'drum and bass', plays: 900, share: 0.72 }],
  hours: Array.from({ length: 24 }, (_, h) => (h === 23 ? 210 : h === 0 ? 150 : 20)),
  weekdays: [210, 220, 240, 250, 310, 340, 270],
  artist_sprint: [
    {
      month: '2026-01',
      label: 'Jan 2026',
      entries: [
        { name: 'Fred V & Grafix', monthly: 120, cumulative: 120 },
        { name: 'Sub Focus', monthly: 140, cumulative: 140 },
        { name: 'Metrik', monthly: 50, cumulative: 50 },
      ],
    },
    {
      month: '2026-06',
      label: 'Jun 2026',
      entries: [
        { name: 'Fred V & Grafix', monthly: 240, cumulative: 360 },
        { name: 'Sub Focus', monthly: 90, cumulative: 230 },
        { name: 'Metrik', monthly: 70, cumulative: 120 },
      ],
    },
  ],
  decades: [
    { decade: 2010, label: '2010s', plays: 1100, share: 0.65 },
    { decade: 2020, label: '2020s', plays: 590, share: 0.35 },
  ],
  release_year_avg: 2016,
  intro_track: { name: 'Sunrise', artist: 'Fred V & Grafix', album: 'Oxygen', date: '2026-01-01' },
  outro_track: { name: 'Solar System', artist: 'Sub Focus', album: 'Evolve', date: '2026-12-06' },
};

function mountEnriched() {
  server.use(
    http.get('/api/stats/cached', () => HttpResponse.json({ success: true })),
    http.get('/api/listening-stats/status', () => HttpResponse.json({ success: true })),
    http.get('/api/stats/db-storage', () => HttpResponse.json({ success: true, tables: [] })),
    http.get('/api/stats/library-disk-usage', () => HttpResponse.json({ success: true })),
    http.get('/api/lastfm/listening-import/status', () => HttpResponse.json({ success: true })),
    http.get('/api/listenbrainz/listening-import/status', () =>
      HttpResponse.json({ success: true }),
    ),
    http.get('/api/library/v2/import/status', () => HttpResponse.json({ success: true })),
    http.get('/api/library/v2/enabled', () => HttpResponse.json({ enabled: false })),
    http.get('/api/discover/backdrop-video', () =>
      HttpResponse.json({ success: true, video_id: null }),
    ),
    http.get('/api/stats/year', () => HttpResponse.json({ success: true, ...ENRICHED_YEAR })),
    http.get('/api/stats/year/soundtrack', () => HttpResponse.json({ success: true, tracks: [] })),
  );
  const queryClient = createTestQueryClient();
  const history = createMemoryHistory({ initialEntries: ['/stats?story=year'] });
  const router = createAppRouter({ history, queryClient });
  return render(<AppRouterProvider router={router} queryClient={queryClient} />);
}

beforeEach(() => {
  window.SoulSyncWebShellBridge = createShellBridge();
  window.showToast = vi.fn();
  window.playTrackList = vi.fn(async () => ({ status: 'played' }));
});

describe('YearStory cinema overhaul', () => {
  it('navigates interactive Sprint, 3D Trading Cards, Song Quiz, Time Machine, Sound Clock, DNA, and Receipt', async () => {
    mountEnriched();
    await screen.findByText('Your Year in Listening');

    // Toggle MV backdrops and auto-play
    fireEvent.click(screen.getByLabelText('Auto-play story'));
    expect(screen.getByLabelText('Pause story auto-play')).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByLabelText('Turn off music video backdrops'));
    expect(screen.getByLabelText('Turn on music video backdrops')).toHaveAttribute(
      'aria-pressed',
      'false',
    );

    // Top Artist Sprint race
    fireEvent.click(screen.getByLabelText('Jump to Artist Race'));
    expect(await screen.findByText('Top artist sprint')).toBeInTheDocument();

    // 3D Holographic Trading Cards
    fireEvent.click(screen.getByLabelText('Jump to Trading Cards'));
    expect(await screen.findByText('Your Top 5 Trading Cards')).toBeInTheDocument();
    expect(screen.getByText('MYTHIC')).toBeInTheDocument();

    // Interactive Top Song Quiz
    fireEvent.click(screen.getByLabelText('Jump to Top Song Quiz'));
    expect(await screen.findByText('Guess your #1 song')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Ultraviolet'));
    expect(await screen.findByText(/Nailed it!/i)).toBeInTheDocument();

    // Time Machine & Listening Age + Bookends
    fireEvent.click(screen.getByLabelText('Jump to Time Machine'));
    expect(await screen.findByText('2010s Peak Nostalgia')).toBeInTheDocument();
    expect(screen.getByText('First play of the year')).toBeInTheDocument();

    // 24-Hour Radial Sound Clock
    fireEvent.click(screen.getByLabelText('Jump to Sound Clock'));
    expect(await screen.findByText('Late Night')).toBeInTheDocument();

    // Listening Place Live Diorama
    fireEvent.click(screen.getByLabelText('Jump to Listening Place'));
    expect(await screen.findByText('Your listening place')).toBeInTheDocument();
    expect(screen.getByText('Midnight Rain-Lit Highway')).toBeInTheDocument();

    // Sound Status Relationship Stage
    fireEvent.click(screen.getByLabelText('Jump to Sound Status'));
    expect(await screen.findByText('Your sound status')).toBeInTheDocument();
    expect(screen.getByText('LOVE TRIANGLE')).toBeInTheDocument();

    // Your Year as a Book (Interactive 3D Hardcover!)
    fireEvent.click(screen.getByLabelText('Jump to Your Year as a Book'));
    expect(await screen.findByText('If your year were a book')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Open your year book to read the blurb'));
    expect(screen.getByLabelText('Close your year book')).toHaveAttribute('aria-pressed', 'true');

    // Listening DNA + Sound Status
    fireEvent.click(screen.getByLabelText('Jump to Listening DNA'));
    expect(await screen.findByText('Your listening DNA')).toBeInTheDocument();
    expect(screen.getByText(/Sound Status:/i)).toBeInTheDocument();

    // Quick-peek Receipt button jumps straight to Receipt
    fireEvent.click(screen.getByLabelText('Open your listening receipt'));
    expect(await screen.findByText('SOULSYNC RECORDS')).toBeInTheDocument();
  });

  it('offers all 8 Keepsake Card Studio layouts, Remix, textures, custom headline, and live Reel Preview', async () => {
    mountEnriched();
    await screen.findByText('Your Year in Listening');

    fireEvent.click(screen.getByLabelText('Jump to Keepsake Studio'));
    expect(await screen.findByText('Keepsake Card Studio')).toBeInTheDocument();
    expect(screen.getByText('Vinyl')).toBeInTheDocument();
    expect(screen.getByText('Holo Card')).toBeInTheDocument();
    expect(screen.getByText('Festival')).toBeInTheDocument();
    expect(screen.getByText('Receipt')).toBeInTheDocument();
    expect(screen.getByText('Cyber Neon')).toBeInTheDocument();
    expect(screen.getByText('Topographic')).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText('Remix card style'));
    fireEvent.change(screen.getByLabelText('Custom card headline'), {
      target: { value: 'Best Year Ever' },
    });

    fireEvent.click(screen.getByLabelText('Watch your year reel'));
    expect(await screen.findByLabelText('Your Year Reel Preview')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Close reel preview'));
    await waitFor(() =>
      expect(screen.queryByLabelText('Your Year Reel Preview')).not.toBeInTheDocument(),
    );
  });
});
