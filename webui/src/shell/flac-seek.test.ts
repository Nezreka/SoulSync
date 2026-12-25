import { afterEach, describe, expect, it } from 'vitest';

import { askForSeekableFlac, guessesFlacSeeks } from './flac-seek';

const plays = (type: string) => (/flac/i.test(type) ? 'probably' : '');
const never = () => '';

afterEach(() => {
  document.cookie = 'ss_flac=; path=/; max-age=0';
});

describe('flac safari can seek in', () => {
  it('is asked for by apple browsers that play flac in an mp4', () => {
    expect(guessesFlacSeeks('Apple Computer, Inc.', plays)).toBe(true);
    // the older spelling of the codec
    expect(
      guessesFlacSeeks('Apple Computer, Inc.', (t) => (t.includes('fLaC') ? 'maybe' : '')),
    ).toBe(true);
    askForSeekableFlac('Apple Computer, Inc.', plays);
    expect(document.cookie).toContain('ss_flac=mp4');
  });
  it('is not asked for by one that would not play it, or by any other browser', () => {
    askForSeekableFlac('Apple Computer, Inc.', never);
    askForSeekableFlac('Google Inc.', plays);
    askForSeekableFlac('', plays);
    expect(document.cookie).not.toContain('ss_flac');
  });
});
