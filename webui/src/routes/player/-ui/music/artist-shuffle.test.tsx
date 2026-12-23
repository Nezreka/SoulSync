/**
 * Shuffle on an artist's page: everything of theirs. their play queue stops at
 * 500 songs; an artist with more than that is shuffled by the server.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const asked: { url: string; searchParams?: Record<string, unknown> }[] = [];
const server = { hasNext: false };
const file = (id: number) => ({
  track_id: id,
  track_title: `Song ${id}`,
  album_id: 1,
  file_state: 'active',
});
vi.mock('@/app/api-client', () => ({
  apiClient: {
    get: (url: string, options?: { searchParams?: Record<string, unknown> }) => {
      asked.push({ url, searchParams: options?.searchParams });
      return {
        json: async () => {
          if (url === 'library/v2/artists/7') return { artist: { id: 7, name: 'Prince' } };
          if (url === 'library/v2/artists/7/play-queue')
            return { files: [file(1), file(2)], pagination: { has_next: server.hasNext } };
          if (url === 'library/v2/songs/shuffle')
            return { songs: [{ id: 801, title: 'Deep cut' }], seed: 'abc', next: '9.1' };
          return {};
        },
      };
    },
  },
}));
vi.mock('@tanstack/react-router', () => ({
  createFileRoute: () => (opts: Record<string, unknown>) => ({
    options: opts,
    useParams: () => ({ artistId: '7' }),
  }),
  Link: ({ children }: { children: React.ReactNode }) => <a>{children}</a>,
}));
vi.mock('../sections', () => ({ useSections: () => ({ music: true }) }));
const place = vi.hoisted(() => ({ now: null as unknown }));
vi.mock('@/platform/place', async (orig) => ({
  ...(await orig<typeof import('@/platform/place')>()),
  currentPlace: () => place.now,
}));
const player = vi.hoisted(() => ({ playItems: vi.fn(), toggleShuffle: vi.fn() }));
vi.mock('../playback/use-player', async (orig) => ({
  ...(await orig<typeof import('../playback/use-player')>()),
  playItems: player.playItems,
  getEngine: () => ({ toggleShuffle: player.toggleShuffle }),
}));

async function press(name: string) {
  const { Route } = await import('../../music/artist.$artistId');
  const Page = (Route as unknown as { options: { component: () => React.ReactNode } }).options
    .component;
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Page />
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole('button', { name }));
  await waitFor(() => expect(player.playItems).toHaveBeenCalledOnce());
  return (player.playItems.mock.calls[0][0] as { id: string }[]).map((x) => x.id);
}

beforeEach(() => {
  asked.length = 0;
  server.hasNext = false;
  place.now = null;
  vi.clearAllMocks();
});

describe('playing an artist', () => {
  it('more songs than their queue holds: shuffle goes through all of them', async () => {
    server.hasNext = true;
    expect(await press('Shuffle')).toEqual(['801']);
    expect(asked.at(-1)).toEqual({
      url: 'library/v2/songs/shuffle',
      searchParams: { artist: '7', count: 100, after: '0' },
    });
    expect(player.playItems.mock.calls[0][2]).toEqual({
      source: { view: { artist: '7' }, seed: 'abc', after: '9.1' },
    });
    expect(player.toggleShuffle).toHaveBeenCalledOnce();
  });

  it('a queue that holds them all is shuffled here, and can be put back in order', async () => {
    expect(await press('Shuffle')).toEqual(['1', '2']);
    expect(player.toggleShuffle).toHaveBeenCalledOnce();
  });

  it("a friend's server has no draw: their first songs, shuffled", async () => {
    server.hasNext = true;
    place.now = { id: 'friend' };
    expect(await press('Shuffle')).toEqual(['1', '2']);
  });

  it('play keeps their order', async () => {
    server.hasNext = true;
    expect(await press('Play')).toEqual(['1', '2']);
    expect(player.toggleShuffle).not.toHaveBeenCalled();
  });
});
