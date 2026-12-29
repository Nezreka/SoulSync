/**
 * what's on in the desktop app's main window, its buttons, what comes next
 * and a search. nothing plays in here: it says what to play, and the main
 * window does.
 */

import { useEffect, useRef, useState } from 'react';

import {
  desktop,
  type DesktopAsk,
  type DesktopNext,
  type DesktopQueue,
  type DesktopSong,
} from '@/platform/desktop';
import { useDebounced } from '@/routes/player/-lib/use-debounced';
import {
  MusicIcon,
  NextIcon,
  PauseIcon,
  PlayIcon,
  PlusIcon,
  PrevIcon,
  SearchIcon,
} from '@/routes/player/-ui/icons';

import s from './mini-player.module.css';
import { find, type Found, type FoundRow } from './search';

/** as many of what comes next as fit under the song */
const SHOWN = 4;

const app = () => desktop();
const press = (action: string, seek?: number) => void app()?.call('press', { action, seek });

function clock(seconds: number) {
  const whole = Math.max(0, Math.floor(seconds));
  const [h, m, sec] = [Math.floor(whole / 3600), Math.floor((whole % 3600) / 60), whole % 60];
  const two = (n: number) => String(n).padStart(2, '0');
  return h ? `${h}:${two(m)}:${two(sec)}` : `${m}:${two(sec)}`;
}

export function placeNow(song: DesktopSong, now = Date.now()): number {
  const gone = song.playing ? (Math.max(0, now - song.at) / 1000) * (song.rate || 1) : 0;
  const at = song.position + gone;
  return song.duration ? Math.min(at, song.duration) : at;
}

export function MiniPlayer() {
  const [song, setSong] = useState<DesktopSong | null>(null);
  const [queue, setQueue] = useState<DesktopQueue | null>(null);
  const [typed, setTyped] = useState('');
  const box = useRef<HTMLElement>(null);
  const field = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const it = app();
    if (!it) return;
    const offs = [it.onSong(setSong), it.onQueue?.(setQueue)];
    void it.call('song').then((now) => setSong((now as DesktopSong) ?? null));
    return () => offs.forEach((off) => off?.());
  }, []);

  // the colours are the main window's
  useEffect(() => {
    if (!queue) return;
    const root = document.documentElement;
    root.dataset.theme = queue.theme;
    for (const [name, value] of Object.entries(queue.colours)) root.style.setProperty(name, value);
  }, [queue]);

  // the window is as high as what's in it
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const say = () => void app()?.call('mini', { height: Math.ceil(el.scrollHeight) });
    say();
    if (typeof ResizeObserver === 'undefined') return;
    const watch = new ResizeObserver(say);
    watch.observe(el);
    return () => watch.disconnect();
  }, []);

  // opened by a click on the icon: type and find
  useEffect(() => {
    const focus = () => field.current?.focus();
    focus();
    window.addEventListener('focus', focus);
    return () => window.removeEventListener('focus', focus);
  }, []);

  const close = () => void app()?.call('mini', { close: true });
  const ask = (what: DesktopAsk) => {
    void app()?.call('play', what);
    if ('after' in what && what.after) return;
    setTyped('');
  };

  return (
    <main
      ref={box}
      className={s.mini}
      onKeyDown={(e) => {
        if (e.key !== 'Escape') return;
        if (typed) setTyped('');
        else close();
      }}
    >
      <NowPlaying song={song} />
      <label className={s.search}>
        <SearchIcon />
        <input
          ref={field}
          type="search"
          value={typed}
          placeholder="Play something else"
          aria-label="Search your music"
          autoComplete="off"
          spellCheck={false}
          onChange={(e) => setTyped(e.target.value)}
        />
      </label>
      {typed.trim() ? (
        <Results text={typed.trim()} onAsk={ask} />
      ) : (
        <Next rows={queue?.next ?? []} side={queue?.side ?? 'player'} onAsk={ask} />
      )}
    </main>
  );
}

function NowPlaying({ song }: { song: DesktopSong | null }) {
  const [, tick] = useState(0);
  const runs = !!song?.playing;
  useEffect(() => {
    if (!runs) return;
    const id = setInterval(() => tick((n) => n + 1), 500);
    return () => clearInterval(id);
  }, [runs]);

  if (!song)
    return (
      <div className={s.now}>
        <span className={s.art}>
          <MusicIcon />
        </span>
        <div className={s.words}>
          <strong>Nothing&apos;s playing</strong>
          <span>Find something below.</span>
        </div>
        <OpenButton />
      </div>
    );

  const at = placeNow(song);
  const can = (action: string) => song.can.includes(action);
  return (
    <>
      <div className={s.now}>
        <Art key={song.art} src={song.art} />
        <div className={s.words}>
          <strong title={song.title}>{song.title}</strong>
          <span title={song.artist}>{song.artist}</span>
          {song.album ? <span title={song.album}>{song.album}</span> : null}
        </div>
        <OpenButton />
      </div>
      {song.duration > 0 ? (
        <div className={s.place}>
          <span>{clock(at)}</span>
          <input
            type="range"
            aria-label="Position"
            aria-valuetext={`${clock(at)} of ${clock(song.duration)}`}
            min={0}
            max={Math.floor(song.duration)}
            value={Math.floor(at)}
            disabled={!can('seekto')}
            style={{ '--at': `${(at / song.duration) * 100}%` } as React.CSSProperties}
            onChange={(e) => press('seekto', Number(e.target.value))}
          />
          <span>{clock(song.duration)}</span>
        </div>
      ) : null}
      <div className={s.buttons}>
        <button
          type="button"
          aria-label="Previous"
          disabled={!can('previoustrack')}
          onClick={() => press('previoustrack')}
        >
          <PrevIcon />
        </button>
        <button
          type="button"
          className={s.play}
          aria-label={song.playing ? 'Pause' : 'Play'}
          onClick={() => press('toggle')}
        >
          {song.playing ? <PauseIcon /> : <PlayIcon />}
        </button>
        <button
          type="button"
          aria-label="Next"
          disabled={!can('nexttrack')}
          onClick={() => press('nexttrack')}
        >
          <NextIcon />
        </button>
      </div>
    </>
  );
}

const OpenButton = () => (
  <button type="button" className={s.open} onClick={() => void app()?.call('show')}>
    Open
  </button>
);

function Art({ src, round }: { src: string; round?: boolean }) {
  const [broken, setBroken] = useState(false);
  return (
    <span className={round ? `${s.art} ${s.round}` : s.art}>
      {src && !broken ? <img src={src} alt="" onError={() => setBroken(true)} /> : <MusicIcon />}
    </span>
  );
}

function Next({
  rows,
  side,
  onAsk,
}: {
  rows: DesktopNext[];
  side: DesktopQueue['side'];
  onAsk: (ask: DesktopAsk) => void;
}) {
  if (!rows.length) return null;
  return (
    <section aria-label="Up next">
      <h2>Up next</h2>
      <ul>
        {rows.slice(0, SHOWN).map((x) => (
          <li key={x.index}>
            <button
              type="button"
              className={s.row}
              aria-label={`Play ${x.title} now`}
              onClick={() => onAsk({ jump: x.index, side })}
            >
              <Art src={x.art} />
              <span className={s.words}>
                <strong>{x.title}</strong>
                <span>{x.artist}</span>
              </span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Results({ text, onAsk }: { text: string; onAsk: (ask: DesktopAsk) => void }) {
  const wanted = useDebounced(text, 180);
  const [found, setFound] = useState<Found | null>(null);
  const [added, setAdded] = useState<string | null>(null);
  useEffect(() => {
    const stop = new AbortController();
    void find(wanted, stop.signal).then((now) => !stop.signal.aborted && setFound(now));
    return () => stop.abort();
  }, [wanted]);

  if (!found) return <p role="status">Searching…</p>;
  if (found.problem) return <p role="status">{found.problem}</p>;
  if (!found.rows.length)
    return found.text === text ? (
      <p role="status">Nothing in your library is called that.</p>
    ) : null;
  const row = (x: FoundRow) => (
    <li key={x.key}>
      <button
        type="button"
        className={s.row}
        aria-label={`Play ${x.title}, ${x.line}`}
        onClick={() => onAsk(x.ask)}
      >
        <Art src={x.art} round={x.kind === 'Artist'} />
        <span className={s.words}>
          <strong>{x.title}</strong>
          <span>{x.line}</span>
        </span>
      </button>
      <button
        type="button"
        className={s.add}
        aria-label={`Play ${x.title} next`}
        title="Play next"
        onClick={() => {
          onAsk({ ...x.ask, after: true } as DesktopAsk);
          setAdded(x.key);
        }}
      >
        {added === x.key ? 'Next' : <PlusIcon />}
      </button>
    </li>
  );
  return (
    <section aria-label="Found in your library">
      <ul
        onKeyDown={(e) => {
          const step = e.key === 'ArrowDown' ? 1 : e.key === 'ArrowUp' ? -1 : 0;
          if (!step) return;
          const all = [...e.currentTarget.querySelectorAll<HTMLElement>(`.${s.row}`)];
          const to = all[all.indexOf(document.activeElement as HTMLElement) + step];
          e.preventDefault();
          to?.focus();
        }}
      >
        {found.rows.map(row)}
      </ul>
    </section>
  );
}
