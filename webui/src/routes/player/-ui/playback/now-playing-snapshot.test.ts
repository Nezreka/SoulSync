import { expect, it } from 'vitest';

import type { PlayerState } from '../../-engine/engine';

import { nowPlayingSnapshot } from './use-player';

it('only refreshes a list on song and status changes', () => {
  let state: Pick<PlayerState, 'item' | 'status' | 'position'> = {
    item: null,
    status: 'playing',
    position: 0,
  };
  const read = nowPlayingSnapshot(() => state);
  const first = read();
  for (let position = 1; position <= 1000; position += 1) {
    state = { ...state, position };
    expect(read()).toBe(first);
  }
  state = { ...state, status: 'paused' };
  const paused = read();
  expect(paused).not.toBe(first);
  expect(paused.status).toBe('paused');
  state = { ...state, item: { type: 'track', id: '2', title: 'Track' } };
  expect(read()).not.toBe(paused);
});
