import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { FakeMedia } from '@/test/fake-media';

import type { EngineDeps } from '../-engine/engine';
import type { PlayItem } from '../-engine/types';
import type { PartySong, WatchParty } from '../-player.api';

import { PlayerEngine } from '../-engine/engine';
import {
  joinListening,
  leaveListening,
  listeningRoom,
  type Here,
  placeAt,
  roomBefore,
  roomLine,
  startListening,
  stepTo,
} from './listening';

const h = vi.hoisted(() => ({
  engine: null as unknown,
  said: [] as string[],
  api: {} as Record<string, (...args: never[]) => Promise<unknown>>,
}));
vi.mock('../-ui/playback/use-player', () => ({ getEngine: () => h.engine }));
vi.mock('../-ui/notice', () => ({ notify: (text: string) => void h.said.push(text) }));
vi.mock('../-player.api', () => ({
  watchPartyApi: new Proxy({}, { get: (_t, k: string) => h.api[k] }),
}));

const song = (id: number, seconds = 100, more: Partial<PartySong> = {}): PartySong => ({
  id,
  track_id: id * 10,
  title: `Song ${id}`,
  artist: 'Someone',
  album: null,
  album_id: null,
  artwork: null,
  duration_ms: seconds * 1000,
  added_by: 1,
  profile: { name: 'Ana' },
  may_play: true,
  ...more,
});

describe('where the room is', () => {
  const songs = [song(1), song(2, 50), song(3)];
  const at = (over: Partial<WatchParty>, now: number) =>
    placeAt(
      {
        status: 'playing',
        position: 10,
        position_at: 1000,
        music: { song_id: 1 } as WatchParty['music'],
        ...over,
      },
      songs,
      now,
    );

  it('goes along with the clock, and on to the next song at the right moment', () => {
    expect(at({}, 1005)).toEqual({ index: 0, position: 15, playing: true });
    expect(at({}, 1089)).toEqual({ index: 0, position: 99, playing: true });
    expect(at({}, 1092)).toEqual({ index: 1, position: 2, playing: true });
    // two songs further, for a tab that slept
    expect(at({}, 1145)).toEqual({ index: 2, position: 5, playing: true });
    expect(at({}, 1240)).toEqual({ index: 2, position: 100, playing: false });
  });

  it('holds while paused, and counts down to a start', () => {
    expect(at({ status: 'paused' }, 1500)).toEqual({ index: 0, position: 10, playing: false });
    expect(at({}, 998.5)).toEqual({ index: 0, position: 10, playing: false, startsIn: 1.5 });
  });
});

describe('getting there', () => {
  const here = (over: Partial<Here>): Here => ({
    index: 1,
    status: 'playing',
    position: 30,
    duration: 100,
    ...over,
  });
  const there = { index: 1, position: 30, playing: true };

  it('a second off is a seek, less is made up by playing a touch faster or slower', () => {
    expect(stepTo(here({ position: 28.5 }), there, 100)).toEqual({ do: 'seek' });
    expect(stepTo(here({ position: 29.5 }), there, 100)).toEqual({
      do: 'rate',
      rate: 1.05,
    });
    expect(stepTo(here({ position: 30.15 }), there, 100)).toEqual({
      do: 'rate',
      rate: expect.closeTo(0.97),
    });
    expect(stepTo(here({ position: 30.05 }), there, 100)).toEqual({ do: 'rate', rate: 1 });
    // it just did: that one gets a moment
    expect(stepTo(here({ position: 28.5 }), there, 100, true)).toEqual({ do: 'nothing' });
  });

  it('nothing is cut at the turn of a song', () => {
    // the player went on a moment early, or the room did
    const end = { ...there, position: 99 };
    expect(stepTo(here({ index: 2, position: 1 }), end, 100)).toEqual({ do: 'nothing' });
    const start = { index: 2, position: 1, playing: true };
    expect(stepTo(here({ position: 99 }), start, 100)).toEqual({ do: 'nothing' });
    // but a skip is a skip
    expect(stepTo(here({ position: 50 }), start, 100)).toEqual({ do: 'song' });
    expect(stepTo(here({ index: 2, position: 1 }), there, 100)).toEqual({ do: 'song' });
    expect(stepTo(here({ index: -1 }), there, 100)).toEqual({ do: 'song' });
    // nothing playing here yet is no turn of a song
    expect(
      stepTo(
        here({ index: -1, status: 'idle', position: 0, duration: 0 }),
        { ...start, index: 0 },
        100,
      ),
    ).toEqual({ do: 'song' });
  });

  it('pauses where the room paused, and plays when it plays', () => {
    const held = { ...there, playing: false };
    expect(stepTo(here({ position: 30.1 }), held, 100)).toEqual({ do: 'pause', at: null });
    expect(stepTo(here({ position: 33 }), held, 100)).toEqual({ do: 'pause', at: 30 });
    expect(stepTo(here({ status: 'paused', position: 33 }), held, 100)).toEqual({
      do: 'pause',
      at: 30,
    });
    expect(stepTo(here({ status: 'paused' }), held, 100)).toEqual({ do: 'nothing' });
    expect(stepTo(here({ status: 'paused' }), there, 100)).toEqual({ do: 'play', at: null });
    expect(stepTo(here({ status: 'paused', position: 12 }), there, 100)).toEqual({
      do: 'play',
      at: 30,
    });
    expect(stepTo(here({ status: 'loading', position: 0 }), there, 100)).toEqual({ do: 'nothing' });
  });
});

// ── a player in a room, on a clock of its own ─────────────────────────

const START = 1_700_000_000_000;

/** the server's half, as core/player/listening.py answers */
class Server {
  asked: [string, ...unknown[]][] = [];
  party: WatchParty;
  songs: PartySong[];
  rev = 1;
  /** the server's clock runs this far ahead of the browser's */
  ahead = 40;
  constructor(songs: PartySong[], over: Partial<WatchParty> = {}) {
    this.songs = songs;
    this.party = {
      id: 'room',
      item_type: 'track',
      title: 'Friday',
      status: 'playing',
      position: 0,
      position_at: this.now(),
      is_host: true,
      control_mode: 'host',
      host_profile: { name: 'Ana' },
      members: [],
      messages: [],
      music: { song_id: songs[0].id, adds: 'suggest', can_add: 'yes', finished: false, rev: 1 },
      ...over,
    } as unknown as WatchParty;
  }
  now() {
    return Date.now() / 1000 + this.ahead;
  }
  on(id: number, position = 0) {
    this.party = {
      ...this.party,
      status: 'playing',
      position,
      position_at: this.now(),
      music: { ...this.party.music!, song_id: id },
    };
  }
  tell(change: { action?: string; position?: number }) {
    const { id } = this.songs[this.songs.findIndex((x) => x.id === this.party.music!.song_id)];
    const status = change.action === 'pause' ? 'paused' : 'playing';
    if (change.action === 'next')
      this.on(this.songs[this.songs.findIndex((x) => x.id === id) + 1].id);
    else {
      const starts = change.action === 'resume' ? 2 : 0;
      this.on(id, change.position ?? this.party.position);
      this.party = { ...this.party, status, position_at: this.now() + starts };
    }
  }
  answer(rev?: number): WatchParty {
    const music = { ...this.party.music!, rev: this.rev };
    return {
      ...this.party,
      server_now: this.now(),
      music: rev === this.rev ? music : { ...music, songs: this.songs, suggestions: [] },
    };
  }
}

let server: Server;
let media: FakeMedia | null;
let made: PlayerEngine;
const state = () => made.getState();
const flush = async () => {
  for (let i = 0; i < 12; i++) await Promise.resolve();
};

/** time goes by: the clock, the timers, and the song */
async function pass(seconds: number) {
  for (let left = seconds; left > 0.001; left -= 0.05) {
    await vi.advanceTimersByTimeAsync(50);
    if (media && !media.paused) {
      const to = media.currentTime + 0.05 * media.playbackRate;
      if (to >= media.duration) media.finish();
      else media.tick(to);
    }
    await flush();
  }
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(START);
  sessionStorage.clear();
  h.said.length = 0;
  media = null;
  const lengths: Record<string, number> = {};
  const deps = {
    createMedia: () => (media = new FakeMedia('audio')) as unknown as HTMLMediaElement,
    playable: async (item: PlayItem) => {
      lengths[item.id] = item.duration ?? 100;
      if (media) media.duration = lengths[item.id];
      return { url: `/s/${item.id}`, duration: item.duration ?? 100 };
    },
    progress: async () => null,
    save: () => undefined,
    moreLike: async () => [{ type: 'track', id: '999', title: 'More' }],
    store: { get: () => null, set: () => undefined },
    now: () => Date.now(),
    mediaSession: null,
    setInterval: () => 0,
    clearInterval: () => undefined,
  } as unknown as EngineDeps;
  made = new PlayerEngine(deps);
  made.element('audio');
  h.engine = made;
  const log =
    (name: string, answer: (...a: unknown[]) => unknown) =>
    async (...a: unknown[]) => {
      server.asked.push([name, ...a.slice(1)]);
      return answer(...a);
    };
  h.api = {
    get: async (_id: never, rev: never) => server.answer(rev),
    join: log('join', () => server.answer()),
    listen: async (body: never) => {
      server.asked.push(['listen', body]);
      return server.answer();
    },
    state: log('state', (_id, change) => {
      server.tell(change as { action?: string; position?: number });
      return server.answer();
    }),
    addSongs: log('addSongs', () => ({ party: server.answer(), added: 'queue' })),
    changeSong: log('changeSong', () => server.answer()),
    leave: log('leave', () => undefined),
    remove: log('remove', () => undefined),
  };
});

afterEach(async () => {
  await leaveListening();
  vi.useRealTimers();
});

const member = { is_host: false } as Partial<WatchParty>;
const track = (id: string, more: Partial<PlayItem> = {}): PlayItem => ({
  type: 'track',
  id,
  title: id,
  ...more,
});

describe('joining a room', () => {
  it('lands in the song where everyone is, and goes along to the next', async () => {
    server = new Server([song(1), song(2)], { ...member, position: 60 });
    expect(await joinListening('room')).toBe(true);
    await flush();
    expect(state().item?.title).toBe('Song 1');
    expect(state().queue.items.map((x) => x.title)).toEqual(['Song 1', 'Song 2']);
    expect(media!.currentTime).toBeCloseTo(60, 1);
    await pass(10);
    expect(media!.currentTime).toBeCloseTo(70, 0);
    // the song ends: the next one comes on, once, without being asked for again
    await pass(35);
    expect(state().item?.title).toBe('Song 2');
    expect(Math.abs(media!.currentTime - 5)).toBeLessThan(0.3);
    expect(media!.src).toBe('/s/20');
  });

  it('catches up with a slow start by playing a touch faster, then at its own speed', async () => {
    server = new Server([song(1, 300)], member);
    await joinListening('room');
    await flush();
    media!.currentTime -= 0.6;
    await pass(1);
    expect(media!.playbackRate).toBe(1.05);
    await pass(25);
    expect(media!.playbackRate).toBe(1);
    expect(Math.abs(media!.currentTime - 26)).toBeLessThan(0.15);
  });

  it('goes where the host goes', async () => {
    server = new Server([song(1), song(2), song(3)], member);
    await joinListening('room');
    await pass(3);
    server.on(3, 0);
    await pass(3);
    expect(state().item?.title).toBe('Song 3');
    server.party = { ...server.party, status: 'paused', position: 12 };
    await pass(2.5);
    expect(state().status).toBe('paused');
    expect(media!.currentTime).toBe(12);
    // play again, two seconds from now: everyone at once
    server.party = { ...server.party, status: 'playing', position_at: server.now() + 2 };
    await pass(1.75);
    expect(state().status).toBe('paused');
    await pass(1.25);
    expect(state().status).toBe('playing');
    expect(Math.abs(media!.currentTime - 13)).toBeLessThan(0.6);
  });

  it("a song that isn't for this profile is quiet, and says so, until the next one", async () => {
    const barred = song(2, 30, { may_play: false, title: null, artist: null, track_id: null });
    server = new Server([song(1, 20), barred, song(3)], member);
    await joinListening('room');
    await pass(25);
    expect(state().item).toMatchObject({
      title: "A song that isn't for this profile",
      barred: true,
    });
    expect(media!.paused).toBe(true);
    expect(roomLine(listeningRoom(), state().item)).toBe("It's quiet here until the next one");
    await pass(28);
    expect(state().item?.title).toBe('Song 3');
    expect(media!.paused).toBe(false);
    expect(Math.abs(media!.currentTime - 3)).toBeLessThan(0.6);
  });

  it('a pause here is only here, and playing on joins the others', async () => {
    server = new Server([song(1)], member);
    await joinListening('room');
    await pass(5);
    made.pause();
    await pass(10);
    expect(state().status).toBe('paused');
    expect(server.asked).toEqual([['join', { ready: true }]]);
    expect(roomLine(listeningRoom(), state().item)).toBe('Paused here. Play joins the others');
    made.resume();
    await pass(1);
    expect(state().status).toBe('playing');
    expect(Math.abs(media!.currentTime - 16)).toBeLessThan(0.6);
  });

  it('something else that pauses it (a headset, another tab) is left at that', async () => {
    server = new Server([song(1)], member);
    await joinListening('room');
    await pass(5);
    media!.pause();
    await pass(5);
    expect(state().status).toBe('paused');
    expect(listeningRoom()?.away).toBe(true);
  });

  it('a browser that wants a click first gets a play button, not a fight', async () => {
    server = new Server([song(1)], member);
    let tries = 0;
    media!.play = async () => {
      tries += 1;
      throw new Error('NotAllowedError');
    };
    await joinListening('room');
    await pass(10);
    expect(listeningRoom()?.away).toBe(true);
    expect(tries).toBeLessThan(6);
  });

  it("who doesn't steer is told so, and nothing moves", async () => {
    server = new Server([song(1), song(2)], member);
    await joinListening('room');
    await pass(2);
    made.next();
    made.seek(80);
    made.previous();
    made.jump(1);
    await flush();
    expect(server.asked).toEqual([['join', { ready: true }]]);
    expect(h.said).toContain('Only the host can control the music here');
    expect(state().item?.title).toBe('Song 1');
    expect(media!.currentTime).toBeLessThan(5);
  });

  it('is over when the server says so, and the queue stays', async () => {
    server = new Server([song(1), song(2, 100, { may_play: false })], member);
    await joinListening('room');
    await pass(2);
    server.party = { ...server.party, status: 'ended' };
    await pass(2);
    expect(listeningRoom()).toBeNull();
    expect(h.said).toContain('The listening party is over');
    expect(state().item?.title).toBe('Song 1');
    expect(state().status).toBe('playing');
    expect(state().room).toBe(false);
    // the song this profile may not hear doesn't come along
    expect(state().queue.items).toHaveLength(1);
  });

  it('no answer for a while changes nothing: the clock knows the way', async () => {
    server = new Server([song(1, 20), song(2)], member);
    await joinListening('room');
    await pass(2);
    h.api.get = async () => {
      throw new Error('offline');
    };
    await pass(24);
    expect(listeningRoom()).not.toBeNull();
    expect(state().item?.title).toBe('Song 2');
    // a room that isn't there any more is
    h.api.get = async () => {
      throw Object.assign(new Error('gone'), { response: { status: 404 } });
    };
    await pass(3);
    expect(listeningRoom()).toBeNull();
  });
});

describe('the host', () => {
  const steering = async (songs = [song(1), song(2), song(3)]) => {
    server = new Server(songs);
    await joinListening('room');
    await pass(2);
    server.asked.length = 0;
  };

  it('starts a room from the queue without a break in what plays', async () => {
    server = new Server([song(1), song(2)]);
    made.playItems([track('5'), track('m', { missing: true }), track('10'), track('20')], 2);
    await flush();
    await pass(4);
    const src = media!.src;
    server.on(1, media!.currentTime);
    const plays = vi.spyOn(media!, 'play');
    const left = await startListening(state().queue.items, 2, {
      title: 'Friday',
      adds: 'suggest',
      control: 'host',
      invite: [7],
      position: state().position,
    });
    expect(left).toBe(1);
    expect(server.asked[0]).toEqual([
      'listen',
      {
        tracks: [5, 10, 20],
        index: 1,
        position: expect.closeTo(4),
        title: 'Friday',
        adds: 'suggest',
        control_mode: 'host',
        invite: [7],
      },
    ]);
    await pass(1);
    expect(media!.src).toBe(src);
    expect(plays).not.toHaveBeenCalled();
    expect(state().item?.roomSong).toBe(1);
    expect(roomBefore()).toBeNull();
    expect(sessionStorage.getItem('ss-player:listening')).toBe('room');
  });

  it('pauses, seeks and skips for everyone', async () => {
    await steering();
    // a poll that left before the pause and comes back after it is old news
    const old = server.answer();
    let late: (p: WatchParty) => void = () => undefined;
    h.api.get = () => new Promise((r) => (late = r));
    await pass(2);
    made.pause();
    expect(media!.paused).toBe(true);
    late(old);
    await flush();
    expect(media!.paused).toBe(true);
    expect(listeningRoom()?.party.status).toBe('paused');
    const [name, body] = server.asked[0] as [string, { action: string; position: number }];
    expect([name, body.action]).toEqual(['state', 'pause']);
    expect(body.position).toBeCloseTo(4, 0);
    h.api.get = async (_id: never, rev: never) => server.answer(rev);
    await pass(3);
    expect(media!.paused).toBe(true);
    expect(listeningRoom()?.away).toBe(false);
    made.resume();
    expect(server.asked[1]).toEqual(['state', { action: 'resume' }]);
    await pass(1);
    expect(media!.paused).toBe(true);
    await pass(2);
    expect(media!.paused).toBe(false);
    made.seek(50);
    expect(server.asked[2]).toEqual(['state', { action: 'seek', position: 50 }]);
    expect(media!.currentTime).toBe(50);
    await pass(1);
    made.next();
    expect(server.asked[3]).toEqual(['state', { action: 'next', song_id: 1 }]);
    await pass(1);
    expect(state().item?.title).toBe('Song 2');
  });

  it('what they add, play, move and remove goes to the room', async () => {
    await steering();
    const [, two, three] = state().queue.items;
    made.append([track('70'), track('71', { missing: true })]);
    made.playNext([track('80')]);
    made.playItems([track('1'), track('90'), track('91')], 1);
    made.move(2, 1);
    made.remove(1);
    await flush();
    expect(server.asked).toEqual([
      ['addSongs', [70], 'end'],
      ['addSongs', [80], 'next'],
      ['addSongs', [90, 91], 'now'],
      ['changeSong', three.roomSong, 'move', two.roomSong],
      ['changeSong', two.roomSong, 'remove', undefined],
    ]);
    // nothing changed here by itself
    expect(state().queue.items).toHaveLength(3);
    expect(state().item?.title).toBe('Song 1');
  });

  it('a film leaves the room and plays', async () => {
    await steering();
    made.playItems([{ type: 'audiobook', id: 'b', title: 'A book' }]);
    await flush();
    expect(listeningRoom()).toBeNull();
    expect(server.asked).toEqual([['leave']]);
    expect(state().item?.title).toBe('A book');
  });

  it('closing the player leaves', async () => {
    await steering();
    made.stop();
    await flush();
    expect(listeningRoom()).toBeNull();
    expect(server.asked).toEqual([['leave']]);
    expect(state().status).toBe('idle');
  });

  it("what the server refuses is said, and the room's place is taken again", async () => {
    await steering();
    h.api.state = async () => {
      throw new Error('Only the host can control the music here');
    };
    made.seek(90);
    await pass(6);
    expect(h.said).toContain('Only the host can control the music here');
    expect(media!.currentTime).toBeLessThan(12);
  });

  it('the music is not kept going, shuffled, repeated or faded by one player', async () => {
    await steering([song(1, 20), song(2)]);
    made.toggleShuffle();
    made.cycleRepeat();
    await pass(17);
    expect(state().queue).toMatchObject({ shuffle: false, repeat: 'off' });
    expect(state().queue.items).toHaveLength(2);
    // four seconds of crossfade would have started it by now
    expect(state().item?.title).toBe('Song 1');
    expect(h.said).toContain('Everyone hears the same order here');
  });
});
