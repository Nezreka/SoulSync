/**
 * The offer a player's or a watcher's connection makes, with stereo sound
 * asked for. Chrome plays Opus in one channel unless its own offer says
 * `stereo=1`: every game sounded mono, whatever the host sent. (Firefox and
 * Safari play what arrives.)
 */
export function stereoOffer(sdp: string): string {
  const opus = [...sdp.matchAll(/^a=rtpmap:(\d+) opus\/48000\/2/gim)].map((m) => m[1]);
  let out = sdp;
  for (const pt of opus) {
    const line = new RegExp(`^a=fmtp:${pt} ([^\\r\\n]*)`, 'm');
    const has = line.exec(out);
    if (!has) {
      out = out.replace(
        new RegExp(`^(a=rtpmap:${pt} [^\\r\\n]*)(\\r?\\n)`, 'm'),
        `$1$2a=fmtp:${pt} stereo=1$2`,
      );
    } else if (!/(?:^|;)\s*stereo=/.test(has[1])) {
      out = out.replace(line, `a=fmtp:${pt} ${has[1]};stereo=1`);
    }
  }
  return out;
}

/** how a PC's surround sound is packed. a player says it in its offer in the same words */
export interface SurroundSound {
  channels: number;
  streams: number;
  coupled: number;
  mapping: number[];
}

/**
 * A PC's surround sound first among what the sound may come as. WebRTC unpacks
 * it the way its own offer says, not the answer. Two channels stay in the
 * offer, for a bridge that has nothing else.
 */
export function surroundOffer(sdp: string, sound: SurroundSound): string {
  const taken = new Set([...sdp.matchAll(/^a=rtpmap:(\d+) /gm)].map((m) => Number(m[1])));
  // a number nothing else has, the picture's formats either: they share the connection
  let pt = 96;
  while (taken.has(pt)) pt = pt === 127 ? 35 : pt + 1;
  const end = sdp.includes('\r\n') ? '\r\n' : '\n';
  const lines = sdp.split(end);
  const media = lines.findIndex((l) => l.startsWith('m=audio '));
  const first = lines.findIndex((l, i) => i > media && l.startsWith('a=rtpmap:'));
  if (media < 0 || first < 0) return sdp;
  lines.splice(
    first,
    0,
    `a=rtpmap:${pt} multiopus/48000/${sound.channels}`,
    `a=fmtp:${pt} channel_mapping=${sound.mapping.join(',')};coupled_streams=${sound.coupled};` +
      `minptime=5;num_streams=${sound.streams};useinbandfec=1`,
  );
  lines[media] = lines[media].replace(/^(m=audio \S+ \S+)/, `$1 ${pt}`);
  return lines.join(end);
}

/** make the offer and set it on the connection; the SDP to send */
export async function setStereoOffer(
  pc: RTCPeerConnection,
  sound?: SurroundSound | null,
): Promise<string> {
  const offer = await pc.createOffer();
  const sdp = offer.sdp ?? '';
  const stereo = stereoOffer(sdp);
  if (sound && stereo) {
    const all = surroundOffer(stereo, sound);
    try {
      await pc.setLocalDescription({ type: 'offer', sdp: all });
      return all;
    } catch {
      // not in this browser: two channels, as ever
    }
  }
  try {
    await pc.setLocalDescription(stereo ? { type: 'offer', sdp: stereo } : offer);
    return stereo;
  } catch {
    // a browser that won't have its offer changed: one channel is better than none
    await pc.setLocalDescription(offer);
    return sdp;
  }
}

/** Independent optional hints. A browser can expose a read-only or
 * unsupported hint and still support the other one. */
export function lowLatency(rx: RTCRtpReceiver & { playoutDelayHint?: number }) {
  try {
    rx.playoutDelayHint = 0;
  } catch {
    // Browser-specific.
  }
  try {
    rx.jitterBufferTarget = 0;
  } catch {
    // Older browser.
  }
}
