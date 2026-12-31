/** a song's opening decoded ahead: enough for a bridge, not the whole song */

import { describe, expect, it } from 'vitest';

import { decodeOpening } from './automix';

const MB = 1024 * 1024;
/** a file of ``size`` whose sound begins after ``cover`` bytes, 0.2 MB a second */
function file(size: number, cover = 0, needsEnd = false) {
  const asked: number[] = [];
  const blob = {
    size,
    slice: (_from: number, to: number) => ({
      arrayBuffer: async () => ({ byteLength: Math.min(size, to) }),
    }),
  } as unknown as Blob;
  const ctx = {
    decodeAudioData: async ({ byteLength }: { byteLength: number }) => {
      asked.push(byteLength / MB);
      if (needsEnd && byteLength < size) throw new Error('no end');
      return { duration: Math.max(0, byteLength - cover) / (0.2 * MB) };
    },
  } as unknown as AudioContext;
  return { ctx, blob, asked };
}

describe('decoding an opening', () => {
  it('reads the first part, of a song of any size', async () => {
    const f = file(90 * MB);
    expect((await decodeOpening(f.ctx, 'big', f.blob))?.duration).toBeCloseTo(20);
    expect(f.asked).toEqual([4]);
    // and once: the bridge asks again when it's laid
    await decodeOpening(f.ctx, 'big', f.blob);
    expect(f.asked).toEqual([4]);
  });

  it('reads on when a big cover came first', async () => {
    const f = file(40 * MB, 5 * MB);
    expect((await decodeOpening(f.ctx, 'cover', f.blob))?.duration).toBeGreaterThan(3);
    expect(f.asked).toEqual([4, 16]);
  });

  it('takes the whole file when it can’t be read without its end, if it isn’t huge', async () => {
    const small = file(8 * MB, 0, true);
    expect(await decodeOpening(small.ctx, 'm4a', small.blob)).not.toBeNull();
    const huge = file(60 * MB, 0, true);
    expect(await decodeOpening(huge.ctx, 'huge', huge.blob)).toBeNull();
    expect(huge.asked).toEqual([4, 16]);
  });

  it('asked twice at once, decodes once', async () => {
    const f = file(10 * MB);
    await Promise.all([decodeOpening(f.ctx, 'two', f.blob), decodeOpening(f.ctx, 'two', f.blob)]);
    expect(f.asked).toHaveLength(1);
  });
});
