/**
 * "how was it?" on the end screen: from the credits (never the last scene),
 * or the end; one click rates; up next keeps counting; nothing when it's
 * rated already (that says so), the question is off, the guest, a party, a
 * profile that can't rate; and the corner card doesn't ask twice.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { PlayerState } from '../../-engine/engine';
import type { Marker } from '../../-engine/timeline';

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, ...rest }: { children: unknown; className?: string; to?: string }) => (
    <a className={rest.className} href={rest.to}>
      {children as never}
    </a>
  ),
  useNavigate: () => () => undefined,
  // the end screen's way back to the page (end-return.test.tsx)
  useRouter: () => ({ state: { location: { pathname: '/' } }, navigate: () => undefined }),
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

/** what the server says: the profile's social prefs, the title's rating, the prompt */
const server = vi.hoisted(() => ({
  social: { enabled: true, prefs: { rate_prompt: true } } as Record<string, unknown>,
  rating: null as number | null,
  can: { rate: true, review: true, words: true, moderate: false },
  ask: true,
}));
const api = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() }));

vi.mock('@/app/api-client', () => ({
  apiClient: {
    get: (...a: unknown[]) => ({ json: () => api.get(...a) }),
    put: (...a: unknown[]) => ({ json: () => api.put(...a) }),
    post: (...a: unknown[]) => ({ json: () => api.post(...a) }),
    delete: (...a: unknown[]) => ({ json: () => api.delete(...a) }),
  },
  refusalText: async (_e: unknown, fallback: string) => fallback,
  readJson: async () => ({}),
}));

import { FINISHED_EVENT } from '../../-engine/browser';
import { PROMPT_FADE_MS, PROMPT_LIFE_MS, resetPromptLives } from '../ratings/prompt-life';
import { askedAtEnd, rateMoment, resetAskedAtEnd } from '../ratings/rate-at-end';
import { RatePromptHost } from '../ratings/rate-prompt';
import { EndScreen } from './end-screen';
import { setActiveWatchPartyId } from './party-reactions';

const CREDITS: Marker = { kind: 'credits', start: 1300, end: 1400, source: 'detected' };
const MOVIE = { type: 'movie', id: '7', title: 'Heat', href: '/player/movies/7' };
const EPISODES = [
  { type: 'episode', id: '1', title: 'Pilot', href: '/player/tv/3' },
  { type: 'episode', id: '2', title: 'Second' },
];

function state(over: Partial<PlayerState> = {}): PlayerState {
  return {
    item: MOVIE,
    kind: 'video',
    status: 'playing',
    position: 1305,
    duration: 1400,
    chapters: [],
    live: false,
    autoplayNext: true,
    stillWatching: false,
    tracks: { audio: [], subtitles: [], markers: [CREDITS] },
    queue: { items: [MOVIE], index: 0, repeat: 'off' },
    ...over,
  } as unknown as PlayerState;
}

const episode = (over: Partial<PlayerState> = {}) =>
  state({
    item: EPISODES[0],
    queue: { items: EPISODES, index: 0, repeat: 'off' },
    ...over,
  } as never);

let client: QueryClient;
const ui = (s: PlayerState) => (
  <QueryClientProvider client={client}>
    <EndScreen state={s} />
  </QueryClientProvider>
);

// three queries in a row (social, rating, prompt): give them all time to land
const settle = () =>
  act(async () => {
    for (let i = 0; i < 6; i++) await new Promise((r) => setTimeout(r, 25));
  });
const prompts = () => api.post.mock.calls.filter((c) => c[0] === 'player/ratings/prompt');

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  resetAskedAtEnd();
  resetPromptLives();
  setActiveWatchPartyId(null);
  Object.values(engine).forEach((f) => f.mockClear());
  server.social = { enabled: true, prefs: { rate_prompt: true } };
  server.rating = null;
  server.can = { rate: true, review: true, words: true, moderate: false };
  server.ask = true;
  api.get.mockReset();
  api.post.mockReset();
  api.put.mockReset();
  api.get.mockImplementation(async (url: string) => {
    if (url === 'player/social') return server.social;
    if (url === 'player/settings') return { settings: {} };
    if (url.startsWith('player/ratings/'))
      return {
        rating: server.rating,
        server: { average: null, count: 0, distribution: {} },
        reviews: 0,
        can: server.can,
      };
    return {};
  });
  api.post.mockImplementation(async (url: string, opts: { json: Record<string, unknown> }) =>
    url === 'player/ratings/prompt' && server.ask
      ? {
          ask: true,
          item_type: opts.json.item_type,
          item_id: opts.json.item_id,
          title: (opts.json.meta as { title?: string } | undefined)?.title ?? 'x',
        }
      : { ask: false },
  );
  api.put.mockImplementation(async (_url: string, opts: { json: { rating: number } }) => {
    // the server keeps it: a read after this says so
    server.rating = opts.json.rating;
    return {
      rating: opts.json.rating,
      server: { average: opts.json.rating, count: 1, distribution: {} },
    };
  });
});

afterEach(() => setActiveWatchPartyId(null));

describe('the moment', () => {
  it('the credits by their marker, or the end; never before, never the scene after', () => {
    expect(rateMoment(state({ position: 1200 }))).toBe(false);
    expect(rateMoment(state({ position: 1300 }))).toBe(true);
    // no marker: the last seconds may be the last scene, wait for the end
    const bare = { tracks: { audio: [], subtitles: [], markers: [] } } as never;
    expect(rateMoment(state({ ...(bare as object), position: 1395 }))).toBe(false);
    expect(rateMoment(state({ ...(bare as object), position: 1400, status: 'ended' }))).toBe(true);
    const scene: Marker = { ...CREDITS, end: 1370, post_credits: { start: 1370, end: 1400 } };
    const withScene = { tracks: { audio: [], subtitles: [], markers: [scene] } } as never;
    expect(rateMoment(state({ ...(withScene as object), position: 1310 }))).toBe(true);
    expect(rateMoment(state({ ...(withScene as object), position: 1375 }))).toBe(false);
    // a song, a live channel, "still watching?": not here
    expect(rateMoment(state({ item: { type: 'track', id: '1', title: 'x' } } as never))).toBe(
      false,
    );
    expect(rateMoment(state({ live: true }))).toBe(false);
    expect(rateMoment(state({ stillWatching: true }))).toBe(false);
  });
});

describe('how was it?', () => {
  it('shows at the credits, not before, and one click rates', async () => {
    const view = render(ui(state({ position: 1200 })));
    await settle();
    expect(screen.queryByText('How was Heat?')).toBeNull();
    expect(prompts()).toHaveLength(0);
    view.rerender(ui(state()));
    expect(await screen.findByText('How was Heat?')).toBeTruthy();
    const [, opts] = prompts()[0] as [string, { json: Record<string, unknown> }];
    expect(opts.json).toMatchObject({ item_type: 'movie', item_id: '7', at_end: true });
    const slider = screen.getByRole('slider', { name: 'Rate Heat' });
    fireEvent.keyDown(slider, { key: 'End' });
    expect(await screen.findByText(/You gave it/)).toBeTruthy();
    expect(api.put.mock.calls[0]?.[0]).toBe('player/ratings/movie/7');
    // the same stars stay (a focused row isn't swapped out): a second key changes it
    expect(screen.getByRole('slider', { name: 'Rate Heat' })).toBe(slider);
    fireEvent.keyDown(slider, { key: 'ArrowLeft' });
    await settle();
    const last = api.put.mock.calls.at(-1) as [string, { json: { rating: number } }];
    expect(last[1].json.rating).toBe(4.5);
    expect(screen.getByText('Write a review').getAttribute('href')).toBe('/player/movies/7');
  });

  it('with no marker it waits for the end, then sits under the end screen', async () => {
    const bare = { tracks: { audio: [], subtitles: [], markers: [] } } as never;
    const view = render(ui(state({ ...(bare as object), position: 1390 })));
    await settle();
    expect(screen.queryByText('How was Heat?')).toBeNull();
    view.rerender(ui(state({ ...(bare as object), position: 1400, status: 'ended' })));
    expect(await screen.findByText('How was Heat?')).toBeTruthy();
    expect(screen.getByRole('dialog', { name: 'Finished' }).textContent).toContain('How was Heat?');
  });

  it('rated already: says so, and a click changes it', async () => {
    server.rating = 4;
    render(ui(state()));
    const gave = await screen.findByRole('button', { name: /You gave Heat 4 stars/ });
    expect(screen.queryByText('How was Heat?')).toBeNull();
    expect(prompts()).toHaveLength(0);
    fireEvent.click(gave);
    fireEvent.keyDown(screen.getByRole('slider', { name: 'Rate Heat' }), { key: 'ArrowRight' });
    await settle();
    const [, opts] = api.put.mock.calls[0] as [string, { json: { rating: number } }];
    expect(opts.json.rating).toBe(4.5);
  });

  it('nothing when the question is off, for the guest, in a party, or the server says no', async () => {
    server.social = { enabled: true, prefs: { rate_prompt: false } };
    const a = render(ui(state()));
    await settle();
    expect(screen.queryByText('How was Heat?')).toBeNull();
    expect(prompts()).toHaveLength(0);
    a.unmount();

    client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    server.social = { enabled: false, prefs: {} };
    server.can = { rate: false, review: false, words: false, moderate: false };
    const b = render(ui(state()));
    await settle();
    expect(screen.queryByText('How was Heat?')).toBeNull();
    b.unmount();

    client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    server.social = { enabled: true, prefs: { rate_prompt: true } };
    server.can = { rate: true, review: true, words: true, moderate: false };
    setActiveWatchPartyId('p1');
    const c = render(ui(state()));
    await settle();
    expect(screen.queryByText('How was Heat?')).toBeNull();
    expect(prompts()).toHaveLength(0);
    c.unmount();
    setActiveWatchPartyId(null);

    client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    server.ask = false;
    render(ui(state()));
    await settle();
    expect(screen.queryByText('How was Heat?')).toBeNull();
    expect(screen.queryByText(/You gave it/)).toBeNull();
  });

  it('a no at the credits asks again at the end; a yes holds through the end', async () => {
    server.ask = false;
    const view = render(ui(state()));
    await settle();
    expect(screen.queryByText('How was Heat?')).toBeNull();
    server.ask = true;
    view.rerender(ui(state({ position: 1400, status: 'ended' })));
    expect(await screen.findByText('How was Heat?')).toBeTruthy();
    expect(prompts()).toHaveLength(2);
    // the server now says no (asked once): the stars stay for this sitting
    server.ask = false;
    view.rerender(ui(state({ position: 1400, status: 'ended', autoplayNext: false })));
    await settle();
    expect(screen.getByText('How was Heat?')).toBeTruthy();
    expect(prompts()).toHaveLength(2);
  });

  it("a profile that can't rate (the server's can) gets no stars even with social on", async () => {
    server.can = { rate: false, review: false, words: false, moderate: false };
    render(ui(state()));
    await settle();
    expect(screen.queryByText('How was Heat?')).toBeNull();
    expect(prompts()).toHaveLength(0);
  });

  it('beside up next: small, and the countdown keeps going through a rating', async () => {
    const view = render(ui(episode()));
    expect(await screen.findByText('Up next in 10')).toBeTruthy();
    expect(await screen.findByText('How was Pilot?')).toBeTruthy();
    fireEvent.keyDown(screen.getByRole('slider', { name: 'Rate Pilot' }), { key: 'End' });
    await settle();
    view.rerender(ui(episode({ position: 1311 })));
    expect(screen.getByText('Up next in 4')).toBeTruthy();
    view.rerender(ui(episode({ position: 1315.2 })));
    expect(engine.finishAtCredits).toHaveBeenCalledTimes(1);
  });

  it('"Watch the credits" puts up next away, the stars stay', async () => {
    const view = render(ui(episode()));
    fireEvent.click(await screen.findByRole('button', { name: 'Watch the credits' }));
    view.rerender(ui(episode({ position: 1330 })));
    expect(screen.queryByText(/Up next/)).toBeNull();
    expect(await screen.findByText('How was Pilot?')).toBeTruthy();
  });
});

describe('30 seconds, then "not now"', () => {
  afterEach(() => vi.useRealTimers());

  it('fades after 30 seconds nobody used it and is not asked again at the end', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const view = render(ui(state()));
    expect(await screen.findByText('How was Heat?')).toBeTruthy();
    await act(async () => vi.advanceTimersByTime(PROMPT_LIFE_MS - 1_000));
    expect(screen.getByText('How was Heat?')).toBeTruthy();
    await act(async () => vi.advanceTimersByTime(1_000 + PROMPT_FADE_MS + 50));
    expect(screen.queryByText('How was Heat?')).toBeNull();
    // it ends: still "not now" for this one, and the server isn't asked again
    view.rerender(ui(state({ position: 1400, status: 'ended' })));
    await act(async () => vi.advanceTimersByTime(200));
    expect(screen.queryByText('How was Heat?')).toBeNull();
    expect(screen.queryByText(/You gave it/)).toBeNull();
    expect(prompts()).toHaveLength(1);
  });

  it('the pointer on it holds it; it carries on from where it was', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    render(ui(state()));
    await screen.findByText('How was Heat?');
    const strip = screen.getByRole('group');
    await act(async () => vi.advanceTimersByTime(20_000));
    fireEvent.pointerEnter(strip);
    await act(async () => vi.advanceTimersByTime(60_000));
    expect(screen.getByText('How was Heat?')).toBeTruthy();
    fireEvent.pointerLeave(strip);
    await act(async () => vi.advanceTimersByTime(8_000));
    expect(screen.getByText('How was Heat?')).toBeTruthy();
    await act(async () => vi.advanceTimersByTime(2_500 + PROMPT_FADE_MS));
    expect(screen.queryByText('How was Heat?')).toBeNull();
  });

  it('never goes from under the focus on its stars', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    render(ui(state()));
    await screen.findByText('How was Heat?');
    act(() => screen.getByRole('slider', { name: 'Rate Heat' }).focus());
    await act(async () => vi.advanceTimersByTime(PROMPT_LIFE_MS * 3));
    expect(screen.getByRole('slider', { name: 'Rate Heat' })).toBe(document.activeElement);
  });
});

describe('one ask per title', () => {
  it('the corner card stays quiet for a title the end screen asked about', async () => {
    render(
      <QueryClientProvider client={client}>
        <EndScreen state={state()} />
        <RatePromptHost />
      </QueryClientProvider>,
    );
    expect(await screen.findByText('How was Heat?')).toBeTruthy();
    expect(askedAtEnd('movie', '7')).toBe(true);
    await act(async () => {
      window.dispatchEvent(new CustomEvent(FINISHED_EVENT, { detail: { item: MOVIE, queue: [] } }));
      window.dispatchEvent(
        new CustomEvent(FINISHED_EVENT, {
          detail: { item: { type: 'audiobook', id: '5', title: 'Dune' }, queue: [] },
        }),
      );
      await new Promise((r) => setTimeout(r, 20));
    });
    // the movie isn't asked again; an audiobook (no end screen) still is
    const asked = prompts().map((c) => (c[1] as { json: Record<string, unknown> }).json);
    expect(asked.filter((j) => j.item_type === 'movie')).toHaveLength(1);
    expect(asked.some((j) => j.item_type === 'audiobook')).toBe(true);
    expect(screen.queryByText('Rate Heat?')).toBeNull();
    expect(await screen.findByText('Rate Dune?')).toBeTruthy();
  });
});

describe('the wiring', () => {
  it('the end screen draws the stars on the full screen and beside up next', async () => {
    const src = (await import('./end-screen.tsx?raw')).default;
    expect(src.match(/<RateAtEnd state=\{state\} small \/>/g)?.length).toBe(3);
    expect(src).toMatch(/<RateAtEnd state=\{state\} \/>/);
  });
});
