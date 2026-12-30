/**
 * a converted video for safari.
 *
 * the converter sends one endless mp4 as it makes it. chrome and firefox play
 * that; an iphone plays a file only when it can ask for parts of it, so every
 * converted video stopped there with "this couldn't be played". the server also
 * hands the same conversion out in pieces with a list of them (HLS), which is
 * what safari plays, and what the rokus get.
 */

const LIST = '/index.m3u8';

/** is this a browser that needs its converted video in pieces: safari, and
 *  every browser on an iphone or ipad. chrome says it plays HLS too now, but it
 *  has been playing the endless one all along */
export function wantsPieces(): boolean {
  if (typeof navigator === 'undefined' || typeof document === 'undefined') return false;
  if (!(navigator.vendor ?? '').startsWith('Apple')) return false;
  try {
    return document.createElement('video').canPlayType('application/vnd.apple.mpegurl') !== '';
  } catch {
    return false;
  }
}

/** the converter's address in pieces. only its signed address has them */
export function inPieces(signed: string): string {
  const [path = '', query] = signed.split('?');
  if (!path.includes('/api/player/token-transcode/') || path.endsWith(LIST)) return signed;
  return `${path}${LIST}${query ? `?${query}` : ''}`;
}

/** the whole film is in the list, so it's gone through like a file */
export function comesInPieces(url: string): boolean {
  return (url.split('?')[0] ?? '').endsWith(LIST);
}
