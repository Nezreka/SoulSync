/**
 * what someone with a share link sees: what was shared and one button.
 * pressing Play uses a one-time link up and hands this tab the player, the
 * same one SoulSync has, with only the shared titles in it. a playlist link
 * stands instead: Play starts a day of listening and the link is still
 * there tomorrow, and a mirror playlist link has no Play at all, only the
 * list of its songs.
 */

import { type ReactNode, useCallback, useEffect, useState } from 'react';

import type { PlayItem } from '@/routes/player/-engine/types';

import { visitPositions } from '@/routes/player/-engine/browser';
import { clock } from '@/routes/player/-engine/timeline';
import { PlayIcon } from '@/routes/player/-ui/icons';
import { NoticeHost } from '@/routes/player/-ui/notice';
import { FourKAskHost } from '@/routes/player/-ui/playback/fourk-ask';
import { MusicView } from '@/routes/player/-ui/playback/music-view';
import { ResumeAsk } from '@/routes/player/-ui/playback/resume';
import { TransportBar } from '@/routes/player/-ui/playback/transport-bar';
import {
  getEngine,
  playItems,
  usePlayer,
  useVideoOpen,
} from '@/routes/player/-ui/playback/use-player';
import { VideoPlayer } from '@/routes/player/-ui/playback/video-player';
import player from '@/routes/player/-ui/player.module.css';

import s from './share-page.module.css';
import {
  comeBack,
  lookAtLink,
  openLink,
  type ShareCard,
  ShareError,
  type ShareVisitAnswer,
} from './share.api';

type View =
  | { at: 'loading' }
  | { at: 'closed'; words: string; retry: boolean }
  | { at: 'door'; card: ShareCard }
  | { at: 'in'; visit: ShareVisitAnswer };

const AUDIO = new Set(['album', 'track', 'playlist']);

/**
 * the browser lets sound start only from a click, and Play has to ask the
 * server first. touching the players during the click keeps them allowed.
 */
function allowSound() {
  for (const kind of ['video', 'audio'] as const) getEngine().element(kind)?.load();
}

export function SharePage({ token }: { token: string }) {
  const [view, setView] = useState<View>({ at: 'loading' });
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const load = useCallback(async () => {
    setView({ at: 'loading' });
    const closed = (e: unknown) => {
      const offline =
        e instanceof ShareError && ['offline', 'failed', 'slow_down'].includes(e.code);
      setView({ at: 'closed', words: (e as Error).message, retry: offline });
    };
    let visit: ShareVisitAnswer | null = null;
    try {
      visit = await comeBack(token);
    } catch (e) {
      if (e instanceof ShareError && e.code === 'over') {
        // a standing link's day ran out but the link itself stands: back to
        // the door. anything else that has ended stays ended, in its own words
        try {
          const card = await lookAtLink(token);
          if (card.kind === 'playlist') {
            setView({ at: 'door', card });
            return;
          }
        } catch {
          /* the look said no too */
        }
        closed(e);
        return;
      }
      closed(e);
      return;
    }
    if (visit) {
      setView({ at: 'in', visit });
      return;
    }
    try {
      setView({ at: 'door', card: await lookAtLink(token) });
    } catch (e) {
      closed(e);
    }
  }, [token]);
  useEffect(() => void load(), [load]);

  const card = view.at === 'door' ? view.card : view.at === 'in' ? view.visit : null;
  useEffect(() => {
    if (card) document.title = card.title;
  }, [card]);

  const enter = async () => {
    setBusy(true);
    setProblem(null);
    allowSound();
    try {
      const visit = await openLink(token);
      setView({ at: 'in', visit });
      playItems(visit.items);
    } catch (e) {
      const gone = e instanceof ShareError && !['offline', 'failed', 'slow_down'].includes(e.code);
      if (gone) setView({ at: 'closed', words: (e as Error).message, retry: false });
      else setProblem((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Frame wide={card?.wide ?? card?.art ?? null}>
      {view.at === 'loading' ? (
        <div className={s.spinner} role="status" aria-label="Loading" />
      ) : null}
      {view.at === 'closed' ? (
        <div className={s.closed} role="alert">
          <h1 className={s.closedTitle}>Nothing to play here</h1>
          <p className={s.words}>{view.words}</p>
          {view.retry ? (
            <button type="button" className={s.quiet} onClick={() => void load()}>
              Try again
            </button>
          ) : null}
        </div>
      ) : null}
      {view.at === 'door' && view.card.kind === 'playlist' && view.card.mode === 'mirror' ? (
        <ListOnly card={view.card} />
      ) : null}
      {view.at === 'door' && !(view.card.kind === 'playlist' && view.card.mode === 'mirror') ? (
        <Hero card={view.card}>
          <button type="button" className={s.play} onClick={() => void enter()} disabled={busy}>
            <PlayIcon />
            {busy ? 'Opening…' : 'Play'}
          </button>
          {problem ? (
            <p className={s.problem} role="alert">
              {problem}
            </p>
          ) : null}
          {view.card.kind === 'playlist' ? (
            <p className={s.note}>
              This link stays live. Pressing Play gives you 24 hours, and when they're up you can
              open it again, as long as it stands.
            </p>
          ) : (
            <p className={s.note}>
              This link opens once. After you press Play you have 24 hours, as many times as you
              like, as long as this tab stays open.
            </p>
          )}
        </Hero>
      ) : null}
      {view.at === 'in' ? <Inside visit={view.visit} /> : null}
    </Frame>
  );
}

function Frame({ wide, children }: { wide: string | null; children: ReactNode }) {
  const playing = !!usePlayer().item;
  return (
    <div
      className={`${player.app} ${s.root}`}
      data-player-root
      data-share
      data-bar={playing ? 'true' : undefined}
    >
      <main className={s.main}>
        {wide ? <Picture className={s.behind} src={wide} /> : null}
        {children}
      </main>
      {playing ? <TransportBar /> : null}
      <VideoPlayer />
      <MusicView />
      <ResumeAsk />
      <NoticeHost />
      <FourKAskHost />
    </div>
  );
}

/** a picture that isn't there leaves no broken frame */
function Picture({ src, className }: { src: string; className: string }) {
  const [gone, setGone] = useState(false);
  if (gone) return null;
  return (
    <img className={className} src={src} alt="" loading="lazy" onError={() => setGone(true)} />
  );
}

/** a whole show's list says where each season starts */
function seasonOf(item: PlayItem | undefined): string | null {
  const n = item?.subtitle?.match(/\bS(\d+) ?E\d+/)?.[1];
  if (n === undefined) return null;
  return Number(n) === 0 ? 'Specials' : `Season ${Number(n)}`;
}

function Hero({ card, children }: { card: ShareCard; children: ReactNode }) {
  return (
    <section className={s.hero} data-square={AUDIO.has(card.kind) ? 'true' : undefined}>
      {card.art ? <Picture className={s.art} src={card.art} /> : null}
      <div className={s.text}>
        {card.by ? <p className={s.by}>{card.by} shared this with you</p> : null}
        <h1 className={s.title}>{card.title}</h1>
        {card.subtitle ? <p className={s.sub}>{card.subtitle}</p> : null}
        {card.overview ? <p className={s.overview}>{card.overview}</p> : null}
        {children}
      </div>
    </section>
  );
}

/** a mirror playlist link: the songs to read, and nothing to press */
function ListOnly({ card }: { card: ShareCard }) {
  const tracks = card.tracks ?? [];
  return (
    <>
      <Hero card={card}>
        <p className={s.note}>
          This playlist is shared as a list: the songs are here to see, and nothing plays from this
          server. Add the link to your own SoulSync and it plays from your library.
        </p>
      </Hero>
      {tracks.length ? (
        <ol className={s.list} aria-label="The songs in this playlist">
          {tracks.map((t, index) => (
            <li key={index} className={`${s.row} ${s.rowPlain}`}>
              <span className={s.number}>{index + 1}</span>
              <span className={s.rowText}>
                <span className={s.rowTitle}>{t.title}</span>
                {t.artist ? (
                  <span className={s.rowSub}>
                    {t.album ? `${t.artist} · ${t.album}` : t.artist}
                  </span>
                ) : null}
              </span>
              <span className={s.rowTime}>{t.duration_ms ? clock(t.duration_ms / 1000) : ''}</span>
            </li>
          ))}
        </ol>
      ) : null}
    </>
  );
}

/** when the day is up, in this person's own clock */
function untilWords(seconds: number): string {
  return new Date(seconds * 1000).toLocaleString(undefined, {
    weekday: 'long',
    hour: 'numeric',
    minute: '2-digit',
  });
}

function Inside({ visit }: { visit: ShareVisitAnswer }) {
  const state = usePlayer();
  const [, setOpen] = useVideoOpen();
  const { items } = visit;
  const now = state.item ? state.queue.index : -1;
  const at = visitPositions();
  const seen = (i: PlayItem) => at[`${i.type}:${i.id}`];
  // nothing playing: Play goes on from the first one not finished yet
  const next = Math.max(
    0,
    items.findIndex((i) => !seen(i)?.finished),
  );
  const begun = items.some((i) => seen(i));
  const play = (index: number) => {
    const same = state.item && items[index] && state.item.id === items[index].id;
    if (same) setOpen(true);
    else playItems(items, index);
  };
  return (
    <>
      <Hero card={visit}>
        <button
          type="button"
          className={s.play}
          onClick={() => (state.item ? setOpen(true) : play(next))}
        >
          <PlayIcon />
          {state.item ? 'Back to it' : begun ? 'Keep going' : 'Play'}
        </button>
        {visit.kind === 'playlist' ? (
          <p className={s.note}>
            Yours until {untilWords(visit.watch_until)}. The link stays live: when your day is up,
            open it again and press Play.
          </p>
        ) : (
          <p className={s.note}>
            Yours until {untilWords(visit.watch_until)}. Keep this tab open: closing it ends the
            link.
          </p>
        )}
      </Hero>
      {items.length > 1 ? (
        <ol className={s.list} aria-label="What's in this link">
          {items.map((item, index) => {
            const season = visit.kind === 'show' ? seasonOf(item) : null;
            return (
              <li key={`${item.type}:${item.id}`}>
                {season && season !== seasonOf(items[index - 1]) ? (
                  <h2 className={s.season}>{season}</h2>
                ) : null}
                <button
                  type="button"
                  className={s.row}
                  data-now={state.item && index === now ? 'true' : undefined}
                  data-done={seen(item)?.finished ? 'true' : undefined}
                  onClick={() => play(index)}
                >
                  {item.type === 'track' ? (
                    <span className={s.number}>{index + 1}</span>
                  ) : (
                    <span className={s.still}>
                      {item.backdrop || item.artwork ? (
                        <Picture className={s.stillArt} src={(item.backdrop ?? item.artwork)!} />
                      ) : null}
                    </span>
                  )}
                  <span className={s.rowText}>
                    <span className={s.rowTitle}>{item.title}</span>
                    {item.subtitle ? <span className={s.rowSub}>{item.subtitle}</span> : null}
                  </span>
                  <span className={s.rowTime}>{item.duration ? clock(item.duration) : ''}</span>
                </button>
              </li>
            );
          })}
        </ol>
      ) : null}
    </>
  );
}
