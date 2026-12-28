/** the wheel: round for up and down, four keys on the ring and one in the middle */

import { type PointerEvent, useEffect, useRef, useState } from 'react';

import type { PocketHands } from './hands';

import { INNER, Wheel, type WheelKey } from '../../../../-skins/pocket/wheel';
import { NextIcon, PlayIcon, PrevIcon } from '../../../icons';
import s from './pocket.module.css';

/** a key that's down this long does its other thing */
const HELD_MS = 500;
const AGAIN_MS = 250;

export function PocketWheel({ hands, playing }: { hands: PocketHands; playing: boolean }) {
  const [under, setUnder] = useState<WheelKey | null>(null);
  const [wheel] = useState(() => new Wheel());
  const thumb = useRef<HTMLSpanElement>(null);
  const timer = useRef(0);
  /** the finger that has it, and whether a held key already did its thing */
  const has = useRef<{ id: number; held: boolean } | null>(null);

  const place = (e: PointerEvent<HTMLElement>) => {
    const { left, top, width } = e.currentTarget.getBoundingClientRect();
    const size = width / 2 || 1;
    const x = e.clientX - left - size;
    const y = e.clientY - top - size;
    if (thumb.current) {
      thumb.current.style.left = `${50 + (x / size) * 50}%`;
      thumb.current.style.top = `${50 + (y / size) * 50}%`;
    }
    return { x, y, size };
  };
  const done = () => {
    window.clearTimeout(timer.current);
    window.clearInterval(timer.current);
    has.current = null;
    setUnder(null);
    if (thumb.current) thumb.current.hidden = true;
  };
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const down = (e: PointerEvent<HTMLElement>) => {
    if (has.current || e.button) return;
    const { x, y, size } = place(e);
    if (!wheel.down(x, y, size)) return;
    if (hands.locked()) return void wheel.up();
    e.currentTarget.setPointerCapture?.(e.pointerId);
    const key = wheel.key!;
    const mine = { id: e.pointerId, held: false };
    has.current = mine;
    setUnder(key);
    if (thumb.current) thumb.current.hidden = key === 'pick';
    timer.current = window.setTimeout(() => {
      if (wheel.key !== key || wheel.rolls || !hands.held(key)) return;
      wheel.spent();
      mine.held = true;
      timer.current = window.setInterval(() => hands.heldOn(key), AGAIN_MS);
    }, HELD_MS);
  };
  const move = (e: PointerEvent<HTMLElement>) => {
    if (has.current?.id !== e.pointerId) return;
    const { x, y } = place(e);
    if (has.current.held) return;
    const steps = wheel.move(x, y, e.timeStamp);
    if (!steps) return;
    setUnder(null);
    hands.turned(steps, wheel.gear);
  };
  const up = (e: PointerEvent<HTMLElement>) => {
    if (has.current?.id !== e.pointerId) return;
    const key = wheel.up();
    done();
    if (key) hands.pressed(key);
  };

  const keys: [WheelKey, string, React.ReactNode][] = [
    ['menu', 'Menu', 'MENU'],
    ['previous', 'Previous', <PrevIcon key="p" />],
    ['next', 'Next', <NextIcon key="n" />],
    [
      'play',
      playing ? 'Pause' : 'Play',
      <>
        <PlayIcon />
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M5 4h5v16h-5zM14 4h5v16h-5z" fill="currentColor" />
        </svg>
      </>,
    ],
    ['pick', 'Select', null],
  ];
  return (
    <div
      className={s.wheel}
      data-under={under ?? undefined}
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={up}
      onPointerCancel={(e) => has.current?.id === e.pointerId && (wheel.up(), done())}
      onContextMenu={(e) => e.preventDefault()}
    >
      <span className={s.ring} aria-hidden="true" />
      <span className={s.wedge} aria-hidden="true" />
      <span className={s.hub} style={{ inset: `${(1 - INNER) * 50}%` }} aria-hidden="true" />
      <span ref={thumb} className={s.thumb} hidden aria-hidden="true" />
      {keys.map(([key, label, sign]) => (
        // a finger goes to the wheel under them: these are for a keyboard and a screen reader
        <button
          key={key}
          type="button"
          className={s.key}
          data-key={key}
          aria-label={label}
          onClick={() => hands.pressed(key)}
          data-nav
        >
          {sign}
        </button>
      ))}
    </div>
  );
}
