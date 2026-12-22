/** the player's playlists page in your own order: pins, dragging, and the menus */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { PlaylistSummary } from '../-player.api';

const where = vi.hoisted(() => ({ kind: undefined as string | undefined }));
vi.mock('@tanstack/react-router', () => ({
  Link: ({ to, children }: { to: string; children: React.ReactNode }) => (
    <a href={to}>{children}</a>
  ),
  useNavigate: () => vi.fn(),
  createFileRoute: () => (options: { component: unknown }) => ({
    options,
    useSearch: () => ({ kind: where.kind }),
    useParams: () => ({}),
  }),
}));
vi.mock('./sections', () => ({ useSections: () => ({ music: true }) }));
vi.mock('./playback/use-player', () => ({
  getEngine: () => ({}),
  playItems: vi.fn(),
  playFromStart: vi.fn(),
  usePlayer: () => ({ item: null }),
}));

let yours: PlaylistSummary[] = [];
let mirrored: PlaylistSummary[] = [];
vi.mock('../-player.api', async (importOriginal) => {
  const real = await importOriginal<typeof import('../-player.api')>();
  return {
    ...real,
    playlistsQuery: () => ({
      queryKey: ['player', 'playlists'],
      queryFn: () => Promise.resolve({ yours, mirrored }),
      retry: false,
    }),
    discoverPlaylistsQuery: () => ({ queryKey: ['d'], queryFn: () => Promise.resolve([]) }),
  };
});

import { Route } from '../music/playlists';
import { ContextMenuHost } from './context-menu';
import { NoticeHost } from './notice';

const p = (id: number, name: string, more: Partial<PlaylistSummary> = {}): PlaylistSummary => ({
  id,
  name,
  description: null,
  kind: 'yours',
  liked: false,
  source: 'soulsync',
  owner: null,
  track_count: 3,
  image_url: null,
  cover_tiles: [],
  updated_at: `2026-01-0${10 - id}`,
  pinned: false,
  position: null,
  ...more,
});

const asked: { method?: string; url: string; body: unknown }[] = [];
let fail = false;
beforeEach(() => {
  where.kind = 'yours';
  fail = false;
  asked.length = 0;
  yours = [p(1, 'Liked Songs', { liked: true }), p(2, 'Alpha'), p(3, 'Bravo'), p(4, 'Charlie')];
  mirrored = [p(5, 'Weekly', { kind: 'mirrored', source: 'spotify' })];
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    if (init?.method) asked.push({ method: init.method, url, body });
    if (fail) return new Response('{"error":"no"}', { status: 500 });
    return new Response(
      JSON.stringify({ success: true, pinned: body?.pinned, position: body?.pinned ? 0 : null }),
    );
  });
});
afterEach(() => vi.unstubAllGlobals());

function draw() {
  const client = new QueryClient();
  const Page = Route.options.component as () => React.ReactNode;
  render(
    <QueryClientProvider client={client}>
      <Page />
      <ContextMenuHost />
      <NoticeHost />
    </QueryClientProvider>,
  );
}
const cards = () => [...document.querySelectorAll<HTMLElement>('[class*="cardWrap"]')];
const names = () =>
  cards().map((c) => c.querySelector('[class*="cardTitle"]')?.lastChild?.textContent);
const shown = (order: string[]) => waitFor(() => expect(names()).toEqual(order));
const card = (name: string) => cards()[names().indexOf(name)];
const items = () => screen.getAllByRole('menuitem').map((x) => x.textContent);
const openMenu = (name: string) => fireEvent.click(screen.getByLabelText(`More for ${name}`));
const sort = () => screen.getByLabelText<HTMLSelectElement>('Sort');
const sortBy = (value: string) => fireEvent.change(sort(), { target: { value } });

function drag(from: string, to: string, half: 'left' | 'right') {
  const target = card(to);
  target.getBoundingClientRect = () => ({ left: 100, width: 200 }) as DOMRect;
  const clientX = half === 'left' ? 120 : 280;
  fireEvent.dragStart(card(from), { dataTransfer: { setData: vi.fn(), effectAllowed: '' } });
  for (const type of ['dragover', 'drop'])
    fireEvent(target, new MouseEvent(type, { bubbles: true, cancelable: true, clientX }));
}

describe('pinning in the player', () => {
  it('pins from the card menu, right after liked songs', async () => {
    draw();
    await shown(['Liked Songs', 'Alpha', 'Bravo', 'Charlie']);
    openMenu('Charlie');
    expect(items()).toContain('Pin to the top');
    fireEvent.click(screen.getByRole('menuitem', { name: 'Pin to the top' }));
    await shown(['Liked Songs', 'Charlie', 'Alpha', 'Bravo']);
    expect(asked).toEqual([
      { method: 'POST', url: '/api/player/playlists/4/pin', body: { pinned: true } },
    ]);
    expect(within(card('Charlie')).getByLabelText('Pinned')).toBeTruthy();
    expect(await screen.findByText('Charlie is pinned to the top')).toBeTruthy();
    // and stays there whatever the sort
    sortBy('name');
    await shown(['Liked Songs', 'Charlie', 'Alpha', 'Bravo']);
    openMenu('Liked Songs');
    expect(items()).not.toContain('Pin to the top');
  });

  it('a right click opens the same menu', async () => {
    draw();
    await shown(['Liked Songs', 'Alpha', 'Bravo', 'Charlie']);
    fireEvent.contextMenu(card('Bravo'));
    expect(items()).toContain('Pin to the top');
    expect(screen.getByText('Playlist · 3 songs')).toBeTruthy();
  });

  it('says when it could not', async () => {
    fail = true;
    draw();
    await shown(['Liked Songs', 'Alpha', 'Bravo', 'Charlie']);
    openMenu('Bravo');
    fireEvent.click(screen.getByRole('menuitem', { name: 'Pin to the top' }));
    expect(await screen.findByText("Couldn't pin Bravo. Try again.")).toBeTruthy();
    expect(names()).toEqual(['Liked Songs', 'Alpha', 'Bravo', 'Charlie']);
  });

  it('the overview starts with what you pinned, from either list', async () => {
    where.kind = undefined;
    mirrored = [p(5, 'Weekly', { kind: 'mirrored', pinned: true, position: 0 })];
    draw();
    const top = within(await screen.findByLabelText('Jump back in'));
    expect(top.getAllByRole('link').map((x) => x.getAttribute('href'))).toEqual([
      '/player/music/playlist/1',
      '/player/music/playlist/5',
      '/player/music/playlist/2',
      '/player/music/playlist/3',
      '/player/music/playlist/4',
    ]);
  });
});

describe('your own order in the player', () => {
  it('drags in that sort only and saves the list without liked songs', async () => {
    draw();
    await shown(['Liked Songs', 'Alpha', 'Bravo', 'Charlie']);
    expect(card('Alpha').getAttribute('draggable')).toBeNull();
    sortBy('own');
    expect(card('Alpha').getAttribute('draggable')).toBe('true');
    expect(card('Liked Songs').getAttribute('draggable')).toBeNull();
    drag('Charlie', 'Alpha', 'left');
    await shown(['Liked Songs', 'Charlie', 'Alpha', 'Bravo']);
    expect(asked).toEqual([
      { method: 'PUT', url: '/api/player/playlists/order', body: { ids: [4, 2, 3] } },
    ]);
    // a searched list has no places to drop on
    fireEvent.change(screen.getByLabelText('Find a playlist by name'), { target: { value: 'a' } });
    expect(card('Alpha').getAttribute('draggable')).toBeNull();
  });

  it('opens in it next time, and Reset goes back', async () => {
    yours = [p(2, 'Alpha', { position: 1 }), p(3, 'Bravo', { position: 0 }), p(4, 'New one')];
    draw();
    await shown(['New one', 'Bravo', 'Alpha']);
    expect(sort().value).toBe('own');
    // picked by hand or not, there's no order of yours left to show
    sortBy('name');
    sortBy('own');
    fireEvent.click(screen.getByRole('button', { name: 'Reset' }));
    await shown(['Alpha', 'Bravo', 'New one']);
    expect(sort().value).toBe('recent');
    // the mirrored list keeps its own
    expect(asked).toEqual([
      { method: 'DELETE', url: '/api/player/playlists/order', body: { ids: [4, 3, 2] } },
    ]);
  });

  it('moves one from its menu', async () => {
    draw();
    await shown(['Liked Songs', 'Alpha', 'Bravo', 'Charlie']);
    sortBy('own');
    openMenu('Alpha');
    expect(items()).not.toContain('Move earlier');
    fireEvent.click(screen.getByRole('menuitem', { name: 'Move later' }));
    await shown(['Liked Songs', 'Bravo', 'Alpha', 'Charlie']);
    expect(asked[0].body).toEqual({ ids: [3, 2, 4] });
  });

  it('goes back to what the server has when it could not save', async () => {
    fail = true;
    draw();
    await shown(['Liked Songs', 'Alpha', 'Bravo', 'Charlie']);
    sortBy('own');
    drag('Charlie', 'Alpha', 'left');
    expect(await screen.findByText("Couldn't save that order. Try again.")).toBeTruthy();
    await shown(['Liked Songs', 'Alpha', 'Bravo', 'Charlie']);
  });
});
