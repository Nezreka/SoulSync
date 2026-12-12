import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * #2567: full screen cut the bottom off a 4:3 show and Fit / Fill / Stretch
 * did nothing. the frame was a grid with an auto row, so the video's
 * height: 100% meant nothing and it took its height from the width (1600
 * wide made it 1200 tall on a 900 screen, measured in chromium). jsdom has
 * no layout, so this pins the css that makes the box the screen's.
 */

const CSS = readFileSync(
  resolve(process.cwd(), 'src/routes/player/-ui/playback/playback.module.css'),
  'utf8',
);

function rule(selector: string): string {
  const at = CSS.indexOf(`${selector} {`);
  expect(at, selector).toBeGreaterThan(-1);
  return CSS.slice(at, CSS.indexOf('}', at));
}

describe('the full screen frame', () => {
  it('is a plain box the size of the screen, not a grid', () => {
    const frame = rule('.fullFrame');
    expect(frame).toMatch(/inset: 0/);
    expect(frame).not.toMatch(/display: grid/);
  });

  it('gives the video the whole box, so object-fit decides the picture', () => {
    const video = rule('.videoEl');
    expect(video).toMatch(/display: block/);
    expect(video).toMatch(/height: 100%/);
  });
});
