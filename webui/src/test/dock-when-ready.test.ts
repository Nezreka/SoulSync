import { beforeEach, describe, expect, it } from 'vitest';

import { loadDock, row, settle } from './dock-player';

/**
 * play it when it's ready: the songs of a download go into the player as they
 * come in, in the album's order. nothing that plays is cut off, and a download
 * that comes to nothing says so once.
 */

type Task = { track_index: number; status: string; final_file_path?: string };
const download = {
  phase: 'downloading',
  tasks: [] as Task[],
  analysis_results: [] as Record<string, unknown>[],
};
let gone = false;
let library: Record<string, Record<string, unknown>> = {};
const song = (n: number) => ({
  name: `s${n}`,
  artists: [{ name: 'Artist' }],
  album: { name: 'Blue', images: [{ url: '/blue.jpg' }] },
});
const done = (n: number): Task => ({
  track_index: n,
  status: 'completed',
  final_file_path: `/m/s${n}.flac`,
});

function dockWithDownload() {
  const dock = loadDock((url, init) => {
    if (url.startsWith('/api/download_status/batch'))
      return { batches: gone ? {} : { b1: download } };
    if (url === '/api/discover/resolve-playable') {
      const { tracks } = JSON.parse(String(init?.body)) as { tracks: { title: string }[] };
      return { queue_tracks: tracks.map((t) => library[t.title] ?? { ...t, file_path: '' }) };
    }
    return undefined;
  });
  const poll = async () => {
    await dock.run('npPollWaits()');
    await settle();
  };
  return { dock, poll, titles: () => dock.run('npQueue.map((t) => t.title)') };
}

beforeEach(() => {
  localStorage.clear();
  Object.assign(download, { phase: 'downloading', tasks: [], analysis_results: [] });
  gone = false;
  library = {};
});

describe('play it when it’s ready', () => {
  it('plays an album from its first song as the songs come in, in its order', async () => {
    const { dock, poll, titles } = dockWithDownload();
    expect(dock.run('whenReadyLabel("b1")')).toBe("Play when it's ready");
    download.tasks = [{ track_index: 0, status: 'downloading' }, done(1)];
    dock.run('playWhenReady')('b1', [song(0), song(1), song(2)], 'Blue');
    expect(dock.run('whenReadyLabel("b1")')).toBe("Plays when it's ready");
    await settle();
    // the second one is here, and waits for the first
    expect(dock.now()).toBeUndefined();
    download.tasks = [done(0), done(1), { track_index: 2, status: 'searching' }];
    await poll();
    expect(dock.now()).toBe('s0');
    expect(titles()).toEqual(['s0', 's1']);
    expect(dock.run('npPlayContext')).toBe('Blue');
    expect(dock.run('npQueue[1].file_path')).toBe('/m/s1.flac');
    Object.assign(download, { phase: 'complete', tasks: [done(0), done(1), done(2)] });
    await poll();
    expect(titles()).toEqual(['s0', 's1', 's2']);
    expect(dock.now()).toBe('s0');
    expect(dock.run('isWaitingToPlay("b1")')).toBe(false);
    expect(dock.toasts).toEqual([]);
  });

  it('goes to the end of the queue when something plays, and is said once', async () => {
    const { dock, poll, titles } = dockWithDownload();
    await dock.run('playTrackList')([row({ title: 'a', id: 1 })], 'Test');
    await settle();
    dock.toasts.length = 0;
    expect(dock.run('whenReadyLabel("b1")')).toBe("Add to queue when it's ready");
    dock.run('playWhenReady')('b1', [song(0), song(1)], 'Blue');
    await settle();
    download.tasks = [done(0)];
    await poll();
    download.tasks = [done(0), done(1)];
    await poll();
    expect(titles()).toEqual(['a', 's0', 's1']);
    expect(dock.now()).toBe('a');
    expect(dock.toasts).toEqual(['Blue is ready and in the queue']);
  });

  it('a song paused stays paused when the queue was asked for', async () => {
    const { dock, poll, titles } = dockWithDownload();
    await dock.run('playTrackList')([row({ title: 'a', id: 1 })], 'Test');
    await settle();
    dock.run('playWhenReady')('b1', [song(0)], 's0');
    dock.run('isPlaying = false');
    download.tasks = [done(0)];
    await poll();
    expect(titles()).toEqual(['a', 's0']);
    expect(dock.now()).toBe('a');
  });

  it('goes on when the queue ran out before the next song came', async () => {
    const { dock, poll } = dockWithDownload();
    download.tasks = [done(0)];
    dock.run('playWhenReady')('b1', [song(0), song(1)], 'Blue');
    await settle();
    await settle();
    expect(dock.now()).toBe('s0');
    await dock.end();
    download.tasks = [done(0), done(1)];
    await poll();
    expect(dock.now()).toBe('s1');
  });

  it('plays the library’s own row when it’s the same file, and a song you had already', async () => {
    const { dock, poll } = dockWithDownload();
    library = {
      s0: { ...row({ title: 's0', id: 70 }), file_path: '/lib/s0.flac' },
      s1: { ...row({ title: 's1', id: 71 }), file_path: '/lib/another s1.flac' },
    };
    download.analysis_results = [{ track_index: 0, found: true, matched_track_id: 70 }];
    download.tasks = [done(1)];
    dock.run('playWhenReady')('b1', [song(0), song(1)], 'Blue');
    await settle();
    await poll();
    expect(dock.run('npQueue.map(npRadioTrackId)')).toEqual([70, null]);
    // the library's s1 is another recording: the one that came in plays
    expect(dock.run('npQueue[1].file_path')).toBe('/m/s1.flac');
  });

  it('says once that nothing came of it, and leaves out the songs that failed', async () => {
    const { dock, poll, titles } = dockWithDownload();
    dock.run('playWhenReady')('b1', [song(0), song(1)], 'Blue');
    await settle();
    Object.assign(download, {
      phase: 'complete',
      tasks: [
        { track_index: 0, status: 'failed' },
        { track_index: 1, status: 'not_found' },
      ],
    });
    await poll();
    await poll();
    expect(dock.toasts).toEqual(["Couldn't get Blue, so there's nothing to play"]);
    expect(dock.now()).toBeUndefined();
    download.tasks = [{ track_index: 0, status: 'failed' }, done(1)];
    dock.run('playWhenReady')('b1', [song(0), song(1)], 'Blue');
    await settle();
    await settle();
    expect(titles()).toEqual(['s1']);
    expect(dock.toasts).toHaveLength(1);
  });

  it('a download that was cancelled, or taken back, is quiet', async () => {
    const { dock, poll } = dockWithDownload();
    dock.run('playWhenReady')('b1', [song(0)], 's0');
    await settle();
    dock.run('cancelPlayWhenReady("b1")');
    download.tasks = [done(0)];
    await poll();
    expect(dock.now()).toBeUndefined();
    Object.assign(download, {
      phase: 'cancelled',
      tasks: [{ track_index: 0, status: 'cancelled' }],
    });
    dock.run('playWhenReady')('b1', [song(0)], 's0');
    await settle();
    await settle();
    expect(dock.run('isWaitingToPlay("b1")')).toBe(false);
    expect(dock.toasts).toEqual([]);
  });

  it('asks the library about a download the server forgot', async () => {
    const { dock, poll } = dockWithDownload();
    library = { s0: { ...row({ title: 's0', id: 70 }), file_path: '/lib/s0.flac' } };
    gone = true;
    dock.run('playWhenReady')('b1', [song(0)], 's0');
    await settle();
    await poll();
    expect(dock.now()).toBeUndefined();
    for (let i = 0; i < 3; i++) await poll();
    expect(dock.now()).toBe('s0');
  });

  it('the rest of an album stays away once something else was put on', async () => {
    const { dock, poll, titles } = dockWithDownload();
    download.tasks = [done(0)];
    dock.run('playWhenReady')('b1', [song(0), song(1)], 'Blue');
    await settle();
    await settle();
    await dock.run('playTrackList')([row({ title: 'z', id: 50 })], 'Z');
    download.tasks = [done(0), done(1)];
    await poll();
    expect(titles()).toEqual(['z']);
    expect(dock.run('isWaitingToPlay("b1")')).toBe(false);
  });

  it('nothing starts after the sleep timer', async () => {
    const { dock, poll } = dockWithDownload();
    dock.run('playWhenReady')('b1', [song(0)], 's0');
    await settle();
    dock.run('npFireSleepTimer()');
    download.tasks = [done(0)];
    await poll();
    expect(dock.now()).toBeUndefined();
  });
});
