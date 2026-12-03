/**
 * resume or start over in the player: the "Resumed at" chip shows for a few
 * seconds and restarts on one click, the ask sheet plays the answer (or
 * nothing when closed), the start over button is for long things only, and
 * a title page shows Resume + Start over only with a place saved.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { PlayerState } from '../../-engine/engine';

const engine = vi.hoisted(() => ({
  startOver: vi.fn(),
  dismissResumed: vi.fn(),
  answerResume: vi.fn(),
  stop: vi.fn(),
}));
const live = vi.hoisted(() => ({ state: null as unknown }));

vi.mock('./use-player', () => ({
  getEngine: () => engine,
  usePlayer: () => live.state,
  playItems: vi.fn(),
  playFromStart: vi.fn(),
}));
vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => vi.fn(),
  Link: ({ children }: { children: React.ReactNode }) => <a>{children}</a>,
}));

import { CHIP_MS } from '../../-engine/resume';
import { ResumePlay } from '../kit';
import { ResumeAsk, ResumeChip, StartOverButton } from './resume';

function state(over: Partial<PlayerState> = {}): PlayerState {
  return {
    item: { type: 'movie', id: '5', title: 'Heat' },
    kind: 'video',
    status: 'playing',
    position: 2531,
    duration: 6000,
    live: false,
    resumed: { at: 2530, key: 'movie:5', since: 1 },
    resumeAsk: null,
    ...over,
  } as unknown as PlayerState;
}

beforeEach(() => {
  for (const fn of Object.values(engine)) fn.mockClear();
});
afterEach(() => vi.useRealTimers());

describe('the resumed chip', () => {
  it('says where it picked up, and one click starts over', () => {
    render(<ResumeChip state={state()} place="video" />);
    expect(screen.getByRole('status').textContent).toContain('Resumed at 42:10');
    fireEvent.click(screen.getByRole('button', { name: 'Start over' }));
    expect(engine.startOver).toHaveBeenCalledTimes(1);
  });

  it('fades on its own after a few seconds', () => {
    vi.useFakeTimers();
    render(<ResumeChip state={state()} place="video" />);
    act(() => {
      vi.advanceTimersByTime(CHIP_MS - 100);
    });
    expect(engine.dismissResumed).not.toHaveBeenCalled();
    act(() => {
      vi.advanceTimersByTime(200);
    });
    expect(engine.dismissResumed).toHaveBeenCalledTimes(1);
  });

  it('focused when its time is up, it waits for focus to leave (a remote is on it)', () => {
    vi.useFakeTimers();
    render(
      <>
        <ResumeChip state={state()} place="video" />
        <button type="button">elsewhere</button>
      </>,
    );
    const chipButton = screen.getByRole('button', { name: 'Start over' });
    chipButton.focus();
    act(() => {
      vi.advanceTimersByTime(CHIP_MS + 10);
    });
    expect(engine.dismissResumed).not.toHaveBeenCalled();
    fireEvent.blur(chipButton, {
      relatedTarget: screen.getByRole('button', { name: 'elsewhere' }),
    });
    expect(engine.dismissResumed).toHaveBeenCalledTimes(1);
  });

  it('shows nothing with no resume, for another item, or live', () => {
    const { container, rerender } = render(
      <ResumeChip state={state({ resumed: null })} place="video" />,
    );
    expect(container.textContent).toBe('');
    rerender(
      <ResumeChip state={state({ resumed: { at: 99, key: 'movie:6', since: 2 } })} place="video" />,
    );
    expect(container.textContent).toBe('');
    rerender(<ResumeChip state={state({ live: true })} place="video" />);
    expect(container.textContent).toBe('');
  });
});

describe('the start over button', () => {
  it('is there for a movie, a book, a video; not a song or a live channel', () => {
    const { rerender } = render(<StartOverButton state={state()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Start over' }));
    expect(engine.startOver).toHaveBeenCalledTimes(1);
    rerender(
      <StartOverButton state={state({ item: { type: 'audiobook', id: 'B1', title: 'B' } })} />,
    );
    expect(screen.queryByRole('button', { name: 'Start over' })).not.toBeNull();
    rerender(<StartOverButton state={state({ item: { type: 'track', id: '1', title: 'T' } })} />);
    expect(screen.queryByRole('button', { name: 'Start over' })).toBeNull();
    rerender(<StartOverButton state={state({ live: true })} />);
    expect(screen.queryByRole('button', { name: 'Start over' })).toBeNull();
  });
});

describe('the ask sheet', () => {
  it('offers Resume (focused) and Start over, and plays the answer', () => {
    live.state = state({ resumed: null, resumeAsk: { at: 2530, key: 'movie:5' } });
    render(<ResumeAsk />);
    const resume = screen.getByRole('button', { name: /Resume 42:10/ });
    expect(document.activeElement).toBe(resume);
    fireEvent.click(screen.getByRole('button', { name: /Start over/ }));
    expect(engine.answerResume).toHaveBeenCalledWith('start');
    fireEvent.click(resume);
    expect(engine.answerResume).toHaveBeenCalledWith('resume');
  });

  it('closing it plays nothing', () => {
    live.state = state({ resumed: null, resumeAsk: { at: 2530, key: 'movie:5' } });
    render(<ResumeAsk />);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(engine.stop).toHaveBeenCalledTimes(1);
    expect(engine.answerResume).not.toHaveBeenCalled();
  });

  it('on autoplay it says it will resume on its own', () => {
    live.state = state({ resumed: null, resumeAsk: { at: 2530, key: 'movie:5', auto: true } });
    render(<ResumeAsk />);
    expect(screen.getByRole('dialog').textContent).toContain('resumes on its own');
  });

  it("isn't there unless the player is asking", () => {
    live.state = state({ resumeAsk: null });
    render(<ResumeAsk />);
    expect(screen.queryByRole('dialog')).toBeNull();
  });
});

describe('a title page play', () => {
  function mount(at: number | null, onPlay = vi.fn()) {
    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <ResumePlay at={at} onPlay={onPlay} />
      </QueryClientProvider>,
    );
    return onPlay;
  }

  it('no place saved: just Play, and the player decides', () => {
    const onPlay = mount(null);
    expect(screen.queryByRole('button', { name: /Start over/ })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Play' }));
    expect(onPlay).toHaveBeenCalledWith();
  });

  it('partway: Resume 42:10 and Start over side by side', () => {
    const onPlay = mount(2530);
    expect(screen.queryByRole('button', { name: 'Play' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Resume 42:10' }));
    expect(onPlay).toHaveBeenLastCalledWith('saved');
    fireEvent.click(screen.getByRole('button', { name: 'Start over' }));
    expect(onPlay).toHaveBeenLastCalledWith('start');
  });
});

describe('wired in', () => {
  it('the full player, the bar and the shell mount the chip, the button and the sheet', async () => {
    const full = (await import('./video-player.tsx?raw')).default;
    const bar = (await import('./transport-bar.tsx?raw')).default;
    const shell = (await import('../shell.tsx?raw')).default;
    expect(full).toMatch(/<ResumeChip state=\{state\} place="video" \/>/);
    expect(full).toMatch(/<StartOverButton state=\{state\} \/>/);
    expect(bar).toMatch(/<ResumeChip state=\{state\} place="bar" \/>/);
    expect(bar).toMatch(/<StartOverButton state=\{state\} \/>/);
    expect(shell).toMatch(/<ResumeAsk \/>/);
  });
});
