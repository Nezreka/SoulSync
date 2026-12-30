import { describe, expect, it } from 'vitest';

import { stereoOffer } from './stream-offer';
import {
  AudioBufferTarget,
  DecodePressure,
  decoderLimit,
  deferSnapshot,
  LinkQualityMeter,
  PresentationGaps,
  StreamStats,
} from './stream-stats';

const report = (...stats: object[]) => ({
  forEach: (fn: (s: unknown) => void) => stats.forEach(fn),
});
const video = (over: object) => ({ type: 'inbound-rtp', kind: 'video', ...over });

describe('StreamStats', () => {
  it('says what the last second was like, not the whole game', () => {
    const s = new StreamStats();
    const start = {
      timestamp: 1000,
      bytesReceived: 1_000_000,
      framesDecoded: 6000,
      totalDecodeTime: 12, // an hour at 2 ms a frame
      packetsLost: 0,
      packetsReceived: 100_000,
      freezeCount: 1,
    };
    expect(s.read(report(video(start))).newFreezes).toBe(0);
    const now = s.read(
      report(
        video({
          ...start,
          timestamp: 2000,
          bytesReceived: 2_250_000,
          framesDecoded: 6060,
          totalDecodeTime: 13.2, // 20 ms each since
          packetsLost: 50,
          packetsReceived: 100_950,
          freezeCount: 3,
        }),
        { type: 'inbound-rtp', kind: 'audio', totalSamplesReceived: 100, concealedSamples: 1 },
      ),
    );
    expect(now).toMatchObject({
      decodeMs: 20,
      packetLossPct: 5,
      bitrateKbps: 10_000,
      newFreezes: 2,
      freezeCount: 3,
      audioConcealedPct: null, // its first reading
    });
    const later = s.read(
      report({
        type: 'inbound-rtp',
        kind: 'audio',
        totalSamplesReceived: 48_100,
        concealedSamples: 481,
      }),
    );
    expect(later.audioConcealedPct).toBe(1);
  });

  it('takes the round trip of the path in use, not of one that answered once', () => {
    const pair = (id: string, rtt: number, over = {}) => ({
      id,
      type: 'candidate-pair',
      state: 'succeeded',
      currentRoundTripTime: rtt,
      ...over,
    });
    const read = (...stats: object[]) => new StreamStats().read(report(...stats)).rttMs;
    expect(
      read({ type: 'transport', selectedCandidatePairId: 'b' }, pair('a', 0.2), pair('b', 0.004)),
    ).toBe(4);
    expect(read(pair('a', 0.2), pair('b', 0.004, { selected: true }))).toBe(4);
    expect(read(pair('a', 0.2), pair('b', 0.004, { nominated: true }))).toBe(4);
    expect(read()).toBe(0);
  });
});

it('shows a rough connection at once and takes it back slowly', () => {
  const m = new LinkQualityMeter();
  const fine = { packetLossPct: 0, rttMs: 5, jitterMs: 2, newFreezes: 0 };
  expect(m.note(fine)).toBe('good');
  expect(m.note({ ...fine, packetLossPct: 2 })).toBe('fair');
  expect(m.note({ ...fine, newFreezes: 1 })).toBe('poor');
  expect(m.note(fine)).toBe('poor');
  expect(m.note({ ...fine, rttMs: 200 })).toBe('poor'); // counting starts again
  expect([m.note(fine), m.note(fine), m.note(fine)]).toEqual(['poor', 'poor', 'good']);
});

describe('stereoOffer', () => {
  const sdp = (fmtp: string) =>
    [
      'm=audio 9 UDP/TLS/RTP/SAVPF 111 63',
      'a=rtpmap:111 opus/48000/2',
      ...(fmtp ? [fmtp] : []),
      'a=rtpmap:63 red/48000/2',
      'a=fmtp:63 111/111',
      '',
    ].join('\r\n');

  it('asks for both channels, once', () => {
    const out = stereoOffer(sdp('a=fmtp:111 minptime=10;useinbandfec=1'));
    expect(out).toContain('a=fmtp:111 minptime=10;useinbandfec=1;stereo=1\r\n');
    expect(out).toContain('a=fmtp:63 111/111\r\n');
    expect(stereoOffer(out)).toBe(out);
  });
  it('adds the line where there is none, and leaves other words alone', () => {
    expect(stereoOffer(sdp(''))).toContain('a=rtpmap:111 opus/48000/2\r\na=fmtp:111 stereo=1\r\n');
    expect(stereoOffer(sdp('a=fmtp:111 sprop-stereo=1'))).toContain('sprop-stereo=1;stereo=1\r\n');
    expect(stereoOffer('v=0\r\n')).toBe('v=0\r\n');
  });
});

it('reports the selected route and resets deltas when the SSRC changes', () => {
  const s = new StreamStats();
  const path = [
    { type: 'transport', selectedCandidatePairId: 'live' },
    { type: 'candidate-pair', id: 'live', localCandidateId: 'a', remoteCandidateId: 'b' },
    {
      type: 'local-candidate',
      id: 'a',
      candidateType: 'relay',
      relayProtocol: 'tcp',
      protocol: 'udp',
    },
    { type: 'remote-candidate', id: 'b', candidateType: 'host' },
  ];
  const first = { ssrc: 1, framesDropped: 10, bytesReceived: 100, timestamp: 100 };
  expect(s.read(report(video(first), ...path)).route).toBe('Relay TCP');
  expect(s.read(report(video({ ...first, framesDropped: 12 }))).newDrops).toBe(2);
  const next = s.read(
    report(video({ ...first, ssrc: 2, framesDropped: 50, bytesReceived: 5000, timestamp: 200 })),
  );
  expect(next).toMatchObject({ newDrops: 0, bitrateKbps: 0, route: null });
});

it('adds limited audio headroom only for sustained concealment then releases it', () => {
  const a = new AudioBufferTarget();
  expect([2, 0, 2, 2, 2, 3, null].map((x) => a.note(x))).toEqual([
    null,
    null,
    null,
    null,
    15,
    null,
    null,
  ]);
  for (let i = 0; i < 9; i++) expect(a.note(0)).toBeNull();
  expect(a.note(0)).toBe(0);
});

it('coalesces queued motion but keeps presses and releases', () => {
  expect(deferSnapshot(4096, 1, 1)).toBe(true);
  expect(deferSnapshot(4096, 1, 0)).toBe(false);
  expect(deferSnapshot(4096, 0, 1)).toBe(false);
  expect(deferSnapshot(0, 1, 1)).toBe(false);
});

it('tracks compositor submission separately from callback cadence', () => {
  const g = new PresentationGaps();
  for (let i = 0; i <= 60; i++) g.frame((i * 1000) / 60, 100 + 2 * i);
  expect(g.read()).toEqual({ frameGapP95Ms: 16.7, callbackFps: 60, submittedFps: 120 });
  for (let i = 0; i <= 120; i++) g.frame(1000 + (i * 1000) / 120);
  expect(g.read()).toEqual({ frameGapP95Ms: 8.3, callbackFps: 120, submittedFps: null });
  expect(g.read()).toEqual({ frameGapP95Ms: null, callbackFps: null, submittedFps: null });
});

it('discards hidden intervals, reset counters and short samples', () => {
  const g = new PresentationGaps();
  for (let i = 1; i <= 60; i++) g.frame(i * 16, i);
  expect(g.read(false)).toEqual({ frameGapP95Ms: null, callbackFps: null, submittedFps: null });
  g.frame(1010, 800);
  g.frame(1500, 830);
  g.frame(1510, 1);
  expect(g.read().submittedFps).toBeNull();
  g.frame(1600, 2);
  g.frame(1700, 8);
  expect(g.read().callbackFps).toBeNull();
});

it('limits the next launch only after sustained codec-specific decoder overload', () => {
  const d = new DecodePressure();
  const slow = {
    ...new StreamStats().read(report()),
    codec: 'video/h265',
    height: 2160,
    fps: 60,
    decodeMs: 15,
    newDrops: 4,
  };
  for (let i = 0; i < 10; i++) d.note({ ...slow, packetLossPct: 2 }, 0);
  for (let i = 0; i < 4; i++) d.note(slow, 0);
  expect(decoderLimit(slow.codec, 0)).toBeUndefined();
  d.note(slow, 0);
  expect(decoderLimit(slow.codec, 1)).toBe(1440);
  expect(decoderLimit('video/h264', 1)).toBeUndefined();
  expect(decoderLimit(slow.codec, 600001)).toBeUndefined();
});
