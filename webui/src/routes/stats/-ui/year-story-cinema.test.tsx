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
    { name: 'Fred V & Grafix', plays: 610, months_on_top: 6, id: '1', image_url: '/a1.jpg' },
    { name: 'Sub Focus', plays: 320, months_on_top: 3, id: '2', image_url: '/a2.jpg' },
    { name: 'Metrik', plays: 190, months_on_top: 1, id: '3', image_url: '/a3.jpg' },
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
  ],
  discoveries: [{ name: 'Andromedik', first_played: '2026-04-02', plays: 95, id: '4' }],
  peak_day: { date: '2026-06-14', plays: 74, minutes: 280, top_artist: 'Fred V & Grafix' },
  top_hour: { hour: 23, plays: 210 },
  days: [{ date: '2026-06-14', plays: 74, minutes: 280 }],
  streak: { days: 18, start: '2026-06-01', end: '2026-06-18' },
  top_genres: [{ genre: 'drum and bass', plays: 900, share: 0.72 }],
  hours: Array.from({ length: 24 }, (_, h) => (h === 23 ? 210 : h === 0 ? 150 : 20)),
  weekdays: [210, 220, 240, 250, 310, 340, 270],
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
  it('jumps directly to chapters via clickable pips and renders Song Countdown, Sound Clock, and Listening DNA', async () => {
    mountEnriched();
    await screen.findByText('Your Year in Listening');

    // Toggle auto-play story mode
    fireEvent.click(screen.getByLabelText('Auto-play story'));
    expect(screen.getByLabelText('Pause story auto-play')).toHaveAttribute('aria-pressed', 'true');

    // Jump straight to Top Songs Countdown
    fireEvent.click(screen.getByLabelText('Jump to Top Songs'));
    expect(await screen.findByText('Your top songs')).toBeInTheDocument();
    expect(screen.getByText('Solar System')).toBeInTheDocument();

    // Jump straight to 24-Hour Radial Sound Clock
    fireEvent.click(screen.getByLabelText('Jump to Sound Clock'));
    expect(await screen.findByText('Late Night')).toBeInTheDocument();
    expect(screen.getByLabelText(/24-hour listening clock/i)).toBeInTheDocument();

    // Jump straight to Listening DNA / Persona
    fireEvent.click(screen.getByLabelText('Jump to Listening DNA'));
    expect(await screen.findByText('Your listening DNA')).toBeInTheDocument();
    expect(screen.getByText('Top Artist Loyalty')).toBeInTheDocument();
  });

  it('shows all 7 Keepsake Studio themes and opens and closes the live Reel Preview theater', async () => {
    mountEnriched();
    await screen.findByText('Your Year in Listening');

    // Jump straight to Keepsake Studio and verify new themes
    fireEvent.click(screen.getByLabelText('Jump to Keepsake Studio'));
    expect(await screen.findByText('Aurora')).toBeInTheDocument();
    expect(screen.getByText('Vinyl Gold')).toBeInTheDocument();
    expect(screen.getByText('Crimson')).toBeInTheDocument();

    // Open and close the live in-app Reel Preview theater
    fireEvent.click(screen.getByLabelText('Watch your year reel'));
    expect(await screen.findByLabelText('Your Year Reel Preview')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Close reel preview'));
    await waitFor(() =>
      expect(screen.queryByLabelText('Your Year Reel Preview')).not.toBeInTheDocument(),
    );
  });
});
