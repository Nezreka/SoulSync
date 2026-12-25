import { describe, expect, it } from 'vitest';

import { stereoOffer } from './stream-offer';
import { LinkQualityMeter, StreamStats } from './stream-stats';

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
