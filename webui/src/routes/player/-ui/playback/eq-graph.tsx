/**
 * what the bands do, drawn from 20 Hz to 20 kHz. the dots are the bands: drag
 * one, or use the arrow keys on it (left and right the frequency, up and down
 * the gain) and the wheel for its width.
 */

import { type KeyboardEvent, type PointerEvent, useEffect, useMemo, useRef } from 'react';

import { type EqFilter, FILTER_GAIN, hasGain, responseDb, tones } from '../../-engine/peq';
import s from './eq-panel.module.css';

const TONES = tones(161);
const MARKS = [20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000];
const NAMED = new Set([100, 1000, 10000]);
const DECADES = Math.log(1000);
const STEP = Math.pow(2, 1 / 12);

const xOf = (hz: number) => (Math.log(Math.max(20, Math.min(20000, hz)) / 20) / DECADES) * 100;
const hzAt = (x: number) => 20 * Math.exp((x / 100) * DECADES);
/** as exact as an ear is: 3 figures */
export const tidyHz = (hz: number) => Number(hz.toPrecision(3));

export function hzText(hz: number): string {
  return hz >= 1000 ? `${Number((hz / 1000).toFixed(2))}k` : String(Math.round(hz));
}

interface Props {
  filters: readonly EqFilter[];
  on: boolean;
  /** none: a drawing only */
  onBand?: (index: number, change: Partial<EqFilter>) => void;
  picked?: number | null;
  onPick?: (index: number) => void;
}

export function EqGraph({ filters, on, onBand, picked, onPick }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const line = useMemo(() => TONES.map((hz) => responseDb(filters, hz)), [filters]);
  const most = Math.max(...line.map(Math.abs), ...filters.map((f) => Math.abs(f.gain)));
  const range = [12, 18, 24, 30].find((r) => most <= r - 1) ?? 36;
  const yOf = (db: number) => 50 - (Math.max(-range, Math.min(range, db)) / range) * 50;
  const points = line.map(
    (db, i) => `${((i / (TONES.length - 1)) * 100).toFixed(2)},${yOf(db).toFixed(2)}`,
  );

  // the wheel is a width, not a scroll: react's own wheel listener can't say so
  const wheel = useRef<(e: WheelEvent) => void>(() => undefined);
  wheel.current = (e) => {
    const dot = (e.target as HTMLElement).closest<HTMLElement>('[data-band]');
    if (!dot || !onBand) return;
    e.preventDefault();
    const i = Number(dot.dataset.band);
    onBand(i, { q: filters[i].q * (e.deltaY < 0 ? 1.08 : 1 / 1.08) });
  };
  useEffect(() => {
    const el = box.current;
    const fn = (e: WheelEvent) => wheel.current(e);
    el?.addEventListener('wheel', fn, { passive: false });
    return () => el?.removeEventListener('wheel', fn);
  }, []);

  const drag = (i: number) => (e: PointerEvent<HTMLButtonElement>) => {
    const at = box.current?.getBoundingClientRect();
    if (!at || !e.currentTarget.hasPointerCapture(e.pointerId)) return;
    const db = (0.5 - (e.clientY - at.top) / at.height) * 2 * range;
    const x = Math.max(0, Math.min(100, ((e.clientX - at.left) / at.width) * 100));
    onBand?.(i, {
      freq: tidyHz(hzAt(x)),
      ...(hasGain(filters[i].kind)
        ? { gain: Math.max(-range, Math.min(range, Math.round(db * 10) / 10)) }
        : null),
    });
  };

  const keys = (i: number) => (e: KeyboardEvent) => {
    const f = filters[i];
    const change: Partial<EqFilter> | null =
      e.key === 'ArrowLeft'
        ? { freq: tidyHz(f.freq / STEP) }
        : e.key === 'ArrowRight'
          ? { freq: tidyHz(f.freq * STEP) }
          : e.key === 'ArrowUp'
            ? { gain: Math.min(FILTER_GAIN, f.gain + 0.5) }
            : e.key === 'ArrowDown'
              ? { gain: Math.max(-FILTER_GAIN, f.gain - 0.5) }
              : null;
    if (!change) return;
    e.preventDefault();
    e.stopPropagation(); // the players use the arrows to skip
    onBand?.(i, change);
  };

  return (
    <div className={s.graph} ref={box} data-on={on ? 'true' : undefined}>
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
        {MARKS.map((hz) => (
          <line key={hz} className={s.mark} x1={xOf(hz)} x2={xOf(hz)} y1="0" y2="100" />
        ))}
        {[0.5, -0.5].map((part) => (
          <line
            key={part}
            className={s.mark}
            x1="0"
            x2="100"
            y1={yOf(range * part)}
            y2={yOf(range * part)}
          />
        ))}
        <line className={s.zero} x1="0" x2="100" y1="50" y2="50" />
        <polygon className={s.fill} points={`0,50 ${points.join(' ')} 100,50`} />
        <polyline className={s.curve} points={points.join(' ')} />
      </svg>
      {MARKS.filter((hz) => NAMED.has(hz)).map((hz) => (
        <span key={hz} className={s.markHz} style={{ left: `${xOf(hz)}%` }}>
          {hzText(hz)}
        </span>
      ))}
      {[0.5, -0.5].map((part) => (
        <span key={part} className={s.markDb} style={{ top: `${yOf(range * part)}%` }}>
          {part > 0 ? '+' : ''}
          {range * part} dB
        </span>
      ))}
      {onBand
        ? filters.map((f, i) => (
            <button
              key={i}
              type="button"
              className={s.dot}
              data-band={i}
              data-own-size="true" // the manager stretches a phone's buttons
              data-off={f.on ? undefined : 'true'}
              data-picked={picked === i ? 'true' : undefined}
              style={{ left: `${xOf(f.freq)}%`, top: `${yOf(hasGain(f.kind) ? f.gain : 0)}%` }}
              aria-label={`Band ${i + 1}: ${hzText(f.freq)} Hz${hasGain(f.kind) ? `, ${f.gain} dB` : ''}`}
              onFocus={() => onPick?.(i)}
              onPointerDown={(e) => {
                e.currentTarget.setPointerCapture(e.pointerId);
                onPick?.(i);
              }}
              onPointerMove={drag(i)}
              onDoubleClick={() => onBand(i, { gain: 0 })}
              onKeyDown={keys(i)}
              data-own-arrows
            >
              {i + 1}
            </button>
          ))
        : null}
    </div>
  );
}
