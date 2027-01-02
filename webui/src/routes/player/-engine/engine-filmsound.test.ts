/** even sound and clear voices: who does it (this browser or the converter), and
 *  that turning it on doesn't lose somebody's place */

import { describe, expect, it } from 'vitest';

import { FakeMedia } from '@/test/fake-media';

import type { EngineDeps, Playable, TrackPick } from './engine';
import type { FilmSound } from './filmsound';
import type { ItemType, MediaKind, PlayItem } from './types';

import { PlayerEngine } from './engine';

const LOUD = { integrated_lufs: -16, true_peak_db: -1, audio_stream: 0 };
const item = (type: ItemType, id = '1'): PlayItem => ({ type, id, title: id });

function setup(
  playable: (pick?: TrackPick) => Partial<Playable>,
  kept: [string, string][] = [],
  more: Partial<EngineDeps> = {},
) {
  const media: Partial<Record<MediaKind, FakeMedia>> = {};
  const store = new Map(kept);
  const shaped: FilmSound[] = [];
  const picks: (TrackPick | undefined)[] = [];
  const deps: EngineDeps = {
    createMedia: (kind) => (media[kind] = new FakeMedia(kind)) as unknown as HTMLMediaElement,
    playable: async (_i, _q, pick) => {
      picks.push(pick);
      return { url: '/s', duration: 6000, ...playable(pick) };
    },
    progress: async () => null,
    tracks: async () => ({ audio: [], subtitles: [] }),
    subtitle: async () => '',
    transcodeStart: async (_url, t) => ({ start: t, seek: t }),
    save: () => undefined,
    shape: (el, sound) => {
      if (el !== (media.video as unknown)) throw new Error('only a film is shaped');
      shaped.push(sound);
      return true;
    },
    store: { get: (k) => store.get(k) ?? null, set: (k, v) => void store.set(k, v) },
    now: () => 0,
    setInterval: () => 0,
    clearInterval: () => undefined,
    ...more,
  };
  const engine = new PlayerEngine(deps);
  const flush = () => new Promise((r) => setTimeout(r, 0));
  const play = async (type: ItemType = 'movie') => {
    engine.playItems([item(type)]);
    await flush();
  };
  return { engine, media, store, shaped, picks, flush, play };
}

describe('even sound', () => {
  it('is off until somebody wants it, and asks the server for nothing', async () => {
    const t = setup(() => ({ loudness: LOUD }));
    await t.play();
    expect(t.shaped.at(-1)).toEqual({ even: 'off', voices: false });
    expect(t.picks[0]).not.toHaveProperty('sound');
    expect(t.engine.getState().level).toBeNull();
  });

  it('comes on in the middle of a film, at its level, and stays for the next one', async () => {
    const t = setup(() => ({ loudness: LOUD }));
    await t.play();
    t.media.video!.tick(50);
    t.engine.setFilmSound({ even: 'night' });
    expect(t.shaped.at(-1)).toEqual({ even: 'night', voices: false });
    expect(t.engine.getState().level).toEqual({ db: -8, basis: 'video' });
    await t.flush();
    expect(t.picks).toHaveLength(1); // the same stream goes on
    expect(t.store.get('even')).toBe('night');
    const again = setup(() => ({}), [...t.store]);
    await again.play();
    expect(again.shaped.at(-1)?.even).toBe('night');
    expect(again.picks[0]?.sound).toEqual({ even: 'night', voices: false });
  });

  it('is asked for again when it plays: before a click a page has no sound to change', async () => {
    const t = setup(() => ({}), [['even', 'on']]);
    await t.play();
    t.shaped.length = 0;
    t.media.video!.emit('playing');
    expect(t.shaped).toEqual([{ even: 'on', voices: false }]);
  });

  it('is for an advert in the break too, and never for a song', async () => {
    const t = setup(() => ({}), [['even', 'on']]);
    await t.play('commercial');
    expect(t.shaped.at(-1)?.even).toBe('on');
    const before = t.shaped.length;
    await t.play('track'); // shape() throws for anything but the film's element
    expect(t.engine.getState().status).toBe('playing');
    expect(t.shaped).toHaveLength(before);
  });

  it('leaves a film alone that the converter evened out already', async () => {
    const made = '/api/player/token-transcode/movie/1/index.m3u8?ct=x&even=on&level=1';
    const t = setup(
      (pick) => ({ url: pick?.sound ? made : '/s/index.m3u8', loudness: LOUD }),
      [['even', 'on']],
    );
    await t.play();
    expect(t.shaped.at(-1)).toEqual({ even: 'off', voices: false });
    expect(t.engine.getState().level).toBeNull(); // not turned down twice
    // off again: the converter has to make it without
    t.media.video!.tick(70);
    t.engine.setFilmSound({ even: 'off' });
    await t.flush();
    expect(t.picks).toHaveLength(2);
    expect(t.media.video!.src).toContain('/s/index.m3u8');
    expect(t.engine.getState().position).toBe(70);
  });
});

describe('even sound nobody picked', () => {
  const byItself = (url?: string) => url === undefined || !url.includes('direct');

  it('is on by itself, keeps nothing, and a pick of somebody stays', async () => {
    const t = setup(() => ({ loudness: LOUD }), [], { evensByItself: byItself });
    expect(t.engine.getState().filmSound.even).toBe('on');
    await t.play();
    expect(t.shaped.at(-1)).toEqual({ even: 'on', voices: false });
    expect(t.engine.getState().level).toEqual({ db: -8, basis: 'video' });
    t.engine.setFilmSound({ voices: true });
    expect(t.store.has('even')).toBe(false); // voices alone isn't a pick of this
    t.engine.setFilmSound({ even: 'off' });
    await t.play();
    expect(t.shaped.at(-1)?.even).toBe('off');
    const again = setup(() => ({}), [...t.store], { evensByItself: byItself });
    await again.play();
    expect(again.shaped.at(-1)).toEqual({ even: 'off', voices: true });
  });

  it('is asked of the converter, and off for a film this browser can’t even out', async () => {
    let url = '/direct';
    const t = setup(() => ({ url, loudness: LOUD }), [], { evensByItself: byItself });
    await t.play();
    expect(t.picks[0]?.sound).toEqual({ even: 'on', voices: false });
    expect(t.engine.getState().filmSound.even).toBe('off'); // what the menu says
    expect(t.shaped.at(-1)?.even).toBe('off');
    expect(t.engine.getState().level).toBeNull();
    url = '/s/index.m3u8?even=on';
    await t.play();
    expect(t.engine.getState().filmSound.even).toBe('on');
    // picked where it was off by itself: that's a pick too
    url = '/direct';
    await t.play();
    t.engine.setFilmSound({ even: 'off' });
    expect(t.store.get('even')).toBe('off');
  });

  it('never leaves a film turned down without it', async () => {
    let ready = false;
    let later: (() => void) | undefined;
    const t = setup(() => ({ loudness: LOUD }), [], {
      evensByItself: byItself,
      shape: (_el, _sound, then) => {
        later = then;
        return ready;
      },
      level: () => false,
    });
    await t.play();
    expect(t.media.video!.volume).toBe(1);
    ready = true;
    later!();
    expect(t.media.video!.volume).toBeCloseTo(10 ** (-8 / 20), 3);
  });
});

describe('clear voices', () => {
  it("are this browser's job in stereo", async () => {
    const t = setup(() => ({ film_sound: { channels: 2 } }));
    await t.play();
    t.engine.setFilmSound({ voices: true });
    await t.flush();
    expect(t.picks).toHaveLength(1);
    expect(t.shaped.at(-1)).toEqual({ even: 'off', voices: true });
  });

  it("are the converter's in surround, from the same spot, paused or not", async () => {
    const t = setup((pick) => ({
      url: pick?.sound?.voices ? '/api/player/transcode/movie/1?voices=1' : '/s',
      film_sound: { channels: 6 },
    }));
    await t.play();
    t.media.video!.tick(90);
    t.engine.pause();
    t.engine.setFilmSound({ voices: true });
    await t.flush();
    expect(t.picks).toHaveLength(2);
    expect(t.engine.getState()).toMatchObject({ position: 90, status: 'paused' });
    // and not a second time here
    expect(t.shaped.at(-1)).toEqual({ even: 'off', voices: false });
    // even sound on top is this browser's again: nothing starts over
    t.engine.setFilmSound({ even: 'on' });
    await t.flush();
    expect(t.picks).toHaveLength(2);
    expect(t.shaped.at(-1)).toEqual({ even: 'on', voices: false });
  });

  it('picked with nothing playing only remembers it', async () => {
    const t = setup(() => ({}));
    t.engine.setFilmSound({ voices: true });
    await t.flush();
    expect(t.picks).toHaveLength(0);
    expect(t.store.get('voices')).toBe('1');
  });
});
