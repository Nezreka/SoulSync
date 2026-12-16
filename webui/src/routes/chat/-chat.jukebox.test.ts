import { describe, expect, it } from 'vitest';

import {
  EMPTY_JBX,
  elapsedOf,
  fallbackQuery,
  idleMessage,
  noteNow,
  radioAvoid,
  skipNeeded,
  subEvent,
  watchdogStep,
  type JbxState,
} from './-chat.jukebox';

const T0 = 1_800_000_000_000;
const track = (id: string, extra = {}) => ({
  id,
  ti: `Artist - ${id}`,
  d: 200,
  by: 'amy',
  ...extra,
});

describe('jukebox timing', () => {
  it('a track already playing when we arrive starts from its publisher clock', () => {
    const now = track('aaaaaaaaaaa', { at: T0 / 1000 - 30 });
    const seen = noteNow(null, now, T0);
    expect(seen).toEqual({ id: 'aaaaaaaaaaa', localStart: T0, base: 30 });
    expect(elapsedOf(now, seen, T0 + 10_000)).toBe(40);
  });

  it('a handoff we watched starts at zero on our clock, whatever the DJ clock said', () => {
    const seen1 = noteNow(null, track('aaaaaaaaaaa', { at: T0 / 1000 }), T0);
    // the DJ's clock runs 10 minutes fast
    const next = track('bbbbbbbbbbb', { at: T0 / 1000 + 600 });
    const seen2 = noteNow(seen1, next, T0 + 5000);
    expect(seen2!.base).toBe(0);
    expect(elapsedOf(next, seen2, T0 + 9000)).toBe(4);
  });

  it('a wild clock reads as no offset', () => {
    expect(noteNow(null, track('aaaaaaaaaaa', { at: T0 / 1000 - 200_000 }), T0)!.base).toBe(0);
  });

  it('a skip needs a majority of listeners, at least one', () => {
    expect(skipNeeded(0)).toBe(1);
    expect(skipNeeded(3)).toBe(2);
    expect(skipNeeded(4)).toBe(2);
  });
});

describe('the DJ watchdog', () => {
  const st = (o: Partial<JbxState>): JbxState => ({ ...EMPTY_JBX, ...o });
  const base = {
    elapsed: 10,
    effDuration: 200,
    playerEnded: false,
    needed: 1,
    isDj: true,
    hasListeners: true,
    starvedAt: 0,
    nowMs: T0,
  };

  it('the DJ starts the queue when nothing plays', () => {
    expect(watchdogStep({ ...base, st: st({ queue: [track('aaaaaaaaaaa')] }) }).advance).toBe(true);
  });

  it('leaves a playing track alone, and an empty queue', () => {
    const playing = st({ now: track('aaaaaaaaaaa'), queue: [track('bbbbbbbbbbb')] });
    expect(watchdogStep({ ...base, st: playing }).advance).toBe(false);
    expect(watchdogStep({ ...base, st: st({}) }).advance).toBe(false);
  });

  it('moves on when the track ran out, the player ended, or the room voted to skip', () => {
    const playing = st({ now: track('aaaaaaaaaaa'), queue: [track('bbbbbbbbbbb')] });
    expect(watchdogStep({ ...base, st: playing, elapsed: 209 }).advance).toBe(true);
    expect(watchdogStep({ ...base, st: playing, playerEnded: true }).advance).toBe(true);
    expect(watchdogStep({ ...base, st: { ...playing, skips: 1 } }).advance).toBe(true);
    // no length known, nobody tuned in: fifteen minutes
    expect(watchdogStep({ ...base, st: playing, effDuration: null, elapsed: 899 }).advance).toBe(
      false,
    );
    expect(watchdogStep({ ...base, st: playing, effDuration: null, elapsed: 901 }).advance).toBe(
      true,
    );
  });

  it('anyone else waits 45s for a DJ who left before moving it', () => {
    const waiting = st({ queue: [track('aaaaaaaaaaa')] });
    const first = watchdogStep({ ...base, st: waiting, isDj: false });
    expect(first).toMatchObject({ advance: false, starvedAt: T0 });
    expect(
      watchdogStep({ ...base, st: waiting, isDj: false, starvedAt: T0, nowMs: T0 + 40_000 })
        .advance,
    ).toBe(false);
    expect(
      watchdogStep({ ...base, st: waiting, isDj: false, starvedAt: T0, nowMs: T0 + 46_000 }),
    ).toMatchObject({
      advance: true,
      starvedAt: 0,
    });
  });

  it('auto-DJ refills an empty queue only for the DJ, with someone listening', () => {
    const dry = st({ radio: true, now: track('aaaaaaaaaaa') });
    expect(watchdogStep({ ...base, st: dry }).autoQueue).toBe(true);
    expect(watchdogStep({ ...base, st: dry, hasListeners: false }).autoQueue).toBe(false);
    expect(watchdogStep({ ...base, st: dry, isDj: false }).autoQueue).toBe(false);
    expect(watchdogStep({ ...base, st: { ...dry, radio: false } }).autoQueue).toBe(false);
  });
});

describe('auto-DJ and the queue event', () => {
  it('steers away from what was just heard: ids, titles and their artists', () => {
    const a = radioAvoid({
      ...EMPTY_JBX,
      now: track('aaaaaaaaaaa', { ti: 'Björk - Jóga' }),
      history: [track('bbbbbbbbbbb', { ti: 'Hunter' })],
    });
    expect([...a.ids]).toEqual(['aaaaaaaaaaa', 'bbbbbbbbbbb']);
    expect(a.text).toEqual(['Björk - Jóga', 'Hunter', 'Björk']);
  });

  it('searches neighbours without the (Official Video) noise', () => {
    expect(fallbackQuery('Björk - Jóga (Official Video) [HD]')).toBe('Björk - Jóga');
  });

  it('a pick becomes jbx.sub, auto ones marked with why', () => {
    expect(subEvent({ id: 'aaaaaaaaaaa', title: 'x'.repeat(200), duration: 99 })).toEqual({
      k: 'jbx.sub',
      id: 'aaaaaaaaaaa',
      ti: 'x'.repeat(120),
      d: 99,
    });
    expect(subEvent({ id: 'aaaaaaaaaaa', title: 't' }, { why: 'similar to Björk' })).toMatchObject({
      a: 1,
      w: 'similar to Björk',
    });
  });

  it('says why nothing plays', () => {
    expect(idleMessage({ ...EMPTY_JBX, queue: [track('aaaaaaaaaaa')] })).toMatch(/Waiting/);
    expect(idleMessage({ ...EMPTY_JBX, radio: true })).toMatch(/starting point/);
    expect(idleMessage(EMPTY_JBX)).toMatch(/Nothing playing/);
  });
});
