import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { useTwice } from './use-twice';

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

it('acts on the second press, and forgets a first one after a while', () => {
  const run = vi.fn();
  const { result } = renderHook(() => useTwice(run));
  act(() => result.current.press());
  expect(result.current.armed).toBe(true);
  expect(run).not.toHaveBeenCalled();
  act(() => void vi.advanceTimersByTime(4000));
  expect(result.current.armed).toBe(false);
  act(() => result.current.press());
  expect(run).not.toHaveBeenCalled();
  act(() => result.current.press());
  expect(run).toHaveBeenCalledTimes(1);
  expect(result.current.armed).toBe(false);
});
