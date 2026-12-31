// @vitest-environment jsdom
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

/** an adopted collection holds the list of that day. the editor had no name for
 *  it: it showed "TMDB franchise" and an empty box, as if that was what it
 *  followed (#2966) */
const JS = readFileSync(resolve(process.cwd(), 'static/video/video-collection-editor.js'), 'utf8');
type Studio = { open: (id?: number) => void };
const sent: { path: string; body: Record<string, unknown> }[] = [];
let definition: Record<string, unknown>;

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  sent.length = 0;
  vi.stubGlobal('fetch', (url: string, init?: RequestInit) => {
    const path = String(url).replace('/api/video/collections', '');
    if (init?.body) sent.push({ path, body: JSON.parse(String(init.body)) });
    const body =
      path === '/5/sync'
        ? { ok: true, skipped: 'unchanged', total: 8, missing: Array(32).fill({}), wishlisted: 0 }
        : path === '/5'
          ? { ok: true, collection: { id: 5, name: 'Aliens', kind: 'list', definition } }
          : { ok: true, count: 0, sample: [], collections: [], fields: [] };
    return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) });
  });
  new Function(JS)();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  document.body.innerHTML = '';
});
async function edit() {
  (window as unknown as { VideoCollectionEditor: Studio }).VideoCollectionEditor.open(5);
  return vi.waitFor(() => {
    const select = document.querySelector<HTMLSelectElement>('[data-source-sel]');
    if (!select) throw new Error('not there yet');
    return select;
  });
}
const builder = () => document.querySelector<HTMLElement>('[data-builder]')!;
const choose = (value: string) => {
  const select = document.querySelector<HTMLSelectElement>('[data-source-sel]')!;
  select.value = value;
  select.dispatchEvent(new Event('change', { bubbles: true }));
};
const previewed = async () => {
  const before = sent.length;
  await vi.waitFor(() => expect(sent.length).toBeGreaterThan(before));
  return sent.at(-1)!.body.definition as Record<string, unknown>;
};

it('calls a fixed list what it is, and finds it again after a look at another source', async () => {
  definition = { source: 'static', tmdb_ids: [8, 9], imdb_ids: ['tt1'], keep_server_art: true };
  const select = await edit();
  expect(select.value).toBe('static');
  expect(builder().textContent).toContain('3 titles. Nothing new gets in by itself');
  choose('tmdb_collection');
  expect(await previewed()).toEqual({ source: 'tmdb_collection' });
  choose('static');
  expect(await previewed()).toEqual(definition);
});

it('offers no fixed list where there never was one', async () => {
  definition = { source: 'tmdb_list', list_id: 5 };
  const select = await edit();
  expect([...select.options].map((o) => o.value)).not.toContain('static');
  expect(builder().querySelector('input[type=checkbox]')).toBeNull();
});

it('shows the one library it keeps to, through a change of source, and lets it go', async () => {
  definition = { source: 'tmdb_list', list_id: 5, server_library: 'Films <4K>' };
  await edit();
  expect(builder().textContent).toContain('Only titles in the library Films <4K>');
  choose('imdb_list');
  expect(await previewed()).toMatchObject({ server_library: 'Films <4K>' });
  const box = builder().querySelector<HTMLInputElement>('input[type=checkbox]')!;
  box.click();
  // '' and not gone: the server puts a mark back that a save leaves out
  expect(await previewed()).toMatchObject({ server_library: '' });
});

it('what a sync did stays by its button', async () => {
  definition = { source: 'tmdb_list', list_id: 5 };
  await edit();
  document.querySelector<HTMLButtonElement>('[data-act="syncnow"]')!.click();
  const said = document.querySelector<HTMLElement>('[data-said]')!;
  await vi.waitFor(() => expect(said.textContent).toContain('Synced'));
  await vi.advanceTimersByTimeAsync(10_000);
  expect(said.textContent).toBe(
    'Synced, nothing to change · 8 titles in it · 32 titles on the list not in your library',
  );
});
