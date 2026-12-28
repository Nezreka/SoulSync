/**
 * the manager's mini player and the player app's are on one page: whichever
 * starts, the other one stops. a show in /player used to start over the music.
 */

import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { installOneAtATime, joinPage, useLastSide } from './one-at-a-time';

type Listener = () => void;

/** other tabs, and what was said to them */
class Channel {
  static all: Channel[] = [];
  said: unknown[] = [];
  onmessage: ((e: { data: unknown }) => void) | null = null;
  close = vi.fn();
  constructor(readonly name: string) {
    Channel.all.push(this);
  }
  postMessage(data: unknown) {
    this.said.push(data);
  }
}

let status = 'idle';
let changed = new Set<Listener>();
const engine = {
  getState: () => ({ status }) as never,
  subscribe: (l: Listener) => {
    changed.add(l);
    return () => changed.delete(l);
  },
  asRoom: <T,>(run: () => T) => run(),
  pause: vi.fn(() => is('paused')),
  claimKeys: vi.fn(),
};
function is(next: string) {
  status = next;
  act(() => changed.forEach((l) => l()));
}

let audio: HTMLAudioElement;
const library = { pause: vi.fn(), keys: vi.fn() };
const libraryPlays = () => act(() => void audio.dispatchEvent(new Event('play')));
let uninstall = () => {};

beforeEach(() => {
  vi.stubGlobal('BroadcastChannel', Channel);
  Channel.all = [];
  status = 'idle';
  changed = new Set();
  document.body.innerHTML = '<audio id="audio-player"></audio><audio id="other"></audio>';
  audio = document.getElementById('audio-player') as HTMLAudioElement;
  window.pauseLibraryPlayback = library.pause;
  window.claimLibraryKeys = library.keys;
  uninstall = installOneAtATime();
});

afterEach(() => {
  act(uninstall);
  vi.clearAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  delete document.body.dataset.playerOpen;
  document.body.className = '';
});

describe('one player at a time', () => {
  it('a show starts, and the music from the manager stops', () => {
    joinPage(engine);
    const last = renderHook(useLastSide);
    libraryPlays();
    expect(last.result.current).toBe('manager');
    library.pause.mockClear();
    // already while it loads: a show takes a moment to come up
    is('loading');
    expect(library.pause).toHaveBeenCalledOnce();
    expect(engine.claimKeys).toHaveBeenCalledOnce();
    expect(last.result.current).toBe('player');
    is('playing');
    is('buffering');
    expect(library.pause).toHaveBeenCalledOnce();
  });

  it('music starts in the manager, and what the player had on stops', () => {
    joinPage(engine);
    is('playing');
    libraryPlays();
    expect(engine.pause).toHaveBeenCalledOnce();
    expect(library.keys).toHaveBeenCalledOnce();
    // the next song of the same queue has nobody to stop
    libraryPlays();
    expect(engine.pause).toHaveBeenCalledOnce();
  });

  it('opening the player leaves the music, and its media keys, alone', () => {
    libraryPlays();
    joinPage(engine);
    expect(library.pause).not.toHaveBeenCalled();
    expect(library.keys).toHaveBeenCalledOnce();
  });

  it('a song still on its way when the show began is stopped, not the show', () => {
    vi.useFakeTimers();
    joinPage(engine);
    document.body.dataset.playerOpen = '';
    is('playing');
    library.pause.mockClear();
    libraryPlays();
    expect(engine.pause).not.toHaveBeenCalled();
    expect(audio.muted).toBe(true);
    // once it's really on: stopped before that, the mini player tries again
    audio.dispatchEvent(new Event('playing'));
    vi.runAllTimers();
    expect(library.pause).toHaveBeenCalledOnce();
    expect(audio.muted).toBe(false);
  });

  it('but started from its own now playing over the player, it wins', () => {
    joinPage(engine);
    document.body.dataset.playerOpen = '';
    document.body.classList.add('np-modal-open');
    is('playing');
    libraryPlays();
    expect(engine.pause).toHaveBeenCalledOnce();
  });

  it('other sounds on the page are none of its business', () => {
    joinPage(engine);
    is('playing');
    document.getElementById('other')!.dispatchEvent(new Event('play'));
    expect(engine.pause).not.toHaveBeenCalled();
  });

  it('goes for the other tabs too', () => {
    const [tab] = Channel.all;
    expect(tab.name).toBe('soulsync-player');
    libraryPlays();
    expect(tab.said).toEqual([{ type: 'playing', tab: expect.any(String) }]);
    // its own words coming back aren't another tab
    tab.onmessage?.({ data: tab.said[0] });
    expect(library.pause).not.toHaveBeenCalled();
    tab.onmessage?.({ data: { type: 'playing', tab: 'another' } });
    expect(library.pause).toHaveBeenCalledOnce();
  });
});
