import { afterEach, describe, expect, it, vi } from 'vitest';

import { withVideoScripts } from './video-scripts';

afterEach(() => {
  delete window.SoulSyncSides;
});

describe('something that needs the video scripts', () => {
  it('runs at once when they are here, or when nothing holds them back', () => {
    const run = vi.fn();
    withVideoScripts(run);
    window.SoulSyncSides = { here: () => true, ready: vi.fn() };
    withVideoScripts(run);
    expect(run).toHaveBeenCalledTimes(2);
    expect(window.SoulSyncSides.ready).not.toHaveBeenCalled();
  });

  it('waits for them otherwise', async () => {
    let come = () => {};
    window.SoulSyncSides = {
      here: () => false,
      ready: () => new Promise<void>((done) => (come = done)),
    };
    const run = vi.fn();
    withVideoScripts(run);
    expect(run).not.toHaveBeenCalled();
    come();
    await Promise.resolve();
    expect(run).toHaveBeenCalledTimes(1);
  });

  it('does nothing when they never come', async () => {
    window.SoulSyncSides = { here: () => false, ready: () => Promise.reject(new Error('gone')) };
    const run = vi.fn();
    withVideoScripts(run);
    await new Promise((done) => setTimeout(done, 0));
    expect(run).not.toHaveBeenCalled();
  });
});
