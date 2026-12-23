/**
 * The game's screen: fullscreen, the display kept awake while a game is on it,
 * the keys a PC game wants (Esc, Alt+Tab, the Windows key), and whether the
 * controls over the picture show (they go after a few still seconds, and the
 * pointer with them). a PC's mouse moves all the time, so there they wait at
 * the top edge, and never come up under a click that was the PC's.
 */

import { type RefObject, useCallback, useEffect, useRef, useState } from 'react';

const SHOWN_FOR_MS = 2600;
/** how near the top of the screen asks for the controls, and how far down keeps them */
const EDGE_PX = 6;
const BAR_PX = 110;

interface WakeLockLike {
  release: () => Promise<void>;
}
type ScreenNavigator = Navigator & {
  wakeLock?: { request: (kind: 'screen') => Promise<WakeLockLike> };
  keyboard?: { lock?: (codes?: string[]) => Promise<void>; unlock?: () => void };
};

export function useStageScreen({
  stageRef,
  playing,
  lockKeys = false,
  mouseIsTheGames = false,
}: {
  stageRef: RefObject<HTMLElement | null>;
  /** a picture is on screen: the display stays awake */
  playing: boolean;
  /** in fullscreen, every key goes to the game (hold Esc to get out) */
  lockKeys?: boolean;
  /** the mouse plays (a PC): the controls come at the top edge only */
  mouseIsTheGames?: boolean;
}) {
  const [fullscreen, setFullscreen] = useState(false);
  const [controlsShown, setControlsShown] = useState(true);
  const [pointerShown, setPointerShown] = useState(true);
  const shownRef = useRef(true);
  shownRef.current = controlsShown;
  const hideTimer = useRef<number | undefined>(undefined);
  /** just went fullscreen: the controls say where they are, wherever the mouse is */
  const introUntil = useRef(0);

  useEffect(() => {
    const onChange = () => {
      const el = stageRef.current;
      setFullscreen(Boolean(el && document.fullscreenElement === el));
    };
    document.addEventListener('fullscreenchange', onChange);
    return () => document.removeEventListener('fullscreenchange', onChange);
  }, [stageRef]);

  const toggleFullscreen = useCallback(() => {
    if (document.fullscreenElement) void document.exitFullscreen?.().catch(() => {});
    else void stageRef.current?.requestFullscreen?.({ navigationUI: 'hide' }).catch(() => {});
  }, [stageRef]);

  useEffect(() => {
    const keyboard = (navigator as ScreenNavigator).keyboard;
    if (!fullscreen || !lockKeys || !keyboard?.lock) return;
    void keyboard.lock().catch(() => {});
    return () => keyboard.unlock?.();
  }, [fullscreen, lockKeys]);

  // a controller doesn't count as using the computer: the display went dark in
  // the middle of a game. the browser lets go of it whenever the tab is hidden
  useEffect(() => {
    const wake = (navigator as ScreenNavigator).wakeLock;
    if (!playing || !wake) return;
    let over = false;
    let held: WakeLockLike | null = null;
    const hold = () => {
      if (document.visibilityState !== 'visible') return;
      void wake
        .request('screen')
        .then((lock) => {
          if (over) void lock.release().catch(() => {});
          else held = lock;
        })
        .catch(() => {});
    };
    hold();
    document.addEventListener('visibilitychange', hold);
    return () => {
      over = true;
      document.removeEventListener('visibilitychange', hold);
      void held?.release().catch(() => {});
    };
  }, [playing]);

  const showControls = useCallback(
    (e?: Event) => {
      // a locked mouse is the game's: moving it isn't asking for the controls
      if (document.pointerLockElement) return;
      setPointerShown(true);
      const edgeOnly = mouseIsTheGames && Date.now() > introUntil.current;
      const y = edgeOnly && e instanceof MouseEvent ? e.clientY : 0;
      setControlsShown(y <= (shownRef.current ? BAR_PX : EDGE_PX));
      window.clearTimeout(hideTimer.current);
      hideTimer.current = window.setTimeout(() => {
        setControlsShown(false);
        setPointerShown(false);
      }, SHOWN_FOR_MS);
    },
    [mouseIsTheGames],
  );
  useEffect(() => {
    const el = stageRef.current;
    if (!fullscreen || !el) {
      setControlsShown(true);
      setPointerShown(true);
      return;
    }
    introUntil.current = Date.now() + SHOWN_FOR_MS;
    showControls();
    el.addEventListener('pointermove', showControls);
    el.addEventListener('pointerdown', showControls);
    el.addEventListener('focusin', showControls);
    return () => {
      window.clearTimeout(hideTimer.current);
      el.removeEventListener('pointermove', showControls);
      el.removeEventListener('pointerdown', showControls);
      el.removeEventListener('focusin', showControls);
    };
  }, [fullscreen, showControls, stageRef]);

  return {
    fullscreen,
    toggleFullscreen,
    controlsShown: !fullscreen || controlsShown,
    pointerShown: !fullscreen || pointerShown,
  };
}
