/**
 * The player's connection (use-games-webrtc.ts): a lost one is made again by
 * itself, one the server closed isn't fought over, and the input says how far
 * a trigger is pulled only to a host that reads it.
 */
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useRef } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { easedWords } from './stream-stats';
import { useGamesWebRtc } from './use-games-webrtc';

const api = vi.hoisted(() => ({ config: vi.fn(), offer: vi.fn(), telemetry: vi.fn() }));
vi.mock('../-games.api', () => ({
  fetchGameWebRtcConfig: api.config,
  sendGameWebRtcOffer: api.offer,
  sendGameWebRtcIce: async () => ({ ok: true }),
  postGameTelemetry: api.telemetry,
  isRemoteGameSession: (id: string) => id.startsWith('remote-'),
}));

class Channel {
  readyState = 'open';
  onclose?: () => void;
  onmessage?: (e: { data: string }) => void;
  sent: ArrayBuffer[] = [];
  said: { type: string; log?: { n: number }[] }[] = [];
  send(d: ArrayBuffer | string) {
    if (typeof d === 'string') this.said.push(JSON.parse(d));
    else this.sent.push(d);
  }
  close() {}
}
class Peer {
  static all: Peer[] = [];
  channel = new Channel();
  iceConnectionState = 'new';
  closed = false;
  ontrack?: (e: object) => void;
  local?: { sdp: string };
  private heard: Record<string, () => void> = {};
  constructor() {
    Peer.all.push(this);
  }
  addTransceiver = () => ({ receiver: {} });
  addEventListener(name: string, fn: () => void) {
    this.heard[name] = fn;
  }
  createDataChannel = () => this.channel;
  createOffer = async () => ({ type: 'offer', sdp: 'a=rtpmap:111 opus/48000/2\r\n' });
  setLocalDescription = async (d: { sdp: string }) => void (this.local = d);
  setRemoteDescription = async () => {};
  getStats = async () => new Map();
  close() {
    this.closed = true;
  }
  ice(state: string) {
    this.iceConnectionState = state;
    this.heard.iceconnectionstatechange?.();
  }
  /** a picture arrives and is shown */
  show() {
    this.ice('connected');
    this.ontrack?.({ receiver: {}, track: { kind: 'video' } });
    shown.splice(0).forEach((fn) => fn(0, {}));
  }
}
const shown: Array<(now: number, meta: object) => void> = [];

const hungUp = vi.fn(async () => true);

function Page({
  id = 'one',
  asPlayStation,
  wholeDualSense,
}: {
  id?: string;
  asPlayStation?: boolean;
  wholeDualSense?: boolean;
}) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const s = useGamesWebRtc({
    sessionId: id,
    handoffEpoch: 1,
    videoRef,
    onHungUp: hungUp,
    takeSeat: async () => 2,
    asPlayStation,
    wholeDualSense,
  });
  return (
    <>
      <video ref={videoRef} />
      <output>{`${s.streamState}|${s.statusMessage ?? ''}`}</output>
      <p data-testid="rates">
        {s.liveTelemetry?.submittedFps}/{s.liveTelemetry?.callbackFps}
      </p>
      <p data-testid="dualsense">{s.dualSenseConnected ? s.dualSenseName : 'none'}</p>
      <p data-testid="missed">{s.rumbleMissed ? 'yes' : 'no'}</p>
      <button onClick={() => void s.connectDualSense()}>connect</button>
      <button onClick={() => void s.disconnectDualSense()}>disconnect</button>
      <p data-testid="eased">{s.eased ? easedWords(s.eased) : ''}</p>
      {s.retry ? <button onClick={s.retry.run}>{s.retry.label}</button> : null}
      <button onClick={() => s.sendKey({ type: 'key', vk: 87, down: true, mods: 0 })}>W</button>
    </>
  );
}
const says = () => screen.getByRole('status').textContent;
const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
const last = () => Peer.all.at(-1)!;

beforeEach(() => {
  vi.useFakeTimers();
  Peer.all = [];
  shown.length = 0;
  api.config.mockResolvedValue({
    native_host: true,
    ice_servers: [],
    webrtc: { data_channel: { label: 'input' } },
  });
  api.offer.mockResolvedValue({ ok: true, sdp: 'v=0', type: 'answer', input_version: 2 });
  api.telemetry.mockResolvedValue({ telemetry: {} });
  vi.stubGlobal('RTCPeerConnection', Peer);
  vi.stubGlobal(
    'MediaStream',
    class {
      private tracks: object[] = [];
      addTrack = (t: object) => void this.tracks.push(t);
      getVideoTracks = () => this.tracks;
    },
  );
  Object.defineProperty(HTMLMediaElement.prototype, 'srcObject', {
    configurable: true,
    writable: true,
    value: null,
  });
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
  Object.assign(HTMLVideoElement.prototype, {
    requestVideoFrameCallback: (fn: (now: number, meta: object) => void) => shown.push(fn),
    cancelVideoFrameCallback: () => {},
  });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

async function playing(id?: string) {
  render(<Page id={id} />);
  await pass(1);
  act(() => last().show());
  expect(says()).toBe('live|');
}

it.each([
  ['one', 4, 52],
  ['remote-pc', 4, 52],
  ['remote-ps5', 4, 52],
  ['one', 3, 26],
] as const)('negotiates tap recovery for %s with host version %i', async (id, version, size) => {
  api.offer.mockResolvedValue({ ok: true, sdp: 'v=0', type: 'answer', input_version: version });
  await playing(id);
  await pass(10);
  const sent = last().channel.sent;
  fireEvent.keyDown(window, { code: 'KeyZ' });
  fireEvent.keyUp(window, { code: 'KeyZ' });
  const release = new DataView(sent.at(-1)!);
  expect(release.getUint32(4, true)).toBe(0);
  expect(release.byteLength).toBe(size);
  if (version === 4) {
    expect(release.getUint32(30, true)).toBe(1);
    expect(release.getUint32(42, true)).toBe(release.getUint32(16, true) - 1);
  }
});

it('reports two compositor submissions per browser callback without changing the stream', async () => {
  await playing('remote-pc');
  act(() => {
    for (let i = 0; i <= 60; i++) {
      const at = (i * 1000) / 60;
      shown
        .splice(0)
        .forEach((fn) => fn(at, { expectedDisplayTime: at, presentedFrames: 2 * i + 1 }));
    }
  });
  await pass(1100);
  expect(screen.getByTestId('rates').textContent).toBe('120/60');
  expect(Peer.all).toHaveLength(1);
});

it('requests one refresh and then reconnects for a persistent live decoder stall', async () => {
  await playing('remote-pc');
  const peer = last();
  const video = document.querySelector('video')!;
  Object.defineProperty(video, 'paused', { configurable: true, value: false });
  let bytes = 100;
  peer.getStats = async () =>
    new Map([
      [
        'video',
        { type: 'inbound-rtp', kind: 'video', bytesReceived: (bytes += 100), framesDecoded: 1 },
      ],
    ]);
  await pass(3200);
  expect(peer.channel.said.filter((m) => m.type === 'video_refresh')).toHaveLength(1);
  expect(peer.closed).toBe(false);
  await pass(3000);
  expect(peer.closed).toBe(true);
  expect(Peer.all).toHaveLength(2);
});

it.each(['one', 'remote-pc', 'remote-ps5'])(
  'checks host progress before recovering a silent %s video track',
  async (id) => {
    await playing(id);
    const peer = last();
    Object.defineProperty(document.querySelector('video')!, 'paused', {
      configurable: true,
      value: false,
    });
    peer.getStats = async () =>
      new Map([
        ['video', { type: 'inbound-rtp', kind: 'video', bytesReceived: 100, framesDecoded: 1 }],
      ]);
    await pass(3200);
    expect(peer.channel.said).toContainEqual(
      expect.objectContaining({ type: 'net', probe_video: true }),
    );
    for (const frames of [100, 100, 99, 100, 100, 100, 100, 160, 220, 280, 340, 400]) {
      peer.channel.onmessage?.({ data: JSON.stringify({ type: 'video_progress', frames }) });
      await pass(1000);
      if (frames <= 100)
        expect(peer.channel.said.some((m) => m.type === 'video_refresh')).toBe(false);
      if (frames < 400) expect(peer.closed).toBe(false);
    }
    expect(peer.channel.said.filter((m) => m.type === 'video_refresh')).toHaveLength(1);
    expect(peer.closed).toBe(true);
  },
);

it('makes a lost connection again by itself, with the last picture up', async () => {
  await playing();
  const video = document.querySelector('video')!;
  const picture = video.srcObject;
  expect(last().local?.sdp).toContain('stereo=1');
  act(() => last().ice('disconnected'));
  await pass(1000);
  expect(says()).toBe('live|'); // it may still come back
  await pass(1600);
  expect(says()).toBe('reconnecting|');
  expect(video.srcObject).toBe(picture);
  await pass(1);
  expect(Peer.all).toHaveLength(2);
  expect(Peer.all[0].closed).toBe(true);
  act(() => last().show());
  expect(says()).toBe('live|');
  // and what the old one still says changes nothing
  act(() => Peer.all[0].ice('failed'));
  await pass(20_000);
  expect(says()).toBe('live|');
  expect(Peer.all).toHaveLength(2);
});

it('leaves one that comes back alone', async () => {
  await playing();
  act(() => last().ice('disconnected'));
  await pass(1500);
  act(() => last().ice('connected'));
  await pass(20_000);
  expect(says()).toBe('live|');
  expect(Peer.all).toHaveLength(1);
});

it('keeps trying while the server is away, stops in the end, and tries again when asked', async () => {
  await playing();
  api.config.mockRejectedValue(new TypeError('Failed to fetch'));
  act(() => last().ice('failed'));
  await pass(60_000);
  expect(says()).toBe('reconnecting|');
  await pass(60_000);
  expect(says()).toBe("error|The connection was lost and didn't come back.");
  const tries = api.config.mock.calls.length;
  await pass(60_000);
  expect(api.config.mock.calls.length).toBe(tries);
  api.config.mockResolvedValue({
    native_host: true,
    ice_servers: [],
    webrtc: { data_channel: { label: 'input' } },
  });
  act(() => screen.getByRole('button', { name: 'Try again' }).click());
  await pass(1);
  act(() => last().show());
  expect(says()).toBe('live|');
});

it('goes at once when the network is back', async () => {
  await playing();
  api.config.mockRejectedValue(new TypeError('Failed to fetch'));
  act(() => last().ice('failed'));
  await pass(12_000); // waiting for the next try
  const tries = api.config.mock.calls.length;
  act(() => void window.dispatchEvent(new Event('online')));
  await pass(1);
  expect(api.config.mock.calls.length).toBe(tries + 1);
});

it("believes a server that says the game is over, or someone else's", async () => {
  await playing();
  api.config.mockRejectedValue(
    Object.assign(new Error('Game session not found.'), { response: { status: 404 } }),
  );
  act(() => last().ice('failed'));
  await pass(5);
  expect(says()).toBe('error|Game session not found.');
  await pass(60_000);
  expect(api.config).toHaveBeenCalledTimes(2);
});

it.each(['connected', 'completed', 'disconnected', 'failed'])(
  'ignores late %s after the server closes input',
  async (state) => {
    await playing();
    act(() => last().channel.onclose?.());
    act(() => last().ice(state));
    await pass(4500);
    expect(says()).toMatch(/^error\|This stream was closed/);
    expect(Peer.all).toHaveLength(1);
  },
);

it("doesn't fight another screen for the game", async () => {
  await playing();
  act(() => last().channel.onclose?.());
  // a server that's restarting is only there for a moment to say so
  expect(hungUp).toHaveBeenCalledTimes(1);
  // and a game that closed itself was still on its way out
  await pass(500);
  expect(hungUp).toHaveBeenCalledTimes(2);
  await pass(4500);
  expect(says()).toMatch(/^error\|This stream was closed/);
  await pass(60_000);
  expect(Peer.all).toHaveLength(1);
  act(() => screen.getByRole('button', { name: 'Try again' }).click());
  await pass(1);
  expect(Peer.all).toHaveLength(2);
});

it('waits for a server that went away, and hears why', async () => {
  // "The game may be open on another screen.", while SoulSync was restarting
  await playing();
  hungUp.mockResolvedValueOnce(false);
  api.config.mockRejectedValue(new TypeError('Failed to fetch'));
  act(() => last().channel.onclose?.());
  await pass(20_000);
  expect(says()).toBe('reconnecting|');
  api.config.mockResolvedValue({
    native_host: false,
    unavailable_reason: 'SoulSync was restarted while you were playing.',
  });
  await pass(15_000);
  expect(says()).toBe('simulator|SoulSync was restarted while you were playing.');
});

it.each([
  ['one', 2, 0x02, 26],
  ['one', undefined, 0x01, 24], // a host from before
  ['remote-1', undefined, 0x02, 26],
])('%s with a host that says %s gets packet %i', async (id, version, kind, size) => {
  api.offer.mockResolvedValue({ ok: true, sdp: 'v=0', type: 'answer', input_version: version });
  await playing(id);
  await pass(100);
  const packet = last().channel.sent.at(-1)!;
  expect([new Uint8Array(packet)[1], packet.byteLength]).toEqual([kind, size]);
});

it('says for a moment that a PC’s picture got smaller, and says it once', async () => {
  await playing('remote-pc');
  const told = () => screen.getByTestId('eased').textContent;
  const hear = (msg: object) =>
    act(() => last().channel.onmessage?.({ data: JSON.stringify({ type: 'eased', ...msg }) }));
  hear({ n: 1, was: 2160, height: 1080, kbps: 12000 });
  expect(told()).toBe('Slow network: picture lowered to 1080p');
  // the picture stood still meanwhile: that's no reason to connect again
  expect(says()).toBe('live|');
  expect(Peer.all).toHaveLength(1);
  await pass(5000);
  hear({ n: 1, was: 2160, height: 1080, kbps: 12000 });
  await pass(2500);
  expect(told()).toBe('');
  hear({ n: 1, was: 2160, height: 1080, kbps: 12000 });
  expect(told()).toBe('');
  // the next one is news, also where only its bitrate went down
  hear({ n: 2, was: 1080, height: 1080, kbps: 8000 });
  expect(told()).toBe('Slow network: picture quality lowered');
});

it('asks for a PC’s surround sound in the words the server gives for it', async () => {
  vi.stubGlobal(
    'RTCPeerConnection',
    class extends Peer {
      override createOffer = async () => ({
        type: 'offer',
        sdp: 'm=audio 9 X 111\r\na=rtpmap:111 opus/48000/2\r\n',
      });
    },
  );
  api.config.mockResolvedValue({
    native_host: true,
    ice_servers: [],
    sound: { channels: 6, streams: 4, coupled: 2, mapping: [0, 1, 4, 5, 2, 3] },
    webrtc: { data_channel: { label: 'input' } },
  });
  render(<Page id="remote-1" />);
  await pass(1);
  expect(api.offer.mock.calls.at(-1)?.[1]).toContain('multiopus/48000/6');
});

it.each([
  ['a bridge that knows players', 2, [1, 2]],
  ['one from before', undefined, [1]], // it took them all for the first, and they fought
])('two controllers on a PC stream, %s', async (_name, version, slots) => {
  api.offer.mockResolvedValue({ ok: true, sdp: 'v=0', type: 'answer', input_version: version });
  const pad = (index: number) => ({
    index,
    id: `pad ${index}`,
    connected: true,
    mapping: 'standard',
    axes: [0, 0, 0, 0],
    buttons: Array.from({ length: 17 }, () => ({ pressed: false, value: 0 })),
  });
  const pads = [pad(0), pad(1)];
  vi.stubGlobal('navigator', { userAgent: '', getGamepads: () => pads });
  await playing('remote-1');
  for (const p of pads) {
    p.buttons[0] = { pressed: true, value: 1 };
    await pass(100);
  }
  await pass(200);
  const sent = last().channel.sent as ArrayBuffer[];
  expect([...new Set(sent.map((b) => new Uint8Array(b)[2]))].sort((a, b) => a - b)).toEqual(slots);
});

it('tells a PC what each controller is, and one that left lets go as what it was', async () => {
  const pad = (index: number, id: string) => ({
    index,
    id,
    connected: true,
    mapping: 'standard',
    axes: [0, 0, 0, 0],
    buttons: Array.from({ length: 17 }, () => ({ pressed: false, value: 0 })),
  });
  const pads: Array<ReturnType<typeof pad> | null> = [
    pad(0, 'Xbox 360 Controller (XInput STANDARD GAMEPAD)'),
    pad(1, 'DualSense Wireless Controller (STANDARD GAMEPAD Vendor: 054c Product: 0ce6)'),
  ];
  vi.stubGlobal('navigator', { userAgent: '', getGamepads: () => pads });
  const page = render(<Page id="remote-1" />);
  await pass(1);
  act(() => last().show());
  for (const p of pads) {
    p!.buttons[0] = { pressed: true, value: 1 };
    await pass(100);
  }
  await pass(200);
  /** slot and kind of what was sent since the last look */
  const told = () => [
    ...new Set(
      last()
        .channel.sent.splice(0)
        .map((b) => new Uint8Array(b))
        .map((b) => `${b[2]}:${b[3]}`),
    ),
  ];
  expect(told().toSorted()).toEqual(['1:0', '2:0']); // nobody asked for anything else
  page.rerender(<Page id="remote-1" asPlayStation />);
  await pass(20); // sooner than the next heartbeat: it's news
  expect(told()).toEqual(['2:1']);
  pads[1] = null;
  await pass(200);
  expect(told().toSorted()).toEqual(['1:0', '2:1']);
});

/** a DualSense on a cable, as WebHID has it */
function dualSense() {
  type Hear = (ev: { reportId: number; data: DataView }) => void;
  const it = {
    wrote: [] as number[][],
    hear: undefined as Hear | undefined,
    plug: {} as Record<string, () => void>,
    there: true,
    device: {
      opened: false,
      productName: 'DualSense',
      vendorId: 0x054c,
      productId: 0x0ce6,
      open: async () => void (it.device.opened = true),
      close: async () => void (it.device.opened = false),
      sendReport: async (_: number, data: Uint8Array) => void it.wrote.push([...data]),
      addEventListener: (_: string, fn: Hear) => void (it.hear = fn),
      removeEventListener: () => {
        it.hear = undefined;
      },
    },
    hid: {
      requestDevice: vi.fn(async () => [it.device]),
      getDevices: async () => (it.there ? [it.device] : []),
      addEventListener: (name: string, fn: () => void) => void (it.plug[name] = fn),
      removeEventListener: (name: string) => void delete it.plug[name],
    },
  };
  localStorage.clear();
  return it;
}
const has = () => screen.getByTestId('dualsense').textContent;

it('has the whole DualSense: fingers out, its light in, and again by itself the next time', async () => {
  api.offer.mockResolvedValue({ ok: true, sdp: 'v=0', type: 'answer', input_version: 3 });
  const ds = dualSense();
  const { wrote, device, plug, hid } = ds;
  vi.stubGlobal('navigator', { userAgent: '', hid });

  const first = render(<Page id="remote-1" wholeDualSense />);
  await pass(1);
  act(() => last().show());
  expect(has()).toBe('none'); // nobody connected it here before
  fireEvent.click(screen.getByText('connect'));
  await pass(1);
  expect(has()).toBe('DualSense');

  const bytes = new Uint8Array(63);
  bytes.set([5, 10, 0, 0, 0x80], 32);
  act(() => ds.hear?.({ reportId: 1, data: new DataView(bytes.buffer) }));
  const fingers = last().channel.said.filter((m) => m.type === 'presses');
  expect(fingers.at(-1)?.log).toMatchObject([{ type: 'touchpad', action: 'down', x: 10, y: 0 }]);
  act(() => last().channel.onmessage?.({ data: '{"type":"light","r":200,"g":30,"b":5}' }));
  await pass(1);
  expect(wrote.at(-1)?.slice(44)).toEqual([200, 30, 5]);
  first.unmount();
  await pass(1);
  expect(device.opened).toBe(false);

  // the next stream, one that has no use for it, and one that has
  const second = render(<Page id="remote-1" />);
  await pass(1);
  expect(has()).toBe('none');
  second.rerender(<Page id="remote-1" wholeDualSense />);
  await pass(1);
  expect(has()).toBe('DualSense');
  // its cable is out, and in again
  ds.there = device.opened = false;
  act(() => plug.disconnect());
  expect(has()).toBe('none');
  ds.there = true;
  act(() => plug.connect());
  await pass(1);
  expect(has()).toBe('DualSense');
  // somebody says no: then it stays so
  fireEvent.click(screen.getByText('disconnect'));
  await pass(1);
  act(() => plug.connect());
  await pass(1);
  expect(has()).toBe('none');
  second.unmount();
  render(<Page id="remote-1" wholeDualSense />);
  await pass(1);
  expect(has()).toBe('none');
  expect(hid.requestDevice).toHaveBeenCalledTimes(1);
});

it('shakes a DualSense the browser cannot over its own line, and any other the usual way', async () => {
  const ds = dualSense();
  const motor = vi.fn(async () => 'complete');
  const pad = (index: number, id: string, own: boolean) => ({
    index,
    id,
    connected: true,
    mapping: 'standard',
    axes: [0, 0, 0, 0],
    buttons: Array.from({ length: 17 }, () => ({ pressed: false, value: 0 })),
    vibrationActuator: own ? { playEffect: motor, reset: async () => 'complete' } : null,
  });
  const sony = 'DualSense Wireless Controller (STANDARD GAMEPAD Vendor: 054c Product: 0ce6)';
  const xbox = 'Xbox 360 Controller (XInput STANDARD GAMEPAD)';
  const pads = [pad(0, sony, false)];
  vi.stubGlobal('navigator', { userAgent: '', hid: ds.hid, getGamepads: () => pads });
  const missed = () => screen.getByTestId('missed').textContent;
  const shake = async (strong: number, slot = 1) => {
    const data = JSON.stringify({ type: 'rumble', slot, strong, weak: 0 });
    act(() => last().channel.onmessage?.({ data }));
    await pass(200); // a held strength is played again and again
  };
  /** the heavy motor's strength in what the controller was last told */
  const felt = () => ds.wrote.at(-1)?.[3];

  const first = render(<Page />); // an emulated game
  await pass(1);
  act(() => last().show());
  await shake(0);
  expect(missed()).toBe('no');
  await shake(1);
  expect([missed(), has(), felt()]).toEqual(['yes', 'none', undefined]);
  fireEvent.click(screen.getByText('connect'));
  await pass(200);
  expect([has(), felt()]).toEqual(['DualSense', 255]); // still held, so it's felt now
  await shake(0);
  expect(felt()).toBe(0);
  // that's all the game has a use for: nothing of how it's turned or touched goes out
  const bytes = new Uint8Array(63);
  bytes.set([5, 10, 0, 0, 0x80], 32);
  act(() => ds.hear?.({ reportId: 1, data: new DataView(bytes.buffer) }));
  expect(last().channel.said.filter((m) => m.type !== 'net')).toEqual([]);
  first.unmount();
  await pass(1);

  // the next game: by itself, once it rumbles
  render(<Page id="two" />);
  await pass(1);
  act(() => last().show());
  expect([missed(), has()]).toEqual(['no', 'none']);
  await shake(0.5);
  expect([has(), felt()]).toEqual(['DualSense', 128]);
  expect(ds.hid.requestDevice).toHaveBeenCalledTimes(1);

  // somebody else plays with an Xbox one: that shakes, not the one on the table
  await shake(0);
  pads[0] = pad(0, xbox, true);
  await shake(1);
  expect(motor).toHaveBeenCalled();
  expect(felt()).toBe(0);
  await shake(0);
  // and the DualSense is player 2's now
  pads.push(pad(1, sony, false));
  for (const p of pads) {
    p.buttons[0] = { pressed: true, value: 1 };
    await pass(100);
  }
  await pass(200);
  motor.mockClear();
  await shake(1, 2);
  expect(felt()).toBe(255);
  expect(motor).not.toHaveBeenCalled();
});

it('hears a DualSense over Bluetooth itself, where the browser is deaf for it', async () => {
  const ds = dualSense();
  Object.assign(ds.device, { collections: [{ outputReports: [{ reportId: 0x31 }] }] });
  localStorage.setItem('soulsync_dualsense_hid', '1');
  // the browser's stands still, with cross held as it was when the first rumble went out
  const stuck = {
    index: 0,
    id: 'DualSense Wireless Controller (STANDARD GAMEPAD Vendor: 054c Product: 0ce6)',
    connected: true,
    mapping: 'standard',
    axes: [0, 0, 0, 0],
    buttons: Array.from({ length: 18 }, (_, i) => ({ pressed: i === 0, value: i === 0 ? 1 : 0 })),
  };
  let pads: Array<typeof stuck | null> = [stuck];
  vi.stubGlobal('navigator', { userAgent: '', hid: ds.hid, getGamepads: () => pads });
  render(<Page />); // nothing rumbles in it, and it's connected all the same
  await pass(1);
  act(() => last().show());
  expect(has()).toBe('DualSense');
  /** the buttons in the last input that went out */
  const heard = () => new DataView(last().channel.sent.at(-1)!).getUint32(4, true);
  await pass(100);
  expect(heard()).toBe(1); // it says nothing in full yet: the browser's counts
  const says = (buttons: number) => {
    const report = new Uint8Array(77);
    report.set([0, 128, 128, 128, 128, 0, 0, 0, 8 | buttons]);
    ds.hear?.({ reportId: 0x31, data: new DataView(report.buffer) });
  };
  says(0x40);
  await pass(100);
  expect(heard()).toBe(1 << 8); // circle, and cross isn't stuck any more
  pads = []; // the page is new: the browser never heard a press, so it shows none
  says(0x20);
  await pass(100);
  expect(heard()).toBe(1);
  says(0);
  await pass(100);
  expect(heard()).toBe(0);
});

it.each([
  [3, 'presses'],
  [2, 'key'], // a host from before
])('a key for a host that reads input %i goes out as %s', async (version, type) => {
  api.offer.mockResolvedValue({ ok: true, sdp: 'v=0', type: 'answer', input_version: version });
  await playing();
  const keys = () => last().channel.said.filter((m) => m.type !== 'net');
  fireEvent.click(screen.getByText('W'));
  expect(keys().map((m) => m.type)).toEqual([type]);
  act(() => last().ice('failed'));
  await pass(1);
  act(() => last().show());
  expect(Peer.all).toHaveLength(2);
  await pass(5000);
  expect(keys()).toEqual([]); // what the last connection was told doesn't happen again
  fireEvent.click(screen.getByText('W'));
  expect(keys()[0].type).toBe(type);
  if (version === 3) expect(keys()[0].log?.map((p) => p.n)).toEqual([1]);
});

it("gives the game its keys, and leaves the browser's alone", async () => {
  await playing();
  const press = (init: KeyboardEventInit) => {
    const e = new KeyboardEvent('keydown', { ...init, bubbles: true, cancelable: true });
    window.dispatchEvent(e);
    return e.defaultPrevented;
  };
  expect(press({ code: 'ArrowDown' })).toBe(true); // it scrolled the page
  expect(press({ code: 'KeyW', ctrlKey: true })).toBe(false);
  expect(press({ code: 'F5' })).toBe(false);
});
