/**
 * The Activity feed (#2769). While the drawer is open it reads the running
 * jobs every few seconds, and everything at once when the server nudges
 * ('jobs:changed' on the socket, relayed by core.js as ss:jobs-changed). The
 * history is read when Recent is open, and again after a nudge. A failed read
 * keeps what is on screen.
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import type { ActivityPayload } from './api';

import { getActivity } from './api';

export const LIVE_MS = 3000;
export const CHANGED_EVENT = 'ss:jobs-changed';

export interface ActivityState {
  data: ActivityPayload | null;
  receivedAt: number;
  error: string | null;
}

/** the shell's bell hears every count the drawer reads */
function tellShell(payload: ActivityPayload) {
  try {
    window.SoulSyncJobsBell?.saw(payload);
  } catch {
    // the bell is a nicety
  }
}

export function useActivity(open: boolean, withHistory: boolean, system = false) {
  const [state, setState] = useState<ActivityState>({ data: null, receivedAt: 0, error: null });
  const history = useRef(withHistory);
  history.current = withHistory;
  const withSystem = useRef(system);
  withSystem.current = system;
  const asking = useRef(0);
  // the newest read whose running jobs, and whose history, are on screen: an
  // older answer never replaces a newer one, but a running-only read never
  // throws away the history a slower full read brings
  const shownActive = useRef(0);
  const shownHistory = useRef(0);

  /** full: the history too (Recent open, a nudge, the Refresh button) */
  const refresh = useCallback(async (full?: boolean) => {
    const ask = ++asking.current;
    const wantHistory = full ?? history.current;
    try {
      const result = await getActivity(wantHistory, withSystem.current);
      if (result.ok) {
        const freshActive = ask > shownActive.current;
        const freshHistory = Boolean(result.data.history) && ask > shownHistory.current;
        if (!freshActive && !freshHistory) return;
        if (freshActive) shownActive.current = ask;
        if (freshHistory) shownHistory.current = ask;
        if (freshActive) tellShell(result.data);
        setState((prev) => {
          const base = freshActive || !prev.data ? result.data : prev.data;
          return {
            data: { ...base, history: freshHistory ? result.data.history : prev.data?.history },
            receivedAt: freshActive ? Date.now() : prev.receivedAt,
            error: null,
          };
        });
      } else if (ask === asking.current) {
        setState((prev) => ({ ...prev, error: result.error }));
      }
    } catch {
      // aborted
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    void refresh();
    // the running jobs only: the history is read when it is asked for
    const timer = setInterval(() => {
      if (document.visibilityState !== 'hidden') void refresh(false);
    }, LIVE_MS);
    const changed = () => void refresh();
    window.addEventListener(CHANGED_EVENT, changed);
    return () => {
      clearInterval(timer);
      window.removeEventListener(CHANGED_EVENT, changed);
    };
  }, [open, refresh]);

  // Recent reads its history when it opens, and again when Show system flips
  useEffect(() => {
    if (open && withHistory) void refresh();
  }, [open, withHistory, system, refresh]);

  return { ...state, refresh };
}

/** a clock for the elapsed times, ticking while the drawer is open */
export function useClock(open: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!open) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [open]);
  return now;
}
