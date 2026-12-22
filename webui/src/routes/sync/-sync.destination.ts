/**
 * Where an import goes (#2921): a mirror that follows its source, or straight
 * into My Playlists as your own. Remembered in this browser, and shared by
 * every source tab: the cards, Import all, a pasted link and a file.
 */
import { useSyncExternalStore } from 'react';

export type ImportDestination = 'mirrored' | 'mine';

const KEY = 'soulsync.sync.importTo';
const CHANGED = 'soulsync:import-destination';

export function importDestination(): ImportDestination {
  try {
    return localStorage.getItem(KEY) === 'mine' ? 'mine' : 'mirrored';
  } catch {
    return 'mirrored';
  }
}

export function setImportDestination(to: ImportDestination): void {
  try {
    localStorage.setItem(KEY, to);
  } catch {
    // a browser that keeps nothing: the choice can't be remembered
  }
  window.dispatchEvent(new Event(CHANGED));
}

function subscribe(changed: () => void): () => void {
  window.addEventListener(CHANGED, changed);
  window.addEventListener('storage', changed);
  return () => {
    window.removeEventListener(CHANGED, changed);
    window.removeEventListener('storage', changed);
  };
}

export function useImportDestination(): ImportDestination {
  return useSyncExternalStore(subscribe, importDestination);
}
