/**
 * What a PC takes a controller for (pad-kind.ts): an Xbox one unless a
 * PlayStation controller's owner picked otherwise, told in every input packet,
 * so it can change while a game runs.
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ControllerModal } from '@/routes/player/-ui/controller-modal';

import { keepDualSense, wantsDualSense } from './dualsense-webhid';
import { isPlayStationPad, padKind, padKindNow, rumblesOnlyDirectly } from './pad-kind';
import { streamAsk } from './stream-ask';
import { encodeBinaryInputPacketV2 } from './use-games-webrtc';
import { useAsPlayStation, useStagePads } from './use-stage-pads';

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

function Buttons(props: Partial<Parameters<typeof useStagePads>[0]>) {
  const [on, toggle] = useAsPlayStation();
  const { choice, hid, actions } = useStagePads({
    isPlayStationRemote: false,
    isPcRemote: true,
    padKinds: true,
    playStationPad: true,
    rumbleMissed: false,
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
      <p data-testid="fullscreen">{actions.map((a) => a.label).join(', ')}</p>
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

/** what a DualSense says of itself over Bluetooth */
const BLUETOOTH = [{ outputReports: [{ reportId: 0x31 }] }];

describe('a DualSense this browser cannot shake', () => {
  const game = { isPcRemote: false, padKinds: false, rumbleMissed: true };

  it('is any DualSense without a motor of its own, and no other controller', () => {
    const pad = (id: string, motor?: object) =>
      ({ id, connected: true, vibrationActuator: motor }) as unknown as Gamepad;
    expect(rumblesOnlyDirectly(pad(DUALSENSE))).toBe(true);
    expect(rumblesOnlyDirectly(pad('054c-0df2-DualSense Edge Wireless Controller'))).toBe(true);
    expect(rumblesOnlyDirectly(pad(DUALSENSE, { playEffect: () => {} }))).toBe(false); // on Linux
    expect(rumblesOnlyDirectly(pad(XBOX))).toBe(false);
    expect(
      rumblesOnlyDirectly(pad('Wireless Controller (STANDARD GAMEPAD Vendor: 054c Product: 09cc)')),
    ).toBe(false);
    expect(rumblesOnlyDirectly(null)).toBe(false);
  });

  it('gets the button once a game rumbles, in an emulated one and as an Xbox one on a PC', async () => {
    const say = vi.fn();
    render(<Buttons {...game} rumbleMissed={false} say={say} />);
    expect(buttons()).toEqual([]);
    cleanup();
    render(<Buttons rumbleMissed say={say} />);
    expect(buttons()).toEqual(['Controller: Xbox', 'Connect DualSense for rumble']);
    cleanup();
    render(<Buttons {...game} say={say} />);
    expect(buttons()).toEqual(['Connect DualSense for rumble']);
    expect(say).toHaveBeenCalledTimes(1); // told once, not in every game
    expect(say).toHaveBeenLastCalledWith(
      expect.stringContaining('This game rumbles'),
      false,
      expect.any(String),
    );
    fireEvent.click(screen.getByRole('button'));
    await vi.waitFor(() => expect(say).toHaveBeenLastCalledWith('DualSense connected: rumble on.'));
    // over Bluetooth it also says what that does to everything else
    const known = [{ vendorId: 0x054c, productId: 0x0ce6, collections: BLUETOOTH }];
    vi.stubGlobal('navigator', { userAgent: 'test', hid: { getDevices: async () => known } });
    fireEvent.click(screen.getByRole('button'));
    await vi.waitFor(() =>
      expect(say).toHaveBeenLastCalledWith(expect.stringMatching(/rumble on\. .*off and on/)),
    );
  });

  it('is found in fullscreen too, where the bar above the picture is not', () => {
    const say = vi.fn();
    const bar = () => screen.getByTestId('fullscreen').textContent;
    const hint = (how: string) =>
      `This game rumbles. For a DualSense, ${how} Connect DualSense for rumble once.`;
    render(<Buttons rumbleMissed say={say} />);
    expect(bar()).toBe('Controller: Xbox, Connect DualSense for rumble');
    // over a PC's picture the controls wait at the top edge
    const atTheTop = hint('move the mouse to the top edge and press');
    expect(say.mock.lastCall).toEqual([hint('press'), false, atTheTop]);
    cleanup();
    localStorage.clear();
    render(<Buttons {...game} say={say} />);
    expect(bar()).toBe('Connect DualSense for rumble');
    expect(say.mock.lastCall).toEqual([hint('press'), false, hint('move the mouse and press')]);
    cleanup();
    // connected: nothing to do there, and nothing to press by accident
    const ways = { connect: async () => true, disconnect: async () => {} };
    const dualSense = { supported: true, connected: true, name: 'DualSense', ...ways };
    render(<Buttons {...game} dualSense={dualSense} />);
    expect(buttons()).toEqual(['DualSense HID ✓']);
    expect(bar()).toBe('');
  });

  it('has nothing to say to somebody whose DualSense connects by itself', () => {
    const say = vi.fn();
    keepDualSense(true);
    render(<Buttons {...game} say={say} />);
    expect(say).not.toHaveBeenCalled();
  });

  it('says what to do when the browser would not ask', async () => {
    const say = vi.fn();
    const no = Object.assign(new Error('Must be handling a user gesture'), {
      name: 'SecurityError',
    });
    const connect = async () => Promise.reject(no);
    const dualSense = { supported: true, connected: false, name: null, connect };
    render(
      <Buttons {...game} say={say} dualSense={{ ...dualSense, disconnect: async () => {} }} />,
    );
    fireEvent.click(screen.getByRole('button'));
    await vi.waitFor(() =>
      expect(say).toHaveBeenLastCalledWith(expect.stringContaining('real click'), true),
    );
  });

  it('is set up in the controllers window too, before any game', async () => {
    const wrote: number[][] = [];
    const device = {
      opened: false,
      vendorId: 0x054c,
      productId: 0x0ce6,
      open: async () => void (device.opened = true),
      close: vi.fn(async () => void (device.opened = false)),
      sendReport: async (_: number, data: Uint8Array) => void wrote.push([data[2], data[3]]),
    };
    const hid = {
      requestDevice: vi.fn(async () => [device]),
      getDevices: async () => [] as object[],
    };
    const pad = {
      id: DUALSENSE,
      index: 0,
      connected: true,
      mapping: 'standard',
      axes: [0, 0, 0, 0],
    };
    vi.stubGlobal('navigator', {
      userAgent: 'test',
      getGamepads: () => [{ ...pad, buttons: [] }],
      hid,
    });
    render(<ControllerModal onClose={() => {}} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Connect for rumble' }));
    await screen.findByRole('button', { name: 'Test rumble' });
    expect(wrote).toEqual([
      [115, 166],
      [0, 0],
    ]);
    expect(device.opened).toBe(false);
    expect(wantsDualSense()).toBe(true);
    // a game has it open: it's shaken and stays open
    hid.getDevices = async () => [device];
    device.opened = true;
    device.close.mockClear();
    fireEvent.click(screen.getByRole('button', { name: 'Test rumble' }));
    await vi.waitFor(() => expect(wrote).toHaveLength(4));
    expect(device.close).not.toHaveBeenCalled();
    expect(hid.requestDevice).toHaveBeenCalledTimes(1);
    // on Bluetooth it's left alone: told anything, it would be dead for these pages
    Object.assign(device, { collections: BLUETOOTH });
    fireEvent.click(screen.getByRole('button', { name: 'Test rumble' }));
    await screen.findByText(/feel it in a game/);
    expect(wrote).toHaveLength(4);
  });
});
