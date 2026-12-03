import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * Download percents are whole numbers (#2398).
 *
 * Thibs: a show's episode row read "13.585403100876306%". The client reports
 * progress as a float and the page printed it as is. The React episode row has
 * its own test; these are the page's other live percents (the movie chip, the
 * youtube rows, the manual search tracker and its episode list).
 */

const FILES = ['static/video/video-detail.js', 'static/video/video-download-view.js'];
const CLAMP = /Math\.max\(0, Math\.min\(100, \w+\.progress \|\| 0\)\)/g;

describe('video download percents', () => {
  for (const file of FILES) {
    it(`${file} rounds every progress it shows`, () => {
      const src = readFileSync(resolve(process.cwd(), file), 'utf8');
      const hits = [...src.matchAll(CLAMP)];
      expect(hits.length, 'no progress percent found, the pattern moved').toBeGreaterThan(0);
      for (const m of hits) {
        expect(src.slice(m.index! - 11, m.index!), m[0]).toBe('Math.round(');
      }
    });
  }
});
