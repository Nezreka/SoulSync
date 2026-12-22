/**
 * Unified USB + Bluetooth Controller detection, profiling, rumble test, and live input monitor
 * built on the W3C Gamepad API.
 *
 * Works seamlessly with any controller connected to the host OS via USB cable, Bluetooth,
 * or 2.4 GHz wireless dongle (DualSense, DualShock 4, Xbox Wireless/Series/One, Nintendo
 * Switch Pro / Joy-Con, 8BitDo, Steam Deck / Valve, Logitech, etc.).
 */

import { useCallback, useEffect, useState } from 'react';

import { rightStick } from '../../games/-ui/right-stick';

export type ControllerBrand = 'playstation' | 'xbox' | 'nintendo' | '8bitdo' | 'generic';
export type ControllerTransport = 'bluetooth' | 'usb' | 'wireless';

export interface ConnectedController {
  index: number;
  id: string;
  name: string;
  brand: ControllerBrand;
  transport: ControllerTransport;
  mapping: string;
  buttonsCount: number;
  axesCount: number;
  hasRumble: boolean;
}

export interface LiveControllerSnapshot {
  buttons: boolean[];
  axes: [number, number, number, number];
}

interface DualRumbleActuator {
  playEffect?: (
    type: string,
    params: { duration: number; strongMagnitude: number; weakMagnitude: number },
  ) => Promise<string>;
}

export function classifyController(rawId: string): {
  name: string;
  brand: ControllerBrand;
  transport: ControllerTransport;
} {
  const id = (rawId || '').trim();
  const low = id.toLowerCase();

  let brand: ControllerBrand = 'generic';
  let name = id.replace(/\s*\(standard gamepad.*?\)/i, '').trim() || 'Game Controller';

  if (low.includes('dualsense') || (low.includes('054c') && low.includes('0ce6'))) {
    brand = 'playstation';
    name = low.includes('edge') ? 'DualSense Edge' : 'DualSense Wireless';
  } else if (low.includes('xbox') || low.includes('xinput') || low.includes('045e')) {
    brand = 'xbox';
    name = low.includes('elite')
      ? 'Xbox Elite Controller'
      : low.includes('360')
        ? 'Xbox 360 Controller'
        : 'Xbox Wireless Controller';
  } else if (
    low.includes('dualshock') ||
    (low.includes('054c') && (low.includes('09cc') || low.includes('05c4'))) ||
    low.startsWith('wireless controller')
  ) {
    brand = 'playstation';
    name = 'DualShock 4';
  } else if (low.includes('pro controller') || low.includes('057e')) {
    brand = 'nintendo';
    name = low.includes('joy-con') ? 'Nintendo Joy-Con' : 'Switch Pro Controller';
  } else if (low.includes('8bitdo') || low.includes('2dc8')) {
    brand = '8bitdo';
    name = '8BitDo Controller';
  } else if (name.length > 34) {
    name = `${name.slice(0, 32).trim()}…`;
  }

  let transport: ControllerTransport = 'usb';
  if (low.includes('bluetooth') || low.includes('bt ')) {
    transport = 'bluetooth';
  } else if (
    low.includes('wireless') ||
    low.includes('dualsense') ||
    low.includes('dualshock') ||
    low.includes('pro controller')
  ) {
    transport = 'wireless';
  }

  return { name, brand, transport };
}

function readConnectedControllers(): ConnectedController[] {
  if (typeof navigator === 'undefined' || typeof navigator.getGamepads !== 'function') {
    return [];
  }
  const raw = navigator.getGamepads();
  const out: ConnectedController[] = [];
  for (const pad of raw) {
    if (!pad || !pad.connected) continue;
    const { name, brand, transport } = classifyController(pad.id);
    const actuator = (pad as Gamepad & { vibrationActuator?: DualRumbleActuator })
      .vibrationActuator;
    out.push({
      index: pad.index,
      id: pad.id,
      name,
      brand,
      transport,
      mapping: pad.mapping || 'nonstandard',
      buttonsCount: pad.buttons.length,
      axesCount: pad.axes.length,
      hasRumble: typeof actuator?.playEffect === 'function',
    });
  }
  return out;
}

export function triggerControllerRumble(
  gamepadIndex?: number,
  opts: { duration?: number; strong?: number; weak?: number } = {},
): boolean {
  if (typeof navigator === 'undefined' || typeof navigator.getGamepads !== 'function') {
    return false;
  }
  const pads = navigator.getGamepads();
  for (const pad of pads) {
    if (!pad || !pad.connected) continue;
    if (gamepadIndex !== undefined && pad.index !== gamepadIndex) continue;
    const actuator = (pad as Gamepad & { vibrationActuator?: DualRumbleActuator })
      .vibrationActuator;
    if (typeof actuator?.playEffect === 'function') {
      void actuator
        .playEffect('dual-rumble', {
          duration: opts.duration ?? 220,
          strongMagnitude: Math.max(0, Math.min(1, opts.strong ?? 0.65)),
          weakMagnitude: Math.max(0, Math.min(1, opts.weak ?? 0.45)),
        })
        .catch(() => {});
      return true;
    }
  }
  return false;
}

/**
 * Tracks all USB & Bluetooth controllers connected to the current device in real time.
 * When `monitorLiveInput` is true (e.g. inside the Controller Tester drawer), also
 * streams button & stick states at ~30fps so the user can visually verify every button.
 */
export function useGameControllers(opts: { monitorLiveInput?: boolean } = {}) {
  const { monitorLiveInput = false } = opts;
  const [controllers, setControllers] = useState<ConnectedController[]>(() =>
    readConnectedControllers(),
  );
  const [selectedIndex, setSelectedIndex] = useState<number | null>(null);
  const [liveInput, setLiveInput] = useState<LiveControllerSnapshot | null>(null);

  const refresh = useCallback(() => {
    const next = readConnectedControllers();
    setControllers((prev) => {
      if (
        prev.length === next.length &&
        prev.every((p, i) => p.index === next[i]?.index && p.id === next[i]?.id)
      ) {
        return prev;
      }
      return next;
    });
  }, []);

  useEffect(() => {
    if (typeof window === 'undefined') return;
    refresh();
    const onConnect = () => refresh();
    const onDisconnect = () => refresh();
    window.addEventListener('gamepadconnected', onConnect);
    window.addEventListener('gamepaddisconnected', onDisconnect);
    // Light fallback poll for browsers (Firefox/Safari/Chromium before first press)
    const poll = window.setInterval(refresh, 1500);
    return () => {
      window.removeEventListener('gamepadconnected', onConnect);
      window.removeEventListener('gamepaddisconnected', onDisconnect);
      window.clearInterval(poll);
    };
  }, [refresh]);

  const activeController =
    controllers.find((c) => c.index === selectedIndex) ?? controllers[0] ?? null;

  useEffect(() => {
    if (!monitorLiveInput || !activeController) {
      setLiveInput(null);
      return;
    }
    const targetIdx = activeController.index;
    const timer = window.setInterval(() => {
      if (typeof navigator.getGamepads !== 'function') return;
      const pad = navigator.getGamepads()[targetIdx];
      if (!pad || !pad.connected) {
        setLiveInput(null);
        return;
      }
      const [rx, ry] = rightStick(pad);
      setLiveInput({
        buttons: pad.buttons.slice(0, 16).map((b) => Boolean(b?.pressed)),
        axes: [
          Number((pad.axes[0] ?? 0).toFixed(2)),
          Number((pad.axes[1] ?? 0).toFixed(2)),
          Number(rx.toFixed(2)),
          Number(ry.toFixed(2)),
        ],
      });
    }, 33);
    return () => window.clearInterval(timer);
  }, [monitorLiveInput, activeController]);

  const testRumble = useCallback(
    (index?: number) => triggerControllerRumble(index ?? activeController?.index),
    [activeController?.index],
  );

  return {
    controllers,
    activeController,
    selectedIndex: activeController?.index ?? null,
    setSelectedIndex,
    liveInput,
    testRumble,
  };
}
