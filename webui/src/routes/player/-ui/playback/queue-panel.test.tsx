/**
 * the queue says where the songs you picked end and the ones like them begin,
 * and doesn't count those as yours.
 */

import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { PlayerState } from '../../-engine/engine';
import type { PlayItem } from '../../-engine/types';

import { QueuePanel } from './queue-panel';

vi.mock('./use-player', () => ({ getEngine: () => ({}), usePlayer: () => ({ item: null }) }));

const track = (id: string, more: Partial<PlayItem> = {}): PlayItem => ({
  type: 'track',
  id,
  title: `song ${id}`,
  ...more,
});

function show(items: PlayItem[]) {
  const queue = { items, index: 0, repeat: 'off', shuffle: false, unshuffled: null };
  render(<QueuePanel state={{ queue } as unknown as PlayerState} onClose={() => {}} />);
}

describe('QueuePanel', () => {
  it('sets the similar songs apart, once', () => {
    show([track('1'), track('2'), track('3', { similar: true }), track('4', { similar: true })]);
    expect(screen.getByText('Next up · 1')).toBeInTheDocument();
    expect(screen.getAllByText('More like this')).toHaveLength(1);
    expect(screen.getAllByRole('listitem').map((x) => x.textContent?.slice(0, 14))).toEqual([
      expect.stringContaining('song 2'),
      'More like this',
      expect.stringContaining('song 3'),
      expect.stringContaining('song 4'),
    ]);
  });

  it('says when only those are left, and when nothing is', () => {
    show([track('1'), track('3', { similar: true })]);
    expect(screen.getByText('Your queue is done')).toBeInTheDocument();
  });

  it('a queue of your own songs has no such line', () => {
    show([track('1'), track('2')]);
    expect(screen.queryByText('More like this')).toBeNull();
    expect(screen.getByText('Next up · 1')).toBeInTheDocument();
  });
});
