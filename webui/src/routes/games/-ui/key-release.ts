/**
 * The window losing focus (alt-tab, another tab, a system dialog) never sends
 * a keyup: a key held at that moment would stay held in the game. Calls
 * `release` on blur and when the page goes hidden. Returns the unbind.
 */
export function bindKeyRelease(win: Window, doc: Document, release: () => void): () => void {
  const onVisibility = () => {
    if (doc.visibilityState !== 'visible') release();
  };
  win.addEventListener('blur', release);
  doc.addEventListener('visibilitychange', onVisibility);
  return () => {
    win.removeEventListener('blur', release);
    doc.removeEventListener('visibilitychange', onVisibility);
  };
}
