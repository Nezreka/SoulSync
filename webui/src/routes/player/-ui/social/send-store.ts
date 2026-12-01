/**
 * what the Send sheet is open on: set from anywhere (the More menu, the
 * player's Send), drawn once by SendSheetHost in the shell.
 */

import { useSyncExternalStore } from 'react';

import type { ShareItem } from '../../-player.types';

export interface SendAsk {
  item: ShareItem;
  /** the moment, in seconds: offered as "From 1:02:05" */
  at?: number | null;
}

let pending: SendAsk | null = null;
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());

export function openSendSheet(ask: SendAsk) {
  if (!ask.item.item_id) return;
  pending = ask;
  emit();
}

export function closeSendSheet() {
  pending = null;
  emit();
}

export function useSendAsk(): SendAsk | null {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => pending,
    () => null,
  );
}
