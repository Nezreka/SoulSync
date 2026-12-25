/**
 * Pure PC / Steam (Moonlight / Sunshine / Apollo) mouse & keyboard mapping helpers.
 *
 * Translates browser DOM pointer, wheel, and keyboard events into the JSON
 * messages consumed by `services/remote_bridge/src/main.cpp` (`WebRtcOut` ->
 * `LiSendMouse*` / `LiSendHighResScrollEvent` / `LiSendKeyboardEvent2`).
 */

import type { TouchpadEventPayload } from './ps5-touchpad';

export type PcMousePayload =
  | { type: 'mouse_move'; dx: number; dy: number }
  | { type: 'mouse_pos'; x: number; y: number; ref_w: number; ref_h: number }
  | { type: 'mouse_btn'; button: number; down: boolean }
  | { type: 'mouse_wheel'; dx: number; dy: number };

export interface PcKeyPayload {
  type: 'key';
  vk: number;
  down: boolean;
  mods: number;
}

export type InputMessage = PcKeyPayload | PcMousePayload | TouchpadEventPayload;

// Moonlight modifier bitflags (Limelight.h)
export const ML_MOD_SHIFT = 0x01;
export const ML_MOD_CTRL = 0x02;
export const ML_MOD_ALT = 0x04;
export const ML_MOD_META = 0x08;
export const ML_MOD_EXTENDED = 0x10;

// Moonlight mouse button codes (Limelight.h)
export const ML_BUTTON_LEFT = 0x01;
export const ML_BUTTON_MIDDLE = 0x02;
export const ML_BUTTON_RIGHT = 0x03;
export const ML_BUTTON_X1 = 0x04;
export const ML_BUTTON_X2 = 0x05;

export interface VideoRectLike {
  left: number;
  top: number;
  width: number;
  height: number;
}

/**
 * Map a browser DOM MouseEvent/PointerEvent `button` (0..4) to Moonlight's
 * `BUTTON_*` constant.
 */
export function domButtonToMoonlight(button: number): number | null {
  switch (button) {
    case 0:
      return ML_BUTTON_LEFT;
    case 1:
      return ML_BUTTON_MIDDLE;
    case 2:
      return ML_BUTTON_RIGHT;
    case 3:
      return ML_BUTTON_X1;
    case 4:
      return ML_BUTTON_X2;
    default:
      return null;
  }
}

/**
 * Map a pointer position inside an HTMLVideoElement (accounting for
 * object-fit: contain letterbox/pillarbox bars) to Moonlight's absolute
 * `(x, y, ref_w, ref_h)` coordinates.
 */
export function mapPointerToVideoPos(
  clientX: number,
  clientY: number,
  rect: VideoRectLike,
  videoWidth = 0,
  videoHeight = 0,
): { x: number; y: number; ref_w: number; ref_h: number } {
  const ref_w = Math.max(1, Math.round(videoWidth > 0 ? videoWidth : rect.width || 1920));
  const ref_h = Math.max(1, Math.round(videoHeight > 0 ? videoHeight : rect.height || 1080));
  if (rect.width <= 0 || rect.height <= 0) {
    return { x: 0, y: 0, ref_w, ref_h };
  }

  let boxLeft = rect.left;
  let boxTop = rect.top;
  let boxW = rect.width;
  let boxH = rect.height;

  if (videoWidth > 0 && videoHeight > 0) {
    const videoAspect = videoWidth / videoHeight;
    const elemAspect = rect.width / rect.height;
    if (videoAspect > elemAspect) {
      boxH = rect.width / videoAspect;
      boxTop = rect.top + (rect.height - boxH) / 2;
    } else if (videoAspect < elemAspect) {
      boxW = rect.height * videoAspect;
      boxLeft = rect.left + (rect.width - boxW) / 2;
    }
  }

  const nx = Math.max(0, Math.min(1, (clientX - boxLeft) / boxW));
  const ny = Math.max(0, Math.min(1, (clientY - boxTop) / boxH));
  return {
    x: Math.round(nx * ref_w),
    y: Math.round(ny * ref_h),
    ref_w,
    ref_h,
  };
}

/**
 * Convert DOM WheelEvent delta into Moonlight high-res scroll units
 * (120 units = 1 mouse wheel notch). Vertical scroll is inverted so wheel-up
 * yields positive values matching Win32 WHEEL_DELTA.
 */
export function wheelDeltaToHighResScroll(
  delta: number,
  deltaMode: number,
  invert = false,
): number {
  if (!Number.isFinite(delta) || delta === 0) return 0;
  let notches: number;
  if (deltaMode === 1) {
    // DOM_DELTA_LINE (~3 lines per wheel click)
    notches = delta / 3;
  } else if (deltaMode === 2) {
    // DOM_DELTA_PAGE
    notches = delta * 3;
  } else {
    // DOM_DELTA_PIXEL (~100 px per wheel click)
    notches = delta / 100;
  }
  const signed = invert ? -notches : notches;
  const units = Math.round(signed * 120);
  if (units === 0) return signed > 0 ? 15 : -15;
  return Math.max(-32767, Math.min(32767, units));
}

// Browser KeyboardEvent.code -> [Win32 VK code, isExtended (0xE0 prefix)]
const CODE_TO_WIN_VK: Readonly<Record<string, readonly [number, boolean]>> = {
  // Control & navigation
  Backspace: [0x08, false],
  Tab: [0x09, false],
  Enter: [0x0d, false],
  NumpadEnter: [0x0d, true],
  ShiftLeft: [0xa0, false],
  ShiftRight: [0xa1, true],
  ControlLeft: [0xa2, false],
  ControlRight: [0xa3, true],
  AltLeft: [0xa4, false],
  AltRight: [0xa5, true],
  Pause: [0x13, false],
  CapsLock: [0x14, false],
  Escape: [0x1b, false],
  Space: [0x20, false],
  PageUp: [0x21, true],
  PageDown: [0x22, true],
  End: [0x23, true],
  Home: [0x24, true],
  ArrowLeft: [0x25, true],
  ArrowUp: [0x26, true],
  ArrowRight: [0x27, true],
  ArrowDown: [0x28, true],
  PrintScreen: [0x2c, true],
  Insert: [0x2d, true],
  Delete: [0x2e, true],
  MetaLeft: [0x5b, true],
  MetaRight: [0x5c, true],
  ContextMenu: [0x5d, true],

  // Top-row digits
  Digit0: [0x30, false],
  Digit1: [0x31, false],
  Digit2: [0x32, false],
  Digit3: [0x33, false],
  Digit4: [0x34, false],
  Digit5: [0x35, false],
  Digit6: [0x36, false],
  Digit7: [0x37, false],
  Digit8: [0x38, false],
  Digit9: [0x39, false],

  // Letters A-Z
  KeyA: [0x41, false],
  KeyB: [0x42, false],
  KeyC: [0x43, false],
  KeyD: [0x44, false],
  KeyE: [0x45, false],
  KeyF: [0x46, false],
  KeyG: [0x47, false],
  KeyH: [0x48, false],
  KeyI: [0x49, false],
  KeyJ: [0x4a, false],
  KeyK: [0x4b, false],
  KeyL: [0x4c, false],
  KeyM: [0x4d, false],
  KeyN: [0x4e, false],
  KeyO: [0x4f, false],
  KeyP: [0x50, false],
  KeyQ: [0x51, false],
  KeyR: [0x52, false],
  KeyS: [0x53, false],
  KeyT: [0x54, false],
  KeyU: [0x55, false],
  KeyV: [0x56, false],
  KeyW: [0x57, false],
  KeyX: [0x58, false],
  KeyY: [0x59, false],
  KeyZ: [0x5a, false],

  // Numpad
  NumLock: [0x90, true],
  ScrollLock: [0x91, false],
  Numpad0: [0x60, false],
  Numpad1: [0x61, false],
  Numpad2: [0x62, false],
  Numpad3: [0x63, false],
  Numpad4: [0x64, false],
  Numpad5: [0x65, false],
  Numpad6: [0x66, false],
  Numpad7: [0x67, false],
  Numpad8: [0x68, false],
  Numpad9: [0x69, false],
  NumpadMultiply: [0x6a, false],
  NumpadAdd: [0x6b, false],
  NumpadSubtract: [0x6d, false],
  NumpadDecimal: [0x6e, false],
  NumpadDivide: [0x6f, true],

  // Function keys F1-F12
  F1: [0x70, false],
  F2: [0x71, false],
  F3: [0x72, false],
  F4: [0x73, false],
  F5: [0x74, false],
  F6: [0x75, false],
  F7: [0x76, false],
  F8: [0x77, false],
  F9: [0x78, false],
  F10: [0x79, false],
  F11: [0x7a, false],
  F12: [0x7b, false],

  // US-layout OEM punctuation
  Semicolon: [0xba, false],
  Equal: [0xbb, false],
  Comma: [0xbc, false],
  Minus: [0xbd, false],
  Period: [0xbe, false],
  Slash: [0xbf, false],
  Backquote: [0xc0, false],
  BracketLeft: [0xdb, false],
  Backslash: [0xdc, false],
  BracketRight: [0xdd, false],
  Quote: [0xde, false],
};

export function mapCodeToWinVk(code: string): { vk: number; extended: boolean } | null {
  const hit = CODE_TO_WIN_VK[code];
  return hit ? { vk: hit[0], extended: hit[1] } : null;
}

export function buildPcModifiers(
  ev: { shiftKey?: boolean; ctrlKey?: boolean; altKey?: boolean; metaKey?: boolean },
  extended = false,
): number {
  let mods = 0;
  if (ev.shiftKey) mods |= ML_MOD_SHIFT;
  if (ev.ctrlKey) mods |= ML_MOD_CTRL;
  if (ev.altKey) mods |= ML_MOD_ALT;
  if (ev.metaKey) mods |= ML_MOD_META;
  if (extended) mods |= ML_MOD_EXTENDED;
  return mods;
}

/**
 * The input channel resends nothing and keeps no order: a release that's lost,
 * or beats its own press, leaves a key held down on the PC. So each release is
 * said twice more, unless the key is pressed again first. For a host or bridge
 * that doesn't know numbered presses yet (pressLog).
 */
export function pressSender(send: (msg: InputMessage) => void) {
  const latest = new Map<string, number>();
  let stamp = 0;
  return (msg: InputMessage) => {
    send(msg);
    if (msg.type !== 'key' && msg.type !== 'mouse_btn') return;
    const id = msg.type === 'key' ? `k${msg.vk}` : `b${msg.button}`;
    const mine = ++stamp;
    latest.set(id, mine);
    if (msg.down) return;
    for (const wait of [25, 85])
      setTimeout(() => {
        if (latest.get(id) === mine) send(msg);
      }, wait);
  };
}

// how long a press is said again with the ones after it, how long the last word
// on a key is (one that stays held down is the worst that can happen), and when
const SAID_FOR_MS = 700;
const LAST_WORD_FOR_MS = 4000;
const AGAIN_AFTER_MS = [25, 85, 250, 600, 1500, 3000];
const MOST_AT_ONCE = 12;

/** a key, a button or a finger went down or up; null for a move or the wheel */
function pressed(msg: InputMessage): { id: string; down: boolean } | null {
  if (msg.type === 'key') return { id: `key ${msg.vk}`, down: msg.down };
  if (msg.type === 'mouse_btn') return { id: `button ${msg.button}`, down: msg.down };
  if (msg.type !== 'touchpad' || msg.action === 'move') return null;
  if (msg.action === 'click') return { id: 'click', down: msg.pressed === true };
  return { id: `finger ${msg.pointer_id}`, down: msg.action === 'down' };
}

/**
 * The same for a host that reads `presses`, where a press that's lost isn't
 * lost for good either: each goes out with a number, and again with the ones
 * after it and a few times more. The host takes every number once, in order.
 * One log for each connection: what one was told doesn't happen on the next.
 */
export function pressLog(send: (msg: object) => void) {
  let log: { n: number; at: number; id: string; down: boolean; msg: object }[] = [];
  let count = 0;
  let where: object | null = null; // the pointer, unless the mouse only says how far
  let timers: number[] = [];

  const say = () => {
    const now = performance.now();
    const last = new Map(log.map((p) => [p.id, p.n]));
    log = log
      .filter((p) => now - p.at < (last.get(p.id) === p.n ? LAST_WORD_FOR_MS : SAID_FOR_MS))
      .slice(-MOST_AT_ONCE);
    if (log.length) send({ type: 'presses', log: log.map((p) => ({ n: p.n, ...p.msg })) });
  };

  return (msg: InputMessage) => {
    if (msg.type === 'mouse_move') where = null;
    if (msg.type === 'mouse_pos') {
      const { x, y, ref_w, ref_h } = msg;
      where = { x, y, ref_w, ref_h };
    }
    const press = pressed(msg);
    if (!press) {
      send(msg);
      return;
    }
    // held, a key says the same over and over: the last of it is enough
    const before = log.at(-1);
    if (before?.id === press.id && before.down === press.down) log.pop();
    // a click lands where it was made, even when the move there got lost
    const said = msg.type === 'mouse_btn' ? { ...msg, ...where } : msg;
    count += 1;
    log.push({ n: count, at: performance.now(), ...press, msg: said });
    say();
    timers.forEach((timer) => window.clearTimeout(timer));
    timers = AGAIN_AFTER_MS.map((wait) => window.setTimeout(say, wait));
  };
}

/**
 * Mouse moves on their way out, at most one every few milliseconds. What a
 * fast mouse says in between is added up (how far it went) or replaced (where
 * it is), and the last of it always goes: a pointer that stopped inside the
 * wait stopped short of where it was put.
 */
export class MouseMoves {
  private readonly send: (msg: PcMousePayload) => void;
  private readonly everyMs: number;
  private dx = 0;
  private dy = 0;
  private pos: PcMousePayload | null = null;
  private lastAt = -Infinity;
  private timer: number | undefined;

  constructor(send: (msg: PcMousePayload) => void, everyMs: number) {
    this.send = send;
    this.everyMs = everyMs;
  }

  by(dx: number, dy: number): void {
    this.dx += dx;
    this.dy += dy;
    this.go();
  }

  to(pos: PcMousePayload): void {
    this.pos = pos;
    this.go();
  }

  /** everything so far, now (a press happens where the pointer is) */
  flush(): void {
    window.clearTimeout(this.timer);
    this.timer = undefined;
    // whole steps go, the part of one stays for the next
    const [dx, dy] = [Math.trunc(this.dx), Math.trunc(this.dy)];
    const pos = this.pos;
    this.pos = null;
    if (!pos && !dx && !dy) return;
    this.lastAt = performance.now();
    if (dx || dy) {
      this.dx -= dx;
      this.dy -= dy;
      this.send({ type: 'mouse_move', dx, dy });
    }
    if (pos) this.send(pos);
  }

  stop(): void {
    window.clearTimeout(this.timer);
    this.timer = undefined;
    this.dx = this.dy = 0;
    this.pos = null;
  }

  private go(): void {
    if (this.timer !== undefined) return;
    const wait = this.lastAt + this.everyMs - performance.now();
    if (wait <= 0) this.flush();
    else this.timer = window.setTimeout(() => this.flush(), wait);
  }
}
