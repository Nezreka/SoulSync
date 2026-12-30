/**
 * The route definition. Small, but not nothing: the guard is what stops a
 * profile without sync access from reaching the page, and it is easy to write
 * a route that renders correctly and guards nothing.
 */

import { describe, expect, it, vi } from 'vitest';

import { Route } from './route';

vi.mock('@/platform/shell/route-guard', () => ({
  guardPageAccess: vi.fn(),
}));

import { guardPageAccess } from '@/platform/shell/route-guard';

describe('the sync route', () => {
  it('takes one playlist to open from its address, and nothing else', () => {
    // another page's link: ?playlist= is a mirrored one, ?mine= your own
    const read = Route.options.validateSearch as (raw: Record<string, unknown>) => object;
    expect(read({ playlist: '44' })).toEqual({ playlist: 44 });
    expect(read({ mine: 7, tab: 'x' })).toEqual({ mine: 7 });
    expect(read({ playlist: '../1', mine: -2 })).toEqual({});
  });

  it('guards the page id — not some other page id', () => {
    // Passing the wrong id here would guard the wrong permission and let a
    // profile without sync access straight in.
    const bridge = {} as never;
    Route.options.beforeLoad?.({ context: { shell: { bridge } } } as never);
    expect(guardPageAccess).toHaveBeenCalledWith(bridge, 'sync');
  });

  it('declares no loader — every panel fetches on mount', () => {
    // A loader would gate the whole page on a backend the vanilla rendered
    // around, and only the open tab mounts anything at all.
    expect(Route.options.loader).toBeUndefined();
  });
});
