/**
 * what the DJ does to a queue, as plain data and rules: which songs to ask
 * about, where its songs go, and which of them go again. the phone app has the
 * same book (Dj.kt).
 *
 * it only ever takes out songs it put in itself and that haven't played. the
 * queue is looked at after every change (``look``), so it doesn't matter who
 * made it: a song dragged somewhere else, a shuffle or a radio that goes on
 * all come down to the same few rules.
 */

/** one way the DJ picks songs. the names and what each does are the server's (core/player/dj.py) */
export interface DjMode {
  id: string;
  name: string;
  about: string;
  /** it stays with the song it was switched on with: its songs play first and
   *  the queue waits. the others go in between */
  holds: boolean;
}

/** a song of the queue as the DJ looks at it */
export interface DjRow {
  row: string;
  /** its number in this library. null: a podcast, one that isn't here */
  song: number | null;
  /** the DJ put it there */
  pick?: boolean;
  /** "Play next" put it there: it stays in front */
  next?: boolean;
}

/** a song of the DJ's, and which song of the question it goes after */
export interface DjPick<T> {
  at: number;
  mode: string;
  song: number;
  track: T;
}

export interface DjAnswer<T> {
  picks: DjPick<T>[];
  /** how many songs of the question had their turn, with or without one after them */
  planned: number;
}

/** what the server is asked. ``rows`` are the songs it plans for, ``nexts`` the one after each */
export interface DjAsk {
  mode: string;
  queue: number[];
  last: boolean;
  start: number | null;
  count: number;
  recent: number[];
  exclude: number[];
  rows: string[];
  nexts: (string | null)[];
}

export interface DjTodo {
  out?: Set<string>;
  ask?: DjAsk;
  /** the last of its songs is on or gone, and there are no more */
  done?: boolean;
}

/** a song on its way into the queue, as ``row``, right after the row ``after`` */
export interface DjPut<T> {
  after: string;
  row: string;
  pick: DjPick<T>;
}

/** songs it plans for at a time: what comes later can still change */
export const AT_ONCE = 4;
/** it asks again once one this near has nothing planned */
export const NEAR = 2;
/** songs of a mode that holds on, and how many are left when it's time for more */
export const HELD = 5;
export const HELD_AHEAD = 2;
/** the most a question says (core/player/dj.py) */
const MOST_RECENT = 20;
const MOST_EXCLUDED = 250;

const BRIDGE = 'bridge';
/** picked for the song after it too */
const PAIRS = new Set([BRIDGE, 'double']);

const songsOf = (rows: readonly DjRow[]) => rows.flatMap((r) => (r.song == null ? [] : [r.song]));
const lastOf = <T>(xs: readonly T[], fits: (x: T) => boolean): T | undefined => {
  for (let i = xs.length - 1; i >= 0; i--) if (fits(xs[i])) return xs[i];
  return undefined;
};
/** from the front, as long as they fit */
const firsts = <T>(xs: readonly T[], fits: (x: T) => boolean): T[] => {
  const end = xs.findIndex((x) => !fits(x));
  return end < 0 ? xs.slice() : xs.slice(0, end);
};

export class DjBook {
  mode: DjMode | null = null;
  /** the song a mode that holds on goes by */
  private start: number | null = null;
  /** the server has nothing more for it. what it put in still plays */
  private over = false;
  /** by the queue's own songs: what was picked to go after each, and the song
   *  it was picked for besides. one without a song had its turn too */
  private gaps = new Map<string, { next: string | null; picks: string[] }>();
  /** the DJ's songs that are the person's now: playing when something else was picked */
  private kept = new Set<string>();
  /** taken out by hand: they don't come again */
  private refused = new Set<number>();
  /** sent away for others. there are none: they come back */
  private swapped: number[] = [];
  /** ...and that's what just happened */
  noOthers = false;
  /** ...and where they stood in the queue: one that's back was brought back */
  private gone = new Set<string>();
  /** the picks that were still to come when it last looked */
  private coming = new Map<string, number>();
  private asked = '';
  private shuffled: boolean | null = null;

  private mine = (r: DjRow) => !!r.pick && !this.kept.has(r.row);

  private clean() {
    this.over = false;
    this.asked = '';
    this.gaps.clear();
    this.coming.clear();
  }

  /** something else, or nothing at all: gives the rows that go */
  choose(mode: DjMode | null, rows: readonly DjRow[], at: number): Set<string> {
    const out = new Set(
      rows
        .slice(at + 1)
        .filter(this.mine)
        .map((r) => r.row),
    );
    const now = rows[at];
    if (now?.pick) this.kept.add(now.row);
    this.mode = mode;
    this.start = mode?.holds ? (now?.song ?? null) : null;
    this.shuffled = null;
    this.swapped = [];
    this.noOthers = false;
    this.clean();
    return out;
  }

  /** the same again with other songs: the ones waiting go and don't come back. gives their rows */
  others(rows: readonly DjRow[], at: number): Set<string> {
    const out = rows.slice(at + 1).filter(this.mine);
    this.swapped = songsOf(out);
    this.noOthers = false;
    for (const song of this.swapped) this.refused.add(song);
    this.clean();
    return new Set(out.map((r) => r.row));
  }

  /** another queue: nothing of the one before counts */
  forget() {
    this.choose(null, [], 0);
    this.kept.clear();
    this.refused.clear();
    this.gone.clear();
  }

  /** the queue as it is now, ``at`` the song playing: what to take out first, or else what to ask */
  look(rows: readonly DjRow[], at: number, mixed: boolean): DjTodo {
    const m = this.mode;
    const now = rows[at];
    if (!m || !now) return {};
    const there = new Set(rows.map((r) => r.row));
    for (const [row, song] of this.coming)
      if (!there.has(row)) {
        this.refused.add(song);
        this.gone.add(row);
      }
    const turned = this.shuffled !== null && this.shuffled !== mixed;
    this.shuffled = mixed;
    const ahead = rows.slice(at + 1);
    const mine = ahead.filter(this.mine);
    const out = !m.holds
      ? this.astray(rows, at, m)
      : // shuffled, they'd be anywhere in the queue
        new Set(turned ? mine.map((r) => r.row) : []);
    this.coming = new Map(
      mine.flatMap((r) => (r.song == null || out.has(r.row) ? [] : [[r.row, r.song] as const])),
    );
    if (out.size) {
      this.asked = '';
      return { out };
    }
    if (this.over && !mine.length) return { done: true };
    const ask = m.holds ? this.more(rows, at, m) : this.between(rows, at, m);
    if (!ask) return {};
    // once for each song that plays, or it would ask a server that has nothing over and over
    const asking = JSON.stringify([
      now.row,
      ask.mode,
      ask.rows,
      ask.nexts,
      ask.last,
      this.refused.size,
    ]);
    if (asking === this.asked) return {};
    this.asked = asking;
    return { ask };
  }

  /** picks that don't stand where they were put: the song before them is another
   *  one, or the one they lead to is */
  private astray(rows: readonly DjRow[], at: number, m: DjMode): Set<string> {
    const ahead = rows.slice(at + 1);
    const own = lastOf(rows.slice(0, at + 1), (r) => !this.mine(r));
    const line = [...(own ? [own] : []), ...ahead.filter((r) => !this.mine(r))];
    if (PAIRS.has(m.id))
      line.forEach((r, i) => {
        const next = this.gaps.get(r.row)?.next;
        if (next && next !== line[i + 1]?.row) this.gaps.delete(r.row);
      });
    const out = new Set<string>();
    let before = own?.row;
    for (const r of ahead) {
      if (!this.mine(r)) before = r.row;
      else if (before && this.gaps.get(before)?.picks.includes(r.row)) continue;
      // an undo put it somewhere else, as the queue had moved on: it's theirs now
      else if (this.gone.has(r.row)) this.kept.add((before = r.row));
      else out.add(r.row);
    }
    // the songs they were for get another
    for (const [row, gap] of this.gaps)
      if (gap.picks.some((x) => out.has(x))) this.gaps.delete(row);
    return out;
  }

  /** the queue's own songs from the one playing on */
  private own = (rows: readonly DjRow[], at: number) => rows.slice(at).filter((r) => !this.mine(r));

  private between(rows: readonly DjRow[], at: number, m: DjMode): DjAsk | null {
    const own = this.own(rows, at);
    const open = (r: DjRow) => r.song != null && !this.gaps.has(r.row);
    const first = own.findIndex(open);
    if (first < 0 || first > NEAR) return null;
    const run = firsts(own.slice(first), open).slice(0, AT_ONCE);
    // the one after them is only told, so that the last of them knows where it leads
    const after = own[first + run.length];
    const queue = songsOf(after ? [...run, after] : run);
    if (m.id === BRIDGE && queue.length < 2) return null;
    const before = rows.slice(
      0,
      rows.findIndex((r) => r.row === run[0].row),
    );
    return {
      mode: m.id,
      queue,
      last: after?.song == null,
      start: null,
      count: 0,
      recent: [...new Set(songsOf(before).reverse())].slice(0, MOST_RECENT),
      exclude: this.out(rows, at, queue),
      rows: run.map((r) => r.row),
      nexts: run.map((_, i) => own[first + i + 1]?.row ?? null),
    };
  }

  private more(rows: readonly DjRow[], at: number, m: DjMode): DjAsk | null {
    if (this.over || this.start == null) return null;
    if (rows.slice(at + 1).filter(this.mine).length >= HELD_AHEAD) return null;
    const queue = songsOf([rows[at]]);
    return {
      mode: m.id,
      queue,
      last: false,
      start: this.start,
      count: HELD,
      recent: [...new Set(songsOf(rows.slice(0, at)).reverse())].slice(0, MOST_RECENT),
      exclude: this.out(rows, at, queue),
      rows: [rows[at].row],
      nexts: [],
    };
  }

  /** what it isn't to pick: what was taken out, and what's in the queue, the nearest first */
  private out(rows: readonly DjRow[], at: number, queue: readonly number[]): number[] {
    const near = rows
      .map((r, i) => ({ r, far: Math.abs(i - at) }))
      .sort((a, b) => a.far - b.far)
      .map((x) => x.r);
    const gone = [...this.refused].reverse().slice(0, MOST_EXCLUDED / 2);
    return [...new Set([...gone, ...songsOf(near)])]
      .filter((x) => !queue.includes(x))
      .slice(0, MOST_EXCLUDED);
  }

  /**
   * the answer to ``ask``, put into the queue as it is by now: a song that
   * played or went meanwhile gets nothing, nor one that leads somewhere else
   */
  take<T>(
    ask: DjAsk,
    got: DjAnswer<T>,
    rows: readonly DjRow[],
    at: number,
    name: () => string,
  ): DjPut<T>[] {
    const m = this.mode;
    // another queue by now
    if (m?.id !== ask.mode || !rows[at] || !rows.some((r) => ask.rows.includes(r.row))) return [];
    const back = got.picks.length ? [] : this.swapped;
    this.swapped = [];
    this.noOthers = back.length > 0;
    if (back.length) {
      for (const song of back) this.refused.delete(song);
      return [];
    }
    const there = new Set(songsOf(rows));
    const fresh = got.picks.filter((p) => !there.has(p.song) && there.add(p.song));
    const line = (after: string, picks: DjPick<T>[]): DjPut<T>[] =>
      picks.map((pick) => {
        const put = { after, row: name(), pick };
        after = put.row;
        return put;
      });
    if (m.holds) {
      this.over = !got.picks.length;
      const ahead = rows.slice(at + 1);
      const last = lastOf(ahead, this.mine) ?? firsts(ahead, (r) => !!r.next).at(-1) ?? rows[at];
      return line(last.row, fresh);
    }
    const own = this.own(rows, at);
    const put: DjPut<T>[] = [];
    for (let n = 0; n < Math.min(got.planned, ask.rows.length); n++) {
      const row = ask.rows[n];
      const i = own.findIndex((r) => r.row === row);
      if (i < 0 || this.gaps.has(row) || (own[i + 1]?.row ?? null) !== ask.nexts[n]) continue;
      const here = line(
        row,
        fresh.filter((p) => p.at === n),
      );
      this.gaps.set(row, { next: ask.nexts[n], picks: here.map((p) => p.row) });
      put.push(...here);
    }
    return put;
  }
}
