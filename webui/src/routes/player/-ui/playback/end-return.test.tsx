/**
 * a video that ends with nothing after it goes back to its page: an episode
 * to its show on that season and episode, a movie to its page, a youtube
 * video to its channel on that video. the guide and anything without a page
 * just close. a key or click on the end screen holds it; something queued
 * keeps today's up next.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { PlayerState } from '../../-engine/engine';
import type { PlayItem } from '../../-engine/types';

const nav = vi.hoisted(() => ({ navigate: vi.fn(), pathname: '/player' }));
vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: unknown }) => <a>{children as never}</a>,
  useNavigate: () => () => undefined,
  useRouter: () => ({
    state: { location: { pathname: nav.pathname } },
    navigate: nav.navigate,
  }),
}));

const engine = vi.hoisted(() => ({
  seek: vi.fn(),
  finishAtCredits: vi.fn(),
  next: vi.fn(),
  stop: vi.fn(),
  playItems: vi.fn(),
}));
vi.mock('./use-player', () => ({ getEngine: () => engine }));
vi.mock('./play-title', () => ({ usePlayTitle: () => vi.fn() }));
vi.mock('../ratings/rate-at-end', () => ({ RateAtEnd: () => null, rateMoment: () => false }));

const api = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('@/app/api-client', () => ({
  apiClient: { get: (...a: unknown[]) => ({ json: () => api.get(...a) }) },
  refusalText: async (_e: unknown, fallback: string) => fallback,
  readJson: async () => ({}),
}));
vi.mock('../../-player.api', () => ({
  playerSettingsQuery: () => ({ queryKey: ['er-settings'], queryFn: async () => ({}) }),
  continueQuery: () => ({ queryKey: ['er-continue'], queryFn: async () => [] }),
}));

import { endReturnHref, RETURN_AFTER_S, sameEndPage } from '../../-lib/end-return';
import { EndScreen } from './end-screen';

const MOVIE: PlayItem = { type: 'movie', id: '7', title: 'Heat' };
const EP: PlayItem = {
  type: 'episode',
  id: '41',
  title: 'Pilot',
  parentId: '3',
  parentTitle: 'Lost',
};
const YT: PlayItem = {
  type: 'youtube',
  id: 'abc',
  title: 'Clip',
  parentId: 'UC1',
  parentTitle: 'Chan',
};

function state(item: PlayItem, over: Partial<PlayerState> = {}): PlayerState {
  return {
    item,
    kind: 'video',
    status: 'ended',
    position: 1400,
    duration: 1400,
    chapters: [],
    live: false,
    autoplayNext: true,
    stillWatching: false,
    tracks: { audio: [], subtitles: [], markers: [] },
    queue: { items: [item], index: 0, repeat: 'off' },
    ...over,
  } as unknown as PlayerState;
}

let client: QueryClient;
const ui = (s: PlayerState) => (
  <QueryClientProvider client={client}>
    <EndScreen state={s} />
  </QueryClientProvider>
);

const tick = (s: number) =>
  act(async () => {
    for (let i = 0; i < s; i++) await vi.advanceTimersByTimeAsync(1000);
  });

beforeEach(() => {
  vi.useFakeTimers();
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  Object.values(engine).forEach((f) => f.mockClear());
  nav.navigate.mockClear();
  nav.pathname = '/player';
  api.get.mockReset();
  api.get.mockResolvedValue({ success: true, show_id: 3, season_number: 2, episode_number: 5 });
});
afterEach(() => vi.useRealTimers());

describe('endReturnHref', () => {
  it('maps each kind to its page', () => {
    expect(endReturnHref(MOVIE, false)).toBe('/player/movies/7');
    expect(endReturnHref(YT, false)).toBe('/player/youtube/UC1?video=abc');
    expect(endReturnHref(EP, false, { show_id: 3, season_number: 2, episode_number: 5 })).toBe(
      '/player/tv/3?season=2&episode=5',
    );
  });
  it('an episode without its context still goes to the show', () => {
    expect(endReturnHref(EP, false, null)).toBe('/player/tv/3');
  });
  it('no page: the guide, home videos, a youtube video with no channel', () => {
    expect(endReturnHref(MOVIE, true)).toBeNull();
    expect(endReturnHref({ type: 'home', id: '1', title: 'x' }, false)).toBeNull();
    expect(endReturnHref({ ...YT, parentId: undefined }, false)).toBeNull();
    expect(endReturnHref({ ...EP, parentId: undefined }, false, null)).toBeNull();
  });
});

describe('sameEndPage', () => {
  it('the page itself, or a page under it, is the same page', () => {
    expect(sameEndPage('/player/tv/3', '/player/tv/3?season=2&episode=5')).toBe(true);
    expect(sameEndPage('/player/tv/3/episode/41', '/player/tv/3?season=2')).toBe(true);
    expect(sameEndPage('/player/tv/31', '/player/tv/3')).toBe(false);
    expect(sameEndPage('/player', '/player/movies/7')).toBe(false);
  });
});

describe('the end screen goes back', () => {
  it('a movie: counts down, closes the player, opens its page', async () => {
    render(ui(state(MOVIE)));
    expect(screen.getByRole('status').textContent).toBe(`Back to Heat in ${RETURN_AFTER_S}`);
    await tick(RETURN_AFTER_S);
    expect(engine.stop).toHaveBeenCalledTimes(1);
    expect(nav.navigate).toHaveBeenCalledWith({ href: '/player/movies/7', replace: false });
  });

  it("an episode: its show, on the episode's season and the episode", async () => {
    render(ui(state(EP)));
    await tick(RETURN_AFTER_S);
    expect(api.get).toHaveBeenCalledWith('player/episode/41/context');
    expect(nav.navigate).toHaveBeenCalledWith({
      href: '/player/tv/3?season=2&episode=5',
      replace: false,
    });
  });

  it('opened from that same page: replaces it, so back goes where you were before', async () => {
    nav.pathname = '/player/tv/3';
    render(ui(state(EP)));
    await tick(RETURN_AFTER_S);
    expect(nav.navigate).toHaveBeenCalledWith({
      href: '/player/tv/3?season=2&episode=5',
      replace: true,
    });
  });

  it("played from one of the show's episode pages: replaces that too", async () => {
    nav.pathname = '/player/tv/3/episode/41';
    render(ui(state(EP)));
    await tick(RETURN_AFTER_S);
    expect(nav.navigate).toHaveBeenCalledWith({
      href: '/player/tv/3?season=2&episode=5',
      replace: true,
    });
  });

  it('the guide running dry: no countdown, nothing closes or navigates', async () => {
    render(ui(state(MOVIE, { live: true } as never)));
    expect(screen.queryByRole('status')).toBeNull();
    await tick(RETURN_AFTER_S + 2);
    expect(engine.stop).not.toHaveBeenCalled();
    expect(nav.navigate).not.toHaveBeenCalled();
  });

  it('a youtube video: its channel, on that video', async () => {
    render(ui(state(YT)));
    await tick(RETURN_AFTER_S);
    expect(nav.navigate).toHaveBeenCalledWith({
      href: '/player/youtube/UC1?video=abc',
      replace: false,
    });
  });

  it('no page: just closes, leaving you where you opened it', async () => {
    render(ui(state({ type: 'home', id: '9', title: 'Birthday' })));
    expect(screen.getByRole('status').textContent).toBe(`Closing in ${RETURN_AFTER_S}`);
    await tick(RETURN_AFTER_S);
    expect(engine.stop).toHaveBeenCalledTimes(1);
    expect(nav.navigate).not.toHaveBeenCalled();
  });

  it('a key or a click holds it on the end screen', async () => {
    render(ui(state(MOVIE)));
    await tick(3);
    fireEvent.keyDown(window, { key: 'ArrowDown' });
    await tick(RETURN_AFTER_S + 2);
    expect(screen.queryByRole('status')).toBeNull();
    expect(engine.stop).not.toHaveBeenCalled();
    expect(nav.navigate).not.toHaveBeenCalled();
  });

  it('something queued keeps up next: no going back', async () => {
    const next: PlayItem = { type: 'episode', id: '42', title: 'Two', parentId: '3' };
    render(
      ui(
        state(EP, {
          autoplayNext: false,
          queue: { items: [EP, next], index: 0, repeat: 'off' },
        } as never),
      ),
    );
    await tick(RETURN_AFTER_S + 2);
    expect(screen.getByText('Two')).toBeTruthy();
    expect(engine.stop).not.toHaveBeenCalled();
    expect(nav.navigate).not.toHaveBeenCalled();
  });
});
