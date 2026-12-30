import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import type { Candidate, Moved, Plan } from './move-job';

import { MovedBefore } from './move-history';
import { MovePanel } from './move-panel';

const list = (n: number) => ({ source: 'tmdb_list', list_id: n });
const item = (id: string, more: Partial<Candidate> = {}): Candidate => ({
  server_id: id,
  name: 'C' + id,
  section: 'Movies',
  kind: 'list',
  definition: list(Number(id)),
  label: 'TMDB list',
  ...more,
});
const plan = (id: string, more: Partial<Plan> = {}): Plan => ({
  ok: true,
  server_id: id,
  name: 'C' + id,
  section: 'Movies',
  kind: 'list',
  definition: list(Number(id)),
  held: 10,
  add: 0,
  extra: 0,
  missing: 0,
  unknown: 0,
  add_titles: [],
  extra_titles: [],
  ...more,
});

/** the server's side of it: one run at a time, its answers read in pieces */
function server(answers: Record<string, (Plan | Moved)[]>) {
  const posts: [string, Record<string, unknown>][] = [];
  let results: (Plan | Moved)[] = [];
  let what: string | null = null;
  let looks = 0;
  const history: object[] = [];
  const fetcher = vi.fn(async (url: string, init?: { method?: string; body?: string }) => {
    const path = url.split('/convert')[1];
    const say = (body: object, ok = true) => ({ ok, json: async () => ({ ok, ...body }) });
    if (init?.method) {
      posts.push([path, JSON.parse(init.body!)]);
      what = { '/plan': 'plan', '': 'convert', '/undo': 'undo' }[path]!;
      results = answers[what];
      looks = 0;
      return results
        ? say({ total: results.length })
        : say({ error: 'Another batch is on' }, false);
    }
    if (path === '/history') return say({ items: history });
    const since = Number(path.split('since=')[1]);
    looks++;
    const upto = looks > 1 ? results.length : Math.min(1, results.length);
    return say({
      running: what !== null && looks < 2,
      phase: what ? (looks < 2 ? 'running' : 'done') : 'idle',
      what,
      done: upto,
      total: results.length,
      results: results.slice(since, upto),
      next: upto,
    });
  });
  vi.stubGlobal('fetch', fetcher);
  return { posts, history };
}
const show = (items: Candidate[], more = {}) =>
  render(<MovePanel items={items} go={(w) => 'Move ' + w} past="moved" {...more} />);
const box = (name: string) => screen.getByRole<HTMLInputElement>('checkbox', { name });
const check = async (name = /^Check/) => {
  fireEvent.click(await screen.findByRole('button', { name }));
};

beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true, advanceTimeDelta: 200 }));
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it('looks first, and only what comes out the same is chosen for you', async () => {
  const { posts } = server({
    plan: [
      plan('1', { add: 2, add_titles: ['New one', 'Another'] }),
      plan('2'),
      plan('3', { extra: 3, label: 'Genre: Horror' }),
      plan('4', { add: 500 }),
      {
        ok: false,
        skipped: true,
        server_id: '5',
        name: 'C5',
        error: 'nothing to follow was found',
      },
      plan('6', { extra: 8 }),
    ],
  });
  show([
    item('1'),
    item('2', { lost: ['filters'] }),
    item('3', { kind: undefined, definition: undefined, label: undefined }),
    item('4'),
    item('5', { definition: undefined, why: 'SoulSync has nothing like tmdb_discover yet' }),
    item('6'),
  ]);
  expect(posts).toEqual([]);
  await check();
  expect(await screen.findByText('Good to go')).toBeTruthy();
  // one with nothing to go by is sent without it: the server tells from what's in it
  expect(posts[0][0]).toBe('/plan');
  const sent = posts[0][1].items as object[];
  expect(sent[0]).toEqual({ server_id: '1', name: 'C1', kind: 'list', definition: list(1) });
  expect(sent[2]).toEqual({ server_id: '3', name: 'C3' });
  expect(['C1', 'C2', 'C3', 'C4', 'C6'].map((n) => box(n).checked)).toEqual([
    true,
    false,
    false,
    false,
    false,
  ]);
  expect(screen.getByText('Not all of it comes along: filters')).toBeTruthy();
  expect(screen.getByText(/not everything in it fits/)).toBeTruthy();
  expect(screen.getByText('It would get more than twice as big')).toBeTruthy();
  expect(screen.getByText('Most of what it holds now isn’t in there')).toBeTruthy();
  // its own reason beats the server's
  expect(screen.getByText(/nothing like tmdb_discover/)).toBeTruthy();
  expect(screen.getByText(/New one · Another/)).toBeTruthy();
  expect(posts).toHaveLength(1);
});

it('moves what was chosen the way that was chosen, says how it went, and puts it back', async () => {
  const { posts } = server({
    plan: [plan('1', { extra: 2 }), plan('2', { add: 1 })],
    convert: [
      { ok: true, server_id: '1', name: 'C1', conversion_id: 7, added: 0, removed: 2, total: 8 },
      { ok: false, server_id: '2', name: 'C2', error: 'Plex said no' },
    ],
    undo: [{ ok: true, server_id: '1', name: 'C1', lost: 1 }],
  });
  const changed = vi.fn();
  const after = vi.fn((moved: Candidate[]) => <p>gone from Kometa: {moved.length}</p>);
  show([item('1', { ranked: true }), item('2')], { onChanged: changed, after });
  await check();
  // the careful way is the usual one
  const keep = await screen.findByRole<HTMLInputElement>('radio', { name: /Keep it all/ });
  expect(keep.checked).toBe(true);
  expect(screen.getByText(/adds 1 title, takes out none/)).toBeTruthy();
  fireEvent.click(screen.getByRole('radio', { name: /Follow the list exactly/ }));
  expect(screen.getByText(/takes out 2$/, { selector: 'span' })).toBeTruthy();
  fireEvent.click(
    box('Update them every night Off: only when you press Sync in Collection Studio.'),
  );
  fireEvent.click(screen.getByRole('button', { name: 'Move 2 collections' }));
  expect(await screen.findByText(/1 collection moved · 1 left as it was/)).toBeTruthy();
  expect(posts[1]).toEqual([
    '',
    {
      items: ['1', '2'].map((id) => ({
        server_id: id,
        name: 'C' + id,
        kind: 'list',
        definition: list(Number(id)),
        full: true,
        ranked: id === '1',
        by_hand: true,
      })),
    },
  ]);
  expect(screen.getByText('Plex said no')).toBeTruthy();
  // only the one that went is Kometa's to forget
  expect(screen.getByText('gone from Kometa: 1')).toBeTruthy();
  expect(after.mock.lastCall![0].map((c) => c.server_id)).toEqual(['1']);
  expect(changed).toHaveBeenCalledTimes(1);

  fireEvent.click(screen.getByRole('button', { name: 'Put it back' }));
  expect(await screen.findByText(/1 collection put back as it was/)).toBeTruthy();
  expect(posts[2]).toEqual(['/undo', { ids: [7] }]);
  expect(screen.getByText(/1 title in it left your library since/)).toBeTruthy();
  expect(changed).toHaveBeenCalledTimes(2);
});

it('says when a list can’t be had, and what it would follow instead', async () => {
  const { posts } = server({
    plan: [
      plan('1', {
        definition: { source: 'tmdb_union', collections: [10] },
        label: 'Star Wars films on TMDB',
        instead: 'IMDb doesn’t let SoulSync read its lists right now',
      }),
    ],
    convert: [{ ok: true, server_id: '1', name: 'C1' }],
  });
  show([item('1', { label: 'IMDb list', ranked: true })]);
  await check();
  await screen.findByText(/It would follow Star Wars films on TMDB instead/);
  expect(screen.queryByText('IMDb list')).toBeNull();
  // somebody has to want that
  expect(box('C1').checked).toBe(false);
  fireEvent.click(box('C1'));
  fireEvent.click(screen.getByRole('button', { name: /^Move/ }));
  await waitFor(() => expect(posts.at(-1)![0]).toBe(''));
  expect((posts.at(-1)![1].items as object[])[0]).toMatchObject({
    definition: { source: 'tmdb_union', collections: [10] },
    ranked: false,
  });
});

it('asks about the ones that came later too, and keeps what it knew', async () => {
  const { posts } = server({ plan: [plan('1')] });
  const { rerender } = show([item('1')]);
  await check();
  expect(await screen.findByText('Good to go')).toBeTruthy();
  const more = [item('1'), item('2')];
  rerender(<MovePanel items={more} go={(w) => 'Move ' + w} past="moved" />);
  await check(/these too: 1 collection/);
  await waitFor(() => expect(posts).toHaveLength(2));
  expect((posts[1][1].items as Candidate[]).map((c) => c.server_id)).toEqual(['2']);
  await waitFor(() => expect(box('C1').checked).toBe(true));
});

it('a whole group is one click, and a refusal is said', async () => {
  const { posts } = server({
    plan: [plan('1'), plan('2'), plan('3', { add: 99 })],
  });
  show(['1', '2', '3'].map((id) => item(id)));
  await check();
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Select all: Good to go' }));
  expect(['C1', 'C2', 'C3'].map((n) => box(n).checked)).toEqual([false, false, false]);
  const go = screen.getByRole<HTMLButtonElement>('button', { name: 'Move 0 collections' });
  expect(go.disabled).toBe(true);
  fireEvent.click(box('Select all: Look at these first'));
  expect(box('C3').checked).toBe(true);
  // somebody else has a run on
  fireEvent.click(screen.getByRole('button', { name: 'Move 1 collection' }));
  expect((await screen.findByRole('alert')).textContent).toBe('Another batch is on');
  // and what was chosen is still there
  expect(box('C3').checked).toBe(true);
  expect(posts).toHaveLength(2);
});

it('lists what was moved before, with a way back', async () => {
  const { posts, history } = server({ undo: [{ ok: true, server_id: '9', name: 'Old', lost: 0 }] });
  history.push({ id: 3, server_id: '9', name: 'Old', held: 4, edited: true });
  show([]);
  const before = (await screen.findByText('Moved before (1)')).closest('details')!;
  before.open = true;
  const inside = within(before);
  expect(inside.getByText(/you’ve changed its rule since/)).toBeTruthy();
  const back = inside.getByRole<HTMLButtonElement>('button', { name: /^Put/ });
  expect(back.disabled).toBe(true);
  fireEvent.click(inside.getByRole('checkbox'));
  fireEvent.click(back);
  await waitFor(() => expect(posts).toEqual([['/undo', { ids: [3] }]]));
});

it('says how it went where nothing but the list of moved ones is shown', async () => {
  // Kometa's upload screen: the list went away and the page said nothing (#2966)
  const { posts, history } = server({
    undo: [
      { ok: true, server_id: '1', name: 'DC Animated Universe' },
      { ok: false, server_id: '2', name: 'Marvel', error: 'It isn’t on the server any more.' },
    ],
  });
  history.push(
    {
      id: 7,
      server_id: '1',
      name: 'DC Animated Universe',
      at: '',
      held: 30,
      adopted: true,
      edited: false,
    },
    { id: 8, server_id: '2', name: 'Marvel', at: '', held: 9, adopted: true, edited: false },
  );
  render(<MovedBefore />);
  fireEvent.click(await screen.findByText('Moved before (2)'));
  fireEvent.click(screen.getByRole('button', { name: 'Choose all' }));
  history.splice(0, 1);
  fireEvent.click(screen.getByRole('button', { name: 'Put 2 back' }));
  await screen.findByText(/Putting back/);
  const said = await screen.findByRole('region', { name: 'Put back' });
  expect(within(said).getByRole('status').textContent).toBe('1 collection put back as it was');
  expect(within(said).getByText('DC Animated Universe')).toBeTruthy();
  expect(within(said).getByText(/It isn’t on the server any more/)).toBeTruthy();
  expect(await screen.findByText('Moved before (1)')).toBeTruthy();
  expect(posts).toEqual([['/undo', { ids: [7, 8] }]]);
});

it('says when none of them could be put back', async () => {
  const { history } = server({
    undo: [
      { ok: false, server_id: '2', name: 'Marvel', error: 'It isn’t on the server any more.' },
    ],
  });
  history.push({
    id: 8,
    server_id: '2',
    name: 'Marvel',
    at: '',
    held: 9,
    adopted: true,
    edited: false,
  });
  render(<MovedBefore />);
  fireEvent.click(await screen.findByText('Moved before (1)'));
  fireEvent.click(screen.getByRole('button', { name: 'Choose all' }));
  fireEvent.click(screen.getByRole('button', { name: 'Put 1 back' }));
  expect(await screen.findByText('Nothing was put back')).toBeTruthy();
});
