/**
 * a youtube card shows the watched bar like a movie or an episode: the
 * server sends where the profile is in each video (position_seconds,
 * watched), the card draws a bar while it's part watched and the check once
 * it's done.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { CatalogYoutube, YtVideo } from '../-player.types';

import { recentYoutubeCards, withWatched, ytVideoCard, youtubeProgress } from '../-lib/rails';

vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => vi.fn(),
  Link: ({ to, children }: { to: string; children: React.ReactNode }) => (
    <a href={to}>{children}</a>
  ),
}));

const video = (patch: Partial<YtVideo>): YtVideo => ({
  id: 'abc',
  title: 'Half way',
  channel_id: 'UC1',
  channel_title: 'Chan',
  thumbnail: 'https://i.ytimg.com/vi/abc/mqdefault.jpg',
  duration_seconds: 600,
  published_at: null,
  views: null,
  downloaded: true,
  ...patch,
});

describe('youtube watched bar', () => {
  it('a part watched video gets a bar, a finished one the check', () => {
    expect(ytVideoCard(video({ position_seconds: 150 })).progress).toBe(0.25);
    const done = ytVideoCard(video({ position_seconds: 0, watched: true }));
    expect(done.progress).toBeUndefined();
    expect(done.have).toBe('Watched');
    // never played, or an older server that sends nothing: no bar
    expect(ytVideoCard(video({ position_seconds: 0 })).progress).toBeUndefined();
    expect(ytVideoCard(video({})).progress).toBeUndefined();
    expect(ytVideoCard(video({})).have).toBe('Downloaded: plays from your library');
    // no length known: no bar rather than a wrong one
    expect(youtubeProgress({ position_seconds: 90, duration_seconds: null })).toBeUndefined();
  });

  it('the home row youtube cards carry the bar too', () => {
    const [card] = recentYoutubeCards([
      {
        id: 'abc',
        title: 'Half way',
        channel_id: 'UC1',
        channel_title: 'Chan',
        thumbnail_url: null,
        duration_seconds: 1000,
        position_seconds: 500,
        watched: false,
      } as CatalogYoutube,
    ]);
    expect(withWatched([card!], { movie: [], episode: [], youtube: [] })[0]!.progress).toBe(0.5);
  });

  it('the card draws it', async () => {
    const { Card } = await import('./kit');
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <Card card={ytVideoCard(video({ position_seconds: 300 }))} />
      </QueryClientProvider>,
    );
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('50');
  });
});
