import { beforeEach, describe, expect, it } from 'vitest';

import { songQueueTrack, type LibrarySong } from '../routes/library/-library-v2.songs';
import { loadDock, row, settle } from './dock-player';

/**
 * "Shuffle" over a library view of any size: the queue starts with 100 songs
 * and fills up as it runs low, every song once, then another round.
 */

const song = (n: number) =>
  ({
    id: n,
    track_id: n,
    title: `song ${n}`,
    artist_name: 'Someone',
    artist_id: 7,
    album_title: 'Album',
    album_id: 9,
    file_path: `/music/${n}.flac`,
    album_thumb_url: '/art/9.jpg',
    duration: 200000,
    bitrate: 900,
    track_number: 3,
  }) as unknown as LibrarySong;

/** the server's shuffle over `total` songs; a round counts from its seed */
function server(total: number) {
  const asked: URLSearchParams[] = [];
  let rounds = 0;
  const state = { down: false };
  const answer = (url: string) => {
    if (!url.startsWith('/api/library/v2/songs/shuffle')) return undefined;
    const params = new URL(url, 'http://x').searchParams;
    asked.push(params);
    if (state.down) throw new Error('offline');
    const at = Number(params.get('after'));
    const seed = params.get('seed') ?? `round${++rounds}`;
    const ids = Array.from({ length: total }, (_, i) => i + 1).slice(
      at,
      at + Number(params.get('count')),
    );
    const next = at + ids.length;
    return { success: true, songs: ids.map(song), seed, next: next < total ? String(next) : null };
  };
  return { asked, answer, state };
}

async function shuffling(total: number, view = {}) {
  const api = server(total);
  const dock = loadDock(api.answer);
  const result = await dock.run('shuffleLibraryView')(view, 'Your songs');
  await settle();
  return { ...api, dock, result, queued: () => dock.run('npQueue.length') as number };
}

beforeEach(() => localStorage.clear());

describe('shuffling a library view', () => {
  it('plays every song once and keeps the queue small', async () => {
    const { dock, asked, queued } = await shuffling(230, { letter: 'b' });
    const titles = () => dock.run('npQueue.map((t) => t.title)') as string[];
    const heard = new Set(titles());
    expect(heard.size).toBe(100);
    for (const more of [50, 50, 30]) {
      const before = titles();
      // two left after this one: time for more
      await dock.run('playQueueItem(npQueue.length - 3)');
      await settle();
      const added = titles().slice(titles().indexOf(before.at(-1)!) + 1);
      expect(added).toHaveLength(more);
      expect(added.filter((t) => heard.has(t))).toEqual([]);
      added.forEach((t) => heard.add(t));
      // the song playing, two ahead and the last 50 played
      expect(queued()).toBe(53 + more);
      expect(dock.run('npQueue[npQueueIndex].title')).toBe(dock.now());
    }
    expect(heard.size).toBe(230);
    // the filters and the place go with every ask
    expect(asked.map((p) => [p.get('letter'), p.get('seed'), p.get('after')])).toEqual([
      ['b', null, '0'],
      ['b', 'round1', '100'],
      ['b', 'round1', '150'],
      ['b', 'round1', '200'],
    ]);
  });

  it('starts another round after the last song, not with what just played', async () => {
    const { dock, asked } = await shuffling(102);
    await dock.run('playQueueItem(98)');
    for (const _ of [100, 101, 102]) await dock.end();
    expect(dock.now()).toBe('song 102');
    // asked for before the silence, with a seed of its own
    expect(asked.at(-1)!.get('after')).toBe('0');
    expect(asked.at(-1)!.get('seed')).toBeNull();
    await dock.end();
    expect(dock.now()).toBe('song 1');
  });

  it('a view that fits is an ordinary queue', async () => {
    const { dock, asked, queued } = await shuffling(30);
    expect(queued()).toBe(30);
    await dock.run('playQueueItem(28)');
    await dock.end();
    await dock.end();
    expect(dock.now()).toBe('song 30');
    expect(asked).toHaveLength(1);
    expect(dock.run('npMore')).toBeNull();
  });

  it('goes on after a reload', async () => {
    const first = await shuffling(230);
    await first.dock.run('playQueueItem(40)');
    const again = loadDock(first.answer);
    again.run('npRestoreQueue()');
    await again.run('playQueueItem(98)');
    await settle();
    expect(first.asked.at(-1)!.get('after')).toBe('100');
    expect(again.run('npQueue.length')).toBe(102);
  });

  it('goes on with shuffle and repeat all switched on too', async () => {
    const { dock, asked } = await shuffling(230);
    dock.run('handleNpShuffle()');
    dock.run('handleNpRepeat()');
    // all but the last few heard, in some order
    dock.run('npQueue.slice(1, 97).forEach((track) => npNotePlayed(track))');
    const last = [];
    for (let i = 0; i < 4; i++) {
      await dock.end();
      last.push(Number(dock.now()!.slice(5)));
    }
    expect(asked).toHaveLength(2);
    expect(Math.min(...last)).toBeGreaterThan(97);
    expect(new Set(last).size).toBe(4);
    // what it keeps is the last 50 heard, not the rows on top
    expect(dock.run('npQueue.length')).toBe(103);
    expect(dock.run('npQueue[0].title')).toBe('song 48');
  });

  it('stops when another queue, the radio or nothing takes over', async () => {
    for (const over of [
      (d: ReturnType<typeof loadDock>) => d.run('playTrackList')([row({ title: 'x', id: 900 })]),
      (d: ReturnType<typeof loadDock>) => d.run('npSetRadioMode(true)'),
      (d: ReturnType<typeof loadDock>) => d.run('clearQueue()'),
      (d: ReturnType<typeof loadDock>) => d.run('clearTrack()'),
    ]) {
      const { dock } = await shuffling(230);
      expect(dock.run('npMore')).not.toBeNull();
      await over(dock);
      expect(dock.run('npMore')).toBeNull();
    }
  });

  it('songs on their way when another queue starts stay out of it', async () => {
    const api = server(230);
    let hold: Promise<void> | null = null;
    const dock = loadDock(async (url) => {
      const json = api.answer(url);
      if (json && hold) await hold;
      return json;
    });
    await dock.run('shuffleLibraryView')({}, 'Your songs');
    let land!: () => void;
    hold = new Promise((r) => (land = r));
    await dock.run('playQueueItem(98)');
    await dock.run('playTrackList')([row({ title: 'x', id: 900 })], 'Other');
    land();
    await settle();
    expect(dock.run('npQueue.map((t) => t.title)')).toEqual(['x']);
    // and the new one doesn't go on with the old one's songs
    expect(dock.run('npMore')).toBeNull();
  });

  it('asks again with the next song when the server was away, and says so only in a silence', async () => {
    const { dock, state, queued } = await shuffling(230);
    state.down = true;
    await dock.run('playQueueItem(98)');
    await settle();
    expect(dock.toasts).toEqual([]);
    await dock.end();
    await dock.end();
    expect(dock.toasts).toEqual(["Couldn't load more songs"]);
    expect(dock.now()).toBe('song 100');
    state.down = false;
    dock.run('playNextInQueue()');
    await settle(8);
    expect(dock.now()).toBe('song 101');
    expect(queued()).toBeGreaterThan(50);
  });

  it('nothing to play leaves the queue there is alone', async () => {
    const dock = loadDock(server(0).answer);
    await dock.run('playTrackList')([row({ title: 'x', id: 900 })], 'Other');
    expect(await dock.run('shuffleLibraryView')({}, 'Your songs')).toEqual({ status: 'empty' });
    expect(dock.now()).toBe('x');
  });

  it('a song it fetches is the row the library page would queue', () => {
    const dock = loadDock();
    expect(dock.run('npMapLibrarySong')(song(4))).toEqual(songQueueTrack(song(4)));
  });
});
