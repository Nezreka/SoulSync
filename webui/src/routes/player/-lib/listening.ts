/**
 * listening together (core/player/listening.py): everyone in the room hears
 * the same song at the same place. the server says which song and when it
 * began; from that and the queue's lengths this works out where everyone is
 * right now, and keeps the player there: a song loads where the room is, a
 * second off is a seek, less than that is made up by playing a touch faster.
 *
 * what someone does with the player goes to the room first (RoomAct). who
 * doesn't steer pauses for themselves only, and catches up when they play on.
 *
 * in a jukebox only the host's player is the room's. for the others it's a
 * list to pick for: their own player stays theirs.
 */

import { useSyncExternalStore } from 'react';

import { visiting } from '@/platform/share-visit';

import type { RoomAct, Status } from '../-engine/engine';
import type { PlayItem } from '../-engine/types';

import {
  type PartyAdds,
  type PartySong,
  type PartySound,
  type WatchParty,
  watchPartyApi,
} from '../-player.api';
import { notify } from '../-ui/notice';
import { getEngine } from '../-ui/playback/use-player';
import { type Bell, hearBell } from './party-bell';
import { roomPlayer } from './room-player';

const POLL_MS = 1_800;
/** and this often while the doorbell says when to ask */
const CALM_MS = 7_000;
const FOLLOW_MS = 500;
const STORE_KEY = 'ss-player:listening';

/** further off than this is a seek; closer than IN_STEP is together */
const SEEK_OFF = 1;
const IN_STEP = 0.08;
/** a song ends a moment earlier or later here than the room's clock says */
const TURN = 2.5;
/** a seek needs a moment before it can be told whether it helped */
const SEEK_REST_MS = 3_000;
const PLAY_TRIES = 3;
const OVER = 'The listening party is over';

/** what a room is asked. a guest by link has their own few (share/party.ts) */
export type RoomCalls = Pick<
  typeof watchPartyApi,
  'get' | 'addSongs' | 'changeSong' | 'chat' | 'leave' | 'state'
> &
  Partial<Pick<typeof watchPartyApi, 'events'>>;

export interface ListeningRoom {
  party: WatchParty;
  songs: PartySong[];
  suggestions: PartySong[];
  /** paused here, while the room plays on */
  away: boolean;
}

/** where the room is at a moment */
export interface Place {
  index: number;
  position: number;
  playing: boolean;
  /** everyone starts at the same moment, this many seconds from now */
  startsIn?: number;
}

// ── where everyone is ─────────────────────────────────────────────────

type Clocked = Pick<WatchParty, 'status' | 'position' | 'position_at' | 'music'>;

/** the server's catch_up, on this side: songs follow each other by their lengths */
export function placeAt(party: Clocked, songs: readonly PartySong[], now: number): Place {
  let index = Math.max(
    0,
    songs.findIndex((x) => x.id === party.music?.song_id),
  );
  if (party.status !== 'playing') return { index, position: party.position, playing: false };
  const wait = party.position_at - now;
  if (wait > 0) return { index, position: party.position, playing: false, startsIn: wait };
  let position = party.position - wait;
  for (;;) {
    const length = (songs[index]?.duration_ms ?? 0) / 1000;
    if (!length || position < length) return { index, position, playing: true };
    if (index + 1 >= songs.length) return { index, position: length, playing: false };
    position -= length;
    index += 1;
  }
}

export interface Here {
  /** where its song is in the room's queue; -1: something else */
  index: number;
  status: Status;
  position: number;
  duration: number;
}

export type Step =
  | { do: 'nothing' }
  | { do: 'song' }
  | { do: 'pause'; at: number | null }
  | { do: 'play'; at: number | null }
  | { do: 'seek' }
  | { do: 'rate'; rate: number };

/** what brings the player to where the room is */
export function stepTo(here: Here, there: Place, length: number, seeked = false): Step {
  const left = here.duration - here.position;
  if (here.index !== there.index) {
    // at the turn of a song the two aren't there at the same instant: the
    // player goes on by itself, and a cut there would be heard
    if (there.playing && here.index >= 0 && here.status !== 'paused') {
      if (here.index === there.index + 1 && length > 0 && length - there.position < TURN)
        return { do: 'nothing' };
      if (here.index === there.index - 1 && there.position < TURN && left < TURN)
        return { do: 'nothing' };
    }
    return { do: 'song' };
  }
  const off = here.position - there.position;
  if (here.status === 'loading') return { do: 'nothing' };
  if (!there.playing) {
    const at = Math.abs(off) > 0.3 && here.status !== 'ended' ? there.position : null;
    if (here.status === 'playing' || here.status === 'buffering') {
      // the last song's last moment plays out
      if (!there.startsIn && here.duration > 0 && left < TURN && off > -TURN && at === null)
        return { do: 'nothing' };
      return { do: 'pause', at };
    }
    return at === null ? { do: 'nothing' } : { do: 'pause', at };
  }
  if (here.status === 'paused')
    return { do: 'play', at: Math.abs(off) > 0.25 ? there.position : null };
  if (here.status !== 'playing') return { do: 'nothing' };
  if (Math.abs(off) > SEEK_OFF) return seeked ? { do: 'nothing' } : { do: 'seek' };
  if (Math.abs(off) <= IN_STEP) return { do: 'rate', rate: 1 };
  // made up in a few seconds, and never fast enough to hear
  const by = Math.min(0.05, Math.max(0.02, Math.abs(off) / 5));
  return { do: 'rate', rate: off < 0 ? 1 + by : 1 - by };
}

// ── the room this player is in ────────────────────────────────────────

let room: ListeningRoom | null = null;
/** a guest's calls; without one it's a member's own */
let theirs: RoomCalls | null = null;
const calls = () => theirs ?? watchPartyApi;
/** out of the room, and why; without words they left by themselves */
let out: (words?: string) => void = (words) => {
  if (words) notify(words);
};
let sheet: 'room' | null = null;
let clock = { offset: 0, trip: Infinity, at: 0 };
/** an answer asked for before the last thing done here is old news */
let done = 0;
let polling = false;
/** something changed while an answer was on its way */
let askAgain = false;
let askedAt = 0;
let bell: Bell | null = null;
let timers: number[] = [];
let startTimer = 0;
let seekedAt = 0;
let tries = 0;
/** it played since the room last told it to: a pause after that is someone's */
let played = false;

const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());
const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};

/** the listening party this player is in, or null */
export function useListening(): ListeningRoom | null {
  return useSyncExternalStore(
    subscribe,
    () => room,
    () => null,
  );
}

export const listeningRoom = () => room;

export function useListeningSheet(): 'room' | null {
  return useSyncExternalStore(
    subscribe,
    () => sheet,
    () => null,
  );
}

export function showListeningRoom(open = true) {
  sheet = open ? 'room' : null;
  emit();
}

export const steers = (party: WatchParty) =>
  party.is_host || (party.control_mode === 'everyone' && !visiting());

/** a jukebox that plays somewhere else: nothing of it is heard here */
export const playsElsewhere = (party: Pick<WatchParty, 'music'>) => party.music?.plays === false;

const now = () => Date.now() / 1000 + clock.offset;

/** what the room plays now, and where it is in it */
export function roomNow(r: ListeningRoom): Place & { song: PartySong | null } {
  const at = placeAt(r.party, r.songs, now());
  return { ...at, song: r.songs[at.index] ?? null };
}

export function roomItem(x: PartySong): PlayItem {
  const seconds = x.duration_ms ? x.duration_ms / 1000 : null;
  if (!x.may_play)
    return {
      type: 'track',
      id: `barred:${x.id}`,
      title: "A song that isn't for this profile",
      duration: seconds,
      roomSong: x.id,
      barred: true,
    };
  return {
    type: 'track',
    id: String(x.track_id),
    title: x.title ?? '',
    subtitle: x.artist ?? undefined,
    artwork: x.artwork,
    // a guest has no pages to go to
    href: x.album_id && !visiting() ? `/player/music/album/${x.album_id}` : undefined,
    parentId: x.album_id ? String(x.album_id) : undefined,
    parentTitle: x.album ?? undefined,
    duration: seconds,
    roomSong: x.id,
  };
}

/** the line under the song when it isn't simply playing for you too */
export function roomLine(r: ListeningRoom | null, item: PlayItem | null): string | null {
  if (!r || playsElsewhere(r.party)) return null;
  if (item?.barred) return "It's quiet here until the next one";
  if (r.away) return 'Paused here. Play joins the others';
  return r.party.music?.finished ? 'The queue is done. Add something' : null;
}

function setRoom(patch: Partial<ListeningRoom>) {
  if (!room) return;
  room = { ...room, ...patch };
  emit();
}

/** the player to where the room is */
function follow() {
  if (!room) return;
  window.clearTimeout(startTimer);
  if (playsElsewhere(room.party)) return;
  const engine = getEngine();
  const there = placeAt(room.party, room.songs, now());
  if (there.startsIn) startTimer = window.setTimeout(follow, there.startsIn * 1000);
  if (room.away) return;
  const st = engine.getState();
  const song = room.songs[there.index];
  if (!song) return;
  if (st.status === 'playing') {
    played = true;
    tries = 0;
  }
  // paused for everyone: starting again is the room's doing too
  if (!there.playing) played = false;
  const step = stepTo(
    {
      index: st.item?.roomSong ? room.songs.findIndex((x) => x.id === st.item?.roomSong) : -1,
      status: st.status,
      position: engine.place(),
      duration: st.duration,
    },
    there,
    song.duration_ms / 1000,
    Date.now() - seekedAt < SEEK_REST_MS,
  );
  engine.asRoom(() => {
    if (step.do === 'song') {
      played = false;
      engine.roomSong(there.index, there.position, there.playing);
    } else if (step.do === 'pause') {
      played = false;
      if (st.status !== 'paused') engine.pause();
      if (step.at !== null) engine.seek(step.at);
    } else if (step.do === 'play') {
      // it played, and something here paused it (a headset, another tab), or
      // the browser won't start it by itself: it waits for its play button
      if (played || ++tries > PLAY_TRIES) {
        setRoom({ away: true });
        return;
      }
      if (step.at !== null) engine.seek(step.at);
      engine.resume();
    } else if (step.do === 'seek') {
      seekedAt = Date.now();
      engine.nudge(1);
      engine.seek(there.position);
    } else if (step.do === 'rate') engine.nudge(step.rate);
  });
}

/** the room as the server has it, from a call that took this long */
function take(party: WatchParty, sent: number, got: number) {
  const trip = got - sent;
  if (trip <= clock.trip + 30 || got - clock.at > 60_000)
    clock = { offset: party.server_now - (sent + got) / 2000, trip, at: got };
  if (party.status === 'ended' || !party.music) {
    leave();
    out(OVER);
    return;
  }
  const { songs, suggestions } = party.music;
  const was = room;
  if (!was) return;
  if (party.is_host && suggestions && was.songs.length) {
    const had = new Set(was.suggestions.map((x) => x.id));
    const fresh = suggestions.filter((x) => !had.has(x.id));
    if (fresh.length)
      notify(
        `${fresh[0].profile.name} suggested ${fresh.length > 1 ? `${fresh.length} songs` : (fresh[0].title ?? 'a song')}`,
        'info',
        { label: 'Show', run: () => showListeningRoom() },
      );
  }
  if (party.is_host && !was.party.is_host && was.songs.length)
    notify("You're hosting now. The music is yours to control");
  room = {
    ...was,
    party,
    songs: songs ?? was.songs,
    suggestions: suggestions ?? was.suggestions,
  };
  const engine = getEngine();
  const quiet = playsElsewhere(party);
  const turned = quiet !== playsElsewhere(was.party);
  if (turned && quiet) {
    // the host made a jukebox of it: quiet here, and the player is yours again
    engine.asRoom(() => engine.pause());
    engine.setRoom(null);
  } else if (turned) engine.setRoom(act);
  if (!quiet && (songs || turned)) {
    const list = room.songs;
    const on = engine.getState().item?.roomSong;
    const kept = on ? list.findIndex((x) => x.id === on) : -1;
    const at = placeAt(party, list, now()).index;
    engine.roomQueue(list.map(roomItem), kept >= 0 ? kept : at);
  }
  follow();
  emit();
}

/** asked by the clock. a doorbell that works says when, and the clock only makes sure */
function pollInTime() {
  if (!bell?.working() || Date.now() - askedAt >= CALM_MS) void poll();
}

async function poll() {
  if (!room) return;
  if (polling) {
    askAgain = true;
    return;
  }
  polling = true;
  askAgain = false;
  askedAt = Date.now();
  const { party } = room;
  const asked = done;
  const sent = Date.now();
  try {
    const got = await calls().get(party.id, room.songs.length ? party.music?.rev : undefined);
    if (room?.party.id === party.id && asked === done) take(got, sent, Date.now());
  } catch (e) {
    // no answer: the clock knows the way. a room that's gone is another matter
    const status = (e as { response?: { status?: number } } | null)?.response?.status;
    if ((status === 404 || status === 410) && room?.party.id === party.id) {
      leave();
      out(status === 410 && e instanceof Error ? e.message : OVER);
    }
  } finally {
    polling = false;
  }
  if (askAgain) void poll();
}

/** ask the room for something, and go where it says */
async function ask<T>(
  call: (id: string) => Promise<T>,
  party: (answer: T) => WatchParty,
): Promise<T | null> {
  if (!room) return null;
  const { id } = room.party;
  done += 1;
  const mine = done;
  const sent = Date.now();
  try {
    const answer = await call(id);
    if (room?.party.id === id && mine === done) take(party(answer), sent, Date.now());
    return answer;
  } catch (e) {
    notify(e instanceof Error && e.message ? e.message : "The room didn't answer", 'error');
    // what was shown ahead of the answer goes back to how it is
    if (room?.party.id === id && mine === done) done += 1;
    void poll();
    return null;
  }
}

type Change = Parameters<RoomCalls['state']>[1];
export const tellRoom = (change: Change) =>
  ask(
    (id) => calls().state(id, change),
    (p) => p,
  );

/** the host's jukebox, from another device of theirs to this one */
export const playItHere = () => tellRoom({ player: roomPlayer() });

/** heard by everyone, or a jukebox here */
export const setSound = (sound: PartySound) =>
  tellRoom(sound === 'host' ? { sound, player: roomPlayer() } : { sound });

export const changeRoomSong = (
  song: number,
  action: 'move' | 'remove' | 'accept' | 'dismiss',
  before?: number | null,
) =>
  ask(
    (id) => calls().changeSong(id, song, action, before),
    (p) => p,
  );

/** someone who came by link has to go */
export const putGuestOut = (guest: number) =>
  ask(
    (id) => watchPartyApi.putGuestOut(id, guest),
    (p) => p,
  );

export const sayInRoom = async (text: string) => {
  if (room) await calls().chat(room.party.id, 'chat', text);
};

/** the songs of these a room can play: ones in the library */
function shareable(items: readonly PlayItem[]): number[] {
  return items
    .filter((x) => x.type === 'track' && !x.missing && !x.barred && /^\d+$/.test(x.id))
    .map((x) => Number(x.id));
}

export async function addSongs(
  items: readonly PlayItem[],
  how: 'end' | 'next' | 'now',
): Promise<boolean> {
  if (!room) return false;
  if (room.party.music?.can_add === 'no') {
    notify('Only the host adds songs here');
    return false;
  }
  const tracks = shareable(items);
  if (!tracks.length) {
    notify('Only songs in the library can play here');
    return false;
  }
  const answer = await ask(
    (id) => calls().addSongs(id, tracks, how),
    (a) => a.party,
  );
  if (!answer) return false;
  const what = tracks.length > 1 ? `${tracks.length} songs` : (items[0]?.title ?? 'It');
  if (answer.added === 'suggested') notify(`Suggested ${what} to the host`);
  else if (playsElsewhere(room.party)) notify(`Added ${what} to the jukebox`);
  else if (how !== 'now') notify(`Added ${what} for everyone`);
  return true;
}

const onlyHost = () => notify('Only the host can control the music here');

/** something done with this player, while it's in a room */
function act(a: RoomAct): boolean {
  if (!room) return false;
  const { party } = room;
  const mine = steers(party);
  const engine = getEngine();
  const ahead = (patch: Partial<WatchParty>) => {
    done += 1;
    setRoom({ party: { ...party, ...patch } });
  };
  switch (a.kind) {
    case 'stop':
      void leaveListening();
      return false;
    case 'play':
      if (a.items.every((x) => x.type === 'track')) {
        void addSongs(a.items.slice(a.start), 'now');
        return true;
      }
      // a film, a book: that's not for the room
      void leaveListening();
      notify('You left the listening party');
      return false;
    case 'add':
      void addSongs(a.items, a.next ? 'next' : 'end');
      return true;
    case 'pause':
      if (mine) {
        const position = engine.place();
        ahead({ status: 'paused', position, position_at: now() });
        void tellRoom({ action: 'pause', position });
      } else setRoom({ away: true });
      return false;
    case 'resume': {
      if (room.away) {
        played = false;
        tries = 0;
        setRoom({ away: false });
      }
      if (placeAt(party, room.songs, now()).playing) follow();
      else if (mine) void tellRoom({ action: 'resume' });
      else notify('The music is paused for everyone');
      return true;
    }
    case 'seek':
      if (!mine) {
        onlyHost();
        return true;
      }
      ahead({ position: a.to, position_at: now() });
      void tellRoom({ action: 'seek', position: a.to });
      return false;
    case 'next':
    case 'previous':
      if (mine) void tellRoom({ action: a.kind, song_id: roomNow(room).song?.id });
      else onlyHost();
      return true;
    case 'jump':
      if (mine) void tellRoom({ action: 'song', song_id: a.item.roomSong });
      else onlyHost();
      return true;
    case 'remove':
      if (a.item.roomSong) void changeRoomSong(a.item.roomSong, 'remove');
      return true;
    case 'move':
      if (a.item.roomSong) void changeRoomSong(a.item.roomSong, 'move', a.before?.roomSong);
      return true;
    default:
      notify('Everyone hears the same order here');
      return true;
  }
}

function remember(id: string | null) {
  try {
    if (id) sessionStorage.setItem(STORE_KEY, id);
    else sessionStorage.removeItem(STORE_KEY);
  } catch {
    /* no storage: it just isn't offered again after a reload */
  }
}

/** the room this tab was in before it was reloaded */
export function roomBefore(): string | null {
  try {
    return room ? null : sessionStorage.getItem(STORE_KEY);
  } catch {
    return null;
  }
}

export const forgetRoomBefore = () => remember(null);

function enter(party: WatchParty, sent: number, got: number) {
  timers.forEach((t) => window.clearInterval(t));
  clock = { offset: 0, trip: Infinity, at: 0 };
  done += 1;
  seekedAt = 0;
  tries = 0;
  played = getEngine().getState().status === 'playing';
  room = { party, songs: [], suggestions: party.music?.suggestions ?? [], away: false };
  if (!playsElsewhere(party)) getEngine().setRoom(act);
  if (!visiting()) remember(party.id);
  timers = [window.setInterval(pollInTime, POLL_MS), window.setInterval(follow, FOLLOW_MS)];
  bell?.close();
  const { events } = calls();
  bell = events
    ? hearBell(
        (signal) => events(party.id, signal),
        () => void poll(),
      )
    : null;
  take(party, sent, got);
}

/** out of the room, here; the queue stays, and it's yours again */
function leave() {
  if (!room) return;
  timers.forEach((t) => window.clearInterval(t));
  timers = [];
  bell?.close();
  bell = null;
  window.clearTimeout(startTimer);
  const quiet = playsElsewhere(room.party);
  room = null;
  sheet = null;
  remember(null);
  if (!quiet) getEngine().setRoom(null);
  emit();
}

export async function leaveListening() {
  const id = room?.party.id;
  leave();
  if (!id) return;
  out();
  await calls()
    .leave(id)
    .catch(() => undefined);
}

/** in by a link, with the few calls that has. ``gone``: out again, and why */
export function enterAsGuest(
  { party, sent, got }: { party: WatchParty; sent: number; got: number },
  few: RoomCalls,
  gone: (words?: string) => void,
) {
  theirs = few;
  out = gone;
  enter(party, sent, got);
}

/** the host is done: over for everyone */
export async function endListening() {
  const id = room?.party.id;
  leave();
  if (id) await watchPartyApi.remove(id).catch(() => undefined);
}

export async function joinListening(id: string): Promise<boolean> {
  if (room?.party.id === id) return true;
  if (room) await leaveListening();
  const sent = Date.now();
  try {
    const party = await watchPartyApi.join(id, { ready: true });
    enter(party, sent, Date.now());
    return true;
  } catch (e) {
    remember(null);
    notify(e instanceof Error && e.message ? e.message : "Couldn't join", 'error');
    return false;
  }
}

export interface ListenOptions {
  title?: string;
  adds: PartyAdds;
  sound?: PartySound;
  control: 'host' | 'everyone';
  invite: number[];
  /** seconds into the first song */
  position?: number;
}

/** a listening party for these songs, starting at ``index``. throws the server's words */
export async function startListening(
  items: readonly PlayItem[],
  index: number,
  { title, adds, sound = 'all', control, invite, position = 0 }: ListenOptions,
): Promise<number> {
  const tracks = shareable(items);
  if (!tracks.length) throw new Error('Only songs in the library can play here');
  const before = shareable(items.slice(0, index)).length;
  const first = shareable(items.slice(index, index + 1)).length > 0;
  if (room) await leaveListening();
  const sent = Date.now();
  const party = await watchPartyApi.listen({
    tracks,
    index: before,
    position: first ? position : 0,
    title,
    adds,
    control_mode: control,
    // an older server is asked for nothing it doesn't know
    ...(sound === 'host' ? { sound } : {}),
    ...(invite.length ? { invite } : {}),
  });
  enter(party, sent, Date.now());
  return items.length - tracks.length;
}
