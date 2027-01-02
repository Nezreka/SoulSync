/**
 * the DJ: picks what plays next from your library. dj-book.ts says what goes
 * where, the server picks the songs (/api/player/music/dj), and this puts them
 * into the engine's queue. it belongs to the queue it was switched on for:
 * playing something else is the end of it, as it is for a radio.
 */

import type { PlayerEngine } from './engine';
import type { Queue } from './queue';
import type { PlayItem } from './types';

import { DjBook, type DjAnswer, type DjAsk, type DjMode, type DjPut, type DjRow } from './dj-book';
import { upcoming } from './queue';

/** what the menu shows */
export interface DjState {
  /** null: nothing is on */
  mode: DjMode | null;
  /** what there is to pick from. null: the server hasn't said yet */
  modes: DjMode[] | null;
  /** it's looking for songs */
  busy: boolean;
  /** how many of its songs are still to come */
  ahead: number;
  /** why there's nothing from it just now */
  line: string | null;
}

export const DJ_OFF: DjState = { mode: null, modes: null, busy: false, ahead: 0, line: null };

/** the server's answer: songs as the player plays them, and its words when there are none */
export interface DjGot extends DjAnswer<PlayItem> {
  message?: string | null;
}

export interface DjServer {
  modes: () => Promise<DjMode[]>;
  songs: (ask: DjAsk) => Promise<DjGot>;
}

export const NEEDS_A_SONG = 'The DJ needs a song from your library.';
export const AWAY = "Your server didn't answer. It tries again with the next song.";
export const NO_OTHERS = 'There are no others that fit, so the same ones stay.';
export const NO_MORE = 'The DJ has nothing more to play here.';
const WORDS: Record<number, string> = {
  403: "This profile can't use the DJ.",
  404: "Your server doesn't know the DJ yet. Update it to use this.",
};
const statusOf = (e: unknown) => (e as { response?: { status?: number } })?.response?.status;

/** the queue as the DJ looks at it. a row has a name for as long as it's in
 *  there; a song queued twice can be one object in two places */
class Names {
  private of = new WeakMap<PlayItem, string>();
  private n = 0;
  next = () => `r${++this.n}`;
  call(item: PlayItem, row: string) {
    this.of.set(item, row);
  }
  all(items: readonly PlayItem[]): string[] {
    const seen = new Map<string, number>();
    return items.map((item) => {
      let row = this.of.get(item);
      if (!row) this.of.set(item, (row = this.next()));
      const copy = seen.get(row) ?? 0;
      seen.set(row, copy + 1);
      return copy ? `${row}#${copy}` : row;
    });
  }
}

const songOf = (x: PlayItem): number | null =>
  x.type === 'track' && !x.missing && !x.barred && /^\d+$/.test(x.id) ? Number(x.id) : null;

export class MusicDj {
  private book = new DjBook();
  private names = new Names();
  private state = DJ_OFF;
  private listeners = new Set<() => void>();
  /** counts the questions: an old one doesn't say the new one is done */
  private turn = 0;
  private seen: Queue | null = null;
  private late = false;

  constructor(
    private engine: PlayerEngine,
    private server: DjServer,
  ) {}

  private follows = false;

  /** nobody who never turns it on has it beside their queue */
  private follow() {
    if (this.follows) return;
    this.follows = true;
    const { engine } = this;
    // once the others have heard of this change: what it does is another one
    engine.subscribe(() => {
      if (this.late || engine.getState().queue === this.seen) return;
      this.late = true;
      queueMicrotask(() => {
        this.late = false;
        this.see(engine.getState().queue);
      });
    });
    // another queue, a room, or what's next cleared: it would only fill up again
    engine.onQueue = () => this.end();
  }

  getState = () => this.state;
  subscribe = (fn: () => void) => {
    this.listeners.add(fn);
    return () => {
      this.listeners.delete(fn);
    };
  };

  private show(more: Partial<DjState>) {
    const keys = Object.keys(more) as (keyof DjState)[];
    if (keys.every((k) => this.state[k] === more[k])) return;
    this.state = { ...this.state, ...more };
    for (const fn of this.listeners) fn();
  }

  private rows(q: Queue): DjRow[] {
    const names = this.names.all(q.items);
    return q.items.map((x, i) => ({
      row: names[i],
      song: songOf(x),
      pick: !!x.dj,
      next: !!x.next,
    }));
  }

  private see(q: Queue) {
    this.seen = q;
    this.show({ ahead: upcoming(q).filter((x) => x.item.dj).length });
    this.look();
  }

  private end() {
    this.turn++;
    this.book.forget();
    this.show({ mode: null, busy: false, line: null });
  }

  private look() {
    if (!this.book.mode) return;
    const { queue } = this.engine.getState();
    const todo = this.book.look(this.rows(queue), queue.index, queue.shuffle);
    // the queue tells when they're out, and then it looks again
    if (todo.out) this.edit(todo.out, []);
    else if (todo.done) this.off(NO_MORE);
    else if (todo.ask) void this.ask(todo.ask, queue.items[queue.index]);
  }

  private async ask(ask: DjAsk, now: PlayItem) {
    const mine = ++this.turn;
    this.show({ busy: true, line: null });
    let got: DjGot;
    try {
      got = await this.server.songs(ask);
    } catch (e) {
      if (this.turn !== mine) return;
      this.show({ busy: false });
      const words = WORDS[statusOf(e) ?? 0];
      if (words) this.off(words);
      else this.show({ line: AWAY });
      return;
    }
    if (this.turn !== mine) return;
    const same = this.book.noOthers ? NO_OTHERS : null;
    this.show({ busy: false, line: got.picks.length ? same : (got.message ?? null) });
    const { queue } = this.engine.getState();
    const puts = this.book.take(ask, got, this.rows(queue), queue.index, this.names.next);
    // nothing to put in: on to the songs after these
    if (puts.length) this.edit(new Set(), puts, ask.mode, now);
    else this.look();
  }

  private edit(
    out: ReadonlySet<string>,
    puts: readonly DjPut<PlayItem>[],
    mode = '',
    now?: PlayItem,
  ) {
    const items = puts.map(({ after, row, pick }) => {
      const item: PlayItem = {
        ...pick.track,
        dj: pick.mode || mode,
        // from a playlist whose plays don't count, these don't either
        ...(now?.playlistId ? { playlistId: now.playlistId } : {}),
        ...(now?.mixKey ? { mixKey: now.mixKey } : {}),
      };
      this.names.call(item, row);
      return { after, row, item };
    });
    const put = (was: PlayItem[], keep: PlayItem | undefined) => {
      const names = this.names.all(was);
      const to = was
        .map((item, i) => ({ row: names[i], item }))
        .filter((x) => x.item === keep || !out.has(x.row));
      for (const x of items) {
        const at = to.findIndex((y) => y.row === x.after);
        if (at >= 0) to.splice(at + 1, 0, x);
      }
      return to.map((x) => x.item);
    };
    // its songs only ever go in or out behind the one playing
    this.engine.djSongs((q) => ({
      ...q,
      items: put(q.items, q.items[q.index]),
      unshuffled: q.unshuffled && put(q.unshuffled, q.items[q.index]),
    }));
  }

  /** what's picked in the menu. null: off. its songs that haven't played go out of the queue */
  choose(mode: DjMode | null) {
    this.change(mode, (rows, at) => this.book.choose(mode, rows, at));
  }

  /** the same, with other songs */
  others() {
    this.change(this.book.mode, (rows, at) => this.book.others(rows, at));
  }

  private change(mode: DjMode | null, how: (rows: DjRow[], at: number) => Set<string>) {
    const { queue, room } = this.engine.getState();
    this.follow();
    this.turn++;
    if (room || !queue.items.length) return this.end();
    const rows = this.rows(queue);
    const at = queue.index;
    const cant =
      !!mode && (mode.holds ? rows[at]?.song == null : rows.slice(at).every((r) => r.song == null));
    const out = cant ? this.book.choose(null, rows, at) : how(rows, at);
    this.show({ mode: this.book.mode, busy: false, line: cant ? NEEDS_A_SONG : null });
    if (out.size) this.edit(out, []);
    else this.look();
  }

  /** it's done here: the queue goes on as it is */
  private off(line: string) {
    const { queue } = this.engine.getState();
    const out = this.book.choose(null, this.rows(queue), queue.index);
    this.show({ mode: null, busy: false, line });
    if (out.size) this.edit(out, []);
  }

  private asking = false;

  /** the menu wants to show what there is */
  async offer() {
    if (this.state.modes || this.asking) return;
    this.asking = true;
    try {
      const modes = await this.server.modes();
      this.show({ modes });
    } catch (e) {
      this.show({ line: WORDS[statusOf(e) ?? 0] ?? "Your server didn't answer." });
    } finally {
      this.asking = false;
    }
  }
}
