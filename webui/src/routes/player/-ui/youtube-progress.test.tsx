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

  it("home youtube cards show the video, not the channel's year poster, and carry a caption", () => {
    const [card] = recentYoutubeCards([
      {
        id: 'abc',
        title: 'A long video title that runs on',
        channel_id: 'UC1',
        channel_title: 'Good Mythical Morning',
        thumbnail_url: 'https://i.ytimg.com/vi/abc/mqdefault.jpg',
        season_poster: '/api/video/poster/youtube-season/1',
        duration_seconds: 600,
      } as CatalogYoutube,
    ]);
    expect(card!.shape).toBe('wide');
    expect(card!.art).not.toContain('youtube-season');
    expect(card!.caption).toEqual({
      show: 'Good Mythical Morning',
      title: 'A long video title that runs on',
    });
  });

  it('continue watching youtube cards carry the channel and video too', async () => {
    const { continueCard } = await import('../-lib/rails');
    const card = continueCard({
      item_type: 'youtube',
      item_id: 'abc',
      position_seconds: 60,
      duration_seconds: 600,
      meta: { title: 'The video', subtitle: 'The channel', parent_id: 'UC1' },
    } as never);
    expect(card.caption).toEqual({ show: 'The channel', title: 'The video' });
    const movie = continueCard({
      item_type: 'movie',
      item_id: '1',
      meta: { title: 'Dune' },
    } as never);
    expect(movie.caption).toBeUndefined();
  });

  it('the card shows the caption, and hides it when the setting is off', async () => {
    const { Card } = await import('./kit');
    const { playerSettingsQuery } = await import('../-player.api');
    const card = {
      ...ytVideoCard(video({})),
      badge: '10:00',
      caption: { show: 'Chan', title: 'Half way' },
    };
    const shown = (on: boolean) => {
      const client = new QueryClient({
        defaultOptions: { queries: { retry: false, staleTime: Infinity } },
      });
      client.setQueryData(playerSettingsQuery().queryKey, {
        settings: { show_youtube_titles: on },
      } as never);
      return render(
        <QueryClientProvider client={client}>
          <Card card={card} />
        </QueryClientProvider>,
      );
    };
    const on = shown(true);
    expect(on.container.querySelector('[class*="cardCaptionShow"]')?.textContent).toBe('Chan');
    expect(on.getByText('10:00').getAttribute('data-top')).toBe('true');
    on.unmount();
    const off = shown(false);
    expect(off.container.querySelector('[class*="cardCaption"]')).toBeNull();
    expect(off.getByText('10:00').getAttribute('data-top')).toBeNull();
  });
});
