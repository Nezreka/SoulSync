/**
 * What the browser says of the stream, a reading at a time. Every number is of
 * the time since the last reading: the browser's own are totals since the
 * start, and a decoder that got slow, or a network that began to lose packets,
 * hardly moved an hour's average.
 */

import { intervalBufferMs, intervalLossPct } from './input-latency';

type Stat = Record<string, unknown>;

export interface StreamReading {
  rttMs: number;
  decodeMs: number;
  jitterMs: number;
  packetLossPct: number;
  bitrateKbps: number;
  fps: number;
  framesDropped: number;
  newDrops: number;
  route: string | null;
  codec: string;
  height: number;
  freezeCount: number;
  /** freezes since the last reading */
  newFreezes: number;
  /** the part of the sound since the last reading the browser had to make up */
  audioConcealedPct: number | null;
  audioBufferMs: number | null;
  videoBufferMs: number | null;
  /** totals, for the start of the picture (video-start.ts) */
  bytesReceived: number;
  framesDecoded: number;
}

const round1 = (v: number) => Math.round(v * 10) / 10;
const num = (s: Stat | null | undefined, key: string) => Number(s?.[key] ?? 0) || 0;

/** the pair the connection uses: others that once answered keep their old round trip */
function pairInUse(stats: Stat[]): Stat | undefined {
  const pairs = stats.filter((s) => s.type === 'candidate-pair');
  const chosen = stats.find((s) => s.type === 'transport')?.selectedCandidatePairId;
  return (
    pairs.find((s) => chosen && s.id === chosen) ??
    pairs.find((s) => s.selected === true) ?? // Firefox
    pairs.find((s) => s.nominated === true && s.state === 'succeeded') ??
    pairs.find((s) => s.state === 'succeeded')
  );
}

export class StreamStats {
  private video: Stat | null = null;
  private audio: Stat | null = null;

  read(report: { forEach: (fn: (stat: unknown) => void) => void }): StreamReading {
    const stats: Stat[] = [];
    report.forEach((s) => stats.push(s as Stat));
    const inbound = (kind: string) =>
      stats.find((s) => s.type === 'inbound-rtp' && s.kind === kind) ?? null;
    const video = inbound('video');
    const audio = inbound('audio');
    const sameStream = (a: Stat | null, b: Stat | null) =>
      a && b && a.ssrc === b.ssrc && a.id === b.id ? a : null;
    const before = sameStream(this.video, video);
    const previousAudio = sameStream(this.audio, audio);
    const pair = pairInUse(stats);
    const candidate = (id: unknown) => stats.find((s) => id && s.id === id);
    const local = candidate(pair?.localCandidateId);
    const peer = candidate(pair?.remoteCandidateId);
    const relay = local?.candidateType === 'relay' || peer?.candidateType === 'relay';
    const path = relay ? 'Relay' : local?.candidateType && peer?.candidateType ? 'Direct' : '';
    const transport = local?.relayProtocol ?? local?.protocol;
    const protocol = typeof transport === 'string' ? transport.toUpperCase() : '';
    const codec = candidate(video?.codecId)?.mimeType;
    const since = (key: string) => Math.max(0, num(video, key) - num(before, key));

    const decoded = since('framesDecoded');
    const span = before ? num(video, 'timestamp') - num(before, 'timestamp') : 0;
    const heard = num(audio, 'totalSamplesReceived') - num(previousAudio, 'totalSamplesReceived');
    const madeUp = num(audio, 'concealedSamples') - num(previousAudio, 'concealedSamples');
    const reading: StreamReading = {
      route: path ? [path, protocol].filter(Boolean).join(' ') : null,
      codec: typeof codec === 'string' ? codec.toLowerCase() : '',
      height: num(video, 'frameHeight'),
      newDrops: before ? since('framesDropped') : 0,
      rttMs: round1(num(pair, 'currentRoundTripTime') * 1000),
      decodeMs: decoded > 0 ? round1((since('totalDecodeTime') / decoded) * 1000) : 0,
      jitterMs: round1(num(video, 'jitter') * 1000),
      packetLossPct: video ? intervalLossPct(before as never, video as never) : 0,
      bitrateKbps: span > 0 ? Math.round((since('bytesReceived') * 8) / span) : 0,
      fps: round1(num(video, 'framesPerSecond')),
      framesDropped: num(video, 'framesDropped'),
      freezeCount: num(video, 'freezeCount'),
      newFreezes: before ? since('freezeCount') : 0,
      audioConcealedPct:
        previousAudio && heard > 0 ? round1((Math.max(0, madeUp) / heard) * 100) : null,
      audioBufferMs: audio ? intervalBufferMs(previousAudio as never, audio as never) : null,
      videoBufferMs: video ? intervalBufferMs(before as never, video as never) : null,
      bytesReceived: num(video, 'bytesReceived'),
      framesDecoded: num(video, 'framesDecoded'),
    };
    if (video) this.video = video;
    if (audio) this.audio = audio;
    return reading;
  }
}

/** a PC's stream that was too much for the network, and came back with fewer
 * lines or only with less in each */
export interface EasedStream {
  was: number;
  height: number;
}

export const easedWords = ({ was, height }: EasedStream) =>
  height && height < was
    ? `Slow network: picture lowered to ${height}p`
    : 'Slow network: picture quality lowered';

export type LinkQuality = 'good' | 'fair' | 'poor';

/**
 * How the connection is doing, for the sign on the picture. One bad second is
 * said at once; it takes three good ones in a row to take it back, so the sign
 * doesn't blink through a rough patch.
 */
export class LinkQualityMeter {
  private shown: LinkQuality = 'good';
  private better = 0;

  note(r: Pick<StreamReading, 'packetLossPct' | 'rttMs' | 'jitterMs' | 'newFreezes'>): LinkQuality {
    const now: LinkQuality =
      r.packetLossPct >= 5 || r.rttMs >= 150 || r.newFreezes > 0
        ? 'poor'
        : r.packetLossPct >= 1 || r.rttMs >= 70 || r.jitterMs >= 25
          ? 'fair'
          : 'good';
    const rank = { good: 0, fair: 1, poor: 2 };
    if (rank[now] >= rank[this.shown]) {
      this.shown = now;
      this.better = 0;
    } else if (++this.better >= 3) {
      this.shown = now;
      this.better = 0;
    }
    return this.shown;
  }
}

// A short, reversible hint for receivers that conceal audio on a jittery
// link. Never change video buffering or chase a single late packet.
export class AudioBufferTarget {
  private rough = 0;
  private clean = 0;
  private target = 0;

  note(concealed: number | null): number | null {
    this.rough = concealed != null && concealed >= 1 ? this.rough + 1 : 0;
    this.clean = concealed != null && concealed < 0.2 ? this.clean + 1 : 0;
    const next = this.rough >= 3 ? 15 : this.clean >= 10 ? 0 : this.target;
    if (next === this.target) return null;
    this.target = next;
    return next;
  }
}

// A compositor can accept several pictures between two JS callbacks.
// Count submissions with presentedFrames, preserving callback cadence as
// a separate measurement. Neither counter proves physical scanout.
export class PresentationGaps {
  private first = 0;
  private last?: number;
  private firstCount?: number;
  private lastCount?: number;
  private samples: number[] = [];

  frame(at: number, presented?: number) {
    if (!Number.isFinite(at)) return;
    if (
      this.samples.length >= 256 ||
      (this.last != null && (at < this.last || at - this.last > 2500)) ||
      (presented != null && this.lastCount != null && presented < this.lastCount)
    )
      this.reset();
    if (this.last === undefined) {
      this.first = at;
      this.firstCount = presented;
    } else if (at > this.last) {
      this.samples.push(at - this.last);
    }
    this.last = at;
    this.lastCount = presented;
  }

  private reset() {
    this.samples.length = 0;
    this.firstCount = undefined;
    this.lastCount = undefined;
    this.last = undefined;
  }

  read(visible = true) {
    const gaps = this.samples.sort((a, b) => a - b);
    const span = (this.last ?? this.first) - this.first;
    const enough = visible && span >= 250 && span <= 2500;
    const rates = {
      frameGapP95Ms:
        visible && gaps.length ? round1(gaps[Math.ceil(gaps.length * 0.95) - 1]) : null,
      callbackFps: enough ? round1((gaps.length * 1000) / span) : null,
      submittedFps:
        enough && this.lastCount != null && this.firstCount != null
          ? round1(((this.lastCount - this.firstCount) * 1000) / span)
          : null,
    };
    this.reset();
    return rates;
  }
}

// Coalesce analog motion and heartbeats under backpressure. Button edges
// (especially releases) still go out immediately. The sender commits no
// state on a skipped tick so the newest snapshot follows when it drains.
export const deferSnapshot = (buffered: number, mask: number, last?: number) =>
  buffered >= 1024 && mask === last;

// Same-tab, same-codec only. A slow decoder needs fewer pixels. Never
// infer device capacity from throughput on a quiet scene or a lossy link.
const limits = new Map<string, { lines: number; until: number }>();
export function decoderLimit(codec: string, now: number) {
  const limit = limits.get(codec);
  return limit && now < limit.until ? limit.lines : undefined;
}

export class DecodePressure {
  private count = 0;
  private profile = '';

  note(r: StreamReading, now: number) {
    const profile = r.codec + '/' + r.height;
    if (this.profile !== profile) this.count = 0;
    this.profile = profile;
    const overloaded =
      r.codec &&
      r.height >= 1080 &&
      r.newDrops >= 2 &&
      r.packetLossPct === 0 &&
      r.jitterMs < 15 &&
      r.fps > 0 &&
      r.decodeMs * r.fps >= 800;
    this.count = overloaded ? this.count + 1 : 0;
    if (this.count === 5) {
      limits.set(r.codec, {
        lines: r.height > 1440 ? 1440 : r.height > 1080 ? 1080 : 720,
        until: now + 600000,
      });
    }
  }
}
