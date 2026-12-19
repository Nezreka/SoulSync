import { afterEach, it, expect, vi } from 'vitest';

import { NETWORK_FAILED } from './use-games-webrtc';
import { videoStart } from './video-start';

function setup() {
  vi.useFakeTimers();
  const update = vi.fn();
  const stream = { getVideoTracks: vi.fn(() => [{}]) } as unknown as MediaStream;
  const startup = videoStart(stream, update);
  const video = document.createElement('video');
  const play = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(video, 'play', { value: play });
  startup.wait();
  return { startup, video, stream, update, play };
}
afterEach(() => {
  vi.useRealTimers();
});
it('waits for a presented frame, never promotes audio or a resolved play promise', async () => {
  const { startup, video, stream, update, play } = setup();
  vi.mocked(stream.getVideoTracks).mockReturnValueOnce([]);
  startup.attach(video);
  expect(play).not.toHaveBeenCalled();
  startup.attach(video);
  startup.attach(video);
  await vi.advanceTimersByTimeAsync(14000);
  expect(play).toHaveBeenCalledTimes(1);
  expect(update).not.toHaveBeenCalled();
  startup.presented();
  startup.presented();
  await vi.advanceTimersByTimeAsync(5000);
  expect(update.mock.calls).toEqual([[null]]);
});
it.each([
  [0, 0, 'No video arrived'],
  [100, 0, 'no frames decoded'],
  [100, 1, 'did not display'],
] as const)('diagnoses %i bytes and %i frames and recovers', (bytes, frames, msg) => {
  const { startup, update } = setup();
  startup.stats(bytes, frames);
  vi.advanceTimersByTime(15000);
  expect(update.mock.calls[0][0]).toContain(msg);
  startup.presented();
  expect(update).toHaveBeenLastCalledWith(null);
});
it('lets a user gesture retry autoplay without reconnecting', async () => {
  const { startup, video, update, play } = setup();
  play.mockRejectedValueOnce(new DOMException('blocked', 'NotAllowedError'));
  startup.attach(video);
  await vi.advanceTimersByTimeAsync(16000);
  expect(update.mock.calls[0][0]).toContain('blocked');
  update.mock.calls[0][1]();
  expect(play).toHaveBeenCalledTimes(2);
  startup.presented();
  expect(update).toHaveBeenLastCalledWith(null);
});
it('uses a non-paused video with dimensions on older browsers', () => {
  const { startup, video, update } = setup();
  Object.defineProperties(video, {
    requestVideoFrameCallback: { value: undefined },
    paused: { value: false },
    readyState: { value: 3 },
  });
  startup.attach(video);
  video.dispatchEvent(new Event('playing'));
  expect(update).not.toHaveBeenCalled();
  Object.defineProperty(video, 'videoWidth', { value: 240 });
  video.dispatchEvent(new Event('resize'));
  expect(update).toHaveBeenCalledWith(null);
});
it('ignores stale errors and timers without clearing the next session', async () => {
  const { startup, video, update, play } = setup();
  play.mockRejectedValueOnce(new Error());
  startup.attach(video);
  const next = {} as MediaStream;
  video.srcObject = next;
  startup.dispose();
  startup.presented();
  await vi.advanceTimersByTimeAsync(20000);
  expect(update).not.toHaveBeenCalled();
  expect(video.srcObject).toBe(next);
});
it('says the network never connected, with the server\'s fix, in place of a bare timeout (#2852)', () => {
  vi.useFakeTimers();
  const update = vi.fn();
  const stream = { getVideoTracks: vi.fn(() => [{}]) } as unknown as MediaStream;
  let reason: string | null = 'Publish a UDP port range';
  const startup = videoStart(stream, update, () => reason);
  startup.wait();
  vi.advanceTimersByTime(15000);
  expect(update.mock.calls[0][0]).toBe('Publish a UDP port range');
  // connected after all: the generic diagnosis comes back
  reason = null;
  startup.wait();
  vi.advanceTimersByTime(15000);
  expect(update.mock.calls[1][0]).toContain('No video arrived');
  // video that arrived is never blamed on the network
  startup.stats(100, 0);
  reason = 'network';
  startup.wait();
  vi.advanceTimersByTime(15000);
  expect(update.mock.calls[2][0]).toContain('no frames decoded');
});
it('falls back to plain words when the server had no hint', () => {
  expect(NETWORK_FAILED('the server fix')).toBe('the server fix');
  expect(NETWORK_FAILED(null)).toContain('Stream UDP ports');
});
