import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  act,
  createEvent,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const edits = vi.hoisted(() => ({ add: vi.fn(), removeSongs: vi.fn() }));
const notify = vi.hoisted(() => vi.fn());
const lists = vi.hoisted(() => ({ now: { yours: [], folders: [], mirrored: [] } as object }));

vi.mock('@tanstack/react-router', () => ({
  Link: ({ to, params, children, ...rest }: Record<string, never>) => (
    <a
      href={String(to).replace(
        '$playlistId',
        (params as { playlistId?: string })?.playlistId ?? '',
      )}
      {...rest}
    >
      {children}
    </a>
  ),
  useRouterState: () => '/player/music/playlist/2',
}));
vi.mock('../-player.api', () => ({
  playlistEdits: edits,
  playlistsQuery: () => ({
    queryKey: ['player', 'playlists'],
    queryFn: () => Promise.resolve(lists.now),
  }),
}));
vi.mock('./notice', () => ({ notify }));
vi.mock('./playback/album-queue', () => ({
  fetchAlbumQueue: (_: unknown, id: number) =>
    Promise.resolve({
      items: [1, 2].map((n) => ({
        type: 'track',
        id: String(n),
        title: `Song ${n} of ${id}`,
        subtitle: 'Someone',
      })),
    }),
}));

import { carryAlbum, carrySongs } from '../-lib/song-drag';
import { SidePlaylists } from './side-playlists';

const list = (id: number, name: string, more: object = {}) => ({
  id,
  name,
  liked: false,
  cover_tiles: [],
  image_url: null,
  track_count: 3,
  ...more,
});
const LATE = { title: 'Late Night', artist: 'The Nobodies' };

/** jsdom has no DataTransfer */
function bag() {
  const kept = new Map<string, string>();
  return {
    get types() {
      return [...kept.keys()];
    },
    setData: (k: string, v: string) => void kept.set(k, v),
    getData: (k: string) => kept.get(k) ?? '',
    setDragImage: vi.fn(),
    effectAllowed: '',
    dropEffect: '',
  };
}
function drop(on: HTMLElement, data: ReturnType<typeof bag>) {
  const over = createEvent.dragOver(on);
  Object.defineProperty(over, 'dataTransfer', { value: data });
  fireEvent(on, over);
  const taken = over.defaultPrevented;
  const dropped = createEvent.drop(on);
  Object.defineProperty(dropped, 'dataTransfer', { value: data });
  fireEvent(on, dropped);
  return taken;
}
const carrying = (songs: object[]) => {
  const data = bag();
  carrySongs({ dataTransfer: data } as never, songs as never, false);
  return data;
};
async function show(now: object, collapsed = false) {
  lists.now = now;
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SidePlaylists collapsed={collapsed} />
    </QueryClientProvider>,
  );
  return screen.findByRole('group', { name: 'Your playlists' }, { timeout: 3000 });
}

beforeEach(() => {
  localStorage.clear();
  edits.add.mockReset().mockResolvedValue({ added: 1 });
  edits.removeSongs.mockReset().mockResolvedValue({});
  notify.mockReset();
});
afterEach(() => vi.restoreAllMocks());

it('takes a song dropped on a playlist, and back out again', async () => {
  await show({ yours: [list(1, 'Gym'), list(2, 'Rain')], folders: [], mirrored: [] });
  expect(screen.getByRole('link', { name: /Rain/ }).getAttribute('aria-current')).toBe('page');
  expect(drop(screen.getByRole('link', { name: /Gym/ }), carrying([LATE]))).toBe(true);
  await waitFor(() => expect(notify).toHaveBeenCalled());
  expect(edits.add).toHaveBeenCalledWith(1, [LATE]);
  const [text, , action] = notify.mock.calls[0];
  expect(text).toBe('Late Night added to Gym');
  await act(async () => action.run());
  expect(edits.removeSongs).toHaveBeenCalledWith(1, [LATE]);
});

it('offers no undo when some were in it before, and says when all were', async () => {
  await show({ yours: [list(1, 'Gym')], folders: [], mirrored: [] });
  const gym = screen.getByRole('link', { name: /Gym/ });
  drop(gym, carrying([LATE, { title: 'Other', artist: 'B' }]));
  await waitFor(() => expect(notify).toHaveBeenCalledWith('1 song added to Gym', 'info', null));
  edits.add.mockResolvedValue({ added: 0 });
  drop(gym, carrying([LATE]));
  await waitFor(() => expect(notify).toHaveBeenLastCalledWith('Already in Gym'));
});

it('takes a whole album by its card', async () => {
  await show({ yours: [list(1, 'Gym')], folders: [], mirrored: [] });
  edits.add.mockResolvedValue({ added: 2 });
  const card = document.createElement('a');
  card.setAttribute('href', '/player/music/album/77?from=x');
  const data = bag();
  carryAlbum({ target: card, dataTransfer: data } as never);
  expect(drop(screen.getByRole('link', { name: /Gym/ }), data)).toBe(true);
  await waitFor(() => expect(edits.add).toHaveBeenCalled());
  expect(edits.add.mock.calls[0][1].map((x: { title: string }) => x.title)).toEqual([
    'Song 1 of 77',
    'Song 2 of 77',
  ]);
});

it('leaves alone what is no song, and a playlist you may only listen to', async () => {
  await show({
    yours: [list(1, 'Gym'), list(2, 'Theirs', { role: 'viewer' })],
    folders: [],
    mirrored: [],
  });
  const link = bag();
  link.setData('text/uri-list', 'https://example.org');
  expect(drop(screen.getByRole('link', { name: /Gym/ }), link)).toBe(false);
  expect(drop(screen.getByRole('link', { name: /Theirs/ }), carrying([LATE]))).toBe(false);
  expect(edits.add).not.toHaveBeenCalled();
});

it('keeps folders, closed until you open them', async () => {
  const now = {
    yours: [list(1, 'Gym'), list(2, 'Deep', { folder_id: 9 })],
    folders: [
      { id: 8, name: 'Work', parent_id: null },
      { id: 9, name: 'Focus', parent_id: 8 },
      { id: 10, name: 'Nothing in it', parent_id: null },
    ],
    mirrored: [],
  };
  await show(now);
  expect(screen.queryByText('Nothing in it')).toBeNull();
  expect(screen.queryByRole('link', { name: /Deep/ })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Work' }));
  fireEvent.click(screen.getByRole('button', { name: 'Focus' }));
  expect(
    within(screen.getByRole('group', { name: 'Focus' })).getByRole('link', { name: /Deep/ }),
  ).toBeTruthy();
  expect(JSON.parse(localStorage.getItem('soulsync:player-side-folders')!)).toEqual([8, 9]);
});

it('shows the covers alone in a narrow sidebar, by name for a reader', async () => {
  await show(
    {
      yours: [list(1, 'Gym', { folder_id: 9 })],
      folders: [{ id: 9, name: 'Focus', parent_id: null }],
      mirrored: [],
    },
    true,
  );
  expect(screen.getByRole('link', { name: 'Gym' }).getAttribute('title')).toBe('Gym');
});
