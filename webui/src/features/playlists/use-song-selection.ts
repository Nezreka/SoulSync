/** ticking songs in a list, and showing a long list a stretch at a time. */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

/** a name for each row that holds through an edit: which song it is, and which
 *  of its copies. a row's id is a new one after most edits, and its position
 *  moves with the ones above it. */
export function songIds<T extends { position?: number }>(
  songs: readonly T[],
  keyOf: (song: T) => string | null | undefined,
): Map<T, string> {
  const seen = new Map<string, number>();
  return new Map(
    songs.map((song) => {
      const key = keyOf(song) || `p${song.position ?? ''}`;
      const n = seen.get(key) ?? 0;
      seen.set(key, n + 1);
      return [song, n ? `${key}#${n}` : key];
    }),
  );
}

export interface SongSelection {
  picked: ReadonlySet<string>;
  /** something is ticked, or Select was pressed */
  picking: boolean;
  allPicked: boolean;
  start: () => void;
  /** ``range``: everything from the last one ticked to this one (shift) */
  toggle: (id: string, range?: boolean) => void;
  toggleAll: () => void;
  clear: () => void;
}

/**
 * ``shown`` is what the list shows, in its order: a range and select all are
 * about those. ``all`` is every row there is, so songs stay ticked while a
 * search hides them, and one that has gone from the playlist is let go of.
 * both have to hold still between renders (memo them).
 */
export function useSongSelection(
  shown: readonly string[],
  all: readonly string[] = shown,
): SongSelection {
  const [ticked, setTicked] = useState<ReadonlySet<string>>(() => new Set());
  const [open, setOpen] = useState(false);
  // an id, not an index: the list can change between two clicks
  const anchor = useRef<string | null>(null);
  const list = useRef(shown);
  list.current = shown;

  const picked = useMemo(() => {
    const here = new Set(all);
    const left = [...ticked].filter((id) => here.has(id));
    return left.length === ticked.size ? ticked : new Set(left);
  }, [ticked, all]);
  const allPicked = shown.length > 0 && shown.every((id) => picked.has(id));

  const start = useCallback(() => setOpen(true), []);
  const clear = useCallback(() => {
    setTicked(new Set());
    setOpen(false);
    anchor.current = null;
  }, []);
  const toggle = useCallback((id: string, range = false) => {
    const rows = list.current;
    const from = anchor.current === null ? -1 : rows.indexOf(anchor.current);
    const to = rows.indexOf(id);
    anchor.current = id;
    setTicked((prev) => {
      const next = new Set(prev);
      if (range && from >= 0 && to >= 0) {
        for (let i = Math.min(from, to); i <= Math.max(from, to); i += 1) next.add(rows[i]);
      } else if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);
  const toggleAll = useCallback(() => {
    const rows = list.current;
    setTicked((prev) => {
      const next = new Set(prev);
      const every = rows.every((id) => next.has(id));
      for (const id of rows) {
        if (every) next.delete(id);
        else next.add(id);
      }
      return next;
    });
  }, []);

  return {
    picked,
    picking: open || picked.size > 0,
    allPicked,
    start,
    toggle,
    toggleAll,
    clear,
  };
}

/** what scrolls around ``el``: a panel of its own, or (null) the page */
function scroller(el: HTMLElement): HTMLElement | null {
  for (let up = el.parentElement; up; up = up.parentElement) {
    const { overflowY } = getComputedStyle(up);
    if (overflowY === 'auto' || overflowY === 'scroll') return up;
  }
  return null;
}

/**
 * how many of ``total`` rows to draw: a stretch, and the next one as its end
 * comes near. put ``end`` on an empty element after the last row while
 * ``more``. a playlist of thousands opens as fast as a short one.
 */
export function useStretch(
  total: number,
  step = 150,
): { count: number; more: boolean; end: React.RefObject<HTMLDivElement | null> } {
  const whole = typeof IntersectionObserver === 'undefined';
  const [count, setCount] = useState(step);
  const end = useRef<HTMLDivElement>(null);
  const more = !whole && count < total;
  useEffect(() => {
    const el = end.current;
    if (!more || !el) return;
    const near = new IntersectionObserver(
      (seen) => seen.some((e) => e.isIntersecting) && setCount((n) => n + step),
      { root: scroller(el), rootMargin: '1500px 0px' },
    );
    near.observe(el);
    return () => near.disconnect();
    // looked at again after each stretch: a list dragged to its end wants the next too
  }, [more, count, step]);
  return { count: whole ? total : Math.min(count, total), more, end };
}
