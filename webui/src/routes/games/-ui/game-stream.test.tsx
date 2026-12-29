import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { createRef } from 'react';
import { afterEach, expect, it, vi } from 'vitest';

import { catchUpGameStream, GameStream } from './game-stream';

const mock = vi.hoisted(() => ({
  load: vi.fn(),
  destroy: vi.fn(),
  on: vi.fn(),
  join: vi.fn(),
  signal: vi.fn(),
  leave: vi.fn(async () => {}),
}));
vi.mock('../-games.api', () => ({
  joinGameWatch: mock.join,
  signalGameWatcher: mock.signal,
  leaveGameWatch: mock.leave,
}));
vi.mock('hls.js', () => ({
  default: class {
    static isSupported = () => true;
    static Events = { ERROR: 'error' };
    on = mock.on;
    attachMedia() {}
    loadSource = mock.load;
    destroy = mock.destroy;
  },
}));
function mount() {
  mock.join.mockResolvedValue({ hls_url: '/stream.m3u8' });
  return render(
    <GameStream
      sessionId="one"
      videoRef={createRef()}
      videoClass=""
      placeholderClass=""
      buttonClass=""
    />,
  );
}
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

it('skips stale footage on both PCs but leaves paused and near-live viewers alone', () => {
  const video = document.createElement('video');
  Object.defineProperty(video, 'buffered', {
    value: { length: 1, start: () => 0, end: () => 12 },
  });
  video.currentTime = 2;
  catchUpGameStream(video);
  expect(video.currentTime).toBe(2);
  Object.defineProperty(video, 'paused', { value: false });
  for (const time of [2, 4]) {
    video.currentTime = time;
    catchUpGameStream(video);
    expect(video.currentTime).toBe(10);
  }
  video.currentTime = 9;
  catchUpGameStream(video);
  expect(video.currentTime).toBe(9);
});

it('loads bundled HLS without a global and offers manual play when autoplay is blocked', async () => {
  const play = vi
    .spyOn(HTMLMediaElement.prototype, 'play')
    .mockResolvedValue(undefined)
    .mockRejectedValueOnce(new DOMException('Blocked', 'NotAllowedError'));
  const view = mount();
  fireEvent.click(await screen.findByRole('button', { name: 'Play live game' }));
  expect(mock.load).toHaveBeenCalledWith(expect.stringContaining('/stream.m3u8'));
  expect(play).toHaveBeenCalledTimes(2);
  view.unmount();
  expect(mock.destroy).toHaveBeenCalled();
});

it('leaves after it joined, however quickly the page is left', async () => {
  const view = mount();
  let joined = (_: unknown) => {};
  mock.join.mockReset().mockReturnValue(new Promise((resolve) => (joined = resolve)));
  mock.leave.mockClear();
  view.unmount(); // the first one's, already answered
  await waitFor(() => expect(mock.leave).toHaveBeenCalledTimes(1));

  render(
    <GameStream
      sessionId="one"
      videoRef={createRef()}
      videoClass=""
      placeholderClass=""
      buttonClass=""
    />,
  ).unmount();
  await act(async () => {});
  // the server would get this one first, and keep a viewer who isn't there
  expect(mock.leave).toHaveBeenCalledTimes(1);
  joined({ hls_url: '/stream.m3u8' });
  await waitFor(() => expect(mock.leave).toHaveBeenCalledTimes(2));
});

it('shows a denied playlist and retries with a new player', async () => {
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
  mount();
  await waitFor(() => expect(mock.on).toHaveBeenCalled());
  await act(() => mock.on.mock.calls[0][1]('error', { fatal: true, response: { code: 403 } }));
  expect(screen.getByText(/access to this stream was denied/i)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  await waitFor(() => expect(mock.load).toHaveBeenCalledTimes(2));
});

it('comes back by itself a few times before it asks for a hand', async () => {
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
  mount();
  await waitFor(() => expect(mock.on).toHaveBeenCalled());
  vi.useFakeTimers();
  try {
    const lose = () =>
      act(() => mock.on.mock.lastCall![1]('error', { fatal: true, details: 'levelLoadError' }));
    for (const [n, wait] of [1000, 2000, 4000].entries()) {
      await lose();
      expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
      await act(() => vi.advanceTimersByTimeAsync(wait - 1));
      expect(mock.load).toHaveBeenCalledTimes(n + 1);
      await act(() => vi.advanceTimersByTimeAsync(1));
      expect(mock.load).toHaveBeenCalledTimes(n + 2);
    }
    await lose();
    expect(screen.getByText('The stream was lost. The game may have ended.')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeTruthy();
  } finally {
    vi.useRealTimers();
  }
});

it('negotiates only receive tracks and switches to HLS on peer failure', async () => {
  const add = vi.fn();
  const close = vi.fn();
  const remote = vi.fn();
  let fail = () => {};
  vi.stubGlobal('MediaStream', class {});
  vi.stubGlobal(
    'RTCPeerConnection',
    class {
      iceGatheringState = 'complete';
      localDescription = { sdp: 'gathered' };
      connectionState = 'new';
      onconnectionstatechange = () => {};
      constructor() {
        fail = () => {
          this.connectionState = 'failed';
          this.onconnectionstatechange();
        };
      }
      addTransceiver = add;
      createOffer = async () => ({});
      setLocalDescription = async () => {};
      setRemoteDescription = remote;
      close = close;
    },
  );
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
  mock.signal.mockResolvedValue({ ok: true, sdp: 'answer' });
  mock.join.mockResolvedValueOnce({ watch_ice: [], hls_url: '/stream.m3u8' });
  mount();
  await waitFor(() => expect(remote).toHaveBeenCalled());
  expect(add.mock.calls).toEqual([
    ['video', { direction: 'recvonly' }],
    ['audio', { direction: 'recvonly' }],
  ]);
  expect(mock.signal).toHaveBeenCalledWith('one', expect.any(String), 'offer', 'gathered');
  expect(mock.load).not.toHaveBeenCalled();
  act(fail);
  await waitFor(() => expect(mock.load).toHaveBeenCalled());
  expect(close).toHaveBeenCalledOnce();
  expect(mock.signal).toHaveBeenCalledWith('one', expect.any(String), 'close');
});

it('starts during gathering, delivers late relay candidates and retries a missed renewal', async () => {
  vi.useFakeTimers();
  try {
    const rx = { jitterBufferTarget: 100 };
    Object.defineProperty(rx, 'playoutDelayHint', {
      set: () => {
        throw new Error('unsupported');
      },
    });
    let candidate = () => {};
    vi.stubGlobal('MediaStream', class {});
    vi.stubGlobal(
      'RTCPeerConnection',
      class {
        iceGatheringState = 'gathering';
        localDescription = { sdp: 'early' };
        onicecandidate?: (event: object) => void;
        constructor() {
          candidate = () =>
            this.onicecandidate?.({ candidate: { candidate: 'relay candidate', sdpMid: 'v' } });
        }
        addTransceiver = () => ({ receiver: rx });
        createOffer = async () => ({ sdp: 'initial' });
        setLocalDescription = async () => {};
        setRemoteDescription = async () => {};
        close() {}
      },
    );
    let accept = () => {};
    mock.signal.mockResolvedValue({ ok: true });
    mock.signal.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          accept = () => resolve({ ok: true, sdp: 'answer' });
        }),
    );
    mock.join.mockResolvedValueOnce({ watch_ice: [], hls_url: '/stream.m3u8' });
    const view = mount();
    const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
    await pass(1);
    expect(rx.jitterBufferTarget).toBe(0);
    expect(mock.signal).toHaveBeenCalledWith('one', expect.any(String), 'offer', 'early');
    candidate();
    expect(mock.signal).toHaveBeenCalledTimes(1);
    accept();
    await pass(1);
    expect(mock.signal).toHaveBeenCalledWith('one', expect.any(String), 'ice', undefined, {
      candidate: 'relay candidate',
      sdpMid: 'v',
    });
    fireEvent.playing(view.container.querySelector('video')!);
    mock.signal.mockRejectedValueOnce(new Error('wifi interruption'));
    await pass(11600);
    expect(mock.signal.mock.calls.filter((args) => args[2] === 'renew')).toHaveLength(2);
    expect(mock.load).not.toHaveBeenCalled();
    view.unmount();
    const count = mock.signal.mock.calls.length;
    candidate();
    await pass(30000);
    expect(mock.signal).toHaveBeenCalledTimes(count);
  } finally {
    vi.useRealTimers();
  }
});
