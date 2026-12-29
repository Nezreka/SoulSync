/** dragging a playlist card to its place, and the mark of a pinned one */

import { useState, type DragEvent } from 'react';

import { useTranslation } from '@/i18n';

import { CARRIES } from './folders';
import { droppedBeside, leads, tradesWith, type Placed } from './own-order';
import s from './shelf-drag.module.css';

export interface ShelfDragProps {
  className?: string;
  draggable?: true;
  'data-held'?: true;
  'data-drop'?: 'before' | 'after';
  onDragStart?: (e: DragEvent<HTMLElement>) => void;
  onDragOver?: (e: DragEvent<HTMLElement>) => void;
  onDragLeave?: (e: DragEvent<HTMLElement>) => void;
  onDrop?: (e: DragEvent<HTMLElement>) => void;
  onDragEnd?: () => void;
}

/**
 * what each card of the list spreads. `shown` is the whole list in the order
 * it stands in; null while it's searched, filtered or sorted some other way,
 * where a place would be a guess.
 */
export function useShelfDrag(
  shown: readonly Placed[] | null,
  onOrder: (ids: number[]) => void,
): (row: Placed) => ShelfDragProps {
  const [held, setHeld] = useState<number | null>(null);
  const [over, setOver] = useState<{ id: number; after: boolean } | null>(null);
  const done = () => {
    setHeld(null);
    setOver(null);
  };

  return (row) => {
    if (!shown || leads(row)) return {};
    const heldRow = held === null ? undefined : shown.find((r) => r.id === held);
    return {
      className: s.slot,
      draggable: true,
      'data-held': held === row.id ? true : undefined,
      'data-drop': over?.id === row.id ? (over.after ? 'after' : 'before') : undefined,
      onDragStart: (e) => {
        e.dataTransfer.effectAllowed = 'move';
        // firefox won't start a drag without data
        e.dataTransfer.setData('text/plain', row.name ?? String(row.id));
        e.dataTransfer.setData(CARRIES, String(row.id));
        setHeld(row.id);
      },
      onDragOver: (e) => {
        if (!heldRow || !tradesWith(heldRow, row)) return;
        e.preventDefault();
        const box = e.currentTarget.getBoundingClientRect();
        const after = e.clientX > box.left + box.width / 2;
        setOver((was) => (was?.id === row.id && was.after === after ? was : { id: row.id, after }));
      },
      onDragLeave: (e) => {
        // its own children count as still over it
        if (e.currentTarget.contains(e.relatedTarget as Node | null)) return;
        setOver((was) => (was?.id === row.id ? null : was));
      },
      onDrop: (e) => {
        if (!heldRow) return;
        e.preventDefault();
        const box = e.currentTarget.getBoundingClientRect();
        const ids = droppedBeside(shown, heldRow.id, row.id, e.clientX > box.left + box.width / 2);
        done();
        if (ids) onOrder(ids);
      },
      onDragEnd: done,
    };
  };
}

/** in a list with no order of its own a card is still dragged, into a folder */
export const carried = (row: Placed): ShelfDragProps =>
  leads(row)
    ? {}
    : {
        draggable: true,
        onDragStart: (e) => {
          e.dataTransfer.effectAllowed = 'move';
          e.dataTransfer.setData('text/plain', row.name ?? String(row.id));
          e.dataTransfer.setData(CARRIES, String(row.id));
        },
      };

const PIN =
  'M15.6 2.6l5.8 5.8-1.5 1.5-1-.2-3.6 3.6.4 3.9-1.6 1.6-4.3-4.3-5.2 5.2-1.2.9-.9-.9.9-1.2 5.2-5.2-4.3-4.3L5.9 7.4l3.9.4 3.6-3.6-.2-1z';

/** before a pinned playlist's name */
export function PinMark() {
  const { t } = useTranslation();
  const label = t('common.playlists.pinned', { defaultValue: 'Pinned' });
  return (
    <svg className={s.pin} viewBox="0 0 24 24" fill="currentColor" role="img" aria-label={label}>
      <title>{label}</title>
      <path d={PIN} />
    </svg>
  );
}

/** on a button that pins: filled while it is */
export function PinIcon({ on }: { on: boolean }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill={on ? 'currentColor' : 'none'}
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={PIN} />
    </svg>
  );
}
