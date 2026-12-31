/**
 * listening together, on the page: starting a room from what plays (or from
 * a menu), the room itself (who's here, who adds, what was suggested, a chat),
 * and the small button that says you're in one. the music side of it is
 * -lib/listening.ts.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useId, useRef, useState, useSyncExternalStore } from 'react';

import { currentPlace } from '@/platform/place';
import { QrImage } from '@/platform/qr/qr-image';
import { visiting } from '@/platform/share-visit';
import { appURL } from '@/platform/url-base';

import type { PlayerState } from '../../-engine/engine';
import type { PlayItem } from '../../-engine/types';
import type { PartyAdds, PartySong, PartySound } from '../../-player.api';
import type { SocialPerson } from '../../-player.types';

import { remoteImage } from '../../-lib/images';
import {
  changeRoomSong,
  endListening,
  forgetRoomBefore,
  joinListening,
  leaveListening,
  type ListeningRoom,
  playItHere,
  playsElsewhere,
  putGuestOut,
  roomBefore,
  roomNow,
  sayInRoom,
  setSound as setRoomSound,
  showListeningRoom,
  startListening,
  steers,
  tellRoom,
  useListening,
  useListeningSheet,
} from '../../-lib/listening';
import { songCount } from '../../-lib/playlists';
import {
  createShareLink,
  endShareLink,
  setPartyPin,
  shareLinksQuery,
} from '../../-lib/share-links';
import { socialPeopleQuery, watchPartyApi } from '../../-player.api';
import { CheckIcon } from '../icons';
import { notify } from '../notice';
import { usePlayer } from '../playback/use-player';
import { Choices, Row } from '../settings/kit';
import { CopyLink, Made } from '../share-link';
import c from '../share-link.module.css';
import { Sheet } from '../sheet';
import f from '../sheet.module.css';
import { Avatar } from './avatar';
import { JukeboxControls } from './jukebox-controls';
import s from './listen-together.module.css';
import { useSocial } from './reactions';
import e from './social.module.css';

// ── starting one ──────────────────────────────────────────────────────

export interface ListenAsk {
  items: PlayItem[];
  index: number;
  /** seconds into it: what plays already goes on */
  position?: number;
  title?: string;
}

let ask: ListenAsk | null = null;
const listeners = new Set<() => void>();

export function openListenTogether(next: ListenAsk | null) {
  ask = next;
  listeners.forEach((l) => l());
}

const useAsk = () =>
  useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => ask,
    () => null,
  );

/** a room is for people on this server, with its own library */
export const canListenTogether = () => !visiting() && currentPlace() === null;

const ADDS: { value: PartyAdds; label: string }[] = [
  { value: 'host', label: 'Host' },
  { value: 'suggest', label: 'Others suggest' },
  { value: 'everyone', label: 'Everyone' },
];
const SOUND: { value: PartySound; label: string }[] = [
  { value: 'all', label: 'Everyone' },
  { value: 'host', label: 'One device' },
];
const HEARD: Record<PartySound, string> = {
  all: 'Everyone hears the same song at the same time, each on their own device.',
  host: 'A jukebox: only this device plays. Everyone else picks songs on theirs, and they take turns.',
};
const CONTROL: { value: 'host' | 'everyone'; label: string }[] = [
  { value: 'host', label: 'Host' },
  { value: 'everyone', label: 'Everyone' },
];

/** faces to pick from. ``onPick`` says who, picked or not */
function People({
  list,
  title,
  chosen,
  onPick,
}: {
  list: SocialPerson[];
  title: string;
  chosen: number[];
  onPick: (id: number) => void;
}) {
  const label = useId();
  if (!list.length) return null;
  return (
    <>
      <h3 className={s.label} id={label}>
        {title}
      </h3>
      <div className={e.people} role="group" aria-labelledby={label}>
        {list.map((p) => {
          const on = chosen.includes(p.id);
          return (
            <label key={p.id} className={e.person} data-on={on ? 'true' : undefined}>
              <input
                type="checkbox"
                className={e.personBox}
                checked={on}
                onChange={() => onPick(p.id)}
                data-nav
              />
              <span className={e.personFace}>
                <Avatar who={p} size={48} />
                <span className={e.personCheck} aria-hidden="true">
                  <CheckIcon />
                </span>
              </span>
              <span className={e.personName}>{p.name}</span>
            </label>
          );
        })}
      </div>
    </>
  );
}

function StartSheet({ from, onClose }: { from: ListenAsk; onClose: () => void }) {
  const social = useSocial();
  const people = useQuery({ ...socialPeopleQuery(), enabled: !!social });
  const [title, setTitle] = useState(from.title ?? '');
  const [adds, setAdds] = useState<PartyAdds>('suggest');
  const [sound, setSound] = useState<PartySound>('all');
  const [control, setControl] = useState<'host' | 'everyone'>('host');
  const [invite, setInvite] = useState<number[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const list = people.data ?? [];

  const start = async () => {
    setBusy(true);
    setError(null);
    try {
      const left = await startListening(from.items, from.index, {
        title: title.trim() || undefined,
        adds,
        sound,
        control,
        invite,
        position: from.position,
      });
      onClose();
      if (left > 0) notify(`${songCount(left)} left out: they aren't in the library`);
      showListeningRoom();
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : "Couldn't start it");
      setBusy(false);
    }
  };

  return (
    <Sheet
      title="Listen together"
      subtitle={HEARD[sound]}
      onClose={onClose}
      wide
      footer={
        <>
          {error ? (
            <p className={f.error} role="alert">
              {error}
            </p>
          ) : null}
          <button type="button" className={f.btn} onClick={onClose} data-nav>
            Cancel
          </button>
          <button
            type="button"
            className={f.btnPrimary}
            disabled={busy}
            onClick={() => void start()}
            data-nav
          >
            {busy ? 'Starting…' : sound === 'host' ? 'Start the jukebox' : 'Start listening'}
          </button>
        </>
      }
    >
      <label className={f.field}>
        Name
        <input
          className={f.input}
          value={title}
          maxLength={120}
          placeholder="Listening together"
          onChange={(ev) => setTitle(ev.target.value)}
        />
      </label>
      <Row label="Who hears it" stacked>
        <Choices
          label="Who hears it"
          options={SOUND}
          value={sound}
          onPick={(v) => {
            setSound(v);
            // everyone picking is what a jukebox is for
            setAdds(v === 'host' ? 'everyone' : 'suggest');
          }}
        />
      </Row>
      <Row label="Who adds songs" stacked>
        <Choices label="Who adds songs" options={ADDS} value={adds} onPick={setAdds} />
      </Row>
      <Row label="Who skips, pauses and seeks" stacked>
        <Choices
          label="Who skips, pauses and seeks"
          options={CONTROL}
          value={control}
          onPick={setControl}
        />
      </Row>
      <People
        list={list}
        title="Invite"
        chosen={invite}
        onPick={(id) =>
          setInvite((was) => (was.includes(id) ? was.filter((x) => x !== id) : [...was, id]))
        }
      />
    </Sheet>
  );
}

// ── the room ──────────────────────────────────────────────────────────

/** somebody whose player asked for the room in the last minute */
const HERE_SEC = 60;

export function peopleHere(room: ListeningRoom) {
  return room.party.members.filter((m) => room.party.server_now - m.seen_at < HERE_SEC);
}

function copyInvite(id: string) {
  const link = new URL(
    appURL(`/player/watching?party=${encodeURIComponent(id)}`),
    window.location.origin,
  ).href;
  // no clipboard on plain http
  if (!navigator.clipboard) {
    window.prompt('Copy this invite link', link);
    return;
  }
  navigator.clipboard
    .writeText(link)
    .then(() => notify('Invite link copied'))
    .catch(() => window.prompt('Copy this invite link', link));
}

export function SongLine({
  song,
  line,
  children,
}: {
  song: Pick<PartySong, 'title' | 'artist' | 'artwork' | 'may_play'> | null;
  line?: string;
  children?: React.ReactNode;
}) {
  const art = remoteImage(song?.artwork ?? null);
  const sub = line ?? song?.artist;
  return (
    <div className={s.song}>
      {art ? <img src={art} alt="" loading="lazy" /> : <span className={s.blank} />}
      <span className={s.songText}>
        <span className={s.songName}>
          {song?.may_play ? song.title : "A song that isn't for this profile"}
        </span>
        {sub ? <span className={s.songSub}>{sub}</span> : null}
      </span>
      {children}
    </div>
  );
}

export function Chat({ room }: { room: ListeningRoom }) {
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const messages = room.party.messages;
  const last = messages.at(-1)?.id;
  useEffect(() => {
    // the chat alone: scrolling to its last line took the whole page along
    if (box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [last]);
  const send = async (ev: React.FormEvent) => {
    ev.preventDefault();
    if (!text.trim() || sending) return;
    setSending(true);
    try {
      await sayInRoom(text.trim());
      setText('');
    } catch (err) {
      notify(err instanceof Error && err.message ? err.message : "That didn't send", 'error');
    } finally {
      setSending(false);
    }
  };
  return (
    <>
      <h3 className={s.label}>Chat</h3>
      <div className={s.chat} role="log" aria-label="Chat" ref={box}>
        {messages.map((m) => (
          <p
            key={m.id}
            className={s.message}
            data-system={m.kind === 'system' ? 'true' : undefined}
          >
            <span className={s.who}>{m.you ? 'You' : m.profile.name}</span> {m.body}
          </p>
        ))}
      </div>
      <form className={s.say} onSubmit={(ev) => void send(ev)}>
        <input
          className={f.input}
          value={text}
          maxLength={300}
          aria-label="Say something"
          placeholder="Say something"
          onChange={(ev) => setText(ev.target.value)}
        />
        <button type="submit" className={f.btn} disabled={!text.trim() || sending} data-nav>
          Send
        </button>
      </form>
    </>
  );
}

/** who's listening. the host can ask someone who came by link to go */
export function Listeners({ room }: { room: ListeningRoom }) {
  const here = peopleHere(room);
  const putOut = async (guest: number, name: string) => {
    if (await putGuestOut(guest))
      notify(`${name} is out. The link still works until you turn it off`);
  };
  return (
    <>
      <h3 className={s.label}>
        {here.length === 1
          ? 'Only you so far'
          : `${here.length} ${room.party.music?.sound === 'host' ? 'here' : 'listening'}`}
      </h3>
      <ul className={s.people}>
        {here.map((m) => {
          const guest = room.party.is_host ? m.profile.guest_id : undefined;
          return (
            <li key={m.profile_id}>
              <Avatar who={m.profile} size={32} />
              <span>{m.you ? 'You' : m.profile.name}</span>
              {m.is_host ? <span className={s.host}>Host</span> : null}
              {guest ? (
                <button
                  type="button"
                  className={s.no}
                  aria-label={`Ask ${m.profile.name} to leave`}
                  title="Out of the room"
                  data-not-first
                  onClick={() => void putOut(guest, m.profile.name)}
                  data-nav
                >
                  ×
                </button>
              ) : null}
            </li>
          );
        })}
      </ul>
    </>
  );
}

/** what others asked for: yours to take back, and to answer if you steer */
export function Suggestions({ room }: { room: ListeningRoom }) {
  const { party, suggestions } = room;
  const mine = steers(party);
  if (!suggestions.length) return null;
  return (
    <>
      <h3 className={s.label}>Suggested</h3>
      <ul className={s.suggestions}>
        {suggestions.map((x) => {
          const own = x.yours ?? party.members.some((m) => m.you && m.profile_id === x.added_by);
          const name = x.title ?? 'this song';
          return (
            <li key={x.id}>
              <SongLine
                song={x}
                line={`${x.artist ?? ''}${x.artist ? ' · ' : ''}${own ? 'from you' : `from ${x.profile.name}`}`}
              >
                {mine ? (
                  <button
                    type="button"
                    className={f.btn}
                    aria-label={`Add ${name} to the queue`}
                    onClick={() => void changeRoomSong(x.id, 'accept')}
                    data-nav
                  >
                    Add
                  </button>
                ) : null}
                {mine || own ? (
                  <button
                    type="button"
                    className={s.no}
                    aria-label={own && !mine ? `Take back ${name}` : `Turn down ${name}`}
                    onClick={() => void changeRoomSong(x.id, 'dismiss')}
                    data-nav
                  >
                    ×
                  </button>
                ) : null}
              </SongLine>
            </li>
          );
        })}
      </ul>
    </>
  );
}

const COMING = 40;

/** what comes next in a jukebox that plays elsewhere: it's not this player's queue */
export function ComingUp({ room }: { room: ListeningRoom }) {
  const { party, songs } = room;
  const coming = songs.slice(roomNow(room).index + 1);
  const mine = steers(party);
  return (
    <>
      <h3 className={s.label}>
        {coming.length ? `Next up · ${coming.length.toLocaleString()}` : 'Next up'}
      </h3>
      {coming.length ? (
        <ol className={s.suggestions} aria-label="Next up">
          {coming.slice(0, COMING).map((x) => {
            const own = x.yours ?? party.members.some((m) => m.you && m.profile_id === x.added_by);
            const name = x.title ?? 'this song';
            // the songs it began with are nobody's wish
            const from = x.asked ? (own ? 'you picked it' : `${x.profile.name} picked it`) : null;
            return (
              <li key={x.id}>
                <SongLine song={x} line={[x.artist, from].filter(Boolean).join(' · ')}>
                  {mine || (own && x.asked) ? (
                    <button
                      type="button"
                      className={s.no}
                      aria-label={own ? `Take back ${name}` : `Remove ${name}`}
                      onClick={() => void changeRoomSong(x.id, 'remove')}
                      data-nav
                    >
                      ×
                    </button>
                  ) : null}
                </SongLine>
              </li>
            );
          })}
        </ol>
      ) : (
        <p className={s.how}>Nothing yet. Pick something.</p>
      )}
    </>
  );
}

/** a link for someone with no account here: a browser is all they need */
function GuestLink({ room }: { room: ListeningRoom }) {
  const { id, title, guest_link: link } = room.party;
  const queryClient = useQueryClient();
  const refresh = () => queryClient.invalidateQueries({ queryKey: shareLinksQuery().queryKey });
  // the same party has the same link, so asking again shows it again
  const make = useMutation({
    mutationFn: () => createShareLink({ kind: 'party', id, title }),
    onSuccess: refresh,
  });
  const end = useMutation({
    mutationFn: (n: number) => endShareLink(n),
    onSuccess: () => {
      make.reset();
      lock.reset();
      void refresh();
    },
  });
  const lock = useMutation({
    mutationFn: ({ n, on }: { n: number; on: boolean }) => setPartyPin(n, on),
    onSuccess: refresh,
  });
  if (!room.party.is_host || !link || link === 'no') return null;
  const made = make.data;
  const problem = make.error ?? end.error ?? lock.error;
  const pin = lock.data ? lock.data.link.pin : made?.link.pin;
  return (
    <>
      <h3 className={s.label}>People without an account</h3>
      <p className={s.how}>
        {room.party.music?.sound === 'host'
          ? 'Anyone who scans this picks songs in their browser, by name. It ends with the party.'
          : 'A link lets anyone in by name, in their browser. They hear the songs of this party and nothing else, and it ends with the party.'}
      </p>
      {made ? (
        <>
          <div className={s.guest}>
            <QrImage className={s.code} text={made.url} label="A code to scan, for the same link" />
            <span className={s.guestText}>
              <Made made={made} once={false} />
              {pin ? (
                <span className={s.pin}>
                  PIN <b>{pin}</b>
                </span>
              ) : null}
            </span>
          </div>
          <p className={s.how}>
            {pin
              ? 'They type the PIN besides their name. Who is in already stays.'
              : 'The link alone lets people in. With a PIN, someone it was passed on to stays out.'}
          </p>
          <div className={s.guestActs}>
            <CopyLink url={made.url} title={title} />
            <button
              type="button"
              className={f.btn}
              disabled={lock.isPending}
              onClick={() => lock.mutate({ n: made.link.id, on: true })}
              data-nav
            >
              {pin ? 'New PIN' : 'Ask for a PIN'}
            </button>
            {pin ? (
              <button
                type="button"
                className={f.btn}
                disabled={lock.isPending}
                onClick={() => lock.mutate({ n: made.link.id, on: false })}
                data-nav
              >
                No PIN
              </button>
            ) : null}
            <button
              type="button"
              className={c.end}
              disabled={end.isPending}
              onClick={() => end.mutate(made.link.id)}
              data-nav
            >
              {end.isPending ? 'Turning it off…' : 'Turn the link off'}
            </button>
          </div>
        </>
      ) : (
        <div className={s.guestActs}>
          <button
            type="button"
            className={f.btn}
            disabled={make.isPending}
            onClick={() => make.mutate()}
            data-nav
          >
            {make.isPending ? 'One moment…' : link === 'on' ? 'Show the link' : 'Make a link'}
          </button>
        </div>
      )}
      {problem ? (
        <p className={f.error} role="alert">
          {problem.message}
        </p>
      ) : null}
    </>
  );
}

/** the ones who aren't here yet. a tap asks them at once, and only once */
function InviteMore({ room }: { room: ListeningRoom }) {
  const social = useSocial();
  const people = useQuery({ ...socialPeopleQuery(), enabled: !!social });
  const [asked, setAsked] = useState<number[]>([]);
  const here = new Set(peopleHere(room).map((m) => m.profile_id));
  const ask = async (id: number) => {
    if (asked.includes(id)) return;
    setAsked((was) => [...was, id]);
    try {
      await watchPartyApi.invite(room.party.id, [id]);
    } catch (err) {
      setAsked((was) => was.filter((x) => x !== id));
      notify(err instanceof Error && err.message ? err.message : "That didn't send", 'error');
    }
  };
  return (
    <People
      list={(people.data ?? []).filter((p) => !here.has(p.id))}
      title="Invite more people"
      chosen={asked}
      onPick={(id) => void ask(id)}
    />
  );
}

function RoomSheet({ room, onClose }: { room: ListeningRoom; onClose: () => void }) {
  const { party } = room;
  const music = party.music;
  const { song } = roomNow(room);
  const away = playsElsewhere(party);
  const added = song && !party.members.find((m) => m.profile_id === song.added_by)?.is_host;
  return (
    <Sheet
      title={party.title}
      subtitle={`Hosted by ${party.is_host ? 'you' : party.host_profile.name}`}
      onClose={onClose}
      wide
      calm
      footer={
        <>
          <button type="button" className={f.btn} onClick={() => copyInvite(party.id)} data-nav>
            Copy invite link
          </button>
          <button
            type="button"
            className={f.btn}
            onClick={() => {
              void leaveListening();
              notify(away ? 'You left the jukebox' : 'You left. Your queue is yours again');
            }}
            data-nav
          >
            Leave
          </button>
          {party.is_host ? (
            <button
              type="button"
              className={f.btnDanger}
              onClick={() => void endListening()}
              data-nav
            >
              End for everyone
            </button>
          ) : null}
        </>
      }
    >
      <SongLine
        song={song}
        line={
          song && !song.may_play
            ? "It's quiet here until the next one"
            : added
              ? `${song.artist ?? ''}${song.artist ? ' · ' : ''}added by ${song.profile.name}`
              : undefined
        }
      />

      {away && party.is_host ? (
        <div className={s.here}>
          <button type="button" className={f.btn} onClick={() => void playItHere()} data-nav>
            Play it here
          </button>
          <span className={s.how}>It plays on another device of yours.</span>
        </div>
      ) : null}

      <Listeners room={room} />

      {away && steers(party) ? <JukeboxControls room={room} className={s.steer} /> : null}
      {away ? <ComingUp room={room} /> : null}

      {party.is_host ? (
        <>
          {music?.sound ? (
            <Row label="Who hears it" stacked>
              <Choices
                label="Who hears it"
                options={SOUND}
                value={music.sound}
                onPick={(v) => void setRoomSound(v)}
              />
            </Row>
          ) : null}
          <Row label="Who adds songs" stacked>
            <Choices
              label="Who adds songs"
              options={ADDS}
              value={music?.adds ?? 'suggest'}
              onPick={(v) => void tellRoom({ adds: v })}
            />
          </Row>
          <Row label="Who skips, pauses and seeks" stacked>
            <Choices
              label="Who skips, pauses and seeks"
              options={CONTROL}
              value={party.control_mode}
              onPick={(v) => void tellRoom({ control_mode: v })}
            />
          </Row>
        </>
      ) : (
        <p className={s.how}>
          {music?.can_add === 'no'
            ? 'The host picks the songs.'
            : music?.can_add === 'suggest'
              ? away
                ? "Pick a song's More menu anywhere in the player to suggest it, and the host decides."
                : 'Add a song to the queue anywhere in the player, and the host decides.'
              : away
                ? "Pick a song's More menu anywhere in the player to add it. Everyone takes turns."
                : 'Add a song to the queue anywhere in the player, and everyone hears it.'}
        </p>
      )}

      <Suggestions room={room} />

      <InviteMore room={room} />

      <GuestLink room={room} />

      <Chat room={room} />
    </Sheet>
  );
}

export function ListenTogetherHost() {
  const from = useAsk();
  const room = useListening();
  const open = useListeningSheet();
  // reloaded while listening together: a way back in (a click, or the browser
  // won't let the music start)
  useEffect(() => {
    const id = canListenTogether() ? roomBefore() : null;
    if (!id) return;
    void watchPartyApi
      .get(id)
      .then((p) => {
        if (p.status === 'ended') forgetRoomBefore();
        else
          notify(`${p.title} is still playing`, 'info', {
            label: 'Listen again',
            run: () => void joinListening(id),
          });
      })
      .catch(forgetRoomBefore);
  }, []);
  return (
    <>
      {from ? <StartSheet from={from} onClose={() => openListenTogether(null)} /> : null}
      {room && open ? <RoomSheet room={room} onClose={() => showListeningRoom(false)} /> : null}
    </>
  );
}

/** start a room with the queue, or open the one you're in. ``className``: in
 *  place of its own look, or (``beside``) added to it */
/** a room for what plays, or the one you're in. null: not here, or not for this */
export function useTogether({
  queue,
  item,
  position,
}: Pick<PlayerState, 'queue' | 'item' | 'position'>): {
  label: string;
  on: boolean;
  open: () => void;
} | null {
  const room = useListening();
  // a guest's page is the room itself
  if (visiting()) return null;
  if (room) {
    const n = peopleHere(room).length;
    const label = room.party.music?.sound === 'host' ? 'Jukebox' : 'Together';
    return { label: n > 1 ? `${label} · ${n}` : label, on: true, open: () => showListeningRoom() };
  }
  if (item?.type !== 'track' || !canListenTogether()) return null;
  const items = queue.items.filter((x) => x.type === 'track');
  const index = Math.max(0, items.indexOf(item));
  return {
    label: 'Listen together',
    on: false,
    open: () => openListenTogether({ items, index, position }),
  };
}

export function ListenTogetherButton({
  className = '',
  beside,
}: {
  className?: string;
  beside?: boolean;
}) {
  const look = className && !beside ? className : `${s.pill} ${className}`;
  const together = useTogether(usePlayer());
  if (!together) return null;
  return (
    <button
      type="button"
      className={look}
      data-on={together.on ? 'true' : undefined}
      onClick={together.open}
      data-nav
    >
      {together.label}
    </button>
  );
}
