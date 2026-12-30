/**
 * ratings and reviews on the web player: half stars by pointer and keys,
 * the album "listened through" rule behind "rate it?", the reviews section
 * (spoilers blurred, your own on top, the guest and a kid), the library's
 * star sorts, and the rate-it card.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { PlayItem } from '../../-engine/types';
import type { ReviewsPage } from './ratings-api';

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, ...rest }: { children: unknown; className?: string; to?: string }) => (
    <a className={rest.className} href={rest.to}>
      {children as never}
    </a>
  ),
  useNavigate: () => () => undefined,
}));

const api = vi.hoisted(() => ({
  get: vi.fn(),
  put: vi.fn(),
  post: vi.fn(),
  delete: vi.fn(),
}));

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
import { sortTitles } from '../../-lib/video';
import { rateFor } from '../context-menu';
import { ownsArrow } from '../use-spatial-nav';
import { albumFinished, RatePromptHost, showRatePrompt } from './rate-prompt';
import { closeRateSheet, halfText, openRateSheet, RateButton, RateSheetHost } from './rate-sheet';
import {
  barHeights,
  Distribution,
  gaveWords,
  halfStars,
  restingWords,
  ServerReviews,
} from './reviews-section';
import { pointToStars, StarPicker, Stars } from './stars';
import { saveInOrder } from './title-rating';

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

const who = { name: 'Bo', avatar_color: null };

function page(over: Partial<ReviewsPage> = {}): ReviewsPage {
  return {
    mine: null,
    reviews: [],
    total: 0,
    rating: null,
    server: { average: null, count: 0, distribution: {} },
    can: { rate: true, review: true, words: true, moderate: false },
    sort: 'newest',
    ...over,
  };
}

function review(id: number, over: Record<string, unknown> = {}) {
  return {
    id,
    note_id: id * 10,
    profile_id: 3,
    profile: who,
    item_type: 'movie' as const,
    item_id: '7',
    body: `review ${id}`,
    spoiler: false,
    shared: true,
    mine: false,
    created_at: Date.now() / 1000 - 60,
    edited_at: null,
    rating: 4.5,
    helpful: 0,
    my_helpful: false,
    reactions: {},
    my_reactions: [],
    replies: [],
    ...over,
  };
}

beforeEach(() => {
  api.get.mockReset();
  api.put.mockReset();
  api.post.mockReset();
  api.delete.mockReset();
});

afterEach(() => {
  act(() => showRatePrompt(null));
});

describe('stars', () => {
  it('reads a pointer as half stars', () => {
    expect(pointToStars(0, 100)).toBe(0.5);
    expect(pointToStars(9, 100)).toBe(0.5);
    expect(pointToStars(11, 100)).toBe(1);
    expect(pointToStars(55, 100)).toBe(3);
    expect(pointToStars(100, 100)).toBe(5);
    expect(pointToStars(500, 100)).toBe(5);
  });

  it('draws half a star', () => {
    const { container } = render(<Stars value={3.5} />);
    const fills = [...container.querySelectorAll('span[style*="width"]')]
      .map((el) => (el as HTMLElement).style.width)
      .filter((w) => w.endsWith('%'));
    expect(fills).toEqual(['100%', '100%', '100%', '50%']);
    expect(screen.getByRole('img').getAttribute('aria-label')).toBe('3.5 stars');
  });

  it('moves by half stars on the keys, and clears', () => {
    const changes: (number | null)[] = [];
    const { rerender } = render(<StarPicker value={3} onChange={(v) => changes.push(v)} />);
    const slider = screen.getByRole('slider');
    fireEvent.keyDown(slider, { key: 'ArrowRight' });
    fireEvent.keyDown(slider, { key: 'ArrowLeft' });
    fireEvent.keyDown(slider, { key: 'End' });
    fireEvent.keyDown(slider, { key: 'Delete' });
    expect(changes).toEqual([3.5, 3, 5, null]);
    rerender(<StarPicker value={0.5} onChange={(v) => changes.push(v)} />);
    fireEvent.keyDown(screen.getByRole('slider'), { key: 'ArrowLeft' });
    expect(changes.at(-1)).toBe(null);
  });

  it('quick presses move from the last one, not the one drawn', () => {
    const changes: (number | null)[] = [];
    // the parent hasn't redrawn yet: value stays 3 while keys arrive
    render(<StarPicker value={3} onChange={(v) => changes.push(v)} />);
    const slider = screen.getByRole('slider');
    fireEvent.keyDown(slider, { key: 'End' });
    fireEvent.keyDown(slider, { key: 'ArrowLeft' });
    fireEvent.keyDown(slider, { key: 'ArrowLeft' });
    expect(changes).toEqual([5, 4.5, 4]);
  });

  it('clicking the rating you gave takes it back', () => {
    const changes: (number | null)[] = [];
    render(<StarPicker value={5} onChange={(v) => changes.push(v)} />);
    const slider = screen.getByRole('slider');
    // jsdom has no layout: a zero box reads as the first half star
    fireEvent.click(slider, { clientX: 0 });
    expect(changes).toEqual([0.5]);
  });
});

describe('an album listened through', () => {
  const t = (id: string, album = '10'): PlayItem => ({
    type: 'track',
    id,
    title: id,
    parentId: album,
  });
  const queue = [t('1'), t('2'), t('3'), t('4'), t('9', '20')];

  it('is the last of its songs, most of them heard', () => {
    expect(albumFinished(new Set(['1', '2', '3', '4']), t('4'), queue)).toBe('10');
    expect(albumFinished(new Set(['2', '3', '4']), t('4'), queue)).toBe('10');
  });

  it('is not a skip through, a song in the middle, or a single', () => {
    expect(albumFinished(new Set(['4']), t('4'), queue)).toBeNull();
    expect(albumFinished(new Set(['1', '2', '3']), t('3'), queue)).toBeNull();
    expect(albumFinished(new Set(['9']), t('9', '20'), queue)).toBeNull();
    expect(
      albumFinished(new Set(['1']), { type: 'movie', id: '1', title: 'x', parentId: '10' }, queue),
    ).toBeNull();
  });
});

describe('the library sorts by stars', () => {
  it('puts the highest first and the unrated after, A to Z', () => {
    const items = [
      { id: 1, title: 'Brazil', year: 1985, rating: 7, added_at: null },
      { id: 2, title: 'The Abyss', year: 1989, rating: 7, added_at: null },
      { id: 3, title: 'Heat', year: 1995, rating: 8, added_at: null },
    ];
    const stars = new Map([
      ['3', 4.5],
      ['1', 2],
    ]);
    expect(sortTitles(items, 'mine', stars).map((x) => x.id)).toEqual([3, 1, 2]);
    expect(sortTitles(items, 'server', undefined).map((x) => x.id)).toEqual([2, 1, 3]);
  });
});

describe('Reviews on your server', () => {
  it('blurs spoilers until tapped, and shows the score and your own on top', async () => {
    api.get.mockImplementation((url: string) => {
      if (url === 'player/social') return Promise.resolve({ enabled: true, prefs: {} });
      return Promise.resolve(
        page({
          mine: review(1, { mine: true, profile: { name: 'Ada' }, body: 'my take', shared: false }),
          reviews: [review(2, { spoiler: true, body: 'the twist is' }), review(3)],
          total: 2,
          rating: 4.5,
          server: { average: 4.2, count: 5, distribution: { '4.5': 3, '4': 2 } },
        }),
      );
    });
    wrap(<ServerReviews kind="movie" id="7" title="Heat" />);
    expect(await screen.findByText('Reviews on your server')).toBeTruthy();
    expect(screen.getByText('4.2')).toBeTruthy();
    expect(screen.getByText('5 ratings')).toBeTruthy();
    expect(screen.getByText('my take')).toBeTruthy();
    expect(screen.getByText('Only you')).toBeTruthy();
    const spoiler = screen.getByRole('button', { name: /has spoilers/i });
    expect(spoiler.textContent).toContain('Spoilers · tap to read');
    fireEvent.click(spoiler);
    expect(screen.getByText('the twist is')).toBeTruthy();
    // your own: Edit and Delete; someone else's: Helpful, no Take down for a member
    expect(screen.getByText('Edit')).toBeTruthy();
    expect(screen.getAllByText('Delete').length).toBe(1);
    expect(screen.queryByText('Take down')).toBeNull();
    expect(screen.getAllByRole('button', { name: /^Helpful/ }).length).toBe(2);
  });

  it('gives an admin Take down on others', async () => {
    api.get.mockImplementation((url: string) =>
      Promise.resolve(
        url === 'player/social'
          ? { enabled: true, prefs: {} }
          : page({
              reviews: [review(2)],
              total: 1,
              can: { rate: true, review: true, words: true, moderate: true },
            }),
      ),
    );
    wrap(<ServerReviews kind="movie" id="7" title="Heat" />);
    expect(await screen.findByText('Take down')).toBeTruthy();
  });

  it('draws nothing for the guest when there is nothing to read', async () => {
    api.get.mockImplementation((url: string) =>
      Promise.resolve(
        url === 'player/social'
          ? { enabled: false }
          : page({ can: { rate: false, review: false, words: false, moderate: false } }),
      ),
    );
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { container } = render(
      <QueryClientProvider client={qc}>
        <ServerReviews kind="movie" id="7" title="Heat" />
      </QueryClientProvider>,
    );
    // loaded, not just still loading
    await vi.waitFor(() =>
      expect(qc.getQueryState(['player', 'reviews', 'movie', '7', 'newest'])?.status).toBe(
        'success',
      ),
    );
    await act(async () => {
      await Promise.resolve();
    });
    expect(container.innerHTML).toBe('');
  });

  it('keeps a kid to stars', async () => {
    api.get.mockImplementation((url: string) =>
      Promise.resolve(
        url === 'player/social'
          ? { enabled: true, prefs: {} }
          : page({ can: { rate: true, review: true, words: false, moderate: false } }),
      ),
    );
    api.put.mockResolvedValue({ review: review(5, { mine: true }), server: {} });
    wrap(<ServerReviews kind="movie" id="7" title="Heat" />);
    fireEvent.click(await screen.findByText('Rate and review Heat'));
    expect(screen.queryByLabelText('Your review')).toBeNull();
    expect(screen.getByText('Reviews on this profile are stars only.')).toBeTruthy();
    fireEvent.keyDown(screen.getByRole('slider'), { key: 'End' });
    fireEvent.click(screen.getByText('Post'));
    await act(async () => {
      await Promise.resolve();
    });
    const [url, opts] = api.put.mock.calls[0] as [string, { json: Record<string, unknown> }];
    expect(url).toBe('player/reviews/movie/7');
    expect(opts.json.rating).toBe(5);
    expect('body' in opts.json).toBe(false);
  });
});

describe('rate it?', () => {
  it('asks when the server says so, and rates in one tap', async () => {
    api.post.mockResolvedValue({
      ask: true,
      item_type: 'movie',
      item_id: '7',
      title: 'Heat',
      subtitle: null,
      artwork: null,
      href: '/player/movies/7',
    });
    api.put.mockResolvedValue({ rating: 4, server: {} });
    wrap(<RatePromptHost />);
    await act(async () => {
      window.dispatchEvent(
        new CustomEvent(FINISHED_EVENT, {
          detail: { item: { type: 'movie', id: '7', title: 'Heat' }, queue: [] },
        }),
      );
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(await screen.findByText('Rate Heat?')).toBeTruthy();
    expect(api.post.mock.calls[0]?.[0]).toBe('player/ratings/prompt');
    fireEvent.keyDown(screen.getByRole('slider'), { key: 'End' });
    expect(await screen.findByText('You gave Heat 5')).toBeTruthy();
    expect(api.put.mock.calls[0]?.[0]).toBe('player/ratings/movie/7');
  });

  it('asks nothing for a song, or when the server says no', async () => {
    api.post.mockResolvedValue({ ask: false });
    wrap(<RatePromptHost />);
    await act(async () => {
      window.dispatchEvent(
        new CustomEvent(FINISHED_EVENT, {
          detail: { item: { type: 'track', id: '1', title: 'x', parentId: '10' }, queue: [] },
        }),
      );
      window.dispatchEvent(
        new CustomEvent(FINISHED_EVENT, {
          detail: { item: { type: 'home', id: '8', title: 'Beach day' }, queue: [] },
        }),
      );
      // a youtube video never asks: the server isn't even called
      window.dispatchEvent(
        new CustomEvent(FINISHED_EVENT, {
          detail: { item: { type: 'youtube', id: 'abc', title: 'A video' }, queue: [] },
        }),
      );
      window.dispatchEvent(
        new CustomEvent(FINISHED_EVENT, {
          detail: { item: { type: 'episode', id: '5', title: 'Pilot' }, queue: [] },
        }),
      );
      await Promise.resolve();
    });
    expect(
      api.post.mock.calls.map((c) => (c[1] as { json: { item_type: string } }).json.item_type),
    ).toEqual(['episode']);
    expect(screen.queryByRole('status')).toBeNull();
  });

  it("Don't ask me turns the question off", async () => {
    api.put.mockResolvedValue({
      prefs: { see: 'everyone', tell_sender: true, rate_prompt: false },
    });
    wrap(<RatePromptHost />);
    act(() =>
      showRatePrompt({
        item_type: 'movie',
        item_id: '7',
        title: 'Heat',
        subtitle: null,
        artwork: null,
        href: '/player/movies/7',
      }),
    );
    fireEvent.click(screen.getByText("Don't ask me"));
    expect(screen.queryByText('Rate Heat?')).toBeNull();
    const [url, opts] = api.put.mock.calls[0] as [string, { json: Record<string, unknown> }];
    expect(url).toBe('player/social/prefs');
    expect(opts.json).toEqual({ rate_prompt: false });
  });
});

describe('how the stars fall', () => {
  const server = (distribution: Record<string, number>) => ({
    average: 4,
    count: Object.values(distribution).reduce((a, b) => a + b, 0),
    distribution,
  });

  it('says each half star in words', () => {
    expect(halfStars('0.5')).toBe('½★');
    expect(halfStars('4')).toBe('4★');
    expect(halfStars('4.5')).toBe('4½★');
    expect(gaveWords(12, '4')).toBe('12 people gave 4★');
    expect(gaveWords(1, '3.5')).toBe('1 person gave 3½★');
    expect(gaveWords(0, '1')).toBe('Nobody gave 1★');
  });

  it('says only what is true before you point', () => {
    const c = (d: Record<string, number>) =>
      ['0.5', '1', '1.5', '2', '2.5', '3', '3.5', '4', '4.5', '5'].map((k) => d[k] ?? 0);
    expect(restingWords(c({ '4': 1 }))).toBe('1 person gave 4★');
    expect(restingWords(c({ '3.5': 1, '4': 1, '4.5': 1, '5': 1 }))).toBe('From 3½★ to 5★');
    expect(restingWords(c({ '3': 3, '4': 9, '4.5': 6 }))).toBe('Most gave 4★');
    expect(restingWords(c({}))).toBe('');
  });

  it('sizes each bar against the biggest, nobody is no bar', () => {
    expect(barHeights({ '4': 1 })).toEqual([0, 0, 0, 0, 0, 0, 0, 100, 0, 0]);
    expect(barHeights({ '3.5': 1, '4': 1, '4.5': 2, '5': 1 })).toEqual([
      0, 0, 0, 0, 0, 0, 50, 50, 100, 50,
    ]);
    expect(barHeights({})).toEqual([0, 0, 0, 0, 0, 0, 0, 0, 0, 0]);
  });

  it('is labelled at the ends and reads a bar on hover, focus or tap', () => {
    render(<Distribution server={server({ '3': 2, '4': 12, '5': 6 })} />);
    expect(screen.getByText('½★')).toBeTruthy();
    expect(screen.getByText('5★')).toBeTruthy();
    expect(screen.getByText('Most gave 4★')).toBeTruthy();
    const bar = screen.getByRole('button', { name: '12 people gave 4★' });
    expect((bar.firstChild as HTMLElement).style.height).toBe('100%');
    const three = screen.getByRole('button', { name: '2 people gave 3★' });
    expect((three.firstChild as HTMLElement).style.height).toBe('17%');
    // hover then click (a mouse) keeps it, it doesn't toggle back off
    fireEvent.pointerEnter(three, { pointerType: 'mouse' });
    fireEvent.click(three);
    expect(screen.getByText('2 people gave 3★', { selector: 'p' })).toBeTruthy();
    fireEvent.blur(three);
    expect(screen.getByText('Most gave 4★')).toBeTruthy();
    fireEvent.focus(screen.getByRole('button', { name: 'Nobody gave ½★' }));
    expect(screen.getByText('Nobody gave ½★', { selector: 'p' })).toBeTruthy();
    expect(screen.getAllByRole('button').length).toBe(10);
  });
});

describe('Rate… in the menu', () => {
  const base = { x: 0, y: 0, title: 'Laser Beam', subtitle: 'Low', artwork: null };

  it('rates a song by its library id, and an album', () => {
    expect(
      rateFor({ ...base, kind: 'track', id: '100', href: '/player/music/album/10' }, null),
    ).toEqual({
      kind: 'track',
      id: '100',
      meta: { title: 'Laser Beam', subtitle: 'Low', artwork: null, href: '/player/music/album/10' },
    });
    expect(rateFor({ ...base, kind: 'album', id: '10' }, null)?.kind).toBe('album');
  });

  it("isn't offered for what can't be rated", () => {
    expect(rateFor({ ...base, kind: 'track', id: null }, null)).toBeNull();
    expect(rateFor({ ...base, kind: 'track', id: '100', owned: false }, null)).toBeNull();
    expect(rateFor({ ...base, kind: 'season', id: '5:2' }, null)).toBeNull();
    expect(rateFor({ ...base, kind: 'other', id: '1' }, null)).toBeNull();
    // youtube has no rating anywhere: no Rate… in its menu
    expect(rateFor({ ...base, kind: 'youtube', id: 'abc' }, null)).toBeNull();
    expect(rateFor({ ...base, kind: 'podcast', id: '9' }, null)).toBeNull();
    expect(
      rateFor({ ...base, kind: 'podcast', id: '9' }, { type: 'podcast_episode', id: 'ep-1' })?.id,
    ).toBe('ep-1');
  });

  it('the sheet sets the same rating the music apps read', async () => {
    api.get.mockResolvedValue({
      rating: null,
      server: { average: null, count: 0, distribution: {} },
      reviews: 0,
      can: { rate: true, review: true, words: true, moderate: false },
    });
    api.put.mockResolvedValue({
      rating: 4.5,
      server: { average: 4.5, count: 1, distribution: {} },
    });
    wrap(<RateSheetHost />);
    act(() =>
      openRateSheet({ kind: 'track', id: '100', meta: { title: 'Laser Beam', subtitle: 'Low' } }),
    );
    expect(await screen.findByText('Rate Laser Beam')).toBeTruthy();
    expect(screen.getByText('The same stars your music apps show.')).toBeTruthy();
    const slider = await screen.findByRole('slider');
    await vi.waitFor(() => expect(slider.getAttribute('aria-disabled')).toBeNull());
    fireEvent.keyDown(slider, { key: 'End' });
    await vi.waitFor(() => expect(api.put).toHaveBeenCalled());
    const [url, opts] = api.put.mock.calls[0] as [string, { json: Record<string, unknown> }];
    expect(url).toBe('player/ratings/track/100');
    expect(opts.json.rating).toBe(5);
    act(() => closeRateSheet());
  });
});

describe('the rate-it card says what you finished', () => {
  it('names it, says you just finished it, and links to its page', () => {
    wrap(<RatePromptHost />);
    act(() =>
      showRatePrompt({
        item_type: 'podcast_episode',
        item_id: 'ep-9',
        title: 'The making of Heat',
        subtitle: 'Behind the scenes',
        artwork: null,
        href: '/player/podcasts/4',
      }),
    );
    expect(screen.getByText('You just finished · Behind the scenes')).toBeTruthy();
    const link = screen.getByText('Rate The making of Heat?').closest('a');
    expect(link?.getAttribute('href')).toBe('/player/podcasts/4');
  });
});

describe('the wiring', () => {
  it('the menu offers Rate and the shell draws its sheet and the rate-it card', async () => {
    const menu = (await import('../context-menu.tsx?raw')).default;
    const shell = (await import('../shell.tsx?raw')).default;
    // the item itself, not the import
    expect(menu).toMatch(
      /key: 'rate',\s+label: 'Rate…',[\s\S]{0,80}run: \(\) => openRateSheet\(rate\)/,
    );
    // anywhere but a title page's own ⋯ (that page has Rate with its main buttons)
    expect(menu).toMatch(/const rate = social && !target\.page \? rateFor\(target, info\) : null;/);
    // the menu's own windows are one group: the manager's Social page has them too
    const windows = (await import('../menu-hosts.tsx?raw')).default;
    expect(windows).toMatch(/^\s*<RateSheetHost \/>\s*$/m);
    expect(shell).toMatch(/^\s*<MenuHosts \/>\s*$/m);
    expect(shell).toMatch(/^\s*<RatePromptHost \/>\s*$/m);
  });
});

describe('quick changes save in order', () => {
  it('sends one after another and only the newest answer counts', async () => {
    const order: number[] = [];
    let release: (() => void) | null = null;
    api.put.mockImplementation((_url: string, opts: { json: { rating: number } }) => {
      order.push(opts.json.rating);
      // the first answer is slow: the second must still wait for it
      if (opts.json.rating === 5)
        return new Promise((res) => {
          release = () => res({ rating: 5, server: {} });
        });
      return Promise.resolve({ rating: opts.json.rating, server: {} });
    });
    const a = saveInOrder('track', '77', 5);
    const b = saveInOrder('track', '77', 4.5);
    await Promise.resolve();
    await Promise.resolve();
    expect(order).toEqual([5]);
    release!();
    const [ga, gb] = await Promise.all([a, b]);
    expect(order).toEqual([5, 4.5]);
    expect(ga.stale).toBe(true);
    expect(gb.stale).toBe(false);
  });
});

describe('arrow keys on the stars', () => {
  it('the stars keep left and right; up and down still move on', () => {
    const slider = document.createElement('div');
    slider.setAttribute('role', 'slider');
    expect(ownsArrow(slider, 'left')).toBe(true);
    expect(ownsArrow(slider, 'right')).toBe(true);
    expect(ownsArrow(slider, 'up')).toBe(false);
    expect(ownsArrow(slider, 'down')).toBe(false);
    // a field keeps its caret, a plain button doesn't keep anything
    expect(ownsArrow(document.createElement('input'), 'left')).toBe(true);
    expect(ownsArrow(document.createElement('input'), 'down')).toBe(false);
    expect(ownsArrow(document.createElement('button'), 'left')).toBe(false);
    expect(ownsArrow(null, 'left')).toBe(false);
  });

  it('a dial has left and right, a dot that goes everywhere has all four', () => {
    const at = document.createElement('div');
    at.dataset.ownArrows = 'sideways';
    expect(['left', 'right', 'up', 'down'].map((d) => ownsArrow(at, d))).toEqual([
      true,
      true,
      false,
      false,
    ]);
    at.dataset.ownArrows = '';
    expect(['left', 'right', 'up', 'down'].every((d) => ownsArrow(at, d))).toBe(true);
  });

  it('the remote navigation asks before taking an arrow', async () => {
    const src = (await import('../use-spatial-nav.ts?raw')).default;
    expect(src).toMatch(/^\s*if \(ownsArrow\(active, dir\)\) return;\s*$/m);
  });
});

describe('Rate with the main buttons', () => {
  const rated = (rating: number | null, rate = true) => ({
    rating,
    server: { average: null, count: 0, distribution: {} },
    reviews: 0,
    can: { rate, review: rate, words: rate, moderate: false },
  });

  it('says ½ stars the short way', () => {
    expect(halfText(4.5)).toBe('4½');
    expect(halfText(4)).toBe('4');
    expect(halfText(0.5)).toBe('½');
  });

  it('reads Rate until you rate, then your stars, and opens the sheet', async () => {
    api.get.mockResolvedValue(rated(null));
    const { unmount } = wrap(
      <>
        <RateButton kind="movie" id="7" meta={{ title: 'Heat' }} />
        <RateSheetHost />
      </>,
    );
    const btn = await screen.findByRole('button', { name: 'Rate Heat' });
    expect(btn.textContent).toBe('☆Rate');
    fireEvent.click(btn);
    expect(await screen.findByRole('dialog', { name: 'Rate Heat' })).toBeTruthy();
    act(() => closeRateSheet());
    unmount();
    api.get.mockResolvedValue(rated(4.5));
    wrap(<RateButton kind="movie" id="7" meta={{ title: 'Heat' }} />);
    const set = await screen.findByRole('button', { name: /Your rating: 4.5 stars/ });
    expect(set.textContent).toBe('★4½');
    expect(set.getAttribute('aria-pressed')).toBe('true');
  });

  it('is not there for the guest', async () => {
    api.get.mockResolvedValue(rated(null, false));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { container } = render(
      <QueryClientProvider client={qc}>
        <RateButton kind="movie" id="7" meta={{ title: 'Heat' }} />
      </QueryClientProvider>,
    );
    await vi.waitFor(() =>
      expect(qc.getQueryState(['player', 'rating', 'movie', '7'])?.status).toBe('success'),
    );
    expect(container.innerHTML).toBe('');
  });

  it('sits beside Watchlist on the film and show pages, and the hero has no second star row', async () => {
    const movie = (await import('../../movies/$movieId.tsx?raw')).default;
    const show = (await import('../../tv/$showId.tsx?raw')).default;
    expect(movie).toMatch(/<WatchlistButton kind="movie" id=\{id\} \/>\s*<RateButton kind="movie"/);
    expect(show).toMatch(/<WatchlistButton kind="show" id=\{id\} \/>\s*<RateButton kind="show"/);
    for (const src of [movie, show]) expect(src).not.toMatch(/<YourRating/);
    for (const page of [
      '../../music/album.$albumId.tsx?raw',
      '../../audiobooks/$asin.tsx?raw',
      '../../tv/$showId_.episode.$episodeId.tsx?raw',
    ])
      expect((await import(/* @vite-ignore */ page)).default).toMatch(/<RateButton\s/);
  });
});
