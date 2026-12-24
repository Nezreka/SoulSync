/**
 * #2332: the secondary library card. its rules save under library.secondary_*,
 * the folder joins the additional music libraries, a server that returns
 * none of it shows a banner, and moving owned albums previews first.
 */

import { act, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createSettingsStore, type SettingsPayload, type SettingsStore } from '../settings-store';
import {
  moveAlbums,
  SecondaryLibrary,
  secondaryValues,
  withSecondaryFolder,
} from './library-secondary';

type Shell = Window & Record<string, unknown>;
const shell = window as unknown as Shell;

let store: SettingsStore;
let posted: SettingsPayload[];

beforeEach(() => {
  const sink: SettingsPayload[] = [];
  posted = sink;
  store = createSettingsStore({
    post: (body) => {
      sink.push(structuredClone(body));
      return Promise.resolve({ success: true });
    },
    delay: 0,
  });
  shell.SoulSyncFolderCheck = { refresh: vi.fn() };
  shell.showToast = vi.fn();
});

afterEach(async () => {
  await act(() => store.flush());
  vi.unstubAllGlobals();
  delete shell.SoulSyncFolderCheck;
  delete shell.showToast;
  delete shell.showConfirmDialog;
});

function saved(): SettingsPayload {
  const merged: SettingsPayload = {};
  for (const body of posted)
    for (const [k, v] of Object.entries(body)) merged[k] = { ...merged[k], ...v };
  return merged;
}

const input = (id: string) => document.getElementById(id) as HTMLInputElement;

function stubFetch(routes: Record<string, unknown>) {
  const calls: Array<{ url: string; body?: unknown }> = [];
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      calls.push({ url, body: init?.body ? JSON.parse(init.body as string) : undefined });
      const key = Object.keys(routes).find((k) => url.endsWith(k)) ?? '';
      const value =
        typeof routes[key] === 'function'
          ? (routes[key] as (b: unknown) => unknown)(calls.at(-1)?.body)
          : routes[key];
      return Promise.resolve({ ok: true, json: () => Promise.resolve(value ?? {}) } as Response);
    }),
  );
  return calls;
}

describe('the values', () => {
  it('is off by default, holiday music the first rule', () => {
    expect(secondaryValues({})).toEqual({
      enabled: false,
      path: '',
      name: 'Holiday',
      holiday: true,
      genres: '',
      titles: '',
    });
  });
});

describe('the card', () => {
  it('saves the switch and the rules under library', async () => {
    stubFetch({ '/api/secondary-library': { success: true, check: {} } });
    act(() => store.hydrate({ library: {} }));
    render(<SecondaryLibrary store={store} />);
    fireEvent.click(input('secondary-enabled'));
    fireEvent.change(input('secondary-album-titles'), { target: { value: 'christmas|xmas' } });
    await waitFor(() => expect(store.hasPending()).toBe(false));
    expect(saved().library).toMatchObject({
      secondary_enabled: true,
      secondary_album_titles: 'christmas|xmas',
    });
    expect(document.body.textContent).toContain('must keep access to it all year');
  });

  it('adds the folder to the library folders when it is on', async () => {
    stubFetch({ '/api/secondary-library': { success: true, check: {} } });
    const onFolder = vi.fn();
    act(() =>
      store.hydrate({ library: { secondary_enabled: true, secondary_path: '/music-holiday' } }),
    );
    render(<SecondaryLibrary store={store} onFolder={onFolder} />);
    await waitFor(() => expect(onFolder).toHaveBeenCalledWith('/music-holiday', null));
  });

  it('#2473: typing the folder leaves one row, not one per keystroke', async () => {
    stubFetch({ '/api/secondary-library': { success: true, check: {} } });
    let rows = ['/music', '/archive'];
    const onFolder = vi.fn((path: string, replaces: string | null) => {
      const got = withSecondaryFolder(rows, path, replaces);
      rows = got.next;
      return got.added;
    });
    act(() => store.hydrate({ library: { secondary_enabled: true, secondary_path: '' } }));
    render(<SecondaryLibrary store={store} onFolder={onFolder} />);
    for (const typed of ['/', '/m', '/mu', '/mus', '/music', '/music-', '/music-x'])
      fireEvent.change(input('secondary-path'), { target: { value: typed } });
    await waitFor(() => expect(rows).toEqual(['/music', '/archive', '/music-x']));
  });

  it('shows a banner when the server returns none of the folder', async () => {
    stubFetch({
      '/api/secondary-library': {
        success: true,
        check: { checked: true, hidden: true, server: 'navidrome', folder: '/music-holiday' },
      },
    });
    act(() =>
      store.hydrate({ library: { secondary_enabled: true, secondary_path: '/music-holiday' } }),
    );
    render(<SecondaryLibrary store={store} />);
    await waitFor(() =>
      expect(document.getElementById('secondary-library-hidden')!.textContent).toContain(
        'Navidrome returned none of the music in /music-holiday',
      ),
    );
  });

  it('previews, asks, then moves', async () => {
    const items = [
      {
        album_id: 1,
        title: 'Merry Christmas',
        artist: 'Mariah Carey',
        why: 'holiday',
        action: 'move',
        src: '/a',
        dst: '/b',
      },
      {
        album_id: 2,
        title: 'White Christmas',
        artist: 'Bing',
        why: 'holiday',
        action: 'shared folder',
        src: '/c',
        dst: '',
      },
    ];
    const calls = stubFetch({
      '/api/secondary-library': { success: true, check: {} },
      // the move runs in the background: started, then asked how it went
      '/api/secondary-library/move': (body: unknown) =>
        body === undefined
          ? {
              success: true,
              job: {
                state: 'done',
                done: 1,
                total: 1,
                result: { items: [{ ...items[0], action: 'moved' }, items[1]], moved: 1 },
              },
            }
          : (body as { apply?: boolean }).apply
            ? { success: true, job: { state: 'running', done: 0, total: 1 } }
            : { success: true, items, to_move: 1 },
    });
    const confirm = vi.fn(() => Promise.resolve(true));
    shell.showConfirmDialog = confirm;
    act(() =>
      store.hydrate({ library: { secondary_enabled: true, secondary_path: '/music-holiday' } }),
    );
    render(<SecondaryLibrary store={store} />);
    fireEvent.click(input('secondary-preview'));
    const plan = () => document.getElementById('secondary-plan')!.textContent;
    await waitFor(() => expect(plan()).toContain('1 album would move to Holiday.'));
    expect(plan()).toContain('Bing: White Christmas (holiday music): shared folder');
    expect(calls.filter((c) => c.url.endsWith('/move')).map((c) => c.body)).toEqual([
      { apply: false },
    ]);
    fireEvent.click(input('secondary-move'));
    await waitFor(() => expect(plan()).toContain('Moved 1 album.'));
    expect(confirm).toHaveBeenCalled();
    // only the album the preview said would move is named
    expect(calls.filter((c) => c.url.endsWith('/move')).map((c) => c.body)).toEqual([
      { apply: false },
      { apply: true, album_ids: [1] },
      undefined,
    ]);
  });

  it('says what a move waits for before the first album (#2978)', async () => {
    const jobs = [
      {
        state: 'running',
        done: 0,
        total: 3,
        waiting: 'Waiting for Navidrome to read the new tags',
      },
      { state: 'running', done: 1, total: 3, waiting: null },
      { state: 'done', result: { moved: 3 } },
    ];
    stubFetch({
      '/api/secondary-library/move': (body: unknown) => ({
        success: true,
        job: body === undefined ? jobs.shift() : { state: 'running', done: 0, total: 3 },
      }),
    });
    const said: string[] = [];
    await moveAlbums({ album_ids: [1, 2, 3] }, (say) => said.push(say));
    expect(said).toEqual([
      'Moving: 0 of 3 done.',
      'Waiting for Navidrome to read the new tags…',
      'Moving: 1 of 3 done.',
    ]);
  });

  it('says so when no rule is on', () => {
    stubFetch({ '/api/secondary-library': { success: true, check: {} } });
    act(() =>
      store.hydrate({
        library: { secondary_enabled: true, secondary_path: '/x', secondary_match_holiday: false },
      }),
    );
    render(<SecondaryLibrary store={store} />);
    expect(document.body.textContent).toContain('No rule is on');
  });
});

describe('the folder list (#2473)', () => {
  it('a new spelling takes the place of the one the card added', () => {
    expect(withSecondaryFolder(['/a'], '/b', null)).toEqual({ next: ['/a', '/b'], added: true });
    expect(withSecondaryFolder(['/a', '/b'], '/bc', '/b')).toEqual({
      next: ['/a', '/bc'],
      added: true,
    });
  });

  it('a folder the list already had is never taken out', () => {
    // typed through an existing folder: it stays, and nothing marks it as the card's
    expect(withSecondaryFolder(['/music', '/musi'], '/music', '/musi')).toEqual({
      next: ['/music'],
      added: false,
    });
    expect(withSecondaryFolder(['/music'], '/music2', null)).toEqual({
      next: ['/music', '/music2'],
      added: true,
    });
  });

  it('emptying the field takes the half-typed folder out', () => {
    expect(withSecondaryFolder(['/a', '/x'], '', '/x')).toEqual({ next: ['/a'], added: false });
  });
});
