/** the disc deck: the cover goes round behind its window, and a display says what plays */

import { type PointerEvent, type ReactNode, useEffect, useRef, useState } from 'react';

import type { Choice } from '../choices';

import { LONG_FORM } from '../../../../-engine/types';
import { activeLine, type LyricLine } from '../../../../-lib/lyrics';
import { css } from '../../../../-skins/color';
import { clockWords } from '../../../../-skins/desktop/text';
import { blank } from '../../../../-skins/look';
import { cover as paintCover } from '../../../../-skins/pen';
import { NextIcon, PauseIcon, PlayIcon, PrevIcon, ShuffleIcon } from '../../../icons';
import { sleepLeft, SPEEDS } from '../../controls';
import {
  BackSecondsIcon,
  EndlessIcon,
  ForwardSecondsIcon,
  LyricsIcon,
  RepeatIcon,
  RepeatOneIcon,
} from '../../icons';
import { repeatLabel } from '../../repeat-button';
import { getEngine } from '../../use-player';
import { Digits, useDots } from '../desktop/gauges';
import { Plate, RackKey, Run, useRack } from './parts';
import s from './rack.module.css';

export interface DeckKeys {
  liked: boolean;
  /** null: it can't be liked here */
  onLike: (() => void) | null;
  /** the song's words with their times */
  lines: readonly LyricLine[];
  /** has it words at all */
  sung: boolean;
  onQueue: () => void;
  onWords: () => void;
  onMenu: (choice: Choice['key']) => void;
}

const DEGREES = 80;

/** the cover as the disc, going round behind smoked glass */
function DiscWindow() {
  const { p, motor, shape } = useRack();
  const ref = useRef<HTMLCanvasElement>(null);
  const { look, art } = p;
  useEffect(() => {
    const el = ref.current;
    const g = el?.getContext('2d');
    if (!el || !g) return;
    const side = Math.round(el.clientWidth * Math.min(2, window.devicePixelRatio || 1)) || 1;
    el.width = side;
    el.height = side;
    paintCover(g, art, 0, 0, side, side, blank(look));
  }, [art, look, shape]);
  useEffect(
    () =>
      motor.add(() => {
        const at = (motor.clock.turned * DEGREES) % 360;
        if (ref.current) ref.current.style.transform = `rotate(${at.toFixed(2)}deg)`;
      }),
    [motor],
  );
  return (
    <div className={`${s.well} ${s.window}`} aria-hidden="true">
      <div className={s.disc}>
        <canvas ref={ref} />
        <i className={s.gloss} />
        <i className={s.hub} />
      </div>
    </div>
  );
}

const CELL = 4;

/** the song along the bottom of the display, as high as it's loud. drag it */
function Way({ at }: { at: number }) {
  const { p, look } = useRack();
  const { state, wave, marks, onHold, held } = p;
  const { duration } = state;
  const known = duration > 0;
  const k = known ? Math.min(1, at / duration) : 0;
  const ref = useDots((g, w, h) => {
    const cells = Math.floor((w + 1) / CELL);
    g.clearRect(0, 0, w, h);
    for (let i = 0; i < cells; i++) {
      const v = wave.length ? wave[Math.floor((i * wave.length) / cells)] : 1;
      const high = Math.max(2, Math.round(v * h));
      g.fillStyle = css(look.glow, known && i / cells <= k ? 1 : 0.18);
      g.fillRect(i * CELL, h - high, CELL - 1, high);
    }
    g.fillStyle = css(look.warn);
    for (const m of known ? marks : [])
      g.fillRect(Math.min(w - 2, Math.round((m.at / duration) * w)), 0, 2, h);
  }, false);
  const spot = (e: PointerEvent<HTMLDivElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    return Math.min(1, Math.max(0, (e.clientX - box.left) / (box.width || 1))) * duration;
  };
  return (
    <div
      className={s.way}
      role="slider"
      tabIndex={0}
      aria-label="Seek"
      aria-valuemin={0}
      aria-valuemax={Math.round(duration) || 0}
      aria-valuenow={Math.round(at)}
      aria-valuetext={`${clockWords(at)} of ${clockWords(duration)}`}
      data-nav
      onPointerDown={(e) => {
        if (e.button || !known) return;
        e.currentTarget.setPointerCapture?.(e.pointerId);
        onHold(spot(e));
      }}
      onPointerMove={(e) => held !== null && onHold(spot(e))}
      onPointerUp={(e) => {
        if (held === null) return;
        getEngine().seek(spot(e));
        onHold(null);
      }}
      onPointerCancel={() => onHold(null)}
    >
      <canvas ref={ref} />
    </div>
  );
}

/** a word that lights up */
function Word({
  on,
  onClick,
  label,
  children,
}: {
  on: boolean;
  onClick?: () => void;
  label?: string;
  children: string;
}) {
  const lit = on ? 'true' : undefined;
  return onClick ? (
    <button
      type="button"
      className={s.word}
      data-on={lit}
      aria-label={label}
      aria-pressed={on}
      title={label}
      onClick={onClick}
      data-nav
    >
      {children}
    </button>
  ) : (
    <span className={s.word} data-on={lit} aria-hidden={!on}>
      {children}
    </span>
  );
}

function TimeOfDay() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const t = window.setInterval(() => setNow(new Date()), 5000);
    return () => window.clearInterval(t);
  }, []);
  return <Run text={now.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })} />;
}

/** what DISP goes through */
const SAYS = 4;

function Display({ says, keys }: { says: number; keys: DeckKeys }) {
  const { p, shape } = useRack();
  const { state, quality, word, held } = p;
  const { duration, queue } = state;
  const item = state.item!;
  const [left, setLeft] = useState(false);
  const at = held ?? state.position;
  const wide = shape.kind === 'stack';
  const artist = item.subtitle ?? '';
  const album = item.parentTitle && item.parentTitle !== artist ? item.parentTitle : '';
  const who = [artist, album].filter(Boolean).join('  -  ');
  const lit = keys.lines[activeLine(keys.lines, at + 0.25)];
  const line: ReactNode = word ? (
    <Run text={word} />
  ) : says === 1 ? (
    <Run text={lit?.text.trim() || (keys.lines.length ? '~' : 'No timed lyrics for this one')} />
  ) : says === 2 ? (
    <Run text={[quality?.label, album].filter(Boolean).join('   ') || 'No more is known'} />
  ) : says === 3 ? (
    <TimeOfDay />
  ) : (
    <Run text={wide ? who : [item.title, artist].filter(Boolean).join('  -  ')} />
  );
  const known = duration > 0;
  const time = left && known ? `-${clockWords(duration - at)}` : clockWords(at);
  const n = Math.max(1, queue.index + 1);
  const sleep = sleepLeft(state);
  const words = (
    <div className={s.words}>
      <Word on={!!quality && quality.tone !== 'standard'}>LOSSLESS</Word>
      <Word
        on={keys.liked}
        onClick={keys.onLike ?? undefined}
        label={keys.liked ? 'Take the like back' : 'Like it'}
      >
        LIKED
      </Word>
      <Word
        on={!!sleep}
        onClick={() => keys.onMenu('sleep')}
        label={sleep ? `Sleep timer, ${sleep}` : 'Sleep timer'}
      >
        SLEEP
      </Word>
    </div>
  );
  const track = (
    <span
      className={s.track}
      role="img"
      aria-label={`Track ${n} of ${Math.max(n, queue.items.length)}`}
    >
      <Digits text={String(n % 100).padStart(2, ' ')} />
    </span>
  );
  const clock = (
    <button
      type="button"
      className={s.time}
      aria-label={left ? `Time left ${clockWords(duration - at)}` : `Time played ${clockWords(at)}`}
      title={left ? 'Show how far it is' : 'Show how much is left'}
      onClick={() => setLeft((v) => !v)}
      data-nav
    >
      <Digits text={time} />
    </button>
  );
  return (
    <div className={`${s.well} ${s.display}`} data-wide={wide ? 'true' : undefined}>
      {wide ? (
        <div className={s.big}>
          <div className={s.names}>
            <Run text={item.title} big />
            {line}
          </div>
          {words}
          <div className={s.numbers}>
            {clock}
            {track}
          </div>
        </div>
      ) : (
        <>
          <div className={s.numbers}>
            {track}
            {clock}
          </div>
          {line}
          {words}
        </>
      )}
      <Way at={at} />
    </div>
  );
}

export function Deck(keys: DeckKeys) {
  const { p, shape } = useRack();
  const { state } = p;
  const engine = getEngine();
  const [says, setSays] = useState(0);
  const { repeat, shuffle } = state.queue;
  const playing = state.status === 'playing' || state.status === 'buffering';
  const long = LONG_FORM.has(state.item!.type);
  const nextSpeed = SPEEDS[(SPEEDS.indexOf(state.rate) + 1) % SPEEDS.length];
  return (
    <Plate name="Disc deck" className={s.deck}>
      <DiscWindow />
      <Display says={says} keys={keys} />
      <div className={s.keys}>
        <RackKey label="Up next" title="Up next (q)" onClick={keys.onQueue}>
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M12 5 20 15H4zM4 17h16v2.4H4z" fill="currentColor" />
          </svg>
        </RackKey>
        {shape.kind === 'stack' && keys.sung ? (
          <RackKey label="Lyrics" title="Lyrics (l)" onClick={keys.onWords}>
            <LyricsIcon />
          </RackKey>
        ) : null}
        <RackKey label="Previous" wide={1.2} onClick={() => engine.previous()}>
          <PrevIcon />
        </RackKey>
        <RackKey
          label={playing ? 'Pause' : 'Play'}
          wide={1.7}
          lamp={playing}
          onClick={() => engine.toggle()}
        >
          {playing ? <PauseIcon /> : <PlayIcon />}
        </RackKey>
        <RackKey label="Next" wide={1.2} onClick={() => engine.next()}>
          <NextIcon />
        </RackKey>
        {long ? (
          <>
            <RackKey label="Back 10 seconds" onClick={() => engine.skip(-10)}>
              <BackSecondsIcon n={10} />
            </RackKey>
            <RackKey label="Forward 10 seconds" onClick={() => engine.skip(10)}>
              <ForwardSecondsIcon n={10} />
            </RackKey>
            <RackKey label={`Speed ${state.rate}x`} onClick={() => engine.setRate(nextSpeed)}>
              {`${state.rate}x`}
            </RackKey>
          </>
        ) : (
          <>
            <RackKey
              label="Shuffle"
              lamp={shuffle}
              pressed={shuffle}
              disabled={state.room}
              onClick={() => engine.toggleShuffle()}
            >
              <ShuffleIcon />
            </RackKey>
            <RackKey
              label={repeatLabel(state)}
              lamp={repeat !== 'off'}
              pressed={repeat !== 'off'}
              disabled={state.room}
              onClick={() => engine.cycleRepeat()}
            >
              {repeat === 'endless' ? (
                <EndlessIcon />
              ) : repeat === 'one' ? (
                <RepeatOneIcon />
              ) : (
                <RepeatIcon />
              )}
            </RackKey>
          </>
        )}
        <RackKey
          label="Display"
          title="What the display says"
          wide={1.1}
          onClick={() => setSays((v) => (v + 1) % SAYS)}
        >
          DISP
        </RackKey>
      </div>
    </Plate>
  );
}
