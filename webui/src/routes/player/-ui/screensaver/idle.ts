/**
 * the idle watcher: call onIdle after `afterMs` with no input, while
 * active. the music view's rest hook generalized: any pointer, key,
 * wheel or touch resets the clock, and it never fires while inactive.
 */

import { useEffect, useRef } from 'react';

export const IDLE_EVENTS = [
  'pointermove',
  'pointerdown',
  'keydown',
  'wheel',
  'touchstart',
] as const;

export function useIdleTimer(active: boolean, afterMs: number | null, onIdle: () => void): void {
  const fire = useRef(onIdle);
  fire.current = onIdle;
  useEffect(() => {
    if (!active || !afterMs || afterMs <= 0) return;
    let timer = window.setTimeout(() => fire.current(), afterMs);
    const reset = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => fire.current(), afterMs);
    };
    for (const e of IDLE_EVENTS) window.addEventListener(e, reset, { passive: true });
    return () => {
      window.clearTimeout(timer);
      for (const e of IDLE_EVENTS) window.removeEventListener(e, reset);
    };
  }, [active, afterMs]);
}
