/** pinning playlists and dragging them into your own order, on the playlists page */

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useCallback, useMemo, useRef } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { mirroredPipelineStateWriter } from '../-sync.mirrored';
import { SYNC_SOURCES } from '../-sync.sources';
import { useMirroredPipeline } from '../-sync.use-pipeline';
import { useSourceVertical } from '../-sync.use-vertical';
import { MirroredTab } from './mirrored-tab';

type Row = Record<string, unknown> & { id: number; name: string };
let rows: Row[] = [];
let fail = false;
const asked: { method: string; url: string; body: unknown }[] = [];
const toast = vi.fn();

const row = (id: number, name: string, more: Record<string, unknown> = {}): Row => ({
  id,
  name,
  source: 'tidal',
  source_playlist_id: `t${id}`,
  track_count: 10,
  total_count: 10,
  discovered_count: 10,
  updated_at: `2026-01-0${10 - id}T10:00:00Z`,
  pinned: false,
  position: null,
  ...more,
});

beforeEach(() => {
  fail = false;
  asked.length = 0;
  toast.mockClear();
  rows = [row(1, 'Alpha'), row(2, 'Bravo'), row(3, 'Charlie'), row(4, 'Delta')];
  window.showToast = toast;
  vi.stubGlobal('fetch', async (raw: string, init?: RequestInit) => {
    const url = String(raw).split('?')[0];
    const method = init?.method ?? 'GET';
    if (method !== 'GET')
      asked.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : null });
    if (url === '/api/mirrored-playlists') return new Response(JSON.stringify(rows));
    if (url.startsWith('/api/player/playlists')) {
      if (fail) return new Response('{"error":"no"}', { status: 500 });
      const pinned = url.endsWith('/pin')
        ? (asked.at(-1)?.body as { pinned: boolean }).pinned
        : null;
      return new Response(JSON.stringify({ success: true, pinned, position: pinned ? 0 : null }));
    }
    return new Response('{}');
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  delete (window as { showToast?: unknown }).showToast;
});

function Harness({ scope }: { scope?: 'user' }) {
  const vertical = useSourceVertical(SYNC_SOURCES.mirrored);
  const reloadRef = useRef<(() => void) | undefined>(undefined);
  const onState = useMemo(() => mirroredPipelineStateWriter(vertical), [vertical]);
  const reload = useCallback(() => reloadRef.current?.(), []);
  const pipeline = useMirroredPipeline({ onState, reload });
  return (
    <MirroredTab
      vertical={vertical}
      onOpen={() => {}}
      scope={scope}
      pipeline={pipeline}
      registerReload={(fn) => {
        reloadRef.current = fn;
      }}
    />
  );
}

const cards = () => [...document.querySelectorAll<HTMLElement>('.library-grid .plc')];
const names = () => cards().map((c) => c.querySelector('.plc-name')?.lastChild?.textContent);
const card = (name: string) => cards()[names().indexOf(name)];
const shown = async (order: string[]) => waitFor(() => expect(names()).toEqual(order));

function menu(name: string): string[] {
  fireEvent.click(card(name).querySelector('.plc-more') as HTMLElement);
  return [...document.querySelectorAll('.pl-menu-item')].map((b) => b.textContent ?? '');
}
const choose = (label: string) =>
  fireEvent.click(
    [...document.querySelectorAll('.pl-menu-item')].find((b) => b.textContent === label) as Element,
  );
function sortBy(label: string) {
  fireEvent.click(document.querySelector('.library-view-btn') as HTMLElement);
  const item = within(document.querySelector('.library-view-menu') as HTMLElement);
  fireEvent.click(item.getByText(label));
}
/** drag one card onto the left or right half of another */
function drag(from: string, to: string, half: 'left' | 'right') {
  const data = { setData: vi.fn(), effectAllowed: '' };
  const target = card(to);
  target.getBoundingClientRect = () => ({ left: 100, width: 200 }) as DOMRect;
  const at = { dataTransfer: data, clientX: half === 'left' ? 120 : 280 };
  fireEvent.dragStart(card(from), at);
  fireEvent(target, mouse('dragover', at.clientX));
  const mark = target.getAttribute('data-drop');
  fireEvent(target, mouse('drop', at.clientX));
  fireEvent.dragEnd(card(from), at);
  return mark;
}
/** jsdom's drag events drop the pointer's place */
const mouse = (type: string, clientX: number) =>
  new MouseEvent(type, { bubbles: true, cancelable: true, clientX });

describe('pinning', () => {
  it('puts it on top, marks it, and offers the way back', async () => {
    render(<Harness />);
    await shown(['Alpha', 'Bravo', 'Charlie', 'Delta']);
    expect(menu('Charlie')).toContain('Pin to the top');
    choose('Pin to the top');
    await shown(['Charlie', 'Alpha', 'Bravo', 'Delta']);
    expect(asked).toEqual([
      { method: 'POST', url: '/api/player/playlists/3/pin', body: { pinned: true } },
    ]);
    expect(within(card('Charlie')).getByLabelText('Pinned')).toBeTruthy();
    expect(within(card('Alpha')).queryByLabelText('Pinned')).toBeNull();
    // pinned ones lead whatever the sort
    sortBy('Name');
    expect(names()[0]).toBe('Charlie');
    menu('Charlie');
    choose('Unpin');
    await shown(['Alpha', 'Bravo', 'Charlie', 'Delta']);
  });

  it('says when it did not work and leaves the list alone', async () => {
    fail = true;
    render(<Harness />);
    await shown(['Alpha', 'Bravo', 'Charlie', 'Delta']);
    menu('Bravo');
    choose('Pin to the top');
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith("Couldn't pin that playlist. Try again.", 'error'),
    );
    expect(names()).toEqual(['Alpha', 'Bravo', 'Charlie', 'Delta']);
  });

  it('is not offered for liked songs, which always leads', async () => {
    rows = [
      row(1, 'Alpha', { source: 'soulsync', pinned: true, position: 0 }),
      row(5, 'Liked Songs', { source: 'soulsync', source_playlist_id: 'liked' }),
    ];
    render(<Harness scope="user" />);
    await shown(['Liked Songs', 'Alpha']);
    expect(menu('Liked Songs')).not.toContain('Pin to the top');
  });

  it('is offered on a playlist someone shared with you', async () => {
    rows = [
      row(1, 'Alpha', { source: 'soulsync' }),
      row(2, 'Bravo', { source: 'soulsync', my_role: 'viewer' }),
    ];
    render(<Harness scope="user" />);
    await shown(['Alpha', 'Bravo']);
    expect(menu('Bravo')).toEqual([
      'Open',
      'Start radio',
      'Copy to My Playlists',
      'Pin to the top',
      'Move to a folder',
      'Leave playlist',
    ]);
  });
});

describe('your own order', () => {
  it('is dragged only in that sort, and says so', async () => {
    render(<Harness />);
    await shown(['Alpha', 'Bravo', 'Charlie', 'Delta']);
    expect(card('Alpha').getAttribute('draggable')).toBeNull();
    sortBy('Your order');
    expect(card('Alpha').getAttribute('draggable')).toBe('true');
    expect(
      screen.getByText('Drag playlists into the order you want, or move them from ⋯'),
    ).toBeTruthy();
    // in part of the list a place would be a guess
    fireEvent.change(document.querySelector('input[type="search"], input') as Element, {
      target: { value: 'a' },
    });
    await waitFor(() => expect(card('Alpha').getAttribute('draggable')).toBeNull());
  });

  it('saves where a card is dropped, on either side of another', async () => {
    render(<Harness />);
    await shown(['Alpha', 'Bravo', 'Charlie', 'Delta']);
    sortBy('Your order');
    expect(drag('Delta', 'Bravo', 'left')).toBe('before');
    await shown(['Alpha', 'Delta', 'Bravo', 'Charlie']);
    expect(drag('Alpha', 'Bravo', 'right')).toBe('after');
    await shown(['Delta', 'Bravo', 'Alpha', 'Charlie']);
    expect(asked).toEqual([
      { method: 'PUT', url: '/api/player/playlists/order', body: { ids: [1, 4, 2, 3] } },
      { method: 'PUT', url: '/api/player/playlists/order', body: { ids: [4, 2, 1, 3] } },
    ]);
  });

  it('a card is not dropped among the pinned ones', async () => {
    rows[0] = { ...rows[0], pinned: true, position: 0 };
    render(<Harness />);
    await shown(['Alpha', 'Bravo', 'Charlie', 'Delta']);
    sortBy('Your order');
    expect(drag('Delta', 'Alpha', 'left')).toBeNull();
    expect(asked).toEqual([]);
  });

  it('opens in it next time, new playlists first, and can be reset', async () => {
    rows = [
      row(1, 'Alpha', { position: 2 }),
      row(2, 'Bravo', { position: 0 }),
      row(3, 'Charlie', { position: 1 }),
      row(4, 'New one'),
    ];
    render(<Harness />);
    await shown(['New one', 'Bravo', 'Charlie', 'Alpha']);
    sortBy('Reset your order');
    await shown(['Alpha', 'Bravo', 'Charlie', 'New one']);
    expect(asked).toEqual([
      { method: 'DELETE', url: '/api/player/playlists/order', body: { ids: [1, 2, 3, 4] } },
    ]);
    expect(card('Alpha').getAttribute('draggable')).toBeNull();
  });

  it('moves one from its menu, without dragging', async () => {
    render(<Harness />);
    await shown(['Alpha', 'Bravo', 'Charlie', 'Delta']);
    expect(menu('Alpha')).not.toContain('Move later');
    fireEvent.keyDown(document, { key: 'Escape' });
    sortBy('Your order');
    const first = menu('Alpha');
    expect(first).toContain('Move later');
    expect(first).not.toContain('Move earlier');
    choose('Move later');
    await shown(['Bravo', 'Alpha', 'Charlie', 'Delta']);
    expect(asked[0].body).toEqual({ ids: [2, 1, 3, 4] });
  });

  it('puts the cards back when it could not be saved', async () => {
    fail = true;
    render(<Harness />);
    await shown(['Alpha', 'Bravo', 'Charlie', 'Delta']);
    sortBy('Your order');
    drag('Delta', 'Alpha', 'left');
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith("Couldn't save that order. Try again.", 'error'),
    );
    expect(names()).toEqual(['Alpha', 'Bravo', 'Charlie', 'Delta']);
  });
});
