import { renderHook } from '@testing-library/react';
import { act } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { useLiveWishlist } from './-wishlist.live';

/**
 * #2603: the stats read can take a minute on a big wishlist. a poll on a
 * fixed beat stacked a dozen up and took every connection the browser had,
 * so the next read waits for the last one to answer
 */

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('the live wishlist poll (#2603)', () => {
  it('never has two stats reads in flight', async () => {
    vi.useFakeTimers();
    let release: () => void = () => {};
    const fetchMock = vi.fn((url: string) => {
      if (url.includes('/api/wishlist/stats'))
        return new Promise<Response>((resolve) => {
          release = () => resolve(new Response(JSON.stringify({ total: 1 }), { status: 200 }));
        });
      return Promise.resolve(
        new Response(JSON.stringify({ active_processes: [] }), { status: 200 }),
      );
    });
    vi.stubGlobal('fetch', fetchMock);
    const statsCalls = () =>
      fetchMock.mock.calls.filter(([u]) => String(u).includes('/api/wishlist/stats')).length;

    renderHook(() => useLiveWishlist(() => {}));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    expect(statsCalls()).toBe(1); // still waiting on the first, a minute later
    await act(async () => {
      release();
      await vi.advanceTimersByTimeAsync(5_000);
    });
    expect(statsCalls()).toBe(2); // the next one, after it answered
  });

  it('does nothing while switched off', async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    renderHook(() => useLiveWishlist(() => {}, false));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(20_000);
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
