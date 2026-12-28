/** the four pages of the old window: the cover, the monitor, the words, what the file is */

import { useQuery } from '@tanstack/react-query';
import { useEffect, useMemo, useRef, useState } from 'react';

import type { PlayerState } from '../../../../-engine/engine';
import type { QualityChipInfo } from '../../../../-lib/audio-quality';
import type { OldPicture, OldScreen } from '../../../../-skins/desktop/screen';

import { formatMixLabel } from '../../../../-engine/automix';
import { activeLine, parseLrc, stanzas } from '../../../../-lib/lyrics';
import { lyricsQuery } from '../../../../-player.api';
import { loadCover } from '../../../../-skins/cover';
import {
  COLOURS,
  type Colours,
  fromImage,
  glass,
  paint,
  toImage,
} from '../../../../-skins/desktop/colours';
import { setDesk } from '../../../../-skins/desktop/desk';
import { drawIcon } from '../../../../-skins/desktop/icons';
import { plainNumber } from '../../../../-skins/desktop/look';
import { type Show, showOf, SHOWS } from '../../../../-skins/desktop/shows';
import { clockWords } from '../../../../-skins/desktop/text';
import { getEngine } from '../../use-player';
import s from './desktop.module.css';
import { Signal, useDots } from './gauges';
import { OldCheck, OldGroup, OldImage, OldRadio, useOld } from './parts';

/** ``img`` as ``w`` x ``h`` dots, the middle of it. null: its pixels are nobody's to read */
export function readDots(img: HTMLImageElement, w: number, h: number): Uint32Array | null {
  const el = document.createElement('canvas');
  el.width = w;
  el.height = h;
  const g = el.getContext('2d', { willReadFrequently: true });
  if (!g) return null;
  const side = Math.min(img.naturalWidth, (img.naturalHeight * w) / h);
  const tall = (side * h) / w;
  g.imageSmoothingQuality = 'high';
  g.drawImage(
    img,
    (img.naturalWidth - side) / 2,
    (img.naturalHeight - tall) / 2,
    side,
    tall,
    0,
    0,
    w,
    h,
  );
  try {
    return fromImage(g.getImageData(0, 0, w, h).data);
  } catch {
    return null;
  }
}

/** the cover in as many colours as you give it */
export function PicturePane({
  art,
  colours,
  like,
}: {
  art: HTMLImageElement | null;
  colours: Colours;
  like: { on: boolean; busy: boolean; toggle: () => void } | null;
}) {
  const kept = useRef<{ key: string; art: HTMLImageElement; image: ImageData } | null>(null);
  const ref = useDots((g, w, h, { look }) => {
    const side = Math.min(w, h);
    const x = (w - side) >> 1;
    const y = (h - side) >> 1;
    g.fillStyle = `rgb(${look.shade.slice(0, 3).join(', ')})`;
    g.fillRect(0, 0, w, h);
    if (!art) return drawIcon(g, 'album', (w - 16) >> 1, (h - 16) >> 1, '');
    const key = `${colours}|${side}`;
    if (kept.current?.key !== key || kept.current.art !== art) {
      const px = readDots(art, side, side);
      if (!px) return g.drawImage(art, x, y, side, side);
      paint(colours, px, side);
      const image = g.createImageData(side, side);
      toImage(px, image.data);
      kept.current = { key, art, image };
    }
    g.putImageData(kept.current.image, x, y);
  }, false);
  return (
    <div className={s.beside}>
      <div className={s.picture} role="img" aria-label="Cover">
        <canvas ref={ref} />
      </div>
      <div className={s.switches}>
        <OldGroup name="Colors">
          {COLOURS.map((c) => (
            <OldRadio
              key={c.key}
              label={c.key === '2' ? 'Mono' : c.label.replace(' colors', '')}
              on={c.key === colours}
              onPick={() => setDesk({ colours: c.key })}
            />
          ))}
        </OldGroup>
        {like ? (
          <div className={s.ratingBox}>
            <OldGroup name="Rating">
              <OldCheck label="Liked" on={like.on} disabled={like.busy} onPick={like.toggle} />
            </OldGroup>
          </div>
        ) : null}
      </div>
    </div>
  );
}

/** the covers for the walls, one after the other as they come */
function usePictures(urls: readonly string[]): readonly OldPicture[] {
  const [all, setAll] = useState<readonly OldPicture[]>([]);
  const list = urls.join('\n');
  useEffect(() => {
    setAll([]);
    const made = new Map<number, OldPicture>();
    const stops = (list ? list.split('\n') : []).map((url, i) =>
      loadCover(url, (img) => {
        const px = readDots(img, 64, 64);
        if (!px) return;
        paint('256', px, 64);
        made.set(i, { w: 64, h: 64, px });
        setAll([...made].toSorted(([a], [b]) => a - b).map(([, p]) => p));
      }),
    );
    return () => stops.forEach((stop) => stop());
  }, [list]);
  return all;
}

/** a whole screen of single dots would keep the computer warm for nothing */
const MOST = 62_000;
const WALLS: ReadonlySet<Show> = new Set(['maze', 'covers']);
/** these come to rest by themselves, the others stop where they are */
const FALLS: ReadonlySet<Show> = new Set(['lamps', 'scope']);

/** one of the moving pictures, dot for dot */
export function Glass({
  show,
  covers,
  paints,
  ends,
}: {
  show: Show;
  covers: readonly string[];
  /** what it's painted with, when that isn't the desktop's */
  paints?: readonly number[];
  /** a glass of two colours, and which they are */
  ends?: { dark: number; lit: number };
}) {
  const { look, dot, motor } = useOld();
  const pictures = usePictures(WALLS.has(show) ? covers : []);
  const canvas = useRef<HTMLCanvasElement>(null);
  const screen = useRef<OldScreen | null>(null);
  const colours = useMemo(
    () =>
      paints ??
      [look.title, look.titleEnd, look.lamp, look.ahead, look.played, look.near].map(plainNumber),
    [look, paints],
  );
  const now = useRef({ pictures, colours, ends });
  now.current = { pictures, colours, ends };

  useEffect(() => {
    const el = canvas.current;
    const g = el?.getContext('2d');
    const room = el?.parentElement;
    if (!el || !g || !room) return;
    let image: ImageData | null = null;
    let drawn = 0;
    const size = () => {
      const w = room.clientWidth / dot;
      const h = room.clientHeight / dot;
      const coarse = Math.max(1, Math.ceil(Math.sqrt((w * h) / MOST)));
      const across = Math.max(32, Math.floor(w / coarse));
      const down = Math.max(32, Math.floor(h / coarse));
      if (screen.current && el.width === across && el.height === down) return;
      el.width = across;
      el.height = down;
      screen.current = showOf(show).make(across, down);
      image = g.createImageData(across, down);
      drawn = 0;
      motor.wake();
    };
    const draw = (dt: number) => {
      const on = screen.current;
      if (!on || !image) return;
      if (!motor.playing && drawn > 0 && !FALLS.has(show)) return;
      on.pictures = now.current.pictures;
      on.colours = now.current.colours;
      if (motor.still) {
        // one picture out of the middle of it, then nothing moves
        motor.sound.bands.forEach((_, i, all) => (all[i] = 0.3 + 0.25 * Math.sin(i * 0.5)));
        motor.sound.wave.forEach((_, i, all) => (all[i] = 0.5 * Math.sin(i * 0.2)));
        if (!drawn) for (let i = 0; i < 90; i++) on.step(motor.sound, 1 / 30);
      } else on.step(motor.sound, dt);
      drawn += 1;
      const two = now.current.ends;
      let { px } = on;
      if (two) {
        // on a copy: some of them go on from the picture before
        px = px.slice();
        glass(px, on.w, two.dark, two.lit);
      }
      toImage(px, image.data);
      g.putImageData(image, 0, 0);
    };
    screen.current = null;
    size();
    const seen = new ResizeObserver(size);
    seen.observe(room);
    const stop = motor.add(draw);
    return () => {
      seen.disconnect();
      stop();
    };
  }, [show, dot, motor]);

  // the covers came: with less motion there's only the one picture to put them in
  useEffect(() => {
    if (motor.still && pictures.length) motor.wake();
  }, [motor, pictures]);
  return <canvas ref={canvas} className={s.moving} />;
}

/** a little screen that moves to the song */
export function Monitor({
  show,
  covers,
  big,
  onClick,
}: {
  show: Show;
  covers: readonly string[];
  big?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      className={s.monitor}
      aria-label={`Monitor: ${showOf(show).label}`}
      title={big ? 'Back to the window' : 'Fill the window'}
      onClick={onClick}
      data-nav
    >
      <Glass show={show} covers={covers} />
    </button>
  );
}

export function MonitorPane({
  show,
  covers,
  onBig,
}: {
  show: Show;
  covers: readonly string[];
  onBig: () => void;
}) {
  return (
    <div className={s.beside}>
      <Monitor show={show} covers={covers} onClick={onBig} />
      <div className={s.switches}>
        <OldGroup name="Display">
          {SHOWS.map((x) => (
            <OldRadio
              key={x.key}
              label={x.label}
              on={x.key === show}
              onPick={() => setDesk({ show: x.key })}
            />
          ))}
        </OldGroup>
        <div className={s.signalBox}>
          <OldGroup name="Signal">
            <Signal />
          </OldGroup>
        </div>
      </div>
    </div>
  );
}

/** you scrolled: following waits this long */
const HANDS_OFF_MS = 4000;

/** the words in a window like a letter. the line that's sung is marked, a click goes to one */
export function WordsPane({ state }: { state: PlayerState }) {
  const item = state.item!;
  const lyrics = useQuery(lyricsQuery(item.id, item.missing ? item : null));
  const { enhanced, synced, plain, success, retryable } = lyrics.data ?? {};
  const lines = useMemo(() => parseLrc(enhanced || synced), [enhanced, synced]);
  const letter = useMemo(() => (lines.length ? [] : stanzas(plain)), [lines.length, plain]);
  const at = activeLine(lines, state.position + 0.15);
  const box = useRef<HTMLDivElement>(null);
  const handsOff = useRef(0);
  useEffect(() => {
    const el = box.current;
    if (at < 0 || !el || Date.now() < handsOff.current) return;
    const line = el.querySelector<HTMLElement>(`[data-line="${at}"]`);
    // whole lines, as these did
    if (line) el.scrollTo?.({ top: line.offsetTop - (el.clientHeight - line.clientHeight) / 3 });
  }, [at, lines]);
  if (lyrics.isLoading) return <div className={s.letter}>Looking for the words...</div>;
  if (!success || !(lines.length || letter.length))
    return (
      <div className={s.letter}>
        {retryable
          ? 'The lyrics service is busy. They’ll be tried again next time.'
          : 'No lyrics for this song'}
      </div>
    );
  return (
    <div
      ref={box}
      className={s.words}
      onWheel={() => (handsOff.current = Date.now() + HANDS_OFF_MS)}
      onTouchMove={() => (handsOff.current = Date.now() + HANDS_OFF_MS)}
    >
      {lines.map((line, i) => (
        <button
          key={`${line.time}-${i}`}
          type="button"
          className={s.line}
          data-line={i}
          data-now={i === at ? 'true' : undefined}
          tabIndex={-1}
          title={`Go to ${clockWords(line.time)}`}
          onClick={() => {
            handsOff.current = 0;
            getEngine().seek(line.time);
          }}
        >
          {line.text || line.bg?.text || ' '}
        </button>
      ))}
      {letter.map((stanza, i) => (
        <p key={i}>{stanza.join('\n')}</p>
      ))}
    </div>
  );
}

const decibels = (db: number) => `${db > 0 ? '+' : ''}${db.toFixed(1)} dB`;

/** what the file is */
export function AboutPane({
  state,
  quality,
}: {
  state: PlayerState;
  quality: QualityChipInfo | null;
}) {
  const item = state.item!;
  const { source, trackAnalysis: known, level, transitionPlan } = state;
  const audio = source?.audio;
  const rows: [string, string | null | undefined | false][] = [
    ['Album', item.parentTitle],
    ['Sound', quality?.label.split(' · ')[0]],
    [
      'Sent as',
      source?.smaller
        ? `AAC ${source.smaller.kbps} kbps`
        : (source?.converted?.to ?? (quality && 'The file itself')),
    ],
    ['Bit rate', audio?.bitrate_kbps ? `${audio.bitrate_kbps} kbps` : null],
    ['Length', clockWords(state.duration || -1)],
    ['Tempo', known?.bpm ? `${Math.round(known.bpm)} beats a minute` : null],
    ['Key', known?.musical_key && [known.musical_key, known.camelot].filter(Boolean).join(', ')],
    ['Loudness', level && Number.isFinite(level.db) && `${decibels(level.db)} by leveling`],
    ['Next song', formatMixLabel(transitionPlan)],
    ['From', item.missing ? (source?.service ?? 'Not in your library') : null],
  ];
  return (
    <div className={s.about}>
      <div className={s.aboutTop}>
        <OldImage name="song" />
        <div>
          <strong>{item.title}</strong>
          <div>{item.subtitle}</div>
        </div>
      </div>
      <hr className={s.groove} />
      <dl>
        {rows.map(([name, value]) =>
          value ? (
            <div key={name}>
              <dt>{name}:</dt>
              <dd>{value}</dd>
            </div>
          ) : null,
        )}
      </dl>
      {quality ? (
        <>
          <hr className={s.groove} />
          <OldCheck label="Lossless" on={quality.tone !== 'standard'} />
        </>
      ) : null}
    </div>
  );
}
