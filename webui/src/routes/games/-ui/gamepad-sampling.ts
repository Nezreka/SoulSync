// Some browsers publish Gamepad snapshots at display refresh. Read at
// that boundary without waiting a full timer period. Keep the timer for
// between-frame taps, background tabs, disconnects and input heartbeats.
export function pollControllers(read: () => void, connected: () => boolean) {
  let frame: number | undefined;
  let stopped = false;
  let sampled = -Infinity;
  const refresh = () => {
    if (stopped) return;
    if (connected()) {
      sampled = performance.now();
      read();
    }
    frame = window.requestAnimationFrame(refresh);
  };
  const timer = window.setInterval(() => {
    if (performance.now() - sampled >= 1) read();
  }, 4);
  if (typeof window.requestAnimationFrame === 'function')
    frame = window.requestAnimationFrame(refresh);
  return () => {
    stopped = true;
    window.clearInterval(timer);
    if (frame != null) window.cancelAnimationFrame(frame);
  };
}
