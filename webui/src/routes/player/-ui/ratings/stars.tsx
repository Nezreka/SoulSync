/**
 * half stars. Stars draws them; StarPicker sets them: point at a star's
 * left half for a half, its right half for the whole star, click to keep.
 * clicking the rating you already gave takes it back. keys: arrows move a
 * half star, Home and End go to the ends, Delete clears.
 */

import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';

import r from './ratings.module.css';

const STAR = 'M12 2.6l2.9 6.1 6.6.8-4.9 4.6 1.3 6.6L12 17.4l-5.9 3.3 1.3-6.6-4.9-4.6 6.6-.8z';

function Star({ fill, size }: { fill: number; size: number }) {
  return (
    <span className={r.star} style={{ width: size, height: size }} aria-hidden="true">
      <svg viewBox="0 0 24 24" width={size} height={size} className={r.starOff}>
        <path d={STAR} />
      </svg>
      {fill > 0 ? (
        <span className={r.starFill} style={{ width: `${fill * 100}%` }}>
          <svg viewBox="0 0 24 24" width={size} height={size} className={r.starOn}>
            <path d={STAR} />
          </svg>
        </span>
      ) : null}
    </span>
  );
}

/** stars as words, for screen readers and titles */
export function starsLabel(v: number | null | undefined): string {
  if (!v) return 'Not rated';
  return `${v} star${v === 1 ? '' : 's'}`;
}

export function Stars({
  value,
  size = 14,
  className,
}: {
  value: number | null | undefined;
  size?: number;
  className?: string;
}) {
  const v = value ?? 0;
  return (
    <span
      className={`${r.stars}${className ? ` ${className}` : ''}`}
      role="img"
      aria-label={starsLabel(value)}
    >
      {[0, 1, 2, 3, 4].map((i) => (
        <Star key={i} fill={Math.max(0, Math.min(1, v - i))} size={size} />
      ))}
    </span>
  );
}

/** where on the row the pointer is, as half stars (0.5 to 5) */
export function pointToStars(x: number, width: number): number {
  if (width <= 0) return 0.5;
  const half = Math.ceil((Math.max(0, Math.min(width, x)) / width) * 10);
  return Math.max(1, Math.min(10, half)) / 2;
}

export function StarPicker({
  value,
  onChange,
  size = 26,
  label = 'Your rating',
  disabled,
}: {
  value: number | null;
  onChange: (stars: number | null) => void;
  size?: number;
  label?: string;
  disabled?: boolean;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [hover, setHover] = useState<number | null>(null);
  // keys move from the last value set, not the last one drawn: two quick
  // presses (a remote held down) would otherwise both start from the old one
  const last = useRef(value);
  useEffect(() => {
    last.current = value;
  }, [value]);
  const shown = hover ?? value ?? 0;
  const at = (e: PointerEvent<HTMLDivElement>) => {
    const box = ref.current?.getBoundingClientRect();
    return box ? pointToStars(e.clientX - box.left, box.width) : 0.5;
  };
  const pick = (v: number | null) => {
    if (disabled) return;
    onChange(v && v === value ? null : v);
  };
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (disabled) return;
    const now = last.current ?? 0;
    let next: number | null | undefined;
    // left and right only: up and down move on (a remote's d-pad)
    if (e.key === 'ArrowRight') next = Math.min(5, now + 0.5);
    else if (e.key === 'ArrowLeft') next = now <= 0.5 ? null : now - 0.5;
    else if (e.key === 'Home') next = 0.5;
    else if (e.key === 'End') next = 5;
    else if (e.key === 'Delete' || e.key === 'Backspace' || e.key === '0') next = null;
    if (next === undefined) return;
    e.preventDefault();
    e.stopPropagation();
    last.current = next;
    onChange(next);
  };
  return (
    <div
      ref={ref}
      className={r.picker}
      role="slider"
      tabIndex={disabled ? -1 : 0}
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={5}
      aria-valuenow={value ?? 0}
      aria-valuetext={starsLabel(value)}
      aria-disabled={disabled || undefined}
      data-preview={hover !== null ? 'true' : undefined}
      onPointerMove={(e) => !disabled && e.pointerType !== 'touch' && setHover(at(e))}
      onPointerLeave={() => setHover(null)}
      onClick={(e) => {
        const box = ref.current?.getBoundingClientRect();
        pick(box ? pointToStars(e.clientX - box.left, box.width) : 0.5);
        setHover(null);
      }}
      onKeyDown={onKey}
      title={value ? `${starsLabel(value)}. Click it again to clear.` : label}
      data-nav
    >
      {[0, 1, 2, 3, 4].map((i) => (
        <Star key={i} fill={Math.max(0, Math.min(1, shown - i))} size={size} />
      ))}
    </div>
  );
}
