/** the equalizer's panel in a root of its own, over the dock's theater */

import { useEffect, useRef } from 'react';
import { createRoot } from 'react-dom/client';

import { EqPanel } from '@/routes/player/-ui/playback/eq-panel';
import s from '@/routes/player/-ui/playback/eq-panel.module.css';

function Over({ onClose }: { onClose: () => void }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const back = document.activeElement as HTMLElement | null;
    box.current?.querySelector('input')?.focus({ preventScroll: true });
    return () => back?.focus?.({ preventScroll: true });
  }, []);
  // a popover over the player owns its keys (static/media-player.js)
  return (
    <div ref={box} data-popover-layer="equalizer">
      <EqPanel onClose={onClose} className={s.dock} />
    </div>
  );
}

/** returns what takes it away */
export function mountPanel(onClose: () => void): () => void {
  const el = document.createElement('div');
  // in fullscreen only what's inside the fullscreen element is seen
  (document.fullscreenElement ?? document.body).append(el);
  const root = createRoot(el);
  root.render(<Over onClose={onClose} />);
  document.addEventListener('fullscreenchange', onClose);
  return () => {
    document.removeEventListener('fullscreenchange', onClose);
    root.unmount();
    el.remove();
  };
}
