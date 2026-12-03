import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import { emptyYoutubeTally, isWatchHistory, parseTakeoutJson } from '../-youtube-history';
import { SpotifyHistoryImport } from './spotify-history-import';

const NOTHING = {
  success: true,
  imported: false,
  include_in_stats: true,
  plays: 0,
  first_played: null,
  last_played: null,
  artists: 0,
  matched: 0,
  linked: 0,
  max_batch: 5000,
};

const TAKEOUT = [
  {
    header: 'YouTube Music',
    title: 'Watched Schism',
    titleUrl: 'https://music.youtube.com/watch?v=abcdefghijk',
    subtitles: [{ name: 'Tool - Topic', url: 'https://www.youtube.com/channel/x' }],
    time: '2024-01-15T08:20:45.123Z',
    products: ['YouTube'],
  },
  {
    header: 'YouTube',
    title: 'Watched How to fix a bike',
    subtitles: [{ name: 'Bike Guy' }],
    time: '2024-01-14T08:00:00Z',
  },
  {
    header: 'YouTube Music',
    title: 'Watched a video that has been removed',
    time: '2024-01-13T08:00:00Z',
  },
];

describe('youtube music takeout', () => {
  it('keeps only youtube music plays, with their channel', () => {
    const tally = emptyYoutubeTally();
    expect(parseTakeoutJson(TAKEOUT, tally)).toEqual([
      {
        time: '2024-01-15T08:20:45.123Z',
        title: 'Watched Schism',
        channel: 'Tool - Topic',
        header: 'YouTube Music',
        url: 'https://music.youtube.com/watch?v=abcdefghijk',
      },
    ]);
    expect(tally).toMatchObject({ kept: 1, videos: 1, removed: 1 });
    expect(isWatchHistory('Takeout/YouTube and YouTube Music/history/watch-history.json')).toBe(
      true,
    );
    expect(isWatchHistory('Takeout/YouTube and YouTube Music/history/search-history.json')).toBe(
      false,
    );
  });

  it('the dialog sends only the music plays and says what stayed here', async () => {
    const sent: { rows: unknown[] }[] = [];
    server.use(
      http.get('/api/listening-import/youtube', () => HttpResponse.json(NOTHING)),
      http.post('/api/listening-import/youtube/batch', async ({ request }) => {
        sent.push((await request.json()) as { rows: unknown[] });
        return HttpResponse.json({ success: true, received: 1, kept: 1, added: 1, merged: 0 });
      }),
      http.post('/api/listening-import/youtube/finish', () =>
        HttpResponse.json({
          ...NOTHING,
          imported: true,
          plays: 1,
          first_played: '2024-01-15 08:20:45',
          last_played: '2024-01-15 08:20:45',
          artists: 1,
        }),
      ),
    );
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <SpotifyHistoryImport source="youtube" onClose={vi.fn()} />
      </QueryClientProvider>,
    );
    expect(
      screen.getByRole('heading', { name: 'Import YouTube Music history' }),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/watch-history\.json here/i), {
      target: { files: [new File([JSON.stringify(TAKEOUT)], 'watch-history.json')] },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Import' }));
    expect(await screen.findByText(/1 play in 2024, 1 artist/)).toBeInTheDocument();
    expect(screen.getByText('Left out: 1 YouTube video, 1 removed video.')).toBeVisible();
    expect(sent).toHaveLength(1);
    expect(sent[0].rows).toHaveLength(1);
  });
});
