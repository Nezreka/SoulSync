/** what's drawn on the pocket player's glass: letters that run, bars and small signs */

import {
  createContext,
  type CSSProperties,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from 'react';

import type { LyricLine } from '../../../../-lib/lyrics';
import type { Measures, PocketLook } from '../../../../-skins/pocket/look';
import type { WholeProps } from '../whole';
import type { PocketHands } from './hands';

import s from './pocket.module.css';

export interface Pocket {
  p: WholeProps;
  hands: PocketHands;
  look: PocketLook;
  m: Measures;
  covers: readonly string[];
  liked: boolean;
  /** the words with their times, and without */
  lines: readonly LyricLine[];
  letter: readonly string[][];
}
const PocketContext = createContext<Pocket | null>(null);
export const PocketProvider = PocketContext.Provider;
export function usePocket(): Pocket {
  const pocket = useContext(PocketContext);
  if (!pocket) throw new Error('no pocket player here');
  return pocket;
}

/** as many of the glass' own as ``n``, for a style */
export const g = (n: number) => `calc(var(--g) * ${n})`;

/** one line of words. too long for its place, it goes round and round */
export function Line({
  text,
  className,
  runs,
}: {
  text: string;
  className?: string;
  runs?: boolean;
}) {
  const { m, look, p } = usePocket();
  const room = useRef<HTMLSpanElement>(null);
  const words = useRef<HTMLSpanElement>(null);
  const [far, setFar] = useState(0);
  const may = !!runs && !p.still;
  useLayoutEffect(() => {
    const wide = words.current?.offsetWidth ?? 0;
    const over = may && wide > (room.current?.clientWidth ?? 0) + 1;
    setFar(over ? wide + Math.round(28 * m.g) : 0);
  }, [may, text, m]);
  const style = {
    '--far': `${-far}px`,
    animationDuration: `${far / (34 * m.g)}s`,
    // the old glass moved a dot at a time
    animationTimingFunction: look.dots && far ? `steps(${Math.round(far / m.g)})` : undefined,
  } as CSSProperties;
  return (
    <span ref={room} className={className ? `${s.line} ${className}` : s.line}>
      {may ? (
        <span className={s.words} data-runs={far ? 'true' : undefined} style={far ? style : {}}>
          <span ref={words}>{text}</span>
          {far ? <span aria-hidden="true">{text}</span> : null}
        </span>
      ) : (
        text
      )}
    </span>
  );
}

export function Bar({ at, handle }: { at: number; handle?: boolean }) {
  return (
    <span className={s.bar} data-handle={handle ? 'true' : undefined}>
      <span style={{ width: `${Math.min(1, Math.max(0, at)) * 100}%` }} />
    </span>
  );
}

const SIGNS = {
  playing: [
    '0 0 8 9',
    'M0 0h1.5v9h-1.5zM1.5 1h1.5v7h-1.5zM3 2h1.5v5h-1.5zM4.5 3h1.5v3h-1.5zM6 4h1.5v1h-1.5z',
  ],
  paused: ['0 0 8 9', 'M0 0h3v9h-3zM5 0h3v9h-3z'],
  hold: ['0 0 7 9', 'M1 0h5v1h-5zM1 1h1v3h-1zM5 1h1v3h-1zM0 4h7v5h-7z'],
  tick: [
    '0 0 8 7',
    'M7 0h1v2h-1zM6 1h1v2h-1zM5 2h1v2h-1zM4 3h1v2h-1zM3 4h1v2h-1zM2 5h1v2h-1zM1 4h1v2h-1zM0 3h1v2h-1z',
  ],
  into: [
    '0 0 6 9',
    'M0 0h2v1h-2zM1 1h2v1h-2zM2 2h2v1h-2zM3 3h2v1h-2zM4 4h2v1h-2zM3 5h2v1h-2zM2 6h2v1h-2zM1 7h2v1h-2zM0 8h2v1h-2z',
  ],
} as const;

/** a sign out of dots */
export function Sign({ name, label }: { name: keyof typeof SIGNS; label?: string }) {
  const { look } = usePocket();
  const [box, d] = SIGNS[name];
  const [, , w, h] = box.split(' ').map(Number);
  const k = look.dots ? 1 : 1.35;
  return (
    <svg
      className={s.sign}
      viewBox={box}
      style={{ width: g(w * k), height: g(h * k) }}
      role={label ? 'img' : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : 'true'}
    >
      <path d={d} fill="currentColor" />
    </svg>
  );
}

interface BatteryLike extends EventTarget {
  level: number;
}

/** how full this device is, where a browser tells */
export function useBattery(): number | null {
  const [full, setFull] = useState<number | null>(null);
  useEffect(() => {
    const has = navigator as Navigator & { getBattery?: () => Promise<BatteryLike> };
    let battery: BatteryLike | null = null;
    let gone = false;
    const read = () => battery && setFull(Math.round(battery.level * 100));
    has.getBattery?.().then(
      (b) => {
        if (gone) return;
        battery = b;
        b.addEventListener('levelchange', read);
        read();
      },
      () => undefined,
    );
    return () => {
      gone = true;
      battery?.removeEventListener('levelchange', read);
    };
  }, []);
  return full;
}

export function Battery({ full }: { full: number }) {
  const { look } = usePocket();
  const k = look.dots ? 1 : 1.35;
  return (
    <svg
      className={s.sign}
      viewBox="0 0 16 8"
      style={{ width: g(16 * k), height: g(8 * k) }}
      role="img"
      aria-label={`Battery ${full} %`}
    >
      <path d="M0 0h14v8h-14zM1 1v6h12v-6zM14 2h2v4h-2z" fill="currentColor" fillRule="evenodd" />
      <rect
        className={s.charge}
        data-low={full < 20 ? 'true' : undefined}
        x="2"
        y="2"
        width={Math.max(1, Math.round(full / 10))}
        height="4"
      />
    </svg>
  );
}
