import { describe, expect, it } from 'vitest';

import { addressedTo, offerFiles, offerFrom, offerPayload } from './-chat.share';

const card = {
  requester: 'amy',
  title: 'Takk',
  artist: 'Sigur Rós',
  album: '',
  type: 'album',
  image: 'https://art/card.jpg',
  artistImage: '',
  year: '2005',
};

describe('a direct share offer', () => {
  it('is built from what the library found, the card filling the gaps', () => {
    const o = offerFrom(card, {
      found: true,
      title: 'Takk...',
      tracks: [
        {
          filename: 'Music\\Sigur Ros\\Takk\\01 Takk.flac',
          size: 1000,
          bitrate: 900,
          title: 'Takk',
        },
        { filename: 'x/02 Glósóli.flac', size: 2000 },
      ],
      total_size: 3000,
    })!;
    expect(o.to).toBe('amy');
    expect(o.title).toBe('Takk...');
    expect(o.artist).toBe('Sigur Rós');
    expect(o.image).toBe('https://art/card.jpg');
    expect(o.format).toBe('FLAC');
    expect(o.trackCount).toBe(2);
  });

  it('is nothing when the library has no files for it', () => {
    expect(offerFrom(card, { found: false })).toBeNull();
    expect(offerFrom(card, { found: true, tracks: [] })).toBeNull();
  });

  it('packs chat.js wire format with its caps', () => {
    const o = offerFrom(card, {
      found: true,
      title: 'T'.repeat(300),
      tracks: Array.from({ length: 40 }, (_, i) => ({
        filename: `${i}.flac`,
        size: i,
        bitrate: 1,
        title: 'x'.repeat(200),
      })),
    })!;
    const p = offerPayload(o);
    expect(p.t).toHaveLength(120);
    expect(p.tr).toHaveLength(32);
    expect(p.tr[3]).toBe(`3.flac|3|1|${'x'.repeat(80)}`);
    expect(p.cnt).toBe(40);
  });

  it('reads back the files, complete only when every track is listed', () => {
    expect(offerFiles({ tr: ['a.flac|10|0|A', 'b.flac|20|0|B'], cnt: 2 })).toEqual({
      files: [
        { filename: 'a.flac', size: 10 },
        { filename: 'b.flac', size: 20 },
      ],
      complete: true,
    });
    expect(offerFiles({ tr: ['a.flac|10|0|A'], cnt: 40 }).complete).toBe(false);
    expect(offerFiles({ tr: 'nope' as unknown as string[] }).files).toEqual([]);
  });

  it('is for us whatever the case of the name', () => {
    expect(addressedTo({ to: 'Boulder' }, 'boulder')).toBe(true);
    expect(addressedTo({ to: 'amy' }, 'boulder')).toBe(false);
    expect(addressedTo({}, 'boulder')).toBe(false);
  });
});
