import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { BEAT_MS, type LiveSaid, useLivePresence } from './presence';

const said: LiveSaid = {
  item_id: 'ch5',
  position: 12,
  duration: null,
  playing: true,
  channel: { id: 'ch5', name: 'News 5', number: 5 },
  meta: { title: 'The Late Show' },
};

let calls: Array<{ method: string; url: string; body?: Record<string, unknown> }>;
let answer: unknown;

beforeEach(() => {
  calls = [];
  answer = { success: true };
  vi.useFakeTimers();
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init: RequestInit) => {
      calls.push({
        method: init.method!,
        url,
        body:
          typeof init.body === 'string'
            ? (JSON.parse(init.body) as Record<string, unknown>)
            : undefined,
      });
      return Promise.resolve(new Response(JSON.stringify(answer)));
    }),
  );
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it('says what channel plays, at once and every few seconds, and that it ended', async () => {
  const { unmount, rerender } = renderHook(({ on }) => useLivePresence(on, () => said, vi.fn()), {
    initialProps: { on: false },
  });
  expect(calls).toHaveLength(0);
  rerender({ on: true });
  await act(() => vi.advanceTimersByTimeAsync(BEAT_MS + 10));
  expect(calls).toHaveLength(2);
  expect(calls[0].body).toMatchObject({ item_type: 'live_tv', item_id: 'ch5', live: true });
  // not the session of the page's other player: both can be on at once
  expect(String(calls[0].body!.session)).toMatch(/-tv$/);
  unmount();
  expect(calls.at(-1)!.method).toBe('DELETE');
  const total = calls.length;
  await act(() => vi.advanceTimersByTimeAsync(BEAT_MS * 3));
  expect(calls).toHaveLength(total);
});

it('closes when the admin stops it', async () => {
  const close = vi.fn();
  answer = { success: true, stop: { message: 'Bedtime' } };
  renderHook(() => useLivePresence(true, () => said, close));
  await act(() => vi.advanceTimersByTimeAsync(10));
  expect(close).toHaveBeenCalledTimes(1);
});
