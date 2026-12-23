import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { createRef } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import type { Collection } from './gallery';

import { CollectionsGallery, type GalleryHandle } from './collections-gallery';

const make = (id: number, name: string, shelf_title: string, more = {}): Collection => ({
  id,
  name,
  kind: 'smart',
  media_type: 'movie',
  enabled: 1,
  member_count: id,
  synced_at: '2026-01-01 00:00:00',
  auto_shelf: 'studios',
  shelf_title,
  ...more,
});
let rows: Collection[] = [];
let calls: { method: string; path: string; body: Record<string, unknown> | null }[] = [];
let fail = '';
const studio = { edit: vi.fn(), create: vi.fn(), presets: vi.fn(), toast: vi.fn() };
const confirm = vi.fn(() => Promise.resolve(true));

beforeEach(() => {
  rows = [
    make(1, 'A24', 'Studios'),
    make(2, 'Blumhouse', 'Studios'),
    make(3, 'Top 250', 'Charts', { pinned: 1 }),
    make(4, 'DreamWorks', 'Studios', { enabled: 0 }),
    make(5, 'HBO', 'Networks', { media_type: 'show', synced_at: null, member_count: null }),
  ];
  calls = [];
  fail = '';
  localStorage.clear();
  vi.clearAllMocks();
  window.showConfirmDialog = confirm as never;
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET';
      const path = url.split('/api/video/collections')[1];
      const body = init?.body ? JSON.parse(String(init.body)) : null;
      calls.push({ method, path, body });
      if (fail && path.startsWith(fail))
        return Promise.resolve({
          ok: false,
          status: 502,
          json: () => Promise.resolve({ ok: false, error: 'Plex is away' }),
        });
      let out: Record<string, unknown> = { ok: true };
      if (method === 'GET' && !path)
        out = {
          collections: rows,
          shelves: ['Charts', 'Studios', 'Networks'].map((title) => ({ id: title, title })),
        };
      if (path === '/order')
        out = {
          collections: [
            {
              server_id: 'h',
              name: 'Studio Collections',
              section: 'Movies',
              count: 0,
              is_heading: 1,
            },
            { server_id: 'x', name: 'Alien', section: 'Movies', count: 4, is_heading: 0 },
          ],
        };
      if (path === '/order/refresh')
        rows = rows.map((r) => ({
          ...r,
          server_place: r.id,
          server_heading: r.id < 3 ? 'Mine' : null,
        }));
      return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(out) });
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const handle = createRef<GalleryHandle>();
async function open() {
  render(<CollectionsGallery studio={studio} ref={handle} />);
  await screen.findByText('A24');
}
const sent = (method: string) => calls.filter((c) => c.method === method);
const box = (name: string) =>
  screen.getByRole<HTMLInputElement>('checkbox', { name: `Select ${name}` });
const names = () =>
  screen
    .getAllByRole<HTMLInputElement>('checkbox')
    .map((b) => b.getAttribute('aria-label')!.slice(7));
const group = (by: string) =>
  fireEvent.change(screen.getByLabelText('Group by'), { target: { value: by } });

it('starts whole when there are few, groups when asked, and remembers it', async () => {
  await open();
  expect(names()).toEqual(['Top 250', 'A24', 'Blumhouse', 'DreamWorks', 'HBO']);
  expect(screen.queryByRole('navigation', { name: 'Groups' })).toBeNull();
  group('shelf');
  fireEvent.change(screen.getByLabelText('Sort'), { target: { value: 'items' } });
  expect(names()).toEqual(['Top 250', 'DreamWorks', 'Blumhouse', 'A24', 'HBO']);
  fireEvent.click(screen.getByRole('button', { name: /^Studios/, expanded: true }));
  expect(names()).toEqual(['Top 250', 'HBO']);
  cleanup();
  render(<CollectionsGallery studio={studio} />);
  await screen.findByText('Top 250');
  expect(names()).toEqual(['Top 250', 'HBO']);
  // a search looks in the closed ones too
  fireEvent.change(screen.getByLabelText('Search collections'), { target: { value: 'a24' } });
  await waitFor(() => expect(names()).toEqual(['A24']));
});

it("shows the name's first letters when its poster can't be loaded", async () => {
  rows = [make(1, 'A24', 'Studios', { display_poster: '/api/video/poster/1' })];
  const { container } = render(<CollectionsGallery studio={studio} />);
  await screen.findByText('A24');
  expect(screen.queryByText('A2')).toBeNull();
  fireEvent.error(container.querySelector('img')!);
  expect(screen.getByText('A2')).toBeTruthy();
  expect(container.querySelector('img')).toBeNull();
});

it('a click opens it, and with one ticked it ticks. shift takes the range', async () => {
  await open();
  fireEvent.click(screen.getByText('A24'));
  expect(studio.edit).toHaveBeenCalledWith(1);
  fireEvent.click(box('A24'));
  fireEvent.click(screen.getByText('DreamWorks'), { shiftKey: true });
  expect(studio.edit).toHaveBeenCalledTimes(1);
  expect(handle.current!.selected()).toEqual([1, 2, 4]);
  expect(screen.getByText('3 collections selected')).toBeTruthy();
});

it('escape drops the ticks first, and says when there were none', async () => {
  await open();
  fireEvent.click(box('A24'));
  let left = false;
  await waitFor(() => expect(handle.current!.selected()).toEqual([1]));
  left = handle.current!.leave();
  expect(left).toBe(true);
  await waitFor(() => expect(handle.current!.selected()).toEqual([]));
  expect(handle.current!.leave()).toBe(false);
});

it('moves the ticked ones to a group, an old one or a new one', async () => {
  await open();
  fireEvent.click(box('A24'));
  fireEvent.click(screen.getByRole('button', { name: 'Move to a group' }));
  let dialog = within(await screen.findByRole('dialog'));
  fireEvent.change(dialog.getByLabelText('Group name'), { target: { value: ' Date night ' } });
  expect(dialog.getByText(/new group/)).toBeTruthy();
  fireEvent.click(dialog.getByRole('button', { name: 'Move' }));
  await waitFor(() =>
    expect(sent('POST')).toEqual([
      { method: 'POST', path: '/bulk', body: { ids: [1], shelf: 'Date night' } },
    ]),
  );
  await waitFor(() => expect(handle.current!.selected()).toEqual([]));
  fireEvent.click(box('HBO'));
  fireEvent.click(screen.getByRole('button', { name: 'Move to a group' }));
  dialog = within(await screen.findByRole('dialog'));
  fireEvent.click(dialog.getByRole('button', { name: 'Charts' }));
  await waitFor(() => expect(sent('POST')[1].body).toEqual({ ids: [5], shelf: 'Charts' }));
});

it('pauses and deletes many, and says when some of them are not on screen', async () => {
  await open();
  fireEvent.click(box('A24'));
  fireEvent.click(box('HBO'));
  fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
  await waitFor(() => expect(sent('POST')[0].body).toEqual({ ids: [1, 5], enabled: false }));
  await waitFor(() => expect(handle.current!.selected()).toEqual([]));
  fireEvent.click(box('A24'));
  fireEvent.click(box('HBO'));
  fireEvent.click(screen.getByRole('button', { name: /^Movies/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(sent('DELETE').map((c) => c.path)).toEqual(['/1', '/5']));
  const [said] = confirm.mock.calls[0] as unknown as [{ message: string }];
  expect(said.message).toMatch(/^1 of them isn't on screen/);
});

it('one at a time: paused, synced again, deleted, and a failure is said', async () => {
  await open();
  fireEvent.click(screen.getByRole('button', { name: 'Pause the daily sync: A24' }));
  await screen.findByRole('button', { name: 'Sync daily again: A24' });
  expect(sent('PUT')).toEqual([{ method: 'PUT', path: '/1', body: { enabled: false } }]);
  fail = '/2/sync';
  fireEvent.click(screen.getByRole('button', { name: 'Sync now: Blumhouse' }));
  await waitFor(() => expect(studio.toast).toHaveBeenCalledWith('Plex is away', true));
  fireEvent.click(screen.getByRole('button', { name: 'Delete: Top 250' }));
  await waitFor(() => expect(screen.queryByText('Top 250')).toBeNull());
  expect(studio.edit).not.toHaveBeenCalled();
});

it("reads the server's order the first time it is wanted, once", async () => {
  await open();
  group('heading');
  await screen.findByRole('button', { name: /^Mine/, expanded: true });
  expect(screen.getByRole('button', { name: /^Under no heading/, expanded: true })).toBeTruthy();
  fireEvent.change(screen.getByLabelText('Sort'), { target: { value: 'server' } });
  expect(sent('POST').map((c) => c.path)).toEqual(['/order/refresh']);
  fireEvent.click(screen.getByRole('button', { name: 'Choose headings' }));
  const dialog = within(await screen.findByRole('dialog'));
  await dialog.findByText('Studio Collections');
  expect(dialog.queryByText('Alien')).toBeNull();
  fireEvent.change(dialog.getByLabelText('Find a server collection'), { target: { value: 'ali' } });
  fireEvent.click(await dialog.findByRole('checkbox', { name: /Alien/ }));
  await waitFor(() =>
    expect(sent('PUT')).toEqual([
      { method: 'PUT', path: '/headings', body: { server_id: 'x', heading: true } },
    ]),
  );
});

it('a server without any says how to start, and one that is away can be asked again', async () => {
  rows = [];
  render(<CollectionsGallery studio={studio} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Browse presets' }));
  expect(studio.presets).toHaveBeenCalled();
  cleanup();
  vi.mocked(fetch).mockRejectedValueOnce(new Error('Failed to fetch'));
  rows = [make(1, 'A24', 'Studios')];
  render(<CollectionsGallery studio={studio} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Try again' }));
  await screen.findByText('A24');
});
