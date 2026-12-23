import { describe, expect, it } from 'vitest';

import type { PlayItem } from '../-engine/types';

import { adventureWords, radioItem, radioQueue, radioWords } from './radio';

const seed: PlayItem = { type: 'track', id: '5', title: 'Teardrop' };
const row = (id: number, album_id: number | null = 9) => ({
  track_id: id,
  title: `song ${id}`,
  artist: 'Massive Attack',
  duration_ms: 200_000,
  album_id,
  album: 'Mezzanine',
});

describe('song radio', () => {
  it('plays the seed first and never twice', () => {
    const q = radioQueue(seed, { kind: 'sonic', tracks: [row(5), row(6), row(7)] });
    expect(q.map((x) => x.id)).toEqual(['5', '6', '7']);
    expect(q[0]).toMatchObject(seed);
    // the engine keeps a radio going by this
    expect(q.every((x) => x.radio)).toBe(true);
  });

  it('turns a server row into a playable track', () => {
    expect(radioItem(row(6))).toMatchObject({
      type: 'track',
      id: '6',
      subtitle: 'Massive Attack',
      duration: 200,
      parentId: '9',
      parentTitle: 'Mezzanine',
      href: '/player/music/album/9',
    });
    const loose = radioItem(row(7, null));
    expect(loose.href).toBeUndefined();
    expect(loose.artwork).toBeNull();
  });

  it('says which radio it is', () => {
    expect(radioWords({ kind: 'sonic', tracks: [row(6)] }, 'Teardrop')).toBe(
      'Sonic radio from Teardrop',
    );
    expect(radioWords({ kind: 'artist', tracks: [row(6)] }, 'Teardrop')).toMatch(/^Artist radio/);
    expect(radioWords({ kind: 'none', tracks: [] }, 'Teardrop')).toBe('No radio from Teardrop yet');
  });

  it('says why a journey has no path', () => {
    expect(adventureWords({ kind: 'adventure', tracks: [row(6)] })).toBeNull();
    expect(adventureWords({ kind: 'none', reason: 'not_analysed', tracks: [] })).toMatch(
      /analysis hasn't reached/,
    );
    expect(adventureWords({ kind: 'none', reason: 'not_playable', tracks: [] })).toMatch(
      /isn't yours/,
    );
    expect(adventureWords({ kind: 'none', tracks: [] })).toBe('No way between those two songs');
  });
});
