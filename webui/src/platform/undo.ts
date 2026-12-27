/**
 * Take something off a list at once, with Undo on the toast, instead of
 * stopping to ask first.
 *
 * The row leaves the screen on the click. The request goes out when the toast
 * does: by its clock, by a click on it, or when the page is left. So Undo is
 * exact (the server never heard about it), even for removals that couldn't be
 * put back afterwards: dropping a watched artist also stops monitoring them
 * in the library and pulls their tracks from the wishlist.
 *
 * For one thing the user can see leave. Removing a whole selection, or
 * deleting files, still asks.
 */

import { useSyncExternalStore } from 'react';

import { t as i18nT } from '@/i18n';

/** how long Undo stands, longer than a plain toast: it has to be read first */
export const UNDO_MS = 8000;

const NONE: ReadonlySet<string> = new Set();
let hidden: Record<string, ReadonlySet<string>> = {};
const listeners = new Set<() => void>();
const waiting = new Set<() => void>();
const sending = new Set<Promise<void>>();

/** a switch of profile waits this long for the removals before it, ms */
const SEND_WAIT_MS = 4000;

function setHidden(scope: string, ids: readonly string[], hide: boolean): void {
  const next = new Set(hidden[scope] ?? NONE);
  for (const id of ids) {
    if (hide) next.add(id);
    else next.delete(id);
  }
  hidden = { ...hidden, [scope]: next };
  listeners.forEach((listener) => listener());
}

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => void listeners.delete(listener);
};

/** the ids a list leaves out: removed, with the Undo still standing */
export function useRemoved(scope: string): ReadonlySet<string> {
  return useSyncExternalStore(subscribe, () => hidden[scope] ?? NONE);
}

export interface UndoableRemoval {
  /** which list, the name useRemoved() reads */
  scope: string;
  ids: readonly string[];
  /** what the toast says: "Removed Aphex Twin from your watchlist" */
  message: string;
  /** the request, and then the list read again. the row comes back if it
   *  throws. send it with keepalive: it may go out as the page closes */
  commit: () => Promise<unknown>;
}

export function removeWithUndo({ scope, ids, message, commit }: UndoableRemoval): void {
  let settled = false;
  setHidden(scope, ids, true);

  const finish = () => {
    if (settled) return;
    settled = true;
    waiting.delete(finish);
    const sent = (async () => {
      try {
        await commit();
      } catch (error) {
        window.showToast?.(
          i18nT('common.undo.couldNotRemove', {
            defaultValue: 'Could not remove: {{error}}',
            error: error instanceof Error ? error.message : String(error),
          }),
          'error',
        );
      } finally {
        setHidden(scope, ids, false);
      }
    })();
    sending.add(sent);
    void sent.finally(() => sending.delete(sent));
  };
  const undo = () => {
    if (settled) return;
    settled = true;
    waiting.delete(finish);
    setHidden(scope, ids, false);
  };

  waiting.add(finish);
  const shown = window.showToast?.(message, 'success', null, {
    // an Undo in the notification list would outlive what it can undo
    history: false,
    duration: UNDO_MS,
    action: { label: i18nT('common.action.undo', { defaultValue: 'Undo' }), run: undo },
    onClose: finish,
  }) as unknown;
  // showToast says true once it is on screen. without one there is nothing to
  // undo from and nothing to close
  if (shown !== true) finish();
}

/** the page is going: what was removed is removed. resolves once the requests
 *  are answered, or after a few seconds: nobody waits on a slow server.
 *
 *  switching profile and signing out wait for it first (static/init.js, the
 *  player's profile menu). the request is answered for whoever is signed in
 *  when it arrives, so a late one would come off the next person's list */
export async function finishRemovals(): Promise<void> {
  for (const finish of [...waiting]) finish();
  if (sending.size === 0) return;
  await Promise.race([
    Promise.all([...sending]),
    new Promise((resolve) => setTimeout(resolve, SEND_WAIT_MS)),
  ]);
}

if (typeof window !== 'undefined') {
  window.addEventListener('pagehide', () => void finishRemovals());
  window.finishRemovals = finishRemovals;
}
