/**
 * Library Shuffle draws from the whole library (the server's shuffle, which
 * keeps to what this profile may play), not from the page of songs on screen.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const song = (id: number) => ({ id, title: `Song ${id}`, artist_name: 'A', album_id: 1 });
const calls: string[] = [];
const server = { shuffle: [] as unknown[] | Error, next: null as string | null };

vi.mock('@/app/api-client', () => ({
  apiClient: {
    get: (url: string) => {
      calls.push(url);
      return {
        json: async () => {
          if (url === 'library/v2/songs/shuffle') {
            if (server.shuffle instanceof Error) throw server.shuffle;
            return { songs: server.shuffle, seed: 'abc', next: server.next };
          }
          if (url === 'library/v2/songs')
            return { songs: [song(1), song(2)], pagination: { page: 1, total_count: 9000 } };
          return {};
        },
      };
    },
  },
}));
vi.mock('@tanstack/react-router', () => ({
  createFileRoute: () => (opts: Record<string, unknown>) => ({
    options: opts,
    useSearch: () => ({ tab: 'songs' }),
  }),
  useNavigate: () => () => undefined,
  Link: ({ children }: { children: React.ReactNode }) => <a>{children}</a>,
}));
const here = { music: true, visiting: false };
vi.mock('../sections', () => ({ useSections: () => here }));
const played = vi.hoisted(() => ({ playItems: vi.fn(), toggleShuffle: vi.fn() }));
vi.mock('../playback/use-player', async (orig) => ({
  ...(await orig<typeof import('../playback/use-player')>()),
  playItems: played.playItems,
  getEngine: () => ({ toggleShuffle: played.toggleShuffle }),
}));
vi.mock('./track-list', () => ({ TrackList: () => null }));
const notify = vi.hoisted(() => vi.fn());
vi.mock('../notice', () => ({ notify }));

async function shuffle() {
  const { Route } = await import('../../music/index');
  const Page = (Route as unknown as { options: { component: () => React.ReactNode } }).options
    .component;
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <Page />
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole('button', { name: 'Shuffle' }));
}
const queued = () =>
  (played.playItems.mock.calls[0][0] as { id: string }[]).map((x) => Number(x.id));

beforeEach(() => {
  calls.length = 0;
  here.visiting = false;
  server.shuffle = [song(777), song(12), song(4001)];
  server.next = null;
  vi.clearAllMocks();
});

describe('Library Shuffle', () => {
  it('plays songs drawn from the whole library', async () => {
    await shuffle();
    await waitFor(() => expect(played.playItems).toHaveBeenCalledOnce());
    expect(calls).toContain('library/v2/songs/shuffle');
    expect(queued()).toEqual([777, 12, 4001]);
    expect(played.toggleShuffle).toHaveBeenCalledOnce();
  });

  it('goes on past the songs it starts with, unless those are all there are', async () => {
    server.next = '9.120';
    await shuffle();
    await waitFor(() => expect(played.playItems).toHaveBeenCalledOnce());
    expect(played.playItems.mock.calls[0].slice(1)).toEqual([
      0,
      { source: { view: {}, seed: 'abc', after: '9.120' } },
    ]);
    server.next = null;
    fireEvent.click(screen.getByRole('button', { name: 'Shuffle' }));
    await waitFor(() => expect(played.playItems).toHaveBeenCalledTimes(2));
    expect(played.playItems.mock.calls[1].slice(1)).toEqual([0, { source: null }]);
  });

  it('says so when it could not, instead of playing the page', async () => {
    server.shuffle = new Error('down');
    await shuffle();
    await waitFor(() => expect(notify).toHaveBeenCalledOnce());
    expect(played.playItems).not.toHaveBeenCalled();
  });

  it("a friend's server has no draw: their loaded songs, as before", async () => {
    here.visiting = true;
    await shuffle();
    await waitFor(() => expect(played.playItems).toHaveBeenCalledOnce());
    expect(calls).not.toContain('library/v2/songs/shuffle');
    expect(queued()).toEqual([1, 2]);
  });
});
