import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { loadDock, row } from './dock-player';

// a song this browser can't play: said once. it was two messages for every
// song a queue passed over, "Audio format not supported" and then "Skipping
// track: Audio format not supported"
const CANT = 'Audio format not supported by your browser. Try downloading instead.';

const deaf = () => {
  const dock = loadDock();
  dock.run('audioPlayer.play = async () => { throw new Error("no supported source"); }');
  return dock;
};

beforeEach(() => {
  localStorage.clear();
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
});
afterEach(() => vi.useRealTimers());

it('in a queue the queue says it, with the song it goes on from', async () => {
  const dock = deaf();
  const result = dock.run('playTrackList')(
    [row({ title: 'one', id: 1 }), row({ title: 'two', id: 2 })],
    'Test',
  );
  await vi.advanceTimersByTimeAsync(3_100); // its three tries
  expect((await result).status).toBe('skipped');
  expect(dock.toasts).toEqual([`Skipping track: ${CANT}`]);
});

it('on its own it still says so', async () => {
  const dock = deaf();
  const result = dock.run('startAudioPlayback()');
  await vi.advanceTimersByTimeAsync(3_100);
  expect((await result).status).toBe('failed');
  expect(dock.toasts).toEqual([CANT]);
});
