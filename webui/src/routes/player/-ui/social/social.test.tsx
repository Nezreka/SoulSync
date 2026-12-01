/**
 * the social layer's pieces: the reaction set, the tray, the heat ridge,
 * others' reactions floating up as playback passes them (never on a jump,
 * three at most), the send sheet naming who it goes to and who was left
 * out, and what the More menu sends.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { PlayerState } from '../../-engine/engine';
import type { Moments } from '../../-player.types';

const api = vi.hoisted(() => ({
  social: {
    enabled: true,
    capped: false,
    prefs: { see: 'everyone', tell_sender: true },
    reactions: [],
    quick: [],
    attribution: 'Animated emoji: Noto Animated Emoji by Google, CC BY 4.0',
  } as Record<string, unknown>,
  people: [
    { id: 2, name: 'Ada', last_sent: 10 },
    { id: 3, name: 'Ben' },
    { id: 4, name: 'Kid' },
  ],
  send: { sent: 1, to: ['Ada'], skipped: [] as string[] },
  posts: [] as { url: string; json: unknown }[],
}));

vi.mock('@/app/api-client', () => {
  const ok = (v: unknown) => ({ json: async () => v });
  return {
    refusalText: async (_e: unknown, fallback: string) => fallback,
    readJson: async (p: { json: () => Promise<unknown> }) => p.json(),
    apiClient: {
      get: (url: string) =>
        ok(
          url === 'player/social/people'
            ? { people: api.people }
            : url === 'player/social'
              ? api.social
              : {},
        ),
      post: (url: string, opts?: { json?: unknown }) => {
        api.posts.push({ url, json: opts?.json });
        return ok(url === 'player/social/send' ? api.send : { success: true });
      },
      put: () => ok({}),
      delete: () => ok({}),
      patch: () => ok({}),
    },
  };
});
vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => vi.fn(),
  Link: ({ children }: { children: React.ReactNode }) => <a>{children}</a>,
}));

function wrap(node: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

beforeEach(() => {
  api.posts = [];
  api.send = { sent: 1, to: ['Ada'], skipped: [] };
  api.social = { ...api.social, capped: false, enabled: true };
});

describe('the reaction set', () => {
  it('knows a reaction by id or by the emoji, and nothing else', async () => {
    const { reaction, REACTIONS, QUICK } = await import('./reactions');
    expect(REACTIONS).toHaveLength(18);
    expect(QUICK).toEqual(['joy', 'heart', 'fire', 'scream', 'sob', 'mindblown']);
    expect(reaction('fire')?.codepoint).toBe('1f525');
    expect(reaction('❤')?.id).toBe('heart');
    expect(reaction('❤️')?.id).toBe('heart');
    expect(reaction('banana')).toBeNull();
  });

  it('keeps only artwork the server will take', async () => {
    const { shareArtwork, moment } = await import('./reactions');
    expect(shareArtwork('/api/video/backdrop/movie/5?w=780')).toBe(
      '/api/video/backdrop/movie/5?w=780',
    );
    expect(shareArtwork(`${window.location.origin}/api/x?y=1`)).toBe('/api/x?y=1');
    expect(shareArtwork('https://image.tmdb.org/a.jpg')).toBe('https://image.tmdb.org/a.jpg');
    expect(shareArtwork('http://elsewhere.test/a.jpg')).toBeNull();
    expect(shareArtwork('javascript:alert(1)')).toBeNull();
    expect(moment(3725)).toBe('1:02:05');
    expect(moment(247)).toBe('4:07');
  });
});

describe('the tray', () => {
  it('shows the quick six, opens the other twelve, and picks by click or number', async () => {
    const { ReactionTray } = await import('./reaction-tray');
    const pick = vi.fn();
    const close = vi.fn();
    render(<ReactionTray onPick={pick} onClose={close} selected="fire" />);
    const tray = screen.getByRole('menu');
    expect(within(tray).getAllByRole('menuitemradio')).toHaveLength(6);
    expect(screen.getByRole('menuitemradio', { name: 'Fire' })).toHaveAttribute(
      'aria-checked',
      'true',
    );
    fireEvent.click(screen.getByRole('menuitem', { name: 'More reactions' }));
    expect(within(tray).getAllByRole('menuitemradio')).toHaveLength(18);
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Popcorn' }));
    expect(pick).toHaveBeenLastCalledWith('popcorn');
    fireEvent.keyDown(tray, { key: '1' });
    expect(pick).toHaveBeenLastCalledWith('joy');
    fireEvent.keyDown(tray, { key: 'Escape' });
    expect(close).toHaveBeenCalled();
  });

  it('draws the plain emoji until the animation is ready', async () => {
    const { AnimatedEmoji } = await import('./animated-emoji');
    const { container } = render(<AnimatedEmoji id="fire" label="Fire" />);
    expect(screen.getByRole('img', { name: 'Fire' })).toHaveTextContent('\u{1F525}');
    expect(container.querySelector('[data-ready]')).toBeNull();
  });
});

describe('the heat ridge', () => {
  it('is nothing without heat, and a closed smooth area with it', async () => {
    const { ridgePath } = await import('../playback/seek-bar');
    expect(ridgePath([0, 0, 0])).toBeNull();
    expect(ridgePath([])).toBeNull();
    const r = ridgePath([0, 0, 1, 0.5, 0, 0])!;
    expect(r.area.startsWith('M0,100')).toBe(true);
    expect(r.area.endsWith('Z')).toBe(true);
    expect(r.line).toContain('C');
    // the curve never dips below the bar
    const ys = [...r.line.matchAll(/[\d.]+,([\d.]+)/g)].map((m) => Number(m[1]));
    expect(Math.max(...ys)).toBeLessThanOrEqual(100);
    expect(Math.min(...ys)).toBeLessThan(50);
  });
});

describe('others reactions while watching', () => {
  const moments: Moments = {
    see: 'everyone',
    line: '',
    activity: { people: 4, reactions: 6, top: [] },
    reactions: [
      { id: 1, at: 10, emoji: 'fire', profile_id: 2, name: 'Ada', mine: false },
      { id: 2, at: 10.5, emoji: 'joy', profile_id: 3, name: 'Ben', mine: false },
      { id: 3, at: 11, emoji: 'sob', profile_id: 4, name: 'Cy', mine: false },
      { id: 4, at: 11.2, emoji: 'clap', profile_id: 5, name: 'Dee', mine: false },
      { id: 5, at: 11.3, emoji: 'clap', profile_id: 1, name: 'You', mine: true },
      { id: 6, at: 30, emoji: 'wow', profile_id: 6, name: 'Eve', mine: false },
    ],
  };
  const at = (position: number, status = 'playing') =>
    ({ position, status, duration: 100 }) as unknown as PlayerState;

  it('float up as playback passes them: three at most, never yours, never on a jump', async () => {
    vi.useFakeTimers();
    try {
      const { MomentsLayer } = await import('./moments');
      const view = render(<MomentsLayer state={at(9)} moments={moments} />);
      const rerender = (p: number, status?: string) =>
        view.rerender(<MomentsLayer state={at(p, status)} moments={moments} />);
      rerender(11.5);
      expect(screen.getByText('Ada')).toBeInTheDocument();
      expect(screen.getByText('Ben')).toBeInTheDocument();
      expect(screen.getByText('Cy')).toBeInTheDocument();
      expect(screen.queryByText('Dee')).toBeNull();
      expect(screen.queryByText('You')).toBeNull();
      // they drift off after a few seconds
      act(() => {
        vi.advanceTimersByTime(5000);
      });
      expect(screen.queryByText('Ada')).toBeNull();
      // a jump past Eve's moment is a seek, not playback
      rerender(31);
      expect(screen.queryByText('Eve')).toBeNull();
      // paused: nothing floats even as the position moves
      rerender(29, 'paused');
      rerender(30.5, 'paused');
      expect(screen.queryByText('Eve')).toBeNull();
      // and played through, it does
      rerender(29.5);
      rerender(30.5);
      expect(screen.getByText('Eve')).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('the send sheet', () => {
  it('names who it goes to, sends the moment, and says who was left out', async () => {
    api.send = { sent: 1, to: ['Ada'], skipped: ['Kid'] };
    const { SendSheetHost } = await import('./send-sheet');
    const { openSendSheet } = await import('./send-store');
    wrap(<SendSheetHost />);
    act(() =>
      openSendSheet({
        item: {
          item_type: 'movie',
          item_id: '5',
          title: 'Heat',
          artwork: '/api/video/backdrop/movie/5',
        },
        at: 3725,
      }),
    );
    const dialog = await screen.findByRole('dialog', { name: 'Send to' });
    expect(within(dialog).getByRole('radio', { name: 'From 1:02:05' })).toHaveAttribute(
      'aria-checked',
      'true',
    );
    const send = within(dialog).getByRole('button', { name: /Pick someone/ });
    expect(send).toBeDisabled();
    fireEvent.click(await within(dialog).findByRole('checkbox', { name: 'Ada' }));
    expect(within(dialog).getByRole('button', { name: /Send to Ada/ })).toBeEnabled();
    fireEvent.click(within(dialog).getByRole('checkbox', { name: 'Kid' }));
    expect(within(dialog).getByRole('button', { name: /Send to Ada and Kid/ })).toBeEnabled();
    fireEvent.change(within(dialog).getByPlaceholderText("Why they'll love it"), {
      target: { value: 'the bank scene' },
    });
    fireEvent.click(within(dialog).getByRole('menuitemradio', { name: 'Fire' }));
    fireEvent.click(within(dialog).getByRole('button', { name: /Send to Ada and Kid/ }));
    await screen.findByText('Sent to Ada');
    expect(screen.getByText(/Kid can't watch this one/)).toBeInTheDocument();
    const sent = api.posts.find((p) => p.url === 'player/social/send')!;
    expect(sent.json).toEqual({
      to: [2, 4],
      item: {
        item_type: 'movie',
        item_id: '5',
        title: 'Heat',
        artwork: '/api/video/backdrop/movie/5',
      },
      at: 3725,
      message: 'the bank scene',
      emoji: 'fire',
    });
  });

  it('sends from the start when asked, and has no note for a capped profile', async () => {
    api.social = { ...api.social, capped: true };
    const { SendSheetHost } = await import('./send-sheet');
    const { openSendSheet, closeSendSheet } = await import('./send-store');
    act(() => closeSendSheet());
    wrap(<SendSheetHost />);
    act(() =>
      openSendSheet({ item: { item_type: 'episode', item_id: '9', title: 'Pilot' }, at: 90 }),
    );
    const dialog = await screen.findByRole('dialog', { name: 'Send to' });
    await waitFor(() =>
      expect(within(dialog).queryByPlaceholderText("Why they'll love it")).toBeNull(),
    );
    fireEvent.click(within(dialog).getByRole('radio', { name: 'From the start' }));
    fireEvent.click(await within(dialog).findByRole('checkbox', { name: 'Ben' }));
    fireEvent.click(within(dialog).getByRole('button', { name: /Send to Ben/ }));
    await screen.findByText(/Sent to/);
    const sent = api.posts.find((p) => p.url === 'player/social/send')!;
    expect(sent.json).toMatchObject({ to: [3], at: null, emoji: null });
    expect((sent.json as { message?: string }).message).toBeUndefined();
  });
});

describe('the More menu', () => {
  it('sends what the card is, with its show, album or channel', async () => {
    const { shareFor } = await import('../context-menu');
    const base = { x: 0, y: 0, title: 'T' };
    expect(
      shareFor({ ...base, kind: 'episode', id: '55', href: '/player/tv/12?season=1' }, null),
    ).toMatchObject({ item_type: 'episode', item_id: '55', parent_id: '12' });
    expect(shareFor({ ...base, kind: 'movie', id: '7' }, null)?.artwork).toBe(
      '/api/video/backdrop/movie/7?w=780',
    );
    expect(
      shareFor(
        { ...base, kind: 'podcast', id: '3', href: '/player/podcasts/3' },
        {
          type: 'podcast_episode',
          id: 'guid-1',
        },
      ),
    ).toMatchObject({ item_type: 'podcast_episode', item_id: 'guid-1', parent_id: '3' });
    expect(shareFor({ ...base, kind: 'podcast', id: '3' }, null)).toBeNull();
    expect(shareFor({ ...base, kind: 'season', id: '3' }, null)).toBeNull();
    expect(shareFor({ ...base, kind: 'other', id: '3' }, null)).toBeNull();
  });
});
