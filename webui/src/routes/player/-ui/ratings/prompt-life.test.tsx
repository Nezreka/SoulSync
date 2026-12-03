/**
 * a "rate it?" lives 30 seconds, holds while someone's using it, and picks
 * up where it was (not from the start) when they move away. the corner card
 * goes by the same clock.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, ...rest }: { children: unknown; className?: string; to?: string }) => (
    <a className={rest.className} href={rest.to}>
      {children as never}
    </a>
  ),
  useNavigate: () => () => undefined,
}));

vi.mock('@/app/api-client', () => ({
  apiClient: {},
  refusalText: async (_e: unknown, fallback: string) => fallback,
  readJson: async () => ({}),
}));

import { PROMPT_FADE_MS, PROMPT_LIFE_MS, resetPromptLives, usePromptLife } from './prompt-life';
import { RatePromptHost, showRatePrompt } from './rate-prompt';

function Card({ k, onGone }: { k: string | null; onGone: () => void }) {
  const life = usePromptLife(k, onGone);
  return (
    <div data-testid="card" data-leaving={life.leaving ? 'true' : undefined} {...life.handlers}>
      <button type="button">star</button>
      <button type="button">link</button>
    </div>
  );
}

const wait = (ms: number) => act(() => vi.advanceTimersByTime(ms));

beforeEach(() => {
  vi.useFakeTimers();
  resetPromptLives();
});
afterEach(() => {
  vi.useRealTimers();
});

describe('the clock', () => {
  it('goes after 30 seconds nobody used it, fading first', async () => {
    const gone = vi.fn();
    render(<Card k="movie:7" onGone={gone} />);
    await wait(PROMPT_LIFE_MS - 100);
    expect(gone).not.toHaveBeenCalled();
    await wait(100);
    expect(screen.getByTestId('card').dataset.leaving).toBe('true');
    await wait(PROMPT_FADE_MS);
    expect(gone).toHaveBeenCalledTimes(1);
  });

  it('holds while the pointer is on it, then carries on from where it was', async () => {
    const gone = vi.fn();
    render(<Card k="movie:7" onGone={gone} />);
    await wait(20_000);
    fireEvent.pointerEnter(screen.getByTestId('card'));
    await wait(120_000);
    expect(gone).not.toHaveBeenCalled();
    fireEvent.pointerLeave(screen.getByTestId('card'));
    // 10 seconds were left, not a fresh 30
    await wait(9_000);
    expect(screen.getByTestId('card').dataset.leaving).toBeUndefined();
    await wait(1_000 + PROMPT_FADE_MS);
    expect(gone).toHaveBeenCalledTimes(1);
  });

  it('holds while the focus is inside it (keys, a remote), moving inside it is not leaving', async () => {
    const gone = vi.fn();
    render(<Card k="movie:7" onGone={gone} />);
    const [star, link] = screen.getAllByRole('button');
    await wait(25_000);
    act(() => star!.focus());
    act(() => link!.focus());
    await wait(60_000);
    expect(gone).not.toHaveBeenCalled();
    expect(screen.getByTestId('card').dataset.leaving).toBeUndefined();
    act(() => link!.blur());
    await wait(5_000 + PROMPT_FADE_MS);
    expect(gone).toHaveBeenCalledTimes(1);
  });

  it('keeps the time left for the title when it comes back (credits to the end)', async () => {
    const gone = vi.fn();
    const view = render(<Card k="movie:7" onGone={gone} />);
    await wait(20_000);
    view.rerender(<Card k={null} onGone={gone} />);
    await wait(60_000);
    view.rerender(<Card k="movie:7" onGone={gone} />);
    await wait(10_000 + PROMPT_FADE_MS);
    expect(gone).toHaveBeenCalledTimes(1);
  });
});

describe('the corner card', () => {
  const ask = {
    item_type: 'audiobook' as const,
    item_id: '5',
    title: 'Dune',
    subtitle: null,
    artwork: null,
    href: '/player/audiobooks/5',
  };
  const host = () =>
    render(
      <QueryClientProvider client={new QueryClient()}>
        <RatePromptHost />
      </QueryClientProvider>,
    );

  afterEach(() => act(() => showRatePrompt(null)));

  it('stays 30 seconds, not 25', async () => {
    host();
    act(() => showRatePrompt(ask));
    await wait(29_000);
    expect(screen.getByText('Rate Dune?')).toBeTruthy();
    await wait(1_000 + PROMPT_FADE_MS);
    expect(screen.queryByText('Rate Dune?')).toBeNull();
  });

  it('a hover holds it and it carries on after, not forever and not from the start', async () => {
    host();
    act(() => showRatePrompt(ask));
    await wait(10_000);
    const card = screen.getByRole('status');
    fireEvent.pointerEnter(card);
    await wait(90_000);
    expect(screen.getByText('Rate Dune?')).toBeTruthy();
    fireEvent.pointerLeave(card);
    await wait(19_000);
    expect(screen.getByText('Rate Dune?')).toBeTruthy();
    await wait(1_000 + PROMPT_FADE_MS);
    expect(screen.queryByText('Rate Dune?')).toBeNull();
  });
});
