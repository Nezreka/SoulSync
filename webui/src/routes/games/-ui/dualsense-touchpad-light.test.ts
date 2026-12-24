/**
 * What WebHID adds to a DualSense besides motion and triggers
 * (dualsense-webhid.ts): the fingers on its touchpad, the color of its light,
 * and that one connected here before needs no click the next time.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  DualSenseHidSession,
  type HidDeviceLike,
  type NavigatorHidLike,
  TouchpadFingers,
  keepDualSense,
  parseDualSenseFingers,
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
