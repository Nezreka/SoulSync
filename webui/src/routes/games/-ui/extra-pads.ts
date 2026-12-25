/**
 * More controllers on one screen, each its own player. The first one to press
 * something is player 1; the next asks for a seat. With no seat to give (a
 * one-player game, a guest's screen) it plays along as this screen's player.
 */

import { rightStick } from './right-stick';

export interface PadState {
  mask: number;
  axes: [number, number, number, number];
  l2: number;
  r2: number;
}

export const NOTHING_PRESSED: PadState = { mask: 0, axes: [0, 0, 0, 0], l2: 0, r2: 0 };

export function quantizeAxis(v: number | undefined, deadzone = 0.08): number {
  const clamped = Math.max(-1, Math.min(1, v ?? 0));
  if (Math.abs(clamped) < deadzone) return 0; // deadzone
  return Math.round(clamped * 32767);
}

function pull(button: GamepadButton | undefined): number {
  if (!button) return 0;
  const v = Number.isFinite(button.value) ? Math.max(0, Math.min(1, button.value)) : 0;
  return v > 0 ? Math.round(v * 255) : button.pressed ? 255 : 0;
}

/** a controller as the game reads it */
export function readPad(
  pad: Gamepad,
  map: ReadonlyArray<readonly [number, number]>,
  deadzone: number,
): PadState {
  let mask = 0;
  for (const [index, bit] of map) if (pad.buttons[index]?.pressed) mask |= 1 << bit;
  const [rx, ry] = rightStick(pad);
  return {
    mask,
    axes: [
      quantizeAxis(pad.axes[0], deadzone),
      quantizeAxis(pad.axes[1], deadzone),
      quantizeAxis(rx, deadzone),
      quantizeAxis(ry, deadzone),
    ],
    l2: pull(pad.buttons[6]),
    r2: pull(pad.buttons[7]),
  };
}

/** two controllers as one: everything held on either, and the stick pushed further */
export function together(a: PadState, b: PadState): PadState {
  const further = (i: number) =>
    Math.abs(b.axes[i]) > Math.abs(a.axes[i]) ? b.axes[i] : a.axes[i];
  return {
    mask: a.mask | b.mask,
    axes: [further(0), further(1), further(2), further(3)],
    l2: Math.max(a.l2, b.l2),
    r2: Math.max(a.r2, b.r2),
  };
}

// one controller can show up twice (its own, and the virtual one a mapping tool
// makes of it): the same button within this long is the same press, not a player
const SAME_PRESS_MS = 40;

type Pads = ReadonlyArray<Gamepad | null>;

export class ExtraPads {
  private firstIndex: number | null = null;
  /** player slot, or null: shares player 1 */
  private readonly seats = new Map<number, number | null>();
  private readonly was = new Map<number, number>();
  /** player 1's last press of each button, and the others' first ones waiting to be told apart */
  private readonly pressedAt = new Map<number, number>();
  private readonly waiting = new Map<number, { bits: number; at: number }>();
  private asking = false;

  constructor(
    private readonly takeSeat: (taken: number[]) => Promise<number | null>,
    private readonly freeSeat: (slot: number) => void,
  ) {}

  /** player 1's: the one picked, else the first to press something, else the first there is */
  first(pads: Pads, picked?: number | null): Gamepad | null {
    const here = (index: number | null | undefined) => {
      const pad = index === null || index === undefined ? null : pads[index];
      return pad?.connected ? pad : null;
    };
    const mine = here(picked) ?? here(this.firstIndex);
    if (mine) {
      this.firstIndex = mine.index;
      return mine;
    }
    this.firstIndex = null;
    const all = pads.filter((p): p is Gamepad => Boolean(p?.connected));
    const pressing = all.find((p) => !this.seats.has(p.index) && p.buttons.some((b) => b.pressed));
    if (pressing) this.firstIndex = pressing.index;
    return pressing ?? all.find((p) => !this.seats.has(p.index)) ?? null;
  }

  /**
   * read the others now: what player 1 gets from the ones that share, and
   * each other player's own. a player whose controller is gone lets go of
   * everything, once
   */
  read(
    pads: Pads,
    first: Gamepad | null,
    read: (pad: Gamepad) => PadState,
    now: number,
  ): { shared: PadState | null; players: Array<{ slot: number; state: PadState }> } {
    const players: Array<{ slot: number; state: PadState }> = [];
    let shared: PadState | null = null;
    for (const [index, slot] of this.seats) {
      if (pads[index]?.connected && index !== first?.index) continue;
      this.seats.delete(index);
      this.was.delete(index);
      if (slot === null) continue;
      players.push({ slot, state: NOTHING_PRESSED });
      this.freeSeat(slot);
    }
    if (first) {
      const mask = read(first).mask;
      this.rising(first.index, mask, (bit) => this.pressedAt.set(bit, now));
    }
    for (const pad of pads) {
      if (!pad?.connected || pad.index === first?.index) continue;
      const state = read(pad);
      const slot = this.seats.get(pad.index);
      let bits = 0;
      this.rising(pad.index, state.mask, (bit) => (bits |= 1 << bit));
      if (slot === undefined) this.meet(pad.index, bits, now);
      else if (slot === null) shared = shared ? together(shared, state) : state;
      else players.push({ slot, state });
    }
    return { shared, players };
  }

  /** the controller of a player here, to rumble it */
  padOf(slot: number): number | null {
    for (const [index, seat] of this.seats) if (seat === slot) return index;
    return null;
  }

  /** that player's seat was taken back: its controller shares player 1 */
  drop(slot: number): void {
    const index = this.padOf(slot);
    if (index !== null) this.seats.set(index, null);
  }

  /** the ones that share may ask for a seat again, at their next press */
  askAgain(): void {
    for (const [index, slot] of this.seats) if (slot === null) this.seats.delete(index);
  }

  private rising(index: number, mask: number, each: (bit: number) => void): void {
    const fresh = mask & ~(this.was.get(index) ?? 0);
    this.was.set(index, mask);
    for (let bit = 0; fresh >>> bit; bit++) if (fresh & (1 << bit)) each(bit);
  }

  /** a controller with no place yet pressed [bits] just now (0: nothing new) */
  private meet(index: number, bits: number, now: number): void {
    const before = this.waiting.get(index);
    if (!before) {
      if (bits) this.waiting.set(index, { bits, at: now });
      return;
    }
    if (now - before.at <= SAME_PRESS_MS) return;
    this.waiting.delete(index);
    for (const [bit, at] of this.pressedAt) {
      if (before.bits & (1 << bit) && Math.abs(at - before.at) <= SAME_PRESS_MS) return;
    }
    if (this.asking) return; // one at a time: its next press asks
    this.asking = true;
    const taken = [...this.seats.values()].filter((s): s is number => s !== null);
    void this.takeSeat(taken)
      .catch(() => null)
      .then((slot) => {
        this.asking = false;
        if (index === this.firstIndex) {
          if (slot !== null) this.freeSeat(slot);
        } else this.seats.set(index, slot);
      });
  }
}
