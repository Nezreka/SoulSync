/**
 * scroll the page to a section, and arrive there (#3045).
 *
 * `scrollIntoView` aims once. sections on the way only get their real height
 * when they come near the screen, so the target moves on and the page stops
 * short of it. and a glide the browser drops leaves the page where it was. so
 * this one looks again once the page stands still, and goes the rest.
 */

const TICK_MS = 120;
/** how long it keeps looking, for rows that load in on arrival */
const MAX_TICKS = 40;
const CLOSE_ENOUGH_PX = 4;

let stopLast: (() => void) | null = null;

function scrollerOf(el: HTMLElement): HTMLElement | null {
  for (let up = el.parentElement; up; up = up.parentElement) {
    if (up.scrollHeight <= up.clientHeight) continue;
    if (/auto|scroll/.test(getComputedStyle(up).overflowY)) return up;
  }
  return null;
}

export function scrollToSection(target: HTMLElement): void {
  stopLast?.();
  const scroller = scrollerOf(target);
  if (!scroller) {
    target.scrollIntoView?.({ behavior: 'smooth', block: 'start' });
    return;
  }
  const margin = parseFloat(getComputedStyle(target).scrollMarginTop) || 0;
  const left = () =>
    target.getBoundingClientRect().top - scroller.getBoundingClientRect().top - margin;
  const go = (behavior: ScrollBehavior) =>
    scroller.scrollTo({ top: scroller.scrollTop + left(), behavior });

  const start = scroller.scrollTop;
  let last = start;
  let still = 0;
  let ticks = 0;
  let glides = 1;
  const timer = window.setInterval(() => {
    ticks += 1;
    if (!target.isConnected || ticks > MAX_TICKS) return stop();
    const at = scroller.scrollTop;
    still = at === last ? still + 1 : 0;
    last = at;
    if (still < 2) return;
    const off = left();
    const atEnd = off > 0 && at + scroller.clientHeight >= scroller.scrollHeight - 2;
    if (Math.abs(off) <= CLOSE_ENOUGH_PX || atEnd) {
      if (still > 5) stop();
      return;
    }
    // it never moved, or it keeps falling short: no more gliding
    go(at === start || glides > 2 ? 'instant' : 'smooth');
    glides += 1;
    still = 0;
  }, TICK_MS);

  // the person takes over
  const TAKES_OVER = ['wheel', 'touchstart', 'keydown'] as const;
  function stop() {
    window.clearInterval(timer);
    for (const type of TAKES_OVER) window.removeEventListener(type, stop, true);
    stopLast = null;
  }
  for (const type of TAKES_OVER)
    window.addEventListener(type, stop, { capture: true, passive: true });
  stopLast = stop;
  go('smooth');
}
