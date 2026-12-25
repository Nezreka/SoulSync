/** ticking several songs on a playlist in the player, sorting it, and its undo */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { PlaylistDetail, PlaylistSummary } from '../-player.api';

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: unknown }) => children,
  useNavigate: () => vi.fn(),
  createFileRoute: () => (options: { component: unknown }) => ({
    options,
    useParams: () => ({ playlistId: '5' }),
  }),
}));
vi.mock('./sections', () => ({ useSections: () => ({ music: true }) }));

const engine = vi.hoisted(() => ({ append: vi.fn(), toggleShuffle: vi.fn(), playItems: vi.fn() }));
vi.mock('./playback/use-player', () => ({
  getEngine: () => engine,
  playItems: engine.playItems,
  usePlayer: () => ({ item: null }),
}));

const song = (n: number, more = {}) => ({
  position: n,
  key: `k${n}`,
  title: `Song ${n}`,
  artist: 'Band',
  album: 'Record',
  album_id: 3,
  artist_id: 2,
  duration_ms: 200000,
  image_url: null,
  added_at: null as string | null,
  track_id: (10 + n) as number | null,
  ...more,
});
const BASE: PlaylistDetail = {
  id: 5,
  name: 'Mix',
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
  songs: [song(1), song(2), song(3)],
  duration_ms: 600000,
  playable_count: 3,
};
const list = (id: number, name: string, more = {}): PlaylistSummary => ({
  ...BASE,
  id,
  name,
  ...more,
});

let playlist = BASE;
vi.mock('../-player.api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../-player.api')>()),
  playlistQuery: (id: number) => ({
    queryKey: ['player', 'playlist', id],
    queryFn: () => Promise.resolve(playlist),
    retry: false,
  }),
  playlistsQuery: () => ({
    queryKey: ['player', 'playlists'],
    queryFn: () =>
      Promise.resolve({
        yours: [
          list(5, 'Mix'),
          list(9, 'Road trip'),
          list(11, 'Theirs', { role: 'viewer', shared_by: 'kim' }),
        ],
        mirrored: [],
      }),
    retry: false,
  }),
}));

const place = vi.hoisted(() => ({ now: null as unknown }));
vi.mock('@/platform/place', async (orig) => ({
  ...(await orig<typeof import('@/platform/place')>()),
  currentPlace: () => place.now,
}));

import { Route } from '../music/playlist.$playlistId';
import { ContextMenuHost } from './context-menu';
import { AddToPlaylistHost } from './music/add-to-playlist';
import { NoticeHost } from './notice';

const calls: { url: string; body: unknown }[] = [];
let answer: unknown;

async function open(more: Partial<PlaylistDetail> = {}) {
  playlist = { ...BASE, ...more };
  const Page = (Route as unknown as { options: { component: () => React.ReactNode } }).options
    .component;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <Page />
      <AddToPlaylistHost />
      <NoticeHost />
      <ContextMenuHost />
    </QueryClientProvider>,
  );
  await screen.findByRole('list', { name: `Songs in ${playlist.name}` });
}

beforeEach(() => {
  vi.clearAllMocks();
  calls.length = 0;
  place.now = null;
  answer = { success: true, songs: [], counts: { removed: 2 }, track_count: 1, undo: 'tok' };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      // the page asks for other things too
      if (String(url).startsWith('/api/user-playlists/') && !String(url).includes('/suggestions'))
        calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null });
      return new Response(JSON.stringify(answer));
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

const box = (n: number) =>
  screen.getByRole<HTMLInputElement>('checkbox', { name: `Select Song ${n}` });
const bar = () => screen.getByRole('toolbar', { name: 'Selected songs' });
const press = (name: string) => fireEvent.click(within(bar()).getByRole('button', { name }));
const titles = () =>
  within(screen.getByRole('list', { name: 'Songs in Mix' }))
    .getAllByRole('checkbox')
    .map((b) => b.getAttribute('aria-label'));

describe('a playlist whose service will not hand it over', () => {
  const source_problem = {
    kind: 'gone',
    text: 'Deleted on YouTube',
    detail: 'Your songs stay.',
  };

  it('says so on its page', async () => {
    await open({ source_problem });
    expect(screen.getByRole('note')).toHaveTextContent('Deleted on YouTubeYour songs stay.');
  });

  it("not on a friend's server, that is theirs to fix", async () => {
    place.now = { id: 'f' };
    await open({ source_problem });
    expect(screen.queryByRole('note')).toBeNull();
  });
});

describe('ticking songs in the player', () => {
  it('Select makes a click tick instead of play', async () => {
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'Play Song 2' }));
    expect(engine.playItems).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: 'Select' }));
    fireEvent.click(screen.getByRole('button', { name: 'Select Song 2' }));
    fireEvent.keyDown(screen.getByRole('button', { name: 'Select Song 3' }), { key: 'Enter' });
    expect(engine.playItems).toHaveBeenCalledTimes(1);
    expect([box(1).checked, box(2).checked, box(3).checked]).toEqual([false, true, true]);
  });

  it('takes them out, and the undo is on the notice', async () => {
    await open();
    fireEvent.click(box(1));
    fireEvent.click(box(3), { shiftKey: true });
    fireEvent.click(box(2));
    press('Remove');
    await screen.findByText('Took out 2 songs');
    expect(calls[0]).toEqual({
      url: '/api/user-playlists/5/tracks/batch',
      body: {
        action: 'remove',
        songs: [
          { position: 1, key: 'k1' },
          { position: 3, key: 'k3' },
        ],
      },
    });
    await waitFor(() => expect(screen.queryByRole('toolbar')).toBeNull());
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await screen.findByText('Put back the way it was');
    expect(calls.at(-1)).toEqual({ url: '/api/user-playlists/undo', body: { undo: 'tok' } });
  });

  it('moves them to another of yours: not this one, and not one you only listen to', async () => {
    answer = {
      success: true,
      songs: [],
      counts: { moved: 1 },
      track_count: 2,
      undo: 'tok2',
      to: { id: 9, name: 'Road trip', track_count: 4 },
    };
    await open();
    fireEvent.click(box(2));
    press('Move to…');
    const sheet = await screen.findByRole('dialog', { name: /Move to/ });
    await within(sheet).findByText('Road trip');
    expect(within(sheet).queryByText('Mix')).toBeNull();
    expect(within(sheet).queryByText('Theirs')).toBeNull();
    fireEvent.click(within(sheet).getByText('Road trip'));
    await screen.findByText('Moved Song 2 to Road trip');
    expect(calls.map((c) => c.body)).toEqual([
      { action: 'move', songs: [{ position: 2, key: 'k2' }], to: 9 },
    ]);
  });

  it('queues only the ones in the library', async () => {
    await open({ songs: [song(1), song(2, { track_id: null }), song(3)] });
    fireEvent.click(box(1));
    press('Select all');
    press('Add to queue');
    expect(engine.append.mock.calls[0][0].map((i: { id: string }) => i.id)).toEqual(['11', '13']);
  });

  it('a mirror and a playlist you only listen to give copies, no edits', async () => {
    await open({ role: 'viewer' });
    fireEvent.click(box(1));
    expect(
      within(bar())
        .getAllByRole('button')
        .map((b) => b.textContent),
    ).toEqual(['Select all', 'Play', 'Add to queue', 'Copy to…', 'Done']);
  });

  it("on a friend's server there is only playing: the rest would hit your own", async () => {
    place.now = { id: 'x' };
    await open();
    fireEvent.click(box(1));
    expect(
      within(bar())
        .getAllByRole('button')
        .map((b) => b.textContent),
    ).toEqual(['Select all', 'Play', 'Add to queue', 'Done']);
  });
});

describe('sorting a playlist', () => {
  const dated = [
    song(1, { title: 'Beta', added_at: '2026-01-05 10:00:00' }),
    song(2, { title: 'alpha' }),
    song(3, { title: 'Gamma', added_at: '2026-03-01 10:00:00' }),
  ];

  it('by date added: newest first, the undated last, and it plays in that order', async () => {
    await open({ songs: dated });
    fireEvent.change(screen.getByRole('combobox', { name: 'Sort' }), {
      target: { value: 'added' },
    });
    expect(titles()).toEqual(['Select Gamma', 'Select Beta', 'Select alpha']);
    expect(screen.getByText('Mar 1, 2026')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Play Beta' }));
    const [items, at] = engine.playItems.mock.calls[0];
    expect(items.map((i: { title: string }) => i.title)).toEqual(['Gamma', 'Beta', 'alpha']);
    expect(at).toBe(1);
  });

  it('offers no date when none was kept, and no dragging while sorted', async () => {
    await open();
    expect(screen.queryByRole('option', { name: 'Date added' })).toBeNull();
    const row = () => screen.getAllByRole('listitem')[0];
    expect(row().getAttribute('draggable')).toBe('true');
    act(() => {
      fireEvent.change(screen.getByRole('combobox', { name: 'Sort' }), {
        target: { value: 'title' },
      });
    });
    expect(row().getAttribute('draggable')).toBe('false');
  });

  it('plays the copy you clicked when a song is in there twice', async () => {
    await open({ songs: [song(1), song(2), song(3, { track_id: 11, title: 'Again' })] });
    fireEvent.click(screen.getByRole('button', { name: 'Play Again' }));
    expect(engine.playItems.mock.calls[0][1]).toBe(2);
  });
});

describe('getting another copy of a song', () => {
  const menu = async (n: number) => {
    fireEvent.contextMenu(screen.getAllByText(`Song ${n}`)[0]);
    return screen.findByRole('menu');
  };
  const as = (isAdmin: boolean) => {
    window.getCurrentProfileContext = () => ({ profileId: 1, isAdmin }) as never;
  };
  afterEach(() => {
    delete window.getCurrentProfileContext;
  });

  it('is in the menu of a song with a file, for an admin', async () => {
    as(true);
    await open();
    fireEvent.click(within(await menu(2)).getByText('Get another copy'));
    expect((await screen.findByRole('dialog', { name: 'Get another copy' })).textContent).toContain(
      '“Song 2” keeps its place',
    );
  });

  it("isn't for a song with no file", async () => {
    as(true);
    await open({ songs: [song(1), song(2, { track_id: null, unplayable: 'missing' })] });
    expect(within(await menu(2)).queryByText('Get another copy')).toBeNull();
  });

  it.each([
    ['anyone else', false, null],
    ["a friend's server", true, { id: 1 }],
  ])("isn't there for %s", async (_who, isAdmin, where) => {
    as(isAdmin);
    place.now = where;
    await open();
    expect(within(await menu(1)).queryByText('Get another copy')).toBeNull();
  });
});
