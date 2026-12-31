/**
 * the middle of a skin: a turntable, a tape, two needles. it turns with the
 * music and stands still, costing nothing, when that stops. what's on it can
 * be used: put the needle somewhere else, wind a reel, turn the dial.
 */

import { useEffect, useRef, type PointerEvent } from 'react';

import type { PlayerState } from '../../../-engine/engine';
import type { Look } from '../../../-skins/look';

import { Clock, type Handle, Keep, type Scene } from '../../../-skins/scene';
import { DRAWN } from '../../../-skins/stages';
import { getEngine } from '../use-player';
import s from './skins.module.css';

interface Holding {
  handle: Handle;
  /** the place it's at. null: the arm beside the record */
  at: number | null;
  moved: boolean;
  /** it was playing when it was taken */
  played: boolean;
  x: number;
  y: number;
}

/** a hand shakes this much, in pixels, without meaning anything */
const STEADY = 4;
/** a sharper picture than this costs more than an eye gets out of it */
const SHARPEST = 2;

const NAMES: Record<string, string> = {
  polaroid: 'An instant photo',
  vinyl: 'A turntable',
  cassette: 'A cassette',
  reel: 'A tape machine',
  disc: 'A disc',
  meters: 'Two level meters',
  tuner: 'A radio dial',
  orbit: 'The cover, the song around it',
  type: 'The title',
  globe: 'A snow globe',
};

export function SkinStage({
  state,
  look,
  art,
  artist,
  wave,
  still,
  onHold,
}: {
  state: PlayerState;
  look: Look;
  art: HTMLImageElement | null;
  artist: string;
  wave: readonly number[];
  /** less motion was asked for: a still picture */
  still: boolean;
  /** the second a hand holds the song at, null when it lets go */
  onHold: (seconds: number | null) => void;
}) {
  const engine = getEngine();
  const canvas = useRef<HTMLCanvasElement>(null);
  const clock = useRef<Clock>(null);
  clock.current ??= new Clock();
  const keep = useRef<Keep>(null);
  keep.current ??= new Keep();
  const hold = useRef<Holding | null>(null);
  const lean = useRef({ x: 0, y: 0 });
  const wake = useRef<() => void>(() => undefined);
  const stage = DRAWN[look.skin.stage] ?? DRAWN.cover;

  const now = useRef({ state, look, art, artist, wave, still, stage });
  now.current = { state, look, art, artist, wave, still, stage };

  const scene = (): Scene => {
    const { state: st, ...rest } = now.current;
    const held = hold.current;
    const place = st.duration > 0 ? st.position / st.duration : 0;
    return {
      look: rest.look,
      art: rest.art,
      artist: rest.artist,
      wave: rest.wave,
      title: st.item?.title ?? '',
      playing: st.status === 'playing' || st.status === 'buffering',
      at: Math.min(1, Math.max(0, held?.at ?? place)),
      off: !!held && held.at === null,
      held: !!held,
      duration: st.duration,
      live: !rest.still,
      lean: lean.current,
    };
  };

  // the pictures: one after the other while something moves, then none
  useEffect(() => {
    const el = canvas.current;
    const g = el?.getContext('2d');
    if (!el || !g) return;
    const time = clock.current!;
    const kept = keep.current!;
    let frame = 0;
    let last = 0;
    let w = 0;
    let h = 0;
    const size = () => {
      const box = el.getBoundingClientRect();
      const scale = Math.min(SHARPEST, window.devicePixelRatio || 1);
      if (box.width === w && box.height === h && scale === kept.scale) return;
      w = box.width;
      h = box.height;
      kept.scale = scale;
      el.width = Math.max(1, Math.round(w * scale));
      el.height = Math.max(1, Math.round(h * scale));
    };
    const draw = (at: number) => {
      frame = 0;
      const one = scene();
      const on = now.current.stage;
      const dt = last ? Math.min(0.1, Math.max(0.001, (at - last) / 1000)) : 0.016;
      last = at;
      if (one.live) {
        const loud = one.wave.length
          ? one.wave[Math.min(one.wave.length - 1, Math.floor(one.at * one.wave.length))]
          : 0.5;
        time.step(one.playing, dt, one.playing ? engine.levels() : null, loud);
        if (on.hears) time.listen(engine.analyser());
      } else time.dt = 0;
      g.setTransform(kept.scale, 0, 0, kept.scale, 0, 0);
      g.clearRect(0, 0, w, h);
      const more = w > 1 && h > 1 && on.paint(g, w, h, one, time, kept);
      if (one.live && (one.playing || more || on.alive || one.held || !time.atRest)) next();
      else last = 0;
    };
    const next = () => {
      frame ||= requestAnimationFrame(draw);
    };
    wake.current = next;
    const seen = new ResizeObserver(() => {
      size();
      next();
    });
    seen.observe(el);
    size();
    next();
    const follow = (e: globalThis.PointerEvent) => {
      lean.current = {
        x: (e.clientX / window.innerWidth) * 2 - 1,
        y: (e.clientY / window.innerHeight) * 2 - 1,
      };
      next();
    };
    window.addEventListener('pointermove', follow, { passive: true });
    return () => {
      cancelAnimationFrame(frame);
      frame = -1;
      seen.disconnect();
      window.removeEventListener('pointermove', follow);
      wake.current = () => undefined;
    };
    // everything it draws is read from the refs, so it's set up once
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [engine]);

  // a song, a skin or a place that changed while nothing moves
  useEffect(() => wake.current());

  const spot = (e: PointerEvent<HTMLCanvasElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    return { x: e.clientX - box.left, y: e.clientY - box.top, w: box.width, h: box.height };
  };
  const reach = (e: PointerEvent<HTMLCanvasElement>) => {
    const p = spot(e);
    const one = scene();
    return stage.grab?.(p.x, p.y, p.w, p.h, one, keep.current!, one.at) ?? null;
  };

  const down = (e: PointerEvent<HTMLCanvasElement>) => {
    if (e.button !== 0) return;
    const handle = reach(e);
    if (!handle || state.duration <= 0) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    const p = spot(e);
    const { playing, at } = scene();
    const points = handle.kind === 'dial' || handle.kind === 'ring';
    // lifting the arm stops the music, as it does on a real one
    if (handle.kind === 'arm' && playing) engine.pause();
    hold.current = {
      handle,
      at: points ? handle.move(p.x, p.y) : handle.kind === 'arm' && !playing ? null : at,
      moved: points,
      played: playing,
      x: p.x,
      y: p.y,
    };
    e.currentTarget.style.cursor = 'grabbing';
    if (hold.current.at !== null) onHold(hold.current.at * state.duration);
    wake.current();
  };

  const move = (e: PointerEvent<HTMLCanvasElement>) => {
    const held = hold.current;
    const p = spot(e);
    if (!held) {
      e.currentTarget.style.cursor = reach(e) ? 'grab' : stage.deck ? 'pointer' : '';
      stage.brush?.(e.movementX, e.movementY, p.w, keep.current!);
      return;
    }
    if (!held.moved && Math.hypot(p.x - held.x, p.y - held.y) < STEADY) return;
    held.moved = true;
    held.at = held.handle.move(p.x, p.y);
    onHold(held.at === null ? null : held.at * state.duration);
    wake.current();
  };

  const up = (e: PointerEvent<HTMLCanvasElement>) => {
    const held = hold.current;
    if (!held) {
      if (e.type === 'pointerup' && e.button === 0 && stage.deck) engine.toggle();
      return;
    }
    hold.current = null;
    onHold(null);
    e.currentTarget.style.cursor = '';
    wake.current();
    const arm = held.handle.kind === 'arm';
    if (e.type !== 'pointerup') {
      // taken away by the system: as if it never happened
      if (arm && held.played) engine.resume();
      return;
    }
    if (!held.moved) {
      // only touched: a switch
      if (arm && !held.played) engine.resume();
      else if (!arm && stage.deck) engine.toggle();
      return;
    }
    if (held.at === null) return;
    engine.seek(held.at * state.duration);
    if (arm) engine.resume();
  };

  return (
    <canvas
      ref={canvas}
      className={s.stage}
      role="img"
      aria-label={NAMES[look.skin.stage] ?? 'The cover'}
      data-hands={stage.grab ? 'true' : undefined}
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={up}
      onPointerCancel={up}
    />
  );
}
