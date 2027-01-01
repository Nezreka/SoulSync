/**
 * what someone with a share link sees: what was shared and one button.
 * pressing Play uses a one-time link up and hands this tab the player, the
 * same one SoulSync has, with only the shared titles in it. a playlist link
 * stands too: Play starts a day of listening and the link is still
 * there tomorrow, and a mirror playlist link has no Play at all, only the
 * list of its songs. a listening party's link asks for a name and leads into
 * the room (party-room.tsx).
 */

import { useMutation, useQuery } from '@tanstack/react-query';
import { type FormEvent, type ReactNode, useCallback, useEffect, useState } from 'react';

import type { PlayItem } from '@/routes/player/-engine/types';

import { t as i18nT, useTranslation } from '@/i18n';
import { visitPositions } from '@/routes/player/-engine/browser';
import { clock } from '@/routes/player/-engine/timeline';
import { formatBytes } from '@/routes/player/-lib/downloads';
import { DownloadIcon, PlayIcon } from '@/routes/player/-ui/icons';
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

import { PartyRoom } from './party-room';
import s from './share-page.module.css';
import {
  comeBack,
  forgetVisit,
  linkFiles,
  lookAtLink,
  openLink,
  saveFile,
  type ShareCard,
  ShareError,
  type ShareVisitAnswer,
} from './share.api';

type View =
  | { at: 'loading' }
  | { at: 'closed'; words: string; retry: boolean; title?: string }
  | { at: 'door'; card: ShareCard }
  | { at: 'in'; visit: ShareVisitAnswer };

const AUDIO = new Set(['album', 'track', 'playlist', 'party']);
/** nothing's wrong with the link: the same again in a moment may work */
const FOR_NOW = new Set(['offline', 'failed', 'slow_down', 'full', 'pin']);
const goneFor = (e: unknown) => !(e instanceof ShareError && FOR_NOW.has(e.code));
const NAME_KEY = 'soulsync.share.name';

function nameBefore(): string {
  try {
    return localStorage.getItem(NAME_KEY) ?? '';
  } catch {
    return '';
  }
}

/**
 * the browser lets sound start only from a click, and Play has to ask the
 * server first. touching the players during the click keeps them allowed.
 */
function allowSound() {
  for (const kind of ['video', 'audio'] as const) getEngine().element(kind)?.load();
}

export function SharePage({ token }: { token: string }) {
  const { t } = useTranslation();
  const [view, setView] = useState<View>({ at: 'loading' });
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const load = useCallback(async () => {
    setView({ at: 'loading' });
    const closed = (e: unknown) =>
      setView({ at: 'closed', words: (e as Error).message, retry: !goneFor(e) });
    let visit: ShareVisitAnswer | null = null;
    try {
      visit = await comeBack(token);
    } catch (e) {
      if (e instanceof ShareError && e.code === 'over') {
        // a standing link's day ran out but the link itself stands: back to
        // the door. anything else that has ended stays ended, in its own words
        try {
          const card = await lookAtLink(token);
          if (card.kind === 'playlist' || card.kind === 'party') {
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

  /** out of the listening party. without words they left by themselves */
  const partyOver = useCallback(
    (words?: string) => {
      forgetVisit(token);
      getEngine().stop();
      if (words) setView({ at: 'closed', title: words, words: '', retry: false });
      else void load();
    },
    [token, load],
  );

  const enter = async (name?: string, pin?: string) => {
    setBusy(true);
    setProblem(null);
    allowSound();
    try {
      const visit = await openLink(token, name, pin);
      setView({ at: 'in', visit });
      if (!visit.room) playItems(visit.items);
    } catch (e) {
      // the PIN was turned on after this page came up
      if (e instanceof ShareError && e.code === 'pin')
        setView((was) => (was.at === 'door' ? { ...was, card: { ...was.card, pin: true } } : was));
      if (e instanceof ShareError && goneFor(e))
        setView({ at: 'closed', words: (e as Error).message, retry: false });
      else setProblem((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Frame wide={card?.wide ?? card?.art ?? null}>
      {view.at === 'loading' ? (
        <div
          className={s.spinner}
          role="status"
          aria-label={t('share.page.loading', { defaultValue: 'Loading' })}
        />
      ) : null}
      {view.at === 'closed' ? (
        <div className={s.closed} role="alert">
          <h1 className={s.closedTitle}>
            {view.title ?? t('share.page.nothingToPlay', { defaultValue: 'Nothing to play here' })}
          </h1>
          {view.words ? <p className={s.words}>{view.words}</p> : null}
          {view.retry ? (
            <button type="button" className={s.quiet} onClick={() => void load()}>
              {t('share.page.tryAgain', { defaultValue: 'Try again' })}
            </button>
          ) : null}
        </div>
      ) : null}
      {view.at === 'door' && view.card.kind === 'playlist' && view.card.mode === 'mirror' ? (
        <ListOnly card={view.card} />
      ) : null}
      {view.at === 'door' && view.card.kind === 'party' ? (
        <Hero card={view.card}>
          <NameForm
            busy={busy}
            pin={!!view.card.pin}
            onJoin={(name, pin) => void enter(name, pin)}
          />
          {problem ? (
            <p className={s.problem} role="alert">
              {problem}
            </p>
          ) : null}
          <p className={s.note}>
            {t('share.page.partyNote', {
              defaultValue:
                "You'll hear what everyone in the room hears, at the same moment. They see the name you type here.",
            })}
            {view.card.pin
              ? t('share.page.partyPinNote', {
                  defaultValue: ' The PIN comes from whoever sent you the link.',
                })
              : null}
          </p>
        </Hero>
      ) : null}
      {view.at === 'door' &&
      view.card.kind !== 'party' &&
      !(view.card.kind === 'playlist' && view.card.mode === 'mirror') ? (
        <Hero card={view.card}>
          <button type="button" className={s.play} onClick={() => void enter()} disabled={busy}>
            <PlayIcon />
            {busy
              ? t('share.page.opening', { defaultValue: 'Opening…' })
              : t('share.page.play', { defaultValue: 'Play' })}
          </button>
          {problem ? (
            <p className={s.problem} role="alert">
              {problem}
            </p>
          ) : null}
          {view.card.kind === 'playlist' ? (
            <p className={s.note}>
              {t('share.page.playlistNote', {
                defaultValue:
                  "This link stays live. Pressing Play gives you 24 hours, and when they're up you can open it again, as long as it stands.",
              })}
            </p>
          ) : (
            <p className={s.note}>
              {t('share.page.onceNote', {
                defaultValue:
                  'This link opens once. After you press Play you have 24 hours, as many times as you like, as long as this tab stays open.',
              })}
            </p>
          )}
        </Hero>
      ) : null}
      {view.at === 'in' && view.visit.room ? (
        <PartyRoom entered={view.visit.room} onOut={partyOver} />
      ) : null}
      {view.at === 'in' && !view.visit.room ? <Inside visit={view.visit} /> : null}
    </Frame>
  );
}

function NameForm({
  busy,
  pin,
  onJoin,
}: {
  busy: boolean;
  /** it also wants the party's four digits */
  pin: boolean;
  onJoin: (name: string, pin?: string) => void;
}) {
  const { t } = useTranslation();
  const [name, setName] = useState(nameBefore);
  const [digits, setDigits] = useState('');
  const ready = !!name.trim() && (!pin || digits.length === 4);
  const join = (ev: FormEvent) => {
    ev.preventDefault();
    if (busy || !ready) return;
    try {
      localStorage.setItem(NAME_KEY, name.trim());
    } catch {
      /* no storage: they type it again next time */
    }
    onJoin(name.trim(), pin ? digits : undefined);
  };
  const yourName = t('share.page.yourName', { defaultValue: 'Your name' });
  const pinLabel = t('share.page.pin', { defaultValue: 'PIN' });
  return (
    <form className={s.join} onSubmit={join}>
      <input
        className={s.name}
        value={name}
        maxLength={24}
        aria-label={yourName}
        placeholder={yourName}
        autoComplete="nickname"
        enterKeyHint="go"
        onChange={(ev) => setName(ev.target.value)}
      />
      {pin ? (
        <input
          className={`${s.name} ${s.pin}`}
          value={digits}
          maxLength={4}
          inputMode="numeric"
          autoComplete="off"
          aria-label={pinLabel}
          placeholder={pinLabel}
          enterKeyHint="go"
          onChange={(ev) => setDigits(ev.target.value.replace(/\D/g, ''))}
        />
      ) : null}
      <button type="submit" className={s.play} disabled={busy || !ready}>
        <PlayIcon />
        {busy
          ? t('share.page.opening', { defaultValue: 'Opening…' })
          : t('share.page.join', { defaultValue: 'Join' })}
      </button>
    </form>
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
  if (Number(n) === 0) return i18nT('share.page.specials', { defaultValue: 'Specials' });
  return i18nT('share.page.season', {
    defaultValue: 'Season {{number}}',
    number: Number(n),
  });
}

function Hero({ card, children }: { card: ShareCard; children: ReactNode }) {
  const { t } = useTranslation();
  return (
    <section
      className={s.hero}
      data-square={AUDIO.has(card.kind) ? 'true' : undefined}
      data-bare={card.kind === 'party' ? 'true' : undefined}
    >
      {card.art ? <Picture className={s.art} src={card.art} /> : null}
      <div className={s.text}>
        {card.by ? (
          <p className={s.by}>
            {card.kind === 'party'
              ? t('share.page.partyInvited', {
                  defaultValue: '{{name}} invited you to listen together',
                  name: card.by,
                })
              : t('share.page.sharedWith', {
                  defaultValue: '{{name}} shared this with you',
                  name: card.by,
                })}
          </p>
        ) : null}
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
  const { t } = useTranslation();
  const tracks = card.tracks ?? [];
  return (
    <>
      <Hero card={card}>
        <p className={s.note}>
          {t('share.page.mirrorNote', {
            defaultValue:
              'This playlist is shared as a list: the songs are here to see, and nothing plays from this server.',
          })}
        </p>
      </Hero>
      {tracks.length ? (
        <ol
          className={s.list}
          aria-label={t('share.page.tracksLabel', { defaultValue: 'The songs in this playlist' })}
        >
          {tracks.map((track, index) => (
            <li key={index} className={`${s.row} ${s.rowPlain}`}>
              <span className={s.number}>{index + 1}</span>
              <span className={s.rowText}>
                <span className={s.rowTitle}>{track.title}</span>
                {track.artist ? (
                  <span className={s.rowSub}>
                    {track.album ? `${track.artist} · ${track.album}` : track.artist}
                  </span>
                ) : null}
              </span>
              <span className={s.rowTime}>
                {track.duration_ms ? clock(track.duration_ms / 1000) : ''}
              </span>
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
  const { t } = useTranslation();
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
  const files = useQuery({
    queryKey: ['share-files'],
    queryFn: linkFiles,
    enabled: !!visit.files,
    staleTime: Infinity,
  });
  const save = useMutation({ mutationFn: saveFile });
  const whole = files.data?.all ?? files.data?.songs[0];
  const fileOf = new Map(files.data?.songs.map((f) => [String(f.id), f]));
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
          {state.item
            ? t('share.page.backToIt', { defaultValue: 'Back to it' })
            : begun
              ? t('share.page.keepGoing', { defaultValue: 'Keep going' })
              : t('share.page.play', { defaultValue: 'Play' })}
        </button>
        {whole ? (
          <button
            type="button"
            className={s.save}
            disabled={save.isPending}
            onClick={() => save.mutate(whole.url)}
          >
            <DownloadIcon />
            {files.data?.all
              ? t('share.page.downloadAll', { defaultValue: 'Download all' })
              : t('share.page.download', { defaultValue: 'Download' })}{' '}
            · {formatBytes(whole.size)}
          </button>
        ) : null}
        {save.error || files.error ? (
          <p className={`${s.note} ${s.problem}`} role="alert">
            {(save.error ?? files.error)?.message}
          </p>
        ) : null}
        {visit.kind === 'playlist' ? (
          <p className={s.note}>
            {t('share.page.yoursUntilPlaylist', {
              defaultValue:
                'Yours until {{until}}. The link stays live: when your day is up, open it again and press Play.',
              until: untilWords(visit.watch_until),
            })}
          </p>
        ) : (
          <p className={s.note}>
            {t('share.page.yoursUntilOnce', {
              defaultValue: 'Yours until {{until}}. Keep this tab open: closing it ends the link.',
              until: untilWords(visit.watch_until),
            })}
          </p>
        )}
      </Hero>
      {items.length > 1 ? (
        <ol
          className={s.list}
          aria-label={t('share.page.contentsLabel', { defaultValue: "What's in this link" })}
        >
          {items.map((item, index) => {
            const season = visit.kind === 'show' ? seasonOf(item) : null;
            const file = item.type === 'track' ? fileOf.get(String(item.id)) : undefined;
            return (
              <li key={`${item.type}:${item.id}`} className={s.item}>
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
                {file ? (
                  <button
                    type="button"
                    className={s.get}
                    aria-label={t('share.page.downloadItem', {
                      defaultValue: 'Download {{title}}',
                      title: item.title,
                    })}
                    title={t('share.page.downloadTip', {
                      defaultValue: 'Download · {{size}}',
                      size: formatBytes(file.size),
                    })}
                    disabled={save.isPending}
                    onClick={() => save.mutate(file.url)}
                  >
                    <DownloadIcon />
                  </button>
                ) : null}
              </li>
            );
          })}
        </ol>
      ) : null}
    </>
  );
}
