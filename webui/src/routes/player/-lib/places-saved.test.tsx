/** back from the player: the page asks again, and only once the server knows */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { placeOnTheWay, placesSaved, usePagesCatchUp } from './places-saved';

const KEYS = {
  show: ['player', 'show', 7],
  bars: ['player', 'progress', 'episode', '71,72'],
  onward: ['player', 'continue', ''],
  library: ['player', 'video-catalog'],
  songs: ['player', 'playlists'],
};

let client: QueryClient;
let asked: string[];

const settle = () => act(async () => void (await new Promise((r) => setTimeout(r, 0))));

/** the pages' own queries, on screen */
function watch(names: (keyof typeof KEYS)[]) {
  for (const name of names) {
    client.setQueryDefaults(KEYS[name], {
      queryFn: () => {
        asked.push(name);
        return name;
      },
    });
    client.setQueryData(KEYS[name], name);
  }
}

function open(watching: string | null) {
  return renderHook(({ on }: { on: string | null }) => usePagesCatchUp(on), {
    initialProps: { on: watching },
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
}

const old = (name: keyof typeof KEYS) => client.getQueryState(KEYS[name])?.isInvalidated;

beforeEach(() => {
  client = new QueryClient();
  asked = [];
  window.history.replaceState(null, '', '/player/tv/7');
  watch(['show', 'bars', 'onward', 'library', 'songs']);
});
afterEach(() => client.clear());

describe('back on the page you played something from', () => {
  it('asks again when the player closes, not while it plays', async () => {
    const hook = open(null);
    hook.rerender({ on: 'episode:71' });
    await settle();
    expect(old('show')).toBe(false);

    hook.rerender({ on: null });
    await settle();
    expect([old('show'), old('bars'), old('onward')]).toEqual([true, true, true]);
    // nothing about your playlists changed
    expect(old('songs')).toBe(false);
  });

  it('waits for the save that left with it', async () => {
    let landed = () => {};
    const hook = open('episode:71');
    placeOnTheWay(new Promise<void>((r) => (landed = r)));
    hook.rerender({ on: null });
    await settle();
    expect(old('show')).toBe(false);

    landed();
    await settle();
    expect(old('show')).toBe(true);
  });

  it('a save that fails holds nothing up', async () => {
    const hook = open('episode:71');
    placeOnTheWay(Promise.reject(new Error('offline')));
    hook.rerender({ on: null });
    await settle();
    expect(old('show')).toBe(true);
    await expect(placesSaved()).resolves.toBeUndefined();
  });

  it('on to the next episode counts too', async () => {
    const hook = open('episode:71');
    hook.rerender({ on: 'episode:72' });
    await settle();
    expect(old('show')).toBe(true);
  });

  it('a title page leaves the whole library for the next grid, a grid reads it again', async () => {
    const stop = client.getQueryCache().find({ queryKey: KEYS.library })!;
    const { QueryObserver } = await import('@tanstack/react-query');
    const seen = new QueryObserver(client, { queryKey: KEYS.library, staleTime: Infinity });
    const off = seen.subscribe(() => undefined);
    const hook = open('episode:71');
    hook.rerender({ on: null });
    await settle();
    expect(stop.state.isInvalidated).toBe(true);
    expect(asked).not.toContain('library');

    window.history.replaceState(null, '', '/player/tv');
    hook.rerender({ on: 'episode:72' });
    hook.rerender({ on: null });
    await settle();
    expect(asked).toContain('library');
    off();
  });
});
