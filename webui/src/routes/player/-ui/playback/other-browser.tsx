/**
 * what plays in another browser of yours: a bar where this one's would be
 * while nothing plays here, and a sheet to drive it, with its queue. "Move it
 * here" takes the queue over at the same moment of the song.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState, useSyncExternalStore } from 'react';

import { hasOthers } from '../../-engine/driven';
import { remoteImage } from '../../-lib/images';
import {
  type OtherBrowser,
  otherBrowserQuery,
  otherBrowsersQuery,
  queueToTake,
  tellBrowser,
  useOtherBrowserNews,
} from '../../-lib/other-browsers';
import { NextIcon, PauseIcon, PlayIcon, PrevIcon } from '../icons';
import { notify } from '../notice';
import { RetryImg } from '../retry-img';
import { Sheet } from '../sheet';
import f from '../sheet.module.css';
import { VolumeIcon } from './icons';
import c from './other-browser.module.css';
import s from './playback.module.css';
import { SeekBar } from './seek-bar';
import { playItems, usePlayer } from './use-player';

/** a browser this quiet after an order didn't get it */
const ANSWER_MS = 7_000;
const SHOWN = 100;

type Tell = Parameters<typeof tellBrowser>[2];

function useTell(session: string, name: string) {
  const qc = useQueryClient();
  return async (order: Tell) => {
    try {
      await tellBrowser(qc, session, order);
    } catch (e) {
      notify(e instanceof Error && e.message ? e.message : `${name} didn't answer`, 'error');
      return;
    }
    if (order.action === 'stop') return;
    const at = Date.now();
    window.setTimeout(() => {
      void qc
        .fetchQuery({ ...otherBrowserQuery(session), staleTime: 0 })
        .then((b) => {
          if (b.seen * 1000 > Date.now() - at) notify(`${name} didn't answer`, 'error');
        })
        .catch(() => undefined);
    }, ANSWER_MS);
  };
}

function Art({ src }: { src: string | null }) {
  const art = remoteImage(src);
  return art ? <RetryImg className={c.art} src={art} alt="" /> : <span className={c.art} />;
}

function Words({ title, sub }: { title: string | null; sub: string | null }) {
  return (
    <span className={s.queueText}>
      <span className={s.queueName}>{title}</span>
      {sub ? <span className={s.queueSub}>{sub}</span> : null}
    </span>
  );
}

/** its place in the song, moving on between answers */
function Place({ b, at, tell }: { b: OtherBrowser; at: number; tell: (o: Tell) => void }) {
  const [, tick] = useState(0);
  useEffect(() => {
    if (!b.now.playing) return;
    const t = window.setInterval(() => tick((n) => n + 1), 500);
    return () => window.clearInterval(t);
  }, [b.now.playing]);
  if (b.now.live || !b.now.duration) return null;
  const on = b.now.position + (b.now.playing ? Math.max(0, Date.now() - at) / 1000 : 0);
  return (
    <SeekBar
      position={Math.min(on, b.now.duration)}
      duration={b.now.duration}
      onSeek={(t) => tell({ action: 'seek', args: { ms: Math.round(t * 1000) } })}
    />
  );
}

function Volume({ b, tell }: { b: OtherBrowser; tell: (o: Tell) => void }) {
  // sent once it's let go, or a drag is a hundred orders
  const [held, setHeld] = useState<number | null>(null);
  if (b.volume === null) return null;
  const shown = held ?? (b.muted ? 0 : b.volume);
  const done = () => {
    if (held !== null) tell({ action: 'volume', args: { percent: held } });
    setHeld(null);
  };
  return (
    <div className={`${s.volume} ${c.volume}`}>
      <VolumeIcon level={shown === 0 ? 0 : shown < 50 ? 1 : 2} />
      <input
        className={s.volumeRange}
        type="range"
        min={0}
        max={100}
        value={shown}
        aria-label={`Volume on ${b.name}`}
        aria-valuetext={`${shown}%`}
        onChange={(e) => setHeld(Number(e.target.value))}
        onPointerUp={done}
        onKeyUp={done}
        onBlur={done}
        style={{ '--fill': `${shown}%`, '--full': '100%' } as React.CSSProperties}
      />
    </div>
  );
}

function Controls({ b, tell }: { b: OtherBrowser; tell: (o: Tell) => void }) {
  return (
    <div className={s.controls}>
      <button
        type="button"
        className={s.ctl}
        aria-label="Previous"
        disabled={b.now.live}
        onClick={() => tell({ action: 'prev' })}
        data-nav
      >
        <PrevIcon />
      </button>
      <button
        type="button"
        className={s.playBtn}
        aria-label={b.now.playing ? 'Pause' : 'Play'}
        onClick={() => tell({ action: b.now.playing ? 'pause' : 'play' })}
        data-nav
      >
        {b.now.playing ? <PauseIcon /> : <PlayIcon />}
      </button>
      <button
        type="button"
        className={s.ctl}
        aria-label="Next"
        disabled={b.now.live}
        onClick={() => tell({ action: 'next' })}
        data-nav
      >
        <NextIcon />
      </button>
    </div>
  );
}

// ── the sheet ─────────────────────────────────────────────────────────

let open: string | null = null;
const listeners = new Set<() => void>();
export function openOtherBrowser(session: string | null) {
  open = session;
  listeners.forEach((l) => l());
}
const useOpen = () =>
  useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => open,
    () => null,
  );

function OtherSheet({ session, onClose }: { session: string; onClose: () => void }) {
  const q = useQuery(otherBrowserQuery(session));
  const b = q.data;
  const room = usePlayer().room;
  const name = b?.name ?? 'Another browser';
  const send = useTell(session, name);
  const tell = (order: Tell) => void send(order);

  if (!b || q.isError)
    return (
      <Sheet title={name} onClose={onClose}>
        <p className={c.quiet}>{q.isError ? "It isn't playing any more." : 'Asking what plays…'}</p>
      </Sheet>
    );

  const queue = b.queue;
  const next = queue ? queue.items.slice(queue.index - queue.first + 1) : [];
  const move = () => {
    if (!queue?.items.length) return;
    const { items, index } = queueToTake(queue);
    const past = b.now.playing ? (Date.now() - q.dataUpdatedAt) / 1000 : 0;
    // there first: two of them never play at once
    tell({ action: 'stop' });
    onClose();
    playItems(items, index, { startAt: b.now.position + past });
  };

  return (
    <Sheet
      title={b.name}
      subtitle={b.same_browser ? 'Another tab of this browser' : undefined}
      onClose={onClose}
      calm
      footer={
        // a listening party here has its own queue
        room || queue?.fixed ? null : (
          <button
            type="button"
            className={f.btnPrimary}
            disabled={!queue?.items.length}
            onClick={move}
            data-nav
          >
            Move it here
          </button>
        )
      }
    >
      <div className={s.now}>
        <Art src={b.now.artwork} />
        <Words title={b.now.title} sub={b.now.subtitle} />
      </div>
      <Place b={b} at={q.dataUpdatedAt} tell={tell} />
      <Controls b={b} tell={tell} />
      <Volume b={b} tell={tell} />
      {next.length ? (
        <>
          <h3
            className={s.queueLabel}
          >{`Next up · ${(queue!.total - queue!.index - 1).toLocaleString()}`}</h3>
          <ol className={s.queueList}>
            {next.slice(0, SHOWN).map((x, i) => (
              <li key={`${x.item_type}:${x.item_id}:${i}`} className={s.queueRow}>
                <button
                  type="button"
                  className={s.queuePlay}
                  onClick={() =>
                    tell({
                      action: 'jump',
                      args: { index: queue!.index + 1 + i, item_id: x.item_id },
                    })
                  }
                  data-nav
                >
                  <Art src={x.meta.artwork ?? null} />
                  <Words title={x.meta.title ?? null} sub={x.meta.subtitle ?? null} />
                </button>
              </li>
            ))}
          </ol>
        </>
      ) : null}
    </Sheet>
  );
}

export function OtherBrowserHost() {
  const session = useOpen();
  useOtherBrowserNews();
  return session ? (
    <OtherSheet key={session} session={session} onClose={() => openOtherBrowser(null)} />
  ) : null;
}

/** the bar while nothing plays here and another browser of yours does */
export function useElsewhere(): { b: OtherBrowser; at: number } | null {
  const q = useQuery({ ...otherBrowsersQuery(), enabled: hasOthers() });
  // paused from here (or there) it stays, to play on
  const [kept, setKept] = useState<string | null>(null);
  const b = q.data?.find((x) => x.now.playing) ?? q.data?.find((x) => x.session === kept) ?? null;
  const on = b?.now.playing ? b.session : null;
  useEffect(() => {
    if (on) setKept(on);
  }, [on]);
  return b ? { b, at: q.dataUpdatedAt } : null;
}

export function ElsewhereBar({ b, at }: { b: OtherBrowser; at: number }) {
  const send = useTell(b.session, b.name);
  const tell = (order: Tell) => void send(order);
  return (
    <section className={s.bar} aria-label={`Playing on ${b.name}`}>
      <button
        type="button"
        className={`${s.now} ${c.open}`}
        onClick={() => openOtherBrowser(b.session)}
        data-nav
      >
        <Art src={b.now.artwork} />
        <Words title={b.now.title} sub={b.now.subtitle} />
      </button>
      <div className={s.center}>
        <Controls b={b} tell={tell} />
        <Place b={b} at={at} tell={tell} />
      </div>
      <div className={s.end}>
        <button
          type="button"
          className={c.where}
          onClick={() => openOtherBrowser(b.session)}
          data-nav
        >
          {`Playing on ${b.name}`}
        </button>
      </div>
    </section>
  );
}
