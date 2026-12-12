import { describe, expect, it } from 'vitest';

import { albumName, UNTITLED_ALBUM } from './music';

describe('album names', () => {
  it('names an album the library has no title for', () => {
    expect(albumName('')).toBe(UNTITLED_ALBUM);
    expect(albumName('   ')).toBe(UNTITLED_ALBUM);
    expect(albumName(null)).toBe(UNTITLED_ALBUM);
    expect(albumName(undefined)).toBe(UNTITLED_ALBUM);
    expect(UNTITLED_ALBUM).toBe('Untitled album');
  });

  it('leaves a real title alone', () => {
    expect(albumName('Mezzanine')).toBe('Mezzanine');
    expect(albumName('0')).toBe('0');
  });
});
