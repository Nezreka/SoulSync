/** what a batch edit says, and what its button does */

import { afterEach, describe, expect, it, vi } from 'vitest';

import { batchText, editSongs, type BatchAction, type BatchResult } from './batch-edit';

function result(counts: BatchResult['counts'], more: Partial<BatchResult> = {}): BatchResult {
  return { songs: [], counts, track_count: 9, undo: 'tok', ...more };
}
const to = { id: 5, name: 'Road trip', track_count: 12 };

describe('what a batch edit says', () => {
  it.each<[BatchAction, BatchResult, string | undefined, string]>([
    ['remove', result({ removed: 3 }), undefined, 'Took out 3 songs'],
    ['remove', result({ removed: 1 }), 'Alright', 'Took out Alright'],
    ['top', result({ moved: 2 }), undefined, 'Moved 2 songs to the top'],
    ['bottom', result({ moved: 1 }), undefined, 'Moved 1 song to the end'],
    ['copy', result({ copied: 1200 }, { to }), undefined, 'Copied 1,200 songs to Road trip'],
    [
      'copy',
      result({ copied: 3, already_there: 2 }, { to }),
      undefined,
      'Copied 3 songs to Road trip. 2 were already there',
    ],
    [
      'move',
      result({ moved: 3, already_there: 1, gone: 2 }, { to }),
      undefined,
      'Moved 3 songs to Road trip. 1 was already there and stayed here. 2 had already gone',
    ],
    ['copy', result({ already_there: 4 }, { to, undo: null }), undefined, 'Already in Road trip'],
    [
      'copy',
      result({ hidden: 1 }, { to, undo: null }),
      undefined,
      'Explicit songs are hidden for this profile',
    ],
    ['remove', result({ gone: 1 }), undefined, "That song isn't in this playlist any more"],
    ['top', result({ gone: 2 }), undefined, "Those songs aren't in this playlist any more"],
  ])('%s %o', (action, res, title, line) => {
    expect(batchText(action, res, title)).toBe(line);
  });
});

describe('a batch edit', () => {
  const calls: { url: string; body: unknown }[] = [];
  const answers: { status: number; body: unknown }[] = [];
  function serve(...list: { status: number; body: unknown }[]) {
    calls.length = 0;
    answers.splice(0, answers.length, ...list);
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        calls.push({ url, body: JSON.parse(String(init?.body)) });
        const next = answers.shift() ?? { status: 500, body: {} };
        return new Response(JSON.stringify(next.body), { status: next.status });
      }),
    );
  }
  afterEach(() => vi.unstubAllGlobals());

  const songs = [{ position: 2, key: 'k2' }];

  it('sends which songs and where they were, and its Undo puts them back', async () => {
    serve(
      { status: 200, body: { success: true, ...result({ removed: 1 }) } },
      { status: 200, body: { success: true, playlists: [7] } },
    );
    const say = vi.fn();
    const changed = vi.fn();
    await editSongs({ playlistId: 7, action: 'remove', songs, title: 'Two', say, changed });
    expect(calls).toEqual([
      { url: '/api/user-playlists/7/tracks/batch', body: { action: 'remove', songs } },
    ]);
    expect(say).toHaveBeenCalledWith(
      'Took out Two',
      'success',
      expect.objectContaining({ label: 'Undo' }),
    );
    expect(changed).toHaveBeenCalledTimes(1);
    say.mock.calls[0][2].run();
    await vi.waitFor(() => expect(changed).toHaveBeenCalledTimes(2));
    expect(calls[1]).toEqual({ url: '/api/user-playlists/undo', body: { undo: 'tok' } });
    expect(say).toHaveBeenLastCalledWith('Put back the way it was', 'success');
  });

  it('says why an undo was refused, and shows the list as it is', async () => {
    serve(
      { status: 200, body: { success: true, ...result({ removed: 1 }) } },
      { status: 409, body: { error: "Mix changed since, so this can't be undone" } },
    );
    const say = vi.fn();
    const changed = vi.fn();
    await editSongs({ playlistId: 7, action: 'remove', songs, say, changed });
    say.mock.calls[0][2].run();
    await vi.waitFor(() => expect(changed).toHaveBeenCalledTimes(2));
    expect(say).toHaveBeenLastCalledWith("Mix changed since, so this can't be undone", 'error');
  });

  it('offers to copy one anyway when it looks like it is there', async () => {
    serve(
      { status: 200, body: { success: true, ...result({ already_there: 1 }, { to, undo: null }) } },
      { status: 200, body: { success: true, ...result({ copied: 1 }, { to }) } },
    );
    const say = vi.fn();
    await editSongs({ playlistId: 7, action: 'copy', songs, to, say, changed: vi.fn() });
    expect(say).toHaveBeenCalledWith(
      'Already in Road trip',
      'info',
      expect.objectContaining({ label: 'Copy anyway' }),
    );
    say.mock.calls[0][2].run();
    await vi.waitFor(() => expect(say).toHaveBeenCalledTimes(2));
    expect(calls[1].body).toEqual({ action: 'copy', songs, to: 5, allow_duplicates: true });
  });

  it("says what went wrong and shows the list again when it didn't save", async () => {
    serve({ status: 403, body: { error: 'You can only listen to this playlist' } });
    const say = vi.fn();
    const changed = vi.fn();
    const done = await editSongs({ playlistId: 7, action: 'top', songs, say, changed });
    expect(done).toBeNull();
    expect(say).toHaveBeenCalledWith('You can only listen to this playlist', 'error');
    expect(changed).toHaveBeenCalledTimes(1);
  });
});
