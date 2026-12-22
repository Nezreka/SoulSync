import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { extractFunction } from './vanilla-extract';

// the dock's shuffle, through the real queue functions: every song plays once
// before any plays again, then the queue ends (or radio takes over), and
// Previous walks back through what really played.
const source = readFileSync(resolve(process.cwd(), 'static/media-player.js'), 'utf8');
const functions = [
  'npNextUp',
  'npQueueHasNext',
  'npShuffleLeft',
  'npPlayedStep',
  'npShuffleNext',
  'npNotePlayed',
  'npSongsLeft',
  'npTopUpQueue',
  'npCanGrow',
  'npGrowQueue',
  'npRadioTrackId',
  'npEnsureCurrentTrackInQueue',
  'handleNpShuffle',
  'removeFromQueue',
  'npReorderQueue',
  'playNextInQueue',
  'playPreviousInQueue',
  'updateNpPrevNextButtons',
  'onAudioEnded',
  'playQueueItem',
]
  .map((name) => extractFunction(name, source))
  .join('\n');

interface Dock {
  play: (index: number) => Promise<{ status: string }>;
  next: () => void;
  previous: () => void;
  ended: () => void;
  shuffle: () => void;
  remove: (index: number) => void;
  move: (from: number, to: number) => void;
  add: (title: string) => void;
  repeat: (mode: string) => void;
  radio: (on: boolean) => void;
  titles: () => string[];
}

const flush = async () => {
  for (let i = 0; i < 12; i++) await Promise.resolve();
};
const played: string[] = [];
const fetchRadio = vi.fn();
/** songs whose file is gone */
const dead = new Set<string>();

function dock(titles: string[]): Dock {
  const fetch = vi.fn(async (_url: string, init: { body: string }) => {
    const { title } = JSON.parse(init.body) as { title: string };
    if (!dead.has(title)) played.push(title);
    return { json: async () => ({ success: !dead.has(title), error: 'File not found' }) };
  });
  return new Function(
    'fetch',
    'npFetchRadioTracks',
    'start',
    `
    const row = (title) => ({ title, lib2_track_id: 1, file_path: '/m/' + title, is_library: true });
    let npQueue = start.map(row), npQueueIndex = -1, npRepeatMode = 'off', npShuffleOn = false, npRadioMode = false, npMore = null;
    let npPlayed = [], npPlayedAt = -1, npShuffleRound = 0, npShuffleAsked = [], npShufflePick = null;
    const NP_KEEP_AHEAD = 3;
    let npPlaybackGeneration = 0, npPlaybackAbort = new AbortController(), npPlaybackSetup = Promise.resolve();
    let npLoadingQueueItem = false, npXfadeHandoff = null, npXfadeActive = false, npSleepEndOfTrack = false;
    let currentTrack = null, npAutoDownloadQueue = false;
    const audioPlayer = { currentTime: 0, paused: false, loop: false, play: () => {} };
    const setTrackInfo = (t) => { currentTrack = t; };
    const nothing = () => {};
    const console = { log: nothing, warn: nothing, error: nothing };
    const npCancelCrossfade = nothing, showLoadingAnimation = nothing, hideLoadingAnimation = nothing, renderNpQueue = nothing,
      setPlayingState = nothing, syncShuffleRepeatUI = nothing, showToast = nothing, npUpdateUpNext = nothing, npScheduleQueuePrefetch = nothing,
      npStopQueuePrefetchPolling = nothing, npMaybeMarkScrobbleEligible = nothing, npPrepareMissing = nothing;
    const stopStream = async () => {};
    const startAudioPlayback = async () => ({ status: 'played' });
    ${functions}
    return {
      play: (i) => playQueueItem(i),
      next: playNextInQueue,
      previous: playPreviousInQueue,
      ended: onAudioEnded,
      shuffle: handleNpShuffle,
      remove: removeFromQueue,
      move: npReorderQueue,
      add: (title) => { npQueue.push(row(title)); updateNpPrevNextButtons(); },
      repeat: (mode) => { npRepeatMode = mode; updateNpPrevNextButtons(); },
      radio: (on) => { npRadioMode = on; updateNpPrevNextButtons(); },
      titles: () => npQueue.map((t) => t.title),
    };
  `,
  )(fetch, fetchRadio, titles) as Dock;
}

const SONGS = ['a', 'b', 'c', 'd', 'e', 'f'];
const button = (id: string) => document.getElementById(id) as HTMLButtonElement;

/** a shuffled queue with its first song playing */
async function shuffled(songs = SONGS) {
  const d = dock(songs);
  d.shuffle();
  await d.play(0);
  return d;
}

async function step(action: () => void) {
  action();
  await flush();
}

beforeEach(() => {
  played.length = 0;
  dead.clear();
  fetchRadio.mockClear();
  document.body.innerHTML = '<button id="np-prev-btn"></button><button id="np-next-btn"></button>';
});

describe('dock shuffle', () => {
  it('plays every song once, then ends', async () => {
    const d = await shuffled();
    for (let i = 0; i < 20; i++) await step(d.ended);
    expect(played).toHaveLength(SONGS.length);
    expect([...played].sort()).toEqual(SONGS);
    expect(button('np-next-btn').disabled).toBe(true);
    expect(fetchRadio).not.toHaveBeenCalled();
  });

  it('hands over to radio once every song has played', async () => {
    const d = await shuffled(['a', 'b']);
    d.radio(true);
    // asked for while b plays, so it's there when b ends
    await step(d.ended);
    expect(fetchRadio.mock.calls).toEqual([[{ quiet: true }]]);
    await step(d.ended);
    expect(fetchRadio.mock.calls).toEqual([[{ quiet: true }], [{ advance: true }]]);
    // what radio adds is what shuffle still has to play
    d.add('r');
    await step(d.ended);
    expect(played.at(-1)).toBe('r');
  });

  it('repeat all goes round again, a whole round each time', async () => {
    const d = await shuffled();
    d.repeat('all');
    for (let i = 1; i < SONGS.length * 3; i++) await step(d.ended);
    for (const round of [0, 1, 2]) {
      const songs = played.slice(round * SONGS.length, (round + 1) * SONGS.length);
      expect(songs.sort()).toEqual(SONGS);
    }
    // never the same song twice in a row where the rounds meet
    played.forEach((title, i) => expect(title).not.toBe(played[i - 1]));
  });

  it('previous goes back through what really played, and next returns', async () => {
    const d = await shuffled();
    expect(button('np-prev-btn').disabled).toBe(true);
    await step(d.next);
    await step(d.next);
    expect(button('np-prev-btn').disabled).toBe(false);
    const [first, second, third] = played;
    await step(d.previous);
    await step(d.previous);
    await step(d.next);
    await step(d.next);
    expect(played.slice(3)).toEqual([second, first, second, third]);
    // and from there on to the songs that haven't played
    for (let i = 0; i < 20; i++) await step(d.ended);
    expect(played.slice(7).sort()).toEqual(SONGS.filter((s) => !played.slice(0, 3).includes(s)));
  });

  it('a song picked by hand counts as played, and previous returns from it', async () => {
    const d = await shuffled();
    await d.play(4);
    await step(d.previous);
    expect(played).toEqual(['a', 'e', 'a']);
    await step(d.next);
    for (let i = 0; i < 20; i++) await step(d.ended);
    expect(played.slice(4).sort()).toEqual(['b', 'c', 'd', 'f']);
  });

  it('keeps count while rows are moved, removed and added', async () => {
    const d = await shuffled();
    await step(d.next);
    const [, second] = played;
    d.move(0, 5);
    d.add('g');
    // a song that has not played goes
    const gone = d.titles().findIndex((t) => !played.includes(t));
    const goneTitle = d.titles()[gone];
    d.remove(gone);
    await step(d.previous);
    expect(played.at(-1)).toBe('a');
    await step(d.next);
    expect(played.at(-1)).toBe(second);
    for (let i = 0; i < 20; i++) await step(d.ended);
    const expected = [...SONGS, 'g'].filter((s) => s !== 'a' && s !== goneTitle);
    expect(played.slice(3).sort()).toEqual(expected);
  });

  it('removing the playing song goes on to one that has not played', async () => {
    const d = await shuffled(['a', 'c', 'b']);
    // c played by hand, then back on a: b is the only one left
    await d.play(1);
    await d.play(0);
    await step(() => d.remove(0));
    expect(played).toEqual(['a', 'c', 'a', 'b']);
  });

  it('a click after the last song starts over', async () => {
    const d = await shuffled(['a', 'b', 'c']);
    for (let i = 0; i < 5; i++) await step(d.ended);
    expect(played).toHaveLength(3);
    await d.play(1);
    for (let i = 0; i < 5; i++) await step(d.ended);
    expect(played.slice(3).sort()).toEqual(['a', 'b', 'c']);
  });

  it('a queue of missing files is tried once each, repeat all or not', async () => {
    vi.useFakeTimers();
    try {
      SONGS.slice(1).forEach((s) => dead.add(s));
      const d = await shuffled();
      d.repeat('all');
      await step(d.ended);
      for (let i = 0; i < 20; i++) await vi.advanceTimersByTimeAsync(500);
      expect(played).toEqual(['a']);
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });

  it('without shuffle the queue still plays in order, previous included', async () => {
    const d = dock(SONGS);
    await d.play(3);
    await step(d.previous);
    await step(d.next);
    for (let i = 0; i < 20; i++) await step(d.ended);
    expect(played).toEqual(['d', 'c', 'd', 'e', 'f']);
  });
});
