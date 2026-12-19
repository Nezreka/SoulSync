import { cleanup, fireEvent, render, renderHook, act, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { NO_LIVE_FILTERS, type LiveFilters } from '../-lib/live-marks';
import { LiveGuideFilters, readLiveFilters, useLiveFilters } from './live-guide-filters';

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

const GROUPS = [
  { name: 'MLB', channels: 30 },
  { name: 'NBA', channels: 31 },
  { name: 'St. Louis locals', channels: 8 },
];

function setup(filters: LiveFilters = NO_LIVE_FILTERS, pinned: string[] = []) {
  const changes: LiveFilters[] = [];
  const pins: string[][] = [];
  render(
    <LiveGuideFilters
      groups={GROUPS}
      genres={['Movie', 'Sports']}
      filters={filters}
      pinned={pinned}
      onChange={(f) => changes.push(f)}
      onPin={(p) => pins.push(p)}
    />,
  );
  return { changes, pins };
}

describe('the live guide’s group filter (#2695)', () => {
  it('finds a group among hundreds and picks it', () => {
    const { changes } = setup();
    fireEvent.click(screen.getByRole('button', { name: 'Groups' }));
    fireEvent.change(screen.getByRole('searchbox', { name: 'Find a group' }), {
      target: { value: 'nb' },
    });
    expect(screen.queryByText('MLB')).toBeNull();
    fireEvent.click(screen.getByRole('checkbox'));
    expect(changes.at(-1)?.groups).toEqual(['NBA']);
  });

  it('picks several groups; a pinned group is a one-tap chip', () => {
    const { changes, pins } = setup({ ...NO_LIVE_FILTERS, groups: ['MLB'] }, ['NBA']);
    expect(screen.getByRole('button', { name: 'Groups · 1' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'NBA' }));
    expect(changes.at(-1)?.groups).toEqual(['MLB', 'NBA']);
    fireEvent.click(screen.getByRole('button', { name: 'Groups · 1' }));
    fireEvent.click(screen.getByRole('button', { name: 'Pin St. Louis locals' }));
    expect(pins.at(-1)).toEqual(['NBA', 'St. Louis locals']);
  });

  it('marks and genre combine, and Reset clears all of them', () => {
    const { changes } = setup({ groups: ['MLB'], genre: 'Sports', marks: ['live'] });
    fireEvent.click(screen.getByRole('button', { name: 'HD' }));
    expect(changes.at(-1)).toEqual({ groups: ['MLB'], genre: 'Sports', marks: ['live', 'hd'] });
    fireEvent.click(screen.getByRole('button', { name: 'Reset' }));
    expect(changes.at(-1)).toEqual(NO_LIVE_FILTERS);
  });

  it('no filter on: no Reset', () => {
    setup();
    expect(screen.queryByRole('button', { name: 'Reset' })).toBeNull();
  });
});

describe('the live filters are kept per profile', () => {
  it('one profile’s filters are not another’s, and survive a reload', () => {
    const one = renderHook(() => useLiveFilters(1));
    act(() => one.result.current.setFilters({ groups: ['MLB'], genre: '', marks: ['hd'] }));
    expect(readLiveFilters(1).filters).toEqual({ groups: ['MLB'], genre: '', marks: ['hd'] });
    expect(readLiveFilters(2).filters).toEqual(NO_LIVE_FILTERS);
  });

  it('a damaged saved value opens with nothing filtered', () => {
    window.localStorage.setItem(
      'soulsync.guide.live-filters.3',
      '{"filters":{"groups":5,"marks":["bogus","hd"]}}',
    );
    expect(readLiveFilters(3).filters).toEqual({ groups: [], genre: '', marks: ['hd'] });
  });
});
