/**
 * Browser WebRTC Play Client Hook (docs/design-games.md §6).
 *
 * Implements every client-side sub-80ms latency requirement:
 * - RTCPeerConnection configured with server ICE/TURN list
 * - Chromium `playoutDelayHint = 0` on video & audio receivers
 * - Unreliable, unordered DataChannel (`ordered: false, maxRetransmits: 0`)
 * - Independent ~120 Hz input polling loop (not coupled to rAF) reading
 *   W3C Gamepad API + keyboard bindings and transmitting `{slot, buttons_mask,
 *   axes, seq, epoch}` snapshots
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
  postGameTelemetry,
  sendGameWebRtcIce,
  sendGameWebRtcOffer,
} from '../-games.api';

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
  /** the game host's side: emulation and sent frame rates, per-frame times */
  host: GameHostStats | null;
}

// Libretro joypad button bit positions (matches services/emu_host/include/libretro_min.h)
const KEY_TO_RETRO_BIT: Record<string, number> = {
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

export function useGamesWebRtc({
  sessionId,
  handoffEpoch,
  slot = 1,
  gamepadIndex = null,
  deadzone = 0.08,
  rumbleEnabled = true,
  videoRef,
}: {
  sessionId: string;
  handoffEpoch: number;
  slot?: number;
  gamepadIndex?: number | null;
  deadzone?: number;
  rumbleEnabled?: boolean;
  videoRef: RefObject<HTMLVideoElement | null>;
}) {
  const [streamState, setStreamState] = useState<WebRtcStreamState>('connecting');
  const [unavailable, setUnavailable] = useState<GameHostUnavailable | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [gamepadConnected, setGamepadConnected] = useState(false);
  const [liveTelemetry, setLiveTelemetry] = useState<LiveTelemetry | null>(null);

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

  useEffect(() => {
    if (typeof window === 'undefined' || typeof RTCPeerConnection === 'undefined') {
      setStreamState('simulator');
      setStatusMessage('Browser WebRTC unavailable in this environment.');
      return;
    }

    let cancelled = false;
    let pc: RTCPeerConnection | null = null;
    let dc: RTCDataChannel | null = null;
    let pollTimer: number | undefined;
    let statsTimer: number | undefined;
    let seq = 0;
    let lastMask = -1;
    let lastAxesKey = '';
    let tickCounter = 0;
    let lastBytesReceived = 0;
    let lastStatsTs = 0;

    const pressedKeys = new Set<string>();
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      if (e.code in KEY_TO_RETRO_BIT) {
        pressedKeys.add(e.code);
      }
    };
    const onKeyUp = (e: KeyboardEvent) => {
      pressedKeys.delete(e.code);
    };
    window.addEventListener('keydown', onKeyDown);
    window.addEventListener('keyup', onKeyUp);

    const sampleInput = (): {
      mask: number;
      axes: [number, number, number, number];
      pad: boolean;
    } => {
      let mask = 0;
      for (const code of pressedKeys) {
        const bit = KEY_TO_RETRO_BIT[code];
        if (bit !== undefined) mask |= 1 << bit;
      }
      let axes: [number, number, number, number] = [0, 0, 0, 0];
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
        for (const [gpIdx, retroBit] of GAMEPAD_TO_RETRO_BIT) {
          if (chosen.buttons[gpIdx]?.pressed) mask |= 1 << retroBit;
        }
        const dz = deadzoneRef.current;
        axes = [
          quantizeAxis(chosen.axes[0], dz),
          quantizeAxis(chosen.axes[1], dz),
          quantizeAxis(chosen.axes[2], dz),
          quantizeAxis(chosen.axes[3], dz),
        ];
      }
      return { mask, axes, pad: hasPad };
    };

    const triggerRumble = (strong: number, weak: number) => {
      if (!rumbleRef.current) return;
      const pads = typeof navigator.getGamepads === 'function' ? navigator.getGamepads() : [];
      const preferred =
        padIndexRef.current !== null && padIndexRef.current !== undefined
          ? pads[padIndexRef.current]
          : null;
      const chosen =
        preferred && preferred.connected
          ? preferred
          : (Array.from(pads).find((p) => Boolean(p && p.connected)) ?? null);
      if (!chosen) return;
      const actuator = (chosen as Gamepad & { vibrationActuator?: DualRumbleActuator })
        .vibrationActuator;
      if (actuator?.playEffect) {
        void actuator
          .playEffect('dual-rumble', {
            duration: 120,
            strongMagnitude: Math.max(0, Math.min(1, strong)),
            weakMagnitude: Math.max(0, Math.min(1, weak)),
          })
          .catch(() => {});
      }
    };

    async function connect() {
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
        pc.ontrack = (ev) => {
          lowLatency(ev.receiver as ChromiumReceiver);
          remoteStream.addTrack(ev.track);
          const video = videoRef.current;
          if (video) {
            video.srcObject = remoteStream;
            void video.play().catch(() => {});
          }
          setStreamState('live');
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
        dc.onmessage = (ev) => {
          if (typeof ev.data !== 'string') return;
          try {
            const parsed = JSON.parse(ev.data) as {
              type?: string;
              strong?: number;
              weak?: number;
            };
            if (parsed.type === 'rumble') {
              triggerRumble(parsed.strong ?? 0, parsed.weak ?? 0);
            }
          } catch {
            // Ignore malformed unreliable datagrams.
          }
        };

        const offer = await pc.createOffer();
        await pc.setLocalDescription(offer);
        if (cancelled || !offer.sdp) return;

        const answer = await sendGameWebRtcOffer(sessionId, offer.sdp, offer.type);
        if (cancelled) return;
        if (!answer.ok || !answer.sdp) {
          setStreamState(answer.simulated ? 'simulator' : 'error');
          setUnavailable(answer.simulated ? (answer.reason ?? 'no_host') : null);
          setStatusMessage(answer.error || 'Could not negotiate WebRTC stream.');
          return;
        }
        await pc.setRemoteDescription({ type: answer.type ?? 'answer', sdp: answer.sdp });

        // Independent ~120 Hz input polling loop (not tied to rAF, §6)
        pollTimer = window.setInterval(() => {
          const { mask, axes, pad } = sampleInput();
          setGamepadConnected(pad);
          if (!dc || dc.readyState !== 'open') return;
          tickCounter++;
          const axesKey = axes.join(',');
          if (mask !== lastMask || axesKey !== lastAxesKey || tickCounter % 2 === 0) {
            lastMask = mask;
            lastAxesKey = axesKey;
            seq++;
            try {
              dc.send(
                JSON.stringify({
                  slot: slotRef.current,
                  buttons_mask: mask,
                  axes,
                  seq,
                  epoch: epochRef.current,
                }),
              );
            } catch {
              // Unreliable channel — drop silently if congested.
            }
          }
        }, 8);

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

            report.forEach((stat) => {
              const s = stat as Record<string, unknown>;
              if (s.type === 'candidate-pair' && s.state === 'succeeded') {
                const rtt = Number(s.currentRoundTripTime ?? 0);
                if (rtt > 0) rttMs = Math.round(rtt * 10000) / 10;
              } else if (s.type === 'inbound-rtp' && s.kind === 'video') {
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

            const browser = {
              rttMs,
              decodeMs,
              jitterMs,
              packetLossPct: lossPct,
              bitrateKbps,
              fps,
              framesDropped,
              freezeCount,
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
            })
              .then((res) => {
                if (!cancelled) setLiveTelemetry({ ...browser, host: res.telemetry.host ?? null });
              })
              .catch(() => {});
          });
        }, 1000);
      } catch (err) {
        if (!cancelled) {
          setStreamState('simulator');
          setStatusMessage(
            err instanceof Error ? err.message : 'Falling back to control simulator.',
          );
        }
      }
    }

    void connect();

    return () => {
      cancelled = true;
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('keyup', onKeyUp);
      if (pollTimer) window.clearInterval(pollTimer);
      if (statsTimer) window.clearInterval(statsTimer);
      try {
        dc?.close();
        pc?.close();
      } catch {
        // Ignore teardown errors.
      }
    };
  }, [sessionId, videoRef]);

  return { streamState, statusMessage, gamepadConnected, liveTelemetry, unavailable };
}
