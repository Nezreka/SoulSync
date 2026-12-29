/**
 * Opt-in DualSense WebHID support. In every game it brings the rumble Chrome on
 * Windows can't do by itself, and at a PlayStation's or a PC's stream more:
 *  - Reads gyroscope + accelerometer from USB (0x01) or Bluetooth (0x31) HID
 *    input reports and integrates orientation quaternion for ChiakiControllerState.
 *  - Reads the fingers on its touchpad from the same reports.
 *  - Translates CHIAKI_EVENT_TRIGGER_EFFECTS into DualSense HID output reports
 *    (USB 0x02 or Bluetooth 0x31 with CRC-32 seed 0xA2) for adaptive triggers,
 *    and gives its light the color a game picks.
 *
 * When WebHID is unsupported or not connected, the normal W3C Gamepad API path
 * runs completely unchanged.
 */

import {
  PS5_TOUCHPAD_HEIGHT,
  type TouchpadEventPayload,
  buildTouchpadPointerMessage,
} from './ps5-touchpad';

export const SONY_VENDOR_ID = 0x054c;
export const DUALSENSE_PRODUCT_IDS = [0x0ce6, 0x0df2] as const; // DualSense, DualSense Edge

export const DUALSENSE_USB_INPUT_REPORT_ID = 0x01;
export const DUALSENSE_BT_INPUT_REPORT_ID = 0x31;
export const DUALSENSE_USB_OUTPUT_REPORT_ID = 0x02;
export const DUALSENSE_BT_OUTPUT_REPORT_ID = 0x31;

// DualSense IMU raw scaling matching Linux hid-playstation.c & chiaki feedback.c
// Gyro full-scale ~2000 deg/s -> rad/s; Accel full-scale 8192 LSB/g -> g.
const GYRO_RAW_TO_RAD_S = (2000.0 / 32768.0) * (Math.PI / 180.0);
const ACCEL_RAW_TO_G = 1.0 / 8192.0;
const MOTION_EVERY_MS = 8;

// its touchpad says 0..1919 and 0..1079; a finger goes out in the grid a click on the picture uses
const TOUCH_LINES = 1079;
// numbers of their own, beside the pointers that touch the picture
const FIRST_FINGER = 1000;

/** a PlayStation's own blue, what the light goes back to */
const OWN_LIGHT: DualSenseLight = [0, 0, 64];

/** whether somebody connected theirs here before, so the next stream does it by itself */
const KEPT = 'soulsync_dualsense_hid';
const TOLD = 'soulsync_dualsense_told';

export type DualSenseLight = readonly [red: number, green: number, blue: number];

export interface DualSenseFinger {
  id: number;
  x: number;
  y: number;
}

export interface DualSenseMotionSample {
  gyro: [number, number, number];
  accel: [number, number, number];
}

export interface DualSenseTriggerEffects {
  type_left: number;
  type_right: number;
  left: readonly number[];
  right: readonly number[];
}

export interface HidDeviceLike {
  opened: boolean;
  productName?: string;
  vendorId: number;
  productId: number;
  collections?: ReadonlyArray<{ outputReports?: ReadonlyArray<{ reportId: number }> }>;
  open: () => Promise<void>;
  close: () => Promise<void>;
  sendReport: (reportId: number, data: BufferSource) => Promise<void>;
  addEventListener: (
    type: 'inputreport',
    listener: (ev: { reportId: number; data: DataView }) => void,
  ) => void;
  removeEventListener: (
    type: 'inputreport',
    listener: (ev: { reportId: number; data: DataView }) => void,
  ) => void;
}

export interface NavigatorHidLike {
  requestDevice: (options: {
    filters: Array<{ vendorId: number; productId: number }>;
  }) => Promise<HidDeviceLike[]>;
  /** the ones somebody said yes to before that are plugged in now */
  getDevices?: () => Promise<HidDeviceLike[]>;
  addEventListener?: (type: 'connect' | 'disconnect', listener: () => void) => void;
  removeEventListener?: (type: 'connect' | 'disconnect', listener: () => void) => void;
}

/** the browser's own HID, when it has one */
export function webHid(): NavigatorHidLike | undefined {
  return typeof navigator === 'undefined'
    ? undefined
    : (navigator as unknown as { hid?: NavigatorHidLike }).hid;
}

export function wantsDualSense(): boolean {
  try {
    return localStorage.getItem(KEPT) === '1';
  } catch {
    return false;
  }
}

export function keepDualSense(on: boolean): void {
  try {
    if (on) localStorage.setItem(KEPT, '1');
    else localStorage.removeItem(KEPT);
  } catch {
    // a browser that keeps nothing asks again the next time
  }
}

/** true once in each browser: somebody should hear what its button is for */
export function tellOfRumble(): boolean {
  try {
    if (localStorage.getItem(TOLD) === '1') return false;
    localStorage.setItem(TOLD, '1');
    return true;
  } catch {
    return false;
  }
}

/** why it didn't open, for whoever pressed the button */
export function dualSenseProblem(err: unknown): string {
  if (err instanceof Error && err.name === 'SecurityError')
    return 'Press that with the mouse or a finger. The browser asks which controller it may use, and only after a real click.';
  return err instanceof Error ? err.message : 'Could not open DualSense over WebHID.';
}

export function isWebHidSupported(
  nav: { hid?: NavigatorHidLike } | undefined = typeof navigator !== 'undefined'
    ? (navigator as unknown as { hid?: NavigatorHidLike })
    : undefined,
): boolean {
  return Boolean(nav?.hid && typeof nav.hid.requestDevice === 'function');
}

/**
 * Parse gyroscope (rad/s) and accelerometer (g) from a WebHID DualSense input
 * report (`event.data`, where WebHID has already stripped the leading reportId).
 */
export function parseDualSenseInputReport(
  reportId: number,
  data: DataView,
): DualSenseMotionSample | null {
  let baseOffset: number;
  if (reportId === DUALSENSE_USB_INPUT_REPORT_ID) {
    baseOffset = 0;
  } else if (reportId === DUALSENSE_BT_INPUT_REPORT_ID) {
    baseOffset = 1; // Bluetooth report 0x31 carries a 1-byte header after reportId
  } else {
    return null;
  }

  const gyroOffset = 15 + baseOffset;
  const accelOffset = 21 + baseOffset;
  if (data.byteLength < accelOffset + 6) return null;

  const gx = data.getInt16(gyroOffset, true) * GYRO_RAW_TO_RAD_S;
  const gy = data.getInt16(gyroOffset + 2, true) * GYRO_RAW_TO_RAD_S;
  const gz = data.getInt16(gyroOffset + 4, true) * GYRO_RAW_TO_RAD_S;

  const ax = data.getInt16(accelOffset, true) * ACCEL_RAW_TO_G;
  const ay = data.getInt16(accelOffset + 2, true) * ACCEL_RAW_TO_G;
  const az = data.getInt16(accelOffset + 4, true) * ACCEL_RAW_TO_G;

  return {
    gyro: [gx, gy, gz],
    accel: [ax, ay, az],
  };
}

export type DualSensePad = Pick<Gamepad, 'axes' | 'buttons'>;

/** its buttons and sticks, in the order of a standard gamepad; null for a report without them */
export function parseDualSensePad(reportId: number, data: DataView): DualSensePad | null {
  const base =
    reportId === DUALSENSE_USB_INPUT_REPORT_ID
      ? 0
      : reportId === DUALSENSE_BT_INPUT_REPORT_ID
        ? 1
        : -1;
  if (base < 0 || data.byteLength < base + 10) return null;
  const at = (i: number) => data.getUint8(base + i);
  const held = at(7) | (at(8) << 8) | (at(9) << 16);
  const hat = held & 0x0f; // 0 is up, then clockwise; 8: nothing
  const is = (pressed: boolean, value = pressed ? 1 : 0) => ({
    pressed,
    touched: value > 0,
    value,
  });
  const on = (bit: number) => is((held & bit) !== 0);
  return {
    axes: [0, 1, 2, 3].map((i) => Math.max(-1, (at(i) - 128) / 127)),
    buttons: [
      ...[0x20, 0x40, 0x10, 0x80, 0x100, 0x200].map(on), // cross, circle, square, triangle, L1, R1
      is((held & 0x400) !== 0, at(4) / 255), // L2 and R2, as far as they're pulled
      is((held & 0x800) !== 0, at(5) / 255),
      ...[0x1000, 0x2000, 0x4000, 0x8000].map(on), // Create, Options, L3, R3
      ...[
        [7, 0, 1],
        [3, 4, 5],
        [5, 6, 7],
        [1, 2, 3],
      ].map((ways) => is(ways.includes(hat))), // up, down, left, right
      ...[0x10000, 0x20000].map(on), // PS, the touchpad's press
    ],
  };
}

/** the fingers on its touchpad, two at most; null for a report that says nothing of them */
export function parseDualSenseFingers(reportId: number, data: DataView): DualSenseFinger[] | null {
  const base =
    reportId === DUALSENSE_USB_INPUT_REPORT_ID
      ? 32
      : reportId === DUALSENSE_BT_INPUT_REPORT_ID
        ? 33
        : -1;
  if (base < 0 || data.byteLength < base + 8) return null;
  const on: DualSenseFinger[] = [];
  for (const at of [base, base + 4]) {
    const contact = data.getUint8(at); // counts up with every touch; the top bit: nobody's on it
    if (contact & 0x80) continue;
    const between = data.getUint8(at + 2);
    on.push({
      id: contact,
      x: data.getUint8(at + 1) | ((between & 0x0f) << 8),
      y: (between >> 4) | (data.getUint8(at + 3) << 4),
    });
  }
  return on;
}

/** Turns what each report says about the fingers into what happened: down, moved, up. */
export class TouchpadFingers {
  private readonly say: (msg: TouchpadEventPayload) => void;
  private readonly on = new Map<number, { x: number; y: number; at: number }>();

  constructor(say: (msg: TouchpadEventPayload) => void) {
    this.say = say;
  }

  private tell(action: 'down' | 'move' | 'up', id: number, x: number, y: number): void {
    this.say(
      buildTouchpadPointerMessage(
        action,
        FIRST_FINGER + id,
        x,
        (y * PS5_TOUCHPAD_HEIGHT) / TOUCH_LINES,
      ),
    );
  }

  read(fingers: readonly DualSenseFinger[], now: number): void {
    for (const [id, last] of this.on) {
      if (fingers.some((f) => f.id === id)) continue;
      this.on.delete(id);
      this.tell('up', id, last.x, last.y);
    }
    for (const { id, x, y } of fingers) {
      const last = this.on.get(id);
      if (last && ((last.x === x && last.y === y) || now - last.at < MOTION_EVERY_MS)) continue;
      this.on.set(id, { x, y, at: now });
      this.tell(last ? 'move' : 'down', id, x, y);
    }
  }
}

/**
 * Lightweight quaternion integrator with accelerometer tilt correction so
 * `ChiakiControllerState.orient_{x,y,z,w}` tracks controller orientation cleanly.
 */
export class DualSenseOrientationFilter {
  private qx = 0;
  private qy = 0;
  private qz = 0;
  private qw = 1;
  private lastTsMs: number | null = null;

  reset(): void {
    this.qx = 0;
    this.qy = 0;
    this.qz = 0;
    this.qw = 1;
    this.lastTsMs = null;
  }

  update(
    gyro: readonly [number, number, number],
    accel: readonly [number, number, number],
    tsMs: number,
  ): [number, number, number, number] {
    if (this.lastTsMs === null) {
      this.lastTsMs = tsMs;
      return [this.qx, this.qy, this.qz, this.qw];
    }
    const dt = Math.max(0, Math.min(0.1, (tsMs - this.lastTsMs) / 1000));
    this.lastTsMs = tsMs;
    if (dt === 0) return [this.qx, this.qy, this.qz, this.qw];

    // Quaternion derivative from angular velocity (rad/s): dq/dt = 0.5 * q * (gx, gy, gz, 0)
    const [gx, gy, gz] = gyro;
    const halfDt = 0.5 * dt;
    const dx = (this.qw * gx + this.qy * gz - this.qz * gy) * halfDt;
    const dy = (this.qw * gy - this.qx * gz + this.qz * gx) * halfDt;
    const dz = (this.qw * gz + this.qx * gy - this.qy * gx) * halfDt;
    const dw = (-this.qx * gx - this.qy * gy - this.qz * gz) * halfDt;

    this.qx += dx;
    this.qy += dy;
    this.qz += dz;
    this.qw += dw;

    // Gentle gravity pull toward measured accel direction when near 1g.
    const aNorm = Math.hypot(accel[0], accel[1], accel[2]);
    if (aNorm > 0.7 && aNorm < 1.3) {
      const ax = accel[0] / aNorm;
      const ay = accel[1] / aNorm;
      const az = accel[2] / aNorm;
      // Predicted "up" (+Y in DualSense frame) rotated by current quaternion:
      const vx = 2 * (this.qx * this.qy - this.qw * this.qz);
      const vy = 1 - 2 * (this.qx * this.qx + this.qz * this.qz);
      const vz = 2 * (this.qy * this.qz + this.qw * this.qx);
      // Cross product error (measured x predicted) nudges pitch/roll slightly.
      const ex = ay * vz - az * vy;
      const ey = az * vx - ax * vz;
      const ez = ax * vy - ay * vx;
      const gain = 0.02;
      this.qx += (this.qw * ex + this.qy * ez - this.qz * ey) * gain;
      this.qy += (this.qw * ey - this.qx * ez + this.qz * ex) * gain;
      this.qz += (this.qw * ez + this.qx * ey - this.qy * ex) * gain;
      this.qw += (-this.qx * ex - this.qy * ey - this.qz * ez) * gain;
    }

    const qNorm = Math.hypot(this.qx, this.qy, this.qz, this.qw);
    if (qNorm > 1e-6) {
      this.qx /= qNorm;
      this.qy /= qNorm;
      this.qz /= qNorm;
      this.qw /= qNorm;
    } else {
      this.reset();
    }
    return [this.qx, this.qy, this.qz, this.qw];
  }
}

// Standard IEEE 802.3 CRC-32 table for DualSense Bluetooth output reports.
const CRC32_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let i = 0; i < 256; i++) {
    let c = i;
    for (let k = 0; k < 8; k++) {
      c = (c & 1) !== 0 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    }
    table[i] = c >>> 0;
  }
  return table;
})();

export function computeDualSenseBtCrc32(reportId: number, bodyBeforeCrc: Uint8Array): number {
  let crc = 0xffffffff;
  const feed = (b: number) => {
    crc = CRC32_TABLE[(crc ^ b) & 0xff] ^ (crc >>> 8);
  };
  feed(0xa2); // DualSense Bluetooth output report seed byte
  feed(reportId & 0xff);
  for (let i = 0; i < bodyBeforeCrc.length; i++) {
    feed(bodyBeforeCrc[i]);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

/**
 * Build a DualSense HID output report payload (excluding leading reportId, as
 * required by `HIDDevice.sendReport(reportId, data)`) combining adaptive trigger
 * effects (`CHIAKI_EVENT_TRIGGER_EFFECTS`) and/or voice-coil rumble emulation
 * (matching chiaki-ng's `DS5EffectsState_t` layout and modern firmware >= 0x0224).
 */
export function buildDualSenseOutputReport(
  opts: {
    triggers?: DualSenseTriggerEffects | null;
    rumble?: { left: number; right: number } | null;
    /** the light's color, or 'free': it shows what it's told from now on, not its own start-up show */
    light?: DualSenseLight | 'free' | null;
  },
  isBluetooth: boolean,
): { reportId: number; data: Uint8Array<ArrayBuffer> } {
  // Common 47-byte USB payload (offsets match chiaki-ng DS5EffectsState_t / hid-playstation.c):
  //   byte 0: ucEnableBits1 (0x02 = haptics/rumble select, 0x04 = right trigger, 0x08 = left trigger)
  //   byte 1: ucEnableBits2 (0x40 = apply trigger/rumble intensity at byte 36)
  //   byte 2: ucRumbleRight (high-freq / weak, 0..255)
  //   byte 3: ucRumbleLeft  (low-freq / strong, 0..255)
  //   bytes 10..20: right trigger effect (mode + 10 params)
  //   bytes 21..31: left trigger effect (mode + 10 params)
  //   byte 36: DualSense effect intensity (0x00 = Strong / 100%)
  //   byte 38: ucEnableBits3 (0x04 = improved rumble emulation on firmware >= 0x0224,
  //            0x02 = take the light over with byte 41)
  //   bytes 44..46: the light's red, green, blue (byte 1 says 0x04 with them)
  const common = new Uint8Array(47);

  if (opts.rumble) {
    const left = Math.max(0, Math.min(255, Math.round(opts.rumble.left)));
    const right = Math.max(0, Math.min(255, Math.round(opts.rumble.right)));
    common[0] |= 0x02;
    common[1] |= 0x40;
    common[2] = right;
    common[3] = left;
    common[36] = 0x00;
    common[38] |= 0x04;
  }

  if (opts.triggers) {
    common[0] |= 0x04 | 0x08;
    common[1] |= 0x40;
    common[10] = opts.triggers.type_right & 0xff;
    for (let i = 0; i < 10; i++) {
      common[11 + i] = (opts.triggers.right[i] ?? 0) & 0xff;
    }
    common[21] = opts.triggers.type_left & 0xff;
    for (let i = 0; i < 10; i++) {
      common[22 + i] = (opts.triggers.left[i] ?? 0) & 0xff;
    }
    common[36] = 0x00;
  }

  if (opts.light === 'free') {
    common[38] |= 0x02;
    common[41] = 0x02;
  } else if (opts.light) {
    common[1] |= 0x04;
    common.set(opts.light, 44);
  }

  if (!isBluetooth) {
    return { reportId: DUALSENSE_USB_OUTPUT_REPORT_ID, data: common };
  }

  // Bluetooth report 0x31: 77 bytes (excluding reportId):
  //   byte 0: 0x02 (HID tag)
  //   bytes 1..47: common output payload
  //   bytes 73..76: little-endian CRC-32 over [0xA2, 0x31, ...bytes[0..72]]
  const bt = new Uint8Array(77);
  bt[0] = 0x02;
  bt.set(common, 1);
  const crc = computeDualSenseBtCrc32(DUALSENSE_BT_OUTPUT_REPORT_ID, bt.subarray(0, 73));
  bt[73] = crc & 0xff;
  bt[74] = (crc >>> 8) & 0xff;
  bt[75] = (crc >>> 16) & 0xff;
  bt[76] = (crc >>> 24) & 0xff;
  return { reportId: DUALSENSE_BT_OUTPUT_REPORT_ID, data: bt };
}

/**
 * Convenience wrapper building a DualSense HID output report for adaptive triggers.
 */
export function buildDualSenseTriggerReport(
  effect: DualSenseTriggerEffects,
  isBluetooth: boolean,
): { reportId: number; data: Uint8Array<ArrayBuffer> } {
  return buildDualSenseOutputReport({ triggers: effect }, isBluetooth);
}

export function detectDualSenseBluetooth(device: HidDeviceLike): boolean {
  const cols = device.collections ?? [];
  for (const col of cols) {
    for (const rep of col.outputReports ?? []) {
      if (rep.reportId === DUALSENSE_BT_OUTPUT_REPORT_ID) return true;
    }
  }
  return false;
}

async function askForDualSense(hid: NavigatorHidLike): Promise<HidDeviceLike | undefined> {
  const picked = await hid.requestDevice({
    filters: DUALSENSE_PRODUCT_IDS.map((productId) => ({ vendorId: SONY_VENDOR_ID, productId })),
  });
  return picked[0];
}

/** the one somebody said yes to before, without asking again. of two, nobody knows whose it is */
async function knownDualSense(hid?: NavigatorHidLike): Promise<HidDeviceLike | undefined> {
  const known = ((await hid?.getDevices?.()) ?? []).filter(
    (d) =>
      d.vendorId === SONY_VENDOR_ID &&
      (DUALSENSE_PRODUCT_IDS as readonly number[]).includes(d.productId),
  );
  return known.length === 1 ? known[0] : undefined;
}

/**
 * a short buzz outside a game, over a DualSense's own line: the one somebody
 * said yes to, else the browser asks for one. a game that has it open keeps it.
 * 'later': it's on Bluetooth, and only a game hears its buttons once it's been
 * told anything there ({@link DualSenseHidSession.pad}), so it's left alone here
 */
export async function buzzDualSense(hid = webHid()): Promise<'felt' | 'later' | 'nobody'> {
  if (!hid) return 'nobody';
  const device = (await knownDualSense(hid)) ?? (await askForDualSense(hid));
  if (!device) return 'nobody';
  if (detectDualSenseBluetooth(device)) return 'later';
  const inUse = device.opened;
  if (!inUse) await device.open();
  const shake = (left: number, right: number) => {
    const { reportId, data } = buildDualSenseOutputReport({ rumble: { left, right } }, false);
    return device.sendReport(reportId, data);
  };
  try {
    await shake(166, 115);
    await new Promise((done) => setTimeout(done, 220));
    await shake(0, 0);
  } finally {
    if (!inUse) await device.close();
  }
  return 'felt';
}

/** the one somebody said yes to is here over Bluetooth */
export async function dualSenseOnBluetooth(): Promise<boolean> {
  const known = await knownDualSense(webHid());
  return Boolean(known && detectDualSenseBluetooth(known));
}

export class DualSenseHidSession {
  /**
   * its buttons and sticks, where only this line still hears them. over Bluetooth
   * the first thing it's told (rumble, a color) makes it speak in full reports,
   * and Chrome on Windows can't read those: the gamepad it shows stands still
   * from then on, and a held button stays held. null: the browser hears it
   */
  pad: DualSensePad | null = null;
  onButtonEdge?: () => void;
  private device: HidDeviceLike | null = null;
  private isBluetooth = false;
  private readonly orient = new DualSenseOrientationFilter();
  private lastMotionSentMs = 0;
  private lastTriggers: DualSenseTriggerEffects | null = null;
  private lastRumble: { left: number; right: number } = { left: 0, right: 0 };
  private lastLight: DualSenseLight | null = null;
  private rumbleWatchdog: ReturnType<typeof setTimeout> | null = null;
  private readonly fingers: TouchpadFingers;
  private onMotion: (payload: {
    type: 'motion';
    gyro: [number, number, number];
    accel: [number, number, number];
    orient: [number, number, number, number];
  }) => void;
  private readonly inputHandler: (ev: { reportId: number; data: DataView }) => void;

  constructor(
    onMotion: (payload: {
      type: 'motion';
      gyro: [number, number, number];
      accel: [number, number, number];
      orient: [number, number, number, number];
    }) => void,
    onTouch: (msg: TouchpadEventPayload) => void = () => {},
    /** whether the game has a use for more than its rumble */
    whole: () => boolean = () => true,
  ) {
    this.onMotion = onMotion;
    this.fingers = new TouchpadFingers(onTouch);
    this.inputHandler = (ev) => {
      if (ev.reportId === DUALSENSE_BT_INPUT_REPORT_ID) {
        this.isBluetooth = true;
        const old = this.pad;
        const pad = parseDualSensePad(ev.reportId, ev.data);
        if (pad) {
          this.pad = pad;
          if (pad.buttons.some((b, i) => b.pressed !== (old?.buttons[i]?.pressed ?? false)))
            this.onButtonEdge?.();
        }
      }
      const now = performance.now();
      if (!whole()) {
        this.fingers.read([], now);
        return;
      }
      const on = parseDualSenseFingers(ev.reportId, ev.data);
      if (on) this.fingers.read(on, now);
      const sample = parseDualSenseInputReport(ev.reportId, ev.data);
      if (!sample) return;
      const q = this.orient.update(sample.gyro, sample.accel, now);
      // a console and a PC take one about every 8 ms: more would only fill the channel
      if (now - this.lastMotionSentMs < MOTION_EVERY_MS) return;
      this.lastMotionSentMs = now;
      this.onMotion({
        type: 'motion',
        gyro: sample.gyro,
        accel: sample.accel,
        orient: q,
      });
    };
  }

  get connected(): boolean {
    return Boolean(this.device?.opened);
  }

  get productName(): string {
    return this.device?.productName || 'DualSense';
  }

  async connect(nav: { hid?: NavigatorHidLike } = { hid: webHid() }): Promise<boolean> {
    if (!isWebHidSupported(nav)) return false;
    const picked = await askForDualSense(nav.hid!);
    return picked ? this.open(picked) : false;
  }

  async reconnect(nav: { hid?: NavigatorHidLike } = { hid: webHid() }): Promise<boolean> {
    const known = await knownDualSense(nav.hid);
    return known ? this.open(known) : false;
  }

  private async open(picked: HidDeviceLike): Promise<boolean> {
    await this.disconnect();
    if (!picked.opened) await picked.open();
    this.device = picked;
    this.isBluetooth = detectDualSenseBluetooth(picked);
    this.orient.reset();
    this.lastMotionSentMs = 0;
    this.lastTriggers = null;
    this.lastRumble = { left: 0, right: 0 };
    picked.addEventListener('inputreport', this.inputHandler);
    return true;
  }

  resetOrientation(): void {
    this.orient.reset();
  }

  private async tell(what: Parameters<typeof buildDualSenseOutputReport>[0]): Promise<void> {
    if (!this.device?.opened) return;
    const { reportId, data } = buildDualSenseOutputReport(what, this.isBluetooth);
    try {
      await this.device.sendReport(reportId, data);
    } catch {
      // Ignore transient USB/BT HID write errors.
    }
  }

  /** the color a game gives it. the stream says it over and over, the controller hears it once */
  async setLight(light: DualSenseLight): Promise<void> {
    if (!this.connected || light.every((c, i) => c === this.lastLight?.[i])) return;
    const first = !this.lastLight;
    this.lastLight = light;
    if (first) await this.tell({ light: 'free' });
    await this.tell({ light });
  }

  async applyTriggerEffects(effect: DualSenseTriggerEffects): Promise<void> {
    this.lastTriggers = effect;
    await this.tell({ triggers: this.lastTriggers, rumble: this.lastRumble });
  }

  async setRumble(strong01: number, weak01: number, watchdogMs = 200): Promise<void> {
    const left = Math.max(
      0,
      Math.min(255, Math.round((Number.isFinite(strong01) ? strong01 : 0) * 255)),
    );
    const right = Math.max(
      0,
      Math.min(255, Math.round((Number.isFinite(weak01) ? weak01 : 0) * 255)),
    );
    if (this.rumbleWatchdog !== null) {
      clearTimeout(this.rumbleWatchdog);
      this.rumbleWatchdog = null;
    }
    if ((left > 0 || right > 0) && watchdogMs > 0) {
      // USB/BT DualSense rumble latches until a 0,0 report is sent; auto-stop if
      // the stream goes quiet or a stop packet is lost on the unreliable channel.
      this.rumbleWatchdog = setTimeout(() => {
        this.rumbleWatchdog = null;
        void this.setRumble(0, 0, 0);
      }, watchdogMs);
    }
    if (left === this.lastRumble.left && right === this.lastRumble.right) return;
    this.lastRumble = { left, right };
    await this.tell({ triggers: this.lastTriggers, rumble: this.lastRumble });
  }

  async disconnect(): Promise<void> {
    if (this.rumbleWatchdog !== null) {
      clearTimeout(this.rumbleWatchdog);
      this.rumbleWatchdog = null;
    }
    const dev = this.device;
    const light = this.lastLight && OWN_LIGHT;
    this.device = null;
    this.pad = null;
    this.lastTriggers = null;
    this.lastRumble = { left: 0, right: 0 };
    this.lastLight = null;
    this.fingers.read([], performance.now()); // nobody hears of them any more: they're up
    if (!dev) return;
    dev.removeEventListener('inputreport', this.inputHandler);
    // Reset both rumble motors and adaptive triggers back to off (mode 0x05) before closing.
    if (dev.opened) {
      const off: DualSenseTriggerEffects = {
        type_left: 0x05,
        type_right: 0x05,
        left: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
        right: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
      };
      const { reportId, data } = buildDualSenseOutputReport(
        { triggers: off, rumble: { left: 0, right: 0 }, light },
        this.isBluetooth,
      );
      try {
        await dev.sendReport(reportId, data);
      } catch {
        // Best-effort trigger reset on disconnect.
      }
      try {
        await dev.close();
      } catch {
        // Ignore close errors.
      }
    }
  }
}
