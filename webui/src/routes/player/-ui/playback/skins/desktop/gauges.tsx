/** what moves on the old window besides the monitor: clocks, notes, the song as blocks, the volume */

import {
  type KeyboardEvent,
  type PointerEvent,
  type RefObject,
  useEffect,
  useRef,
  useState,
} from 'react';

import type { SeekMark } from '../../seek-bar';

import { MAX_VOLUME } from '../../../../-engine/engine';
import { css, mix, type Rgba } from '../../../../-skins/color';
import { drawIcon } from '../../../../-skins/desktop/icons';
import { clockWords, litBars } from '../../../../-skins/desktop/text';
import { getEngine } from '../../use-player';
import s from './desktop.module.css';
import { dots, type Old, OldImage, useOld } from './parts';

export type DotPen = CanvasRenderingContext2D;

/**
 * a canvas with one dot for each of the old screen's, as big as what it's in.
 * ``paint`` runs when something here changes, and with ``moves`` for every
 * picture of the motor.
 */
export function useDots(
  paint: (g: DotPen, w: number, h: number, old: Old, dt: number) => void,
  moves: boolean,
): RefObject<HTMLCanvasElement | null> {
  const ref = useRef<HTMLCanvasElement>(null);
  const old = useOld();
  const now = useRef({ paint, old });
  now.current = { paint, old };
  const draw = useRef<(dt: number) => void>(() => undefined);
  const { motor, dot } = old;
  useEffect(() => {
    const el = ref.current;
    const g = el?.getContext('2d');
    const room = el?.parentElement;
    if (!el || !g || !room) return;
    const one = (dt: number) => {
      if (el.width && el.height) now.current.paint(g, el.width, el.height, now.current.old, dt);
    };
    draw.current = one;
    const size = () => {
      const style = getComputedStyle(room);
      const pad = (v: string) => Number.parseFloat(v) || 0;
      const w = Math.floor(
        (room.clientWidth - pad(style.paddingLeft) - pad(style.paddingRight)) / dot + 0.02,
      );
      const h = Math.floor(
        (room.clientHeight - pad(style.paddingTop) - pad(style.paddingBottom)) / dot + 0.02,
      );
      if (el.width === w && el.height === h) return;
      el.width = Math.max(1, w);
      el.height = Math.max(1, h);
      el.style.width = `${el.width * dot}px`;
      el.style.height = `${el.height * dot}px`;
      one(0);
    };
    const seen = new ResizeObserver(size);
    seen.observe(room);
    size();
    const stop = moves ? motor.add(one) : undefined;
    return () => {
      seen.disconnect();
      stop?.();
    };
  }, [motor, dot, moves]);
  useEffect(() => draw.current(0));
  return ref;
}

/** a number out of seven bars on black glass, the dark ones faintly there */
const BARS: Readonly<Record<string, string>> = {
  A: 'M1 0h7v2h-7z',
  B: 'M7 1h2v6h-2z',
  C: 'M7 8h2v6h-2z',
  D: 'M1 13h7v2h-7z',
  E: 'M0 8h2v6h-2z',
  F: 'M0 1h2v6h-2z',
  G: 'M1 7h7v1h-7z',
};

export function Digits({ text }: { text: string }) {
  let x = 0;
  const marks = text.split('').map((c, i) => {
    const at = x;
    x += c === ':' ? 5 : 11;
    if (c === ':')
      return <path key={i} transform={`translate(${at} 0)`} d="M1 4h2v2h-2zM1 9h2v2h-2z" />;
    const lit = litBars(c);
    return (
      <g key={i} transform={`translate(${at} 0)`}>
        {Object.entries(BARS).map(([bar, d]) => (
          <path key={bar} d={d} data-out={lit.includes(bar) ? undefined : 'true'} />
        ))}
      </g>
    );
  });
  return (
    <svg
      className={s.digits}
      viewBox={`0 0 ${x} 15`}
      style={{ width: dots(x), height: dots(15) }}
      aria-hidden="true"
    >
      {marks}
    </svg>
  );
}

/** how far it is, a few notes on their way to the speaker, and how long it takes */
export function Clocks({ at, duration }: { at: number; duration: number }) {
  const [left, setLeft] = useState(false);
  const known = duration > 0;
  const second = !known ? '-:--' : left ? `-${clockWords(duration - at)}` : clockWords(duration);
  return (
    <div className={s.clocks}>
      <span className={s.glass} role="img" aria-label={`Time played ${clockWords(at)}`}>
        <Digits text={clockWords(at)} />
      </span>
      <Notes />
      <button
        type="button"
        className={s.glass}
        aria-label={`${left ? 'Time left' : 'Length'} ${second}`}
        title={left ? 'Show how long it is' : 'Show how much is left'}
        onClick={() => setLeft((v) => !v)}
        data-nav
      >
        <Digits text={second} />
      </button>
    </div>
  );
}

/** from your server, note by note over to the speaker. they stand still when the music does */
function Notes() {
  const ref = useDots((g, w, h, { look, motor }) => {
    const { turned, pace } = motor.clock;
    const y = Math.round((h - 16) / 2);
    const end = w - 16;
    const ink = css(look.ink);
    g.clearRect(0, 0, w, h);
    drawIcon(g, 'server', 0, y, ink);
    drawIcon(g, 'speaker', end, y, ink);
    const way = end - 19;
    if (way < 20 || pace < 0.02) return;
    const n = Math.min(4, Math.max(2, Math.floor(way / 30)));
    for (let i = 0; i < n; i++) {
      const k = (turned * 0.42 + i / n) % 1;
      if (k < 0.06 || k > 0.95) continue;
      // up, over and down into the horn, whole dots only
      const hop = Math.round(Math.sin(k * Math.PI) * 9);
      drawIcon(g, 'note', Math.round(13 + way * k), h - 11 - hop, ink);
    }
    // a lamp on the box blinks when a note leaves
    if ((turned * 0.42 * n) % 1 < 0.25) {
      g.fillStyle = css(look.lamp);
      g.fillRect(9, y + 9, 2, 1);
    }
  }, true);
  return (
    <span className={s.notes} aria-hidden="true">
      <canvas ref={ref} />
    </span>
  );
}

const BLOCK = 5;
const HOT: Rgba = [240, 54, 30, 1];
const WARM: Rgba = [240, 216, 30, 1];
const COOL: Rgba = [30, 216, 58, 1];

/** the song as blocks. drag it, or point at a place to see its time */
export function BlockWave({
  wave,
  at,
  duration,
  marks,
  fade,
  onHold,
  onSeek,
}: {
  wave: readonly number[];
  /** seconds */
  at: number;
  duration: number;
  marks: readonly SeekMark[];
  /** where the next song starts to come in, 0 to 1 */
  fade: number | null;
  onHold: (seconds: number | null) => void;
  onSeek: (seconds: number) => void;
}) {
  const place = duration > 0 ? Math.min(1, Math.max(0, at / duration)) : 0;
  const [tip, setTip] = useState<number | null>(null);
  const held = useRef(false);
  const ref = useDots((g, w, h, { look, motor }) => {
    const cols = Math.floor(w / BLOCK);
    const rows = Math.floor(h / BLOCK);
    if (cols < 4 || rows < 1) return;
    const head = Math.min(cols - 1, Math.floor(place * cols));
    const from = fade === null ? cols : Math.floor(fade * cols);
    const faint = css(mix(look.paper, look.shade, 0.2));
    const played = css(look.played);
    const ahead = css(look.ahead);
    const going = css(mix(look.ahead, look.paper, 0.45));
    const loud = Math.max(motor.clock.left.at, motor.clock.right.at);
    const box = (c: number, r: number, colour: string) => {
      g.fillStyle = colour;
      g.fillRect(c * BLOCK, h - (r + 1) * BLOCK, BLOCK - 1, BLOCK - 1);
    };
    g.clearRect(0, 0, w, h);
    for (let c = 0; c < cols; c++) {
      // a song nobody has listened to yet is an even row
      const v = wave.length ? wave[Math.floor((c * wave.length) / cols)] : 0.45;
      const high = Math.min(rows, Math.max(1, Math.round(v * rows)));
      for (let r = 0; r < rows; r++) {
        // the row that's playing goes up and down with the sound
        if (c === head) {
          const up = r / rows;
          const lit = r < loud * rows + 0.5;
          box(c, r, css(!lit ? look.dark : up > 0.75 ? HOT : up > 0.5 ? WARM : COOL));
        } else box(c, r, r >= high ? faint : c < head ? played : c >= from ? going : ahead);
      }
    }
    g.fillStyle = css(look.paperInk);
    for (const m of duration > 0 ? marks : []) {
      const x = Math.min(w - 5, Math.floor((m.at / duration) * cols) * BLOCK);
      for (let i = 0; i < 3; i++) g.fillRect(x + i, i, 5 - 2 * i, 1);
    }
  }, true);

  const spot = (e: PointerEvent<HTMLDivElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    return Math.min(1, Math.max(0, (e.clientX - box.left) / Math.max(1, box.width))) * duration;
  };
  const near = tip === null ? null : marks.find((m) => Math.abs(m.at - tip) < duration * 0.012);
  return (
    <div
      className={s.wave}
      role="slider"
      tabIndex={0}
      aria-label="Seek"
      aria-valuemin={0}
      aria-valuemax={Math.round(duration)}
      aria-valuenow={Math.round(at)}
      aria-valuetext={`${clockWords(at)} of ${clockWords(duration)}`}
      data-nav
      onPointerDown={(e) => {
        if (e.button !== 0 || duration <= 0) return;
        e.currentTarget.setPointerCapture(e.pointerId);
        held.current = true;
        onHold(spot(e));
      }}
      onPointerMove={(e) => {
        if (duration <= 0) return;
        setTip(spot(e));
        if (held.current) onHold(spot(e));
      }}
      onPointerUp={(e) => {
        if (!held.current) return;
        held.current = false;
        onHold(null);
        onSeek(spot(e));
        if (e.pointerType !== 'mouse') setTip(null);
      }}
      onPointerCancel={() => {
        held.current = false;
        onHold(null);
        setTip(null);
      }}
      onPointerLeave={() => !held.current && setTip(null)}
    >
      <canvas ref={ref} />
      {tip === null ? null : (
        <span className={s.tip} style={{ left: `${(tip / duration) * 100}%` }}>
          {near ? `${clockWords(near.at)} ${near.label}` : clockWords(tip)}
        </span>
      )}
    </div>
  );
}

/** a rail with marks, the long one is where the sound is as it is */
export function VolumeRail({ volume, muted }: { volume: number; muted: boolean }) {
  const engine = getEngine();
  const shown = muted ? 0 : volume;
  const pct = Math.round(shown * 100);
  const held = useRef(false);
  const { dot } = useOld();
  const ref = useDots((g, w, _h, { look }) => {
    const way = w - 11;
    const box = (x: number, y: number, bw: number, bh: number, c: Rgba) => {
      g.fillStyle = css(c);
      g.fillRect(x, y, bw, bh);
    };
    g.clearRect(0, 0, w, 27);
    box(5, 9, way + 1, 4, look.shade);
    box(6, 10, way - 1, 2, look.dark);
    box(5, 13, way + 1, 1, look.light);
    const steps = Math.round(MAX_VOLUME * 10);
    for (let i = 0; i <= steps; i++)
      box(5 + Math.round((way * i) / steps), 22, 1, i === 10 ? 5 : 3, look.ink);
    const x = Math.round((way * shown) / MAX_VOLUME);
    box(x, 2, 11, 18, look.dark);
    box(x, 2, 10, 17, look.light);
    box(x + 1, 3, 9, 16, look.shade);
    box(x + 1, 3, 8, 15, look.face);
  }, false);
  const to = (e: PointerEvent<HTMLDivElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const edge = 5.5 * dot;
    const v = ((e.clientX - box.left - edge) / Math.max(1, box.width - 2 * edge)) * MAX_VOLUME;
    // it holds on to the long mark for a moment
    engine.setVolume(Math.abs(v - 1) < 0.03 ? 1 : Math.min(MAX_VOLUME, Math.max(0, v)));
  };
  return (
    <div className={s.volume}>
      <button
        type="button"
        className={s.mute}
        aria-label={muted ? 'Unmute' : 'Mute'}
        aria-pressed={muted}
        title={muted ? 'Unmute (m)' : 'Mute (m)'}
        onClick={() => engine.setMuted(!muted)}
        data-nav
      >
        <OldImage name="speaker" faint={muted} />
      </button>
      <div
        className={s.rail}
        role="slider"
        tabIndex={0}
        aria-label="Volume"
        aria-valuemin={0}
        aria-valuemax={MAX_VOLUME * 100}
        aria-valuenow={pct}
        aria-valuetext={`${pct}%`}
        data-volume="true"
        data-nav
        onPointerDown={(e) => {
          if (e.button !== 0) return;
          e.currentTarget.setPointerCapture(e.pointerId);
          held.current = true;
          to(e);
        }}
        onPointerMove={(e) => held.current && to(e)}
        onPointerUp={() => (held.current = false)}
        onPointerCancel={() => (held.current = false)}
        onWheel={(e) =>
          engine.setVolume(
            Math.min(MAX_VOLUME, Math.max(0, volume + (e.deltaY < 0 ? 0.05 : -0.05))),
          )
        }
      >
        <canvas ref={ref} />
      </div>
      <span className={s.percent} aria-hidden="true">
        {pct}%
      </span>
    </div>
  );
}

/** left and right on the volume rail turn it. true: that was for the rail */
export function volumeKey(e: KeyboardEvent | globalThis.KeyboardEvent, volume: number): boolean {
  const by = { ArrowLeft: -0.05, ArrowDown: -0.05, ArrowRight: 0.05, ArrowUp: 0.05 }[e.key];
  if (!by || !(e.target as HTMLElement | null)?.closest?.('[data-volume]')) return false;
  getEngine().setVolume(Math.min(MAX_VOLUME, Math.max(0, volume + by)));
  return true;
}

/** the lamps that say there is a signal, left and right */
export function Signal() {
  const ref = useDots((g, w, _h, { look, motor }) => {
    const n = Math.floor((w + 1) / 6);
    const out = css(look.shade);
    g.clearRect(0, 0, w, 14);
    [motor.clock.left.at, motor.clock.right.at].forEach((loud, row) => {
      for (let i = 0; i < n; i++) {
        const lit = i < loud * n + 0.3;
        g.fillStyle = !lit ? out : css(i > n * 0.8 ? HOT : i > n * 0.6 ? WARM : look.lamp);
        g.fillRect(i * 6, row * 8, 5, 6);
      }
    });
  }, true);
  return (
    <span className={s.signal} role="img" aria-label="How loud it is, left and right">
      <canvas ref={ref} />
    </span>
  );
}
