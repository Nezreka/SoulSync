/** what's behind a skin, edge to edge */

import { useEffect, useRef } from 'react';

import type { Look } from '../../../-skins/look';

import { paintBack, veil } from '../../../-skins/back';
import { alpha, css } from '../../../-skins/color';
import { RetryImg } from '../../retry-img';
import s from './skins.module.css';

/** soft lights need no sharp pixels: this wide, then stretched */
const WIDE = 160;
/** the lights go round this slowly: a picture every so many milliseconds is plenty */
const EVERY = 80;

function Colors({ look, moving }: { look: Look; moving: boolean }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const turned = useRef(0);
  const glow = look.skin.back.kind === 'glow';
  useEffect(() => {
    const el = canvas.current;
    const g = el?.getContext('2d');
    if (!el || !g) return;
    const draw = () => {
      const box = el.getBoundingClientRect();
      const tall = Math.max(1, Math.round((WIDE * box.height) / Math.max(1, box.width)));
      if (el.width !== WIDE) el.width = WIDE;
      if (el.height !== tall) el.height = tall;
      paintBack(g, WIDE, tall, look, turned.current);
    };
    draw();
    if (!moving || !glow) return;
    const timer = window.setInterval(() => {
      if (document.hidden) return;
      turned.current += EVERY / 1000;
      draw();
    }, EVERY);
    return () => window.clearInterval(timer);
  }, [look, moving, glow]);
  return <canvas ref={canvas} className={s.colors} />;
}

let grain: string | null = null;
/** film grain: one small tile of noise, repeated */
function noise(): string {
  if (grain !== null) return grain;
  const el = document.createElement('canvas');
  el.width = 128;
  el.height = 128;
  const g = el.getContext('2d');
  if (!g) return (grain = '');
  const tile = g.createImageData(128, 128);
  for (let i = 0; i < tile.data.length; i += 4) {
    const v = Math.floor(Math.random() * 256);
    tile.data.set([v, v, v, 255], i);
  }
  g.putImageData(tile, 0, 0);
  return (grain = `url(${el.toDataURL()})`);
}

export function SkinBackdrop({
  look,
  art,
  moving,
}: {
  look: Look;
  art: string | null;
  /** the song plays, and nobody asked for less motion */
  moving: boolean;
}) {
  const { kind, grain: grainy } = look.skin.back;
  const [top, middle, bottom] = veil(look);
  const first = look.back[0];
  return (
    <div className={s.behind} aria-hidden="true" data-back={kind}>
      <Colors look={look} moving={moving} />
      {(kind === 'blur' || kind === 'cover') && art ? (
        <>
          <RetryImg key={art} className={kind === 'blur' ? s.blur : s.whole} src={art} alt="" />
          <span
            className={s.veil}
            style={{
              background: `linear-gradient(to bottom, ${css(alpha(first, top))}, ${css(alpha(first, middle))} 45%, ${css(alpha(first, bottom))})`,
            }}
          />
        </>
      ) : null}
      {look.skin.stage === 'poster' && art ? (
        <RetryImg key={`p${art}`} className={s.poster} src={art} alt="" />
      ) : null}
      {grainy ? <span className={s.grain} style={{ backgroundImage: noise() }} /> : null}
    </div>
  );
}
