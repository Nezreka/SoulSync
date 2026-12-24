import { useEffect, useState } from 'react';

const ARMED_MS = 4000;

/** a button that asks before it acts, where a dialog can't show (a game in
 *  fullscreen): the first press arms it, a second one in time does it */
export function useTwice(run: () => void): { armed: boolean; press: () => void } {
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const timer = window.setTimeout(() => setArmed(false), ARMED_MS);
    return () => window.clearTimeout(timer);
  }, [armed]);
  return {
    armed,
    press: () => {
      if (armed) run();
      setArmed(!armed);
    },
  };
}
