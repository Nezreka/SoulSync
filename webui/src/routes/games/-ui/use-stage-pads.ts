/**
 * A PlayStation controller at a game: what a PC takes it for, and the browser's
 * own line to a DualSense (WebHID) for what it can't bring it otherwise: its
 * rumble on Windows, and at a PC's or a console's stream motion, its touchpad,
 * its light, and a PS5's adaptive triggers.
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import type { StageAction } from './stage-overlay';

import {
  dualSenseOnBluetooth,
  dualSenseProblem,
  tellOfRumble,
  wantsDualSense,
} from './dualsense-webhid';
import { keepPlayStation, wantsPlayStation } from './pad-kind';

export interface StageButton {
  label: string;
  title: string;
  on: boolean;
  press: () => void;
}

/** whether a PC should see a PlayStation controller as one, as picked here before */
export function useAsPlayStation(): [boolean, () => void] {
  const [on, setOn] = useState(wantsPlayStation);
  const toggle = useCallback(
    () =>
      setOn((was) => {
        keepPlayStation(!was);
        return !was;
      }),
    [],
  );
  return [on, toggle];
}

export function useStagePads({
  isPlayStationRemote,
  isPcRemote,
  padKinds,
  playStationPad,
  rumbleMissed,
  asPlayStation,
  toggleAsPlayStation,
  dualSense,
  say,
}: {
  isPlayStationRemote: boolean;
  isPcRemote: boolean;
  /** the PC can be told what a controller is (an older bridge can't) */
  padKinds: boolean;
  /** one is connected here */
  playStationPad: boolean;
  /** the game shook a DualSense here, and only its own line can */
  rumbleMissed: boolean;
  asPlayStation: boolean;
  toggleAsPlayStation: () => void;
  dualSense: {
    supported: boolean;
    connected: boolean;
    name: string | null;
    connect: () => Promise<boolean>;
    disconnect: () => Promise<void>;
  };
  /** [inFullscreen]: the words there, when they aren't the same */
  say: (message: string, failed?: boolean, inFullscreen?: string) => void;
}): {
  choice: StageButton | null;
  hid: StageButton | null;
  /** the same over the picture in fullscreen, as long as there's something to do */
  actions: StageAction[];
} {
  const offered = isPcRemote && padKinds && playStationPad;
  const { supported, connected, name, connect, disconnect } = dualSense;
  const whole = isPlayStationRemote || (offered && asPlayStation);
  const sayRef = useRef(say);
  sayRef.current = say;
  const news = rumbleMissed && supported && !whole && !connected;
  useEffect(() => {
    if (!news || wantsDualSense() || !tellOfRumble()) return;
    const hint = (how: string) =>
      `This game rumbles. For a DualSense, ${how} Connect DualSense for rumble once.`;
    // in fullscreen the buttons come with the mouse, over a PC's picture at the top edge
    const there = isPcRemote
      ? 'move the mouse to the top edge and press'
      : 'move the mouse and press';
    sayRef.current(hint('press'), false, hint(there));
  }, [news, isPcRemote]);
  const choice: StageButton | null = offered
    ? {
        label: asPlayStation ? 'Controller: PlayStation' : 'Controller: Xbox',
        title:
          'What the PC takes your controller for. Xbox works in every game, PlayStation shows its own buttons in games that know them',
        on: asPlayStation,
        press: toggleAsPlayStation,
      }
    : null;
  const hid: StageButton | null =
    supported && (whole || rumbleMissed || connected)
      ? {
          label: connected
            ? `${name ?? 'DualSense'} HID ✓`
            : whole
              ? 'Connect DualSense for full features'
              : 'Connect DualSense for rumble',
          title: !whole
            ? "This browser can't shake a DualSense by itself. Connected directly it can, in every game from then on"
            : isPcRemote
              ? 'Use Chrome WebHID for the motion, touchpad and light of a DualSense, in PC games that know them'
              : 'Use Chrome WebHID for the motion, touchpad, light and adaptive triggers of a DualSense',
          on: connected,
          press: () => {
            if (connected) {
              void disconnect();
              return;
            }
            connect()
              .then(async (ok) => {
                if (!ok) return;
                const has = !whole
                  ? 'rumble on.'
                  : isPcRemote
                    ? 'rumble, motion, touchpad and light on.'
                    : 'rumble, motion, touchpad, light and adaptive triggers on.';
                const after = (await dualSenseOnBluetooth())
                  ? " Over Bluetooth, other programs may not hear it again until it's been off and on."
                  : '';
                say(`DualSense connected: ${has}${after}`);
              })
              .catch((err: unknown) => say(dualSenseProblem(err), true));
          },
        }
      : null;
  const actions: StageAction[] = [];
  if (choice) actions.push({ id: 'pad', label: choice.label, onPress: choice.press });
  if (hid && !hid.on) actions.push({ id: 'hid', label: hid.label, onPress: hid.press });
  return { choice, hid, actions };
}
