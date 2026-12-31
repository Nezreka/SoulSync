/** how many frames a second this screen shows, from the time between a dozen of them */
export function screenRate(frames = 12): Promise<number> {
  return new Promise((resolve) => {
    if (typeof requestAnimationFrame !== 'function') return resolve(60);
    const gaps: number[] = [];
    let last = 0;
    // a tab in the background is given no frames at all
    let stopped = false;
    const giveUp = window.setTimeout(() => {
      stopped = true;
      resolve(60);
    }, 600);
    const tick = (now: number) => {
      if (stopped) return;
      if (last) gaps.push(now - last);
      last = now;
      // A steady display can launch after five intervals. Keep sampling
      // to the original median window on stutters or a variable refresh.
      const steady = gaps.length >= 5 && Math.max(...gaps) - Math.min(...gaps) < 0.5;
      if (!steady && gaps.length < frames) {
        requestAnimationFrame(tick);
        return;
      }
      window.clearTimeout(giveUp);
      // the middle one: a busy moment's long gap says nothing of the screen
      const gap = [...gaps].sort((a, b) => a - b)[Math.floor(gaps.length / 2)];
      resolve(gap > 0 ? Math.round(1000 / gap) : 60);
    };
    requestAnimationFrame(tick);
  });
}
