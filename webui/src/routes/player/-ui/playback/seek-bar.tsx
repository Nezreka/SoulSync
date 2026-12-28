/**
 * the seek bar, for the transport bar and the video player alike: what's
 * played and buffered, chapter marks, the time (and chapter, with its
 * picture) under the pointer, drag to scrub (the position only moves when
 * you let go), and the arrow keys as a slider (5 seconds, page up/down a
 * minute). marks (moments someone noted) sit on it as pins: near one, the
 * hint reads its note; let go on one and it lands right on it. skip markers
 * (intro, recap, credits) are quiet bands on the rail, named in the hint.
 */

import {
  type CSSProperties,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
} from 'react';

import type { Marker } from '../../-engine/timeline';
import type { Chapter } from '../../-engine/types';

import { chapterAt, clock, markerAt } from '../../-engine/timeline';
import { AnimatedEmoji } from '../social/animated-emoji';
import { reaction } from '../social/reactions';
import s from './playback.module.css';

export interface SeekMark {
  id: number;
  at: number;
  /** the note, maybe empty */
  label: string;
  /** whose: a name, or 'You' */
  who: string;
  mine: boolean;
}

/** a pin within this share of the bar counts as under the pointer */
const PIN_REACH = 0.012;

export interface SeekPeak {
  at: number;
  emoji: string;
  count: number;
}

/** how the large bar is drawn. a skin picks one */
export type SeekShape = 'wave' | 'line' | 'dots' | 'ticks';
const DOTS = 40;
const TICKS = 60;

/** the ridge's drawing box: 1000 wide, 100 high, stretched to the bar */
const RIDGE_W = 1000;
const RIDGE_H = 100;

/** a soft blur, so a few reactions read as a hill rather than a spike */
function smooth(values: readonly number[]): number[] {
  const k = [1, 4, 6, 4, 1];
  let out = values.slice();
  for (let pass = 0; pass < 2; pass++) {
    const prev = out;
    out = prev.map((_, i) => {
      let sum = 0;
      let w = 0;
      for (let j = -2; j <= 2; j++) {
        const v = prev[i + j];
        if (v === undefined) continue;
        sum += v * k[j + 2];
        w += k[j + 2];
      }
      return w ? sum / w : 0;
    });
  }
  return out;
}

/**
 * the heat line as an area: a smooth curve through each slice's middle
 * (catmull-rom as cubic beziers), closed along the bottom. null: no heat
 */
export function ridgePath(heat: readonly number[]): { area: string; line: string } | null {
  if (heat.length < 2 || !heat.some((v) => v > 0)) return null;
  const soft = smooth(heat);
  const top = Math.max(...soft);
  if (top <= 0) return null;
  const n = soft.length;
  const pts = soft.map((v, i) => [((i + 0.5) / n) * RIDGE_W, RIDGE_H - (v / top) * RIDGE_H * 0.92]);
  const all = [[0, RIDGE_H], ...pts, [RIDGE_W, RIDGE_H]];
  const f = (x: number) => Math.round(x * 10) / 10;
  let line = `M${f(all[0][0])},${f(all[0][1])}`;
  for (let i = 0; i < all.length - 1; i++) {
    const p0 = all[Math.max(0, i - 1)];
    const p1 = all[i];
    const p2 = all[i + 1];
    const p3 = all[Math.min(all.length - 1, i + 2)];
    const c1 = [p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6];
    const c2 = [p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6];
    line += ` C${f(c1[0])},${f(Math.min(RIDGE_H, c1[1]))} ${f(c2[0])},${f(Math.min(RIDGE_H, c2[1]))} ${f(p2[0])},${f(p2[1])}`;
  }
  return { area: `${line} Z`, line };
}

export function SeekBar({
  position,
  duration,
  buffered = 0,
  chapters = [],
  onSeek,
  size = 'small',
  marks = [],
  spans = [],
  heat,
  peaks = [],
  waveform,
  mixOutAt,
  mixFadeSec,
  mixLabel,
  wavy,
  shape = 'wave',
}: {
  position: number;
  duration: number;
  buffered?: number;
  chapters?: readonly Chapter[];
  onSeek: (seconds: number) => void;
  size?: 'small' | 'large';
  marks?: readonly SeekMark[];
  /** skip markers, drawn as bands */
  spans?: readonly Marker[];
  /** where people reacted, 0 to 1 in even slices: a ridge over the bar */
  heat?: readonly number[] | null;
  /** the moments people reacted to most: an emoji to jump to */
  peaks?: readonly SeekPeak[];
  /** normalized 0..255 waveform bars (rendered on the large Now Playing seek bar) */
  waveform?: readonly number[] | null;
  /** AutoMix transition mix-out timestamp in seconds */
  mixOutAt?: number | null;
  /** AutoMix transition overlap length in seconds */
  mixFadeSec?: number | null;
  /** human label shown when hovering the mix point (e.g. "DJ mix · 8 beats · 124 BPM") */
  mixLabel?: string | null;
  /** the watched part ripples while this is true (the app's wavy timeline);
   * false lays it flat (pause), as do hover and drag so the exact spot reads.
   * left out: no wave at all */
  wavy?: boolean;
  shape?: SeekShape;
}) {
  const track = useRef<HTMLDivElement>(null);
  // an id fit for url(#...): react's own has characters a url can't hold
  const gradient = `heat-${useId().replace(/[^\w-]/g, '')}`;
  const ridge = useMemo(() => (heat ? ridgePath(heat) : null), [heat]);
  const waveBars = useMemo(() => {
    if (size !== 'large' || !waveform || waveform.length < 4 || shape === 'line') return null;
    const target = shape === 'dots' ? DOTS : 96;
    const out: number[] = [];
    for (let i = 0; i < target; i++) {
      const lo = Math.floor((i * waveform.length) / target);
      const hi = Math.max(lo + 1, Math.floor(((i + 1) * waveform.length) / target));
      let peak = 0;
      for (let j = lo; j < hi && j < waveform.length; j++) {
        if (waveform[j] > peak) peak = waveform[j];
      }
      out.push(Math.max(0.1, Math.min(1, peak / 255)));
    }
    return out;
  }, [size, waveform, shape]);
  const [hover, setHover] = useState<number | null>(null);
  const [drag, setDrag] = useState<number | null>(null);
  const known = duration > 0;
  const drawn = size === 'large' && (shape === 'dots' || shape === 'ticks') ? shape : null;
  const hasMixPoint =
    known &&
    typeof mixOutAt === 'number' &&
    Number.isFinite(mixOutAt) &&
    mixOutAt > 0 &&
    mixOutAt < duration;
  const shown = drag ?? position;
  const pct = (t: number) =>
    known ? `${Math.min(100, Math.max(0, (t / duration) * 100))}%` : '0%';

  const timeAt = (clientX: number) => {
    const box = track.current?.getBoundingClientRect();
    if (!box || !known) return 0;
    return Math.min(duration, Math.max(0, ((clientX - box.left) / box.width) * duration));
  };

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (!known) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    setDrag(timeAt(e.clientX));
  };
  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    const t = timeAt(e.clientX);
    setHover(t);
    if (drag !== null) setDrag(t);
  };
  const pinNear = (t: number | null) => {
    if (t === null || !known || !marks.length) return null;
    let best: SeekMark | null = null;
    for (const m of marks) {
      const d = Math.abs(m.at - t) / duration;
      if (d <= PIN_REACH && (!best || d < Math.abs(best.at - t) / duration)) best = m;
    }
    return best;
  };
  const onPointerUp = (e: PointerEvent<HTMLDivElement>) => {
    if (drag === null) return;
    const t = timeAt(e.clientX);
    onSeek(pinNear(t)?.at ?? t);
    setDrag(null);
  };

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = { ArrowLeft: -5, ArrowRight: 5, PageDown: -60, PageUp: 60 }[e.key];
    if (step !== undefined) onSeek(position + step);
    else if (e.key === 'Home') onSeek(0);
    else if (e.key === 'End' && known) onSeek(duration - 1);
    else return;
    e.preventDefault();
    e.stopPropagation();
  };

  const hint = hover ?? drag;
  const hintChapter = hint !== null && chapters.length ? chapters[chapterAt(chapters, hint)] : null;
  const hintPin = pinNear(hint);
  const hintNearMix =
    hasMixPoint &&
    hint !== null &&
    Math.abs((mixOutAt as number) - hint) / duration <= PIN_REACH * 1.6;
  const hintSpan = hint !== null && spans.length ? markerAt(spans, hint) : null;
  const SPAN_NAMES: Record<string, string> = {
    intro: 'Intro',
    recap: 'Recap',
    credits: 'Credits',
    preview: 'Preview',
  };

  return (
    <div className={s.seek} data-size={size}>
      <span className={s.seekTime}>{clock(shown)}</span>
      <div
        ref={track}
        className={s.seekTrack}
        role="slider"
        tabIndex={0}
        aria-label="Seek"
        aria-valuemin={0}
        aria-valuemax={Math.round(duration) || 0}
        aria-valuenow={Math.round(shown)}
        aria-valuetext={`${clock(shown)} of ${clock(duration)}`}
        data-dragging={drag !== null ? 'true' : undefined}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerLeave={() => setHover(null)}
        onKeyDown={onKeyDown}
        data-nav
      >
        <span className={s.seekRail} data-waveform={waveBars || drawn ? 'true' : undefined}>
          {drawn === 'dots' ? (
            <span className={s.seekDots} aria-hidden="true">
              {Array.from({ length: DOTS }, (_, i) => (
                <i
                  key={i}
                  data-on={known && (i + 0.5) / DOTS <= shown / duration ? 'true' : undefined}
                  style={{ '--dot': 0.35 + 0.5 * (waveBars?.[i] ?? 0.4) } as CSSProperties}
                />
              ))}
            </span>
          ) : drawn === 'ticks' ? (
            <span className={s.seekTicks} aria-hidden="true">
              {Array.from({ length: TICKS + 1 }, (_, i) => (
                <i
                  key={i}
                  data-tall={i % 10 === 0 ? 'full' : i % 5 === 0 ? 'half' : undefined}
                  data-on={known && i / TICKS <= shown / duration ? 'true' : undefined}
                />
              ))}
            </span>
          ) : waveBars ? (
            <svg
              className={s.seekWaveform}
              viewBox={`0 0 ${waveBars.length * 4} 32`}
              preserveAspectRatio="none"
              aria-hidden="true"
            >
              {waveBars.map((amp, i) => {
                const h = Math.max(3, Math.round(amp * 28));
                const y = (32 - h) / 2;
                const barTime = known ? ((i + 0.5) / waveBars.length) * duration : 0;
                const played = known && barTime <= shown;
                const inMix =
                  hasMixPoint &&
                  typeof mixFadeSec === 'number' &&
                  mixFadeSec > 0 &&
                  barTime >= (mixOutAt as number) &&
                  barTime <= (mixOutAt as number) + mixFadeSec;
                return (
                  <rect
                    key={i}
                    x={i * 4 + 0.7}
                    y={y}
                    width={2.6}
                    height={h}
                    rx={1.3}
                    className={played ? s.seekWavePlayed : inMix ? s.seekWaveMix : s.seekWaveIdle}
                  />
                );
              })}
            </svg>
          ) : (
            <>
              <span className={s.seekBuffered} style={{ width: pct(buffered) }} />
              <span className={s.seekPlayed} style={{ width: pct(shown) }} />
            </>
          )}
          {hasMixPoint && typeof mixFadeSec === 'number' && mixFadeSec > 0 ? (
            <span
              className={s.seekMixZone}
              style={{
                left: pct(mixOutAt as number),
                width: `${Math.max(0.5, (Math.min(mixFadeSec, duration - (mixOutAt as number)) / duration) * 100)}%`,
              }}
              aria-hidden="true"
            />
          ) : null}
          {hasMixPoint ? (
            <span
              className={s.seekMixPin}
              data-mix-point="true"
              style={{ left: pct(mixOutAt as number) }}
              title={mixLabel ?? 'AutoMix transition point'}
              aria-hidden="true"
            />
          ) : null}
          {known
            ? spans
                .filter((m) => m.kind !== 'commercial')
                .map((m) => (
                  <span
                    key={`${m.kind}:${m.start}`}
                    className={s.seekSpan}
                    data-kind={m.kind}
                    style={{
                      left: pct(m.start),
                      width: `${Math.max(0.2, ((Math.min(m.end, duration) - m.start) / duration) * 100)}%`,
                    }}
                  />
                ))
            : null}
          {known
            ? chapters
                .slice(1)
                .map((c) => (
                  <span key={c.start} className={s.seekMark} style={{ left: pct(c.start) }} />
                ))
            : null}
        </span>
        {wavy !== undefined && known ? (
          <span
            className={s.seekWave}
            data-on={wavy && drag === null ? 'true' : undefined}
            style={{ width: pct(shown) }}
            aria-hidden
          />
        ) : null}
        {known
          ? marks.map((m) => (
              <span
                key={m.id}
                className={s.seekPin}
                data-mine={m.mine ? 'true' : undefined}
                data-on={hintPin?.id === m.id ? 'true' : undefined}
                style={{ left: pct(m.at) }}
                aria-hidden="true"
              />
            ))
          : null}
        {known && ridge ? (
          <svg
            className={s.heat}
            viewBox={`0 0 ${RIDGE_W} ${RIDGE_H}`}
            preserveAspectRatio="none"
            aria-hidden="true"
          >
            <defs>
              <linearGradient id={gradient} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0" className={s.heatTop} />
                <stop offset="1" className={s.heatBottom} />
              </linearGradient>
            </defs>
            <path d={ridge.area} fill={`url(#${gradient})`} />
            <path d={ridge.line} className={s.heatLine} vectorEffect="non-scaling-stroke" />
          </svg>
        ) : null}
        {known
          ? peaks
              .filter((p) => reaction(p.emoji) && p.at <= duration)
              .map((p) => <PeakButton key={p.at} peak={p} left={pct(p.at)} onSeek={onSeek} />)
          : null}
        <span
          className={s.seekKnob}
          data-shape={size === 'large' && shape !== 'wave' ? shape : undefined}
          style={{ left: pct(shown) }}
        />
        {hint !== null && known ? (
          <span
            className={s.seekHint}
            data-pin={hintPin ? 'true' : undefined}
            style={{ left: pct(hintPin?.at ?? hint) }}
          >
            {hintPin ? (
              <span className={s.seekHintPin}>
                <span className={s.seekHintWho}>{hintPin.who}</span>
                {hintPin.label ? <span>{hintPin.label}</span> : null}
              </span>
            ) : hintNearMix && mixLabel ? (
              <span className={s.seekHintChapter}>{mixLabel}</span>
            ) : hintSpan && SPAN_NAMES[hintSpan.kind] ? (
              <span className={s.seekHintChapter}>{SPAN_NAMES[hintSpan.kind]}</span>
            ) : hintChapter?.title ? (
              <>
                {hintChapter.thumb ? (
                  <span className={s.seekHintArt}>
                    <img src={hintChapter.thumb} alt="" decoding="async" />
                  </span>
                ) : null}
                <span className={s.seekHintChapter}>{hintChapter.title}</span>
              </>
            ) : null}
            {clock(hintPin?.at ?? hint)}
          </span>
        ) : null}
      </div>
      <span className={s.seekTime}>{known ? clock(duration) : '--:--'}</span>
    </div>
  );
}

/** a peak's emoji over the ridge: it plays under the pointer, a click jumps there */
function PeakButton({
  peak,
  left,
  onSeek,
}: {
  peak: SeekPeak;
  left: string;
  onSeek: (seconds: number) => void;
}) {
  const [hover, setHover] = useState(false);
  return (
    <button
      type="button"
      className={s.peak}
      style={{ left }}
      aria-label={`Jump to ${clock(peak.at)}, where ${peak.count} reactions are`}
      title={`${peak.count} reactions · ${clock(peak.at)}`}
      tabIndex={-1}
      onPointerEnter={() => setHover(true)}
      onPointerLeave={() => setHover(false)}
      onPointerDown={(e) => e.stopPropagation()}
      onPointerUp={(e) => e.stopPropagation()}
      onClick={(e) => {
        e.stopPropagation();
        onSeek(peak.at);
      }}
    >
      <AnimatedEmoji id={peak.emoji} size={22} play="still" active={hover} />
    </button>
  );
}
