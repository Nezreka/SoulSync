/**
 * A PlayStation controller at a PC's or a console's stream: what a PC takes it
 * for, and the browser's own line to a DualSense (WebHID) for what the stream
 * can't bring it otherwise: motion, its touchpad, its light, and a PS5's
 * adaptive triggers.
 */

import { useCallback, useState } from 'react';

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

export function stagePads({
  isPlayStationRemote,
  isPcRemote,
  padKinds,
  playStationPad,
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
  asPlayStation: boolean;
  toggleAsPlayStation: () => void;
  dualSense: {
    supported: boolean;
    connected: boolean;
    name: string | null;
    connect: () => Promise<boolean>;
    disconnect: () => Promise<void>;
  };
  say: (message: string, failed?: boolean) => void;
}): { choice: StageButton | null; hid: StageButton | null } {
  const offered = isPcRemote && padKinds && playStationPad;
  const { supported, connected, name, connect, disconnect } = dualSense;
  const useful = isPlayStationRemote || (offered && asPlayStation);
  return {
    choice: offered
      ? {
          label: asPlayStation ? 'Controller: PlayStation' : 'Controller: Xbox',
          title:
            'What the PC takes your controller for. Xbox works in every game, PlayStation shows its own buttons in games that know them',
          on: asPlayStation,
          press: toggleAsPlayStation,
        }
      : null,
    hid:
      supported && (useful || connected)
        ? {
            label: connected
              ? `${name ?? 'DualSense'} HID ✓`
              : 'Connect DualSense for full features',
            title: isPcRemote
              ? 'Use Chrome WebHID for the motion, touchpad and light of a DualSense, in PC games that know them'
              : 'Use Chrome WebHID for the motion, touchpad, light and adaptive triggers of a DualSense',
            on: connected,
            press: () => {
              if (connected) {
                void disconnect();
                return;
              }
              connect()
                .then((ok) => {
                  if (ok)
                    say(
                      isPcRemote
                        ? 'DualSense connected: motion, touchpad and light on.'
                        : 'DualSense connected: motion, touchpad, light and adaptive triggers on.',
                    );
                })
                .catch((err: unknown) =>
                  say(
                    err instanceof Error ? err.message : 'Could not open DualSense over WebHID.',
                    true,
                  ),
                );
            },
          }
        : null,
  };
}
