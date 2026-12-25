/** What a page says while its game is fullscreen (stage-overlay.tsx, use-stage-words.ts) */
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { StageOverlay } from './stage-overlay';
import { useStageWords } from './use-stage-words';

let say: (message: string) => void = () => {};
function Game({ fullscreen = true }: { fullscreen?: boolean }) {
  const [words, sayOnPicture] = useStageWords();
  say = sayOnPicture;
  return (
    <StageOverlay
      title="A game"
      fullscreen={fullscreen}
      shown={false}
      reconnecting={false}
      linkQuality="good"
      paused={false}
      words={words}
      actions={[]}
    />
  );
}
const said = () => document.querySelector('[data-stage-sign="words"]')?.textContent ?? '';
const after = (ms: number) => act(() => void vi.advanceTimersByTime(ms));

describe('what the page says over a fullscreen game', () => {
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it('is on the picture there, and only there', () => {
    const { rerender } = render(<Game />);
    act(() => say('State saved.'));
    expect(said()).toBe('State saved.');
    // in the window the banner or the toast says it
    rerender(<Game fullscreen={false} />);
    expect(screen.queryByText('State saved.')).toBeNull();
  });

  it('stays until it can be read, and the next one gets its whole time', () => {
    vi.useFakeTimers();
    render(<Game />);
    act(() => say('State saved.'));
    after(4400);
    expect(said()).toBe('State saved.');
    act(() => say('State loaded.'));
    after(4400);
    expect(said()).toBe('State loaded.');
    after(200);
    expect(said()).toBe('');
    act(() => say('long '.repeat(20)));
    after(8900);
    expect(said()).toContain('long');
    after(200);
    expect(said()).toBe('');
  });
});
