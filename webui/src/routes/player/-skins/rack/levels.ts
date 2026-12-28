/** the lamps beside the ten sliders: up at once with the sound, down slowly */
export class TenLevels {
  readonly at = new Float32Array(10);

  /** ``bands`` is any number of them, bass first, 0 to 1 */
  step(bands: ArrayLike<number>, live: boolean, dt: number) {
    for (let i = 0; i < 10; i++) {
      const from = Math.floor((i * bands.length) / 10);
      const to = Math.max(from + 1, Math.floor(((i + 1) * bands.length) / 10));
      let most = 0;
      for (let k = from; live && k < to; k++) most = Math.max(most, bands[k]);
      this.at[i] = Math.max(most, this.at[i] - dt * 1.3);
    }
  }
}
