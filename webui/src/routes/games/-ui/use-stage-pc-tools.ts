/**
 * Stage helper hook for PC / Steam (Moonlight / Sunshine / Apollo) remote play:
 *  - Absolute desktop mouse tracking + clicks + wheel directly on the video
 *  - Opt-in Pointer Lock ("Mouse lock") for relative FPS camera movement
 *  - Keyboard passthrough (Win32 VK codes + modifiers) with stuck-key release on
 *    blur, tab hide, toggle-off, or unmount (preserving F9 for the Telemetry HUD).
 */

import {
  type MouseEvent,
  type PointerEvent,
  type RefObject,
  type WheelEvent,
  useCallback,
  useEffect,
  useRef,
  useState,
} from 'react';

import {
  type PcKeyPayload,
  type PcMousePayload,
  buildPcModifiers,
  domButtonToMoonlight,
  mapCodeToWinVk,
  mapPointerToVideoPos,
  wheelDeltaToHighResScroll,
} from './pc-mouse-keyboard';

const ABS_MOVE_THROTTLE_MS = 8;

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
  const lastAbsMoveMsRef = useRef(0);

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
      try {
        void Promise.resolve(el.requestPointerLock?.()).catch(() => {});
      } catch {
        // Ignore if browser rejects pointer lock outside a user gesture.
      }
    }
  }, [videoRef]);

  const onVideoPointerMove = (e: PointerEvent<HTMLVideoElement>) => {
    if (!isPcRemote) return;
    const el = e.currentTarget;
    if (document.pointerLockElement === el) {
      const dx = Math.round(e.movementX || 0);
      const dy = Math.round(e.movementY || 0);
      if (dx !== 0 || dy !== 0) {
        sendMouseRef.current({ type: 'mouse_move', dx, dy });
      }
      return;
    }
    const now = performance.now();
    if (now - lastAbsMoveMsRef.current < ABS_MOVE_THROTTLE_MS) return;
    lastAbsMoveMsRef.current = now;
    const pos = mapPointerToVideoPos(
      e.clientX,
      e.clientY,
      el.getBoundingClientRect(),
      el.videoWidth,
      el.videoHeight,
    );
    sendMouseRef.current({ type: 'mouse_pos', ...pos });
  };

  const onVideoPointerDown = (e: PointerEvent<HTMLVideoElement>) => {
    if (!isPcRemote) return;
    const btn = domButtonToMoonlight(e.button);
    if (btn === null) return;
    e.preventDefault();
    const el = e.currentTarget;
    if (document.pointerLockElement !== el) {
      const pos = mapPointerToVideoPos(
        e.clientX,
        e.clientY,
        el.getBoundingClientRect(),
        el.videoWidth,
        el.videoHeight,
      );
      sendMouseRef.current({ type: 'mouse_pos', ...pos });
    }
    heldButtonsRef.current.add(btn);
    onInputPressRef.current?.();
    sendMouseRef.current({ type: 'mouse_btn', button: btn, down: true });
  };

  const onVideoPointerUp = (e: PointerEvent<HTMLVideoElement>) => {
    if (!isPcRemote) return;
    const btn = domButtonToMoonlight(e.button);
    if (btn === null) return;
    e.preventDefault();
    heldButtonsRef.current.delete(btn);
    sendMouseRef.current({ type: 'mouse_btn', button: btn, down: false });
  };

  const onVideoWheel = (e: WheelEvent<HTMLVideoElement>) => {
    if (!isPcRemote) return;
    e.preventDefault();
    const dy = wheelDeltaToHighResScroll(e.deltaY, e.deltaMode, true);
    const dx = wheelDeltaToHighResScroll(e.deltaX, e.deltaMode, false);
    if (dx !== 0 || dy !== 0) {
      sendMouseRef.current({ type: 'mouse_wheel', dx, dy });
    }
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
        onWheel: onVideoWheel,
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
