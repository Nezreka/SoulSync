/** the room's doorbell: it rings for a change, says when it can be relied on,
 * and leaves the server alone when there's no line for it */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { type Bell, hearBell } from './party-bell';

let bell: Bell | null = null;
let say: (words: string) => void;
let hangUp: () => void;

const line = () =>
  new Response(
    new ReadableStream<Uint8Array>({
      start(c) {
        say = (words) => c.enqueue(new TextEncoder().encode(words));
        hangUp = () => c.close();
      },
    }),
  );
const settle = () => vi.advanceTimersByTimeAsync(0);

beforeEach(() => void vi.useFakeTimers());
afterEach(() => {
  bell?.close();
  bell = null;
  vi.useRealTimers();
});

describe('the doorbell', () => {
  it('rings for a change, not for "still here", also when a line comes in two pieces', async () => {
    const rang = vi.fn();
    bell = hearBell(async () => line(), rang);
    await settle();
    expect(bell.working()).toBe(false);
    say(': here\n\n');
    await settle();
    expect(bell.working()).toBe(true);
    expect(rang).not.toHaveBeenCalled();
    say('da');
    await settle();
    say('ta: changed\n\n');
    await settle();
    expect(rang).toHaveBeenCalledTimes(1);
  });

  it("isn't relied on when it goes quiet", async () => {
    bell = hearBell(async () => line(), vi.fn());
    await settle();
    say(': here\n\n');
    await settle();
    await vi.advanceTimersByTimeAsync(44_000);
    expect(bell.working()).toBe(true);
    await vi.advanceTimersByTimeAsync(2_000);
    expect(bell.working()).toBe(false);
  });

  it('opens the next line right after a long one, and waits after a short one', async () => {
    const open = vi.fn(async () => line());
    bell = hearBell(open, vi.fn());
    await settle();
    await vi.advanceTimersByTimeAsync(31_000);
    hangUp();
    await settle();
    await settle();
    expect(open).toHaveBeenCalledTimes(2);
    hangUp();
    await vi.advanceTimersByTimeAsync(14_000);
    expect(open).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(2_000);
    expect(open).toHaveBeenCalledTimes(3);
  });

  it('asks again after a minute where every line is taken', async () => {
    const open = vi.fn(async () => new Response('{}', { status: 503 }));
    bell = hearBell(open, vi.fn());
    await vi.advanceTimersByTimeAsync(58_000);
    expect(open).toHaveBeenCalledTimes(1);
    expect(bell.working()).toBe(false);
    await vi.advanceTimersByTimeAsync(3_000);
    expect(open).toHaveBeenCalledTimes(2);
  });

  it('is quiet once it is closed', async () => {
    const open = vi.fn(async () => new Response('{}', { status: 503 }));
    bell = hearBell(open, vi.fn());
    await settle();
    bell.close();
    await vi.advanceTimersByTimeAsync(200_000);
    expect(open).toHaveBeenCalledTimes(1);
  });
});
