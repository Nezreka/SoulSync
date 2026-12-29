import { afterEach, expect, it, vi } from 'vitest';

import { pollControllers } from './gamepad-sampling';

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it('samples on refresh, coalesces the immediate timer and stops both on reconnect', () => {
  vi.useFakeTimers();
  let tick: FrameRequestCallback | undefined;
  vi.stubGlobal('requestAnimationFrame', (fn: FrameRequestCallback) => {
    tick = fn;
    return 9;
  });
  const cancel = vi.fn();
  vi.stubGlobal('cancelAnimationFrame', cancel);
  const read = vi.fn();
  let connected = false;
  const stop = pollControllers(read, () => connected);
  tick?.(0);
  expect(read).not.toHaveBeenCalled();
  vi.advanceTimersByTime(4);
  expect(read).toHaveBeenCalledTimes(1);
  connected = true;
  const now = vi.spyOn(performance, 'now').mockReturnValue(7.5);
  tick?.(7.5);
  expect(read).toHaveBeenCalledTimes(2);
  now.mockReturnValue(8);
  vi.advanceTimersByTime(4);
  expect(read).toHaveBeenCalledTimes(2);
  now.mockReturnValue(12);
  vi.advanceTimersByTime(4);
  expect(read).toHaveBeenCalledTimes(3);
  stop();
  tick?.(8);
  vi.advanceTimersByTime(20);
  expect(read).toHaveBeenCalledTimes(3);
  expect(cancel).toHaveBeenCalledWith(9);
});
