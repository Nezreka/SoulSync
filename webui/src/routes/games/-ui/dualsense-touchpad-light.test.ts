/**
 * What WebHID adds to a DualSense besides motion and triggers
 * (dualsense-webhid.ts): the fingers on its touchpad, the color of its light,
 * its buttons where the browser can't hear them, and that one connected here
 * before needs no click the next time.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  DualSenseHidSession,
  type HidDeviceLike,
  type NavigatorHidLike,
  TouchpadFingers,
  keepDualSense,
  parseDualSenseFingers,
  parseDualSensePad,
  wantsDualSense,
} from './dualsense-webhid';

const NOBODY = [0x80, 0, 0, 0];
/** a finger as the controller packs it */
const finger = (id: number, x: number, y: number) => [
  id,
  x & 0xff,
  (x >> 8) | ((y & 15) << 4),
  y >> 4,
];
const report = (header: number, first: number[], second = NOBODY) => {
  const bytes = new Uint8Array(header ? 77 : 63);
  bytes.set([...first, ...second], header + 32);
  return new DataView(bytes.buffer);
};

function pad(over: Partial<HidDeviceLike> = {}) {
  const wrote: number[][] = [];
  let hear: ((ev: { reportId: number; data: DataView }) => void) | null = null;
  const device: HidDeviceLike = {
    opened: false,
    productName: 'DualSense Wireless Controller',
    vendorId: 0x054c,
    productId: 0x0ce6,
    collections: [],
    open: async () => void (device.opened = true),
    close: async () => void (device.opened = false),
    sendReport: async (_, data) => void wrote.push([...new Uint8Array(data as ArrayBuffer)]),
    addEventListener: (_, listener) => void (hear = listener),
    removeEventListener: () => void (hear = null),
    ...over,
  };
  return { device, wrote, says: (data: DataView, id = 1) => hear?.({ reportId: id, data }) };
}

describe('its touchpad', () => {
  it('reads both fingers, on a cable and over Bluetooth', () => {
    const two = [finger(5, 1919, 1079), finger(6, 300, 17)] as const;
    const read = [
      { id: 5, x: 1919, y: 1079 },
      { id: 6, x: 300, y: 17 },
    ];
    expect(parseDualSenseFingers(0x01, report(0, ...two))).toEqual(read);
    expect(parseDualSenseFingers(0x31, report(1, ...two))).toEqual(read);
    expect(parseDualSenseFingers(0x01, report(0, NOBODY))).toEqual([]);
    // the short report of Bluetooth's plain mode, and any other, say nothing of fingers
    expect(parseDualSenseFingers(0x01, new DataView(new ArrayBuffer(9)))).toBeNull();
    expect(parseDualSenseFingers(0x09, report(0, NOBODY))).toBeNull();
  });

  it('tells what each finger did, down to the lower edge', () => {
    const said: string[] = [];
    const touch = new TouchpadFingers((m) =>
      said.push(`${m.action} ${m.pointer_id} ${m.x},${m.y}`),
    );
    const at = (now: number, ...on: Array<[number, number, number]>) => {
      touch.read(
        on.map(([id, x, y]) => ({ id, x, y })),
        now,
      );
      return said.splice(0);
    };
    expect(at(0, [5, 0, 0])).toEqual(['down 1005 0,0']);
    expect(at(4, [5, 960, 540])).toEqual([]); // sooner than a stream takes the next
    expect(at(8, [5, 960, 540])).toEqual(['move 1005 960,471']);
    expect(at(30, [5, 960, 540])).toEqual([]); // it rests there
    expect(at(40, [5, 960, 540], [6, 1919, 1079])).toEqual(['down 1006 1919,942']);
    // up and down again between two reports: another finger
    expect(at(44, [7, 1, 1], [6, 1919, 1079])).toEqual(['up 1005 960,471', 'down 1007 1,1']);
    expect(at(48)).toEqual(['up 1006 1919,942', 'up 1007 1,1']);
  });

  it("isn't left with a finger on it when the controller goes", async () => {
    const touched = vi.fn();
    const { device, says } = pad();
    const session = new DualSenseHidSession(() => {}, touched);
    await session.connect({ hid: { requestDevice: async () => [device] } });
    says(report(0, finger(1, 10, 10)));
    await session.disconnect();
    expect(touched.mock.calls.map(([m]) => m.action)).toEqual(['down', 'up']);
  });
});

describe('its light', () => {
  it('takes the color once, and gives its own back', async () => {
    const { device, wrote } = pad();
    const session = new DualSenseHidSession(() => {});
    await session.setLight([1, 2, 3]); // nobody there yet
    await session.connect({ hid: { requestDevice: async () => [device] } });
    await session.setLight([200, 30, 5]);
    await session.setLight([200, 30, 5]); // the stream says it every second
    await session.setLight([0, 90, 255]);
    const [free, red, blue, ...more] = wrote;
    expect([free[1], free[38], free[41]]).toEqual([0, 2, 2]);
    // the color and nothing else: a rumble going on stays as it is
    expect([red[0], red[1], red[38]]).toEqual([0, 4, 0]);
    expect([red.slice(44), blue.slice(44)]).toEqual([
      [200, 30, 5],
      [0, 90, 255],
    ]);
    expect(more).toEqual([]);
    await session.disconnect();
    expect(wrote.at(-1)!.slice(44)).toEqual([0, 0, 64]);
  });

  it('is left alone when no game gave it one', async () => {
    const { device, wrote } = pad();
    const session = new DualSenseHidSession(() => {});
    await session.connect({ hid: { requestDevice: async () => [device] } });
    await session.disconnect();
    expect(wrote.map((r) => [r[1] & 4, ...r.slice(44)])).toEqual([[0, 0, 0, 0]]);
  });
});

describe('the next time', () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => vi.restoreAllMocks());

  it('connects the one that was, without asking', async () => {
    const ask = vi.fn(async () => []);
    const here = (...devices: HidDeviceLike[]): { hid: NavigatorHidLike } => ({
      hid: { requestDevice: ask, getDevices: async () => devices },
    });
    const session = new DualSenseHidSession(() => {});
    const { device } = pad();
    expect(await session.reconnect(here())).toBe(false);
    expect(await session.reconnect(here(pad({ productId: 0x09cc }).device))).toBe(false);
    // whose of the two would it be?
    expect(await session.reconnect(here(device, pad().device))).toBe(false);
    expect(await session.reconnect(here(pad({ vendorId: 1 }).device, device))).toBe(true);
    expect(session.connected && device.opened).toBe(true);
    expect(ask).not.toHaveBeenCalled();
    // a browser that keeps no list
    expect(await new DualSenseHidSession(() => {}).reconnect({ hid: { requestDevice: ask } })).toBe(
      false,
    );
    expect(await new DualSenseHidSession(() => {}).reconnect({})).toBe(false);
  });

  it('is remembered until somebody disconnects it', () => {
    expect(wantsDualSense()).toBe(false);
    keepDualSense(true);
    expect(wantsDualSense()).toBe(true);
    keepDualSense(false);
    expect(wantsDualSense()).toBe(false);
  });
});

describe('its buttons and sticks', () => {
  // from a real one lying on a desk, over USB
  const REAL =
    '868187 7e 0000 ca 080000 00 56b612e6 cfffc0ff1c00 ac09aa18ec0c e687b9f9 17 8125a70a 80000000 29190900'
      .replaceAll(' ', '')
      .match(/../g)!
      .map((h) => parseInt(h, 16));
  const pressed = (reportId: number, bytes: number[]) =>
    parseDualSensePad(reportId, new DataView(new Uint8Array(bytes).buffer))!
      .buttons.map((b, i) => (b.pressed ? i : -1))
      .filter((i) => i >= 0);

  it('reads a real report, with nothing held and the sticks about in the middle', () => {
    const pad = parseDualSensePad(1, new DataView(new Uint8Array(REAL).buffer))!;
    expect(pressed(1, REAL)).toEqual([]);
    expect(pad.buttons).toHaveLength(18);
    expect(pad.axes.map((a) => Math.round(a * 100))).toEqual([5, 1, 6, -2]);
  });

  it.each([
    [1, 0],
    [0x31, 1], // over Bluetooth it's the same, one byte on
  ])('has them in the order of a standard gamepad (report %i)', (reportId, header) => {
    const held = (at: number, bits: number) => {
      const bytes = [...Array<number>(header).fill(0), ...REAL];
      bytes[header + at] = at === 7 ? (bits > 8 ? bits | 8 : bits) : bits;
      return pressed(reportId, bytes);
    };
    // cross, circle, square, triangle
    expect([0x20, 0x40, 0x10, 0x80].map((bit) => held(7, bit))).toEqual([[0], [1], [2], [3]]);
    // up, then around the clock
    expect([0, 1, 2, 3, 4, 5, 6, 7].map((way) => held(7, way))).toEqual([
      [12],
      [12, 15],
      [15],
      [13, 15],
      [13],
      [13, 14],
      [14],
      [12, 14],
    ]);
    // L1 R1 L2 R2 Create Options L3 R3
    expect([1, 2, 4, 8, 16, 32, 64, 128].map((bit) => held(8, bit))).toEqual(
      [4, 5, 6, 7, 8, 9, 10, 11].map((i) => [i]),
    );
    // PS, the touchpad, and mute, which no game has
    expect([1, 2, 4].map((bit) => held(9, bit))).toEqual([[16], [17], []]);
  });

  it('says how far the triggers and the sticks are pushed', () => {
    const bytes = [...REAL];
    bytes.splice(0, 6, 0, 255, 128, 64, 51, 255);
    const pad = parseDualSensePad(1, new DataView(new Uint8Array(bytes).buffer))!;
    expect(pad.axes).toEqual([-1, 1, 0, -64 / 127]);
    expect([pad.buttons[6].value, pad.buttons[7].value]).toEqual([0.2, 1]);
  });

  it('leaves the short report of a DualSense on Bluetooth to the browser', () => {
    expect(parseDualSensePad(1, new DataView(new Uint8Array(9).buffer))).toBeNull();
    expect(parseDualSensePad(2, new DataView(new Uint8Array(63).buffer))).toBeNull();
  });
});

it('forwards Bluetooth button edges immediately while leaving analog updates to polling', async () => {
  const { device, says } = pad();
  const session = new DualSenseHidSession(() => {});
  const seen: boolean[] = [];
  session.onButtonEdge = () => seen.push(session.pad!.buttons[0].pressed);
  await session.connect({ hid: { requestDevice: async () => [device] } });
  const frame = report(1, NOBODY);
  frame.setUint8(8, 8);
  says(frame, 0x31);
  frame.setUint8(8, 0x28);
  says(frame, 0x31);
  frame.setUint8(1, 42);
  says(frame, 0x31);
  says(new DataView(new ArrayBuffer(2)), 0x31);
  frame.setUint8(8, 8);
  says(frame, 0x31);
  expect(seen).toEqual([true, false]);
  await session.disconnect();
});
