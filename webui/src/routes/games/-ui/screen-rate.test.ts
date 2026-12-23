import { afterEach, expect, it, vi } from 'vitest';

import { screenRate } from './screen-rate';

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it.each([
  [1000 / 60, 60],
  [1000 / 144, 144],
])('a frame every %f ms is %i a second, a stutter or two aside', async (gap, rate) => {
  let now = 100;
  let n = 0;
  vi.stubGlobal('requestAnimationFrame', (fn: (t: number) => void) => {
    now += ++n % 5 === 0 ? gap * 4 : gap;
    queueMicrotask(() => fn(now));
  });
  expect(await screenRate()).toBe(rate);
});

it("doesn't wait on a hidden tab", async () => {
  vi.useFakeTimers();
  vi.stubGlobal('requestAnimationFrame', () => 0);
  const got = screenRate();
  await vi.advanceTimersByTimeAsync(600);
  expect(await got).toBe(60);
});
