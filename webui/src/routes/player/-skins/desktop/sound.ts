/** the sound of this moment, the way the old screens want it */
export class OldSound {
  /** bass first, 0 to 1 */
  readonly bands: Float32Array;
  /** -1 to 1 */
  readonly wave: Float32Array;
  bass = 0;
  loud = 0;
  /** true for the one picture a beat lands in */
  beat = false;
  private usual = 0;
  private since = 1;

  constructor(bands: number, wave: number) {
    this.bands = new Float32Array(bands);
    this.wave = new Float32Array(wave);
  }

  /** after ``bands`` and ``wave`` were filled. not ``live``: silence, and the screens come to rest */
  step(live: boolean, dt: number) {
    if (!live) {
      this.bands.fill(0);
      this.wave.fill(0);
    }
    const low = Math.max(1, this.bands.length >> 3);
    let b = 0;
    for (let i = 0; i < low; i++) b += this.bands[i] ?? 0;
    this.bass = b / low;
    let all = 0;
    for (const v of this.wave) all += v * v;
    this.loud = this.wave.length ? Math.min(1, Math.sqrt(all / this.wave.length)) : 0;
    this.since += dt;
    // well over what the bass has been lately, and not twice for one drum
    this.beat = live && this.bass > 0.18 && this.bass > this.usual * 1.28 && this.since > 0.22;
    if (this.beat) this.since = 0;
    this.usual += (this.bass - this.usual) * Math.min(1, Math.max(0, dt * 2.4));
  }
}

/** bars that jump up, fall back slowly, and each leaves its peak a while */
export class Bars {
  readonly at: Float32Array;
  readonly peak: Float32Array;
  private readonly fall: Float32Array;

  constructor(readonly count: number) {
    this.at = new Float32Array(count);
    this.peak = new Float32Array(count);
    this.fall = new Float32Array(count);
  }

  /** ``levels`` is any number of bands from low to high, 0 to 1 */
  step(levels: ArrayLike<number>, dt: number) {
    for (let i = 0; i < this.count; i++) {
      const from = Math.floor((i * levels.length) / this.count);
      const to = Math.max(from + 1, Math.floor(((i + 1) * levels.length) / this.count));
      let v = 0;
      for (let k = from; k < Math.min(to, levels.length); k++) v = Math.max(v, levels[k]);
      v = Math.min(1, v);
      this.at[i] = v >= this.at[i] ? v : Math.max(v, this.at[i] - dt * 1.9);
      if (this.at[i] >= this.peak[i]) {
        this.peak[i] = this.at[i];
        this.fall[i] = 0;
      } else {
        this.fall[i] += dt * 1.1;
        this.peak[i] = Math.max(this.at[i], this.peak[i] - this.fall[i] * dt);
      }
    }
  }
}
