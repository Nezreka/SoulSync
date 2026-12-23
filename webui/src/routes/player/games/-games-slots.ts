import { stampText } from '@/lib/server-time';

import type { GamesSaveStateRecord } from '../../games/-games.types';

/** the quick-save slots the player has buttons for */
export const QUICK_SLOTS = [0, 1, 2, 3] as const;

/** states kept outside of them (what a restored save set aside): loadable too */
export function keptStates(states: readonly GamesSaveStateRecord[]): GamesSaveStateRecord[] {
  return states.filter((st) => st.kind === 'manual' && st.slot >= QUICK_SLOTS.length);
}

/** a quick-save slot's newest manual state: what Load #n loads */
export function newestSlotState(
  states: readonly GamesSaveStateRecord[],
  slot: number,
): GamesSaveStateRecord | undefined {
  return states
    .filter((st) => st.kind === 'manual' && st.slot === slot)
    .sort((a, b) => (a.created_at < b.created_at ? 1 : -1))[0];
}

/** what Load #n would do, in words (its title, and why it's off) */
export function slotLoadReason(state: GamesSaveStateRecord | undefined): string {
  if (!state) return 'Nothing saved in this slot yet';
  if (!state.compatible)
    return 'Saved with another version of the emulator: it would not load cleanly';
  return `Saved ${stampText(state.created_at)}`;
}
