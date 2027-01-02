/** the page's one DJ (-engine/dj.ts). it isn't there until somebody opens its menu */

import { useSyncExternalStore } from 'react';

import { DJ_OFF, MusicDj, type DjState } from '../../-engine/dj';
import { djServer } from '../../-lib/dj';
import { getEngine } from './use-player';

let dj: MusicDj | null = null;
const listeners = new Set<() => void>();

export function getDj(): MusicDj {
  if (!dj) {
    dj = new MusicDj(getEngine(), djServer);
    dj.subscribe(() => {
      for (const fn of listeners) fn();
    });
  }
  return dj;
}

const read = () => dj?.getState() ?? DJ_OFF;
const subscribe = (fn: () => void) => {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
};

export const useDj = (): DjState => useSyncExternalStore(subscribe, read, read);
