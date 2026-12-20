/**
 * Shared stage helpers for PS5/PS4 Remote Play touchpad pointer handling,
 * dedicated touchpad click button, and 240 fps Latency Test flash marker.
 */

import {
  type KeyboardEvent,
  type PointerEvent,
  useCallback,
  useEffect,
  useRef,
  useState,
} from 'react';

import {
  type TouchpadEventPayload,
  buildTouchpadPointerMessage,
  mapPointerToTouchpad,
} from './ps5-touchpad';

const CLICK_DRAG_THRESHOLD_PX = 10;
const MOVE_THROTTLE_MS = 8;
const CLICK_PULSE_MS = 70;
const FLASH_DURATION_MS = 80;

export function useStagePs5Tools({
  isPlayStationRemote,
  sendTouchpad,
  sendTouchpadClick,
}: {
  isPlayStationRemote: boolean;
  sendTouchpad: (msg: TouchpadEventPayload) => void;
  sendTouchpadClick: (pressed: boolean) => void;
}) {
  const [latencyTestOn, setLatencyTestOn] = useState(false);
  const [flashing, setFlashing] = useState(false);
  const [flashCount, setFlashCount] = useState(0);
  const latencyTestRef = useRef(false);
  latencyTestRef.current = latencyTestOn;

  const flashTimerRef = useRef<number | null>(null);
  const clickPulseTimerRef = useRef<number | null>(null);
  const btnHeldRef = useRef(false);
  const activePointersRef = useRef<
    Map<number, { startX: number; startY: number; lastMoveMs: number }>
  >(new Map());

  useEffect(() => {
    return () => {
      if (flashTimerRef.current !== null) window.clearTimeout(flashTimerRef.current);
      if (clickPulseTimerRef.current !== null) window.clearTimeout(clickPulseTimerRef.current);
    };
  }, []);

  const triggerLatencyFlash = useCallback(() => {
    if (!latencyTestRef.current) return;
    setFlashing(true);
    setFlashCount((n) => n + 1);
    if (flashTimerRef.current !== null) window.clearTimeout(flashTimerRef.current);
    flashTimerRef.current = window.setTimeout(() => {
      flashTimerRef.current = null;
      setFlashing(false);
    }, FLASH_DURATION_MS);
  }, []);

  const toggleLatencyTest = useCallback(() => {
    setLatencyTestOn((prev) => {
      const next = !prev;
      if (!next) {
        if (flashTimerRef.current !== null) {
          window.clearTimeout(flashTimerRef.current);
          flashTimerRef.current = null;
        }
        setFlashing(false);
      }
      return next;
    });
  }, []);

  const pulseTouchpadClick = useCallback(() => {
    sendTouchpadClick(true);
    if (clickPulseTimerRef.current !== null) window.clearTimeout(clickPulseTimerRef.current);
    clickPulseTimerRef.current = window.setTimeout(() => {
      clickPulseTimerRef.current = null;
      sendTouchpadClick(false);
    }, CLICK_PULSE_MS);
  }, [sendTouchpadClick]);

  const onVideoPointerDown = (e: PointerEvent<HTMLVideoElement>) => {
    if (!isPlayStationRemote || e.button > 0) return;
    const el = e.currentTarget;
    el.setPointerCapture?.(e.pointerId);
    const { x, y } = mapPointerToTouchpad(
      e.clientX,
      e.clientY,
      el.getBoundingClientRect(),
      el.videoWidth,
      el.videoHeight,
    );
    activePointersRef.current.set(e.pointerId, {
      startX: e.clientX,
      startY: e.clientY,
      lastMoveMs: performance.now(),
    });
    sendTouchpad(buildTouchpadPointerMessage('down', e.pointerId, x, y));
  };

  const onVideoPointerMove = (e: PointerEvent<HTMLVideoElement>) => {
    if (!isPlayStationRemote) return;
    const tracked = activePointersRef.current.get(e.pointerId);
    if (!tracked) return;
    const now = performance.now();
    if (now - tracked.lastMoveMs < MOVE_THROTTLE_MS) return;
    tracked.lastMoveMs = now;
    const el = e.currentTarget;
    const { x, y } = mapPointerToTouchpad(
      e.clientX,
      e.clientY,
      el.getBoundingClientRect(),
      el.videoWidth,
      el.videoHeight,
    );
    sendTouchpad(buildTouchpadPointerMessage('move', e.pointerId, x, y));
  };

  const onVideoPointerUp = (e: PointerEvent<HTMLVideoElement>) => {
    if (!isPlayStationRemote) return;
    const tracked = activePointersRef.current.get(e.pointerId);
    if (!tracked) return;
    activePointersRef.current.delete(e.pointerId);
    const el = e.currentTarget;
    el.releasePointerCapture?.(e.pointerId);
    const { x, y } = mapPointerToTouchpad(
      e.clientX,
      e.clientY,
      el.getBoundingClientRect(),
      el.videoWidth,
      el.videoHeight,
    );
    sendTouchpad(buildTouchpadPointerMessage('up', e.pointerId, x, y));
    // A stationary click on the video opens PS5 touchpad map/menu actions cleanly.
    const dist = Math.hypot(e.clientX - tracked.startX, e.clientY - tracked.startY);
    if (dist <= CLICK_DRAG_THRESHOLD_PX) {
      pulseTouchpadClick();
    }
  };

  const onVideoPointerCancel = (e: PointerEvent<HTMLVideoElement>) => {
    if (!isPlayStationRemote) return;
    if (!activePointersRef.current.delete(e.pointerId)) return;
    const el = e.currentTarget;
    const { x, y } = mapPointerToTouchpad(
      e.clientX,
      e.clientY,
      el.getBoundingClientRect(),
      el.videoWidth,
      el.videoHeight,
    );
    sendTouchpad(buildTouchpadPointerMessage('cancel', e.pointerId, x, y));
  };

  const releaseTouchpadButton = () => {
    if (!btnHeldRef.current) return;
    btnHeldRef.current = false;
    sendTouchpadClick(false);
  };

  const touchpadClickButtonProps = {
    onPointerDown: () => {
      btnHeldRef.current = true;
      sendTouchpadClick(true);
    },
    onPointerUp: releaseTouchpadButton,
    onPointerCancel: releaseTouchpadButton,
    onPointerLeave: releaseTouchpadButton,
    onKeyDown: (e: KeyboardEvent<HTMLButtonElement>) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        pulseTouchpadClick();
      }
    },
  };

  const videoPointerProps = isPlayStationRemote
    ? {
        onPointerDown: onVideoPointerDown,
        onPointerMove: onVideoPointerMove,
        onPointerUp: onVideoPointerUp,
        onPointerCancel: onVideoPointerCancel,
      }
    : {};

  return {
    latencyTestOn,
    flashing,
    flashCount,
    triggerLatencyFlash,
    toggleLatencyTest,
    videoPointerProps,
    touchpadClickButtonProps,
  };
}
