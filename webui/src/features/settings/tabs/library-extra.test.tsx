/**
 * more libraries after the secondary one: presets add a library to
 * library.extra_libraries, rows edit and reorder it, the folder joins the
 * additional music libraries, and a move previews first for that library.
 */

import { act, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createSettingsStore, type SettingsPayload, type SettingsStore } from '../settings-store';
import { ExtraLibraries, MAX_EXTRA, extraLibraries, moved, newLibrary } from './library-extra';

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

const el = (id: string) => document.getElementById(id) as HTMLInputElement;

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

const classical = {
  id: 'classical',
  enabled: true,
  name: 'Classical',
  path: '/music-classical',
  genres: 'classical',
  keywords: '',
  unmatched: false,
  match_holiday: false,
};

describe('the values', () => {
  it('reads only libraries from the saved list', () => {
    expect(extraLibraries({})).toEqual([]);
    expect(extraLibraries({ extra_libraries: 'x' })).toEqual([]);
    expect(extraLibraries({ extra_libraries: [classical, 'junk', null] })).toEqual([classical]);
  });

  it('a preset gets an id no other library has', () => {
    expect(newLibrary('karaoke', [])).toMatchObject({ id: 'karaoke', keywords: 'karaoke' });
    expect(newLibrary('karaoke', ['karaoke']).id).toBe('karaoke-2');
    expect(newLibrary('underground', [])).toMatchObject({ unmatched: true, enabled: true });
  });

  it('moves one place and never off the ends', () => {
    expect(moved(['a', 'b', 'c'], 2, -1)).toEqual(['a', 'c', 'b']);
    expect(moved(['a', 'b'], 0, -1)).toEqual(['a', 'b']);
  });
});

describe('the card', () => {
  it('adds a library from a preset and saves its rules', async () => {
    stubFetch({ '/api/secondary-library': { success: true, checks: {} } });
    act(() => store.hydrate({ library: {} }));
    render(<ExtraLibraries store={store} />);
    fireEvent.click(el('extra-library-add-karaoke'));
    fireEvent.change(el('extra-library-karaoke-keywords'), {
      target: { value: 'karaoke|sing along' },
    });
    fireEvent.click(el('extra-library-karaoke-unmatched'));
    await waitFor(() => expect(store.hasPending()).toBe(false));
    expect(saved().library?.extra_libraries).toEqual([
      expect.objectContaining({
        id: 'karaoke',
        name: 'Karaoke',
        keywords: 'karaoke|sing along',
        unmatched: true,
      }),
    ]);
  });

  it('reorders: the first match wins, so order is the setting', async () => {
    stubFetch({ '/api/secondary-library': { success: true, checks: {} } });
    const under = { ...classical, id: 'underground', name: 'Underground', unmatched: true };
    act(() => store.hydrate({ library: { extra_libraries: [classical, under] } }));
    render(<ExtraLibraries store={store} />);
    expect(el('extra-library-classical-up').disabled).toBe(true);
    fireEvent.click(el('extra-library-underground-up'));
    await waitFor(() => expect(store.hasPending()).toBe(false));
    const list = (saved().library?.extra_libraries ?? []) as Array<{ id: string }>;
    const ids = list.map((l) => l.id);
    expect(ids).toEqual(['underground', 'classical']);
  });

  it('removes a library after asking', async () => {
    stubFetch({ '/api/secondary-library': { success: true, checks: {} } });
    const confirm = vi.fn((_opts?: { message?: string }) => Promise.resolve(true));
    shell.showConfirmDialog = confirm;
    act(() => store.hydrate({ library: { extra_libraries: [classical] } }));
    render(<ExtraLibraries store={store} />);
    fireEvent.click(el('extra-library-classical-remove'));
    await waitFor(() => expect(saved().library?.extra_libraries).toEqual([]));
    // says what Reorganize does with the folder after, and how to avoid it
    expect(confirm.mock.calls[0][0]?.message).toContain(
      'Reorganize files its albums like any other music folder',
    );
  });

  it('adds the folder to the library folders when it is on', async () => {
    stubFetch({ '/api/secondary-library': { success: true, checks: {} } });
    const onFolder = vi.fn(() => true);
    act(() => store.hydrate({ library: { extra_libraries: [classical] } }));
    render(<ExtraLibraries store={store} onFolder={onFolder} />);
    await waitFor(() => expect(onFolder).toHaveBeenCalledWith('/music-classical', null));
  });

  it('shows a banner when the server returns none of a folder', async () => {
    stubFetch({
      '/api/secondary-library': {
        success: true,
        checks: {
          classical: { checked: true, hidden: true, server: 'plex', folder: '/music-classical' },
        },
      },
    });
    act(() => store.hydrate({ library: { extra_libraries: [classical] } }));
    render(<ExtraLibraries store={store} />);
    await waitFor(() =>
      expect(el('extra-library-classical-hidden').textContent).toContain(
        'Plex returned none of the music in /music-classical',
      ),
    );
  });

  it('previews then moves for this library only, what the preview showed', async () => {
    const items = [
      { album_id: 1, title: 'Suites', artist: 'Bach', why: 'genre', action: 'move' },
      { album_id: 2, title: 'Mass', artist: 'Bach', why: 'genre', action: 'exists' },
    ];
    let savedAtPreview = -1;
    const calls = stubFetch({
      '/api/secondary-library': { success: true, checks: {} },
      '/api/secondary-library/move': (body: unknown) => {
        if (body === undefined)
          return {
            success: true,
            job: {
              state: 'done',
              done: 1,
              total: 1,
              result: {
                items: [{ ...items[0], action: 'moved' }, items[1]],
                moved: 1,
                left: 1,
                pending: 2,
              },
            },
          };
        if ((body as { apply?: boolean }).apply)
          return { success: true, job: { state: 'running', done: 0, total: 1 } };
        savedAtPreview = posted.length;
        return { success: true, items, to_move: 1 };
      },
    });
    shell.showConfirmDialog = vi.fn(() => Promise.resolve(true));
    act(() => store.hydrate({ library: { extra_libraries: [classical] } }));
    render(<ExtraLibraries store={store} />);
    await waitFor(() => expect(store.hasPending()).toBe(false));
    // a rule typed a moment ago is saved before the preview asks
    fireEvent.change(el('extra-library-classical-genres'), {
      target: { value: 'classical|opera' },
    });
    const before = posted.length;
    fireEvent.click(el('extra-library-classical-preview'));
    const plan = () => el('extra-library-classical-plan').textContent;
    await waitFor(() => expect(plan()).toContain('1 album would move to Classical.'));
    expect(savedAtPreview).toBeGreaterThan(before);
    expect(plan()).toContain('Bach: Suites (genre)');
    fireEvent.click(el('extra-library-classical-move'));
    await waitFor(() => expect(plan()).toContain('Moved 1 album.'));
    expect(plan()).toContain('1 file that arrived while it moved stayed where they were.');
    expect(plan()).toContain("Couldn't remove the old copy of 2 files yet");
    expect(plan()).toContain("It'll retry.");
    expect(calls.filter((c) => c.url.endsWith('/move')).map((c) => c.body)).toEqual([
      { apply: false, library: 'classical' },
      { apply: true, album_ids: [1], library: 'classical' },
      undefined,
    ]);
  });

  it("says what the server makes of a library's folder", async () => {
    stubFetch({
      '/api/secondary-library': {
        success: true,
        checks: {},
        libraries: [
          { id: 'classical', problem: 'the folder is the download folder, inside it or around it' },
        ],
      },
    });
    act(() => store.hydrate({ library: { extra_libraries: [classical] } }));
    render(<ExtraLibraries store={store} />);
    await waitFor(() =>
      expect(document.body.textContent).toContain(
        'Off until fixed: the folder is the download folder',
      ),
    );
  });

  it('never saves the page itself with autosave off', async () => {
    const calls = stubFetch({ '/api/secondary-library': { success: true, checks: {} } });
    shell._settingsAutosaveOff = true;
    try {
      act(() => store.hydrate({ library: { extra_libraries: [classical] } }));
      render(<ExtraLibraries store={store} />);
      await waitFor(() => expect(calls.length).toBe(1));
      fireEvent.change(el('extra-library-classical-genres'), { target: { value: 'opera' } });
      // the server is asked again after the change, and nothing was saved
      await waitFor(() => expect(calls.length).toBe(2), { timeout: 2000 });
      expect(posted).toEqual([]);
      expect(store.hasPending()).toBe(true);
    } finally {
      delete shell._settingsAutosaveOff;
    }
  });

  it('says no metadata match waits for musicbrainz and the primary source', () => {
    stubFetch({ '/api/secondary-library': { success: true, checks: {} } });
    act(() => store.hydrate({ library: { extra_libraries: [classical] } }));
    render(<ExtraLibraries store={store} />);
    expect(document.body.textContent).toContain(
      'both MusicBrainz and your primary metadata source have looked',
    );
  });

  it('stops adding at the most there can be', () => {
    stubFetch({ '/api/secondary-library': { success: true, checks: {} } });
    const many = Array.from({ length: MAX_EXTRA }, (_, i) => ({ ...classical, id: `c${i}` }));
    act(() => store.hydrate({ library: { extra_libraries: many } }));
    render(<ExtraLibraries store={store} />);
    expect(el('extra-library-add-karaoke').disabled).toBe(true);
  });

  it('a repeated id gets its own row, as the server reads it', () => {
    expect(extraLibraries({ extra_libraries: [classical, classical] }).map((l) => l.id)).toEqual([
      'classical',
      'classical-x',
    ]);
    expect(extraLibraries({ extra_libraries: [{ ...classical, id: 'Secondary' }] })[0].id).toBe(
      'secondary-x',
    );
  });

  it('says so when no rule is on', () => {
    stubFetch({ '/api/secondary-library': { success: true, checks: {} } });
    act(() => store.hydrate({ library: { extra_libraries: [{ ...classical, genres: '' }] } }));
    render(<ExtraLibraries store={store} />);
    expect(document.body.textContent).toContain('No rule is on');
  });
});
