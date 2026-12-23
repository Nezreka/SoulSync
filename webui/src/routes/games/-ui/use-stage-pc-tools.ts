/**
 * Stage helper hook for PC / Steam (Moonlight / Sunshine / Apollo) remote play:
 *  - Absolute desktop mouse tracking + clicks + wheel directly on the video
 *  - Opt-in Pointer Lock ("Mouse lock") for relative FPS camera movement, the
 *    mouse's own (no pointer acceleration) and read as it moves, not once a frame
 *  - Keyboard passthrough (Win32 VK codes + modifiers) with stuck-key release on
 *    blur, tab hide, toggle-off, or unmount (preserving F9 for the Telemetry HUD).
 */

import {
  type MouseEvent,
  type PointerEvent,
  type RefObject,
  useCallback,
  useEffect,
  useRef,
  useState,
} from 'react';

import {
  MouseMoves,
  type PcKeyPayload,
  type PcMousePayload,
  buildPcModifiers,
  domButtonToMoonlight,
  mapCodeToWinVk,
  mapPointerToVideoPos,
  wheelDeltaToHighResScroll,
} from './pc-mouse-keyboard';

const MOVE_EVERY_MS = 4;

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement) return true;
  if (target instanceof HTMLSelectElement) return true;
  return target.isContentEditable;
}

export function useStagePcTools({
  isPcRemote,
  typeInGame = false,
  videoRef,
  sendMouse,
  sendKey,
  onInputPress,
  keyboardEnabled: controlledKeyboard,
  onToggleKeyboard,
}: {
  isPcRemote: boolean;
  /** an emulated game that takes a keyboard: the keys are typed in it, not a controller's buttons */
  typeInGame?: boolean;
  videoRef: RefObject<HTMLVideoElement | null>;
  sendMouse: (msg: PcMousePayload) => void;
  sendKey: (msg: PcKeyPayload) => void;
  onInputPress?: () => void;
  keyboardEnabled?: boolean;
  onToggleKeyboard?: () => void;
}) {
  const [uncontrolledKeyboard, setUncontrolledKeyboard] = useState(true);
  const keyboardEnabled = controlledKeyboard ?? uncontrolledKeyboard;
  const [pointerLocked, setPointerLocked] = useState(false);

  const sendMouseRef = useRef(sendMouse);
  sendMouseRef.current = sendMouse;
  const sendKeyRef = useRef(sendKey);
  sendKeyRef.current = sendKey;
  const onInputPressRef = useRef(onInputPress);
  onInputPressRef.current = onInputPress;

  const heldKeysRef = useRef<Map<number, number>>(new Map());
  const heldButtonsRef = useRef<Set<number>>(new Set());
  const movesRef = useRef<MouseMoves | null>(null);
  movesRef.current ??= new MouseMoves((msg) => sendMouseRef.current(msg), MOVE_EVERY_MS);
  useEffect(() => () => movesRef.current?.stop(), []);

  const releaseAllKeys = useCallback(() => {
    if (heldKeysRef.current.size === 0) return;
    for (const [vk, mods] of heldKeysRef.current.entries()) {
      sendKeyRef.current({ type: 'key', vk, down: false, mods });
    }
    heldKeysRef.current.clear();
  }, []);

  const releaseAllButtons = useCallback(() => {
    if (heldButtonsRef.current.size === 0) return;
    for (const button of heldButtonsRef.current.values()) {
      sendMouseRef.current({ type: 'mouse_btn', button, down: false });
    }
    heldButtonsRef.current.clear();
  }, []);

  // Track browser Pointer Lock state for FPS relative mouse mode.
  useEffect(() => {
    if (!isPcRemote) {
      setPointerLocked(false);
      return;
    }
    const onLockChange = () => {
      const locked = Boolean(videoRef.current && document.pointerLockElement === videoRef.current);
      setPointerLocked(locked);
      if (!locked) releaseAllButtons();
    };
    document.addEventListener('pointerlockchange', onLockChange);
    return () => {
      document.removeEventListener('pointerlockchange', onLockChange);
    };
  }, [isPcRemote, videoRef, releaseAllButtons]);

  // Global keyboard passthrough when PC keyboard capture is active.
  const passKeys = typeInGame || (isPcRemote && keyboardEnabled);
  useEffect(() => {
    if (!passKeys) {
      releaseAllKeys();
      return;
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (isEditableTarget(e.target)) return;
      // Preserve F9 for SoulSync's Telemetry HUD toggle.
      if (e.key === 'F9') return;
      const mapped = mapCodeToWinVk(e.code);
      if (!mapped) return;
      e.preventDefault();
      const mods = buildPcModifiers(e, mapped.extended);
      if (!heldKeysRef.current.has(mapped.vk)) {
        onInputPressRef.current?.();
      }
      heldKeysRef.current.set(mapped.vk, mods);
      sendKeyRef.current({ type: 'key', vk: mapped.vk, down: true, mods });
    };
    const onKeyUp = (e: KeyboardEvent) => {
      const mapped = mapCodeToWinVk(e.code);
      if (!mapped) return;
      if (!heldKeysRef.current.has(mapped.vk) && isEditableTarget(e.target)) return;
      e.preventDefault();
      heldKeysRef.current.delete(mapped.vk);
      const mods = buildPcModifiers(e, mapped.extended);
      sendKeyRef.current({ type: 'key', vk: mapped.vk, down: false, mods });
    };
    const onBlur = () => {
      releaseAllKeys();
      releaseAllButtons();
    };
    const onVis = () => {
      if (document.hidden) {
        releaseAllKeys();
        releaseAllButtons();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    window.addEventListener('keyup', onKeyUp);
    window.addEventListener('blur', onBlur);
    document.addEventListener('visibilitychange', onVis);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('keyup', onKeyUp);
      window.removeEventListener('blur', onBlur);
      document.removeEventListener('visibilitychange', onVis);
      releaseAllKeys();
      releaseAllButtons();
    };
  }, [passKeys, releaseAllKeys, releaseAllButtons]);

  const toggleKeyboard = useCallback(() => {
    if (onToggleKeyboard) {
      onToggleKeyboard();
    } else {
      setUncontrolledKeyboard((prev) => !prev);
    }
  }, [onToggleKeyboard]);

  const togglePointerLock = useCallback(() => {
    const el = videoRef.current;
    if (!el) return;
    if (document.pointerLockElement === el) {
      document.exitPointerLock?.();
    } else {
      const ask = (options?: { unadjustedMovement: boolean }) =>
        Promise.resolve(
          (el.requestPointerLock as ((o?: object) => Promise<void> | void) | undefined)?.call(
            el,
            options,
          ),
        );
      // the PC has its own pointer acceleration: this one's on top of it made
      // aiming drift. a browser that can't leave it out locks the usual way
      try {
        void ask({ unadjustedMovement: true })
          .catch(() => ask())
          .catch(() => {});
      } catch {
        // Ignore if browser rejects pointer lock outside a user gesture.
      }
    }
  }, [videoRef]);

  const moved = (e: globalThis.PointerEvent, el: HTMLVideoElement) => {
    const moves = movesRef.current;
    if (!moves) return;
    if (document.pointerLockElement === el) {
      moves.by(e.movementX || 0, e.movementY || 0);
      return;
    }
    const pos = mapPointerToVideoPos(
      e.clientX,
      e.clientY,
      el.getBoundingClientRect(),
      el.videoWidth,
      el.videoHeight,
    );
    moves.to({ type: 'mouse_pos', ...pos });
  };
  // each move as the mouse makes it (Chrome, over https): up to a frame sooner
  // than pointermove, which says the same again once the first of them came
  const rawMovesRef = useRef(false);
  const movedRef = useRef(moved);
  movedRef.current = moved;

  const onVideoPointerMove = (e: PointerEvent<HTMLVideoElement>) => {
    if (!isPcRemote || rawMovesRef.current) return;
    movedRef.current(e.nativeEvent, e.currentTarget);
  };

  // listened to by hand: React's wheel can't keep the page from scrolling
  // under the game, and it has no name for the raw moves. looked at after every
  // render, since the video may come after this hook's first one
  const [videoEl, setVideoEl] = useState<HTMLVideoElement | null>(null);
  // eslint-disable-next-line react-hooks/exhaustive-deps -- the element is what's watched
  useEffect(() => {
    if (videoEl !== videoRef.current) setVideoEl(videoRef.current);
  });
  useEffect(() => {
    if (!isPcRemote || !videoEl) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const dy = wheelDeltaToHighResScroll(e.deltaY, e.deltaMode, true);
      const dx = wheelDeltaToHighResScroll(e.deltaX, e.deltaMode, false);
      if (dx !== 0 || dy !== 0) sendMouseRef.current({ type: 'mouse_wheel', dx, dy });
    };
    const onRaw = (e: Event) => {
      rawMovesRef.current = true;
      movedRef.current(e as globalThis.PointerEvent, videoEl);
    };
    videoEl.addEventListener('wheel', onWheel, { passive: false });
    videoEl.addEventListener('pointerrawupdate', onRaw);
    return () => {
      videoEl.removeEventListener('wheel', onWheel);
      videoEl.removeEventListener('pointerrawupdate', onRaw);
    };
  }, [isPcRemote, videoEl]);

  const onVideoPointerDown = (e: PointerEvent<HTMLVideoElement>) => {
    if (!isPcRemote) return;
    const btn = domButtonToMoonlight(e.button);
    if (btn === null) return;
    e.preventDefault();
    const el = e.currentTarget;
    if (document.pointerLockElement !== el) {
      // let go of outside the picture, it's still let go of here
      try {
        el.setPointerCapture?.(e.pointerId);
      } catch {
        // a pointer that's already gone
      }
      movedRef.current(e.nativeEvent, el);
    }
    movesRef.current?.flush();
    heldButtonsRef.current.add(btn);
    onInputPressRef.current?.();
    sendMouseRef.current({ type: 'mouse_btn', button: btn, down: true });
  };

  const onVideoPointerUp = (e: PointerEvent<HTMLVideoElement>) => {
    if (!isPcRemote) return;
    const btn = domButtonToMoonlight(e.button);
    if (btn === null) return;
    e.preventDefault();
    if (!heldButtonsRef.current.delete(btn)) return; // already said (the window lost focus)
    movesRef.current?.flush();
    sendMouseRef.current({ type: 'mouse_btn', button: btn, down: false });
  };

  const onVideoContextMenu = (e: MouseEvent<HTMLVideoElement>) => {
    if (!isPcRemote) return;
    e.preventDefault();
  };

  const pcVideoProps = isPcRemote
    ? {
        onPointerMove: onVideoPointerMove,
        onPointerDown: onVideoPointerDown,
        onPointerUp: onVideoPointerUp,
        onPointerCancel: releaseAllButtons,
        onContextMenu: onVideoContextMenu,
      }
    : {};

  return {
    keyboardEnabled: isPcRemote && keyboardEnabled,
    pointerLocked,
    toggleKeyboard,
    togglePointerLock,
    pcVideoProps,
  };
}
