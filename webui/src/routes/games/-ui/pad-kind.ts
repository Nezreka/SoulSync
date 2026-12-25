/**
 * What a PC takes a controller for: byte 3 of its input packets. By itself
 * that's an Xbox one, which every PC game knows. A PlayStation controller can
 * be one on the PC too, for the games that show its buttons. This browser
 * remembers what was picked.
 */

import { classifyController } from '@/routes/player/-ui/use-game-controllers';

import { wantsDualSense, webHid } from './dualsense-webhid';
export const PAD_XBOX = 0;
export const PAD_PLAYSTATION = 1;
/** it says how it's turned and held as well */
export const PAD_MOTION = 2;

const KEY = 'soulsync_pc_pad_playstation';

type Named = Pick<Gamepad, 'id'>;

const known = new Map<string, boolean>(); // asked for each time a controller is read

export function isPlayStationPad(pad: Named | null | undefined): boolean {
  if (!pad) return false;
  let is = known.get(pad.id);
  if (is === undefined) {
    is = classifyController(pad.id).brand === 'playstation';
    known.set(pad.id, is);
  }
  return is;
}

/**
 * a DualSense this browser can't shake by itself. Chrome on Windows can't: only
 * its own line (WebHID) brings the rumble there
 */
export function rumblesOnlyDirectly(pad: Gamepad | null | undefined): boolean {
  return isDualSense(pad) && typeof pad?.vibrationActuator?.playEffect !== 'function';
}

export function isDualSense(pad: Named | null | undefined): boolean {
  return isPlayStationPad(pad) && classifyController(pad!.id).name.startsWith('DualSense');
}

export function padKind(pad: Named | null | undefined, wanted: boolean, motion = false): number {
  if (!wanted || !isPlayStationPad(pad)) return PAD_XBOX;
  return motion ? PAD_PLAYSTATION | PAD_MOTION : PAD_PLAYSTATION;
}

export function wantsPlayStation(): boolean {
  try {
    return localStorage.getItem(KEY) === '1';
  } catch {
    return false;
  }
}

export function keepPlayStation(on: boolean): void {
  try {
    if (on) localStorage.setItem(KEY, '1');
    else localStorage.removeItem(KEY);
  } catch {
    // a browser that keeps nothing: until the page closes, then
  }
}

/**
 * the controller somebody holds as they start a PC's stream, so the PC has the
 * right one from its first game on: with its motion when this browser connects
 * to that by itself, or the PC's would be out and in again right after the start
 */
export function padKindNow(): number {
  if (typeof navigator === 'undefined' || typeof navigator.getGamepads !== 'function') return 0;
  const pad = Array.from(navigator.getGamepads()).find((p) => p?.connected);
  return padKind(pad, wantsPlayStation(), wantsDualSense() && Boolean(webHid()));
}
