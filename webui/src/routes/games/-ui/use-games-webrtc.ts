/**
 * Browser WebRTC Play Client Hook (docs/design-games.md §6).
 *
 * Implements every client-side sub-80ms latency requirement:
 * - RTCPeerConnection configured with server ICE/TURN list
 * - Chromium `playoutDelayHint = 0` on video & audio receivers
 * - Unreliable, unordered DataChannel (`ordered: false, maxRetransmits: 0`)
 * - Input sent the moment it changes (a key, a gamepad read every 4 ms), a
 *   repeat of each change one tick later, and a 50 ms heartbeat for loss:
 *   `{slot, buttons_mask, axes, seq, epoch}` snapshots
 * - Press to screen measured (input-latency.ts): the host echoes each frame's
 *   input seq, requestVideoFrameCallback says when that frame shows
 * - A once-a-second `{type: 'net', loss_pct, rtt_ms, recv_kbps}` report the
 *   host sets its bitrate by (recv_kbps: the video that got through, the
 *   link's real size when a queue builds)
 * - Rumble feedback routed to `gamepad.vibrationActuator.playEffect('dual-rumble')`
 * - 1 Hz `pc.getStats()` telemetry loop driving the F9 Telemetry HUD
 *
 * Degrades cleanly when `RTCPeerConnection` is unavailable (e.g. unit tests)
 * or when the server is running without the compiled native sidecar.
 */

import { type RefObject, useEffect, useRef, useState } from 'react';

import {
  type GameHostStats,
  type GameHostUnavailable,
  fetchGameWebRtcConfig,
  isRemoteGameSession,
  postGameTelemetry,
  sendGameWebRtcIce,
  sendGameWebRtcOffer,
} from '../-games.api';
import {
  DualSenseHidSession,
  type DualSenseTriggerEffects,
  isWebHidSupported,
} from './dualsense-webhid';
import {
  FrameDisplayLatencyMeter,
  InputLatencyMeter,
  intervalBufferMs,
  intervalLossPct,
} from './input-latency';
import { bindKeyRelease } from './key-release';
import { type PcKeyPayload, type PcMousePayload, pressSender } from './pc-mouse-keyboard';
import { type TouchpadEventPayload, buildTouchpadClickMessage } from './ps5-touchpad';
import { rightStick } from './right-stick';
import { RumbleController, RumbleHold } from './rumble-controller';
import { videoStart } from './video-start';

export type WebRtcStreamState = 'connecting' | 'live' | 'simulator' | 'error';

export interface LiveTelemetry {
  rttMs: number;
  decodeMs: number;
  jitterMs: number;
  packetLossPct: number;
  bitrateKbps: number;
  /** frames the browser is getting a second, and how many it dropped or froze on */
  fps: number;
  framesDropped: number;
  freezeCount: number;
  /** press to screen (ms): the median and the slow end of the last 60 presses */
  inputLatencyMs?: number | null;
  inputLatencyP90Ms?: number | null;
  /** frame arrival -> displayed time (ms) from requestVideoFrameCallback */
  frameDisplayLatencyMs?: number | null;
  /** how long the sound and the picture wait in the receiver's buffers (ms) */
  audioBufferMs?: number | null;
  videoBufferMs?: number | null;
  /** the game host's side: emulation and sent frame rates, per-frame times */
  host: GameHostStats | null;
}

// how often the input goes out with nothing changed (loss on the unreliable
// channel heals within this), and how often a gamepad is read
const HEARTBEAT_MS = 50;
const GAMEPAD_POLL_MS = 4;
// a held console rumble is played again this often (each output stops on its
// own after ~200-250 ms), for at most this long without a new event
const RUMBLE_HOLD_REFRESH_MS = 150;
const RUMBLE_HOLD_MAX_MS = 3000;

/** Encode a compact 24-byte little-endian binary input packet matching
 *  services/emu_host/src/stream_control.hpp `parse_binary_input_packet`. */
export function encodeBinaryInputPacket(
  slot: number,
  buttonsMask: number,
  axes: readonly number[],
  seq: number,
  epoch: number,
): ArrayBuffer {
  const buf = new ArrayBuffer(24);
  const view = new DataView(buf);
  view.setUint8(0, 0x53); // 'S'
  view.setUint8(1, 0x01); // v1 input snapshot
  view.setUint8(2, Math.max(1, Math.min(4, slot)));
  view.setUint8(3, 0);
  view.setUint32(4, buttonsMask >>> 0, true);
  for (let i = 0; i < 4; i++) {
    const v = Math.max(-32767, Math.min(32767, Math.round(axes[i] ?? 0)));
    view.setInt16(8 + i * 2, v, true);
  }
  view.setUint32(16, seq >>> 0, true);
  view.setUint32(20, epoch >>> 0, true);
  return buf;
}

/** Encode a 26-byte v2 binary input packet carrying full 0..255 analog L2/R2
 *  triggers for PS5/PS4 (Chiaki) and PC (Moonlight) Remote Play bridges. */
export function encodeBinaryInputPacketV2(
  slot: number,
  buttonsMask: number,
  axes: readonly number[],
  seq: number,
  epoch: number,
  l2: number,
  r2: number,
): ArrayBuffer {
  const buf = new ArrayBuffer(26);
  const view = new DataView(buf);
  view.setUint8(0, 0x53); // 'S'
  view.setUint8(1, 0x02); // v2 input snapshot with analog triggers
  view.setUint8(2, Math.max(1, Math.min(4, slot)));
  view.setUint8(3, 0);
  view.setUint32(4, buttonsMask >>> 0, true);
  for (let i = 0; i < 4; i++) {
    const v = Math.max(-32767, Math.min(32767, Math.round(axes[i] ?? 0)));
    view.setInt16(8 + i * 2, v, true);
  }
  view.setUint32(16, seq >>> 0, true);
  view.setUint32(20, epoch >>> 0, true);
  view.setUint8(24, Math.max(0, Math.min(255, Math.round(l2))));
  view.setUint8(25, Math.max(0, Math.min(255, Math.round(r2))));
  return buf;
}

export const DEFAULT_KEY_TO_RETRO_BIT: Record<string, number> = {
  KeyZ: 0, // B
  KeyA: 1, // Y
  ShiftRight: 2, // Select
  ShiftLeft: 2,
  Enter: 3, // Start
  ArrowUp: 4, // Up
  KeyW: 4,
  ArrowDown: 5, // Down
  KeyS: 5,
  ArrowLeft: 6, // Left
  KeyD: 7,
  ArrowRight: 7, // Right
  KeyX: 8, // A
  KeyC: 9, // X
  KeyQ: 10, // L
  KeyE: 11, // R
};

const KEY_TO_RETRO_BIT = DEFAULT_KEY_TO_RETRO_BIT;

export function buildKeyMap(overrides?: Record<string, number>): Record<string, number> {
  if (!overrides || Object.keys(overrides).length === 0) return KEY_TO_RETRO_BIT;
  const overriddenBits = new Set(Object.values(overrides));
  const next: Record<string, number> = {};
  for (const [code, bit] of Object.entries(KEY_TO_RETRO_BIT)) {
    if (!overriddenBits.has(bit)) next[code] = bit;
  }
  return { ...next, ...overrides };
}

// Standard W3C Gamepad button index -> libretro joypad bit position
const GAMEPAD_TO_RETRO_BIT: ReadonlyArray<readonly [number, number]> = [
  [0, 0], // bottom -> B
  [1, 8], // right -> A
  [2, 1], // left -> Y
  [3, 9], // top -> X
  [4, 10], // LB -> L
  [5, 11], // RB -> R
  [6, 12], // LT -> L2
  [7, 13], // RT -> R2
  [8, 2], // Back -> Select
  [9, 3], // Start -> Start
  [10, 14], // L3
  [11, 15], // R3
  [12, 4], // D-pad Up
  [13, 5], // D-pad Down
  [14, 6], // D-pad Left
  [15, 7], // D-pad Right
  [16, 16], // PS / Guide button (used by Chiaki PS5/PS4 bridge; ignored by retro cores)
  [17, 17], // DualSense / DualShock touchpad click
];

interface ChromiumReceiver extends RTCRtpReceiver {
  playoutDelayHint?: number;
}

/** the smallest buffer a receiver allows: a game is played, not watched.
 *  jitterBufferTarget is the standard one (Firefox, newer Chromium);
 *  Chromium's own hint alone left Firefox buffering the sound behind */
function lowLatency(rx: ChromiumReceiver) {
  rx.playoutDelayHint = 0;
  try {
    rx.jitterBufferTarget = 0;
  } catch {
    /* an older browser without it */
  }
}

interface DualRumbleActuator {
  playEffect?: (
    type: string,
    params: { duration: number; strongMagnitude: number; weakMagnitude: number },
  ) => Promise<string>;
}

function quantizeAxis(v: number | undefined, deadzone = 0.08): number {
  const clamped = Math.max(-1, Math.min(1, v ?? 0));
  if (Math.abs(clamped) < deadzone) return 0; // deadzone
  return Math.round(clamped * 32767);
}

/** the stream's network path never came up: the server's own fix when it has one */
export const NETWORK_FAILED = (hint: string | null) =>
  hint ??
  "The stream couldn't connect over the network. If SoulSync runs in Docker, publish a UDP port range and set it in Settings > Games > Stream UDP ports, or use host networking.";

export function useGamesWebRtc({
  sessionId,
  handoffEpoch,
  slot = 1,
  gamepadIndex = null,
  deadzone = 0.08,
  rumbleEnabled = true,
  keyOverrides,
  gamepadOverrides,
  disableRetroKeyboard = false,
  onInputPress,
  videoRef,
}: {
  sessionId: string;
  handoffEpoch: number;
  slot?: number;
  gamepadIndex?: number | null;
  deadzone?: number;
  rumbleEnabled?: boolean;
  /** Custom KeyboardEvent.code -> libretro bit overrides (merged over defaults). */
  keyOverrides?: Record<string, number>;
  /** Custom W3C gamepad button index -> libretro bit overrides. */
  gamepadOverrides?: Record<string, number>;
  /** When true (e.g. PC/Moonlight native keyboard passthrough), don't map keyboard keys to virtual gamepad buttons. */
  disableRetroKeyboard?: boolean;
  /** Fired synchronously on any button rising edge (used by 240 fps Latency Test flash marker). */
  onInputPress?: () => void;
  videoRef: RefObject<HTMLVideoElement | null>;
}) {
  const [retryVideo, setRetryVideo] = useState<(() => void) | undefined>();
  const [streamState, setStreamState] = useState<WebRtcStreamState>('connecting');
  const [unavailable, setUnavailable] = useState<GameHostUnavailable | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [gamepadConnected, setGamepadConnected] = useState(false);
  const [liveTelemetry, setLiveTelemetry] = useState<LiveTelemetry | null>(null);
  const [dualSenseConnected, setDualSenseConnected] = useState(false);
  const [dualSenseName, setDualSenseName] = useState<string | null>(null);
  const dualSenseSupported = isWebHidSupported();

  const dcRef = useRef<RTCDataChannel | null>(null);
  const dualSenseRef = useRef<DualSenseHidSession | null>(null);
  const onInputPressRef = useRef(onInputPress);
  onInputPressRef.current = onInputPress;
  const epochRef = useRef(handoffEpoch);
  epochRef.current = handoffEpoch;
  const slotRef = useRef(slot);
  slotRef.current = slot;
  const padIndexRef = useRef(gamepadIndex);
  padIndexRef.current = gamepadIndex;
  const deadzoneRef = useRef(deadzone);
  deadzoneRef.current = deadzone;
  const rumbleRef = useRef(rumbleEnabled);
  rumbleRef.current = rumbleEnabled;
  const disableRetroKeyboardRef = useRef(disableRetroKeyboard);
  disableRetroKeyboardRef.current = disableRetroKeyboard;
  const keyMapRef = useRef<Record<string, number>>(KEY_TO_RETRO_BIT);
  keyMapRef.current = buildKeyMap(keyOverrides);
  const padMapRef = useRef<ReadonlyArray<readonly [number, number]>>(GAMEPAD_TO_RETRO_BIT);
  padMapRef.current =
    gamepadOverrides && Object.keys(gamepadOverrides).length > 0
      ? GAMEPAD_TO_RETRO_BIT.map(([idx, bit]) => {
          const custom = gamepadOverrides[String(idx)];
          return [idx, typeof custom === 'number' ? custom : bit] as const;
        })
      : GAMEPAD_TO_RETRO_BIT;

  useEffect(() => {
    // no session yet (the route still resolving): nothing to ask the server about
    if (!sessionId) return;
    if (typeof window === 'undefined' || typeof RTCPeerConnection === 'undefined') {
      setStreamState('simulator');
      setStatusMessage('Browser WebRTC unavailable in this environment.');
      return;
    }

    let cancelled = false;
    let startup: ReturnType<typeof videoStart> | undefined;
    let retryAttach: number | undefined;
    let frameId: number | undefined;
    let watching: HTMLVideoElement | null = null;
    let pc: RTCPeerConnection | null = null;
    let dc: RTCDataChannel | null = null;
    let pollTimer: number | undefined;
    let statsTimer: number | undefined;
    let seq = 0;
    let lastMask = -1;
    let lastAxesKey = '';
    let lastTriggersKey = '';
    let lastSentAt = 0;
    const isRemote = isRemoteGameSession(sessionId);
    let repeatChange = false;
    let lastBytesReceived = 0;
    let lastStatsTs = 0;
    let prevVideoIn: Record<string, number> | null = null;
    let prevAudioIn: Record<string, number> | null = null;
    const latency = new InputLatencyMeter();
    const frameDisplay = new FrameDisplayLatencyMeter();

    const resolveActiveGamepad = () => {
      const pads = typeof navigator.getGamepads === 'function' ? navigator.getGamepads() : [];
      const preferred =
        padIndexRef.current !== null && padIndexRef.current !== undefined
          ? pads[padIndexRef.current]
          : null;
      return preferred && preferred.connected
        ? preferred
        : (Array.from(pads).find((p) => Boolean(p && p.connected)) ?? null);
    };

    const rumble = new RumbleController({
      getGamepad: () =>
        resolveActiveGamepad() as (Gamepad & { vibrationActuator?: DualRumbleActuator }) | null,
      isEnabled: () => rumbleRef.current,
    });
    const unbindRumbleGuards = rumble.bindWindowGuards(window, document);
    // a console's rumble event holds until the next one (see RumbleHold)
    // eslint-disable-next-line prefer-const -- set once playRumble exists
    let rumbleHold: RumbleHold | null = null;
    const clearRumbleHold = () => rumbleHold?.clear();
    const stopAllRumble = () => {
      clearRumbleHold();
      rumble.stop();
      void dualSenseRef.current?.setRumble(0, 0);
    };
    const onBlurStopHid = () => {
      clearRumbleHold();
      void dualSenseRef.current?.setRumble(0, 0);
    };
    const onVisStopHid = () => {
      if (!document.hidden) return;
      clearRumbleHold();
      void dualSenseRef.current?.setRumble(0, 0);
    };
    window.addEventListener('blur', onBlurStopHid);
    document.addEventListener('visibilitychange', onVisStopHid);

    // the current input out on the data channel. a change gets a new seq (timed
    // press to screen) and goes again, same seq, on the next tick: one lost
    // datagram doesn't hold a press back until the heartbeat
    const sendInput = (
      mask: number,
      axes: number[],
      l2: number,
      r2: number,
      change: boolean,
      again = false,
    ) => {
      if (!dc || dc.readyState !== 'open') return;
      if (!again) seq++;
      const now = performance.now();
      if (change) latency.noteSent(seq, now);
      lastSentAt = now;
      try {
        dc.send(
          isRemote
            ? encodeBinaryInputPacketV2(slotRef.current, mask, axes, seq, epochRef.current, l2, r2)
            : encodeBinaryInputPacket(slotRef.current, mask, axes, seq, epochRef.current),
        );
      } catch {
        try {
          dc.send(
            JSON.stringify({
              slot: slotRef.current,
              buttons_mask: mask,
              axes,
              l2,
              r2,
              seq,
              epoch: epochRef.current,
            }),
          );
        } catch {
          // Unreliable channel: drop silently if congested.
        }
      }
    };
    // read everything now; out at once if it changed, else only on the heartbeat
    const pushInput = () => {
      const { mask, axes, l2, r2, pad } = sampleInput();
      setGamepadConnected(pad);
      const axesKey = axes.join(',');
      const triggersKey = `${l2},${r2}`;
      const now = performance.now();
      if (mask !== lastMask || axesKey !== lastAxesKey || triggersKey !== lastTriggersKey) {
        const prevMask = lastMask < 0 ? 0 : lastMask;
        if ((mask & ~prevMask) !== 0) {
          onInputPressRef.current?.();
        }
        lastMask = mask;
        lastAxesKey = axesKey;
        lastTriggersKey = triggersKey;
        sendInput(mask, axes, l2, r2, true);
        repeatChange = true;
      } else if (repeatChange) {
        repeatChange = false;
        sendInput(mask, axes, l2, r2, false, true);
      } else if (now - lastSentAt >= HEARTBEAT_MS) {
        sendInput(mask, axes, l2, r2, false);
      }
    };

    const pressedKeys = new Set<string>();
    const onKeyDown = (e: KeyboardEvent) => {
      if (disableRetroKeyboardRef.current) return;
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      if (e.code in keyMapRef.current && !pressedKeys.has(e.code)) {
        pressedKeys.add(e.code);
        pushInput();
      }
    };
    const onKeyUp = (e: KeyboardEvent) => {
      if (pressedKeys.delete(e.code)) pushInput();
    };
    window.addEventListener('keydown', onKeyDown);
    window.addEventListener('keyup', onKeyUp);
    // focus lost (alt-tab, another tab): no keyup ever comes, so let go of everything
    const unbindRelease = bindKeyRelease(window, document, () => {
      if (!pressedKeys.size) return;
      pressedKeys.clear();
      pushInput();
    });

    const sampleInput = (): {
      mask: number;
      axes: [number, number, number, number];
      l2: number;
      r2: number;
      pad: boolean;
    } => {
      let mask = 0;
      if (disableRetroKeyboardRef.current) {
        pressedKeys.clear();
      } else {
        const km = keyMapRef.current;
        for (const code of pressedKeys) {
          const bit = km[code];
          if (bit !== undefined) mask |= 1 << bit;
        }
      }
      let axes: [number, number, number, number] = [0, 0, 0, 0];
      let l2 = (mask & (1 << 12)) !== 0 ? 255 : 0;
      let r2 = (mask & (1 << 13)) !== 0 ? 255 : 0;
      let hasPad = false;
      const pads = typeof navigator.getGamepads === 'function' ? navigator.getGamepads() : [];
      const preferred =
        padIndexRef.current !== null && padIndexRef.current !== undefined
          ? pads[padIndexRef.current]
          : null;
      const chosen =
        preferred && preferred.connected
          ? preferred
          : (Array.from(pads).find((p) => Boolean(p && p.connected)) ?? null);
      if (chosen) {
        hasPad = true;
        for (const [gpIdx, retroBit] of padMapRef.current) {
          if (chosen.buttons[gpIdx]?.pressed) mask |= 1 << retroBit;
        }
        const rawL2 = chosen.buttons[6];
        const rawR2 = chosen.buttons[7];
        if (rawL2) {
          const v = Number.isFinite(rawL2.value) ? Math.max(0, Math.min(1, rawL2.value)) : 0;
          l2 = Math.max(l2, v > 0 ? Math.round(v * 255) : rawL2.pressed ? 255 : 0);
        }
        if (rawR2) {
          const v = Number.isFinite(rawR2.value) ? Math.max(0, Math.min(1, rawR2.value)) : 0;
          r2 = Math.max(r2, v > 0 ? Math.round(v * 255) : rawR2.pressed ? 255 : 0);
        }
        const dz = deadzoneRef.current;
        const [rx, ry] = rightStick(chosen);
        axes = [
          quantizeAxis(chosen.axes[0], dz),
          quantizeAxis(chosen.axes[1], dz),
          quantizeAxis(rx, dz),
          quantizeAxis(ry, dz),
        ];
      }
      return { mask, axes, l2, r2, pad: hasPad };
    };

    const playRumble = (strong: number, weak: number) => {
      if (!rumbleRef.current) return;
      // When Chrome WebHID owns a DualSense, send rumble directly via HID report
      // 0x02/0x31 combined with adaptive triggers so the two never clobber each other.
      if (dualSenseRef.current?.connected) {
        void dualSenseRef.current.setRumble(strong, weak);
        return;
      }
      rumble.set(strong, weak);
    };
    rumbleHold = new RumbleHold(
      playRumble,
      stopAllRumble,
      RUMBLE_HOLD_REFRESH_MS,
      RUMBLE_HOLD_MAX_MS,
    );
    const triggerRumble = (strong: number, weak: number, source?: string) =>
      rumbleHold?.event(strong, weak, source);

    async function connect() {
      setRetryVideo(undefined);
      setUnavailable(null);
      setStreamState('connecting');
      setStatusMessage(null);
      try {
        const cfg = await fetchGameWebRtcConfig(sessionId);
        if (cancelled) return;
        if (!cfg.native_host) {
          // the server's own reason: a 3D system, a missing core, the host's
          // start error. never a guess that the host isn't installed
          setStreamState('simulator');
          setUnavailable(cfg.reason ?? 'no_host');
          setStatusMessage(cfg.unavailable_reason ?? null);
          return;
        }

        pc = new RTCPeerConnection({ iceServers: cfg.ice_servers });

        // Recv-only video + audio tracks pinned by server to H.264 + 10ms Opus
        const vTrans = pc.addTransceiver('video', { direction: 'recvonly' });
        const aTrans = pc.addTransceiver('audio', { direction: 'recvonly' });
        lowLatency(vTrans.receiver as ChromiumReceiver);
        lowLatency(aTrans.receiver as ChromiumReceiver);

        const remoteStream = new MediaStream();
        // the network never connected: say why (the server's hint, #2852) in place of a bare timeout
        let networkHint: string | null = null;
        const notConnected = () => {
          const ice = pc?.iceConnectionState;
          return ice === 'connected' || ice === 'completed' ? null : NETWORK_FAILED(networkHint);
        };
        startup = videoStart(
          remoteStream,
          (message, retry) => {
            if (cancelled) return;
            setRetryVideo(() => retry);
            setStatusMessage(message);
            setStreamState(message ? 'error' : 'live');
          },
          notConnected,
        );
        pc.addEventListener('iceconnectionstatechange', () => {
          const st = pc?.iceConnectionState;
          if (st === 'disconnected' || st === 'failed' || st === 'closed') {
            stopAllRumble();
          }
          if (cancelled || st !== 'failed') return;
          setStatusMessage(NETWORK_FAILED(networkHint));
          setStreamState('error');
        });
        // each shown frame's RTP timestamp and when it's on screen: the other
        // half of press to screen (Chromium, Safari; Firefox has no rtpTimestamp)
        const watchFrames = (video: HTMLVideoElement) => {
          if (watching === video || typeof video.requestVideoFrameCallback !== 'function') return;
          watching = video;
          const onFrame: VideoFrameRequestCallback = (_now, meta) => {
            if (cancelled || watching !== video) return;
            startup?.presented();
            frameDisplay.noteFrame(meta.receiveTime, meta.expectedDisplayTime);
            if (meta.rtpTimestamp !== undefined) {
              latency.notePresented(meta.rtpTimestamp, meta.expectedDisplayTime);
            }
            frameId = video.requestVideoFrameCallback(onFrame);
          };
          frameId = video.requestVideoFrameCallback(onFrame);
        };
        pc.ontrack = (ev) => {
          lowLatency(ev.receiver as ChromiumReceiver);
          remoteStream.addTrack(ev.track);
          if (ev.track.kind !== 'video' || cancelled) return;
          const attach = () => {
            if (cancelled) return;
            const video = videoRef.current;
            if (!video) {
              retryAttach = window.requestAnimationFrame(attach);
              return;
            }
            startup?.attach(video);
            watchFrames(video);
          };
          attach();
        };

        pc.onicecandidate = (ev) => {
          if (ev.candidate?.candidate) {
            void sendGameWebRtcIce(
              sessionId,
              ev.candidate.candidate,
              ev.candidate.sdpMid ?? '',
            ).catch(() => {});
          }
        };

        // Unreliable, unordered DataChannel for 120 Hz input + rumble (§6)
        dc = pc.createDataChannel(cfg.webrtc.data_channel.label || 'input', {
          ordered: false,
          maxRetransmits: 0,
        });
        dcRef.current = dc;
        dc.onclose = () => {
          stopAllRumble();
        };
        dc.onmessage = (ev) => {
          if (typeof ev.data !== 'string') return;
          try {
            const parsed = JSON.parse(ev.data) as {
              type?: string;
              strong?: number;
              source?: string;
              weak?: number;
              slot?: number;
              seq?: number;
              rtp?: number;
              type_left?: number;
              type_right?: number;
              left?: number[];
              right?: number[];
            };
            if (parsed.type === 'frame') {
              if (parsed.slot === slotRef.current && parsed.seq != null && parsed.rtp != null) {
                latency.noteAck(parsed.seq, parsed.rtp);
              }
            } else if (parsed.type === 'rumble') {
              triggerRumble(
                parsed.strong ?? 0,
                parsed.weak ?? 0,
                typeof parsed.source === 'string' ? parsed.source : undefined,
              );
            } else if (
              parsed.type === 'trigger_effects' &&
              Array.isArray(parsed.left) &&
              Array.isArray(parsed.right)
            ) {
              const eff: DualSenseTriggerEffects = {
                type_left: Number(parsed.type_left ?? 0),
                type_right: Number(parsed.type_right ?? 0),
                left: parsed.left,
                right: parsed.right,
              };
              void dualSenseRef.current?.applyTriggerEffects(eff);
            } else if (parsed.type === 'motion_reset') {
              dualSenseRef.current?.resetOrientation();
            }
          } catch {
            // Ignore malformed unreliable datagrams.
          }
        };

        const offer = await pc.createOffer();
        await pc.setLocalDescription(offer);
        if (cancelled || !offer.sdp) return;

        const answer = await sendGameWebRtcOffer(sessionId, offer.sdp, offer.type, true);
        if (cancelled) return;
        if (!answer.ok || !answer.sdp) {
          setStreamState(answer.simulated ? 'simulator' : 'error');
          setUnavailable(answer.simulated ? (answer.reason ?? 'no_host') : null);
          setStatusMessage(answer.error || 'Could not negotiate WebRTC stream.');
          return;
        }
        if (cancelled) return;
        networkHint = answer.network_hint ?? null;
        startup.wait();
        await pc.setRemoteDescription({ type: answer.type ?? 'answer', sdp: answer.sdp });

        if (cancelled) return;
        // a gamepad has no change events: read it every 4 ms (the browser's
        // own poll rate), out at once when it changed; keys go from their events
        pollTimer = window.setInterval(pushInput, GAMEPAD_POLL_MS);

        // 1 Hz WebRTC getStats() loop for the F9 Telemetry HUD (§6)
        statsTimer = window.setInterval(() => {
          if (!pc) return;
          void pc.getStats().then((report) => {
            if (cancelled) return;
            let rttMs = 0;
            let jitterMs = 0;
            let lossPct = 0;
            let decodeMs = 0;
            let bitrateKbps = 0;
            let fps = 0;
            let framesDropped = 0;
            let freezeCount = 0;
            let intervalLoss = 0;
            let audioBufferMs: number | null = null;
            let videoBufferMs: number | null = null;

            report.forEach((stat) => {
              const s = stat as Record<string, unknown>;
              if (s.type === 'candidate-pair' && s.state === 'succeeded') {
                const rtt = Number(s.currentRoundTripTime ?? 0);
                if (rtt > 0) rttMs = Math.round(rtt * 10000) / 10;
              } else if (s.type === 'inbound-rtp' && s.kind === 'audio') {
                const cur = s as Record<string, number>;
                audioBufferMs = intervalBufferMs(prevAudioIn, cur);
                prevAudioIn = cur;
              } else if (s.type === 'inbound-rtp' && s.kind === 'video') {
                const cur = s as Record<string, number>;
                intervalLoss = intervalLossPct(prevVideoIn, cur);
                videoBufferMs = intervalBufferMs(prevVideoIn, cur);
                prevVideoIn = cur;
                const j = Number(s.jitter ?? 0);
                jitterMs = Math.round(j * 10000) / 10;
                const lost = Number(s.packetsLost ?? 0);
                const recv = Number(s.packetsReceived ?? 0);
                if (lost + recv > 0) {
                  lossPct = Math.round((lost / (lost + recv)) * 1000) / 10;
                }
                fps = Math.round(Number(s.framesPerSecond ?? 0) * 10) / 10;
                framesDropped = Number(s.framesDropped ?? 0);
                freezeCount = Number(s.freezeCount ?? 0);
                const totalDec = Number(s.totalDecodeTime ?? 0);
                const framesDec = Number(s.framesDecoded ?? 0);
                startup?.stats(Number(s.bytesReceived ?? 0), framesDec);
                if (framesDec > 0) {
                  decodeMs = Math.round((totalDec / framesDec) * 10000) / 10;
                }
                const bytes = Number(s.bytesReceived ?? 0);
                const ts = Number(s.timestamp ?? 0);
                if (lastStatsTs > 0 && ts > lastStatsTs) {
                  bitrateKbps = Math.round(((bytes - lastBytesReceived) * 8) / (ts - lastStatsTs));
                }
                lastBytesReceived = bytes;
                lastStatsTs = ts;
              }
            });

            // the host sets its bitrate by these: loss this second, round trip, and jitter trend
            if (dc && dc.readyState === 'open') {
              try {
                dc.send(
                  JSON.stringify({
                    type: 'net',
                    loss_pct: intervalLoss,
                    rtt_ms: rttMs,
                    recv_kbps: bitrateKbps,
                    jitter_ms: jitterMs,
                  }),
                );
              } catch {
                // the next second's report
              }
            }
            const inputLatencyMs = latency.percentile(0.5);
            const inputLatencyP90Ms = latency.percentile(0.9);
            const frameDisplayLatencyMs = frameDisplay.medianMs();
            const browser = {
              rttMs,
              decodeMs,
              jitterMs,
              packetLossPct: lossPct,
              bitrateKbps,
              fps,
              framesDropped,
              freezeCount,
              inputLatencyMs,
              inputLatencyP90Ms,
              frameDisplayLatencyMs,
              audioBufferMs,
              videoBufferMs,
            };
            setLiveTelemetry((prev) => ({ ...browser, host: prev?.host ?? null }));
            // the answer carries the host's own numbers: both sides in the HUD
            void postGameTelemetry(sessionId, {
              rtt_ms: rttMs,
              decode_ms: decodeMs,
              jitter_ms: jitterMs,
              packet_loss_pct: lossPct,
              fps,
              bitrate_kbps: bitrateKbps,
              frames_dropped: framesDropped,
              freeze_count: freezeCount,
              ...(inputLatencyMs != null
                ? {
                    input_latency_ms: inputLatencyMs,
                    input_latency_p90_ms: inputLatencyP90Ms ?? undefined,
                  }
                : {}),
              ...(audioBufferMs != null ? { audio_buffer_ms: audioBufferMs } : {}),
              ...(videoBufferMs != null ? { video_buffer_ms: videoBufferMs } : {}),
            })
              .then((res) => {
                if (!cancelled) setLiveTelemetry({ ...browser, host: res.telemetry.host ?? null });
              })
              .catch(() => {});
          });
        }, 1000);
      } catch (err) {
        if (!cancelled) {
          startup?.dispose();
          setStreamState('error');
          setStatusMessage(
            err instanceof Error ? err.message : 'Falling back to control simulator.',
          );
        }
      }
    }

    void connect();

    return () => {
      cancelled = true;
      startup?.dispose();
      if (retryAttach !== undefined) window.cancelAnimationFrame(retryAttach);
      if (frameId !== undefined) watching?.cancelVideoFrameCallback?.(frameId);
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('keyup', onKeyUp);
      unbindRelease();
      unbindRumbleGuards();
      window.removeEventListener('blur', onBlurStopHid);
      document.removeEventListener('visibilitychange', onVisStopHid);
      clearRumbleHold();
      rumble.dispose();
      if (pollTimer) window.clearInterval(pollTimer);
      if (statsTimer) window.clearInterval(statsTimer);
      if (dcRef.current === dc) dcRef.current = null;
      void dualSenseRef.current?.disconnect();
      dualSenseRef.current = null;
      setDualSenseConnected(false);
      setDualSenseName(null);
      try {
        dc?.close();
        pc?.close();
      } catch {
        // Ignore teardown errors.
      }
    };
  }, [sessionId, videoRef]);

  const sendTouchpad = (msg: TouchpadEventPayload) => {
    const ch = dcRef.current;
    if (!ch || ch.readyState !== 'open') return;
    try {
      ch.send(JSON.stringify(msg));
    } catch {
      // Unreliable channel: drop silently if congested.
    }
  };

  const sendTouchpadClick = (pressed: boolean) => {
    if (pressed) onInputPressRef.current?.();
    sendTouchpad(buildTouchpadClickMessage(pressed));
  };

  // one for the life of the page: it remembers what's pressed between renders
  const pressRef = useRef<ReturnType<typeof pressSender> | null>(null);
  pressRef.current ??= pressSender((msg) => {
    const ch = dcRef.current;
    if (!ch || ch.readyState !== 'open') return;
    try {
      ch.send(JSON.stringify(msg));
    } catch {
      // Unreliable channel: drop silently if congested.
    }
  });
  const sendMouse = (msg: PcMousePayload) => pressRef.current?.(msg);
  const sendKey = (msg: PcKeyPayload) => pressRef.current?.(msg);

  const connectDualSense = async (): Promise<boolean> => {
    if (!isWebHidSupported()) return false;
    if (!dualSenseRef.current) {
      dualSenseRef.current = new DualSenseHidSession((motion) => {
        const ch = dcRef.current;
        if (!ch || ch.readyState !== 'open') return;
        try {
          ch.send(JSON.stringify(motion));
        } catch {
          // Unreliable channel: drop silently if congested.
        }
      });
    }
    const ok = await dualSenseRef.current.connect();
    setDualSenseConnected(ok);
    setDualSenseName(ok ? dualSenseRef.current.productName : null);
    return ok;
  };

  const disconnectDualSense = async (): Promise<void> => {
    await dualSenseRef.current?.disconnect();
    setDualSenseConnected(false);
    setDualSenseName(null);
  };

  return {
    retryVideo,
    streamState,
    statusMessage,
    gamepadConnected,
    liveTelemetry,
    unavailable,
    sendTouchpad,
    sendTouchpadClick,
    sendMouse,
    sendKey,
    dualSenseSupported,
    dualSenseConnected,
    dualSenseName,
    connectDualSense,
    disconnectDualSense,
  };
}
