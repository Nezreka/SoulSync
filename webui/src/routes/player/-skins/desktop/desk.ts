/** what's open on the old desktop, kept in this browser */

import { useSyncExternalStore } from 'react';

import { type Colours, coloursOf } from './colours';
import { showOf, type Show } from './shows';

export const TABS = [
  { key: 'picture', label: 'Picture' },
  { key: 'monitor', label: 'Monitor' },
  { key: 'words', label: 'Lyrics' },
  { key: 'about', label: 'About' },
] as const;
export type Tab = (typeof TABS)[number]['key'];

export interface Desk {
  tab: Tab;
  show: Show;
  colours: Colours;
  /** left alone for a while, the monitor takes the whole screen */
  saver: boolean;
}

const KEY = 'ss-player:desktop';

/** whatever was kept, as far as it still makes sense */
export function readDesk(text: string | null): Desk {
  let kept: Partial<Record<keyof Desk, unknown>> = {};
  try {
    kept = (JSON.parse(text ?? '{}') as typeof kept | null) ?? {};
  } catch {
    // not ours
  }
  return {
    tab: TABS.find((t) => t.key === kept.tab)?.key ?? 'picture',
    show: showOf(kept.show).key,
    colours: coloursOf(kept.colours),
    saver: kept.saver !== false,
  };
}

const FIRST = readDesk(null);
let desk: Desk | null = null;
const listeners = new Set<() => void>();

function get(): Desk {
  try {
    desk ??= readDesk(localStorage.getItem(KEY));
  } catch {
    desk ??= FIRST;
  }
  return desk;
}

export function setDesk(by: Partial<Desk>) {
  desk = { ...get(), ...by };
  try {
    localStorage.setItem(KEY, JSON.stringify(desk));
  } catch {
    // private window: it lasts the visit
  }
  for (const l of listeners) l();
}

export function useDesk(): Desk {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    get,
    () => FIRST,
  );
}

/** for tests: read it again */
export function forgetDesk() {
  desk = null;
}
