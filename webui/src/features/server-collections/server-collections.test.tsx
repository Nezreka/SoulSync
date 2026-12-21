import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import type { ServerCollection } from './server-list';

import { ServerCollections } from './server-collections';

const rows: ServerCollection[] = ['Alien', 'Bond', 'Cars', 'Dune', 'Elf'].map((name, i) => ({
  server_id: String(i),
  name,
  count: i,
  media_type: i === 4 ? 'show' : 'movie',
  section: 'Films',
  smart: name === 'Bond',
  managed: name === 'Dune',
}));
const toast = vi.fn();
let posts: { url: string; body: { ids?: string[]; items?: { name: string }[] } }[] = [];

beforeEach(() => {
  posts = [];
  toast.mockClear();
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      if (init?.method === 'POST') posts.push({ url, body: JSON.parse(String(init.body)) });
      const body = url.endsWith('/status')
        ? { running: false }
        : init?.method === 'POST'
          ? { ok: true, adopted: [1], total: 1 }
          : { ok: true, collections: rows };
      return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) });
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const box = (name: string) =>
  screen.getByRole<HTMLInputElement>('checkbox', { name: new RegExp('^' + name) });
const picked = () =>
  screen
    .getAllByRole<HTMLInputElement>('checkbox')
    .filter((b) => b.dataset.row && b.checked)
    .map((b) => rows[Number(b.dataset.row)].name)
    .join(' ');
async function open() {
  render(<ServerCollections toast={toast} />);
  await screen.findByText('Alien');
}

it('selects one with a click, a range with shift, and the row counts as much as the box', async () => {
  await open();
  fireEvent.click(screen.getByText('Bond'));
  fireEvent.click(box('Dune'), { shiftKey: true });
  expect(picked()).toBe('Bond Cars Dune');
  fireEvent.click(box('Cars'));
  expect(picked()).toBe('Bond Dune');
  expect(screen.getByText('2 selected')).toBeTruthy();
});

it('keeps a selection a filter hides, says so, and select all takes only what is shown', async () => {
  await open();
  fireEvent.click(box('Elf'));
  // the badge on a row is the shortcut to its filter, and doesn't select the row
  fireEvent.click(within(screen.getByText('Alien').closest('li')!).getByText('Movies'));
  expect(screen.queryByText('Elf')).toBeNull();
  expect(screen.getByText('4 of 5 collections')).toBeTruthy();
  expect(screen.getByText(/1 selected · 1 hidden by filters/)).toBeTruthy();
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select all shown' }));
  expect(screen.getByText(/5 selected · 1 hidden/)).toBeTruthy();
  fireEvent.click(screen.getByText('Deselect hidden'));
  fireEvent.click(screen.getByText('Clear filters'));
  expect(picked()).toBe('Alien Bond Cars Dune');
});

it('moves with the arrows, extends with shift, and ctrl+a takes everything shown', async () => {
  await open();
  box('Alien').focus();
  fireEvent.keyDown(box('Alien'), { key: 'ArrowDown' });
  expect(document.activeElement).toBe(box('Bond'));
  fireEvent.keyDown(box('Bond'), { key: 'ArrowDown', shiftKey: true });
  expect(picked()).toBe('Bond Cars');
  fireEvent.keyDown(box('Cars'), { key: 'a', ctrlKey: true });
  expect(picked()).toBe('Alien Bond Cars Dune Elf');
});

it('deletes nothing until the names have been shown and confirmed', async () => {
  await open();
  fireEvent.click(box('Dune'));
  fireEvent.click(box('Elf'));
  fireEvent.change(screen.getByLabelText('Search titles'), { target: { value: 'dune' } });
  await waitFor(() => expect(screen.queryByText('Elf')).toBeNull());
  fireEvent.click(screen.getByRole('button', { name: 'Delete 2' }));
  const dialog = await screen.findByRole('dialog');
  expect(posts).toHaveLength(0);
  expect(dialog.textContent).toContain('1 movie collection and 1 show collection');
  expect(dialog.textContent).toContain('1 of these is hidden by your filters');
  expect(dialog.textContent).toContain('1 managed by SoulSync will come back');
  expect(within(dialog).getByText('Elf')).toBeTruthy();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Delete 2' }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body.ids).toEqual(['3', '4']);
});

it("adopts only what SoulSync doesn't manage yet", async () => {
  await open();
  fireEvent.click(screen.getByRole('checkbox', { name: /Select all/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Adopt 4' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(within(dialog).getByRole('button', { name: 'Adopt' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('1 adopted'));
  expect(posts[0].body.items?.map((i) => i.name)).toEqual(['Alien', 'Bond', 'Cars', 'Elf']);
});
