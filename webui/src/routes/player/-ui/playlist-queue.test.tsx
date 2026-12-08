/**
 * a playlist page queues the whole playlist: Play next and Add to queue, only
 * while something plays (with nothing playing, Play already starts it), and
 * only the songs in the library.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { PlaylistDetail } from '../-player.api';

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: unknown }) => children,
  useNavigate: () => vi.fn(),
  createFileRoute: () => (options: { component: unknown }) => ({
    options,
    useParams: () => ({ playlistId: '5' }),
  }),
}));
vi.mock('./sections', () => ({ useSections: () => ({ music: true }) }));

const engine = vi.hoisted(() => ({
  playing: false,
  playNext: vi.fn(),
  append: vi.fn(),
  toggleShuffle: vi.fn(),
}));
vi.mock('./playback/use-player', () => ({
  getEngine: () => engine,
  playItems: vi.fn(),
  usePlayer: () => (engine.playing ? { item: { type: 'track', id: '1' } } : { item: null }),
}));

const song = (n: number, track: number | null) => ({
  position: n,
  title: `Song ${n}`,
  artist: 'Band',
  album: 'Record',
  album_id: 3,
  artist_id: 2,
  duration_ms: 200000,
  image_url: null,
  added_at: null,
  track_id: track,
});
const PLAYLIST: PlaylistDetail = {
  id: 5,
  name: 'Road trip',
  description: null,
  kind: 'yours',
  liked: false,
  source: null,
  owner: null,
  track_count: 3,
  image_url: null,
  cover_tiles: [],
  updated_at: null,
  role: 'owner',
  songs: [song(1, 11), song(2, null), song(3, 13)],
  duration_ms: 600000,
  playable_count: 2,
};

vi.mock('../-player.api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../-player.api')>()),
  playlistQuery: (id: number) => ({
    queryKey: ['player', 'playlist', id],
    queryFn: () => Promise.resolve(PLAYLIST),
    retry: false,
  }),
}));

import { Route } from '../music/playlist.$playlistId';

function mount() {
  const Page = (Route as unknown as { options: { component: () => React.ReactNode } }).options
    .component;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <Page />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  engine.playing = false;
  engine.playNext.mockClear();
  engine.append.mockClear();
});

describe('queueing a whole playlist', () => {
  it('offers nothing extra while nothing plays: Play starts it', async () => {
    mount();
    await screen.findByText('Road trip');
    expect(screen.queryByRole('button', { name: /Play next/ })).toBeNull();
    expect(screen.queryByRole('button', { name: /Add to queue/ })).toBeNull();
  });

  it('Play next and Add to queue take the songs in the library, in order', async () => {
    engine.playing = true;
    mount();
    fireEvent.click(await screen.findByRole('button', { name: /Play next/ }));
    expect(engine.playNext.mock.calls[0][0].map((i: { id: string }) => i.id)).toEqual(['11', '13']);
    fireEvent.click(screen.getByRole('button', { name: /Add to queue/ }));
    await waitFor(() => expect(engine.append).toHaveBeenCalledTimes(1));
    expect(engine.append.mock.calls[0][0].map((i: { id: string }) => i.id)).toEqual(['11', '13']);
  });
});
