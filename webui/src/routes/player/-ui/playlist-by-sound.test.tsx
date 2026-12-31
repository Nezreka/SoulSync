/**
 * a playlist in the order its songs flow in: shown, played and kept that way,
 * and put back by an undo. and under it, songs that would fit.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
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
vi.mock('./playback/use-player', () => ({
  getEngine: () => ({ toggleShuffle: vi.fn() }),
  playItems: vi.fn(),
  usePlayer: () => ({ item: null }),
}));

const server = vi.hoisted(() => ({
  flow: vi.fn(),
  suggest: vi.fn(),
  add: vi.fn(async () => ({ added: 1, duplicates: [], track_count: 4 })),
  reorder: vi.fn(async () => ({})),
}));
vi.mock('@/features/playlists/user-playlists', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  fetchFlowOrder: server.flow,
  fetchPlaylistSuggestions: server.suggest,
}));

const song = (n: number) => ({
  position: n,
  title: `Song ${n}`,
  artist: 'Band',
  album: 'Record',
  album_id: 3,
  artist_id: 2,
  duration_ms: 200000,
  image_url: null,
  added_at: null,
  track_id: 10 + n,
});
const PLAYLIST = {
  id: 5,
  name: 'Road trip',
  description: null,
  kind: 'yours',
  role: 'owner',
  track_count: 4,
  cover_tiles: [],
  songs: [song(1), song(2), song(3), song(4)],
  duration_ms: 800000,
  playable_count: 4,
} as unknown as PlaylistDetail;

vi.mock('../-player.api', async (importOriginal) => {
  const real = await importOriginal<typeof import('../-player.api')>();
  return {
    ...real,
    playlistEdits: { ...real.playlistEdits, add: server.add, reorder: server.reorder },
    playerSettingsQuery: () => ({
      queryKey: ['player', 'settings'],
      queryFn: async () => ({ settings: {} }),
    }),
    playlistQuery: (id: number) => ({
      queryKey: ['player', 'playlist', id],
      queryFn: () => Promise.resolve({ ...PLAYLIST }),
      retry: false,
    }),
  };
});

import { Route } from '../music/playlist.$playlistId';
import { NoticeHost } from './notice';
import { playItems } from './playback/use-player';

function mount() {
  const Page = (Route as unknown as { options: { component: () => React.ReactNode } }).options
    .component;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <Page />
      <NoticeHost />
    </QueryClientProvider>,
  );
}

const shown = () => screen.getAllByText(/^Song \d$/).map((x) => x.textContent);
const bySound = async () =>
  fireEvent.change(await screen.findByRole('combobox', { name: 'Sort' }), {
    target: { value: 'sound' },
  });

beforeEach(() => {
  vi.clearAllMocks();
  PLAYLIST.kind = 'yours';
  server.flow.mockResolvedValue({ order: [1, 4, 2, 3], analysed: 4, total: 4, too_long: false });
  server.suggest.mockResolvedValue({
    tracks: [],
    based_on: [],
    from_listening: false,
    more: false,
  });
});

describe('a playlist by sound', () => {
  it('shows and plays its songs in the order they flow in', async () => {
    mount();
    await bySound();
    await screen.findByText('Each song leads into the next, by sound, key and tempo');
    expect(shown()).toEqual(['Song 1', 'Song 4', 'Song 2', 'Song 3']);
    fireEvent.click(screen.getByRole('button', { name: /^Play$/ }));
    expect(vi.mocked(playItems).mock.lastCall![0].map((x) => x.id)).toEqual([
      '11',
      '14',
      '12',
      '13',
    ]);
  });

  it('keeps the order when asked, and undo is the one it had', async () => {
    mount();
    await bySound();
    fireEvent.click(await screen.findByRole('button', { name: 'Keep this order' }));
    await waitFor(() => expect(server.reorder).toHaveBeenCalledWith(5, [1, 4, 2, 3]));
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
    // where each song is now, by where it was
    await waitFor(() => expect(server.reorder).toHaveBeenLastCalledWith(5, [1, 3, 4, 2]));
  });

  it('says what it could go by, and offers nothing to keep without an order', async () => {
    server.flow.mockResolvedValue({ order: [], analysed: 1, total: 4, too_long: false });
    mount();
    await bySound();
    await screen.findByText('SoulSync hasn’t listened to enough of these songs yet');
    expect(shown()).toEqual(['Song 1', 'Song 2', 'Song 3', 'Song 4']);
    expect(screen.queryByRole('button', { name: 'Keep this order' })).toBeNull();
  });
});

describe('songs that would fit', () => {
  const fit = (name: string, id: number | null) => ({
    track_name: name,
    artist_name: 'Air',
    reason: 'Sounds like Song 1',
    in_library: id !== null,
    ...(id ? { lib2_track_id: id } : {}),
  });

  it('plays one, adds one, and asks for more', async () => {
    server.suggest.mockResolvedValueOnce({
      tracks: [fit('Alpha', 90), fit('Beta', null)],
      more: true,
    });
    server.suggest.mockResolvedValueOnce({
      tracks: [fit('Alpha', 90), fit('Gamma', 91)],
      more: false,
    });
    mount();
    const list = within(await screen.findByRole('region', { name: 'Songs that would fit' }));
    expect(list.getByText('Sounds like Song 1 · Not in your library')).toBeInTheDocument();
    expect(list.getByRole('button', { name: 'Beta, not in your library' })).toBeDisabled();
    fireEvent.click(list.getByRole('button', { name: 'Play Alpha' }));
    expect(vi.mocked(playItems).mock.lastCall![0][0]).toMatchObject({ id: '90', title: 'Alpha' });

    fireEvent.click(list.getByRole('button', { name: 'Add Alpha' }));
    await list.findByText('Added');
    expect(server.add).toHaveBeenCalledWith(5, [
      expect.objectContaining({ title: 'Alpha', artist: 'Air', lib2_track_id: 90 }),
    ]);
    // the list stays as it is under your finger
    expect(server.suggest).toHaveBeenCalledTimes(1);

    fireEvent.click(list.getByRole('button', { name: 'More like these' }));
    await list.findByText('Gamma');
    expect(server.suggest).toHaveBeenLastCalledWith(5, 1);
    expect(list.getAllByText('Alpha')).toHaveLength(1);
  });

  it('says so when it can’t be added, and it can be tried again', async () => {
    server.suggest.mockResolvedValue({ tracks: [fit('Alpha', 90)], more: false });
    server.add.mockRejectedValueOnce(new Error('offline'));
    mount();
    fireEvent.click(await screen.findByRole('button', { name: 'Add Alpha' }));
    await screen.findByText("Alpha couldn't be added. Try again in a moment");
    expect(screen.getByRole('button', { name: 'Add Alpha' })).toBeEnabled();
  });

  it('isn’t under a playlist that isn’t yours to change', async () => {
    PLAYLIST.kind = 'mirrored';
    mount();
    await screen.findByText('Road trip');
    expect(server.suggest).not.toHaveBeenCalled();
  });
});
