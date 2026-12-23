import { afterEach, describe, expect, it, vi } from 'vitest';

import { copyText } from './copy-text';

describe('copyText', () => {
  const toast = vi.fn();
  afterEach(() => {
    vi.unstubAllGlobals();
    toast.mockReset();
  });

  it('copies on plain http, where the browser has no clipboard', () => {
    window.showToast = toast;
    vi.stubGlobal('navigator', { ...navigator, clipboard: undefined });
    const run = vi.fn(() => true);
    document.execCommand = run;
    copyText('abc', 'SHA-1 copied');
    expect(run).toHaveBeenCalledWith('copy');
    expect(toast).toHaveBeenCalledWith('SHA-1 copied', 'success');
  });

  it('does not say it copied when it did not', () => {
    window.showToast = toast;
    vi.stubGlobal('navigator', { ...navigator, clipboard: undefined });
    document.execCommand = () => false;
    copyText('abc');
    expect(toast).toHaveBeenCalledWith('Copy not supported here', 'info');
  });
});
