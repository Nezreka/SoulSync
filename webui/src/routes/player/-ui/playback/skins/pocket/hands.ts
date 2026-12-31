/** what the wheel and the keys do on every page of the pocket player */

import type { PlayerState } from '../../../../-engine/engine';
import type { Bricks } from '../../../../-skins/pocket/bricks';
import type { WheelKey } from '../../../../-skins/pocket/wheel';
import type { Choice } from '../choices';

import { upcoming } from '../../../../-engine/queue';
import { SHOWS } from '../../../../-skins/desktop/shows';
import { click, keep, readKept } from '../../../../-skins/pocket/keep';
import { does, type Place } from '../../../../-skins/pocket/remote';
import {
  opened,
  type PocketPage,
  type PocketRow,
  pageOf,
  settled,
  slid,
  turned,
} from '../../../../-skins/pocket/way';
import { gearOf } from '../../../../-skins/pocket/wheel';
import { DEFAULT_SKIN } from '../../../../-skins/shelf';
import { skins } from '../../../../-skins/store';
import { notify } from '../../../notice';
import { getEngine } from '../../use-player';

export const ROOT = 'root';
export const PLAYING = 'playing';
export const BRICKS = 'bricks';
export const SHOW = 'show:';
const QUEUE = 'queue';
const EXTRAS = 'extras';
const SETTINGS = 'settings';
const SONG = 'song';
const CHOICE = 'choice:';

/** what the song page shows. the key in the middle goes to the next */
export type Face = 'song' | 'seek' | 'cover' | 'words';
const FACES: readonly Face[] = ['song', 'seek', 'cover', 'words'];

/** a step of the wheel is this much of the volume */
const LOUDER = 0.034;
/** so far a mouse's wheel turns for one step of ours, in css pixels */
const NOTCH = 50;
/** a page is gone after this (pocket.module.css) */
const SLIDE_MS = 210;

/** how things stand, new with every picture of the page */
export interface Now {
  state: PlayerState;
  /** the library's own lines of the first list */
  shelves: PocketRow[];
  /** the album of what plays */
  album: PocketRow | null;
  /** there are words to show */
  sung: boolean;
  song: Choice[];
  sound: Choice[];
  onMark: (() => void) | null;
  onClose: () => void;
  onSkins: () => void;
}

const one = () => 1;
const onOff = (on: boolean) => (on ? 'On' : 'Off');

export class PocketHands {
  now!: Now;
  /** the song page is open: that's what you came for */
  way: readonly PocketPage[] = [pageOf(ROOT, 'SoulSync'), pageOf(PLAYING, 'Now Playing')];
  /** the last page change went further in, or back out */
  inward = true;
  /** the page that slides out, while the next one comes in */
  leaving: PocketPage | null = null;
  /** pages slide. not with less motion, and the old glass couldn't */
  slides = true;
  /** lines there's room for */
  fits = 6;
  face: Face = 'song';
  /** the second the wheel has the song at, until it goes there */
  seekAt: number | null = null;
  /** the volume shows, and how high it is */
  loud: number | null = null;
  /** going fast through a long list: the letter you're at shows */
  spells = false;
  /** the switch at the top: nothing turns or presses */
  hold = false;
  game: Bricks | null = null;
  clicks: boolean;
  best: number;

  private version = 0;
  private readonly ears = new Set<() => void>();
  private readonly timers = new Map<string, number>();
  private asking = false;
  private scrolls = 0;
  private repeats = 0;

  constructor() {
    const kept = readKept();
    this.clicks = kept.clicks;
    this.best = kept.best;
  }

  readonly subscribe = (ear: () => void) => {
    this.ears.add(ear);
    return () => {
      this.ears.delete(ear);
    };
  };
  readonly read = () => this.version;

  changed() {
    this.version++;
    for (const ear of this.ears) ear();
  }

  private after(name: string, ms: number, run: () => void) {
    this.not(name);
    this.timers.set(
      name,
      window.setTimeout(() => {
        this.timers.delete(name);
        run();
        this.changed();
      }, ms),
    );
  }

  private not(name: string) {
    window.clearTimeout(this.timers.get(name));
    this.timers.delete(name);
  }

  dispose() {
    for (const name of this.timers.keys()) this.not(name);
    this.endGame();
  }

  // ── the pages ──

  get here(): PocketPage {
    return this.way[this.way.length - 1];
  }

  /** a page that's made here is always right, the library's lists are fetched once */
  rowsOf(page: PocketPage): readonly PocketRow[] | null {
    return this.own(page.id) ?? page.rows;
  }

  /** where you are in the list, on a line that's there */
  get page(): PocketPage {
    return settled(this.here, this.fits, this.rowsOf(this.here)?.length ?? 0);
  }

  get deep(): boolean {
    const { way, here } = this;
    return way.length > 2 || (way.length === 2 && (here.id !== PLAYING || this.face !== 'song'));
  }

  private own(id: string): PocketRow[] | null {
    const { state, shelves, album, song, sound } = this.now;
    if (id === ROOT)
      return [
        ...shelves,
        { id: QUEUE, title: 'Up Next', open: true },
        { id: EXTRAS, title: 'Extras', open: true },
        { id: SETTINGS, title: 'Settings', open: true },
        { id: PLAYING, title: 'Now Playing', open: true },
      ];
    if (id === QUEUE) {
      const next = upcoming(state.queue).slice(0, 200);
      if (!next.length) return [{ id: 'none', title: 'Nothing comes after this one', note: true }];
      return next.map(({ item, index }) => ({
        id: `queued:${index}`,
        title: item.title,
        about: item.subtitle,
        song: true,
        play: () => getEngine().jump(index),
      }));
    }
    if (id === EXTRAS)
      return [
        ...SHOWS.map((x) => ({ id: `${SHOW}${x.key}`, title: x.label, open: true as const })),
        { id: BRICKS, title: 'Bricks', open: true, value: this.best ? `${this.best}` : null },
      ];
    if (id === SONG)
      return [
        ...(album
          ? [{ ...album, title: 'Go to album', about: album.title, page: album.title }]
          : []),
        ...song.map(this.line),
      ];
    if (id === SETTINGS)
      return [
        ...sound.map(this.line),
        {
          id: 'clicks',
          title: 'Clicker',
          value: onOff(this.clicks),
          act: () => {
            this.clicks = !this.clicks;
            if (this.clicks) click();
            keep({ clicks: this.clicks, best: this.best });
          },
        },
        { id: 'skins', title: 'Skins', act: () => this.now.onSkins() },
        { id: 'leave', title: 'Usual player', act: () => skins.set(DEFAULT_SKIN) },
      ];
    if (!id.startsWith(CHOICE)) return null;
    const from = [...song, ...sound].find((c) => `${CHOICE}${c.key}` === id);
    return (from?.more ?? []).map((c) => ({
      id: `${id}/${c.key}`,
      title: c.label,
      about: c.title,
      value: c.detail,
      tick: c.on,
      note: c.disabled,
      act: c.disabled
        ? undefined
        : () => {
            c.onPick?.();
            if (!c.keepOpen) this.back();
          },
    }));
  }

  private readonly line = (c: Choice): PocketRow => ({
    id: `${CHOICE}${c.key}`,
    // the dots of a menu say "a window comes". a list has none
    title: c.label.replace(/\.\.\.$/, ''),
    about: c.title,
    value: c.detail ?? (c.on === undefined ? null : onOff(c.on)),
    note: c.disabled,
    ...(c.more ? { open: true as const } : { act: c.disabled ? undefined : c.onPick }),
  });

  private change(page: PocketPage) {
    this.way = this.way.map((p) => (p.id === page.id ? page : p));
  }

  /** every change of the page starts here */
  private leave(inward: boolean) {
    this.endGame();
    this.inward = inward;
    if (!this.slides) return;
    this.leaving = this.here;
    this.after('slide', SLIDE_MS, () => (this.leaving = null));
  }

  open(page: PocketPage) {
    this.leave(true);
    this.way = opened(this.way, page);
    this.changed();
  }

  /** the song page on top of the list it came from: menu goes back into that */
  playing() {
    this.leave(true);
    this.toSong();
    this.way = [...this.way.filter((p) => p.id !== PLAYING), pageOf(PLAYING, 'Now Playing')];
    this.changed();
  }

  private toSong() {
    this.face = 'song';
    this.seekAt = null;
    this.not('seek');
    this.not('idle');
  }

  fill(id: string) {
    const load = this.way.find((p) => p.id === id)?.load;
    if (!load) return;
    const done = (rows: PocketRow[]) => {
      const page = this.way.find((p) => p.id === id);
      if (page) this.change({ ...page, rows });
      this.changed();
    };
    const none: PocketRow = { id: 'none', title: 'Nothing here yet', note: true };
    load().then(
      (rows) => done(rows.length ? rows : [none]),
      () =>
        done([
          {
            id: 'again',
            title: 'No answer. Try again?',
            note: true,
            act: () => {
              this.change({ ...this.here, rows: null });
              this.fill(id);
            },
          },
        ]),
    );
  }

  back() {
    const { way } = this;
    if (this.here.id === PLAYING && this.face !== 'song') this.toSong();
    else if (way.length < 2) return this.now.onClose();
    else {
      this.leave(false);
      this.way = way.slice(0, -1);
    }
    this.changed();
  }

  home() {
    this.leave(false);
    this.toSong();
    this.way = this.way.slice(0, 1);
    this.changed();
  }

  private endGame() {
    const { game } = this;
    this.game = null;
    if (!game || game.score <= this.best) return;
    this.best = game.score;
    keep({ clicks: this.clicks, best: this.best });
  }

  // ── the wheel ──

  tick() {
    if (this.clicks) click();
  }

  /** ``steps`` on, clockwise is more. ``gear``: lines a step is worth in a list that long */
  turned(steps: number, gear: (rows: number) => number = one) {
    if (this.hold || !steps) return;
    this.tick();
    const { here } = this;
    const { state } = this.now;
    if (here.id === BRICKS) return this.game?.turn(steps);
    if (here.id === PLAYING && this.face === 'seek') {
      const { duration, position } = state;
      if (!(duration > 0)) return;
      const by = Math.max(2, duration / 150) * steps * gear(100);
      this.seekTo(Math.min(duration, Math.max(0, (this.seekAt ?? position) + by)));
      this.after('seek', 600, () => this.go());
    } else if (here.id === PLAYING || here.id.startsWith(SHOW)) {
      const from = this.loud ?? (state.muted ? 0 : state.volume);
      // past its own loudness is the usual volume's to say, not a thumb's
      this.loud = Math.min(Math.max(1, from), Math.max(0, from + steps * LOUDER));
      getEngine().setVolume(this.loud);
      this.after('loud', 1600, () => (this.loud = null));
    } else {
      const count = this.rowsOf(here)?.length ?? 0;
      const by = gear(count);
      this.change(turned(this.page, steps * by, this.fits, count));
      if (by > 1) {
        this.spells = true;
        this.after('spells', 650, () => (this.spells = false));
      }
    }
    this.changed();
  }

  /** a mouse's wheel. down is on in a list, and up is louder */
  scrolled(e: Pick<WheelEvent, 'deltaY' | 'deltaMode'>) {
    this.scrolls += e.deltaY * (e.deltaMode === 1 ? 25 : e.deltaMode === 2 ? 300 : 1);
    const n = Math.trunc(this.scrolls / NOTCH);
    if (!n) return;
    this.scrolls -= n * NOTCH;
    const list = this.place === 'list' || this.place === 'game';
    this.turned(list ? n : -n);
  }

  /** a finger pushes the list */
  slide(by: number) {
    const count = this.rowsOf(this.here)?.length ?? 0;
    this.change(slid(this.page, by, this.fits, count));
    this.changed();
  }

  /** it's off in a pocket. a finger on it hears why nothing happens */
  locked(): boolean {
    if (this.hold) notify('Hold is on. Slide it back at the top.');
    return this.hold;
  }

  setHold(on: boolean) {
    this.hold = on;
    this.tick();
    this.changed();
  }

  pressed(key: WheelKey) {
    if (this.locked()) return;
    this.tick();
    const engine = getEngine();
    if (key === 'menu') this.back();
    else if (key === 'next') engine.next();
    else if (key === 'previous') engine.previous();
    else if (key === 'play') engine.toggle();
    else this.pick();
  }

  /** half a second and still down. true: that was it, letting go does no more */
  held(key: WheelKey): boolean {
    if (key === 'menu') this.home();
    else if (key === 'pick' && this.here.id === PLAYING) this.more();
    else if (key === 'next' || key === 'previous') this.heldOn(key);
    else return false;
    this.tick();
    return true;
  }

  /** still down after that, four times a second */
  heldOn(key: WheelKey) {
    if (key === 'next' || key === 'previous') getEngine().skip(key === 'next' ? 4 : -4);
  }

  /** what this song can do */
  more() {
    this.open(pageOf(SONG, this.now.state.item?.type === 'track' ? 'This Song' : 'This One'));
  }

  /** a line under a finger or a pointer */
  touch(at: number) {
    this.change({ ...this.page, at });
    this.pick();
  }

  private pick() {
    const { here, page } = this;
    if (here.id === BRICKS) this.game?.press();
    else if (here.id === PLAYING) this.turnFace();
    else if (!here.id.startsWith(SHOW)) this.row(this.rowsOf(here)?.[page.at]);
    this.changed();
  }

  turnFace() {
    if (this.seekAt !== null) this.go();
    const { state, sung } = this.now;
    const may = FACES.filter(
      (f) => (f !== 'seek' || state.duration > 0) && (f !== 'words' || sung),
    );
    this.face = may[(may.indexOf(this.face) + 1) % may.length];
    this.not('idle');
    // left alone, the seek bar is the usual one again
    if (this.face === 'seek') this.rest();
    this.changed();
  }

  private rest() {
    this.after('idle', 6000, () => {
      if (this.face === 'seek') this.toSong();
    });
  }

  /** the song is held at this second. null: let go of it, and stay where it plays */
  seekTo(at: number | null) {
    this.seekAt = at;
    this.not('idle');
    this.changed();
  }

  /** and there it goes */
  go() {
    if (this.seekAt !== null) getEngine().seek(this.seekAt);
    this.seekAt = null;
    this.not('seek');
    if (this.face === 'seek') this.rest();
    this.changed();
  }

  private row(row: PocketRow | undefined) {
    if (!row || (row.note && !row.act)) return;
    if (row.open) {
      if (row.id === PLAYING) this.toSong();
      const load = row.open === true ? undefined : row.open;
      this.open(pageOf(row.id, row.page ?? row.title, load));
      this.fill(row.id);
    } else if (row.play) void this.play(row.play);
    else row.act?.();
  }

  private async play(run: () => unknown) {
    if (this.asking) return;
    this.asking = true;
    try {
      if ((await run()) === false) notify('Nothing to play there');
      else this.playing();
    } catch {
      notify("Your server doesn't answer. Try again.", 'error');
    } finally {
      this.asking = false;
    }
  }

  // ── from a keyboard ──

  get place(): Place {
    const { id } = this.here;
    if (id === BRICKS) return 'game';
    if (id === PLAYING) return this.face === 'seek' ? 'seek' : 'song';
    return id.startsWith(SHOW) ? 'song' : 'list';
  }

  /** true: it was one of ours */
  key(e: KeyboardEvent): boolean {
    const on = (e.target as HTMLElement | null)?.closest?.('button, [role="slider"]');
    // backspace is the menu key. escape too, but on the song it puts the player away
    if (e.key === 'Escape' || e.key === 'Backspace') {
      if (e.key === 'Escape' ? !this.deep : this.way.length < 2) return false;
      this.back();
      return true;
    }
    // a button that has the focus is pressed, and a slider moves
    if (e.shiftKey || (on && (e.key === 'Enter' || on.getAttribute('role') === 'slider')))
      return false;
    if (e.key === 'q') this.open(pageOf(QUEUE, 'Up Next'));
    else if (e.key === 'l' && this.now.sung) {
      const shown = this.here.id === PLAYING && this.face === 'words';
      if (this.here.id !== PLAYING) this.playing();
      else this.toSong();
      this.face = shown ? 'song' : 'words';
      this.changed();
    } else if (e.key === 'b' && this.now.onMark) this.now.onMark();
    else return this.arrow(e);
    return true;
  }

  private arrow(e: KeyboardEvent): boolean {
    const what = does(e.key, this.place);
    if (!what || (!e.repeat && this.locked()) || this.hold) return !!what;
    this.repeats = e.repeat ? this.repeats + 1 : 0;
    const count = this.rowsOf(this.here)?.length ?? 0;
    if (what.steps) this.turned(what.steps, (rows) => gearOf(this.repeats, rows));
    else if (what.glass) this.turned(what.glass * this.fits);
    else if (what.end) this.turned(what.end === 'last' ? count : -count);
    else if (what.key && !e.repeat) this.pressed(what.key);
    return true;
  }
}
