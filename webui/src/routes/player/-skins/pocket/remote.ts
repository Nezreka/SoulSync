/** the pocket player from a keyboard. in a list the arrows turn the wheel and
 *  go in and out, on the song up and down are its volume. what's null stays
 *  the usual player's key: left and right on the song are its ten seconds */

import type { WheelKey } from './wheel';

export type Place = 'song' | 'seek' | 'list' | 'game';

export interface Does {
  key?: WheelKey;
  /** steps it turns */
  steps?: number;
  /** a glassful on */
  glass?: 1 | -1;
  /** to one end of the list */
  end?: 'first' | 'last';
}

const PICK: Does = { key: 'pick' };
const ON: Does = { steps: 1 };
const BACK: Does = { steps: -1 };

const KEYS: Record<Place, Readonly<Record<string, Does>>> = {
  song: { ArrowUp: ON, ArrowDown: BACK, Enter: PICK },
  seek: { ArrowRight: ON, ArrowLeft: BACK, ArrowUp: ON, ArrowDown: BACK, Enter: PICK },
  game: { ArrowRight: ON, ArrowLeft: BACK, Enter: PICK },
  list: {
    ArrowDown: ON,
    ArrowUp: BACK,
    ArrowRight: PICK,
    Enter: PICK,
    // skipping a song by accident while looking for one would be bad: this one goes out
    ArrowLeft: { key: 'menu' },
    PageDown: { glass: 1 },
    PageUp: { glass: -1 },
    Home: { end: 'first' },
    End: { end: 'last' },
  },
};

export const does = (key: string, place: Place): Does | null => KEYS[place][key] ?? null;
