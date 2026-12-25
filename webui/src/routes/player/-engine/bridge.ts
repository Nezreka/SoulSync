/**
 * gapless: the next song starts on the audio clock, at the very sample this
 * one ends, from its decoded opening. its element is only up a moment later,
 * so it catches up without a sound and takes over at the same spot.
 *
 * it used to start over at 0:00 while the bridge still played: the first
 * third of a second was heard twice, and the music jumped back.
 */
import type { ScheduledHandoff } from './automix';

import { whereIs } from './endless';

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
const TRIES = 5;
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

  constructor(
    readonly id: string,
    private readonly ctx: AudioContext,
    private readonly sound: ScheduledHandoff,
    private readonly song: AudioBuffer,
    private readonly beside: Beside,
    /** the level the song plays at (linear); the listener's volume comes on top */
    private readonly level: number,
  ) {}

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
    // how long a jump takes: guessed first, then known
    let lead = 0.05;
    for (let n = 0; n < TRIES; n++) {
      const there = landed(el);
      el.currentTime = this.sound.at() + lead;
      await there;
      // what it's heard by has to be from after the jump
      await wait(70);
      if (this.over) return false;
      const off = this.ahead(el);
      if (Math.abs(off) <= CLOSE) break;
      lead -= off;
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

  /** how far ahead of the bridge the element is (s). its clock is up to a
   *  tenth of a second off what comes out of it, so it's listened to; a quiet
   *  opening says nothing, and the clock has to do */
  private ahead(el: HTMLMediaElement): number {
    const at = this.sound.at();
    return (whereIs(this.beside.hear(), this.song, at, 0.3) ?? el.currentTime) - at;
  }

  private own(value: number) {
    const now = this.ctx.currentTime;
    this.beside.own.cancelScheduledValues(now);
    this.beside.own.setValueAtTime(value, now);
  }
}
