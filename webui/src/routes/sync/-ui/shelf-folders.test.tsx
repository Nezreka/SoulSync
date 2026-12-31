/** playlist folders on the playlists page: the same ones the player has */

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useCallback, useMemo, useRef } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { mirroredPipelineStateWriter } from '../-sync.mirrored';
import { SYNC_SOURCES } from '../-sync.sources';
import { useMirroredPipeline } from '../-sync.use-pipeline';
import { useSourceVertical } from '../-sync.use-vertical';
import { MirroredTab } from './mirrored-tab';
import { placedAmong } from './shelf-folders';

type Folder = { id: number; name: string; parent_id: number | null };
let folders: Folder[] = [];
let rows: Record<string, unknown>[] = [];
let refuse = '';
const asked: [string, string, unknown][] = [];
const toast = vi.fn();
const confirm = vi.fn(async () => true);

const row = (id: number, name: string, folder_id: number | null = null, more = {}) => ({
  id,
  name,
  source: 'tidal',
  source_playlist_id: `t${id}`,
  track_count: 10,
  total_count: 10,
  discovered_count: 10,
  updated_at: `2026-01-0${9 - id}T10:00:00Z`,
  pinned: false,
  position: null,
  folder_id,
  ...more,
});

beforeEach(() => {
  asked.length = 0;
  refuse = '';
  toast.mockClear();
  confirm.mockClear();
  folders = [
    { id: 7, name: 'Gym', parent_id: null },
    { id: 8, name: 'Legs', parent_id: 7 },
  ];
  rows = [row(1, 'Alpha'), row(2, 'Bravo', 7), row(3, 'Charlie', 8), row(4, 'Delta')];
  Object.assign(window, { showToast: toast, showConfirmDialog: confirm });
  vi.stubGlobal('fetch', async (raw: string, init?: RequestInit) => {
    const url = String(raw).split('?')[0]!;
    const method = init?.method ?? 'GET';
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    if (method !== 'GET') asked.push([method, url, body]);
    if (url === '/api/mirrored-playlists') return new Response(JSON.stringify(rows));
    if (url.startsWith('/api/player/playlists')) {
      if (refuse) return new Response(JSON.stringify({ error: refuse }), { status: 400 });
      const id = Number(/folders\/(\d+)$/.exec(url)?.[1]);
      if (method === 'POST') {
        const folder = { id: 9, ...body };
        folders = [...folders, folder];
        return new Response(JSON.stringify({ success: true, folder }));
      }
      if (method === 'PATCH') folders = folders.map((x) => (x.id === id ? { ...x, ...body } : x));
      if (method === 'DELETE') {
        const up = folders.find((x) => x.id === id)?.parent_id ?? null;
        folders = folders
          .filter((x) => x.id !== id)
          .map((x) => (x.parent_id === id ? { ...x, parent_id: up } : x));
      }
      return new Response(JSON.stringify({ success: true, folders }));
    }
    return new Response('{}');
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  Object.assign(window, { showToast: undefined, showConfirmDialog: undefined });
});

function Harness() {
  const vertical = useSourceVertical(SYNC_SOURCES.mirrored);
  const reloadRef = useRef<(() => void) | undefined>(undefined);
  const onState = useMemo(() => mirroredPipelineStateWriter(vertical), [vertical]);
  const reload = useCallback(() => reloadRef.current?.(), []);
  const pipeline = useMirroredPipeline({ onState, reload });
  return (
    <MirroredTab
      vertical={vertical}
      onOpen={() => {}}
      pipeline={pipeline}
      registerReload={(fn) => {
        reloadRef.current = fn;
      }}
    />
  );
}

const cards = () => [...document.querySelectorAll<HTMLElement>('.library-grid .plc')];
const names = () => cards().map((c) => c.querySelector('.plc-name')?.lastChild?.textContent);
const card = (name: string) => cards()[names().indexOf(name)]!;
const shown = (order: string[]) => waitFor(() => expect(names()).toEqual(order));
const tile = (name: string) => screen.getByRole('button', { name: new RegExp(`^${name}`) });
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
const sheet = () => within(screen.getByRole('dialog'));
function choose(name: string, label: string) {
  fireEvent.click(card(name).querySelector('.plc-more') as HTMLElement);
  fireEvent.click(screen.getByRole('menuitem', { name: label }));
}
const open = async () => {
  render(<Harness />);
  await shown(['Alpha', 'Delta']);
};

describe('folders on the playlists page', () => {
  it('shows the folders, what they hold, and the way back', async () => {
    await open();
    expect(tile('Gym').textContent).toContain('2 playlists');
    fireEvent.click(tile('Gym'));
    await shown(['Bravo']);
    fireEvent.click(tile('Legs'));
    await shown(['Charlie']);
    const path = within(screen.getByRole('navigation', { name: 'Where you are' }));
    fireEvent.click(path.getByRole('button', { name: 'Gym' }));
    await shown(['Bravo']);
    press('All playlists');
    await shown(['Alpha', 'Delta']);
  });

  it('a search looks through all of them', async () => {
    await open();
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'charlie' } });
    await shown(['Charlie']);
  });

  it('puts a playlist in one from its menu, and takes it out', async () => {
    await open();
    choose('Alpha', 'Move to a folder');
    fireEvent.click(sheet().getByRole('button', { name: 'Legs' }));
    await shown(['Delta']);
    fireEvent.click(tile('Gym'));
    fireEvent.click(tile('Legs'));
    await shown(['Alpha', 'Charlie']);
    choose('Alpha', 'Move to a folder');
    fireEvent.click(sheet().getByRole('button', { name: 'No folder' }));
    await shown(['Charlie']);
    expect(asked).toEqual([
      ['PUT', '/api/player/playlists/1/folder', { folder_id: 8 }],
      ['PUT', '/api/player/playlists/1/folder', { folder_id: null }],
    ]);
  });

  it('takes a dragged card', async () => {
    await open();
    expect(card('Alpha').draggable).toBe(true);
    const dataTransfer = {
      types: ['application/x-soulsync-playlist'],
      getData: () => '4',
    };
    fireEvent.dragOver(tile('Gym'), { dataTransfer });
    expect(tile('Gym').hasAttribute('data-over')).toBe(true);
    fireEvent.drop(tile('Gym'), { dataTransfer });
    await shown(['Alpha']);
    expect(asked).toEqual([['PUT', '/api/player/playlists/4/folder', { folder_id: 7 }]]);
  });

  it('makes one, also on the way of moving a playlist', async () => {
    await open();
    press('+ New folder');
    fireEvent.change(sheet().getByRole('textbox'), { target: { value: ' Trips ' } });
    fireEvent.click(sheet().getByRole('button', { name: 'Create' }));
    await waitFor(() => expect(tile('Trips')).toBeTruthy());
    choose('Alpha', 'Move to a folder');
    fireEvent.click(sheet().getByRole('button', { name: '+ New folder' }));
    fireEvent.change(sheet().getByRole('textbox'), { target: { value: 'More' } });
    fireEvent.click(sheet().getByRole('button', { name: 'Create' }));
    await shown(['Delta']);
    expect(asked).toEqual([
      ['POST', '/api/player/playlists/folders', { name: 'Trips', parent_id: null }],
      ['POST', '/api/player/playlists/folders', { name: 'More', parent_id: null }],
      ['PUT', '/api/player/playlists/1/folder', { folder_id: 9 }],
    ]);
  });

  it('renames, moves and deletes the open one', async () => {
    await open();
    fireEvent.click(tile('Gym'));
    fireEvent.click(tile('Legs'));
    press('Rename');
    fireEvent.change(sheet().getByRole('textbox'), { target: { value: 'Arms' } });
    fireEvent.click(sheet().getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.getByText('Arms')).toBeTruthy());
    press('Move');
    // not into itself
    expect(sheet().queryByRole('button', { name: 'Arms' })).toBeNull();
    fireEvent.click(sheet().getByRole('button', { name: 'No folder' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    press('Delete folder');
    await shown(['Alpha', 'Charlie', 'Delta']);
    expect(confirm).toHaveBeenCalledOnce();
    expect(asked.map(([method]) => method)).toEqual(['PATCH', 'PATCH', 'DELETE']);
  });

  it('moves several at once', async () => {
    await open();
    press('Select');
    press('Select all visible (2)');
    press('Move to a folder');
    expect(sheet().getByText('Move 2 playlists to')).toBeTruthy();
    fireEvent.click(sheet().getByRole('button', { name: 'Gym' }));
    await shown([]);
    expect(asked.map(([, url]) => url)).toEqual([
      '/api/player/playlists/1/folder',
      '/api/player/playlists/4/folder',
    ]);
  });

  it("says why it didn't work, and leaves everything where it was", async () => {
    await open();
    choose('Alpha', 'Move to a folder');
    refuse = 'That folder is gone.';
    fireEvent.click(sheet().getByRole('button', { name: 'Gym' }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith('That folder is gone.', 'error'));
    expect(names()).toEqual(['Alpha', 'Delta']);
  });

  it('an order made in a folder keeps the other places', () => {
    expect(placedAmong([1, 2, 3, 4, 5], [4, 2])).toEqual([1, 4, 3, 2, 5]);
  });
});
