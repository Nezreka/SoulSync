/** the equalizer's own ten sliders, with the song's loudness beside each */

import { type KeyboardEvent, type PointerEvent, useMemo, useRef } from 'react';

import {
  applyEqPreset,
  curvePresetId,
  EQ_BANDS,
  EQ_PRESETS,
  eqName,
  formatBandFreq,
  playCurve,
  setEqEnabled,
  slideEqBand,
  slidersOf,
  useEqState,
} from '../../../../-engine/eq';
import { useEqCurves } from '../../../../-engine/eq-curves';
import { css } from '../../../../-skins/color';
import { TenLevels } from '../../../../-skins/rack/levels';
import { NextIcon, PrevIcon } from '../../../icons';
import { useWheel } from '../../knob';
import { Plate, RackKey, useRack } from './parts';
import s from './rack.module.css';
import { useSharp } from './sharp';

const MOST = 12;
/** this near the middle it stays there */
const CATCH = 0.8;
const half = (db: number) => Math.round(Math.max(-MOST, Math.min(MOST, db)) * 2) / 2 || 0;

function Band({ index, gain, on }: { index: number; gain: number; on: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const slot = useRef<HTMLSpanElement>(null);
  const hz = formatBandFreq(EQ_BANDS[index]);
  const to = (db: number) => {
    const v = half(db);
    if (v !== gain || !on) slideEqBand(index, v);
  };
  useWheel(ref, (by) => to(gain + by / 2));
  const pull = (e: PointerEvent) => {
    const box = slot.current?.getBoundingClientRect();
    if (!box?.height) return;
    const db = (0.5 - (e.clientY - box.top) / box.height) * 2 * MOST;
    to(Math.abs(db) < CATCH ? 0 : db);
  };
  const keys = (e: KeyboardEvent) => {
    const by = { ArrowUp: 0.5, ArrowRight: 0.5, ArrowDown: -0.5, ArrowLeft: -0.5 }[e.key];
    if (!by || e.altKey || e.ctrlKey || e.metaKey) return;
    e.preventDefault();
    e.stopPropagation();
    to(gain + by);
  };
  return (
    <div
      ref={ref}
      className={s.band}
      role="slider"
      tabIndex={0}
      aria-label={`${hz} Hz`}
      aria-orientation="vertical"
      aria-valuemin={-MOST}
      aria-valuemax={MOST}
      aria-valuenow={gain}
      aria-valuetext={`${gain > 0 ? '+' : ''}${gain} dB`}
      title={`${gain > 0 ? '+' : ''}${gain} dB`}
      data-nav
      data-own-arrows="sideways"
      onKeyDown={keys}
      onPointerDown={(e) => {
        if (e.button) return;
        e.preventDefault();
        e.currentTarget.focus({ preventScroll: true });
        e.currentTarget.setPointerCapture?.(e.pointerId);
        pull(e);
      }}
      onPointerMove={(e) => e.currentTarget.hasPointerCapture?.(e.pointerId) && pull(e)}
      onDoubleClick={() => to(0)}
    >
      <span className={s.slot} ref={slot}>
        <span
          className={s.slide}
          data-on={on ? 'true' : undefined}
          style={{ top: `${50 - (gain / MOST) * 50}%` }}
        />
      </span>
      <span className={s.print} aria-hidden="true">
        {hz}
      </span>
    </div>
  );
}

/** ten rows of lamps, all on one canvas over the sliders */
function Lamps() {
  const { look, motor, shape } = useRack();
  const levels = useMemo(() => new TenLevels(), []);
  const ref = useSharp((g, w, h, dt) => {
    levels.step(motor.clock.bands, motor.playing, dt);
    const { u } = shape;
    const wide = w / 10;
    const lamp = Math.min(wide * 0.17, 12 * u);
    const beside = wide * 0.42 + Math.min(wide * 0.32, 22 * u);
    const step = 5 * u;
    const n = Math.max(4, Math.floor(h / step));
    const [out, on, hot] = [css(look.glass, 0.55), css(look.glow), css(look.warn)];
    g.clearRect(0, 0, w, h);
    for (let i = 0; i < 10; i++)
      for (let k = 0; k < n; k++) {
        g.fillStyle = k >= levels.at[i] * n ? out : k > n * 0.82 ? hot : on;
        g.fillRect(i * wide + beside, h - (k + 1) * step, lamp, 3.6 * u);
      }
  });
  return <canvas ref={ref} className={s.lamps} aria-hidden="true" />;
}

export function Equalizer() {
  const { p } = useRack();
  const { profiles, device } = useEqState();
  const profile = profiles[device];
  const { curves } = useEqCurves();
  const gains = slidersOf(profile);
  const on = profile.enabled;
  // the presets and your own curves, one after the other
  const step = (by: number) => {
    const all = [
      ...EQ_PRESETS.filter((x) => x.group === 'General').map((x) => ({
        id: x.id,
        play: () => applyEqPreset(x.id),
      })),
      ...curves.map((c) => ({ id: curvePresetId(c.id), play: () => playCurve(c) })),
    ];
    const now = all.findIndex((x) => x.id === profile.presetId);
    all[(Math.max(now, by > 0 ? -1 : 0) + by + all.length) % all.length].play();
    setEqEnabled(true);
  };
  return (
    <Plate name="Equalizer" className={s.eq}>
      <div className={s.bands}>
        {gains.map((gain, i) => (
          <Band key={i} index={i} gain={gain} on={on} />
        ))}
        <Lamps />
      </div>
      <div className={s.low}>
        <RackKey label="Equalizer" lamp={on} pressed={on} onClick={() => setEqEnabled(!on)}>
          EQ
        </RackKey>
        <RackKey label="Sound before" onClick={() => step(-1)}>
          <PrevIcon />
        </RackKey>
        <span className={`${s.well} ${s.sound}`} role="status">
          {on ? eqName(profile) : 'Off'}
        </span>
        <RackKey label="Next sound" onClick={() => step(1)}>
          <NextIcon />
        </RackKey>
        <RackKey label="Everything about the sound" onClick={p.onEq}>
          MORE
        </RackKey>
      </div>
    </Plate>
  );
}
