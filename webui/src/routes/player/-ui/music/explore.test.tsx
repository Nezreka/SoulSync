import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';

import type { ExploreCard } from './explore-api';

import { MusicExplore } from './explore';

const said: Record<string, unknown>[] = [];
const notices: { text: string; action?: { label: string; run: () => void } | null }[] = [];
let menu: { extraActions?: { label: string; onSelect: () => void }[] } | null = null;

vi.mock('@tanstack/react-router', async (original) => ({
  ...(await original<object>()),
  Link: ({ to, children, onClick, className }: Record<string, never>) => (
    <a
      href={to}
      className={className}
      onClick={(e) => {
        e.preventDefault();
        (onClick as undefined | ((x: unknown) => void))?.(e);
      }}
    >
      {children}
    </a>
  ),
}));
vi.mock('../notice', () => ({
  notify: (text: string, _kind: string, action: never) => notices.push({ text, action }),
}));
vi.mock('../context-menu', () => ({
  openContextMenu: (target: never) => {
    menu = target;
  },
  MoreButton: ({ label, target }: { label: string; target: () => never }) => (
    <button type="button" aria-label={`More for ${label}`} onClick={() => (menu = target())} />
  ),
}));

const card = (id: string, extra: Partial<ExploreCard> = {}): ExploreCard => ({
  id,
  key: `explore-${id}`,
  title: `Card ${id}`,
  blurb: `About ${id}`,
  kind: 'scene',
  kind_label: 'Scene',
  ring: 'near',
  genres: ['jazz'],
  artists: ['One', 'Two', 'Three'],
  artist_count: 8,
  have: 3,
  tiles: [],
  suits_now: false,
  ...extra,
});

const CARDS = [
  card('new', { kind: 'yours', kind_label: 'Made for you', genres: [] }),
  card('a', { suits_now: true }),
  card('b', { ring: 'step', genres: ['metal'], have: 0 }),
  card('c', { ring: 'new', genres: ['metal'], have: 8 }),
];

let feed: Record<string, unknown>;

function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MusicExplore />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  said.length = 0;
  notices.length = 0;
  menu = null;
  feed = {
    day_part: 'evening',
    weekend: false,
    knows_you: true,
    genres: [
      { id: 'jazz', name: 'Jazz' },
      { id: 'metal', name: 'Metal' },
    ],
    cards: CARDS,
  };
  server.use(
    http.get('*/api/player/explore', () => HttpResponse.json({ success: true, ...feed })),
    http.post('*/api/player/explore/seen', async ({ request }) => {
      said.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ success: true });
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('explore', () => {
  it('puts what is close first, and what suits the hour', async () => {
    show();
    const near = await screen.findByRole('region', { name: 'Close to what you play' });
    expect(within(near).getByText('Card a')).toBeTruthy();
    expect(screen.getAllByRole('region').map((r) => r.getAttribute('aria-label'))).toEqual([
      'Drawn from what you play',
      'Good for the evening',
      'Close to what you play',
      'A step away from it',
      'New ground',
    ]);
    expect(within(near).getByText('3 of 8 in your library')).toBeTruthy();
    expect(screen.getByText('None here yet')).toBeTruthy();
    expect(screen.getByText('All in your library')).toBeTruthy();
    expect(screen.getAllByText('Card b')[0].closest('a')?.getAttribute('href')).toBe(
      '/player/music/discover/explore-b',
    );
  });

  it('picks by genre and by how far it is, together', async () => {
    show();
    fireEvent.click(await screen.findByRole('button', { name: 'Metal' }));
    expect(screen.queryByText('Card a')).toBeNull();
    expect(screen.getByText('Card b')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'New ground' }));
    expect(screen.queryByText('Card b')).toBeNull();
    expect(screen.getByText('Card c')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Jazz' }));
    expect(screen.getByText('Nothing like that')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Everything' }));
    expect(screen.getAllByText('Card a').length).toBeGreaterThan(0);
  });

  it('says what to do when nothing was played yet', async () => {
    feed.knows_you = false;
    show();
    expect(await screen.findByText(/Play some music/)).toBeTruthy();
    // near and far mean nothing then
    expect(screen.queryByRole('button', { name: 'Close to you' })).toBeNull();
  });

  it('hides a card, and brings it back', async () => {
    show();
    fireEvent.click((await screen.findAllByRole('button', { name: 'More for Card b' }))[0]);
    act(() => menu!.extraActions![0].onSelect());
    await waitFor(() => expect(screen.queryByText('Card b')).toBeNull());
    await waitFor(() => expect(notices[0]?.action?.label).toBe('Undo'));
    expect(said).toEqual([{ hidden: 'b' }]);
    act(() => notices[0].action!.run());
    expect((await screen.findAllByText('Card b')).length).toBeGreaterThan(0);
    expect(said[1]).toEqual({ back: 'b' });
    // the ones drawn for you change by themselves
    fireEvent.click(screen.getByRole('button', { name: 'More for Card new' }));
    expect(menu!.extraActions).toEqual([]);
  });

  it('keeps the card when hiding it could not be saved', async () => {
    server.use(
      http.post('*/api/player/explore/seen', () => new HttpResponse(null, { status: 500 })),
    );
    show();
    fireEvent.click((await screen.findAllByRole('button', { name: 'More for Card b' }))[0]);
    act(() => menu!.extraActions![0].onSelect());
    await waitFor(() => expect(notices.length).toBe(1));
    expect(screen.getAllByText('Card b').length).toBeGreaterThan(0);
  });

  it('tells what was on the screen for a moment, once', async () => {
    let look: (entries: { target: Element; isIntersecting: boolean }[]) => void = () => undefined;
    const watched: Element[] = [];
    vi.stubGlobal(
      'IntersectionObserver',
      class {
        constructor(cb: typeof look) {
          look = cb;
        }
        observe(el: Element) {
          watched.push(el);
        }
        unobserve() {}
        disconnect() {}
      },
    );
    show();
    await screen.findByRole('region', { name: 'New ground' });
    vi.useFakeTimers();
    const el = (id: string) => watched.find((w) => (w as HTMLElement).dataset.card === id)!;
    look([
      { target: el('a'), isIntersecting: true },
      { target: el('c'), isIntersecting: true },
    ]);
    // scrolled past before anybody could read it
    vi.advanceTimersByTime(300);
    look([{ target: el('c'), isIntersecting: false }]);
    vi.advanceTimersByTime(5000);
    look([{ target: el('a'), isIntersecting: true }]);
    vi.advanceTimersByTime(9000);
    vi.useRealTimers();
    await waitFor(() => expect(said).toEqual([{ shown: ['a'] }]));
  });
});
