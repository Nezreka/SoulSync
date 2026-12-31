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
 * - Rumble feedback routed to `gamepad.vibrationActuator.playEffect('dual-rumble')`,
 *   each player's to their own controller
 * - A DualSense through WebHID (dualsense-webhid.ts): how it's turned and the
 *   fingers on its touchpad go out, its triggers and its light's color come in
 * - More controllers on this screen are more players (extra-pads.ts)
 * - 1 Hz `pc.getStats()` telemetry loop driving the F9 Telemetry HUD
 * - A connection that drops is made again by itself, for a minute and a half,
 *   with the last picture left on screen
 *
 * Degrades cleanly when `RTCPeerConnection` is unavailable (e.g. unit tests)
 * or when the server is running without the compiled native sidecar.
 */

import { type RefObject, useCallback, useEffect, useRef, useState } from 'react';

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
  dualSenseOnBluetooth,
  isWebHidSupported,
  keepDualSense,
  wantsDualSense,
  webHid,
} from './dualsense-webhid';
import { ExtraPads, type PadState, readPad, together } from './extra-pads';
import { pollControllers } from './gamepad-sampling';
import { FrameDisplayLatencyMeter, InputLatencyMeter } from './input-latency';
import { bindKeyRelease } from './key-release';
import { isDualSense, isPlayStationPad, padKind, rumblesOnlyDirectly } from './pad-kind';
import { type InputMessage, pressLog, pressSender } from './pc-mouse-keyboard';
import { buildTouchpadClickMessage } from './ps5-touchpad';
import { RumbleController, type RumbleGamepad, RumbleHold } from './rumble-controller';
import { lowLatency, setStereoOffer } from './stream-offer';
import { candidateSender, PadHistory, PictureProgress } from './stream-recovery';
import {
  AudioBufferTarget,
  DecodePressure,
  deferSnapshot,
  PresentationGaps,
  type EasedStream,
  type LinkQuality,
  LinkQualityMeter,
  StreamStats,
} from './stream-stats';
import { videoStart } from './video-start';

export type WebRtcStreamState = 'connecting' | 'live' | 'reconnecting' | 'simulator' | 'error';

export interface LiveTelemetry {
  rttMs: number;
  /** per frame, and the share of packets lost, both of the last second */
  decodeMs: number;
  jitterMs: number;
  packetLossPct: number;
  /** the part of the last second's sound the browser had to make up */
  audioConcealedPct?: number | null;
  bitrateKbps: number;
  /** frames the browser is getting a second, and how many it dropped or froze on */
  fps: number;
  framesDropped: number;
  freezeCount: number;
  /** press to screen (ms): the median and the slow end of the last 60 presses */
  inputLatencyMs?: number | null;
  inputLatencyP95Ms?: number | null;
  inputLatencyP99Ms?: number | null;
  inputLatencyP90Ms?: number | null;
  /** frame arrival -> displayed time (ms) from requestVideoFrameCallback */
  frameDisplayLatencyMs?: number | null;
  decodeP95Ms?: number | null;
  decodeP99Ms?: number | null;
  frameDisplayP99Ms?: number | null;
  frameDisplayP95Ms?: number | null;
  bridgeFrameP95Ms?: number | null;
  bridgeFrameP99Ms?: number | null;
  bridgeFrameMs?: number | null;
  submittedFps?: number | null;
  callbackFps?: number | null;
  frameGapP95Ms?: number | null;
  route?: string | null;
  newDrops?: number;
  audioTargetMs?: number;
  /** how long the sound and the picture wait in the receiver's buffers (ms) */
  audioBufferMs?: number | null;
  videoBufferMs?: number | null;
  /** the game host's side: emulation and sent frame rates, per-frame times */
  host: GameHostStats | null;
}

// how often the input goes out with nothing changed (loss on the unreliable
// channel heals within this), and how often a gamepad is read
const HEARTBEAT_MS = 50;
// a held console rumble is played again this often (each output stops on its
// own after ~200-250 ms), for at most this long without a new event
const RUMBLE_HOLD_REFRESH_MS = 150;
const RUMBLE_HOLD_MAX_MS = 3000;
// a lost connection: how long it may come back by itself, how long each new
// one gets to show a picture, the waits between them, and when to stop
const DISCONNECTED_FOR_MS = 2500;
const RECONNECT_TRY_MS = 10_000;
const RECONNECT_WAITS_MS = [0, 1000, 2000, 4000, 5000];
const RECONNECT_FOR_MS = 90_000;
// a stream the server closed: the page gets this long to hear the game ended
const CLOSED_FOR_MS = 3500;
// how long it says that a PC's picture got smaller
const EASED_SHOWN_MS = 7000;

/** one message on the input channel, which loses what it can't send */
function sayTo(channel: RTCDataChannel | null, msg: object): void {
  if (channel?.readyState !== 'open') return;
  try {
    channel.send(JSON.stringify(msg));
  } catch {
    // congested: a move or a report is followed by the next, a press is said again
  }
}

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
  /** what a PC should take the controller for (pad-kind.ts); nobody else reads it */
  kind = 0,
): ArrayBuffer {
  const buf = new ArrayBuffer(26);
  const view = new DataView(buf);
  view.setUint8(0, 0x53); // 'S'
  view.setUint8(1, 0x02); // v2 input snapshot with analog triggers
  view.setUint8(2, Math.max(1, Math.min(4, slot)));
  view.setUint8(3, kind);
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

interface DualRumbleActuator {
  playEffect?: (
    type: string,
    params: { duration: number; strongMagnitude: number; weakMagnitude: number },
  ) => Promise<string>;
}

/** the stream's network path never came up: the server's own fix when it has one */
export const NETWORK_FAILED = (hint: string | null) =>
  hint ??
  "The stream couldn't connect over the network. If SoulSync runs in Docker, publish a UDP port range and set it in Settings > Connections > Games > Stream UDP ports, or use host networking.";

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
  asPlayStation = false,
  wholeDualSense = false,
  onInputPress,
  onHungUp,
  takeSeat,
  freeSeat,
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
  /** A PC should take the PlayStation controllers here for what they are. */
  asPlayStation?: boolean;
  /** This stream has a use for all of a DualSense: how it's turned, its touchpad, its light. */
  wholeDualSense?: boolean;
  /** Fired synchronously on any button rising edge (used by 240 fps Latency Test flash marker). */
  onInputPress?: () => void;
  /** The server closed the stream: the page asks what happened. False when nobody answered. */
  onHungUp?: () => Promise<boolean>;
  /** Another controller here pressed something: its player slot, or null to share player 1's. */
  takeSeat?: (taken: number[]) => Promise<number | null>;
  /** The controller of that slot is gone. */
  freeSeat?: (slot: number) => void;
  videoRef: RefObject<HTMLVideoElement | null>;
}) {
  // a press the player can make: start the picture a browser wouldn't play by
  // itself, or connect again
  const [retry, setRetry] = useState<{ label: string; run: () => void } | undefined>();
  const [streamState, setStreamState] = useState<WebRtcStreamState>('connecting');
  const [unavailable, setUnavailable] = useState<GameHostUnavailable | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [gamepadConnected, setGamepadConnected] = useState(false);
  const [playStationPad, setPlayStationPad] = useState(false);
  // the game shook a DualSense, and this browser can't: only its own line does
  const [rumbleMissed, setRumbleMissed] = useState(false);
  const [liveTelemetry, setLiveTelemetry] = useState<LiveTelemetry | null>(null);
  const [linkQuality, setLinkQuality] = useState<LinkQuality>('good');
  // a PC's stream that came back smaller, for as long as that's worth a word
  const [eased, setEased] = useState<EasedStream | null>(null);
  const [dualSenseConnected, setDualSenseConnected] = useState(false);
  const [dualSenseName, setDualSenseName] = useState<string | null>(null);
  const dualSenseSupported = isWebHidSupported();

  const dcRef = useRef<RTCDataChannel | null>(null);
  // keys, clicks and touches, the way this connection's other end takes them
  const pressRef = useRef<((msg: InputMessage) => void) | null>(null);
  const dualSenseRef = useRef<DualSenseHidSession | null>(null);
  const padEdgeRef = useRef<(() => void) | null>(null);
  const onHungUpRef = useRef(onHungUp);
  onHungUpRef.current = onHungUp;
  const onInputPressRef = useRef(onInputPress);
  onInputPressRef.current = onInputPress;
  const seatsRef = useRef({ takeSeat, freeSeat });
  seatsRef.current = { takeSeat, freeSeat };
  const othersRef = useRef<ExtraPads | null>(null);
  const epochRef = useRef(handoffEpoch);
  epochRef.current = handoffEpoch;
  const streamStateRef = useRef(streamState);
  streamStateRef.current = streamState;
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
  const asPlayStationRef = useRef(asPlayStation);
  asPlayStationRef.current = asPlayStation;
  const wholeDualSenseRef = useRef(wholeDualSense);
  wholeDualSenseRef.current = wholeDualSense;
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
    let stopPolling: (() => void) | undefined;
    let statsTimer: number | undefined;
    let nextSeq = 0;
    // what each player here last sent, and when
    const said = new Map<
      number,
      { mask: number; kind: number; key: string; at: number; again: number | null }
    >();
    const isRemote = isRemoteGameSession(sessionId);
    let triggersPull = isRemote; // the host reads how far, not just whether
    let history: PadHistory | undefined;
    let manyPlayers = true;
    let latency = new InputLatencyMeter();

    const others = new ExtraPads(
      async (taken) => (manyPlayers ? ((await seatsRef.current.takeSeat?.(taken)) ?? null) : null),
      (slot) => seatsRef.current.freeSeat?.(slot),
    );
    othersRef.current = others;
    const allPads = (): Array<Gamepad | null> => {
      const pads: Array<Gamepad | null> =
        typeof navigator.getGamepads === 'function' ? Array.from(navigator.getGamepads()) : [];
      const own = dualSenseRef.current?.connected ? dualSenseRef.current.pad : null;
      if (own) {
        // the browser's stands still or isn't there at all: this one takes its place
        const there = pads.findIndex((p) => isDualSense(p));
        const index = there < 0 ? pads.length : there;
        const id = pads[index]?.id ?? 'DualSense Wireless Controller';
        pads[index] = { ...own, index, id, connected: true, mapping: 'standard' } as Gamepad;
      }
      return pads;
    };
    const resolveActiveGamepad = () => others.first(allPads(), padIndexRef.current);
    // a DualSense only its own line can shake. false: any other, it goes the browser's way
    const shakeDirectly = (pad: Gamepad | null, strong: number, weak: number): boolean => {
      if (!rumblesOnlyDirectly(pad)) return false;
      const line = dualSenseRef.current;
      if (line?.connected) void line.setRumble(strong, weak);
      else if (strong > 0 || weak > 0) setRumbleMissed(true);
      return true;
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
    // the other players' controllers here, each with its own
    const otherRumble = new Map<number, { pad: RumbleController; hold: RumbleHold }>();
    const rumbleOther = (slot: number, strong: number, weak: number) => {
      let own = otherRumble.get(slot);
      if (!own) {
        const pad = new RumbleController({
          getGamepad: () => (allPads()[others.padOf(slot) ?? -1] ?? null) as RumbleGamepad | null,
          isEnabled: () => rumbleRef.current,
        });
        const hold = new RumbleHold(
          (s, w) => {
            const theirs = allPads()[others.padOf(slot) ?? -1] ?? null;
            // there's one such line: with a DualSense each, it's player 1's
            if (rumblesOnlyDirectly(resolveActiveGamepad()) || !shakeDirectly(theirs, s, w))
              pad.set(s, w);
          },
          () => pad.stop(),
          RUMBLE_HOLD_REFRESH_MS,
          RUMBLE_HOLD_MAX_MS,
        );
        own = { pad, hold };
        otherRumble.set(slot, own);
      }
      own.hold.event(strong, weak);
    };
    const stopOtherRumble = () => {
      for (const { pad, hold } of otherRumble.values()) {
        hold.clear();
        pad.stop();
      }
    };
    const stopAllRumble = () => {
      clearRumbleHold();
      rumble.stop();
      stopOtherRumble();
      void dualSenseRef.current?.setRumble(0, 0);
    };
    const onBlurStopHid = () => {
      clearRumbleHold();
      stopOtherRumble();
      void dualSenseRef.current?.setRumble(0, 0);
    };
    const onVisStopHid = () => {
      if (!document.hidden) return;
      clearRumbleHold();
      stopOtherRumble();
      void dualSenseRef.current?.setRumble(0, 0);
    };
    window.addEventListener('blur', onBlurStopHid);
    document.addEventListener('visibilitychange', onVisStopHid);

    // the current input out on the data channel. a change gets a new seq (timed
    // press to screen) and goes again, same seq, on the next tick: one lost
    // datagram doesn't hold a press back until the heartbeat
    const sendInput = (
      slot: number,
      input: PadState,
      kind: number,
      change: boolean,
      seq: number,
      edge = false,
    ) => {
      if (!dc || dc.readyState !== 'open') return;
      const { mask, axes, l2, r2 } = input;
      if (change && slot === slotRef.current) latency.noteSent(seq, performance.now());
      try {
        const packet = triggersPull
          ? encodeBinaryInputPacketV2(slot, mask, axes, seq, epochRef.current, l2, r2, kind)
          : encodeBinaryInputPacket(slot, mask, axes, seq, epochRef.current);
        dc.send(history ? history.pack(packet, edge, performance.now()) : packet);
      } catch {
        try {
          dc.send(
            JSON.stringify({
              slot,
              kind,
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
    // one player's input: out at once if it changed, else only on the heartbeat
    const say = (slot: number, input: PadState, kindNow: number | undefined) => {
      const now = performance.now();
      const last = said.get(slot);
      // a controller that's gone lets go as what it was
      if (
        !dc ||
        dc.readyState !== 'open' ||
        deferSnapshot(dc.bufferedAmount, input.mask, last?.mask)
      )
        return;
      const kind = kindNow ?? last?.kind ?? 0;
      const key = `${epochRef.current},${input.mask},${input.axes.join(',')},${input.l2},${input.r2},${kind}`;
      if (key !== last?.key) {
        if (input.mask & ~(last?.mask ?? 0)) onInputPressRef.current?.();
        // Another local pad can send on the same tick. Each retry must
        // keep its own sequence, including when a queued motion was deferred.
        const seq = ++nextSeq;
        said.set(slot, { mask: input.mask, kind, key, at: now, again: seq });
        sendInput(slot, input, kind, true, seq, input.mask !== (last?.mask ?? 0));
      } else if (last.again != null || now - last.at >= HEARTBEAT_MS) {
        const seq = last.again ?? ++nextSeq;
        last.again = null;
        last.at = now;
        sendInput(slot, input, kind, false, seq);
      }
    };
    const kindOf = (pad: Gamepad | null | undefined, motion = false) =>
      padKind(pad, asPlayStationRef.current, motion);
    let padConnected: boolean | undefined;
    let wasPlayStation: boolean | undefined;
    // Read everything now. Update React only when a controller changes.
    const pushInput = () => {
      const pads = allPads();
      const first = others.first(pads, padIndexRef.current);
      const connected = first !== null;
      const playStation = pads.some((p) => p?.connected && isPlayStationPad(p));
      if (padConnected !== connected) setGamepadConnected(connected);
      if (wasPlayStation !== playStation) setPlayStationPad(playStation);
      padConnected = connected;
      wasPlayStation = playStation;
      const read = (pad: Gamepad) => readPad(pad, padMapRef.current, deadzoneRef.current);
      const { shared, players } = others.read(pads, first, read, performance.now());
      let mine = heldKeys();
      if (first) mine = together(mine, read(first));
      if (shared) mine = together(mine, shared);
      say(slotRef.current, mine, kindOf(first, Boolean(dualSenseRef.current?.connected)));
      for (const { slot: seat, state } of players) {
        const index = others.padOf(seat);
        say(seat, state, index === null ? undefined : kindOf(pads[index]));
      }
    };

    const pressedKeys = new Set<string>();
    const onKeyDown = (e: KeyboardEvent) => {
      if (disableRetroKeyboardRef.current) return;
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      // the browser's own (Ctrl+W, Alt+Left) stay the browser's
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (!(e.code in keyMapRef.current)) return;
      // the game has it: the arrows scrolled the page, and Enter (Start)
      // pressed whichever button was clicked last
      if (streamStateRef.current === 'live') e.preventDefault();
      if (!pressedKeys.has(e.code)) {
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

    const heldKeys = (): PadState => {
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
      return {
        mask,
        axes: [0, 0, 0, 0],
        l2: (mask & (1 << 12)) !== 0 ? 255 : 0,
        r2: (mask & (1 << 13)) !== 0 ? 255 : 0,
      };
    };

    const playRumble = (strong: number, weak: number) => {
      if (!rumbleRef.current) return;
      const pad = resolveActiveGamepad();
      // where the whole DualSense is in use, its rumble goes with its adaptive
      // triggers in one HID report (0x02/0x31), so the two never clobber each other
      if (dualSenseRef.current?.connected && (wholeDualSenseRef.current || !pad)) {
        void dualSenseRef.current.setRumble(strong, weak);
        return;
      }
      if (!shakeDirectly(pad, strong, weak)) rumble.set(strong, weak);
    };
    rumbleHold = new RumbleHold(
      playRumble,
      stopAllRumble,
      RUMBLE_HOLD_REFRESH_MS,
      RUMBLE_HOLD_MAX_MS,
    );
    const triggerRumble = (strong: number, weak: number, source?: string) =>
      rumbleHold?.event(strong, weak, source);

    // ── the connection: one at a time, and a lost one is made again ──
    let turn = 0; // the connection that counts; what an older one still says doesn't
    let lastStallRetry = -Infinity;
    let everLive = false;
    let tries = 0; // since the picture was last on screen
    let lostAt = 0;
    let linkTimer: number | undefined; // the next try, or this one's time running out
    let easedN = 0; // how often the PC's stream came back smaller, the last we heard
    let easedTimer: number | undefined;
    const quality = new LinkQualityMeter();

    const dropLink = (keepPicture: boolean) => {
      turn++;
      window.clearTimeout(linkTimer);
      stopPolling?.();
      stopPolling = undefined;
      padEdgeRef.current = null;
      window.clearInterval(statsTimer);
      if (retryAttach !== undefined) window.cancelAnimationFrame(retryAttach);
      if (frameId !== undefined) watching?.cancelVideoFrameCallback?.(frameId);
      watching = null;
      startup?.dispose(keepPicture);
      startup = undefined;
      const [oldDc, oldPc] = [dc, pc];
      dc = null;
      pc = null;
      if (dcRef.current === oldDc) dcRef.current = null;
      try {
        oldDc?.close();
        oldPc?.close();
      } catch {
        // Ignore teardown errors.
      }
    };
    const startOver = () => {
      tries = 0;
      lostAt = 0;
      void connect();
    };
    const giveUp = (message: string) => {
      stopAllRumble();
      dropLink(true);
      setStatusMessage(message);
      setRetry({ label: 'Try again', run: startOver });
      setStreamState('error');
    };
    // the network went away (a phone changing networks, wifi that dropped, a
    // server that restarted): the game is still there, so try again by itself
    const lost = () => {
      stopAllRumble();
      const now = performance.now();
      if (!lostAt) lostAt = now;
      if (now - lostAt > RECONNECT_FOR_MS) {
        giveUp("The connection was lost and didn't come back.");
        return;
      }
      dropLink(true);
      setStreamState('reconnecting');
      linkTimer = window.setTimeout(
        () => void connect(),
        RECONNECT_WAITS_MS[Math.min(tries, RECONNECT_WAITS_MS.length - 1)],
      );
      tries++;
    };
    // the network is back: now, not when the wait is over
    const onOnline = () => {
      if (lostAt && !pc) void connect();
    };
    window.addEventListener('online', onOnline);

    async function connect() {
      dropLink(true);
      const mine = turn;
      const stale = () => cancelled || mine !== turn;
      const again = lostAt > 0;
      setRetry(undefined);
      setUnavailable(null);
      setStatusMessage(null);
      setStreamState(again ? 'reconnecting' : 'connecting');
      if (again) linkTimer = window.setTimeout(lost, RECONNECT_TRY_MS);
      try {
        const cfg = await fetchGameWebRtcConfig(sessionId);
        if (stale()) return;
        if (!cfg.native_host) {
          // the server's own reason: a 3D system, a missing core, the host's
          // start error. never a guess that the host isn't installed
          dropLink(false);
          setStreamState('simulator');
          setUnavailable(cfg.reason ?? 'no_host');
          setStatusMessage(cfg.unavailable_reason ?? null);
          return;
        }

        latency = new InputLatencyMeter(240);
        const frameDisplay = new FrameDisplayLatencyMeter(240);
        const decodeTime = new FrameDisplayLatencyMeter(240);
        let hostFrames = 0;
        const gaps = new PresentationGaps();
        const decode = new DecodePressure();
        const sound = new AudioBufferTarget();
        let audioRx: RTCRtpReceiver | undefined;
        let audioTargetMs = 0;
        const link = new RTCPeerConnection({ iceServers: cfg.ice_servers });
        pc = link;

        // Recv-only video + audio tracks pinned by server to H.264 + 10ms Opus
        const vTrans = link.addTransceiver('video', { direction: 'recvonly' });
        const aTrans = link.addTransceiver('audio', { direction: 'recvonly' });
        lowLatency(vTrans.receiver);
        lowLatency(aTrans.receiver);

        const remoteStream = new MediaStream();
        // the network never connected: say why (the server's hint, #2852) in place of a bare timeout
        let networkHint: string | null = null;
        const notConnected = () => {
          const ice = link.iceConnectionState;
          return ice === 'connected' || ice === 'completed' ? null : NETWORK_FAILED(networkHint);
        };
        let shown = 0;
        const progress = new PictureProgress();
        let channelClosed = false;
        const picture = videoStart(
          remoteStream,
          (message, play) => {
            if (stale() || channelClosed) return;
            if (!message) {
              // on screen: whatever went wrong before is over
              everLive = true;
              tries = 0;
              lostAt = 0;
              window.clearTimeout(linkTimer);
            }
            if (play) setRetry({ label: 'Play', run: play });
            else setRetry(message ? { label: 'Try again', run: startOver } : undefined);
            setStatusMessage(message);
            setStreamState(message ? 'error' : 'live');
          },
          notConnected,
        );
        startup = picture;
        link.addEventListener('iceconnectionstatechange', () => {
          if (stale() || channelClosed) return;
          const st = link.iceConnectionState;
          if (st === 'connected' || st === 'completed') {
            // back by itself. a new connection's own time runs until its picture
            if (!lostAt) window.clearTimeout(linkTimer);
          } else if (st === 'disconnected') {
            stopAllRumble();
            // it often comes back by itself in a second; past that, a new one
            // is quicker than the browser giving up on this one (half a minute)
            if (everLive && !lostAt) {
              setLinkQuality('poor');
              window.clearTimeout(linkTimer);
              linkTimer = window.setTimeout(lost, DISCONNECTED_FOR_MS);
            }
          } else if (st === 'failed') {
            if (everLive) lost();
            else giveUp(NETWORK_FAILED(networkHint));
          }
        });
        // each shown frame's RTP timestamp and when it's on screen: the other
        // half of press to screen (Chromium, Safari; Firefox has no rtpTimestamp)
        const watchFrames = (video: HTMLVideoElement) => {
          if (watching === video || typeof video.requestVideoFrameCallback !== 'function') return;
          watching = video;
          const onFrame: VideoFrameRequestCallback = (_now, meta) => {
            if (stale() || channelClosed || watching !== video) return;
            shown++;
            picture.presented();
            frameDisplay.noteFrame(meta.receiveTime, meta.expectedDisplayTime);
            if (meta.processingDuration != null)
              decodeTime.noteDuration(meta.processingDuration * 1000);
            if (!document.hidden) gaps.frame(meta.expectedDisplayTime, meta.presentedFrames);
            if (meta.rtpTimestamp !== undefined) {
              latency.notePresented(meta.rtpTimestamp, meta.expectedDisplayTime);
            }
            frameId = video.requestVideoFrameCallback(onFrame);
          };
          frameId = video.requestVideoFrameCallback(onFrame);
        };
        link.ontrack = (ev) => {
          if (ev.track.kind === 'audio') audioRx = ev.receiver;
          lowLatency(ev.receiver);
          remoteStream.addTrack(ev.track);
          if (ev.track.kind !== 'video' || stale()) return;
          const attach = () => {
            if (stale()) return;
            const video = videoRef.current;
            if (!video) {
              retryAttach = window.requestAnimationFrame(attach);
              return;
            }
            picture.attach(video);
            watchFrames(video);
          };
          attach();
        };

        const candidates = candidateSender(
          (candidate, mid) => sendGameWebRtcIce(sessionId, candidate, mid),
          () => stale() || channelClosed,
        );
        link.onicecandidate = ({ candidate }) => {
          if (candidate?.candidate) candidates.submit(candidate.candidate, candidate.sdpMid ?? '');
        };

        // Unreliable, unordered DataChannel for 120 Hz input + rumble (§6)
        const channel = link.createDataChannel(cfg.webrtc.data_channel.label || 'input', {
          ordered: false,
          maxRetransmits: 0,
        });
        said.clear();
        dc = channel;
        dcRef.current = channel;
        channel.onclose = () => {
          if (stale() || channelClosed) return;
          channelClosed = true;
          stopAllRumble();
          // closed by the server, not lost: the game was opened on another
          // screen, or it ended. taking it back unasked would have the two
          // screens fight over it
          window.clearTimeout(linkTimer);
          linkTimer = window.setTimeout(
            () => giveUp('This stream was closed. The game may be open on another screen.'),
            CLOSED_FOR_MS,
          );
          // the page asks at once: a server that's restarting can only say so
          // for a moment, or not at all. then it says it once it's back
          void onHungUpRef.current?.().then((answered) => {
            if (!answered && !stale()) lost();
          });
          // and once more: a game that closed itself was still on its way out
          window.setTimeout(() => {
            if (!stale()) void onHungUpRef.current?.();
          }, 500);
        };
        channel.onmessage = (ev) => {
          if (typeof ev.data !== 'string' || stale()) return;
          try {
            const parsed = JSON.parse(ev.data) as {
              type?: string;
              frames?: number;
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
              n?: number;
              was?: number;
              height?: number;
              r?: number;
              g?: number;
              b?: number;
            };
            if (parsed.type === 'video_progress') {
              if (parsed.frames != null && Number.isSafeInteger(parsed.frames)) {
                hostFrames = Math.max(hostFrames, parsed.frames);
              }
              return;
            }
            if (parsed.type === 'eased') {
              // said a few times over: one of them may get lost
              if (parsed.n == null || parsed.n === easedN) return;
              easedN = parsed.n;
              setEased({ was: parsed.was ?? 0, height: parsed.height ?? 0 });
              window.clearTimeout(easedTimer);
              easedTimer = window.setTimeout(() => setEased(null), EASED_SHOWN_MS);
            } else if (parsed.type === (isRemote ? 'bridge_frame' : 'frame')) {
              if (parsed.slot === slotRef.current && parsed.seq != null && parsed.rtp != null) {
                latency.noteAck(parsed.seq, parsed.rtp);
              }
            } else if (parsed.type === 'rumble') {
              if (parsed.slot != null && parsed.slot !== slotRef.current) {
                if (others.padOf(parsed.slot) !== null)
                  rumbleOther(parsed.slot, parsed.strong ?? 0, parsed.weak ?? 0);
                return;
              }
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
            } else if (parsed.type === 'light') {
              const { r = 0, g = 0, b = 0 } = parsed;
              void dualSenseRef.current?.setLight([r, g, b]);
            } else if (parsed.type === 'motion_reset') {
              dualSenseRef.current?.resetOrientation();
            }
          } catch {
            // Ignore malformed unreliable datagrams.
          }
        };

        const sdp = await setStereoOffer(link, cfg.sound);
        if (stale() || !sdp) return;

        const answer = await sendGameWebRtcOffer(sessionId, sdp, 'offer', true);
        if (stale()) return;
        if (!answer.ok || !answer.sdp) {
          const message = answer.error || 'Could not negotiate WebRTC stream.';
          if (again && !answer.simulated) return; // this try's time runs out, and the next goes
          giveUp(message);
          if (answer.simulated) {
            setRetry(undefined);
            setStreamState('simulator');
            setUnavailable(answer.reason ?? 'no_host');
          }
          return;
        }
        // a host from before it could read a trigger's pull drops the packet that has it
        candidates.accepted();
        triggersPull = isRemote || (answer.input_version ?? 1) >= 2;
        // and a bridge from before says every controller is the first: two of
        // them fought over it. there they play as one, as they did
        history = (answer.input_version ?? 1) >= 4 ? new PadHistory() : undefined;
        manyPlayers = !isRemote || (answer.input_version ?? 1) >= 2;
        const say = (msg: object) => sayTo(channel, msg);
        pressRef.current = (answer.input_version ?? 1) >= 3 ? pressLog(say) : pressSender(say);
        networkHint = answer.network_hint ?? null;
        picture.wait();
        await link.setRemoteDescription({ type: answer.type ?? 'answer', sdp: answer.sdp });

        if (stale()) return;
        // WebHID button edges bypass timers. For the Gamepad API, catch
        // a fresh sample on display refresh as well as between frames.
        padEdgeRef.current = pushInput;
        stopPolling = pollControllers(pushInput, () => Boolean(padConnected));

        // 1 Hz WebRTC getStats() loop for the F9 Telemetry HUD (§6)
        const stats = new StreamStats();
        let reading = false;
        let posting = false;
        statsTimer = window.setInterval(() => {
          if (reading || channelClosed || stale()) return;
          reading = true;
          void link
            .getStats()
            .then((report) => {
              if (stale() || channelClosed) return;
              const sample = stats.read(report);
              if (isRemote && !document.hidden) decode.note(sample, performance.now());
              const { bytesReceived, framesDecoded, newFreezes, ...now } = sample;
              const target = sound.note(now.audioConcealedPct);
              if (audioRx && target != null && 'jitterBufferTarget' in audioRx) {
                try {
                  audioRx.jitterBufferTarget = target;
                  audioTargetMs = target;
                } catch {
                  /* optional receiver hint */
                }
              }
              const at = performance.now();
              const action = progress.sample(
                bytesReceived,
                framesDecoded,
                shown,
                at,
                shown > 0 &&
                  !!watching &&
                  !watching.paused &&
                  !document.hidden &&
                  channel.readyState === 'open' &&
                  !notConnected(),
                hostFrames,
              );
              if (action === 'refresh') sayTo(channel, { type: 'video_refresh' });
              if (action === 'reconnect' && at - lastStallRetry >= 30000) {
                lastStallRetry = at;
                lost();
                return;
              }
              picture.stats(bytesReceived, framesDecoded);
              // the host sets its bitrate by these: loss this second, round trip, and jitter trend
              sayTo(channel, {
                ...(progress.probe ? { probe_video: true } : {}),
                type: 'net',
                loss_pct: now.packetLossPct,
                rtt_ms: now.rttMs,
                recv_kbps: now.bitrateKbps,
                video_buffer_ms: now.videoBufferMs ?? 0,
                jitter_ms: now.jitterMs,
              });
              if (everLive && link.iceConnectionState !== 'disconnected')
                setLinkQuality(quality.note({ ...now, newFreezes }));
              // Keep the existing 60-change median and p90 for telemetry.
              const inputLatencyMs = isRemote ? null : latency.percentile(0.5, 60);
              const inputLatencyP90Ms = isRemote ? null : latency.percentile(0.9, 60);
              const browser = {
                ...now,
                inputLatencyMs,
                inputLatencyP95Ms:
                  !isRemote && latency.count >= 20 ? latency.percentile(0.95) : null,
                inputLatencyP99Ms:
                  !isRemote && latency.count >= 100 ? latency.percentile(0.99) : null,
                inputLatencyP90Ms,
                frameDisplayP99Ms: frameDisplay.count >= 100 ? frameDisplay.percentile(0.99) : null,
                decodeP95Ms: decodeTime.count >= 20 ? decodeTime.percentile(0.95) : null,
                decodeP99Ms: decodeTime.count >= 100 ? decodeTime.percentile(0.99) : null,
                frameDisplayLatencyMs: frameDisplay.medianMs(),
                frameDisplayP95Ms: frameDisplay.count >= 20 ? frameDisplay.percentile(0.95) : null,
                bridgeFrameP95Ms: isRemote && latency.count >= 20 ? latency.percentile(0.95) : null,
                bridgeFrameP99Ms:
                  isRemote && latency.count >= 100 ? latency.percentile(0.99) : null,
                bridgeFrameMs: isRemote ? latency.percentile(0.5) : null,
                ...gaps.read(!document.hidden),
                route: now.route,
                audioTargetMs,
              };
              setLiveTelemetry((prev) => ({ ...browser, host: prev?.host ?? null }));
              // the answer carries the host's own numbers: both sides in the HUD
              if (posting) return;
              posting = true;
              void postGameTelemetry(sessionId, {
                rtt_ms: now.rttMs,
                decode_ms: now.decodeMs,
                jitter_ms: now.jitterMs,
                packet_loss_pct: now.packetLossPct,
                fps: now.fps,
                bitrate_kbps: now.bitrateKbps,
                frames_dropped: now.framesDropped,
                freeze_count: now.freezeCount,
                ...(inputLatencyMs != null
                  ? {
                      input_latency_ms: inputLatencyMs,
                      input_latency_p90_ms: inputLatencyP90Ms ?? undefined,
                    }
                  : {}),
                ...(now.audioBufferMs != null ? { audio_buffer_ms: now.audioBufferMs } : {}),
                ...(now.videoBufferMs != null ? { video_buffer_ms: now.videoBufferMs } : {}),
                ...(now.audioConcealedPct != null
                  ? { audio_concealed_pct: now.audioConcealedPct }
                  : {}),
              })
                .then((res) => {
                  if (!stale())
                    setLiveTelemetry(
                      (prev) => prev && { ...prev, host: res.telemetry.host ?? null },
                    );
                })
                .catch(() => {})
                .finally(() => {
                  posting = false;
                });
            })
            .catch(() => {})
            .finally(() => {
              reading = false;
            });
        }, 1000);
      } catch (err) {
        if (stale()) return;
        const status = (err as { response?: { status?: number } } | null)?.response?.status;
        // no server to ask yet: the next try, when this one's time is up. an
        // answer that says no (the game ended, it's someone else's now) is final
        if (again && (status === undefined || status >= 500)) return;
        giveUp(err instanceof Error ? err.message : 'Falling back to control simulator.');
      }
    }

    void connect();

    return () => {
      cancelled = true;
      window.removeEventListener('online', onOnline);
      dropLink(false);
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('keyup', onKeyUp);
      unbindRelease();
      unbindRumbleGuards();
      window.removeEventListener('blur', onBlurStopHid);
      document.removeEventListener('visibilitychange', onVisStopHid);
      clearRumbleHold();
      stopOtherRumble();
      rumble.dispose();
      othersRef.current = null;
      void dualSenseRef.current?.disconnect();
      dualSenseRef.current = null;
      setDualSenseConnected(false);
      setDualSenseName(null);
      setRumbleMissed(false);
      setLinkQuality('good');
      window.clearTimeout(easedTimer);
      setEased(null);
    };
  }, [sessionId, videoRef]);

  const sendInput = (msg: InputMessage) => pressRef.current?.(msg);

  const sendTouchpadClick = (pressed: boolean) => {
    if (pressed) onInputPressRef.current?.();
    sendInput(buildTouchpadClickMessage(pressed));
  };

  const openDualSense = useCallback(async (again: boolean): Promise<boolean> => {
    const mine = (dualSenseRef.current ??= new DualSenseHidSession(
      (motion) => {
        // Preserve bandwidth for button edges. The next WebHID report
        // already contains the latest orientation on both USB and Bluetooth.
        const channel = dcRef.current;
        if (channel && channel.bufferedAmount < 1024) sayTo(channel, motion);
      },
      (touch) => pressRef.current?.(touch),
      () => wholeDualSenseRef.current,
    ));
    mine.onButtonEdge = () => padEdgeRef.current?.();
    const ok = again ? await mine.reconnect() : await mine.connect();
    if (dualSenseRef.current !== mine) {
      void mine.disconnect(); // the stream ended meanwhile
      return false;
    }
    setDualSenseConnected(mine.connected);
    setDualSenseName(mine.connected ? mine.productName : null);
    return ok;
  }, []);

  const connectDualSense = async (): Promise<boolean> => {
    if (!isWebHidSupported()) return false;
    const ok = await openDualSense(false);
    if (ok) keepDualSense(true);
    return ok;
  };

  const disconnectDualSense = async (): Promise<void> => {
    keepDualSense(false);
    await dualSenseRef.current?.disconnect();
    setDualSenseConnected(false);
    setDualSenseName(null);
  };

  // one that was connected here before is again, with the stream and with its
  // cable: at once where all of it is of use, else when a game first rumbles
  const dualSenseUseful = wholeDualSense || rumbleMissed;
  useEffect(() => {
    const hid = webHid();
    if (!sessionId || !hid) return;
    let over = false;
    const again = async () => {
      if (!wantsDualSense() || dualSenseRef.current?.connected) return;
      // over Bluetooth the browser may not hear its buttons any more: this does, in any game
      if (!dualSenseUseful && !(await dualSenseOnBluetooth())) return;
      if (!over) await openDualSense(true);
    };
    // another program has it to itself: there's the button
    const plugged = () => void again().catch(() => {});
    const gone = () => {
      if (dualSenseRef.current?.connected) return;
      setDualSenseConnected(false);
      setDualSenseName(null);
    };
    plugged();
    hid.addEventListener?.('connect', plugged);
    hid.addEventListener?.('disconnect', gone);
    return () => {
      over = true;
      hid.removeEventListener?.('connect', plugged);
      hid.removeEventListener?.('disconnect', gone);
    };
  }, [sessionId, dualSenseUseful, openDualSense]);

  return {
    retry,
    /** a player's seat was freed: its controller shares player 1's */
    dropSeat: (seat: number) => othersRef.current?.drop(seat),
    /** controllers that share may be players of their own again */
    askSeats: () => othersRef.current?.askAgain(),
    streamState,
    statusMessage,
    gamepadConnected,
    playStationPad,
    rumbleMissed,
    liveTelemetry,
    linkQuality,
    eased,
    unavailable,
    sendTouchpad: sendInput,
    sendTouchpadClick,
    sendMouse: sendInput,
    sendKey: sendInput,
    dualSenseSupported,
    dualSenseConnected,
    dualSenseName,
    connectDualSense,
    disconnectDualSense,
  };
}
