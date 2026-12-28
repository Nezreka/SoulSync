/** the song on the glass: its cover, its name and how far it is. the key in the
 *  middle goes on to a bar to seek with, the big cover and the words */

import { type PointerEvent, useEffect, useRef } from 'react';

import { chapterAt } from '../../../../-engine/timeline';
import { LONG_FORM } from '../../../../-engine/types';
import { fullArt } from '../../../../-lib/images';
import { activeLine } from '../../../../-lib/lyrics';
import { BLACK, paint, toImage } from '../../../../-skins/desktop/colours';
import { plainNumber } from '../../../../-skins/desktop/look';
import { clockWords } from '../../../../-skins/desktop/text';
import { PlaylistIcon } from '../../../icons';
import { RetryImg } from '../../../retry-img';
import { sleepLeft } from '../../controls';
import { ChannelButtons } from '../../tuner';
import { getEngine } from '../../use-player';
import { readDots } from '../desktop/panes';
import { Bar, g, Line, usePocket } from './parts';
import s from './pocket.module.css';

/** a letter, or a phone paints its red one */
export const HEART = '♥︎';

/** the cover in two colours, dot for dot */
function DotCover({ side }: { side: number }) {
  const { p, look } = usePocket();
  const ref = useRef<HTMLCanvasElement>(null);
  const { art } = p;
  useEffect(() => {
    const pen = ref.current?.getContext('2d');
    if (!pen) return;
    pen.clearRect(0, 0, side, side);
    const px = art && readDots(art, side, side);
    if (!px) return;
    paint('2', px, side);
    const dark = plainNumber(look.ink);
    const lit = plainNumber(look.paper);
    for (let i = 0; i < px.length; i++) px[i] = px[i] === BLACK ? dark : lit;
    const image = pen.createImageData(side, side);
    toImage(px, image.data);
    pen.putImageData(image, 0, 0);
  }, [art, side, look]);
  return <canvas ref={ref} width={side} height={side} />;
}

function PocketCover({ side }: { side: number }) {
  const { p, hands, look } = usePocket();
  const item = p.state.item!;
  const url = fullArt(item.artwork ?? item.backdrop ?? null);
  return (
    <button
      type="button"
      className={s.cover}
      style={{ width: g(side), height: g(side) }}
      aria-label={`Cover of ${item.title}. Next view`}
      title="Next view"
      tabIndex={-1}
      onClick={() => !hands.locked() && hands.turnFace()}
    >
      {look.dots ? (
        <DotCover side={side} />
      ) : (
        <>
          <PlaylistIcon />
          {url ? <RetryImg src={url} alt="" draggable={false} /> : null}
        </>
      )}
    </button>
  );
}

/** what it's called and who made it, and which of how many it is */
function Names({ beside }: { beside: boolean }) {
  const { p, liked } = usePocket();
  const { state, word } = p;
  const item = state.item!;
  const { items, index } = state.queue;
  const chapter = LONG_FORM.has(item.type)
    ? state.chapters[chapterAt(state.chapters, state.position)]?.title
    : null;
  const album = chapter || item.parentTitle;
  const small = [
    items.length > 1 ? `${index + 1} of ${items.length}` : null,
    liked ? HEART : null,
    sleepLeft(state),
  ].filter(Boolean);
  return (
    <div className={s.names} data-beside={beside ? 'true' : undefined}>
      <Line text={item.title} className={s.bold} runs />
      {item.subtitle ? <Line text={item.subtitle} runs /> : null}
      {album ? <Line text={album} className={s.soft} runs /> : null}
      <span role="status">{word ? <Line text={word} className={s.soft} runs /> : null}</span>
      {small.length && !word ? <Line text={small.join('  ')} className={s.small} /> : null}
      <ChannelButtons state={state} className={s.channel} />
    </div>
  );
}

/** the words, as many as there's room for, with the sung line a little above the middle */
function Sung({ high }: { high: number }) {
  const { p, look, lines, letter } = usePocket();
  if (!lines.length)
    return (
      // nobody knows when they're sung: they're turned by hand
      <div className={s.plain} onWheel={(e) => e.stopPropagation()}>
        {letter.map((stanza, i) => (
          <p key={i}>{stanza.join('\n')}</p>
        ))}
      </div>
    );
  // some lines are two
  const n = Math.min(9, Math.max(3, Math.floor(high / (look.dots ? 20 : 38))));
  const now = activeLine(lines, p.state.position + 0.15);
  const from = Math.max(0, Math.min(lines.length - n, now - Math.floor(n / 3)));
  return (
    <div className={s.sung}>
      {lines.slice(from, from + n).map((line, i) => (
        <button
          key={`${line.time}-${from + i}`}
          type="button"
          tabIndex={-1}
          data-now={from + i === now ? 'true' : undefined}
          title={`Go to ${clockWords(line.time)}`}
          onClick={() => getEngine().seek(line.time)}
        >
          {line.text || line.bg?.text || ' '}
        </button>
      ))}
    </div>
  );
}

function Progress() {
  const { p, hands } = usePocket();
  const { duration, position } = p.state;
  const at = Math.min(hands.seekAt ?? position, duration || Infinity);
  const seeks = hands.face === 'seek';
  const place = (e: PointerEvent<HTMLElement>) => {
    const { left, width } = e.currentTarget.getBoundingClientRect();
    return Math.min(1, Math.max(0, (e.clientX - left) / (width || 1))) * duration;
  };
  const held = (e: PointerEvent<HTMLElement>) => e.currentTarget.hasPointerCapture(e.pointerId);
  return (
    <div className={s.foot}>
      <div
        className={s.track}
        role="slider"
        tabIndex={duration > 0 ? 0 : -1}
        aria-label="Seek"
        aria-valuemin={0}
        aria-valuemax={Math.round(duration) || 0}
        aria-valuenow={Math.round(at)}
        aria-valuetext={clockWords(at)}
        data-nav
        onPointerDown={(e) => {
          if (!(duration > 0) || e.button || hands.locked()) return;
          e.currentTarget.setPointerCapture(e.pointerId);
          hands.seekTo(place(e));
        }}
        onPointerMove={(e) => held(e) && hands.seekTo(place(e))}
        onPointerUp={(e) => held(e) && hands.go()}
        onPointerCancel={() => hands.seekTo(null)}
      >
        <Bar at={duration > 0 ? at / duration : 0} handle={seeks || hands.seekAt !== null} />
      </div>
      <div className={s.times}>
        <span>{clockWords(at)}</span>
        {seeks ? <span className={s.soft}>Turn to seek</span> : null}
        {duration > 0 ? <span>-{clockWords(duration - at)}</span> : null}
      </div>
    </div>
  );
}

/** it shows for a moment after the wheel was turned */
export function Volume({ over }: { over?: boolean }) {
  const { hands } = usePocket();
  if (hands.loud === null) return null;
  return (
    <div className={over ? `${s.foot} ${s.over}` : s.foot}>
      <div className={s.track}>
        <Bar at={hands.loud} />
      </div>
      <div className={s.times}>
        <span>Volume</span>
        <span>{Math.round(hands.loud * 100)}%</span>
      </div>
    </div>
  );
}

export function Song() {
  const { hands, look, m } = usePocket();
  const pad = look.dots ? 3 : 10;
  const wide = m.w - 2 * pad;
  const high = m.h - m.head - 2 * pad - (look.dots ? 26 : 36);
  // above its names or beside them: wherever the cover gets bigger
  const over = Math.min(wide, high - (look.dots ? 52 : 92));
  const beside = Math.min(wide * 0.44, high);
  const tall = over >= beside;
  const side = Math.max(over, beside);
  const { face } = hands;
  return (
    <div className={s.song} style={{ padding: g(pad) }}>
      <div className={s.view} data-tall={tall ? 'true' : undefined}>
        {face === 'words' ? (
          <Sung high={high} />
        ) : face === 'cover' ? (
          <PocketCover side={Math.floor(Math.min(wide, high))} />
        ) : (
          <>
            <PocketCover side={Math.floor(side)} />
            <Names beside={!tall} />
          </>
        )}
      </div>
      {hands.loud === null ? <Progress /> : <Volume />}
    </div>
  );
}
