/**
 * What this screen tells the server for auto quality
 * (core/player/auto_quality.py): its height in real pixels, the codecs it
 * plays, whether it shows HDR, and the speed it measured to the server.
 *
 * The speed is timed on 2 MB of random bytes (/api/player/speedtest), at most
 * once every ten minutes per tab: that is the server's upload and this
 * device's download together, which is what decides a stream.
 */

import { shareHeaders } from '@/platform/share-visit';
import { appURL } from '@/platform/url-base';

import { wantsPieces } from './pieces';

const SPEED_KEY = 'ss.player.kbps';
const SPEED_TTL_MS = 10 * 60_000;
const PROBE_BYTES = 2 * 1024 * 1024;

// Direct-play video probes (WebM VP9 kept here so browsers that direct-play
// .webm VP9 without MP4 VP9 carriage don't unnecessarily convert .webm files).
const CODEC_PROBES: [string, string][] = [
  ['hevc', 'video/mp4; codecs="hvc1.1.6.L120.90"'],
  ['av1', 'video/mp4; codecs="av01.0.08M.08"'],
  ['vp9', 'video/webm; codecs="vp9"'],
];

// Remux-to-fMP4 video probes: proves exact MP4 carriage before the converter
// copies the stream into fragmented MP4 (e.g. Safari/older Firefox VP9-in-MP4).
const MP4_CODEC_PROBES: [string, string][] = [
  ['hevc', 'video/mp4; codecs="hvc1.1.6.L120.90"'],
  ['av1', 'video/mp4; codecs="av01.0.08M.08"'],
  ['vp9', 'video/mp4; codecs="vp09.00.10.08"'],
];

const AUDIO_PROBES: [string, string][] = [
  ['mp3', 'audio/mp4; codecs="mp3"'],
  ['opus', 'audio/mp4; codecs="opus"'],
  ['flac', 'audio/mp4; codecs="flac"'],
  ['ac3', 'audio/mp4; codecs="ac-3"'],
  ['eac3', 'audio/mp4; codecs="ec-3"'],
];

const IN_PIECES = new Set(['aac', 'mp3', 'ac3', 'eac3']);

export interface DeviceCaps {
  max_h: number;
  codecs: string;
  mp4_codecs?: string;
  acodecs?: string;
  hdr: 0 | 1;
}

function plays(type: string): boolean {
  try {
    const ms = (globalThis as { MediaSource?: { isTypeSupported?: (t: string) => boolean } })
      .MediaSource;
    if (ms?.isTypeSupported?.(type)) return true;
    const el = typeof document !== 'undefined' ? document.createElement('video') : null;
    return !!el && el.canPlayType(type) === 'probably';
  } catch {
    return false;
  }
}

export function deviceCaps(): DeviceCaps {
  const w = typeof screen !== 'undefined' ? screen.width : 1920;
  const h = typeof screen !== 'undefined' ? screen.height : 1080;
  const ratio = typeof devicePixelRatio === 'number' && devicePixelRatio > 0 ? devicePixelRatio : 1;
  // the picture's height on this screen held sideways: its shorter side
  const maxH = Math.round(Math.min(w, h) * ratio);
  const mp4Codecs = ['h264', ...MP4_CODEC_PROBES.filter(([, type]) => plays(type)).map(([c]) => c)];
  const codecs = Array.from(
    new Set([...mp4Codecs, ...CODEC_PROBES.filter(([, type]) => plays(type)).map(([c]) => c)]),
  );
  let acodecs = ['aac', ...AUDIO_PROBES.filter(([, type]) => plays(type)).map(([c]) => c)];
  const pieces = wantsPieces();
  // what a converted video may keep of the file: safari takes only these in pieces
  if (pieces) acodecs = acodecs.filter((c) => IN_PIECES.has(c));
  let hdr: 0 | 1 = 0;
  try {
    hdr = typeof matchMedia === 'function' && matchMedia('(dynamic-range: high)').matches ? 1 : 0;
  } catch {
    hdr = 0;
  }
  return {
    max_h: maxH,
    codecs: codecs.join(','),
    mp4_codecs: pieces ? 'h264' : mp4Codecs.join(','),
    acodecs: acodecs.join(','),
    hdr,
  };
}

function remembered(): number | null {
  try {
    const raw = sessionStorage.getItem(SPEED_KEY);
    if (!raw) return null;
    const { kbps, at } = JSON.parse(raw) as { kbps: number; at: number };
    return Date.now() - at < SPEED_TTL_MS && kbps > 0 ? kbps : null;
  } catch {
    return null;
  }
}

let probing: Promise<number | null> | null = null;

/** the speed to this server in kbps, measured now or not long ago (null: unknown) */
export function measuredKbps(): Promise<number | null> {
  const known = remembered();
  if (known) return Promise.resolve(known);
  if (probing) return probing;
  probing = (async () => {
    try {
      const started = performance.now();
      const res = await fetch(appURL(`/api/player/speedtest?bytes=${PROBE_BYTES}`), {
        cache: 'no-store',
        credentials: 'same-origin',
        headers: shareHeaders('/api/player/speedtest'),
      });
      if (!res.ok) return null;
      const bytes = (await res.arrayBuffer()).byteLength;
      const secs = Math.max(0.05, (performance.now() - started) / 1000);
      const kbps = Math.round((bytes * 8) / secs / 1000);
      try {
        sessionStorage.setItem(SPEED_KEY, JSON.stringify({ kbps, at: Date.now() }));
      } catch {
        /* private mode: measured again next time */
      }
      return kbps;
    } catch {
      return null;
    } finally {
      probing = null;
    }
  })();
  return probing;
}

/** a remembered answer to "convert this 4K file?" on this device */
const FOURK_KEY = 'ss.player.fourk';

export function rememberedFourK(): 'convert' | 'original' | null {
  try {
    const v = localStorage.getItem(FOURK_KEY);
    return v === 'convert' || v === 'original' ? v : null;
  } catch {
    return null;
  }
}

export function rememberFourK(answer: 'convert' | 'original' | null) {
  try {
    if (answer) localStorage.setItem(FOURK_KEY, answer);
    else localStorage.removeItem(FOURK_KEY);
  } catch {
    /* private mode: asked again next time */
  }
}
