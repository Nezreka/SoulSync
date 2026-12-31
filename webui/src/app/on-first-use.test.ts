import { afterEach, describe, expect, it, vi } from 'vitest';

import { onFirstUse } from './on-first-use';

const shell = window as unknown as Record<string, ((...args: unknown[]) => unknown) | undefined>;

afterEach(() => {
  delete shell.openThing;
  delete shell.closeThing;
});

describe('an opener whose window is fetched the first time', () => {
  it('fetches nothing until it is asked, then passes the call on', async () => {
    const real = vi.fn();
    const bring = vi.fn(async () => {
      shell.openThing = real;
    });
    onFirstUse(['openThing'], bring);
    expect(bring).not.toHaveBeenCalled();

    // a page that asks whether it opened is told yes
    expect(shell.openThing?.(7, 'a')).toBe(true);
    await vi.waitFor(() => expect(real).toHaveBeenCalledWith(7, 'a'));
    expect(shell.openThing).toBe(real);
  });

  it('waits for a window that takes its name a moment after it mounts', async () => {
    const real = vi.fn();
    onFirstUse(['openThing'], async () => {
      setTimeout(() => {
        shell.openThing = real;
      }, 60);
    });
    shell.openThing?.('now');
    await vi.waitFor(() => expect(real).toHaveBeenCalledWith('now'));
  });

  it('says so when it can not be fetched, and asks again the next time', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const real = vi.fn();
    const failed = vi.fn();
    const bring = vi
      .fn<() => Promise<unknown>>()
      .mockRejectedValueOnce(new Error('gone'))
      .mockImplementation(async () => {
        shell.openThing = real;
      });
    onFirstUse(['openThing', 'closeThing'], bring, failed);
    shell.openThing?.();
    await vi.waitFor(() => expect(failed).toHaveBeenCalledOnce());
    shell.openThing?.();
    await vi.waitFor(() => expect(real).toHaveBeenCalledOnce());
  });
});
