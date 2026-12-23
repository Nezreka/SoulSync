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

/** make the offer and set it on the connection; the SDP to send */
export async function setStereoOffer(pc: RTCPeerConnection): Promise<string> {
  const offer = await pc.createOffer();
  const sdp = offer.sdp ?? '';
  const stereo = stereoOffer(sdp);
  try {
    await pc.setLocalDescription(stereo ? { type: 'offer', sdp: stereo } : offer);
    return stereo;
  } catch {
    // a browser that won't have its offer changed: one channel is better than none
    await pc.setLocalDescription(offer);
    return sdp;
  }
}
