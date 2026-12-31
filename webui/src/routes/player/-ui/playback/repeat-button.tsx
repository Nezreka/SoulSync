/** repeat: off, everything, this song, or this song without an end */

import type { PlayerState } from '../../-engine/engine';

import { EndlessIcon, RepeatIcon, RepeatOneIcon } from './icons';
import { getEngine } from './use-player';

export function repeatLabel({ queue, endless }: PlayerState) {
  if (queue.repeat !== 'endless') return `Repeat ${queue.repeat}`;
  if (endless === 'finding') return 'Endless song, getting it ready';
  return endless === 'cannot' ? 'Endless song, but this one just repeats' : 'Endless song';
}

export function RepeatButton({ state, className }: { state: PlayerState; className: string }) {
  const { repeat } = state.queue;
  return (
    <button
      type="button"
      className={className}
      aria-label={repeatLabel(state)}
      title={repeatLabel(state)}
      aria-pressed={repeat !== 'off'}
      disabled={state.room}
      onClick={() => getEngine().cycleRepeat()}
      data-nav
    >
      {repeat === 'endless' ? (
        <EndlessIcon />
      ) : repeat === 'one' ? (
        <RepeatOneIcon />
      ) : (
        <RepeatIcon />
      )}
    </button>
  );
}
