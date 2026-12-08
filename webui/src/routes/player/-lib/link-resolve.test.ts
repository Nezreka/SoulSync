import { describe, expect, it } from 'vitest';

import { formatLinkMatchBadge, isMusicLinkInput, type ResolvedMusicLink } from './link-resolve';

describe('Wave 3 player link detection & badge formatting', () => {
  it('detects URLs from all supported music services, spotify URIs, and bare MBIDs', () => {
    expect(isMusicLinkInput('https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT')).toBe(true);
    expect(isMusicLinkInput('spotify:album:4LH4d3cOWNNsVw41Gqt2kv')).toBe(true);
    expect(
      isMusicLinkInput('https://music.apple.com/us/album/discovery/697194953?i=697195787'),
    ).toBe(true);
    expect(isMusicLinkInput('https://tidal.com/browse/track/123456')).toBe(true);
    expect(isMusicLinkInput('https://open.qobuz.com/album/0060253780698')).toBe(true);
    expect(isMusicLinkInput('https://www.deezer.com/track/3135556')).toBe(true);
    expect(isMusicLinkInput('https://music.youtube.com/watch?v=dQw4w9WgXcQ')).toBe(true);
    expect(isMusicLinkInput('https://soundcloud.com/daft-punk/around-the-world')).toBe(true);
    expect(isMusicLinkInput('https://aphextwin.bandcamp.com/album/selected-ambient-works')).toBe(
      true,
    );
    expect(isMusicLinkInput('song.link/s/4cOdK2wGLETKBW3PvgPWqT')).toBe(true);
    expect(isMusicLinkInput('770a1e6b-2d17-4bbe-a0c2-a3c4f77e9bce')).toBe(true);

    expect(isMusicLinkInput('daft punk discovery')).toBe(false);
    expect(isMusicLinkInput('one more time')).toBe(false);
  });

  it('surfaces multi-catalog fallback clearly in the match badge', () => {
    const direct: ResolvedMusicLink = {
      available: true,
      query: 'https://www.deezer.com/track/1',
      input_service: 'deezer',
      resolved_via: 'deezer',
    };
    expect(formatLinkMatchBadge(direct)).toBe('Deezer');

    const fallback: ResolvedMusicLink = {
      available: true,
      query: 'https://tidal.com/browse/track/1',
      input_service: 'tidal',
      resolved_via: 'deezer',
    };
    expect(formatLinkMatchBadge(fallback)).toBe('Tidal · matched via Deezer');
  });
});
