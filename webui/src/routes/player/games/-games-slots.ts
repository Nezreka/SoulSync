import type { GamesSaveStateRecord } from '../../games/-games.types';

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
  return `Saved ${new Date(state.created_at).toLocaleString()}`;
}
