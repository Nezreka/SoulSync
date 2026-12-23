/** the repeat button says which repeat it is, and how endless goes for this song */

import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { PlayerState } from '../../-engine/engine';
import type { RepeatMode } from '../../-engine/types';

const cycleRepeat = vi.hoisted(() => vi.fn());
vi.mock('./use-player', () => ({ getEngine: () => ({ cycleRepeat }) }));

import { RepeatButton } from './repeat-button';

const show = (repeat: RepeatMode, endless: PlayerState['endless'] = null, room = false) => {
  const state = { queue: { repeat }, endless, room } as unknown as PlayerState;
  const { unmount } = render(<RepeatButton state={state} className="x" />);
  const button = screen.getByRole('button');
  const said = [button.getAttribute('aria-label'), button.getAttribute('aria-pressed')];
  return { button, said, unmount };
};

describe('the repeat button', () => {
  it('names each repeat', () => {
    const all: [RepeatMode, PlayerState['endless'], string, string][] = [
      ['off', null, 'Repeat off', 'false'],
      ['all', null, 'Repeat all', 'true'],
      ['one', null, 'Repeat one', 'true'],
      ['endless', 'on', 'Endless song', 'true'],
      ['endless', 'finding', 'Endless song, getting it ready', 'true'],
      ['endless', 'cannot', 'Endless song, but this one just repeats', 'true'],
    ];
    for (const [repeat, endless, label, pressed] of all) {
      const { said, unmount } = show(repeat, endless);
      expect(said).toEqual([label, pressed]);
      unmount();
    }
  });

  it('goes to the next one, but not in a listening party', () => {
    const { button, unmount } = show('one');
    fireEvent.click(button);
    expect(cycleRepeat).toHaveBeenCalledTimes(1);
    unmount();
    expect(show('off', null, true).button).toBeDisabled();
  });
});
