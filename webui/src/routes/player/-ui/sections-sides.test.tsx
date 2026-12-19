/**
 * a side off for the whole server (#2783) leaves the player's nav, an
 * admin's too; with every side on the nav is what the permissions say.
 */
import { renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { useSections } from './sections';

const saved = window.SoulSyncFeatures;

function sidesOff(off: string[] | undefined) {
  window.SoulSyncFeatures = {
    get: () => ({ loaded: true, off: [], hiddenPages: [], payload: { sides_off: off } }),
    isOn: () => true,
  } as unknown as typeof window.SoulSyncFeatures;
}

afterEach(() => {
  window.SoulSyncFeatures = saved;
});

describe('player sections and off sides', () => {
  it('every side on: every section the permissions allow', () => {
    sidesOff([]);
    const { result } = renderHook(() => useSections());
    expect(result.current).toMatchObject({
      music: true,
      movies: true,
      tv: true,
      video: true,
      podcasts: true,
      audiobooks: true,
      games: true,
    });
    // an older server that never sends the list: the same
    sidesOff(undefined);
    expect(renderHook(() => useSections()).result.current.games).toBe(true);
  });

  it('video and games off: their sections go, music and books stay', () => {
    sidesOff(['video', 'games']);
    const { result } = renderHook(() => useSections());
    expect(result.current).toMatchObject({
      music: true,
      movies: false,
      tv: false,
      video: false,
      podcasts: true,
      audiobooks: true,
      games: false,
    });
  });

  it('audiobooks and podcasts off', () => {
    sidesOff(['audiobooks', 'podcasts']);
    const { result } = renderHook(() => useSections());
    expect(result.current).toMatchObject({
      movies: true,
      podcasts: false,
      audiobooks: false,
      games: true,
    });
  });
});
