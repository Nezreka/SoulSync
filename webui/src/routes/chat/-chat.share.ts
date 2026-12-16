/**
 * a direct share of a wanted release (chat.js's want.share / want.accept):
 * someone posts a wanted card, a member with the release in their library
 * offers it, the asker accepts and the files download from the sharer's
 * shares. this is the pure part: building the offer the bus carries and
 * reading one back, with chat.js's exact field names and limits, so the
 * two pages and every other SoulSync client agree.
 */
import type { ResolvedShare } from './-chat.api';

/** what a want.share carries (chat.js _sendActiveShareOffer) */
export interface ShareOfferPayload {
  to: string;
  t: string;
  a: string;
  al: string;
  ty: string;
  y: string;
  img: string;
  ar_img: string;
  cnt: number;
  sz: number;
  fmt: string;
  dir: string;
  /** "filename|size|bitrate|title", at most 32 */
  tr: string[];
}

/** a resolved release, ready to confirm and send */
export interface ShareOffer {
  to: string;
  title: string;
  artist: string;
  album: string;
  type: string;
  year: string;
  image: string;
  artistImage: string;
  trackCount: number;
  totalSize: number;
  format: string;
  directory: string;
  tracks: { filename: string; size: number; bitrate: number; title: string }[];
}

/** the card's own fields, the fallbacks when the library lookup has none */
export interface WantedCardInfo {
  requester: string;
  title: string;
  artist: string;
  album: string;
  type: string;
  image: string;
  artistImage: string;
  year: string;
}

export function offerFrom(card: WantedCardInfo, d: ResolvedShare): ShareOffer | null {
  const tracks = (d.tracks ?? [])
    .filter((t) => t && t.filename)
    .map((t) => ({
      filename: String(t.filename),
      size: Number(t.size) || 0,
      bitrate: Number(t.bitrate) || 0,
      title: String(t.title ?? ''),
    }));
  if (!d.found || !tracks.length) return null;
  const ext = /\.([a-z0-9]+)$/i.exec(tracks[0]!.filename)?.[1];
  return {
    to: card.requester,
    title: d.title || card.title,
    artist: d.artist || card.artist,
    album: d.title || card.album || card.title,
    type: d.type || card.type || 'album',
    year: d.year || card.year || '',
    image: d.image_url || card.image || '',
    artistImage: d.artist_image_url || card.artistImage || '',
    trackCount: d.track_count || tracks.length,
    totalSize: d.total_size || 0,
    format: ext ? ext.toUpperCase() : 'AUDIO',
    directory: d.directory || '',
    tracks,
  };
}

/** the bus payload, with chat.js's caps (the protocol's size budget) */
export function offerPayload(o: ShareOffer): ShareOfferPayload {
  return {
    to: o.to,
    t: o.title.slice(0, 120),
    a: o.artist.slice(0, 120),
    al: o.album.slice(0, 120),
    ty: o.type || 'album',
    y: o.year.slice(0, 4),
    img: o.image.slice(0, 250),
    ar_img: o.artistImage.slice(0, 250),
    cnt: o.trackCount || Math.min(o.tracks.length, 32),
    sz: o.totalSize || 0,
    fmt: (o.format || 'FLAC').slice(0, 10),
    dir: o.directory.slice(0, 200),
    tr: o.tracks
      .slice(0, 32)
      .map((t) => [t.filename, t.size || 0, t.bitrate || 0, t.title.slice(0, 80)].join('|')),
  };
}

/** the files an offer names; complete when it lists every track it says it has */
export function offerFiles(p: Partial<ShareOfferPayload>): {
  files: { filename: string; size: number }[];
  complete: boolean;
} {
  const files = (Array.isArray(p.tr) ? p.tr : [])
    .map((s) => String(s).split('|'))
    .filter((parts) => parts[0])
    .map((parts) => ({ filename: parts[0]!, size: Number(parts[1]) || 0 }));
  return { files, complete: files.length > 0 && files.length >= (Number(p.cnt) || 0) };
}

/** is this event a share or an accept addressed to us (case-insensitive, as chat.js) */
export function addressedTo(p: { to?: unknown }, self: string): boolean {
  return typeof p.to === 'string' && !!self && p.to.toLowerCase() === self.toLowerCase();
}

export function sizeText(bytes: number): string {
  if (!bytes) return '';
  const mb = bytes / (1024 * 1024);
  return mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : `${Math.round(mb)} MB`;
}
