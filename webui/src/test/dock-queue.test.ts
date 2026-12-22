import { beforeEach, describe, expect, it } from 'vitest';

import { loadDock, row, settle } from './dock-player';

const SONGS = ['a', 'b', 'c', 'd', 'e', 'f'].map((title, i) => ({ title, id: i + 1 }));
const upNext = () =>
  document.getElementById('np-upnext')!.classList.contains('hidden')
    ? null
    : document.getElementById('np-upnext-title')!.textContent;

async function playing(songs = SONGS, answer?: Parameters<typeof loadDock>[0]) {
  const dock = loadDock(answer);
  await dock.run('playTrackList')(songs.map(row), 'Test');
  await settle();
  return dock;
}

beforeEach(() => localStorage.clear());

describe('dock queue', () => {
  it('names the song shuffle really plays next, every time', async () => {
    const dock = await playing();
    dock.run('handleNpShuffle()');
    for (let i = 1; i < SONGS.length; i++) {
      const said = upNext();
      expect(said).not.toBeNull();
      await dock.end();
      expect(dock.now()).toBe(said);
    }
    expect(upNext()).toBeNull();
  });

  it('names the first song at the end of a queue on repeat all', async () => {
    const dock = await playing(SONGS.slice(0, 2));
    await dock.end();
    expect(upNext()).toBeNull();
    dock.run('handleNpRepeat()');
    expect(upNext()).toBe('a');
  });

  it('play next is next under shuffle too', async () => {
    const dock = await playing();
    dock.run('handleNpShuffle()');
    dock.run('playNext')(row({ title: 'asked', id: 90 }));
    expect(upNext()).toBe('asked');
    dock.run('npv2QueuePlayNext(6)');
    expect(upNext()).toBe('f');
    await dock.end();
    await dock.end();
    expect(dock.now()).toBe('asked');
  });

  it('clear played keeps the songs shuffle has not played', async () => {
    const dock = await playing();
    dock.run('handleNpShuffle()');
    const played = ['a'];
    for (let i = 0; i < 2; i++) {
      await dock.end();
      played.push(dock.now()!);
    }
    dock.run('npv2ClearPlayed()');
    const left = dock.run('npQueue.map((t) => t.title)') as string[];
    expect(left).toEqual(SONGS.map((s) => s.title).filter((t) => !played.slice(0, 2).includes(t)));
    expect(dock.run('npQueue[npQueueIndex].title')).toBe(dock.now());
    expect(dock.toasts.at(-1)).toBe('Cleared 2 played tracks');
  });

  it('clear played keeps the songs a jump down the list passed over', async () => {
    const dock = await playing();
    await dock.run('playQueueItem(3)');
    dock.run('npv2ClearPlayed()');
    expect(dock.run('npQueue.map((t) => t.title)')).toEqual(['b', 'c', 'd', 'e', 'f']);
    expect(dock.run('npQueueIndex')).toBe(2);
  });

  it('a cleared queue stays cleared after a reload', async () => {
    const dock = await playing();
    expect(localStorage.getItem('soulsync-np-queue')).not.toBeNull();
    dock.run('clearQueue()');
    expect(localStorage.getItem('soulsync-np-queue')).toBeNull();
    expect(upNext()).toBeNull();
  });
});

describe('dock crossfade', () => {
  const fade = async (dock: Awaited<ReturnType<typeof playing>>) => {
    dock.run('npCrossfadeOn = true; npCrossfadeSeconds = () => 0.12');
    const audio = document.getElementById('audio-player') as HTMLAudioElement;
    Object.assign(audio, { duration: 100, currentTime: 99.7 });
    dock.run('npCrossfadeSeconds = () => 0.5; npCrossfadeTick()');
    return (document.getElementById('audio-player-xfade') as HTMLAudioElement).src;
  };

  it('fades into the song shuffle plays next, asking for its file by its id', async () => {
    const dock = await playing();
    dock.run('handleNpShuffle()');
    const said = upNext()!;
    const id = SONGS.find((s) => s.title === said)!.id;
    const src = await fade(dock);
    expect(src).toContain(`path=${encodeURIComponent(`/music/${said}.flac`)}`);
    expect(src).toContain(`&lib2_track_id=${id}&`);
    await new Promise((r) => setTimeout(r, 900));
    expect(dock.now()).toBe(said);
  });

  it('lands on the song it faded into when the queue moved meanwhile', async () => {
    const dock = await playing();
    await fade(dock);
    dock.run('npReorderQueue(1, 4)');
    await new Promise((r) => setTimeout(r, 900));
    expect(dock.now()).toBe('b');
    expect(dock.run('npQueueIndex')).toBe(4);
  });

  it('goes on when the song it was fading into was taken out', async () => {
    const dock = await playing();
    await fade(dock);
    dock.run('removeFromQueue(1)');
    await new Promise((r) => setTimeout(r, 900));
    expect(dock.now()).toBe('c');
    expect(document.getElementById('audio-player-xfade')).toHaveProperty('paused', true);
  });
});

describe('dock radio', () => {
  const batch = (from: number) =>
    Array.from({ length: 5 }, (_, i) => ({
      id: from + i,
      title: `r${from + i}`,
      file_path: `/r/${from + i}`,
    }));
  const asked = (dock: Awaited<ReturnType<typeof playing>>) =>
    dock.fetch.mock.calls
      .map(([url]) => new URL(String(url), 'http://x'))
      .filter((u) => u.pathname === '/api/library/radio')
      .map((u) => Object.fromEntries(u.searchParams));

  async function radio() {
    let next = 100;
    const dock = await playing(SONGS.slice(0, 1), (url) => {
      if (!url.startsWith('/api/library/radio')) return undefined;
      next += 10;
      return { success: true, tracks: batch(next) };
    });
    dock.run('npSetRadioMode(true, { fetchIfNeeded: true })');
    await settle();
    return dock;
  }

  it('says where it started, what just played and what is queued', async () => {
    const dock = await radio();
    expect(asked(dock)[0]).toEqual({ track_id: '1', limit: '20', from: '1', exclude: '1' });
    for (let i = 0; i < 3; i++) await dock.end();
    expect(asked(dock)[1]).toMatchObject({
      track_id: '112',
      recent: '111,110,1',
      from: '1',
    });
    expect(asked(dock)[1].exclude.split(',').sort()).toEqual(
      ['1', '110', '111', '112', '113', '114'].sort(),
    );
  });

  it('asks for more while songs are left, so the next one is there', async () => {
    const dock = await radio();
    for (let i = 0; i < 12; i++) {
      await dock.end();
      expect(upNext()).not.toBeNull();
    }
    expect(dock.run('npQueue.length')).toBeGreaterThan(13);
    expect(dock.toasts.filter((t) => t.startsWith('Radio: Added'))).toHaveLength(1);
  });

  it('says nothing twice: a song already in the queue is not added again', async () => {
    const dock = await playing(SONGS.slice(0, 1), (url) =>
      url.startsWith('/api/library/radio') ? { tracks: [...batch(1), ...batch(200)] } : undefined,
    );
    dock.run('npSetRadioMode(true, { fetchIfNeeded: true })');
    await settle();
    expect(dock.run('npQueue.map(npRadioTrackId)')).toEqual([
      1, 2, 3, 4, 5, 200, 201, 202, 203, 204,
    ]);
  });

  it('goes on at the end while the answer is still on its way, and only then', async () => {
    let land!: (v: unknown) => void;
    const dock = await playing(SONGS.slice(0, 2), (url) =>
      url.startsWith('/api/library/radio') ? new Promise((r) => (land = r)) : undefined,
    );
    dock.run('npSetRadioMode(true, { fetchIfNeeded: true })');
    await dock.end();
    await dock.end();
    expect(dock.now()).toBe('b');
    expect(asked(dock)).toHaveLength(1);
    land({ tracks: batch(300) });
    await settle();
    expect(dock.now()).toBe('r300');
  });

  it('a refill for a paused song does not start the next one', async () => {
    let land!: (v: unknown) => void;
    const dock = await playing(SONGS.slice(0, 1), (url) =>
      url.startsWith('/api/library/radio') ? new Promise((r) => (land = r)) : undefined,
    );
    dock.run('npSetRadioMode(true, { fetchIfNeeded: true }); isPlaying = false');
    await settle();
    land({ tracks: batch(300) });
    await settle();
    expect(dock.now()).toBe('a');
    expect(upNext()).toBe('r300');
  });

  it('songs for a queue that was replaced stay out of the new one', async () => {
    const land: ((v: unknown) => void)[] = [];
    const dock = await playing(SONGS.slice(0, 1), (url) =>
      url.startsWith('/api/library/radio') ? new Promise((r) => land.push(r)) : undefined,
    );
    dock.run('npSetRadioMode(true, { fetchIfNeeded: true })');
    await settle();
    await dock.run('playTrackList')([row({ title: 'z', id: 50 })], 'Z Radio');
    dock.run('npSetRadioMode(true, { fetchIfNeeded: true })');
    await settle();
    expect(asked(dock)[1]).toMatchObject({ track_id: '50', from: '50' });
    land[0]({ tracks: batch(300) });
    await settle();
    expect(dock.run('npQueue.map((t) => t.title)')).toEqual(['z']);
    expect(dock.toasts.filter((t) => t.startsWith('Radio: Added'))).toEqual([]);
    land[1]({ tracks: batch(400) });
    await settle();
    expect(dock.run('npQueue.length')).toBe(6);
  });

  it('a radio from a playlist opens with the song it answers first and stays near it', async () => {
    const dock = loadDock((url) => {
      if (!url.startsWith('/api/library/radio')) return undefined;
      return {
        success: true,
        tracks: url.includes('kind=') ? batch(500).slice(0, 2) : batch(600),
      };
    });
    expect(await dock.run('startSetRadio')('playlist', 7, 'Mix')).toBe(true);
    await settle();
    expect(asked(dock)[0]).toEqual({ kind: 'playlist', id: '7', limit: '25' });
    expect(dock.now()).toBe('r500');
    expect(dock.run('npPlayContext')).toBe('Mix Radio');
    // two songs in it: the radio goes on by itself
    expect(asked(dock)[1]).toMatchObject({ track_id: '500', from: '500' });
    expect(dock.run('npQueue.length')).toBe(7);
  });

  it('nothing on disk leaves what plays alone, and so does something started meanwhile', async () => {
    let tracks: unknown[] = [];
    const dock = await playing(SONGS.slice(0, 2), (url) =>
      url.startsWith('/api/library/radio') ? { success: true, tracks } : undefined,
    );
    expect(await dock.run('startSetRadio')('album', 4, 'Blue')).toBe(false);
    expect(dock.now()).toBe('a');
    expect(dock.toasts.at(-1)).toBe('Nothing from Blue is on disk yet');
    tracks = batch(500);
    const started = dock.run('startSetRadio')('album', 4, 'Blue');
    while (dock.run('npQueue[0]?.title') !== 'r500') await Promise.resolve();
    await dock.run('playTrackList')([row({ title: 'z', id: 50 })], 'Z');
    expect(await started).toBe(false);
    await settle();
    expect(dock.now()).toBe('z');
    expect(dock.run('npRadioMode')).toBe(false);
  });

  it('the library radio has no song it stays near', async () => {
    const dock = loadDock((url) =>
      url.startsWith('/api/library/radio')
        ? { success: true, tracks: url.includes('library=1') ? batch(500).slice(0, 2) : batch(600) }
        : undefined,
    );
    await dock.run('startLibraryRadio()');
    await settle();
    expect(asked(dock)[1]).toMatchObject({ track_id: '500' });
    expect(asked(dock)[1]).not.toHaveProperty('from');
  });
});
