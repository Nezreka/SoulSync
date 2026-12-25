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
  follows: false,
}));
let server = '';
let moved: Record<string, unknown> = {};
const toast = vi.fn();
let status: Record<string, unknown> = {};
let posts: { url: string; body: { ids?: string[]; items?: { name: string }[] } }[] = [];

beforeEach(() => {
  posts = [];
  status = {};
  server = 'plex';
  moved = {};
  rows[2].follows = false;
  localStorage.clear();
  toast.mockClear();
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      if (init?.method === 'POST') posts.push({ url, body: JSON.parse(String(init.body)) });
      const body = url.includes('/convert/status')
        ? { running: false, results: [], next: 0, ...moved }
        : url.includes('/convert/history')
          ? { ok: true, items: [] }
          : url.endsWith('/status')
            ? { running: false, ...(url.includes('/adopt/') ? status : {}) }
            : init?.method === 'POST'
              ? { ok: true, total: JSON.parse(String(init.body)).items?.length ?? 1 }
              : { ok: true, server, collections: rows };
      return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) });
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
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
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body.items?.map((i) => i.name)).toEqual(['Alien', 'Bond', 'Cars', 'Elf']);
});

it('finds what the ticked ones could follow, but not for smart, empty or followed ones (#2966)', async () => {
  rows[2].follows = true;
  await open();
  // Alien is empty, Bond is smart, Cars follows something: Dune and Elf are left
  fireEvent.click(screen.getByRole('checkbox', { name: /Select all/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Keep 2 up to date' }));
  const dialog = await screen.findByRole('dialog', { name: 'Keep collections up to date' });
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].url).toContain('/convert/plan');
  // only told which: what they are is found from what they hold
  expect(posts[0].body.items).toEqual([
    { server_id: '3', name: 'Dune' },
    { server_id: '4', name: 'Elf' },
  ]);
  moved = {
    running: false,
    phase: 'done',
    what: 'plan',
    done: 2,
    total: 2,
    next: 2,
    results: [
      {
        ok: true,
        server_id: '3',
        name: 'Dune',
        section: 'Films',
        media_type: 'movie',
        kind: 'list',
        definition: { source: 'tmdb_collection', collection_id: 726871 },
        label: 'The Dune franchise',
        held: 3,
        add: 1,
        extra: 0,
        missing: 0,
        unknown: 0,
        add_titles: ['Dune: Part Three'],
        extra_titles: [],
      },
      { ok: false, server_id: '4', name: 'Elf', skipped: true, error: 'nothing in common' },
    ],
  };
  expect(await within(dialog).findByText('The Dune franchise')).toBeTruthy();
  expect(within(dialog).getByText(/nothing in common/)).toBeTruthy();
  fireEvent.click(within(dialog).getByRole('button', { name: /^Keep 1.*up to date$/ }));
  await waitFor(() => expect(posts).toHaveLength(2));
  expect(posts[1].url).toMatch(/\/convert$/);
  expect(posts[1].body.items).toMatchObject([
    { server_id: '3', kind: 'list', definition: { source: 'tmdb_collection' } },
  ]);
});

it('offers that for Plex only: other servers can’t change a collection in place', async () => {
  server = 'jellyfin';
  await open();
  fireEvent.click(box('Elf'));
  expect(screen.queryByRole('button', { name: /up to date/ })).toBeNull();
});

const LEFT = [
  { server_id: '1', name: 'Bond', reason: 'member read failed: timeout', failed: true },
  { server_id: '2', name: 'Cars', reason: 'no members matched to the library' },
];

it('says it is adopting at once, how far it is, and what it left alone and why (#2939)', async () => {
  await open();
  fireEvent.click(screen.getByRole('checkbox', { name: /Select all/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Adopt 4' }));
  status = { running: true, phase: 'running', done: 1, total: 4, adopted: 1, name: 'Bond' };
  vi.useFakeTimers({ shouldAdvanceTime: true });
  fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Adopt' }));
  await screen.findByText('Adopting… 0 of 4 (0%)');
  // nothing to click twice while it runs
  expect(screen.queryByRole('button', { name: /^(Adopt|Delete)/ })).toBeNull();
  await vi.advanceTimersByTimeAsync(1300);
  expect(await screen.findByText('Adopting… 1 of 4 (25%)')).toBeTruthy();
  expect(screen.getByRole<HTMLProgressElement>('progressbar', { name: 'Adopting' }).value).toBe(1);
  expect(screen.getAllByText('Bond').length).toBe(2);
  status = {
    running: false,
    phase: 'done',
    finished_at: 50,
    done: 4,
    total: 4,
    adopted: 2,
    skipped: 1,
    failed: 1,
    left: LEFT,
  };
  await vi.advanceTimersByTimeAsync(1300);
  await waitFor(() =>
    expect(toast).toHaveBeenCalledWith('2 adopted · 1 left alone · 1 failed', true),
  );
  const report = screen.getByRole('region', { name: 'Last adoption' });
  expect(report.textContent).toContain('member read failed: timeout');
  expect(report.textContent).toContain('no members matched to the library');
});

it('picks up a run it finds going, and reports one that ended meanwhile only once', async () => {
  status = { running: true, phase: 'running', done: 214, total: 535, name: 'Westerns' };
  await open();
  expect(await screen.findByText('Adopting… 214 of 535 (40%)')).toBeTruthy();
  expect(screen.getByText('Westerns')).toBeTruthy();
  cleanup();

  status = { running: false, phase: 'done', finished_at: 90, adopted: 535, left: [] };
  await open();
  const report = await screen.findByRole('region', { name: 'Last adoption' });
  expect(within(report).getByText('535 adopted')).toBeTruthy();
  fireEvent.click(within(report).getByRole('button', { name: 'Close' }));
  cleanup();
  await open();
  await waitFor(() => expect(screen.queryByRole('region', { name: 'Last adoption' })).toBeNull());
});
