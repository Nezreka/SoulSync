/**
 * What this screen, its speakers and this browser make of a PC's or a
 * console's stream. The server asks the PC for that and no more: a 4K HDR
 * monitor gets 4K in HDR, a laptop gets what it shows.
 */

import { padKindNow } from './pad-kind';
import { decoderLimit } from './stream-stats';

export interface StreamAsk {
  /** the lines this screen has */
  screen_height?: number;
  prefer_hevc: boolean;
  hdr?: boolean;
  /** 6 or 8: the sound goes out to a receiver */
  audio_channels?: number;
  /** what a PC should take the controller for, when that's not an Xbox one (pad-kind.ts) */
  pad_kind?: number;
}

interface Codec {
  mimeType?: string;
  sdpFmtpLine?: string;
}

/** whether a browser plays HEVC over WebRTC, and in the ten bits a colour HDR comes in */
export function hevcAmong(codecs: readonly Codec[]): { plays: boolean; tenBit: boolean } {
  const hevc = codecs.filter((c) => /^video\/(?:h265|hevc)$/i.test(c.mimeType ?? ''));
  return {
    plays: hevc.length > 0,
    tenBit: hevc.some((c) => /(?:^|;)\s*profile-id=2\s*(?:;|$)/.test(c.sdpFmtpLine ?? '')),
  };
}

function hevcHere() {
  try {
    return hevcAmong(RTCRtpReceiver.getCapabilities?.('video')?.codecs ?? []);
  } catch {
    return { plays: false, tenBit: false };
  }
}

/** the screen's own lines: a page on a 4K screen at 150% is told it has 1440 */
export function screenLines(
  screen: { width: number; height: number } = window.screen,
  scale: number = window.devicePixelRatio || 1,
): number {
  return Math.round(Math.min(screen.width, screen.height) * scale) || 0;
}

function hdrScreen(): boolean {
  return ['(dynamic-range: high)', '(video-dynamic-range: high)'].some(
    (q) => window.matchMedia?.(q)?.matches,
  );
}

/** the channels the sound goes out in: 2, or the 6 or 8 of a receiver */
export function channelsOf(most: number): 2 | 6 | 8 {
  return most >= 8 ? 8 : most >= 6 ? 6 : 2;
}

/** surround over WebRTC is a thing of Chrome and what's built on it. another
 *  browser may take the offer and then play nothing at all */
export function takesSurround(agent: string = navigator.userAgent): boolean {
  return /\bChrom(?:e|ium)\//.test(agent);
}

function speakers(): 2 | 6 | 8 {
  if (!takesSurround()) return 2;
  try {
    const out = new AudioContext();
    const channels = channelsOf(out.destination.maxChannelCount);
    void out.close();
    return channels;
  } catch {
    return 2;
  }
}

/** [hevc]: whether the server's bridge sends it. a console has two channels of sound and no more */
export function streamAsk({ hevc, pc }: { hevc: boolean; pc: boolean }): StreamAsk {
  const plays = hevcHere();
  const cap = decoderLimit(hevc && plays.plays ? 'video/h265' : 'video/h264', performance.now());
  const lines = Math.min(screenLines(), cap ?? Infinity);
  const channels = pc ? speakers() : 2;
  const pad = pc ? padKindNow() : 0;
  return {
    prefer_hevc: hevc && plays.plays,
    ...(lines ? { screen_height: lines } : {}),
    ...(hevc && plays.tenBit && hdrScreen() ? { hdr: true } : {}),
    ...(channels > 2 ? { audio_channels: channels } : {}),
    ...(pad ? { pad_kind: pad } : {}),
  };
}
