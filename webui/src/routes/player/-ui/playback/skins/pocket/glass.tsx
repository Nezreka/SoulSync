/** the glass of the pocket player: a line at the top, and under it the page you're on */

import { type PointerEvent, useEffect, useMemo, useRef, useState } from 'react';

import { fullArt } from '../../../../-lib/images';
import { css, mix, WHITE } from '../../../../-skins/color';
import { glass, toImage } from '../../../../-skins/desktop/colours';
import { plainNumber } from '../../../../-skins/desktop/look';
import { showOf } from '../../../../-skins/desktop/shows';
import { Bricks } from '../../../../-skins/pocket/bricks';
import { type PocketPage, type PocketRow, settled } from '../../../../-skins/pocket/way';
import { RetryImg } from '../../../retry-img';
import { Glass } from '../desktop/panes';
import { useOld } from '../desktop/parts';
import { BRICKS, PLAYING, SHOW } from './hands';
import { Battery, g, Line, Sign, useBattery, usePocket } from './parts';
import s from './pocket.module.css';
import { HEART, Song, Volume } from './song';

export function PocketGlass() {
  const { hands, look, m } = usePocket();
  const { here, leaving } = hands;
  const pages = leaving && leaving.id !== here.id ? [leaving, here] : [here];
  return (
    <div
      className={s.inside}
      data-dots={look.dots ? 'true' : undefined}
      style={{ width: g(m.w), height: g(m.h) }}
    >
      <Head />
      <div className={s.pages}>
        {pages.map((page) => (
          <div
            // the one that leaves is the one that was there
            key={page.id}
            className={s.page}
            data-goes={
              !leaving
                ? undefined
                : `${page === here ? 'in' : 'out'}-${hands.inward ? 'on' : 'back'}`
            }
            inert={page !== here}
            aria-hidden={page !== here || undefined}
          >
            <Page page={page} />
          </div>
        ))}
      </div>
      {hands.spells ? <Letter /> : null}
    </div>
  );
}

function Page({ page }: { page: PocketPage }) {
  if (page.id === PLAYING) return <Song />;
  if (page.id === BRICKS) return <Game />;
  if (page.id.startsWith(SHOW)) return <Moving of={page.id.slice(SHOW.length)} />;
  return <Rows page={page} />;
}

/** playing or not, what page it is, and how full the battery is */
function Head() {
  const { hands, p } = usePocket();
  const battery = useBattery();
  const { status } = p.state;
  const playing = status === 'playing' || status === 'buffering';
  const { game, here } = hands;
  return (
    <div className={s.head}>
      <Sign name={playing ? 'playing' : 'paused'} label={playing ? 'Playing' : 'Paused'} />
      <h2>{game ? `${game.score}   ${HEART.repeat(game.lives)}` : here.title}</h2>
      {hands.hold ? <Sign name="hold" label="Hold is on" /> : null}
      {battery === null ? <span className={s.none} /> : <Battery full={battery} />}
    </div>
  );
}

/** going fast through a long list: the letter you're at */
function Letter() {
  const { hands } = usePocket();
  const { page } = hands;
  const letter = Array.from(hands.rowsOf(page)?.[page.at]?.title ?? '')[0]?.toUpperCase();
  return letter ? (
    <div className={s.bigLetter} aria-hidden="true">
      {letter}
    </div>
  ) : null;
}

// ── the lists ──

function Rows({ page: raw }: { page: PocketPage }) {
  const { hands, look, m } = usePocket();
  const rows = hands.rowsOf(raw);
  const list = useRef<HTMLDivElement>(null);
  const finger = useRef<{ y: number; slides: boolean } | null>(null);
  const page = settled(raw, m.fits, rows?.length ?? 0);
  const on = rows?.[page.at];

  // a screen reader follows it. whoever holds one of the keys keeps it
  useEffect(() => {
    const at = document.activeElement;
    if (!at || at === document.body || list.current?.parentElement?.parentElement?.contains(at))
      list.current?.focus({ preventScroll: true });
  }, []);

  if (!rows)
    return (
      <div className={s.waits} role="status">
        Loading
        <span className={s.waitDots} aria-hidden="true">
          ...
        </span>
      </div>
    );
  const over = rows.length > m.fits;
  // names of songs need the room
  const pictures = !look.dots && !rows.some((r) => r.song);
  const slide = {
    onPointerDown: (e: PointerEvent) => {
      finger.current = e.pointerType === 'mouse' ? null : { y: e.clientY, slides: false };
    },
    onPointerMove: (e: PointerEvent<HTMLElement>) => {
      const at = finger.current;
      if (!at || hands.hold) return;
      const n = Math.trunc((at.y - e.clientY) / (m.row * m.g));
      if (!n) return;
      if (!at.slides) e.currentTarget.setPointerCapture?.(e.pointerId);
      at.slides = true;
      at.y -= n * m.row * m.g;
      hands.slide(n);
    },
  };
  return (
    <div className={s.rowsPage}>
      <div
        ref={list}
        className={s.rows}
        role="listbox"
        tabIndex={0}
        aria-label={page.title}
        aria-activedescendant={on ? lineId(on) : undefined}
        {...slide}
      >
        {rows.slice(page.top, page.top + m.fits).map((row, i) => (
          <OneRow
            key={row.id}
            row={row}
            on={page.top + i === page.at}
            onTouch={() => {
              // it was a push of the list, not a tap on this line
              if (finger.current?.slides || hands.locked()) return;
              hands.touch(page.top + i);
            }}
          />
        ))}
      </div>
      {over ? (
        <span className={s.where} aria-hidden="true">
          <span
            style={{
              height: `max(${g(8)}, ${(100 * m.fits) / rows.length}%)`,
              top: `${(100 * page.top) / rows.length}%`,
            }}
          />
        </span>
      ) : null}
      {pictures ? <Beside art={on?.art ?? null} /> : null}
    </div>
  );
}

const lineId = (row: PocketRow) => `pocket-${row.id.replace(/\s+/g, '-')}`;

function OneRow({ row, on, onTouch }: { row: PocketRow; on: boolean; onTouch: () => void }) {
  return (
    <div
      id={lineId(row)}
      className={s.row}
      role="option"
      aria-selected={on}
      aria-disabled={(row.note && !row.act) || undefined}
      title={row.about ? `${row.title}\n${row.about}` : undefined}
      onClick={onTouch}
    >
      <Line text={row.title} className={row.note ? s.soft : undefined} runs={on} />
      {row.value ? <span className={s.value}>{row.value}</span> : null}
      {row.tick ? <Sign name="tick" label="On" /> : null}
      {row.open ? <Sign name="into" /> : null}
    </div>
  );
}

/** beside a menu the covers go by: what the line is on, or what's playing */
function Beside({ art }: { art: string | null }) {
  const { p } = usePocket();
  const item = p.state.item!;
  const playing = fullArt(item.artwork ?? item.backdrop ?? null);
  const [shown, setShown] = useState(playing);
  const next = art ?? playing;
  // the picture before stays until the next one is here, and a quick turn asks for none on its way
  useEffect(() => {
    if (!next || next === shown) return;
    const img = new Image();
    img.onload = () => setShown(next);
    img.onerror = () => setShown(playing);
    const timer = window.setTimeout(() => (img.src = next), 140);
    return () => {
      window.clearTimeout(timer);
      img.onload = img.onerror = null;
    };
  }, [next, shown, playing]);
  return (
    <div className={s.beside} aria-hidden="true">
      {shown ? <RetryImg key={shown} src={shown} alt="" draggable={false} /> : null}
    </div>
  );
}

// ── what moves ──

/** what the moving pictures and the bricks are painted with */
function usePaints() {
  const { look } = usePocket();
  return useMemo(() => {
    const { main, accent } = look;
    const paints = [
      main,
      accent,
      mix(main, accent, 0.5),
      mix(main, WHITE, 0.4),
      mix(accent, WHITE, 0.4),
    ].map(plainNumber);
    const ends = look.dots
      ? { dark: plainNumber(look.ink), lit: plainNumber(look.paper) }
      : undefined;
    return { paints, ends };
  }, [look]);
}

function Moving({ of }: { of: string }) {
  const { covers } = usePocket();
  const { paints, ends } = usePaints();
  return (
    <div className={s.moving}>
      <Glass show={showOf(of).key} covers={covers} paints={paints} ends={ends} />
      <Volume over />
    </div>
  );
}

const SAYS = { ready: 'Press the middle key', playing: null } as const;

function Game() {
  const { hands, look, m } = usePocket();
  const { motor } = useOld();
  const { paints, ends } = usePaints();
  const canvas = useRef<HTMLCanvasElement>(null);
  const coarse = look.dots ? 1 : 2 / m.g;
  const w = Math.max(48, Math.floor(m.w / coarse));
  const h = Math.max(40, Math.floor((m.h - m.head) / coarse));
  const now = useRef({ paints, ends });
  now.current = { paints, ends };

  useEffect(() => {
    const game = new Bricks(w, h);
    hands.game = game;
    hands.changed();
    const pen = canvas.current?.getContext('2d');
    const image = pen?.createImageData(w, h);
    let last = 0;
    let hits = 0;
    let told = '';
    let frame = 0;
    const tick = (at: number) => {
      frame = requestAnimationFrame(tick);
      const dt = last ? Math.min(0.1, Math.max(0.001, (at - last) / 1000)) : 0.016;
      last = at;
      game.colours = now.current.paints;
      game.step(motor.sound, dt);
      if (game.hits !== hits) {
        hits = game.hits;
        hands.tick();
      }
      const all = `${game.state} ${game.score} ${game.lives}`;
      if (all !== told) {
        told = all;
        hands.changed();
      }
      if (!pen || !image) return;
      let { px } = game;
      const two = now.current.ends;
      if (two) {
        px = px.slice();
        glass(px, w, two.dark, two.lit);
      }
      toImage(px, image.data);
      pen.putImageData(image, 0, 0);
    };
    frame = requestAnimationFrame(tick);
    // it goes by a clock of its own, and hears the song through the motor's
    const deaf = motor.add(() => undefined);
    return () => {
      cancelAnimationFrame(frame);
      deaf();
      if (hands.game === game) hands.game = null;
    };
  }, [hands, motor, w, h]);

  const { game } = hands;
  const says = !game
    ? null
    : game.state === 'over'
      ? game.score > hands.best
        ? `New best: ${game.score}`
        : `${game.score} points`
      : SAYS[game.state];
  return (
    <div
      className={s.moving}
      style={{ background: css(ends ? look.ink : [0, 0, 0, 1]) }}
      onClick={() => hands.pressed('pick')}
    >
      <canvas ref={canvas} width={w} height={h} />
      {says ? <span className={s.says}>{says}</span> : null}
    </div>
  );
}
