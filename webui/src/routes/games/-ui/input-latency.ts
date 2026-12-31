/**
 * Press to screen, measured: how long from sending an input change until a
 * frame that read it is on screen.
 *
 * The game host stamps each frame with the input seq it read and sends
 * {type: 'frame', slot, seq, rtp} on the data channel (rtp: the frame's RTP
 * timestamp). The browser knows each presented frame's RTP timestamp
 * (requestVideoFrameCallback's rtpTimestamp) and when it shows
 * (expectedDisplayTime). Both ends of the measurement are on this device's
 * own clock. A skipped callback can move a sample to a slightly later
 * frame. The bridge reports forwarding time, not game response.
 *
 * The echo and the frame can arrive in either order (the data channel and the
 * video are separate paths), so each side waits for the other. Only input
 * CHANGES are timed (a heartbeat resend isn't a press). It counts the whole
 * stream: input on the wire, waiting for the next emulated frame, emulation,
 * encode, the picture on the wire, the jitter buffer, decode, and the
 * compositor. It doesn't count a game's own frames of lag after it reads input.
 */

// Video uses a 90 kHz RTP clock. Chrome may skip callbacks at high frame
// rates. Allow the next displayed picture within 50 ms of media time.
// Unsigned subtraction follows the 32-bit clock across wrap.
const MAX_FORWARD_TICKS = 4500;
const HALF_RANGE = 0x80000000;
const uint32Distance = (value: number, reference: number) => (value - reference) >>> 0;
const KEEP = 300;

// Preserve the existing upper median. Tail percentiles use nearest
// rank, as in the offline camera comparison.
function rank(p: number, n: number) {
  return p === 0.5 ? Math.floor(n / 2) : Math.max(0, Math.min(n - 1, Math.ceil(p * n) - 1));
}

export class InputLatencyMeter {
  private sent = new Map<number, number>();
  private lastRtp?: number;
  private shownByRtp = new Map<number, number>();
  private waiting = new Map<number, { sent: number; rtp: number }>();
  private samples: number[] = [];
  private readonly size: number;

  constructor(size = 60) {
    this.size = size;
  }

  /** an input change went out with this seq at `at` (ms, performance.now) */
  noteSent(seq: number, at: number) {
    this.sent.set(seq, at);
    trim(this.sent);
  }

  /** the host's echo: the frame with this RTP timestamp read input up to `seq` */
  noteAck(seq: number, rtp: number) {
    if (!this.sent.size) return;
    let shown = this.shownByRtp.get(rtp);
    if (
      shown === undefined &&
      this.lastRtp !== undefined &&
      uint32Distance(this.lastRtp, rtp) < HALF_RANGE
    ) {
      // A late echo may arrive after the next frame has already appeared.
      // Search in presentation order, never backwards from the newest frame.
      for (const [stamp, at] of this.shownByRtp) {
        if (uint32Distance(stamp, rtp) <= MAX_FORWARD_TICKS) {
          shown = at;
          break;
        }
      }
    }
    for (const [s, sent] of this.sent) {
      if (uint32Distance(seq, s) >= HALF_RANGE) continue;
      // The first covering ACK claims the change. A later press must
      // never absorb the wait for a missing presentation callback.
      this.sent.delete(s);
      if (shown !== undefined) this.record(sent, shown);
      else this.waiting.set(s, { sent, rtp });
    }
    trim(this.waiting);
  }

  /** A frame submitted to the compositor, with its scheduled display time. */
  notePresented(rtp: number, at: number) {
    this.lastRtp = rtp;
    this.shownByRtp.set(rtp, at);
    trim(this.shownByRtp);
    if (!this.waiting.size) return;
    for (const [seq, change] of this.waiting) {
      const delta = uint32Distance(rtp, change.rtp);
      if (delta >= HALF_RANGE && at - change.sent < 1000) continue;
      this.waiting.delete(seq);
      if (delta <= MAX_FORWARD_TICKS) this.record(change.sent, at);
    }
  }

  private record(sent: number, shown: number) {
    const ms = shown - sent;
    if (ms >= 0 && ms < 1000) {
      this.samples.push(ms);
      if (this.samples.length > this.size) this.samples.shift();
    }
  }

  get count(): number {
    return this.samples.length;
  }

  /** the p-th percentile of the recent samples (ms, one decimal), null with none */
  percentile(p: number, recent = this.size): number | null {
    if (!this.samples.length) return null;
    const sorted = this.samples.slice(-recent).sort((a, b) => a - b);
    const v = sorted[rank(p, sorted.length)];
    return Math.round(v * 10) / 10;
  }
}

function trim(m: Map<number, unknown>) {
  while (m.size > KEEP) m.delete(m.keys().next().value as number);
}

/**
 * the share of packets lost between two inbound-rtp samples (%), for the
 * host's bitrate: what NACK couldn't bring back. nackCount isn't loss (it
 * counts NACK messages, each naming any number of packets, and a repaired
 * packet cost the picture nothing): wifi's everyday loss mustn't cut the bitrate
 */
export function intervalLossPct(
  prev: { packetsLost?: number; packetsReceived?: number } | null,
  cur: { packetsLost?: number; packetsReceived?: number },
): number {
  if (!prev) return 0;
  const lost = Math.max(0, (cur.packetsLost ?? 0) - (prev.packetsLost ?? 0));
  const recv = Math.max(0, (cur.packetsReceived ?? 0) - (prev.packetsReceived ?? 0));
  return lost + recv > 0 ? Math.round((lost / (lost + recv)) * 1000) / 10 : 0;
}

/** a receiver's buffer delay over the last interval (ms), from jitterBufferDelay / EmittedCount */
export function intervalBufferMs(
  prev: { jitterBufferDelay?: number; jitterBufferEmittedCount?: number } | null,
  cur: { jitterBufferDelay?: number; jitterBufferEmittedCount?: number },
): number | null {
  if (!prev) return null;
  const n = (cur.jitterBufferEmittedCount ?? 0) - (prev.jitterBufferEmittedCount ?? 0);
  if (n <= 0) return null;
  const d = (cur.jitterBufferDelay ?? 0) - (prev.jitterBufferDelay ?? 0);
  return Math.round((d / n) * 10000) / 10;
}

/**
 * Rolling frame durations (ms). Arrival to display is computed from
 * `requestVideoFrameCallback`'s `expectedDisplayTime - receiveTime`.
 */
export class FrameDisplayLatencyMeter {
  private samples: number[] = [];
  private readonly size: number;

  constructor(size = 60) {
    this.size = size;
  }

  noteFrame(receiveTimeMs: number | undefined, expectedDisplayTimeMs: number | undefined): void {
    if (receiveTimeMs === undefined || expectedDisplayTimeMs === undefined) return;
    this.noteDuration(expectedDisplayTimeMs - receiveTimeMs);
  }

  noteDuration(ms: number): void {
    if (!Number.isFinite(ms) || ms < 0 || ms >= 1000) return;
    this.samples.push(ms);
    if (this.samples.length > this.size) this.samples.shift();
  }

  get count(): number {
    return this.samples.length;
  }

  medianMs(): number | null {
    return this.percentile(0.5, 60);
  }

  percentile(p: number, recent = this.size): number | null {
    if (!this.samples.length) return null;
    const sorted = this.samples.slice(-recent).sort((a, b) => a - b);
    const v = sorted[rank(p, sorted.length)];
    return Math.round(v * 10) / 10;
  }
}
