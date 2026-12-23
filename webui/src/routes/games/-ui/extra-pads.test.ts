import { describe, expect, it, vi } from 'vitest';

import { ExtraPads, NOTHING_PRESSED, readPad } from './extra-pads';

const MAP = [
  [0, 0],
  [1, 8],
] as const;

function pad(index: number, pressed: number[] = [], axes = [0, 0, 0, 0]): Gamepad {
  return {
    index,
    id: `pad ${index}`,
    connected: true,
    mapping: 'standard',
    axes,
    buttons: Array.from({ length: 16 }, (_, i) => ({
      pressed: pressed.includes(i),
      touched: false,
      value: pressed.includes(i) ? 1 : 0,
    })),
  } as unknown as Gamepad;
}

function setup(seat: number | null = 2) {
  const takeSeat = vi.fn(async (_taken: number[]) => seat);
  const freeSeat = vi.fn();
  const pads = new ExtraPads(takeSeat, freeSeat);
  let now = 0;
  const tick = (list: Array<Gamepad | null>, after = 4) => {
    now += after;
    const first = pads.first(list);
    return { first, ...pads.read(list, first, (p) => readPad(p, MAP, 0.08), now) };
  };
  return { pads, takeSeat, freeSeat, tick };
}

/** the second controller joins: a press, the moment it's told apart, and the answer */
async function join(s: ReturnType<typeof setup>) {
  s.tick([pad(0, [0]), pad(1)]);
  s.tick([pad(0), pad(1)], 200);
  s.tick([pad(0), pad(1, [0])]);
  s.tick([pad(0), pad(1, [0])], 60);
  await Promise.resolve();
  await Promise.resolve();
  await Promise.resolve();
}

describe('more controllers on one screen', () => {
  it('makes the first one to press something player 1, wherever it is in the list', () => {
    const s = setup();
    expect(s.tick([pad(0), pad(1)]).first?.index).toBe(0);
    expect(s.tick([pad(0), pad(1, [0])]).first?.index).toBe(1);
    expect(s.tick([pad(0), pad(1)]).first?.index).toBe(1);
    expect(s.takeSeat).not.toHaveBeenCalled();
  });

  it('gives the next one a seat of its own, and its own input', async () => {
    const s = setup();
    await join(s);
    expect(s.takeSeat).toHaveBeenCalledTimes(1);
    const { players, shared } = s.tick([pad(0), pad(1, [1])]);
    expect(shared).toBeNull();
    expect(players).toEqual([{ slot: 2, state: { ...NOTHING_PRESSED, mask: 1 << 8 } }]);
    expect(s.pads.padOf(2)).toBe(1);
  });

  it('shares player 1 when there is no seat, until it may ask again', async () => {
    const s = setup(null);
    await join(s);
    const { players, shared } = s.tick([pad(0), pad(1, [1])]);
    expect(players).toEqual([]);
    expect(shared?.mask).toBe(1 << 8);
    s.tick([pad(0), pad(1)]);
    s.tick([pad(0), pad(1, [0])]);
    s.tick([pad(0), pad(1)], 60);
    expect(s.takeSeat).toHaveBeenCalledTimes(1);
    s.pads.askAgain();
    s.tick([pad(0), pad(1, [0])]);
    s.tick([pad(0), pad(1, [0])], 60);
    expect(s.takeSeat).toHaveBeenCalledTimes(2);
  });

  it('knows one controller that shows up twice from two players', async () => {
    const s = setup();
    s.tick([pad(0, [0]), pad(1)]);
    s.tick([pad(0, [0]), pad(1, [0])], 12);
    s.tick([pad(0, [0]), pad(1, [0])], 60);
    s.tick([pad(0), pad(1)], 100);
    // and the copy first
    s.tick([pad(0), pad(1, [1])]);
    s.tick([pad(0, [1]), pad(1, [1])], 12);
    s.tick([pad(0, [1]), pad(1, [1])], 60);
    expect(s.takeSeat).not.toHaveBeenCalled();
  });

  it('lets go of everything once when a player leaves, and frees the seat', async () => {
    const s = setup();
    await join(s);
    s.tick([pad(0), pad(1, [0])]);
    expect(s.tick([pad(0), null]).players).toEqual([{ slot: 2, state: NOTHING_PRESSED }]);
    expect(s.freeSeat).toHaveBeenCalledWith(2);
    expect(s.tick([pad(0), null]).players).toEqual([]);
    expect(s.freeSeat).toHaveBeenCalledTimes(1);
  });

  it('keeps player 2 as player 2 when player 1 runs out of battery', async () => {
    const s = setup();
    await join(s);
    const { first, players } = s.tick([null, pad(1, [0]), pad(2)]);
    expect(first?.index).toBe(2);
    expect(players).toEqual([{ slot: 2, state: { ...NOTHING_PRESSED, mask: 1 } }]);
  });

  it('hands a removed player to player 1', async () => {
    const s = setup();
    await join(s);
    s.pads.drop(2);
    expect(s.tick([pad(0), pad(1, [0])])).toMatchObject({ players: [], shared: { mask: 1 } });
  });
});
