/** what every device of the stack is made of: plates, keys, knobs and letters that run */

import {
  createContext,
  type CSSProperties,
  type ReactNode,
  useContext,
  useLayoutEffect,
  useRef,
  useState,
} from 'react';

import type { Motor } from '../../../../-skins/desktop/motor';
import type { RackLook, RackShape } from '../../../../-skins/rack/look';
import type { WholeProps } from '../whole';

import { type Knob, SWEEP, useKnob } from '../../knob';
import s from './rack.module.css';

export interface Rack {
  p: WholeProps;
  look: RackLook;
  shape: RackShape;
  motor: Motor;
}
const RackContext = createContext<Rack | null>(null);
export const RackProvider = RackContext.Provider;
export function useRack(): Rack {
  const rack = useContext(RackContext);
  if (!rack) throw new Error('no stack here');
  return rack;
}

/** one device: a brushed plate with a screw in each corner */
export function Plate({
  name,
  className,
  children,
}: {
  name: string;
  className: string;
  children: ReactNode;
}) {
  return (
    <section className={`${s.plate} ${className}`} aria-label={name}>
      {[0, 1, 2, 3].map((i) => (
        <i key={i} className={s.screw} data-at={i} aria-hidden="true" />
      ))}
      {children}
    </section>
  );
}

/** a key goes down a little. ``lamp``: it has one, on or off */
export function RackKey({
  label,
  title,
  lamp,
  pressed,
  disabled,
  wide,
  onClick,
  children,
}: {
  label: string;
  title?: string;
  lamp?: boolean;
  /** said to a screen reader, when the lamp is more than a light */
  pressed?: boolean;
  disabled?: boolean;
  /** its share of the row */
  wide?: number;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      className={s.key}
      style={wide ? { flexGrow: wide } : undefined}
      aria-label={label}
      title={title ?? label}
      aria-pressed={pressed}
      disabled={disabled}
      onClick={onClick}
      data-nav
    >
      {children}
      {lamp === undefined ? null : (
        <i className={s.lamp} data-on={lamp ? 'true' : undefined} aria-hidden="true" />
      )}
    </button>
  );
}

const point = (r: number, deg: number) => {
  const a = (deg * Math.PI) / 180;
  return `${(50 + r * Math.cos(a)).toFixed(2)} ${(50 + r * Math.sin(a)).toFixed(2)}`;
};

/** the marks round a knob, lit as far as it's turned */
function Ticks({ n, value, middle, full }: Ticked & { n: number }) {
  return (
    <svg className={s.ticks} viewBox="0 0 100 100" aria-hidden="true">
      {Array.from({ length: n }, (_, i) => {
        const k = i / (n - 1);
        const lit = middle
          ? k > Math.min(value, 0.5) - 0.01 && k < Math.max(value, 0.5) + 0.01
          : k <= value + 0.005 && value > 0.004;
        const deg = 135 + SWEEP * k;
        return (
          <path
            key={i}
            d={`M ${point(44, deg)} L ${point(49, deg)}`}
            data-lit={lit ? 'true' : undefined}
            data-over={full !== undefined && k > full + 0.005 ? 'true' : undefined}
          />
        );
      })}
    </svg>
  );
}
interface Ticked {
  value: number;
  middle?: boolean;
  /** the marks after this one are more than the song has */
  full?: number;
}

export function RackKnob(props: Knob & { full?: number; big?: boolean }) {
  const { label, value, middle, full, big, says } = props;
  const { held, props: turned } = useKnob<HTMLDivElement>(props);
  const round = { transform: `rotate(${((value - 0.5) * SWEEP).toFixed(2)}deg)` };
  return (
    <div className={s.knob} data-big={big ? 'true' : undefined}>
      <div {...turned} className={s.turn}>
        <Ticks n={big ? 31 : 11} value={value} middle={middle} full={full} />
        <span className={s.cap}>
          <span className={s.grip} style={round} />
          <span className={s.top} />
          <span className={s.hand} style={round} />
        </span>
        {held ? (
          <span className={s.says} aria-hidden="true">
            {says(value)}
          </span>
        ) : null}
      </div>
      <span className={s.print} aria-hidden="true">
        {label}
      </span>
    </div>
  );
}

/** a line on the display. too long for its place it goes round, a dot at a time */
export function Run({ text, big, faint }: { text: string; big?: boolean; faint?: boolean }) {
  const { shape, p } = useRack();
  const room = useRef<HTMLSpanElement>(null);
  const words = useRef<HTMLSpanElement>(null);
  const [far, setFar] = useState(0);
  const dot = shape.dot * (big ? 2 : 1);
  const still = p.still;
  useLayoutEffect(() => {
    const wide = words.current?.offsetWidth ?? 0;
    const over = !still && wide > (room.current?.clientWidth ?? 0) + 1;
    // the gap is whole dots too
    setFar(over ? Math.ceil(wide / dot + 24) * dot : 0);
  }, [still, text, dot, shape.cols]);
  const style = far
    ? ({
        '--far': `${-far}px`,
        '--one': `${far}px`,
        animationDuration: `${far / (30 * shape.dot)}s`,
        animationTimingFunction: `steps(${Math.round(far / shape.dot)})`,
      } as CSSProperties)
    : undefined;
  return (
    <span
      ref={room}
      className={s.run}
      data-big={big ? 'true' : undefined}
      data-faint={faint ? 'true' : undefined}
    >
      <span className={s.runs} data-runs={far ? 'true' : undefined} style={style}>
        <span ref={words}>{text}</span>
        {far ? <span aria-hidden="true">{text}</span> : null}
      </span>
    </span>
  );
}
