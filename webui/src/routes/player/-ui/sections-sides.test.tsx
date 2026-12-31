/**
 * a side off for the whole server (#2783) leaves the player's nav, an
 * admin's too; with every side on the nav is what the permissions say.
 */
import type { ReactNode } from 'react';

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderHook as render } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { setPlace } from '@/platform/place';
import { server } from '@/test/msw';

import { sharedHereQuery } from '../-player.api';
import { useSections } from './sections';

const saved = window.SoulSyncFeatures;
let client = new QueryClient();
const renderHook = <T,>(hook: () => T) =>
  render(hook, {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });

function sidesOff(off: string[] | undefined) {
  window.SoulSyncFeatures = {
    get: () => ({ loaded: true, off: [], hiddenPages: [], payload: { sides_off: off } }),
    isOn: () => true,
  } as unknown as typeof window.SoulSyncFeatures;
}

// the friends and the plugins are asked for beside the sections
beforeEach(() => {
  server.use(http.get('*/api/player/*', () => HttpResponse.json({ success: true, plugins: [] })));
});

afterEach(() => {
  window.SoulSyncFeatures = saved;
  setPlace(null);
  client = new QueryClient();
});

describe('player sections and off sides', () => {
  it('every side on: every section the permissions allow', () => {
    sidesOff([]);
    const { result } = renderHook(() => useSections());
    expect(result.current).toMatchObject({
      music: true,
      movies: true,
      tv: true,
      video: true,
      podcasts: true,
      audiobooks: true,
      games: true,
      friends: true,
    });
    // an older server that never sends the list: the same
    sidesOff(undefined);
    expect(renderHook(() => useSections()).result.current.games).toBe(true);
  });

  it('video and games off: their sections go, music and books stay', () => {
    sidesOff(['video', 'games']);
    const { result } = renderHook(() => useSections());
    expect(result.current).toMatchObject({
      music: true,
      movies: false,
      tv: false,
      video: false,
      podcasts: true,
      audiobooks: true,
      games: false,
    });
  });

  it('audiobooks and podcasts off', () => {
    sidesOff(['audiobooks', 'podcasts']);
    const { result } = renderHook(() => useSections());
    expect(result.current).toMatchObject({
      movies: true,
      podcasts: false,
      audiobooks: false,
      games: true,
    });
  });

  it('at a friend’s place: what they share, never more than you may see here', () => {
    sidesOff(['video']);
    setPlace({ id: 3, name: 'Alex' });
    client.setQueryData(sharedHereQuery().queryKey, { music: true, movies: true, tv: false });
    expect(renderHook(() => useSections()).result.current).toMatchObject({
      visiting: true,
      music: true,
      movies: false,
      tv: false,
      podcasts: false,
      games: false,
      isAdmin: false,
    });
    // friends on other servers are your own, not that place's
    expect(renderHook(() => useSections()).result.current.friends).toBeFalsy();
  });
});
