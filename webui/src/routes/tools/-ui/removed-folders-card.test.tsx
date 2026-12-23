/**
 * Removed Library Folders (#2827): Find lists the folders, Check previews,
 * asks, and only reconciles on a yes. Settings asks the same way when a
 * folder is taken out, and saves before the server looks.
 */

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { offerRemovedFolder, previewMessage } from '../-removed-folders.api';
import { RemovedFoldersCard } from './removed-folders-card';

const fetchMock = vi.fn();
const toastSpy = vi.fn();
const confirmSpy = vi.fn();

const PREVIEW = {
  root: '/music2',
  files: 764,
  tracks: 511,
  open_files: 764,
  already_missing: 0,
  still_there: 2,
  unavailable_files: 762,
  unavailable_tracks: 510,
  copy_elsewhere_tracks: 40,
  spare_records: 30,
  twins_to_fold: 10,
  lost_tracks: 470,
  reacquire_tracks: 13,
  released_tracks: 0,
  redownload_deleted: true,
  examples: ['/music2/A/B/x.flac'],
};

const RESULT = {
  root: '/music2',
  checked: 764,
  confirmed: 722,
  still_there: 2,
  repointed: 0,
  folded: 40,
  released: 0,
  tracks_changed: 470,
  wishlist_updates: 13,
  stopped: false,
};

let posts: string[] = [];

function serve({ count = 764 } = {}) {
  posts = [];
  fetchMock.mockImplementation((url: string, init?: RequestInit) => {
    let body: unknown = { success: true };
    if (init?.method === 'POST') {
      posts.push(url);
    } else if (url.includes('/count')) {
      body = { success: true, root: '/music2', files: count };
    } else if (url.endsWith('/status')) {
      const reconcile = posts.at(-1)?.endsWith('/reconcile');
      body = {
        status: 'done',
        action: reconcile ? 'reconcile' : 'preview',
        root: '/music2',
        checked: 764,
        total: 764,
        result: reconcile ? RESULT : PREVIEW,
        error: null,
      };
    } else {
      body = { success: true, folders: [{ root: '/music2', files: 764, tracks: 511 }] };
    }
    return Promise.resolve({ ok: true, status: 200, json: async () => body } as never);
  });
}

beforeEach(() => {
  fetchMock.mockReset();
  toastSpy.mockReset();
  confirmSpy.mockReset().mockResolvedValue(true);
  vi.stubGlobal('fetch', fetchMock);
  Object.assign(window, { showToast: toastSpy, showConfirmDialog: confirmSpy });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('RemovedFoldersCard', () => {
  it('lists the removed folders, previews, asks, then reconciles', async () => {
    serve();
    render(<RemovedFoldersCard />);
    fireEvent.click(screen.getByText('Find Removed Folders'));
    await screen.findByText('/music2');
    fireEvent.click(screen.getByText('Check'));
    await waitFor(() => expect(confirmSpy).toHaveBeenCalled(), { timeout: 4000 });
    const asked = confirmSpy.mock.calls[0][0];
    expect(asked.message).toContain('762 files can');
    expect(asked.message).toContain('13 wanted songs will be looked for again');
    expect(asked.confirmText).toBe('Mark 762 files missing');
    await waitFor(
      () =>
        expect(toastSpy).toHaveBeenCalledWith(
          expect.stringContaining('722 files marked missing'),
          'success',
        ),
      { timeout: 4000 },
    );
    expect(posts.map((u) => u.split('/').pop())).toEqual(['preview', 'reconcile']);
  }, 10000);

  it('a no changes nothing', async () => {
    serve();
    confirmSpy.mockResolvedValue(false);
    render(<RemovedFoldersCard />);
    fireEvent.click(screen.getByText('Find Removed Folders'));
    fireEvent.click(await screen.findByText('Check'));
    await waitFor(() => expect(confirmSpy).toHaveBeenCalled(), { timeout: 4000 });
    await new Promise((r) => setTimeout(r, 50));
    expect(posts.map((u) => u.split('/').pop())).toEqual(['preview']);
  }, 10000);
});

describe('offerRemovedFolder', () => {
  it('asks nothing when no records are under the folder', async () => {
    serve({ count: 0 });
    const save = vi.fn().mockResolvedValue(true);
    await offerRemovedFolder('/music2', save);
    expect(confirmSpy).not.toHaveBeenCalled();
    expect(save).not.toHaveBeenCalled();
  });

  it('keep as is saves nothing and checks nothing', async () => {
    serve();
    confirmSpy.mockResolvedValue(false);
    const save = vi.fn().mockResolvedValue(true);
    await offerRemovedFolder('/music2', save);
    expect(confirmSpy.mock.calls[0][0].cancelText).toBe('Keep as is');
    expect(save).not.toHaveBeenCalled();
    expect(posts).toEqual([]);
  });

  it('check folder saves the removal before the server looks', async () => {
    serve();
    confirmSpy.mockResolvedValueOnce(true).mockResolvedValueOnce(false);
    const save = vi.fn().mockImplementation(async () => {
      expect(posts).toEqual([]);
      return true;
    });
    await offerRemovedFolder('/music2', save);
    expect(save).toHaveBeenCalledTimes(1);
    expect(posts.map((u) => u.split('/').pop())).toEqual(['preview']);
  }, 10000);
});

it('previewMessage says what is wanted again and what is let go', () => {
  const off = previewMessage({ ...PREVIEW, reacquire_tracks: 0, released_tracks: 5 });
  expect(off).toContain("5 wanted songs won't be downloaded again");
  expect(off).not.toContain('looked for again');
});
