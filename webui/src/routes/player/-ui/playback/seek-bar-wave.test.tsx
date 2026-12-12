/**
 * the wavy timeline (the app's): the watched part ripples while a video
 * plays, lies flat when paused or dragged, and isn't there at all for a bar
 * that didn't ask for it (music, the transport bar).
 */

import { fireEvent, render } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { SeekBar } from './seek-bar';

const wave = (c: HTMLElement) => c.querySelector('[class*="seekWave"]');

describe('the wavy timeline', () => {
  it('ripples while playing, as wide as what was watched', () => {
    const { container } = render(
      <SeekBar position={30} duration={120} onSeek={() => {}} wavy size="large" />,
    );
    const w = wave(container) as HTMLElement;
    expect(w).not.toBeNull();
    expect(w.dataset.on).toBe('true');
    expect(w.style.width).toBe('25%');
    expect(w.getAttribute('aria-hidden')).toBe('true');
  });

  it('lies flat when paused', () => {
    const { container } = render(
      <SeekBar position={30} duration={120} onSeek={() => {}} wavy={false} />,
    );
    expect((wave(container) as HTMLElement).dataset.on).toBeUndefined();
  });

  it('lies flat while dragged', () => {
    const { container } = render(<SeekBar position={30} duration={120} onSeek={vi.fn()} wavy />);
    const slider = container.querySelector('[role="slider"]') as HTMLElement;
    slider.setPointerCapture = () => {};
    slider.releasePointerCapture = () => {};
    fireEvent.pointerDown(slider, { clientX: 10, pointerId: 1 });
    expect((wave(container) as HTMLElement).dataset.on).toBeUndefined();
  });

  it('is not there for a bar that never asked, or an unknown length', () => {
    expect(
      wave(render(<SeekBar position={30} duration={120} onSeek={() => {}} />).container),
    ).toBeNull();
    expect(
      wave(render(<SeekBar position={0} duration={0} onSeek={() => {}} wavy />).container),
    ).toBeNull();
  });
});
