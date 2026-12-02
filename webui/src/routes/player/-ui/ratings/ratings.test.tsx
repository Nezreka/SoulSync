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
  Link: ({ children, ...rest }: { children: unknown; className?: string }) => (
    <a className={rest.className}>{children as never}</a>
  ),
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
import { albumFinished, RatePromptHost, showRatePrompt } from './rate-prompt';
import { ServerReviews } from './reviews-section';
import { pointToStars, StarPicker, Stars } from './stars';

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
    expect(changes).toEqual([3.5, 2.5, 5, null]);
    rerender(<StarPicker value={0.5} onChange={(v) => changes.push(v)} />);
    fireEvent.keyDown(screen.getByRole('slider'), { key: 'ArrowLeft' });
    expect(changes.at(-1)).toBe(null);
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
