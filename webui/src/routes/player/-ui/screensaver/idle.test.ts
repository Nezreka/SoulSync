import { act, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { useIdleTimer } from './idle';

afterEach(() => {
  vi.useRealTimers();
});

describe('the idle timer', () => {
  it('fires after the quiet time, and input puts it off', () => {
    vi.useFakeTimers();
    const onIdle = vi.fn();
    renderHook(() => useIdleTimer(true, 1000, onIdle));
    act(() => vi.advanceTimersByTime(900));
    expect(onIdle).not.toHaveBeenCalled();
    act(() => {
      window.dispatchEvent(new Event('pointermove'));
    });
    act(() => vi.advanceTimersByTime(900));
    expect(onIdle).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(200));
    expect(onIdle).toHaveBeenCalledOnce();
  });

  it('never fires while inactive, or with no timeout set', () => {
    vi.useFakeTimers();
    const onIdle = vi.fn();
    const { rerender } = renderHook(({ on, ms }) => useIdleTimer(on, ms, onIdle), {
      initialProps: { on: false, ms: 1000 as number | null },
    });
    act(() => vi.advanceTimersByTime(5000));
    expect(onIdle).not.toHaveBeenCalled();
    rerender({ on: true, ms: null });
    act(() => vi.advanceTimersByTime(5000));
    expect(onIdle).not.toHaveBeenCalled();
    rerender({ on: true, ms: 1000 });
    act(() => vi.advanceTimersByTime(1100));
    expect(onIdle).toHaveBeenCalledOnce();
  });
});
