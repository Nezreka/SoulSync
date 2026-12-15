/**
 * the screensaver itself: a full-screen canvas running one scene, in
 * the notice host's shape (flip the store from anywhere; one host,
 * mounted last in the shell, renders it). any key wakes it, a click on
 * the scene wakes it, a gamepad press wakes it; the strip along the
 * bottom (scene, sound, how long before it starts itself, close) is
 * the one place a click means something else. it never starts itself
 * over a video that is playing or up full screen, and if a video
 * starts while it is up, it hands the screen back.
 */

import { useCallback, useEffect, useState } from 'react';

import type { ScreensaverOverlay as Overlay } from './overlay';

import { MoonIcon } from '../icons';
import { usePlayer, useVideoOpen } from '../playback/use-player';
import { useIdleTimer } from './idle';
import s from './screensaver.module.css';
import {
  closeScreensaver,
  openScreensaver,
  readPrefs,
  useScreensaverOpen,
  videoIsPlaying,
  writePrefs,
  type ScreensaverPrefs,
} from './store';

export { openScreensaver };

// the scene, its engine and art (overlay.tsx) load the first time they are
// needed, not with the player: they were most of the first load's growth
let loadedOverlay: typeof Overlay | null = null;
let loading: Promise<typeof Overlay> | null = null;

/** fetch the scene's code now (the moon button pointed at, a test) */
export function preloadScreensaver(): Promise<typeof Overlay> {
  if (loadedOverlay) return Promise.resolve(loadedOverlay);
  loading ??= import('./overlay').then((m) => (loadedOverlay = m.ScreensaverOverlay));
  return loading;
}

export function ScreensaverHost() {
  const open = useScreensaverOpen();
  const state = usePlayer();
  const [videoOpen] = useVideoOpen();
  const [prefs, setPrefs] = useState<ScreensaverPrefs>(readPrefs);

  // the strip writes the prefs; a fresh open re-reads them
  useEffect(() => {
    if (open) setPrefs(readPrefs());
  }, [open]);

  const changePrefs = useCallback((patch: Partial<ScreensaverPrefs>) => {
    writePrefs(patch);
    setPrefs((p) => ({ ...p, ...patch }));
  }, []);

  // start itself after a quiet while, never over video
  const blocked =
    videoOpen ||
    (state.kind === 'video' && (state.status === 'playing' || state.status === 'buffering'));
  useIdleTimer(!open && !blocked, prefs.idleMinutes > 0 ? prefs.idleMinutes * 60_000 : null, () =>
    openScreensaver(),
  );

  // and a video that starts while the saver is up takes the screen
  // back: the gate above only decides whether the saver may start, so
  // without this a music queue rolling into a music video would play
  // it hidden behind the saver
  useEffect(() => {
    if (open && blocked) closeScreensaver();
  }, [open, blocked]);

  const [ready, setReady] = useState(() => loadedOverlay);
  useEffect(() => {
    if (open && !ready) void preloadScreensaver().then((o) => setReady(() => o));
  }, [open, ready]);

  if (!open || !ready) return null;
  const ScreensaverOverlay = ready;
  return <ScreensaverOverlay prefs={prefs} onPrefs={changePrefs} />;
}

/** the header button: the bell's pill shape, a moon for the saver */
export function ScreensaverButton() {
  return (
    <button
      type="button"
      className={s.headerButton}
      aria-label="Start screensaver"
      title="Screensaver"
      data-nav
      onPointerEnter={() => void preloadScreensaver()}
      onFocus={() => void preloadScreensaver()}
      onClick={() => {
        if (!videoIsPlaying()) openScreensaver();
      }}
    >
      <MoonIcon />
    </button>
  );
}
