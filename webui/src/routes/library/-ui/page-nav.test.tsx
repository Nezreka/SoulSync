/** the library's numbered pages: which numbers show, and the gaps between */
import { describe, expect, it } from 'vitest';

import { pageWindow } from './library-v2-page';

describe('pageWindow', () => {
  it('shows every page when there are only a few', () => {
    expect(pageWindow(1, 1)).toEqual([1]);
    expect(pageWindow(2, 5)).toEqual([1, 2, 3, 4, 5]);
  });

  it('keeps the first, the last and two either side, with gaps between', () => {
    expect(pageWindow(8, 42)).toEqual([1, null, 6, 7, 8, 9, 10, null, 42]);
    expect(pageWindow(1, 42)).toEqual([1, 2, 3, null, 42]);
    expect(pageWindow(42, 42)).toEqual([1, null, 40, 41, 42]);
  });

  it('fills a gap of one page with the page instead of …', () => {
    // 1 _ 3 4 5: the 2 is drawn, a "…" standing for one page is no help
    expect(pageWindow(5, 9)).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9]);
    expect(pageWindow(4, 12)).toEqual([1, 2, 3, 4, 5, 6, null, 12]);
  });
});
