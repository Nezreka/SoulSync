import { afterEach, describe, expect, it, vi } from 'vitest';

import { channelsOf, hevcAmong, screenLines, streamAsk, takesSurround } from './stream-ask';
import { setStereoOffer, surroundOffer } from './stream-offer';

const CHROME =
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36';
const HEVC = (profile: number) => ({
  mimeType: 'video/H265',
  sdpFmtpLine: `level-id=180;profile-id=${profile};tier-flag=0;tx-mode=SRST`,
});

/** a computer: its browser, its screen and what it's plugged into */
function computer({
  codecs = [HEVC(1), HEVC(2)] as { mimeType: string; sdpFmtpLine?: string }[],
  hdr = false,
  height = 1440,
  scale = 1.5,
  channels = 2,
  agent = CHROME,
} = {}) {
  vi.stubGlobal('RTCRtpReceiver', { getCapabilities: () => ({ codecs }) });
  vi.stubGlobal('screen', { width: (height * 16) / 9, height });
  vi.stubGlobal('devicePixelRatio', scale);
  vi.stubGlobal('matchMedia', (q: string) => ({ matches: hdr && q === '(dynamic-range: high)' }));
  const close = vi.fn(() => Promise.resolve());
  vi.stubGlobal(
    'AudioContext',
    class {
      destination = { maxChannelCount: channels };
      close = close;
    },
  );
  vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue(agent);
  return { close };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('what a stream is asked for', () => {
  it('a 4K HDR screen with a receiver: all of it', () => {
    const { close } = computer({ hdr: true, channels: 8 });
    expect(streamAsk({ hevc: true, pc: true })).toEqual({
      prefer_hevc: true,
      screen_height: 2160,
      hdr: true,
      audio_channels: 8,
    });
    expect(close).toHaveBeenCalled(); // only asked, not left open
  });

  it('a plain laptop: what it shows, and nothing it hasn’t got', () => {
    computer({ height: 1080, scale: 1 });
    expect(streamAsk({ hevc: true, pc: true })).toEqual({ prefer_hevc: true, screen_height: 1080 });
  });

  it('HDR needs the screen, the ten-bit decoder and the bridge', () => {
    computer({ hdr: true, codecs: [HEVC(1)] });
    expect(streamAsk({ hevc: true, pc: true }).hdr).toBeUndefined();
    computer({ hdr: true });
    expect(streamAsk({ hevc: false, pc: true })).toEqual({
      prefer_hevc: false,
      screen_height: 2160,
    });
  });

  it('a console has two channels, whatever the speakers are', () => {
    computer({ channels: 8 });
    expect(streamAsk({ hevc: true, pc: false }).audio_channels).toBeUndefined();
  });

  it('a browser that isn’t Chrome’s kind isn’t offered surround', () => {
    computer({ channels: 8, agent: 'Mozilla/5.0 (X11; Linux) Gecko/20100101 Firefox/150.0' });
    expect(streamAsk({ hevc: true, pc: true }).audio_channels).toBeUndefined();
    expect(takesSurround(CHROME)).toBe(true);
    expect(takesSurround('... CriOS/150.0 Mobile/15E148 Safari/604.1')).toBe(false);
  });

  it('reads the parts', () => {
    expect(hevcAmong([{ mimeType: 'video/H264' }, { mimeType: 'video/HEVC' }])).toEqual({
      plays: true,
      tenBit: false,
    });
    // VP9's profile 2 is no HEVC
    expect(hevcAmong([{ mimeType: 'video/VP9', sdpFmtpLine: 'profile-id=2' }]).plays).toBe(false);
    expect([1, 2, 5, 6, 7, 8, 16].map(channelsOf)).toEqual([2, 2, 2, 6, 6, 8, 8]);
    // a phone held upright, and a screen nothing is known of
    expect(screenLines({ width: 412, height: 915 }, 2.625)).toBe(1082);
    expect(screenLines({ width: 0, height: 0 }, 1)).toBe(0);
  });
});

const SOUND = { channels: 6, streams: 4, coupled: 2, mapping: [0, 1, 4, 5, 2, 3] };
const sdp = (...lines: string[]) => `${lines.join('\r\n')}\r\n`;

describe('surround in the offer', () => {
  it('comes first, with a number neither the picture nor the sound has', () => {
    expect(
      surroundOffer(
        sdp(
          'm=video 9 UDP/TLS/RTP/SAVPF 96 97',
          'a=rtpmap:96 H264/90000',
          'a=rtpmap:97 rtx/90000',
          'm=audio 9 UDP/TLS/RTP/SAVPF 111 63',
          'a=mid:1',
          'a=rtpmap:111 opus/48000/2',
        ),
        SOUND,
      ),
    ).toBe(
      sdp(
        'm=video 9 UDP/TLS/RTP/SAVPF 96 97',
        'a=rtpmap:96 H264/90000',
        'a=rtpmap:97 rtx/90000',
        'm=audio 9 UDP/TLS/RTP/SAVPF 98 111 63',
        'a=mid:1',
        'a=rtpmap:98 multiopus/48000/6',
        'a=fmtp:98 channel_mapping=0,1,4,5,2,3;coupled_streams=2;minptime=5;num_streams=4;useinbandfec=1',
        'a=rtpmap:111 opus/48000/2',
      ),
    );
  });

  it('finds a number when all the usual ones are taken, and leaves a silent stream be', () => {
    const all = Array.from({ length: 32 }, (_, i) => `a=rtpmap:${96 + i} x/90000`);
    const out = surroundOffer(
      sdp('m=video 9 X 96', ...all, 'm=audio 9 X 9', 'a=rtpmap:9 G722/8000'),
      SOUND,
    );
    expect(out).toContain('m=audio 9 X 35 9\r\na=rtpmap:35 multiopus/48000/6\r\n');
    const picture = sdp('m=video 9 X 96', 'a=rtpmap:96 H264/90000');
    expect(surroundOffer(picture, SOUND)).toBe(picture);
  });

  it('a browser that refuses it gets its two channels', async () => {
    const tried: string[] = [];
    const pc = {
      createOffer: () =>
        Promise.resolve({
          type: 'offer',
          sdp: sdp('m=audio 9 X 111', 'a=rtpmap:111 opus/48000/2'),
        }),
      setLocalDescription: (d: { sdp: string }) => {
        tried.push(d.sdp);
        return d.sdp.includes('multiopus') ? Promise.reject(new Error('no')) : Promise.resolve();
      },
    } as unknown as RTCPeerConnection;
    const sent = await setStereoOffer(pc, SOUND);
    expect(tried).toHaveLength(2);
    expect(sent).toBe(tried[1]);
    expect(sent).toContain('stereo=1');
    expect(sent).not.toContain('multiopus');
    // and with two channels nothing else is tried
    tried.length = 0;
    await setStereoOffer(pc, null);
    expect(tried).toHaveLength(1);
  });
});
