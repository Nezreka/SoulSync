import { act, cleanup, render, screen } from '@testing-library/react';
import { useRef } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useStageScreen } from './use-stage-screen';

function Stage({ pc }: { pc: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const { controlsShown, pointerShown } = useStageScreen({
    stageRef: ref,
    playing: false,
    mouseIsTheGames: pc,
  });
  return (
    <div ref={ref} data-testid="stage">
      {controlsShown ? 'controls' : 'none'} {pointerShown ? 'pointer' : 'still'}
    </div>
  );
}

/** the stage is what's fullscreen now */
function goFullscreen() {
  const stage = screen.getByTestId('stage');
  Object.defineProperty(document, 'fullscreenElement', { configurable: true, value: stage });
  act(() => void document.dispatchEvent(new Event('fullscreenchange')));
  return stage;
}

function move(stage: HTMLElement, y: number, kind = 'pointermove') {
  act(() => void stage.dispatchEvent(new MouseEvent(kind, { clientY: y, bubbles: true })));
  return stage.textContent;
}

describe('the controls over a fullscreen game', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    Reflect.deleteProperty(document, 'fullscreenElement');
  });

  it('come with any move, and go with the pointer once it is still', () => {
    render(<Stage pc={false} />);
    const stage = goFullscreen();
    act(() => void vi.advanceTimersByTime(3000));
    expect(stage.textContent).toBe('none still');
    expect(move(stage, 900)).toBe('controls pointer');
  });

  it("wait at the top edge on a PC: its own taskbar is never under 'End game'", () => {
    render(<Stage pc />);
    const stage = goFullscreen();
    // they show where they are first
    expect(move(stage, 900)).toBe('controls pointer');
    act(() => void vi.advanceTimersByTime(3000));
    expect(move(stage, 1070)).toBe('none pointer');
    expect(move(stage, 1070, 'pointerdown')).toBe('none pointer');
    expect(move(stage, 40)).toBe('none pointer');
    expect(move(stage, 2)).toBe('controls pointer');
    // on the way to a button, and away again
    expect(move(stage, 40)).toBe('controls pointer');
    expect(move(stage, 400)).toBe('none pointer');
  });
});
