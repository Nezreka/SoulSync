// #2511: a mirrored playlist keeps the sort it was last shown in (per
// playlist, in this browser) and its status filter for the tab, so working
// through it doesn't snap the order back on every reopen or refresh.
import { beforeEach, describe, expect, it } from 'vitest';

import {
  loadStatusFilter,
  loadTrackSort,
  saveStatusFilter,
  saveTrackSort,
} from './mirrored-detail-modal';

describe('mirrored playlist sort memory', () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  it('opens in the default until a sort is picked', () => {
    expect(loadTrackSort(7, 'custom')).toEqual({ sort: 'custom', seed: null });
    expect(loadTrackSort(7, 'added')).toEqual({ sort: 'added', seed: null });
  });

  it('remembers the last sort per playlist', () => {
    saveTrackSort(7, 'artist', 123);
    saveTrackSort(8, 'title', 123);
    expect(loadTrackSort(7, 'custom')).toEqual({ sort: 'artist', seed: null });
    expect(loadTrackSort(8, 'custom')).toEqual({ sort: 'title', seed: null });
    expect(loadTrackSort(9, 'custom')).toEqual({ sort: 'custom', seed: null });
  });

  it('a shuffle keeps its seed so the rows hold still', () => {
    saveTrackSort(7, 'shuffle', 4242);
    expect(loadTrackSort(7, 'custom')).toEqual({ sort: 'shuffle', seed: 4242 });
  });

  it('a broken or unknown entry is the default', () => {
    window.localStorage.setItem('soulsync.mirrored.sort.7', '{nope');
    expect(loadTrackSort(7, 'custom').sort).toBe('custom');
    window.localStorage.setItem('soulsync.mirrored.sort.7', JSON.stringify({ sort: 'bogus' }));
    expect(loadTrackSort(7, 'added').sort).toBe('added');
  });

  it('the default sort writes nothing', () => {
    saveTrackSort(7, 'artist', 1);
    saveTrackSort(7, 'custom', 1);
    expect(window.localStorage.getItem('soulsync.mirrored.sort.7')).toBeNull();
    saveTrackSort(8, 'added', 1, 'added'); // liked songs: newest first is its default
    expect(window.localStorage.getItem('soulsync.mirrored.sort.8')).toBeNull();
  });

  it('keeps the status filter for the tab, and clears it', () => {
    expect(loadStatusFilter(7)).toBeNull();
    saveStatusFilter(7, 'missing');
    expect(loadStatusFilter(7)).toBe('missing');
    expect(loadStatusFilter(8)).toBeNull();
    saveStatusFilter(7, null);
    expect(loadStatusFilter(7)).toBeNull();
  });
});
