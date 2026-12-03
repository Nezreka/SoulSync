import { act, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { REST_AFTER_MS, useScreenSaver, useWakeLock } from './music-view';

afterEach(() => {
  vi.useRealTimers();
  delete (navigator as { wakeLock?: unknown }).wakeLock;
});

describe('the screen saver', () => {
  it('rests after a quiet while as music plays, and any input wakes it', () => {
    vi.useFakeTimers();
    const { result, rerender } = renderHook(({ on }) => useScreenSaver(on), {
      initialProps: { on: true },
    });
    expect(result.current).toBe(false);
    act(() => vi.advanceTimersByTime(REST_AFTER_MS + 10));
    expect(result.current).toBe(true);
    act(() => {
      window.dispatchEvent(new Event('pointermove'));
    });
    expect(result.current).toBe(false);
    // paused: it never rests
    rerender({ on: false });
    act(() => vi.advanceTimersByTime(REST_AFTER_MS * 2));
    expect(result.current).toBe(false);
  });
});

describe('the wake lock', () => {
  it('holds the screen on while playing and lets go on pause', async () => {
    const release = vi.fn(async () => undefined);
    const request = vi.fn(async () => ({ release }));
    Object.defineProperty(navigator, 'wakeLock', { value: { request }, configurable: true });
    const { rerender } = renderHook(({ on }) => useWakeLock(on), { initialProps: { on: true } });
    await act(async () => undefined);
    expect(request).toHaveBeenCalledWith('screen');
    rerender({ on: false });
    await act(async () => undefined);
    expect(release).toHaveBeenCalledOnce();
  });

  it('a browser without one is fine', () => {
    expect(() => renderHook(() => useWakeLock(true))).not.toThrow();
  });
});
