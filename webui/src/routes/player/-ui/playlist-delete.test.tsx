/** deleting a playlist in the player, with the files it downloaded or without */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HTTPError } from 'ky';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { PlaylistDetail } from '../-player.api';

const go = vi.hoisted(() => vi.fn());
vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: unknown }) => children,
  useNavigate: () => go,
  createFileRoute: () => (options: { component: unknown }) => ({
    options,
    useParams: () => ({ playlistId: '5' }),
  }),
}));
vi.mock('./sections', () => ({ useSections: () => ({ music: true }) }));
vi.mock('./playback/use-player', () => ({
  getEngine: () => ({}),
  playItems: vi.fn(),
  usePlayer: () => ({ item: null }),
}));

const MIX: PlaylistDetail = {
  id: 5,
  name: 'Mix',
  description: null,
  kind: 'yours',
  liked: false,
  source: null,
  owner: null,
  track_count: 0,
  image_url: null,
  cover_tiles: [],
  updated_at: null,
  role: 'owner',
  songs: [],
  duration_ms: 0,
  playable_count: 0,
};
const remove = vi.hoisted(() => vi.fn());
vi.mock('../-player.api', async (importOriginal) => {
  const real = await importOriginal<typeof import('../-player.api')>();
  return {
    ...real,
    playlistEdits: { ...real.playlistEdits, remove },
    playlistQuery: (id: number) => ({
      queryKey: ['player', 'playlist', id],
      queryFn: () => Promise.resolve(MIX),
      retry: false,
    }),
  };
});
import { Route } from '../music/playlist.$playlistId';
import { NoticeHost } from './notice';

const previews: unknown[] = [];
beforeEach(() => {
  vi.clearAllMocks();
  previews.length = 0;
  remove.mockResolvedValue({ success: true });
  window.getCurrentProfileContext = () => ({ profileId: 1, isAdmin: true }) as never;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: unknown, init?: RequestInit) => {
      if (url !== '/api/mirrored-playlists/delete-preview') return new Response('{}');
      previews.push(JSON.parse(String(init?.body)));
      return new Response(
        JSON.stringify({
          allowed: true,
          songs: 2,
          bytes: 2147483648,
          kept: 0,
          reasons: {},
          checking: false,
          token: 'tok',
        }),
      );
    }),
  );
});
afterEach(() => {
  delete window.getCurrentProfileContext;
  vi.unstubAllGlobals();
});

async function ask() {
  const Page = (Route as unknown as { options: { component: () => React.ReactNode } }).options
    .component;
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <Page />
      <NoticeHost />
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole('button', { name: 'Delete' }));
  return within(await screen.findByRole('dialog', { name: 'Delete Mix?' }));
}

describe('deleting a playlist in the player', () => {
  it('keeps the files unless the box is ticked', async () => {
    const dialog = await ask();
    expect(await dialog.findByRole<HTMLInputElement>('checkbox')).not.toBeChecked();
    expect(dialog.getByText(/The songs stay in your library/)).toBeInTheDocument();
    fireEvent.click(dialog.getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(go).toHaveBeenCalledWith({ to: '/player/music/playlists' }));
    expect(remove.mock.calls).toEqual([[5, null]]);
    expect(previews).toEqual([{ ids: [5] }]);
  });

  it('takes them along when it is, and says what went', async () => {
    remove.mockResolvedValue({
      success: true,
      files: { deleted: 2, bytes: 2147483648, failed: 0, running: false },
    });
    const dialog = await ask();
    fireEvent.click(await dialog.findByRole('checkbox'));
    expect(dialog.queryByText(/The songs stay in your library/)).toBeNull();
    fireEvent.click(dialog.getByRole('button', { name: 'Delete with files' }));
    await screen.findByText('Deleted Mix. 2 songs deleted too, 2.0 GB.');
    expect(remove.mock.calls).toEqual([[5, 'tok']]);
  });

  it('says why when the files changed meanwhile, and stays on the page', async () => {
    const stale = new HTTPError(
      new Response('', { status: 409 }),
      new Request('http://x/'),
      {} as never,
    );
    stale.message = 'The list of files is out of date. Close this and try again.';
    remove.mockRejectedValueOnce(stale).mockRejectedValueOnce(new Error('boom'));
    const dialog = await ask();
    fireEvent.click(await dialog.findByRole('checkbox'));
    fireEvent.click(dialog.getByRole('button', { name: 'Delete with files' }));
    await screen.findByText(stale.message);
    expect(screen.queryByRole('dialog')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    fireEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }),
    );
    await screen.findByText("Couldn't delete it. Try again.");
    expect(go).not.toHaveBeenCalled();
  });

  it('asks nothing about files for somebody who is no admin', async () => {
    window.getCurrentProfileContext = () => null;
    const dialog = await ask();
    expect(dialog.queryByRole('checkbox')).toBeNull();
    expect(previews).toEqual([]);
  });
});
