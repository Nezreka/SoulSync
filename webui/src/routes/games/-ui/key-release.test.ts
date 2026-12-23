import { describe, expect, it, vi } from 'vitest';

import { bindKeyRelease } from './key-release';

describe('held keys on losing focus', () => {
  it('lets go on blur and when the page goes hidden, not when it comes back', () => {
    const release = vi.fn();
    const unbind = bindKeyRelease(window, document, release);
    window.dispatchEvent(new Event('blur'));
    expect(release).toHaveBeenCalledTimes(1);
    const state = vi.spyOn(document, 'visibilityState', 'get');
    state.mockReturnValue('hidden');
    document.dispatchEvent(new Event('visibilitychange'));
    expect(release).toHaveBeenCalledTimes(2);
    state.mockReturnValue('visible');
    document.dispatchEvent(new Event('visibilitychange'));
    expect(release).toHaveBeenCalledTimes(2);
    unbind();
    window.dispatchEvent(new Event('blur'));
    expect(release).toHaveBeenCalledTimes(2);
    state.mockRestore();
  });
});
