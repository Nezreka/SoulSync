/**
 * the guide's program card: it drops down from the program you picked, so the
 * channels keep the screen. escape or a click outside closes it and puts
 * you back on that program. on a phone it comes up from the bottom.
 * the strip above the guide says what the pointer rests on, in one line.
 */

import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

import type { Picked } from './guide-grid';

import { clock } from '../-lib/format';
import { liveBadges } from '../-lib/live-marks';
import { blockArtists } from '../-lib/schedule';
import { LiveBadges } from './guide-grid';
import p from './guide-pop.module.css';
import { Art } from './kit';

const GAP = 10;
const EDGE = 16;

export function GuidePop({
  anchor,
  onClose,
  children,
}: {
  /** the program picked; the card sits beside it */
  anchor: HTMLElement | null;
  onClose: () => void;
  children: ReactNode;
}) {
  const card = useRef<HTMLDivElement>(null);
  const [at, setAt] = useState<{ left: number; top: number; side: string } | null>(null);
  const close = useRef(onClose);
  close.current = onClose;

  // beside the program: to its right if it fits, else its left, else over it
  useLayoutEffect(() => {
    const el = card.current;
    if (!el) return;
    const place = () => {
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      if (vw <= 640) {
        setAt({ left: 0, top: 0, side: 'sheet' });
        return;
      }
      const w = el.offsetWidth;
      const h = el.offsetHeight;
      const r = anchor?.isConnected ? anchor.getBoundingClientRect() : null;
      // where the programs start: the card stays right of the channel names
      const lane =
        anchor?.closest('[role=row]')?.querySelector('[role=rowheader]')?.getBoundingClientRect()
          .right ?? 0;
      if (!r) {
        setAt({ left: (vw - w) / 2, top: Math.max(EDGE, (vh - h) / 2), side: 'center' });
        return;
      }
      // down from the program like a menu, from its left edge, or up from it
      // near the bottom. it never covers the program or the channel names
      const left = Math.min(Math.max(EDGE, Math.max(r.left, lane)), vw - EDGE - w);
      let side = 'below';
      let top = r.bottom + GAP;
      if (top + h > vh - EDGE && r.top - GAP - h >= EDGE) {
        top = r.top - GAP - h;
        side = 'above';
      }
      top = Math.min(Math.max(EDGE, top), vh - EDGE - h);
      setAt({ left, top, side });
    };
    place();
    const ro = new ResizeObserver(place);
    ro.observe(el);
    window.addEventListener('resize', place);
    return () => {
      ro.disconnect();
      window.removeEventListener('resize', place);
    };
  }, [anchor]);

  // in: its first button. out: back on the program
  useEffect(() => {
    const back = anchor;
    card.current?.querySelector<HTMLElement>('button, a[href]')?.focus({ preventScroll: true });
    return () => {
      if (back?.isConnected) back.focus({ preventScroll: true });
    };
  }, [anchor]);

  // escape, a click elsewhere, or the guide scrolling under it
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' && e.key !== 'GoBack' && e.key !== 'BrowserBack') return;
      e.preventDefault();
      e.stopImmediatePropagation();
      close.current();
    };
    const inside = (t: EventTarget | null) => t instanceof Node && !!card.current?.contains(t);
    const onDown = (e: PointerEvent) => {
      if (!inside(e.target)) close.current();
    };
    const onScroll = (e: Event) => {
      if (!inside(e.target)) close.current();
    };
    document.addEventListener('keydown', onKey, true);
    document.addEventListener('pointerdown', onDown, true);
    document.addEventListener('scroll', onScroll, true);
    return () => {
      document.removeEventListener('keydown', onKey, true);
      document.removeEventListener('pointerdown', onDown, true);
      document.removeEventListener('scroll', onScroll, true);
    };
  }, []);

  const host = document.querySelector('[data-player-root]') ?? document.body;
  return createPortal(
    <div
      ref={card}
      className={p.pop}
      role="dialog"
      aria-label="Program"
      data-side={at?.side}
      style={
        !at ? { opacity: 0 } : at.side === 'sheet' ? undefined : { left: at.left, top: at.top }
      }
    >
      {children}
    </div>,
    host,
  );
}

/** a description longer than this folds behind "More" */
const LONG_DESCRIPTION = 180;

/**
 * the program preview above the guide (#2692): what the pointer or focus
 * rests on, labelled as a preview (its cell in the grid is outlined too), and
 * folded away with Hide. a live airing shows what its guide feed says: the
 * episode, the description (all of it behind More), the rating, the marks
 * and its categories. Details opens it without playing anything.
 */
export function GuideStrip({
  picked,
  now,
  onOpen,
  collapsed = false,
  onToggle,
}: {
  picked: Picked;
  now: number;
  /** the strip opens what it shows, like picking it in the grid (#2670) */
  onOpen?: (at: HTMLElement) => void;
  collapsed?: boolean;
  onToggle?: () => void;
}) {
  const { channel, program, block } = picked;
  const [more, setMore] = useState(false);
  const start = block?.start ?? program.start;
  const end = block?.end ?? program.end;
  const live = start <= now && end > now;
  const airing = block?.items.find((x) => x.start <= now && x.end > now) ?? program;
  const title = block ? blockArtists(block, 3) : program.title;
  const sub = block ? `${block.items.length} songs` : program.subtitle;
  const facts = block ? undefined : program.live;
  const badges = liveBadges(facts, title);
  const description = facts?.description ?? '';
  const long = description.length > LONG_DESCRIPTION;
  useEffect(() => setMore(false), [program.key, start]);
  return (
    <section
      className={p.strip}
      aria-label="Program preview"
      data-collapsed={collapsed ? 'true' : undefined}
      data-premiere={program.premiere ? 'true' : undefined}
    >
      <div className={p.stripHead}>
        <span className={p.stripLabel}>Program preview</span>
        {onToggle ? (
          <button
            type="button"
            className={p.stripToggle}
            onClick={onToggle}
            aria-expanded={!collapsed}
            data-nav
          >
            {collapsed ? 'Show' : 'Hide'}
          </button>
        ) : null}
      </div>
      {collapsed ? null : (
        <div className={p.stripBody} aria-live="polite">
          <span className={p.stripArt}>
            <Art src={(block ? airing : program).art} alt="" />
          </span>
          <div className={p.stripMain}>
            <span className={p.stripChannel}>
              <span className={p.stripNum}>{channel.number}</span>
              {channel.name}
            </span>
            <span className={p.stripTitle}>
              {program.premiere ? <span className={p.stripNew}>New</span> : null}
              <LiveBadges badges={badges} />
              {title}
              {sub ? <span className={p.stripSub}> · {sub}</span> : null}
            </span>
            <span className={p.stripFacts}>
              <span className={p.stripTime}>
                {live ? (
                  <>
                    <span className={p.stripLive}>On now</span>
                    {Math.max(1, Math.round((end - now) / 60000))}m left ·{' '}
                  </>
                ) : null}
                {clock(start)} – {clock(end)}
              </span>
              {facts?.rating ? <span className={p.stripRating}>{facts.rating}</span> : null}
              {facts?.categories.length ? (
                <span className={p.stripCats}>{facts.categories.slice(0, 3).join(' · ')}</span>
              ) : null}
            </span>
            {description ? (
              <p className={p.stripDesc} data-more={more ? 'true' : undefined}>
                {long && !more
                  ? `${description.slice(0, LONG_DESCRIPTION).trimEnd()}…`
                  : description}{' '}
                {long ? (
                  <button
                    type="button"
                    className={p.stripMore}
                    onClick={() => setMore((m) => !m)}
                    aria-expanded={more}
                    data-nav
                  >
                    {more ? 'Less' : 'More'}
                  </button>
                ) : null}
              </p>
            ) : null}
          </div>
          {onOpen ? (
            <button
              type="button"
              className={p.stripOpen}
              onClick={(e) => onOpen(e.currentTarget)}
              data-nav
            >
              Details
            </button>
          ) : null}
          {live ? (
            <span className={p.stripBar} aria-hidden="true">
              <span style={{ width: `${((now - start) / (end - start)) * 100}%` }} />
            </span>
          ) : null}
        </div>
      )}
    </section>
  );
}
