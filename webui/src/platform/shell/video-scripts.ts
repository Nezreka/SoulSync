/**
 * the video side's own scripts come after the first page, or never while that
 * side is off (static/on-demand.js). run something that needs one of them: at
 * once when they're here, else as soon as they are.
 */
export function withVideoScripts(run: () => void): void {
  const sides = window.SoulSyncSides;
  if (!sides || sides.here('video')) {
    run();
    return;
  }
  // it says so itself when they can't be loaded
  sides.ready('video').then(run, () => {});
}
