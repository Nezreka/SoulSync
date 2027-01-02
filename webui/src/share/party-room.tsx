/**
 * a listening party for someone who came by link: what's on, who's there,
 * what comes next, a chat, and asking for a song where the host allows it.
 * the music follows the room as it does for everyone (-lib/listening.ts);
 * only the calls behind it are a guest's own. a jukebox plays on the host's
 * device: here it's only for picking.
 */

import { type FormEvent, useEffect, useRef, useState } from 'react';

import type { WatchParty } from '@/routes/player/-player.api';

import { t as i18nT, useTranslation } from '@/i18n';
import { remoteImage } from '@/routes/player/-lib/images';
import {
  addSongs,
  enterAsGuest,
  leaveListening,
  type ListeningRoom,
  playsElsewhere,
  roomLine,
  roomNow,
  useListening,
} from '@/routes/player/-lib/listening';
import { PlayIcon } from '@/routes/player/-ui/icons';
import { QueueList } from '@/routes/player/-ui/playback/queue-list';
import { getEngine, usePlayer, useVideoOpen } from '@/routes/player/-ui/playback/use-player';
import {
  Chat,
  ComingUp,
  Listeners,
  SongLine,
  Suggestions,
} from '@/routes/player/-ui/social/listen-together';

import { HostLibrary } from './host-library';
import p from './party-room.module.css';
import s from './share-page.module.css';
import { findSongs, type FoundSong, guestCalls } from './share.api';

const TYPED_MS = 300;

export function PartyRoom({
  entered,
  onOut,
}: {
  entered: { party: WatchParty; sent: number; got: number };
  onOut: (words?: string) => void;
}) {
  const room = useListening();
  const out = useRef(onOut);
  out.current = onOut;
  useEffect(() => {
    enterAsGuest(entered, guestCalls, (words) => out.current(words));
  }, [entered]);
  return room ? <Room room={room} /> : null;
}

function Room({ room }: { room: ListeningRoom }) {
  const { t } = useTranslation();
  const state = usePlayer();
  const [, setOpen] = useVideoOpen();
  const { party } = room;
  const { song } = roomNow(room);
  const item = state.item;
  const line = roomLine(room, item);
  const art = remoteImage(song?.artwork);
  const canAdd = party.music?.can_add ?? 'no';
  // the browser starts sound only from a click: after a refresh that's this one
  const quiet = playsElsewhere(party);
  const waiting =
    !quiet && (room.away || (party.status === 'playing' && state.status === 'paused'));
  const pick =
    canAdd === 'no' ? (
      <p className={s.note}>
        {t('share.party.hostPicks', { defaultValue: 'The host picks the songs.' })}
      </p>
    ) : (
      <FindSong suggest={canAdd === 'suggest'} />
    );
  return (
    <div className={p.room}>
      <section
        className={p.now}
        aria-label={t('share.party.nowLabel', { defaultValue: "What's on" })}
      >
        {quiet ? (
          <div className={p.cover} data-still="true">
            {art ? <img src={art} alt="" /> : null}
          </div>
        ) : (
          <button
            type="button"
            className={p.cover}
            aria-label={t('share.party.openPlayer', { defaultValue: 'Open the full player' })}
            onClick={() => setOpen(true)}
          >
            {art ? <img src={art} alt="" /> : null}
          </button>
        )}
        <p className={s.by}>{party.title}</p>
        <h1 className={p.song}>
          {song
            ? song.may_play
              ? song.title
              : t('share.party.cantPlay', { defaultValue: "A song that can't play here" })
            : t('share.party.nothingOn', { defaultValue: 'Nothing on yet' })}
        </h1>
        {song?.artist ? <p className={s.sub}>{song.artist}</p> : null}
        {waiting ? (
          <button type="button" className={s.play} onClick={() => getEngine().resume()}>
            <PlayIcon />
            {t('share.party.listen', { defaultValue: 'Listen' })}
          </button>
        ) : null}
        {quiet ? (
          <p className={s.note}>
            {t('share.party.playsOnHost', {
              defaultValue: "It plays on {{name}}'s device. You pick.",
              name: party.host_profile.name,
            })}
          </p>
        ) : null}
        {line && !waiting ? <p className={s.note}>{line}</p> : null}
        {party.status === 'paused' ? (
          <p className={s.note}>
            {t('share.party.paused', { defaultValue: 'Paused for everyone.' })}
          </p>
        ) : null}
        <Listeners room={room} />
        <button type="button" className={s.quiet} onClick={() => void leaveListening()}>
          {t('share.party.leave', { defaultValue: 'Leave' })}
        </button>
      </section>
      <section
        className={p.side}
        aria-label={t('share.party.roomLabel', { defaultValue: 'The room' })}
      >
        {/* picking is what they came for: that's first */}
        {quiet ? pick : null}
        {quiet ? (
          <ComingUp room={room} />
        ) : (
          <>
            <h2 className={p.head}>{t('share.party.nextUp', { defaultValue: 'Next up' })}</h2>
            {state.queue.index + 1 < state.queue.items.length ? (
              <QueueList state={state} className={p.queue} times />
            ) : (
              <p className={s.note}>
                {t('share.party.nothingAfter', { defaultValue: 'Nothing after this.' })}
              </p>
            )}
          </>
        )}
        <Suggestions room={room} />
        {quiet ? null : pick}
        <Chat room={room} />
      </section>
    </div>
  );
}

function FindSong({ suggest }: { suggest: boolean }) {
  const { t } = useTranslation();
  const [text, setText] = useState('');
  const [found, setFound] = useState<FoundSong[] | null>(null);
  const [words, setWords] = useState<string | null>(null);
  const [sent, setSent] = useState<number[]>([]);
  const q = text.trim();

  useEffect(() => {
    if (q.length < 2) {
      setFound(null);
      setWords(null);
      return undefined;
    }
    const stop = new AbortController();
    const timer = window.setTimeout(() => {
      findSongs(q, stop.signal)
        .then((songs) => {
          setFound(songs);
          setWords(
            songs.length
              ? null
              : i18nT('share.party.nothingCalled', {
                  defaultValue: 'Nothing here called {{query}}',
                  query: q,
                }),
          );
        })
        .catch((e: Error) => {
          if (stop.signal.aborted) return;
          setFound(null);
          setWords(e.message);
        });
    }, TYPED_MS);
    return () => {
      window.clearTimeout(timer);
      stop.abort();
    };
  }, [q]);

  const add = async (song: FoundSong) => {
    setSent((was) => [...was, song.track_id]);
    const ok = await addSongs(
      [{ type: 'track', id: String(song.track_id), title: song.title }],
      'end',
    );
    if (!ok) setSent((was) => was.filter((x) => x !== song.track_id));
  };

  const list = (songs: FoundSong[]) => (
    <ul className={p.found} aria-label={t('share.party.songsLabel', { defaultValue: 'Songs' })}>
      {songs.map((x) => {
        const done = sent.includes(x.track_id);
        return (
          <li key={x.track_id}>
            <SongLine song={{ ...x, may_play: true }}>
              <button
                type="button"
                className={p.add}
                aria-label={
                  suggest
                    ? t('share.party.suggestItem', {
                        defaultValue: 'Suggest {{title}}',
                        title: x.title,
                      })
                    : t('share.party.addItem', { defaultValue: 'Add {{title}}', title: x.title })
                }
                disabled={done}
                onClick={() => void add(x)}
              >
                {done
                  ? suggest
                    ? t('share.party.suggested', { defaultValue: 'Suggested' })
                    : t('share.party.added', { defaultValue: 'Added' })
                  : suggest
                    ? t('share.party.suggest', { defaultValue: 'Suggest' })
                    : t('share.party.add', { defaultValue: 'Add' })}
              </button>
            </SongLine>
          </li>
        );
      })}
    </ul>
  );

  const label = suggest
    ? t('share.party.suggestSong', { defaultValue: 'Suggest a song' })
    : t('share.party.addSong', { defaultValue: 'Add a song' });
  return (
    <>
      <h2 className={p.head}>{label}</h2>
      <form role="search" onSubmit={(ev: FormEvent) => ev.preventDefault()}>
        <input
          className={`${s.name} ${p.field}`}
          type="search"
          value={text}
          maxLength={100}
          aria-label={label}
          placeholder={t('share.party.findPlaceholder', { defaultValue: 'Title or artist' })}
          onChange={(ev) => setText(ev.target.value)}
        />
      </form>
      {words ? (
        <p className={s.note} role="status">
          {words}
        </p>
      ) : null}
      {found?.length ? list(found) : null}
      {q ? null : <HostLibrary songs={list} />}
    </>
  );
}
