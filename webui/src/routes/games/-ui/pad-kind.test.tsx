/**
 * What a PC takes a controller for (pad-kind.ts): an Xbox one unless a
 * PlayStation controller's owner picked otherwise, told in every input packet,
 * so it can change while a game runs.
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { keepDualSense } from './dualsense-webhid';
import { isPlayStationPad, padKind, padKindNow } from './pad-kind';
import { streamAsk } from './stream-ask';
import { encodeBinaryInputPacketV2 } from './use-games-webrtc';
import { stagePads, useAsPlayStation } from './use-stage-pads';

const DUALSENSE = 'DualSense Wireless Controller (STANDARD GAMEPAD Vendor: 054c Product: 0ce6)';
const XBOX = 'Xbox 360 Controller (XInput STANDARD GAMEPAD)';
const connected = (...ids: string[]) =>
  vi.stubGlobal('navigator', {
    userAgent: 'test',
    getGamepads: () => ids.map((id, index) => ({ id, index, connected: true })),
    hid: {},
  });

beforeEach(() => localStorage.clear());
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('which kind it is', () => {
  it('knows a PlayStation controller by the name every browser gives it', () => {
    for (const id of [
      DUALSENSE,
      '054c-0ce6-DualSense Wireless Controller', // Firefox
      'Wireless Controller (STANDARD GAMEPAD Vendor: 054c Product: 09cc)', // DualShock 4
    ])
      expect(isPlayStationPad({ id })).toBe(true);
    for (const id of [XBOX, 'Pro Controller (STANDARD GAMEPAD Vendor: 057e Product: 2009)'])
      expect(isPlayStationPad({ id })).toBe(false);
    expect(isPlayStationPad(null)).toBe(false);
  });

  it('is an Xbox one until its owner says otherwise, and always for any other', () => {
    expect(padKind({ id: DUALSENSE }, false, true)).toBe(0);
    expect(padKind({ id: DUALSENSE }, true)).toBe(1);
    expect(padKind({ id: DUALSENSE }, true, true)).toBe(3);
    expect(padKind({ id: XBOX }, true, true)).toBe(0);
  });

  it('goes in the byte an older bridge never looks at', () => {
    const plain = new Uint8Array(encodeBinaryInputPacketV2(2, 1, [0, 0, 0, 0], 7, 1, 0, 0));
    const ps = new Uint8Array(encodeBinaryInputPacketV2(2, 1, [0, 0, 0, 0], 7, 1, 0, 0, 3));
    expect(plain[3]).toBe(0);
    expect(ps[3]).toBe(3);
    ps[3] = 0;
    expect(ps).toEqual(plain);
  });
});

function Buttons(props: Partial<Parameters<typeof stagePads>[0]>) {
  const [on, toggle] = useAsPlayStation();
  const { choice, hid } = stagePads({
    isPlayStationRemote: false,
    isPcRemote: true,
    padKinds: true,
    playStationPad: true,
    asPlayStation: on,
    toggleAsPlayStation: toggle,
    dualSense: {
      supported: true,
      connected: false,
      name: null,
      connect: async () => true,
      disconnect: async () => {},
    },
    say: () => {},
    ...props,
  });
  return (
    <>
      {choice ? <button onClick={choice.press}>{choice.label}</button> : null}
      {hid ? <button onClick={hid.press}>{hid.label}</button> : null}
    </>
  );
}
const buttons = () => screen.queryAllByRole('button').map((b) => b.textContent);

describe('the choice', () => {
  it('is offered for a PC that can be told, to somebody who holds one', () => {
    render(<Buttons />);
    expect(buttons()).toEqual(['Controller: Xbox']);
    cleanup();
    for (const no of [{ padKinds: false }, { playStationPad: false }, { isPcRemote: false }]) {
      render(<Buttons {...no} />);
      expect(buttons()).toEqual([]);
      cleanup();
    }
    // a console has nothing to choose, and the whole DualSense
    render(<Buttons isPcRemote={false} isPlayStationRemote padKinds={false} />);
    expect(buttons()).toEqual(['Connect DualSense for full features']);
  });

  it('is remembered, and the next stream starts with it', () => {
    connected(DUALSENSE);
    expect(streamAsk({ hevc: true, pc: true }).pad_kind).toBeUndefined();
    render(<Buttons />);
    fireEvent.click(screen.getByRole('button', { name: 'Controller: Xbox' }));
    expect(buttons()).toEqual(['Controller: PlayStation', 'Connect DualSense for full features']);
    cleanup();
    render(<Buttons />);
    expect(buttons()[0]).toBe('Controller: PlayStation');
    expect(streamAsk({ hevc: true, pc: true }).pad_kind).toBe(1);
    expect(streamAsk({ hevc: true, pc: false }).pad_kind).toBeUndefined();
    // one this browser connects to by itself has its motion from the start
    keepDualSense(true);
    expect(streamAsk({ hevc: true, pc: true }).pad_kind).toBe(3);
    connected(XBOX);
    expect(padKindNow()).toBe(0);
    connected();
    expect(padKindNow()).toBe(0);
  });
});
