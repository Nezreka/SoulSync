/**
 * apple's browsers (every one on an iphone or ipad, and safari on a mac) guess
 * where a seek lands in a plain .flac, and the clock is wrong from there on.
 * the same sound in an mp4 seeks right. a cookie asks the server for that, so
 * it goes along with every way a song is played (core/player/song_convert.py).
 */

const COOKIE = 'ss_flac=mp4';
const YEAR = 365 * 24 * 3600;

export function guessesFlacSeeks(
  vendor = navigator.vendor,
  plays: (type: string) => string = (type) => document.createElement('audio').canPlayType(type),
): boolean {
  return (
    /^apple/i.test(vendor || '') &&
    ['flac', 'fLaC'].some((codec) => plays(`audio/mp4; codecs="${codec}"`) !== '')
  );
}

export function askForSeekableFlac(...ask: Parameters<typeof guessesFlacSeeks>) {
  if (guessesFlacSeeks(...ask)) {
    document.cookie = `${COOKIE}; path=/; max-age=${YEAR}; samesite=lax`;
  }
}
