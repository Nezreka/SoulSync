// which preset comes next. a random walk that doesn't repeat itself, with a
// way back, the way the winamp plugin did it. pure.

/** trap in their own equations (butterchurn 3): every preset was run once */
const BROKEN = [
  'Flexi + Martin - astral projection',
  'Rovastar & Loadus + Zylot - FractalDrop (Spark Machine v2.0)',
];
/** how many of the last ones a random pick stays away from */
const REMEMBER = 60;

export class Program {
  private names: string[] = [];
  private readonly bad = new Set<string>(BROKEN);
  private history: string[] = [];
  private at = -1;

  constructor(private readonly random: () => number = Math.random) {}

  get current(): string {
    return this.history[this.at] ?? '';
  }

  get count(): number {
    return this.names.length;
  }

  /** a pack arrived: its presets join the others */
  add(names: string[]): void {
    this.names = [...new Set([...this.names, ...names])].filter((n) => !this.bad.has(n));
  }

  has(name: string): boolean {
    return this.names.includes(name);
  }

  /** this one, from here on */
  go(name: string): string {
    this.history = [...this.history.slice(0, this.at + 1), name].slice(-200);
    this.at = this.history.length - 1;
    return name;
  }

  /** the next one: forward again after a step back, else a random one out of
   * ``only`` (when it names any we have) or everything */
  next(only?: readonly string[]): string {
    while (this.at < this.history.length - 1) {
      this.at += 1;
      if (!this.bad.has(this.current)) return this.current;
    }
    const wanted = only?.filter((n) => this.has(n)) ?? [];
    const pool = wanted.length ? wanted : this.names;
    if (!pool.length) return '';
    const recent = new Set(this.history.slice(-Math.min(REMEMBER, Math.floor(pool.length / 2))));
    const fresh = pool.filter((n) => !recent.has(n));
    const from = fresh.length ? fresh : pool;
    return this.go(from[Math.min(from.length - 1, Math.floor(this.random() * from.length))]);
  }

  /** the one before, or '' at the start */
  previous(): string {
    for (let i = this.at - 1; i >= 0; i--) {
      if (this.bad.has(this.history[i])) continue;
      this.at = i;
      return this.current;
    }
    return '';
  }

  /** it doesn't run here: never pick it again this visit */
  drop(name: string): void {
    this.bad.add(name);
    this.names = this.names.filter((n) => n !== name);
  }
}
