/**
 * what's next, as rows: click one to play it, take it out (with an undo), or
 * move it. moving works three ways: drag its grip with a mouse or a finger,
 * or press the grip and use the arrow keys (a keyboard, a tv's remote). the
 * bar's queue and the full screen's are both this list.
 */

import { useEffect, useLayoutEffect, useRef, useState } from 'react';

import { currentPlace } from '@/platform/place';
import { visiting } from '@/platform/share-visit';

import type { PlayerState } from '../../-engine/engine';
import type { PlayItem } from '../../-engine/types';

import { upcoming } from '../../-engine/queue';
import { clock } from '../../-engine/timeline';
import { playsElsewhere, steers, useListening } from '../../-lib/listening';
import { itemLine } from '../../-lib/missing-songs';
import { songFromItem } from '../../-lib/playlists';
import { GripIcon } from '../icons';
import { openAddToPlaylist } from '../music/add-to-playlist';
import { notify } from '../notice';
import { RetryImg } from '../retry-img';
import { DjMark } from './dj-menu';
import { CloseIcon } from './icons';
import s from './queue-list.module.css';
import { getEngine } from './use-player';

/** rows drawn at once: a shuffled library can queue thousands */
const PAGE = 200;
/** this near the list's edge (px) a drag scrolls it */
const EDGE = 48;

/** the first of the songs nobody picked: they're there to keep the music going */
export function startsSimilar(next: readonly { item: PlayItem }[], n: number): boolean {
  return Boolean(next[n].item.similar) && !next[n - 1]?.item.similar;
}

/** where the same row is now: the queue moves on while one is held. a song
 *  queued twice can be one object in two places, so the nearest */
export function placeOf(items: readonly PlayItem[], item: PlayItem, near: number): number {
  let best = -1;
  items.forEach((x, i) => {
    if (x === item && (best < 0 || Math.abs(i - near) < Math.abs(best - near))) best = i;
  });
  return best;
}

export function QueueList({
  state,
  className,
  times,
}: {
  state: PlayerState;
  className?: string;
  times?: boolean;
}) {
  const engine = getEngine();
  const { queue } = state;
  const next = upcoming(queue);
  const [shown, setShown] = useState(PAGE);
  // a listening room's queue: yours to change if you steer, your own songs if not
  const listening = useListening();
  const room = listening && !playsElsewhere(listening.party) ? listening : null;
  const orders = !room || steers(room.party);
  const me = room?.party.members.find((m) => m.you)?.profile_id;
  const mine = (item: PlayItem) =>
    orders ||
    room.songs.some(
      (x) => x.id === item.roomSong && (x.yours ?? (x.added_by === me && !visiting())),
    );

  const list = useRef<HTMLOListElement>(null);
  const [drag, setDrag] = useState<{ item: PlayItem; from: number; to: number } | null>(null);
  const moved = useRef(false);
  const [held, setHeld] = useState<{ item: PlayItem; at: number } | null>(null);
  const heldGrip = useRef<HTMLButtonElement>(null);
  const first = queue.index + 1;

  // a row that moved is a node that moved, and that loses the focus
  useLayoutEffect(() => {
    if (!held) return;
    heldGrip.current?.focus();
    heldGrip.current?.scrollIntoView?.({ block: 'nearest' });
  }, [held]);

  const rowAt = (y: number): number => {
    const rows = [...(list.current?.querySelectorAll<HTMLElement>('[data-index]') ?? [])];
    for (const row of rows) {
      const box = row.getBoundingClientRect();
      if (y < box.top + box.height / 2) return Number(row.dataset.index);
    }
    return rows.length ? Number(rows[rows.length - 1].dataset.index) + 1 : first;
  };

  const pointer = useRef(0);
  const land = () => {
    const to = Math.max(first, rowAt(pointer.current));
    setDrag((d) => (d && d.to !== to ? { ...d, to } : d));
  };
  const dragTo = (y: number) => {
    if (!drag) return;
    moved.current = true;
    pointer.current = y;
    land();
  };

  // held at the list's edge it scrolls on, whether the pointer moves or not
  const landNow = useRef(land);
  landNow.current = land;
  const dragging = drag !== null;
  useEffect(() => {
    if (!dragging) return undefined;
    const timer = window.setInterval(() => {
      const el = list.current;
      if (!el || !moved.current) return;
      const box = el.getBoundingClientRect();
      const by =
        pointer.current < box.top + EDGE ? -8 : pointer.current > box.bottom - EDGE ? 8 : 0;
      if (!by) return;
      el.scrollTop += by;
      landNow.current();
    }, 16);
    return () => window.clearInterval(timer);
  }, [dragging]);

  const drop = () => {
    if (drag && moved.current) {
      const from = placeOf(queue.items, drag.item, drag.from);
      const to = drag.to > from ? drag.to - 1 : drag.to;
      if (from >= first && to !== from) engine.move(from, Math.min(to, queue.items.length - 1));
    }
    setDrag(null);
  };

  const step = (by: number) => {
    if (!held) return;
    const from = placeOf(queue.items, held.item, held.at);
    const to = from + by;
    if (from < first || to < first || to >= queue.items.length) return;
    engine.move(from, to);
    // as it is there now: a found song moved among the picked ones is another object
    setHeld({ item: engine.getState().queue.items[to] ?? held.item, at: to });
  };

  const seen = new Map<string, number>();
  return (
    <ol className={[s.list, className].filter(Boolean).join(' ')} ref={list}>
      {next.slice(0, shown).map(({ item, index }, n) => {
        // the same key wherever the row is, so it moves instead of being made again
        const name = `${item.type}:${item.id}`;
        const copy = seen.get(name) ?? 0;
        seen.set(name, copy + 1);
        const isHeld = held?.item === item && held.at === index;
        const line = itemLine(item);
        return [
          startsSimilar(next, n) ? (
            <li key="similar" className={s.label}>
              More like this
            </li>
          ) : null,
          <li
            key={`${name}:${copy}`}
            className={s.row}
            data-index={index}
            data-drag={drag?.item === item && drag.from === index ? 'true' : undefined}
            data-held={isHeld ? 'true' : undefined}
            data-line={
              drag && drag.to === index
                ? 'above'
                : drag && drag.to === index + 1 && n === Math.min(next.length, shown) - 1
                  ? 'below'
                  : undefined
            }
          >
            {orders ? (
              <button
                type="button"
                className={s.grip}
                ref={isHeld ? heldGrip : undefined}
                aria-label={`Move ${item.title}`}
                aria-pressed={isHeld}
                title="Drag to move, or press and use the arrow keys"
                onPointerDown={(e) => {
                  if (e.button !== 0) return;
                  e.currentTarget.setPointerCapture?.(e.pointerId);
                  moved.current = false;
                  setHeld(null);
                  setDrag({ item, from: index, to: index });
                }}
                onPointerMove={(e) => dragTo(e.clientY)}
                onPointerUp={drop}
                onPointerCancel={() => setDrag(null)}
                onClick={() => {
                  // the click a drag ends with isn't a press
                  if (moved.current) moved.current = false;
                  else setHeld(isHeld ? null : { item, at: index });
                }}
                onKeyDown={(e) => {
                  moved.current = false;
                  if (!isHeld) return;
                  const by = e.key === 'ArrowUp' ? -1 : e.key === 'ArrowDown' ? 1 : 0;
                  if (!by && e.key !== 'Escape') return;
                  // the page's own arrows and escape (seek, walk, close) stay out of it
                  e.preventDefault();
                  e.stopPropagation();
                  e.nativeEvent.stopImmediatePropagation();
                  if (by) step(by);
                  else setHeld(null);
                }}
                onBlur={() => {
                  if (isHeld && !moved.current) setHeld((h) => (h?.at === index ? null : h));
                }}
                data-nav
              >
                <GripIcon />
              </button>
            ) : null}
            <button type="button" className={s.play} onClick={() => engine.jump(index)} data-nav>
              {item.artwork ? (
                <RetryImg src={item.artwork} alt="" loading="lazy" />
              ) : (
                <span className={s.thumb} />
              )}
              <span className={s.text}>
                <span className={s.name}>{item.title}</span>
                {line || item.dj ? (
                  <span className={s.sub}>
                    {item.dj ? <DjMark way={item.dj} /> : null}
                    {item.dj && line ? ' · ' : null}
                    {line}
                  </span>
                ) : null}
              </span>
              {times && item.duration ? (
                <span className={s.time}>{clock(item.duration)}</span>
              ) : null}
            </button>
            {mine(item) ? (
              <button
                type="button"
                className={s.out}
                aria-label={`Remove ${item.title}`}
                onClick={() => {
                  const undo = engine.remove(index);
                  if (undo) notify(`Removed ${item.title}`, 'info', { label: 'Undo', run: undo });
                }}
                data-nav
              >
                <CloseIcon />
              </button>
            ) : null}
          </li>,
        ];
      })}
      {next.length > shown ? (
        <li>
          <button type="button" className={s.more} onClick={() => setShown(shown + PAGE)} data-nav>
            {`${next.length - shown} more`}
          </button>
        </li>
      ) : null}
    </ol>
  );
}

/** order what's next so it flows, keep the queue as a playlist, or clear what's
 *  next. flowing and clearing can be undone */
export function QueueActions({ state }: { state: PlayerState }) {
  const engine = getEngine();
  const [flowing, setFlowing] = useState(false);
  const next = upcoming(state.queue);
  if (state.room) return null;
  const songs = next.filter((x) => x.item.type === 'track').length;

  const flow = async () => {
    const was = engine.getState().queue;
    setFlowing(true);
    try {
      if (await engine.flowQueue())
        notify("What's next flows now", 'info', {
          label: 'Undo',
          run: () => engine.queueBack(was),
        });
      else notify('Not enough of these songs have been listened through yet');
    } catch {
      notify("The order couldn't be worked out. Try again in a moment", 'error');
    } finally {
      setFlowing(false);
    }
  };
  const clear = () => {
    const undo = engine.clearUpcoming();
    if (undo) notify("Cleared what's next", 'info', { label: 'Undo', run: undo });
  };
  // all of it, not what plays by itself afterwards. a friend's songs join no
  // playlist of yours
  const keeps = currentPlace()
    ? []
    : state.queue.items
        .filter((x, i) => i <= state.queue.index || !x.similar)
        .flatMap((x) => songFromItem(x) ?? []);
  return (
    <>
      {keeps.length >= 2 ? (
        <button
          type="button"
          className={s.action}
          title="Put this queue on a playlist"
          onClick={() => openAddToPlaylist(keeps)}
          data-nav
        >
          Save
        </button>
      ) : null}
      {songs >= 2 && state.item?.type === 'track' ? (
        <button
          type="button"
          className={s.action}
          disabled={flowing}
          title="Order what's next so each song leads into the one after it"
          onClick={() => void flow()}
          data-nav
        >
          {flowing ? 'Ordering…' : 'Flow order'}
        </button>
      ) : null}
      {next.length ? (
        <button type="button" className={s.action} onClick={clear} data-nav>
          Clear
        </button>
      ) : null}
    </>
  );
}
