import { describe, expect, it } from 'vitest';

import type { PlayerState } from './engine';

import { deviceName, songQueue } from './queue-sync';

const track = (id: string) => ({ type: 'track' as const, id, title: id });

const state = (items: { type: string; id: string; title: string }[], cur = 0, position = 12.3) =>
  ({
    queue: { items, index: cur, repeat: 'off', shuffle: false, unshuffled: null },
    item: items[cur],
    position,
    status: 'playing',
  }) as unknown as PlayerState;

describe('the queue other devices continue from', () => {
  it('is the songs in order, the one playing and where', () => {
    expect(songQueue(state([track('5'), track('9')], 1))).toEqual({
      track_ids: [5, 9],
      current_id: 9,
      position_ms: 12300,
    });
  });

  it('leaves out songs that are not in the library, and waits while one plays', () => {
    const gone = { ...track('missing:a|b'), missing: true };
    expect(songQueue(state([track('5'), gone, track('9')], 0))?.track_ids).toEqual([5, 9]);
    expect(songQueue(state([track('5'), gone, track('9')], 1))).toBeNull();
  });

  it('is nothing when the queue holds anything but songs', () => {
    expect(songQueue(state([track('5'), { type: 'episode', id: '3', title: 'e' }]))).toBeNull();
    expect(songQueue(state([]))).toBeNull();
  });

  it('names the browser plainly', () => {
    expect(
      deviceName(
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36',
      ),
    ).toBe('Web player · Chrome on Windows');
    expect(
      deviceName('Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) Gecko/20100101 Firefox/120.0'),
    ).toBe('Web player · Firefox on Mac');
  });
});
