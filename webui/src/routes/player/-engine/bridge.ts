/**
 * gapless: the next song starts on the audio clock, at the very sample this
 * one ends, from its decoded opening. its element is only up a moment later,
 * so it catches up without a sound and takes over at the same spot.
 *
 * it used to start over at 0:00 while the bridge still played: the first
 * third of a second was heard twice, and the music jumped back.
 */
import type { ScheduledHandoff } from './automix';

import { listen, whereIs } from './endless';

/** the song's own way out, for a sound that takes its place for a moment */
export interface Beside {
  /** where that sound joins: the equalizer, the boost, the visuals */
  into: AudioNode;
  /** the element's own share of what's heard (1), to turn off meanwhile */
  own: AudioParam;
  /** the element's latest samples (mono), heard or not */
  hear: () => Float32Array;
}

/** nearer than this (s) and nobody hears the change from one to the other */
const CLOSE = 0.004;
/** how near it's tried to get, one go after the other */
const GOES = [0.001, 0.001, 0.001, CLOSE, CLOSE];
/** firefox lands ten milliseconds off as often as not: the rest of the way it
 *  goes a little faster or slower for this long (s), which nobody hears yet */
const NUDGE = 0.5;
const NUDGES = 3;
/** heard nothing it knows (a stutter, a quiet moment): listen again this often */
const LISTENS = 5;
/** the change from one to the other (s) */
const SWAP = 0.04;

const wait = (ms: number) => new Promise<void>((ok) => setTimeout(ok, ms));

/** the element has landed where it was sent, or won't say so */
const landed = (el: HTMLMediaElement) =>
  new Promise<void>((ok) => {
    const done = () => {
      clearTimeout(late);
      el.removeEventListener('seeked', done);
      ok();
    };
    const late = setTimeout(done, 1500);
    el.addEventListener('seeked', done);
  });

export class Bridge {
  /** the song before it is over: this is what's heard */
  leading = false;
  private over = false;
  private taking = false;
  /** there was nothing to hear that it knows */
  private quiet = false;

  constructor(
    readonly id: string,
    private readonly ctx: AudioContext,
    private readonly sound: ScheduledHandoff,
    private readonly song: AudioBuffer,
    private readonly beside: Beside,
    /** the level the song plays at (linear); the listener's volume comes on top */
    private readonly level: number,
    /** a piece of sound the song only ends (blend.ts): from ``alone`` seconds in
     *  it's just the song, which is ``shift`` seconds further on its own clock */
    private readonly piece: { alone: number; shift: number } | null = null,
  ) {}

  /** a blend, and not the song itself */
  get blends() {
    return this.piece !== null;
  }

  /** where the sound is, on its own clock (s) */
  at() {
    return this.sound.at();
  }

  /** what's heard goes over into this, ``over`` seconds long, where both are the same */
  slipIn(over: number) {
    this.leading = true;
    const { own } = this.beside;
    const { startTime } = this.sound;
    own.cancelScheduledValues(this.ctx.currentTime);
    own.setValueAtTime(1, startTime);
    own.linearRampToValueAtTime(0, startTime + over);
  }

  /** the song before it ended: its element loads this one without a sound */
  lead() {
    this.leading = true;
    this.own(0);
  }

  /** the listener turned it up, down or off */
  setVolume(volume: number) {
    if (!this.over) this.sound.setGain(volume * this.level);
  }

  /** nothing of it is heard any more, and the element is */
  drop() {
    if (this.over) return;
    this.over = true;
    this.sound.cancel();
    if (this.leading) this.own(1);
  }

  /**
   * ``el`` plays the same song without a sound: bring it to the same spot,
   * then change over. false: dropped on the way
   */
  async handTo(el: HTMLMediaElement): Promise<boolean> {
    if (this.taking || this.over) return false;
    this.taking = true;
    const { alone, shift } = this.piece ?? { alone: 0, shift: 0 };
    while (!this.over && this.sound.at() < alone)
      await wait(Math.max(20, (alone - this.sound.at()) * 1000));
    if (this.over) return false;
    // how long a jump takes: guessed first, then known
    let lead = 0.05;
    let off = 0;
    this.quiet = false;
    for (const close of GOES) {
      const there = landed(el);
      el.currentTime = this.sound.at() + shift + lead;
      await there;
      // what it's heard by has to be from after the jump
      await wait(120);
      if (this.over) return false;
      off = await this.ahead(el, shift);
      if (this.over) return false;
      // by its clock alone it can't be told any closer
      if (Math.abs(off) <= (this.quiet ? CLOSE : close)) break;
      lead -= off;
    }
    for (let n = 0; n < NUDGES && Math.abs(off) > CLOSE && this.left() > 2; n++) {
      const rate = el.playbackRate;
      el.playbackRate = rate * Math.min(1.1, Math.max(0.9, 1 - off / NUDGE));
      await wait(NUDGE * 1000);
      el.playbackRate = rate;
      await wait(150);
      off = await this.ahead(el, shift);
      if (this.over) return false;
    }
    const now = this.ctx.currentTime;
    const { own } = this.beside;
    own.cancelScheduledValues(now);
    own.setValueAtTime(0, now);
    own.linearRampToValueAtTime(1, now + SWAP);
    this.sound.fadeOut(SWAP);
    await wait(SWAP * 1000 + 30);
    if (this.over) return false;
    this.over = true;
    this.sound.cancel();
    return true;
  }

  /** how much of the sound there still is (s) */
  private left(): number {
    return this.song.duration - this.sound.at();
  }

  /** how far ahead of the bridge the element is (s). its clock is up to a
   *  tenth of a second off what comes out of it, so it's listened to; a quiet
   *  opening says nothing, and the clock has to do */
  private async ahead(el: HTMLMediaElement, shift: number): Promise<number> {
    for (let n = 0; n < (this.quiet ? 1 : LISTENS) && !this.over; n++) {
      if (n) await wait(60);
      const { heard, at } = listen(() => this.sound.at(), this.beside.hear);
      const there = whereIs(heard, this.song, at, 0.3);
      if (there !== null) {
        this.quiet = false;
        return there - at;
      }
    }
    this.quiet = true;
    return el.currentTime - shift - this.sound.at();
  }

  private own(value: number) {
    const now = this.ctx.currentTime;
    this.beside.own.cancelScheduledValues(now);
    this.beside.own.setValueAtTime(value, now);
  }
}
