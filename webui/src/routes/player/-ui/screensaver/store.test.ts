import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const state = { kind: null as string | null, status: 'idle' };
let videoOpen = false;

vi.mock('../playback/use-player', () => ({
  getEngine: () => ({ getState: () => state }),
  isVideoOpen: () => videoOpen,
}));

import {
  closeScreensaver,
  DEFAULT_IDLE_MINUTES,
  openScreensaver,
  readPrefs,
  useScreensaverOpen,
  writePrefs,
} from './store';

beforeEach(() => {
  localStorage.clear();
  state.kind = null;
  state.status = 'idle';
  videoOpen = false;
  act(() => closeScreensaver());
});

describe('the prefs', () => {
  it('defaults to five quiet minutes, sound off, no scene picked', () => {
    expect(readPrefs()).toEqual({ sceneId: null, idleMinutes: DEFAULT_IDLE_MINUTES, audio: false });
  });

  it('round-trips what the strip writes', () => {
    writePrefs({ sceneId: 'sea', idleMinutes: 10, audio: true });
    expect(readPrefs()).toEqual({ sceneId: 'sea', idleMinutes: 10, audio: true });
    writePrefs({ sceneId: null });
    expect(readPrefs().sceneId).toBeNull();
  });

  it('ignores an idle value that is not one of the choices', () => {
    localStorage.setItem('ss-player:screensaver-idle', '7');
    expect(readPrefs().idleMinutes).toBe(DEFAULT_IDLE_MINUTES);
  });
});

describe('open and close', () => {
  it('opens, reports, and closes', () => {
    const { result } = renderHook(() => useScreensaverOpen());
    expect(result.current).toBe(false);
    act(() => {
      expect(openScreensaver()).toBe(true);
    });
    expect(result.current).toBe(true);
    act(() => closeScreensaver());
    expect(result.current).toBe(false);
  });

  it('never opens over a playing video or the open video view', () => {
    state.kind = 'video';
    state.status = 'playing';
    expect(openScreensaver()).toBe(false);
    state.status = 'paused';
    expect(openScreensaver()).toBe(true);
    act(() => closeScreensaver());
    videoOpen = true;
    expect(openScreensaver()).toBe(false);
  });

  it('opens over music that is playing', () => {
    state.kind = 'audio';
    state.status = 'playing';
    expect(openScreensaver()).toBe(true);
  });
});
