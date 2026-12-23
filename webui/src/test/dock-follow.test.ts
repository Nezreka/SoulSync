import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { loadDock, row, settle, type Dock } from './dock-player';

/** somebody follows along (Discord status): the dock says when it pauses,
 *  goes on or jumps. nobody follows: not a word more than before */

const NOW = '/api/library/now-playing';
const said = (dock: Dock) =>
  dock.fetch.mock.calls
    .filter(([url]) => url === NOW)
    .map(([, init]) => JSON.parse((init as RequestInit).body as string) as Record<string, unknown>);

beforeEach(() => localStorage.clear());
afterEach(() => {
  vi.useRealTimers();
  document.body.innerHTML = '';
});

async function playing(follow: boolean) {
  const dock = loadDock((url) => (url === NOW ? { success: true, follow } : undefined));
  dock.run('initializeMediaPlayer()');
  dock.run(`setTrackInfo(${JSON.stringify(row({ title: 'Angel', id: 7 }))})`);
  dock.run('audioPlayer.currentTime = 5');
  dock.run('npMaybeSendNowPlaying()');
  await settle();
  vi.useFakeTimers();
  return dock;
}
const change = (dock: Dock, name: string) => {
  dock.run(`audioPlayer.dispatchEvent(new Event('${name}'))`);
};

describe('following the dock', () => {
  it('says it paused once things settle, and where it goes on', async () => {
    const dock = await playing(true);
    Object.defineProperty(document.getElementById('audio-player'), 'paused', {
      configurable: true,
      value: true,
    });
    change(dock, 'pause');
    expect(said(dock)).toHaveLength(1);
    vi.advanceTimersByTime(1300);
    expect(said(dock)[1]).toMatchObject({ going_on: true, playing: false });
    Object.defineProperty(document.getElementById('audio-player'), 'paused', {
      configurable: true,
      value: false,
    });
    dock.run('audioPlayer.currentTime = 90');
    // a jump is a pause, a seek and a start: one word for all of it
    for (const name of ['pause', 'seeked', 'play']) change(dock, name);
    vi.advanceTimersByTime(1300);
    expect(said(dock)).toHaveLength(3);
    expect(said(dock)[2]).toMatchObject({
      going_on: true,
      playing: true,
      position_ms: 90_000,
      track: { title: 'Angel' },
    });
  });

  it('says it stopped, and when the page goes', async () => {
    const dock = await playing(true);
    window.dispatchEvent(new Event('pagehide'));
    expect(said(dock)[1]).toMatchObject({ going_on: true, playing: false });
    dock.run('clearTrack()');
    vi.advanceTimersByTime(1300);
    expect(said(dock)[2]).toMatchObject({ going_on: true, playing: false });
  });

  it('is quiet when nobody follows', async () => {
    const dock = await playing(false);
    change(dock, 'pause');
    dock.run('clearTrack()');
    window.dispatchEvent(new Event('pagehide'));
    vi.advanceTimersByTime(5000);
    expect(said(dock)).toHaveLength(1);
    expect(said(dock)[0]).not.toHaveProperty('going_on');
  });
});
