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
    const before = this.video;
    const since = (key: string) => Math.max(0, num(video, key) - num(before, key));

    const decoded = since('framesDecoded');
    const span = before ? num(video, 'timestamp') - num(before, 'timestamp') : 0;
    const heard = num(audio, 'totalSamplesReceived') - num(this.audio, 'totalSamplesReceived');
    const madeUp = num(audio, 'concealedSamples') - num(this.audio, 'concealedSamples');
    const reading: StreamReading = {
      rttMs: round1(num(pairInUse(stats), 'currentRoundTripTime') * 1000),
      decodeMs: decoded > 0 ? round1((since('totalDecodeTime') / decoded) * 1000) : 0,
      jitterMs: round1(num(video, 'jitter') * 1000),
      packetLossPct: video ? intervalLossPct(before as never, video as never) : 0,
      bitrateKbps: span > 0 ? Math.round((since('bytesReceived') * 8) / span) : 0,
      fps: round1(num(video, 'framesPerSecond')),
      framesDropped: num(video, 'framesDropped'),
      freezeCount: num(video, 'freezeCount'),
      newFreezes: before ? since('freezeCount') : 0,
      audioConcealedPct:
        this.audio && heard > 0 ? round1((Math.max(0, madeUp) / heard) * 100) : null,
      audioBufferMs: audio ? intervalBufferMs(this.audio as never, audio as never) : null,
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
