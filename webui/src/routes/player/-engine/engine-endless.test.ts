/** endless in the engine: the song from memory, with the element beside it */

import { describe, expect, it, vi } from 'vitest';

import { FakeMedia } from '@/test/fake-media';

import type { EndlessSound } from './endless';
import type { EngineDeps, Playable } from './engine';
import type { PlayItem } from './types';

import { PlayerEngine } from './engine';

type Ask = Parameters<NonNullable<EngineDeps['endless']>>[0];

/** a sound that is where the test says it is */
class Sound {
  playing = false;
  place = 0;
  total = 0;
  volumes: number[] = [];
  begun: number[] = [];
  ended: boolean[] = [];
  /** past the last way back it doesn't take over */
  stays = false;
  begin = (from: number) => {
    // it knows how loud before it's heard
    expect(this.volumes.length).toBeGreaterThan(0);
    this.begun.push(from);
    if (this.stays) return false;
    this.playing = true;
    this.place = from;
    return true;
  };
  end = (soft = false) => {
    if (this.playing) this.ended.push(soft);
    this.playing = false;
    return this.place;
  };
  at = () => this.place;
  heard = () => this.total;
  volume = (v: number) => void this.volumes.push(v);
}

const track = (id: string): PlayItem => ({ type: 'track', id, title: id });

function setup(more: Partial<EngineDeps> = {}) {
  let el!: FakeMedia;
  const asks: Ask[] = [];
  const answers: ((sound: EndlessSound | null) => void)[] = [];
  const store = new Map<string, string>();
  const deps: EngineDeps = {
    createMedia: (kind) => (el = new FakeMedia(kind)) as unknown as HTMLMediaElement,
    playable: async (item) => ({ url: `/s/${item.id}`, duration: 100 }) as Playable,
    progress: async () => null,
    tracks: async () => ({ audio: [], subtitles: [] }),
    subtitle: async () => '',
    transcodeStart: async (_url, t) => ({ start: t, seek: t }),
    save: () => undefined,
    store: { get: (k) => store.get(k) ?? null, set: (k, v) => void store.set(k, v) },
    now: () => 1_000_000,
    mediaSession: null,
    setInterval: () => 0,
    clearInterval: () => undefined,
    // levelling through web audio, so the volume is only yours
    level: () => true,
    endless: (ask) => {
      asks.push(ask);
      return new Promise((done) => answers.push(done));
    },
    ...more,
  };
  const engine = new PlayerEngine(deps);
  const flush = () => new Promise((r) => setTimeout(r, 0));
  return {
    engine,
    asks,
    flush,
    get el() {
      return el;
    },
    answer: async (sound: Sound | null, n = answers.length - 1) => {
      answers[n](sound as unknown as EndlessSound | null);
      await flush();
    },
    /** one song on endless, its sound playing from ten seconds in */
    async going() {
      const sound = new Sound();
      engine.playItems([track('1'), track('2')]);
      await flush();
      engine.setRepeat('endless');
      await this.answer(sound);
      el.tick(10);
      return sound;
    },
  };
}

describe('endless', () => {
  it('is after repeat one for a song, and not there for a video or without web audio', async () => {
    const t = setup();
    t.engine.playItems([track('1')]);
    await t.flush();
    const seen = [1, 2, 3, 4].map(() => {
      t.engine.cycleRepeat();
      return t.engine.getState().queue.repeat;
    });
    expect(seen).toEqual(['all', 'one', 'endless', 'off']);
    t.engine.playItems([{ type: 'movie', id: '1', title: 'm' }]);
    await t.flush();
    t.engine.setRepeat('one');
    t.engine.cycleRepeat();
    expect(t.engine.getState().queue.repeat).toBe('off');
    const none = setup({ endless: undefined });
    none.engine.playItems([track('1')]);
    await none.flush();
    none.engine.setRepeat('one');
    none.engine.cycleRepeat();
    expect(none.engine.getState().queue.repeat).toBe('off');
  });

  it('takes over from the element once it is ready, and says where the sound is', async () => {
    const t = setup();
    t.engine.playItems([track('1'), track('2')]);
    await t.flush();
    t.engine.setVolume(0.6);
    t.engine.setRepeat('endless');
    expect(t.engine.getState().endless).toBe('finding');
    t.el.tick(5);
    expect(t.engine.getState().position).toBe(5);
    const sound = new Sound();
    await t.answer(sound);
    expect(t.engine.getState().endless).toBe('on');
    t.el.tick(6);
    expect(sound.begun).toEqual([6]);
    expect(sound.volumes).toEqual([0.6]);
    expect(t.asks).toHaveLength(1);
    // the element lags a little: the sound is what's heard
    sound.place = 42;
    t.el.tick(41.8);
    expect(t.engine.getState().position).toBe(42);
    expect(sound.begun).toHaveLength(1);
    // it jumped: the element goes along, and its catching up is no stall
    t.asks[0].landed(12.5);
    expect(t.el.currentTime).toBe(12.5);
    t.el.emit('waiting');
    expect(t.engine.getState().status).toBe('playing');
  });

  it('pauses with the element, which stays where the sound was, and goes on from there', async () => {
    const t = setup();
    const sound = await t.going();
    sound.place = 33;
    t.engine.pause();
    expect([sound.playing, sound.ended, t.el.currentTime]).toEqual([false, [false], 33]);
    expect(t.engine.getState().status).toBe('paused');
    t.engine.resume();
    await t.flush();
    t.el.tick(33.1);
    expect(sound.begun).toEqual([10, 33.1]);
    // the headphones' own button pauses the element behind our back
    sound.place = 50;
    t.el.pause();
    expect([sound.playing, t.el.currentTime]).toEqual([false, 50]);
    // an element says it paused a little later: the sound doesn't wait for that
    t.engine.resume();
    await t.flush();
    t.el.tick(50.1);
    t.el.pause = () => void (t.el.paused = true);
    t.engine.pause();
    expect(sound.playing).toBe(false);
  });

  it('goes where you seek', async () => {
    const t = setup();
    const sound = await t.going();
    t.engine.seek(70);
    expect([sound.playing, t.el.currentTime]).toEqual([false, 70]);
    // not before the element is there
    t.el.tick(70);
    expect(sound.begun).toEqual([10]);
    t.el.emit('seeked');
    t.el.tick(70.2);
    expect(sound.begun).toEqual([10, 70.2]);
  });

  it('is as loud as the song, muted too', async () => {
    const t = setup();
    const sound = await t.going();
    sound.volumes.length = 0;
    t.engine.setVolume(0.3);
    t.engine.setMuted(true);
    t.engine.setMuted(false);
    // past full is the boost after it, which both go through
    t.engine.setVolume(1.5);
    expect(sound.volumes).toEqual([0.3, 0, 0.3, 1]);
  });

  it('turned off, the song plays on to its end and the next one comes', async () => {
    const t = setup();
    const sound = await t.going();
    sound.place = 40;
    t.el.currentTime = 39.95;
    t.engine.setRepeat('off');
    expect(sound.ended).toEqual([true]);
    // a blink off: left alone. moving it would be heard
    expect(t.el.currentTime).toBe(39.95);
    expect(t.engine.getState().endless).toBeNull();
    t.el.finish();
    await t.flush();
    expect(t.engine.getState().item?.id).toBe('2');
  });

  it('hands over from the right place when the element was left behind', async () => {
    const t = setup();
    const sound = await t.going();
    sound.place = 40;
    t.el.currentTime = 12;
    t.engine.setRepeat('off');
    expect(t.el.currentTime).toBe(40);
  });

  it('stops for another song, for stop, for another speed and for a sleep at the end', async () => {
    const next = setup();
    const a = await next.going();
    next.engine.next();
    expect(a.playing).toBe(false);
    await next.flush();
    next.el.tick(1);
    expect(next.asks.map((x) => x.item.id)).toEqual(['1', '2']);
    expect(next.asks[0].wanted()).toBe(false);

    const stop = setup();
    const b = await stop.going();
    stop.engine.stop();
    expect([b.playing, stop.engine.getState().endless]).toEqual([false, null]);

    const speed = setup();
    const c = await speed.going();
    speed.engine.setRate(1.25);
    speed.el.tick(11);
    expect(c.playing).toBe(false);

    const sleep = setup();
    const d = await sleep.going();
    sleep.engine.setSleep('end');
    sleep.el.tick(11);
    expect(d.playing).toBe(false);
  });

  it('repeats a song it cannot do, and says so in the button', async () => {
    const t = setup();
    t.engine.playItems([track('1'), track('2')]);
    await t.flush();
    t.engine.setRepeat('endless');
    await t.answer(null);
    expect(t.engine.getState().endless).toBe('cannot');
    t.el.tick(20);
    expect(t.asks).toHaveLength(1);
    t.el.finish();
    await t.flush();
    expect(t.engine.getState().item?.id).toBe('1');
    expect(t.engine.getState().status).toBe('playing');
  });

  it('an answer nobody waits for any more is dropped, and asked for again when wanted', async () => {
    const t = setup();
    t.engine.playItems([track('1')]);
    await t.flush();
    t.engine.setRepeat('endless');
    t.engine.setRepeat('off');
    expect(t.asks[0].wanted()).toBe(false);
    const late = new Sound();
    await t.answer(late);
    expect(t.engine.getState().endless).toBeNull();
    t.el.tick(3);
    expect([late.begun, t.engine.getState().endless]).toEqual([[], null]);
    t.engine.setRepeat('endless');
    expect(t.asks).toHaveLength(2);
    expect(t.asks[0].wanted()).toBe(false);
  });

  it('counts what was heard of a song that keeps jumping back', async () => {
    const listened = vi.fn(async () => 5);
    const counted = vi.fn();
    const t = setup({ listened, counted });
    const sound = await t.going();
    // half the song has been heard, and it never got past a quarter
    sound.place = 20;
    sound.total = 30;
    t.el.tick(20);
    await t.flush();
    expect(listened).toHaveBeenCalledTimes(1);
    t.el.tick(20);
    expect(counted).not.toHaveBeenCalled();
    sound.total = 51;
    t.el.tick(20);
    expect(counted).toHaveBeenCalledWith(5);
  });

  it('is off in a listening party', async () => {
    const t = setup();
    const sound = await t.going();
    t.engine.setRoom(() => false);
    t.el.tick(11);
    expect(sound.playing).toBe(false);
    expect(t.engine.getState().queue.repeat).toBe('off');
  });
});
