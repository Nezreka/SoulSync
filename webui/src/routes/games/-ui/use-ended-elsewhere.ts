/**
 * A game ended somewhere else: an admin's Stop in Server Activity runs the
 * same End as the player's own button (Instant Resume saved, the memory card
 * written), so the player leaves the same way, once, with the same notice.
 */

import { useEffect, useRef } from 'react';

export function useEndedElsewhere(
  state: string | null | undefined,
  /** this screen's own End is running or done: it leaves on its own */
  endingHere: boolean,
  onEnded: () => void,
): void {
  const done = useRef(false);
  const latest = useRef(onEnded);
  latest.current = onEnded;
  useEffect(() => {
    if (state !== 'ended' || endingHere || done.current) return;
    done.current = true;
    window.showToast?.('Session ended.', 'info');
    latest.current();
  }, [state, endingHere]);
}
