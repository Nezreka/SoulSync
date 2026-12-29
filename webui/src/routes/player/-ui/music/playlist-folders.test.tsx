/** playlist folders on the player's playlists page: opening, filling, making and deleting them */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { asTree, CARRIES, pathTo, withInner } from '@/features/playlists/folders';

import { playlistEdits, type PlaylistSummary } from '../../-player.api';

const at = vi.hoisted(() => ({ search: {} as { kind?: string; folder?: number } }));
vi.mock('@tanstack/react-router', () => ({
  Link: ({ to, children, ...rest }: { to: string; children: React.ReactNode }) => (
    <a href={to} {...rest}>
      {children}
    </a>
  ),
  useNavigate: () => vi.fn(),
  createFileRoute: () => (options: object) => ({
    options,
    useSearch: () => at.search,
    useParams: () => ({}),
  }),
}));
vi.mock('../sections', () => ({ useSections: () => ({ music: true }) }));
vi.mock('../playback/use-player', () => ({
  getEngine: () => ({}),
  playItems: vi.fn(),
  playFromStart: vi.fn(),
  usePlayer: () => ({ item: null }),
}));
const p = (id: number, name: string, more: Partial<PlaylistSummary> = {}) =>
  ({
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
    updated_at: `2026-01-0${9 - id}`,
    folder_id: null,
    ...more,
  }) as PlaylistSummary;
const shelf = vi.hoisted(() => ({ now: {} as Record<string, unknown[]> }));
vi.mock('../../-player.api', async (original) => ({
  ...(await original<typeof import('../../-player.api')>()),
  playlistsQuery: () => ({
    queryKey: ['player', 'playlists'],
    queryFn: () => Promise.resolve(structuredClone(shelf.now)),
    retry: false,
  }),
  discoverPlaylistsQuery: () => ({ queryKey: ['d'], queryFn: () => Promise.resolve([]) }),
}));

import { Route } from '../../music/playlists';
import { ContextMenuHost } from '../context-menu';
import { NoticeHost } from '../notice';
import { FolderHost } from './playlist-folders';

const FOLDERS = [
  { id: 1, name: 'Work', parent_id: null },
  { id: 2, name: 'Gym', parent_id: 1 },
  { id: 3, name: 'Kids', parent_id: null },
];
const asked: { method?: string; url: string; body: unknown }[] = [];
let refuse = '';
beforeEach(() => {
  at.search = {};
  asked.length = 0;
  refuse = '';
  shelf.now = {
    yours: [p(1, 'Loose'), p(2, 'Focus', { folder_id: 1 }), p(3, 'Legs', { folder_id: 2 })],
    mirrored: [p(4, 'Weekly', { kind: 'mirrored', source: 'spotify', folder_id: 2 })],
    folders: FOLDERS,
  };
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    if (init?.method)
      asked.push({
        method: init.method,
        url,
        body: init.body ? JSON.parse(String(init.body)) : null,
      });
    return refuse
      ? new Response(JSON.stringify({ error: refuse }), { status: 400 })
      : new Response(
          JSON.stringify({ success: true, folder: { id: 9, name: 'New', parent_id: null } }),
        );
  });
});
afterEach(() => vi.unstubAllGlobals());

function draw() {
  const Page = (Route as unknown as { options: { component: React.ComponentType } }).options
    .component;
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Page />
      <ContextMenuHost />
      <FolderHost />
      <NoticeHost />
    </QueryClientProvider>,
  );
}
const cards = () => [...document.querySelectorAll<HTMLElement>('[class*="cardWrap"]')];
const names = () => cards().map((c) => c.querySelector('[class*="cardTitle"]')?.textContent);
const card = (name: string) => cards()[names().indexOf(name)];
const menu = async (name: string, item: string) => {
  fireEvent.click(await screen.findByLabelText(`More for ${name}`));
  fireEvent.click(await screen.findByRole('menuitem', { name: item }));
};

describe('the shelf', () => {
  it('shows folders first and only what is in none', async () => {
    draw();
    await waitFor(() => expect(names()).toEqual(['Work', 'Kids', 'Loose']));
    expect(within(card('Work')).getByText('3 playlists')).toBeInTheDocument();
    expect(within(card('Kids')).getByText('Empty')).toBeInTheDocument();
  });

  it('keeps to folders with something mirrored under Mirrored', async () => {
    at.search = { kind: 'mirrored' };
    draw();
    await waitFor(() => expect(names()).toEqual(['Work']));
  });

  it('searches in every folder', async () => {
    draw();
    await waitFor(() => expect(names()).toContain('Loose'));
    fireEvent.change(screen.getByLabelText('Find a playlist by name'), {
      target: { value: 'leg' },
    });
    expect(names()).toEqual(['Legs']);
  });

  it('shows everything when the folder it was in is gone', async () => {
    shelf.now.folders = [];
    at.search = { folder: 2 };
    draw();
    await waitFor(() => expect(names()).toEqual(['Loose', 'Focus', 'Legs', 'Weekly']));
  });
});

describe('an open folder', () => {
  it('shows its folders, then its playlists, and the way back', async () => {
    at.search = { folder: 1 };
    draw();
    expect(await screen.findByRole('heading', { name: 'Work' })).toBeInTheDocument();
    expect(names()).toEqual(['Gym', 'Focus']);
    expect(screen.queryByRole('tab')).toBeNull();
  });

  it('names every folder above it', async () => {
    at.search = { folder: 2 };
    draw();
    const way = within(await screen.findByRole('navigation', { name: 'Folders' }));
    expect(way.getAllByRole('link').map((x) => [x.textContent, x.getAttribute('href')])).toEqual([
      ['Playlists', '/player/music/playlists'],
      ['Work', '/player/music/playlists?folder=1'],
    ]);
    expect(names()).toEqual(['Legs', 'Weekly']);
  });
});

describe('changing them', () => {
  it('puts a playlist in one from its menu', async () => {
    draw();
    await menu('Loose', 'Put in a folder');
    const sheet = within(await screen.findByRole('dialog', { name: 'Move to a folder' }));
    expect(await sheet.findByText('Gym')).toBeInTheDocument();
    expect(sheet.getByText('No folder').closest('button')).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(sheet.getByText('Kids'));
    await waitFor(() =>
      expect(asked).toEqual([
        { method: 'PUT', url: '/api/player/playlists/1/folder', body: { folder_id: 3 } },
      ]),
    );
    expect(await screen.findByText('Loose is in Kids')).toBeInTheDocument();
  });

  it('makes one for a playlist and puts it in', async () => {
    draw();
    await menu('Loose', 'Put in a folder');
    fireEvent.click(
      within(await screen.findByRole('dialog', { name: 'Move to a folder' })).getByText(
        'New folder',
      ),
    );
    fireEvent.change(await screen.findByLabelText('Name'), { target: { value: ' New ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Make it' }));
    await waitFor(() => expect(asked).toHaveLength(2));
    expect(asked.map((x) => [x.url, x.body])).toEqual([
      ['/api/player/playlists/folders', { name: 'New', parent_id: null }],
      ['/api/player/playlists/1/folder', { folder_id: 9 }],
    ]);
  });

  it('makes a new playlist in the folder you are in', async () => {
    at.search = { folder: 2 };
    vi.spyOn(playlistEdits, 'create').mockResolvedValue({ id: 7 } as never);
    draw();
    fireEvent.click(await screen.findByRole('button', { name: 'New playlist' }));
    fireEvent.change(await screen.findByLabelText('Name'), { target: { value: 'Arms' } });
    fireEvent.click(screen.getByRole('button', { name: 'Make it' }));
    await waitFor(() =>
      expect(asked).toEqual([
        { method: 'PUT', url: '/api/player/playlists/7/folder', body: { folder_id: 2 } },
      ]),
    );
  });

  it('takes a playlist dropped on it', async () => {
    draw();
    await waitFor(() => expect(names()).toContain('Kids'));
    const held: Record<string, string> = {};
    const dataTransfer = {
      effectAllowed: '',
      setData: (type: string, value: string) => (held[type] = value),
      getData: (type: string) => held[type] ?? '',
      get types() {
        return Object.keys(held);
      },
    };
    fireEvent.dragStart(card('Loose'), { dataTransfer });
    expect(held[CARRIES]).toBe('1');
    fireEvent.dragOver(card('Kids'), { dataTransfer });
    expect(card('Kids')).toHaveAttribute('data-over');
    fireEvent.drop(card('Kids'), { dataTransfer });
    await waitFor(() => expect(asked[0]?.body).toEqual({ folder_id: 3 }));
  });

  it('never offers a folder itself or what is in it', async () => {
    draw();
    await menu('Work', 'Move to a folder');
    const sheet = within(await screen.findByRole('dialog', { name: 'Move to a folder' }));
    expect(await sheet.findByText('Kids')).toBeInTheDocument();
    expect(sheet.queryByText('Gym')).toBeNull();
  });

  it('asks before deleting one, and says what the server refused', async () => {
    refuse = 'That folder is gone.';
    draw();
    await menu('Kids', 'Delete folder');
    expect(await screen.findByText(/Your playlists stay/)).toBeInTheDocument();
    expect(asked).toEqual([]);
    fireEvent.click(screen.getByRole('button', { name: 'Delete folder' }));
    expect(await screen.findByText('That folder is gone.')).toBeInTheDocument();
    expect(asked[0]).toMatchObject({ method: 'DELETE', url: '/api/player/playlists/folders/3' });
  });
});

describe('the tree', () => {
  it('finds its way both ways and stops at a loop', () => {
    expect(asTree(FOLDERS).map((x) => [x.folder.name, x.depth])).toEqual([
      ['Work', 0],
      ['Gym', 1],
      ['Kids', 0],
    ]);
    expect([...withInner(FOLDERS, 1)]).toEqual([1, 2]);
    expect(pathTo(FOLDERS, 2).map((f) => f.name)).toEqual(['Work', 'Gym']);
    const loop = [
      { id: 1, name: 'a', parent_id: 2 },
      { id: 2, name: 'b', parent_id: 1 },
    ];
    expect(pathTo(loop, 1)).toHaveLength(2);
    expect(withInner(loop, 1).size).toBe(2);
  });
});
