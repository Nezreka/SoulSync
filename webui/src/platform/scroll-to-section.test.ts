import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { scrollToSection } from './scroll-to-section';

/** a page 780 high with a section at `top`. `glide` says where a smooth scroll ends up */
function page(top: number, glide: (to: number) => number) {
  const state = { top, height: 9000 };
  const scroller = document.createElement('div');
  scroller.style.overflowY = 'auto';
  const target = document.createElement('section');
  scroller.append(target);
  document.body.append(scroller);
  Object.defineProperties(scroller, {
    clientHeight: { value: 780 },
    scrollHeight: { get: () => state.height },
  });
  scroller.getBoundingClientRect = () => ({ top: 0 }) as DOMRect;
  target.getBoundingClientRect = () => ({ top: state.top - scroller.scrollTop }) as DOMRect;
  const calls: string[] = [];
  scroller.scrollTo = ((o: ScrollToOptions) => {
    calls.push(String(o.behavior));
    scroller.scrollTop = o.behavior === 'smooth' ? glide(o.top!) : o.top!;
  }) as typeof scroller.scrollTo;
  return { state, scroller, target, calls };
}

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  vi.runAllTimers();
  vi.useRealTimers();
  document.body.replaceChildren();
});

describe('scrollToSection', () => {
  it('goes the rest when the page grew on the way', () => {
    const p = page(3000, (to) => to);
    scrollToSection(p.target);
    expect(p.scroller.scrollTop).toBe(3000);
    p.state.top = 3600;
    vi.advanceTimersByTime(2000);
    expect(p.scroller.scrollTop).toBe(3600);
    expect(p.calls).toEqual(['smooth', 'smooth']);
  });

  it('jumps when the browser drops the glide', () => {
    const p = page(3000, () => 0);
    scrollToSection(p.target);
    expect(p.scroller.scrollTop).toBe(0);
    vi.advanceTimersByTime(600);
    expect(p.scroller.scrollTop).toBe(3000);
    expect(p.calls).toEqual(['smooth', 'instant']);
  });

  it('lets go as soon as someone scrolls', () => {
    const p = page(3000, (to) => to);
    scrollToSection(p.target);
    window.dispatchEvent(new Event('touchstart'));
    p.scroller.scrollTop = 100;
    vi.advanceTimersByTime(5000);
    expect(p.scroller.scrollTop).toBe(100);
  });

  it('is content with the end of the page', () => {
    const p = page(8800, () => 9000 - 780);
    scrollToSection(p.target);
    vi.advanceTimersByTime(6000);
    expect(p.calls).toEqual(['smooth']);
  });
});
