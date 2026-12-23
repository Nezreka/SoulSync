/**
 * one line at the bottom of the player saying what just went wrong (or
 * right). the player had no shared way to say it, so a failed save, remove
 * or permission change just did nothing.
 */

import { useSyncExternalStore } from 'react';

import s from './notice.module.css';

export type NoticeKind = 'error' | 'info';
export interface NoticeAction {
  label: string;
  run: () => void;
}
interface Notice {
  id: number;
  text: string;
  kind: NoticeKind;
  action?: NoticeAction | null;
}

const SHOW_MS = 4200;
// long enough to read it, change your mind and get there with a remote
const ACTION_MS = 9000;
let notices: Notice[] = [];
let nextId = 1;
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());

const drop = (id: number) => {
  notices = notices.filter((n) => n.id !== id);
  emit();
};

/** say it; the same words twice in a row show once. ``action`` puts a button
 *  beside them (Undo) */
export function notify(text: string, kind: NoticeKind = 'info', action?: NoticeAction | null) {
  const same = notices.find((n) => n.text === text);
  // the same words about a newer edit: its undo, not the last one's
  if (same && (action || same.action)) notices = notices.filter((n) => n !== same);
  else if (same) return;
  const id = nextId++;
  notices = [...notices.slice(-2), { id, text, kind, action }];
  emit();
  window.setTimeout(() => drop(id), action ? ACTION_MS : SHOW_MS);
}

/** a mutation's onError: the server's words when it sent some */
export function notifyError(fallback: string) {
  return (error: unknown) =>
    notify(error instanceof Error && error.message ? error.message : fallback, 'error');
}

export function NoticeHost() {
  const list = useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => notices,
    () => notices,
  );
  if (!list.length) return null;
  return (
    <div className={s.stack} role="status" aria-live="polite">
      {list.map((n) => (
        <div key={n.id} className={s.notice} data-kind={n.kind}>
          <span className={s.dot} aria-hidden="true" />
          {n.text}
          {n.action ? (
            <button
              type="button"
              className={s.action}
              onClick={() => {
                drop(n.id);
                n.action?.run();
              }}
              data-nav
            >
              {n.action.label}
            </button>
          ) : null}
        </div>
      ))}
    </div>
  );
}
