import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import type { Job } from './review.worker';

import { ReviewError } from './errors';
import { extend } from './place';
import { Review } from './review';

const YAML: Record<string, string> = {
  'config.yml':
    'libraries: {Movies: {collection_files: [{file: films}, {default: genre}, {url: "https://example.com/more.yml"}, {url: "https://example.com/x?key=1"}], operations: {a: 1}}}',
  'films.yml':
    'external_templates: [{file: base.yml}]\ncollections: {Action: {tmdb_list: 1}, Rules: {plex_all: true}}',
  'base.yml': 'templates: {T: {}}',
};
let yaml = YAML;
// the worker's own work, without a worker: jsdom has none
class FakeWorker {
  onmessage?: (e: unknown) => void;
  terminate() {}
  postMessage(job: Job) {
    const given = job.texts ?? (job.files ?? []).map((f) => ({ path: f.name, text: yaml[f.name] }));
    let data: unknown;
    try {
      data = job.have.length ? extend(job.have, given, job.into) : extend(given, []);
    } catch (e) {
      data = { error: e instanceof ReviewError ? e.message : 'broken test' };
    }
    this.onmessage?.({ data });
  }
}
const fetcher = vi.fn();
/** what was moved before is asked of SoulSync itself, whenever it's shown */
const own = vi.fn();
const nothing = { running: false, phase: 'idle', items: [], results: [], next: 0 };
beforeEach(() => {
  yaml = { ...YAML };
  fetcher.mockReset();
  own.mockReset();
  own.mockReturnValue(nothing);
  vi.stubGlobal('fetch', (url: string, init?: RequestInit) =>
    url.startsWith('/api/video/collections/convert')
      ? Promise.resolve({ ok: true, json: async () => ({ ok: true, ...own(url, init) }) })
      : fetcher(url, init),
  );
  vi.stubGlobal('Worker', FakeWorker);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
const give = (...names: string[]) =>
  fireEvent.change(document.querySelector('input[accept]')!, {
    target: { files: names.map((n) => new File(['x'], n)) },
  });

it('starts from config.yml, and each upload carries the same review on', async () => {
  render(<Review close={() => {}} />);
  give('config.yml');
  expect(await screen.findByText('1 of 4 sources resolved')).toBeTruthy();
  expect(screen.getByText('config.yml → Movies.collection_files[0]')).toBeTruthy();
  give('films.yml');
  // it brought a need of its own along: more found, and one more to find
  expect(await screen.findByText('2 of 5 sources resolved')).toBeTruthy();
  give('base.yml');
  expect(await screen.findByText('3 of 5 sources resolved')).toBeTruthy();
  // what goes wrong afterwards doesn't cost the review
  give('nothing.txt');
  expect(await screen.findByRole('alert')).toBeTruthy();
  expect(screen.getByText('3 of 5 sources resolved')).toBeTruthy();
});

it('asks a website only when told to, for the address on screen', async () => {
  render(<Review close={() => {}} />);
  give('config.yml');
  expect(await screen.findByText('https://example.com/more.yml')).toBeTruthy();
  // the one with a key in it is never shown or offered
  expect(document.body.textContent).not.toContain('key=1');
  expect(screen.getAllByRole('button', { name: 'Fetch' })).toHaveLength(1);
  expect(fetcher).not.toHaveBeenCalled();
  fetcher.mockResolvedValue({ ok: true, text: async () => 'collections: {More: {imdb_list: x}}' });
  fireEvent.click(screen.getByRole('button', { name: 'Fetch' }));
  expect(await screen.findByText('2 of 4 sources resolved')).toBeTruthy();
  expect(fetcher.mock.calls[0][0]).toBe('https://example.com/more.yml');
  expect(fetcher.mock.calls[0][1]).toMatchObject({
    credentials: 'omit',
    referrerPolicy: 'no-referrer',
  });
});

it('reads a folder on the server, and passes its answer on when it cannot', async () => {
  render(<Review close={() => {}} />);
  const box = screen.getByLabelText('Kometa folder on the server');
  fireEvent.change(box, { target: { value: '/kometa' } });
  fetcher.mockResolvedValueOnce({
    json: async () => ({ ok: false, error: 'No config.yml there.' }),
  });
  fireEvent.submit(box.closest('form')!);
  expect(await screen.findByText('No config.yml there.')).toBeTruthy();
  fetcher.mockResolvedValueOnce({
    json: async () => ({
      ok: true,
      files: ['config.yml', 'films.yml', 'base.yml'].map((path) => ({ path, text: yaml[path] })),
    }),
  });
  fireEvent.submit(box.closest('form')!);
  expect(await screen.findByText('3 of 5 sources resolved')).toBeTruthy();
  expect(JSON.parse(fetcher.mock.calls[1][1].body)).toEqual({ path: '/kometa' });
});

it('moves what is in Plex, once each match is confirmed, and says what to do in Kometa', async () => {
  yaml['films.yml'] =
    'templates: {P: {tmdb_list: 1}}\ncollections: {Action: {template: {name: P}}, War: {imdb_list: ls12}, Gone: {tmdb_list: 2}}';
  let moved = false;
  const c = (name: string, server_id: string, more = {}) => ({
    ...{ section: 'Movies', name, server_id, count: 3, media_type: 'movie', ...more },
  });
  fetcher.mockImplementation(async () => ({
    ok: true,
    json: () => ({
      ok: true,
      server: 'plex',
      collections: [
        c('Action', '1', { follows: moved }),
        c('War', '2', { follows: moved }),
        c('Horror', '3', { smart: true, kometa: true }),
      ],
    }),
  }));
  render(<Review close={() => {}} />);
  give('config.yml', 'films.yml');
  // straight to the fourth step: it says what comes first
  fireEvent.click(await screen.findByRole('button', { name: /^4 Choose and move/ }));
  expect(screen.getByText('Can change Plex')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Match with Plex' }));
  expect(screen.getByText('Only reads')).toBeTruthy();
  const next = () => screen.getByRole<HTMLButtonElement>('button', { name: /^Next: / });
  expect(next().disabled).toBe(true);
  fireEvent.click(await screen.findByRole('button', { name: 'Compare with Plex' }));
  // one title came from a template: not without a yes
  const yes = await screen.findByRole('button', { name: 'Yes, that’s it' });
  fireEvent.click(next());
  expect(await screen.findByRole('button', { name: 'Check 1 collection' })).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Back' }));
  expect(yes.isConnected).toBe(false);
  fireEvent.click(screen.getByRole('button', { name: 'Yes, that’s it' }));
  expect(screen.getByRole('button', { name: '3 Match with Plex, done' })).toBeTruthy();
  fireEvent.click(next());

  const run = (what: string, results: object[]) => (url: string) =>
    url.includes('status')
      ? { ...nothing, phase: 'done', what, done: 2, total: 2, results, next: results.length }
      : { ...nothing, total: 2 };
  const same = { ok: true, section: 'Movies', kind: 'list', held: 3, add: 1, extra: 0 };
  own.mockImplementation(
    run('plan', [
      { ...same, server_id: '1', name: 'Action', definition: { source: 'tmdb_list', list_id: 1 } },
      { ...same, server_id: '2', name: 'War', definition: { source: 'imdb_list', url: 'x' } },
    ]),
  );
  fireEvent.click(screen.getByRole('button', { name: 'Check 2 collections' }));
  const go = await screen.findByRole('button', { name: 'Move 2 collections to SoulSync' });
  own.mockImplementation(
    run('convert', [
      { ok: true, server_id: '1', name: 'Action', conversion_id: 1, added: 1 },
      { ok: true, server_id: '2', name: 'War', conversion_id: 2, added: 1 },
    ]),
  );
  moved = true;
  fireEvent.click(go);
  expect(await screen.findByText('2 collections moved to SoulSync')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Next: what’s left' }));
  expect(await screen.findByText('Everything that can move is with SoulSync')).toBeTruthy();
  expect(screen.getByText('2 collections with SoulSync')).toBeTruthy();
  expect(screen.getByText('1 collection Plex fills by itself')).toBeTruthy();
  const line = screen.getByText(/Delete from/);
  expect(line.textContent).toBe('Delete from films.yml: Action, War');
  const sent = own.mock.calls.find(([url, init]) => url.endsWith('/convert') && init)!;
  expect(JSON.parse(sent[1].body).items[1]).toMatchObject({ server_id: '2', full: false });
  // Plex is read again: what's shown there has changed
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
});

it('only contacts Plex on request and preserves the report after a failed refresh', async () => {
  fetcher
    .mockResolvedValueOnce({
      ok: true,
      json: () => ({
        ok: true,
        server: 'plex',
        collections: [{ section: 'Films', name: 'Action', server_id: '42', count: 3 }],
      }),
    })
    .mockRejectedValueOnce(new Error());
  render(<Review close={() => {}} />);
  give('config.yml', 'films.yml');
  fireEvent.click(await screen.findByText('Next: what’s in it'));
  expect(await screen.findByText('Action')).toBeTruthy();
  // one list SoulSync can hold, one rule only Kometa can run
  const moves = screen.getByRole('group', { name: 'What SoulSync could take over' });
  expect(within(moves).getByRole('button', { name: /^1\s*Ready/ })).toBeTruthy();
  expect(within(moves).getByRole('button', { name: /^1\s*Kometa only/ })).toBeTruthy();
  fireEvent.click(screen.getByText('Next: match with Plex'));
  expect(fetcher).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('Compare with Plex'));
  const select = await screen.findByLabelText('Plex section for Movies');
  expect(fetcher.mock.calls[0][0]).toBe('/api/video/collections/server');
  expect(Object.keys(fetcher.mock.calls[0][1])).toEqual(['signal']);
  fireEvent.change(select, { target: { value: 'Films' } });
  expect(screen.getByText(/Exact match.*#42/)).toBeTruthy();
  fireEvent.click(screen.getByText('Read Plex again'));
  expect(await screen.findByText(/Could not read Plex/)).toBeTruthy();
  await waitFor(() => expect(screen.queryByText(/Exact match.*#42/)).toBeNull());
  fireEvent.click(screen.getByRole('button', { name: 'Back' }));
  expect(screen.getByText('Action')).toBeTruthy();
});

it('says what was compared, and lets a possible match be confirmed or chosen (#2943)', async () => {
  yaml['films.yml'] =
    'templates: {T: {name: <<x>>, tmdb_list: 1}, P: {tmdb_list: 1}}\ncollections: {Action: {template: {name: P}}, War & Politics: {template: {name: P}}, Odd: {template: {name: T}}, Gone: {tmdb_list: 2}}';
  const c = (name: string, server_id: string) => ({ section: 'Movies', name, server_id, count: 3 });
  fetcher.mockResolvedValue({
    ok: true,
    json: () => ({
      ok: true,
      server: 'plex',
      collections: [c('Action', '1'), c('War & Politics', '2'), c('Oddities', '3')],
    }),
  });
  render(<Review close={() => {}} />);
  give('config.yml', 'films.yml');
  fireEvent.click(await screen.findByRole('button', { name: /^3 Match with Plex/ }));
  fireEvent.click(await screen.findByText('Compare with Plex'));
  const found = within(await screen.findByRole('group', { name: 'Compared with Plex' }));
  const totals = () => found.getAllByRole('button').map((b) => b.textContent);
  // the one that couldn't be compared isn't counted as missing
  expect(totals()).toEqual(['0 In Plex', '2 Possible', '1 Not in Plex', '1 Title not known']);

  const open = (name: string) => {
    const row = screen.getByText(name, { selector: 'b' }).closest('details')!;
    row.open = true;
    fireEvent(row, new Event('toggle'));
    return within(row);
  };
  fireEvent.click(await open('War & Politics').findByRole('button', { name: 'Confirm' }));
  expect(totals()).toEqual(['1 In Plex', '1 Possible', '1 Not in Plex', '1 Title not known']);
  const odd = open('Odd');
  fireEvent.change(await odd.findByLabelText('Plex collection for Odd'), {
    target: { value: '3' },
  });
  expect(odd.getByText(/Confirmed match.*#3/)).toBeTruthy();
  expect(totals()).toEqual(['2 In Plex', '1 Possible', '1 Not in Plex']);
  // and back again
  fireEvent.change(odd.getByLabelText('Plex collection for Odd'), { target: { value: '' } });
  expect(totals()).toEqual(['1 In Plex', '1 Possible', '1 Not in Plex', '1 Title not known']);
  fireEvent.click(found.getByRole('button', { name: '1 Not in Plex' }));
  expect(screen.getByText('Gone')).toBeTruthy();
  expect(screen.queryByText('Action')).toBeNull();
  // looking is all it ever does
  expect(fetcher).toHaveBeenCalledTimes(1);
});
