/**
 * How approved requests download, per kind (#2199), as Settings shows it:
 * GET /api/requests/acquisition, the same setting the Requests page's
 * Approval settings dialog edits. Loaded once a page and again each time the
 * page's settings load (the store's `loads`), like the video side's config
 * (video-downloads.ts). A load that fails leaves nothing to show, and the
 * approval cards stay away.
 */

import { useSyncExternalStore } from 'react';

import type { AcquisitionModes } from '@/routes/requests/-requests.types';

import { fetchAcquisitionModes } from '@/routes/requests/-requests.api';

export type LoadState = 'idle' | 'loading' | 'loaded' | 'failed';

interface State {
  modes: AcquisitionModes | null;
  /** an admin: only they change it, and only they see the cards */
  mayChange: boolean;
  /** an anime side: the Video card shows anime's row */
  animeSide: boolean;
  status: LoadState;
}

type ContextWindow = Window & {
  getCurrentProfileContext?: () => { profileId: number; isAdmin: boolean } | null;
};

/** who is asking: the server decides by the session, the header only names it */
export function viewerId(): number {
  return Number((window as ContextWindow).getCurrentProfileContext?.()?.profileId) || 1;
}

function createApprovalModes() {
  let state: State = { modes: null, mayChange: false, animeSide: false, status: 'idle' };
  // the settings load this answer is for: a fresh load of the page asks again
  let loadedFor: number | null = null;
  let loading: Promise<void> | null = null;
  const listeners = new Set<() => void>();
  const set = (next: Partial<State>) => {
    state = { ...state, ...next };
    for (const listener of listeners) listener();
  };

  function load(generation = 0): Promise<void> {
    if (loading) return loading;
    if (loadedFor === generation && state.status === 'loaded') return Promise.resolve();
    loadedFor = generation;
    if (state.status !== 'loaded') set({ status: 'loading' });
    loading = (async () => {
      try {
        const answer = await fetchAcquisitionModes(viewerId());
        set({
          modes: answer.modes,
          mayChange: answer.mayChange,
          animeSide: answer.animeSide,
          status: 'loaded',
        });
      } catch {
        set({ modes: null, mayChange: false, animeSide: false, status: 'failed' });
      } finally {
        loading = null;
      }
    })();
    return loading;
  }

  return {
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    get: () => state,
    load,
    /** what the server holds now (a save's answer), or what a click shows first */
    setModes: (modes: AcquisitionModes) => {
      if (state.status === 'loaded') set({ modes });
    },
    /** for tests, and a fresh page */
    reset: () => {
      state = { modes: null, mayChange: false, animeSide: false, status: 'idle' };
      loadedFor = null;
      loading = null;
    },
  };
}

export const approvalModes = createApprovalModes();
export type ApprovalModes = typeof approvalModes;

export function useApprovalModes(model: ApprovalModes = approvalModes) {
  return useSyncExternalStore(model.subscribe, model.get);
}
